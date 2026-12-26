Changelog

Found in live testing - Dec 26, 2026
After submitting, I tested the live demo chat on Render with a real TMS sandbox key and found three problems in rescheduling.

1. "can you come on monday in the evening" was not understood. The agent only knew today, tomorrow and the day after, so a named weekday fell through and it asked for the day again.
2. "day after" (any casing, or "dayafter") got the off-topic reply, even though the agent itself offers "the day after". Only "day after tomorrow" was in the word list, and the Gemini fallback did not catch it.
3. After the customer said "no" to the read-back, every following "day after" hit problem 2, so the chat looked stuck.

Fix -
- app/agent.py: added "day after", "dayafter" and short forms of tomorrow (tmrw, tmr, tomo). Added weekday names in English, Hinglish, Hindi and Tamil, counted from today in IST.
- A weekday more than 3 days away, or Sunday, now gets a clear reply (new template day_out_of_range in app/replies.py) instead of being quietly moved to another date. A slot given with it is kept.
- tests/test_day6.py replays the live chat step by step, plus weekday, out-of-window, Sunday and Hindi/Tamil cases. All tests pass and the eval is still 300/300.

AI usage - used Claude to trace the cause from the transcript and write the fix and tests. I chose to refuse out-of-window weekdays with a clear message rather than clamp them, because a silent date change is worse than asking again.
