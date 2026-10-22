"""Agent adapters. An adapter turns a prompt string into a structured turn:

    {"body": str, "payload": dict|None, "hand_to": str|None, "done": bool}

Two implementations:
  - MockAdapter: no external process, so the whole loop runs today. Proves the
    plumbing without Claude or Codex installed.
  - CliAdapter: shells out to a real CLI (claude / codex / anything). The agent
    is asked to end its reply with a ```control {...}``` block; we parse it,
    and fall back to "all prose, hand to the other agent" if it's missing.
"""

import glob
import json
import os
import re
import subprocess
import tempfile

CONTROL_RE = re.compile(r"```control\s*(\{.*?\})\s*```", re.DOTALL)


def parse_control(text, default_hand_to):
    """Split freeform CLI output into prose body + control block."""
    m = CONTROL_RE.search(text)
    if not m:
        return {"body": text.strip(), "payload": None,
                "hand_to": default_hand_to, "done": False}
    body = CONTROL_RE.sub("", text).strip()
    try:
        ctrl = json.loads(m.group(1))
    except json.JSONDecodeError:
        ctrl = {}
    return {
        "body": body,
        "payload": ctrl.get("payload"),
        "hand_to": ctrl.get("hand_to", default_hand_to),
        "done": bool(ctrl.get("done", False)),
    }


class MockAdapter:
    """Scripted two-agent collaboration so you can watch the protocol work."""

    def __init__(self, name, role, other):
        self.name, self.role, self.other = name, role, other

    def run(self, prompt, turn):
        if self.role == "primary":
            if turn >= 4:
                return {"body": "Implemented and tests pass. Proposing done.",
                        "payload": {"artifact": "all green"},
                        "hand_to": self.other, "done": True}
            return {"body": f"[{self.name}] turn {turn}: made a change.",
                    "payload": {"artifact": f"edit-{turn}.diff"},
                    "hand_to": self.other, "done": False}
        # reviewer -- approves only after the primary has proposed done
        if turn >= 5:
            return {"body": f"[{self.name}] reviewed turn {turn}: approved.",
                    "payload": {"verdict": "approved"},
                    "hand_to": self.other, "done": True}
        return {"body": f"[{self.name}] reviewed turn {turn}: looks fine, one nit.",
                "payload": {"verdict": "approve-with-nit"},
                "hand_to": self.other, "done": False}


def resolve_exe(path):
    """Resolve a glob (e.g. '~/.vscode/extensions/anthropic.claude-code-*/.../claude.exe')
    to the newest matching file, so an extension version bump doesn't break config.json.
    `~` is expanded. Returns the path unchanged if it has no glob char."""
    path = os.path.expanduser(path)
    if "*" not in path:
        return path
    matches = glob.glob(path)
    if not matches:
        raise FileNotFoundError(f"no executable matches: {path}")
    return max(matches, key=os.path.getmtime)


class CliAdapter:
    """Shell out to a real CLI. cmd_template[0] may be a glob (newest match wins).
    Use {prompt} for arg mode (otherwise stdin); {outfile} for file-based output."""

    def __init__(self, name, role, other, cmd_template, timeout=300):
        self.name, self.role, self.other = name, role, other
        self.cmd_template = list(cmd_template)
        self.cmd_template[0] = resolve_exe(self.cmd_template[0])
        self.timeout = timeout

    def run(self, prompt, turn):
        # Template with a {prompt} token -> substitute into argv (arg mode).
        # Template without one -> send the prompt on stdin (default). stdin is
        # safe for long / multiline prompts that would blow the Windows
        # command-line length limit; arg mode stays available for CLIs that
        # only read the prompt as an argument.
        if any("{prompt}" in arg for arg in self.cmd_template):
            cmd, stdin = [a.replace("{prompt}", prompt) for a in self.cmd_template], None
        else:
            cmd, stdin = list(self.cmd_template), prompt

        # {outfile} -> the CLI writes its real answer to a temp file (e.g. codex
        # `-o`); we read that instead of stdout, which is full of banner/log noise.
        outfile = None
        if any("{outfile}" in a for a in cmd):
            fd, outfile = tempfile.mkstemp(suffix=".txt")
            os.close(fd)
            cmd = [a.replace("{outfile}", outfile) for a in cmd]

        try:
            out = subprocess.run(
                cmd, input=stdin, capture_output=True, text=True, timeout=self.timeout
            )
        except subprocess.TimeoutExpired:
            if outfile:
                os.unlink(outfile)
            return {"body": f"[{self.name}] TIMED OUT after {self.timeout}s.",
                    "payload": None, "hand_to": self.other, "done": False}

        if outfile:
            try:
                with open(outfile, encoding="utf-8") as f:
                    text = f.read().strip()
            finally:
                os.unlink(outfile)
            if not text:
                text = (out.stderr or out.stdout or "").strip()
        else:
            text = (out.stdout or "").strip() or (out.stderr or "").strip()
        if out.returncode != 0 and not text:
            text = f"[{self.name}] exited {out.returncode} with no output."
        return parse_control(text, default_hand_to=self.other)
