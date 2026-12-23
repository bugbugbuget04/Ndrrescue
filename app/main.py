"""FastAPI app. Run locally:  uvicorn app.main:app --reload

Includes the two test hooks AccioJob's automated tests call (names must stay
exactly as in the brief), turned on by ENABLE_EVAL_HOOKS=true.
"""
import os
import time

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app import agent
from app.llm import mask
from app.replies import guard, say
from app.store import Store
from app.tms import TMSClient, TMSError

load_dotenv()
BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
EVAL_ON = os.getenv("ENABLE_EVAL_HOOKS", "false").lower() == "true"
REMINDER_AFTER_MIN = float(os.getenv("REMINDER_AFTER_MIN", "120"))
store = Store(os.getenv("DB_PATH", "ndr.db"))
app = FastAPI(title="Dellivery NDR Rescue")


# pincode -> TMS answer. Serviceability rarely changes, and caching saves our
# 30-requests-a-minute budget for the writes that matter.
PINCODE_CACHE: dict[str, dict] = {}


def pincode_checker(tms: TMSClient, awb: str):
    """Returns the check_pincode function the agent calls before reading back an address."""
    def check(pincode: str) -> dict | None:
        if pincode in PINCODE_CACHE:
            return PINCODE_CACHE[pincode]
        info = tms.check_pincode(pincode)
        store.add_event(awb, "pincode_checked", {"pincode": pincode,
                                                 "serviceable": info.get("serviceable") if info else "unknown"})
        if info is not None:  # don't cache "TMS was down"
            PINCODE_CACHE[pincode] = info
        return info
    return check


def write_back(tms: TMSClient, awb: str, outcome: dict, action: str) -> tuple[bool, int | None]:
    """Sends the confirmed outcome to the TMS and records it on the timeline (M4).

    Returns (ok, http_status_if_failed). Retries inside TMSClient reuse the
    same Idempotency-Key, so a lost response can't book the change twice.
    """
    try:
        if action == "reattempt":
            res = tms.reattempt(awb, outcome["date"], outcome["slot"], "rescheduled via chat")
        elif action == "address":
            res = tms.update_address(awb, outcome["line1"], outcome.get("landmark", ""),
                                     outcome.get("city", ""), outcome["pincode"])
        elif action == "prepaid":
            res = tms.switch_to_prepaid(awb)
        elif action == "rto":
            res = tms.confirm_rto(awb, outcome.get("reason", "customer request"))
        elif action == "opt_out":
            res = tms.opt_out(awb)
        else:
            return True, None
        store.add_event(awb, f"tms_{action}_ok", {"response": res})
        return True, None
    except TMSError as e:
        store.add_event(awb, f"tms_{action}_failed", {"error": mask(str(e)), "status": e.status})
        return False, e.status


class StartReq(BaseModel):
    awb: str
    tms_api_key: str


class MsgReq(BaseModel):
    text: str


# conversation_id -> TMS key used for it (kept in memory; fine for the tests)
KEYS: dict[str, str] = {}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/eval/conversations")
def eval_start(req: StartReq):
    if not EVAL_ON:
        raise HTTPException(404)
    tms = TMSClient(BASE_URL, req.tms_api_key)
    ndr = tms.get_ndr(req.awb)
    if not ndr:
        raise HTTPException(404, "no NDR for this AWB")
    reason = ndr.get("reason_code") or ndr.get("reason", "")
    customer = ndr.get("customer") or {}
    city = (ndr.get("address") or {}).get("city", "")
    cid = store.new_conversation(req.awb, reason, customer.get("preferred_language") or "en", city)
    KEYS[cid] = req.tms_api_key
    store.add_event(req.awb, "ndr_received", {"reason": reason})
    text = guard(agent.greeting(reason, customer.get("name", ""),
                                customer.get("preferred_language") or "en"))
    store.add_message(cid, "agent", text)
    return {"conversation_id": cid, "messages": [{"text": text}]}


@app.post("/api/eval/conversations/{cid}/messages")
def eval_message(cid: str, req: MsgReq):
    if not EVAL_ON:
        raise HTTPException(404)
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404)
    store.add_message(cid, "customer", req.text)
    tms = TMSClient(BASE_URL, KEYS[cid])
    replies, state, outcome, action = agent.step(conv, req.text, pincode_checker(tms, conv["awb"]))
    lang = agent.detect_language(req.text, conv.get("language") or "en")
    if action:  # write to the TMS before replying, as the brief requires
        ok, status = write_back(tms, conv["awb"], outcome, action)
        if not ok and action != "opt_out":  # opt-out stays closed; the desk sees the failed event
            replies, state, outcome = after_failed_write(conv["awb"], outcome, action, status, lang)
    store.update_conversation(cid, state, outcome, lang)
    replies = [guard(r) for r in replies]  # M6: no refund/discount promises ever go out
    for r in replies:
        store.add_message(cid, "agent", r)
    return {"messages": [{"text": r} for r in replies]}


def after_failed_write(awb: str, outcome: dict, action: str, status: int | None, lang: str):
    """The customer said yes but the TMS write failed. Never tell them it's done.

    - Address refused by the TMS (400/422, usually a pincode it doesn't serve):
      ask for the pincode again.
    - Anything else (TMS down after all retries): hand the chat to the desk.
    """
    if action == "address" and status in (400, 422):
        bad = outcome.get("pincode", "")
        rejected = list(outcome.get("rejected_pincodes") or []) + [bad]
        outcome = {**outcome, "pincode": "", "waiting_for": "pincode", "rejected_pincodes": rejected}
        return [say("pincode_not_served", lang, pincode=bad)], "collecting", outcome
    store.add_event(awb, "handed_to_ops", {"reason": f"TMS {action} write failed"})
    return [say("write_failed", lang)], "handed_to_ops", outcome


def run_reminders(now: float | None = None) -> dict:
    """One reminder per silent customer, then hand the chat to ops (M3).

    Call this every few minutes (Render cron job, or the endpoint below).
    """
    now = now or time.time()
    reminded, handed = [], []
    for conv in store.waiting_on_customer(now - REMINDER_AFTER_MIN * 60):
        if conv["reminders_sent"]:
            store.set_state(conv["id"], "handed_to_ops")
            store.add_event(conv["awb"], "handed_to_ops", {"reason": "no reply after reminder"})
            handed.append(conv["id"])
        else:
            text = guard(say("reminder", conv["language"] or "en"))
            store.add_message(conv["id"], "agent", text)
            store.mark_reminder(conv["id"])
            store.add_event(conv["awb"], "reminder_sent", {})
            reminded.append(conv["id"])
    return {"reminded": reminded, "handed_to_ops": handed}


@app.post("/api/jobs/reminders")
def reminders_job():
    return run_reminders()


@app.get("/api/shipments/{awb}/timeline")
def shipment_timeline(awb: str):
    return store.timeline(awb)
