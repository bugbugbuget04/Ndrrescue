"""Tests for the Dec 26 part: per-brand settings (G2)."""
import json
import os
import tempfile
import time

import pytest

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from app import agent, brands, main  # noqa: E402
from app.replies import T  # noqa: E402
from app.store import Store  # noqa: E402

TEST_CONFIG = {"default": {"allow_prepaid": True, "reminder_after_min": None},
               "brands": {"NoPrepaidCo": {"allow_prepaid": False}, "FastCo": {"reminder_after_min": 30}}}


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setattr(brands, "CONFIG", TEST_CONFIG)


def conv(brand="", reason="COD_NOT_READY"):
    return {"reason": reason, "state": "started", "outcome": {}, "language": "en", "brand": brand}


def test_settings_merge_default_and_brand(config):
    assert brands.settings("NoPrepaidCo") == {"allow_prepaid": False, "reminder_after_min": None, "name": "NoPrepaidCo"}
    assert brands.settings("Unknown")["allow_prepaid"] is True


def test_shipped_brands_file_is_valid():
    cfg = brands.load()
    assert "default" in cfg and isinstance(cfg["brands"], dict)


def test_broken_file_falls_back_to_defaults(tmp_path):
    bad = tmp_path / "brands.json"
    bad.write_text("{not json", encoding="utf-8")
    assert brands.load(str(bad)) == {"default": {}, "brands": {}}


def test_brand_name_in_greeting_in_all_languages():
    for lang in ("en", "hinglish", "hi", "ta"):
        for reason in ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "COD_NOT_READY"):
            assert "Wakefit" in agent.greeting(reason, "Kavya", lang, "Wakefit"), (lang, reason)
    assert agent.greeting("COD_NOT_READY", "Kavya", "en") == agent.greeting("COD_NOT_READY", "Kavya", "en", "")


def test_prepaid_not_offered_when_brand_disallows_it(config):
    replies, state, outcome, action = agent.step(conv("NoPrepaidCo"), "can I pay online with UPI?")
    assert replies[0] == T["no_prepaid"]["en"].format(brand="NoPrepaidCo")
    assert state == "collecting" and outcome.get("action") != "prepaid" and action is None
    _, state, outcome, _ = agent.step(conv("OtherCo"), "can I pay online with UPI?")
    assert state == "confirming" and outcome == {"action": "prepaid"}


def test_reminder_waits_follow_the_brand(config, monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "brand.db"))
    monkeypatch.setattr(main, "store", s)
    monkeypatch.setattr(main, "REMINDER_AFTER_MIN", 120.0)
    fast = s.new_conversation("B1", "CUSTOMER_NOT_REACHABLE", "en", brand="FastCo")
    normal = s.new_conversation("B2", "CUSTOMER_NOT_REACHABLE", "en", brand="OtherCo")
    for cid in (fast, normal):
        s.add_message(cid, "agent", "greeting")
    out = main.run_reminders(now=time.time() + 45 * 60)  # 45 minutes later
    assert out["reminded"] == [fast]  # FastCo waits 30 minutes, others 120


def test_brand_is_stored_and_filterable(config, monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "brand2.db"))
    monkeypatch.setattr(main, "store", s)
    monkeypatch.setenv("OPS_PASSWORD", "x")
    s.new_conversation("B3", "ADDRESS_ISSUE", "en", brand="FastCo")
    s.new_conversation("B4", "ADDRESS_ISSUE", "en", brand="OtherCo")
    rows = main.ops_list(brand="FastCo", user="ops")["conversations"]
    assert [r["awb"] for r in rows] == ["B3"] and rows[0]["brand"] == "FastCo"


def test_poller_greets_with_the_brand(monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "brand3.db"))
    monkeypatch.setattr(main, "store", s)

    class Feed:
        def list_ndr(self, status="open", per_page=50):
            yield {"awb": "B5", "brand": "Plum", "reason_code": "COD_NOT_READY",
                   "customer": {"name": "Asha", "preferred_language": "en"}, "address": {"city": "Delhi"}}
    cid = main.poll_ndr_feed(tms=Feed())["started"][0]
    assert "Plum" in s.messages(cid)[0]["text"]
    assert json.loads(json.dumps(s.get_conversation(cid)))["brand"] == "Plum"


def test_bare_link_opens_the_demo_chat(monkeypatch):
    monkeypatch.setattr(main, "EVAL_ON", True)
    r = main.home()
    assert r.status_code == 307 and r.headers["location"] == "/chat"
