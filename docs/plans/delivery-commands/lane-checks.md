---
title: Give lanes the checks they improvise today - Plan
type: feat
date: 2026-12-08
topic: lane-checks
reviewSlug: delivery-commands-lane-checks
execution: code
status: draft
---

# Give lanes the checks they improvise today - Plan

## Goal

Three things a lane works out by hand today become part of the delivery:

- A lane formats through the delivery. Formatting is a check in the checks model, with a fix command beside it, so no
  checkout needs a git hook installed for a candidate to arrive formatted.
- A lane or a lens proves that a story's specs kill named mutants with one command, which never changes the checkout
  it is run from and leaves a record a review round can cite.
- The guide and the brief say who signs the app in for an in-app check, and that a lane never does.

This is epic 7 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4117.
Its stories are V26-3652, V26-4062 and V26-4064.

## How it works today

These facts were read from main at 16e8f879.

### Formatting (V26-3652)

- **Nothing formats or checks formatting.** `run_delivery.py` has no `format` command, and neither
  `.agents/run-delivery.json` nor `.agents/orchestration.json` has a `format` key. The binding's schema
  (`orchestration-binding/1` in `skills/orchestrate-work/references/schemas.json`) takes no unknown key.
- **The half that shipped.** The tool's own commits skip the repository's hooks: `tool_commit` runs git with
  `core.hooksPath` naming an empty folder, `run-delivery/empty-hooks` under the git common directory (V26-3654).
  `tests/test_run_delivery_tool_commits.py` pins it, and pins the config reference's sentence "A commit a lane or the
  lead makes with plain git still runs every hook".
- **The checks model the ticket waited for is on main (V26-3645, Done).**
  - A check is an entry of `selection.catalogue`, `alwaysRun` or `fallback` in the binding, with an id.
  - `selection.guards` names catalogue ids that every candidate runs. `gate` runs them first, through `gate_guards`,
    by `merge_queue.py run-checks` in a fresh prepared checkout of HEAD, and keeps their records in `gates.json`.
    `lead-push` runs them through `push_guards` and refuses to publish a base one fails. The queue's
    `select_by_lead` adds them to every lead selection, so they run there only where `selection.lead` is on.
  - `gate --skip-guards --why` and `lead-push --skip-guards --why` step off, and the reason is kept.
  - A run at a commit gives a check only `{treeSha}` and `{workRoot}` (`run_records`). A check that uses `{baseHead}`
    cannot run at `gate`, and `applies` never reuses its record (`undetermined`).
  - A failed check stops a candidate as `check_failed`, naming the check. A check may carry a `title`, shown in place
    of its id.
- **Hand-off reads the gate run.** `handoff` calls `gates_summary`, which refuses with "the recorded gate run didn't
  pass every gate" and does not say which. A failed guard makes the gate run fail, since `gate` then runs no gate.
- **Where a stop is read.** `record_needs` writes the "Needs you" line of a stopped candidate from its failed checks.
  `lane_next` gives a lane whose story stopped `gate <key>` as its next command.
- **Lane hooks.** `lane_start` makes the story's worktree and runs the prepare steps. It sets no git configuration.
  The binding's `hooks: "bypass"` covers the runner's own git and the checks it starts, never a lane's commits.
- **`doctor`** has a `gates` row (`Doctor.gates`) and, with `--run-gates`, runs the gates on the base
  (`Doctor.base_gates`). It knows nothing of formatting.
- **The adoption guide** asks adopters to list the delivery's generated files in each formatter's ignore file
  ("Formatter and hook ignores" in `skills/run-delivery/references/adopting.md`). Nothing checks that they did.

### Mutants (V26-4062)

- **No command plants a mutant.** The round brief (`skills/run-delivery/templates/round-brief.md`) permits "temporary
  probes (e.g. mutants)" only in the lens's private checkout, reverted by hand with `git checkout -- .`. The lane
  brief names "a module or mutation run" as a heavy command to start under `claim`.
- **The adversarial-testing lens's charter** is `personas/testing-policy.md`. Its finding bar is a named mutation the
  suite stays green under. It names no tool, and it ships to every profile.
- **What a mutant command can reuse.** `ready_lens_checkout` makes or resets a detached, prepared worktree and
  re-prepares it only when a dependency file changed. `remove_checkout` removes one. `run_group` and `stop_group` run
  and stop a command by its own process group. `claim` and `heavy_claim` hold machine slots around a run.
- **Records in a review folder.** `app-check` keeps one JSON file per named check under `review/<key>/app-checks/`.
  Under `noDeferrals`, `EVIDENCE_NOTE_WORDS` marks an evidence string holding "surviving mutant" as something left
  unfixed.
- **This repository's own case.** `provenance.lock.json` holds a digest of every listed output. A mutant planted in a
  listed file makes every test that builds a release fail with `release.source_validation` before its own assertion
  runs. AGENTS.md calls such a red run a failed proof. The binding declares the lock as `regenerable`, with
  `scripts/update-provenance.py` as its regenerator, and sets `PYTHONDONTWRITEBYTECODE` in its `environment`.

### Sign-in for in-app checks (V26-4064)

- **The brief's in-app section** is `skills/run-delivery/templates/lane-brief.in-app.md`. It says the port and
  "whatever sign-in the app uses" are the lease, and at step 4: "If the check reports the app wasn't ready because
  you're signed out, ask the lead; don't sign in yourself." It says nothing more.
- **orchestrate-work has no in-app section.** `skills/orchestrate-work/SKILL.md` and the guide's "Leases" section
  describe a lease as a shared resource. Neither says what the lead does when a lease carries a sign-in, or that an
  approval passed on in an agent's message is not the operator's.
- **A lane is never a subagent.** `skills/orchestrate-work/SKILL.md`, the guide, `skills/run-delivery/SKILL.md` and
  `adopting.md` all hold the ruling "never a subagent, and never the lead working in its own session", and a host that
  can't start sessions starts no lane. `tests/test_lane_ruling_corpus.py` pins it, with absence pins on "lanes as
  subagents", "lane as a subagent", "relayed by the lead" and on any other word for a lane that isn't a session.
- `MachineBriefWordingTests` in `tests/test_run_delivery.py` searches the whole of `lane-brief.md` and
  `round-brief.md` for scheduling words ("before running", "wait for", "in turn" and more) and pins the allowed finds.

## Scope

### Formatting is a guard, with a fix command (V26-3652)

- **The check.** An adopter writes its formatter's check as an ordinary catalogue check and lists it in
  `selection.guards`. It then runs wherever guards run: at `gate`, at `lead-push` and in every queue selection.
  Nothing in `merge_queue.py`, the binding's schema or the journal changes.
- **The declaration.** `.agents/run-delivery.json` gains an optional `format`:
  - `check`: the id of the binding check that is formatting.
  - `fix`: an argv with one whole `{files}` element, the formatter's write command.
  - `exclude`: optional patterns left out of `{files}`, beyond the formatter's own ignore file.
  - `ignoreFile`: optional, the formatter's ignore file, read as gitignore-style patterns by `doctor` only.
  - `laneHooks`: optional, `run` (the default) or `bypass`.
- **`format [<key>]`.** Runs `fix` in the current checkout over its changed files and prints each file it changed. It
  stages and commits nothing.
  - `{files}` is every file that differs from the merge base with the delivery's base, committed or not, and every
    untracked file git doesn't ignore.
  - Never passed: deleted files, symlinks, submodules, the installed release, the work and record folders, the
    delivery file, the plan with its lane brief and notes, and anything `exclude` matches.
  - With no file left, the fix command doesn't run. A long list is passed in several runs.
  - Where the fix program doesn't resolve, as in a checkout no prepare step ran in, it says so and names the binding's
    prepare step. It changes nothing.
- **Where a failure is said as formatting.** When the check `format.check` names is the one that failed:
  - `gate` says the head isn't formatted and names `run_delivery.py format <key>`.
  - `handoff` says the same in its refusal, in place of the bare gate line.
  - `lead-push` says it in its refusal.
  - `record_needs` adds the fix to the stopped candidate's "Needs you" line, and `lane_next` gives `format <key>`.
- **The lane brief.** With `format` declared, `lead_brief` fills a new `{{format}}` placeholder in step 2 of the
  focused lane profile with the format command. Without it the placeholder is empty, and the brief reads as now.
- **Lane hooks.** With `format.laneHooks: "bypass"`, `lane-start` sets `core.hooksPath` to the tool's empty folder in
  the lane worktree's own configuration, and says so. Run again without the setting, it removes it.
- **`doctor`** gains a `format` row. See the story for what it checks.
- **Documents.** `skills/run-delivery/references/config.md` (the key, and "The repository's git hooks"),
  `skills/run-delivery/references/adopting.md` ("Formatter and hook ignores", the worked adopter, troubleshooting) and
  the commands table and setup-check table in `skills/run-delivery/SKILL.md`.

### A mutant runner (V26-4062)

- **`mutants <key> <name> --mutants FILE [--out PATH] [--timeout S] [--no-regenerate] [--now --why T] -- ARGV`.**
  `FILE` is a JSON list of `{"file", "find", "replace"}`, each with an optional `id`. `ARGV` is the scoped check.
- It applies each mutant in a private copy of HEAD, runs `ARGV` there, restores the copy and records the outcome.
- It writes one record, `review/<key>/mutants/<name>.json`, and prints one line that cites it.
- The round brief names the command beside the sentence on temporary probes, and the review context's seed names it
  where it says "mutants tried".
- Out: generating mutants, enforcing the charter's scope rule, and any hand-off or acceptance rule about mutants.

### Who signs the app in (V26-4064)

- `skills/orchestrate-work/SKILL.md` and the guide's "Leases" section say what holds for a lease that carries a
  sign-in. `skills/run-delivery/templates/lane-brief.in-app.md` says the lane's part at step 4.
- Corpus pins hold the new text, and an absence pin holds that nothing lets a lane sign in on anyone's word.
- The lane ruling is untouched. See decision 9 and the first risk.

## Decisions recorded here

Decisions 1 to 9 are proposed, the operator's to rule on at approval. Each leaves a choice the ticket or the code
left open.

1. **Formatting is a guard, not a mechanism of its own** (proposed). The ticket's own Decisions section says to rework
   it "as a check in that model". A guard already runs at `gate`, at `lead-push` and in the queue, keeps a run record,
   is reused where `applies` allows, and is stepped off only with a recorded reason. So `format.check` and the
   queue's built-in step in the ticket's first proposal are dropped. What keeps its own surface is the fix command,
   the lane hook setting and the setup check.
2. **The declaration lives in `.agents/run-delivery.json`, not the binding** (proposed). The check itself is in the
   binding. What is left, which check is formatting and how to fix it, only `run_delivery.py` reads. The binding's
   schema and the runner then don't change. The ticket and the program plan's table both say "binding key": this is
   the one place this plan departs from their wording.
3. **The format check covers the tree, and the fix covers the change** (proposed). The ticket had both run over
   `{files}`, the files changed against the base. A check over changed files needs the base, so the tree alone doesn't
   determine it: it could not run at `gate`, and its record could never be reused. The check is therefore the
   adopter's own command over the whole tree, scoped by the formatter's ignore file. Only `fix` takes `{files}`. An
   adopter whose base is not yet formatted formats it once, or narrows the check, before declaring `format`:
   `doctor --run-gates` says so up front.
4. **No new stop reason** (proposed). The ticket asked for one, such as `format_failed`. A guard fails as
   `check_failed` naming the check, like every check. The check's own `title` and the fix line are what make it read
   as formatting. `journal-kinds.json` and the views don't change.
5. **`format.check` must be a guard, and needs `selection.lead`** (proposed). The queue adds guards only to a lead's
   selection. A binding that lets a provider select would run the format check at `gate` and never in the queue, so
   `doctor` refuses `format` there, as the binding refuses `refusalStops` without `selection.lead`.
6. **A lane's hook bypass is asked for by name** (proposed). The ticket let `hooks: "bypass"` cover lanes once
   `format` is declared. Skipping hooks skips every hook, a secret scanner's and `commit-msg` included, and a
   binding sets `hooks: "bypass"` for the runner's sake, as this repository's does. So lanes are covered only by
   `format.laneHooks: "bypass"`, and `doctor` says that every hook is skipped there.
7. **The bypass is written to the lane worktree's own configuration** (proposed). A lane commits with plain git, so a
   command-line setting can't reach it. `lane-start` turns on git's `extensions.worktreeConfig` and writes
   `core.hooksPath` for that worktree alone. The main checkout and every other worktree keep their hooks. This is the
   first git configuration the tool writes: V26-3654 passed its setting on the command line.
8. **Mutants** (proposed):
   - **The check is an argv, not a binding check id.** `run-checks` runs at a commit, and a mutant is not one. The
     argv runs in the private copy under one machine claim, with the binding's `environment` added.
   - **The copy is kept and reset**, like a lens checkout, so the prepare steps run once, not per run.
   - **The check must pass with no mutant first.** Otherwise the command refuses: a check that fails anyway would
     report every mutant killed.
   - **`find` is literal and must match exactly once.** No match, several matches, a `replace` equal to `find`, or a
     file that isn't a tracked regular file inside the checkout is "not applied", with the reason.
   - **A timeout or a failed regenerator is "not judged"**, never killed: the check gave no verdict on the mutant.
   - **Regenerators run by default** where the binding declares them, after each mutant applies and before the check.
     `--no-regenerate` steps off, and the record says so. This is how the command handles this repository: the
     lock's digests follow the mutant, so a kill is the test's own assertion and not `release.source_validation`.
   - **The round brief names the command; the charter does not.** The ticket's compounding line names the lens
     charter. `personas/testing-policy.md` names no tool and ships to profiles without run-delivery, and the brief is
     where a lens is told its commands.
9. **V26-4064 is written inside the lane ruling** (proposed). The ticket and the program plan's row describe
   "subagent lanes". The corpus holds a binding ruling that a lane is never a subagent, with absence pins on those
   very words. This plan keeps the ruling and delivers what holds for any lane: who signs in, on whose word, and what
   a lane does when signed out. Whether the ruling itself changes is the operator's, and is the first risk below.

From the program plan, binding here: epic 7 depends on epic 5, and runs in wave 4 beside epic 8.

**Assumed from epic 5 (V26-4115, `check-selection.md`, not yet written when this was).** V26-3980 lets
`handoff --blocked` name a failed gate and makes hand-off's gate refusal say which gate failed. This plan assumes:

- the refusal is still built in `gates_summary` and `handoff`, which V26-3652 edits after V26-3980 has merged;
- `--blocked` names one of the repository's gates, not a guard. A guard is stepped off at `gate`, with
  `--skip-guards --why`. If epic 5 lets `--blocked` name a guard, formatting follows that rule with none of its own.

## Out of scope

- A `format.check` argv, a queue step for formatting and a `format_failed` reason (decisions 1 and 4).
- A changed-files `{files}` for the check (decision 3).
- Hooks in the lead's checkout and the integration checkout. The tool's own commits there already skip them. A commit
  the lead makes with plain git still runs them. See Risks.
- Formatting this repository. It declares no `format`.
- The tool's own commits: delivered by V26-3654.
- Generating mutants, and a hand-off line or acceptance rule for mutant records.
- Credential handling, and any change to the lane ruling or its pins.
- The program plan's Out of scope, unchanged.

## Finish line

1. In a fixture repository that declares `format`, an unformatted head fails `gate` and is refused by `handoff`, each
   naming formatting and `format <key>`. After `format <key>` and a commit, the same story gates and hands off.
2. `lead-push` refuses to publish a commit the format check fails. The queue stops an unformatted candidate as
   `check_failed`, and "Needs you" and the lane's next command name the format command.
3. `format` never passes a deleted file, a symlink, the installed release, the delivery file, the plan, the lane
   brief or an excluded file, and runs nothing when no file is left.
4. With `format.laneHooks: "bypass"`, a commit in a lane checkout runs no hook, and a commit in the main checkout
   still runs every hook. Without it, a lane's commit runs every hook, as now.
5. A repository with no `format` behaves as before: every existing test passes unchanged, apart from the pins the
   stories list.
6. `mutants` reports two mutants, one killed and one survived, with each exit. A mutant that doesn't apply is reported
   so. In every case, an interrupted run included, the checkout it ran from is byte-identical afterwards.
7. In this repository, a mutant in a file `provenance.lock.json` lists is judged by the test's own assertion, with the
   lock refreshed in the copy and unchanged in the checkout.
8. The skill, the guide and the brief say who signs the app in, their pins pass, and every pin in
   `tests/test_lane_ruling_corpus.py` that exists today passes unchanged.
9. `scripts/validate-registry.py` and `scripts/update-provenance.py --check` pass, and the full suite passes on macOS
   with Python 3.11 inside `tests/suite-budget.json`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3652, V26-4062 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/templates/round-brief.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_format.py`, `tests/test_run_delivery_mutants.py`, `tests/test_run_delivery_tool_commits.py`, `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_round_brief_template_corpus.py`, `.agents/orchestration.json` |
| 1 | 2 | V26-4064 | `skills/orchestrate-work/SKILL.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/templates/lane-brief.in-app.md`, `tests/test_lane_ruling_corpus.py` |

V26-3652 and V26-4062 both add a command to `run_delivery.py`'s `main` and a row to the commands table, so they run
in turn in lane 1. V26-4064 edits three documents and one corpus test that lane 1 never opens, and runs beside them.
`tests/test_run_delivery_format.py` and `tests/test_run_delivery_mutants.py` are new.

## Stories

### V26-3652. Make formatting something the delivery does, not a git hook each checkout must have installed

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/references/adopting.md`, `skills/run-delivery/templates/lane-brief.md`,
`tests/test_run_delivery.py`, `tests/test_run_delivery_format.py`, `tests/test_run_delivery_tool_commits.py`,
`tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_supervisor.py` and `.agents/orchestration.json`.

**Design.** Decisions 1 to 7. The rest:

- **Reading `format`.** The configuration refuses a `format` with an unknown member, a `fix` without exactly one
  whole `{files}` element, or a `laneHooks` other than `run` or `bypass`. The refusal is a configuration conflict,
  shown by every command as conflicts are today.
- **The `doctor` row, `format`.** Skipped when the repository declares none. Otherwise `wrong`, each with its fix,
  when:
  - `check` names no binding check, or one that isn't in `selection.guards`;
  - `selection.lead` is off;
  - the check uses a placeholder a run at a commit has no value for;
  - `fix`'s program doesn't resolve, with an untracked relative program counting as made by the prepare steps, as the
    `gates` row counts it.

  It reports as `warn`:
  - each generated path that `ignoreFile` leaves unexcluded: the delivery files folder, the plan's lane brief and the
    installed release;
  - that every hook is skipped in lane checkouts, when `laneHooks` is `bypass`.

  With no `ignoreFile`, the line names those paths and says nothing checked them. With `--run-gates`, the format
  check runs on the base beside the gates, and a failure says the base isn't formatted and that every candidate would
  stop.
- **The wording.** One helper says the formatting line and its fix, so `gate`, `handoff`, `lead-push`,
  `record_needs` and `lane_next` say the same words. `handoff` reads the failure from the guards' records `gate` kept
  in `gates.json` at the handed head. A gate run with the guards skipped is not a formatting failure: the hand-off
  shows the skip and its reason, as for any guard.
- **Lane hooks.** `lane-start` sets the worktree's `core.hooksPath` on every run, so a lane checkout made before the
  setting gets it on the next `lane-start`, and loses it when the setting goes. It prints what it set or removed. It
  touches no other checkout's configuration.

**Acceptance criteria.** As in "Tracker changes before setup".

**Test scenarios.**

- **The file list** (`tests/test_run_delivery_format.py`, small git repositories through `tests/quiet_git.py`):
  - an added, a modified, a renamed and an untracked file are passed;
  - a deleted file, a symlink, a git-ignored file, a file under the installed release, the delivery file, the plan,
    its lane brief and a file `exclude` matches are not;
  - a path with a space or a quote is passed as one argument;
  - no file left: the fix program is never started;
  - a list too long for one command line is passed in several runs, each file once.
- **The fix:** it prints exactly the files whose bytes changed, and stages nothing. A failing fix program exits
  non-zero with its output. An unresolvable one names the prepare step and changes nothing.
- **At `gate` and hand-off** (the guard fixture of
  `LiveLeadChangesTests.test_guards_run_where_a_change_is_checked_and_the_lead_sees_what_applies`):
  - an unformatted head: `gate` fails naming formatting and the fix, and `handoff` refuses with the same words;
  - after the fix and a commit, both pass, and the hand-off's lines read as today;
  - another guard failing while the format check passes: neither says formatting;
  - `gate --skip-guards --why`: the hand-off goes through and shows the reason.
- **At `lead-push`:** a commit the format check fails is not published, and the refusal names formatting.
- **In the queue:** a stopped candidate whose failed check is the format check reads "formatting" with the fix in
  "Needs you" (`tests/test_run_delivery_supervisor.py`), and `lane_next` gives `format <key>`
  (`tests/test_run_delivery_hooks.py`). One stopped on another check reads as today.
- **Lane hooks** (`LaneStartAndReadinessTests`, with a failing hook in the fixture repository):
  - `laneHooks: "bypass"`: a plain `git commit` in the lane checkout succeeds, and one in the main checkout fails on
    the hook;
  - no `laneHooks`: the lane's commit fails on the hook;
  - the setting removed and `lane-start` run again: the lane's commit fails on the hook again;
  - the case clears git configuration passed through the environment first, as
    `docs/solutions/test-failures/a-test-that-reads-git-configuration-sees-the-queues-own-2026-11-19.md` says.
- **`doctor`** (`RunDeliveryDoctorTests`): one case for each `wrong` and each `warn` above, and a clean `ok`.
- **No `format`:** the rendered lane brief is byte-identical to today's, and `lane-start` writes no configuration.

**Pins that move.**

- `ToolCommitCorpusTests.test_the_config_reference_says_which_commits_skip_which_hooks`: the sentence on plain-git
  commits gains the lane bypass. The pin moves with it, and keeps the sentence for the lead.
- `RunDeliveryAdoptionGuideTests`: the guide's example files are checked, so an example `format` and the changed
  "Formatter and hook ignores" block move with their checks. `test_every_command_the_guide_names_exists` passes once
  the command exists.
- `MachineBriefWordingTests.test_no_brief_sets_a_rule_about_when_to_run_what` searches the whole lane brief. The
  format sentence is filled in by `lead_brief`, not written in the template, and uses none of its words.
- The setup-check table and the commands table in `skills/run-delivery/SKILL.md` gain a row each.
- `.agents/orchestration.json` gains the catalogue entry `tests.test_run_delivery_format`, which
  `StandingBinding.test_every_test_module_is_catalogued` requires.

### V26-4062. Give lanes a mutant runner to prove a story's specs kill named mutants

Lane 1, tier 1, after V26-3652. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/round-brief.md`, `tests/test_run_delivery_mutants.py`,
`tests/test_round_brief_template_corpus.py`, `tests/test_run_delivery.py` and `.agents/orchestration.json`.

**Design.** Decision 8. The rest:

- **The checkout it runs from is never written.** The command refuses uncommitted or untracked files, as
  `review-prepare` does, since a mutant applies to HEAD. Everything it writes is under the work folder: the copy and
  the record.
- **The copy.** One detached worktree a story, under the work folder, made and reset as `ready_lens_checkout` does:
  forced to HEAD, untracked files cleaned, prepared again only when a dependency file changed. A lock beside it lets
  one run use it at a time, and a second run names the holder's pid and stops.
- **Each mutant.** Apply. Run the binding's regenerators. Run the check, bounded by `--timeout`. Restore every tracked
  file and clean untracked ones. Then check that the copy is clean and at HEAD's tree before the next mutant. A copy
  that isn't is made afresh.
- **Outcomes.** `killed` (the check exited non-zero), `survived` (it exited 0), `not applied` and `not judged`, the
  last two with a reason. Every judged mutant carries the check's exit and seconds.
- **The record.** `{schemaVersion, key, name, head, tree, check, regenerated, finished, interrupted, baseline,
  mutants, counts}`, rewritten whole after each mutant, so a killed process leaves a record that claims only what ran
  and says `finished: false`. `--out` puts it elsewhere: a lens writes it beside its result path.
- **The citation.** The last line printed names the record, its sha256 and the counts, in the words killed, survived,
  not applied and not judged. It never holds "surviving mutant", so a clean run cited under `noDeferrals` marks
  nothing as left unfixed.
- **Exit.** 0 when every mutant was killed. 1 when any survived, did not apply or was not judged. 130 when
  interrupted.
- **Interruption.** On SIGINT or SIGTERM the command stops the check's process group by the pid it recorded, resets
  the copy, writes the record with `interrupted: true` and the unrun mutants as not judged, and exits 130. After a
  kill it can't catch, the next run's reset discards any half-applied mutant.
- **This repository.** Its `mutants` runs refresh `provenance.lock.json` in the copy through the binding's
  regenerator, and run the check with `PYTHONDONTWRITEBYTECODE` from the binding's `environment`, so the kept copy
  never gathers bytecode under `skills/` that would fail a later release build there.

**Acceptance criteria.** As in "Tracker changes before setup".

**Test scenarios** (`tests/test_run_delivery_mutants.py`, on the delivery fixture `tests/test_run_delivery.py`
already builds, with a check that is one short Python command):

- two mutants, one killed and one survived: both reported with the check's exit, exit 1, and the checkout's HEAD,
  index, tracked and untracked files byte-identical;
- every mutant killed: exit 0;
- a `find` that is missing, one that matches twice, a `replace` equal to `find`, a file outside the checkout and a
  symlink: each not applied with its reason, none counted as killed, and the check not run for it;
- the check failing with no mutant: refused, and no mutant is judged;
- a check that outlasts `--timeout`: not judged, and its processes are gone;
- a check that writes a file and edits a tracked one: the next mutant starts from a clean copy;
- regenerators: a mutant in a file a fixture lock lists is killed by the test's own assertion with them, and is shown
  as a false kill by the validation error under `--no-regenerate`, with the record saying which ran;
- a failing regenerator: not judged;
- interrupted by SIGINT during a check: exit 130, the check's process gone, the copy clean, the record unfinished,
  and the checkout byte-identical;
- a copy left with a half-applied mutant, as after a kill: the next run resets it and judges correctly;
- a second run while one holds the copy: refused, naming the holder;
- uncommitted changes in the checkout: refused before anything is made;
- the citation line holds none of `EVIDENCE_NOTE_WORDS`, and its sha256 is the record's.

**Pins that move.**

- `tests/test_round_brief_template_corpus.py` pins the brief's sentence on temporary probes. The sentence stays, the
  new one follows it, and a pin is added for it. `MachineBriefWordingTests` searches the whole round brief, so the new
  sentence uses none of its scheduling words.
- The review context's seed text ("mutants tried") in `seed_context` gains the command's name: any test in
  `tests/test_run_delivery.py` that compares that text moves with it.
- The commands table in `skills/run-delivery/SKILL.md` gains a row.
- `.agents/orchestration.json` gains the catalogue entry `tests.test_run_delivery_mutants`.

### V26-4064. Say how subagent lanes run in-app checks that need a sign-in

Lane 2, tier 1, not blocked. Sensor-only. Files: `skills/orchestrate-work/SKILL.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/templates/lane-brief.in-app.md` and
`tests/test_lane_ruling_corpus.py`.

The heading keeps the tracker's title. Decision 9 says what is delivered under it, and the tracker edit below retitles
the item.

**Design.** No behaviour changes. The three documents gain these facts, each in its own words:

- A lane never signs the app in and never enters a credential.
- An approval that reaches a lane in another agent's message, the lead's included, is not the operator's word, and
  refusing it is right.
- The sign-in belongs to the in-app lease, with the port. The lead, who hears the operator directly, signs the shared
  browser in once, or the operator does. It holds for every checkout served on the lease's port.
- A lane whose check reports it signed out sets its focus to blocked on the lead, says what it needs, and runs the
  check again once the lead answers.

The skill and the guide say it under "Leases", for any lease that carries a sign-in. The brief says the lane's part
at step 4 of its in-app section, in place of the one sentence there now.

**Acceptance criteria.** As in "Tracker changes before setup".

**Test scenarios** (new cases in `tests/test_lane_ruling_corpus.py`, which already reads the skill and the guide and
runs whenever a skill's page changes):

- presence pins on each fact above, in the skill, the guide and the brief template, read whitespace-normalized;
- an absence pin, by meaning: in those three documents and in `skills/run-delivery/templates/lane-brief.md`,
  `skills/run-delivery/SKILL.md` and `skills/run-delivery/references/adopting.md`, no sentence that names a sign-in, a
  password or a credential lets a lane act (may, can, once, when, with the lead's approval, and their synonyms);
- the absence search is shown not to be vacuous by planted sentences, as `test_the_scheduling_search_is_not_vacuous`
  does for its own;
- every pin the module holds today passes unchanged.

Each pin is proved red once by changing the pinned text and refreshing that file's digest together, as AGENTS.md
says, so the build succeeds and the pin's own assertion fails. A red run carrying `release.source_validation` is not
a proof.

## Tracker changes before setup

`lead-setup` takes each story's criteria from its item's Acceptance Criteria section, and epic 2 makes setup stop on
an item without the template's sections.

**V26-3652.**

The body has Decisions, Problem, Proposal and Acceptance. Replace it with the template's sections:

- **Summary:** the Problem text, cut to one paragraph, then: formatting becomes a guard in the checks model, with a
  fix command, an optional hook bypass for lanes and a setup check.
- **Scope:** this plan's Scope for the story, with its out-of-scope lines: no `format.check` argv, no queue step, no
  new stop reason, the tool's own commits (V26-3654).
- **Acceptance Criteria:** in full:

  1. `.agents/run-delivery.json` can declare `format`: `check`, the id of a binding check; `fix`, an argv over
     `{files}`; and optionally `exclude`, `ignoreFile` and `laneHooks`. `doctor` reports as wrong a `check` that is
     not one of the binding's `selection.guards`, a binding without `selection.lead`, a check a run at a commit can't
     run, and a `fix` program that doesn't resolve.
  2. `run_delivery.py format [<key>]` runs `fix` over the checkout's changed files and prints the files it changed.
     Deleted files, symlinks, the installed release, the work and record folders, the delivery file, the plan and
     its lane brief, and files `exclude` matches are never passed. With no file left, the fix command does not run.
  3. `gate` fails an unformatted head and `handoff` refuses it, each saying the head isn't formatted and naming
     `run_delivery.py format <key>`. A formatted head gates and hands off as today. Another guard's failure never
     reads as formatting.
  4. `lead-push` refuses to publish a commit the format check fails, with the same words.
  5. The merge queue stops an unformatted candidate as `check_failed`, naming the format check. "Needs you" and the
     lane's next command name the format command. A formatted candidate passes.
  6. With `format` declared, the lane brief names the format command. With `format.laneHooks: "bypass"`, a commit in
     a lane checkout runs no repository hook, and a commit in the main checkout runs every hook. Without it, a
     lane's commit runs every hook.
  7. `doctor` warns for each generated file `ignoreFile` leaves unexcluded, and that every hook is skipped in lane
     checkouts under the bypass. With `--run-gates` it runs the format check on the base.
  8. A repository with no `format` behaves exactly as before.
  9. The config reference and the adoption guide describe the key, the command, the bypass and the ignore file.
- **Test Scenarios:** this plan's list for the story.
- **Execution Posture:** `test-first`.
- **Expected Sensors:** the run-delivery tests named in Sensors below; the full suite per AGENTS.md before release.
- **Compounding Opportunity:** a solution note if the worktree configuration or the guard wording teaches something
  reusable.
- **Dependencies:** V26-3645 (Done). V26-3980, in epic V26-4115, lands first: both change hand-off's gate refusal.

Keep the Decisions section's two rulings above Summary as a dated note, with a line that the rework is this plan.

**V26-4062.**

Replace Acceptance Criteria, and add two test scenarios. The other sections stand.

- **Acceptance Criteria:**

  1. `run_delivery.py mutants` applies each listed mutant in a private copy of HEAD, runs the given check there, and
     restores the copy before the next. The checkout it is run from is byte-identical after any run, finished or
     interrupted: HEAD, index, tracked and untracked files.
  2. The check runs once with no mutant first. Unless it passes, the command refuses and judges nothing.
  3. The record names each judged mutant as killed or survived, with the check's exit.
  4. A mutant that doesn't apply (no match, several matches, no change, or a file that isn't a tracked regular file
     in the checkout) is reported as not applied with its reason, and never counted as killed. A check that timed out
     or a regenerator that failed is reported as not judged, and never counted as killed.
  5. Where the binding declares regenerators, they run after each mutant applies and before the check, unless
     `--no-regenerate`, which the record states.
  6. Interrupted, the command stops the check's processes, restores the copy and leaves a record marked unfinished.
     A copy left half-applied by a killed run is reset before the next run judges anything.
  7. The command prints one line citing the record by path and sha256, and exits 0 only when every mutant was killed.
     The round brief names the command.
- **Test Scenarios:** add "The check fails with no mutant: refused" and "A mutant in a generated-digest file: judged
  by the test's assertion with regenerators, a false kill without".
- **Compounding Opportunity:** change "Point the adversarial-testing lens charter at the command" to "Point the lens
  round brief at the command" (decision 8).

**V26-4064.**

Subject to decision 9. If the operator instead amends the lane ruling, these edits are replaced.

- **Title:** "Say who signs the app in for an in-app check, and that a lane never does".
- **Summary:** keep the account of SHFT-7691, and add that it ran its lanes as subagents against the standing
  ruling, which this item does not change.
- **Scope:** replace items 1 and 2 with: orchestrate-work's skill and guide, under Leases, and the lane brief's in-app
  section say that a lane never signs in or enters a credential, that an approval passed on by another agent is not
  the operator's, that the lead or the operator signs the shared browser in once under the lease, and what a
  signed-out lane does. Keep item 3. Add: out of scope, the lane ruling.
- **Acceptance Criteria:**

  1. The skill, the guide and the brief each say, in their own words: a lane never signs the app in or enters a
     credential; an approval that reaches it in another agent's message, the lead's included, is not the operator's;
     the sign-in belongs to the in-app lease and is made once by the lead or the operator; a lane whose check finds
     the app signed out reports blocked to the lead and runs the check again once answered. Corpus tests pin each.
  2. Nothing in them, or in run-delivery's skill, guide or lane brief, lets a lane sign in or enter a credential on
     anyone's word. An absence pin holds it, and planted sentences show the pin can fail.
  3. Every pin `tests/test_lane_ruling_corpus.py` holds today passes unchanged.
- **Expected Sensors:** `tests/test_lane_ruling_corpus.py`; the full suite per AGENTS.md before release.

## Shared resources

- **`run_delivery.py`.** Only lane 1 edits it, one story at a time. Epic 8 runs in the same wave and edits
  `lead_close`, `lead_cleanup`, `lead_wait` and `lead_may_stop`. This epic's only edit near them is `record_needs`.
  Whichever epic integrates second takes the other's merge at its integration step, as the program plan says.
- **`gates_summary` and `handoff`.** Epic 5's V26-3980 changes them first. V26-3652 is written on its merged text.
- **`skills/run-delivery/SKILL.md`, `config.md` and `adopting.md`.** Lane 1's. Lane 2's absence pin reads them and
  changes nothing in them. A sentence it finds there goes to the lead.
- **`.agents/orchestration.json`.** Lane 1's, for its two catalogue entries. Lane 2 adds no test module.
- **`provenance.lock.json`.** Both lanes refresh it through `.venv/bin/python scripts/update-provenance.py`, each for
  its own outputs. The queue lands one story at a time. On a conflict confined to the lock, take either side and run
  the writer, then validate the registry.
- **`catalog.json` and `profiles/`.** A story updates its skill's entry and selected profiles where the entry's own
  words change. No story here adds a capability, a dependency or a file the lock doesn't list, so none is expected.
- **Processes.** The mutants cases start one short check at a time and stop it by its recorded pid, never by pattern.
  No test binds a port.
- **The machine.** Gate, check and suite runs claim slots through `gate`, `check` and `lead-suite`.

## Record shape and release

- **No journal kind, no field of the delivery record, no delivery-file field and no binding key** is added or
  changed. `journal-kinds.json` and `schemas.json` are untouched.
- **Added, outside the record:**
  - an optional `format` key in `.agents/run-delivery.json`. A release without it ignores the key;
  - a file a run, `review/<key>/mutants/<name>.json`, in the story's review folder, read by people and lenses only;
  - under `format.laneHooks: "bypass"` only, git's `extensions.worktreeConfig` in the repository and `core.hooksPath`
    in a lane worktree's own configuration.
- **Release.** Additive: a minor version. On its own account this epic needs no candidate. It goes out in wave 4's
  release, which is a candidate first because epic 8 changes the archive.
- If the operator rules against decision 2 and puts `format` in the binding, `orchestration-binding/1` gains a key,
  an older runner refuses a binding that holds it, and this epic then goes out as a candidate first.

## Sensors

- **V26-3652:** `.venv/bin/python scripts/run-tests.py --workers 4 -p test_run_delivery_format.py`, and the same for
  `test_run_delivery.py`, `test_run_delivery_tool_commits.py`, `test_run_delivery_hooks.py` and
  `test_run_delivery_supervisor.py`. In the delivery: `check <key>` with the catalogue ids `tests.test_run_delivery`,
  `tests.test_run_delivery_format`, `tests.test_run_delivery_tool_commits`, `tests.test_run_delivery_hooks` and
  `tests.test_run_delivery_supervisor`.
- **V26-4062:** `.venv/bin/python scripts/run-tests.py --workers 4 -p test_run_delivery_mutants.py`, and the same for
  `test_round_brief_template_corpus.py` and `test_run_delivery.py`.
- **V26-4064:** `.venv/bin/python scripts/run-tests.py --workers 4 -p test_lane_ruling_corpus.py`, and the corpus
  checks the binding's reader for `skills/**/*.md` brings.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, and the lane gates of `.agents/run-delivery.json` (`validate-registry`, `provenance`, `catalogue`), after
  the guards `tests.test_linear_qualification` and `tests.test_registry`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11.
- **Inside the budget.** No number in `tests/suite-budget.json` moves.
  - The format cases at `gate`, hand-off, `lead-push`, `lane-start` and `doctor` join classes that already build
    their fixture. The file-list cases use small git repositories and start no release build.
  - The mutants cases share the delivery fixture and installed release `tests/test_run_delivery.py` builds once, and
    their check is one short Python command. Only the interruption case waits on a real process: its class is marked
    `run_quietly`, never `run_serially`.
  - V26-4064 adds text reads to a module that takes well under a second.
  - If the run still goes over, the lane makes its own cases cheaper in the same change.

## Approval handoffs

1. The operator rules on decisions 1 to 9, and on the first risk, when approving this plan.
2. The tracker edits above are made before `lead-setup`, by the lead, once the plan is approved.
3. Epic 5 (V26-4115) is on main before this delivery is set up.
4. The wave's release, its candidate and its promotion are the operator's, as the program plan says.

## Risks

- **Open question: V26-4064 against the lane ruling.** The item and the program plan's row for this epic say
  "subagent lane". The corpus says a lane is never a subagent, and that a host which can't start sessions starts no
  lane, with pins and absence pins in `tests/test_lane_ruling_corpus.py`. This plan can't describe a subagent lane
  without withdrawing that ruling, which only the operator can do. Decision 9 delivers the part that holds under it.
  If the operator wants the SHFT-7691 pattern written down (the lead serving each lane's checkout on the shared port,
  a lane ending its run with `NEEDS: dev server` and being resumed), that is a change to the ruling in four documents
  and the catalog, with its pins, and needs its own decision and a re-plan of this story.
- **Open question: the lead's checkout.** The item's problem names the lead's checkout first, since it never installs
  dependencies. Its proposal covers lane checkouts only, which do. After this epic the tool's own commits there skip
  hooks and `lead-push` catches an unformatted commit, but a plain `git commit` by the lead still runs a hook that may
  fail. Extending `laneHooks` to the lead's checkout would skip a secret scanner on the lead's commits too. Not
  planned here.
- **An unformatted base** (decision 3). An adopter that formats only staged files may have a base its whole-tree check
  fails. Every candidate would then stop. `doctor --run-gates` says so before a delivery starts, but the adopter has
  to format its base once, in a commit of its own.
- **Writing git configuration** (decision 7). `extensions.worktreeConfig` is read by git 2.20 and newer, and `doctor`
  already requires 2.31. Another tool that reads the repository with an older git library may refuse it. It is
  written only under `laneHooks: "bypass"`, and `doctor` says so.
- **Skipping every hook** (decision 6). A lane under the bypass commits past a secret scanner. The setting is by name
  and `doctor` warns, but the adopter carries the risk.
- **A false kill.** A mutant can still be killed for a reason that isn't the assertion, such as a syntax error or an
  import that fails. The command reports the exit, not the reason. The lens still reads the output before citing a
  kill. Regenerators close the one such case this repository is known to have.
- **Epic 5's text is assumed.** `check-selection.md` was not written when this plan was. If V26-3980 moves the gate
  refusal out of `gates_summary`, or lets `--blocked` name a guard, V26-3652's wording follows it, and this plan's
  assumption is corrected at its review.
- **Pinned brief wording.** Both briefs are searched whole for scheduling words. A new sentence that says "before
  running" or "in turn" fails `MachineBriefWordingTests`. The stories' sentences avoid them.
