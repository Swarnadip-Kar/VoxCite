from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from livekit.agents import inference, llm

from db import ActiveAgentVersion
from retrieval import (
    RetrievalResult,
    SourceItem,
    expand_search_synonyms,
    is_followup_cue,
    is_source_question,
)
from livekit.plugins import deepgram
from pipeline import (
    GROUNDED_VOICE_INSTRUCTIONS,
    AgentConfig,
    CampusVoiceAgent,
    build_stt,
    _shares_enough_tokens,
    build_tts,
    detect_reply_language,
    filler_phrase,
    build_turn_handling,
    rewrite_garbled_query,
    stt_settings_for_choice,
)


def test_agent_config_defaults(monkeypatch) -> None:
    for key in (
        "LIVEKIT_AGENT_NAME",
        "STT_MODEL",
        "STT_LANGUAGE",
        "STT_KEYTERMS",
        "STT_LANGUAGE_HINTS",
        "TTS_MODEL",
        "LLM_PRIMARY",
        "LLM_FALLBACK",
        "LLM_REASONING_EFFORT",
        "TURN_DETECTOR_VERSION",
        "MAX_SESSION_SECONDS",
        "IDLE_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = AgentConfig.from_env()
    assert cfg.agent_name == "campus-agent"
    assert cfg.stt_model == "nova-3"
    assert cfg.stt_language == "multi"
    assert cfg.tts_model == "flux-rohan-en"
    assert cfg.llm_primary == "openai/gpt-oss-20b"
    assert cfg.llm_fallback == "openai/gpt-oss-120b"
    assert cfg.llm_reasoning_effort == "low"
    assert cfg.max_session_seconds == 300
    assert cfg.idle_timeout_seconds == 60


def test_agent_config_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("LIVEKIT_AGENT_NAME", "custom-agent")
    monkeypatch.setenv("LLM_PRIMARY", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "invalid-value")
    monkeypatch.setenv("MAX_SESSION_SECONDS", "180")

    cfg = AgentConfig.from_env()
    assert cfg.agent_name == "custom-agent"
    assert cfg.llm_primary == "openai/gpt-oss-20b"
    assert cfg.llm_reasoning_effort == "low"
    assert cfg.max_session_seconds == 180


def test_turn_handling_disables_preemptive_and_enables_barge_in() -> None:
    cfg = AgentConfig()
    opts = build_turn_handling(cfg)

    assert isinstance(opts["turn_detection"], inference.TurnDetector)
    assert opts["preemptive_generation"] == {"enabled": False}
    assert opts["interruption"]["enabled"] is True
    assert opts["interruption"]["mode"] == "vad"
    assert opts["interruption"]["resume_false_interruption"] is True
    assert opts["interruption"]["false_interruption_timeout"] == 1.5
    assert opts["interruption"]["min_duration"] == 0.35
    assert cfg.aec_warmup_seconds == 0.0
    # Dynamic endpointing adapts to the speaker's pause habits (fewer splits).
    assert opts["endpointing"]["mode"] == "dynamic"
    assert opts["endpointing"]["min_delay"] == cfg.endpoint_min_delay
    assert opts["endpointing"]["max_delay"] == cfg.endpoint_max_delay


def test_language_hints_env_parsing(monkeypatch) -> None:
    monkeypatch.delenv("STT_LANGUAGE_HINTS", raising=False)
    assert AgentConfig.from_env().stt_language_hints == ("en-IN", "hi")

    monkeypatch.setenv("STT_LANGUAGE_HINTS", "")
    assert AgentConfig.from_env().stt_language_hints == ()

    monkeypatch.setenv("STT_LANGUAGE_HINTS", "en-IN, hi")
    assert AgentConfig.from_env().stt_language_hints == ("en-IN", "hi")


def test_language_hints_db_override() -> None:
    version = ActiveAgentVersion(
        agent_version_id="v1",
        system_prompt="p",
        model_config={"stt_language_hints": ["en"]},
        tool_config={},
        retrieval_config={},
    )
    assert AgentConfig().with_agent_version(version).stt_language_hints == ("en",)


def test_build_stt_applies_indian_english_tuning(monkeypatch) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dummy-for-test")
    opts = build_stt(AgentConfig())._opts  # plugin stores resolved STT options here
    assert opts.smart_format is True
    assert opts.filler_words is False
    assert opts.language_hint == ["en-IN", "hi"]
    assert "Bhilai" in opts.keyterm
    assert "add drop" in opts.keyterm


def test_build_stt_omits_hints_for_pinned_language(monkeypatch) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dummy-for-test")
    opts = build_stt(AgentConfig(stt_language="en-IN"))._opts
    assert not opts.language_hint


def test_stt_language_choices() -> None:
    assert stt_settings_for_choice("auto") == ("multi", ("en-IN", "hi"), None, "")
    assert stt_settings_for_choice("en-IN") == ("en-IN", (), None, "")
    assert stt_settings_for_choice("hi") == ("hi", (), "flux-arjun-hi", "Hindi")
    assert stt_settings_for_choice("bn") == ("bn", (), "flux-mamun-bn", "Bengali")
    assert stt_settings_for_choice("xx") is None
    assert stt_settings_for_choice(None) is None
    assert stt_settings_for_choice(123) is None


def test_build_tts_selects_plugin_by_model_prefix(monkeypatch) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dummy-for-test")
    assert isinstance(build_tts(AgentConfig()), deepgram.TTSv2)
    assert isinstance(build_tts(AgentConfig(tts_model="aura-2-thalia-en")), deepgram.TTS)


def test_default_keyterms_include_department_acronyms() -> None:
    assert "CSE" in AgentConfig().stt_keyterms
    assert "ECE" in AgentConfig().stt_keyterms


def test_prompt_handles_garbled_sentences() -> None:
    p = GROUNDED_VOICE_INSTRUCTIONS.lower()
    assert "ask one short question asking the user to repeat it" in p
    assert "indian-accented english" in p
    assert "do not invent a number" in p


@pytest.mark.asyncio
async def test_auto_mirror_follows_last_turn_language(monkeypatch) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dummy-for-test")

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="क्या तुम मुझे हिंदी में जवाब दे सकते हो?")
    )
    assert agent._config.reply_language == "Hindi"
    assert agent._config.tts_model == "flux-arjun-hi"

    # Next turn in English: reply language + voice flip back to the base English voice.
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="Can you answer this in English please")
    )
    assert agent._config.reply_language == ""
    assert agent._config.tts_model == "flux-rohan-en"


@pytest.mark.asyncio
async def test_embed_session_reused_within_loop() -> None:
    from retrieval import _get_embed_session

    first = _get_embed_session()
    assert _get_embed_session() is first
    await first.close()


def test_starter_agent_instructions_grounding_guard() -> None:
    agent = CampusVoiceAgent()
    assert "iit bhilai" in agent.instructions.lower()
    assert "three short sentences" in agent.instructions.lower()
    assert "do not guess" in agent.instructions.lower()
    assert "http" not in GROUNDED_VOICE_INSTRUCTIONS.lower()


class _FakeRewriteLLM:
    def __init__(self, text: str = "", *, raises: bool = False) -> None:
        self._text = text
        self._raises = raises
        self.calls = 0

    def chat(self, *, chat_ctx=None, **kwargs):  # noqa: ANN001 - fake, mirrors llm.LLM.chat
        self.calls += 1

        async def _gen():
            if self._raises:
                raise RuntimeError("boom")
            yield llm.ChatChunk(id="1", delta=llm.ChoiceDelta(content=self._text))

        return _gen()


class _FakeTurnCtx:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []
        self.items: list = []  # mirrors llm.ChatContext.items

    def add_message(self, role=None, content=None, **kwargs) -> None:  # noqa: ANN001
        self.messages.append((role or "", content or ""))


def _source() -> SourceItem:
    return SourceItem(
        id="S1",
        title="UG Manual",
        page=15,
        url="https://example.test/manual#page=15",
        snippet="leave policy",
        content="Leave policy text.",
    )


def _empty_result() -> RetrievalResult:
    return RetrievalResult(sources=[], db_available=True, used_vector_search=False, elapsed_ms=1.0)


def _found_result() -> RetrievalResult:
    return RetrievalResult(
        sources=[_source()], db_available=True, used_vector_search=True, elapsed_ms=2.0
    )


@pytest.mark.asyncio
async def test_rewrite_garbled_query_cleans_and_handles_failure() -> None:
    fake = _FakeRewriteLLM('"What is the leave policy for CSE students?"\n')
    assert await rewrite_garbled_query("NCSE department leave policy", fake) == (
        "What is the leave policy for CSE students?"
    )
    assert await rewrite_garbled_query("anything here", _FakeRewriteLLM(raises=True)) is None


def test_shares_enough_tokens_guard() -> None:
    assert _shares_enough_tokens(
        "I am a fourth year NCSC department student",
        "I am a fourth year CSE department student in IIT Bhilai.",
    )
    assert _shares_enough_tokens(
        "what is the ad drop window for courses", "What is the add/drop window for courses?"
    )
    assert _shares_enough_tokens(
        "Course add ya drop karne ka time kitne din ka hota hai?",
        "How many days is the add/drop window for courses?",
    )
    assert not _shares_enough_tokens(
        "tera is a bad manner", "What is the minimum CGPA required for a BTech degree?"
    )


@pytest.mark.asyncio
async def test_garbled_query_retry_recovers_sources(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _empty_result() if len(calls) == 1 else _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    agent._get_rewrite_llm = lambda: _FakeRewriteLLM(  # type: ignore[method-assign]
        "What is the leave policy for CSE students?"
    )
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="what is NCSE department leave policy")
    )

    assert len(calls) == 2
    assert agent.last_turn_sources
    assert f"most likely asked" in " ".join(c for _, c in ctx.messages)


@pytest.mark.asyncio
async def test_no_rewrite_when_first_retrieval_succeeds(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    rewrite_fake = _FakeRewriteLLM("unused rewrite")
    agent = CampusVoiceAgent(config=AgentConfig())
    agent._get_rewrite_llm = lambda: rewrite_fake  # type: ignore[method-assign]
    await agent.on_user_turn_completed(
        _FakeTurnCtx(), SimpleNamespace(text_content="what is the leave policy")
    )

    assert len(calls) == 1
    assert rewrite_fake.calls == 0


@pytest.mark.asyncio
async def test_no_retry_when_rewrite_unchanged(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _empty_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    agent._get_rewrite_llm = lambda: _FakeRewriteLLM(  # type: ignore[method-assign]
        "what is the leave policy"
    )
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="what is the leave policy")
    )

    assert len(calls) == 1
    assert not agent.last_turn_sources


def test_expand_search_synonyms_for_holiday_terms() -> None:
    # Reported live miss: "Puja vacation" appears nowhere in the corpus; the
    # calendar says Dussehra/Vijaya Dashmi within the Mid-Semester break.
    expanded = expand_search_synonyms("when is puja vacation starting for 2026-27")
    assert "puja vacation" in expanded  # original words preserved for FTS/vector
    assert "dussehra" in expanded and "vijaya dashami" in expanded
    assert "mid-semester break" in expanded
    assert "intra-semester" not in expanded  # festival query must not pull UG Manual terminology
    assert "deepavali" in expand_search_synonyms("diwali 2026 date")
    assert expand_search_synonyms("hostel mess menu") == "hostel mess menu"
    assert "eligible for the award of btech degree" in expand_search_synonyms("minimum cgpa for btech")
    # Terminology miss (eval q52): bare "vacations" must pull in the official
    # calendar/manual terms so the answering chunk outranks per-holiday chunks.
    expanded = expand_search_synonyms("what are the vacations called in the 2026-27 academic calendar?")
    assert "mid-semester break" in expanded and "inter-semester vacation" in expanded
    this_year = expand_search_synonyms("dates for holidays this year?")
    assert "institute holidays complete list" in this_year
    assert str(__import__("datetime").datetime.now().year) in this_year
    assert "absence from institute" in expand_search_synonyms("leave policy")


def test_source_question_and_followup_cue_detectors() -> None:
    # Verbatim from the reported live transcript.
    assert is_source_question("What is the source of the answer?")
    assert is_source_question("Which document is that from?")
    assert is_source_question("Where did you get that?")
    assert is_source_question("Show me the sources")
    assert not is_source_question("Tell me the leave policy")
    assert not is_source_question("What I wanted to know is for a UG BTech student.")
    assert not is_source_question("Which handbook applies to my batch?")

    assert is_followup_cue("What I wanted to know is for a UG BTech student.")
    assert is_followup_cue("And for the second semester?")
    assert is_followup_cue("What about PG students?")
    assert not is_followup_cue("What is the minimum CGPA required?")
    assert not is_followup_cue("Tell me about the hostel mess menu")


@pytest.mark.asyncio
async def test_source_question_uses_previous_turn_sources(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    agent.last_turn_cited_sources = [_source()]  # previous turn's cited source (UG Manual p15)
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="What is the source of the answer?")
    )

    assert calls == []  # answered from previous turn, no new lookup
    joined = " ".join(c for _, c in ctx.messages)
    assert "UG Manual" in joined and "page 15" in joined
    assert agent.last_turn_sources == []  # reset; client already has the sources


@pytest.mark.asyncio
async def test_source_question_without_previous_sources(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="What is the source of the answer?")
    )

    assert calls == []
    assert "no cited document source" in " ".join(c for _, c in ctx.messages)


@pytest.mark.asyncio
async def test_followup_contextual_retry_recovers(monkeypatch) -> None:
    # Reported transcript: standalone clarification fails retrieval when the
    # <=4-token prepend does not apply (this turn has 11 tokens).
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _empty_result() if len(calls) == 1 else _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    current = "What I wanted to know is for a UG BTech student."
    agent._get_rewrite_llm = lambda: _FakeRewriteLLM(current)  # type: ignore[method-assign]
    ctx = _FakeTurnCtx()
    ctx.items = [
        llm.ChatMessage(role="user", content=["Tell me the leave policy of IIT Bhilai."]),
        llm.ChatMessage(role="user", content=[current]),
    ]
    await agent.on_user_turn_completed(ctx, SimpleNamespace(text_content=current))

    assert len(calls) == 2
    assert "leave policy" in calls[1].lower() and "UG BTech" in calls[1]
    assert agent.last_turn_sources
    assert "follows up the previous question" in " ".join(c for _, c in ctx.messages)


@pytest.mark.asyncio
async def test_no_contextual_retry_without_followup_cue(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _empty_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    current = "What is the hostel mess fee?"
    agent._get_rewrite_llm = lambda: _FakeRewriteLLM(current)  # type: ignore[method-assign]
    ctx = _FakeTurnCtx()
    ctx.items = [
        llm.ChatMessage(role="user", content=["Tell me the leave policy of IIT Bhilai."]),
        llm.ChatMessage(role="user", content=[current]),
    ]
    await agent.on_user_turn_completed(ctx, SimpleNamespace(text_content=current))

    assert len(calls) == 1  # unrelated new question: refusal path, no retry into old topic
    assert not agent.last_turn_sources


def test_detect_reply_language_by_script() -> None:
    assert detect_reply_language("क्या तुम मुझे हिंदी में जवाब दे सकते हो?") == (
        "Hindi",
        "flux-arjun-hi",
    )
    assert detect_reply_language("আমার পনেরো দিনের বেশি ছুটি লাগবে") == (
        "Bengali",
        "flux-mamun-bn",
    )
    assert detect_reply_language("what is the leave policy") is None
    assert detect_reply_language("leave policy kya hai") is None  # roman Hinglish stays English voice
    assert detect_reply_language("ok है") is None  # only 2 script codepoints, below threshold


def test_filler_phrase_localized() -> None:
    assert filler_phrase("Hindi") == "एक क्षण दीजिए।"
    assert filler_phrase("Bengali") == "এক মুহূর্ত।"
    assert filler_phrase("") == "One moment."
    assert filler_phrase("Klingon") == "One moment."


@pytest.mark.asyncio
async def test_auto_mode_mirrors_reply_language_and_tts(monkeypatch) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dummy-for-test")

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="क्या तुम मुझे हिंदी में जवाब दे सकते हो?")
    )

    assert agent._config.reply_language == "Hindi"
    assert agent._config.tts_model == "flux-arjun-hi"
    assert type(agent.tts).__name__ == "TTSv2"
    assert any(
        "Reply entirely in casual, everyday Hindi" in content for _, content in ctx.messages
    )


@pytest.mark.asyncio
async def test_explicit_choice_not_overridden_by_mirror(monkeypatch) -> None:
    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig(reply_language="Bengali"))
    await agent.on_user_turn_completed(
        _FakeTurnCtx(),
        SimpleNamespace(text_content="क्या तुम मुझे हिंदी में जवाब दे सकते हो?"),
    )

    assert agent._config.reply_language == "Bengali"


@pytest.mark.asyncio
async def test_reply_language_instruction_injected(monkeypatch) -> None:
    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig(reply_language="Hindi"))
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="leave policy kya hai")
    )

    assert any(
        "Reply entirely in casual, everyday Hindi" in content for _, content in ctx.messages
    )


@pytest.mark.asyncio
async def test_short_followup_expands_search_with_previous_question(monkeypatch) -> None:
    captured: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        captured.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="What is the placement policy of IIT Bhilai?")
    ctx.add_message(role="user", content="That's what")
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="That's what")
    )

    assert captured and captured[0].startswith("What is the placement policy")
    assert "That's what" in captured[0]


@pytest.mark.asyncio
async def test_meta_request_skips_retrieval(monkeypatch) -> None:
    captured: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        captured.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = _FakeTurnCtx()
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="Spell Bhilai once for me")
    )

    assert captured == []
    assert any(role == "system" for role, _ in ctx.messages)


@pytest.mark.asyncio
async def test_hallucinated_rewrite_is_not_retried(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        calls.append(query)
        return _empty_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    agent._get_rewrite_llm = lambda: _FakeRewriteLLM(  # type: ignore[method-assign]
        "What is the minimum CGPA required for a BTech degree?"
    )
    await agent.on_user_turn_completed(
        _FakeTurnCtx(), SimpleNamespace(text_content="tera is a bad manner")
    )

    assert len(calls) == 1  # hallucinated rewrite rejected by token-overlap guard
    assert not agent.last_turn_sources


@pytest.mark.asyncio
async def test_split_fragment_followup_expands_search(monkeypatch) -> None:
    captured: list[str] = []

    async def fake_retrieve(query, **kwargs):  # noqa: ANN001
        captured.append(query)
        return _found_result()

    monkeypatch.setattr("pipeline.retrieve_sources", fake_retrieve)
    agent = CampusVoiceAgent(config=AgentConfig())
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="So what are the")
    ctx.add_message(role="user", content="dates for holidays this year?")
    await agent.on_user_turn_completed(
        ctx, SimpleNamespace(text_content="dates for holidays this year?")
    )

    assert captured and captured[0] == "So what are the dates for holidays this year"


def test_format_sources_block_surfaces_applicability_and_year() -> None:
    from retrieval import format_sources_block

    block = format_sources_block(
        [
            SourceItem(
                id="S1",
                title="Students' Handbook (July 2023)",
                page=14,
                url="https://example.test/hb#page=14",
                snippet="Leave",
                content="Leave rules",
                applies_to="up to 2022-23 Winter",
                academic_year="2023-24",
            )
        ]
    )
    assert "applies to: up to 2022-23 Winter" in block
    assert "2023-24" in block
    assert "page 14" in block


def test_build_llm_adds_gemini_fallback_when_google_key_present(monkeypatch) -> None:
    from pipeline import build_llm

    monkeypatch.setenv("GROQ_API_KEY", "dummy-groq")
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy-google")
    monkeypatch.setenv("LLM_GEMINI_FALLBACK", "gemini-flash-lite-latest")
    adapter = build_llm(AgentConfig())
    assert isinstance(adapter, llm.FallbackAdapter)
    assert len(adapter._llm_instances) == 3
