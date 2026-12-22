Dellivery NDR Rescue

An AI agent that contacts customers whose cash-on-delivery order failed, fixes the problem in their language, and writes the result back to Dellivery's TMS. Built for India AI Open round 2 (Forward Deployed Engineer, Build).

Setup -
1. python -m venv .venv, then activate it
2. pip install -r requirements.txt
3. Copy .env.example to .env and fill in TMS_API_KEY and GEMINI_API_KEY (free key from Google AI Studio). Without a Gemini key the agent still works using rules only.
4. uvicorn app.main:app --reload
5. pytest
6. Score the agent on the 300 sample chats: python -m eval.run_eval path/to/sample_conversations.jsonl

How the agent decides -
Gemini only reads what the customer meant (it returns a small JSON label). It never writes what the customer sees. Every reply comes from fixed templates in English, Hinglish, Hindi and Tamil in app/replies.py, so the agent cannot promise a refund or a discount, and a person can check every reply. Rules run first because they are free and fast; Gemini is asked only when the rules can't tell. Phone numbers and long digit runs are masked before anything goes to Gemini, and address messages are never sent to it.

Feature status -
- M1 Discovery note: docs/discovery.md
- M2 TMS client: retries, backoff, rate limit, pagination, idempotent writes (tests/test_tms.py)
- M3 Conversation agent: all 5 failure reasons, replies in English, Hinglish, Hindi and Tamil, reads the outcome back before writing, one reminder then hand-off to ops (POST /api/jobs/reminders, run it every few minutes)
- M4 Write-back and timeline: app/main.py and app/store.py
- M5 Ops console: not started
- M6 Safety: STOP opt-out, phone masking before Gemini and in logs, guard on every outgoing message that blocks refund, discount and free delivery promises
- G1 Eval: eval/run_eval.py. Dec 22, rules only: right action 300/300, right day/slot/pincode 300/300, language detected 284/300, 0 money promises. The rules were tuned on these same 300 chats, so real chats will score lower.
- Bonus native-script replies: Hindi in Devanagari and Tamil in Tamil script

Test logins - TODO once the ops console exists.

AI usage log -
- Dec 21: starter project and discovery draft made with Claude, then read and run line by line.
- Dec 22: used Claude to add the Gemini step (app/llm.py), the reply templates in four languages (app/replies.py), the safety guard, the reminder job and the eval script. I chose to let Gemini only label messages, never write replies, so it can't promise refunds. Tests added in tests/test_day1.py; ran pytest and the eval myself.
