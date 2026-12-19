from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from livekit.agents import llm

from courses import (
    CourseRow,
    course_source_content,
    format_credits,
    lookup_courses,
    match_courses,
    parse_course_query,
)
from pipeline import (
    AgentConfig,
    CampusVoiceAgent,
    _previous_user_text,
)
from retrieval import SourceItem, unsupported_numbers


def _row(code: str, title: str, credits: float, ltp: str, page: int) -> CourseRow:
    return CourseRow(
        code=code,
        title=title,
        credits=credits,
        ltp=ltp,
        page=page,
        doc_title="Courses of Study",
        official_url="https://www.iitbhilai.ac.in/courses.pdf",
    )


CATALOGUE = [
    _row("CSL100", "Introduction to Programming", 4.5, "2-1-3", 83),
    _row("CSL202", "Data Structures", 4.0, "2-1-2", 83),
    _row("CSL251", "Computer Organization & Architecture", 4.0, "3-0-2", 90),
    _row("CSL606", "Advance Data Structure and Algorithms", 3.0, "3-0-0", 92),
    _row("MAL504", "Data Structure", 4.0, "2-1-2", 170),
]


def test_parse_course_query_gates_non_course_questions() -> None:
    assert parse_course_query("What is the leave policy?") == (None, set())
    assert parse_course_query("expand on the courses for CSE students")[0] is None
    code, tokens = parse_course_query("how many credits is CSL202?")
    assert code == "CSL202"


def test_data_structures_matches_csl202_before_csl606() -> None:
    matches = match_courses(CATALOGUE, "how many credits is data structures?")
    codes = [m.course.code for m in matches]
    assert "CSL202" in codes and "CSL606" in codes
    assert codes.index("CSL202") < codes.index("CSL606")
    # Ambiguity is surfaced, not hidden: MAL504 also exactly matches tokens.
    assert "MAL504" in codes


def test_advanced_data_structure_matches_csl606_first() -> None:
    matches = match_courses(CATALOGUE, "What is the credit of advanced data structure course?")
    assert matches and matches[0].course.code == "CSL606"


def test_code_question_matches_exactly() -> None:
    matches = match_courses(CATALOGUE, "credits of CSL251")
    assert matches[0].course.code == "CSL251"
    assert matches[0].score == 100.0


def test_no_match_for_unrelated_course_question() -> None:
    assert match_courses(CATALOGUE, "how many credits is quantum computing?") == [] or all(
        m.score < 80 for m in match_courses(CATALOGUE, "how many credits is quantum computing?")
    )


def test_course_source_content_and_credit_format() -> None:
    assert format_credits(4.0) == "4"
    assert format_credits(4.5) == "4.5"
    content = course_source_content(match_courses(CATALOGUE, "credits of CSL202")[0])
    assert content.startswith("[Courses of Study | CSL202 Data Structures, 4 Credits (2-1-2)]")
    assert "page 83" in content


@pytest.mark.asyncio
async def test_lookup_courses_fails_soft_without_dsn() -> None:
    assert await lookup_courses("how many credits is data structures?", dsn="") == []


def test_unsupported_numbers_flags_numbers_absent_from_cited_sources() -> None:
    cited = [
        SourceItem(
            id="S1",
            title="Courses of Study",
            page=83,
            url="https://example.test/x#page=83",
            snippet="",
            content="CSL202 Data Structures 4 Credits (2-1-2)",
        )
    ]
    assert unsupported_numbers("Data Structures is 4 credits [S1].", cited) == []
    assert unsupported_numbers("Data Structures is 3 credits [S1].", cited) == ["3"]


class _FakeTurnCtx:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []
        self.items: list = []

    def add_message(self, role=None, content=None, **kwargs) -> None:  # noqa: ANN001
        self.messages.append((role or "", content or ""))


def test_previous_user_text_joins_mid_sentence_fragments() -> None:
    ctx = _FakeTurnCtx()
    ctx.items = [
        llm.ChatMessage(role="user", content=["Can you tell me how many credits is the data"]),
        llm.ChatMessage(role="user", content=["course?"]),
        llm.ChatMessage(role="user", content=["And the data structures,"]),
    ]
    joined = _previous_user_text(ctx, "And the data structures,")
    # The "credits" wording from the first fragment survives into context.
    assert "credits" in joined and "course?" in joined


def test_record_cited_sources_records_provenance_not_retrieval() -> None:
    agent = CampusVoiceAgent(config=AgentConfig())
    agent.last_turn_sources = [
        SourceItem(
            id="S1",
            title="Courses of Study",
            page=92,
            url="https://example.test/x#page=92",
            snippet="",
            content="CSL606 Advance Data Structure and Algorithms 3 Credits",
        ),
        SourceItem(
            id="S2",
            title="Courses of Study",
            page=83,
            url="https://example.test/x#page=83",
            snippet="",
            content="CSL202 Data Structures 4 Credits",
        ),
    ]
    cleaned, cited, unverified, unsupported = agent.record_cited_sources(
        "CSL202 is 4 credits [S2]."
    )
    assert [s.id for s in cited] == ["S2"]
    assert unverified is False and unsupported == []
    assert agent.last_turn_cited_sources == cited

    _, cited2, unverified2, _ = agent.record_cited_sources("CSL202 is 9 credits.")
    assert cited2 == [] and unverified2 is True
    assert agent.last_turn_unverified is True


def _catalogue_source(sid: str, code: str, title: str, credits: float, ltp: str, page: int) -> SourceItem:
    from courses import CourseMatch

    match = CourseMatch(course=_row(code, title, credits, ltp, page), score=90.0)
    content = course_source_content(match)
    return SourceItem(
        id=sid,
        title="Courses of Study",
        page=page,
        url="https://example.test/x",
        snippet=content,
        content=content,
    )


def test_record_cited_sources_attaches_catalogue_by_quoted_code() -> None:
    # Live failure 19 Dec 2026: correct answers, zero [S#] markers, stored
    # unverified with no source card. Quoted codes must attach citations.
    agent = CampusVoiceAgent(config=AgentConfig())
    agent.last_turn_sources = [
        _catalogue_source("S1", "CSL202", "Data Structures", 4.0, "2-1-2", 83),
        _catalogue_source("S2", "MAL504", "Data Structure", 4.0, "2-1-2", 170),
        _catalogue_source("S3", "CSL606", "Advance Data Structure and Algorithms", 3.0, "3-0-0", 92),
    ]
    _, cited, unverified, unsupported = agent.record_cited_sources(
        "There are two courses called Data Structures. CSL202 Data Structures is 4 credits "
        "and requires CSL100. MAL504 Data Structure is also 4 credits and requires MAL400."
    )
    assert [s.id for s in cited] == ["S1", "S2"]  # CSL606 not mentioned -> not attached
    assert unverified is False
    # Prerequisite codes (CSL100/MAL400) are not in the catalogue rows, so
    # their numeric parts are legitimately unsupported provenance-wise.
    assert unsupported == ["100", "400"]


def test_record_cited_sources_ignores_non_catalogue_code_mentions() -> None:
    agent = CampusVoiceAgent(config=AgentConfig())
    chunk_source = SourceItem(
        id="S1",
        title="Courses of Study",
        page=83,
        url="https://example.test/x",
        snippet="",
        content="[Courses of Study | CSL202 Data Structures, 4 Credits (2-1-2)] Prerequisite(s): CSL100",
    )
    agent.last_turn_sources = [chunk_source]
    _, cited, unverified, _ = agent.record_cited_sources("CSL202 requires CSL100.")
    assert cited == [] and unverified is True


def test_record_cited_sources_keeps_model_markers_and_augments() -> None:
    agent = CampusVoiceAgent(config=AgentConfig())
    agent.last_turn_sources = [
        _catalogue_source("S1", "CSL202", "Data Structures", 4.0, "2-1-2", 83),
        _catalogue_source("S2", "MAL504", "Data Structure", 4.0, "2-1-2", 170),
    ]
    _, cited, unverified, _ = agent.record_cited_sources(
        "[S1] CSL202 is 4 credits. MAL504 is also 4 credits."
    )
    assert [s.id for s in cited] == ["S1", "S2"]
    assert unverified is False


def test_title_brackets_map_to_source_ids() -> None:
    # Live failure 19 Dec 2026: "[UG Manual] awards medals…" — correct
    # answer, zero valid markers, no source card. Title-brackets must map.
    from retrieval import normalize_title_citation_markers

    agent = CampusVoiceAgent(config=AgentConfig())
    agent.last_turn_sources = [
        SourceItem(id="S1", title="UG Manual", page=27, url="https://x/27", snippet="", content="Medals text."),
        SourceItem(
            id="S2",
            title="Students' Handbook (July 2023)",
            page=14,
            url="https://x/14",
            snippet="",
            content="Gold medal text.",
        ),
    ]
    reply = (
        "[UG Manual] IIT Bhilai awards medals to outstanding students. "
        "[Students' Handbook] The Director's Gold Medal goes to the best overall BTech student."
    )
    assert normalize_title_citation_markers(reply, agent.last_turn_sources) == (
        "[S1] IIT Bhilai awards medals to outstanding students. "
        "[S2] The Director's Gold Medal goes to the best overall BTech student."
    )
    _, cited, unverified, _ = agent.record_cited_sources(reply)
    assert [s.id for s in cited] == ["S1", "S2"]
    assert unverified is False
    # Unrelated brackets and digit-bearing brackets stay untouched.
    assert normalize_title_citation_markers("[Note] see [S1] and [page 3]", agent.last_turn_sources) == (
        "[Note] see [S1] and [page 3]"
    )


@pytest.mark.asyncio
async def test_source_question_uses_cited_not_retrieved(monkeypatch) -> None:
    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        raise AssertionError("source questions must not search")

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    # Retrieved but NOT cited on the previous turn.
    agent.last_turn_sources = [
        SourceItem(
            id="S1",
            title="UG Manual",
            page=15,
            url="https://example.test/m#page=15",
            snippet="",
            content="Leave policy text.",
        )
    ]
    agent.last_turn_cited_sources = []
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="What is the source of the answer?")
    )
    joined = " ".join(c for _, c in ctx.messages)
    assert "no cited document source" in joined
    assert "page 15" not in joined


@pytest.mark.asyncio
async def test_course_catalogue_injected_as_first_sources(monkeypatch) -> None:
    from courses import CourseMatch
    from retrieval import RetrievalResult

    chunk_source = SourceItem(
        id="S1",
        title="Courses of Study",
        page=92,
        url="https://example.test/x#page=92",
        snippet="",
        content="CSL606 chatter",
        cosine_similarity=0.9,
    )

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        return RetrievalResult(
            sources=[chunk_source], db_available=True, used_vector_search=True, elapsed_ms=1.0
        )

    match = CourseMatch(
        course=_row("CSL202", "Data Structures", 4.0, "2-1-2", 83), score=90.0
    )

    async def fake_lookup(text, **kwargs):  # noqa: ANN001
        return [match]

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    monkeypatch.setattr("pipeline.lookup_courses", fake_lookup)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx,
        SimpleNamespace(text_content="How many credits is data structures?"),
    )
    assert agent.last_turn_sources[0].id == "S1"
    assert "CSL202" in agent.last_turn_sources[0].content
    assert agent.last_turn_sources[1].id == "S2"  # chunk renumbered after catalogue
    joined = " ".join(c for _, c in ctx.messages)
    assert "Exact-match rule" in joined
    assert "no markdown" in joined


@pytest.mark.asyncio
async def test_weak_result_triggers_rewrite_and_keeps_better_retry(monkeypatch) -> None:
    from retrieval import RetrievalResult

    def _src(content: str, cos: float) -> SourceItem:
        return SourceItem(
            id="S1",
            title="UG Manual",
            page=22,
            url="https://example.test/m#page=22",
            snippet="",
            content=content,
            cosine_similarity=cos,
        )

    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        if len(calls) == 1:
            return RetrievalResult(
                sources=[_src("unrelated weak hit", 0.30)],
                db_available=True,
                used_vector_search=True,
                elapsed_ms=1.0,
            )
        return RetrievalResult(
            sources=[_src("minimum cgpa text", 0.91)],
            db_available=True,
            used_vector_search=True,
            elapsed_ms=1.0,
        )

    class _FakeRewrite:
        def chat(self, *, chat_ctx=None, **kwargs):  # noqa: ANN001
            async def _gen():
                yield llm.ChatChunk(
                    id="1",
                    delta=llm.ChoiceDelta(
                        content='"What is the minimum CGPA required for a BTech degree?"'
                    ),
                )

            return _gen()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    agent._get_rewrite_llm = lambda: _FakeRewrite()  # type: ignore[method-assign]
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="minimum cgpa required?")
    )
    assert len(calls) == 2
    assert "minimum cgpa text" in agent.last_turn_sources[0].content
    assert "most likely asked" in " ".join(c for _, c in ctx.messages)
