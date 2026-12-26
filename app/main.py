"""FastAPI app. Run locally:  uvicorn app.main:app --reload

Includes the two test hooks AccioJob's automated tests call (names must stay
exactly as in the brief), turned on by ENABLE_EVAL_HOOKS=true.
"""
import os
import secrets
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from app import agent, brands, llm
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


@app.get("/")
def home():
    """The bare live link opens the demo chat, so a visitor never lands on "Not Found"."""
    return RedirectResponse(url="/chat" if EVAL_ON else "/health", status_code=307)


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
    brand = ndr.get("brand") or ""
    cid = store.new_conversation(req.awb, reason, customer.get("preferred_language") or "en", city, brand)
    KEYS[cid] = req.tms_api_key
    store.add_event(req.awb, "ndr_received", {"reason": reason})
    text = guard(agent.greeting(reason, customer.get("name", ""),
                                customer.get("preferred_language") or "en", brand))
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
    if conv.get("human_takeover") and not agent.is_stop(req.text):
        # a desk agent owns this chat: the bot stays quiet (STOP is still honoured)
        return {"messages": []}
    key = KEYS.get(cid) or os.getenv("TMS_API_KEY", "")  # chats started by the poller use our own key
    if not key:
        raise HTTPException(409, "no TMS key for this conversation")
    tms = TMSClient(BASE_URL, key)
    before = dict(llm.USAGE)
    replies, state, outcome, action = agent.step(conv, req.text, pincode_checker(tms, conv["awb"]))
    record_llm_usage(conv["awb"], before)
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


def record_llm_usage(awb: str, before: dict):
    """Puts the Gemini tokens this message used on the timeline, for cost per rescue."""
    used = {k: llm.USAGE[k] - before.get(k, 0) for k in llm.USAGE}
    if used["calls"]:
        store.add_event(awb, "llm_usage", used)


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
    waits = [REMINDER_AFTER_MIN] + [b.get("reminder_after_min") for b in (brands.CONFIG.get("brands") or {}).values()]
    shortest = min(w for w in waits if w)
    for conv in store.waiting_on_customer(now - shortest * 60):
        wait = brands.settings(conv.get("brand")).get("reminder_after_min") or REMINDER_AFTER_MIN
        if conv["last_agent_at"] >= now - wait * 60:
            continue  # this brand waits longer before its reminder (G2)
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


# ---- ops console (M5, added Dec 24) -------------------------------------------
# One desk login from .env (OPS_USERNAME / OPS_PASSWORD). With no password set,
# the console stays locked rather than open to anyone.
security = HTTPBasic()
OPS_PAGE = Path(__file__).parent / "static" / "ops.html"


def require_ops(creds: HTTPBasicCredentials = Depends(security)) -> str:
    user, password = os.getenv("OPS_USERNAME", "ops"), os.getenv("OPS_PASSWORD", "")
    ok = bool(password) and secrets.compare_digest(creds.username.encode(), user.encode()) \
        and secrets.compare_digest(creds.password.encode(), password.encode())
    if not ok:
        raise HTTPException(401, "wrong login", headers={"WWW-Authenticate": "Basic"})
    return creds.username


def console_row(c: dict) -> dict:
    """What the list shows. Phone numbers are masked; the desk sees the rest."""
    return {"id": c["id"], "awb": c["awb"], "brand": c.get("brand") or "", "reason": c["reason"],
            "language": c["language"],
            "state": c["state"], "human_takeover": bool(c["human_takeover"]),
            "action": (c.get("outcome") or {}).get("action"), "updated_at": c["updated_at"],
            "last_text": mask(c.get("last_text") or "")}


class OpsMsg(BaseModel):
    text: str


@app.get("/ops", response_class=HTMLResponse)
def ops_page(user: str = Depends(require_ops)):
    return OPS_PAGE.read_text(encoding="utf-8")


@app.get("/api/ops/conversations")
def ops_list(state: str = "", reason: str = "", language: str = "", awb: str = "",
             takeover: str = "", brand: str = "", user: str = Depends(require_ops)):
    rows = store.list_conversations(state, reason, language, awb, takeover, brand=brand)
    return {"conversations": [console_row(c) for c in rows]}


@app.get("/api/ops/conversations/{cid}")
def ops_conversation(cid: str, user: str = Depends(require_ops)):
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404)
    msgs = [{**m, "text": mask(m["text"])} for m in store.messages(cid)]
    return {"conversation": console_row({**conv, "last_text": ""}), "outcome": conv["outcome"],
            "messages": msgs, "timeline": store.timeline(conv["awb"])}


@app.post("/api/ops/conversations/{cid}/takeover")
def ops_takeover(cid: str, user: str = Depends(require_ops)):
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404)
    store.set_takeover(cid, True)
    store.add_event(conv["awb"], "human_takeover", {"by": user})
    return {"ok": True}


@app.post("/api/ops/conversations/{cid}/release")
def ops_release(cid: str, user: str = Depends(require_ops)):
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404)
    store.set_takeover(cid, False)
    store.add_event(conv["awb"], "handed_back_to_bot", {"by": user})
    return {"ok": True}


@app.post("/api/ops/conversations/{cid}/messages")
def ops_send(cid: str, req: OpsMsg, user: str = Depends(require_ops)):
    """A desk agent writes to the customer. Only after taking the chat over,
    never to someone who opted out, and through the same money-promise guard."""
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404)
    if not conv["human_takeover"]:
        raise HTTPException(409, "take over the chat first")
    if any(m["sender"] == "customer" and agent.is_stop(m["text"]) for m in store.messages(cid)):
        raise HTTPException(409, "customer opted out; no more messages")
    text = guard(req.text.strip())
    if not text:
        raise HTTPException(422, "empty message")
    store.add_message(cid, "ops", text)
    store.add_event(conv["awb"], "ops_message", {"by": user})
    return {"ok": True, "text": text}


USD_INR = float(os.getenv("USD_INR", "85"))  # set to today's rate in .env


def cost_metrics(m: dict) -> dict:
    """G1: what the AI step costs, per rescued shipment, in rupees (Ritu's limit is Rs 10).
    Counts Gemini tokens only; a real WhatsApp channel would add its own per-chat fee."""
    t = store.llm_totals()
    inr = llm.cost_usd(t["input_tokens"], t["output_tokens"]) * USD_INR
    return {**m, "llm_calls": t["calls"], "llm_cost_inr": round(inr, 4),
            "cost_per_rescue_inr": round(inr / m["rescued"], 4) if m["rescued"] else None}


@app.get("/api/ops/metrics")
def ops_metrics(user: str = Depends(require_ops)):
    return cost_metrics(store.metrics())


# ---- NDR feed poller and background jobs (added Dec 25) ---------------------------
def poll_ndr_feed(tms: TMSClient | None = None, limit: int = 50) -> dict:
    """Reads open NDRs from the TMS (polling is the source of truth; the webhook
    drops events) and opens a chat for each AWB we haven't seen. An AWB we already
    know, including one that said STOP, is never contacted again."""
    key = os.getenv("TMS_API_KEY", "")
    if tms is None:
        if not key:
            return {"started": [], "skipped": "no TMS_API_KEY"}
        tms = TMSClient(BASE_URL, key)
    started = []
    for ndr in tms.list_ndr("open"):
        awb = ndr.get("awb")
        if not awb or store.has_awb(awb):
            continue
        reason = ndr.get("reason_code") or ndr.get("reason", "")
        customer = ndr.get("customer") or {}
        lang = customer.get("preferred_language") or "en"
        brand = ndr.get("brand") or ""
        cid = store.new_conversation(awb, reason, lang, (ndr.get("address") or {}).get("city", ""), brand)
        store.add_event(awb, "ndr_received", {"reason": reason, "source": "poll"})
        store.add_message(cid, "agent", guard(agent.greeting(reason, customer.get("name", ""), lang, brand)))
        started.append(cid)
        if len(started) >= limit:  # keeps one run inside the 30-requests-a-minute budget
            break
    return {"started": started}


@app.post("/api/jobs/poll")
def poll_job(user: str = Depends(require_ops)):
    return poll_ndr_feed()


def jobs_loop(every_min: float):
    while True:
        time.sleep(every_min * 60)
        for job in (poll_ndr_feed, run_reminders):
            try:
                job()
            except Exception as e:  # one bad run must not stop the loop
                store.add_event("-", "job_failed", {"job": job.__name__, "error": mask(str(e))})


@app.on_event("startup")
def start_jobs():
    """Render's free plan has no cron, so the app runs its own jobs when
    JOBS_EVERY_MIN is set (off by default, and in tests)."""
    every = float(os.getenv("JOBS_EVERY_MIN", "0"))
    if every > 0:
        threading.Thread(target=jobs_loop, args=(every,), daemon=True).start()


# ---- demo chat page for the live link (added Dec 25) ----------------------------------
CHAT_PAGE = Path(__file__).parent / "static" / "chat.html"


class DemoNdrReq(BaseModel):
    tms_api_key: str
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    customer_name: str = "Test Customer"


@app.get("/chat", response_class=HTMLResponse)
def chat_page():
    """A WhatsApp-style web chat standing in for WhatsApp (out of scope in the brief).
    It uses the same /api/eval endpoints AccioJob's tests call."""
    if not EVAL_ON:
        raise HTTPException(404)
    return CHAT_PAGE.read_text(encoding="utf-8")


@app.post("/api/demo/ndr")
def demo_ndr(req: DemoNdrReq):
    """Creates a fresh NDR in the TMS sandbox with the visitor's own sandbox key."""
    if not EVAL_ON:
        raise HTTPException(404)
    try:
        res = TMSClient(BASE_URL, req.tms_api_key).create_sandbox_ndr(
            req.reason_code, req.language, req.customer_name)
    except TMSError as e:
        raise HTTPException(502, mask(str(e)))
    awb = res.get("awb") or (res.get("ndr") or {}).get("awb") or (res.get("data") or {}).get("awb")
    return {"awb": awb, "ndr": res}
