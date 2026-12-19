---
title: A known failure hides every assertion it covers, and two epics' changes meet only on the default branch
date: 2026-12-19
category: test-failures
module: merge-queue
problem_type: test_failure
severity: high
tags: [merge-queue, known-failures, integration, release, tests]
symptoms: "The release suite on the default branch failed in six places right after two parallel epics merged, though each epic's queue had passed every story"
root_cause: "One epic's known failure covered a whole test class, so a pin inside it that its own change broke counted as covered; and the second epic merged without an integration suite, so changes that only clash with each other first ran together on the default branch"
resolution_type: test_fix
---

# A known failure hides every assertion it covers, and two epics' changes meet only on the default branch

## Problem

Two epics ran in parallel against the same tool and test modules, and both merged to the
default branch the same day. The second merged without an integration suite. The release
suite then failed with 11 tests in six places, none of which either epic's queue had
stopped on.

## Symptoms

- Five places broke only where the two epics' changes met:
  - One epic changed a reader's signature to serve a batch, and the other epic's new tests
    called it the old way.
  - One epic added a guard that every fixture repository is quiet, and the other added a
    fixture repository that wasn't.
  - One epic added an integer field to the record, and the other's pin lists every integer
    field.
  - A gate's exit code changed in one epic, and a test from the other still expected the
    old one.
- The sixth was the first epic's own break, which its queue never saw: it reworded a guide
  sentence that a pin in the same repository holds word for word.

## What Didn't Work

Each epic's queue selected checks by what reads the story's own change, and ran them
against that epic's base. Neither base held the other epic, so the clashes could not show.

The pin did sit in a selected module. That module, though, had a known failure declared
on a whole test class that outran its unit timeout, and the pin lived in that class. The
queue counted the pin's failure as the known one.

## Solution

A small repair change on the default branch, with the full suite once:

- The new tests call the reader the new way.
- The new fixture repository is quietened.
- The pin follows the guide's new wording.
- The new field is listed with the record's plain integers.
- The gate test expects the new exit code.

The sixth failure in the suite passed alone. It was a load race, filed as one, not repaired.

## Why This Works

Every one of these failures was a test or pin that one epic owned and the other's change
invalidated, so the repair belongs to neither epic alone and lands once both are on the
default branch.

## Prevention

- Run the integration suite on the candidate that holds the default branch, whenever
  another epic has merged into it since the delivery began. Skipping it moves these
  failures to the default branch and the release, where every delivery's base reruns meet
  them.
- Name known failures by test, never by class or module. A pattern that covers a class
  covers every assertion added to it later. A class that outruns its timeout is split, or
  its slow tests are named one by one.
- When two parallel epics change one module, the second to merge runs that module's
  readers against the first's head before it merges.

## Related Issues

- `a-stopped-base-rerun-is-not-a-broken-base-2026-11-14.md` covers how the queue reads a
  failure on the base.
- `../integration-issues/check-both-sides-survive-a-moved-code-conflict-2026-12-19.md`
  covers the textual conflicts the same merge raised.
