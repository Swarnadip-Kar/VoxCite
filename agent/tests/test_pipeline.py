from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from livekit.agents import inference

from pipeline import (
    GROUNDED_VOICE_INSTRUCTIONS,
    AgentConfig,
    CampusVoiceAgent,
    build_turn_handling,
)


def test_agent_config_defaults(monkeypatch) -> None:
    for key in (
        "LIVEKIT_AGENT_NAME",
        "STT_MODEL",
        "STT_LANGUAGE",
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
    assert cfg.tts_model == "aura-2-thalia-en"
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


def test_starter_agent_instructions_grounding_guard() -> None:
    agent = CampusVoiceAgent()
    assert "unofficial" in agent.instructions.lower()
    assert "three short sentences" in agent.instructions.lower()
    assert "do not guess" in agent.instructions.lower()
    assert "http" not in GROUNDED_VOICE_INSTRUCTIONS.lower()
