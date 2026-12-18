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
    """Embed texts in batches via Cloudflare Workers AI with backoff.

    `api_key` is accepted for call-site compatibility and ignored; the
    Cloudflare token comes from CLOUDFLARE_API_TOKEN.
    """
    del api_key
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
