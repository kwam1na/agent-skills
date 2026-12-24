---
title: <title>
reviewSlug: <slug>
status: draft
---

# <title> - Plan

*Read by run-delivery: `lead-setup` drafts the delivery's headline from front
matter `title`, or from this heading without " - Plan" when front matter has
none, and plan review reads `reviewSlug`. Each heading below is followed by one
line like this one, which opens with its kind: Required, Read by run-delivery,
or Optional with when to include it. Write the plan's own words in place of
each such line. A word in angle brackets stands for one value.*

## Goal

*Required: the outcome. Its first paragraph is the delivery's outcome when the
tracker's epic gives none.*

<outcome>

## How it works today

*Optional: include it when the plan changes existing behaviour. Name what the
plan reads by file and function.*

## Scope

*Required: the work in scope.*

- <in-scope item>

## Decisions recorded here

*Optional: include it when the plan settles an either-or. The plan preview
shows each numbered item as a decision.*

1. **<decision>.** <reason>

## Out of scope

*Required: what the plan leaves out. The plan preview shows its list.*

- <out-of-scope item>

## Docs response

*Required: whether the docs must change. Write `required`, with the docs that
change and what carries them, or `not-required`, with why. Plan review flags a
plan without this section.*

<docs response>

## Finish line

*Required: what is observably true when the plan is done. `lead-setup` drafts
one finish line per top-level item of this list.*

- <finish line>

## Units and order

*Read by run-delivery: in a plan a delivery runs, `lead-setup` drafts the
lanes and their files from this table. A lane's lowest-tier row is its owns,
and a later row lists only what the lane gains when an earlier item merges.
The dependencies are written here, in each row's items and tiers.*

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| <tier> | <lane> | <KEY> | `<path>` |

## Stories

*Read by run-delivery: each story is a `### KEY. Title` heading. Its first
sentence is the lane sentence, `Lane N, tier T, not blocked.` or `Lane N, tier
T, after KEY.`, which `lead-setup` drafts the story's lane and order from. The
posture follows it, then `Files:`. The delivery's criteria come from each
story's tracker item at setup. Until then, the plan preview draws a story's
criteria from its `Done when:` and `Scenarios:` lists.*

### <KEY>. <story title>

Lane <lane>, tier <tier>, not blocked. Test-first. Files: `<path>`.

Done when:

- <criterion>

Scenarios:

- <scenario>

## Tracker changes before setup

*Optional: include it when tracker items must be added, changed or closed
before `lead-setup` reads them.*

## Shared resources

*Optional: include it when lanes or lenses share files, ports or machines, as
plan-work's "Plan Extension Pins and Shared Resources" says.*

## Record shape and release

*Optional: include it when the plan changes a record's shape or a contract,
and say how it is released.*

## Sensors

*Required: the smallest honest repository sensors, by story.*

- <sensor>

## Approval handoffs

*Required: the approvals the plan needs and who gives them. The plan preview
shows its list.*

- <approval>

## Risks

*Optional: include it when a risk would change how the plan is run.*
