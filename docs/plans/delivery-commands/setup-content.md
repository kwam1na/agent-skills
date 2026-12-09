---
title: Refuse an under-described delivery at setup - Plan
type: feat
date: 2026-12-08
topic: setup-content
reviewSlug: delivery-commands-setup-content
execution: code
status: approved
approved: 2026-12-09
---

# Refuse an under-described delivery at setup - Plan

## Goal

Setup stops a delivery that doesn't say what it is, and the lead publishes and amends what setup wrote with commands:

- `lead-setup` drafts a headline and an outcome from the plan, and refuses when it finds no headline.
- `lead-setup` stops on a story whose ticket lacks the ticket template's sections, unless the lead says why.
- A plan's aligned review, and its approval, name the configured tracker's ticketing skill.
- `lead-push` publishes setup commits before `lead-init`, and runs the setup checks when a push changes them.
- `lead-plan change` amends a plan decision in the same commit as the change that needs it.

This is epic 2 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4112.
Its stories are V26-3804 (carrying its closed duplicate V26-3642), V26-3688, V26-3687, V26-3579, V26-3647 and
V26-3433.

## How it works today

These facts were read from main at `853d8c31`, in `skills/run-delivery/scripts/run_delivery.py` unless another file
is named. That main holds epic 1 (setup start), epic 5 (check selection) and operator messaging.

**Headline and outcome (V26-3804, V26-3642).**

- `draft_delivery` writes `"headline": args.headline or key`. It drafts no `outcome`.
- `lead_init` starts the record with `c.raw.get("headline", c.delivery)`. Nothing refuses a headline that is the key.
- `build_plan` reads the delivery file's `outcome`, and falls back to the headline for both its `summary` and its
  `text`. `skills/run-delivery/references/config.md` names neither field in prose and shows `headline` in one example
  only. The adoption guide (`references/adopting.md`) describes `outcome` beside its example delivery file.
- `build_preview` already reads a plan's title (front matter `title`, else the first `# ` heading, else the plan
  file's stem) and the first paragraph of its `## Goal`. It does not drop a trailing " - Plan"; the program hub's
  naming does.
- No command changes a headline after `lead-init`. `lead_plan` has the actions `change`, `approval` and `why`, and
  `lead_plan_endorse` serves `endorse`.
- The setup check (`Doctor`) has no row for the headline or the outcome. Its `story_summaries` row shows the `warn`
  status a new warning can use. `setup_problems` is the list `lead-init` refuses on; `doctor --delivery` reports the
  same duties through its own rows. Operator messaging added a duty this way: a `messaging` doctor row, its problems
  in `setup_problems`, and the same refusal at the top of `draft_delivery`, before anything is drafted.

**Ticket sections (V26-3688).**

- `draft_delivery` reads the stories through `setup_tracker_snapshot`: the `--tracker-snapshot` file, else the
  binding's `state.trackerSnapshot` command. It notes a story with no Acceptance Criteria or no Summary. It stops on
  neither.
- A tracker snapshot item (`work-snapshot/1`, in `skills/orchestrate-work/references/schemas.json`) carries
  `summary` and `criteria`, and no other part of the ticket's body. Items and `parent` both refuse an unknown field.
  `skills/delivery-views/scripts/snapshot.py` builds them, for Linear from markdown and for Jira from Atlassian
  Document Format.
- The Linear and Jira `atomic-ticket-template.md` files hold the same nine level-2 headings today: the eight
  required ones and `Labels`. No test pins that they match.
- `lead-setup` has no record to journal in: `lead-init` creates it. The ticket's "`--why` journals
  `decision.recorded`" cannot happen at setup as written.

**The ticketing step (V26-3687).**

- `plan_review_reduce` ends in `plan_review_summary`, which prints "every lens aligned; the plan is ready for the
  operator's approval" and nothing about tickets.
- `tracker_conf` (through `tracker_publisher.settings`) already resolves the tracker: `tracker.argv`, else
  `tracker.adapter`, else the `--kind` of the binding's `trackerSnapshot`. Its `adapter.name` is `linear`, `jira` or
  `argv`, or there is no adapter.
- This repository's installed generation holds `skills/create-linear-ticket` and no `skills/create-jira-ticket`.
- No command records the approval of an unshared plan: the operator's word and a front matter edit do. On a shared
  record, `lead_plan_endorse` journals `plan.endorsed`, and `joint_approval` counts those at `lead-init`.
- `skills/plan-work/SKILL.md`'s Handoff names no next step.

**Publishing before the record (V26-3579).**

- `lead_push` refuses without `state.json`: "initialize the delivery record before publishing the base". It also
  refuses a base the remote doesn't have yet, which every new integration branch is.
- `setup_problems` includes `remote_base_problem`, so `lead-init` refuses until the remote base holds the
  configuration and the delivery file. The lead must publish first, and today that is a plain `git push`, outside
  the base's merge slot.
- `remote_base_problem`'s fix line says "commit them on BASE and push it". `plan_publish_command` prints a plain
  `git push` while there is no record. After its draft, `lead_setup --integration` prints a `Cut from` line for a
  stacked base, then "review the draft, commit the binding and delivery file there, then push BRANCH to REMOTE", the
  `lead-init` and `lead-brief` commands, and "Integrate into TARGET at close-out."
- Since epic 1, `lead-setup --integration` cuts the new base at the remote target's tip, optionally with `--merge`
  refs merged in or `--stacked-on` another epic's candidate, and records `stackedOn` and `mergedAtSetup` in the
  delivery file. The new branch and its lead checkout exist only locally until the lead publishes them.
- `merge_queue.py run-checks` needs no state folder, so the guards can run without a record. `push_guards` runs them
  before `lead_push` takes the merge slot.

**Checks at `lead-push` (V26-3647).**

- Shipped: `push_guards` runs the guards of the binding at the commit, through `check_runs`, and refuses on a
  failure. `--skip-guards --why` publishes and journals `decision.recorded`. `--now --why` steps off waiting for the
  machine.
- Open: nothing runs when a push changes gates, the binding or `prepare`. This repository's guards are
  `tests.test_linear_qualification` and `tests.test_registry`; neither runs the setup check in a fresh clone.
  `tests.test_own_deliveries` does (`FreshClone`), and no reader entry in `.agents/orchestration.json` names the
  configuration file or the binding. The map has six entries; epic 5 added the fourth, which maps the journal
  writers, `run_delivery.py` among them, to `tests.test_journal_shape`. `tests/test_own_deliveries.py` pins the first
  four entries' positions, the test-module reader second to last and the hosted service's reader last.
- Epic 5 also made the state tool's `select` reachable for any changed paths: `selection_resolution` returns the
  guards and the check of every reader whose `paths` match, as `resolve_selection` matches them, and the lane's and
  the lead's check proposals (`story_proposal`) read it. `lead-push` does not use it.

**Amending a decision (V26-3433).**

- `lead_plan`'s `change` writes the delivery file, and for a story added whole also the plan, through
  `plan_with_story`, in one commit. `record_plan_change` numbers the change `cN` under the plan lock.
- It has no way to touch the plan's decisions. `plan_decisions` reads them from the level-2 section whose title
  starts "Decisions". `skills/run-delivery/scripts/plan_sync.py` composes a shared plan's sections between seats; it
  is not where a delivery's own plan edit is made.

## Scope

### A headline and an outcome at setup (V26-3804, with V26-3642)

- **Drafting.** `lead-setup` takes the headline from `--headline`, else the plan's front matter `title`, else its
  first `# ` heading, each without a trailing " - Plan". It drafts `outcome` as `{summary, text}`: the summary is
  the headline, and the text is the epic's `## Outcome` paragraph when the tracker snapshot gives it, else the first
  paragraph of the plan's `## Goal` (decision 3).
- **Refusing.** With no headline from any source, or one equal to the key, `lead-setup` refuses with
  `setup.no_headline` and writes nothing. `lead-init` refuses a delivery file whose `headline` is missing, empty or
  the key, through `setup_problems`, so `doctor --delivery` reports the same line as `wrong`. For
  `lead-setup --integration` the check runs before the integration branch or the lead checkout is cut, so a refusal
  leaves no branch, no checkout and no delivery file (decision 12).
- **Warning.** `doctor --delivery` warns, without failing, on a delivery file with no `outcome`. `lead-setup` notes
  it when it drafted none.
- **Changing it later.** `lead-plan headline --text T` changes the delivery file and `meta.headline` together, in
  one tool commit, never a push.
- **Docs.** `references/config.md` names `headline` and `outcome`, and what the live view shows from each.

### Stop on a story without the template's sections (V26-3688)

- **What the snapshot carries.** A tracker item gains `sections`: the titles of its body's level-2 headings, in
  order, outside code fences (decision 4).
- **The check.** `lead-setup` compares each story's `sections` with the eight required titles, by exact title:
  Summary, Scope, Acceptance Criteria, Test Scenarios, Execution Posture, Expected Sensors, Compounding Opportunity
  and Dependencies. The list is one constant in the tool, pinned equal to both templates (decision 6).
- **Stopping.** A story missing a section stops `lead-setup` before it writes anything, and for `--integration`
  before it cuts anything (decision 12). The message names each such story with its own missing sections, the
  configured tracker's ticketing skill, and that an existing item is fixed in the tracker.
- **Stepping past.** `lead-setup --why TEXT` proceeds. The decision is held in the held-decisions file, whether or not
  the plan was shared, and `lead-init` journals it (decisions 5 and 13).
- **When it can't check.** A snapshot with no `sections` on an item, or no snapshot, stops nothing: setup notes that
  the sections weren't checked, and why.

### Name the ticketing skill where the plan settles (V26-3687)

- **One resolution.** A helper returns the configured tracker's ticketing skill, or none with the reason, from
  `tracker_conf` and the installed generation. V26-3688 builds it; this story reuses it.
- **Where it prints.** `plan-review reduce --plan`, when every lens aligned, and `lead-plan endorse`, when its
  endorsement completes the plan's joint approval, each end with the next step (decision 8).
- **`plan-work`'s handoff** says the next step for a delivery plan is the configured tracker's ticketing skill, by
  role.

### Publish setup commits before `lead-init` (V26-3579)

- `lead-push` runs with no record. It takes the base's merge slot, takes no queue lock, journals nothing, and
  pushes as a fast-forward. The guards run as they do with a record (decision 7).
- It creates an integration branch the remote doesn't have, under the same slot, and refuses if the branch appears
  while it waits. A missing base with no `integrationTarget` is still refused, and the remote gains no branch.
- `remote_base_problem`'s fix line, `plan_publish_command`, `lead-setup --integration`'s closing lines and the
  adoption guide's delivery commit name `lead-push`.

### Run the setup checks when a push changes them (V26-3647, the open half)

- `lead-push` runs, with the guards, the checks of every reader entry that names the configuration file or the
  binding, when the push changes a path such an entry names. It refuses on a failure, publishing nothing (decision
  9). The changed paths are read against the remote base, or, for a branch the remote lacks, against the remote tip
  of the delivery file's `integrationTarget`.
- This repository's binding gains that reader entry, naming `tests.test_own_deliveries`.
- The ticket's alternative, journalling the change for the supervisor to check, is not built.

### Amend a decision with the change that needs it (V26-3433)

- `lead-plan change` takes `--decision N --amendment TEXT` with any `--kind`. It writes the amendment under decision
  N of the plan, marked with the change's id, in the same commit as the delivery-file change (decision 10).

## Decisions recorded here

Decisions 1 and 2 are the program's, and 12 and 13 the operator's rulings of 2026-12-09. Decisions 3 to 11 are
proposed, the operator's to rule on at approval.

1. **A headline that is only the key is refused, not warned about** (the operator, 2026-12-08, program decision 1).
   V26-3642's warning is kept for a missing outcome only. Its `outcome` drafting and `config.md` text are delivered
   inside V26-3804.
2. **Each item's own either-or is settled here** (program decision 5).
3. **Where the outcome comes from** (proposed). The epic's `## Outcome` first paragraph, when the tracker snapshot's
   `parent` carries it; else the first paragraph of the plan's `## Goal`, the reading `build_preview` already makes;
   else no outcome, a note at setup and the doctor's warning. V26-3642 says "the epic's `## Outcome` section, or the
   plan's opening" and does not say which wins. The epic wins because it is the operator's own statement.
4. **Two optional fields on the tracker snapshot** (proposed). `items[].sections` and `parent.outcome` join
   `work-snapshot/1`. `lead-setup` has no other route to a ticket's body: the snapshot is the only thing it reads
   from the tracker. Both are optional, so an adopter's own snapshot command stays valid, and an absent field means
   "not checked", never "missing". The alternative, a second tracker read inside `lead-setup`, would put tracker
   calls where there are none.
5. **A decision made before the record exists is held, and `lead-init` journals it** (proposed). `lead-setup --why`
   and `lead-push --skip-guards --why` both happen before any record. Each appends `{text, why, at}` to one file in
   the delivery's flow log folder, where a plan change made before `lead-init` already waits. `lead-init` journals
   each as `decision.recorded` right after `record.started`, then removes the file. When a held file is still there
   beside a started record, because `lead-init` was interrupted after the record started, the next lead command run
   on the delivery journals what is left and then removes the file: any `lead-*` command other than `lead-setup` and
   `lead-init`, and `lead-brief` is the one setup prints next. An entry whose text and reason a `decision.recorded`
   in the journal already carries is not journalled again. `lead-init --replace` moves the held file into the fresh
   flow log instead of the archive, so the new record journals each held decision once. The alternative is to refuse
   both until the record exists; it leaves the lead with a plain `git push` when a guard is red for another
   delivery's reason, which is the stop V26-3579 removes.
6. **The eight titles are a constant, not read from the generation** (proposed). V26-3688 says to read the resolved
   tracker's template from the installed generation, and to fall back to the Linear list. A generation without the
   Linear profile has no Linear template to fall back to. One constant, pinned by a test to both templates' level-2
   headings without `Labels`, gives every generation the same list and keeps the templates in step.
7. **`push_guards` runs the same with no record** (proposed). The guards protect the shared base, not the delivery,
   and `run-checks` needs no state folder. With `--skip-guards --why` and no record, the push is published and the
   decision is held (decision 5).
8. **Where the approval step prints** (proposed). The ticket says "the command that records the plan's approval".
   Only a shared record has one: `lead-plan endorse`. It prints the step when its endorsement leaves
   `plan_sync.approval_refusal` with nothing to refuse. For an unshared plan the aligned `reduce` line and
   `plan-work`'s handoff carry it. The step is printed for a plan reviewed in its own store (`--plan`) only: a
   delivery's own plan review runs after its stories are tickets.
9. **Refuse at `lead-push`, selected through the reader map** (proposed). V26-3647 offers refusing at the push, or
   journalling the change for the supervisor to check at the new head. The second publishes the broken base first,
   and cannot meet the ticket's own first criterion. The checks are found through `selection.readers`, the
   mechanism that already says which checks read a path: a reader entry that names the configuration file or the
   binding is a setup reader. No binding key is added. Running the doctor itself in a fresh checkout was considered
   and left out: it would be a second way to run a check, outside `run-checks` and its machine slots.
10. **An amendment rides a change; there is no decision-only kind** (proposed). V26-3433 offers flags or a new kind.
    A new kind would add a value to the plan change's `kind`, which the plan record and its views read. A decision
    that changes no criterion, finish line or lens is a plan edit, committed as one. The flag is `--amendment`
    because `--text` is the criterion's.
11. **Two lanes** (proposed). Lane 1 holds what setup drafts and prints. Lane 2 holds `lead-push`. See Shared
    resources for the files they share by region.
12. **An integration setup that refuses writes nothing at all** (the operator, 2026-12-09). For
    `lead-setup --integration`, the headline and ticket-section checks read only the plan and the tracker snapshot,
    so they run before `integration_checkout` cuts the integration branch or the lead checkout. A refusal leaves no
    local or remote branch, no checkout and no delivery file.
13. **Decisions held at setup go in the held-decisions file, shared plan or not** (the operator, 2026-12-09). The
    held-decisions file decision 5 designs holds them whether or not the plan was shared. A shared plan's planning
    record is not used for them: `lead-init` journals them only after it has taken that record over.

## Out of scope

- Renaming tracker items, and judging what a ticket's sections say.
- `Labels`, which the template makes conditional, and follow-ups that aren't the parent's children.
- Any change to the ticketing skills, and blocking any command on whether one was used.
- A run event or stage for the ticketing step.
- What commit setup starts from, and where it stages the binding: epic 1, now on main.
- Plan-review result validation and the integration review's commands: epic 4.
- Naming the failing test inside a failed check: epic 6's failure shape. Here a refusal names the check and its
  output.
- Running readers for every path a push changes. Only the setup readers run.
- `lead-push` to a protected base, which still goes through a pull request.

## Finish line

All of the following hold at the integration base's head when it merges into `main`:

1. `lead-setup` on a plan titled "X - Plan" drafts the headline "X" and an `outcome`, with no `--headline`.
2. `lead-setup` on a plan with no title and no heading refuses and writes nothing, with `--integration` cutting no
   branch and no checkout. `lead-init` on a delivery file whose headline is its key refuses, and no record is
   started.
3. `lead-plan headline --text T` changes the delivery file and the record, and the live view's title follows.
4. `lead-setup` stops on a story whose ticket lacks `## Compounding Opportunity`, naming the story, the section and
   `$create-linear-ticket`. With `--why` it proceeds, and after `lead-init` the journal holds the decision.
5. An aligned `plan-review reduce --plan` on this repository ends by naming `$create-linear-ticket` and the plan's
   path.
6. Before `lead-init`, `lead-push` publishes a delivery's setup commits under the base's merge slot, and creates an
   integration branch the remote lacks. `doctor --delivery` then reports the remote base `ok`.
7. A lead commit that breaks the setup check is refused by `lead-push`, naming the failed check. A lead commit that
   changes only the plan publishes after the guards alone.
8. One `lead-plan change --decision N --amendment T` makes one commit holding the delivery file and the plan, and
   the plan's decision N shows the amendment with its change id.
9. Catalog, profiles and provenance are refreshed, and the full suite passes on macOS with Python 3.11 inside
   `tests/suite-budget.json`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3688, V26-3687, V26-3804, V26-3433 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/delivery-views/scripts/snapshot.py`, `skills/delivery-views/SKILL.md`, `skills/orchestrate-work/references/schemas.json`, `skills/plan-work/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_lead_plan_changes.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_shape.py`, `catalog.json`, `profiles/`, `docs/solutions/design-patterns/` |
| 1 | 2 | V26-3647 | `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `docs/own-deliveries.md`, `docs/solutions/test-failures/a-gate-must-resolve-in-a-fresh-clone-2026-11-19.md` |
| 2 | 2 | V26-3579 | `skills/run-delivery/references/adopting.md`, `docs/solutions/best-practices/one-merge-slot-for-each-base-2026-11-15.md` |

Lane 2 edits `run_delivery.py`, `tests/test_run_delivery.py` and `skills/run-delivery/SKILL.md` by region, which the
lead grants after `lead-init`: see Shared resources. Every story refreshes `provenance.lock.json` for its own
outputs.

## Stories

### V26-3688. Stop lead-setup on a story whose body lacks the ticket template's sections, unless the lead says why

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/snapshot.py`, `skills/delivery-views/SKILL.md`,
`skills/orchestrate-work/references/schemas.json`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`,
`tests/test_delivery_views_snapshots.py`, `tests/test_journal_shape.py`, `catalog.json`, `profiles/` and
`docs/solutions/design-patterns/`.

Design:

- **The snapshot.** `snapshot.py` adds `sections` to each tracker item whose body it read: the level-2 heading
  titles, trimmed, in order, headings inside a code fence left out, for Linear markdown and for Jira's document
  format. The schema gains the optional field with a bound on its length and on each title. An item whose body the
  tracker didn't return carries no `sections`.
- **The check** is one helper, the content check, which reads only the plan text and the tracker snapshot; V26-3804
  adds the headline to it. For a plain setup, `draft_delivery` runs it after the snapshot is read and before
  anything is written. For `--integration` (decision 12), `lead_setup` reads the snapshot once, as
  `setup_tracker_snapshot` does, and passes it to `integration_checkout` and `draft_delivery`. When setup will draft
  (a new cut, or `--force`), `integration_checkout` runs the check on the plan at the commit it would check out
  (a new cut's head after `setup_merges`, which writes only objects, or an existing branch's tip) before any
  `git worktree add`, so a refusal creates no branch and no checkout. A resume into an existing lead checkout cuts
  nothing, and its draft checks as a plain setup does. The check reads only stories the plan names and the
  snapshot lists. Title match is exact: `### Scope` is not level 2 and never reaches `sections`, and `Scope notes`
  is another title. Order and extra titles, `Labels` among them, don't matter.
- **The ticketing skill** comes from one helper, which V26-3687 reuses: `linear` names `$create-linear-ticket` and
  `jira` names `$create-jira-ticket`, each only when the installed generation holds that skill's folder. An `argv`
  adapter, no tracker, or a generation without the skill names none, and the message says no ticketing skill is
  configured.
- **`--why`.** `lead-setup --why TEXT` proceeds past the stop. It appends the held decision (decision 5), naming the
  stories, their missing sections and the reason. The file is the one in the delivery's flow-log folder, whether or
  not the plan was shared; a shared plan's planning record is not used (decision 13). `--why` with nothing missing,
  or with nothing checked, is a usage error that says which. `lead-setup --force` drafting again replaces setup's own
  held entry of the earlier draft rather than adding a second, and a redraft that holds none drops it. Entries
  another command held, such as `lead-push --skip-guards --why`, stay.
- **Journalling held decisions** (decision 5). One helper journals each entry still in the held file as
  `decision.recorded`, skipping one whose text and reason the journal already carries, and removes the file once
  every entry is journalled. `lead-init` calls it after `record.started`, or after its patch on a planning record it
  takes over. When the file is still beside a started record, the next lead command calls it: `main` runs it before
  any `lead-*` command other than `lead-setup` and `lead-init` whose delivery has a started record, beside where it
  already prints the supervisor line after a lead command.
- **`lead-init --replace`.** `replace_record` sets the held file aside before it archives the flow log, and puts it
  in the fresh flow log, so the new record journals each held decision once. `stale_record`'s fix line, which says
  `--replace` carries nothing over, names the held decisions as the one thing that does.

Acceptance criteria:

1. A story whose ticket lacks `## Compounding Opportunity` stops `lead-setup`, which writes nothing, and with
   `--integration` cuts no branch and no checkout. The message names the story, the section and the configured
   tracker's ticketing skill, and says an existing item is fixed in the tracker.
2. `lead-setup --why TEXT` proceeds. After `lead-init`, the journal holds one `decision.recorded` naming the
   stories, their missing sections and the reason.
3. Stories with every section set up exactly as before, with no new output.
4. A ticket whose heading is `### Scope` or `## Scope notes` counts as missing `## Scope`.
5. `--why` with nothing missing, or with nothing checked, is a usage error.
6. A snapshot that gives a story no `sections`, or no snapshot at all, stops nothing: setup notes that the
   sections weren't checked.
7. The Linear and Jira templates' level-2 headings, without `Labels`, equal the tool's list, and a test fails when
   either drifts.
8. The default stops, and a recorded reason steps past it: no rule replaces the lead's judgement.

Test scenarios:

- Every section present: the draft and its output are byte for byte what they were.
- A ticket with all eight titles in another order, plus `## Labels` and `## Evidence`: setup runs exactly as before,
  with no stop and no new output.
- Two stories, each missing a different section: one stop names both, each with its own sections.
- An integration setup refused for a missing section, in `RunDeliveryPlanFormatTests`' integration fixture: no
  local or remote branch, no lead checkout and no delivery file.
- `lead-setup --integration --force` for a key whose integration branch exists but whose lead checkout was removed,
  with a story missing a section: refused, and no lead checkout is added.
- `lead-setup --integration --force` run again in an existing lead checkout, with a story missing a section:
  refused, and the delivery file is unchanged.
- A missing section with `--why`: setup proceeds, the held decision exists, and `lead-init` journals it once.
- `lead-init` interrupted after journalling one of two held decisions: the next lead command run on the delivery,
  `lead-plan` (decision 5's helper runs before any such command, `lead-brief` included), journals the other, neither twice, and removes the held file.
- `lead-init --replace` on a record beside a held file: the fresh record journals the held decision once, and the
  archive holds no copy of the file.
- `lead-setup --force --why` after an earlier `--why`, with a `lead-push --skip-guards --why` entry held between:
  one setup entry, the later one, and the push's entry kept.
- `lead-setup --force` with nothing missing after an earlier `--why`: the setup entry is dropped, and `lead-init`
  journals no step-past.
- A heading at level 3, a near-miss title, and a heading inside a code fence: each counts as missing.
- `--why` with nothing missing: a usage error, and no file is written.
- `--why` with a failed snapshot command, and again with snapshot items that carry no `sections`: a usage error
  naming the nothing-checked reason, and no delivery file and no held-decisions file are written.
- A snapshot item with no `sections`, and a failed snapshot command: a note, no stop.
- A Jira-resolved tracker in a generation holding `create-jira-ticket`: the message names `$create-jira-ticket`. The
  same tracker with that folder removed from the fixture's copy of the generation: no skill is named.
- The snapshot: a Linear body and a Jira document each give their level-2 titles in order; a fenced `## Not a
  heading` is left out; a Jira document's level-3 heading and a heading inside its code block are left out; a body
  with none gives an empty list; a missing body gives no field.
- A record whose writer generation predates `sections` still takes a snapshot that carries it (see Risks).

Pins this story moves: the `work-snapshot/1` item and its shipped examples wherever a test enumerates an item's
fields; `tests/test_journal_shape.py`'s inventory, which gains the held-decision helper, called by `lead_init` and
`main`, as a writer of `decision.recorded`; `stale_record`'s fix line wherever a test compares it;
`lead-setup`'s row in the commands table; and any `lead-setup` fixture whose ticket body lacks a section, which gets
a full body rather than a looser check.

### V26-3687. Name the configured tracker's ticketing skill when a plan's review aligns and when it is approved

Lane 1, tier 1, after V26-3688. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/plan-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery_plan_review.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`docs/solutions/design-patterns/print-a-standing-rule-where-the-agent-acts-2026-11-11.md`.

Design:

- `plan_review_summary` adds one closing line when the round aligned and the review is the plan's own (`--plan`):
  `next: $create-linear-ticket docs/plans/<plan>.md`, or "no ticketing skill is configured for this repository's
  tracker" with the reason. A `reduce` run again on an aligned review prints it again. A round with open findings,
  `plan-review end`, and a delivery's own plan review print none.
- `lead_plan_endorse` prints the same line after an endorsement that completes the joint approval, and nothing
  after one that doesn't.
- `plan-work`'s Handoff gains one sentence: for a plan a delivery will run, the next step is the configured
  tracker's ticketing skill, which the run-delivery tool names when the review aligns.
- The solution note gains its second instance: a step between workflows.

Acceptance criteria:

1. For a repository whose tracker resolves to Linear, an aligned `plan-review reduce --plan` and an endorsement
   that completes the joint approval each name `$create-linear-ticket` with the plan's path. For Jira they name
   `$create-jira-ticket`.
2. With an `argv` adapter, no tracker, or a generation without that tracker's ticketing skill, both say no
   ticketing skill is configured and name none.
3. `tracker.adapter` wins over the `trackerSnapshot` kind when the two differ.
4. A `reduce` that isn't aligned, a `plan-review end`, and a delivery's own plan review print no ticketing step.
5. An endorsement that leaves the plan short of joint approval prints no ticketing step.
6. `plan-work`'s Handoff names the step by role, and never names `$create-linear-ticket`.
7. The step is printed and nothing is refused.

Test scenarios:

- Linear by `trackerSnapshot` kind alone: the Linear skill and the plan's path.
- Jira by `tracker.adapter` over a Linear `trackerSnapshot`: the Jira skill.
- An `argv` adapter, and no tracker at all: the "no ticketing skill" line, each with its reason.
- A Jira tracker with `create-jira-ticket` removed from the fixture's generation: no skill is named.
- A round with open findings: no step. The same review aligned a round later: the step.
- An aligned `reduce` of a delivery's own plan review, without `--plan`: the "every lens aligned" summary line, and
  no `next:` line in the same output.
- `plan-review end` on an open review: its "plan review ended after round N" line, and no `next:` line in the same
  output.
- `reduce` run a second time with no prepared round: the summary and the step again.
- Two approver seats: the first endorsement prints no step, the second prints it.
- A corpus pin on the Handoff sentence, and an absence pin on `$create-linear-ticket` in `plan-work`.

Pins this story moves: `plan-review`'s and `lead-plan`'s rows in the commands table, and the plan-review output
assertions in `tests/test_run_delivery_plan_review.py` that compare the aligned summary whole.

### V26-3804. Require a delivery headline at setup, never falling back to the key

Lane 1, tier 1, after V26-3687. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/snapshot.py`, `skills/delivery-views/SKILL.md`,
`skills/orchestrate-work/references/schemas.json`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_delivery_views_snapshots.py`,
`catalog.json` and `profiles/`.

Design:

- **One reading of the title.** `draft_delivery` and `build_preview` share one helper for a plan's title, so the
  preview and the delivery never name a plan differently. Only the delivery's headline drops " - Plan", and only the
  preview falls back to the plan file's stem, so a plan with no title and no heading still refuses (criterion 2).
- **The outcome.** The snapshot's `parent` gains an optional `outcome`: the first paragraph under the epic's
  `## Outcome`, read and bounded as a summary is. `draft_delivery` writes `outcome.text` from it, else from the
  plan's `## Goal`, within the plan record's bound. A redraft with `--force` keeps an `outcome` the lead wrote.
- **Refusals.** `setup.no_headline` at `lead-setup`, before anything is written, through V26-3688's content check,
  so for `--integration` it runs before `integration_checkout` cuts the branch or the checkout (decision 12). An
  explicit `--headline` equal to the key is refused as a title equal to it is. At `lead-init`, one line in
  `setup_problems` naming both fixes: `lead-setup --force --headline`, or the delivery file's `headline`.
- **The doctor** gains one row for both fields: `wrong` on the headline, `warn` on a missing outcome, `ok` naming
  the headline.
- **`lead-plan headline --text T`** is its own function beside `lead_plan_endorse`. It runs in the lead's plan
  checkout, commits the delivery file as a tool commit, patches `meta.headline` through `patch_from`, rebuilds the
  plan and prints the publish command. With no record it changes the file alone. Run again after a patch that
  failed, it finds the file already says T, makes no commit, and patches the record. It records no plan change: a
  headline is not a criterion.
- A planning record `lead-init` takes over has its `meta.headline` set to the delivery file's.

Acceptance criteria:

1. `lead-setup` on a plan with a front matter title drafts that title, without " - Plan", as the headline.
   `--headline` wins over the title, and the title over the first heading.
2. `lead-setup` with no `--headline`, no title and no heading, or with a title or `--headline` equal to the key,
   refuses with `setup.no_headline` and writes nothing; with `--integration` it cuts no branch and no checkout.
3. `lead-setup` drafts `outcome` from the epic's `## Outcome` when the tracker snapshot gives it, else from the
   plan's `## Goal`. With neither it drafts none and says so.
4. `lead-init` refuses a headline that is missing, empty or equal to the key, naming the fix, and
   `doctor --delivery` reports the same as `wrong`.
5. `doctor --delivery` warns, without failing, on a delivery file with no `outcome`.
6. `lead-plan headline --text T` changes the delivery file and `meta.headline` in one commit, and the live view's
   title follows on its next render.
7. `references/config.md` names `headline` and `outcome`, and what the live view shows from each.
8. A delivery already initialized is unchanged: no command rewrites its headline or refuses it.

Test scenarios:

- Precedence: `--headline`, title, heading; " - Plan" dropped from each of the last two, and kept in a preview.
- Refusals with nothing written: no source at all; a title equal to the key; an empty `--headline`; an explicit
  `--headline` equal to the key.
- An integration setup refused for a missing headline, in `RunDeliveryPlanFormatTests`' integration fixture: no
  local or remote branch, no lead checkout and no delivery file.
- Precedence of the outcome: a plan with a `## Goal` paragraph and a snapshot whose `parent.outcome` differs from
  it; the drafted `outcome.text` equals the epic's paragraph, asserted by value.
- The outcome from the plan's Goal when the snapshot gives none, and from neither; a `--force` redraft keeping a
  hand-written one.
- `lead-init` on a hand-written delivery file with no headline, an empty one and the key: each refused, no record.
- The doctor: `wrong` for the headline, `warn` for the outcome, exit 0 on the warning alone.
- A headline change after `lead-init`, seen in the delivery file, the record and the plan chapter.
- A headline change whose record patch fails once: the second run makes no commit and patches the record.
- A headline change with no record: the file alone, and no refusal.
- A running delivery whose headline is its key: `lead-plan`, `lead-assign` and the supervisor carry on.
- The snapshot: a parent with `## Outcome`, without one, and with the heading inside a code fence.

Pins this story moves: the doctor's row labels listed in `tests/test_run_delivery.py`; `lead-setup`'s, `lead-init`'s
and `lead-plan`'s rows in the commands table; `work-snapshot/1`'s `parent`; and each fixture that hand-writes a
delivery file with no headline and then runs `lead-init`, which gains one. The shared fixture's plan opens
"# Fixture delivery", so its drafted headline changes from the key to that: assertions on a headline equal to the key
move with it.

### V26-3433. Let lead-plan change amend a plan decision as well as a criterion

Lane 1, tier 1, after V26-3804. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_lead_plan_changes.py`, `catalog.json` and `profiles/`.

Design:

- `--decision N` and `--amendment TEXT` go together and with any `--kind`. `lead_plan` refuses one without the
  other, by name, as it refuses a flag a kind doesn't use.
- The plan's decisions are the top-level items of its level-2 section whose title starts "Decisions", as
  `plan_decisions` reads them. N is the item's own number in a numbered list. A plan with no such section, a list
  that isn't numbered, or no item N is refused, and nothing is written.
- The amendment is a nested bullet appended to decision N: "Amended during delivery (plan change cN): TEXT". A
  second amendment to the same decision is a second bullet. A helper beside `plan_with_story` makes the edit; for a
  story added whole, both edits land in the same plan text.
- The change's id is taken under the plan lock before the plan is written, so the marker and the recorded change
  agree. The plan and the delivery file are committed together. A check that fails restores both, as today.
- The plan record gains no field: the link from change to amendment is the marker in the plan.

Acceptance criteria:

1. One `lead-plan change --kind changed ... --decision N --amendment T` records the criterion change and the
   amendment in one commit that holds the delivery file and the plan.
2. The plan's decision N shows the amendment marked with that change's id, and `plan_decisions` still reads the
   decision.
3. `--decision` without `--amendment`, or the reverse, a plan with no decisions section, an unnumbered list and a
   number the list lacks are each refused by name, with nothing written.
4. A change without `--decision` behaves as before.

Test scenarios:

- A criterion change with an amendment: one commit, two paths, the marker's id equal to the recorded change's.
- Two amendments in a row, to one decision and to two: ids `cN` and `cN+1`, each under its own decision.
- An amendment with `--kind added` on a new story: the story's section and the amendment in one commit.
- Each refusal, with the delivery file, the plan and the change log unchanged.
- A change the plan check refuses: both files restored, no commit, and the next change takes the id it would have.
- A multi-line decision with its own bullets: the amendment lands after them, inside the same item.
- A decisions list numbered with a gap (1, 2, 4): `--decision 4` amends the item numbered 4, and `--decision 3` is
  refused.
- A delivery on a shared record whose decisions section another seat holds: the amendment lands, or plan-sync's
  refusal is named before anything is written.

### V26-3647. Run the base's cheap guards on a lead's own commits before lead-push publishes them

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `.agents/orchestration.json`, `tests/test_run_delivery.py`,
`tests/test_own_deliveries.py`, `docs/own-deliveries.md` and
`docs/solutions/test-failures/a-gate-must-resolve-in-a-fresh-clone-2026-11-19.md`.

Only the open half is built: the guards already run.

Design:

- **Setup readers.** In the binding at the commit to publish, a reader entry whose `paths` match the configuration
  file (`.agents/run-delivery.json` or a legacy name) or `.agents/orchestration.json` is a setup reader. `prepare`
  is a key of the binding, so a change to it is a change to the binding; a script `prepare` runs is covered when
  the entry names it.
- **Selection.** `push_guards` lists the paths that differ between the remote base and the commit. When the remote
  has no base branch, the first push of an integration branch (V26-3579), it compares the commit with the remote tip
  of the delivery file's `integrationTarget`, read as `remote_target_tip` reads it, which setup cut the branch from.
  A stacked base's diff then also holds the candidate's changes, so it can select more checks, never fewer. A
  target the remote lacks too is refused, naming it, before anything is published. When one path matches
  a path of a setup reader, that entry's checks join the guards in the one `check_runs` call. A path matches as the
  state tool's `resolve_selection` matches a reader's, which epic 5's proposals already use, so `lead-push` and
  `select` never disagree on what a setup reader reads. Otherwise only the
  guards run. A push that changes those files where no entry names them prints one line saying no check reads the
  delivery's setup, and publishes.
- **Refusal.** A failed check refuses the push, naming each failed check with its record line and output, as a
  failed guard does today. `--skip-guards --why` skips the setup checks with the guards, and the journalled decision
  names every id skipped. `--now --why` covers them too.
- **This repository.** `.agents/orchestration.json` gains a reader entry for `.agents/run-delivery.json`,
  `.agents/orchestration.json` and `scripts/bootstrap-test-environment.py`, naming `tests.test_own_deliveries`. It
  goes after epic 5's journal-shape entry and before the test-module reader, the one span the reader pins in
  `tests/test_own_deliveries.py` leave free. `docs/own-deliveries.md`'s checks section and the solution note's
  Prevention say what now runs.

Acceptance criteria:

1. A lead commit that changes a gate so the setup check fails in a fresh clone is refused by `lead-push`, which
   publishes nothing and names the failed check and where its output is.
2. A lead commit outside the configuration file, the binding and what their reader entries name publishes after
   the guards alone.
3. A binding with no setup reader publishes a change to its own setup after the guards, saying no check reads it.
4. `--skip-guards --why` publishes without the setup checks, and the decision names each check it skipped.
5. This repository's binding names `tests.test_own_deliveries` as the reader of its configuration file, its
   binding and its prepare script.

Test scenarios:

- In `LiveLeadChangesTests`' guards fixture: a push that changes the binding, with a setup reader whose check
  passes, then one whose check fails. The second publishes nothing and the remote base is unchanged.
- A push that changes only the plan: the guards run, the setup check does not.
- The same fixture with a setup reader and a second reader naming `src/**`: a push that changes only `src/a.py` runs
  the guards alone, not the second reader's check; a push that changes the binding runs the setup reader's check and
  not the `src/**` reader's.
- A push that changes only a script the setup reader's entry names, not the configuration or the binding: that
  reader's check runs, and refuses the push when it fails.
- With no reader naming the binding, a push that changes `.agents/orchestration.json`: published after the guards,
  no setup check runs, and the "no check reads the delivery's setup" line is printed. Both the line and the remote
  base's new head are asserted.
- A reader entry added by the push itself: it is read from the commit, not from the base, and its check runs.
- A binding the commit makes unreadable: no setup check is selected, and the queue's own refusal stands as today.
- `--skip-guards --why` on a setup change: published, one decision, every skipped id in it.
- `--now --why` on a setup change: the setup reader's check runs with the guards, under `--now` as they do.
- A push that is already on the remote: nothing runs.
- This repository's binding: the new entry and the pinned positions unchanged, and `.agents/run-delivery.json`,
  `.agents/orchestration.json` and `scripts/bootstrap-test-environment.py`, each resolved through
  `resolve_selection`, the matcher `lead-push` uses, select `tests.test_own_deliveries`.

### V26-3579. Let lead-push publish a delivery's setup commits before lead-init

Lane 2, tier 2, after V26-3647 and V26-3688. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `tests/test_run_delivery.py` and
`docs/solutions/best-practices/one-merge-slot-for-each-base-2026-11-15.md`.

Design:

- **No record.** `lead_push` no longer refuses without `state.json`. It takes the base's merge slot with the same
  wait and the same refusal naming the holder. It takes the delivery's queue lock only when the state folder
  exists. It journals `base.published` only into a record. Every other check stands: a clean checkout, the lead's
  branch, a fast-forward, the base unmoved while it waited.
- **The guards** and the setup checks run as with a record (decision 7). `--skip-guards --why` publishes and holds
  the decision through V26-3688's helper, which is why this story follows it.
- **A branch the remote lacks.** When the delivery file names an `integrationTarget` and the remote has no base
  branch, `lead-push` creates it at the commit, under the slot. If the branch appears while it waits, it refuses
  and says to bring the checkout up to date. Without an `integrationTarget`, a missing base is refused as today.
  The guards and the setup checks for that first push read the paths that differ from the remote tip of the
  `integrationTarget`, as V26-3647's selection says, so an integration setup's binding change runs its setup
  reader.
- **What names it.** `remote_base_problem`'s fix line, `plan_publish_command` with no record, the closing lines of
  `lead-setup --integration`, and the adoption guide's delivery commit, where the base is unprotected.
- After `lead-init`, nothing changes.

Acceptance criteria:

1. `lead-push` publishes committed setup changes for a delivery with no record, and waits on another delivery's
   merge slot on the same base.
2. Before `lead-init`, `lead-push` creates the delivery's integration branch on the remote when the remote lacks
   it, and refuses when the branch appeared while it waited.
3. With no record, the guards and the setup checks run and refuse as they do with one. `--skip-guards --why`
   publishes, and after `lead-init` the journal holds the decision.
4. `doctor --delivery`'s fix line for the remote base, `lead-plan`'s publish line with no record and
   `lead-setup --integration`'s next step name `lead-push`.
5. After `lead-init`, `lead-push` behaves as before: both locks, `base.published` journalled.

Test scenarios:

- In `RunDeliveryLeadWorktreeTests`' fixture: setup commits published with no record; no state folder is created;
  `doctor --delivery` then reports the remote base `ok` and `lead-init` runs.
- Another delivery holds the base's slot: `--wait-seconds 0` refuses naming it, and a waiting push lands when the
  holder ends. The holder waits on a file the test controls and is stopped by its recorded pid.
- A new integration branch: created at the commit; created by someone else during the wait: refused, nothing
  pushed.
- A new integration branch whose setup commit changes the binding, with a setup reader whose check fails: refused,
  the branch is not created, and no state folder appears. The same push with a passing setup reader: the branch is
  created at the commit.
- A delivery file with no `integrationTarget` whose base the remote lacks: `lead-push` refuses with no record and
  with one, and the remote gains no branch.
- A delivery file naming an `integrationTarget` the remote lacks, with the base also absent: `lead-push` refuses
  naming the target, no branch is created on the remote, and no check runs.
- A failing guard with no record: refused, nothing published. With `--skip-guards --why`: published, the decision
  held, then journalled once by `lead-init`. After the push and before `lead-init`, the held file still holds the
  push's entry: no pre-record command drains it.
- The base moved during the wait, a dirty checkout, a story branch and a detached head: each refused as today.
- A push interrupted after the slot is taken and before the push: the slot is free again and the remote unchanged.
- With a record: the existing `lead-push` tests pass unchanged.
- The adoption guide's blocks still run end to end in `RunDeliveryAdoptionGuideTests`.

Pins this story moves: `lead-push`'s row in the commands table, the guide's delivery-commit block and the prose
around it, and the doctor assertions in `tests/test_run_delivery.py` that compare the remote-base fix line.

## Tracker changes before setup

`lead-setup` drafts each story's criteria from its ticket's Acceptance Criteria section. Each ticket below needs
these edits before setup. Where the criteria change, the new section is the story's "Acceptance criteria" list
above, copied in full as a numbered list.

**V26-3804.**

- Scope: add "5. `lead-setup` drafts `outcome` from the epic's `## Outcome`, else the plan's `## Goal`.
  `doctor --delivery` warns on a missing outcome. `references/config.md` documents both fields." Renumber "Out of
  scope" to 6.
- Acceptance Criteria: replace with this plan's eight. They merge V26-3642's c1 and c3, and keep its c2 for the
  outcome only, as the operator ruled.
- Test Scenarios: add the outcome's three sources, the refused integration setup and the doctor's warning.
- Expected Sensors: add `tests.test_delivery_views_snapshots`.
- No section is missing.

**V26-3688.**

- Scope 1: the list is a constant in the tool, pinned to both templates; each story's level-2 headings reach
  `lead-setup` as `sections` on its tracker snapshot item.
- Scope 3: `--why` proceeds, and `lead-init` journals `decision.recorded`, since setup has no record.
- Scope 4: drop "With an `argv` adapter or no shipped template, the check uses the Linear template's list and says
  so."
- Acceptance Criteria: replace with this plan's eight.
- Test Scenarios: add the snapshot's cases, the interrupted `lead-init`, `lead-init --replace`, the unchecked story
  and the refused integration setup.
- Expected Sensors: add `tests.test_delivery_views_snapshots` and `tests.test_journal_shape`.
- No section is missing.

**V26-3687.**

- Scope 1: "the command that records the plan's approval" becomes "`lead-plan endorse`, when its endorsement
  completes the joint approval"; add that the step is printed for a plan reviewed with `--plan`.
- Acceptance Criteria: replace with this plan's seven.
- Test Scenarios: add the two-seat endorsement, the delivery's own plan review and `plan-review end`.
- No section is missing.

**V26-3579.** The body has Problem, Outcome, Approach and Acceptance Criteria. It lacks seven of the eight sections.

- Rename `## Problem` to `## Summary`, and fold Outcome's sentence into it.
- Rename `## Approach` to `## Scope`, and add: the guards run with no record; a skipped guard's reason is journalled
  by `lead-init`; `lead-push` creates an integration branch the remote lacks, and still refuses a missing base with
  no `integrationTarget`; out of scope, a protected base.
- Acceptance Criteria: replace with this plan's five.
- Add `## Test Scenarios`: this plan's list for the story.
- Add `## Execution Posture`: `test-first`.
- Add `## Expected Sensors`: `tests.test_run_delivery`; `scripts/validate-registry.py` and
  `scripts/update-provenance.py --check`.
- Add `## Compounding Opportunity`: the merge-slot note gains "a command that guards a shared thing must run before
  the record that names its user exists".
- Add `## Dependencies`: after V26-3647 and V26-3688, whose held decision it reuses.

**V26-3647.** The body has Summary, Scope, Acceptance Criteria and Evidence. It lacks five sections.

- Scope: replace both items with the open half: "`lead-push` runs the setup readers' checks with the guards when a
  push changes a path they name, and refuses on a failure. The guards themselves shipped. Out of scope: journalling
  the change for the supervisor to check."
- Acceptance Criteria: replace with this plan's five. The first names the failed check, not the failing test: a
  test's own name comes with epic 6's failure shape.
- Add `## Test Scenarios`: this plan's list for the story.
- Add `## Execution Posture`: `test-first`.
- Add `## Expected Sensors`: `tests.test_run_delivery`, `tests.test_own_deliveries`, `scripts/validate-registry.py`
  and `scripts/update-provenance.py --check`.
- Add `## Compounding Opportunity`: update the fresh-clone note's Prevention, which says `lead-push` runs no check.
- Add `## Dependencies`: none. Keep Evidence under it.

**V26-3433.** The body has Summary, Scope, Acceptance Criteria and Expected Sensors. It lacks four sections.

- Scope: settle on `--decision N --amendment TEXT` with any `--kind`, and no decision-only kind.
- Acceptance Criteria: replace with this plan's four.
- Expected Sensors: `tests.test_lead_plan_changes`, `scripts/validate-registry.py` and
  `scripts/update-provenance.py --check`.
- Add `## Test Scenarios`: this plan's list for the story.
- Add `## Execution Posture`: `test-first`.
- Add `## Compounding Opportunity`: none expected.
- Add `## Dependencies`: after V26-3804, which adds a `lead-plan` action beside it.

V26-3642 stays closed as a duplicate of V26-3804.

## Shared resources

- **`skills/run-delivery/scripts/run_delivery.py`.** Lane 1 owns the file. The lead grants lane 2 these spans after
  `lead-init`, each one line wider than the edit at both ends, and regrants a span a merge has edited: `lead_push`
  with `push_guards`; `remote_base_problem`; `plan_publish_command`; the `lead-push` lines of the argument parser;
  and, once V26-3688 has merged, the closing lines of `lead_setup`: the prints after its `draft_delivery` call, as
  epic 1 left them. Lane 1 touches none of these spans. In `lead_setup` it edits only the lines up to and including
  its `draft_delivery` call, where V26-3688 reads the snapshot and passes the content check to
  `integration_checkout` (decision 12); lane 2 never edits those lines or `integration_checkout`.
  `lead_init`, `replace_record`, `stale_record`'s fix line and the held-decision call in `main` are edited by
  V26-3688 and V26-3804 only, both in lane 1; V26-3579 calls the held-decision helper and edits none of them.
- **`tests/test_run_delivery.py`.** Lane 1 owns it. Lane 2 is granted the spans of `LiveLeadChangesTests`' guards
  test, the `lead-push` tests in `RunDeliveryLeadWorktreeTests`, and the doctor's remote-base assertions.
- **`skills/run-delivery/SKILL.md`.** Lane 1 owns it. Lane 2 is granted `lead-push`'s table row. Each row is one
  line, so the two lanes never edit the same line.
- **`lead_plan` and its parser lines.** V26-3804 adds the `headline` action and V26-3433 the two flags. Both are in
  lane 1, in that order.
- **`plan_review_summary` beside epic 4.** Epic 4 changes plan-review result validation, in `plan_review_reduce`
  and `plan_check_result`, in the same wave. V26-3687 edits only `plan_review_summary`'s aligned branch and
  `lead_plan_endorse`. Whichever epic integrates second takes the other's merge at its integration step.
- **Epic 5's reader map.** Epic 5 has merged, and its journal-shape entry is the map's fourth. V26-3647 adds its
  entry to the map as epic 5 left it, and re-derives no pin epic 5 set.
- **`catalog.json` and `profiles/`.** Lane 1 holds them. No story adds a file under `skills/`, so no profile's
  `expectedFiles` changes; a catalog entry changes only where a story adds a degraded behaviour. If V26-3647 or
  V26-3579 needs a line in run-delivery's entry, the lead grants it that list item.
- **`provenance.lock.json`.** Every story refreshes its own outputs with `scripts/update-provenance.py`. On a
  conflict confined to the lock, take either side, run the writer and validate the registry, as `AGENTS.md` says.
- **`skills/orchestrate-work/references/schemas.json` and `snapshot.py`.** V26-3688 and V26-3804 each add one
  optional field, in lane 1, in order.
- **The machine.** Suite and check runs claim slots through `gate` and `check`. The merge-slot tests start two real
  processes; each holder waits on a file its test controls and is stopped by its recorded pid, never by pattern.
- **Ports.** No story binds one.

## Record shape and release

- **Changed: `work-snapshot/1`.** Two optional fields: `items[].sections` (V26-3688) and `parent.outcome`
  (V26-3804). Both objects refuse unknown fields today, so this is a shape change.
- **Not changed.** No journal kind is added: `decision.recorded` is reused, and `lead-init` becomes a writer of it.
  No record field, no delivery-file field (`outcome` is read today and is now drafted and documented) and no
  binding key is added. This repository's binding gains a reader entry, which is data in an existing key.
- **New, outside any record.** The held-decisions file in a delivery's flow log folder, written before `lead-init`,
  shared plan or not, and removed once its entries are journalled; `lead-init --replace` carries it into the fresh
  flow log. The `lead-plan headline` action, `lead-setup --why`, and `lead-plan change --decision` with
  `--amendment`.
- **Release.** Because of `work-snapshot/1`, the release that carries this epic goes out as a candidate first, is
  applied here, and is promoted on the same commit. The program plan's Releases section lists this epic's two
  fields, and wave 2 among the waves that need a candidate.
- **Version.** Minor for the snapshot fields and the new options. The refusals make an adopter act: a delivery with
  no headline source, or a story without the template's sections, no longer sets up. Whether that makes the release
  a major is the operator's call when it is cut.

## Sensors

Per story, on its own branch:

- **V26-3688:** `.venv/bin/python scripts/run-tests.py --workers 4 -p test_run_delivery.py`, then the same with
  `-p test_delivery_views_snapshots.py` and `-p test_journal_shape.py`.
- **V26-3687:** `-p test_run_delivery_plan_review.py` and `-p test_run_delivery.py`.
- **V26-3804:** `-p test_run_delivery.py` and `-p test_delivery_views_snapshots.py`.
- **V26-3433:** `-p test_lead_plan_changes.py`.
- **V26-3647:** `-p test_run_delivery.py` and `-p test_own_deliveries.py`.
- **V26-3579:** `-p test_run_delivery.py`.

For every story: `.venv/bin/python scripts/validate-registry.py`,
`.venv/bin/python scripts/update-provenance.py --check`, and the binding's guards at `gate`
(`tests.test_linear_qualification` and `tests.test_registry`). Each story also brings the checks the reader map
names for what it changes, which the lane's and the lead's check proposals list: `tests.test_journal_shape` for
`run_delivery.py`, `tests.test_delivery_views_adopter` and `tests.test_delivery_views_snapshots` for `snapshot.py`,
`tests.test_own_deliveries` for a changed `tests/test_*.py`, `tests.test_compound_learning_corpus` for
`docs/solutions/**`, and the corpus tests for `skills/**/*.md`.

For the epic, on the integration candidate: `.venv/bin/python scripts/run-tests.py --workers 4 --budget
tests/suite-budget.json`, on macOS with Python 3.11.

**The budget.** No story adds a test module, so no catalogue entry or serial unit is added. Each new case joins a
class that already builds its fixture: `RunDeliveryPlanFormatTests` and `RunDeliverySetupTests` for setup,
`RunDeliveryDoctorTests` for the doctor, `PlanReviewWithoutDeliveryTests` for the aligned line,
`LeadPlanChangeTests` for amendments, `LiveLeadChangesTests` for the guards, `RunDeliveryLeadWorktreeTests` for the
push, and `LinearTests` and `JiraTests` for the snapshot. The Jira and no-skill cases change a copy of the fixture's
generation; none builds a second one. The pre-record push cases reuse the worktree fixture before its `lead-init`
rather than starting a new repository. If the run still goes over, the story that tipped it makes its own cases
cheaper in the same change.

## Approval handoffs

1. The operator rules on decisions 3 to 11 and approves this plan after its review aligns. Decisions 12 (an
   integration setup that refuses writes nothing at all) and 13 (held decisions go in the held-decisions file,
   shared plan or not) were ruled on 2026-12-09.
2. The tickets are edited as "Tracker changes before setup" says, before `lead-setup` runs.
3. Epic 1 (V26-4111) has merged before this delivery is set up. It is on main at `853d8c31`.
4. The operator approves cutting the wave's candidate, applying it here, and promoting it.

## Risks

- **This program's later epics will stop at setup.** Once a release carrying V26-3688 is applied here, `lead-setup`
  for epics 3 to 8 stops on each of their stories whose ticket lacks a template section. Three of this epic's own
  six tickets lack some, and the backlog's older items are written the same way. Each later epic's plan carries the
  same "Tracker changes before setup" list, or its lead steps past with `--why`.
- **What this plan assumes of epic 1, checked at `853d8c31`.** `lead-setup --integration` still drafts through
  `draft_delivery` in the lead checkout, from the committed plan there, and `lead_setup` still prints its next steps
  after the draft. Both hold on main.
- **An older record writer and the new snapshot fields.** A record pinned to a writer generation from before this
  epic validates snapshots with its own schema, which refuses unknown fields. Whether a running delivery's record
  takes a snapshot that carries `sections` was not verified. V26-3688's last scenario tests it. If it is refused,
  the snapshot emits the two fields only when `lead-setup` asks for them; that fallback is the operator's to
  approve.
- **Open question: "the failing test".** V26-3647's first criterion says the refusal names the failing test. Today
  a failed check's record names the check and its output. This plan words the criterion that way and leaves the
  test's name to epic 6.
- **A headline changed mid-delivery.** The merge queue names a delivery in merge-slot files and machine claims by
  `meta.headline`. A slot or claim taken before `lead-plan headline` keeps the old name until it ends, so for that
  turn a wait view can show the delivery's own holder as another's.
- **Fixtures named by their key.** The shared test fixture's delivery is headed by its key today. V26-3804 changes
  that for every test that drafts through `lead-setup`, so its pin moves are wider than its code change.
- **An amendment on a shared plan.** A delivery on a shared record syncs its plan section by section. Whether
  plan-sync lets the delivery holder's amendment into a decisions section another seat holds was not verified.
  V26-3433 tests it, and where it is refused says so before writing.
- **`lead-push` creating a branch.** The ticket does not ask for it. Without it, every integration delivery, which
  is how this repository delivers, still starts with a plain `git push`.
- **The setup checks cost a setup.** Each integration setup changes the binding, so its first `lead-push` runs
  `tests.test_own_deliveries`. That is the point of the story, and it adds that module's time to every setup here.
