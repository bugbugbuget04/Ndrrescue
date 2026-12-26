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

Address fixes (added Dec 23): the agent collects the house number, a landmark
and the pincode, asking only for what is missing. Before reading the address
back, it asks the TMS whether the pincode is serviceable (check_pincode,
passed in by main.py so this file stays free of network calls). An
unserviceable pincode is never written; the customer is asked for another.
"""
import re
from datetime import datetime, timedelta, timezone

from app import brands, llm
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
    (2, ["day after tomorrow", "day after", "dayafter", "day-after", "parso", "parson", "परसों", "நாளை மறுநாள்"]),
    (0, ["today", "aaj", "आज", "இன்று"]),
    (1, ["tomorrow", "tmrw", "tmr", "tomo", "kal", "कल", "நாளை"]),
]
# Monday=0 ... Sunday=6, as date.weekday() counts them
WEEKDAYS = [
    (0, ["monday", "somvar", "सोमवार", "திங்கள்"]),
    (1, ["tuesday", "tue", "tues", "mangalvar", "मंगलवार", "செவ்வாய்"]),
    (2, ["wednesday", "wed", "budhvar", "बुधवार", "புதன்"]),
    (3, ["thursday", "thu", "thur", "thurs", "guruvar", "veervar", "गुरुवार", "வியாழன்"]),
    (4, ["friday", "fri", "shukravar", "शुक्रवार", "வெள்ளி"]),
    (5, ["saturday", "shanivar", "शनिवार", "சனி"]),
    (6, ["sunday", "ravivar", "इतवार", "रविवार", "ஞாயிறு"]),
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
LANDMARK = re.compile(
    r"(?:\blandmark\s*(?:is|hai|:)?\s+|\b(?:near|opposite|opp|behind|next to)\s+|लैंडमार्क\s*:?\s*|அடையாளம்\s*:?\s*)([^,.।]+)"
    r"|([^,.।]+?)\s+(?:ke paas|ke pass|ke saamne|के पास|के सामने|அருகில்|எதிரில்)", re.I)
# "pincode 41102", "pin 411021", "पिनकोड 110016", "பின்கோடு 600020" (the digits are removed from line1)
PIN_PHRASE = re.compile(r"(?:\b(?:pin\s*code|pincode|pin)\b|पिन\s*कोड|पिनकोड|பின்\s*கோடு|பின்கோடு)\s*(?:is|hai|:|-)?\s*\d*", re.I)
DIGIT_RUN = re.compile(r"(?<![\w-])\d{4,8}(?![\w-])")  # pincodes, right or wrong length
ADDRESS_WORDS = re.compile(r"(flat|house|h\.?no|plot|door|road|street|st\b|sector|nagar|colony|lane|cross|"
                           r"main|apartment|apts?|block|floor|tower|phase|layout|gali|mohalla|village|"
                           r"मकान|गली|फ़्लैट|फ्लैट|தெரு|வீடு)", re.I)
INTRO = re.compile(r"^(?:it is|it's|its|full address|new address|correct address|address|sahi address|"
                   r"naya address|ye hai|yeh hai)\s*(?:is|hai)?\s*[:\-]?\s*", re.I)
ADDRESS_TALK = re.compile(r"(address|pata\b|पता|முகவரி)", re.I)


def is_stop(text: str) -> bool:
    low = text.strip().lower()
    return low.strip(" .!") in STOP_WORDS or low.startswith("stop")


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


def _today():
    return datetime.now(IST).date()


def _has_word(low: str, w: str) -> bool:
    if w.isascii():
        return bool(re.search(r"(^|\W)" + re.escape(w) + r"(\W|$)", low))
    return w in low  # Hindi and Tamil day names often carry a suffix (திங்கள்கிழமை, सोमवार को)


def weekday_offset(text: str) -> int | None:
    """Days from today until a named weekday ("monday" on a Saturday -> 2)."""
    low = text.lower()
    for idx, words in WEEKDAYS:
        if any(_has_word(low, w) for w in words):
            return (idx - _today().weekday()) % 7
    return None


def slot(text: str) -> str | None:
    low = text.lower()
    for name, words in SLOT_WORDS.items():
        if any(w in low for w in words):
            return name
    return None


def to_date(offset: int) -> str:
    """TMS rule: today to 3 days ahead (IST), never Sunday. Sunday moves to Monday."""
    d = _today() + timedelta(days=max(0, min(int(offset), 3)))
    if d.weekday() == 6:
        d += timedelta(days=1)
    return d.isoformat()


def looks_like_address(line: str) -> bool:
    return bool(re.search(r"\d", line) or ADDRESS_WORDS.search(line))


def parse_address(text: str) -> dict:
    """Pulls line1, landmark and a 6-digit pincode out of one message.

    Works on sentences: "The address is wrong. It is Flat 302, ..." keeps only
    the sentence with the address in it. Any field it can't find is "".
    """
    pin = PIN6.search(text)
    sentences = [x for x in re.split(r"[.।:]\s+|[.।]$", text) if x.strip()]
    useful = [x for x in sentences if re.search(r"\d", x) or LANDMARK.search(x)]
    body = ", ".join(useful) if useful else text
    lm = LANDMARK.search(body)
    landmark = (lm.group(1) or lm.group(2)).strip(" ,") if lm else ""
    if lm:
        body = body.replace(lm.group(0), ",")
    body = DIGIT_RUN.sub(",", PIN_PHRASE.sub(",", body))
    parts = []
    for piece in body.split(","):
        piece = INTRO.sub("", piece.strip()).strip(" -")
        if piece:
            parts.append(piece)
    line1 = ", ".join(parts)
    if not looks_like_address(line1):
        line1 = ""  # e.g. "Sorry, 411021 hai" carries only a pincode
    return {"line1": line1, "landmark": landmark, "pincode": pin.group(1) if pin else ""}


def address_step(conv: dict, text: str, lang: str, outcome: dict, check_pincode=None):
    """Collects an address over one or more messages, then checks the pincode."""
    if outcome.get("action") != "address":
        outcome = {"action": "address", "line1": "", "landmark": "", "pincode": "",
                   "city": conv.get("ndr_city") or "", "rejected_pincodes": []}
    outcome = {**outcome, "rejected_pincodes": list(outcome.get("rejected_pincodes") or [])}
    waiting = outcome.get("waiting_for")
    addr = parse_address(text)

    # a short answer to the question we just asked counts as that field
    if waiting == "landmark" and not addr["landmark"] and not addr["pincode"]:
        if NO.search(text) and len(text) < 30:
            addr["landmark"] = "-"  # customer says there's no landmark
        else:
            addr["landmark"] = re.sub(r"(?i)^(near|opposite|opp|behind|landmark)\s+", "", text.strip(" .,"))
            addr["line1"] = ""
    if waiting == "house" and addr["line1"] and outcome.get("line1") and not re.search(r"\d", outcome["line1"]):
        addr["line1"] = f"{addr['line1']}, {outcome['line1']}"  # house number added to the street we had

    for key in ("line1", "landmark", "pincode"):
        if addr[key]:
            outcome[key] = addr[key]
    if addr["pincode"] and addr["pincode"] in outcome["rejected_pincodes"]:
        outcome["pincode"] = ""  # the same pincode the TMS already turned down

    if not outcome["line1"] or not re.search(r"\d", outcome["line1"]):
        outcome["waiting_for"] = "house"
        return [say("ask_house", lang)], "collecting", outcome, None
    if not outcome["landmark"]:
        outcome["waiting_for"] = "landmark"
        return [say("ask_landmark", lang)], "collecting", outcome, None
    if not outcome["pincode"]:
        outcome["waiting_for"] = "pincode"
        return [say("ask_pincode", lang)], "collecting", outcome, None

    info = check_pincode(outcome["pincode"]) if check_pincode else None
    if info and info.get("serviceable") is False:
        bad = outcome["pincode"]
        outcome["rejected_pincodes"].append(bad)
        outcome.update(pincode="", waiting_for="pincode")
        return [say("pincode_not_served", lang, pincode=bad)], "collecting", outcome, None
    if info and info.get("city"):
        outcome["city"] = info["city"]
    outcome["pincode_checked"] = bool(info and info.get("serviceable"))
    outcome.pop("waiting_for", None)
    city_part = f"{outcome['city']}, " if outcome.get("city") else ""
    return ([say("confirm_address", lang, city_part=city_part, **outcome)],
            "confirming", outcome, None)


# where the brand goes in each language's greeting (G2)
BRAND_IN_GREETING = {
    "en": ("this is Dellivery", "this is Dellivery, delivering your {brand} order"),
    "hinglish": ("Dellivery se message hai", "Dellivery se message hai, aapke {brand} order ke baare mein"),
    "hi": ("यह Dellivery है", "यह Dellivery है, आपके {brand} ऑर्डर के बारे में"),
    "ta": ("இது Dellivery", "இது Dellivery, உங்கள் {brand} ஆர்டர் பற்றி"),
}


def greeting(reason: str, name: str, lang: str, brand: str = "") -> str:
    text = say("greet_" + reason, lang, name=name or "")
    if brand and lang in BRAND_IN_GREETING:
        old, new = BRAND_IN_GREETING[lang]
        text = text.replace(old, new.format(brand=brand), 1)
    return text


def prepaid_reply(conv: dict, lang: str, outcome: dict):
    """Offers the switch to online payment only if the brand allows it (G2)."""
    cfg = brands.settings(conv.get("brand"))
    if not cfg["allow_prepaid"]:
        return [say("no_prepaid", lang, brand=cfg["name"] or "This brand")], "collecting", outcome, None
    return [say("confirm_prepaid", lang)], "confirming", {"action": "prepaid"}, None


def step(conv: dict, text: str, check_pincode=None) -> tuple[list[str], str, dict, str | None]:
    """One customer message in -> (replies, new_state, outcome, action).

    action is the TMS write to make now: 'reattempt', 'address', 'prepaid',
    'rto', 'opt_out' or None. States: started, collecting, confirming,
    resolved, closed, handed_to_ops.

    check_pincode(pincode) -> {"serviceable": bool, "city": str} or None is
    called before an address is read back (see TMSClient.check_pincode).
    """
    t = text.strip()
    low = t.lower()
    lang = detect_language(t, conv.get("language") or "en")
    outcome = dict(conv.get("outcome") or {})
    state = conv["state"]
    reason = conv["reason"]

    # 0. Chat already finished: opted-out or closed customers get nothing more,
    #    and the desk owns chats handed to ops
    if state in ("closed", "handed_to_ops"):
        return [], state, outcome, None

    # 1. Safety exits, always rule-based
    if is_stop(t):
        return [say("opted_out", lang)], "closed", outcome, "opt_out"
    if state == "resolved":
        return [say("already_done", lang)], "resolved", outcome, None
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
        return prepaid_reply(conv, lang, outcome)

    if OFF_TOPIC.search(t) and not re.search(r"\d", t):
        return [say("redirect", lang)], state, outcome, None

    # address messages never go to the AI model (Legal)
    if (reason == "ADDRESS_ISSUE" or outcome.get("action") == "address" or PIN6.search(t)
            or PIN_WRONG.search(t) or ADDRESS_TALK.search(t)):
        return address_step(conv, t, lang, outcome, check_pincode)

    off, sl = day_offset(t), slot(t)
    if off is None:
        wd = weekday_offset(t)
        if wd is not None:
            if wd > 3 or (_today() + timedelta(days=wd)).weekday() == 6:
                # a named day outside the TMS window: say what we can do, keep the slot
                if sl in SLOT_WORDS:
                    outcome = {**outcome, "action": "reattempt", "slot": sl}
                outcome.pop("date", None)
                outcome.pop("day_offset", None)
                return [say("day_out_of_range", lang)], "collecting", outcome, None
            off = wd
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
            return prepaid_reply(conv, lang, outcome)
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
