---
title: "Measure an idle CPU line against its own run-to-run noise, and profile to compare heads"
date: 2026-12-26
category: performance-issues
module: delivery-views
problem_type: performance_issue
severity: medium
tags: [measurement, cpu, hosted-watcher, finish-lines, profiling]
symptoms: "A fix that removes work measures higher than the head before it, in a single ten-minute ps reading near the line"
root_cause: "A process's own share of a core, read from ps over ten minutes, moves by about 0.8 points between runs"
resolution_type: process_change
---

# Measure an idle CPU line against its own run-to-run noise, and profile to compare heads

## Problem

An idle hosted watcher on a 1,861-entry record used about 77% of a core. The finish line was under 2%, counting the
watcher together with the short-lived children it starts. After the first fixes, one ten-minute run measured the head
at 2.07%. The next fix took the children from 0.71 points to 0.13, but the following run measured 2.31%, because the
watcher's own process rose from 1.36% to 2.18%.

## Symptoms

- A change that only removes work measures higher than the head before it.
- The rise is in the process the change didn't touch.

## What Didn't Work

Reading a single ten-minute run against the line. It couldn't say whether 2.31% was a regression or noise, so it
couldn't say whether the head met the line.

## Solution

- **Compare the work, not the reading.** A 120 s cProfile of each head's idle loop showed the same in-process work,
  9.93 s against 9.81 s. So the rise was the sampler's noise, not new work: the watcher's own figure moved by about
  ±0.8 points between ten-minute runs, depending on whether the run had the machine alone and which cores it got.
- **Measure with the machine to itself.** Each run held an exclusive claim on every slot, so no lane or queue check ran
  beside it, and the version it was compared with was measured in the same session.
- **Repeat near the line.** A run within 0.5 points of the line was to be repeated at once, back to back, and every run
  reported. A run well clear of it stands alone.
- **Cut what the profile names.** The profile ranked the idle cost: each 30 s confirmation re-parsing and re-encoding a
  4.5 MB cut, a finished-record check run uncached on every 0.25 s pass, and per-pass file stats. Holding the cut as an
  object and as bytes, and keeping the finished check under the record's keys, took the head to 0.96%.

| Head | Total | Own process | Children |
|---|---|---|---|
| base | 76.75% | 63.50% | 13.25 |
| first fixes | 2.07% | 1.36% | 0.71 |
| children import less | 2.31% | 2.18% | 0.13 |
| held cut, kept finished check | 0.96% | 0.81% | 0.15 |

## Why This Works

A profile counts the work a loop does, which doesn't depend on what else the machine runs. A line of 2% with ±0.8 points
of noise can't be settled by one run near it, in either direction, but a run well clear of it can.

## Prevention

- When a plan sets a CPU line, say in it how runs are taken (exclusive claim, the window, the comparison version in the
  same session) and what happens to a run near the line.
- Count children in the line, and import nothing in a short-lived child that its own request doesn't use: the request
  children's imports of the renderer and the projection were most of the children's share.

## Related Issues

- `docs/plans/delivery-cost/less-work.md`, finish line 1.
