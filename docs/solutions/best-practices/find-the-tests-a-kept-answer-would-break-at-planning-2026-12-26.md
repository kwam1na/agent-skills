---
title: "When a plan keeps an answer, find the tests that change it through a channel the key doesn't see"
date: 2026-12-26
category: best-practices
module: run-delivery
problem_type: best_practice
severity: medium
tags: [caching, planning, tests, tracker, invalidation]
applies_when: "A plan keeps a result (a cache, a kept answer, a reused read) until named keys change, and also says an existing test class passes unchanged"
---

# When a plan keeps an answer, find the tests that change it through a channel the key doesn't see

## Problem

A plan kept a closed answer from the tracker until the delivery's file changed, its record reopened, or a command named
it. The same story said its default-delivery test class would pass unchanged. Two tests in that class changed only the
fake tracker's answer, by committing its states file, and expected the delivery to be asked again. Under the plan's key
both would fail. The lane found the conflict only when it started the story.

## Solution

The lead kept the key as planned and had the two tests reach the new answer through one of the key's own invalidations,
a command naming the delivery, with their expected messages unchanged. Both were listed among the story's changed tests,
and a new test pins that a kept answer survives an unrelated commit.

Keying the answer on the checkout's commit as well would have left the tests alone, but every merge to the default
branch would then re-ask every closed delivery, which gives back most of what the kept answer saves.

## Why This Matters

A kept answer is defined by what invalidates it. A test that changes the answer some other way encodes the behaviour the
plan has chosen to give up, so "passes unchanged" and the key can't both hold. Settling it at planning keeps the lane
from stopping mid-story for a ruling.

## Prevention

At planning, for each kept answer, search the tests for every way they change the thing it answers (a fixture file, an
environment variable, a stub) and check each against the key. Where one isn't a key, the plan names the tests to
re-derive and how, instead of saying the class passes unchanged.

## Examples

- Kept: the tracker's closed answer, keyed on the delivery file's blob, a reopened record and a command naming it.
- Changed outside the key: the test fixture's tracker states, committed to the checkout.
- Re-derived: the two tests run a command naming the delivery before the step that expects it asked again.

## Related

- `docs/plans/delivery-cost/less-work.md`, decision 10.
