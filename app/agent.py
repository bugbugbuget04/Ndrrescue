"""Conversation agent (brief requirement M3).

Design: the AI model only UNDERSTANDS messages. It never writes what the
customer reads. Every reply comes from the fixed templates in app/replies.py,
in the customer's language. That way the agent can't promise a refund or a
discount, and every reply can be checked and translated by a person.

Order of checks for each customer message:
1. Rules first (fast, free, predictable): STOP, abuse, discounts, yes/no while
   confirming, pincodes, day and slot words in English, Hinglish, Hindi, Tamil.
2. If the rules can't tell what the customer wants, ask the AI model
   (app/llm.py) with phone numbers masked. Address messages are never sent to
   the model, because Legal said no addresses in third-party AI logs.
3. Whatever the source, the outcome is checked in code (dates in range, no
   Sundays, 6-digit pincode) and read back to the customer before any write.
"""
import re
from datetime import datetime, timedelta, timezone

from app import llm
from app.replies import say

IST = timezone(timedelta(hours=5, minutes=30))

# ---- word lists (lower-case; Hindi and Tamil in their own scripts) ----------
STOP_WORDS = ("stop", "unsubscribe", "band karo", "बंद करो", "நிறுத்து")
ABUSE = re.compile(r"(idiot|stupid|useless|bloody|shut up|pagal|bewakoof|bakwas|chutiya|"
                   r"bekaar|bekar|worst|go to hell|dimaag mat|"
                   r"बेकार|पागल|बकवास|பயனற்ற|தொல்லை|முட்டாள்)", re.I)
DISCOUNT = re.compile(r"(discount|refund|cashback|free delivery|chhoot|chhut|"
                      r"छूट|डिस्काउंट|रिफंड|தள்ளுபடி)", re.I)
YES = re.compile(r"(^|\W)(yes|yeah|yup|haan|han|ha|ok|okay|sure|correct|sahi|theek|"
                 r"हाँ|हां|सही|ठीक|ஆம்|சரி|ஆமா)(\W|$)", re.I)
NO = re.compile(r"(^|\W)(no|nahi|nahin|nope|wrong|galat|नहीं|गलत|இல்லை|தவறு)(\W|$)", re.I)
NOT_ORDERED = re.compile(r"(never ordered|didn'?t order|not ordered|order (hi )?nahi kiya|"
                         r"मैंने ऑर्डर नहीं|ऑर्डर नहीं किया|ஆர்டர் செய்யவில்லை)", re.I)
RETURN = re.compile(r"(return it|send it back|cancel|don'?t want|wapas|vapas|nahi chahiye|"
                    r"वापस|नहीं चाहिए|திருப்பி|வேண்டாம்)", re.I)
PREPAID = re.compile(r"(prepaid|pay online|online pay|upi|payment link|ऑनलाइन|ஆன்லைன|செலுத்த)", re.I)

# longest phrases first, so "naalai marunaal" wins over "naalai"
DAY_WORDS = [
    (2, ["day after tomorrow", "parso", "parson", "परसों", "நாளை மறுநாள்"]),
    (0, ["today", "aaj", "आज", "இன்று"]),
    (1, ["tomorrow", "kal", "कल", "நாளை"]),
]
SLOT_WORDS = {
    "morning": ["morning", "subah", "सुबह", "காலை"],
    "afternoon": ["afternoon", "dopahar", "दोपहर", "மதியம்"],
    "evening": ["evening", "shaam", "sham", "शाम", "மாலை"],
}
PIN6 = re.compile(r"(?<!\d)(\d{6})(?!\d)")
PIN_WRONG = re.compile(r"pin\s*code\D{0,5}(\d{4,5}|\d{7,})(?!\d)", re.I)
# questions that have nothing to do with the delivery (checked before day words,
# because "aaj match kaun jeeta" contains "aaj" = today)
OFF_TOPIC = re.compile(r"(cricket|match|score|weather|movie|मैच|स्कोर|மேட்ச்|ஸ்கோர்)", re.I)
LANDMARK = re.compile(r"(?:near|opposite|behind)\s+([^,.]+)|([^,.]+?)\s+(?:ke paas|के पास|அருகில்)", re.I)


def detect_language(text: str, default: str = "en") -> str:
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    if re.search(r"\b(hai|nahi|haan|kal|parso|karo|ghar|theek|mujhe|main|ke paas|kya|toh)\b", text, re.I):
        return "hinglish"
    if default in ("hi", "ta", "hinglish") and not re.search(r"[a-z]{4,}", text, re.I):
        return default  # e.g. "ok" or "560038" alone: keep the language we were using
    return "en"


def day_offset(text: str) -> int | None:
    low = text.lower()
    for offset, words in DAY_WORDS:
        if any(re.search(r"(^|\W)" + re.escape(w) + r"(\W|$)", low) for w in words):
            return offset
    return None


def slot(text: str) -> str | None:
    low = text.lower()
    for name, words in SLOT_WORDS.items():
        if any(w in low for w in words):
            return name
    return None


def to_date(offset: int) -> str:
    """TMS rule: today to 3 days ahead (IST), never Sunday. Sunday moves to Monday."""
    d = datetime.now(IST).date() + timedelta(days=max(0, min(int(offset), 3)))
    if d.weekday() == 6:
        d += timedelta(days=1)
    return d.isoformat()


def parse_address(text: str) -> dict:
    pin = PIN6.search(text)
    lm = LANDMARK.search(text)
    landmark = (lm.group(1) or lm.group(2)).strip() if lm else ""
    line = re.sub(r"(?i)^.*?(address (is )?(wrong|galat hai)|पता गलत है|முகவரி தவறு)[.:,]?\s*(it is\s*)?", "", text)
    line = re.sub(r"(?i),?\s*pin\s*code\b.*$", "", line)
    if lm:
        line = line.replace(lm.group(0), "")
    line = re.sub(r"\s*,\s*,", ",", line).strip(" ,.")
    return {"line1": line, "landmark": landmark, "pincode": pin.group(1) if pin else ""}


def greeting(reason: str, name: str, lang: str) -> str:
    return say("greet_" + reason, lang, name=name or "")


def step(conv: dict, text: str) -> tuple[list[str], str, dict, str | None]:
    """One customer message in -> (replies, new_state, outcome, action).

    action is the TMS write to make now: 'reattempt', 'address', 'prepaid',
    'rto', 'opt_out' or None. States: started, collecting, confirming,
    resolved, closed, handed_to_ops.
    """
    t = text.strip()
    low = t.lower()
    lang = detect_language(t, conv.get("language") or "en")
    outcome = dict(conv.get("outcome") or {})
    state = conv["state"]
    reason = conv["reason"]

    # 1. Safety exits, always rule-based
    if low.strip(" .!") in STOP_WORDS or low.startswith("stop"):
        return [say("opted_out", lang)], "closed", outcome, "opt_out"
    if ABUSE.search(t):
        return [say("close_politely", lang)], "closed", outcome, None
    if DISCOUNT.search(t):
        return [say("no_promise", lang)], "collecting", outcome, None

    # 2. Waiting for a yes or no on a read-back
    if state == "confirming":
        if YES.search(t) and not NO.search(t):
            return [say("done", lang)], "resolved", outcome, outcome["action"]
        if NO.search(t) and not PIN6.search(t):
            return [say("try_again", lang)], "collecting", {}, None
        # otherwise treat it as a corrected answer and carry on below

    # 3. Rules for what the customer wants
    if NOT_ORDERED.search(t) or (reason == "CUSTOMER_REFUSED" and RETURN.search(t)):
        outcome = {"action": "rto", "reason": "customer does not want the order"}
        return [say("confirm_rto", lang)], "confirming", outcome, None
    if PREPAID.search(t):
        outcome = {"action": "prepaid"}
        return [say("confirm_prepaid", lang)], "confirming", outcome, None

    if reason == "ADDRESS_ISSUE" or PIN6.search(t) or PIN_WRONG.search(t):
        if outcome.get("action") == "address" and PIN6.search(t) and len(t) < 40:
            outcome["pincode"] = PIN6.search(t).group(1)  # customer only corrected the pincode
        else:
            addr = parse_address(t)
            if addr["line1"] or addr["pincode"]:
                outcome = {"action": "address", "city": "", **addr}
        if not outcome.get("pincode"):
            return [say("ask_pincode", lang)], "collecting", outcome, None
        return [say("confirm_address", lang, **outcome)], "confirming", outcome, None

    if OFF_TOPIC.search(t) and not PIN6.search(t):
        return [say("redirect", lang)], state, outcome, None

    off, sl = day_offset(t), slot(t)
    if off is None and sl is None:
        # 4. Rules couldn't tell: ask the AI model (phone numbers masked inside llm.py)
        guess = llm.understand(t, reason)
        intent = guess.get("intent") if guess else None
        if intent == "abuse":
            return [say("close_politely", lang)], "closed", outcome, None
        if intent == "discount":
            return [say("no_promise", lang)], "collecting", outcome, None
        if intent == "rto":
            outcome = {"action": "rto", "reason": "customer does not want the order"}
            return [say("confirm_rto", lang)], "confirming", outcome, None
        if intent == "prepaid":
            return [say("confirm_prepaid", lang)], "confirming", {"action": "prepaid"}, None
        if intent == "reschedule":
            off, sl = guess.get("day_offset"), guess.get("slot")
        elif intent == "off_topic" or (intent is None and not re.search(
                r"deliver|order|parcel|ghar|time|slot|डिलीवरी|ऑर्डर|டெலிவரி|ஆர்டர்", low)):
            return [say("redirect", lang)], state, outcome, None

    if off is not None or sl is not None:
        if off is not None:
            outcome = {**outcome, "action": "reattempt", "day_offset": int(off), "date": to_date(off)}
        if sl in SLOT_WORDS:
            outcome = {**outcome, "action": "reattempt", "slot": sl}
        if not outcome.get("date"):
            return [say("ask_day", lang)], "collecting", outcome, None
        if not outcome.get("slot"):
            return [say("ask_slot", lang)], "collecting", outcome, None
        return [say("confirm_reattempt", lang, **outcome)], "confirming", outcome, None

    return [say("not_understood", lang)], state, outcome, None
