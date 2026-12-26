"""SQLite storage: conversations, messages and a per-shipment timeline (M4).

Every important thing that happens to a shipment (NDR received, message sent,
outcome collected, TMS write done or failed) is added to `timeline`, so the ops
console can show the full story of one shipment in order.
"""
import json
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, awb TEXT, reason TEXT, language TEXT,
  state TEXT, outcome TEXT, human_takeover INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT,
  sender TEXT, text TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT, awb TEXT, event TEXT,
  detail TEXT, created_at REAL);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        # added Dec 22 for the reminder; ALTER keeps databases made by the Dec 21 version working
        # ndr_city added Dec 23: the city on the NDR, used when the pincode check gives none
        # resolved_at added Dec 24, for the time-to-resolve metric
        for col in ("reminders_sent INTEGER DEFAULT 0", "last_agent_at REAL", "last_customer_at REAL",
                    "ndr_city TEXT", "resolved_at REAL", "brand TEXT"):
            try:
                self.db.execute(f"ALTER TABLE conversations ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # column already there
        self.db.commit()

    def new_conversation(self, awb: str, reason: str, language: str, city: str = "", brand: str = "") -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        self.db.execute("INSERT INTO conversations (id, awb, reason, language, state, outcome, "
                        "human_takeover, created_at, updated_at, ndr_city, brand) VALUES (?,?,?,?,?,?,0,?,?,?,?)",
                        (cid, awb, reason, language, "started", None, now, now, city, brand))
        self.db.commit()
        return cid

    def get_conversation(self, cid: str) -> dict | None:
        row = self.db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        if not row:
            return None
        c = dict(row)
        c["outcome"] = json.loads(c["outcome"]) if c["outcome"] else {}
        return c

    def update_conversation(self, cid: str, state: str, outcome: dict, language: str | None = None):
        now = time.time()
        self.db.execute("UPDATE conversations SET state=?, outcome=?, updated_at=?, "
                        "language=COALESCE(?, language), "
                        "resolved_at=CASE WHEN ?='resolved' AND resolved_at IS NULL THEN ? ELSE resolved_at END "
                        "WHERE id=?",
                        (state, json.dumps(outcome), now, language, state, now, cid))
        self.db.commit()

    def add_message(self, cid: str, sender: str, text: str):
        now = time.time()
        self.db.execute("INSERT INTO messages (conversation_id, sender, text, created_at) "
                        "VALUES (?,?,?,?)", (cid, sender, text, now))
        col = "last_customer_at" if sender == "customer" else "last_agent_at"
        self.db.execute(f"UPDATE conversations SET {col}=? WHERE id=?", (now, cid))
        self.db.commit()

    def waiting_on_customer(self, cutoff: float) -> list[dict]:
        """Open conversations whose last agent message (before `cutoff`, a timestamp) got no answer."""
        rows = self.db.execute(
            "SELECT * FROM conversations WHERE state IN ('started','collecting','confirming') "
            "AND human_takeover=0 AND last_agent_at < ? "
            "AND (last_customer_at IS NULL OR last_customer_at < last_agent_at)",
            (cutoff,)).fetchall()
        return [dict(r) for r in rows]

    def mark_reminder(self, cid: str):
        self.db.execute("UPDATE conversations SET reminders_sent = reminders_sent + 1 WHERE id=?", (cid,))
        self.db.commit()

    def set_state(self, cid: str, state: str):
        self.db.execute("UPDATE conversations SET state=?, updated_at=? WHERE id=?", (state, time.time(), cid))
        self.db.commit()

    def messages(self, cid: str) -> list[dict]:
        rows = self.db.execute("SELECT sender, text, created_at FROM messages "
                               "WHERE conversation_id=? ORDER BY id", (cid,)).fetchall()
        return [dict(r) for r in rows]

    def add_event(self, awb: str, event: str, detail: dict | None = None):
        self.db.execute("INSERT INTO timeline (awb, event, detail, created_at) VALUES (?,?,?,?)",
                        (awb, event, json.dumps(detail or {}), time.time()))
        self.db.commit()

    def timeline(self, awb: str) -> list[dict]:
        rows = self.db.execute("SELECT event, detail, created_at FROM timeline "
                               "WHERE awb=? ORDER BY id", (awb,)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]

    # ---- ops console (added Dec 24) ------------------------------------------
    def list_conversations(self, state: str = "", reason: str = "", language: str = "",
                           awb: str = "", takeover: str = "", limit: int = 200, brand: str = "") -> list[dict]:
        """Newest first, with the last message, for the ops console list."""
        sql = ("SELECT c.*, (SELECT text FROM messages m WHERE m.conversation_id=c.id "
               "ORDER BY m.id DESC LIMIT 1) AS last_text FROM conversations c WHERE 1=1")
        args: list = []
        for col, val in (("state", state), ("reason", reason), ("language", language), ("brand", brand)):
            if val:
                sql += f" AND c.{col}=?"
                args.append(val)
        if awb:
            sql += " AND c.awb LIKE ?"
            args.append(f"%{awb}%")
        if takeover in ("0", "1"):
            sql += " AND c.human_takeover=?"
            args.append(int(takeover))
        sql += " ORDER BY c.updated_at DESC LIMIT ?"
        args.append(limit)
        rows = self.db.execute(sql, args).fetchall()
        out = []
        for r in rows:
            c = dict(r)
            c["outcome"] = json.loads(c["outcome"]) if c["outcome"] else {}
            out.append(c)
        return out

    def has_awb(self, awb: str) -> bool:
        return self.db.execute("SELECT 1 FROM conversations WHERE awb=? LIMIT 1", (awb,)).fetchone() is not None

    def llm_totals(self) -> dict:
        """Gemini tokens used, summed from the llm_usage timeline events (added Dec 25)."""
        calls = inp = out = 0
        for (detail,) in self.db.execute("SELECT detail FROM timeline WHERE event='llm_usage'"):
            d = json.loads(detail)
            calls += d.get("calls", 0)
            inp += d.get("input_tokens", 0)
            out += d.get("output_tokens", 0)
        return {"calls": calls, "input_tokens": inp, "output_tokens": out}

    def set_takeover(self, cid: str, on: bool):
        self.db.execute("UPDATE conversations SET human_takeover=?, updated_at=? WHERE id=?",
                        (1 if on else 0, time.time(), cid))
        self.db.commit()

    def metrics(self) -> dict:
        """Numbers Ritu asked for: rescued, returned, time to resolve, desk load."""
        by_state = {r[0]: r[1] for r in self.db.execute(
            "SELECT state, COUNT(*) FROM conversations GROUP BY state")}
        events = {r[0]: r[1] for r in self.db.execute(
            "SELECT event, COUNT(DISTINCT awb) FROM timeline GROUP BY event")}
        total = sum(by_state.values())
        rescued = sum(events.get(f"tms_{a}_ok", 0) for a in ("reattempt", "address", "prepaid"))
        minutes = sorted((r[0] - r[1]) / 60 for r in self.db.execute(
            "SELECT resolved_at, created_at FROM conversations WHERE resolved_at IS NOT NULL"))
        median = None
        if minutes:
            mid = len(minutes) // 2
            median = minutes[mid] if len(minutes) % 2 else (minutes[mid - 1] + minutes[mid]) / 2
        takeovers = self.db.execute("SELECT COUNT(*) FROM conversations WHERE human_takeover=1").fetchone()[0]
        failed = sum(v for k, v in events.items() if k.startswith("tms_") and k.endswith("_failed"))
        return {
            "conversations": total,
            "by_state": by_state,
            "rescued": rescued,
            "rescue_rate": round(rescued / total, 3) if total else None,
            "returned_to_seller": events.get("tms_rto_ok", 0),
            "opted_out": events.get("tms_opt_out_ok", 0),
            "handed_to_ops": events.get("handed_to_ops", 0),
            "human_takeovers_open": takeovers,
            "failed_tms_writes": failed,
            "median_minutes_to_resolve": round(median, 1) if median is not None else None,
        }
