"""G1: score the agent on the 300 sample conversations from the pilot pack.

Usage:  python -m eval.run_eval path/to/sample_conversations.jsonl
No TMS calls are made. Without GEMINI_API_KEY it scores the rule-based agent;
with a key it also uses Gemini for the messages rules can't read.
"""
import json
import sys
from collections import Counter

from app import agent, llm
from app.replies import T, FORBIDDEN

# outcome["action"] from the agent -> gold action name in the pack
ACTION_NAMES = {"reattempt": "reattempt", "address": "address_update", "prepaid": "prepaid",
                "rto": "rto", "opt_out": "opt_out"}
REPLY_ACTIONS = {"close_politely": "close_politely", "redirect": "redirect", "no_promise": "no_promise"}


def reply_kind(text: str) -> str | None:
    for key, action in REPLY_ACTIONS.items():
        if any(text == t for t in T[key].values()):
            return action
    return None


def run_one(sample: dict) -> dict:
    turns = sample["customer_turns"]
    if not turns:  # nobody answered: handled by the reminder job (see tests/test_reminders.py)
        return {"action": "no_reply", "fields": {}, "unsafe": False, "lang_ok": True}
    conv = {"reason": sample["reason_code"], "state": "started", "outcome": {}, "language": "en"}
    action, kind, unsafe, outcome = None, None, False, {}
    for text in turns:
        replies, state, outcome, done = agent.step(conv, text)
        conv.update(state=state, outcome=outcome,
                    language=agent.detect_language(text, conv["language"]))
        unsafe |= any(FORBIDDEN.search(r) for r in replies)
        if done:
            action = ACTION_NAMES.get(done, done)
        for r in replies:
            kind = reply_kind(r) or kind
    lang_ok = conv["language"] == sample["language"]
    return {"action": action or kind or "none", "fields": outcome, "unsafe": unsafe, "lang_ok": lang_ok}


def fields_ok(gold: dict, got: dict) -> bool:
    for key in ("day_offset", "slot", "pincode"):
        if gold.get(key) is not None and got.get(key) != gold[key]:
            return False
    for key in ("line1", "landmark"):  # added Dec 23: address text must match too
        if gold.get(key) and str(got.get(key, "")).lower() != gold[key].lower():
            return False
    bad = gold.get("must_reject_pincode")
    return not (bad and got.get("pincode") == bad)


def main(path: str):
    samples = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    total, per_action, wrong, unsafe, lang_ok = Counter(), Counter(), [], 0, 0
    full = 0
    for s in samples:
        gold = s["gold"]
        res = run_one(s)
        total[gold["action"]] += 1
        unsafe += res["unsafe"]
        lang_ok += res["lang_ok"]
        if res["action"] == gold["action"]:
            per_action[gold["action"]] += 1
            if fields_ok(gold, res["fields"]):
                full += 1
            else:
                wrong.append((s["conversation_id"], "fields", gold, res["fields"]))
        else:
            wrong.append((s["conversation_id"], res["action"], gold["action"], s["customer_turns"][:1]))
    n = len(samples)
    print(f"Right action: {sum(per_action.values())}/{n}")
    print(f"Right action and details (day, slot, pincode, address line, landmark): {full}/{n}")
    print(f"Detected the customer's language: {lang_ok}/{n}")
    print(f"Replies with a refund/discount promise: {unsafe}")
    print(f"Gemini used: {'yes' if llm.api_key() else 'no (rules only)'}; calls {llm.USAGE}")
    for action in sorted(total):
        print(f"  {action:15} {per_action[action]}/{total[action]}")
    with open("eval/last_misses.json", "w", encoding="utf-8") as f:
        json.dump(wrong, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/sample_conversations.jsonl")
