from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chunker import (
    ExtractedPage,
    chunk_pages,
    detect_doc_format,
    extract_course_catalogue,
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


def test_chunk_pages_keeps_complete_holiday_list_together() -> None:
    # Splitting each holiday into its own micro-chunk caused top-k=3 retrieval
    # on "what are the holidays this year?" to return only 3 holidays out of 17.
    # Keeping all holidays together in one clean summary chunk fixes both full-list
    # and individual festival queries without swallowing subsequent notes/tables.
    text = (
        "Events table here.\n"
        "Holidays in this period: Republic Day (26 January 2026 Monday), "
        "Holi (4 March 2026 Wednesday), Dussehra / Vijaya Dashmi (20 October 2026 Tuesday), "
        "Christmas (25 December 2026 Friday).\n"
        "10 Vacation period for faculty members: notes."
    )
    pages = [ExtractedPage(page=1, heading="1. Reporting", text=text)]
    chunks = chunk_pages("Academic Calendar 2026-27 Monsoon", pages)

    holiday_chunks = [c for c in chunks if "Holidays in" in (c.heading or "")]
    assert len(holiday_chunks) == 1
    hc = holiday_chunks[0]
    assert "4 institute holidays in 2026" in hc.content
    assert "Republic Day" in hc.content
    assert "Holi" in hc.content
    assert "Dussehra / Vijaya Dashmi" in hc.content
    assert "Christmas" in hc.content
    assert "Vacation period for faculty members" not in hc.content
    assert hc.page == 1

    main_chunks = [c for c in chunks if "Holidays in" not in (c.heading or "")]
    assert all("Dussehra / Vijaya Dashmi (20 October" not in c.content for c in main_chunks)
    assert any("Events table here" in c.content for c in main_chunks)
    assert any("Vacation period for faculty members" in c.content for c in main_chunks)


def test_structured_calendar_and_unicode_normalization() -> None:
    from chunker import _format_academic_calendar_page, normalize_pdf_text

    # Cyrillic homoglyphs ("PROРНЕТ МОНAMMAD'S") and Unicode hyphens ("Mid‐Semester", "A–")
    cleaned = normalize_pdf_text("Mid\u2010Semester break, A\u2013 grade, and PRO\u0420\u041dET \u041c\u041e\u041dAMMAD'S")
    assert cleaned == "Mid-Semester break, A- grade, and PROPHET MOHAMMAD'S"

    schedule = [
        ["Semester", "", "2025-26 Winter", "2026-27 Monsoon"],
        ["S.No", "Event", "Date(Day)", "Date(Day)"],
        ["10", "Mid\u2010Semester break", "28/02/2026(Sat)-08/03/2026(Sun)", "17/10/2026(Sat)-25/10/2026(Sun)"],
    ]
    notes = [
        ["S.No", "Notes"],
        ["9", "Holidays in this period: Republic Day (26 January 2026 Monday), PRO\u0420\u041dET \u041c\u041e\u041dAMMAD'S BIRTHDAY (26 August 2026 Wednesday), Dussehra / Vijaya Dashmi (20 October 2026 Tuesday)."],
        ["10", "Vacation period for faculty members."],
    ]
    formatted = _format_academic_calendar_page("Academic Calendar", [schedule, notes])
    assert formatted is not None
    chunks = chunk_pages(
        "Academic Calendar 2026-27 Monsoon",
        [ExtractedPage(page=1, heading="Academic Calendar", text=formatted, has_table=True)],
    )
    assert len(chunks) == 3
    events_chunk = next(c for c in chunks if "Events" in (c.heading or ""))
    assert "2026-27 Monsoon: 17/10/2026(Sat)-25/10/2026(Sun)" in events_chunk.content
    holidays_chunk = next(c for c in chunks if "Holidays in 2026" in (c.heading or ""))
    assert "PROPHET MOHAMMAD'S BIRTHDAY" in holidays_chunk.content
    assert "3 institute holidays in 2026" in holidays_chunk.content
    assert "Dussehra / Vijaya Dashmi" in holidays_chunk.content


def test_is_real_table_skips_one_column_layout_boxes() -> None:
    from chunker import _is_real_table

    assert _is_real_table([["Boxed paragraph line 1"], ["Boxed paragraph line 2"]]) is False
    assert _is_real_table([["Program", "Credits"], ["BTech", "144"]]) is True


def test_chunk_pages_splits_numbered_regulation_sections() -> None:
    # A page with distinct subsections (like UG Manual p.27: 2.5.2 + 2.5.3 vs 2.6)
    # should separate unrelated trailing sections when large enough.
    leave_words = " ".join(f"leave{i}" for i in range(95))
    mentor_words = " ".join(f"mentor{i}" for i in range(95))
    body = (
        f"2.5.2 Vacation\nShort break note.\n"
        f"2.5.3 Absence from institute\n{leave_words}\n"
        f"2.6 Mentoring & Statutory Support\n{mentor_words}"
    )
    chunks = chunk_pages("UG Manual", [ExtractedPage(page=27, heading="2.5.2 Vacation", text=body)])
    leave_chunks = [c for c in chunks if "leave0" in c.content]
    mentor_chunks = [c for c in chunks if "mentor0" in c.content]
    assert leave_chunks and mentor_chunks
    assert all("mentor0" not in c.content for c in leave_chunks)
    assert all("leave0" not in c.content for c in mentor_chunks)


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


def test_embed_texts_local_backend_skips_cloudflare(monkeypatch) -> None:
    import sys as _sys
    import types as _types

    import embeddings as embeddings_module
    import pytest

    monkeypatch.setenv("EMBEDDING_BACKEND", "local")
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)

    class _FakeST:
        def __init__(self, name, device=None):
            self.name = name

        def encode(self, batch, **kwargs):
            assert kwargs.get("normalize_embeddings") is True
            return [[0.01] * 768 for _ in batch]

    fake_module = _types.ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = _FakeST  # type: ignore[attr-defined]
    monkeypatch.setitem(_sys.modules, "sentence_transformers", fake_module)
    monkeypatch.setattr(embeddings_module, "_local_model", None)

    vectors = embeddings_module.embed_texts(["a", "b"], inter_batch_delay=0, max_retries=1)
    assert len(vectors) == 2 and all(len(v) == 768 for v in vectors)

    monkeypatch.setenv("EMBEDDING_BACKEND", "bogus")
    with pytest.raises(RuntimeError, match="EMBEDDING_BACKEND"):
        embeddings_module.embed_texts(["a"], inter_batch_delay=0, max_retries=1)


# --- Courses of Study: one chunk per course (text copied from live DB rows) ---------

_P83 = (
    "Courses offered in the Discipline of Computer Science and Engineering "
    "CSL100 Introduction to Programming 4.5 Credits (2-1-3) Prerequisite(s): None "
    "Overlap with: NA Basics of programming using C; Basic UNIX commands. "
    "CSL202 Data Structures 4 Credits (2-1-2) Prerequisite(s): CSL100 Overlap with: NA "
    "Stacks, Queues, Lists; Sorting and Searching; Trees, Tree Traversals; Heaps, Binary "
    "Search; Binary Search Trees, Balanced BSTs; Graphs: Representations, Depth First Search. "
    "CSP203 Software Tools & Technologies Lab 3 Credits (1-0-4) Prerequisite(s): CSL100 "
    "Overlap with: NA Basics of Linux: Linux command"
)
_P92 = (
    "DNS, DHCP; Web security. CSL606 Advance Data Structure and Algorithms 3 Credits (3-0-0) "
    "Prerequisite(s): None Overlap with: CSL202 (10%), and CSL252 (10%) Review of basic Data "
    "structure: stack Queue linked list, balanced binary search trees."
)
_P170 = (
    "MAL504 Data Structure 4 Credits (2-1-2) Prerequisite(s): MAL400 Overlap with: NA The "
    "content of this course is exactly overlapping with CSL202 and the same will be offered "
    "by the discipline of Computer Science and Engineering. MAL505 Database Management "
    "Systems 4 Credits (3-0-2) Prerequisite(s): None Overlap with: NA Intro to databases."
)


def _headings(chunks):
    return [c.heading for c in chunks]


def test_course_pages_split_into_one_chunk_per_course() -> None:
    chunks = chunk_pages("Courses of Study", [ExtractedPage(page=83, heading="4.5 Credits (2-1-3)", text=_P83)])
    assert _headings(chunks) == [
        "CSL100 Introduction to Programming, 4.5 Credits (2-1-3)",
        "CSL202 Data Structures, 4 Credits (2-1-2)",
        "CSP203 Software Tools & Technologies Lab, 3 Credits (1-0-4)",
    ]
    ds = chunks[1].content
    assert ds.startswith("[Courses of Study | CSL202 Data Structures, 4 Credits (2-1-2)]")
    assert "Stacks, Queues, Lists" in ds
    assert "Introduction to Programming" not in ds  # no bleed from the neighbouring course
    # Discipline intro stays attached to the first course so the discipline is searchable.
    assert "Discipline of Computer Science and Engineering" in chunks[0].content


def test_course_header_not_fooled_by_prerequisite_or_overlap_text() -> None:
    chunks = chunk_pages("Courses of Study", [ExtractedPage(page=92, heading=None, text=_P92)])
    # Tail of the previous page's course has no header here; CSL606 is the only real header.
    assert "CSL606 Advance Data Structure and Algorithms, 3 Credits (3-0-0)" in _headings(chunks)
    assert not any(h and h.startswith("CSL202") for h in _headings(chunks))

    chunks = chunk_pages("Courses of Study", [ExtractedPage(page=170, heading=None, text=_P170)])
    assert _headings(chunks) == [
        "MAL504 Data Structure, 4 Credits (2-1-2)",
        "MAL505 Database Management Systems, 4 Credits (3-0-2)",
    ]


def test_continuation_pages_inherit_the_last_course_heading() -> None:
    pages = [
        ExtractedPage(page=92, heading=None, text=_P92),
        ExtractedPage(page=93, heading="Prerequisite(s): None", text="Advanced topics: Amortised analysis; Disjoint sets."),
    ]
    chunks = chunk_pages("Courses of Study", pages)
    cont = [c for c in chunks if c.page == 93]
    assert cont and cont[0].heading == "CSL606 Advance Data Structure and Algorithms, 3 Credits (3-0-0) (continued)"


def test_extract_course_catalogue_parses_headers_only() -> None:
    rows = extract_course_catalogue([
        ExtractedPage(page=83, heading="4.5 Credits (2-1-3)", text=_P83),
        ExtractedPage(page=92, heading=None, text=_P92),
        ExtractedPage(page=170, heading=None, text=_P170),
    ])
    by_code = {r.code: r for r in rows}
    assert by_code["CSL202"].title == "Data Structures"
    assert by_code["CSL202"].credits == 4.0 and by_code["CSL202"].ltp == "2-1-2"
    assert by_code["CSL202"].page == 83
    assert by_code["CSL100"].credits == 4.5
    assert by_code["CSL606"].title == "Advance Data Structure and Algorithms"
    assert by_code["MAL504"].credits == 4.0
    # Prose mentions ("Prerequisite(s): CSL100", "Overlap with: CSL202 (10%)")
    # never become rows: CSL202 appears once, only from its real header.
    assert [r.code for r in rows].count("CSL202") == 1


def test_extract_course_catalogue_skips_table_pages() -> None:
    rows = extract_course_catalogue([
        ExtractedPage(page=21, heading=None, has_table=True, text=_P83),
    ])
    assert rows == []


def _bge_tokenizer():
    import pytest

    tokenizers = pytest.importorskip("tokenizers")
    return tokenizers.Tokenizer.from_pretrained("BAAI/bge-base-en-v1.5")


def test_chunks_respect_bge_token_cap_on_number_dense_text() -> None:
    # Dates/numbers are 1 whitespace word but many WordPiece tokens; the old
    # word budget silently exceeded the 512 embedding limit on such text.
    tok = _bge_tokenizer()
    dense = " ".join(["17/10/2026", "26/08/2026", "123456", "3.14159"] * 200)
    chunks = chunk_pages("Calendar", [ExtractedPage(page=1, heading="Events", text=dense)])
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(tok.encode(chunk.content).ids) <= 510


def test_dot_leader_run_is_split_not_truncated() -> None:
    tok = _bge_tokenizer()
    text = "Contents Introduction " + "." * 900 + " Scope of rules and definitions follows here."
    chunks = chunk_pages("Handbook", [ExtractedPage(page=2, heading="HANDBOOK", text=text)])
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(tok.encode(chunk.content).ids) <= 510


def test_table_header_repeated_on_continuation_slices() -> None:
    rows = "\n".join(f"| CSL{i} | {i % 5} |" for i in range(100, 160))
    text = "| Code | Credits |\n| --- | --- |\n" + rows
    chunks = chunk_pages(
        "Courses of Study",
        [ExtractedPage(page=21, heading="Programme Table", text=text)],
        max_tokens=120,
        overlap_tokens=20,
    )
    assert len(chunks) > 1
    for chunk in chunks[1:]:
        # Every continuation slice carries the column headers before its rows.
        body = chunk.content.split("\n", 1)[1] if "\n" in chunk.content else chunk.content
        assert body.startswith("| Code | Credits |"), body[:80]


def test_non_course_pages_are_untouched() -> None:
    text = "2.5.2 Vacation\nThe Institute has inter-semester break.\n2.5.3 Absence\nLeave needs permission."
    chunks = chunk_pages("UG Manual", [ExtractedPage(page=12, heading=None, text=text)])
    assert chunks and all("Credits (" not in (c.heading or "") for c in chunks)
