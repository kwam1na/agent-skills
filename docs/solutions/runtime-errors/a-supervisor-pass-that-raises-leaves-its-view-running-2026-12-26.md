---
title: "A supervisor pass that raises skips lose(), and its live view outlives it"
date: 2026-12-26
category: runtime-errors
module: run-delivery
problem_type: runtime_error
severity: medium
tags: [supervisor, live-view, orphans, load, flakes, cleanup]
symptoms: "The removed-install supervisor row fails under load with 'its children outlived it' (Lists differ: [pid] != []); the survivor is the live view, reparented to pid 1 and still running seconds after the supervisor exited"
root_cause: "Supervisor.run's finally stopped the view only on a close, a move, or a loss that lose() had already recorded, and lose() ran only after a pass returned. A pass that raised, here on a lazy import from the install that had just been removed, never reached it, so the finally left the view running"
resolution_type: code_fix
---

# A supervisor pass that raises skips lose(), and its live view outlives it

## Problem

`Supervisor.run` in `skills/run-delivery/scripts/run_delivery.py` checks after each pass whether its record, install or
generation is gone (`lose()`, through `gone()` and `moved()`), and its `finally` stops the live view when one is. When
a pass raised, the loop skipped that check. If the install had been removed under it, the pass raised on a lazy import
from the removed tree (`ModuleNotFoundError: No module named 'program_state'`, through `card_step` and
`program_model`). The supervisor then exited, leaving a live view that no supervisor could ever adopt.

## Symptoms

- `SupervisorProcessTests`' removed-install row failed only under load, 2 runs in 33 beside a `--workers 6` full
  suite, with `AssertionError: Lists differ: [76973] != []`, "its children outlived it".
- A diagnostic copy of the row showed that the survivor was real: the view, in state `Ss` with PPID 1, still running
  3s after the supervisor exited. It was not a zombie or a reused pid.
- Idle runs passed. The import only failed when the removal landed between a pass's start and its lazy import, which
  load widens.

## What Didn't Work

- Treating it as a wait to widen. The row waited correctly: the child really did outlive its supervisor, and a longer
  bound would only have hidden an orphan in the product.
- Re-checking only that the install file still exists. With the install present, `lose()` already changes nothing, so
  that check could not be told apart from no check. It also left a view running over a removed record, which nothing
  can adopt either.
- Calling `lose()` on every exit that wasn't a close or an already recorded loss. That includes a loop that ended on a
  stop that was asked for. If a release was applied meanwhile, `moved()` saw it, and the supervisor was started again
  on the new generation, which undid the stop.

## Solution

In the `finally`, before the view block:

```python
if self.moved_to is None:
    with contextlib.suppress(Exception):
        self.look()
```

`look()` is the half of `lose()` that asks only whether the record or the install is gone. It runs on every exit. The view
is stopped when either is gone, and left for the next supervisor to adopt when both are still there, as after any other
crash. It never asks whether a release was applied: after a stop that was asked, that would start the supervisor again,
and after a pass that raised, the error ends the process before anything starts again, so the view would be stopped for
nothing.

Forced rows in `tests/test_run_delivery_supervisor.py`:

- the pass raises after the install is removed: the view is stopped and nothing is written back;
- the pass raises after the record is removed: the view is stopped;
- the pass raises with everything present: the view is adopted by the next supervisor;
- a stop is asked during a pass that returns, while a release is applied: the supervisor is not started again;
- a release is applied during a pass that then raises: the view is left running.

Dropping the look, and calling `lose()` in its place, each fail one of these rows. The removed-install row then passed 20
counted runs in a row under the load that had failed it.

## Why This Works

The loss check is the one place that knows which endings leave a view nobody can adopt, and it already holds the right
bound. The bug was never in that check: a raised pass simply never reached it. Running its look
from the `finally` puts every exit path through the same decision.

## Prevention

- When a load flake's survivor is a real process, read the exit path that should have stopped it before touching the
  test's wait. Under the steady-tests plan's decision 4, a product cause is fixed in the product.
- A cleanup that depends on a check made after a step returns is skipped whenever the step raises. Put the check in the
  `finally`, guarded so that intended endings don't run it twice.
- A lazy import from the skill's own tree can raise once the install is removed. Any pass that imports lazily needs its
  `finally` to cope.

## Related Issues

- `docs/solutions/test-failures/detached-fixture-supervisors-outlive-interrupted-workers-2026-11-09.md`: fixture
  supervisors that outlive an interrupted test worker. A different path to a surviving supervisor child.
- `docs/solutions/test-failures/tests-that-read-the-hosts-load-2026-11-18.md`: how this epic judged waits under load.
