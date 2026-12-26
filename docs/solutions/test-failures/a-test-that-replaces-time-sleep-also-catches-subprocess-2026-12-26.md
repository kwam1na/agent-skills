---
title: "A test that replaces time.sleep also catches subprocess waiting for a slow child"
date: 2026-12-26
category: test-failures
module: delivery-views
problem_type: test_failure
severity: medium
tags: [tests, fake-clock, subprocess, load, flakes]
symptoms: "Pacing tests with a fake clock fail only on a busy machine, with a gap a hair under its bound (29.999999999999993 is not >= 30) or a timed step that never runs"
root_cause: "The patched sleep is the time module's own, which subprocess also calls while it polls for a child to exit, so a slow child moves the fake clock by fractions the test never planned"
resolution_type: test_fix
---

# A test that replaces time.sleep also catches subprocess waiting for a slow child

## Problem

The hosted publisher's pacing tests in `tests/test_delivery_views_hosted.py` replace `hosted.time.sleep` and
`hosted.time.monotonic` with a fake clock that moves by whatever is slept. `hosted.time` is the one `time` module, so
the patch reaches every caller in the process. `subprocess` is one: when it waits for a child with a timeout, it polls,
and sleeps a little longer between polls each time.

On a quiet machine the child has exited by the first poll and nothing sleeps. On a busy one the polls add up, 0.213
seconds in the run we traced, and the fake clock leaves the quarter seconds the test steps by.

## Symptoms

- `29.999999999999993 not greater than or equal to 30`, from `93.213 - 63.213`.
- A step the test set for `clock == 100.25` never runs, because the clock goes from just under that time to just over.
- Both pass alone and fail under load, so they look like flakes of the code under test.

## What Didn't Work

- **Reading it as a pacing defect.** The publisher had waited the full interval. Only the subtraction fell short.
- **Running it again.** It passes whenever the child happens to exit before the first poll.

## Solution

Let the clock land anywhere, and stop the test from depending on exact values:

- Round a gap before comparing it: `round(later - earlier, 6)`.
- Run a timed step at the first tick at or past its time, once, never on equality with the clock.

## Why This Works

The clock is moved by callers the test doesn't control, so its value between steps isn't the test's to assume. Rounding
removes the error of binary subtraction and no real shortfall. A step that runs once its time has passed runs whatever
the offset.

## Prevention

- Patching `module.time.sleep` patches `time.sleep` for the whole process. Where the code can take a sleep function as
  an argument, pass one instead.
- To test the fix without a busy machine, start the fake clock at an odd offset, such as 0.213, and check it still passes.
- Never compare a fake clock with `==`, and never set a bound on an unrounded difference of floats.

## Related Issues

- `docs/solutions/test-failures/tests-that-read-the-hosts-load-2026-11-18.md`: another test that only a busy machine fails.
