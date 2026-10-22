# codex-bridge — Codex on tap (MCP)

A tiny MCP server (`codex_mcp.py`) that exposes **Codex (OpenAI gpt-5.6 — pinned as
`gpt-5.6-sol`, the ChatGPT-account variant; plain `gpt-5.6` 400s on ChatGPT login)** as a tool
inside any Claude Code session. No terminal, no separate run — when a second-model
opinion would help, Claude calls Codex and its answer comes back inline.

Registered at **user scope** (every project):
```
claude mcp add --scope user codex-bridge -- <path-to-python> <path>/codex_mcp.py
```
Status check: `claude mcp list` → `codex-bridge ... ✔ Connected`.

## Tools

- **`ask_codex`** — `{ prompt, cwd? }` — ask Codex anything; a second opinion, sanity
  check, or alternative approach. Pass `cwd` (a project dir) and Codex can read its files.
- **`codex_review`** — `{ focus, paths?, cwd? }` — Codex peer-reviews code and returns
  concrete issues (file:line + one-line fix). Pass `cwd` + `paths` so it reads the files itself.
  If the `focus` explicitly asks it to fix what it finds, it applies the fixes directly.

Codex runs with **sandbox: workspace-write** — a peer reviewer that can read AND edit
files under `cwd` (changed from read-only on 2026-07-11). Reviews stay report-only
unless the focus explicitly asks for fixes; `ask_codex` edits whenever the prompt asks
it to. Back up / commit before pointing it at anything precious.

## How you use it

Just ask in plain language; Claude reaches for the tool:
- "Ask Codex whether this approach has a race condition."
- "Have Codex review `src/auth.ts` before I commit."
- "I think this is right but get Codex's take to be safe."

Claude may also call it on its own when it wants a cross-check.

## IMPORTANT: it loads at session start

MCP servers are picked up when a session **starts**. After registering (or editing
`codex_mcp.py`), **start a new Claude Code session / reload the window** — the tools
won't appear in a session that was already open.

## Caveats / maintenance

- **Codex path**: `codex_mcp.py` looks, in order, at the `CODEX_EXE` environment
  variable, the npm-installed CLI (`npm i -g @openai/codex`, under `%APPDATA%/npm`),
  `codex` on PATH, and finally the newest `openai.chatgpt-*` VS Code extension exe.
  Changed 2026-07-11: the extension's bundled v0.142.0 started 400-ing (backend default
  model `gpt-5.6-sol` requires a newer CLI); the npm 0.144.1 works. Keep the npm package updated.
- **Python path** in the registration is whatever interpreter you passed to `claude mcp add`.
  If you upgrade Python, re-run that line (after `claude mcp remove codex-bridge -s user`).
## Speed / timeouts

The bridge defaults to **high** reasoning effort (most thorough — that's the point of a
second opinion). Claude can pass `effort: "low"`/`"medium"` per call for a quicker, shallower pass.

High effort is slow (~30-120s), so to keep it from timing out, three things line up:
- **Client wait:** `MCP_TOOL_TIMEOUT = 600000` (10 min) is set as a Windows user env var, so
  Claude Code waits long enough. **Takes effect after a FULL VS Code restart** (the extension
  reads env at launch). Set with:
  `[Environment]::SetEnvironmentVariable("MCP_TOOL_TIMEOUT","600000","User")`
- **Graceful fallback:** internal server timeout is 540s (< the 600s client), so a truly-stuck
  call returns a "[codex timed out]" message just BEFORE the client would give up.
- **Scope:** keep each call focused (don't dump 30 files into one review) so even high stays
  well under the limit.

A call rides your ChatGPT login (not free) — a deliberate second opinion, not a hot path.

## Remove
```
claude mcp remove codex-bridge -s user
```

## 2026-08-03 v0.3.0
- Root-caused a 3x540s hang (2026-08-03 ~08:40-09:20 PT): bridge logic was fine; pinned `-m gpt-5.6-sol` calls stalled upstream while default-model CLI runs completed. Unprovable retroactively because the bridge logged nothing.
- Patch: per-call stderr logging (start/done/duration), timeout now tree-kills via `taskkill /T /F` (no orphaned children), new optional tool args `timeout` (60-3600s, default 540) and `sandbox` (read-only | workspace-write, default workspace-write).
- Fallback when the bridge hangs: run codex CLI directly -- `codex exec --skip-git-repo-check --sandbox read-only < prompt.txt` from the target dir.
