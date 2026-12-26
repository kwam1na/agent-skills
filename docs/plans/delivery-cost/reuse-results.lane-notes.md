# Lane notes

- Epic 5 (V26-4423) is being built beside this one and edits `run-checks` in `merge_queue.py` (V26-4300) and `run_delivery.py` (V26-4300, V26-4415 and V26-4446). Keep edits outside your story's own functions small. V26-3812 doesn't start until V26-4300 has merged.
- Olorin is offline, so everything runs on this 16-core machine beside another delivery's lanes. Use at most 4 test workers, through `scripts/run-tests.py --workers 4`, and never compare a time with `tests/suite-budget.json`.
- Never run the full suite in a lane.
- Lanes run as subagents of the lead. Questions go to the lead, never to the operator.
- Keep temporary files in a folder of your own, named for your story: the scratch folder is shared between lanes. Never put `TMPDIR` under a checkout.
- Never export `RUN_DELIVERY_BASE` in a shell that runs tests (V26-4452).
- Say where you are with `focus` at each step, so the lane isn't called quiet while it works.
- Never use bare `git stash`. Stop only processes you started, by the pid you recorded at launch, never by pattern.
- Refresh `provenance.lock.json` with `scripts/update-provenance.py`.
- From the plan's last review round, for V26-4454: a finished full suite whose failures include the check, or can't be placed, counts as a failed run of it, so a whole `check` that passed and then such a suite leaves the request refused. Also test an excused failure that can't be placed, and a check the integration head's catalogue no longer holds.
