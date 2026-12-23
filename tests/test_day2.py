"""Tests for the Dec 23 parts: address capture, pincode check, address write-back."""
import os
import tempfile

import httpx
import respx

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("LLM_API_KEY", None)

from app import agent, llm, main  # noqa: E402
from app.replies import T  # noqa: E402
from app.tms import RateLimiter, TMSClient, TMSError, idempotency_key, read_serviceability  # noqa: E402

BASE = "https://tms.test"
SERVED = {"560038": "Bengaluru", "411021": "Pune", "110016": "Delhi"}


def conv(reason="ADDRESS_ISSUE", state="started", outcome=None, language="en", city="Bengaluru"):
    return {"reason": reason, "state": state, "outcome": outcome or {}, "language": language,
            "ndr_city": city}


def fake_check(pincode):
    if pincode in SERVED:
        return {"serviceable": True, "city": SERVED[pincode]}
    return {"serviceable": False, "city": ""}


def talk(turns, check=fake_check, c=None):
    """Runs several customer messages through the agent, like a real chat."""
    c = c or conv()
    result = None
    for text in turns:
        result = agent.step(c, text, check)
        replies, state, outcome, action = result
        c = {**c, "state": state, "outcome": outcome}
    return result


# ---- reading the address -------------------------------------------------------
def test_parse_address_in_four_languages():
    cases = [
        "The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
        "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 560038",
        "पता गलत है। Flat 302, Shanti Apartments, Sector 21, SBI ATM के पास, पिनकोड 560038",
        "முகவரி தவறு. Flat 302, Shanti Apartments, Sector 21, SBI ATM அருகில், பின்கோடு 560038",
        "House no is missing. Full address: Flat 302, Shanti Apartments, Sector 21, landmark SBI ATM, 560038",
    ]
    for text in cases:
        assert agent.parse_address(text) == {"line1": "Flat 302, Shanti Apartments, Sector 21",
                                             "landmark": "SBI ATM", "pincode": "560038"}, text


def test_pincode_only_message_has_no_address_line():
    for text in ("Sorry, 411021 hai", "Sorry, it is 411021", "மன்னிக்கவும், 411021", "माफ़ कीजिए, 411021 है"):
        assert agent.parse_address(text) == {"line1": "", "landmark": "", "pincode": "411021"}


# ---- collecting what's missing ---------------------------------------------------
def test_asks_for_house_then_landmark_then_pincode():
    replies, state, outcome, _ = talk(["Shanti Apartments, MG Road"])
    assert replies[0] == T["ask_house"]["en"] and state == "collecting"
    replies, state, outcome, _ = talk(["Shanti Apartments, MG Road", "Flat 302"])
    assert replies[0] == T["ask_landmark"]["en"]
    assert outcome["line1"] == "Flat 302, Shanti Apartments, MG Road"
    replies, _, outcome, _ = talk(["Shanti Apartments, MG Road", "Flat 302", "Hanuman temple"])
    assert replies[0] == T["ask_pincode"]["en"] and outcome["landmark"] == "Hanuman temple"
    replies, state, outcome, _ = talk(["Shanti Apartments, MG Road", "Flat 302", "Hanuman temple", "560038"])
    assert state == "confirming" and outcome["pincode"] == "560038"
    assert "Bengaluru" in replies[0] and "Flat 302" in replies[0]


def test_no_landmark_is_accepted():
    _, state, outcome, _ = talk(["Flat 302, Sector 21, pincode 560038", "no"])
    assert state == "confirming" and outcome["landmark"] == "-"


# ---- the pincode check (bonus) ------------------------------------------------------
def test_unserviceable_pincode_is_never_read_back():
    replies, state, outcome, action = talk(["Flat 9, MG Road, near SBI ATM, pincode 999999"])
    assert state == "collecting" and action is None
    assert replies[0] == T["pincode_not_served"]["en"].format(pincode="999999")
    assert outcome["pincode"] == "" and outcome["rejected_pincodes"] == ["999999"]


def test_corrected_pincode_then_yes_gives_address_write():
    replies, state, outcome, action = talk(
        ["Flat 9, MG Road, near SBI ATM, pincode 999999", "Sorry, 411021 hai", "haan sahi hai"])
    assert state == "resolved" and action == "address"
    assert outcome["pincode"] == "411021" and outcome["city"] == "Pune" and outcome["pincode_checked"]
    assert outcome["line1"] == "Flat 9, MG Road" and outcome["landmark"] == "SBI ATM"


def test_same_rejected_pincode_is_not_taken_again():
    replies, state, *_ = talk(["Flat 9, MG Road, near SBI ATM, pincode 999999", "999999"])
    assert state == "collecting" and replies[0] == T["ask_pincode"]["en"]


def test_tms_down_during_check_still_reads_back_but_flags_it():
    _, state, outcome, _ = talk(["Flat 9, MG Road, near SBI ATM, pincode 560038"], check=lambda p: None)
    assert state == "confirming" and outcome["pincode_checked"] is False
    assert outcome["city"] == "Bengaluru"  # falls back to the city on the NDR


def test_address_messages_never_reach_gemini(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("address text was sent to the AI model")
    monkeypatch.setattr(llm, "understand", boom)
    talk(["my address is wrong", "Flat 302, Sector 21", "near the big temple", "560038", "yes"])
    talk(["House 14, 2nd Cross, near SBI ATM, pin 560038"], c=conv("CUSTOMER_NOT_REACHABLE"))


def test_finished_chats_stay_finished():
    replies, state, _, action = agent.step(conv(state="resolved", outcome={"action": "address"}), "yes")
    assert replies[0] == T["already_done"]["en"] and state == "resolved" and action is None
    replies, state, _, action = agent.step(conv(state="closed"), "hello?")
    assert replies == [] and state == "closed" and action is None


# ---- reading the TMS answer ---------------------------------------------------------
def test_read_serviceability_shapes():
    assert read_serviceability({"serviceable": True, "city": "Pune"}) == {"serviceable": True, "city": "Pune"}
    assert read_serviceability({"data": {"is_serviceable": False}}) == {"serviceable": False, "city": ""}
    assert read_serviceability({"status": "NOT_SERVICEABLE"})["serviceable"] is False
    assert read_serviceability({"something": "else"}) is None


def test_check_pincode_calls_tms_and_404_means_not_served(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    with respx.mock(base_url=BASE) as m:
        m.get("/v1/pincodes/411021").mock(return_value=httpx.Response(200, json={"serviceable": True, "city": "Pune"}))
        m.get("/v1/pincodes/999999").mock(return_value=httpx.Response(404, json={"error": {"code": "NOT_FOUND"}}))
        m.get("/v1/pincodes/123456").mock(return_value=httpx.Response(500))
        c = TMSClient(BASE, "k", max_retries=2, http=httpx.Client(trust_env=False), limiter=RateLimiter(1000))
        assert c.check_pincode("411021") == {"serviceable": True, "city": "Pune"}
        assert c.check_pincode("999999") == {"serviceable": False, "city": ""}
        assert c.check_pincode("123456") is None  # TMS down: we can't tell


def test_same_address_same_idempotency_key():
    a = {"line1": "Flat 9, MG Road", "landmark": "SBI ATM", "city": "Pune", "pincode": "411021"}
    assert idempotency_key("AWB1", "address", a) == idempotency_key("AWB1", "address", dict(a))
    assert idempotency_key("AWB1", "address", a) != idempotency_key("AWB1", "address", {**a, "pincode": "411022"})


# ---- the whole flow through the app, with a fake TMS --------------------------------
class FakeTMS:
    """Stands in for the TMS: serves SERVED pincodes, records every write."""
    writes: list = []
    pincode_calls: list = []
    fail_address_with: int | None = None

    def __init__(self, *a, **k):
        pass

    def check_pincode(self, pincode):
        FakeTMS.pincode_calls.append(pincode)
        return fake_check(pincode)

    def update_address(self, awb, line1, landmark, city, pincode):
        if FakeTMS.fail_address_with:
            raise TMSError("refused", FakeTMS.fail_address_with)
        FakeTMS.writes.append((awb, line1, landmark, city, pincode))
        return {"ok": True}


def start(monkeypatch, awb):
    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    monkeypatch.setattr(main, "EVAL_ON", True)
    main.PINCODE_CACHE.clear()
    FakeTMS.writes, FakeTMS.pincode_calls, FakeTMS.fail_address_with = [], [], None
    cid = main.store.new_conversation(awb, "ADDRESS_ISSUE", "hinglish", "Pune")
    main.KEYS[cid] = "k"
    return cid


def send(cid, text):
    return [m["text"] for m in main.eval_message(cid, main.MsgReq(text=text))["messages"]]


def test_app_checks_pincode_and_writes_address_once(monkeypatch):
    cid = start(monkeypatch, "AWBADDR1")
    out = send(cid, "Address galat hai. Flat 9, MG Road, SBI ATM ke paas, pincode 999999")
    assert out[0] == T["pincode_not_served"]["hinglish"].format(pincode="999999")
    send(cid, "Sorry, 411021 hai")
    out = send(cid, "Haan sahi hai")
    assert out[0] == T["done"]["hinglish"]
    assert FakeTMS.writes == [("AWBADDR1", "Flat 9, MG Road", "SBI ATM", "Pune", "411021")]
    out = send(cid, "haan")  # a second yes must not write again
    assert len(FakeTMS.writes) == 1 and out[0] == T["already_done"]["hinglish"]
    events = [e["event"] for e in main.store.timeline("AWBADDR1")]
    assert events.count("pincode_checked") == 2 and "tms_address_ok" in events


def test_pincode_answers_are_cached(monkeypatch):
    cid = start(monkeypatch, "AWBADDR2")
    send(cid, "Flat 9, MG Road, near SBI ATM, pincode 411021")
    send(cid, "no")  # customer wants to change something
    send(cid, "Flat 9, MG Road, near SBI ATM, pincode 411021")
    assert FakeTMS.pincode_calls == ["411021"]


def test_tms_refuses_address_then_agent_asks_for_pincode(monkeypatch):
    cid = start(monkeypatch, "AWBADDR3")
    send(cid, "Flat 9, MG Road, near SBI ATM, pincode 411021")
    FakeTMS.fail_address_with = 422
    out = send(cid, "yes")
    assert out[0] == T["pincode_not_served"]["en"].format(pincode="411021")
    c = main.store.get_conversation(cid)
    assert c["state"] == "collecting" and c["outcome"]["rejected_pincodes"] == ["411021"]


def test_tms_down_on_write_hands_to_desk_and_never_says_done(monkeypatch):
    cid = start(monkeypatch, "AWBADDR4")
    send(cid, "Flat 9, MG Road, near SBI ATM, pincode 411021")
    FakeTMS.fail_address_with = 503
    out = send(cid, "yes")
    assert out[0] == T["write_failed"]["en"] and out[0] != T["done"]["en"]
    assert main.store.get_conversation(cid)["state"] == "handed_to_ops"
    assert send(cid, "hello?") == []  # the desk owns it now
