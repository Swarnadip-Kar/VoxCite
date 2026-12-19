from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from retrieval import expand_search_synonyms, normalize_stt_confusions


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        # Live-transcript misses
        ("Can you tell me about the leaf policy of IIT Bhilai?", "Can you tell me about the leave policy of IIT Bhilai?"),
        ("I think there is a data structure credit score for UGBTEC students", "I think there is a data structure credits for UG BTech students"),
        ("Expand on the courses for the UG b tech student in CSC department", "Expand on the courses for the UG BTech student in CSE department"),
        ("how many credit scores is data structures?", "how many credits is data structures?"),
        # Variants
        ("rules for ug btec students", "rules for UG BTech students"),
        ("U.G. B.Tech curriculum", "UG BTech curriculum"),
        ("NCSC curriculum", "CSE curriculum"),
        ("leaf rules during exams", "leave rules during exams"),
        ("credit points for a mooc", "credits for a mooc"),
    ],
)
def test_confusions_are_repaired(heard: str, expected: str) -> None:
    assert normalize_stt_confusions(heard) == expected


@pytest.mark.parametrize(
    "text",
    [
        "a green leaf fell",  # "leaf" without a leave-policy context stays
        "hostel mess menu",
        "How many credits is CSE data structures?",  # already correct
        "when is the puja vacation",
        "what is the use case for CSE electives",
        "UG manual rules for BTech",
    ],
)
def test_correct_text_is_left_alone(text: str) -> None:
    assert normalize_stt_confusions(text) == text


def test_bare_score_pulls_in_credit_terms_but_grade_scores_do_not() -> None:
    assert "credits course" in expand_search_synonyms("data structure score for btech")
    assert "credits course" not in expand_search_synonyms("minimum cgpa score for btech")
    assert "credits course" not in expand_search_synonyms("what is the exam score cutoff")
    assert expand_search_synonyms("hostel mess menu") == "hostel mess menu"
