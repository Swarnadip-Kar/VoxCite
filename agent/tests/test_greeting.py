from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import GROUNDED_VOICE_INSTRUCTIONS, CampusVoiceAgent, greeting_text


def test_scripted_greeting_states_bounded_scope() -> None:
    g = greeting_text("")
    low = g.lower()
    # Scope must match the six indexed documents — no broader promises.
    assert "ug manual" in low and "courses of study" in low
    assert "2026-27" in g and "ccps page" in low
    assert "cite a source" in low
    assert "placement statistics" not in low and "packages" not in low
    assert "unofficial" not in low


def test_scripted_greeting_language_variants_and_fallback() -> None:
    hindi = greeting_text("Hindi")
    assert hindi != greeting_text("")
    assert "नमस्ते" in hindi and "CCPS" in hindi
    for label in ("Bengali", "Tamil", "Telugu", "Marathi"):
        text = greeting_text(label)
        assert text != greeting_text(""), label
        assert "CCPS" in text, label
    assert greeting_text("Klingon") == greeting_text("")  # unknown label: English


def test_on_enter_uses_scripted_say_not_llm_generation() -> None:
    src = inspect.getsource(CampusVoiceAgent.on_enter)
    assert "session.say" in src and "greeting_text" in src
    assert "generate_reply" not in src


def test_prompt_allows_non_bhilai_questions() -> None:
    p = GROUNDED_VOICE_INSTRUCTIONS.lower()
    assert "not only iit bhilai" in p
    assert "always asking" not in p
    assert "unofficial" not in p


def test_prompt_states_bounded_document_scope() -> None:
    p = GROUNDED_VOICE_INSTRUCTIONS.lower()
    assert "students' handbook july 2023" in p
    assert "up to 2022-23 winter" in p
    assert "2023 batch onwards" in p
    assert "no placement statistics" in p
    assert "never claim wider coverage" in p
    assert "your documents cover iit bhilai's ug manual" not in p  # old overbroad sentence
