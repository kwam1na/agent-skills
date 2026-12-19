---
title: Two parallel epics' breaks show only on the default branch when the second skips its integration suite
date: 2026-12-19
category: test-failures
module: merge-queue
problem_type: test_failure
severity: high
tags: [merge-queue, integration, release, check-selection, tests]
symptoms: "The release suite on the default branch failed in five places right after two parallel epics merged, though each epic's queue had passed every story"
root_cause: "Two failures came only from the epics' changes meeting; three were the second epic's own breaks of older pins that no story selected; the second epic merged without finishing its integration suite, which would have shown them"
resolution_type: test_fix
---

# Two parallel epics' breaks show only on the default branch when the second skips its integration suite

## Problem

Two epics ran in parallel against the same tool and test modules, and both merged to the
default branch the same day. The second merged without finishing its integration suite.
The release suite then failed in five places, none of which either epic's queue had
stopped on. A sixth failure there passed when run alone, and was filed as a load race.

## Symptoms

Two places broke only where the two epics' changes met:

- The second epic changed a reader's signature so one reader serves a batch. The first
  epic's tests called it the old way.
- The first epic added a guard that every fixture repository is quiet. The second added a
  fixture repository that wasn't.

Three were the second epic's own breaks, each in a pin older than both epics:

- It added an integer field to the record, which a pin listing every integer field didn't
  name.
- It made a gate's wait exit 4 while its pipeline is still pending. A gate test still
  expected 2.
- It extended a guide sentence that a pin holds word for word.

## What Didn't Work

Each story's checks were chosen from what reads its change. None of these three changes
selected the module holding the pin it broke:

- the guide rewording ran no `tests.test_run_delivery`;
- the new schema field ran no `tests.test_collab_partitions`;
- the exit-code change ran `tests.test_run_delivery_pr_review` but not
  `tests.test_run_delivery_pr_review_gates`.

The two clashes could not show on either epic's base, since neither base held the other
epic.

An integration suite started on the second epic's merged candidate found the guide pin's
failure within its first 110 units. It was stopped before the merge.

## Solution

A small repair change on the default branch, with the full suite once:

- the first epic's tests call the reader the new way;
- the new fixture repository is quietened;
- the field is listed among the record's plain integers;
- the gate test expects the pending pipeline's exit 4;
- the pin follows the guide's new wording.

## Why This Works

Two of the repairs bring one epic's tests into line with the other's code, which neither
epic could have done alone. The other three bring older pins into line with the second
epic's intended changes. Only a run holding both epics can see the two clashes; the three
own breaks showed on the second epic's own integration suite, which found one before it
was stopped.

## Prevention

- Finish the integration suite on every delivery before it merges, and run it on the
  candidate that holds the default branch whenever another epic has merged into it since
  the delivery began. Skipping it moves these failures to the default branch and to the
  release, where every delivery's base reruns meet them.
- Select a change's readers as `select-by-what-reads-a-change-2026-11-08.md` says,
  corpus and schema pins included: a guide sentence's pin and a schema field's walker
  read the change just as code does.

## Related Issues

- `../best-practices/select-by-what-reads-a-change-2026-11-08.md` covers choosing a
  change's checks by what reads it, which the three own breaks missed.
- `../best-practices/a-stopped-base-rerun-is-not-a-broken-base-2026-11-14.md` covers how
  the queue reads a failure on the base.
- `../integration-issues/check-both-sides-survive-a-moved-code-conflict-2026-12-19.md`
  covers the textual conflicts the same merge raised.
