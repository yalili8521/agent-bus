"""Turn loop + human-in-the-loop for a two-agent task.

Default shape is parent/child: a `primary` (execution authority) and a
`reviewer` (read-only critic). They alternate; only the token holder acts.
After every turn the human gets a checkpoint (skip with --auto).

Run the plumbing demo (no Claude/Codex needed):
    py orchestrate.py --auto --goal "demo" --stop "primary says done"

Drive real CLIs:
    py orchestrate.py --config config.json \
        --goal "Fix the failing test in foo.py" \
        --stop "pytest is green and reviewer approves"
"""

import argparse
import json
import sys

from adapters import CliAdapter, MockAdapter
from bus import Bus

DEFAULT_GRACE = 10  # extra turns granted when a human overrides a max-turns halt


def build_prompt(task, name, role, other, transcript, inbox, human_msgs):
    if role == "primary":
        role_line = (f"You hold execution authority: you may edit files and run "
                     f"tools. Do the next concrete step, then hand to {other} to review.")
    else:
        role_line = (f"You are REVIEW-ONLY: do not edit files or run state-changing "
                     f"commands. Critique {other}'s last handoff, then hand back.")

    lines = [
        f"You are {name}, the {role} agent on a shared task.",
        "",
        f"GOAL: {task['goal']}",
        f"DONE WHEN: {task['stop_condition']}",
        "",
        role_line,
        "",
        "RECENT TRANSCRIPT:",
    ]
    for m in transcript:
        pay = f"  payload={m['payload']}" if m["payload"] else ""
        lines.append(f"  [t{m['turn_number']}] {m['sender']}->{m['recipient']}: "
                     f"{m['body']}{pay}")
    if inbox:
        lines += ["", "MESSAGES ADDRESSED TO YOU:"]
        lines += [f"  - {m['sender']}: {m['body']}" for m in inbox]
    if human_msgs:
        lines += ["", "HUMAN INTERJECTIONS (address these first):"]
        lines += [f"  - {m['body']}" for m in human_msgs]
    lines += [
        "",
        "Reply with your work, then end with a control block:",
        "```control",
        json.dumps({"payload": {"summary": "..."}, "hand_to": other, "done": False}),
        "```",
    ]
    return "\n".join(lines)


def print_turn(turn, holder, result):
    arrow = result["hand_to"]
    flag = "  *DONE proposed*" if result["done"] else ""
    print(f"\n--- turn {turn}  [{holder} -> {arrow}]{flag}")
    print(f"  {result['body']}")
    if result["payload"]:
        print(f"  payload: {result['payload']}")


def human_checkpoint(bus, task_id, next_holder, reason):
    if reason:
        print(f"\n!! HALT: {reason}")
        prompt = "[d]one  [c]ontinue anyway  [p]ause  [q]uit > "
    else:
        prompt = "[enter] continue  |  type to inject as human  |  p/q/d > "
    try:
        choice = input(prompt).strip()
    except EOFError:
        choice = "q"

    low = choice.lower()
    if low in ("q", "quit"):
        bus.update_task(task_id, status="aborted")
        return False
    if low in ("p", "pause"):
        bus.update_task(task_id, status="paused")
        print(f"paused. resume with:  --task {task_id}")
        return False
    if low in ("d", "done"):
        bus.update_task(task_id, status="done")
        print("marked done.")
        return False
    if reason and low in ("c", "continue"):
        return True
    if choice and not reason:
        # free text at a routine checkpoint -> inject for whoever goes next
        bus.post(task_id, "human", "all", choice)
        bus.update_task(task_id, stall_count=0)
        print("injected.")
        return True
    return True  # empty / unrecognized -> continue


def run_loop(bus, task_id, adapters, auto=False):
    while True:
        task = bus.get_task(task_id)
        if task["status"] in ("done", "aborted", "paused"):
            print(f"\n== task {task_id}: {task['status']} ==")
            return

        holder = task["holds_token"]
        adapter = adapters[holder]
        other = adapter.other

        human_msgs = bus.pending_human(task_id)
        # human notes are surfaced separately; keep them out of the inbox so a
        # broadcast ('all') human message doesn't appear twice in the prompt
        inbox = [m for m in bus.unread_for(task_id, holder) if m["sender"] != "human"]
        prompt = build_prompt(task, holder, adapter.role, other,
                              bus.transcript(task_id), inbox, human_msgs)

        result = adapter.run(prompt, task["turn_number"])

        # Done is role-gated: only the REVIEWER's done finalizes the task. A
        # primary's done is a proposal -> force the reviewer to take the next
        # turn and approve (or push back). Prevents the primary self-declaring done.
        reviewer_approved = result["done"] and adapter.role == "reviewer"
        primary_proposes_done = result["done"] and adapter.role != "reviewer"
        hand_to = other if primary_proposes_done else (result["hand_to"] or other)

        parent = bus.last_message_id(task_id)
        bus.post(task_id, holder, hand_to, result["body"], result["payload"], parent)
        bus.mark_read([m["id"] for m in inbox] + [m["id"] for m in human_msgs])

        new_turn = task["turn_number"] + 1
        stall = 0 if result["payload"] else task["stall_count"] + 1
        bus.update_task(task_id, turn_number=new_turn, stall_count=stall,
                        holds_token=hand_to)
        print_turn(task["turn_number"], holder, result)
        if primary_proposes_done:
            print(f"  (proposal only -> {other} must approve)")

        reason = None
        if reviewer_approved:
            reason = f"{holder} (reviewer) approves DONE"
        elif new_turn >= task["max_turns"]:
            reason = f"max turns ({task['max_turns']}) reached"
        elif stall >= task["stall_max"]:
            reason = f"no progress for {stall} turns"

        if reason:
            if auto:
                final = "done" if reviewer_approved else "aborted"
                bus.update_task(task_id, status=final)
                print(f"\n[auto] {reason} -> {final}")
                return
            bus.update_task(task_id, status="needs_human")
            if not human_checkpoint(bus, task_id, hand_to, reason):
                return
            grace = task["max_turns"] + DEFAULT_GRACE if "max turns" in reason else task["max_turns"]
            bus.update_task(task_id, status="active", stall_count=0, max_turns=grace)
            continue

        if not auto and not human_checkpoint(bus, task_id, hand_to, None):
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="agent_bus.db")
    ap.add_argument("--task", help="resume an existing task id")
    ap.add_argument("--goal")
    ap.add_argument("--stop", help="stop condition / done-when")
    ap.add_argument("--config", help="JSON with real CLI commands; omit for mock")
    ap.add_argument("--primary-name", default="claude")
    ap.add_argument("--reviewer-name", default="codex")
    ap.add_argument("--max-turns", type=int, default=20)
    ap.add_argument("--stall-max", type=int, default=3)
    ap.add_argument("--auto", action="store_true", help="headless, no checkpoints")
    args = ap.parse_args()

    bus = Bus(args.db)

    if args.config:
        cfg = json.loads(open(args.config).read())
        p, r = cfg["primary"], cfg["reviewer"]
        pn, rn = p["name"], r["name"]
        adapters = {
            pn: CliAdapter(pn, "primary", rn, p["cmd"]),
            rn: CliAdapter(rn, "reviewer", pn, r["cmd"]),
        }
    else:
        pn, rn = args.primary_name, args.reviewer_name
        adapters = {
            pn: MockAdapter(pn, "primary", rn),
            rn: MockAdapter(rn, "reviewer", pn),
        }

    if args.task:
        task_id = args.task
        if not bus.get_task(task_id):
            sys.exit(f"no such task: {task_id}")
        bus.update_task(task_id, status="active")  # un-pause on resume
    else:
        if not (args.goal and args.stop):
            sys.exit("new task needs --goal and --stop")
        task_id = bus.create_task(args.goal, args.stop, pn,
                                  args.max_turns, args.stall_max)
        print(f"created task {task_id}")

    run_loop(bus, task_id, adapters, auto=args.auto)


if __name__ == "__main__":
    main()
