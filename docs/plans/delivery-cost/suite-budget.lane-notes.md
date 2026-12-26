- Never pass `--now` to `check`, `gate`, `claim` or `mutants`, and tell each lens prompt the same. Load-driven failures
  come from runs that skip the machine's queue.
- Once a story is handed off, start your next assigned story at once. Don't wait for a go from the lead.
- Never push onto a branch the lead has accepted: the queue stops its entry. Anything found after acceptance goes to a
  follow-up the lead files.
- Measure before you change (characterization-first): record your modules' unit-seconds at the base in the story's first
  commit, with `run-tests.py --workers 4 --timings`, and at the head before hand-off, on Olorin, in one session.
- A timed run that a story's numbers rest on goes under an exclusive claim, `claim --slots` set to the machine's whole
  capacity, so nothing runs beside it. Your checks before hand-off are your modules, not the full suite; the lead runs the
  full suite after each tier.
- Decision 2's id and assertion checks run on every story from V26-4504 on: its output, empty or not, goes in the
  hand-off. Every removed, renamed or moved id or assertion is in `docs/plans/delivery-cost/suite-budget.moved.json`.
- Tier 2 doesn't start until the lead says the operator has answered V26-4504's gate, when its restated upper end misses
  3,000s.
