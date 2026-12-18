from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Literal

from bs4 import BeautifulSoup
import pdfplumber

DocFormat = Literal["pdf", "html"]

LOW_TEXT_CHAR_THRESHOLD = 40
_HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+){0,3}\s+[A-Z0-9].{2,80}|[A-Z][A-Z0-9\s,&/-]{3,70})$"
)


@dataclass(frozen=True)
class ExtractedPage:
    page: int | None
    heading: str | None
    text: str
    has_table: bool = False
    needs_ocr: bool = False


@dataclass(frozen=True)
class ChunkRecord:
    page: int | None
    heading: str | None
    content: str
    token_count: int


def detect_doc_format(content_type: str | None, payload: bytes) -> DocFormat:
    """Detect PDF vs HTML from file signature first, then Content-Type header."""
    stripped = payload.lstrip()
    if payload.startswith(b"%PDF-") or b"%PDF-" in payload[:64]:
        return "pdf"
    if content_type and "application/pdf" in content_type.lower():
        return "pdf"
    if stripped.startswith(b"<") or (content_type and "text/html" in content_type.lower()):
        return "html"
    raise ValueError(f"Unsupported document format (Content-Type={content_type!r})")


def format_table_markdown(rows: list[list[str | None]]) -> str:
    """Format an extracted PDF table as Markdown with header row."""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        cells = [re.sub(r"\s+", " ", (cell or "")).strip().replace("|", "\\|") for cell in row]
        if any(cells):
            cleaned_rows.append(cells)

    if not cleaned_rows:
        return ""

    width = max(len(r) for r in cleaned_rows)
    padded = [r + [""] * (width - len(r)) for r in cleaned_rows]
    header = padded[0]
    sep = ["---"] * width
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


_COURSE_CODE_RE = re.compile(r"^[A-Z]{2,4}\d{3}$")


def _looks_like_course_row(line: str) -> bool:
    """Course-code listing lines (e.g. 'CSL100 CYP102 MAL100') are not headings."""
    tokens = [t.strip("/.,") for t in line.split()]
    if not tokens:
        return True
    code_like = sum(1 for t in tokens if _COURSE_CODE_RE.match(t))
    return code_like >= max(1, len(tokens) // 2)


def _is_title_case_heading(line: str) -> bool:
    """Accept short Title-Case program headings the numbered/ALL-CAPS regex misses,
    e.g. 'BTech in Computer Science and Engineering' (Courses of Study PDF)."""
    if len(line) > 80 or line.endswith((".", ",", ";", ":")):
        return False
    words = line.split()
    if not (2 <= len(words) <= 10):
        return False
    capitalized = sum(1 for w in words if w[:1].isupper())
    return capitalized >= max(2, len(words) // 2)


def _infer_heading(text: str, previous_heading: str | None) -> str | None:
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line or len(line) < 4 or _looks_like_course_row(line):
            continue
        if _HEADING_RE.match(line) or _is_title_case_heading(line):
            return line[:120]
    return previous_heading


def extract_pdf_pages(payload: bytes) -> list[ExtractedPage]:
    """Extract 1-based page text and Markdown tables from a PDF."""
    pages: list[ExtractedPage] = []
    last_heading: str | None = None

    with pdfplumber.open(io.BytesIO(payload)) as pdf:
        for idx, page_obj in enumerate(pdf.pages, start=1):
            raw_text = (page_obj.extract_text() or "").strip()
            tables = page_obj.extract_tables() or []
            md_tables = [
                md for t in tables if (md := format_table_markdown(t))
            ]
            has_table = len(md_tables) > 0

            combined_parts: list[str] = []
            if raw_text:
                combined_parts.append(raw_text)
            if md_tables:
                combined_parts.append("\n\n".join(md_tables))
            combined = "\n\n".join(combined_parts).strip()

            needs_ocr = len(raw_text) < LOW_TEXT_CHAR_THRESHOLD and not has_table
            heading = _infer_heading(raw_text, last_heading)
            last_heading = heading

            pages.append(
                ExtractedPage(
                    page=idx,
                    heading=heading,
                    text=combined,
                    has_table=has_table,
                    needs_ocr=needs_ocr,
                )
            )

    return pages


def extract_html_pages(html_text: str) -> list[ExtractedPage]:
    """Extract readable text from an HTML page without a PDF page number."""
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()

    main = (
        soup.find("main")
        or soup.find("div", id="content")
        or soup.find("article")
        or soup.body
        or soup
    )
    heading_el = main.find(["h1", "h2"]) if main else None
    heading = heading_el.get_text(" ", strip=True)[:120] if heading_el else None

    raw_text = main.get_text("\n", strip=True) if main else ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw_text.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln)

    return [
        ExtractedPage(
            page=None,
            heading=heading,
            text=cleaned,
            has_table=False,
            needs_ocr=False,
        )
    ]


def estimate_tokens(text: str) -> list[str]:
    """Split text into approximate token units (~words/punctuation) for deterministic chunking."""
    return re.findall(r"\S+", text)


_HOLIDAY_LIST_MARKER = "Holidays in this period:"
_HOLIDAY_DATE_RE = re.compile(r"\(\s*\d{1,2}\s+[A-Za-z]+\s+\d{4}[^)]*\)")


def _extract_holiday_items(body: str) -> tuple[str, list[str]]:
    """Split a dense calendar holiday list into one segment per holiday.

    A whole year of holidays in a single chunk dilutes its embedding, so a
    question about one festival ("Puja vacation") can never retrieve it
    cleanly. Per-holiday segments (same page, own heading) match directly.
    Calendar pages contain the list twice (raw text + markdown table), so
    loop until no list remains and dedupe identical items.
    """
    items: list[str] = []
    seen: set[str] = set()
    rest = body
    while True:
        idx = rest.find(_HOLIDAY_LIST_MARKER)
        if idx == -1:
            break
        tail = rest[idx + len(_HOLIDAY_LIST_MARKER) :]
        matches = list(_HOLIDAY_DATE_RE.finditer(tail))
        if len(matches) < 3:
            break
        start = 0
        for m in matches:
            seg = tail[start : m.end()].strip().lstrip(",").strip()
            start = m.end()
            if "(" not in seg:
                continue
            seg = re.sub(r"\s+", " ", seg).strip()
            key = seg.lower()
            if key not in seen:
                seen.add(key)
                items.append(seg)
        rest = rest[:idx] + " " + tail[matches[-1].end() :].lstrip(" .|")
    return rest, items


def _chunk_segment(
    title: str,
    page: int | None,
    heading: str | None,
    text: str,
    max_tokens: int,
    overlap_tokens: int,
) -> list[ChunkRecord]:
    prefix = f"[{title} | {heading}]" if heading else f"[{title}]"
    prefix_tokens = estimate_tokens(prefix)
    budget = max(80, max_tokens - len(prefix_tokens))
    step = max(20, budget - overlap_tokens)
    words = estimate_tokens(text)
    out: list[ChunkRecord] = []
    start = 0
    while start < len(words):
        end = min(len(words), start + budget)
        out.append(
            ChunkRecord(
                page=page,
                heading=heading,
                content=f"{prefix}\n{' '.join(words[start:end])}",
                token_count=len(prefix_tokens) + (end - start),
            )
        )
        if end >= len(words):
            break
        start += step
    return out


def chunk_pages(
    title: str,
    pages: list[ExtractedPage],
    *,
    max_tokens: int = 350,
    overlap_tokens: int = 50,
) -> list[ChunkRecord]:
    """Chunk extracted pages into ~350-token slices with 50-token overlap, never crossing a page."""
    if overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must be smaller than max_tokens")

    chunks: list[ChunkRecord] = []
    for page_item in pages:
        body = page_item.text.strip()
        if not body:
            continue

        rest, holiday_items = _extract_holiday_items(body)
        segments: list[tuple[str, str | None]] = [(rest, page_item.heading)]
        segments += [
            (f"Holidays in this period: {item}", "Holidays in this period")
            for item in holiday_items
        ]
        for seg_text, seg_heading in segments:
            if seg_text.strip():
                chunks.extend(
                    _chunk_segment(
                        title,
                        page_item.page,
                        seg_heading,
                        seg_text,
                        max_tokens,
                        overlap_tokens,
                    )
                )

    return chunks
