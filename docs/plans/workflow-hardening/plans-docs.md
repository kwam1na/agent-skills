---
title: Make plans and docs say what the tools read and what changed - Plan
type: feat
date: 2026-12-17
topic: plans-docs
reviewSlug: workflow-hardening-plans-docs
execution: code
status: approved
approved: 2026-12-17
---

# Make plans and docs say what the tools read and what changed - Plan

## Goal

A plan written for a delivery says, without anyone knowing the tool's rules, what the tools will read from it, and a
delivery says what it changed for the people and agents who rely on it:

- plan-work ships a plan template that marks each section required, read by run-delivery, or optional, and names the
  labels the plan preview reads a story's criteria from; a test fails when the preview and the format disagree;
- this repository's instructions say what a lane row and a core output must carry, so a plan names the catalogue files
  for a new test module and keeps web addresses out of core outputs;
- every delivery decides its docs response beside its compounding response: the plan records it, plan review flags a
  plan without one, the delivery's record holds it as its own journal entry, and the run report carries it;
- a close-out never archives a friction note whose "What was hard" still holds its placeholder: `lead-compound` refuses
  it, the stub arrives pre-filled with what the record knows was hard, and `lead-close` says the note's state;
- a lead who expedites the merge still lands the learning with the delivery: the change request into the target isn't
  recorded before the compound-learning decision, a required note must be on the candidate, a skipped integration
  review still gives the note a review of its own, and compound-learning offers a follow-up only when no change request
  is open to carry the note;
- a lane brief carries `--delivery` on every command, the brief says its handover is the assignment message, and a
  command that can't tell which delivery it is for prints the command to run again;
- a decision held at setup is journalled by `lead-init` wherever the record ends up, and a headline change carries the
  drafted outcome summary with it, at any length;
- a plan preview built by one release is rebuilt in place by the next one applied;
- the chapter-pages views and the squash-cleanup wording keep the test rows their reviews deferred.

This is epic 8 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4254.
Its stories are V26-4179, V26-4178, V26-3834, V26-4214, V26-4165, V26-4164, V26-4239, V26-4244, V26-4327, V26-3821,
V26-3838 and V26-3510. V26-4327 joined after the plan was approved (see Tracker changes before setup). V26-3828 rides
with V26-3834. V26-3835 closes as a duplicate of V26-3821, and twelve items close as obsolete
(see Tracker changes before setup). V26-3833 moved to epic 1 and is not planned here.

## How it works today

Read from main at `12a782df` (linear-v4.12.0 applied; wave 2's plans approved), and read again at `f3db06e4`
(linear-v4.15.0 applied) when V26-4327 joined on 2026-12-22. By then epics 1 to 6 had landed, in waves 1 to 3
(linear-v4.13.0 to linear-v4.15.0), and this section says where they moved what this epic reads; each lane still
re-reads its functions at the wave-4 base before it starts. Functions are named by file; line numbers are left out
because they move.

**What plan-work says a plan holds (V26-4178, V26-4179).**

- `skills/plan-work/SKILL.md` has "Bound the Plan" (what every plan records: outcome and scope, out of scope, finish
  line, dependencies, scenarios, approval handoffs, sensors, one posture) and "Plan Format for a Delivery" (the title,
  `## Goal`'s first paragraph, `### KEY. Title` headings under `## Stories`, the lane sentence, `Files:`, `## Units and
  order` with its four columns). It ships no template: the folder holds `SKILL.md` alone, and the provenance lock lists
  that one output for plan-work. Plans in this program are shaped from earlier plans; the brief that asked for this one
  points at an exemplar and lists its section order by hand.
- The format says "Each story's criteria come from its tracker item's Acceptance Criteria section, through the tracker
  snapshot" (that is `draft_delivery` in `run_delivery.py`, reading `tracked[subject]["criteria"]`). It never says what
  the plan preview reads.
- The preview's criteria come from `build_preview`, which calls `plan_labelled_list(body, "Scenarios:")` and
  `plan_labelled_list(body, "Done when")`. `plan_labelled_list` matches a line that begins (after indent and an optional
  bullet) with the label, then takes the list nested under it or after it. A line starting `**Test scenarios.**` or
  `**Acceptance criteria.**` matches neither. Every approved plan of this program labels its lists that way, so each of
  their previews draws zero criteria for every story (`.orchestration/plan-preview/workflow-hardening-forge-tracker/plan.json`
  holds thirteen units, each with an empty `criteria`). `tests/test_run_delivery_plan_preview.py` already builds stories
  with `- Scenarios:` and `Done when:` lists and asserts their criteria; nothing ties the labels to the format's words.
- `draft_delivery`'s notes: a story section without its lane sentence ("left it unassigned"), a lane with stories and no
  `## Units and order` row, a missing or empty `## Finish line`, a missing approvals or out-of-scope section when one is
  asked for, a story with no tracker item or no Acceptance Criteria section, and `units_owns`'s own complaint about the
  table.
- plan-work is a member of the `core` profile, so every output its provenance entry lists is held to `core.leakage` by
  `agent_skills/validate.py` (`_validate_core_leakage`): no provider name, no `https` and no non-loopback `http`
  literal. `tests/test_core_boundary.py` holds `CORE_SKILL_PATHS` to the same rule.

**What this repository makes a plan carry (V26-3834, V26-3828).**

- `docs/own-deliveries.md` ("Checks") says a story that adds a test module adds its entry to the binding
  (`.agents/orchestration.json`'s `selection.catalogue`) and to `CATALOGUE_MODULES` in `tests/test_own_deliveries.py`,
  which `test_every_test_module_is_catalogued` checks. `AGENTS.md` doesn't say it, and the plan whose lane row left
  those two files out had read `AGENTS.md`.
- `core.leakage` refuses an `https` literal in any core output, `render_state.py` and the orchestrate-work scripts
  among them; `scripts/check-core-leakage.py` lists the findings. Neither `AGENTS.md` nor `docs/own-deliveries.md`
  names the rule, and a plan once put a hosted-link filter in `render_state.py` that only `validate-registry.py` caught.

**The docs response (V26-4214).**

- `skills/compound-delivery-kernel/SKILL.md` says, under Review, "Decide the compounding response before the final
  review-and-merge loop", and its Handoff names the compounding decision. Nothing names a docs decision.
- `skills/execute-work/SKILL.md` records "the compounding outcome and its reason or next action", and a missing one
  leaves the delivery `partial`; `tests/test_core_boundary.py` pins "compounding outcome" there.
- In a delivery, `lead_compound` journals `compounding.recorded` (`{outcome, reference?, why?}`), `decision_owed`
  holds the close on it, and `needs_you` adds a holding item of kind `compounding` once no work is open. Its words are
  in `skills/orchestrate-work/references/wait-words.json`; `tests/test_needs_kinds_docs.py` and `tests/test_waits.py`
  read them. `compounding.recorded`'s registry entry posts "Compounding decided" to the epic.
- The run report: the kernel's "Report the Run" has workflows emit `decision.recorded` at forks resolved by judgement,
  and `$compound-learning` emits `compounding.recorded`, a kind the harness runtime accepts.
  `tests/test_run_event_emission_corpus.py` holds each run-event kind to the skill that owns it. The runtime has no docs
  kind.
- Plan review: `plan_review_prepare` writes each lens a brief through `plan_brief`, whose context asks the lens to judge
  "its outcome, scope, contract decisions, units, sensors and finish line". Nothing reads whether the plan records a
  docs response.

**The friction note (V26-4244).**

- `write_friction_stub` writes `friction.md` among the lead-side files, with "What was hard" holding
  `- (yours: what was hard, and why)` until the lead writes there, then "Shown, never holding", "Carried, not filed" and
  "Gaps noted", rewritten on each pass. `close_out` writes it once nothing but the compound-learning decision holds
  the close.
- `lead_compound` refuses only for open work (`open_work`) and an empty reference or reason. It never reads the stub.
  `tests/test_run_delivery_compounding.py`'s `test_the_decision_alone_holds_the_close_and_lead_compound_releases_it_with_the_stub_archived`
  records a decision over an untouched stub.
- `lead_close` refuses without a decision unless `--without-compounding WHY`, and says nothing of the note.
- What the record knows was hard: `candidate.stopped` entries (queue stops), `check.retried` and `fullhealth.rerun`
  (re-runs), the tracker ledger's `failed` lines (refused posts, read by `tracker_publisher.read_ledger`),
  `ownership.granted` (the lead's `lead-own` grants) and `base.broken`. Nothing records how long a lead waited.

**The lane brief (V26-4239).**

- `lead_brief` renders one brief per delivery, at the delivery file's `laneBrief` (`docs/<key>.lane-brief.md` by
  default), from `skills/run-delivery/templates/lane-brief.md`. Every command in it is `{{flow}} <command>`, filled from
  `flow_command()`, which never carries `--delivery`. `{{machine}}` is derived from `flow_command()` by replacing the
  script path, so a flag added to `flow_command()` would leak into the machine ledger's command.
- The assignment message `lead_assign` prints ("Read the lane brief first", then `lane-start <key> --base <base>` per
  story) carries no `--delivery` either. Epic 4 moved it into `assign_stories(...) -> str`, which `lead_assign` and
  `assignments_step` (a queued assignment) call; the message's lines are written by its helper `write_assignment`,
  and this epic edits them there.
- `--delivery KEY` before the command is accepted by every command (the parser's top-level option, which `main` also
  takes after `lead-wait`). `delivery_option(c)` already renders it for a lens's commands.
- `Config.pick_delivery` refuses a command it can't place: "can't tell which delivery this is (branch ...; ... aren't
  known to be closed ...); pass --delivery KEY". It names the candidates but not the command to run again.
- Since `de84dde6`, `lane_start` refuses a story the record doesn't show on its lane, as `lane.unassigned`, before it
  makes anything, naming the `lead-assign` to run (`assign_command`), and `lead_brief` prints the owed assignments
  (`owed_lines`). The brief itself is per delivery, so there is no per-lane brief to withhold; what a lane is handed is
  the assignment message, which only `lead-assign` prints.

**A decision held at setup (V26-4164).**

- `draft_delivery` holds its decision (stories set up past missing ticket sections, with `--why`) through
  `hold_setup_decision(held_decisions_path(c.state_of(key, delivery).parent / "flow-log"), held)`: beside the record
  folder the delivery file names at setup. `lead_push` before a record exists appends its own held decision to
  `held_decisions_path(c.flow_log)`.
- `journal_held_decisions` (from `lead_init`, and from `journal_held_before` before any lead command) reads
  `held_decisions_path(c.flow_log)`, where `c.flow_log` is the record folder's sibling as the delivery file names it
  now. A lead who sets `stateDirectory` between `lead-setup` and `lead-init` leaves the file where nothing reads it, and
  the decision is never journalled. `replace_record` moves the held file aside and back around an archive.
- `tests/test_run_delivery.py` covers holding and journalling at one record folder; `tests/test_journal_shape.py`
  counts `journal_held_decisions`' one `decision.recorded`.

**A long headline (V26-4165).**

- `setup_outcome` drafts `outcome.summary` as the headline cut to `OUTCOME_SUMMARY` (600) characters with "…".
- `lead_plan_headline` carries the summary only when `raw["outcome"]["summary"] == raw["headline"]`. A headline over
  600 characters was drafted as a cut summary, which never equals it, so the summary keeps the old headline. The new
  summary is also written uncut, so a new headline over 600 characters gives a summary over the bound.
  `test_lead_plan_headline_changes_the_delivery_file_and_the_record_in_one_commit` covers a short headline only.

**A plan preview across releases (V26-3821, V26-3835).**

- `rebuild_preview` keeps the preview's record at `<work>/plan-preview/<slug>/`, made by the state tool's `init`, which
  pins `meta.writerGeneration` to the running generation (`delivery_state.writer_generation`). Every later patch and
  journal goes through `require_writer`, which raises `writer_generation_mismatch` once another release is applied. So
  after an upgrade every `plan-view` that must patch the record or journal `plan.updated` prints "plan preview: not
  built: ... writer_generation_mismatch". Every preview folder here is pinned to the release that made it
  (`delivery-commands-*` to linear-v4.9.0, `workflow-hardening*` to linear-v4.12.0), so this epic's own plan and
  epic 7's will hit it once wave 1's release is applied.
- The ticket's second half is already handled: when the journal write refuses, `rebuild_preview` puts `plan.json`
  back to its earlier bytes and re-raises, so the next build finds the change again.
- `lead_upgrade_writer` moves a delivery's pin with the state tool's `writer-upgrade --writer lead --expected <digest>
  --reason <why>` (`delivery_state.upgrade_writer`), under the supervisor lock and the merge slot. A preview has no
  supervisor, no queue and no lane: only `plan-view` writes it.
- `start_preview_live` already restarts a preview's live view that runs another generation's `render_state.py`.

**The learning when a lead expedites the merge (V26-4327).**

- What happened: on 2026-12-19 epic 2 merged to main without an integration suite or review round, on the operator's
  ruling. The lead reached the compound-learning decision only after opening the change request, and with no review
  round left the skill's only path was a follow-up item, so the learning was deferred. The operator ruled that
  learnings happen with the delivery.
- What exists. `lead_compound` journals `compounding.recorded` and refuses while `open_work` names a story (above).
  Once no work is open, `needs_you` adds the holding `compounding` item ("The compound-learning decision: write up the
  friction stub ..., run compound-learning on it, and record its decision with ... lead-compound"), which the live
  view shows and every lead command names from the supervisor's last pass. Four written paths say "When the last story
  lands, write up the friction stub, run `$compound-learning` and record its decision; a note it preserves rides the
  integration change request and is reviewed with it. Then the close.": the guide's supervised close-out and its
  manual close-out checklist (both under "### 8. Close out"), its "Reviewing an integration base for the default
  branch" recipe, and `skills/run-delivery/SKILL.md`'s "## Cleaning up". `WrittenOrderTests` in
  `tests/test_run_delivery_compounding.py` holds all four to that sentence (`ORDER`).
- What doesn't. The `compounding` item's text names the close and never the change request into the target, so on a
  delivery with an integration step nothing says the decision comes before that request. `lead-integrate merged`,
  `review-prepare` and `review-reduce` print nothing about the decision. `lead-hints` prints the delivery's
  `work-hints/1` for orchestrate-work's `next`, which ranks a lane's stories; it holds no lead step.
- `lead_integrate`'s `requested` branch fetches the target, checks `--head` is a commit, and journals
  `integration.requested`; it reads no decision and no note. Its callers in the tests are two rows of
  `IntegrationStepTests` in `tests/test_run_delivery.py` (the journalling row, with three `requested` runs, and the
  refusal row) and one row in `tests/test_run_delivery_peers.py`.
- `integration_review_prepare` takes `integration_lenses(c, folder, n)`: every declared story lens not on request at
  round 1, fixed for later rounds by round 1's meta. Round 1 reviews the commits from `meta.baseHead` (or `--since`) to
  the clean HEAD, through `integration_scope`, and `integration_brief` lists them. Nothing prepares a round on one lens
  or on one file. `review.started` already carries an optional `why` and the round's `lenses`.
- `compounding.recorded`'s `reference` is the registry's `compoundingReference`: any text with a non-space, "such as a
  solution note's path". Its `outcome` is `required`, `not-required` or `skipped` (`lead-close --without-compounding`).
- `skills/compound-learning/SKILL.md`, under Decide: "A learning first seen there goes through review with its note
  while a round and an open change remain to carry it. Where none does, such as at an exhausted review bound or at
  close-out, it goes to a follow-up item, which carries the note through a review of its own. No note lands
  unreviewed." `tests/test_compound_learning_corpus.py` pins all three sentences, and pins the kernel's "Decide the
  compounding response before the final review-and-merge loop, so a note is part of the reviewed candidate". An
  operator's ruling that skips the review reads, under that text, as "no round remains", which is how the epic 2 note
  became a follow-up while its change request was still open.

**The deferred test rows (V26-3838, V26-3510).**

- V26-3838 named five gaps in the chapter-pages views. One is closed at `12a782df`: wheel and touch paging have rows
  (`tests/delivery_views_page/line-map-navigation.test.mjs`, `line-map-place.test.mjs`) and the launcher's Enter has one
  (`page-controller.test.mjs`, "a Go to entry with an href is a link to it, and Enter or a click opens it once"). Four
  are open: no page row drives `links.files` through `fileHref` into a run summary (`line-map.js` passes `fileHref` to
  `runSummaryNode` from four places); `render.py`'s `fixCommit` read is pinned only where `candidateRef` equals it;
  `file_links`' `./` strip and `FILE_LINKS_MAX` cap have no row (the hosted schema's `maxProperties` equal to
  `FILE_LINKS_MAX` is pinned in `tests/test_delivery_views_hosted_projection.py`, the cap's behaviour is not); and the
  closure verdict lift in `run-summary.js` (`/^([^.;:()]{3,40})\.\s+(?=\S)/`) has no row past its bounds.
- `SquashCleanupWordingTests.test_the_old_sentence_that_every_squashed_story_reads_unmerged_is_gone` in
  `tests/test_run_delivery.py` pins two exact old sentences absent, then, per sentence of `adopting.md`, that one naming
  "squash" and "unmerged" also says "when". A restatement such as "Cleanup reports a squashed story unmerged when the
  forge squashes it" passes, and so does one split over two sentences.

Notes in `docs/solutions/` that bear on this work: `architecture-patterns/a-neutral-capability-keeps-its-first-providers-shape-out-2026-11-16.md`
(core outputs stay provider-neutral, which the template must be), `best-practices/set-new-binding-keys-after-their-release-is-applied-2026-11-20.md`
(the docs response is recorded by a command the installed generation must know before this repository uses it), and
`runtime-errors/a-finisher-that-logs-after-stopping-writes-after-its-done-2026-11-24.md` (the preview's handed
finisher, which V26-3821's rebuild must not disturb).

## Scope

**V26-4179: name the labels the preview reads.** `build_preview` reads its labels from one constant. plan-work's
"Plan Format for a Delivery" names exactly those labels, says `lead-setup` reads a story's criteria from its tracker
item instead, and says a list under any other label shows no criteria in the preview. A test ties the two together.

**V26-4178: a plan template.** `skills/plan-work/references/plan-template.md`, a skeleton plan whose every section is
marked required, read by run-delivery, or optional with when to include it. `SKILL.md` names it from "Bound the Plan"
and "Plan Format for a Delivery". A filled copy drafts through `lead-setup` with no note about lanes, owns, order or
finish lines.

**V26-3834 (with V26-3828): what this repository makes a plan carry.** `AGENTS.md` says that a story adding a test
module owns `.agents/orchestration.json` and `tests/test_own_deliveries.py`, and that a core output holds no `https`
or non-loopback `http` literal, with the command that lists such findings.

**V26-4214: the docs response.** The kernel, plan-work and its template, execute-work's handoff, plan review, the
delivery record and close-out each carry a docs response: `required`, with what changes and what carries it, or
`not-required`, with why. A delivery records it with a new command, `lead-docs`, as a new journal kind,
`docs.recorded`. A plan or delivery without one is flagged, never refused, in this release.

**V26-4244: a friction note that was written.** `lead-compound` refuses while "What was hard" holds its placeholder or
an unconfirmed prompt; the stub is pre-filled with prompts from the record; `lead-close` says the note's state.

**V26-4327: the learning stays with an expedited merge.** Built on what exists (`lead-compound`, the `compounding`
item, the guide's close-out sentence): on a delivery with an integration step, the `compounding` item and the
integration commands name the decision as the step before the change request; `lead-integrate requested` refuses
while no decision stands, or while a required decision's note path isn't in `--head`'s tree; `lead-integrate
review-prepare --round 1 --note --why TEXT` prepares a round on one lens and the note alone, for a lead who skips the
integration review; compound-learning and the kernel say a note with an open change request rides it, reviewed on its
own if the review was skipped, and the follow-up path is for a learning with no change request open.

**V26-4239: a lane brief that works beside other deliveries.** Every command in the lane brief and the assignment
message carries `--delivery <key>`; `lead-brief` says the brief is handed over by the assignment message and names each
lane with nothing assigned; a command `pick_delivery` can't place prints the command to run again for each open
delivery.

**V26-4164: held decisions found wherever the record is.** A decision held before `lead-init` is kept per delivery key
in the work directory, independent of `stateDirectory`, and journalled by `lead-init` from there or from the old place.

**V26-4165: a headline change carries the drafted summary.** One helper bounds a summary; `lead_plan_headline` carries
a summary that is the drafted form of the old headline, bounded the same way.

**V26-3821: a preview rebuilt in place by the next release.** `rebuild_preview` moves the preview record's writer pin to
the running generation when that generation is the applied one, then builds as today.

**V26-3838: four view rows.** Test rows for the four open gaps. No view source changes.

**V26-3510: the squash-cleanup absence pin.** The sentence check requires one of the two conditions the guide names,
and two restatements are pinned red.

## Decisions recorded here

The program's rulings that bind this epic:

1. **Candidate first** (program decision 4). This epic adds a journal kind and a Needs-you kind, so wave 4 goes out as a
   candidate, is applied here, and is promoted on the same commit.
2. **Known flakes proceed** (program decision 6), as the merge queue and the release rule read it after epic 2.
3. **Pins re-read at the base** (program decision 3). Each pin below was read at `12a782df`; the twelve the code has
   overtaken close as obsolete with their reasons.

The lead's rulings, under the operator's standing grant for this program:

4. **The preview's labels stay `Scenarios:` and `Done when`** (V26-4179's open choice). The preview does not also read
   `Acceptance criteria:` or the bold `**Test scenarios.**` and `**Acceptance criteria.**` these plans use. In this
   program's plans, "Acceptance criteria." points elsewhere ("Under Tracker changes before setup") rather than listing
   criteria, so reading it would show the pointer as a criterion; and a delivery's criteria are the tracker's, which
   `lead-setup` reads. The fix is the format and the template naming the two labels, and plans using them. The labels
   become a tuple constant, `PREVIEW_CRITERIA_LABELS`, which a new pure `preview_criteria(body) -> list[str]` iterates
   through `plan_labelled_list`; `build_preview` calls it for each story.
5. **The format names the labels in one bullet a test reads.** "Plan Format for a Delivery" gains one bullet whose only
   backticked spans are the labels, in the constant's order; it writes lead-setup without backticks. The test extracts
   the backticked spans from that bullet and compares them to `PREVIEW_CRITERIA_LABELS`. A second assertion calls
   `preview_criteria` with the constant as shipped and as patched. A third reads `build_preview`'s source with
   `inspect.getsource` and asserts it holds no `plan_labelled_list` call with a label literal, so a `build_preview` that
   keeps its own literals beside the constant fails.
6. **The template is provider-neutral and location-neutral.** It is a core output, so it names no provider, forge or
   tracker and holds no web address; it names `lead-setup`, `plan-view` and `plan-review` as `SKILL.md` already does.
   It names no plans folder: where a plan is saved is plan-work's Handoff, which epic 7 (V26-4247, plans in one place)
   owns. Epic 8 owns "Bound the Plan", "Plan Format for a Delivery" and the new template; epic 7 owns "Handoff" and
   "Plan Format for a Program". Neither epic edits the other's sections, and whichever lands second rebases its own.
7. **The template's sections and marks.** In order, each heading followed by one italic line giving its mark:
   - front matter (`title`, `reviewSlug`, `status`): run-delivery reads `title` and `reviewSlug`;
   - `# <title> - Plan`: run-delivery reads it when front matter has no `title`;
   - `## Goal`: required (the outcome); run-delivery reads its first paragraph as the outcome;
   - `## How it works today`: optional, when the plan changes existing behaviour;
   - `## Scope`: required (in-scope work);
   - `## Decisions recorded here`: optional, when the plan settles an either-or; the preview reads it;
   - `## Out of scope`: required; the preview reads it;
   - `## Docs response`: required (V26-4214); plan review flags a plan without it;
   - `## Finish line`: required; run-delivery reads its top-level list as the finish lines;
   - `## Units and order`: read by run-delivery, for a plan a delivery runs; its four columns, with one example row;
   - `## Stories`, each `### KEY. Title` with the lane sentence, the posture, `Files:`, then a `Done when:` list and a
     `Scenarios:` list: read by run-delivery and the preview; the template says the delivery's criteria come from the
     tracker at setup, and these two lists are what the preview draws until then;
   - `## Tracker changes before setup`: optional, when tickets must change before `lead-setup`;
   - `## Shared resources`: optional, when lanes or lenses share files, ports or machines (plan-work's "Plan Extension
     Pins and Shared Resources");
   - `## Record shape and release`: optional, when the plan changes a record's shape or a contract;
   - `## Sensors`: required;
   - `## Approval handoffs`: required; the preview reads it;
   - `## Risks`: optional.
   Required means "Bound the Plan" asks for it; the dependencies and the posture are written inside `## Units and order`
   and each story, which the template says. Each mark line opens with its kind, "Required", "Read by run-delivery" or
   "Optional"; a section that is required and also read (Goal, Out of scope, Finish line, Approval handoffs) is marked
   required, and an optional one the preview reads (Decisions recorded here) is marked optional. A corpus pin holds the
   ordered list of `## ` headings with each one's kind to this list.
8. **The round trip is a test row, not a new module.** Every placeholder in the template stands for one value, such as
   `<title>`, `<KEY>`, `<lane>` or `<path>`, never a sentence, so the template supplies every sentence run-delivery
   reads. One case in `RunDeliverySetupTests` copies the template, repeats its one story and its one units row, fills
   the placeholders by string replacement (two stories on two lanes, one after the other, one finish line), asserts no
   `<...>` placeholder remains, drafts it with `lead-setup` on the class's fixture, and asserts the drafted lanes, owns,
   order and finish lines and that the output holds none of `draft_delivery`'s notes about them.
9. **This repository's rules live in `AGENTS.md`, not in plan-work** (V26-3834, V26-3828). Both rules are this
   repository's; plan-work's "Discover Repository Authority" already sends a planner to the repository's instructions.
   One short paragraph near the catalog-and-provenance paragraph says both, pointing at `docs/own-deliveries.md` for
   the catalogue and naming `scripts/check-core-leakage.py`. A corpus pin in `tests/test_declared_mechanics_corpus.py`
   holds the two sentences.
10. **The docs response is its own decision and its own journal kind** (V26-4214). `docs.recorded`, with
    `{outcome: required, reference}` or `{outcome: not-required, why}`, mirrors `compounding.recorded`'s shape and
    types: a new `docsOutcome` type (`required`, `not-required`) and the existing reference and prose types. It is not a
    field on `compounding.recorded`: the ticket keeps them two decisions, a learning and a change, and one delivery can
    need either. They are decided together in the guidance, not in one entry.
11. **`lead-docs --required --ref REF | --not-required --why TEXT`** journals it, refused for an empty reference or
    reason, like `lead-compound`. A second call records a second entry; the latest stands. It is allowed while work is
    open, since a plan's docs response is known before the work ends; the reference names the story that carries the
    docs, a file, or a tracked follow-up.
12. **Flagged, never held, in this release.** A delivery with no `docs.recorded` since its last reopening, once no work
    is open, shows a non-holding Needs-you item of a new kind, `docsResponse`, whose `clears` is the `lead-docs`
    command. The friction stub's "Shown, never holding" lists it like any non-holding item. No close waits on it. A
    `required` response's docs ride in a story, which the close already waits on, or in a follow-up its reference
    names. A later release may make it hold; this one doesn't.
13. **Plan review flags, never refuses.** `plan_review_prepare` prints "the plan records no docs response (`## Docs
    response`)" when the plan at the candidate has no such heading, and `plan_brief`'s context then adds one sentence
    asking each lens to raise it as a finding if the plan changes what readers rely on. With the heading present the
    context asks the lens to judge the response with the rest.
14. **The run report uses `decision.recorded`.** The kernel's "Report the Run" names the docs response as one of the
    forks a delivery workflow emits as `decision.recorded`, naming the fork `docs response` and the choice. No run-event
    kind is added: the runtime accepts only its own kinds.
15. **Delivery review checks it through the kernel.** The kernel's Review gains "and the docs response" in "Review
    against acceptance criteria, repository authority, and sensor evidence", and execute-work's handoff records "the docs
    response and its reason or what carries it" beside the compounding outcome. A missing docs response does not make
    execute-work's delivery `partial` in this release (decision 12).
16. **The friction refusal reads two markers.** "What was hard" is unwritten while it holds the placeholder line
    `(yours: what was hard, and why)` or any line starting `- (to confirm) `. `lead-compound --required` and
    `--not-required` both refuse then, naming the note's path, the section and each such line, with nothing journalled.
    A note whose section holds "Nothing was hard." passes. When the stub doesn't exist yet, `lead-compound` writes it
    first (through `write_friction_stub`, as the supervisor does) and then refuses the same way, so the refusal always
    names a file the lead can open.
17. **The prompts.** When the section equals the last default a pass generated, each write regenerates it from the
    record (`write_friction_stub` keeps that default beside the stub, as `<key>.friction-default.md` in the flow log, and
    compares the section to it byte for byte): one `- (to confirm) ...` line per `candidate.stopped` (its story and
    reason), per `check.retried` and `fullhealth.rerun` (what was run again), per refused tracker post (the ledger's
    `failed` lines as `tracker_publisher` reads them), per `ownership.granted` (the path and lane) and per `base.broken`,
    at most ten per source with "and N more" after, then the placeholder. Long waits are left out: nothing records a
    wait's length. Once the lead edits the section, even only by deleting one prompt, it differs from that default and
    its text is kept as today.
18. **`lead-close` reports, never refuses, on the note** (V26-4244's "checks the same"). `lead-close` is the close for
    when the supervisor is down and takes `--without-compounding`; its result gains one line, "friction note: <path>:
    written", "... still holds its placeholder" or "... has N unconfirmed prompts". `lead-compound` is where the gate
    sits, because the decision is what the note is for.
19. **`--delivery` on every lane command, always** (V26-4239's open choice). A brief written while one delivery is open
    goes wrong when a second opens, and `--delivery` is harmless with one. `lead_brief` fills `{{flow}}` with
    `flow_command()` plus `delivery_option(c)`; `{{machine}}` keeps `machine_command()`, which never carries it. The
    assignment message's `lane-start` lines carry it too, and so do `assign_command`'s `lead-assign` and its
    `lead-own --seed` prefix. The brief's commands that don't go through `{{flow}}`, the push and open-pr commands from
    `authority_text`, the pr-review command from `pr_review_text` and the format command from `brief_format`, each write
    `flow_command() + delivery_option(c)` too.
20. **No per-lane brief is refused** (V26-4239's second want). The brief is one file per delivery and a lane is handed
    the assignment message, which only `lead-assign` prints, so nothing can hand a lane its start before its assignment;
    `lane-start` already refuses an unassigned story naming the `lead-assign`. `lead-brief` gains one line, "Hand each
    lane its assignment message from lead-assign; it names this brief", and lists each lane with nothing assigned with
    the `lead-assign` that would assign its next startable story (`owed_lines`, as today). The template's opening says a
    lane starts only from its assignment message.
21. **`pick_delivery`'s refusal prints the command again** for each delivery not known to be closed: `flow_command()`
    with `--delivery <key>` then the command line as given (`shlex.join` of the arguments after the script), at most five,
    then "and N more".
22. **Held decisions live per delivery key in the work directory** (V26-4164): `<main>/<work>/held-decisions/<key>.jsonl`,
    through a new `held_decisions_file(c, key)`. `hold_setup_decision`, `lead_push`'s pre-record hold and
    `journal_held_decisions` use it. `journal_held_decisions` also reads, once, the old file beside the record
    (`held_decisions_path(c.flow_log)`), so a decision an older generation held is journalled, and removes both.
    `replace_record` no longer moves held decisions aside: they no longer sit in the flow log it archives.
    `journal_held_before`'s probe checks either file.
23. **One bound for a summary** (V26-4165). `outcome_summary(headline)` returns the headline cut to `OUTCOME_SUMMARY`
    with "…", as `setup_outcome` does today; `setup_outcome` calls it. `lead_plan_headline` carries the summary when it
    equals `outcome_summary(old headline)` (which is the old headline itself when it is short) and writes
    `outcome_summary(new headline)`. A summary the lead wrote by hand is left alone, as today.
24. **A preview record follows the applied release** (V26-3821). In `rebuild_preview`, under the preview lock and before
    the record is patched or journalled, a new `preview_writer_step(folder)` reads the record's pin and the running
    generation. When they differ and the running generation is the one `.agent-skills/active.json` names as current, it
    runs the state tool's `writer-upgrade --writer lead --expected <pinned digest or unpinned> --reason "plan-view
    rebuilt the preview with <releaseId>"` and says "moved the preview record to <releaseId>" in the build's said words.
    A generation that is not the applied one (the receipt's `previous`) moves nothing and builds as today, so it is
    refused as today. The decision of whether to move is a pure function, `preview_writer_move(pinned, running,
    active)`, tested in-process. A planning record (`plan-open`) is a delivery-like record with a supervisor and is out
    of scope: it moves with `lead-upgrade-writer` as a delivery does.
25. **V26-3835 closes as a duplicate of V26-3821.** Both name the same pin and the same fix.
26. **V26-3838 is narrowed to its four open gaps.** The wheel, touch and launcher rows exist (How it works today).
27. **V26-3510 strengthens the pin.** The check has two rules. The single-sentence rule: a sentence of `adopting.md`'s
    that names a squash and "unmerged" must name one of the two conditions the paragraph gives: "`get`" or "recorded
    change request". The two-sentence rule: a sentence naming "unmerged" whose previous sentence names a squash is
    refused unless one of the two names a condition. Two mutants are pinned red in-process, on the normalized text with
    the mutant appended: "Cleanup reports a squashed story unmerged when the forge squashes it.", which the
    single-sentence rule refuses, and "Cleanup handles a squashed story. It reports it unmerged.", which passes the
    single-sentence rule (its "unmerged" sentence names no squash) and fails only the two-sentence rule. Two forms are
    pinned allowed: "Cleanup reports a squashed story unmerged when the adapter has no `get`." and "Cleanup handles a
    squashed story. It reports it unmerged when the queue row has no recorded change request." So deleting the
    two-sentence rule fails the second mutant, and a check that refuses every squash-and-unmerged text fails the allowed
    forms. The guide's own text passes either way, since its "unmerged" sentence names no squash and neither does the
    one before it.
28. **Three lanes.** Lane 1 holds plan-work, the kernel and the docs response, whose stories edit the same skill pages
    in turn. Lane 2 holds the lead's setup, brief and close-out commands, each a different function of `run_delivery.py`
    and none of lane 1's. Lane 3 holds the preview's rebuild and the test-only rows. V26-4327, added on 2026-12-22, is
    lane 2's tier-2 story (decision 34).

Decisions for V26-4327, the lead's under the same grant, recorded when it joined:

29. **The decision is named where the lead looks once the last story lands; `lead-hints` is left alone.** On a record
    with an integration step, the `compounding` item's text gains one clause, "the change request into <target> waits
    on it, and a note it keeps rides that request", and its `clears` is unchanged. `lead-integrate merged`,
    `review-prepare` and `review-reduce` each print one line while no decision stands: "next: the compound-learning
    decision (<stub path>), before lead-integrate requested; <flow> lead-compound records it". A record without an
    integration step reads as today. The ticket also names `lead-hints`; it prints `work-hints/1`, a document of a
    lane's stories and their order that orchestrate-work's `next` ranks, and a lead step there would read as a story, so
    the outcome is carried by the item, which the live view shows, and by the integration commands. Tracker changes
    before setup rewords the criterion.
30. **`lead-integrate requested` refuses two things, journalling nothing.** First, no decision since the delivery last
    reopened (`compounding_decision`): "the compound-learning decision isn't recorded: run $compound-learning on the
    friction stub <path> and record it with <flow> lead-compound before the change request into <target>; a note it
    keeps rides that request". A `skipped` decision counts as recorded, since `lead-close --without-compounding WHY`
    journalled the lead's reason. Second, a `required` decision whose reference names a file, read as a note path, that
    `--head`'s tree doesn't hold as a file (`git cat-file -t <head>:<path>` must say `blob`, so a directory at that path
    is refused too; the working tree and HEAD aren't read): "the note <path> the compound-learning decision names isn't
    in <head>: commit it on <base> and record the request at the head that holds it". A reference names a file when it
    has a `/`, no whitespace and no `://`; any other reference (a skill, a follow-up item's key) isn't checked. Both
    refusals run before the journal write, after the head check, so a bad `--head` is still refused first.
31. **A note no round reviewed is said, not refused, with the command that reviews it.** When `requested` records and
    the decision's note path changed since `meta.baseHead` but no reduced integration round's candidate holds it, the
    output gains "the note <path> has had no integration review: " and one command, from a shared
    `note_review_command(c, folder)`, chosen from the latest integration round, prepared or reduced (a lead who ran the
    integration review before deciding reaches every case but the last). The next round after a round `<n>` is `<flow>
    lead-integrate review-prepare --round <n+1>` while `<n>` is below the bound; `review-prepare --round <n+1> --grace
    --why TEXT` when `<n>` is the bound, since `integration_review_prepare` refuses the grace round without them; and
    none when `<n>` is already the grace round (`<bound+1>`), since `integration_review_prepare` refuses any round past
    it and no command grants an integration round more. When the latest round `<n>` is reduced, the line names the next
    round, said as reviewing the delta from that round's candidate, which holds the note. When round `<n>` is prepared
    but not reduced and its candidate holds the note (prepared after the note's commit), it names only `<flow>
    lead-integrate review-reduce --round <n>`, which reviews the note; the next round would be refused there as "HEAD is
    the candidate of the previous round". When round `<n>` is prepared, not reduced and its candidate lacks the note, it
    names `review-reduce --round <n>` and then the next round. Where no next round exists, the line names no
    `review-prepare` at all: it says "no integration round remains for the note: round <n> was the grace round, so
    holding the change request is the operator's to rule" (after `review-reduce --round <n>` when that round is still
    unreduced). Neither the line nor decision 32's refusal ever names `--round <bound+2>`. Only when no integration
    round has been prepared is it `<flow> lead-integrate review-prepare --round 1 --note --why TEXT`, said as reviewing
    the note alone. Once a reduced round's candidate holds the note, the line is gone. The ticket's refusals are the two
    in decision 30; holding the request on a review is the operator's to rule.
32. **A note round is integration round 1 narrowed to the note.** `lead-integrate review-prepare --round 1 --note --why
    TEXT` takes the first lens `integration_lenses` gives (the delivery's first declared story lens not on request) as
    the round's one lens, which round 1's meta then fixes as every integration round's lenses do. Its scope is the
    standing `required` decision's note path, read whole at the clean HEAD, in place of `integration_scope`'s commits.
    Its meta records `meta.baseHead` as the round's `start`, as a round 1 without `--since` does, so the record of where
    the integration review began is the same either way; it lists no merge of the target (`resolved_conflicts` isn't
    read for a note round). A note round needs a `meta.baseHead`, as round 1 does today. `integration_brief` gains a
    `note` argument and its scope section names the file and says the round reviews the note alone because the
    integration review was skipped, with `--why` as the reason. `--why` is required with `--note` and lands in
    `review.started`'s `why`. Rounds 2 and on are prepared without `--note` and review the delta from round 1's
    candidate, as today. Reduce, journalling (`review.started`, `review.round` under the delivery's key) and the epic
    post are unchanged, so no record shape moves. `--note` is refused, writing nothing: past round 1; beside `--since`;
    when no `required` decision with a note path stands; when HEAD's tree lacks the note as a file; and when round 1
    already exists without `--note`, prepared or reduced, a refusal that says what `note_review_command` gives for that
    state (decision 31): the next round, with `--grace --why TEXT` for the grace round; `review-reduce --round <n>`
    alone for a prepared round whose candidate holds the note, or before the next round for one that lacks it; and, past
    the grace round, no command but that no integration round remains for the note and the operator rules.
33. **The skill's follow-up path is for no open change request.** compound-learning's Decide paragraph replaces "Where
    none does, such as at an exhausted review bound or at close-out, it goes to a follow-up item, which carries the note
    through a review of its own" with: a learning whose change request is open rides it even when no review round
    remains, because the review was skipped on a ruling or its bound was reached, and gets a review of its own on the
    note alone before the change merges; only a learning with no change request open, such as one first seen after the
    merge, goes to a follow-up item, which carries the note through a review of its own. "No note lands unreviewed"
    stays. The kernel's Review bullet gains "A merge expedited past that loop still carries the note, with a review of
    its own." Both pages are core outputs and name no run-delivery command; `skills/run-delivery/SKILL.md` and the guide
    name `--note`. This withdraws a fallback, so the story searches every skill of the profiles that carry
    compound-learning by meaning for the "no round left, so a follow-up" path, and pins absent, sentence by sentence,
    the withdrawn sentence and any sentence that names a follow-up item together with an exhausted or reached bound, a
    skipped review, or no round remaining, unless it also names no change request being open. The check's vocabulary,
    over whitespace-normalized sentences, case-insensitive: the follow-up is the phrase "follow-up item" (singular or
    plural); the triggers are "bound" with "exhausted" or "reached", "skipped", and "round" with "no ... remaining",
    "no ... remains" or "no ... left"; the exemption is "no change request" with "open". Matching "follow-up item" and
    not "follow-up" alone is deliberate: execute-work's disposition sentence and run-delivery's config close-out
    sentence name "follow-up" beside a reached bound and a skipped step, and they are not this fallback. "Finds
    nothing" in today's corpus holds only with that vocabulary, which the test writes as constants.
34. **V26-4327 is lane 2's tier-2 story, after V26-4244 and V26-4214.** It edits `lead_compound`'s output after
    V26-4244's refusal, the `compounding` item beside lane 1's `docsResponse` item in `needs_you`, the kernel's Review
    bullet beside lane 1's docs sentence, and the guide's close-out beside both lanes' edits. Starting it once both have
    merged gives it every one of those regions at its final text, with no region claim between lanes.

## Out of scope

- Changing what `lead-setup` parses from a plan, or reading criteria from a plan at setup.
- Where plans are saved and how a program plan is laid out: epic 7 (V26-4247).
- Making the docs response hold a close or refuse a plan.
- A run-event kind for the docs response.
- Moving a planning record's writer pin from `plan-view`.
- Measuring or recording how long a lead waited.
- View source changes for V26-3838's rows; a row that finds a defect files it as a follow-up.
- A lead step in `lead-hints`' `work-hints/1` (decision 29).
- Refusing `lead-integrate requested` for a note no round reviewed (decision 31), or for a decision that isn't
  `required`.
- Rewriting the twelve `docs/solutions/` notes that name ticket ids: the check that refused them was removed at
  `a47e3bff` as policy, and outcome names stay a review judgement.

## Docs response

Required. Each story carries its own docs:

- V26-4179 and V26-4178: plan-work's "Bound the Plan" and "Plan Format for a Delivery", and the new template.
- V26-3834: `AGENTS.md`.
- V26-4214: the kernel, plan-work, execute-work's handoff, `skills/run-delivery/SKILL.md` (`lead-docs`, the plan-review
  flag), `skills/orchestrate-work/references/orchestration-guide.md` (the kinds table and close-out).
- V26-4244, V26-4239, V26-4164, V26-4165: the `lead-compound`, `lead-close`, `lead-brief` and `lead-plan headline` rows
  of `skills/run-delivery/SKILL.md`, and the lane brief template. V26-4244 also changes the close-out steps that tell the
  lead to run `lead-compound`, in `skills/orchestrate-work/references/orchestration-guide.md` (the close-out paragraph
  and the closing checklist's compounding bullet) and `skills/run-delivery/references/adopting.md` (the close-out
  paragraph before its `lead-compound` example), to say it refuses while "What was hard" is unwritten.
- V26-4327: `skills/compound-learning/SKILL.md` (Decide), the kernel's Review bullet, the `lead-integrate` and
  `lead-integrate review-prepare` rows of `skills/run-delivery/SKILL.md` (the refusals, the "no integration review"
  line, `--note`) and its `lead-compound` row (what it prints on a record with an integration step), and the four
  written close-out paths that say a note rides the integration change request (three in
  `skills/orchestrate-work/references/orchestration-guide.md`, and `skills/run-delivery/SKILL.md`'s "Cleaning up"):
  each gains that the change request waits on the decision and that a skipped integration
  review leaves the note a round of its own with `lead-integrate review-prepare --round 1 --note`.
- V26-3821: the `plan-view` row of `skills/run-delivery/SKILL.md`.
- V26-3838, V26-3510: none; they add tests only.

## Finish line

1. `skills/plan-work/references/plan-template.md` exists, marks every section required, read by run-delivery, or
   optional as decision 7 lists them, and a pin holds that list; `SKILL.md` names it from "Bound the Plan" and "Plan
   Format for a Delivery".
2. A copy of the template with its placeholders filled drafts through `lead-setup` with its lanes, owns, order and finish
   lines, and none of `draft_delivery`'s notes about them.
3. plan-work's delivery format names exactly the labels `build_preview` reads, and a test fails when either side gains
   or loses one.
4. `AGENTS.md` says what a lane row for a new test module owns and that a core output holds no web address, and a corpus
   pin holds both.
5. `lead-docs` records `docs.recorded`; a delivery without one, once its work is done, shows a non-holding
   `docsResponse` item; plan review prints its flag for a plan without `## Docs response`; the kernel, plan-work and
   execute-work say the decision, and the registry, wait words and guide list the new kinds.
6. `lead-compound` with "What was hard" still at its placeholder or holding a `(to confirm)` line is refused naming the
   note and the section; "Nothing was hard." passes; a delivery with two queue stops and a refused tracker post gets a
   stub with those three prompts; `lead-close` says the note's state.
7. With two open deliveries, every command in a rendered lane brief and in an assignment message carries `--delivery
   <key>`, and a command without it prints the command to run again for each.
8. A decision held at `lead-setup` is journalled by `lead-init` after the lead sets `stateDirectory` in between.
9. `lead-plan headline` carries a drafted summary from a headline over 600 characters, and writes a summary within the
   bound for a new one.
10. A preview built under one generation is rebuilt by `plan-view` under the next applied one, with its pin moved and
    `plan.updated` journalled; under a generation that isn't the applied one it is refused as before with `plan.json`
    unchanged.
11. The four V26-3838 rows and the strengthened squash-cleanup pin pass, the two squash mutants fail it, and the two
    allowed forms pass it.
12. `lead-integrate requested` with no compound-learning decision is refused naming the step, and with a required
    decision whose note isn't in `--head` is refused naming the note, journalling nothing either way; with the
    integration review skipped, `lead-integrate review-prepare --round 1 --note --why TEXT` and `review-reduce` leave a
    reviewed note on the candidate, and with round 1 prepared or reduced before the note, reduce (where needed) and the
    next round, with `--grace --why` for the grace round, are named and review it, while past the grace round no command
    is named and the operator rules; on a record with an integration step the `compounding` item and the integration
    commands name the decision before the change request; and compound-learning sends a learning to a follow-up item
    only when no change request is open.
13. Every item this epic's row names is Done, closed as a duplicate, or closed as obsolete with its reason. The one
    exception: if `hosted.browser` fails at the wave-4 base, V26-3831 and V26-3832 stay open as tracked follow-ups with
    the failing run on each, outside this epic, and the finish line is met with them named that way at the close. The
    epic does not fix the hosted viewer's tests.
14. The full suite passes on the integration candidate inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4179, V26-4178, V26-3834, V26-4214 | `skills/plan-work/SKILL.md`, `skills/plan-work/references/`, `skills/compound-delivery-kernel/SKILL.md`, `skills/execute-work/SKILL.md`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `AGENTS.md`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_compounding.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_journal_shape.py`, `tests/test_waits.py`, `tests/test_needs_kinds_docs.py`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_declared_mechanics_corpus.py`, `tests/test_run_event_emission_corpus.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4165, V26-4164, V26-4239, V26-4244 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_compounding.py`, `tests/test_journal_shape.py`, `tests/test_run_delivery_gaps.py`, `tests/test_run_delivery_finish.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_collab_two_machines.py`, `tests/test_run_delivery_hosted.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 2 | 2 | V26-4327 | `skills/compound-learning/SKILL.md`, `skills/compound-delivery-kernel/SKILL.md`, `tests/test_compound_learning_corpus.py`, `tests/test_run_delivery_peers.py` |
| 1 | 3 | V26-3821, V26-3838, V26-3510 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery.py`, `tests/test_delivery_views_render.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |

`skills/plan-work/references/plan-template.md` is new; every other path exists at `12a782df` and at `f3db06e4`. The
files three lanes share are split by function and by row under Shared resources. Lane 2's tier-2 row lists only what it
gains for V26-4327, which starts once V26-4244 (lane 2) and V26-4214 (lane 1) have merged (decision 34); the rest of
what V26-4327 edits is already in lane 2's tier-1 row.

## Stories

### V26-4179. Name the labels the plan preview reads a story's criteria from, in plan-work's delivery format

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/plan-work/SKILL.md`, `tests/test_run_delivery_plan_preview.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 4 and 5.

- `PREVIEW_CRITERIA_LABELS = ("Scenarios:", "Done when")` beside `PREVIEW_CAPS`; a pure `preview_criteria(body) ->
  list[str]` joins `plan_labelled_list(body, label)` for each label, in order, and `build_preview` calls it for each
  story in place of its two literal calls. Its output is unchanged.
- "Plan Format for a Delivery" gains one bullet after the criteria bullet: the plan preview draws a story's criteria
  from the first list under a line that opens with `Scenarios:` or `Done when`, in that order, and a list under any
  other label shows none; lead-setup reads the delivery's criteria from the tracker, as the bullet before says. The
  labels are the bullet's only backticked spans; lead-setup is written without backticks there.
- `plan_labelled_list`'s docstring names the constant instead of the two literals.

Done when:

- plan-work's delivery format names every label `build_preview` reads, and no other.
- A test fails when the constant gains a label the format doesn't name, or the format names one the constant lacks.
- A story whose list carries a named label shows its criteria in the preview, as today.

Scenarios:

- In-process, in a new class in `tests/test_run_delivery_plan_preview.py` that builds no fixture: the backticked spans
  in the format's bullet equal `PREVIEW_CRITERIA_LABELS`; with the constant patched to add `"Acceptance criteria:"`,
  the comparison fails; a story section with an `Acceptance criteria:` list and a `Done when:` list, through
  `preview_criteria` with the constant as shipped, gives only the `Done when` items, and with the patched constant
  gives both.
- In the same class: `inspect.getsource(build_preview)` holds no `plan_labelled_list(` call with a quoted label, so a
  `build_preview` that keeps `"Scenarios:"` or `"Done when"` literals beside the constant fails.
- The existing rows that assert `shop-91-*` criteria from `- Scenarios:` and `Done when` pass unchanged.

### V26-4178. Give plan-work a plan template that says which sections are required, read by run-delivery, or optional

Lane 1, tier 1, after V26-4179. Sensor-only for the template and the pointer; test-first for the round trip. Files:
`skills/plan-work/references/plan-template.md`, `skills/plan-work/SKILL.md`, `tests/test_run_delivery.py`,
`tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_declared_mechanics_corpus.py`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decisions 6 to 8.

- The template is Markdown with `<placeholder>` values (`<title>`, `<KEY>`, `<lane>`, `<path>` and the like, each one
  value, never a sentence), sections in decision 7's order, each followed by its mark in one italic line opening with
  its kind. No `<...>` appears in it except a placeholder. Under `## Stories` it shows one story with every sentence
  run-delivery reads, and says the lane sentence is the section's first sentence. Under `## Units and order` it shows
  the table with one row and says a lane's lowest-tier row is its owns.
- "Bound the Plan" ends with one sentence naming `references/plan-template.md` as the skeleton that marks what each
  section is for; "Plan Format for a Delivery" opens its list with the same pointer.
- The template is a new plan-work output: added to plan-work's `outputs` in `provenance.lock.json` by hand, then the
  writer run; `tests/test_registry.py`'s list of skill files gains it; `tests/test_core_boundary.py`'s
  `CORE_SKILL_PATHS` gains it, so the provider-vocabulary test reads it.

Done when:

- `skills/plan-work/references/plan-template.md` exists, and every section in it is marked required, read by
  run-delivery, or optional with when to include it.
- `SKILL.md` names the template from "Bound the Plan" and "Plan Format for a Delivery".
- A plan made from the template, with its placeholders filled, drafts through `lead-setup` with no note for lanes, owns,
  order or finish lines.

Scenarios:

- A corpus pin in `tests/test_declared_mechanics_corpus.py` that `SKILL.md` names `references/plan-template.md` in both
  sections, and that the template's `## ` headings, each with the kind its following mark line opens with, equal in
  order the list decision 7 gives: (Goal, required), (How it works today, optional), (Scope, required), (Decisions
  recorded here, optional), (Out of scope, required), (Docs response, required), (Finish line, required), (Units and
  order, read by run-delivery), (Stories, read by run-delivery), (Tracker changes before setup, optional), (Shared
  resources, optional), (Record shape and release, optional), (Sensors, required), (Approval handoffs, required),
  (Risks, optional). Deleting a section, adding one or changing a mark fails it.
- In `RunDeliverySetupTests`, on the class's fixture: the template filled as decision 8 says holds no `<...>`
  placeholder, and drafts two stories on
  `lane-1` and `lane-2`, the second `after` the first, each lane owning its row's paths, one finish line, and the output
  holds none of "left it unassigned", "has stories but no row", "drafted no finish lines".
- `validate-registry.py` passes with the template listed, which proves it holds no `core.leakage` literal.

### V26-3834. Say in this repository's instructions what a lane row for a new test module and a core output must carry

Lane 1, tier 1, after V26-4178. Sensor-only. Files: `AGENTS.md` and `tests/test_declared_mechanics_corpus.py`.

V26-3828 rides with this story and closes with it.

**Design.** Decision 9. One paragraph in `AGENTS.md`, after "When a releasable skill changes, ...": a plan's lane row
for a story that adds a `tests/test_*.py` module owns `.agents/orchestration.json` and `tests/test_own_deliveries.py`,
where the module is catalogued (`docs/own-deliveries.md`, "Checks"); and an output of a `core` profile skill, such as
`render_state.py` or a plan-work page, holds no `https` or non-loopback `http` literal, which `core.leakage` refuses
and `scripts/check-core-leakage.py` lists.

Done when:

- `AGENTS.md` says what a lane row for a story adding a test module owns, and why.
- `AGENTS.md` says a core output holds no web address and names the command that lists one.
- A corpus pin holds both sentences.

Scenarios:

- `tests/test_declared_mechanics_corpus.py`'s `AGENTS.md` phrases gain the two sentences; deleting either fails the pin
  (proved red by removing it, with no provenance refresh needed since `AGENTS.md` is no release output).

### V26-4214. Make every delivery decide its docs response, like its compounding response

Lane 1, tier 1, after V26-3834. Test-first. Files: `skills/compound-delivery-kernel/SKILL.md`,
`skills/plan-work/SKILL.md`, `skills/plan-work/references/plan-template.md`, `skills/execute-work/SKILL.md`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery_compounding.py`,
`tests/test_run_delivery_plan_review.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py`,
`tests/fixtures/journal-kinds/vectors.json`, `tests/test_journal_shape.py`, `tests/test_waits.py`,
`tests/test_needs_kinds_docs.py`, `tests/test_core_boundary.py`, `tests/test_run_event_emission_corpus.py`,
`tests/test_declared_mechanics_corpus.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 10 to 15.

- **Kernel.** Under Review, beside "Decide the compounding response before the final review-and-merge loop": "Decide
  the docs response at the same time: name the behaviour the delivery changes for the people and agents who rely on it,
  and either the docs that change and the story or tracked item that carries them, or why none do." Review against
  "acceptance criteria, repository authority, sensor evidence, and the docs response". Under "Report the Run", the docs
  response is a fork emitted as `decision.recorded`. Handoff names the docs response after the compounding decision.
  The kernel's text names no provider (it is a core output).
- **plan-work.** "Bound the Plan" lists "the docs response: `required`, with the docs that change and what carries them,
  or `not-required`, with why"; the template's `## Docs response` section is marked required.
- **execute-work.** Its handoff records the docs response beside the compounding outcome; `partial` stays as it is.
- **Plan review.** `plan_review_prepare` reads the plan at the candidate for a `## Docs response` heading
  (`plan_sections`) and prints decision 13's flag line when it has none. `plan_brief` takes a `docs` flag and adds its
  sentence to the context.
- **The delivery.** `lead_docs(args)` beside `lead_compound`, its parser entry, the tool's usage text, and the
  commands table row. `DOCS_KIND = "docs.recorded"`. A `docs_decision(journal)` reads the latest since the delivery last
  reopened, as `compounding_decision` does. `needs_you` adds the `docsResponse` item, non-holding, `who: lead`, when the
  record isn't planning, no work is open and no decision stands; its scope in the needs-scope map is `delivery`.
- **The registry.** `docs.recorded`: altitude headline, tone decision, label "Docs response decided", data `outcome`
  (`docsOutcome`), `reference?`, `why?`; head by outcome ("The docs that change are named", "No docs change"); line
  `[{reference}][{why}]`; tracker posts to the epic with heading "Docs response decided"; messaging null.
- **Wait words.** `docsResponse`'s headline, why and clears in `wait-words.json`.
- **The guide.** The kinds table gains the row; the close-out section says the docs response is recorded with the
  compounding decision and doesn't hold the close.

**Extension pins this story owns.**

- A new journal kind: its row in `tests/test_journal_kinds.py`'s `TABLE` (`H`, `decision`, `outcome reference?
  *why?*`, `epic: Docs response decided`), vectors for each bracket of its head and line, the guide's kinds table, and
  `messaging: null`, so the set of kinds that post to messaging doesn't move. `tests/test_journal_shape.py`'s inventory
  gains `_key("lead_docs", {"docs.recorded"}): 1`.
- A new Needs-you kind: its words in `wait-words.json`, read by `tests/test_waits.py` and
  `tests/test_needs_kinds_docs.py`; the needs-scope map.
- A new command: the usage text, the `skills/run-delivery/SKILL.md` commands table, and
  `test_every_command_the_guide_names_exists` in `tests/test_run_delivery.py`.
- Skill text: `tests/test_core_boundary.py` keeps "compounding outcome" in execute-work and gains "docs response";
  `tests/test_run_event_emission_corpus.py`'s kernel phrases gain the docs fork, and its `REFERENCED_KINDS` needs no
  entry, because `docs.recorded` is not a run-event kind; `tests/test_declared_mechanics_corpus.py` pins the kernel's and
  plan-work's new sentences.

Done when:

- `compound-delivery-kernel`, `plan-work` and its template, execute-work's handoff, the plan-review brief and close-out
  each carry the docs response.
- `lead-docs` records `docs.recorded`, which the delivery's record holds, the tracker posts to the epic, and the kernel
  has the run report carry as `decision.recorded`.
- A delivery with no docs response is flagged, not held: once its work is done, "Needs you" shows a non-holding
  `docsResponse` item, and the close proceeds without it.
- A plan with no `## Docs response` section is flagged by `plan-review prepare`, not refused.

Scenarios:

- In `tests/test_run_delivery_compounding.py`, on its fixture: `lead-docs --required --ref "V26-X docs story"` and
  `--not-required --why "no reader-facing change"` each journal one `docs.recorded` with that data; an empty `--ref` or
  `--why` is refused with nothing journalled; with work open it still records.
- The same fixture: once no work is open and no docs decision stands, `needs_you` holds a `docsResponse` item that
  doesn't hold, and the close completes on the compound-learning decision alone; after `lead-docs` the item is gone; the
  friction stub's "Shown, never holding" lists it while it stands.
- In `tests/test_run_delivery_plan_review.py`, on its fixture: `plan-review prepare` on a plan without `## Docs response`
  prints the flag and each brief carries the sentence; with the section, neither; the round is prepared either way.
- Registry rows and vectors pass `tests/test_journal_kinds.py`; the narrator words for both outcomes render.

### V26-4165. Carry the drafted outcome summary when the headline changes, at any length

Lane 2, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 23. `outcome_summary` beside `OUTCOME_SUMMARY`; `setup_outcome` and `lead_plan_headline` call it.

Done when:

- A delivery set up with a headline over 600 characters, then given a new headline by `lead-plan headline`, has an
  `outcome.summary` that is the new headline's drafted form.
- A new headline over 600 characters writes a summary within the bound.
- A summary the lead wrote by hand is left alone.

Scenarios:

- First pinned as it is: `test_lead_plan_headline_changes_the_delivery_file_and_the_record_in_one_commit` passes
  unchanged.
- In the same class, on its fixture: a 700-character headline drafted at setup, then `lead-plan headline` with a short
  one, carries the summary; then with an 800-character one, the summary is 600 characters ending "…"; a delivery file
  whose summary was hand-edited keeps it through a headline change.

### V26-4164. Journal a decision held at setup wherever the delivery's record ends up

Lane 2, tier 1, after V26-4165. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_journal_shape.py`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decision 22.

- `held_decisions_file(c, key) -> Path` returns `c.main / c.work / "held-decisions" / f"{key}.jsonl"`.
- `hold_setup_decision` takes that path from `draft_delivery`; `lead_push`'s pre-record branch appends to it.
- `journal_held_decisions` reads the new file, then the old one beside the record, skips what the journal already
  carries, journals the rest, and removes both. The planning-phase skip stays.
- `replace_record` drops its move of the held file; `stale_record`'s words about held decisions are kept true.
- `tests/test_journal_shape.py`'s count for `journal_held_decisions` stays one write site.

Done when:

- A decision held at `lead-setup` is journalled by `lead-init` after the lead sets `stateDirectory` between them.
- A decision held beside the record by an older generation is still journalled, once.
- `lead-init --replace` still journals a held decision in the fresh record.

Scenarios:

- First pinned as it is: the existing hold-and-journal rows in `tests/test_run_delivery.py` pass.
- On the same fixture: setup with `--why`, then `stateDirectory` set in the delivery file, then `lead-init`: the journal
  holds the decision once and neither file remains; a held file placed at the old path journals once; a decision held
  by `lead-push` before the record is journalled the same way; `--replace` with a held decision journals it in the new
  record.

### V26-4239. Carry --delivery in every lane command, and say the assignment message is what a lane is handed

Lane 2, tier 1, after V26-4164. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 19 to 21.

- `lead_brief`: `values["flow"]` is `flow_command() + delivery_option(c)`; `machine` is unchanged. The in-app part is
  filled with the same values. It prints decision 20's line after "wrote <path>".
- `authority_text` (push and open-pr), `pr_review_text` (pr-review, in both its forms) and `brief_format` (format)
  each write `flow_command() + delivery_option(c)`, using the config they already read; their commands are filled into
  the brief directly, not through `{{flow}}`.
- The assignment message (its lines in `write_assignment`, under epic 4's `assign_stories`) and
  `assign_command`, both its `lead-assign` and its `lead-own --seed` prefix, add `delivery_option(c)` after
  `flow_command()`.
- `lane-brief.md`'s opening says a lane starts only from its assignment message, which names its stories and this
  brief.
- `Config.pick_delivery`'s refusal appends, for each delivery not known to be closed, the command as given with
  `--delivery <key>`.

Done when:

- With two open deliveries, every command in a rendered brief carries `--delivery <key>`, and the machine ledger's
  command doesn't.
- The assignment message's `lane-start` lines and the `lead-assign` that `lane-start`'s refusal names carry it.
- A command without `--delivery` among several deliveries prints the corrected command for each.
- `lead-brief` says the assignment message is what a lane is handed, and names each owed assignment.

Scenarios:

- On the fixture the lane-brief rows already build, with the binding granting lanes push and draft pull requests and
  configuring pr-review and format: every line of the rendered brief that runs the run-delivery script carries
  ` --delivery FX-1`, and the push, open-pr, pr-review and format lines are each asserted present and carrying it; no
  line running `machine.py` does; the rows that read the brief's commands still pass with the flag in place.
- `assign_command` on a record with no ownership and a planned lane that differs gives a `lead-own --seed` prefix and a
  `lead-assign` that both carry the flag.
- A second delivery file beside the fixture's: `lane-start` from a checkout that names neither prints both corrected
  commands; with one delivery the refusal never appears.
- `lead-assign`'s message and `lane-start`'s `lane.unassigned` refusal name commands carrying the flag.

### V26-4244. Refuse a compounding decision over an unwritten friction note, and pre-fill it from the record

Lane 2, tier 1, after V26-4239. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery_compounding.py`,
`tests/test_run_delivery.py`, `tests/test_run_delivery_gaps.py`, `tests/test_run_delivery_finish.py`,
`tests/test_run_delivery_supervisor.py`, `tests/test_collab_two_machines.py`, `tests/test_run_delivery_hosted.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 16 to 18.

- `friction_prompts(c, doc) -> list[str]` builds decision 17's lines; `write_friction_stub` uses them as its default
  "What was hard", keeps the default it wrote beside the stub, and regenerates the section only when it equals that
  default.
- `friction_unwritten(stub) -> list[str]` returns the section's placeholder and prompt lines, or nothing.
- `lead_compound` writes the stub when it is missing, then refuses while `friction_unwritten` returns lines, before it
  journals.
- `lead_close` adds the note's state to what it says.
- The `lead-compound` and `lead-close` rows of `skills/run-delivery/SKILL.md` say so, and so do the close-out steps
  that tell the lead to run `lead-compound`: `orchestration-guide.md`'s close-out paragraph and closing checklist
  bullet, and `adopting.md`'s close-out paragraph.

Done when:

- `lead-compound` with the placeholder still in place is refused, naming the note and the section.
- A note reading "Nothing was hard." passes.
- A delivery with two queue stops and a refused tracker post gets a stub pre-filled with those three lines as prompts.
- `lead-close`'s result says whether the note was written.

Scenarios:

- In `tests/test_run_delivery_compounding.py`, on its fixture: the existing close row writes "Nothing was hard." under
  the section before `lead-compound`, and passes as before; an untouched stub is refused with the path, the section and
  the placeholder line, and nothing journalled; a stub with one `(to confirm)` line left is refused naming it; with no
  stub, `lead-compound` writes it and refuses.
- The same fixture's journal given two `candidate.stopped` entries and a ledger `failed` line: the stub's section holds
  three `(to confirm)` lines and the placeholder; a pass after the lead edits the section keeps the lead's text; a pass
  after the lead deletes one prompt and leaves the others keeps that prompt deleted.
- `lead-close --without-compounding` over an untouched stub closes and says "still holds its placeholder".
- Each existing caller that records a decision writes "Nothing was hard." under "What was hard" in the stub before
  `lead-compound` (writing the stub with that section if no pass has written it yet): `tests/test_run_delivery_gaps.py`,
  `tests/test_run_delivery_finish.py`, `tests/test_run_delivery_supervisor.py` (through its `decided` helper, and its
  direct call), `tests/test_collab_two_machines.py` and `tests/test_run_delivery_hosted.py`; the guide's end-to-end row
  in `tests/test_run_delivery.py` does the same before its `lead-compound`. Each then passes as before.

### V26-4327. Keep the compound-learning note on the integration branch when a lead expedites the merge

Lane 2, tier 2, after V26-4244 and V26-4214. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/compound-learning/SKILL.md`, `skills/compound-delivery-kernel/SKILL.md`, `tests/test_run_delivery.py`,
`tests/test_run_delivery_peers.py`, `tests/test_run_delivery_compounding.py`, `tests/test_compound_learning_corpus.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

Already on main, and kept: `lead-compound` and its open-work refusal, the holding `compounding` item once no work is
open, and the guide's "When the last story lands ... a note it preserves rides the integration change request and is
reviewed with it" (How it works today). This story adds only what is missing.

**Design.** Decisions 29 to 34.

- `compounding_note(decision) -> str | None`: the decision's reference when it is `required` and names a file
  (decision 30's rule), else None. Pure.
- `compounding_next(c, doc) -> str | None`: decision 29's "next:" line on a record with an integration step and no
  standing decision, else None. `lead_integrate`'s `merged` branch, `integration_review_prepare` and
  `integration_review_reduce` print it last.
- `needs_you`: the `compounding` item's text gains decision 29's clause when `record_integration()` names a target.
- `lead_integrate`'s `requested` branch: after the head check and before the journal write, decision 30's two
  refusals; after the write, decision 31's line when it applies.
- `integration_review_prepare` and its parser entry: `--note`, with decision 32's lens, scope and refusals;
  `integration_brief` takes `note` and writes the scope section for it.
- `note_review_command(c, folder) -> str`: decision 31's words, from the latest integration round, prepared or
  reduced. The next round after `<n>`: `review-prepare --round <n+1>` for `<n>` below `c.bound`, with `--grace --why
  TEXT` for `<n>` equal to `c.bound`, and none for `<n>` equal to `c.bound + 1`. After a reduced round, the next
  round; after a prepared, unreduced round whose candidate holds the note, `review-reduce --round <n>` alone; after one
  whose candidate lacks it, `review-reduce --round <n>` then the next round; where no next round exists, "no
  integration round remains for the note" and that the operator rules, naming no `review-prepare`; with no round
  prepared, `review-prepare --round 1 --note --why TEXT`. Decision 31's line, decision 32's refusal and
  `lead_compound`'s line all take it from here.
- `lead_compound`: after it journals a `required` decision on a record with an integration step, one line naming what
  comes next: "commit <note> on <base> if it isn't there yet; the change request into <target> must hold it", followed
  by "; <note_review_command> reviews it" only under decision 31's condition (no reduced integration round's candidate
  holds the note), so a lead whose integration round 1 already ran is sent to the next round, not to a refused `--note`,
  and a lead whose note a reduced round already reviewed is sent nowhere (the note named only when `compounding_note`
  gives one).
- compound-learning's Decide paragraph and the kernel's Review bullet, as decision 33 words them.
- All four written paths `WrittenOrderTests` holds together (the guide's supervised close-out, its manual close-out
  checklist, its integration recipe, and `skills/run-delivery/SKILL.md`'s "## Cleaning up") keep the pinned `ORDER`
  sentence and gain one after it: "The change request into the target waits on the decision: `lead-integrate
  requested` refuses without it, or without the note on its head. A lead who skips the integration review on a ruling
  still reviews the note, alone, with `lead-integrate review-prepare --round 1 --note --why <the ruling>`; once an
  integration round has run without the note, the next round reviews it." All four, so a lead closing by hand or
  reading run-delivery's cleaning up is told as well as one under the supervisor. Step 3 of the integration steps
  ("Merge to the default branch") says the same in its `lead-integrate requested` sentence.
- `skills/run-delivery/SKILL.md`: the `lead-integrate` row names `requested`'s two refusals and its line; the
  `lead-integrate review-prepare` row names `--note`; the `lead-compound` row names its line on an integration record.

Done when:

- `lead-integrate requested` with no compound-learning decision recorded is refused, naming the decision as the step
  before the change request and the command that records it, with nothing journalled.
- With a `required` decision naming a note path that `--head` doesn't hold as a file, it is refused naming the note,
  even when the note is committed at a later HEAD; with the note in `--head`, it records.
- A lead whose integration round 1 was prepared or reduced before the note is sent to reduce it where needed and then
  to the next round, which reviews the note, and never only to a refused `--note`; the grace round is named with
  `--grace --why`, and past the grace round the lead is told no integration round remains and the operator rules,
  never a command that can't run.
- With the integration review skipped, `lead-integrate review-prepare --round 1 --note --why TEXT` prepares one lens's
  brief on the note alone, and `review-reduce` journals the round, so a reviewed note is on the candidate.
- On a record with an integration step, the `compounding` item and `lead-integrate merged` name the decision as the
  step before the change request.
- compound-learning's follow-up path is reached only when no change request is open, and the kernel says an expedited
  merge still carries the note.

Scenarios:

- In `IntegrationStepTests` (`tests/test_run_delivery.py`), on its fixture, with a class helper that journals a
  `compounding.recorded` through the state tool, since `lead-compound` reads open work and, after V26-4244, the friction
  note: `requested` with no decision exits 2 naming "the compound-learning decision" and `lead-compound`, and the
  journal gains no `integration.requested`; with a `required` decision whose reference is
  `docs/solutions/x/note-2026-12-22.md`, absent at the merge head, it exits 2 naming that path; after a commit adding
  the note, `requested` at the new head records and says the note had no integration review, naming
  `review-prepare --round 1 --note --why`; with a `not-required`
  decision, and with a `skipped` one, it records; with a reference `V26-1 follow-up`, it records without a note check.
- The same fixture, the `--head` check: with the note committed (so it is on disk and at HEAD), `requested --head <the
  merge head before that commit>` exits 2 naming the note and journals no `integration.requested`; and a `required`
  decision whose reference is `docs/solutions/x`, a directory at `--head` after the note's commit, exits 2 naming it,
  so the check needs a file (blob), not any tree entry.
- The same fixture, the review run first: prepare and reduce integration round 1 at a candidate without the note, then
  commit the note and record a `required` decision. `requested` names `review-prepare --round 2`, and not `--note`;
  `review-prepare --round 1 --note` is refused naming `--round 2`. After round 2 is prepared and reduced, `requested`
  no longer prints the no-review line.
- The same fixture, the review prepared and not reduced: prepare integration round 1 without reducing it, then commit
  the note and record a `required` decision. `requested` names `review-reduce --round 1` and `review-prepare --round
  2`, and not `--note`; `review-prepare --round 1 --note` is refused naming the same two commands.
- The same fixture, a prepared round that holds the note: commit the note, record a `required` decision, then prepare
  integration round 1 without `--note` and leave it unreduced. `requested` names `review-reduce --round 1` and no
  `review-prepare`; after round 1 is reduced, the line is gone.
- The same fixture with `review.bound` set to 1 (through the class's `own_config`, as its grace-round row already
  does), the grace round named: reduce integration round 1, commit the note and record a `required` decision.
  `requested` names `review-prepare --round 2 --grace --why`; that command run as named, with a reason, is accepted
  and prepares round 2; after round 2 is reduced, the line is gone.
- The same fixture with `review.bound` set to 1, past the grace round: reduce integration rounds 1 and 2 (the grace
  round, with `--grace --why`) at candidates without the note, then commit the note and record a `required` decision.
  `requested` records and says no integration round remains for the note and that the operator rules; neither its
  output nor the refusal of `review-prepare --round 1 --note` names a `review-prepare --round` command to run, and
  neither names `--round 3`.
- The same fixture, with that `required` decision and the note committed: `review-prepare --round 1 --note` without
  `--why` is refused; with `--why` it writes one brief, for the first declared lens, whose scope names the note's path
  and no commit, and journals `review.started` with that lens and the reason; `review-reduce --round 1` journals one
  `review.round`; `--note` at round 2, and `--note` after a round 1 prepared without it, are refused writing nothing.
  The rows reuse the class's existing prepare and reduce steps and build no new fixture.
- `lead-integrate merged` on a record with no decision prints the "next:" line; after a decision it doesn't. The
  `compounding` item's text on that record carries the change-request clause; on
  `tests/test_run_delivery_compounding.py`'s fixture, which has no integration step, the item's text is unchanged.
- Each existing `requested` caller that records one gets a decision first through the helper and passes as before:
  `test_lead_integrate_journals_each_fact_under_the_delivery_s_key` (its five `requested` runs, one direct and two per
  stack case) and
  `tests/test_run_delivery_peers.py`'s `test_an_integration_lead_names_the_deliveries_merging_into_its_target_and_hears_once_they_settle`.
  `test_lead_integrate_refuses_what_it_cannot_record_and_journals_nothing` needs none: its head and no-integration
  refusals still come first, and it gains the no-decision case.
- In-process: `compounding_note` gives the path for `docs/solutions/a/b.md` and `skills/x/SKILL.md`, and None for
  `V26-1`, `https://example.test/a/b`, `a note in docs/solutions/a.md`, and any `not-required` or `skipped` decision.
- `tests/test_compound_learning_corpus.py`: the kernel's new sentence and compound-learning's new Decide sentences are
  pinned present; decision 33's sentence check, with its vocabulary as constants, finds nothing in any skill of the
  profiles that carry compound-learning. It refuses five mutants appended to compound-learning's text, one per trigger
  and synonym: the withdrawn sentence (exhausted bound), "When the review was skipped, the learning goes to a follow-up
  item." (skipped), "When the review bound is reached, the learning goes to a follow-up item." (reached bound), "With
  no review round remaining, the note goes to a follow-up item." (no round remaining), and a fifth for the "no ... left"
  synonym, "With no round left, it goes to a follow-up item.". It refuses one mutant appended to
  `skills/compound-delivery-kernel/SKILL.md`, asserted refused there, so the scan reads beyond compound-learning. It
  passes the new Decide sentences, and passes "At an exhausted review bound with no change request open, the learning
  goes to a follow-up item.", which only the exemption lets through. "No note lands unreviewed" stays pinned.
- `tests/test_run_delivery_compounding.py`'s `WrittenOrderTests` holds the new sentence in all four written paths
  beside `ORDER`, which stays.

### V26-3821. Move a plan preview's record to the applied release when plan-view rebuilds it

Lane 3, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery_plan_preview.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 24. `preview_writer_move(pinned, running, active) -> str | None` returns the expected digest to move
from, or None; `preview_writer_step(folder)` reads the record's `meta.writerGeneration` and `.agent-skills/active.json`,
calls it, and runs the state tool. `rebuild_preview` calls the step after taking the lock and before `build_preview`'s
record writes. The `plan-view` row of `skills/run-delivery/SKILL.md` says a preview built by an older release is moved to
the applied one.

Done when:

- A preview built under one generation is rebuilt by `plan-view` under the next applied one: its pin moves and
  `plan.updated` is journalled.
- Under a generation that is not the applied one, the rebuild is refused as before and `plan.json` is unchanged.

Scenarios:

- In-process: `preview_writer_move` moves an older pin and an unpinned record when the running generation is the
  active one; moves nothing when they match, when the running generation is the receipt's `previous`, or when the
  running generation is unidentified.
- On the fixture `tests/test_run_delivery_plan_preview.py` already builds: a built preview whose record's pin is
  rewritten to another digest is rebuilt by `plan-view` after a plan commit, says it moved the record, and holds the
  fixture generation's pin and a new `plan.updated`.
- The same fixture, with the record's pin rewritten to another digest and `.agent-skills/active.json` rewritten so the
  fixture generation appears only as its `previous` (as `tests/test_run_delivery.py` already rewrites receipts naming
  other generations): `plan-view` after a plan commit runs no `writer-upgrade`, is refused, and leaves `plan.json` and
  the pin unchanged. This row observes `preview_writer_step`'s real read of the receipt, so a step that passes the
  running generation as the active one, reads `previous` as current, or moves on a `None` from `preview_writer_move`
  fails it. (An in-process row on the step can't do this: outside an applied archive
  `delivery_state.writer_generation` returns `None`.)

### V26-3838. Add the four view rows the chapter-pages integration review deferred

Lane 3, tier 1, after V26-3821. Characterization-first. Files: `tests/delivery_views_page/`,
`tests/test_delivery_views_render.py`.

**Design.** Decision 26. Each row joins a page or a test class that already builds what it needs; a row that finds a
defect files a follow-up and pins the current behaviour.

Done when:

- A page row drives a review note's `(path:line)` through `links.files` and `fileHref` into a run summary's link.
- `render.py`'s `fixCommit` read is pinned where `candidateRef` differs from it.
- `file_links`' `./` strip and its `FILE_LINKS_MAX` cap each have a row.
- The closure verdict lift has a row at and past its 40-character bound.

Scenarios:

- In a `tests/delivery_views_page/` file that renders a run summary with a forge `fileUrl`: the note's reference is a
  link with the file address the record's `links.files` gives.
- In `tests/test_delivery_views_render.py`: a settled closure whose `fixCommit` differs from the round's `candidateRef`
  keeps its own commit; `file_links` over a note citing `./src/app/main.py:3` keys the link by the reference as written
  and resolves `src/app/main.py`; with `FILE_LINKS_MAX` patched to 2, three references give two links.
- In the run-summary page file: a resolution whose first sentence is 40 characters lifts as its verdict, and one of 41
  doesn't.

### V26-3510. Strengthen the squash-cleanup absence pin to the conditions the guide names

Lane 3, tier 1, after V26-3838. Test-first. Files: `tests/test_run_delivery.py`.

**Design.** Decision 27, in `SquashCleanupWordingTests`, as a helper over normalized text that both the guide's test and
the mutant and allowed rows call. It returns each refused sentence with the rule that refused it, so a row can assert
which rule did.

Done when:

- A sentence of `adopting.md` naming a squash and "unmerged" must name the adapter's `get` or the recorded change
  request (the single-sentence rule), and a sentence naming "unmerged" after one naming a squash must have one of the
  two name a condition (the two-sentence rule).
- Both mutants of decision 27 fail the check, the two allowed forms pass it, and the guide as it stands passes it.

Scenarios:

- In-process: the guide's text passes; each mutant appended to it fails, naming the sentence.
- The split mutant, "Cleanup handles a squashed story. It reports it unmerged.", passes the single-sentence rule on its
  own and fails only the two-sentence rule; the row asserts both, so deleting the two-sentence rule fails it.
- Each allowed form appended to the guide passes: "Cleanup reports a squashed story unmerged when the adapter has no
  `get`." and "Cleanup handles a squashed story. It reports it unmerged when the queue row has no recorded change
  request."

### V26-4329. Say in run-delivery's command reference that pr-review's gate exits 4 for a pending pipeline too

Lane 3, tier 1, after V26-3510. Added mid-delivery: A tracker item under epic 8 with no plan heading, found at setup: a one-sentence docs fix in run-delivery's command reference with its corpus pin, which this epic's docs-truth scope covers.

### V26-4273. Give test_run_delivery_peers' integration-lead row a pressure reading it controls

Lane 3, tier 1, not blocked. Added mid-delivery: V26-4327, epic 8's last story, changes test_run_delivery_peers.py, so the declared V26-4273 row isn't excused for it, and the row fails at the base every time under load (35-69 on 10 cores). Repairing the row is the only way V26-4327 lands.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-3509.** `docs/solutions/best-practices/cleanup-of-a-squash-merged-story-2026-11-14.md` holds no ticket id: it
  landed without them at `a600f0ad`, and the durable-text ticket-id check was removed as policy at `a47e3bff`.
- **V26-3820.** `tests/delivery_views_page/line-map-preview-choice.test.mjs` ("a preview drawn after a reader chose As
  approved on a delivery plan still draws as amended") pins it, since `12412734`.
- **V26-3822.** `test_what_runs_follows_what_the_repository_configures` asserts `preview.json` keeps a hosted link only
  when the publisher gave one, the no-token case included, since `12412734`.
- **V26-3823.** The same test's "invalid hosted" case, its `--stop` with no preview, and the adoption rows ("Adoption:
  with no preview folder ...") cover the three early returns, since `12412734`.
- **V26-3824.** `tests/test_run_delivery_plan_preview.py` asserts "waiting for a cut after sequence
  {pending['sequence']}" with a cut pending at adoption, since `12412734`.
- **V26-3825.** `test_what_runs_follows_what_the_repository_configures`' "slow publisher" case exits 0 with the local
  link and one "not published: publisher_unavailable" line, since `12412734`.
- **V26-3826 and V26-3827.** `skills/delivery-views/SKILL.md`'s `forges` row says the hosted page links a review note's
  file reference as the local page does when the forge names a `fileUrl`, and that a viewer deployed before refuses such
  a cut with `invalid_projection` until redeployed, since `9760cf1c`. The release that carried it has shipped.
- **V26-3829.** `unapprovedText` in `tests/delivery_views_page/line-map-plan-review.test.mjs` leaves the line's own "not
  approved by a person" out of the `/approv/` check and pins the line whole, since `9d84d82c`.
- **V26-3830.** `build_preview`'s seed carries the finish lines, and the preview test asserts "Seeded, so the line map
  finds the plan and the record agreeing on finish lines", since `303d223d`.
- **V26-3831 and V26-3832.** `8f3ba631` rewrote the hosted viewer's tests to reach each chapter through its tab, as a
  reader does, after the chapter-pages redesign, and later deliveries edited and ran `hosted.browser`
  (`02b4851f`). The lead runs `hosted.browser` once at the wave-4 base before closing them. If it fails, both stay open
  as tracked follow-ups outside this epic, with the failing run on each, and finish line 13 names them that way.

**Close as a duplicate:** V26-3835 of V26-3821 (decision 25).

**V26-4327 joins epic 8.** Filed after this plan was approved, from the 2026-12-19 ruling that learnings land with the
delivery. Move it under V26-4254, and add a comment that it joins wave 4 as lane 2's tier-2 story (decision 34). Its
Acceptance criteria stand, with one change: outcome (1)'s "the live view and lead-hints name it as the next step"
becomes "the live view's Needs you item and the integration commands name it as the next step", with a comment giving
decision 29's reason. The program plan's epic 8 row, in `docs/plans/workflow-hardening/plan.md`, lists
V26-4327 (since `a6cc04b8`).

**Acceptance criteria to add** (each from its story's "Done when" list above), with Execution Posture and Expected
Sensors from its story and Sensors:

- **V26-3821, V26-4164, V26-4165, V26-3834, V26-3838, V26-3510:** add an "## Acceptance Criteria" section. V26-3838's
  says the four open gaps only (decision 26). V26-3834's names V26-3828 as riding with it.
- **V26-4214, V26-4244, V26-4239:** rename their "Done when" or "Acceptance" section to "## Acceptance Criteria", with
  the story's list. V26-4239's drops "refuse to emit a brief" in favour of decision 20's line; V26-4244's adds
  decision 18's `lead-close` report.
- **V26-4178, V26-4179:** their criteria stand.
- **V26-4327:** rename its "Acceptance" section to "## Acceptance Criteria", with the story's "Done when" list, and add
  Execution Posture and Expected Sensors from the story and Sensors.
- **V26-3828:** a comment that it rides with V26-3834 and closes with it.

## Shared resources

- **`run_delivery.py`.** Lane 1: `PREVIEW_CRITERIA_LABELS`, new `preview_criteria`, `build_preview`'s criteria line,
  `plan_labelled_list`'s docstring, `plan_brief`, `plan_review_prepare`, new `lead_docs`, `docs_decision` and
  `DOCS_KIND`, one item in `needs_you`, one key in the needs-scope map, the parser's `lead-docs` entry and the usage
  text. Lane 2: `OUTCOME_SUMMARY`'s neighbour `outcome_summary`, `setup_outcome`, `lead_plan_headline`, new
  `held_decisions_file`, `hold_setup_decision`, `journal_held_decisions`, `journal_held_before`, `replace_record`,
  `stale_record`'s held words, the held line in `draft_delivery`, `lead_push`'s pre-record branch, `lead_brief`,
  `authority_text`, `pr_review_text`, `brief_format`, `assign_command` (its `lead-assign` and its `lead-own --seed`
  prefix), the assignment message, `Config.pick_delivery`, new `friction_prompts` and `friction_unwritten`,
  `write_friction_stub`, `lead_compound`, `lead_close`. Lane 2, tier 2 (V26-4327): `lead_integrate`'s `requested` and
  `merged` branches, `integration_review_prepare`, `integration_review_reduce`, `integration_brief`, the `lead-integrate
  review-prepare` parser entry, the `compounding` item in `needs_you`, `lead_compound`'s printed lines, and new
  `compounding_note`, `compounding_next` and `note_review_command`. Lane 3: `rebuild_preview`, new
  `preview_writer_move` and `preview_writer_step`. No function is edited by two lanes at once; `build_preview` (lane 1)
  and `rebuild_preview` (lane 3) are neighbours, and lane 1's `lead_docs` sits beside lane 2's `lead_compound`: each is
  claimed by region. `needs_you` gains lane 1's `docsResponse` item and has lane 2's `compounding` item edited, and
  `lead_compound` is edited by V26-4244 and then V26-4327; V26-4327 starts after both V26-4214 and V26-4244 merge, so it
  edits them at their merged text.
- **`skills/run-delivery/SKILL.md`.** Lane 1: the `plan-review prepare` row and a new `lead-docs` row after
  `lead-compound`'s. Lane 2: the `lead-compound`, `lead-close`, `lead-brief` and `lead-plan headline` rows, and for
  V26-4327 the `lead-integrate` and `lead-integrate review-prepare` rows, the `lead-compound` row again, and one
  sentence after `ORDER` in "## Cleaning up". Lane 3: the
  `plan-view` row. The second lane accepted re-runs `tests/test_declared_mechanics_corpus.py`.
- **`skills/orchestrate-work/references/orchestration-guide.md`.** Lane 1: the kinds table row and one docs-response
  sentence added after the close-out paragraph's "A delivery reopened after a close needs a new decision." Lane 2: the
  close-out paragraph's `lead-compound` sentence ("which refuses while a story is still open") and the closing
  checklist's compounding bullet. Each is claimed by region; whichever merges second re-runs
  `tests/test_orchestration_state.py` and `tests/test_declared_mechanics_corpus.py`. Lane 2, tier 2 (V26-4327): one
  sentence after `ORDER` in the supervised close-out, the manual close-out checklist and "Reviewing an integration base
  for the default branch", and step 3's `lead-integrate requested` sentence; it starts after both lanes' guide edits
  merge and re-runs both modules.
- **`skills/compound-learning/SKILL.md` and `tests/test_compound_learning_corpus.py`.** Lane 2, tier 2 alone
  (V26-4327). No other story of this epic edits them.
- **`skills/compound-delivery-kernel/SKILL.md`.** Lane 1 (V26-4214) edits the Review bullets, "Report the Run" and
  Handoff; lane 2, tier 2 (V26-4327) edits the compounding Review bullet after V26-4214 merges.
  `tests/test_core_boundary.py` and `tests/test_run_event_emission_corpus.py` read the page; V26-4327 re-runs them.
- **`tests/test_run_delivery_peers.py`.** Lane 2, tier 2 alone: the one `lead-integrate requested` row gains a
  decision first.
- **`skills/run-delivery/references/adopting.md`.** Lane 2 alone, in its close-out paragraph before the `lead-compound`
  example. Lane 3's V26-3510 reads the Merge strategy paragraph and edits nothing there; it re-runs
  `SquashCleanupWordingTests` if lane 2 merges first.
- **`tests/test_run_delivery.py`.** Lane 1: `RunDeliverySetupTests` (the template round trip) and the guide's
  command-exists row. Lane 2: the headline rows beside `test_lead_plan_headline_...`, the held-decision rows, the
  lane-brief rows, an `assign_command` row, a `pick_delivery` row, and the guide's end-to-end row's write of "Nothing
  was hard." before its `lead-compound`. Lane 2, tier 2: `IntegrationStepTests` (a decision helper, the `requested`
  and `--note` rows, and the existing `requested` callers). Lane 3: `SquashCleanupWordingTests`. Different classes or
  methods, no fixture helper edited by two lanes.
- **`tests/test_run_delivery_gaps.py`, `tests/test_run_delivery_finish.py`, `tests/test_run_delivery_supervisor.py`,
  `tests/test_collab_two_machines.py`, `tests/test_run_delivery_hosted.py`.** Lane 2 alone (V26-4244): each existing
  `lead-compound` caller writes "Nothing was hard." first. No other lane in this plan owns them. Epics that edit them
  before wave 4 are read at the base.
- **`tests/test_run_delivery_compounding.py`.** Lane 1: the `lead-docs` and `docsResponse` rows; lane 2: the friction
  rows and the edit to the existing close row. Lane 2's edit of the existing row lands first only if lane 2 merges
  first; whichever merges second runs the module whole. Lane 2, tier 2: the guide pin's new sentence and the
  unchanged-item row, after both.
- **`tests/test_run_delivery_plan_preview.py`.** Lane 1: a new fixture-free class; lane 3: one in-process class and one
  row in an existing fixture class.
- **`tests/test_journal_shape.py`.** Lane 1 adds `lead_docs`; lane 2 keeps `journal_held_decisions`' count.
- **`plan-work/SKILL.md` and the template.** Lane 1 alone, in story order.
- **Epics that landed before this one** (on main at `f3db06e4`).
  - Epic 4 (wave 2) moved the assignment message into `assign_stories`, written by `write_assignment`, and edited
    `lead_plan` (not `lead_plan_headline`). Lane 2 edits the message there.
  - Epic 6 (wave 2) edited `lead_init` (`backfill_assignments`) and what the friction stub shows of the tracker
    (`tracker_item` for a held create, and `tracker_left` and `tracker_words`, which keep held creates apart). Lane 2
    edits only `journal_held_decisions`, which `lead_init` calls, and `write_friction_stub`'s "What was hard" default;
    its prompt for refused posts reads the ledger's `failed` lines only, so a create epic 6 holds (outcome `held`) is
    not a refusal.
  - Epic 3 (wave 3) edited `needs_you`'s attention (`attention_needs`) and the views. Lane 1 adds one item at the end of
    `needs_you`'s list; lane 3's rows read the views as epic 3 left them.
  - Epic 5 (wave 3) edited gates and checks; nothing here.
- **Epic 7 (wave 4, beside this one).** It edits `program.py`, `program_state.py`, `program.js`, `lead_setup` for shared
  bases, `collab.py` and plan-work's "Handoff" and "Plan Format for a Program" (decision 6). Lane 2's one line in
  `draft_delivery` (the held path) and lane 1's plan-work sections are the seams; whichever epic integrates second takes
  the other's merge there. Both epics add to `journal-kinds.json`, `vectors.json`, `wait-words.json`,
  `tests/test_journal_kinds.py` and `tests/test_journal_shape.py`, each at its own keys, and the second re-runs both
  epics' journal and wait modules.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story that edits a release output refreshes digests with
  `scripts/update-provenance.py`; V26-4178 adds the template to the lock by hand first. A conflict in the lock alone is
  resolved by taking either side and running the writer.
- **No new test module, binding key or catalogue entry.** `.agents/orchestration.json` is not edited.
- **The machine.** No story binds a fixed port or a path outside its temporary folder. Page rows run under the
  page lane's Node runner.
- **Sensors that compare to the base.** `tests/test_declared_mechanics_corpus.py` and `tests/test_core_boundary.py` read
  skill pages that lanes 1, 2 and 3 edit; each is re-run at the base after another lane's skill-page story merges.

## Record shape and release

This epic changes record shapes, so wave 4 goes out as a candidate first (decision 1).

- **A journal kind:** `docs.recorded`, with the type `docsOutcome`.
- **A Needs-you kind:** `docsResponse`, with its wait words.
- **A command:** `lead-docs`.
- **A work-directory file:** `held-decisions/<key>.jsonl`. An older generation's `lead-init` reads only the old place,
  so a decision held by this release and journalled by an older one would be missed; a delivery is set up and
  initialized by one generation in practice, and the record shows the decision once the next lead command runs under
  this one.
- **The friction note's text:** prompt lines, a file not a record.
- **V26-4327 adds no kind and no field.** A note round journals `review.started` and `review.round` under the
  delivery's key as an integration round does, its one lens in `lenses` and its reason in the existing `why`. What
  changes for an adopter is a refusal: `lead-integrate requested` now needs the compound-learning decision first, and a
  required note on its head. The guide already orders the decision before the change request, so a lead following it
  does nothing new; the release notes name the refusal.
- No binding or configuration key is added. Every record addition is a new kind, so a record written before it stays
  valid: a minor version. A record holding `docs.recorded` is refused by an older generation, as any new kind is. This
  repository starts recording docs responses once the release is applied (`best-practices/set-new-binding-keys-after-their-release-is-applied-2026-11-20.md`).

## Sensors

Discovered from `AGENTS.md`, `.agents/orchestration.json` and `.agents/run-delivery.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4179:** `test_run_delivery_plan_preview.py`, `test_linear_qualification.py`, `test_declared_mechanics_corpus.py`.
- **V26-4178:** `test_run_delivery.py` (`RunDeliverySetupTests`), `test_declared_mechanics_corpus.py`,
  `test_core_boundary.py`, `test_registry.py`, `test_release_archive.py`, `test_linear_qualification.py`.
- **V26-3834:** `test_declared_mechanics_corpus.py`.
- **V26-4214:** `test_run_delivery_compounding.py`, `test_run_delivery_plan_review.py`, `test_run_delivery.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`, `test_waits.py`, `test_needs_kinds_docs.py`, `test_narrator.py`,
  `test_run_delivery_tracker.py`, `test_core_boundary.py`, `test_run_event_emission_corpus.py`,
  `test_declared_mechanics_corpus.py`, `test_orchestration_state.py`, `test_compound_learning_corpus.py`.
- **V26-4165, V26-4164, V26-4239:** `test_run_delivery.py`, `test_journal_shape.py` (V26-4164),
  `test_declared_mechanics_corpus.py`.
- **V26-4244:** `test_run_delivery_compounding.py`, `test_run_delivery_gaps.py`, `test_run_delivery_finish.py`,
  `test_run_delivery_supervisor.py` (its friction-step row and the `decided` callers), `test_collab_two_machines.py`,
  `test_run_delivery_hosted.py`, `test_run_delivery.py` (the guide's end-to-end row), `test_orchestration_state.py`,
  `test_declared_mechanics_corpus.py`.
- **V26-4327:** `test_run_delivery.py` (`IntegrationStepTests`), `test_run_delivery_peers.py`,
  `test_run_delivery_compounding.py`, `test_merge_check.py` and `test_run_delivery_mutants.py` (both run
  `lead-integrate review-prepare`), `test_compound_learning_corpus.py`, `test_knowledge_library.py`,
  `test_core_boundary.py`, `test_run_event_emission_corpus.py`, `test_orchestration_state.py`,
  `test_declared_mechanics_corpus.py`.
- **V26-3821:** `test_run_delivery_plan_preview.py`.
- **V26-3838:** `test_delivery_views_render.py`, `test_delivery_views_page.py`.
- **V26-3510:** `test_run_delivery.py` (`SquashCleanupWordingTests`).
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and `.venv/bin/python scripts/update-provenance.py
  --check`. Each lane greps `tests/` for every symbol it changes (`build_preview`, `write_friction_stub`,
  `lead_compound`, `flow_command`, `pick_delivery`, `held_decisions_path`, `setup_outcome`, `rebuild_preview`,
  `lead_integrate`, `integration_review_prepare`, `integration_brief`, `compounding_decision`, the kind and item names)
  and adds the modules that read it.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the integration
  candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised, and no test module is added.

- The label pin, `preview_criteria`, the template's heading pin, `preview_writer_move`, the squash rows and the
  friction-prompt builder are in-process and start nothing.
- The template round trip is one `lead-setup` on `RunDeliverySetupTests`' fixture; the preview pin move and its refusal
  are two `plan-view` runs on a fixture class that already builds a preview; the docs, friction and headline rows run
  commands the classes already run, on their fixtures; the existing `lead-compound` callers gain one file write each.
- V26-4327's rows run on `IntegrationStepTests`' kept fixture: its `requested` cases are a few more `lead-integrate`
  runs, its note round and its review-first, prepared-round, grace-round and past-grace rows are one to two prepares and
  reduces each, as the class's review rows already run, and its decisions are state-tool journal writes;
  `compounding_note` and the sentence check are in-process. The existing `requested` callers gain one journal write
  each.
- The four view rows join page files and render classes that already build their pages and records.
- No class is marked `run_serially`. If a full run still goes over, the story that tips it makes its own cases cheaper
  before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
   The V26-4327 amendment of 2026-12-22 is approved the same way before `lead-setup`.
2. The tracker edits above are made before `lead-setup`, and the delivery base is asked at setup.
3. The lead runs `hosted.browser` at the wave-4 base before closing V26-3831 and V26-3832; if it fails, they stay open
   as tracked follow-ups (finish line 13).
4. Wave 4's candidate, carrying this epic and epic 7, is cut, applied here, and promoted on the same commit (program
   decision 4).
5. After the release is applied, this repository records a docs response for each later delivery with `lead-docs`.
   Making the docs response hold a close is a later ruling for the operator.

## Risks

- **A docs response no one holds to.** It is flagged, not held, so a lead can close without one. The flag is on Needs
  you, in the friction note and in plan review, where a lead and the lenses read; the operator can rule later to make
  it hold.
- **Prompts that nag.** Pre-filled prompts must each be confirmed or deleted, and a delivery with many queue stops gets
  many lines. They are capped at ten per source, and deleting the section's lines and writing one sentence passes.
- **`--delivery` everywhere lengthens every brief line.** Rows that read the brief's commands by exact text change with
  it; the lane greps `tests/` for `lane-brief` and `flow_command` and updates them in the same story.
- **Moving a preview's pin.** A preview is written only by `plan-view`, and a planning record is excluded, so moving its
  pin can't let a stale lane write. A plan-view from the receipt's previous generation still refuses, as before.
- **A note read from a reference.** `compounding_note` takes a reference with a `/` and no space as a file; one that
  names a file outside the repository, or a directory, is refused by `requested` until the lead records the decision
  again with the note's path. The refusal names the reference it read, so the lead sees why.
- **Held decisions moved.** The reader takes both places for one release, so nothing held is lost across the upgrade.
- **Wave 4 shares plan-work with epic 7.** The sections are split by decision 6; a conflict there is text, and the
  second epic resolves it at integration.
