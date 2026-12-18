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
