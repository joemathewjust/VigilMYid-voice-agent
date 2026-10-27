"""SQLite store for calls, appointments, feedback and outbound call requests."""
import json
import os
import sqlite3
import secrets
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    call_sid TEXT PRIMARY KEY,
    direction TEXT NOT NULL,           -- inbound | outbound
    caller TEXT,                       -- the other party's number
    purpose TEXT,                      -- outbound only
    started_at TEXT NOT NULL,
    ended_at TEXT,
    messages TEXT NOT NULL DEFAULT '[]',   -- Claude conversation, append-only
    transcript TEXT NOT NULL DEFAULT '[]', -- [{who, text, at}]
    summary_sent INTEGER NOT NULL DEFAULT 0,
    context TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS appointments (
    ref TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT,
    kind TEXT NOT NULL,
    starts_at TEXT NOT NULL,           -- ISO, business timezone
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'booked',  -- booked | cancelled
    created_at TEXT NOT NULL,
    call_sid TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_sid TEXT,
    kind TEXT NOT NULL,                -- feedback | complaint | compliment | suggestion
    severity TEXT NOT NULL,            -- low | medium | high | urgent
    name TEXT,
    phone TEXT,
    email TEXT,
    summary TEXT NOT NULL,
    details TEXT,
    wants_callback INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    emailed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outbound_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_number TEXT NOT NULL,
    name TEXT,
    purpose TEXT NOT NULL,
    brief TEXT,
    recipient_state TEXT,
    status TEXT NOT NULL,              -- placed | dry_run | blocked
    reason TEXT,
    call_sid TEXT,
    created_at TEXT NOT NULL
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # calls
    def start_call(self, call_sid, direction, caller, purpose=None, context=None):
        self.db.execute(
            "INSERT OR IGNORE INTO calls (call_sid, direction, caller, purpose, started_at, context) VALUES (?,?,?,?,?,?)",
            (call_sid, direction, caller, purpose, now_iso(), json.dumps(context or {})),
        )
        self.db.commit()

    def get_call(self, call_sid):
        row = self.db.execute("SELECT * FROM calls WHERE call_sid=?", (call_sid,)).fetchone()
        if not row:
            return None
        call = dict(row)
        for key in ("messages", "transcript", "context"):
            call[key] = json.loads(call[key])
        return call

    def save_conversation(self, call_sid, messages, transcript):
        self.db.execute(
            "UPDATE calls SET messages=?, transcript=? WHERE call_sid=?",
            (json.dumps(messages), json.dumps(transcript), call_sid),
        )
        self.db.commit()

    def set_context(self, call_sid, context):
        self.db.execute("UPDATE calls SET context=? WHERE call_sid=?", (json.dumps(context), call_sid))
        self.db.commit()

    def end_call(self, call_sid):
        self.db.execute("UPDATE calls SET ended_at=COALESCE(ended_at, ?) WHERE call_sid=?", (now_iso(), call_sid))
        self.db.commit()

    def mark_summary_sent(self, call_sid):
        cur = self.db.execute("UPDATE calls SET summary_sent=1 WHERE call_sid=? AND summary_sent=0", (call_sid,))
        self.db.commit()
        return cur.rowcount == 1

    # appointments
    def booked_starts(self, day_prefix):
        rows = self.db.execute(
            "SELECT starts_at FROM appointments WHERE status='booked' AND starts_at LIKE ?", (day_prefix + "%",)
        ).fetchall()
        return {r["starts_at"] for r in rows}

    def add_appointment(self, name, phone, email, kind, starts_at, notes, call_sid):
        ref = "VM-" + secrets.token_hex(3).upper()
        self.db.execute(
            "INSERT INTO appointments (ref, name, phone, email, kind, starts_at, notes, created_at, call_sid) VALUES (?,?,?,?,?,?,?,?,?)",
            (ref, name, phone, email, kind, starts_at, notes, now_iso(), call_sid),
        )
        self.db.commit()
        return ref

    def find_appointments(self, phone=None, ref=None, include_past=False, today_iso=""):
        sql = "SELECT * FROM appointments WHERE status='booked'"
        args = []
        if ref:
            sql += " AND ref=?"
            args.append(ref.upper())
        if phone:
            sql += " AND phone=?"
            args.append(phone)
        if not include_past and today_iso:
            sql += " AND starts_at >= ?"
            args.append(today_iso)
        return [dict(r) for r in self.db.execute(sql + " ORDER BY starts_at", args).fetchall()]

    def get_appointment(self, ref):
        row = self.db.execute("SELECT * FROM appointments WHERE ref=?", (ref.upper(),)).fetchone()
        return dict(row) if row else None

    def update_appointment(self, ref, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE appointments SET {cols} WHERE ref=?", (*fields.values(), ref.upper()))
        self.db.commit()

    # feedback
    def add_feedback(self, call_sid, kind, severity, name, phone, email, summary, details, wants_callback):
        cur = self.db.execute(
            "INSERT INTO feedback (call_sid, kind, severity, name, phone, email, summary, details, wants_callback, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (call_sid, kind, severity, name, phone, email, summary, details, int(bool(wants_callback)), now_iso()),
        )
        self.db.commit()
        return cur.lastrowid

    def get_feedback(self, fid):
        return dict(self.db.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone())

    def feedback_for_call(self, call_sid):
        return [dict(r) for r in self.db.execute("SELECT * FROM feedback WHERE call_sid=?", (call_sid,)).fetchall()]

    def appointments_for_call(self, call_sid):
        return [dict(r) for r in self.db.execute("SELECT * FROM appointments WHERE call_sid=?", (call_sid,)).fetchall()]

    def mark_feedback_emailed(self, fid):
        self.db.execute("UPDATE feedback SET emailed=1 WHERE id=?", (fid,))
        self.db.commit()

    # outbound
    def add_outbound(self, to_number, name, purpose, brief, state, status, reason, call_sid):
        cur = self.db.execute(
            "INSERT INTO outbound_requests (to_number, name, purpose, brief, recipient_state, status, reason, call_sid, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (to_number, name, purpose, brief, state, status, reason, call_sid, now_iso()),
        )
        self.db.commit()
        return cur.lastrowid
