---
title: Harden the delivery workflow where recent programs stopped, stalled or misjudged - Plan
type: feat
date: 2026-12-17
topic: workflow-hardening
reviewSlug: workflow-hardening
execution: code
status: approved
approved: 2026-12-17
---

# Harden the delivery workflow where recent programs stopped, stalled or misjudged - Plan

## Goal

A program of several deliveries runs on one machine without the lead or the operator catching what the workflow
should have caught. Concretely:

- the full suite fits its budget and no test's verdict depends on machine load;
- the merge queue blames the candidate, the base or the environment correctly, and never calls a sound base broken;
- a stop, a stall or a stale page is pushed to whoever must act, not found when someone asks;
- a lead never carves, regrants or re-reviews by hand because a claim or a base moved;
- a failed or timed-out check leaves evidence that names what failed;
- forge and tracker limits and refusals are absorbed or surfaced, never silently dropped;
- a program is delivered as one thing: planned, followed, finished, released and followed up;
- a plan and a delivery's docs say what the tools read and what changed.

The operator asked for this on 2026-12-17, scoped to all eight epics below: "let's be ambitious as this is an
opportunity to harden the workflows". This plan is the program plan: it names the epics, what each holds and the order
they can run in. Each epic gets its own plan in this folder, in the delivery format, before it is delivered.

## Where the items came from

On 2026-12-17 the tracker's backlog held about 750 items. About half are Athena product work and are out of scope. Of
the rest, this program takes the items that change how a delivery or program runs in this repository's workflow
skills (`run-delivery`, `orchestrate-work`, `delivery-views`, `plan-work`, the kernel) and the test suite that guards
them. Each was read by title and summary against main at `faf58bc3` (linear-v4.12.0 applied).

What the reading found:

- **One program's friction, filed at once.** V26-4213 to V26-4247 came from a ten-epic program run on v4.10.0 and
  later. Most name a stop, a stall or a hand-rolled step, and several name the same weak spot from two sides: the
  queue's base verdict (V26-4225, V26-4226, V26-4229), unheard stops (V26-4236, V26-4243), stale hosted state (V26-4224,
  V26-4233, V26-4204).
- **The delivery commands program's own close-out.** V26-4184, V26-4185, V26-4190 to V26-4195 and V26-4204 were filed
  while closing it. Its integrations, and its lead's carving and regranting, are the evidence for epics 2, 4 and 5.
- **Open epics that this program absorbs.** V26-4174 (suite budget), V26-4170 (stopped runs), V26-4175 (truthful
  views) and V26-4176 (review journal) are Backlog epics whose items fit here. V26-4174 becomes epic 1; the other three
  hand their items to epics 2, 3 and 4 (Decision 2).
- **About 80 deferred pins.** Single "pin X" findings deferred from earlier reviews, in families under closed epics
  (V26-3305, V26-3307, V26-3530, V26-3585, V26-3602, V26-3656, V26-3689, V26-3775, V26-3794, V26-3845, V26-3893,
  V26-4066, V26-4102, V26-4111 to V26-4118). Each family goes to the epic that edits its code (Decision 3).
- **A gap not filed before.** The program hub reads member archives only on the machine it runs on, so a member closed on
  another machine reads Ready. Seen on the delivery commands program's hub for its epics 1 and 5. Filed as V26-4255, under epic 7.

## Epics

| # | Epic | Scope | Depends on |
| --- | --- | --- | --- |
| 1 | [V26-4174](suite-budget.md): Bring the full suite inside its budget, and keep it steady on a busy machine | The full suite runs inside every ceiling `tests/suite-budget.json` sets (1,740s wall, 90s for units run alone, 450s per unit, with `--workers 4`) on its reference machine, without raising a number, and no test's verdict depends on load. A load-flake item closes only on evidence taken under load: its module run while a second full suite, or `run-tests.py` with more workers, occupies the machine, failing at the base or before the fix and passing after it. One that no longer fails at the base closes as obsolete only when the same load, at the same base, is first shown able to fail a timing-bound test (it reproduces another load-flake item, or this item at a revision where it was reported failing), and the item's module then passes ten repeated runs under that load; those runs are its reason. An item that meets neither condition stays open in the epic. A load-flake is never closed by moving its unit into `serial`. It is never closed as obsolete on an idle run alone. Items: V26-3595, V26-3929, V26-3679, V26-3478, V26-3429, V26-3550, V26-3919, V26-4137, V26-4191, V26-4166, and the load-flakes V26-4092, V26-4094, V26-4140, V26-3833, V26-3659, V26-3698, V26-3699, V26-3705, V26-4218. | none |
| 2 | [V26-4248](queue-verdicts.md): Judge a failed check correctly in the merge queue | A forge rate limit or an unrelated base move never marks the base broken; a diff-scoped check's base re-run covers what the candidate's run covered; after a sync the queue waits for the required PR review of the new head; a suite whose only failures are known flakes (named tests the change doesn't touch, never a whole check) proceeds, to a merge or a release tag, and any other failure still holds; a suite-slot deferral is unverified, not broken; a red check is attributed to the base tree or the environment; a candidate accepted while a turn waits for slots joins it; an exclusive claim doesn't stall short runs; a stopped batch keeps its passed checks. Items: V26-4225, V26-4226, V26-4229, V26-4230, V26-3355, V26-2073, V26-4184, V26-4075, V26-4136, and pins V26-3494 to V26-3501, V26-3607, V26-3608. | none |
| 3 | [V26-4249](push-stops.md): Push every stop, stall and stale page to whoever must act | A stalled delivery or program raises and pushes attention; `lead-wait --follow` hears every queue stop; a hosted publisher that stops on a lapsed lease says so and the page says it isn't current; a closed or failed delivery's final page and the hub are retried until current, including after a long delivery; a close's skipped full health gives its own reason; the live view never goes back to running after the supervisor stops; every view fact has a producer. Items: V26-4236, V26-4243, V26-4224, V26-4233, V26-4204, V26-4231, V26-4169, V26-4189, V26-4206, V26-3710, V26-3711, V26-3580, and V26-4175's V26-4030, V26-4008, V26-3601, V26-3637, V26-3859, V26-3861, V26-4033, with pins V26-3631, V26-3633, V26-4108 to V26-4110. | 2 |
| 4 | [V26-4250](reviewed-work.md): Keep reviewed work and ownership without hand-work | A lane's review carry and reduce survive a regrant or a landing that carries its claims to a newer base; files that arrived by an authorized base merge aren't the story's; a provenance-only digest change doesn't break a carry; the lead changes a running story's dependencies, queues an assignment to start when its blocker merges, and authorizes or accepts a story reviewed on a peer seat; the review journal refuses a duplicate lens return. Items: V26-4192, V26-4241, V26-4185, V26-4193, V26-4227, V26-4194, V26-4158, V26-4157, V26-4159, and V26-4176's V26-3596 to V26-3599, with pins V26-3467 to V26-3474, V26-3558 to V26-3560, V26-3658, V26-3925 to V26-3928, V26-4182, V26-4183. | none |
| 5 | [V26-4251](check-evidence.md): Leave evidence a failed check can be judged by, and select what a change needs | A check that times out records what it ran and its limit grows with what the change selects; a failed check keeps its whole log and names its failing suites; the modules both sides changed run at the merged head before an integration review; `run-tests.py` refuses or honours a repeated `-p`; a change is caught by every test that reads it, including callers that build its arguments; a lane runs each touched module whole and a class-scoped run shows as partial; `mutants` runs under an integration review. Items: V26-4237, V26-4238, V26-4177, V26-3836, V26-3837, V26-4161, V26-4167, V26-4207, V26-4162, with pins V26-4196 to V26-4203, V26-3706 to V26-3709, V26-3863 to V26-3869. | 2 |
| 6 | [V26-4252](forge-tracker.md): Absorb forge and tracker limits, and never drop a refused write | Every delivery on a machine shares one forge rate limiter per account, a parked delivery stops polling, and one snapshot serves a repository; a tracker create refused for a required field holds and says which field; a story assigned at `lead-init` gets its start move; a required PR reviewer may post under any of several accounts; a duplicate-state issue doesn't stop setup; every branch a command makes is in the resource ledger. Items: V26-4228, V26-4242, V26-4235, V26-4217, V26-3702, V26-4190, V26-4134, V26-4135, with pins V26-4186 to V26-4188, V26-3704. | none |
| 7 | [V26-4253](program-lifecycle.md): Deliver a program as one thing, from plan to follow-up | The hub shows members while they're planned and moves each link from preview to delivery page by itself; it reads a member closed on another machine; named waits hold a started story or an epic for sign-offs; an approval can hold a story's merge; several deliveries join one integration base by command; a lead shares a running delivery; plans live in one place; the program's finish checks the integration base is current with the default branch and builds; follow-up work after an epic closes has a delivery path. Items: V26-4234, V26-4240, V26-4215, V26-4213, V26-4181, V26-4172, V26-4247, V26-4246, V26-4245, V26-4208, V26-4332 with its implementation V26-4403 (the hub reconciles its members with the deliveries that claim its program, folding in V26-4330), V26-4255 (the hub reads a member closed on another machine, proved with a member archive closed on another machine, since every wave runs on one), with pins V26-4080 to V26-4096, V26-3944 to V26-3947. | 3, 6 |
| 8 | [V26-4254](plans-docs.md): Make plans and docs say what the tools read and what changed | plan-work ships a template that marks each section required, read by run-delivery, or optional, and names the criteria labels the preview reads; every delivery decides its docs response as it decides compounding; a close-out refuses a friction note still holding its placeholder; a lane brief carries `--delivery` and isn't handed over before its lane is assigned; a plan's lane row for a new test module names the catalogue files; setup's headline and decision paths hold; a learning note rides the integration change even when the merge is expedited. Items: V26-4178, V26-4179, V26-4214, V26-4244, V26-4327, V26-4239, V26-3834, V26-4164, V26-4165, V26-3509, V26-3510, with the plan-preview pins V26-3820 to V26-3835, V26-3838. | none |

A range such as V26-3494 to V26-3501 names the open items in it; a closed one in the range is not taken. Epics 2 to 8
were filed in the tracker on 2026-12-17, when this plan was approved, with their items moved under them, and V26-4255
was filed under epic 7 for the hub gap. Until each has its
plan file, its row is a Proposed line on the hub.

## Why these epics

Each epic is one failure the recent programs paid for, so its stories share a mechanism and its lead reads one part of
the tool. Nearly every story edits `skills/run-delivery/scripts/run_delivery.py` (25,741 lines) or
`skills/orchestrate-work/scripts/merge_queue.py` (5,331 lines), so the split also keeps two epics in a wave out of the
same functions:

| # | Functions and files it mostly changes |
| --- | --- |
| 1 | `tests/`, `scripts/run-tests.py`, `tests/suite-budget.json` readers (never its numbers) |
| 2 | `merge_queue.py`'s check, base re-run, review gate and batching; `machine_ledger` claims; `journal-kinds.json` |
| 3 | `lead_wait`, the supervisor's attention and `missing_listener`, `hosted.py`'s watcher and terminal retry, `render_state.py`, the delivery views |
| 4 | `review_reduce`, `check_base_merge_delta`, `region_ownership.py`, `lead_plan`, `lead_assign`, `lead-authorize-base-merge`, `append_journal` |
| 5 | `gate`, `check`, `lead_suite`, `scripts/run-tests.py`, the reader map and selection proposal, `mutants` |
| 6 | the forge adapters (`skills/run-delivery/adapters/forge_github.py`, `forge_bitbucket.py`) and the snapshot callers, `tracker_publisher.py`, `review.pr.reviewers`, the resource ledger |
| 7 | `program.py`, `program_state.py`, `program.js`, `lead_setup` for shared bases, `collab.py`, the approvals holds |
| 8 | `skills/plan-work/`, the kernel's compounding step, `lead_compound`, `lead_brief`, `draft_delivery` |

The dependencies are the ones the code forces:

- **3 after 2.** Pushing a stop to the lead (V26-4236, V26-4243) is only worth it once the queue stops for real reasons;
  epic 2 changes which stops exist and how they're journalled.
- **5 after 2.** A diff-scoped check's base re-run (V26-4226) and a timed-out check's record (V26-4237) both write the
  check record that epic 2's verdicts read. Epic 2 settles the verdict; epic 5 settles the evidence.
- **7 after 3 and 6.** The hub's member states and retries (V26-4233, V26-4234) read what epic 3 makes current, and
  its follow-up path (V26-4245) gates on the forge and ledger epic 6 changes.

Epics 1, 2, 4, 6 and 8 depend on nothing.

## Decisions recorded here

The operator accepted each of these as this plan assumed them on 2026-12-17, with the eight epics and their order.
Each epic's own plan is written against them.

1. **Base for each epic.** Each epic runs on its own integration base, as the last program did. The base is still
   asked at each epic's setup.
2. **Open epics absorbed.** V26-4174 is epic 1 as it stands. V26-4170, V26-4175 and V26-4176 hand their open items to
   the epics whose rows name them and are closed as duplicates: V26-4170's go to epics 1, 2, 3 and 5, V26-4175's to
   epic 3 and V26-4176's to epic 4.
3. **Deferred pins.** Each pin family goes to the epic that edits its code. An epic's plan re-reads each pin at its
   base and closes as obsolete any the code has since overtaken, saying why in the ticket, rather than carrying it.
4. **Releases.** One release per wave, a candidate first when the wave changes a record's shape, because epics 2, 3
   and 7 change behaviour adopters will feel before the program ends.
5. **Machines.** Every wave runs on Olorin, two epics at a time, as the last program did, until epic 7 lands shared
   running deliveries and cross-machine archives.
6. **Known flakes proceed, in deliveries and releases.** V26-4230 records a posture the operator set, and on
   2026-12-17 the operator extended it to releases: a suite whose only failures are known flakes goes on to the PR,
   the merge or the tag without waiting for a rerun. The tag's annotation still names each such failure and its
   ticket. A failure counts as a known flake only when both hold:
   - it is a named test that an open flake ticket, or a `lead-flake --test` declaration on the delivery, matches. A
     whole-check declaration (`lead-flake` without `--test`) never excuses a failure. At a release tag on the default
     branch no delivery's declaration applies, so only an open flake ticket can;
   - the candidate or release doesn't change that test or the paths it reads, the qualifier AGENTS.md carries today.

   Any other failure holds the merge or the tag. Epic 2 changes the delivery workflow and AGENTS.md's release rule, and
   its plan carries rows that pin the deny side: a whole-check flake declaration excuses nothing, a failure in a
   flake-ticketed test the candidate changed holds, and a failure no flake matches holds.

## Out of scope

- **Athena work.** Product items, Athena's harness runtime and gate epics (V26-3204, V26-3268, V26-2859, V26-3985),
  and production rollback (V26-4053). They change Athena, not this repository's workflow.
- **Messaging.** V26-4171 (Slack adapter, Discord markers) and the V26-4119 pin family stay with that epic: a feature,
  not hardening.
- **Release distribution.** V26-3266 (npm registry, profile swaps, upgrade qualification). Its own outcome.
- **Windows.** V26-3080. Not validated by repository policy.
- **The stop hook, unstarted-story lanes and reusing checks across a moved base** (V26-3635, V26-4032, V26-4031,
  V26-3812), left out of the last program for the same reasons.

## Finish line

The program is complete when all eight epics are on main and a release carrying them is applied to this repository's
own generation, with:

- a full suite on the release commit, on the reference machine with nothing else running, that passes inside every
  ceiling of `tests/suite-budget.json` with no number raised;
- a second full suite on the release commit, run while another full suite occupies the machine, that passes apart from the five units `tests/suite-budget.json` lists under `serial` at the program's base (main at `faf58bc3`),
  which run alone by contract; a unit added to `serial` during the program is not exempt unless the operator rules
  so in epic 1's plan, its time
  not held to the budget;
- every item an epic's row names Done, closed as a duplicate, or closed as obsolete with its reason, except that a
  load-flake item is closed as obsolete only on evidence taken under load, with the positive control and ten repeated passes epic 1's row
  requires;
- the program hub showing every epic Closed, on the machine the hub is read from.

For each epic, its own plan's finish line holds.

## Order

Two epics at a time on one machine, as the last program found sustainable: every epic edits `run_delivery.py` and
refreshes `provenance.lock.json`, and each delivery's full suite takes the machine.

| Wave | Epics | Why now |
| --- | --- | --- |
| 1 | 1 and 2 | Epic 1 halves every later full suite's cost. Epic 2 removes the false stops every later epic's queue would hit. |
| 2 | 4 and 6 | Neither waits on anything, and they edit different functions of `run_delivery.py`. Epic 4 removes the lead's largest hand-work. |
| 3 | 3 and 5 | Both need epic 2. Epic 3 edits the views and the wait; epic 5 edits the gate and checks. |
| 4 | 7 and 8 | Epic 7 needs 3 and 6. Both touch where plans live (V26-4247, plan-work's template), so their plans settle that seam before lanes start. |

An epic cut while another is unmerged names its base in a `Cut from` column, added to the Epics table then.

## Releases

Each epic's plan says whether it changes a record's shape. As scoped, at least epics 2 (a journal kind for an
unverified deferral and an environment verdict), 3 (attention and publisher-state facts), 4 (a queued assignment and a
peer-seat acceptance), 6 (a shared rate-limit ledger) and 7 (named waits on started stories and epics) do. A wave whose
epics change a shape goes out as a candidate, is applied here, and is promoted on the same commit (Decision 4).

## Sensors

Each epic's plan names its own. For every epic:

- `.venv/bin/python scripts/validate-registry.py` and `.venv/bin/python scripts/update-provenance.py --check`
- the test modules its stories name, then `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json` on the integration candidate
- the suite stays inside `tests/suite-budget.json`: an epic that adds tests makes its own or others cheaper in the same
  change. From wave 2 on, epic 1's result makes this checkable rather than aspirational.

## Approval handoffs

1. The operator ruled on the decisions above, the eight epics and their order, on 2026-12-17.
2. This plan's review aligned in four rounds, and the operator approved it on 2026-12-17.
3. Each epic is filed in the tracker with its items moved under it, and its plan is written, reviewed and approved in
   this folder before its delivery is set up.

## Risks

- **Size.** About 185 items, half of them one-line pins. Each epic's plan re-reads its items at its base and splits
  stories by function, so pins ride with the story that edits their code.
- **One file.** `run_delivery.py` has grown 5,000 lines since the last program. Within an epic, stories sharing a
  function run in one lane, in order. Across a wave, the second epic takes the first's merge at its integration step.
- **Measuring the suite.** Epic 1's numbers are taken on the reference machine with nothing else running, which means
  no other delivery's suite on Olorin while it measures.
- **Design-heavy stories.** V26-4228 (a cross-process rate limiter), V26-4236 (pushed attention), V26-4245 (a delivery
  path for post-close work), V26-4247 (one home for plans) and V26-4226 (diff-scoped base re-runs) each need a design
  settled in their epic's plan before lanes start.
