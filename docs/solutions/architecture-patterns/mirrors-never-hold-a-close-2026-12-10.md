---
title: "Mirrors never hold a close; only proof does"
date: 2026-12-10
category: architecture-patterns
module: run-delivery
problem_type: architecture_pattern
severity: high
tags: [close-out, tracker-publisher, hosted-view, messaging, mirrors, archive]
applies_when: "A close-out step, a Needs you item or a close condition would wait on a copy of the record kept somewhere else: the tracker, the hosted view, a messaging channel"
---

# Mirrors never hold a close; only proof does

## Problem

The close waited on the tracker publisher in three places: a lagging ledger was a holding
"Needs you" item, the follow-ups step returned not done until the publisher filed them,
and the closing step waited after `delivery.closed` until the ledger covered it. So a
tracker outage, a revoked token or a publisher bug kept a finished delivery open. Its
supervisor kept passing, the archive never started, and nobody could act on the hold,
because it would only clear once the tracker answered.

## Solution

Tell the close's proof apart from its mirrors. A delivery's close rests on proof: every
story merged, every finish line met, no lane busy, `fullHealth` at the final head, the
compound-learning decision. The tracker, the hosted view and the messaging channel are
mirrors. Each copies the journal to somewhere people read it. So:

- A mirror's lag is shown and never holds. In "Needs you" the `trackerLag` item keeps its
  kind, source and words, names the unposted entries and the last error, and has
  `holding: false`. The close condition reads only holding items, so it passes.
- A close-out step that feeds a mirror is done once the record holds what it feeds. For
  example, follow-ups count as filed once they are in the record's `followups`.
- What the mirror lacked at the close goes with the archive, so the archive is enough to
  finish it later: `closed.json`'s `tracker` (`unposted`, `unfiled`, `error`), the same
  file at the archive's top, the close-out summary and the archived friction note, each
  with the command that posts it.
- Catching up is a command run from the archive, needing no lead checkout:
  `tracker-retry --archive PATH`, the same pattern as `hosted-retry --archive`. It is safe
  to run twice because each post carries a marker. An entry whose marker the tracker
  already holds is written to the archive's ledger as found, not posted again.

## Why This Matters

A mirror that lags shows the record less well, but it doesn't make the record less true.
Its failure modes are outside the delivery: a token, a site outage, an adapter bug. A
hold that only a third party can clear keeps a finished delivery open and keeps its
supervisor running for nothing. `lead-close` already didn't wait, so the supervised close
and the by-hand close disagreed about what a close means. The messaging channel's
`messagingLedger` items and the hosted publication pending at the close already followed
this rule. The tracker was the exception.

## Prevention

When you add a publisher, or a step that writes to one, check what it does at the close.
If the close condition, a close-out step's `done`, or a `holding` item depends on a
mirror's ledger, make it shown instead. Record what was left in `closed.json` and give it
a retry that runs from the archive and is guarded by markers. A test for this needs a
mirror that fails on every call: the delivery must still close, archive and stop, and the
retry must post each entry once and nothing on its second run.

## Examples

`lead-close` renders the live record once more after it copies the archive, and that
render can post the closing entry. The archive's ledger is then behind the tracker. A
later `tracker-retry --archive` reads the tracker's marker for that entry, writes a
`comment` line with `found: true` into the archive's ledger, and posts nothing. A retry
killed between the tracker's answer and its ledger line works the same way on its next
run.

## Related

- `skills/run-delivery/references/config.md`, "Tracker updates": the close never waits on
  the tracker, and what `closed.json`'s `tracker` holds.
- `skills/run-delivery/SKILL.md`: the `tracker-retry --archive PATH` row, and the paragraph on
  `hosted-retry --archive PATH`.
