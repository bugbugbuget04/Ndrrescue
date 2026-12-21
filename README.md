Dellivery NDR Rescue

An AI agent that contacts customers whose cash-on-delivery order failed, fixes the problem in their language, and writes the result back to Dellivery's TMS. Built for India AI Open round 2 (Forward Deployed Engineer, Build).

Setup -
1. python -m venv .venv, then activate it
2. pip install -r requirements.txt
3. Copy .env.example to .env and fill in TMS_API_KEY
4. uvicorn app.main:app --reload
5. pytest

Feature status -
- M1 Discovery note: draft in docs/discovery.md
- M2 TMS client: retries, backoff, rate limit, pagination, idempotent writes (tests in tests/test_tms.py)
- M3 Conversation agent: rule-based starter; LLM step for Hindi, Hinglish and Tamil next
- M4 Write-back and timeline: basic version in app/main.py and app/store.py
- M5 Ops console: not started
- M6 Safety: STOP opt-out and phone masking done; refund and discount guard next

Test logins - TODO once the ops console exists.

AI usage log -
- Dec 21: starter project and discovery draft made with Claude, then read and run line by line.
