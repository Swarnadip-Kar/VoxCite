from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import GREETING_INSTRUCTIONS, GROUNDED_VOICE_INSTRUCTIONS


def test_greeting_asks_for_citation_claim_and_topics() -> None:
    g = GREETING_INSTRUCTIONS.lower()
    assert "cite sources for every factual answer" in g
    assert "academic calendar" in g and "placements" in g
    assert "unofficial" in g and "do not use the word" in g  # only as a prohibition


def test_prompt_allows_non_bhilai_questions() -> None:
    p = GROUNDED_VOICE_INSTRUCTIONS.lower()
    assert "not only iit bhilai" in p
    assert "always asking" not in p
    assert "unofficial" not in p
