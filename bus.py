"""SQLite-backed message bus for two agents + a human.

The schema *is* the protocol. The loop in orchestrate.py only enforces what
this file makes representable:

  - holds_token  -> single execution authority (only that agent acts this turn)
  - payload      -> structured handoff, kept separate from prose `body`
  - parent_id    -> threading, so you can tell when a reply was ignored
  - status       -> sent/read, so the human-interrupt check is one cheap COUNT
  - task.status  -> active | paused | needs_human | done | aborted
"""

import json
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id            TEXT PRIMARY KEY,
    goal          TEXT NOT NULL,
    stop_condition TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',
    holds_token   TEXT NOT NULL,
    turn_number   INTEGER NOT NULL DEFAULT 0,
    stall_count   INTEGER NOT NULL DEFAULT 0,
    max_turns     INTEGER NOT NULL DEFAULT 20,
    stall_max     INTEGER NOT NULL DEFAULT 3,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     TEXT NOT NULL REFERENCES tasks(id),
    parent_id   INTEGER REFERENCES messages(id),
    sender      TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    turn_number INTEGER NOT NULL,
    body        TEXT NOT NULL,
    payload     TEXT,
    status      TEXT NOT NULL DEFAULT 'sent',
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inbox
    ON messages(task_id, recipient, status);
CREATE INDEX IF NOT EXISTS idx_human
    ON messages(task_id, sender, status);
"""


class Bus:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")    # let the UI read while we write
        self.db.execute("PRAGMA busy_timeout=3000")   # wait, don't crash, on a lock
        self.db.executescript(SCHEMA)
        self.db.commit()

    # --- tasks ---------------------------------------------------------------

    def create_task(self, goal, stop_condition, primary, max_turns=20, stall_max=3):
        task_id = uuid.uuid4().hex[:12]
        now = time.time()
        self.db.execute(
            "INSERT INTO tasks (id, goal, stop_condition, holds_token, "
            "max_turns, stall_max, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (task_id, goal, stop_condition, primary, max_turns, stall_max, now, now),
        )
        self.db.commit()
        return task_id

    def get_task(self, task_id):
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def update_task(self, task_id, **fields):
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(
            f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), task_id)
        )
        self.db.commit()

    # --- messages ------------------------------------------------------------

    def post(self, task_id, sender, recipient, body, payload=None, parent_id=None):
        turn = self.get_task(task_id)["turn_number"]
        cur = self.db.execute(
            "INSERT INTO messages (task_id, parent_id, sender, recipient, "
            "turn_number, body, payload, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                task_id,
                parent_id,
                sender,
                recipient,
                turn,
                body,
                json.dumps(payload) if payload is not None else None,
                time.time(),
            ),
        )
        self.db.commit()
        return cur.lastrowid

    def unread_for(self, task_id, recipient):
        """Messages waiting for `recipient` (or broadcast to 'all')."""
        rows = self.db.execute(
            "SELECT * FROM messages WHERE task_id=? AND status='sent' "
            "AND recipient IN (?, 'all') ORDER BY id",
            (task_id, recipient),
        ).fetchall()
        return [dict(r) for r in rows]

    def pending_human(self, task_id):
        """Cheap interrupt check: unread messages the human dropped on the bus."""
        rows = self.db.execute(
            "SELECT * FROM messages WHERE task_id=? AND sender='human' "
            "AND status='sent' ORDER BY id",
            (task_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_read(self, ids):
        if not ids:
            return
        self.db.executemany(
            "UPDATE messages SET status='read' WHERE id=?", [(i,) for i in ids]
        )
        self.db.commit()

    def transcript(self, task_id, limit=12):
        rows = self.db.execute(
            "SELECT * FROM messages WHERE task_id=? ORDER BY id DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def last_message_id(self, task_id):
        row = self.db.execute(
            "SELECT id FROM messages WHERE task_id=? ORDER BY id DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return row["id"] if row else None
