from __future__ import annotations

import os
import time
from typing import Sequence

import requests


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
    """Embed texts in batches using Gemini's batchEmbedContents API with backoff."""
    resolved_key = (api_key or os.getenv("GOOGLE_API_KEY", "")).strip()
    if not resolved_key:
        raise RuntimeError("GOOGLE_API_KEY is required to generate embeddings.")

    resolved_model = (model or os.getenv("EMBEDDING_MODEL", "gemini-embedding-2")).strip()
    model_resource = (
        resolved_model if resolved_model.startswith("models/") else f"models/{resolved_model}"
    )
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/{model_resource}:batchEmbedContents"
        f"?key={resolved_key}"
    )

    all_vectors: list[list[float]] = []
    for batch_idx, offset in enumerate(range(0, len(texts), batch_size)):
        if batch_idx > 0 and inter_batch_delay > 0:
            time.sleep(inter_batch_delay)
        batch = texts[offset : offset + batch_size]
        payload = {
            "requests": [
                {
                    "model": model_resource,
                    "content": {"parts": [{"text": t}]},
                    "taskType": "RETRIEVAL_DOCUMENT",
                    "outputDimensionality": dimensions,
                }
                for t in batch
            ]
        }

        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                resp = requests.post(endpoint, json=payload, timeout=30)
                if resp.status_code in (429, 500, 502, 503, 504):
                    retry_after = resp.headers.get("Retry-After")
                    raise requests.HTTPError(
                        f"Gemini HTTP {resp.status_code} (retry-after={retry_after}): {resp.text[:300]}",
                        response=resp,
                    )
                resp.raise_for_status()
                data = resp.json()
                embeddings = [item["values"] for item in data["embeddings"]]
                if len(embeddings) != len(batch):
                    raise RuntimeError(
                        f"Expected {len(batch)} embeddings, got {len(embeddings)}"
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
            raise RuntimeError(f"Embedding batch failed after {max_retries} retries: {last_error}")

    return all_vectors
