"""Fixes from live testing on Dec 26: named weekdays and "day after"."""
import os
import tempfile
from datetime import date

import pytest

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from app import agent  # noqa: E402
from app.replies import T  # noqa: E402


@pytest.fixture(autouse=True)
def saturday(monkeypatch):
    # the live test ran on Saturday 26 Dec 2026 (IST)
    monkeypatch.setattr(agent, "_today", lambda: date(2026, 12, 26))


def conv(state="started", outcome=None, language="en"):
    return {"reason": "CUSTOMER_NOT_REACHABLE", "state": state, "outcome": outcome or {}, "language": language}


def test_monday_evening_is_understood():
    _, state, outcome, _ = agent.step(conv(), "can you come on monday in the evening")
    assert state == "confirming"
    assert outcome["date"] == "2026-12-28" and outcome["slot"] == "evening"


@pytest.mark.parametrize("text", ["day after", "Day after", "DAYAFTER", "the day after please"])
def test_day_after_means_two_days(text):
    _, _, outcome, _ = agent.step(conv(), text + " evening")
    assert outcome["day_offset"] == 2 and outcome["date"] == "2026-12-28"


def test_day_outside_window_gets_a_clear_reply():
    replies, state, outcome, _ = agent.step(conv(), "thursday morning")  # 5 days away
    assert replies[0] in T["day_out_of_range"].values()
    assert state == "collecting" and outcome.get("slot") == "morning" and not outcome.get("date")


def test_sunday_is_refused():
    replies, *_ = agent.step(conv(), "sunday evening")
    assert replies[0] in T["day_out_of_range"].values()


def test_hindi_and_tamil_weekdays():
    _, _, o1, _ = agent.step(conv(), "सोमवार को शाम")
    _, _, o2, _ = agent.step(conv(), "திங்கள்கிழமை மாலை")
    assert o1["date"] == o2["date"] == "2026-12-28"


def test_live_transcript_replay():
    """Shezy's live chat on Dec 26: every step now moves forward."""
    c = conv()
    _, c["state"], c["outcome"], _ = agent.step(c, "can you come on monday in the evening")
    assert c["state"] == "confirming"
    _, c["state"], c["outcome"], _ = agent.step(c, "no")
    assert c["state"] == "collecting"
    _, c["state"], c["outcome"], _ = agent.step(c, "day after")
    assert c["state"] == "collecting" and c["outcome"]["date"] == "2026-12-28"
    replies, c["state"], c["outcome"], _ = agent.step(c, "evening")
    assert c["state"] == "confirming" and c["outcome"]["slot"] == "evening"
    _, state, _, action = agent.step(c, "yes")
    assert state == "resolved" and action == "reattempt"
