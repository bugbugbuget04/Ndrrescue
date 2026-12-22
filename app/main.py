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


def write_back(tms: TMSClient, awb: str, outcome: dict, action: str):
    """Sends the confirmed outcome to the TMS and records it on the timeline (M4)."""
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
            return
        store.add_event(awb, f"tms_{action}_ok", {"response": res})
    except TMSError as e:
        store.add_event(awb, f"tms_{action}_failed", {"error": mask(str(e))})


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
    cid = store.new_conversation(req.awb, reason, customer.get("preferred_language") or "en")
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
    replies, state, outcome, action = agent.step(conv, req.text)
    lang = agent.detect_language(req.text, conv.get("language") or "en")
    store.update_conversation(cid, state, outcome, lang)
    if action:  # write to the TMS before replying, as the brief requires
        write_back(TMSClient(BASE_URL, KEYS[cid]), conv["awb"], outcome, action)
    replies = [guard(r) for r in replies]  # M6: no refund/discount promises ever go out
    for r in replies:
        store.add_message(cid, "agent", r)
    return {"messages": [{"text": r} for r in replies]}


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
