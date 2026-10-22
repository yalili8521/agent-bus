"""codex-bridge: a tiny stdio MCP server that puts Codex on tap in any session.

No dependencies -- it speaks newline-delimited JSON-RPC over stdin/stdout by hand
and shells out to the codex.exe bundled in the OpenAI ChatGPT VS Code extension
(sandbox: workspace-write -- Codex is a peer reviewer that can read AND edit files
under cwd). So from any Claude Code session you can get a second-model opinion /
review, and have Codex apply fixes, without leaving the conversation.

stdout carries ONLY JSON-RPC. Everything else goes to stderr.
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

# Where to find the Codex CLI, in order of preference:
#   1. CODEX_EXE environment variable (explicit override)
#   2. the npm-installed CLI (`npm i -g @openai/codex`), whose Windows binary
#      lives under %APPDATA%; the VS Code extension's bundled exe lags behind
#      the backend's default model (v0.142.0 rejected gpt-5.6-sol with a 400)
#   3. `codex` on PATH
#   4. the newest exe bundled inside the OpenAI ChatGPT VS Code extension
CODEX_NPM = os.path.join(
    os.environ.get("APPDATA", ""), "npm", "node_modules", "@openai", "codex",
    "node_modules", "@openai", "codex-win32-x64", "vendor",
    "x86_64-pc-windows-msvc", "bin", "codex.exe")
CODEX_GLOB = os.path.expanduser(
    "~/.vscode/extensions/openai.chatgpt-*/bin/windows-x86_64/codex.exe")
SERVER_INFO = {"name": "codex-bridge", "version": "0.3.0"}
DEFAULT_PROTOCOL = "2025-06-18"


def codex_exe():
    override = os.environ.get("CODEX_EXE")
    if override and os.path.exists(override):
        return override
    if os.environ.get("APPDATA") and os.path.exists(CODEX_NPM):
        return CODEX_NPM
    on_path = shutil.which("codex")
    if on_path:
        return on_path
    matches = glob.glob(CODEX_GLOB)
    if not matches:
        raise FileNotFoundError(
            f"codex CLI not found: set CODEX_EXE, install with `npm i -g @openai/codex`, "
            f"put `codex` on PATH, or install the ChatGPT VS Code extension ({CODEX_GLOB})")
    return max(matches, key=os.path.getmtime)  # newest installed version


# -sol suffix is the ChatGPT-account variant; plain "gpt-5.6" 400s on ChatGPT login.
CODEX_MODEL = "gpt-5.6-sol"


def run_codex(prompt, cwd=None, effort="high", timeout=540, sandbox="workspace-write"):
    fd, outfile = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    cmd = [codex_exe(), "exec", "--skip-git-repo-check",
           "--sandbox", sandbox, "-m", CODEX_MODEL,
           "-c", f'model_reasoning_effort="{effort}"', "-o", outfile]
    t0 = time.time()
    # per-call log to stderr (stdout carries only JSON-RPC) -- added 2026-08-03
    # after a 3x540s hang left us with zero evidence of what the child was doing.
    print(f"[codex-bridge] start effort={effort} sandbox={sandbox} timeout={timeout}s "
          f"cwd={cwd or '-'} prompt={len(prompt)}ch", file=sys.stderr, flush=True)
    answer = ""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, cwd=cwd or None)
        try:
            out, err = proc.communicate(input=prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            # kill the WHOLE tree: codex.exe spawns children; a plain kill()
            # orphans them on Windows.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True)
            try:
                proc.communicate(timeout=10)  # reap + close pipes
            except (subprocess.TimeoutExpired, OSError):
                pass
            print(f"[codex-bridge] TIMEOUT after {timeout}s, tree-killed pid {proc.pid}",
                  file=sys.stderr, flush=True)
            return f"[codex timed out after {timeout}s]"
        try:
            with open(outfile, encoding="utf-8") as f:
                answer = f.read().strip()
        except OSError:
            answer = ""
        if not answer:
            answer = (err or out or "[codex returned no output]").strip()
    except OSError as e:
        answer = f"[codex-bridge failed to launch codex: {e}]"
    finally:
        try:
            os.unlink(outfile)
        except OSError:
            pass
    print(f"[codex-bridge] done in {time.time() - t0:.0f}s, answer {len(answer)}ch",
          file=sys.stderr, flush=True)
    return answer


TOOLS = [
    {
        "name": "ask_codex",
        "description": ("Ask Codex (OpenAI gpt-5.6 -- a DIFFERENT model from you) a "
                        "question and get its answer. Use it for a second opinion, a "
                        "sanity check, an alternative approach, or to cross-check your "
                        "own reasoning when you might be wrong. Codex is a peer with "
                        "workspace-write access: it can read AND edit files under `cwd` "
                        "if you pass one, so it can apply changes you ask it to make."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "The question or task for Codex."},
                "cwd": {"type": "string", "description": "Optional project dir so Codex can read its files."},
                "effort": {"type": "string", "enum": ["low", "medium", "high"],
                           "description": "Codex reasoning effort. Default HIGH (most thorough). Pass low (~10s) only for a trivial check; high is slow (~30-120s)."},
                "timeout": {"type": "integer", "minimum": 60, "maximum": 3600,
                            "description": "Seconds before the codex child is tree-killed. Default 540. Raise for heavy multi-file audits."},
                "sandbox": {"type": "string", "enum": ["read-only", "workspace-write"],
                            "description": "Codex sandbox. Default workspace-write (peer can edit). Use read-only for pure reviews/audits."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "codex_review",
        "description": ("Have Codex (a different model) peer-review code and report "
                        "concrete issues. Pass what to focus on, optionally the file paths "
                        "and the project dir; Codex reads the files itself and returns "
                        "findings. It has workspace-write access, so if the focus asks it "
                        "to fix what it finds, it will apply the fixes directly. Good "
                        "before you commit a change you're unsure about."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "focus": {"type": "string", "description": "What to review / what you changed / what to check."},
                "paths": {"type": "array", "items": {"type": "string"},
                          "description": "Optional file paths (relative to cwd) for Codex to read."},
                "cwd": {"type": "string", "description": "Project dir so Codex can read the files."},
                "effort": {"type": "string", "enum": ["low", "medium", "high"],
                           "description": "Codex reasoning effort. Default HIGH (most thorough). Pass low/medium for a faster, shallower pass."},
                "timeout": {"type": "integer", "minimum": 60, "maximum": 3600,
                            "description": "Seconds before the codex child is tree-killed. Default 540. Raise for heavy multi-file audits."},
                "sandbox": {"type": "string", "enum": ["read-only", "workspace-write"],
                            "description": "Codex sandbox. Default workspace-write. Use read-only for pure reviews/audits."},
            },
            "required": ["focus"],
        },
    },
]


def call_tool(name, args):
    effort = args.get("effort", "high")
    timeout = max(60, min(3600, int(args.get("timeout", 540))))
    sandbox = args.get("sandbox", "workspace-write")
    if sandbox not in ("read-only", "workspace-write"):
        sandbox = "workspace-write"
    if name == "ask_codex":
        return run_codex(args["prompt"], args.get("cwd"), effort, timeout, sandbox)
    if name == "codex_review":
        paths = args.get("paths") or []
        files = ("\nRead and review these files yourself: " + ", ".join(paths)) if paths else ""
        prompt = (
            "You are a peer reviewer: an equal collaborator giving a second-model "
            "opinion. Push back where the approach is wrong, not just the code.\n"
            f"Focus: {args['focus']}{files}\n"
            "List concrete issues -- correctness bugs, edge cases, security -- each with "
            "file:line and a one-line fix. Be terse. If it's solid, say so briefly and "
            "note any nit. You have write access: apply fixes directly ONLY if the focus "
            "explicitly asks you to fix; otherwise report findings without editing."
        )
        return run_codex(prompt, args.get("cwd"), effort, timeout, sandbox)
    raise ValueError(f"unknown tool: {name}")


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main():
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, rid = req.get("method"), req.get("id")
        if rid is None:
            continue  # notification (initialized, cancelled, ...) -> never respond
        try:
            if method == "initialize":
                proto = (req.get("params") or {}).get("protocolVersion", DEFAULT_PROTOCOL)
                result = {"protocolVersion": proto,
                          "capabilities": {"tools": {}},
                          "serverInfo": SERVER_INFO}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = req.get("params") or {}
                text = call_tool(params.get("name"), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": text}]}
            elif method == "ping":
                result = {}
            else:
                send({"jsonrpc": "2.0", "id": rid,
                      "error": {"code": -32601, "message": f"method not found: {method}"}})
                continue
            send({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as e:  # keep the server alive; report per-call errors
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32603, "message": str(e)}})


if __name__ == "__main__":
    main()
