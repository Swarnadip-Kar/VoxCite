from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chunker import (
    ExtractedPage,
    chunk_pages,
    detect_doc_format,
    extract_html_pages,
    format_table_markdown,
)


def test_detect_doc_format_handles_extensionless_urls() -> None:
    assert detect_doc_format("application/pdf", b"%PDF-1.7\n...") == "pdf"
    assert detect_doc_format("application/octet-stream", b"%PDF-1.5\n...") == "pdf"
    assert detect_doc_format("text/html; charset=UTF-8", b"<!DOCTYPE html><html></html>") == "html"


def test_format_table_markdown_repeats_header() -> None:
    md = format_table_markdown([["Course", "Credits"], ["CS101", "6"], ["MA102", "8"]])
    lines = md.splitlines()
    assert lines[0] == "| Course | Credits |"
    assert lines[1] == "| --- | --- |"
    assert lines[2] == "| CS101 | 6 |"


def test_chunk_pages_never_crosses_page_boundaries_and_prefixes() -> None:
    p1_text = " ".join(f"alpha{i}" for i in range(420))
    p2_text = " ".join(f"beta{i}" for i in range(60))
    pages = [
        ExtractedPage(page=1, heading="2.1 Registration", text=p1_text),
        ExtractedPage(page=2, heading="2.2 Grading", text=p2_text),
    ]

    chunks = chunk_pages("UG Manual", pages, max_tokens=200, overlap_tokens=30)
    assert len(chunks) >= 3

    p1_chunks = [c for c in chunks if c.page == 1]
    p2_chunks = [c for c in chunks if c.page == 2]
    assert all("beta0" not in c.content for c in p1_chunks)
    assert all("alpha0" not in c.content for c in p2_chunks)
    assert p1_chunks[0].content.startswith("[UG Manual | 2.1 Registration]\n")
    assert p2_chunks[0].content.startswith("[UG Manual | 2.2 Grading]\n")
    # Overlap check between consecutive chunks on page 1
    tail_tokens = set(p1_chunks[0].content.split()[-30:])
    head_tokens = set(p1_chunks[1].content.splitlines()[1].split()[:40])
    assert len(tail_tokens & head_tokens) > 0


def test_chunk_pages_splits_calendar_holiday_list_per_holiday() -> None:
    # A year of holidays in one chunk dilutes retrieval for any single
    # festival; each holiday must become its own chunk (reported live miss:
    # "Puja vacation" never retrieved the Dussehra holiday).
    text = (
        "Events table here. Holidays in this period: Republic Day (26 January 2026 Monday), "
        "Holi (4 March 2026 Wednesday), Dussehra / Vijaya Dashmi (20 October 2026 Tuesday), "
        "Christmas (25 December 2026 Friday). Vacation period for faculty members: notes."
    )
    pages = [ExtractedPage(page=1, heading="1 Reporting", text=text)]
    chunks = chunk_pages("Academic Calendar 2026-27 Monsoon", pages)

    dussehra = [c for c in chunks if "Dussehra" in c.content]
    assert len(dussehra) == 1
    assert "Holi (" not in dussehra[0].content and "Christmas (" not in dussehra[0].content
    assert dussehra[0].heading == "Holidays in this period"
    assert dussehra[0].page == 1
    # The dense list no longer sits inside the main events chunk.
    main_chunks = [c for c in chunks if c.heading != "Holidays in this period"]
    assert all("Dussehra / Vijaya Dashmi (20 October" not in c.content for c in main_chunks)
    assert any("Events table here" in c.content for c in main_chunks)


def test_extract_html_pages_strips_nav_and_returns_null_page() -> None:
    html = """
    <html><body>
      <nav>Skip menu</nav>
      <main><h1>Placement Window</h1><p>Six month internship is offered in final year.</p></main>
      <footer>Copyright</footer>
    </body></html>
    """
    pages = extract_html_pages(html)
    assert len(pages) == 1
    assert pages[0].page is None
    assert pages[0].heading == "Placement Window"
    assert "Six month internship" in pages[0].text
    assert "Skip menu" not in pages[0].text


class _FakeCloudflareResponse:
    status_code = 200
    headers: dict[str, str] = {}
    text = ""

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        return None


def test_embed_texts_uses_cloudflare_bge(monkeypatch) -> None:
    import embeddings as embeddings_module
    import pytest

    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    assert embeddings_module._resolve_embedding_model("gemini-embedding-2") == (
        "@cf/baai/bge-base-en-v1.5"
    )

    seen: dict[str, object] = {}

    def fake_post(url: str, **kwargs: object) -> _FakeCloudflareResponse:
        seen["url"] = url
        seen.update(kwargs)
        texts = kwargs["json"]["text"]  # type: ignore[index]
        data = [[0.01] * 768 for _ in texts]
        return _FakeCloudflareResponse({"success": True, "result": {"data": data}})

    monkeypatch.setattr(embeddings_module.requests, "post", fake_post)
    vectors = embeddings_module.embed_texts(
        ["first chunk", "second chunk"], inter_batch_delay=0, max_retries=1
    )
    assert len(vectors) == 2 and all(len(v) == 768 for v in vectors)
    assert "api.cloudflare.com/client/v4/accounts/acct-123/ai/run/@cf/baai/bge-base-en-v1.5" in str(
        seen["url"]
    )
    assert seen["headers"] == {"Authorization": "Bearer test-token"}
    assert seen["json"] == {"text": ["first chunk", "second chunk"], "pooling": "cls"}

    # Missing credentials fail loudly at ingest time (never silently mix spaces).
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    with pytest.raises(RuntimeError, match="CLOUDFLARE_ACCOUNT_ID"):
        embeddings_module.embed_texts(["x"], inter_batch_delay=0, max_retries=1)
