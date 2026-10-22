"""Friendly local web UI for the bus. Stdlib only.

    py web.py --db demo.db            # opens http://localhost:8000 in your browser
    py web.py --db demo.db --port 9001

Index lists tasks; click one for a chat-style transcript. Toggle LIVE to
auto-refresh every 3s and watch a run happen.
"""

import argparse
import html
import json
import sqlite3
import time
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from bus import SCHEMA

STATUS_COLORS = {
    "active": "#3b82f6", "done": "#22c55e", "paused": "#f59e0b",
    "needs_human": "#fb923c", "aborted": "#ef4444",
}
SENDER_COLORS = {"claude": "#a78bfa", "codex": "#2dd4bf", "human": "#fbbf24"}

CSS = """
* { box-sizing: border-box; }
body { margin: 0; background: #0f1117; color: #e5e7eb;
  font: 15px/1.5 -apple-system, Segoe UI, Roboto, sans-serif; }
a { color: inherit; text-decoration: none; }
.wrap { max-width: 860px; margin: 0 auto; padding: 28px 20px 80px; }
h1 { font-size: 20px; margin: 0 0 4px; }
.sub { color: #9ca3af; font-size: 13px; margin-bottom: 24px; }
.card { display: block; background: #171a23; border: 1px solid #232733;
  border-radius: 12px; padding: 16px 18px; margin-bottom: 12px; transition: .12s; }
.card:hover { border-color: #3b4252; background: #1b1f2a; }
.badge { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .04em;
  text-transform: uppercase; padding: 3px 9px; border-radius: 999px; color: #0f1117; }
.row { display: flex; align-items: center; gap: 10px; }
.muted { color: #9ca3af; font-size: 13px; }
.goal { font-weight: 600; margin-top: 8px; }
.back { color: #9ca3af; font-size: 13px; margin-bottom: 16px; display: inline-block; }
.hdr { background: #171a23; border: 1px solid #232733; border-radius: 12px;
  padding: 16px 18px; margin-bottom: 24px; }
.hdr .meta { color: #9ca3af; font-size: 13px; margin-top: 6px; }
.live { float: right; font-size: 12px; padding: 4px 10px; border-radius: 999px;
  border: 1px solid #2dd4bf; color: #2dd4bf; }
.live.on { background: #2dd4bf; color: #0f1117; font-weight: 700; }
.msg { margin: 14px 0; }
.msg .who { font-size: 12px; color: #9ca3af; margin-bottom: 4px; }
.bubble { border-radius: 12px; padding: 11px 14px; border: 1px solid #232733;
  background: #171a23; max-width: 78%; }
.msg.right { display: flex; flex-direction: column; align-items: flex-end; }
.msg.right .bubble { background: #15212a; }
.msg.center .bubble { background: #1f1a10; border-color: #4d3b12; max-width: 100%; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 6px; }
.pay { font: 12px/1.4 ui-monospace, Menlo, monospace; color: #93c5fd;
  background: #0f1117; border-radius: 8px; padding: 7px 10px; margin-top: 8px;
  white-space: pre-wrap; word-break: break-word; }
.unread { color: #fb923c; font-weight: 700; }
.empty { color: #6b7280; padding: 40px 0; text-align: center; }
"""


def connect(db):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=3000")  # wait out a writer instead of crashing
    c.executescript(SCHEMA)  # idempotent; UI works against a fresh/empty db
    c.commit()
    return c


def page(title, body, live=False):
    refresh = '<meta http-equiv="refresh" content="3">' if live else ""
    return (f"<!doctype html><html><head><meta charset=utf-8>"
            f"<title>{html.escape(title)}</title>{refresh}"
            f"<style>{CSS}</style></head><body><div class=wrap>{body}</div></body></html>")


def render_index(tasks):
    if not tasks:
        return page("agent-bus", "<h1>agent-bus</h1>"
                    "<div class=empty>No tasks yet. Run orchestrate.py to create one.</div>")
    cards = []
    for t in tasks:
        color = STATUS_COLORS.get(t["status"], "#6b7280")
        cards.append(
            f'<a class=card href="/task?id={t["id"]}">'
            f'<div class=row>'
            f'<span class=badge style="background:{color}">{t["status"]}</span>'
            f'<span class=muted>turn {t["turn_number"]} &middot; token: {html.escape(t["holds_token"])}</span>'
            f'</div><div class=goal>{html.escape(t["goal"])}</div>'
            f'<div class=muted>{t["id"]}</div></a>'
        )
    body = (f"<h1>agent-bus</h1><div class=sub>{len(tasks)} task(s)</div>"
            + "".join(cards))
    return page("agent-bus", body)


def render_task(task, msgs, live):
    color = STATUS_COLORS.get(task["status"], "#6b7280")
    live_btn = (f'<a class="live{" on" if live else ""}" '
                f'href="/task?id={task["id"]}{"" if live else "&live=1"}">'
                f'{"LIVE" if live else "live"}</a>')
    hdr = (
        f'<div class=hdr>{live_btn}'
        f'<span class=badge style="background:{color}">{task["status"]}</span> '
        f'<b style="margin-left:8px">{html.escape(task["goal"])}</b>'
        f'<div class=meta>done when: {html.escape(task["stop_condition"])}</div>'
        f'<div class=meta>turn {task["turn_number"]} &middot; token: {html.escape(task["holds_token"])} '
        f'&middot; stall {task["stall_count"]}/{task["stall_max"]} &middot; cap {task["max_turns"]}</div>'
        f'</div>'
    )
    rows = []
    for m in msgs:
        sender = m["sender"]
        dot = SENDER_COLORS.get(sender, "#9ca3af")
        side = "center" if sender == "human" else ("right" if sender == "codex" else "left")
        when = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
        unread = ' <span class=unread>&bull; unread</span>' if m["status"] != "read" else ""
        pay = ""
        if m["payload"]:
            try:
                pretty = json.dumps(json.loads(m["payload"]))
            except Exception:
                pretty = m["payload"]
            pay = f'<div class=pay>{html.escape(pretty)}</div>'
        rows.append(
            f'<div class="msg {side}">'
            f'<div class=who><span class=dot style="background:{dot}"></span>'
            f't{m["turn_number"]} &middot; {html.escape(sender)} &rarr; {html.escape(m["recipient"])} '
            f'&middot; {when}{unread}</div>'
            f'<div class=bubble>{html.escape(m["body"])}{pay}</div></div>'
        )
    body = (f'<a class=back href="/">&larr; all tasks</a>{hdr}' + "".join(rows))
    return page(task["goal"], body, live=live)


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *a, db=None, **k):
        self.db = db
        super().__init__(*a, **k)

    def log_message(self, *a):
        pass  # quiet

    def _send(self, html_str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html_str.encode("utf-8"))

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        db = connect(self.db)
        if u.path == "/":
            tasks = db.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
            self._send(render_index(tasks))
        elif u.path == "/latest":
            row = db.execute(
                "SELECT id FROM tasks ORDER BY created_at DESC LIMIT 1").fetchone()
            self._redirect(f"/task?id={row['id']}&live=1" if row else "/")
        elif u.path == "/task":
            tid = q.get("id", [""])[0]
            task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if not task:
                self._send(page("not found", "<div class=empty>No such task.</div>"), 404)
                return
            msgs = db.execute(
                "SELECT * FROM messages WHERE task_id=? ORDER BY id", (tid,)).fetchall()
            self._send(render_task(task, msgs, live=bool(q.get("live"))))
        else:
            self._send(page("404", "<div class=empty>404</div>"), 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="agent_bus.db")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    srv = HTTPServer(("127.0.0.1", args.port), partial(Handler, db=args.db))
    url = f"http://localhost:{args.port}"
    print(f"agent-bus UI on {url}  (db: {args.db})   Ctrl+C to stop")
    if not args.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()
