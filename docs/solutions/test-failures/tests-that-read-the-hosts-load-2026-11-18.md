---
title: "A test of a command that reads the host's load fails whenever the machine is busy"
date: 2026-11-18
last_updated: 2026-12-25
category: test-failures
module: run-delivery
problem_type: test_failure
severity: medium
tags: [tests, lead-wait, load, flakes, merge-queue, waits, threads, file-events]
symptoms: "LeadListenerTests and LeadMayStopTests fail with lead-wait waking on 'pressure' instead of expiring, only while the 5-minute load is over twice the cores; they pass alone at normal load"
root_cause: "lead-wait wakes on the real host's load, disk and swap, and the tests started it with the default thresholds, so a busy machine changed what the command under test did"
resolution_type: test_fix
---

# A test of a command that reads the host's load fails whenever the machine is busy

## Problem

`lead-wait` wakes the lead on journal events and also on machine pressure: a 5-minute load over twice the cores, free
disk under a floor, or swap growth past a limit. `LeadListenerTests` in `tests/test_run_delivery_supervisor.py` and
`LeadMayStopTests` in `tests/test_run_delivery_hooks.py` start `lead-wait` and expect it to expire. They used the
default thresholds. So on a busy machine, `lead-wait` woke with `"woke": "pressure"`, exit 0, where the tests expected
`"expired"`, exit 3.

During the delivery that showed what everything waits on, three lanes, their reviewers and the merge queue ran
tests at once, and the 5-minute load reached 30 to 44 on a 10-core Mac. These cases failed in the queue whenever they ran under that load.

## Symptoms

- `AssertionError: 0 != 3` and `Tuples differ: ('pressure', []) != ('expired', [])` from `LeadListenerTests` and
  `LeadMayStopTests`, with `"load5"` over 20 in the printed result.
- The failures disappear when the case runs alone, or when the load drops.
- The queue's base rerun passed the same module later, at lower load, so it blamed the candidate. That cost one story
  two queue stops and another a counted check, each holding the queue for most of an hour.

## What Didn't Work

- **Requeuing and hoping.** A requeue only passed if the load happened to be low during that one module.
- **Holding stories for a quiet machine.** It worked once, but it cost hours, and it depended on everything else
  pausing.

## Solution

Pin every threshold the command reads from the host, so the machine can't change the test's outcome. In the
one-list Needs-you change (08163721), every wait these tests start passes `CALM`:

```python
CALM = ("--load-multiple", "1000000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2 ** 62))
```

Those are thresholds no machine reaches. Cases that test the pressure wake itself still set their own thresholds.

## Why This Works

What a test checks has to be decided by the test's inputs. Pinned thresholds take the host's load, disk and swap out
of those inputs, so `lead-wait` expires on its timeout on any machine, and the queue's verdict depends only on the
change.

## Prevention

- A test of a command that reads host pressure (load, free disk, swap, CPU count) passes thresholds that make that
  reading irrelevant, unless pressure is what the test is about.
- Assert the limits the command reports it used, such as the arguments in `lead-wait`'s own restart line, not only
  the outcome. A later argument can override a pinned threshold, and only an assertion on what the command used
  catches that without load. In the plans-and-docs delivery, a peers row still started `lead-wait` with the default
  thresholds and woke on pressure at a load of 24. Its fix passes calm limits and checks them against the wait's
  restart line, so an option added after them can't set them back.
- When a failure appears only under load and its result names a host measurement, read the measurement first.
- A queue base rerun at a different load can blame a candidate for the machine. Compare the load in both logs before
  accepting the verdict.

### Waits beside a test on a busy machine

The steady-tests delivery ran each flaky row beside a full suite at `--workers 6`, with the one-minute load at 10 to
30. The rows that failed there were waiting for the wrong thing or acting at the wrong time, not running out of time. A
wider bound would only have moved the miss. These patterns held:

- **Wait for content, not for a file.** A file that exists may not yet hold what the test needs: a writer that is part
  way through, an empty record, or a journal without the entry. Wait until the file holds the thing itself, such as a
  record with the entry or a pid file written whole, which the writer makes by writing to a `.tmp` and renaming it.
- **Don't act when a wait expires.** A helper that calls its action once its deadline passes, whether or not its
  condition held, acts on a state the row never reached. The row then fails far from the cause, for example on a
  journal with no `base.broken`. A wait whose condition never holds fails the test, names what it waited for, and does
  nothing else. When the wait runs in a thread, record the miss there and fail it from a cleanup registered before the
  thread's join, so the join runs first.
- **Act once the process says it has read, not after a sleep.** A test of a waiting process acts once the wait's own
  read count, seen through a shim in the test, says it has read. A sleep before the action lets a busy machine run the
  action before the wait's first read. Rows that slept failed 5 of 10 runs under load, journaling before that read.
- **Time a wait from the waiter's own record.** Read how long a wait took from its own stamps, such as its start
  stamp and the moment its file was removed, not from a clock around the command. A clock around the command also
  counts a slow start under load as part of the wait: one base run read 5.37s against a 5s bound.
- **Count from the cause the outcome depends on.** A bound in passes of a sync loop counts each loop's passes from
  when that loop could act: the writer's from its entry, and its peer's from when the writer's push of that entry
  landed. A peer pass begun while the push is still in flight can ingest nothing, so counting it measures the push's
  latency instead.
- **Take a count before the step its reader may see at once.** A helper that writes a line and then counts what a
  reader thread has taken races that reader: if the reader takes the line first, the helper waits for a line it
  already has. Count first, then write.
- **Check each unit's own canaries in the raw stream.** A script that counts file events checks that each unit's
  canary files arrived in the raw event stream, before any per-unit filtering. On macOS, FSEvents lost one unit's
  events while still delivering the markers around them, so the run read as whole. Canaries tell a lost delivery
  apart from a counting regression.
- **Force the interleaving before trusting a fix.** Where the cause is an ordering, a sleep inserted at the point that
  decides it shows the old code failing with the recorded symptom and the new code passing. Ten clean runs under load
  don't show that alone.

## Related Issues

- The one-list Needs-you change (08163721), which made these tests load-independent.
- The open reports of supervisor and hook-wait tests failing under host pressure.
- `docs/solutions/runtime-errors/a-signal-handlers-exit-is-lost-during-compile-2026-11-18.md`: a stop-wait failure
  that was first mistaken for this one.
