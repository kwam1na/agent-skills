---
title: "A mutant killed by a stale digest proves nothing about the test"
date: 2026-12-26
category: test-failures
module: run-delivery
problem_type: test_failure
severity: medium
tags: [mutation-testing, provenance, digests, fixtures, review]
symptoms: "Every mutant is reported killed, some in a second or less against a test that takes over a minute, and the failure text is release.source_validation"
root_cause: "The mutated file is one provenance.lock.json covers, and a fixture that builds a release refuses the changed source before any assertion runs"
resolution_type: workflow_improvement
---

# A mutant killed by a stale digest proves nothing about the test

## Problem

A mutation run asks whether a test notices a change. `mutants` counts a mutant as killed when the command fails, for
whatever reason. Many fixtures here build a release first, and a release build checks every source file against
`provenance.lock.json`. Change a covered file without refreshing its digest and the build fails, so the mutant reads as
killed though no assertion ran.

## Symptoms

- A reviewer's run with `--no-regenerate` reported 17 of 17 mutants killed. With the digests refreshed, 15 survived.
- One kill took under a second, in a test that takes 80.
- The failure text is `release.source_validation: source corpus is invalid`, not an assertion.
- It came back late in the same delivery: eight of 23 mutants had failed for this reason alone, and were run again.

## What Didn't Work

- **Reading the count.** Killed and never judged look the same in it.

## Solution

Leave the regenerators on for any mutant of a file the lock covers, so the digest changes with the text. Run again any
mutant whose failure is not the assertion it was written for.

## Why This Works

With a fresh digest the build succeeds, so the only thing left to fail is what the test claims.

## Prevention

- Read the failure text of each kill once, and of every kill that is much faster than the unmutated run.
- Use `--no-regenerate` only for files the lock doesn't list.
- A red proof that carries `release.source_validation` is a failed proof, as `AGENTS.md` says of corpus pins.

## Related Issues

- `docs/solutions/best-practices/prove-each-gate-condition-alone-2026-11-03.md`: a refusal that comes from another
  condition hides the one under test in the same way.
