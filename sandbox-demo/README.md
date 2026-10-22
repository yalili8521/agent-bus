# sandbox-demo

A two-file project for trying the orchestrator with real CLIs that are allowed
to edit files.

1. Plant a bug: change `return a + b` in `calc.py` to `return a - b`.
2. From this directory, run the loop with the edit-enabled config so the
   agents' working directory is this folder:

   ```
   cd sandbox-demo
   python ../orchestrate.py --config ../config.edit.json --auto \
       --goal "test_calc.py prints FAIL. Fix calc.py so it prints PASS." \
       --stop "reviewer confirms add(a, b) returns a + b"
   ```

3. `python test_calc.py` should print `PASS`.

In the recorded run the primary (Claude, with edit permission) read the file,
fixed the function, removed the stale comment, and handed off with a structured
payload; the reviewer (Codex, read-only) re-read the file, confirmed the fix,
and returned `done: true`, which ended the task after two turns.
