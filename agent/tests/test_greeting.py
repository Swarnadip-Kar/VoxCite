from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import GREETING_INSTRUCTIONS, GROUNDED_VOICE_INSTRUCTIONS


def test_greeting_asks_for_citation_claim_and_topics() -> None:
    g = GREETING_INSTRUCTIONS.lower()
    assert "cite sources for every factual answer" in g
    # Scope must match the six indexed documents — no broader promises.
    assert "ug manual" in g and "courses of study" in g
    assert "2026-27" in g and "ccps" in g
    assert "never claim to know anything beyond" in g
    assert "unofficial" in g and "do not use the word" in g  # only as a prohibition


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
