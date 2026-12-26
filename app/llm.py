"""Gemini step: understands free-form replies the rules can't read.

- Only used when GEMINI_API_KEY is set. Without a key, understand() returns
  None and the agent falls back to its rules, so tests never need a key.
- Phone numbers and other long digit runs are masked BEFORE the text leaves
  our server (Legal: no customer numbers in third-party AI logs). Address
  messages are never sent here at all (see agent.py).
- The model returns a small JSON label, never customer-facing text.
- Every call's token counts are kept in USAGE, for cost per rescue later.
"""
import json
import os
import re

import httpx

MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
# USD per 1M tokens. Defaults are Google's paid-tier prices for 2.5 Flash-Lite as
# shown on the Gemini API pricing page on Dec 25, 2026. Set your own in .env if
# you change the model; the free tier costs nothing.
PRICE_IN = float(os.getenv("GEMINI_INPUT_USD_PER_M", "0.10"))
PRICE_OUT = float(os.getenv("GEMINI_OUTPUT_USD_PER_M", "0.40"))
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
USAGE = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

PROMPT = """You label one customer chat message for a delivery company in India.
The delivery failed because: {reason}.
The message may be English, Hinglish, Hindi or Tamil.
Reply with JSON only: {{"intent": one of "reschedule", "prepaid", "rto", "discount",
"abuse", "off_topic", "unclear", "day_offset": 0-3 or null, "slot": "morning" |
"afternoon" | "evening" | null}}.
reschedule = wants a new delivery time. rto = does not want the order or never ordered it.
prepaid = wants to pay online. discount = asks for money off, refund or anything free.
off_topic = not about the delivery.
Message: {text}"""


def mask(text: str) -> str:
    """Hides phone numbers and any run of 5+ digits, keeping only the last 2."""
    return re.sub(r"\d[\d\s-]{4,}\d", lambda m: "#" * (len(m.group()) - 2) + m.group()[-2:], text)


def api_key() -> str:
    return os.getenv("GEMINI_API_KEY") or os.getenv("LLM_API_KEY") or ""


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return input_tokens / 1e6 * PRICE_IN + output_tokens / 1e6 * PRICE_OUT


def build_body(text: str, reason: str) -> dict:
    """The request sent to Gemini. Thinking is switched off (budget 0): labelling
    one short message doesn't need it, and thinking tokens are billed as output."""
    return {
        "contents": [{"parts": [{"text": PROMPT.format(reason=reason, text=mask(text))}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingBudget": 0}},
    }


def understand(text: str, reason: str, http: httpx.Client | None = None) -> dict | None:
    key = api_key()
    if not key:
        return None
    body = build_body(text, reason)
    try:
        client = http or httpx.Client(timeout=10)
        r = client.post(URL.format(model=MODEL), json=body, headers={"x-goog-api-key": key})
        r.raise_for_status()
        data = r.json()
        meta = data.get("usageMetadata", {})
        USAGE["calls"] += 1
        USAGE["input_tokens"] += meta.get("promptTokenCount", 0)
        USAGE["output_tokens"] += meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)
        out = json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None  # model down or odd answer: the rules' reply is used instead
    if out.get("intent") not in ("reschedule", "prepaid", "rto", "discount", "abuse", "off_topic", "unclear"):
        return None
    if out.get("day_offset") not in (0, 1, 2, 3, None):
        out["day_offset"] = None
    if out.get("slot") not in ("morning", "afternoon", "evening", None):
        out["slot"] = None
    return out
