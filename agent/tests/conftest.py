from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _no_live_course_lookup(monkeypatch):
    """Pipeline tests stub retrieval; the catalogue lookup must not hit a DB.

    Tests that exercise catalogue injection monkeypatch
    `pipeline.lookup_courses` themselves, overriding this stub.
    """

    async def _empty(text, **kwargs):  # noqa: ANN001
        return []

    monkeypatch.setattr("pipeline.lookup_courses", _empty, raising=False)
