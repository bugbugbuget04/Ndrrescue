"""Tests for the Dec 25 parts: cost per rescue, NDR feed poller, demo chat, deploy file."""
import os
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from app import llm, main  # noqa: E402
from app.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FeedTMS:
    """A TMS with two open NDRs; records reattempt writes."""
    writes: list = []

    def __init__(self, *a, **k):
        pass

    def list_ndr(self, status="open", per_page=50):
        yield {"awb": "POLL1", "reason_code": "CUSTOMER_NOT_REACHABLE",
               "customer": {"name": "Kavya", "preferred_language": "hi"}, "address": {"city": "Patna"}}
        yield {"awb": "POLL2", "reason_code": "ADDRESS_ISSUE",
               "customer": {"name": "Ravi", "preferred_language": None}, "address": {"city": "Pune"}}

    def check_pincode(self, pincode):
        return {"serviceable": True, "city": ""}

    def reattempt(self, awb, date, slot, note=""):
        FeedTMS.writes.append(awb)
        return {"ok": True}


# ---- cost per rescue (G1) ----------------------------------------------------------
def test_cost_usd_uses_the_configured_prices(monkeypatch):
    monkeypatch.setattr(llm, "PRICE_IN", 0.10)
    monkeypatch.setattr(llm, "PRICE_OUT", 0.40)
    assert llm.cost_usd(1_000_000, 1_000_000) == pytest.approx(0.50)


def test_gemini_request_turns_thinking_off_and_masks_numbers():
    body = llm.build_body("call 9876543210 tomorrow", "CUSTOMER_NOT_REACHABLE")
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert "9876543210" not in body["contents"][0]["parts"][0]["text"]


def test_llm_usage_is_put_on_the_timeline(monkeypatch):
    monkeypatch.setattr(main, "TMSClient", FeedTMS)
    monkeypatch.setattr(main, "EVAL_ON", True)

    def fake_understand(text, reason):
        llm.USAGE["calls"] += 1
        llm.USAGE["input_tokens"] += 120
        llm.USAGE["output_tokens"] += 15
        return {"intent": "unclear", "day_offset": None, "slot": None}
    monkeypatch.setattr(llm, "understand", fake_understand)
    cid = main.store.new_conversation("COST1", "CUSTOMER_NOT_REACHABLE", "en")
    main.KEYS[cid] = "k"
    main.eval_message(cid, main.MsgReq(text="hmm let me think about the delivery"))
    usage = [e["detail"] for e in main.store.timeline("COST1") if e["event"] == "llm_usage"]
    assert usage == [{"calls": 1, "input_tokens": 120, "output_tokens": 15}]


def test_cost_per_rescue_in_rupees(monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "cost.db"))
    monkeypatch.setattr(main, "store", s)
    monkeypatch.setattr(main, "USD_INR", 80.0)
    monkeypatch.setattr(llm, "PRICE_IN", 0.10)
    monkeypatch.setattr(llm, "PRICE_OUT", 0.40)
    for awb in ("R1", "R2"):
        s.new_conversation(awb, "CUSTOMER_NOT_REACHABLE", "en")
        s.add_event(awb, "tms_reattempt_ok")
    s.add_event("R1", "llm_usage", {"calls": 1, "input_tokens": 1_000_000, "output_tokens": 0})
    m = main.cost_metrics(s.metrics())
    assert m["rescued"] == 2 and m["llm_calls"] == 1
    assert m["llm_cost_inr"] == pytest.approx(8.0)  # $0.10 x Rs 80
    assert m["cost_per_rescue_inr"] == pytest.approx(4.0)


# ---- NDR feed poller ------------------------------------------------------------------
def test_poller_opens_each_awb_once(monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "poll.db"))
    monkeypatch.setattr(main, "store", s)
    first = main.poll_ndr_feed(tms=FeedTMS())
    assert len(first["started"]) == 2
    convs = {c["awb"]: c for c in s.list_conversations()}
    assert convs["POLL1"]["language"] == "hi" and convs["POLL2"]["ndr_city"] == "Pune"
    assert s.messages(convs["POLL1"]["id"])[0]["sender"] == "agent"  # greeting sent
    assert main.poll_ndr_feed(tms=FeedTMS())["started"] == []  # never contacted twice


def test_poller_needs_a_key(monkeypatch):
    monkeypatch.delenv("TMS_API_KEY", raising=False)
    assert main.poll_ndr_feed()["started"] == []


def test_polled_chat_uses_the_server_key(monkeypatch):
    s = Store(os.path.join(tempfile.mkdtemp(), "pollkey.db"))
    monkeypatch.setattr(main, "store", s)
    monkeypatch.setattr(main, "TMSClient", FeedTMS)
    monkeypatch.setattr(main, "EVAL_ON", True)
    monkeypatch.setenv("TMS_API_KEY", "server-key")
    FeedTMS.writes = []
    cid = main.poll_ndr_feed(tms=FeedTMS())["started"][0]
    main.eval_message(cid, main.MsgReq(text="kal shaam"))
    main.eval_message(cid, main.MsgReq(text="haan"))
    assert FeedTMS.writes == ["POLL1"]


# ---- live link pieces --------------------------------------------------------------------
def test_demo_chat_page_and_render_file_exist():
    page = (ROOT / "app" / "static" / "chat.html").read_text(encoding="utf-8")
    assert "/api/eval/conversations" in page and "innerHTML" not in page
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "uvicorn app.main:app" in blueprint
    for secret in ("TMS_API_KEY", "GEMINI_API_KEY", "OPS_PASSWORD"):
        assert f"key: {secret}\n        sync: false" in blueprint  # secrets are entered in Render, not here


def test_demo_routes_are_off_without_eval_hooks(monkeypatch):
    monkeypatch.setattr(main, "EVAL_ON", False)
    with pytest.raises(main.HTTPException):
        main.chat_page()
