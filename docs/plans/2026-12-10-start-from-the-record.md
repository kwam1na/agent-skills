---
title: Start lanes and seats only from what the record shows - Plan
type: feat
date: 2026-12-10
reviewSlug: start-from-the-record
status: draft
execution_posture: test-first
---

# Start lanes and seats only from what the record shows - Plan

## Outcome

A delivery's lanes and seats start from what its record says, never from what a checkout happens to look like:

- `lead-init` records every lane the plan names, so a lane starts its first story with no `lead-assign`, and
  `lane-start` refuses an unassigned story before it makes or records anything.
- A session the record can't place is told so, warned rather than blocked, and shown both what a lead and what a
  lane would run.
- `lead-setup` drafts the delivery's finish lines from the plan, as it drafts lanes, order and criteria.
- Moving `delivery` between seats journals no settle or peer merge twice, and keeps the settle window.
- `lead-setup` and `doctor --delivery` name a plan story that is already done, and the registry-pinned files a story
  must reach that its lane doesn't own.

This answers epic V26-4173. Its stories are V26-4031, V26-4032, V26-3635, V26-3930 and V26-3612, which also holds
V26-3641's scope. The facts below were read from main at `226794e7`. RD is
`skills/run-delivery/scripts/run_delivery.py` and DS is `skills/orchestrate-work/scripts/delivery_state.py`.

This epic is delivered as a shared delivery. Its record is opened with `plan-open`. A second seat, on another
machine, joins it, reviews the plan with this one, and holds lane 2 during the delivery. See Seats.

## Scope

In scope:

1. `lead-init` seeds the record's `lanes` rows (V26-4031).
2. `lane-start` checks its story's assignment before it makes a checkout, and records its session before any step
   that can fail after that (V26-4031, V26-4032).
3. `lead-brief`, `doctor --delivery` and Needs you name unassigned stories that a lane could start, and a story
   checkout whose story is still planned (V26-4031).
4. The stop hook warns a session it can't place, naming both roles, rather than blocking it with the lead's demand
   (V26-4032 criterion 3).
5. `lead-setup` drafts `finish` from the plan's `## Finish line` section (V26-3635's open half).
6. `collab give --scope delivery` carries the integration target's settle state and window. `peer_merges` dedupes
   from the record, and `lead-wait --target-quiet` refuses on a seat without `delivery` (V26-3930).
7. `lead-setup` notes plan stories already done or canceled. A binding declares which files a story naming certain
   paths must also reach, and `lead-setup` and `doctor --delivery` warn when its lane doesn't own them (V26-3612,
   V26-3641).

Out of scope:

- The plan format, and `lead-assign`'s own behaviour.
- Where lanes run on an integration base.
- The stop hook's lane half, which V26-3676 shipped.
- Reading tracker items outside the epic's snapshot. A plan that says it will close an item from another epic is not
  checked. V26-3612's case was such an item, V26-1654, and its criterion c1 is reworded to plan stories (see Tracker
  changes).
- Reading another machine's peer records. A target peer only the old `delivery` holder could read is named at the
  handover, not settled by the new one.
- Any plan-review command reading a plan's content. Plan review still runs no checks.

## How it works today

- **Lane rows.** `lead_init` (RD:11426) writes `planned`, `finish`, `laneOwnership` and `regionsSettled`, and no
  `lanes` key. DS `init` (DS:1576) accepts only those keys, and `initial_state` sets `"lanes": []`. Only
  `lead-assign` (RD:13306) and `lead-add-lane` (RD:13223) write lane rows. `SKILL.md` line 10 says `lead-init` seeds
  "ownership and story lanes", which is true of `laneOwnership` and `planned[].lane` and silent on rows.
- **`lane-start` order** (RD:5860). It checks lanes and tools, makes the checkout, runs prepare and hooks, then
  `mark_building` patches as the lane. DS refuses that patch with "there is no lane lane-N" when the lane has no row.
  `record_session` (RD:5913) comes after, so it never runs on that refusal.
- **Seating** (`seat_of`, RD:15735). A recorded session id wins: lane first, then lead. Without one, a cwd inside a
  story checkout is that lane, and a cwd in the checkout holding the record is the lead. A lane session with no
  recorded id working in the lead's checkout is taken for the lead, and the stop hook asks it to start `lead-wait`
  (RD:15910).
- **No report.** `lead-brief`, `doctor`'s `check_delivery` (RD:21203) and Needs you (`lane_needs`, RD:16369) read lane
  rows or the delivery file's lanes. None names a story with no row, or a story checkout under a planned story.
- **Finish lines.** `draft_delivery` (RD:10672) writes `"finish": []`, plus `EVIDENCE_FINISH` when a story has video
  evidence. Only `build_preview` (RD:7958) reads `## Finish line`, at RD:7986.
- **Settle state.** `target_settles` (RD:18871) runs only on the `delivery` holder and reads the `targets` flow log,
  which `CARRIED_LOGS` (`tracker_publisher.py:172`) doesn't carry. Its `busyAt` marks are this machine's clock. Its
  `settled` marks are target peers' journal ids as this machine reads them, and its peer rows are this machine's paths.
  `target-quiet.json` is written by `lead_wait` (RD:15649) with no scope check. `give_delivery` (RD:21697) carries five
  members, which `collab.peer_carried` (`collab.py:295`) whitelists.
- **Peer merges.** `peer_merges` (RD:18811) dedupes only on the local `peers` log and never reads the record's
  `peer.merged` entries. `skills/orchestrate-work/SKILL.md` line 1100 says that log is "replaced" by those entries,
  which is true of `finish` and not of `peers`.
- **Plan checks.** `lead-setup` collects notes and never refuses on one. It drops canceled snapshot items silently
  (RD:10770) and says nothing of a completed one. Doctor's `story-files` row (RD:21340) warns of a named file outside
  its lane. The files a new kind, script or test module must reach exist only as prose in
  `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md`. That note leaves out several and
  misstates the catalogue's order: the binding must be sorted (`CATALOGUE_IDS`, `tests/test_own_deliveries.py:51`).

## Finish line

All of the following hold at the integration base's head when it merges into `main`.

1. After `lead-setup` and `lead-init` on a plan in plan-work's format, the record holds one row for each lane the
   delivery file names, and `lane-start` of a first-tier story succeeds with no `lead-assign`.
2. `lane-start` of an unassigned story refuses, leaves no checkout, branch or prepare marker, and prints the
   `lead-assign` command that would assign it.
3. `lead-brief` and `doctor --delivery` each name every unassigned startable story. A story checkout whose story is
   still planned is a Needs you item, and it clears once the start is recorded.
4. A session the hook can't place is warned, not blocked, by a message that says so and names both roles' commands.
   The recorded lead, and a lead whose id is the only one in the lead's checkout, are still blocked until they wait.
5. `lead-setup` drafts one finish line per bullet of the plan's `## Finish line` section, and notes a plan without one.
6. Across a `collab give --scope delivery`, the new holder journals no second `target.settled` or `peer.merged` for
   what the old holder already journalled, and keeps the settle window. `lead-wait --target-quiet` on a seat without
   `delivery` refuses with `scope.not_held` and writes nothing.
7. `lead-setup` notes a plan story whose tracker item is completed or canceled. With this repository's binding,
   `lead-setup` and `doctor --delivery` warn of a story that names `journal-kinds.json`, or a new script or test
   module, without listing or owning the files that registry pins.
8. This delivery ran as a shared record with two seats on two machines. Seat 2 held lane 2 and handed off V26-3930,
   which seat 1 accepted and merged through the queue it held.
9. Every story merged with its lenses aligned. Catalog, profiles and provenance are refreshed. The full suite passes
   on macOS with Python 3.11 inside `tests/suite-budget.json`, with no number in the budget raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4031, V26-4032, V26-3635, V26-3612 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/schemas.json`, `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md`, `.agents/run-delivery.json`, `tests/test_run_delivery.py`, `tests/test_run_delivery_hooks.py`, `tests/test_waits.py`, `tests/test_orchestration_state.py`, `catalog.json`, `profiles/` |
| 1 | 2 | V26-3930 | `skills/run-delivery/scripts/tracker_publisher.py`, `skills/orchestrate-work/scripts/collab.py`, `skills/orchestrate-work/SKILL.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_collab_colead_runtime.py`, `tests/test_lead_wait.py`, `tests/test_run_delivery_peers.py` |

Lane 1's four stories edit `run_delivery.py`'s setup, start and doctor code, so they run in turn. V26-3930 edits
other functions of the same file. Before lane 2 starts, the lead carves `run_delivery.py` (see Shared resources) so
that lane 2 holds spans covering `give_delivery` through `take_delivery`, `peer_merges` and `target_settles`, the
target-quiet helpers, and `lead_wait`, and lane 1 holds the rest. `provenance.lock.json` is a declared shared
output: each lane refreshes the digests it changes, and a conflict confined to it is settled by the writer.

## Stories

### V26-4031. Never let a lane work on a story the record doesn't show as started

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/wait-words.json`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_waits.py` and
`tests/test_orchestration_state.py`.

Decisions:

1. **`lead-init` writes the rows in its first state write.** DS `init` accepts `lanes`. `lead_init` seeds one row
   per lane of the delivery file, in its order, shaped as `lead-assign` writes it: `assigned` with its first
   unsettled story as focus when it has planned work, else `idle` as `lead-add-lane` writes it. A planning takeover
   writes the same rows in its patch. Why: the record then matches what the plan says, and `lead-assign` keeps its
   meaning as a move.
2. **`lane-start` checks the assignment first.** Before the checkout it requires a row for the story's lane and the
   planned entry's lane to equal it. Otherwise it refuses with `lane.unassigned`, making nothing, and prints the
   `lead-assign KEY --lane L --title T` that fixes it. Why: every precondition is checked before anything is made,
   which is the rule this story's Compounding Opportunity asks for.
3. **An unrecorded start is a Needs you item.** A checkout at `lane_checkout(key)` whose story is still `planned`
   adds one item, kind `startUnrecorded`, naming the story and the `lane-start` to run again. It is scoped
   `seat:<writer>`, as `listener` and `laneUnreadable` are: only the machine holding the checkout can see it or run
   that `lane-start`, so on a shared record the item names that seat, never the `delivery` holder. The
   `prepared` marker is the sign a start has passed its long step: a checkout without it is a start still preparing
   and adds nothing. A rerun of `lane-start` after the marker skips prepare, so the item never invites a second
   prepare beside a first. A recorded lane session exempts nothing, since V26-4032 records it before the checkout. It needs a `wait-words.json`
   template, a `tests/test_waits.py` `given` entry and a `NEED_SCOPES` row of `seat:<writer>`.
4. **`lead-brief` and `doctor` list owed assignments.** Doctor gains a `warn` row, `assignments`: each startable
   story (every `after` key settled) whose lane has no row, or whose planned lane differs from its row's or its
   `assignedLane`, with its `lead-assign` command. `lead-brief` prints the same list. `lead-init` prints it only for
   a record taken over from an older generation, since its own seed leaves nothing owed.
5. **Seeding bypasses no readiness check.** `lead-assign` refuses a story the tracker can't start yet. `lead-init`
   seeds rows without that refusal, and doctor's existing `readiness` row still warns of such a story. Why: the plan
   already assigns it, and the refusal belongs to moves.

Done when:

1. After `lead-setup` and `lead-init` on a plan in plan-work's format, the record's lanes and assignments match the
   plan, and `lane-start <first-tier story>` succeeds with no `lead-assign`.
2. `lane-start` of an unassigned story leaves no checkout, branch or prepare marker behind, records no session, leaves
   the record's state and journal byte-identical, and prints the `lead-assign` command.
3. `lead-brief` and `doctor --delivery` each name every unassigned startable story, and name nothing after a plain
   seeded init.
4. A story checkout whose story is still planned appears in Needs you and on the live view, and clears once the start
   is recorded.
5. `SKILL.md`'s claim that `lead-init` seeds story lanes is true, and a test holds it.

Test scenarios:

- A one-lane plan with four ordered stories on an integration base: lane-1 has one `assigned` row, and the first
  story starts with no `lead-assign`. On that record doctor's `assignments` row is not a warning, and `lead-brief`
  lists nothing owed.
- A two-lane plan on the default base where lane 2 has no planned work: lane 1's row is `assigned` and lane 2's is
  `idle`.
- A story section without its lane sentence: `lead-setup` already notes it. `lane-start` refuses before making a
  checkout and names `lead-assign`; `sessions.json` holds no entry for the calling session, and the record's state
  and journal are byte-identical. Doctor lists it.
- A story whose `assignedLane` differs from its lane's row: `lane-start` refuses with `lane.unassigned`, and doctor
  lists it.
- A story with no row whose `after` story hasn't settled: left out of the owed list.
- V26-4031's SHFT-7807 shape: a record with no rows and an existing, prepared story checkout. Needs you shows the
  unrecorded start, and recording it clears it. A checkout with no `prepared` marker raises no item, and nor does a
  planned story with no checkout.
- A `lane-start` that fails at a hook after prepare, with its session recorded: the prepared checkout under a
  planned story raises `startUnrecorded`, and a rerun that records the start clears it.
- In `tests/test_waits.py`'s two-seat stamping cases, with seat 1 holding `delivery`: a `startUnrecorded` item
  written by seat 2 is stamped `seat:` seat 2 and names seat 2, never the `delivery` holder.
- A planning takeover by `lead-init` seeds the same rows as a plain init.

### V26-4032. Don't treat a lane session in the lead's checkout as the lead in the stop hook

Lane 1, tier 1, after V26-4031. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery_hooks.py` and `tests/test_run_delivery.py`.

V26-3676 shipped criteria 1 and 2 by seating a session by its recorded id. What is left is the root cause, which
V26-4031's decision 2 removes, and criterion 3.

Decisions:

1. **`lane-start` records its session as soon as the assignment check passes**, before the checkout. A start that
   fails later, at prepare or at a hook, still leaves the session seated as that story's lane.
2. **The cwd fallback marks a doubt, and still seats.** When `seat_of` seats a session as the lead by its cwd alone,
   and `sessions.json` records another session as the lead, the session is seated as the lead with a doubt. With no
   lead recorded, or no session id from the host, the fallback stands as today. Why: nothing prunes `sessions.json`,
   so a lead restarted under a new session id is exactly this case, and it must still be asked to listen.
3. **A doubted session is warned, not blocked.** Where the lead's demand would block, a doubted session gets a warning
   instead, naming both roles: this session isn't the recorded lead; if it leads, start the wait (the `lead-wait`
   command); if it is a lane, run `lane-start` from its own checkout. A lead that then runs `lead-wait` records itself,
   and the doubt is gone.

Done when:

1. A lane session whose `lane-start` refused, working in the lead's checkout while another session is the recorded
   lead, ends a turn without being blocked, and its message names both roles.
2. The recorded lead session in that checkout is still blocked with the `lead-wait` demand when it has none running.
3. A session whose role can't be told apart gets a message saying so and naming both roles, not the lead's block.

Test scenarios, in `SessionSeatTests` and `LeadMayStopTests`, on their fixtures:

- An integration-base delivery: a lane session in the lead checkout with a recorded lead elsewhere gets the warning
  that names both roles, and is not blocked.
- A new session id in the lead checkout, an older lead session recorded and no wait running: warned with the
  `lead-wait` command. After it runs `lead-wait`, it is the recorded lead and is blocked as one.
- A host session id in the lead checkout with no lead recorded: seated as the lead and blocked with the demand.
- The recorded lead with no wait: the demand stands.
- No session id from the host: behaviour unchanged.
- A `lane-start` that fails at prepare: the session is recorded as that story's lane.

### V26-3635. Draft the delivery's finish lines at setup

Lane 1, tier 1, after V26-4032. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md` and `tests/test_run_delivery.py`.

V26-3676 shipped the stop-hook half. This story is the finish-line half.

Decisions:

1. **One parser.** `draft_delivery` reads `## Finish line` through the reader `build_preview` uses, so the preview and
   the delivery file draw the same lines. Each top-level list item becomes `{id: "finish-N", text}`, numbered in
   order.
2. **Drafted lines are the lead's to mark.** Each carries `"covers": {"criteria": [], "proofs": []}`, which
   `plan_covers` reads as lead-held, so the supervisor never marks a drafted line met on its own. `lead-setup` notes
   how many lines it drafted, and that the lead narrows `covers` on any line the record can prove. Why: a line with no
   `covers` covers every criterion and is met once the stories' proofs land, which would claim "the full suite passes"
   before it has run.
3. **A plan without the section is noted:** "the plan has no 'Finish line' section: drafted no finish lines".
   `EVIDENCE_FINISH` is still added after the drafted lines when a story has video evidence.
4. **`--force` keeps the delivery file's `finish`**, as it keeps `approvals` and `outOfScope`.

Done when:

1. `lead-setup` drafts one finish line per bullet in the plan's finish-line section.
2. With no such section, it notes it, as it does for criteria.
3. A rerun with `--force` keeps finish lines the lead edited.

Test scenarios, in `RunDeliveryPlanFormatTests`:

- A plan with a three-bullet `## Finish line`: three lines, in order, each with empty `covers`. A numbered section
  drafts the same.
- After every story's proofs land, no drafted line is marked met by the supervisor.
- No section: the note, and `finish` empty.
- A story with video evidence: the drafted lines, then `EVIDENCE_FINISH`.
- `--force` after the lead edits a line: the edit stands.

### V26-3612. Have lead-setup and doctor check the tracker items a plan names and the files a new kind must reach

Lane 1, tier 1, after V26-3635. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/schemas.json`,
`.agents/run-delivery.json`,
`docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md` and `tests/test_run_delivery.py`.

Decisions:

1. **The check lives in `lead-setup` and `doctor`, not plan review.** Plan review reads no plan content and needs no
   tracker. `lead-setup` already reads the snapshot and prints notes, and doctor already warns of named files outside
   a lane. Why: no new command, so no command-table pin moves, and both readers already hold what the check needs.
2. **Done stories are noted.** `lead-setup` notes each plan story whose snapshot item is `completed`, and each one
   dropped as `canceled`, instead of dropping it silently. A plan's stories are what it says it will close.
3. **Which files a path must reach is binding data, not code.** The binding gains an optional key, `planReach`: a list
   of `{when, new, alsoTouches}`. `when` is a path pattern, `new` (default false) limits the rule to a path not
   tracked at the base, and `alsoTouches` lists the paths the story must also list or its lane must own. Why: the
   registries are this repository's, so an adopter declares its own, and a missing key changes nothing.
4. **Both readers warn and never refuse.** `lead-setup` adds a note per story, and doctor's `story-files` row adds the
   reach warnings beside its existing ones. A plan may still move a file between lanes before the lane starts.
5. **This repository's binding declares three rules.** `journal-kinds.json` reaches `tests/test_journal_kinds.py`,
   `tests/fixtures/journal-kinds/vectors.json`, `tests/test_journal_shape.py` and the guide. A new
   `skills/*/scripts/*.py` reaches `provenance.lock.json`, `profiles/` and `tests/test_release_integration.py`. A new
   `tests/test_*.py` reaches `tests/test_own_deliveries.py` and `.agents/orchestration.json`. The solution note is
   corrected to say the catalogue is sorted, and to point at the binding as the list.

Done when:

1. A plan story whose tracker item is completed or canceled is noted by `lead-setup`.
2. A plan story naming `journal-kinds.json` without the registry files it pins, listed or owned by its lane, is
   warned of by `lead-setup` and by `doctor --delivery`.
3. A story adding a test module gets the catalogue files named.
4. Neither reader refuses, and a binding without `planReach` gives no reach warning.

Test scenarios:

- A snapshot with one story completed and one canceled: two notes.
- A story naming `skills/orchestrate-work/references/journal-kinds.json` whose lane owns one of the pinned files: one
  warning, from both readers, naming exactly the others.
- The same story whose lane owns every `alsoTouches` path: no warning. The same story listing them in its `Files:`
  sentence: no warning.
- A story naming a `tests/test_new.py` not tracked at the base: the catalogue files are named. An existing test
  module named: no warning.
- No `planReach` in the binding: no warning.
- This repository's own `.agents/run-delivery.json`: it holds the three rules of decision 5, every `alsoTouches`
  path exists in the tree (`profiles/` as a folder), and a story naming `journal-kinds.json` and owning none of them
  gets back the four files that rule names.

### V26-3930. Carry the integration target's settle state when delivery moves between seats

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/tracker_publisher.py`, `skills/orchestrate-work/scripts/collab.py`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/SKILL.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_collab_colead_runtime.py`,
`tests/test_lead_wait.py` and `tests/test_run_delivery_peers.py`.

Decisions:

1. **The `targets` log is not carried as it stands.** Its `busyAt` marks are one machine's clock, and its peer rows
   are one machine's paths. Carried, they would mix two machines' readings, which the skill page forbids.
2. **Delivery carries a sixth member, `targetSettle`.** It holds the window in seconds, and for each target peer, by
   delivery key, the commit of the last merge the holder settled. `give_delivery` writes it, the
   `delivery-partition/1` schema's `carried` properties gain it, and `collab.peer_carried` admits it. `take_delivery` writes it into the new holder's `targets` log and `target-quiet.json`, mapping each
   commit to that peer's `candidate.merged` entry on its own machine. Why: a commit means the same merge on every
   machine, and a journal id doesn't.
3. **The new holder starts its quiet window at the take.** No `busyAt` is carried, so a settle after a move waits at
   least one full window. Why: a later settle is safe, and a settle from a clock it can't read is not.
4. **`peer_merges` dedupes from the record.** Before journalling, it skips a merge the record already holds as
   `peer.merged` with the same peer, head and subject, whatever its origin. The skill page's `peers` row becomes true
   as written. Nothing about `peers` is carried.
5. **`lead-wait --target-quiet` refuses off the holder.** On a shared record a seat without `delivery` is refused with
   `scope.not_held` through `require_scope`, before it records its session or writes the window. An unshared record
   is unchanged. Epic V26-4118 adds a refusal at the top of `lead_wait`, and this check goes after it.
6. **A target peer the new holder can't read is named.** `take_delivery` prints each peer in `targetSettle` with no
   record on this machine, and settles nothing for it.

Done when:

1. Across a `collab give --scope delivery`, seat B's `target` step journals no second `target.settled` for a merge
   seat A settled, and keeps A's window.
2. Seat B's `peers` step journals no second `peer.merged` for a merge A journalled.
3. `lead-wait --target-quiet` on a seat without `delivery` refuses with `scope.not_held` and writes nothing.
4. The skill page's input rows for `targets`, `target-quiet.json` and `peers` say what the code does.

Test scenarios, on `PublisherFixture.hand_over()` with `AcrossSeatsFixture`'s `on()`, in one new class in
`tests/test_collab_colead_runtime.py`:

- A settles a target peer's merge, hands delivery to B, and B's `target` step journals nothing for it. B's view of
  the target peer gives that merge a different `candidate.merged` journal id from A's, with the same commit, and B's
  `targets` log marks B's own id. A later merge settles once, at least one window after the take.
- A carried commit with no matching `candidate.merged` entry on B is not marked settled.
- A journals a `peer.merged`, hands delivery to B, and B's `peers` step journals no second one. A later merge from the
  same peer, with a new head, is still journalled once.
- A window of 120s set on A is 120s on B after the take.
- A peer in `targetSettle` with no record on B is printed and left.
- A partition carrying `targetSettle` validates against `delivery-partition/1`.
- In `tests/test_lead_wait.py`'s `TargetQuietTests`: on a shared record, a seat without `delivery` is refused;
  `target-quiet.json` and `sessions.json` are byte-identical and the journal gains no entry. The holder still writes
  the window.

### V26-4180. Tell a shared record's seats about open non-blocking feedback and a plan changed since they read it

Lane 1, tier 1, after V26-3612. Added mid-delivery: Found planning this delivery: seat 2's non-blocking feedback #14 and #15 sat unseen, so the operator added it to the epic.

## Seats

This epic is planned and delivered as a shared record, to exercise that flow end to end.

1. Seat 1, this machine, commits this plan and opens its record with `plan-open --plan P --key V26-4173`. It holds
   every scope.
2. Seat 2, the operator on another machine, runs `collab join --key V26-4173` on a fresh clone. Seat 1 admits it as an
   approver with `collab admit`.
3. Seat 2 raises its review of the plan as `collab feedback` on the sections it concerns. Each seat follows the other
   with `collab watch`. Plan review rounds run from seat 1 as usual.
4. Both seats endorse the same plan commit with `lead-plan endorse`. Then `lead-setup` and `lead-init` take the
   record over in place.
5. After `lead-init`, seat 1 gives `lane:lane-2` to seat 2, and seat 2 builds V26-3930 in its own checkout. Seat 1
   keeps `delivery` and `queue`, and accepts and merges both lanes' stories.
6. A move of `delivery` to seat 2 and back is the operator's call, and it proves V26-3930 only once the candidate
   carrying it is applied on both machines, as Record shape and release plans. A move made under `linear-v4.9.0`
   runs the code before the story, so it shows the double journalling the story fixes rather than the fix.

Each seat runs the same installed generation, `linear-v4.9.0`. A partition from another generation is held, so neither
seat updates during the delivery.

## Shared resources

- **`run_delivery.py`.** Both lanes edit it, in disjoint functions. The lead carves it with `lead-own --carve` at
  the integration base before lane 2 starts, giving lane 2 anchor spans for `give_delivery` through `take_delivery`,
  `peer_merges` and `target_settles`, the target-quiet helpers and `lead_wait`, and lane 1 the rest. A lane that needs
  a line outside its spans asks the lead for a regrant.
- **`schemas.json`.** Lane 1 edits it for `planReach`, and lane 2 for the partition's `carried` member. The lead
  carves it the same way: lane 2 holds the span of `delivery-partition/1`'s `carried` properties, and lane 1 the rest.
- **`provenance.lock.json`.** A shared output. Each story refreshes its digests with `scripts/update-provenance.py`,
  and a conflict confined to it is settled by taking either side and running the writer.
- **`catalog.json` and `profiles/`.** Lane 1's. Lane 2 adds no output, so it changes neither. If its text change to
  `skills/orchestrate-work/SKILL.md` needs a catalog line, it asks lane 1's owner through the lead.
- **The in-flight epics.** V26-4118 (close-and-wait) edits `lead_wait` and `tests/test_lead_wait.py`. V26-4113
  (base-moves) edits `handoff`, `accept_named` and `Config` in `run_delivery.py`. Whichever epic lands second merges
  the other's work at its integration step. Nothing else in flight touches the functions this epic changes.
- **Processes and ports.** No story starts a server. Fixtures' git repositories live in each test's own folder. The
  hook and supervisor tests keep their existing markers.
- **The machine.** Module runs and the full suite claim slots through `gate` and `lead-suite`. Seat 2's lane claims
  its own machine's slots.

## Record shape and release

- **Record fields:** none added. `lanes` rows already exist; `lead-init` now fills them.
- **Journal kinds:** none added. V26-4031's `lead-init` and V26-3930's `take_delivery` write existing kinds, so each
  names `tests.test_journal_shape` in its checks.
- **Needs you kinds:** one, `startUnrecorded` (V26-4031), with its template, test entry and scope row.
- **Binding keys:** one, `planReach` (V26-3612), optional, documented in `config.md` and its schema.
- **Partition members:** one, `targetSettle`, carried with delivery (V26-3930), added to `delivery-partition/1`'s
  `carried` properties. That object allows no other members, so an older generation's `read_partition` refuses a
  partition carrying it. That is why seats on different generations are held, and why the release goes out as a
  candidate first.
- **State tool:** `init` accepts `lanes` (V26-4031).
- **Release:** additive. Because the partition gains a member that two machines exchange, the release goes out as a
  candidate first, is applied on both seats' machines, and is promoted on the same commit.

## Sensors

- **V26-4031:** `tests.test_run_delivery`, `tests.test_orchestration_state`, `tests.test_waits`,
  `tests.test_run_delivery_tracker`, `tests.test_journal_shape` and `tests.test_planning_record`.
- **V26-4032:** `tests.test_run_delivery_hooks` and `tests.test_run_delivery`.
- **V26-3635:** `tests.test_run_delivery`, `tests.test_run_delivery_plan_preview` and `tests.test_run_delivery_finish`.
- **V26-3612:** `tests.test_run_delivery`, `tests.test_own_deliveries` and `tests.test_lead_assign_owns`.
- **V26-3930:** `tests.test_collab_colead_runtime`, `tests.test_lead_wait`, `tests.test_run_delivery_peers`,
  `tests.test_collab_partitions`, `tests.test_orchestration_state` and `tests.test_journal_shape`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, `tests.test_registry` and `tests.test_linear_qualification`.
- **The epic, on the integration candidate:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json`, on macOS with Python 3.11, through `lead-suite`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised. V26-4031's and V26-4032's cases are
added to fixtures their classes already build. V26-3635's and V26-3612's are `lead-setup` drafts on
`RunDeliveryPlanFormatTests`' fixture. V26-3930 adds one class on the existing two-seat fixtures and starts no
supervisor. If the candidate's run goes over, the lane that added most makes its cases cheaper before the epic
closes.

## Tracker changes before setup

`lead-setup` reads each story's criteria from its ticket, so each ticket is made to match this plan first.

- **V26-4031:** Acceptance Criteria become this plan's five, and Test Scenarios this plan's list.
- **V26-4032:** Summary and Scope note that criteria 1 and 2 shipped with V26-3676. Acceptance Criteria become this
  plan's three.
- **V26-3635:** the title becomes "Draft the delivery's finish lines at setup". Its first acceptance criterion and
  item 1 of its Summary are removed as shipped with V26-3676. Acceptance Criteria become this plan's three.
- **V26-3612:** the title becomes "Have lead-setup and doctor check the tracker items a plan names and the files a new
  kind must reach". Scope says the check lives in `lead-setup` and `doctor`, and Acceptance Criteria become this
  plan's four.
- **V26-3930:** Acceptance Criteria become this plan's four.
- **V26-4173:** its description points at this plan, and its Order section records that V26-3930 runs in lane 2 on
  seat 2.

## Approval handoffs

1. Both seats review this plan, settle every blocking feedback, and endorse one commit after its review aligns.
2. The tracker edits above are made before `lead-setup`.
3. The operator grants the lanes' authority at setup, and merges the integration change request into `main`.
4. The operator rules on the release candidate, and on the optional `delivery` move in Seats step 6.

## Risks

- **A shared record across machines is this epic's subject and its tool.** A sync fault mid-delivery stalls both
  seats. A seat that falls behind is held, not lost: the lead reports it, and the epic can go on unshared only by
  operator decision, since a shared record never becomes unshared.
- **Carving `run_delivery.py`.** A base move that touches a span makes it stop mapping, and Needs you names it for a
  regrant. The four lane-1 stories touch other functions, so the spans should keep mapping.
- **V26-4118 lands first.** Then V26-3930's `lead_wait` change sits after its refusal at merge. If it lands later,
  V26-4118's integration takes this epic's change.
- **Seeding rows changes a long-standing first state.** A test that counts lane rows after init, or that runs
  `lead-assign` to create the first row, may need its expectation re-derived. Lane 1's first story lists them in its
  hand-off.
