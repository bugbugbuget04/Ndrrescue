"""FastAPI app. Run locally:  uvicorn app.main:app --reload

Includes the two test hooks AccioJob's automated tests call (names must stay
exactly as in the brief), turned on by ENABLE_EVAL_HOOKS=true.
"""
import os
import re

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app import agent
from app.store import Store
from app.tms import TMSClient, TMSError

load_dotenv()
BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
EVAL_ON = os.getenv("ENABLE_EVAL_HOOKS", "false").lower() == "true"
store = Store(os.getenv("DB_PATH", "ndr.db"))
app = FastAPI(title="Dellivery NDR Rescue")


def mask(text: str) -> str:
    """M6: hide phone numbers and long digit runs before logging or sending to an LLM."""
    return re.sub(r"\d{7,}", lambda m: m.group()[:2] + "*" * (len(m.group()) - 4) + m.group()[-2:], text)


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
    text = agent.greeting(reason, customer.get("name", ""))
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
    store.update_conversation(cid, state, outcome)
    if action:  # write to the TMS before replying, as the brief requires
        write_back(TMSClient(BASE_URL, KEYS[cid]), conv["awb"], outcome, action)
    for r in replies:
        store.add_message(cid, "agent", r)
    return {"messages": [{"text": r} for r in replies]}


@app.get("/api/shipments/{awb}/timeline")
def shipment_timeline(awb: str):
    return store.timeline(awb)
