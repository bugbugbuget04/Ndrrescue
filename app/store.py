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
        for col in ("reminders_sent INTEGER DEFAULT 0", "last_agent_at REAL", "last_customer_at REAL",
                    "ndr_city TEXT"):
            try:
                self.db.execute(f"ALTER TABLE conversations ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # column already there
        self.db.commit()

    def new_conversation(self, awb: str, reason: str, language: str, city: str = "") -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        self.db.execute("INSERT INTO conversations (id, awb, reason, language, state, outcome, "
                        "human_takeover, created_at, updated_at, ndr_city) VALUES (?,?,?,?,?,?,0,?,?,?)",
                        (cid, awb, reason, language, "started", None, now, now, city))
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
        self.db.execute("UPDATE conversations SET state=?, outcome=?, updated_at=?, "
                        "language=COALESCE(?, language) WHERE id=?",
                        (state, json.dumps(outcome), time.time(), language, cid))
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
