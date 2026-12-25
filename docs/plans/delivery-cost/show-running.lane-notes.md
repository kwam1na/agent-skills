# Lane notes

- V26-4300 doesn't start until V26-4422 is on main and this base holds it: both edit `run_delivery.py` and `merge_queue.py`.
- Olorin is offline, so everything runs on this 16-core machine beside another delivery's lanes. Use at most 4 test workers, through `scripts/run-tests.py --workers 4`, and never compare a time with `tests/suite-budget.json`.
- Never run the full suite in a lane.
- Lanes run as subagents of the lead. Questions go to the lead, never to the operator.
- Keep temporary files in a folder of your own, named for your story: the scratch folder is shared between lanes.
- Say where you are with `focus` at each step, so the lane isn't called quiet while it works.
- Never use bare `git stash`. Stop only processes you started, by the pid you recorded at launch, never by pattern.
- Refresh `provenance.lock.json` with `scripts/update-provenance.py`. The hosted viewer patches `line-map.js` at fixed hooks, which `hosted.build` checks.
