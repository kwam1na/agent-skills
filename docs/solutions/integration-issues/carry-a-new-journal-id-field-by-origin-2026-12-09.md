---
title: Carry a new journal-id field by origin when another branch adds shared-record partitions
date: 2026-12-09
category: integration-issues
module: delivery-state
problem_type: integration_issue
severity: medium
tags: [delivery-state, collab, shared-record, journal-ids, integration]
symptoms: "After merging the default branch into an integration branch, tests.test_collab_partitions fails: the walk finds a journal-id field in neither JOURNAL_IDS nor NOT_JOURNAL_IDS"
root_cause: "One branch added a record field holding journal ids while another added the shared-record partitions that carry journal ids by origin, so neither branch's tests saw both"
resolution_type: code_fix
---

# Carry a new journal-id field by origin when another branch adds shared-record partitions

## Problem

A shared record's partitions carry each journal id as its origin, `{seat, seq}`, because the same id names a
different entry on each machine. `delivery_state.carried_value` exports them, `collab._localized` imports them, and
`tests/test_collab_partitions.py` walks the record's shape and fails on an integer field that is in neither of its
lists, `JOURNAL_IDS` or `NOT_JOURNAL_IDS`. An integration branch added `queue[].stoppedRun`, whose `started` and
`checks[].started` are journal ids, while the default branch added the partitions.

## Symptoms

Each branch passed its own suite. After the default branch was merged into the integration branch, the full suite
failed in `tests.test_collab_partitions`: the walk found `queue[].stoppedRun.started` in neither list. It showed only
when the run ended, 37 minutes in.

## What Didn't Work

Adding the two paths to `JOURNAL_IDS` alone makes the walk pass, but the other machine still reads the raw integer,
which names a different entry there.

## Solution

Treat a new field that holds a journal id as two changes, never one:

- Export it by origin in `carried_value` and import it in `_localized`. The import stays not ready while an origin
  has no local entry yet, as every other journal-id field does.
- Add its path to `JOURNAL_IDS`, and prove it on two machines in `tests/test_collab_colead.py`: the entry written on
  one seat is named by the other seat's local id after the exchange, and the first seat's value is unchanged.

## Why This Works

A journal id is a local sequence number. Only its origin means the same entry on every seat, so a field carried
without translation points the importing seat at whatever entry it numbered the same. The two-machine test fails
on exactly that, where the list check cannot.

## Prevention

When an integration branch merges the default branch, look for record fields either side added that hold journal
ids or other per-machine numbers, and run `tests.test_collab_partitions` and `tests.test_collab_colead` before
starting the full suite.

## Related Issues

- V26-4115's integration into the default branch, where the conflict appeared.
- V26-4130 added `stoppedRun`; V26-4119 added the shared-record partitions.
