Discovery note - Dellivery NDR Rescue

Sources - Client brief from Ritu Malhotra (Head of Last-Mile Operations), the kick-off call with Ritu, Karan (TMS engineer) and Fatima (NDR desk lead), and the pilot data: 2,000 NDR events and 300 sample conversations.

Problem -
About 18% of cash-on-delivery shipments fail on the first attempt (an NDR). A 40-person NDR desk in Gurugram calls customers from a spreadsheet and reaches only about 35% of them, often after the shipment is already marked for return. Each return to origin (RTO) costs the brand Rs 150 to 200 in two-way freight, and brands are leaving over RTO rates.

Users -
- Customers with a failed delivery: want it fixed in a few messages, in their language. North India mostly writes Hinglish in Roman script, Tamil Nadu mostly Tamil, older customers in UP and Bihar write Hindi in Devanagari. Some get angry or abusive.
- NDR desk agents (led by Fatima): need one screen with every conversation and the ability to take over any chat.
- Ritu, Head of Last-Mile Ops: needs rescued counts, time to resolve and cost per rescued shipment for finance.
- Karan, TMS team: the sandbox must not be broken or double-booked.
- Brands: no promises made in their name.

Today's process -
NDR raised by the courier -> desk agent picks it from a spreadsheet -> phone call (35% reached) -> agent updates the TMS by hand. No reminder logic, no record of the conversation, and calls often come too late.

What the data shows -
- Failure reasons in 2,000 NDRs: customer not reachable 757, address issue 462, future delivery requested 270, customer refused 266, cash not ready 245.
- Preferred language is missing for 613 of 2,000 customers, so the agent must detect the language from the reply.
- The 300 sample conversations include customers who never reply (21), want to opt out (15), are abusive or off-topic (38), or ask for discounts (17).

Success metrics (pilot targets from the brief) -
- RTO rate on pilot brands: from 31% to below 24% in 4 weeks.
- Re-attempt success: above 70%.
- Median time to resolve: under 2 hours. First contact within 30 minutes of the failed attempt.
- Cost per rescued shipment: under Rs 10 (Ritu's finance threshold).
- Agent quality: correct outcome on the 300 sample conversations. Baseline for the starter rule-based agent is 170 of 300 (57%).

In scope (5 days) -
- Poll the TMS NDR feed (50 per page, 30 requests a minute). The webhook drops events, so polling is the source of truth.
- Chat agent per failure reason in English, Hinglish, Hindi and Tamil: new slot (today to 3 days ahead, no Sundays, morning, afternoon or evening), corrected address with house number, landmark and a pincode checked against the TMS first, switch to prepaid (the TMS sends the payment link), or RTO when the customer insists they never ordered.
- Confirm every outcome with the customer before writing it. One reminder if there is no reply, then hand to the desk.
- Idempotent write-backs with an Idempotency-Key on every write, and a per-shipment timeline.
- Ops console: live list with filters, conversation view, human takeover, metrics.
- Safety: phone numbers and addresses masked before any AI call and in logs, no refunds, discounts or free delivery ever offered, STOP calls the opt-out endpoint and the customer is never messaged again.

Not in scope -
- Real WhatsApp Business API (a WhatsApp-style web chat stands in).
- Collecting payment ourselves (the TMS sends the link).
- Voice calls (bonus only, if time is left).

Risks and mitigations -
- Double re-attempt booked after a lost TMS response -> same Idempotency-Key on every retry of a write; couriers are penalised otherwise.
- Wrong slot or address written -> agent reads the outcome back and waits for a yes; desk can take over.
- Unserviceable pincode -> check the pincode endpoint before writing the address and ask again.
- Agent promises a discount or refund -> hard rule in the reply filter, tested on the 17 discount-seeking samples.
- Customer data reaching a third-party AI -> masking before every prompt (Legal requirement from the call).
- TMS outages and 500s -> retries with backoff; failed writes stay on the timeline for the desk.
