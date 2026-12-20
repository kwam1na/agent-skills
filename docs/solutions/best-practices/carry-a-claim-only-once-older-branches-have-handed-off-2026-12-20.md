---
title: "Carry a lane's claims to a newer base only once its branches on the older base have handed off"
date: 2026-12-20
category: best-practices
module: run-delivery
problem_type: best_practice
severity: medium
tags: [lead-own, regions, ownership, carry, carve, hand-off]
applies_when: "A lead carries or carves region claims in a shared file while a lane still has a story in flight on a branch cut from an older base"
---

# Carry a lane's claims to a newer base only once its branches on the older base have handed off

## Problem

To carve lines for one lane out of a span another lane held, the lead first carried the holding lane's claims
in that file to the current base: a carve refuses while any claim on the path no longer maps to the carve's base.
The holding lane still had a story in flight whose branch was cut from an older base. Its hand-off then read the
base's own later insertions in that file as the lane's unowned hunks, and refused. A regrant of the span at the
older base was refused too, because those insertions intersect it. The only way through was a base merge on a
story whose own hunks had not moved, and that merge's recomputed lock digests then needed a further review round.

## Solution

Before carrying or carving claims in a shared file, check which lanes hold spans there and whether any of them has
a story in flight on a branch older than the current base. When one does, give the new lane its lines from claims
that already map, or wait until that story has handed off, or has landed, and then carry and carve. Once a story is
queued, carrying its lane's claims to the current base is what the queue's sync needs, and it is safe: the queue
judges the synced tree against the current base.

## Why This Matters

A claim is anchored at one base. A lane's branch is judged at its own merge base. Carrying the claim forward moves
the anchor past the branch, so the hand-off and the claim stop agreeing about which lines are the lane's, though
nothing in the lane's change moved.

## Prevention

- Read `lead-claims`, or the record's `laneRegions`, for the file before a carry or carve, and note each holding
  lane's in-flight story and its merge base.
- Prefer a carve whose gives sit inside claims that already map. A carve refuses when an untouched claim on the
  path doesn't map, and fixing that by carrying is what moves the anchor.
- A test fixture that runs a command writing machine-wide state, such as a shared forge budget's ledger, points
  that state at its own folder. A fixture that snapshots its own folder otherwise counts the new files.

## Examples

A supervisor test file held by lane 2 in four spans, and lane 1 needing one line inside them for a new story:
carving it required carrying lane 2's spans from `142865580767` to `83bbcfdea560`. Lane 2's story, cut from
`fe0a43db`, then failed its hand-off on lines `[1, 62)` and `[102, 3869)`. Each was the base's own insertion, after
lines 84 and 3860, that its branch didn't have.

## Related

- `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md`
- `docs/solutions/best-practices/select-by-what-reads-a-change-2026-11-08.md`
