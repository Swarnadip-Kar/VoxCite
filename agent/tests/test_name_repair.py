from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from retrieval import (
    is_meta_request,
    is_smalltalk,
    normalize_institute_name,
    strip_institute_for_search,
)


@pytest.mark.parametrize(
    "heard",
    ["IIT Blue Eye", "IIT Vilay", "IIT Bilai", "IIT bhilay", "I I T Bhai Lai", "IIT Billy", "IIT Bhilai", "IIT BLI"],
)
def test_garbled_bhilai_is_repaired(heard: str) -> None:
    out = normalize_institute_name(f"leave policy of {heard}?")
    assert "IIT Bhilai" in out


@pytest.mark.parametrize("text", ["IIT Delhi hostel rules", "IIT Bombay fees", "IIT is a good place", "IIT while here"])
def test_other_iits_and_plain_text_untouched(text: str) -> None:
    assert normalize_institute_name(text) == text


def test_two_word_alias_does_not_eat_next_word() -> None:
    assert normalize_institute_name("IIT Blue Eye leave policy") == "IIT Bhilai leave policy"


def test_search_query_drops_institute_name() -> None:
    q = normalize_institute_name("Can you explain me the leave policy of IIT Blue Eye?")
    assert strip_institute_for_search(q) == "Can you explain me the leave policy"


@pytest.mark.parametrize("text", ["Hello", "hi there", "Thanks!", "okay", "bye"])
def test_smalltalk(text: str) -> None:
    assert is_smalltalk(text)


@pytest.mark.parametrize("text", ["How many IITs are there?", "leave policy", "what is the attendance rule"])
def test_real_questions_are_not_smalltalk(text: str) -> None:
    assert not is_smalltalk(text)


@pytest.mark.parametrize(
    "text",
    [
        "spell Bhilai",
        "Spell Milai once for me",
        "how do you pronounce CGPA",
        "say a sentence with the word Bhilai",
        "repeat after me",
    ],
)
def test_meta_requests(text: str) -> None:
    assert is_meta_request(text)


@pytest.mark.parametrize(
    "text", ["what is the leave policy", "spellbound by the rules", "say hello to the office"]
)
def test_real_questions_are_not_meta(text: str) -> None:
    assert not is_meta_request(text)
