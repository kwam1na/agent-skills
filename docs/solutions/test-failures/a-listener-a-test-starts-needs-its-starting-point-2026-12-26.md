---
title: "A listener a test starts needs its starting point"
date: 2026-12-26
category: test-failures
module: run-delivery
problem_type: test_failure
severity: medium
tags: [tests, listeners, races, load, flakes]
symptoms: "A test that starts a waiting process and then writes the event it waits for hangs or fails, and only on a busy machine"
root_cause: "The listener starts from the end of the journal as it finds it, so an event written before it has read the journal is behind it and never wakes it"
resolution_type: test_fix
---

# A listener a test starts needs its starting point

## Problem

A test starts a listener in another process, then writes the event that should wake it. Without a starting point, the
listener begins at the last entry present when it first reads the journal. On a busy machine the event is written before
that, so it counts as already seen.

## Symptoms

- The test passes alone and on a quiet machine, and times out under load.

## What Didn't Work

- **A sleep between the two.** It only makes the race rarer. A machine busy enough still loses it.

## Solution

Read the journal's last id before starting the listener, and pass it as the starting point, as `lead-wait --after` takes.
The event is then after that point whichever process gets there first.

Where the default start is what the test is for, don't pass one: wait until the listener has read the journal, by a count
of its reads, and only then write the event. `tests/test_lead_wait.py` does this for every wait it starts.

## Why This Works

The order no longer depends on when the listener starts: a late one finds the event waiting, or the event waits for it.

## Prevention

- Make the failure repeatable before fixing it: delay the listener's start, and see the test fail every time.
- Once a fixture passes the starting point, it no longer tests the default start. Keep a test of that.

## Related Issues

- `docs/solutions/test-failures/a-test-that-replaces-time-sleep-also-catches-subprocess-2026-12-26.md`: another test
  that only a slow child fails.
