Dellivery NDR Rescue

An AI agent that contacts customers whose cash-on-delivery order failed, fixes the problem in their language, and writes the result back to Dellivery's TMS. Built for India AI Open round 2 (Forward Deployed Engineer, Build).

Setup -

1. python -m venv .venv, then activate it
2. pip install -r requirements.txt
3. Copy .env.example to .env and fill in TMS\_API\_KEY, GEMINI\_API\_KEY (free key from Google AI Studio) and OPS\_PASSWORD. Without a Gemini key the agent still works using rules only.
4. uvicorn app.main:app --reload, then open http://127.0.0.1:8000/ops for the ops console and http://127.0.0.1:8000/chat for the demo chat
5. pytest
6. Score the agent on the 300 sample chats: python -m eval.run\_eval path/to/sample\_conversations.jsonl

Deploy (Render) -

1. In Render: New, Blueprint, pick this repo. render.yaml sets the build, start command and settings.
2. Enter TMS\_API\_KEY, GEMINI\_API\_KEY and OPS\_PASSWORD when Render asks. They live only in Render.
3. The app runs the NDR poller and the reminder job every 5 minutes (JOBS\_EVERY\_MIN). On the free plan the app sleeps when idle and the SQLite file resets on each deploy, which is fine for the pilot.

Architecture: see ARCHITECTURE.md.

How the agent decides -
Gemini only reads what the customer meant (it returns a small JSON label). It never writes what the customer sees. Every reply comes from fixed templates in English, Hinglish, Hindi and Tamil in app/replies.py, so the agent cannot promise a refund or a discount, and a person can check every reply. Rules run first because they are free and fast; Gemini is asked only when the rules can't tell. Phone numbers and long digit runs are masked before anything goes to Gemini, and address messages are never sent to it.

How an address gets fixed -

1. The agent reads the house number and street, the landmark and the pincode from the customer's message (app/agent.py, parse\_address), and asks only for what is missing.
2. Before reading the address back, it asks the TMS whether it delivers to that pincode (GET /v1/pincodes/{pincode}). If not, the customer is asked for another pincode, and the refused one is never accepted again in that chat. Answers are cached, to save the 30-requests-a-minute budget.
3. The customer sees the full address, with the city from the TMS, and says yes.
4. The address is written with POST /v1/shipments/{awb}/address and an Idempotency-Key made from the shipment and the address, so retries after a lost response can't write it twice.
5. If the TMS refuses the address, the agent asks for the pincode again. If the TMS is down after all retries, the customer is told the team will finish it and the chat goes to the desk. The agent never says "done" unless the write worked.

Check the pincode endpoint -
The sandbox docs don't show the pincode answer's fields, so app/tms.py (read\_serviceability) accepts the common names. To see the real answer once, in PowerShell with your key:
Invoke-RestMethod -Uri "https://d2fx6o52qv8n2b.cloudfront.net/v1/pincodes/560038" -Headers @{Authorization = "Bearer $env:TMS\_API\_KEY"} | ConvertTo-Json

Feature status -

* M1 Discovery note: docs/discovery.md
* M2 TMS client: retries, backoff, rate limit, pagination, idempotent writes (tests/test\_tms.py)
* M3 Conversation agent: all 5 failure reasons, address capture over several messages (house number, landmark, pincode), replies in English, Hinglish, Hindi and Tamil, reads the outcome back before writing, one reminder then hand-off to ops (POST /api/jobs/reminders, run it every few minutes)
* M4 Write-back and timeline: app/main.py and app/store.py. Failed writes are never reported to the customer as done; a refused address asks for the pincode again, an outage hands the chat to the desk.
* M5 Ops console: /ops (app/static/ops.html, API under /api/ops). Live list refreshed every 5 seconds with filters for state, failure reason, language, desk or bot, and AWB search. Conversation view with messages and the shipment timeline. Take over and hand back: while the desk has a chat the bot stays quiet (STOP still works), and desk messages go through the same no-refund guard. Metrics: conversations, rescued, rescue rate, returned, opted out, with the desk, failed TMS writes, median minutes to resolve. Phone numbers are masked in the console.
* M6 Safety: STOP opt-out, phone masking before Gemini and in logs, guard on every outgoing message that blocks refund, discount and free delivery promises
* Cost per rescue (G1): Gemini tokens are logged on the timeline for every call, and the console shows the AI cost in rupees and the cost per rescued shipment (prices and the rupee rate are set in .env). Thinking is switched off for the labelling call, since thinking tokens are billed as output.
* NDR feed poller: POST /api/jobs/poll or every JOBS\_EVERY\_MIN minutes. Opens a chat for each new AWB and never contacts a known one again.
* G2 Per-brand settings: app/brands.json sets, per brand, whether online payment may be offered and the reminder wait; the greeting names the brand in all four languages, and the console shows and filters by brand. The values in the file are examples, to be confirmed with each brand. A different file can be used with BRANDS\_PATH.
* Demo chat: /chat, a WhatsApp-style page that stands in for WhatsApp and uses the same /api/eval endpoints as AccioJob's tests. It can create a fresh test NDR in the sandbox with your own key.
* G1 Eval: eval/run\_eval.py. Dec 23, rules only: right action 300/300, right details 300/300 (day, slot, pincode, and from Dec 23 also the address line and landmark), language detected 284/300, 0 money promises. The rules were tuned on these same 300 chats, so real chats will score lower.
* Bonus pincode check: every pincode is checked against the TMS before the address is read back or written (tests/test\_day2.py)
* Bonus native-script replies: Hindi in Devanagari and Tamil in Tamil script

Live link - https://ndrrescue.onrender.com (free plan: the first request after a quiet spell can take about a minute)

Test logins -

* Ops console: https://ndrrescue.onrender.com/ops, username ops, password JesusisGod@444
* Demo chat: https://ndrrescue.onrender.com/chat needs no login; paste a TMS sandbox key (POST /v1/sandbox/tenants gives one).
* AccioJob test hooks: POST https://ndrrescue.onrender.com/api/eval/conversations and /api/eval/conversations/{id}/messages

AI usage log -

* Dec 21: starter project and discovery draft made with Claude, then read and run line by line.
* Dec 22: used Claude to add the Gemini step (app/llm.py), the reply templates in four languages (app/replies.py), the safety guard, the reminder job and the eval script. I chose to let Gemini only label messages, never write replies, so it can't promise refunds. Tests added in tests/test\_day1.py; ran pytest and the eval myself.
* Dec 23: used Claude to add the address flow (house number, landmark and pincode over several messages), the TMS pincode check with caching, and safer write-back handling (refused address asks again, TMS outage goes to the desk). I chose to check the pincode before the read-back so the customer never confirms an address we can't deliver to. Tests added in tests/test\_day2.py; ran pytest and the eval myself.
* Dec 24: used Claude to add the ops console (list with filters, conversation view, human takeover and hand-back, metrics) and the desk login. I chose a single page with plain JavaScript instead of a frontend framework, so there's nothing extra to build or deploy, and customer text is always shown as plain text so it can't run code in the console. Tests added in tests/test\_day3.py; ran pytest myself.
* Dec 25: used Claude to add cost per rescue (token logging and rupee cost in the console), the NDR feed poller with background jobs, the demo chat page, the Render blueprint and ARCHITECTURE.md. I chose to switch off Gemini's thinking for the labelling call and default to Flash-Lite, since the job is a short label and thinking tokens are billed. Tests added in tests/test\_day4.py; ran pytest myself.
* Dec 26: used Claude to add per-brand settings (G2): brand name in the greeting, online payment on or off per brand, a per-brand reminder wait, and brand in the console. I chose a JSON file over database settings so a brand change is a reviewed commit, and a broken file falls back to defaults instead of stopping the agent. Tests added in tests/test\_day5.py; ran pytest myself.

