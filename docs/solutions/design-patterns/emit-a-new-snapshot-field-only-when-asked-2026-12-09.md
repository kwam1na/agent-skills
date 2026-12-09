---
title: "Emit a new snapshot field only to the reader that asks for it"
date: 2026-12-09
category: design-patterns
module: delivery-views
problem_type: design_pattern
severity: medium
tags: [snapshot, schema, writer-generation, upgrade]
applies_when: "A producer shared by several generations adds a field to a shape whose objects refuse unknown fields"
---

# Emit a new snapshot field only to the reader that asks for it

## Problem

`work-snapshot/1` items refuse a field the schema doesn't name. The binding runs
the snapshot producer from `.agent-skills/current`, which moves to a new release
as soon as one is applied. A running delivery's record can still be pinned to the
writer generation it started on, and that writer validates each snapshot its sync
takes with its own, older schema. A producer that added `sections` to every item
would have every such sync refused, from the moment the release is applied until
the lead runs `lead-upgrade-writer`.

The installed generation's own validator showed it before anything shipped:
`/items/0/sections: no value is allowed here`.

## Solution

The producer gives the new field only when asked: `snapshot.py --sections`, or
`AGENT_SKILLS_SNAPSHOT_SECTIONS=1` in its environment. The one reader that needs
the field, `lead-setup`, sets the variable when it runs the binding's
`trackerSnapshot`. The supervisor's sync never sets it, so an older writer never
sees the field. An adopter's own snapshot command ignores the variable, and an
item without the field reads as "not checked", never as "missing".

## Why This Matters

A schema change that is optional for the reader is still a breaking change for
an older reader of a shape that refuses unknown fields. The producer and the
reader can be on different generations within one delivery, so "the field is
optional" does not make the release safe.

## Prevention

- Before adding a field to a shape that refuses unknown fields, check every
  generation that may validate it, the pinned writer included, not only the one
  being built.
- Prove it with the older generation's own validator on the new output.
- Keep the producer's default output byte-compatible with the older schema, and
  test that default against the schema without the new field.

## Examples

- `sections` on a tracker item: given to `lead-setup`, left out of the sync.

## Related

- [Record who wrote a field when a tool writes on a person's behalf](tool-written-fields-record-their-writer-2026-11-03.md),
  another case of a record read by more than one generation of its writer.
