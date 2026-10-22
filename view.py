"""Inspect the bus.

    py view.py [--db agent_bus.db]            # list all tasks
    py view.py <task_id> [--db agent_bus.db]  # full transcript of one task
"""

import argparse
import sqlite3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task_id", nargs="?")
    ap.add_argument("--db", default="agent_bus.db")
    args = ap.parse_args()

    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row

    if not args.task_id:
        rows = db.execute(
            "SELECT id, status, turn_number, holds_token, goal "
            "FROM tasks ORDER BY created_at"
        ).fetchall()
        if not rows:
            print("no tasks in", args.db)
            return
        for r in rows:
            print(f"{r['id']}  {r['status']:<11} t{r['turn_number']:<3} "
                  f"token={r['holds_token']:<8} {r['goal']}")
        print("\nrun  py view.py <task_id>  for the transcript")
        return

    t = db.execute("SELECT * FROM tasks WHERE id=?", (args.task_id,)).fetchone()
    if not t:
        print("no such task:", args.task_id)
        return
    print(f"task {t['id']}  [{t['status']}]  turn {t['turn_number']}")
    print(f"  goal: {t['goal']}")
    print(f"  done when: {t['stop_condition']}")
    print(f"  token: {t['holds_token']}  stall: {t['stall_count']}/{t['stall_max']}"
          f"  cap: {t['max_turns']}\n")

    msgs = db.execute(
        "SELECT * FROM messages WHERE task_id=? ORDER BY id", (args.task_id,)
    ).fetchall()
    for m in msgs:
        seen = "" if m["status"] == "read" else "  (unread)"
        print(f"t{m['turn_number']}  {m['sender']} -> {m['recipient']}{seen}")
        print(f"   {m['body']}")
        if m["payload"]:
            print(f"   payload: {m['payload']}")
    print(f"\n{len(msgs)} messages")


if __name__ == "__main__":
    main()
