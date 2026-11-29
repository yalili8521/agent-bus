# agent-bus — working context

A SQLite message bus that lets two agents (default **Claude** = primary, **Codex**
= read-only reviewer) collaborate on one task, with a **human as a first-class
participant**. Read `README.md` for the full design before changing anything.

## Files
- `bus.py` — SQLite layer. The schema *is* the protocol.
- `adapters.py` — `MockAdapter` (scripted demo) + `CliAdapter` (shells out to a real CLI, parses a ```control {...}``` block).
- `orchestrate.py` — turn loop, stop logic, human checkpoint.
- `view.py` — terminal history viewer. `web.py` — browser UI (+ `browse.bat`, `watch.bat`, Desktop "Agent Bus" shortcut, `/latest` live URL).
- `codex_mcp.py` — **codex-bridge MCP server** (stdlib JSON-RPC, no deps). When registered at user scope, `ask_codex` / `codex_review` tools are available in every Claude Code session (Codex as an in-session tool, not a terminal program). See `codex-mcp.md`. This is the shape that was in daily use from 2026-06-22 until 2026-11-25, when the official OpenAI Codex plugin for Claude Code replaced it; the standalone orchestrator above is the earlier shape.

## Run
- Mock demo (no CLIs needed): `py orchestrate.py --auto --goal "..." --stop "..."`
- Real agents (discussion/review, no edits): `py orchestrate.py --config config.json --goal "..." --stop "..."`
- Real agents EDITING files (path B): `config.edit.json` gives claude `--permission-mode acceptEdits`; codex stays read-only. Run orchestrate FROM the target project dir so the agents' cwd is that project. Verified 2026-06-22 on `sandbox-demo/` (claude fixed a planted bug, codex approved). Back up / git-commit the project first — acceptEdits lets claude modify files autonomously.
- UI: `py web.py --db agent_bus.db` (or double-click `browse.bat`).

## Protocol invariants (don't break these)
- `tasks.holds_token` = the only agent allowed to act this turn (single execution authority).
- `payload` (structured JSON) is kept separate from `body` (prose).
- Three stop conditions: done-proposal, hard `max_turns`, no-progress (`stall_max` empty-payload turns). All halt into `needs_human`.
- Human-interrupt is a cheap COUNT of unread `sender='human'` messages, not inbox polling.

## Conventions
- **Standard library only** — no pip installs.
- **ASCII-only console output** — the Windows console is cp1252 and crashes on box-drawing / unicode (learned the hard way; keep prints ASCII).
- Don't name a file `inspect.py` — it shadows the stdlib module argparse needs.

## Current state (2026-06-22)
- Mock loop verified end-to-end; browser UI verified (index, task page, `/latest`, live refresh).
- **Hardening pass 1 done** (after a Codex review): prompt sent via stdin (arg mode if cmd has `{prompt}`); WAL + `busy_timeout` so the UI reads while orchestrate writes; human notes deduped out of the inbox.
- **Real CLIs WIRED + first real run PASSED (2026-06-22).** No installs needed — both CLIs were already on the machine, bundled inside their VS Code extensions (not on PATH):
  - claude: `...\anthropic.claude-code-<ver>\resources\native-binary\claude.exe` — `-p`, stdin, authed via the extension.
  - codex:  `...\openai.chatgpt-<ver>\bin\windows-x86_64\codex.exe` — `exec --skip-git-repo-check -o {outfile}`, stdin, sandbox read-only, authed via ChatGPT login.
  - `config.json` (gitignored, machine-specific) points at both binaries (NO API keys — rides the extensions' logins). The `{outfile}` token in `CliAdapter` reads codex's `-o` file so its banner/log noise is stripped.
  - `watch.bat` now runs REAL Claude<->Codex (it auto-uses `config.json`). First real task succeeded: claude stated a fact, codex reviewed + approved with `done:true`, loop ended `done`. View it: `py web.py --db real.db`.
  - **Path resolution:** `config.json` uses a `*` glob in the exe path; `resolve_exe()` picks the newest matching version folder at runtime, so extension updates don't break it.
- **Hardening pass 2 done (2026-06-22):** role-gated done (only the *reviewer's* `done` finalizes; a primary's `done` is a proposal that forces a reviewer turn) + glob exe-path resolution. Both verified via mock + glob-resolution check.
- **Still open** (low priority): control-block fallback for a non-compliant CLI (both models complied in practice, so deprioritized); `parent_id` threading precision (latent — viewers don't use it).
