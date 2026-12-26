Architecture - Dellivery NDR Rescue

One Python service (FastAPI) with a SQLite database. It talks to Dellivery's TMS sandbox and, when a key is set, to Gemini.

Diagram -

```mermaid
flowchart LR
    TMS[(Dellivery TMS sandbox)] -- GET /v1/ndr, polled --> Poller[NDR poller]
    Poller --> Store[(SQLite: conversations, messages, timeline)]
    Customer((Customer)) <-- web chat /chat --> API[FastAPI app]
    API --> Agent[agent.py: rules first]
    Agent -- only when rules can't tell, phone numbers masked --> Gemini[Gemini: intent label only]
    Agent --> Replies[replies.py templates + guard]
    API -- pincode check, idempotent writes --> TMS
    API --> Store
    Desk((NDR desk)) <-- /ops, login --> API
    Jobs[Reminder job] --> Store
```

The same in plain text:

TMS --(poll NDRs)--> poller --> SQLite <-- FastAPI app <--> customer web chat
FastAPI app --> agent (rules, then Gemini label) --> fixed reply templates + guard
FastAPI app --(pincode check, writes with Idempotency-Key)--> TMS
Ops console (/ops) <--> FastAPI app <--> SQLite; reminder job --> SQLite

Data model (SQLite, app/store.py) -
- conversations: id, awb, brand, reason (NDR reason code), language, state (started, collecting, confirming, resolved, closed, handed_to_ops), outcome (JSON: action plus date and slot, or address fields, rejected pincodes), human_takeover, reminders_sent, last_agent_at, last_customer_at, ndr_city, created_at, updated_at, resolved_at.
- messages: id, conversation_id, sender (customer, agent or ops), text, created_at.
- timeline: id, awb, event (ndr_received, pincode_checked, llm_usage, tms_<action>_ok or _failed, reminder_sent, human_takeover, handed_to_ops and so on), detail (JSON), created_at. One shipment's full story in order; metrics and cost per rescue are computed from it.

Flow of one failed delivery -
1. The poller (POST /api/jobs/poll, or every JOBS_EVERY_MIN minutes in the background) reads open NDRs from GET /v1/ndr, page by page. Polling is the source of truth because the webhook drops events. Each new AWB gets a conversation and a greeting in the customer's language. An AWB we already know is never contacted again, so STOP holds.
2. Each customer message goes to app/agent.py (step). Rules run first. Only if the rules can't tell what the customer wants does app/llm.py ask Gemini for a JSON label, with phone numbers masked and thinking switched off. Address messages never go to Gemini.
3. The agent fills a structured outcome (reattempt date and slot, corrected address, prepaid, or return to seller) and reads it back. Nothing is written until the customer says yes. For addresses, the pincode is checked with GET /v1/pincodes/{pincode} before the read-back.
4. On yes, app/main.py (write_back) calls the TMS through app/tms.py, then replies. A reply only says "done" if the write worked.
5. Every step lands on the shipment's timeline (app/store.py), which the ops console shows.
6. The reminder job sends one reminder to a silent customer, then hands the chat to the desk.

Files -
- app/tms.py: TMS client. Retries 5xx and dropped connections with backoff, keeps to 30 requests a minute and honours Retry-After on 429, follows next_page, and sends an Idempotency-Key on every write. The key is a hash of AWB, action and payload, so a retry after a lost response can't book twice.
- app/agent.py: the conversation logic, free of network calls (the pincode check is passed in), so it can be tested on its own.
- app/replies.py: every customer-facing line, in English, Hinglish, Hindi (Devanagari) and Tamil, plus guard(), which blocks refund, discount and free-delivery promises on every outgoing message, the desk's included.
- app/llm.py: the Gemini call, masking and token counting.
- app/brands.py and app/brands.json: per-brand settings (brand name in the greeting, whether online payment may be offered, reminder wait).
- app/store.py: SQLite tables for conversations, messages and the timeline, plus the console list and metrics.
- app/main.py: the web app. AccioJob's test hooks (/api/eval/*), the ops console API (/api/ops/*, behind a login), the jobs, the demo chat and the cost metrics.
- app/static/ops.html and chat.html: the console and the demo chat, plain HTML and JavaScript. Customer text is always set as plain text, never as HTML.
- eval/run_eval.py: scores the agent on the 300 sample conversations.

Decisions and trade-offs -
- The AI only labels, never writes replies. Fixed templates mean no promises in the brand's name and replies a native speaker can check. The cost is less natural wording.
- Rules before AI: free, fast and predictable for the common replies; Gemini handles the long tail. Most of the 300 samples need no AI call.
- SQLite: enough for a 5-day pilot and one instance. On Render's free plan the file resets on each deploy, so a real rollout would move to Postgres.
- Jobs in a background thread instead of a separate worker or cron: Render's free plan has no cron. With more than one instance this would need a lock or a real scheduler.
- Basic auth with one desk login: fine for a pilot; a real desk needs one login per agent and an audit of who took over what (the timeline already records it).

Safety -
- PII: phone numbers masked before Gemini, in logs and in the console; addresses never sent to Gemini.
- No money promises: templates plus guard() on every outgoing message.
- STOP: calls the TMS opt-out endpoint, closes the chat for good, and the desk can't message that customer afterwards.
- TMS sandbox: rate limit kept, retries spaced out, idempotent writes, pincode checked before an address write.
