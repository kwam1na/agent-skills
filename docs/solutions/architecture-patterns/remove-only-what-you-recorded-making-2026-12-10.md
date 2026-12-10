---
title: "Remove only what you recorded making"
date: 2026-12-10
category: architecture-patterns
module: run-delivery
problem_type: architecture_pattern
severity: medium
tags: [close-out, cleanup, worktrees, branches, ledger, lead-retire]
applies_when: "A command cleans up checkouts or branches it, or a sibling command, made earlier: a close, a retire, a sweep"
---

# Remove only what you recorded making

## Problem

An integration delivery's close left its checkouts and branches for the lead to remove by hand. The integration
branch, the integration review's lens checkouts and review branch, and the story branches of an integration that
landed later all stayed behind. The close knew a story's checkout and branch only by the delivery file's naming
patterns. It knew the lead's checkout only as a path the delivery file names. It had no way to tell a branch the
delivery made from one of the same name that someone else made. So it removed little, and what it did remove it
picked by name.

## Solution

Each command that makes a checkout or a branch writes one line into a ledger as it makes it, and only for what it
made. A branch that already existed is not recorded. The ledger is `<git-common-dir>/agent-skills/resources/<key>.jsonl`,
next to the registry of deliveries, so it outlives the lead's checkout and every checkout of the repository can reach
it. A removal is a line too, and so is a fact a later command learns, such as a branch's change request.
`lead-made` records what the lead made by hand.

The retire removes only what the ledger lists, in an order that keeps each step possible:

- other checkouts first, a lens checkout before the checkout it sits in;
- then the lead's checkout;
- then local branches, since a checked-out branch can't be deleted;
- then remote branches, since the lead's pushed-head test needs them still there.

Each removal has its own safety test. A checkout needs no change, no checkout nested inside it, no process in it,
and its head pushed or merged. A branch must be merged into the target, or into a branch that was, or have its change
request merged at or above its tip. Whatever it can't remove yet, it names with the reason and the exact command.
Run again later from the main checkout, it finishes from the ledger alone.

## Why This Matters

Choosing what to delete by name pattern is a guess, and git operations that delete things don't undo. A record made
when the resource is made turns every later deletion from a guess into a lookup. It also gives the close a list of
what is still standing and why, instead of silence. The record has to live beside the repository rather than in the
delivery record, because the lead's checkout, which holds the record, is among the things removed, and setup makes
resources before any record exists.

## Prevention

When you add a command that makes a checkout or a branch, write its ledger line in the same place you make the
resource. When you add a cleanup, read the ledger and leave alone anything it doesn't list. Test a cleanup with a
resource of the same naming pattern that no command recorded: it must survive and be named. Test an interrupted run
too: a second run must finish without removing anything twice. And test a line that a crash cut short: it must be
dropped, not read.

## Examples

Take an integration delivery whose change request hasn't landed when it closes. The retire removes every checkout
whose head is pushed. It lists the integration and review branches, local and remote, as not yet merged into the
target. Once the change request lands, `lead-retire --delivery KEY` from the main checkout deletes them, and then
the ledger itself.

## Related

- `skills/run-delivery/SKILL.md`: the `lead-retire`, `lead-made` and `lead-cleanup` rows.
- `skills/run-delivery/references/config.md`: `cleanup.deleteRemoteBranches`, which governs every remote branch the
  close deletes.
