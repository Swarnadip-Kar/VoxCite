from __future__ import annotations

import os
import time
from typing import Sequence

import requests

# Embeddings run on Cloudflare Workers AI (free daily neuron allocation);
# Gemini embeddings were retired 18 Dec 2026 after free-tier quota (HTTP 429)
# burned by repeated eval runs. Output is 768-dim, matching vector(768).
CLOUDFLARE_EMBEDDING_MODEL = "@cf/baai/bge-base-en-v1.5"
# bge pooling must match agent/retrieval.py EMBEDDING_POOLING exactly
# (cls vs mean spaces are incompatible).
EMBEDDING_POOLING = "cls"

# Local backend (EMBEDDING_BACKEND=local): the same BAAI/bge-base-en-v1.5
# weights via sentence-transformers, whose pooling for this model is CLS
# (config_sentence_transformers.json: pooling_mode_cls_token=true), matching
# Cloudflare pooling="cls" above. Vectors therefore land in the same space
# as Cloudflare-produced ones (search uses cosine distance, so the L2
# normalisation below only removes scale noise). Use it when the daily
# Cloudflare neuron allocation is exhausted; no re-embedding is needed when
# switching back. Equivalence check after a quota reset: embed the same
# texts with both backends and confirm cosine >= 0.99 before trusting a mix.
LOCAL_EMBEDDING_MODEL = "BAAI/bge-base-en-v1.5"

_local_model = None


def _resolve_backend() -> str:
    backend = os.getenv("EMBEDDING_BACKEND", "cloudflare").strip().lower()
    if backend not in ("cloudflare", "local"):
        raise RuntimeError(
            f"Unknown EMBEDDING_BACKEND={backend!r} (expected 'cloudflare' or 'local')."
        )
    return backend


def _get_local_model():  # noqa: ANN202 - sentence_transformers type is lazy
    global _local_model
    if _local_model is None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RuntimeError(
                "EMBEDDING_BACKEND=local requires sentence-transformers: "
                "pip install sentence-transformers"
            ) from exc
        model_name = os.getenv("LOCAL_EMBEDDING_MODEL", LOCAL_EMBEDDING_MODEL).strip()
        device = os.getenv("LOCAL_EMBEDDING_DEVICE", "").strip() or None
        _local_model = SentenceTransformer(model_name, device=device)
    return _local_model


def _embed_batch_local(batch: list[str], *, dimensions: int, batch_size: int) -> list[list[float]]:
    model = _get_local_model()
    vectors = model.encode(
        batch,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    )
    rows = [[float(v) for v in row] for row in vectors]
    if len(rows) != len(batch) or any(len(row) != dimensions for row in rows):
        raise RuntimeError(
            f"Local embedding dimensionality mismatch (expected {dimensions})"
        )
    return rows

_RETRYABLE_STATUS = (429, 500, 502, 503, 504)


def _resolve_embedding_model(model: str | None = None) -> str:
    env_model = os.getenv("EMBEDDING_MODEL", "").strip()
    for candidate in (env_model, model or ""):
        candidate = candidate.strip()
        if candidate.startswith("@cf/"):
            return candidate
    return CLOUDFLARE_EMBEDDING_MODEL


def _cloudflare_credentials() -> tuple[str, str]:
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not token:
        raise RuntimeError(
            "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required to "
            "generate embeddings."
        )
    return account_id, token


def _embed_batch_cloudflare(
    batch: list[str], *, model: str, dimensions: int
) -> list[list[float]]:
    account_id, token = _cloudflare_credentials()
    endpoint = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        f"/ai/run/{model}"
    )
    resp = requests.post(
        endpoint,
        headers={"Authorization": f"Bearer {token}"},
        json={"text": batch, "pooling": EMBEDDING_POOLING},
        timeout=30,
    )
    if resp.status_code in _RETRYABLE_STATUS:
        retry_after = resp.headers.get("Retry-After")
        raise requests.HTTPError(
            f"Cloudflare HTTP {resp.status_code} (retry-after={retry_after}): "
            f"{resp.text[:300]}",
            response=resp,
        )
    resp.raise_for_status()
    data = resp.json()
    if data.get("success") is False:
        raise RuntimeError(f"Cloudflare embedding failed: {data.get('errors')}")
    embeddings = (data.get("result") or {}).get("data")
    if not isinstance(embeddings, list) or len(embeddings) != len(batch):
        got = len(embeddings) if isinstance(embeddings, list) else type(embeddings).__name__
        raise RuntimeError(f"Expected {len(batch)} embeddings, got {got}")
    if any(len(values) != dimensions for values in embeddings):
        raise RuntimeError(
            f"Cloudflare embedding dimensionality mismatch (expected {dimensions})"
        )
    return [[float(v) for v in values] for values in embeddings]


def embed_texts(
    texts: Sequence[str],
    *,
    api_key: str | None = None,
    model: str | None = None,
    dimensions: int = 768,
    batch_size: int = 20,
    max_retries: int = 6,
    inter_batch_delay: float = 2.0,
) -> list[list[float]]:
    """Embed texts via Cloudflare Workers AI (default) or locally.

    `api_key` is accepted for call-site compatibility and ignored; the
    Cloudflare token comes from CLOUDFLARE_API_TOKEN. Set
    EMBEDDING_BACKEND=local to run BAAI/bge-base-en-v1.5 on this machine
    instead (same weights/CLS pooling, no quota); Cloudflare credentials
    are then not required.
    """
    del api_key
    if _resolve_backend() == "local":
        all_local: list[list[float]] = []
        for offset in range(0, len(texts), batch_size):
            batch = list(texts[offset : offset + batch_size])
            all_local.extend(
                _embed_batch_local(batch, dimensions=dimensions, batch_size=batch_size)
            )
        return all_local
    resolved_model = _resolve_embedding_model(model)
    _cloudflare_credentials()

    all_vectors: list[list[float]] = []
    for batch_idx, offset in enumerate(range(0, len(texts), batch_size)):
        if batch_idx > 0 and inter_batch_delay > 0:
            time.sleep(inter_batch_delay)
        batch = list(texts[offset : offset + batch_size])

        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                embeddings = _embed_batch_cloudflare(
                    batch, model=resolved_model, dimensions=dimensions
                )
                all_vectors.extend(embeddings)
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                wait_s = min(65.0, 5.0 * (2**attempt))
                if isinstance(exc, requests.HTTPError) and exc.response is not None:
                    if exc.response.status_code == 429:
                        wait_s = max(wait_s, 30.0 if attempt == 0 else 62.0)
                time.sleep(wait_s)

        if last_error is not None:
            raise RuntimeError(
                f"Embedding batch failed after {max_retries} retries: {last_error}"
            )

    return all_vectors
