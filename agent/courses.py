"""Structured course-catalogue lookup (migration 012, ingest/chunker.py).

Course credits are structured facts, not prose: a "how many credits is
Data Structures?" question is answered from code-verified catalogue rows
injected as cited sources, rather than by hoping the right chunk wins
hybrid retrieval (the failure that returned CSL606 for CSL202).

Matching is pure and unit-tested; the DB fetch fails soft (returns no
rows) until migration 012 is applied and Courses of Study re-ingested,
so the agent keeps working on an unmigrated database.
"""
from __future__ import annotations

import difflib
import logging
import os
import re
from dataclasses import dataclass

from db import open_async_pg

logger = logging.getLogger("voxcite.agent.courses")

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4}\d{3})\b", re.IGNORECASE)
_CREDIT_WORD_RE = re.compile(r"\bcredits?\b", re.IGNORECASE)
_COURSE_WORD_RE = re.compile(r"\bcourses?\b", re.IGNORECASE)

# Words that carry no course-identity signal in a question.
_QUERY_STOPWORDS = frozenset(
    "a an the is are was were what who when where why how many much for of in on at to "
    "and or do does can could please tell me about i am my it its this that be will would "
    "know want need get give there with from by as student students ug btech mtech pg "
    "credit credits course courses coursecode score scores points marks value worth "
    "carries carry have has had".split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _stem(token: str) -> str:
    """Light normalisation so spoken/plural variants meet the catalogue title."""
    if token == "advanced":
        return "advance"
    if token == "organisation":
        return "organization"
    if token == "programme":
        return "program"
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN_RE.findall(text.lower())]


@dataclass(frozen=True)
class CourseRow:
    code: str
    title: str
    credits: float
    ltp: str
    page: int | None
    doc_title: str
    official_url: str


@dataclass(frozen=True)
class CourseMatch:
    course: CourseRow
    score: float


def format_credits(credits: float) -> str:
    return str(int(credits)) if float(credits).is_integer() else str(credits)


def parse_course_query(text: str) -> tuple[str | None, set[str]]:
    """Extract (course code, content tokens) from a credits/course question.

    Returns (None, set()) when the text is not a course-credit question at
    all, so broad questions ("expand on the courses for CSE") do not get
    random catalogue rows injected.
    """
    code_match = _COURSE_CODE_RE.search(text)
    if not code_match and not (_CREDIT_WORD_RE.search(text) or _COURSE_WORD_RE.search(text)):
        return None, set()
    content = {t for t in _tokens(text) if t not in _QUERY_STOPWORDS}
    code = code_match.group(1).upper() if code_match else None
    if code:
        content.discard(code.lower())
    return code, content


def score_course(course: CourseRow, code: str | None, query_tokens: set[str]) -> float:
    if code and course.code.upper() == code:
        return 100.0
    title_tokens = {t for t in _tokens(course.title) if t not in _QUERY_STOPWORDS}
    if not title_tokens or not query_tokens:
        return 0.0
    overlap = len(title_tokens & query_tokens)
    if overlap == 0:
        # Fuzzy rescue for one misheard title word ("organizaton").
        joined_q = " ".join(sorted(query_tokens))
        ratio = difflib.SequenceMatcher(None, joined_q, " ".join(sorted(title_tokens))).ratio()
        return 55.0 * ratio if ratio >= 0.85 else 0.0
    precision = overlap / len(title_tokens)
    recall = overlap / len(query_tokens)
    # Symmetric coverage: "advanced data structure" must rank CSL606 above
    # the shorter exact-subset title CSL202, while "data structures" ranks
    # CSL202/MAL504 (exact titles) above CSL606 (partial title coverage).
    score = 50.0 * (precision + recall)
    if title_tokens == query_tokens:
        score += 20.0  # exact title asked for
    return score


def match_courses(courses: list[CourseRow], text: str, *, limit: int = 5) -> list[CourseMatch]:
    """Rank catalogue rows against a question; ambiguous matches all returned."""
    code, query_tokens = parse_course_query(text)
    if code is None and not query_tokens:
        return []
    scored = [
        CourseMatch(course=c, score=s)
        for c in courses
        if (s := score_course(c, code, query_tokens)) >= 50.0
    ]
    scored.sort(key=lambda m: (-m.score, m.course.code))
    return scored[:limit]


def course_source_content(match: CourseMatch) -> str:
    c = match.course
    credits = format_credits(c.credits)
    return (
        f"[{c.doc_title} | {c.code} {c.title}, {credits} Credits ({c.ltp})]\n"
        f"{c.code} {c.title} carries {credits} Credits (L-T-P {c.ltp}). "
        f"Course catalogue row, page {c.page}."
    )


async def lookup_courses(
    text: str,
    *,
    dsn: str | None = None,
    limit: int = 5,
) -> list[CourseMatch]:
    """Fetch the active catalogue and match it against `text` (fail-soft)."""
    code, query_tokens = parse_course_query(text)
    if code is None and not query_tokens:
        return []
    resolved_dsn = (dsn if dsn is not None else os.getenv("DATABASE_URL", "")).strip()
    if not resolved_dsn:
        return []
    try:
        async with await open_async_pg(resolved_dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select c.code, c.title, c.credits::float8, c.ltp, c.page,
                           d.title, d.official_url
                    from courses c
                    join documents d on d.id = c.document_id and d.status = 'active'
                    """
                )
                rows = await cur.fetchall()
    except Exception as exc:  # noqa: BLE001 - table may predate migration 012
        logger.warning("Course catalogue lookup unavailable, continuing without it: %s", exc)
        return []
    courses = [
        CourseRow(
            code=str(r[0]),
            title=str(r[1]),
            credits=float(r[2]),
            ltp=str(r[3]),
            page=int(r[4]) if r[4] is not None else None,
            doc_title=str(r[5]),
            official_url=str(r[6]),
        )
        for r in rows
    ]
    return match_courses(courses, text, limit=limit)
