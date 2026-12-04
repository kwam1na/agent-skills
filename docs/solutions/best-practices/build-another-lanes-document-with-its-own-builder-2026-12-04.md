---
title: Build another lane's document in fixtures with its own builder
date: 2026-12-04
category: best-practices
module: orchestrate-work
problem_type: best_practice
severity: medium
tags: [lanes, fixtures, contracts, merge-queue, parallel-delivery]
applies_when: "Two lanes deliver in parallel, and one story's tests read a document whose shape another lane's story owns and can change"
---

# Build another lane's document in fixtures with its own builder

## Problem

In V26-4066, `program.json` was built by lane-1's `program.py` and validated against
its `program.schema.json`. Two parallel stories read it:
- V26-4069's snapshot tests wrote `program.json` by hand in the V26-4067 shape.
  V26-4068 landed first and made `$.program` require `default`, `headline`,
  `note` and `state`. V26-4069 passed review and its full suite, then 13 tests
  failed in the merge queue.
- V26-4070's hub refresh and fixtures broke again on V26-4074's new release
  shape, with no git conflict. It was caught only because the lane merged the
  base before review.

Each lane tests against its own merge base, so a sibling's contract change
surfaces only at queue sync or at a base merge. That costs a stop, a base merge
and a review round.

## Solution

- A test that needs a document another module owns builds it with that module's
  own builder (`program.build(...)`), or from a helper that reads the schema's
  required fields. It never writes a hand-made dict in today's shape.
- A reader that validates the full contract, as `snapshot.py --program` does,
  keeps doing so. The fixture is what changes.
- When a story changes a shared document's shape, the lead names the other lanes
  that read it, and they merge the base before review rather than after a queue
  failure.

## Why This Matters

A hand-built fixture pins the reader to a snapshot of the writer's contract.
The reader's tests stay green while the writer moves, and both sides look done
until they meet in the queue.

## Prevention

At assignment, the lead lists every document a story reads but another lane
writes. The lane brief says to build those with the writer's builder.

## Examples

V26-4069's fix (5c599d55) replaced its hand-written `program.json` fixtures
with `program.build`. The re-handoff passed the queue first time.

## Related

- `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md`
- V26-4066's workflow gap 97, with occurrence 163, kept in its archive.
