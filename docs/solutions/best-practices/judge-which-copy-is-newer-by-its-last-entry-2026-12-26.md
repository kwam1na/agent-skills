---
title: "Judge which copy of a record is newer by its last entry, not by its files or its ids"
date: 2026-12-26
category: best-practices
module: run-delivery
problem_type: best_practice
severity: medium
tags: [archives, copies, hosted-page, close-out, clocks]
applies_when: "Something reads or replaces one of several copies of a delivery's record: the archive's latest, a dated archive, a hosted cut, or a peer's copy"
---

# Judge which copy of a record is newer by its last entry, not by its files or its ids

## Problem

Epic 3 landed on main after its delivery had closed, and the program page went on showing it as Closed. The page read
the archive's `latest`, last written before the landing. A dated archive beside it, from a second close, held the
landing. Two of the 27 archives on the machine had a stale `latest`.

## Solution

Compare the time of each copy's last journal entry.

- **Not the files' times.** The hub writes into `latest` when it publishes a closed member's page, so the stale copy had
  the newer files.
- **Not the entries' ids.** A replaced record starts its ids again.
- **Writing and reading treat a tie differently.** A writer refuses only a strictly newer copy, because its last copy
  may change the state with no new entry. A reader keeps the copy it already prefers.
- **Compare inside the lock that guards the swap,** and read the record there too, so whichever writer runs last holds
  every entry.

A request that is repeated needs the same care. A second close reused the first close's archive and its expired
deadline, so nothing newer was published (V26-4469). Say which fields belong to the request and which to the attempt.

## Why This Matters

Each wrong measure picks the right copy most of the time, so the fault shows only on the one record that landed late.

## Prevention

When a fact can be recorded after the last copy was made, such as a landing after the close, test a copy that is behind
with files that are newer.

## Examples

Checking the rule read-only over the real archives settled the design: it changed the two stale records and left the
other 25 alone.

## Related

- `docs/solutions/test-failures/a-mutant-killed-by-a-stale-digest-proves-nothing-2026-12-26.md`: from the same delivery.
