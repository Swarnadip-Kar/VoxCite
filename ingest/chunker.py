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
    r"^(?:\d+(?:\.\d+|\.)\s+[A-Z0-9].{2,80}|[A-Z][A-Z0-9\s,&/-]{3,70})$"
)
_NUMBERED_SECTION_RE = re.compile(r"^\d+(?:\.\d+){1,3}\s+[A-Z].{2,90}$")
_TABLE_HEADER_NOISE_RE = re.compile(
    r"^(?:S\.?\s*No\.?|Sl\.?\s*No\.?|S\.?\s*N\.?|Program\s+Minimum|Course\s+Credits|\d+\s+Course\s+Title)\b",
    re.IGNORECASE,
)

# PDFs occasionally encode Latin letters with visually identical Cyrillic glyphs
# (e.g. Academic Calendar Monsoon: "PROРНЕТ МОНAMMAD'S BIRTHDAY").
_CYRILLIC_HOMOGLYPHS = str.maketrans(
    {
        "А": "A", "В": "B", "Е": "E", "Ё": "E", "К": "K", "М": "M",
        "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
        "\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2212": "-",
    }
)


def normalize_pdf_text(text: str) -> str:
    """Normalize Unicode hyphens and Cyrillic homoglyphs from PDF fonts."""
    return text.translate(_CYRILLIC_HOMOGLYPHS)


@dataclass(frozen=True)
class ExtractedPage:
    page: int | None
    heading: str | None
    text: str
    has_table: bool = False
    needs_ocr: bool = False


@dataclass(frozen=True)
class CourseRecord:
    """One structured course-catalogue row parsed from a course header.

    Stored in the `courses` table at ingest (migration 012) so credit
    questions are answered by a code-verified lookup, not by hoping the
    right chunk wins hybrid retrieval.
    """

    code: str
    title: str
    credits: float
    ltp: str
    page: int | None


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


def _is_real_table(rows: list[list[str | None]]) -> bool:
    """Ignore 1-column bordered layout boxes (e.g. Students' Handbook page frames)."""
    max_non_empty = max(
        (sum(1 for cell in row if (cell or "").strip()) for row in rows),
        default=0,
    )
    non_empty_rows = sum(1 for row in rows if any((cell or "").strip() for cell in row))
    return max_non_empty >= 2 and non_empty_rows >= 2


def format_table_markdown(rows: list[list[str | None]]) -> str:
    """Format an extracted PDF table as Markdown with header row."""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        cells = [
            normalize_pdf_text(re.sub(r"\s+", " ", (cell or "")).strip()).replace("|", "\\|")
            for cell in row
        ]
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
    if _TABLE_HEADER_NOISE_RE.match(line):
        return False
    words = line.split()
    if not (2 <= len(words) <= 10):
        return False
    capitalized = sum(1 for w in words if w[:1].isupper())
    return capitalized >= max(2, len(words) // 2)


def _last_section_heading(text: str, fallback: str | None) -> str | None:
    """Return the last numbered section heading appearing on a page for carry-over."""
    last = fallback
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if (
            line
            and not _looks_like_course_row(line)
            and not _TABLE_HEADER_NOISE_RE.match(line)
            and _NUMBERED_SECTION_RE.match(line)
        ):
            last = line[:120]
    return last


def _infer_heading(text: str, previous_heading: str | None) -> str | None:
    """Inspect only the top of a page for a new heading; mid-page continuations inherit."""
    title_case_candidate: str | None = None
    non_empty_seen = 0
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        non_empty_seen += 1
        # A page starting mid-sentence (lowercase first letter) is continuing the
        # previous page's section — don't steal a later subsection heading from lower down.
        if non_empty_seen == 1 and line[0].islower():
            return previous_heading
        if non_empty_seen > 5:
            break
        if (
            len(line) < 4
            or _looks_like_course_row(line)
            or _TABLE_HEADER_NOISE_RE.match(line)
        ):
            continue
        if _NUMBERED_SECTION_RE.match(line) or _HEADING_RE.match(line):
            return line[:120]
        if title_case_candidate is None and _is_title_case_heading(line):
            title_case_candidate = line[:120]
    return title_case_candidate or previous_heading


_SECTION_MARKER = "## SECTION: "
_HOLIDAY_LIST_MARKER = "Holidays in this period:"
_HOLIDAY_DATE_RE = re.compile(r"\(\s*\d{1,2}\s+[A-Za-z]+\s+\d{4}[^)]*\)")
_EMPTY_CELL_RE = re.compile(r"^[.…\s\-–—]+$")


def _parse_holiday_items_from_text(holiday_tail: str) -> list[str]:
    """Parse individual 'Festival (Date)' items from a single holiday-note string."""
    matches = list(_HOLIDAY_DATE_RE.finditer(holiday_tail))
    items: list[str] = []
    seen: set[str] = set()
    start = 0
    for m in matches:
        seg = holiday_tail[start : m.end()].strip().lstrip(",.").strip()
        start = m.end()
        if "(" not in seg:
            continue
        seg = normalize_pdf_text(re.sub(r"\s+", " ", seg)).strip()
        key = seg.lower()
        if key not in seen:
            seen.add(key)
            items.append(seg)
    return items


def _format_holiday_summary(items: list[str], *, period_note: str = "") -> tuple[str, str]:
    """Build a complete, self-contained holiday list block + heading."""
    years = sorted({y for item in items for y in re.findall(r"\b20\d{2}\b", item)})
    year_label = "/".join(years) if years else "this period"
    heading = f"Holidays in {year_label} (Complete List)"
    scope = f" ({period_note})" if period_note else ""
    header = f"Complete list of {len(items)} institute holidays in {year_label}{scope}:"
    lines = [header]
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. {item}")
    return heading, "\n".join(lines)


def _format_academic_calendar_page(
    raw_text: str,
    tables: list[list[list[str | None]]],
) -> str | None:
    """Convert a structured Academic Calendar PDF page into clean sections.

    Returns section-delimited text (Events with explicit semester labels,
    one Complete Holiday List, and Notes) so raw text + table duplication never
    happens and all holidays stay together in one searchable chunk.
    """
    if "academic calendar" not in raw_text.lower():
        return None

    schedule_table: list[list[str]] | None = None
    notes_table: list[list[str]] | None = None

    for raw_table in tables:
        cleaned = [
            [normalize_pdf_text(re.sub(r"\s+", " ", (c or "")).strip()) for c in row]
            for row in raw_table
        ]
        cleaned = [r for r in cleaned if any(r)]
        if not cleaned:
            continue
        flat = " ".join(" ".join(r) for r in cleaned).lower()
        if "holidays in this period:" in flat:
            notes_table = cleaned
        elif any(r[0].lower().startswith("semester") for r in cleaned) or any(
            len(r) >= 4 and r[1].lower() == "event" for r in cleaned
        ):
            schedule_table = cleaned

    if schedule_table is None or notes_table is None:
        return None

    semesters: list[str] = []
    event_start_idx = 0
    for idx, row in enumerate(schedule_table):
        first = row[0].lower()
        if first.startswith("semester"):
            semesters = [c for c in row[2:] if c]
        elif first in ("s.no", "s.no.", "sl.no", "sl no") or (
            len(row) > 1 and row[1].lower() == "event"
        ):
            event_start_idx = idx + 1
            break

    if not semesters:
        return None

    event_lines: list[str] = []
    break_lines: list[str] = []
    for row in schedule_table[event_start_idx:]:
        sno = row[0].strip() if len(row) > 0 else ""
        event = row[1].strip() if len(row) > 1 else ""
        if not event:
            continue
        sem_parts: list[str] = []
        for col_idx, sem_name in enumerate(semesters, start=2):
            val = row[col_idx].strip() if col_idx < len(row) else ""
            if val and not _EMPTY_CELL_RE.match(val):
                sem_parts.append(f"{sem_name}: {val}")
        prefix = f"{sno}. " if sno else ""
        line = f"{prefix}{event} — {'; '.join(sem_parts)}" if sem_parts else f"{prefix}{event}"
        event_lines.append(line)
        if "mid-semester break" in event.lower() and sem_parts:
            break_lines.append(f"{event}: {'; '.join(sem_parts)}")

    holiday_items: list[str] = []
    other_notes: list[str] = []
    for row in notes_table:
        sno = row[0].strip() if len(row) > 0 else ""
        note_text = " ".join(c for c in row[1:] if c).strip()
        if not note_text or note_text.lower() == "notes":
            continue
        if _HOLIDAY_LIST_MARKER.lower() in note_text.lower():
            m = re.search(re.escape(_HOLIDAY_LIST_MARKER), note_text, re.IGNORECASE)
            if m:
                holiday_items.extend(_parse_holiday_items_from_text(note_text[m.end() :]))
        else:
            prefix = f"{sno}. " if sno and sno.isdigit() else ""
            other_notes.append(f"{prefix}{note_text}")

    if not event_lines or not holiday_items:
        return None

    sem_label = ", ".join(semesters)
    sections: list[str] = [
        f"{_SECTION_MARKER}Academic Calendar Events ({sem_label})\n" + "\n".join(event_lines),
    ]
    hol_heading, hol_body = _format_holiday_summary(holiday_items, period_note=sem_label)
    if break_lines:
        hol_body = hol_body + "\nScheduled break in this period: " + " | ".join(break_lines)
    sections.append(f"{_SECTION_MARKER}{hol_heading}\n{hol_body}")
    if other_notes:
        sections.append(f"{_SECTION_MARKER}Academic Calendar Notes\n" + "\n".join(other_notes))
    return "\n\n".join(sections)


def extract_pdf_pages(payload: bytes) -> list[ExtractedPage]:
    """Extract 1-based page text and Markdown tables from a PDF."""
    pages: list[ExtractedPage] = []
    last_heading: str | None = None

    with pdfplumber.open(io.BytesIO(payload)) as pdf:
        for idx, page_obj in enumerate(pdf.pages, start=1):
            raw_text = normalize_pdf_text((page_obj.extract_text() or "").strip())
            raw_tables = page_obj.extract_tables() or []
            real_tables = [t for t in raw_tables if _is_real_table(t)]

            structured_calendar = _format_academic_calendar_page(raw_text, real_tables)
            if structured_calendar is not None:
                heading = "Academic Calendar"
                last_heading = heading
                pages.append(
                    ExtractedPage(
                        page=idx,
                        heading=heading,
                        text=structured_calendar,
                        has_table=True,
                        needs_ocr=False,
                    )
                )
                continue

            md_tables = [md for t in real_tables if (md := format_table_markdown(t))]
            has_table = len(md_tables) > 0

            combined_parts: list[str] = []
            if raw_text:
                combined_parts.append(raw_text)
            if md_tables:
                combined_parts.append("\n\n".join(md_tables))
            combined = "\n\n".join(combined_parts).strip()

            needs_ocr = len(raw_text) < LOW_TEXT_CHAR_THRESHOLD and not has_table
            heading = _infer_heading(raw_text, last_heading)
            last_heading = _last_section_heading(raw_text, heading)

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


def _extract_holiday_section(body: str) -> tuple[str, list[tuple[str, str]]]:
    """Extract a 'Holidays in this period:' note into one complete holiday-list segment.

    Used as a fallback when a page was not structured via _format_academic_calendar_page
    (e.g. plain-text calendars in tests). Stops at the end of the holiday sentence so
    subsequent tables or notes are never swallowed.
    """
    items: list[str] = []
    seen: set[str] = set()
    rest = body
    while True:
        idx = rest.find(_HOLIDAY_LIST_MARKER)
        if idx == -1:
            break
        tail = rest[idx + len(_HOLIDAY_LIST_MARKER) :]
        # Stop before any trailing period/newline/table boundary after the list.
        end_m = re.search(r"\)\s*\.(?:\s|$)|\n\s*\||\n\s*\d+\s+", tail)
        span = tail[: end_m.start() + 1] if end_m else tail
        parsed = _parse_holiday_items_from_text(span)
        if len(parsed) < 2:
            break
        for seg in parsed:
            key = seg.lower()
            if key not in seen:
                seen.add(key)
                items.append(seg)
        consumed_end = end_m.end() if end_m else len(tail)
        rest = (rest[:idx] + " " + tail[consumed_end:]).strip()

    if not items:
        return body, []
    hol_heading, hol_body = _format_holiday_summary(items)
    return rest, [(hol_body, hol_heading)]


def _split_explicit_sections(body: str) -> list[tuple[str, str | None]] | None:
    """Split pages formatted with '## SECTION: <heading>' markers."""
    if _SECTION_MARKER not in body:
        return None
    segments: list[tuple[str, str | None]] = []
    for block in body.split(_SECTION_MARKER):
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        heading = lines[0].strip()[:120]
        text = "\n".join(lines[1:]).strip()
        if text:
            segments.append((text, heading))
    return segments or None


def _split_numbered_sections(
    body: str,
    default_heading: str | None,
    *,
    has_table: bool,
    min_tokens: int = 80,
) -> list[tuple[str, str | None]]:
    """Split multi-section regulation pages (e.g. UG Manual p.27) at numbered headers."""
    if has_table or "Courses offered in the Discipline" in body:
        return [(body, default_heading)]

    lines = body.splitlines()
    raw_sections: list[tuple[str | None, list[str]]] = []
    cur_heading: str | None = default_heading
    cur_lines: list[str] = []

    for raw_line in lines:
        line = re.sub(r"\s+", " ", raw_line).strip()
        if _NUMBERED_SECTION_RE.match(line):
            if cur_lines:
                raw_sections.append((cur_heading, cur_lines))
            cur_heading = line[:120]
            cur_lines = [raw_line]
        else:
            cur_lines.append(raw_line)
    if cur_lines:
        raw_sections.append((cur_heading, cur_lines))

    if len(raw_sections) < 2:
        return [(body, default_heading)]

    # Merge short consecutive subsections so tiny sections (e.g. 2.5.2 Vacation,
    # ~40 tokens) stay paired with their sibling subsection (2.5.3 Absence)
    # instead of fragmenting into tiny low-context chunks.
    merged: list[tuple[str | None, str]] = []
    for sec_heading, sec_lines in raw_sections:
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        if merged and len(estimate_tokens(merged[-1][1])) < min_tokens:
            prev_h, prev_t = merged[-1]
            combined_h = (
                f"{prev_h} / {sec_heading}"
                if prev_h and sec_heading and prev_h != sec_heading
                else (sec_heading or prev_h)
            )
            merged[-1] = (combined_h[:120] if combined_h else None, f"{prev_t}\n{sec_text}")
        else:
            merged.append((sec_heading, sec_text))

    if len(merged) >= 2 and len(estimate_tokens(merged[-1][1])) < min_tokens:
        prev_h, prev_t = merged[-2]
        last_h, last_t = merged[-1]
        combined_h = (
            f"{prev_h} / {last_h}"
            if prev_h and last_h and prev_h != last_h
            else (prev_h or last_h)
        )
        merged[-2] = (combined_h[:120] if combined_h else None, f"{prev_t}\n{last_t}")
        merged.pop()

    return [(txt, h) for h, txt in merged]


# Course-description headers in the Courses of Study PDF, e.g.
#   "CSL202 Data Structures 4 Credits (2-1-2)"
#   "CSL100 Introduction to Programming 4.5 Credits (2-1-3)"
# The title may not contain ':', ';' or parentheses, nor another course code, so
# prose such as "Prerequisite(s): CSL100 Overlap with: NA ..." or "see CSL100 and
# then CSP203 Software Tools ..." can never be mistaken for the start of a header.
_COURSE_HEADER_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<code>[A-Z]{2,4}\d{3})\s+"
    r"(?P<title>[A-Za-z](?:(?![A-Z]{2,4}\d{3}\b)[^():;]){2,110}?)\s+"
    r"(?P<credits>\d+(?:\.\d+)?)\s+Credits?\s*"
    r"\((?P<ltp>\d+(?:\.\d+)?-\d+(?:\.\d+)?-\d+(?:\.\d+)?)\)"
)
_DISCIPLINE_INTRO = "Courses offered in the Discipline"


def _split_course_sections(
    body: str,
    default_heading: str | None,
    carry: str | None,
) -> tuple[list[tuple[str, str | None]] | None, str | None]:
    """Split a course-description page into one segment per course.

    Each segment is headed "CSL202 Data Structures, 4 Credits (2-1-2)", so the
    chunk prefix (embedded and full-text indexed) names the course and its credits.
    Before this, several courses shared one chunk headed by whatever text preceded
    the first course ("4.5 Credits (2-1-3)", "Prerequisite(s): None"), and a query
    like "credits of data structures" ranked unrelated chunks above the real one.

    Returns (segments, carry). `segments` is None when the page has no course
    header (caller falls back to the generic splitter). `carry` is the heading of
    the last course on the page, used to label the next page's continuation text.
    """
    flat = re.sub(r"\s+", " ", body).strip()
    matches = list(_COURSE_HEADER_RE.finditer(flat))
    if not matches:
        return None, carry

    segments: list[tuple[str, str | None]] = []
    lead = flat[: matches[0].start()].strip()
    first_prefix = ""
    if lead:
        if _DISCIPLINE_INTRO in lead:
            # Keep "Courses offered in the Discipline of X" with the first course.
            first_prefix = lead + " "
        else:
            # Tail of the previous page's last course description.
            heading = f"{carry} (continued)"[:120] if carry else default_heading
            segments.append((lead, heading))

    last_heading: str | None = carry
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(flat)
        text = flat[match.start() : end].strip()
        if idx == 0 and first_prefix:
            text = first_prefix + text
        title = " ".join(match.group("title").split())
        heading = (
            f"{match.group('code')} {title}, "
            f"{match.group('credits')} Credits ({match.group('ltp')})"
        )[:120]
        segments.append((text, heading))
        last_heading = heading
    return segments, last_heading


def extract_course_catalogue(pages: list[ExtractedPage]) -> list[CourseRecord]:
    """Parse structured course rows from course-description headers.

    Uses the same `_COURSE_HEADER_RE` as the per-course chunk splitter, so
    prose mentions ("Prerequisite(s): CSL100", "Overlap with: CSL202 (10%)")
    can never become catalogue rows. Table pages are excluded: their
    scrambled layout would yield unreliable code/title/credit triples, and
    the description pages carry the authoritative header instead.
    """
    records: list[CourseRecord] = []
    seen: set[tuple[str, int | None]] = set()
    for page_item in pages:
        if page_item.has_table or not page_item.text.strip():
            continue
        flat = re.sub(r"\s+", " ", page_item.text).strip()
        for match in _COURSE_HEADER_RE.finditer(flat):
            code = match.group("code")
            key = (code, page_item.page)
            if key in seen:
                continue
            seen.add(key)
            records.append(
                CourseRecord(
                    code=code,
                    title=" ".join(match.group("title").split()),
                    credits=float(match.group("credits")),
                    ltp=match.group("ltp"),
                    page=page_item.page,
                )
            )
    return records


# --- BGE-true token budgeting ---------------------------------------------------------
# bge-base-en-v1.5 truncates inputs at 512 WordPiece tokens, but whitespace
# "words" undercount badly on number/punctuation-dense text (a dot-leader run
# is 1 word and ~100 tokens). Live audit 19 Dec 2026: 61/772 chunks exceeded
# 510 true tokens (max 3,237) under the old word budget. Slicing now meters
# units with BGE's own tokenizer; chunk_pages' max_tokens is a true-token cap
# (450 default, 260 for regulation/handbook; chosen 19 Dec 2026 by offline
# recall experiment over 350/200 — recall@3 87.3% vs 85.5%, @5 94.5% vs 90.9%
# on 55 golden targets; still safely under the 512 wall including the
# [title | heading] prefix). If `tokenizers` is unavailable, metering falls back to word counts
# (old behavior) with a one-time warning.
_BGE_TOKENIZER = None
_BGE_TOKENIZER_TRIED = False


def _get_bge_tokenizer():  # noqa: ANN202 - tokenizers type is lazy
    global _BGE_TOKENIZER, _BGE_TOKENIZER_TRIED
    if not _BGE_TOKENIZER_TRIED:
        _BGE_TOKENIZER_TRIED = True
        try:
            from tokenizers import Tokenizer

            _BGE_TOKENIZER = Tokenizer.from_pretrained("BAAI/bge-base-en-v1.5")
        except Exception as exc:  # noqa: BLE001
            import warnings

            warnings.warn(
                f"BGE tokenizer unavailable ({exc}); chunk budgeting falls back "
                "to whitespace word counts and may exceed the 512-token limit.",
                stacklevel=2,
            )
            _BGE_TOKENIZER = None
    return _BGE_TOKENIZER


def _wp_counts(words: list[str]) -> list[int]:
    """True BGE token count per word (no special tokens), or 1/word fallback."""
    tokenizer = _get_bge_tokenizer()
    if tokenizer is None:
        return [1] * len(words)
    return [len(enc.ids) for enc in tokenizer.encode_batch(words, add_special_tokens=False)]


def _token_units(text: str) -> list[tuple[str, int]]:
    """(word, bge_token_count) units; oversize words split so no unit can
    single-handedly blow the budget (dot-leader runs etc.)."""
    words = estimate_tokens(text)
    counts = _wp_counts(words)
    units: list[tuple[str, int]] = []
    for word, count in zip(words, counts, strict=True):
        if count > 100 and len(word) > 50:
            pieces = [word[i : i + 50] for i in range(0, len(word), 50)]
            units.extend(zip(pieces, _wp_counts(pieces), strict=True))
        else:
            units.append((word, count))
    return units


def _table_header_units(text: str) -> tuple[list[tuple[str, int]], tuple[int, int] | None]:
    """(header units, (start_unit, end_unit_exclusive) of the first table block).

    Unit indices are computed on the same token-unit sequence _chunk_segment
    slices, so continuation slices know whether they begin inside a table.
    """
    lines = text.splitlines()
    block_start_line = next(
        (i for i, line in enumerate(lines) if line.lstrip().startswith("|")), None
    )
    if block_start_line is None:
        return [], None
    block_end_line = block_start_line
    while block_end_line < len(lines) and lines[block_end_line].lstrip().startswith("|"):
        block_end_line += 1
    header_lines = lines[block_start_line : block_start_line + 2]
    if len(header_lines) < 2 or "---" not in header_lines[1]:
        header_lines = lines[block_start_line : block_start_line + 1]
    start_unit = len(_token_units("\n".join(lines[:block_start_line])))
    end_unit = start_unit + len(
        _token_units("\n".join(lines[block_start_line:block_end_line]))
    )
    return _token_units("\n".join(header_lines)), (start_unit, end_unit)


def _chunk_segment(
    title: str,
    page: int | None,
    heading: str | None,
    text: str,
    max_tokens: int,
    overlap_tokens: int,
) -> list[ChunkRecord]:
    prefix = f"[{title} | {heading}]" if heading else f"[{title}]"
    tokenizer = _get_bge_tokenizer()
    prefix_wp = (
        len(tokenizer.encode(prefix).ids)
        if tokenizer is not None
        else len(estimate_tokens(prefix)) + 2
    )
    units = _token_units(text)
    header_units, table_range = _table_header_units(text)
    header_wp = sum(c for _, c in header_units)
    header_words = [w for w, _ in header_units]

    out: list[ChunkRecord] = []
    start = 0
    slice_idx = 0
    while start < len(units):
        # Continuation slices that begin inside a table get the header row
        # repeated at the top so orphaned numbers keep their column meaning.
        inject_header = bool(
            slice_idx > 0
            and table_range is not None
            and table_range[0] < start < table_range[1]
            and [w for w, _ in units[start : start + len(header_units)]] != header_words
        )
        budget = max(80, max_tokens - prefix_wp - (header_wp if inject_header else 0))
        end = start
        acc = 0
        while end < len(units) and (end == start or acc + units[end][1] <= budget):
            acc += units[end][1]
            end += 1
        body = (header_words if inject_header else []) + [w for w, _ in units[start:end]]
        out.append(
            ChunkRecord(
                page=page,
                heading=heading,
                content=f"{prefix}\n{' '.join(body)}",
                token_count=prefix_wp + (header_wp if inject_header else 0) + acc,
            )
        )
        if end >= len(units):
            break
        # Overlap: carry trailing units worth <= overlap_tokens into the next
        # slice, guaranteeing forward progress.
        nxt = end
        overlap_acc = 0
        while nxt > start and overlap_acc + units[nxt - 1][1] <= overlap_tokens:
            overlap_acc += units[nxt - 1][1]
            nxt -= 1
        start = nxt if nxt > start else start + 1
        slice_idx += 1
    return out


def chunk_pages(
    title: str,
    pages: list[ExtractedPage],
    *,
    max_tokens: int = 450,
    overlap_tokens: int = 65,
) -> list[ChunkRecord]:
    """Chunk pages into <=max_tokens true BGE-token slices (incl. prefix) with overlap, never crossing a page."""
    if overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must be smaller than max_tokens")

    chunks: list[ChunkRecord] = []
    course_carry: str | None = None  # last course heading, for continuation pages
    for page_item in pages:
        body = page_item.text.strip()
        if not body:
            continue

        explicit = _split_explicit_sections(body)
        if explicit is not None:
            segments = explicit
            course_carry = None
        else:
            rest, holiday_segments = _extract_holiday_section(body)
            segments = []
            if rest.strip():
                course_segments = None
                if page_item.has_table:
                    course_carry = None
                else:
                    course_segments, course_carry = _split_course_sections(
                        rest, page_item.heading, course_carry
                    )
                if course_segments:
                    segments.extend(course_segments)
                elif course_carry and not page_item.has_table:
                    # Long description spilling onto a page with no new course header.
                    segments.append((rest, f"{course_carry} (continued)"[:120]))
                else:
                    segments.extend(
                        _split_numbered_sections(
                            rest, page_item.heading, has_table=page_item.has_table
                        )
                    )
            segments.extend(holiday_segments)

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
