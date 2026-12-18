from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from livekit.agents import inference

from db import ActiveAgentVersion
from livekit.plugins import deepgram
from pipeline import (
    GROUNDED_VOICE_INSTRUCTIONS,
    AgentConfig,
    CampusVoiceAgent,
    build_stt,
    build_tts,
    build_turn_handling,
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
    assert cfg.llm_primary == "openai/gpt-oss-120b"
    assert cfg.llm_fallback == "openai/gpt-oss-20b"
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
    assert stt_settings_for_choice("auto") == ("multi", ("en-IN", "hi"))
    assert stt_settings_for_choice("en-IN") == ("en-IN", ())
    assert stt_settings_for_choice("hi") == ("hi", ())
    assert stt_settings_for_choice("bn") == ("bn", ())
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


def test_starter_agent_instructions_grounding_guard() -> None:
    agent = CampusVoiceAgent()
    assert "iit bhilai" in agent.instructions.lower()
    assert "three short sentences" in agent.instructions.lower()
    assert "do not guess" in agent.instructions.lower()
    assert "http" not in GROUNDED_VOICE_INSTRUCTIONS.lower()
