"""Starter conversation agent (M3), rule-based so it runs with no AI key.

Day 3 plan: keep these rules as the safety net, and add an LLM step that
understands free-form replies in Hindi, Hinglish and Tamil. The rules below
already cover STOP, refusal/abuse, pincodes, slots and simple dates.

Flow:  greet (based on failure reason) -> collect answer -> confirm back
       -> customer says yes -> write to TMS -> close.
"""
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

GREETING = {  # keys are the TMS reason_code values seen in ndr_events.jsonl
    "CUSTOMER_NOT_REACHABLE": "Hi {name}, this is Dellivery. We tried to deliver your order but couldn't reach you. When should we come again? (morning, afternoon or evening, today or the next 3 days)",
    "FUTURE_DELIVERY_REQUESTED": "Hi {name}, this is Dellivery. You asked for a later delivery. Which day and time suits you? (morning, afternoon or evening, up to 3 days ahead, not Sunday)",
    "ADDRESS_ISSUE": "Hi {name}, this is Dellivery. We couldn't find your address. Please send the house number, a landmark and the 6-digit pincode.",
    "CUSTOMER_REFUSED": "Hi {name}, this is Dellivery. Your order was refused at the door. Would you like a new delivery time, or should we return it?",
    "COD_NOT_READY": "Hi {name}, this is Dellivery. Cash wasn't ready at delivery. We can come again at a time that suits you, or switch to online payment (you'll get a payment link). Which do you prefer?",
}
DEFAULT_GREETING = "Hi {name}, this is Dellivery. Your delivery couldn't be completed. Can we deliver again? Tell us a day and time (morning, afternoon or evening)."

STOP_WORDS = {"stop", "unsubscribe", "band karo", "ruko"}
ABUSE = re.compile(r"\b(idiot|stupid|bloody|shut up|chutiya|bakwas)\b", re.I)
YES = re.compile(r"\b(yes|haan|ha|han|ok|okay|sure|correct|aam|ama)\b", re.I)
NO = re.compile(r"\b(no|nahi|nahin|illa|cancel|don't want|return)\b", re.I)
PINCODE = re.compile(r"\b(\d{6})\b")
SLOTS = {"morning": ["morning", "subah", "kaalai"], "afternoon": ["afternoon", "dopahar", "madhyanam"],
         "evening": ["evening", "shaam", "sham", "maalai"]}
DAY_WORDS = {0: ["today", "aaj", "indru"], 1: ["tomorrow", "kal", "naalai"], 2: ["day after", "parso"]}


def pick_date(text: str) -> str | None:
    """Turns 'tomorrow' / 'kal' etc. into a date. TMS rule: today to 3 days ahead, never Sunday."""
    t = text.lower()
    for offset, words in DAY_WORDS.items():
        if any(w in t for w in words):
            d = datetime.now(IST).date() + timedelta(days=offset)
            if d.weekday() == 6:  # Sunday -> move to Monday
                d += timedelta(days=1)
            return d.isoformat()
    return None


def pick_slot(text: str) -> str | None:
    t = text.lower()
    for slot, words in SLOTS.items():
        if any(w in t for w in words):
            return slot
    return None


def greeting(reason: str, name: str) -> str:
    return GREETING.get(reason, DEFAULT_GREETING).format(name=name or "there")


def step(conv: dict, text: str) -> tuple[list[str], str, dict, str | None]:
    """Takes one customer message. Returns (replies, new_state, outcome, action).

    action is what the server should write to the TMS once the customer has
    confirmed: 'reattempt', 'address', 'prepaid', 'rto', 'opt_out' or None.
    """
    t = text.strip()
    low = t.lower()
    outcome = dict(conv["outcome"])
    state = conv["state"]

    if low in STOP_WORDS or low.startswith("stop"):
        return ["You won't get more messages from us about this order. Thank you."], "closed", outcome, "opt_out"
    if ABUSE.search(t):
        return ["Sorry for the trouble. A Dellivery team member will look into this. Thank you."], "closed", outcome, None

    if state == "confirming":
        if YES.search(t):
            return ["Done. Thank you, we've updated your delivery."], "resolved", outcome, outcome["action"]
        if NO.search(t):
            return ["No problem. Please tell us the correct details again."], "collecting", {}, None

    reason = conv["reason"]
    if re.search(r"never ordered|not ordered|order nahi|maine order nahi", low) or (reason == "CUSTOMER_REFUSED" and NO.search(t)):
        outcome = {"action": "rto", "reason": "customer says not ordered"}
        return ["Thanks. Should we return this order to the seller? Reply YES to confirm."], "confirming", outcome, None
    if "prepaid" in low or "online" in low or "upi" in low:
        outcome = {"action": "prepaid"}
        return ["Okay, we'll switch this order to prepaid so you can pay online. Reply YES to confirm."], "confirming", outcome, None

    pin = PINCODE.search(t)
    if reason == "ADDRESS_ISSUE" or pin:
        if not pin:
            return ["Please include the 6-digit pincode with your address."], "collecting", outcome, None
        outcome = {"action": "address", "line1": t, "landmark": "", "city": "", "pincode": pin.group(1)}
        return [f"We'll update your address to: {t}. Reply YES to confirm."], "confirming", outcome, None

    date, slot = pick_date(t), pick_slot(t)
    if date or slot:
        outcome = {"action": "reattempt", "date": date or outcome.get("date"), "slot": slot or outcome.get("slot")}
        if not outcome["date"]:
            return ["Which day works: today, tomorrow or the day after?"], "collecting", outcome, None
        if not outcome["slot"]:
            return ["Morning, afternoon or evening?"], "collecting", outcome, None
        return [f"We'll deliver on {outcome['date']} in the {outcome['slot']}. Reply YES to confirm."], "confirming", outcome, None

    return ["Sorry, I didn't get that. Please tell us a day and time for delivery, or send your full address with pincode."], state, outcome, None
