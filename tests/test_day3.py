"""Tests for the Dec 24 parts: ops console login, list and filters, takeover, metrics."""
import os
import tempfile
import time

import pytest

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from fastapi import HTTPException  # noqa: E402
from fastapi.security import HTTPBasicCredentials  # noqa: E402

from app import main  # noqa: E402
from app.replies import T  # noqa: E402
from app.store import Store  # noqa: E402


class FakeTMS:
    calls: list = []

    def __init__(self, *a, **k):
        pass

    def opt_out(self, awb):
        FakeTMS.calls.append(("opt_out", awb))
        return {"ok": True}

    def reattempt(self, awb, date, slot, note=""):
        FakeTMS.calls.append(("reattempt", awb))
        return {"ok": True}

    def check_pincode(self, pincode):
        return {"serviceable": True, "city": ""}


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setenv("OPS_USERNAME", "ops")
    monkeypatch.setenv("OPS_PASSWORD", "test-pass")
    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    monkeypatch.setattr(main, "EVAL_ON", True)
    FakeTMS.calls = []


def new_chat(awb, reason="CUSTOMER_NOT_REACHABLE", lang="en"):
    cid = main.store.new_conversation(awb, reason, lang)
    main.KEYS[cid] = "k"
    main.store.add_message(cid, "agent", "greeting")
    return cid


def send(cid, text):
    return [m["text"] for m in main.eval_message(cid, main.MsgReq(text=text))["messages"]]


# ---- login ---------------------------------------------------------------------
def test_login_checks_username_and_password(desk):
    assert main.require_ops(HTTPBasicCredentials(username="ops", password="test-pass")) == "ops"
    with pytest.raises(HTTPException) as e:
        main.require_ops(HTTPBasicCredentials(username="ops", password="wrong"))
    assert e.value.status_code == 401


def test_console_is_locked_when_no_password_is_set(monkeypatch):
    monkeypatch.delenv("OPS_PASSWORD", raising=False)
    with pytest.raises(HTTPException):
        main.require_ops(HTTPBasicCredentials(username="ops", password=""))


# ---- human takeover ---------------------------------------------------------------
def test_takeover_silences_the_bot_and_hand_back_restores_it(desk):
    cid = new_chat("AWBDESK1")
    main.ops_takeover(cid, user="ops")
    assert send(cid, "kal shaam") == []
    assert FakeTMS.calls == []  # the bot wrote nothing to the TMS either
    main.ops_release(cid, user="ops")
    assert send(cid, "kal shaam") != []
    assert main.store.get_conversation(cid)["state"] == "confirming"
    events = [e["event"] for e in main.store.timeline("AWBDESK1")]
    assert "human_takeover" in events and "handed_back_to_bot" in events


def test_stop_still_works_during_takeover(desk):
    cid = new_chat("AWBDESK2")
    main.ops_takeover(cid, user="ops")
    assert send(cid, "STOP") == [T["opted_out"]["en"]]
    assert FakeTMS.calls == [("opt_out", "AWBDESK2")]
    with pytest.raises(HTTPException) as e:  # and the desk can't message them after that
        main.ops_send(cid, main.OpsMsg(text="Hello again"), user="ops")
    assert e.value.status_code == 409


def test_desk_must_take_over_before_writing(desk):
    cid = new_chat("AWBDESK3")
    with pytest.raises(HTTPException) as e:
        main.ops_send(cid, main.OpsMsg(text="Hi, this is Fatima from Dellivery"), user="ops")
    assert e.value.status_code == 409
    main.ops_takeover(cid, user="ops")
    assert main.ops_send(cid, main.OpsMsg(text="Hi, this is Fatima from Dellivery"), user="ops")["ok"]
    senders = [m["sender"] for m in main.store.messages(cid)]
    assert senders[-1] == "ops"


def test_desk_messages_go_through_the_money_guard(desk):
    cid = new_chat("AWBDESK4")
    main.ops_takeover(cid, user="ops")
    out = main.ops_send(cid, main.OpsMsg(text="OK, 20% off and free delivery"), user="ops")
    assert out["text"] == T["no_promise"]["en"]


# ---- list, filters, masking ---------------------------------------------------------
def test_list_filters_and_masks_phone_numbers(desk):
    cid = new_chat("AWBDESK5", reason="ADDRESS_ISSUE", lang="hi")
    main.store.add_message(cid, "customer", "call me on 9876543210")
    rows = main.ops_list(reason="ADDRESS_ISSUE", awb="DESK5", user="ops")["conversations"]
    assert [r["awb"] for r in rows] == ["AWBDESK5"]
    assert "9876543210" not in rows[0]["last_text"]
    assert main.ops_list(language="ta", awb="DESK5", user="ops")["conversations"] == []
    main.ops_takeover(cid, user="ops")
    assert main.ops_list(takeover="1", awb="DESK5", user="ops")["conversations"][0]["human_takeover"]


def test_conversation_view_has_messages_and_timeline(desk):
    cid = new_chat("AWBDESK6")
    main.store.add_event("AWBDESK6", "ndr_received", {})
    view = main.ops_conversation(cid, user="ops")
    assert view["messages"][0]["text"] == "greeting"
    assert view["timeline"][0]["event"] == "ndr_received"


# ---- metrics ------------------------------------------------------------------------
def test_metrics_counts_rescues_and_time_to_resolve():
    s = Store(os.path.join(tempfile.mkdtemp(), "metrics.db"))
    a = s.new_conversation("M1", "CUSTOMER_NOT_REACHABLE", "en")
    b = s.new_conversation("M2", "ADDRESS_ISSUE", "en")
    s.new_conversation("M3", "CUSTOMER_REFUSED", "en")
    s.db.execute("UPDATE conversations SET created_at=? WHERE id IN (?,?)", (time.time() - 600, a, b))
    s.update_conversation(a, "resolved", {"action": "reattempt"})
    s.update_conversation(b, "resolved", {"action": "address"})
    s.add_event("M1", "tms_reattempt_ok")
    s.add_event("M2", "tms_address_ok")
    s.add_event("M3", "tms_rto_ok")
    m = s.metrics()
    assert m["conversations"] == 3 and m["rescued"] == 2 and m["returned_to_seller"] == 1
    assert m["rescue_rate"] == round(2 / 3, 3)
    assert 9.5 < m["median_minutes_to_resolve"] < 10.5


# ---- the real web routes (needs FastAPI's test client) --------------------------------
def test_ops_page_needs_login(desk):
    testclient = pytest.importorskip("fastapi.testclient")
    client = testclient.TestClient(main.app)
    assert client.get("/ops").status_code == 401
    page = client.get("/ops", auth=("ops", "test-pass"))
    assert page.status_code == 200 and "Dellivery NDR desk" in page.text
    assert client.get("/api/ops/metrics", auth=("ops", "test-pass")).status_code == 200
