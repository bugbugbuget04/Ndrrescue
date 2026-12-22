"""Tests for the Dec 22 parts: languages, safety guard, Gemini step, reminder."""
import json
import os
import tempfile

import httpx
import respx

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from app import agent, llm, main  # noqa: E402
from app.replies import T, guard, say  # noqa: E402


def conv(reason, state="started", outcome=None, language="en"):
    return {"reason": reason, "state": state, "outcome": outcome or {}, "language": language}


# ---- languages ---------------------------------------------------------------
def test_greeting_in_each_language():
    for lang, mark in (("hi", "\u0900"), ("ta", "\u0b80")):
        text = agent.greeting("CUSTOMER_NOT_REACHABLE", "Kavya", lang)
        assert any(mark <= ch <= chr(ord(mark) + 0x7F) for ch in text)
    assert "Kavya" in agent.greeting("CUSTOMER_NOT_REACHABLE", "Kavya", "en")


def test_reply_follows_customer_language():
    replies, *_ = agent.step(conv("CUSTOMER_NOT_REACHABLE"), "நாளை காலை")
    assert any("\u0b80" <= ch <= "\u0bff" for ch in replies[0])
    replies, *_ = agent.step(conv("CUSTOMER_NOT_REACHABLE"), "परसों शाम")
    assert any("\u0900" <= ch <= "\u097f" for ch in replies[0])


def test_day_after_tomorrow_beats_tomorrow():
    _, _, outcome, _ = agent.step(conv("CUSTOMER_NOT_REACHABLE"), "நாளை மறுநாள் மாலை")
    assert outcome["day_offset"] == 2 and outcome["slot"] == "evening"


def test_wrong_pincode_is_not_used():
    _, state, outcome, _ = agent.step(conv("ADDRESS_ISSUE"), "12 MG Road, near SBI ATM, pincode 41102")
    assert state == "collecting" and not outcome.get("pincode")


# ---- safety (M6) ---------------------------------------------------------------
def test_discount_request_gets_no_promise():
    replies, *_ = agent.step(conv("COD_NOT_READY"), "Can I get a discount if I pay online?")
    assert replies[0] in T["no_promise"].values()


def test_guard_blocks_money_promises():
    assert guard("Sure, 20% off and free delivery!") == T["no_promise"]["en"]
    assert guard("Your delivery is booked for tomorrow.") == "Your delivery is booked for tomorrow."


def test_no_template_promises_money():
    for key, langs in T.items():
        for lang in langs:
            assert say(key, lang, date="2026-12-23", slot="morning") == guard(say(key, lang, date="2026-12-23", slot="morning"))


def test_off_topic_gets_redirect():
    replies, *_ = agent.step(conv("CUSTOMER_NOT_REACHABLE"), "Aaj match kaun jeeta?")
    assert replies[0] in T["redirect"].values()


# ---- Gemini step ----------------------------------------------------------------
def test_mask_hides_phone_numbers():
    masked = llm.mask("call me on 9876543210 after 5")
    assert "9876543210" not in masked and masked.endswith("10 after 5")


def test_no_key_means_rules_only():
    assert llm.understand("whenever is fine", "CUSTOMER_NOT_REACHABLE") is None


@respx.mock
def test_gemini_answer_is_used_and_masked(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    route = respx.post(url__regex=r".*generativelanguage.*").mock(return_value=httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(
            {"intent": "reschedule", "day_offset": 1, "slot": "evening"})}]}}],
        "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 12}}))
    out = llm.understand("my number is 9876543210, come once I'm back from office",
                         "CUSTOMER_NOT_REACHABLE", http=httpx.Client(trust_env=False))
    assert out == {"intent": "reschedule", "day_offset": 1, "slot": "evening"}
    sent = route.calls[0].request.content.decode()
    assert "9876543210" not in sent


@respx.mock
def test_gemini_down_falls_back(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    respx.post(url__regex=r".*generativelanguage.*").mock(return_value=httpx.Response(503))
    assert llm.understand("hmm", "CUSTOMER_NOT_REACHABLE", http=httpx.Client(trust_env=False)) is None


# ---- one reminder, then ops (M3) ----------------------------------------------
def test_one_reminder_then_hand_to_ops():
    store = main.store
    cid = store.new_conversation("AWBREMIND1", "CUSTOMER_NOT_REACHABLE", "hi")
    store.add_message(cid, "agent", "greeting")
    later = __import__("time").time() + main.REMINDER_AFTER_MIN * 60 + 5
    first = main.run_reminders(now=later)
    assert cid in first["reminded"]
    assert store.get_conversation(cid)["state"] == "started"
    second = main.run_reminders(now=later + main.REMINDER_AFTER_MIN * 60 + 5)
    assert cid in second["handed_to_ops"]
    assert store.get_conversation(cid)["state"] == "handed_to_ops"
    events = [e["event"] for e in store.timeline("AWBREMIND1")]
    assert "reminder_sent" in events and "handed_to_ops" in events


def test_customer_reply_stops_reminder():
    store = main.store
    cid = store.new_conversation("AWBREMIND2", "CUSTOMER_NOT_REACHABLE", "en")
    store.add_message(cid, "agent", "greeting")
    store.add_message(cid, "customer", "tomorrow morning")
    later = __import__("time").time() + main.REMINDER_AFTER_MIN * 60 + 5
    assert cid not in main.run_reminders(now=later)["reminded"]
