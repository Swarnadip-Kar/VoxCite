from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio

from retrieval import (
    CLOUDFLARE_EMBEDDING_MODEL,
    MIN_FTS_RANK_FALLBACK,
    _passes_retrieval_gate,
    _resolve_embedding_model,
    _resolve_fts_rank_floor,
    embed_query_async,
)


def _row(cosine: float | None, fts_rank: float | None) -> tuple[object, ...]:
    # search_chunks columns: index 10 = cosine_similarity, 11 = fts_rank.
    cols: list[object] = [None] * 13
    cols[10] = cosine
    cols[11] = fts_rank
    return tuple(cols)


def test_dual_gate_keeps_strong_fts_despite_weak_cosine() -> None:
    # Measured 18 Dec 2026: terminology/real queries score fts_rank ~0.009-0.011
    # with weak cosine against table chunks; unanswerables top out ~0.005.
    assert MIN_FTS_RANK_FALLBACK == 0.008
    assert _passes_retrieval_gate([_row(0.2, 0.0105)], min_cosine_similarity=0.35) is True
    assert (
        _passes_retrieval_gate(
            [_row(0.18, 0.004), _row(0.31, 0.005)], min_cosine_similarity=0.35
        )
        is False
    )
    # Strong cosine alone still passes; null cosine (FTS-only row) falls back to FTS.
    assert _passes_retrieval_gate([_row(0.52, 0.001)], min_cosine_similarity=0.35) is True
    assert _passes_retrieval_gate([_row(None, 0.009)], min_cosine_similarity=0.35) is True
    assert _passes_retrieval_gate([_row(None, None)], min_cosine_similarity=0.35) is False
    assert _passes_retrieval_gate([], min_cosine_similarity=0.35) is False
    # Boundary values clear their floors.
    assert _passes_retrieval_gate([_row(0.2, 0.008)], min_cosine_similarity=0.35) is True
    assert _passes_retrieval_gate([_row(0.35, None)], min_cosine_similarity=0.35) is True
    # Explicit floor overrides the default (prod tuning without code change).
    assert (
        _passes_retrieval_gate(
            [_row(0.2, 0.009)], min_cosine_similarity=0.35, min_fts_rank_fallback=0.012
        )
        is False
    )


def test_resolve_fts_rank_floor(monkeypatch) -> None:
    assert _resolve_fts_rank_floor(0.012) == 0.012
    assert _resolve_fts_rank_floor(-1.0) == MIN_FTS_RANK_FALLBACK
    monkeypatch.delenv("MIN_FTS_RANK_FALLBACK", raising=False)
    assert _resolve_fts_rank_floor() == MIN_FTS_RANK_FALLBACK
    monkeypatch.setenv("MIN_FTS_RANK_FALLBACK", "0.01")
    assert _resolve_fts_rank_floor() == 0.01
    # Invalid prod config falls back to the measured default, never widens silently.
    monkeypatch.setenv("MIN_FTS_RANK_FALLBACK", "garbage")
    assert _resolve_fts_rank_floor() == MIN_FTS_RANK_FALLBACK
    monkeypatch.setenv("MIN_FTS_RANK_FALLBACK", "-0.5")
    assert _resolve_fts_rank_floor() == MIN_FTS_RANK_FALLBACK


def test_resolve_embedding_model_ignores_gemini_ids(monkeypatch) -> None:
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    assert _resolve_embedding_model() == CLOUDFLARE_EMBEDDING_MODEL
    # Stale DB/env config naming the retired Gemini model must not reach Cloudflare.
    assert _resolve_embedding_model("gemini-embedding-2") == CLOUDFLARE_EMBEDDING_MODEL
    monkeypatch.setenv("EMBEDDING_MODEL", "gemini-embedding-2")
    assert _resolve_embedding_model() == CLOUDFLARE_EMBEDDING_MODEL
    monkeypatch.setenv("EMBEDDING_MODEL", "@cf/baai/bge-small-en-v1.5")
    assert _resolve_embedding_model() == "@cf/baai/bge-small-en-v1.5"


class _FakeResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._payload = payload

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def json(self) -> dict:
        return self._payload


class _FakeSession:
    closed = False

    def __init__(self, status: int, payload: dict) -> None:
        self._status = status
        self._payload = payload
        self.seen: dict[str, object] = {}

    def post(self, url: str, **kwargs: object) -> _FakeResponse:
        self.seen = {"url": url, **kwargs}
        return _FakeResponse(self._status, self._payload)


def test_embed_query_async_cloudflare_and_degradation(monkeypatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    values = [0.01] * 768

    session = _FakeSession(
        200, {"success": True, "result": {"data": [values]}}
    )
    assert asyncio.run(
        embed_query_async("minimum cgpa", http_session=session)  # type: ignore[arg-type]
    ) == values
    assert "api.cloudflare.com/client/v4/accounts/acct-123/ai/run/@cf/baai/bge-base-en-v1.5" in str(
        session.seen["url"]
    )
    assert session.seen["headers"] == {"Authorization": "Bearer test-token"}
    assert session.seen["json"] == {"text": ["minimum cgpa"], "pooling": "cls"}

    # HTTP failures (e.g. neuron quota) and malformed values degrade to None -> FTS.
    assert (
        asyncio.run(
            embed_query_async(
                "minimum cgpa", http_session=_FakeSession(429, {})  # type: ignore[arg-type]
            )
        )
        is None
    )
    assert (
        asyncio.run(
            embed_query_async(
                "minimum cgpa",
                http_session=_FakeSession(  # type: ignore[arg-type]
                    200, {"success": True, "result": {"data": [[0.1, 0.2]]}}
                ),
            )
        )
        is None
    )

    # Backup account: HTTP 429 on the primary retries once with backup creds.
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID_BACKUP", "acct-backup")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN_BACKUP", "backup-token")

    class _SeqSession:
        closed = False

        def __init__(self) -> None:
            self.urls: list[str] = []
            self._responses = [
                _FakeResponse(429, {}),
                _FakeResponse(200, {"success": True, "result": {"data": [values]}}),
            ]

        def post(self, url: str, **kwargs: object) -> _FakeResponse:
            self.urls.append(url)
            return self._responses.pop(0)

    seq = _SeqSession()
    assert asyncio.run(embed_query_async("minimum cgpa", http_session=seq)) == values  # type: ignore[arg-type]
    assert "accounts/acct-123/" in seq.urls[0]
    assert "accounts/acct-backup/" in seq.urls[1]

    # Without backup vars, a 429 still degrades to None (single attempt).
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID_BACKUP")
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN_BACKUP")

    # No Cloudflare credentials: no request attempted, FTS-only degradation.
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    assert (
        asyncio.run(
            embed_query_async("minimum cgpa", http_session=_FakeSession(200, {}) )  # type: ignore[arg-type]
        )
        is None
    )
