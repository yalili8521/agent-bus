# agent-bus

Two small tools for making **two different LLM coding agents** (by default Claude Code
and OpenAI Codex) work on one task with a **human as a first-class participant**.
Standard-library Python only, no pip install.

1. **`codex_mcp.py`, the codex-bridge MCP server.** Puts Codex "on tap" inside any
   Claude Code session as two tools, `ask_codex` and `codex_review`. Claude calls a
   second, independent model for a sanity check or a peer review and gets the answer
   inline. Retired on 2026-11-25 in favour of the official OpenAI Codex plugin for
   Claude Code; see Status. See [codex-mcp.md](codex-mcp.md).
2. **`orchestrate.py` + `bus.py`, a SQLite message bus and turn loop.** Runs a
   primary agent and a reviewer agent against one goal with explicit handoffs, a
   single execution authority, three stop conditions, and a human checkpoint after
   every turn. Comes with a browser UI for watching a run live.

Both were built around one idea: *transport matters less than protocol*. The SQLite
schema in `bus.py` is the protocol; the loop only enforces what the schema can
represent.

```
                 +-----------------+        stdin / stdout         +-----------+
 Claude Code --> | codex_mcp.py    | ----------------------------> | codex CLI |
 (any session)   | JSON-RPC, stdio | <---------------------------- |           |
                 +-----------------+      answer via -o file        +-----------+

 orchestrate.py --turn loop--> CliAdapter(primary)  --+
                |                                     |--> messages table (SQLite, WAL)
                +------------> CliAdapter(reviewer) --+          ^
                |                                                |
                +--- human checkpoint (inject / pause / done) ---+
                                                                 |
                                   web.py (read-only UI, live refresh) 
```

## Requirements

- Python 3.10+ (tested on 3.12 and 3.14, Windows). Core modules are portable; the
  `.bat` launchers are Windows conveniences.
- For real runs: the `claude` and `codex` CLIs, each logged in through its own
  account. **No API keys are stored anywhere in this project.**

## Part 1: codex-bridge (MCP)

Register once at user scope so the tools exist in every Claude Code session:

```
claude mcp add --scope user codex-bridge -- python /path/to/agent-bus/codex_mcp.py
claude mcp list        # codex-bridge ... Connected
```

Then just ask in plain language inside Claude Code: "Have Codex review `src/auth.ts`
before I commit", or "Ask Codex whether this approach has a race condition." Claude
may also reach for it on its own when it wants a cross-check.

Design notes, all learned from running it:

- stdout carries **only** JSON-RPC; every log line goes to stderr, with per-call
  start, duration, and answer size (added after a three-call hang left no evidence).
- A timed-out Codex child is **tree-killed** (`taskkill /T /F`); a plain `kill()`
  orphans its children on Windows.
- Defaults to **high reasoning effort** (the point of a second opinion is thoroughness);
  callers can pass `effort`, `timeout` (60 to 3600 s) and `sandbox`
  (`read-only` or `workspace-write`) per call.
- Internal timeout (540 s) is set just under the client's `MCP_TOOL_TIMEOUT` so a
  stuck call returns a readable "[codex timed out]" instead of a client error.
- Finds the Codex binary via `CODEX_EXE`, then the npm install, then PATH, then the
  newest VS Code extension bundle.

## Part 2: the two-agent orchestrator

### Quick start

**Plumbing demo, no CLIs needed** (scripted mock agents, headless):

```
python orchestrate.py --auto --goal "demo" --stop "primary proposes done"
```

**Interactive with real CLIs:**

```
cp config.example.json config.json      # edit cmds for your machine
python orchestrate.py --config config.json \
    --goal "Fix the failing test in foo.py" \
    --stop "pytest is green and reviewer approves"
```

**Watch it in a browser:** `python web.py --db agent_bus.db` opens
http://localhost:8000; `/latest` always redirects to the newest task in live mode
(auto-refresh every 3 s). On Windows, `watch.bat` prompts for a goal and stop
condition and launches the run, the UI, and the browser together.

### The turn contract

Every message carries `sender / recipient / task_id / turn_number / body / payload /
parent_id / status / created_at`. On top of that the loop guarantees:

- **One execution authority at a time.** `tasks.holds_token` names the only agent
  allowed to act this turn. Handoff is explicit data (`hand_to`), not vibes.
- **Structured handoffs.** `payload` (JSON) is separate from `body` (prose), so agents
  pass artifacts (diff, file path, test result) instead of chatter.
- **Human before every turn.** A one-COUNT query surfaces any `sender='human'` message
  and injects it into the next agent's prompt. No inbox polling.
- **Stop conditions that actually converge.** A reviewer-approved done proposal, *and*
  a hard `max_turns` cap, *and* a no-progress detector (`stall_max` consecutive turns
  with an empty payload). The first catches success; the other two catch the
  politeness loop.
- **Role-gated done.** Only the *reviewer's* `done` finalizes the task. A primary's
  `done` is a proposal that forces a reviewer turn. This stops the primary from
  declaring victory on its own.
- **`needs_human` state.** Any halt parks the task and waits for you: accept, continue
  with a grace of extra turns, pause (resume later with `--task <id>`), or quit.

### Default shape: parent/child, not peers

`primary` (Claude) holds execution authority; `reviewer` (Codex) critiques each
handoff. This keeps momentum and avoids two equals stuck in an infinite-politeness
loop. Swap names and roles freely, but if you do not specifically need two independent
agents, this is the better default.

> The reviewer being "read-only" is enforced at **its CLI's permission layer**, not
> here. Launch the reviewer in a read-only or no-write mode. The bus only guarantees
> *whose turn it is*, not what that turn may touch.

### Talking to a CLI

The prompt is sent on **stdin** by default (safe for long, multiline prompts that
would exceed the Windows command-line limit). If a CLI only accepts the prompt as an
argument, put a `{prompt}` token in its `cmd` array. A `{outfile}` token is replaced
with a temp file and the reply is read from there instead of stdout (Codex's `-o`),
which strips banner and log noise. `cmd[0]` may contain `~` and a `*` glob; the newest
match wins, so an extension version bump does not break the config.

Each agent is asked to end its reply with a control block; if it omits one, the whole
reply becomes `body` and the token passes to the other agent:

```control
{"payload": {"summary": "edited foo.py, 1 test passing"}, "hand_to": "codex", "done": false}
```

### Human controls (interactive mode)

After each turn:

| input      | effect                                           |
|------------|--------------------------------------------------|
| `enter`    | continue                                         |
| *any text* | inject as a `human` message for the next agent   |
| `p`        | pause and exit; resume with `--task <id>`        |
| `q`        | abort                                            |
| `d`        | confirm done                                     |

At a halt (`needs_human`): `d` accept, `c` continue anyway, `p` pause, `q` quit.

### Letting the primary edit files

Give the primary an edit-enabled command (for Claude Code, add
`--permission-mode acceptEdits`) and run `orchestrate.py` **from the target project
directory** so both agents' working directory is that project. Commit first.
[sandbox-demo/](sandbox-demo/) is a two-file project for trying this; in the recorded
run Claude fixed a planted bug and Codex confirmed it in two turns.

## Status

- codex-bridge: retired 2026-11-25, superseded by the official OpenAI Codex plugin
  for Claude Code. Used daily from June to November 2026; v0.3.0 added per-call
  logging, tree-kill on timeout, and per-call `timeout` and `sandbox` arguments.
- Orchestrator: mock loop and browser UI verified end to end; real Claude and Codex
  runs verified, including one edit-enabled run on `sandbox-demo/`. Two hardening
  passes after Codex reviews (stdin prompts, WAL + busy timeout so the UI can read
  while the loop writes, role-gated done, glob path resolution).
- Known gaps: no fallback parser for a CLI that never emits a control block (both
  models complied in practice); `parent_id` threading is recorded but not yet used by
  the viewers.

## Files

- `bus.py`: SQLite layer and protocol primitives
- `adapters.py`: `MockAdapter` (scripted demo) and `CliAdapter` (shell-out, control-block parsing, glob and `~` resolution)
- `orchestrate.py`: the turn loop, stop logic, and human checkpoint
- `web.py`, `view.py`: browser UI and terminal viewer
- `codex_mcp.py`: the codex-bridge MCP server; `codex-mcp.md`: its operating notes
- `config.example.json`: CLI command templates to copy into `config.json` (gitignored)
- `CLAUDE.md`: working context for Claude Code sessions in this repo

## License

MIT
