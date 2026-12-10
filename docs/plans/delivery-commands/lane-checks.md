---
title: Give lanes the checks they improvise today - Plan
type: feat
date: 2026-12-08
topic: lane-checks
reviewSlug: delivery-commands-lane-checks
execution: code
status: approved
approved: 2026-12-10
---

# Give lanes the checks they improvise today - Plan

## Goal

Three things a lane works out by hand today become part of the delivery:

- A lane formats through the delivery. Formatting is a check in the checks model, with a fix command beside it, so no
  checkout needs a git hook installed for a candidate to arrive formatted.
- A lane or a lens proves that a story's specs kill named mutants with one command, which never changes the checkout
  it is run from and leaves a record a review round can cite.
- A host that cannot start or message sessions runs its lanes as subagents of the lead, and the skill, the guide and
  the brief say so: what such a lane gives up, how each loss is covered, and how it runs an in-app check that needs a
  sign-in. The operator ruled this on 2026-12-08, and it amends the standing lane ruling.

This is epic 7 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4117.
Its stories are V26-3652, V26-4062 and V26-4064.

## How it works today

These facts were read from main at e7ab22a3. The plan was first written against 16e8f879. Since then epic 1 (setup
start, V26-4111), epic 5 (check selection, V26-4115), operator messaging (V26-4119) and epic 4 (review rounds,
V26-4114) have merged. Where one of them moved what this plan relies on, the bullet says so.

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
    `lead-push` runs them through `push_guards` and refuses to publish a base one fails: "the guard(s) <ids> didn't
    pass at <head>, so nothing was published; fix the base, or publish with --skip-guards --why <reason>". The
    queue's `select_by_lead` adds them to every lead selection, so they run there only where `selection.lead` is on.
  - `gate --skip-guards --why` and `lead-push --skip-guards --why` step off, and the reason is kept.
  - A run at a commit gives a check only `{treeSha}` and `{workRoot}` (`run_records`). A check that uses `{baseHead}`
    cannot run at `gate`, and `applies` never reuses its record (`undetermined`).
  - A failed check stops a candidate as `check_failed`, naming the check. A check may carry a `title`, shown in place
    of its id.
- **Hand-off reads the gate run, and names a failed guard (epic 5's V26-3980 moved this).** `handoff` calls
  `gates_summary`, and so do `lead-accept` (`accept_named`) and `open-pr`'s review move. A failed guard makes the gate
  run fail, since `gate` then runs no gate, `--keep-going` or not. `gates_summary` reads the guards' records from
  `gates.json` and refuses naming them: "the guard(s) <ids> didn't pass at <head>, so no gate ran: fix them and run
  the gates again". `handoff --blocked gate:<id>=<reason>` now hands off with a failed gate after a
  `gate --keep-going` run, but never a guard: "a guard can't be blocked; it must pass". `guard_lines` shows each
  guard's record, or its recorded skip and reason, at `review-prepare`, `handoff` and `lead-accept`.
  `BlockedGateTests` in `tests/test_run_delivery.py` drives `gates_summary` on a written `gates.json`, with no
  repository.
- **Where a stop is read.** `record_needs` writes the "Needs you" item of a stopped candidate, its `detail` built from
  its failed checks, each by its `title` or id. The item's words come from `wait-words.json`'s `needsYou` templates:
  "<key> was stopped", with `[{detail}]` as its why, so a line added to `detail` needs no change there.
  `lane_next` gives a lane whose story stopped `gate <key>` as its next command.
- **The lane brief, since epic 5.** Step 2 of "The focused lane profile" runs `gate <key>`, and says to run
  `gate <key> --keep-going` and hand off blocked on a gate the story can't fix. The Repository section has the lane
  run `check <key> --proposed` before its first review round.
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
- **What a mutant command can reuse.** `ready_lens_checkout(checkout, candidate, setup=())` makes or resets a
  detached, prepared worktree and re-prepares it only when a dependency file changed. Since epic 5 it also runs each
  `setup` entry (a proposed check's root prerequisite) through `run_setup`, with the binding's `environment`, and
  stamps which ran. `remove_checkout` removes one. `clean_head` refuses uncommitted or untracked files, as
  `review-prepare` does. `run_group` and `stop_group` run and stop a command by its own process group. `claim` and
  `heavy_claim` hold machine slots around a run.
- **The review context.** `seed_context` seeds "Evidence so far" with a to-do naming "mutants tried". No test
  compares that text today.
- **Records in a review folder.** `app-check` keeps one JSON file per named check under `review/<key>/app-checks/`.
  Under `noDeferrals`, `EVIDENCE_NOTE_WORDS` marks an evidence string holding "surviving mutant" as something left
  unfixed.
- **This repository's own case.** `provenance.lock.json` holds a digest of every listed output. A mutant planted in a
  listed file makes every test that builds a release fail with `release.source_validation` before its own assertion
  runs. AGENTS.md calls such a red run a failed proof, and says to mutate the text and refresh that file's digest
  together, then restore both. The binding declares the lock as `regenerable`, with
  `.venv/bin/python -B scripts/update-provenance.py` as its regenerator, and sets `PYTHONDONTWRITEBYTECODE` in its
  `environment`.
- **The practice.** In the review rounds delivery (V26-4114), lanes proved by hand that their tests kill named
  mutants, and noted the missing helper as a workflow gap (gap 98 of that delivery's record). Each such proof has to
  keep the lock's digests in step with the mutant by hand and put both back afterwards.

### Subagent lanes and sign-in (V26-4064)

- **The written ruling.** A lane is "a session of its own, always: never a subagent, and never the lead working in
  its own session", and on a host that cannot start or message sessions "no lane starts": the lead journals
  `blocker.recorded` and brings it to the operator, who may choose `$execute-work` one ticket at a time. It is stated
  in six places:
  - `skills/orchestrate-work/SKILL.md`: the Lane role, the operator list under "Lead authority", and "Coordinating
    lanes";
  - `skills/orchestrate-work/references/orchestration-guide.md`: the operator list, the head of "Coordination
    protocol", "Messages", and "Without a session capability";
  - `skills/run-delivery/SKILL.md`: "Running lanes" and "Host behaviour";
  - `skills/run-delivery/references/adopting.md`: "9. Host notes" and "10. Operating rules";
  - `catalog.json`: one `degradedBehavior` sentence of `orchestrate-work`. No profile file repeats it.

  None of the six changed between 16e8f879 and e7ab22a3.
- **Its pins.** `tests/test_lane_ruling_corpus.py` holds `RULING`, `STOP`, `OPERATOR_CHOICE`, `LENSES`,
  `HOST_BLOCKER`, `OLD_FALLBACK`, `OTHER_WORDS` and `RUN_DELIVERY_STOP`. `tests/test_run_delivery.py` pins the
  operating rule's heading, "Lanes are sessions of their own."
- **The practice.** The ruling was already in v4.6.0, the release ESHYFT's SHFT-7691 ran. That delivery ran over
  Remote Control, which cannot start sessions, with its lanes as subagents: against the written text, and by the
  operator's choice. This program's own deliveries also ran over Remote Control, where the operator can't approve a
  session start, and ran every lane as its own session: the lead started each one up front, idle, and later
  messaged it its `lead-assign` output. `skills/run-delivery/SKILL.md`'s "Running lanes" already says to work that
  way: every lane starts up front in the turn that starts the delivery, a blocked lane stays idle until the lead
  messages it its story, and "Some hosts let the lead start a session only in a turn the operator began". So Remote
  Control limits when a session can start. It does not stop session lanes that were started up front.
- **The operator's word, since operator messaging (V26-4119).** `skills/orchestrate-work/SKILL.md`, under "Lead
  authority", says a question to the operator is journalled as `question.asked` and its answer as
  `question.answered`. A `message.received` is the operator's word only when its sender is on the messaging roster,
  and it reaches the lead. "No agent posts to or reads a messaging channel itself". Lanes escalate only to the lead.
- **What the documents assume of a lane session**, which a subagent lane doesn't have:
  - an operator who can "open, watch and steer each lane, and stop it on its own" (`skills/run-delivery/SKILL.md`);
  - messages from the lead while it works: one consolidated message a milestone, a retitle at assignment, a later
    story sent "to that lane's session, never as a new session";
  - a session id of its own. `lane_start` calls `record_session`, which writes the host's session id to the record's
    `sessions.json` as the story's lane, one entry an id, replacing what was there. `lead-init`, `lead-run --resume`
    and `lead-wait` record the lead's under the same key. `seat_of` seats a recorded lane first. So a `lane-start`
    run by a subagent that shares the lead's id would replace the lead's entry: `lead.may-stop` would then allow the
    lead's stop, and `delivery.orient` would tell the lead it is a lane. The config reference's "Host hooks"
    (`skills/run-delivery/references/config.md`) describes this recording, and `HookDocumentationTests` in
    `tests/test_run_delivery_hooks.py` pins that sentence. `SessionSeatTests` there holds the session cases;
  - `delivery.orient` at its own start, which tells a session its role and next command;
  - reviewers it starts itself. The lane brief has the lane start one reviewer a lens, and some hosts let a subagent
    start none;
  - a session the lead ends or archives at the close.
- **Sign-in.** The brief's in-app section, `skills/run-delivery/templates/lane-brief.in-app.md`, says the port and
  "whatever sign-in the app uses" are the lease, and at step 4: "ask the lead; don't sign in yourself." Nothing says
  what the lead then does, or that an approval passed on in an agent's message is not the operator's.
  `skills/orchestrate-work/SKILL.md` has no in-app section: the guide's "Leases" is where a shared resource is said.
- **No other skill states the ruling.** `execute-work`, `obtain-review`, `review-work` and the round brief name
  subagents only as lens reviewers or as a cost unit. The close-out's lines about lane sessions the lead started
  (`lead-close`, the friction note) hold as written when it started none.
- `MachineBriefWordingTests` in `tests/test_run_delivery.py` searches the whole of `lane-brief.md` and
  `round-brief.md` for scheduling words ("before running", "wait for", "in turn" and more) and pins the allowed finds.
  It does not read `lane-brief.in-app.md`.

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
    delivery file, the plan with its lane brief, notes and review record (`<plan stem>.review.json`, which
    `plan_review_record` writes and whose `planSha256` digests the plan), and anything `exclude` matches.
  - With no file left, the fix command doesn't run. A long list is passed in several runs.
  - Where the fix program doesn't resolve, as in a checkout no prepare step ran in, it says so and names the binding's
    prepare step. It changes nothing.
- **Where a failure is said as formatting.** When the check `format.check` names is the one that failed:
  - `gate` says the head isn't formatted and names `run_delivery.py format <key>`.
  - `handoff` and `lead-accept` say the same in the refusal `gates_summary` builds for a failed guard, after the
    words that name the guard.
  - `lead-push` says it in its refusal.
  - `record_needs` adds the fix to the stopped candidate's "Needs you" line, and `lane_next` gives `format <key>`,
    then a commit and `gate <key>`, as one next step. The queue item stays stopped until the lane hands off again, so
    a bare `format <key>` would send the lane back to a command that changes nothing after its commit.
- **The lane brief.** With `format` declared, `lead_brief` fills a new `{{format}}` placeholder in step 2 of the
  focused lane profile with the format command, beside epic 5's `--keep-going` sentence. Without it the placeholder
  is empty, and the brief reads as now.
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
- The round brief names the command beside the sentence on temporary probes, the lane brief's "Local load" names it
  beside "a module or mutation run" (decision 17), and the review context's seed names it where it says "mutants
  tried".
- Out: generating mutants, enforcing the charter's scope rule, and any hand-off or acceptance rule about mutants.

### Subagent lanes, and their in-app checks (V26-4064)

- **The ruling is amended, narrowly.** A lane is a session of its own by default. It runs as a subagent of the lead
  only when the host can't start or message sessions. The lead never works a lane in its own session.
- **The six places above say the amended rule**, and each loss of a subagent lane with what covers it (decision 11).
- **The lane brief says which pattern applies.** `lane-brief.md` gains a short section on the two patterns, and
  `lane-brief.in-app.md` says each pattern's in-app steps.
- **One behaviour changes.** `record_session` never replaces a session's `lead` entry with a `lane` one, and the
  config reference's "Host hooks" says so in one added sentence (decision 16).
- **Pins.** The ruling's pins move to the narrow rule, and absence pins still forbid the wide reading.

## Decisions recorded here

Decisions 1 to 8 and 10 to 14 are proposed, the operator's to rule on at approval. Each settles a choice the ticket
or the code left open. Decision 9 is the operator's ruling. Decisions 15 to 20 are the lead's rulings of 2026-12-09,
made under the operator's standing delegation of judgement calls for this program.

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
9. **Subagent lanes are allowed where the host cannot start sessions** (the operator, 2026-12-08: "When working over
   remote control, this app doesn't allow starting sessions which is why we allow subagents so deliveries can
   happen." And on the shape: "Sessions should be the default; subagents when unavailable."). The standing ruling
   is amended that way, and V26-4064 is delivered as its ticket asks. Decision 18 records the lead's narrow reading
   of it.
10. **The amendment is part of V26-4064, not a story of its own** (proposed). The plan format has no story without a
    tracker key: `lead-setup` reads each `### KEY. Title` against the tracker and takes its criteria from the item.
    The amendment and the pattern's description also rewrite the same sentences, so two stories would edit the same
    lines in turn. The item's title, scope and criteria grow instead.
11. **The amendment is narrow** (proposed). AGENTS.md says an instruction that allows a fallback gets read as
    permission to use it. So:
    - **The order.** A session is the default. Every statement of the rule says "by default" first and the
      exception second, and the presence pin holds that order, not only the permission.
    - **When.** Only on a host that cannot start or message sessions. Remote Control is the known case. A host that
      can start sessions starts sessions, whatever a subagent would save. That includes a host that starts a
      session only in a turn the operator began, or only on an approval the operator gives at the desk: the lead
      starts every lane up front, idle, as "Running lanes" already says, and messages each its story. This
      program's deliveries ran over Remote Control that way. So the exception covers a lane the lead can't start as
      a session at all, up front included, or can't message once started (decision 18). The text says this in the
      narrow rule's own words and names no other host.
    - **Never.** The lead never works a lane in its own session, and a lane is never a lens of its own story.
    - **One word.** The documents call it a "subagent lane" and nothing else. `OTHER_WORDS` stays.
    - **Recorded.** The lead journals the host limit once, as `decision.recorded`, naming the host, and tells the
      operator once: a notice, not a question, so no `question.asked` is opened for it.
    - **What a subagent lane gives up, and what covers each loss:**

      | It has no | Covered by |
      | --- | --- |
      | operator channel of its own | It never acts on an approval passed on in an agent's message, the lead's included, and never signs in or enters a credential. The lead, who hears the operator directly, in its own session or as a `message.received` from a sender on the messaging roster, does. The operator watches it through the live view, its focus and its tracker posts, and steers it through the lead. |
      | messages while it runs | It ends its run with one line, `<KEY> NEEDS: <what>`, and the lead resumes it with the answer. The lead's one message a milestone arrives at a resume. A title is not kept. |
      | session id of its own | `record_session` keeps the lead's entry (below). `delivery.orient` never fires for it, so the prompt `lead-assign` prints carries its role and its next command. |
      | reviewers it can start, on a host where a subagent starts none | It runs `review-prepare`, ends its run with `<KEY> NEEDS: reviewers for round N`, and the lead starts one reviewer a lens from the printed prompts. Each writes to its result path. The resumed lane runs `review-wait` and `review-reduce`. Lenses stay subagents, and the lead reviews nothing itself. |
      | browser or dev server of its own | The lead signs the shared browser in once and serves each lane's checkout on the lease's port, one at a time. The lane ends its run with `<KEY> NEEDS: dev server`. The sign-in holds for each origin across checkouts. |
      | session to keep or archive | The lead resumes the same subagent for a returned candidate or a next story. Where the host can't resume one, a new one starts from the lane brief and `lane-start`, which changes nothing the second time. The close has no lane session to archive. |
12. **The blocker moves one step out** (proposed). "No lane starts", `blocker.recorded` and the operator's choice of
    `$execute-work` one ticket at a time stay, for a host that can start neither sessions nor subagents. On a host
    that can't start sessions but can start subagents, the lead no longer stops or asks. A host that loses sessions
    during a delivery is no longer the blocker: lanes already running as sessions go on as the guide says now, and a
    lane not yet started starts as a subagent lane.
13. **The brief names both patterns, and the lead's prompt says which applies** (proposed). The ticket asks that the
    brief say which pattern applies. A stored answer would be a new field of the delivery file. Instead the brief
    states the rule (a subagent lane only when the lead's prompt says so, and the lead says so only on a host that
    cannot start or message sessions) and gives each pattern's lines. No command or record changes for it.
14. **A lead's session is never recorded as a lane** (proposed). `record_session` leaves a `lead` entry as it is when
    asked to record the same session id as a lane. This is right under either pattern, since the lead never works a
    lane. Whether a host's subagent shares the lead's session id was not verified here: the change is made either
    way, and a characterization case shows today's overwrite first.
15. **The lead's own checkout and its hooks stay out of this epic** (the lead's ruling of 2026-12-09, under the
    operator's delegation). The item's problem names the lead's checkout first, but its proposal covers lane
    checkouts only. The tool's own commits there already skip hooks, and `lead-push` stops an unformatted base either
    way. `laneHooks` is not extended to the lead's checkout, which would skip a secret scanner on the lead's commits
    too. A lead hook failure seen in a delivery is filed as a follow-up with its evidence.
16. **The config reference's session sentence gains one sentence** (the lead's ruling of 2026-12-09, under the
    operator's delegation). "Host hooks" in `skills/run-delivery/references/config.md` says `lane-start` records its
    session "as its story's lane". After decision 14 that no longer holds for the lead's own session id. V26-4064
    adds one sentence after it: a session the record holds as the lead stays the lead. The lead grants that line to
    lane 2 as a region of `config.md`, which lane 1 owns. `HookDocumentationTests`' existing pin stays, and a new pin
    covers the added sentence.
17. **The lane brief names the mutant command** (the lead's ruling of 2026-12-09, under the operator's delegation).
    Lanes, not lenses, proved kills by hand and noted the gap. V26-4062 adds the command's name to the sentence in
    the lane brief's "Local load" that names "a module or mutation run" as a heavy command, noting that `mutants`
    claims its own slot. Every sentence `MachineBriefWordingTests` pins there stays whole, and the addition uses none
    of its scheduling words.
18. **Decision 9 is read narrowly** (the lead's reading of 2026-12-09, under the operator's delegation). A subagent
    lane is only for a lane the lead can't start as a session at all, up front included, or can't message once
    started. Starting every lane up front, as "Running lanes" says, stays the first answer on Remote Control and on
    any host that starts a session only in a turn the operator began. This program's deliveries ran that way. The
    reading narrows where the ruling's Remote Control example applies, and decision 11's "When" states it.
19. **The regenerator case tells a real kill from a false one by outcome** (the lead's ruling of 2026-12-09, under the
    operator's delegation, on an alternative plan review round 1 offered). The record carries a check's exit and
    seconds, not its output, so a case where both paths end `killed` can't tell the test's assertion from
    `release.source_validation`. The fixture plants a mutant in a file its lock lists that the fixture's assertion does
    not catch: with regenerators it is `survived`, and under `--no-regenerate` it is `killed`. The case also asserts
    that the checkout's lock is byte-identical after the regenerated run. Distinct exit codes for the two failures were
    the other alternative, and are not taken.
20. **The copy's lock is an `flock`, released with the process** (the lead's ruling of 2026-12-09, under the
    operator's delegation, on an alternative plan review round 1 offered). The lock file holds the holder's pid for the
    refusal's words, but what refuses is the held `flock`, which the kernel releases when the process ends, however it
    ends. A run killed by SIGKILL therefore never leaves a lock that refuses later runs. The after-kill case kills a
    real run with SIGKILL by the pid it recorded, rather than writing the state by hand.

From the program plan, binding here: epic 7 depends on epic 5, and runs in wave 4 beside epic 8.

**Confirmed from epic 5 (V26-4115, merged at 25d39404).** The first draft assumed what V26-3980 would do. Main now
shows it:

- the refusal is still built in `gates_summary`, which `handoff` and `lead-accept` both call. A failed guard has a
  refusal of its own there, naming the guard, so V26-3652 adds its formatting words to that branch, and both
  commands say them;
- `--blocked gate:<id>` names one of the repository's gates and refuses a guard ("a guard can't be blocked; it must
  pass"). A guard is stepped off only at `gate`, with `--skip-guards --why`. Formatting follows that rule and adds
  none of its own.

## Out of scope

- A `format.check` argv, a queue step for formatting and a `format_failed` reason (decisions 1 and 4).
- A changed-files `{files}` for the check (decision 3).
- Hooks in the lead's checkout and the integration checkout. The tool's own commits there already skip them. A commit
  the lead makes with plain git still runs them (decision 15).
- Formatting this repository. It declares no `format`.
- The tool's own commits: delivered by V26-3654.
- Generating mutants, and a hand-off line or acceptance rule for mutant records.
- Credential handling itself.
- Subagent lanes on a host that can start sessions, the lead working a lane itself, and lanes one after another in
  the lead's session. Each stays forbidden, and pinned absent.
- A delivery-file field or a command flag for the lane pattern (decision 13).
- Changing `lead-assign`, the host hooks' seating by folder, or the close-out's lines about lane sessions.
- The round brief's "Host: a native subagent" and "Do NOT spawn subagents": they are a lens's, and stand.
- The program plan's Out of scope, unchanged.

## Finish line

1. In a fixture repository that declares `format`, an unformatted head fails `gate` and is refused by `handoff` and
   `lead-accept`, each naming formatting and `format <key>`. After `format <key>` and a commit, the same story gates
   and hands off.
2. `lead-push` refuses to publish a commit the format check fails. The queue stops an unformatted candidate as
   `check_failed`, and "Needs you" and the lane's next command name the format command.
3. `format` never passes a deleted file, a symlink, the installed release, the delivery file, the plan, the lane
   brief, the plan's review record or an excluded file, and runs nothing when no file is left.
4. With `format.laneHooks: "bypass"`, a commit in a lane checkout runs no hook, and a commit in the main checkout
   still runs every hook. Without it, a lane's commit runs every hook, as now.
5. A repository with no `format` behaves as before: every existing test passes unchanged, apart from the pins the
   stories list.
6. `mutants` reports two mutants, one killed and one survived, with each exit. A mutant that doesn't apply is reported
   so. In every case, an interrupted run included, the checkout it ran from is byte-identical afterwards.
7. In this repository, a mutant in a file `provenance.lock.json` lists is judged by the test's own assertion, with the
   lock refreshed in the copy and unchanged in the checkout.
8. The skill, the guide, run-delivery's skill and guide, the catalog and the lane brief say the amended rule: a
   session by default, a subagent lane only when the host can't start or message sessions, never the lead in its own
   session, and what covers each loss. `tests/test_lane_ruling_corpus.py` pins it, and its absence pins fail on a
   planted sentence that allows a subagent lane on a host that can start sessions, the lead working a lane, or a
   relayed approval.
9. A `lane-start` run under the lead's session id leaves that session recorded as the lead: `lead.may-stop` still
   holds its stop and `delivery.orient` still names it the lead.
10. `scripts/validate-registry.py` and `scripts/update-provenance.py --check` pass, and the full suite passes on macOS
    with Python 3.11 inside `tests/suite-budget.json`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3652, V26-4062 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/templates/round-brief.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_format.py`, `tests/test_run_delivery_mutants.py`, `tests/test_run_delivery_tool_commits.py`, `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_round_brief_template_corpus.py`, `.agents/orchestration.json` |
| 1 | 2 | V26-4064 | `skills/orchestrate-work/SKILL.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/templates/lane-brief.in-app.md`, `tests/test_lane_ruling_corpus.py`, `catalog.json`, `profiles/` |

V26-3652 and V26-4062 both add a command to `run_delivery.py`'s `main` and a row to the commands table, so they run
in turn in lane 1. V26-4064 runs beside them in lane 2. Besides the files lane 2 owns, it changes named parts of seven
files lane 1 owns: one function (`run_delivery.py`), four document sections (two in `skills/run-delivery/SKILL.md`,
two in `adopting.md`), one added sentence in `config.md`'s "Host hooks" (decision 16), one brief section
(`lane-brief.md`) and three test classes (`SessionSeatTests` and `HookDocumentationTests` in
`tests/test_run_delivery_hooks.py`, and the brief cases in `tests/test_run_delivery.py`). The lead grants each as a
region. Shared
resources lists them. `tests/test_run_delivery_format.py` and `tests/test_run_delivery_mutants.py` are new; every
other file named here exists at e7ab22a3.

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
  - each tracked path the tool writes or digests that `format` never passes, where `ignoreFile` leaves it unexcluded:
    the delivery files folder, the plan, its lane brief, its review record `<plan stem>.review.json` and the installed
    release. A formatter that rewrites the review record fails a whole-tree guard on every candidate, and one that
    rewrites the plan breaks the record's `planSha256`, and `format <key>` can repair neither;
  - that every hook is skipped in lane checkouts, when `laneHooks` is `bypass`.

  With no `ignoreFile`, the line names those paths and says nothing checked them. With `--run-gates`, the format
  check runs on the base beside the gates, and a failure says the base isn't formatted and that every candidate would
  stop.
- **The wording.** One helper says the formatting line and its fix, so `gate`, `gates_summary` (and through it
  `handoff` and `lead-accept`), `lead-push`, `record_needs` and `lane_next` say the same words. `gates_summary`
  already reads the failed guards from the records `gate` kept in `gates.json` at the handed head (epic 5): the
  helper's line follows its guard refusal when the format check is among them. A gate run with the guards skipped is
  not a formatting failure: `guard_lines` shows the skip and its reason, as for any guard. `record_needs` puts the
  line in the stopped item's `detail`, so `wait-words.json` doesn't change. `lane_next` words its next step as
  `format <key>`, then commit and `gate <key>`, so a lane that already formatted and committed is not sent back to a
  command that changes nothing.
- **Lane hooks.** `lane-start` sets the worktree's `core.hooksPath` on every run, so a lane checkout made before the
  setting gets it on the next `lane-start`, and loses it when the setting goes. It prints what it set or removed. It
  touches no other checkout's configuration.
- **The adoption guide's ignore example.** The `.prettierignore` block under "Formatter and hook ignores" in
  `skills/run-delivery/references/adopting.md` gains the plan and `docs/plans/*.review.json` beside `.orchestration/`
  and `docs/plans/*.lane-brief.md`, so an adopter who copies it leaves every path `doctor` warns on excluded.

**Acceptance criteria.** As in "Tracker changes before setup".

**Test scenarios.**

- **Reading `format`** (`tests/test_run_delivery_format.py`): a minimal valid `format` (`check` and `fix` only)
  loads. Each of an unknown member, a `fix` with no `{files}`, a `fix` with `{files}` inside a larger element
  (`"--files={files}"`), a `fix` with two `{files}` elements, and `laneHooks: "skip"` makes a command refuse with a
  configuration conflict naming the field.
- **The file list** (`tests/test_run_delivery_format.py`, small git repositories through `tests/quiet_git.py`):
  - an added, a modified, a renamed and an untracked file are passed;
  - a change committed on the story branch is passed, and a change committed on the base after the fork is not, so
    the list is taken against the merge base, committed changes included;
  - a deleted file, a symlink, a git-ignored file, a submodule entry, a file under the installed release, the delivery
    file, the plan, its lane brief, its notes, its review record and a file `exclude` matches are not;
  - a file under the work folder and one under the record folder, in a fixture that does not git-ignore them, are
    not, so the explicit filter is what leaves them out;
  - a path with a space or a quote is passed as one argument;
  - no file left: the fix program is never started;
  - a list too long for one command line is passed in several runs, each file once.
- **The fix:** it prints exactly the files whose bytes changed, and stages nothing. A failing fix program exits
  non-zero with its output. An unresolvable one names the prepare step and changes nothing.
- **At `gate` and hand-off** (the guard fixture of
  `LiveLeadChangesTests.test_guards_run_where_a_change_is_checked_and_the_lead_sees_what_applies`):
  - an unformatted head: `gate` fails naming formatting and the fix, and `handoff` refuses with the same words;
  - after the fix and a commit, both pass, and the hand-off's lines read as today;
  - a second guard in the same fixture failing while the format check passes: `gate` fails naming that guard, and its
    output holds neither the formatting line nor `format <key>`;
  - `gate --skip-guards --why`: the hand-off goes through and shows the reason, and no output holds the formatting
    line.
- **In `gates_summary`** (`BlockedGateTests`, on a written `gates.json`, with no repository):
  - the format check failed: the guard refusal names it and is followed by the formatting line, which `lead-accept`
    shows through the same call;
  - another guard failing while the format check passes: no formatting line;
  - `--blocked 'gate:<format check id>=<reason>'`: refused as a guard, as today.
- **At `lead-push`:** a commit the format check fails is not published, and the refusal names formatting after
  today's words, which the existing `assertIn` on them still finds. A commit the second guard fails while the format
  check passes is not published either, and its refusal holds neither the formatting line nor `format <key>`.
- **In the queue:** a stopped candidate whose failed check is the format check reads "formatting" with the fix in
  "Needs you" (`tests/test_run_delivery_supervisor.py`), and `lane_next` gives `format <key>`, then commit and
  `gate <key>` (`DeliveryOrientTests` in `tests/test_run_delivery_hooks.py`). One stopped on another check reads as
  today.
- **Lane hooks** (`LaneStartAndReadinessTests`, with a failing hook in the fixture repository):
  - `laneHooks: "bypass"`: a plain `git commit` in the lane checkout succeeds, and one in the main checkout fails on
    the hook;
  - no `laneHooks`: the lane's commit fails on the hook;
  - the setting removed and `lane-start` run again: the lane's commit fails on the hook again;
  - the case clears git configuration passed through the environment first, as
    `docs/solutions/test-failures/a-test-that-reads-git-configuration-sees-the-queues-own-2026-11-19.md` says.
- **`doctor`** (`RunDeliveryDoctorTests`): one case for each `wrong` and each `warn` above, and a clean `ok`. Among
  them:
  - an `ignoreFile` that excludes the delivery files folder and the lane brief but leaves the review record
    unexcluded: a `warn` naming `<plan stem>.review.json`;
  - `doctor --run-gates` on a base the format check fails: the row says the base isn't formatted and that every
    candidate would stop;
  - a `fix` whose program is an untracked relative path a prepare step makes: the row is `ok`, not `wrong`.
- **The lane brief with `format`** (the rendered-brief tests in `tests/test_run_delivery.py`): with `format`
  declared, step 2 of the focused lane profile holds `run_delivery.py format <key>`.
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
  `StandingBinding.test_every_test_module_is_catalogued` in `tests/test_own_deliveries.py` requires. The binding's
  `tests/test_*.py` reader brings that module's check to the new file's proposal.

### V26-4062. Give lanes a mutant runner to prove a story's specs kill named mutants

Lane 1, tier 1, after V26-3652. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/round-brief.md`,
`skills/run-delivery/templates/lane-brief.md`, `tests/test_run_delivery_mutants.py`,
`tests/test_round_brief_template_corpus.py`, `tests/test_run_delivery.py` and `.agents/orchestration.json`.

**Design.** Decisions 8 and 17. The rest:

- **The checkout it runs from is never written.** The command refuses uncommitted or untracked files, as
  `review-prepare` does, since a mutant applies to HEAD. Everything it writes is under the work folder: the copy and
  the record.
- **The copy.** One detached worktree a story, under the work folder, made and reset by `ready_lens_checkout` itself,
  with no `setup` entries, since `ARGV` is no catalogue check: forced to HEAD, untracked files cleaned, prepared again
  only when a dependency file changed. A run whose HEAD has moved since the last brings the copy to the new HEAD. A
  lock beside it lets one run use it at a time: an `flock` the kernel releases when the process ends, however it ends
  (decision 20). The lock file holds the holder's pid, and a second run names it and stops.
- **Each mutant.** Apply. Run the binding's regenerators. Run the check, bounded by `--timeout`. Restore every tracked
  file and clean untracked ones. Then check that the copy is clean and at HEAD's tree before the next mutant. A copy
  that isn't is made afresh.
- **Ignored files are out of scope.** The reset keeps git-ignored files, as `ready_lens_checkout` does, since they are
  the prepared environment. A check that writes an ignored file can carry it into the next mutant. Beyond
  `PYTHONDONTWRITEBYTECODE` from the binding's `environment`, the command doesn't guard against that.
- **Outcomes.** `killed` (the check exited non-zero), `survived` (it exited 0), `not applied` and `not judged`, the
  last two with a reason. Every judged mutant carries the check's exit and seconds.
- **The record.** `{schemaVersion, key, name, head, tree, check, regenerated, finished, interrupted, baseline,
  mutants, counts}`, rewritten whole after each mutant, so a killed process leaves a record that claims only what ran
  and says `finished: false`. `--out` puts it elsewhere: a lens writes it beside its result path.
- **The citation.** The last line printed names the record, its sha256 and the counts, in the words killed, survived,
  not applied and not judged. It never holds "surviving mutant", so a clean run cited under `noDeferrals` marks
  nothing as left unfixed.
- **Exit.** 0 when every mutant was killed. 1 when any survived, did not apply or was not judged. 2 on a usage
  error, a `FILE` with no entries among them, which writes nothing: an empty list would otherwise exit 0 and cite a
  record that proves nothing. 130 when interrupted.
- **Interruption.** On SIGINT or SIGTERM the command stops the check's process group by the pid it recorded, resets
  the copy, writes the record with `interrupted: true` and the unrun mutants as not judged, and exits 130. After a
  kill it can't catch, the kernel has released the lock, so the next run takes it, and its reset discards any
  half-applied mutant.
- **This repository.** Its `mutants` runs refresh `provenance.lock.json` in the copy through the binding's
  regenerator, and run the check with `PYTHONDONTWRITEBYTECODE` from the binding's `environment`, so the kept copy
  never gathers bytecode under `skills/` that would fail a later release build there. This is the proof AGENTS.md asks
  for, mutant and digest together, which lanes made by hand in the review rounds delivery. Putting both back is the
  copy's reset, so the checkout's lock is never touched.

**Acceptance criteria.** As in "Tracker changes before setup".

**Test scenarios** (`tests/test_run_delivery_mutants.py`, on the delivery fixture `tests/test_run_delivery.py`
already builds, with a check that is one short Python command):

- two mutants, one killed and one survived: both reported with the check's exit, exit 1, and the checkout's HEAD,
  index, tracked and untracked files byte-identical;
- every mutant killed: exit 0;
- a `FILE` holding `[]`: a usage error, exit 2, and no copy or record written;
- a `find` that is missing, one that matches twice, a `replace` equal to `find`, a file outside the checkout and a
  symlink: each not applied with its reason, none counted as killed, and the check not run for it. A run of only
  such mutants, with no survivor, exits 1;
- the check failing with no mutant: refused, and no mutant is judged;
- a check that outlasts `--timeout`: not judged, and its processes are gone. The run, with no survivor, exits 1;
- a check that writes a file and edits a tracked one: the next mutant starts from a clean copy;
- a check that commits in the copy, so the restore leaves it off HEAD's tree: the copy is made afresh, and the next
  mutant starts at HEAD's tree;
- regenerators (decision 19): a mutant in a file a fixture lock lists, which the fixture's assertion does not catch,
  is `survived` with them and `killed` under `--no-regenerate`, by the stale digest's validation error, with the
  record saying which ran. After the regenerated run the checkout's lock is byte-identical;
- a failing regenerator: not judged, and the run, with no survivor, exits 1;
- interrupted by SIGINT during a check, and again by SIGTERM: each exits 130, with the check's process gone, the copy
  clean, the record unfinished, and the checkout byte-identical;
- after a kill (decision 20): a real run is killed with SIGKILL, by the pid the test recorded when it started it,
  while a mutant is applied. The next run takes the lock, resets the copy and judges correctly;
- a second run while one holds the copy: refused, naming the holder;
- a commit made between two runs: the second run's copy is at the new HEAD, and `--out` writes its record at the
  path given and not under the review folder;
- run from a lens's checkout (`lens_checkout`), with `--out` beside a result path: the record is at `--out`, and the
  lens's checkout is byte-identical afterwards;
- uncommitted changes in the checkout: refused before anything is made;
- the citation line holds none of `EVIDENCE_NOTE_WORDS`, and its sha256 is the record's.

**Pins that move.**

- `tests/test_round_brief_template_corpus.py` pins the brief's sentence on temporary probes. The sentence stays, the
  new one follows it, and a pin is added for it. `MachineBriefWordingTests` searches the whole round brief, so the new
  sentence uses none of its scheduling words.
- The review context's seed text ("mutants tried") in `seed_context` gains the command's name. No test compares that
  text at e7ab22a3, so a case in `tests/test_run_delivery_mutants.py` pins the new wording.
- The commands table in `skills/run-delivery/SKILL.md` gains a row.
- The lane brief's "Local load" sentence that names "a module or mutation run" gains the command's name and that it
  claims its own slot (decision 17). `MachineBriefWordingTests` reads it: each of its `SENTENCES` stays whole, the
  addition holds none of its scheduling words, and the rendered brief's case in `tests/test_run_delivery.py` gains a
  pin on the command's name.
- `.agents/orchestration.json` gains the catalogue entry `tests.test_run_delivery_mutants`, for the same
  `StandingBinding` case.

### V26-4064. Say how subagent lanes run in-app checks that need a sign-in

Lane 2, tier 1, not blocked. Characterization-first. Files: `skills/orchestrate-work/SKILL.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/adopting.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/templates/lane-brief.in-app.md`,
`skills/run-delivery/scripts/run_delivery.py`, `catalog.json`,
`profiles/`, `tests/test_lane_ruling_corpus.py`, `tests/test_run_delivery_hooks.py` and `tests/test_run_delivery.py`.

The heading keeps the tracker's title. The item also carries the amendment of the lane ruling (decision 10), and the
tracker edit below says so in its summary and scope.

**Design.** Decisions 9 to 14. Every place that changes:

| Place | What it says after |
| --- | --- |
| `skills/orchestrate-work/SKILL.md`, the Lane role | A session of its own by default; a subagent of the lead only when the host can't start or message sessions; never the lead working in its own session. |
| the same, the operator list under "Lead authority" | The host item becomes: a host that can start neither sessions nor subagents, so no lane can start. |
| the same, "Coordinating lanes" | The narrow rule, the `decision.recorded` notice, and the blocker for a host that can start neither. Lenses stay subagents. A lease that carries a sign-in is signed in by the lead or the operator. |
| the guide, the operator list | As the skill's. |
| the guide, the head of "Coordination protocol", and "Messages" | The rules hold for session lanes. A subagent lane gets the lead's message at a resume. A refusal that persists means a lane not yet started starts as a subagent lane. |
| the guide, "Without a session capability" | The whole of decisions 11 and 12, with the table of losses. It is where the other places point. |
| the guide, "Leases" | A lease that carries a sign-in: who signs in, on whose word, and that it holds for every checkout served on the lease's port. |
| the guide, "Lane brief template" | A line for which pattern applies, where the template has none. |
| `skills/run-delivery/SKILL.md`, "Running lanes" and "Host behaviour" | Session lanes as now, every lane started up front, so a host that starts sessions only in a turn the operator began still runs session lanes. Subagent lanes where the host cannot start or message sessions, up front included: the prompt is what `lead-assign` prints, the `NEEDS` line, the resume, reviewers, in-app checks. |
| `adopting.md`, "9. Host notes" and "10. Operating rules" | The same, shorter. The rule's heading, "Lanes are sessions of their own.", stays, so its pin in `tests/test_run_delivery.py` doesn't move. |
| `catalog.json`, `orchestrate-work`'s `degradedBehavior` | One sentence for a host without sessions (subagent lanes), and one for a host with neither (no lane starts, `$execute-work`). Each on its own line. |
| `lane-brief.md`, a new section before "Your turn" | The two patterns, the rule for which applies, and a subagent lane's lines: no approval passed on by an agent, the `<KEY> NEEDS: <what>` line, reviewers. |
| `lane-brief.in-app.md`, step 4 and after | Session lane: ask the lead, never sign in. Subagent lane: end the run with `<KEY> NEEDS: dev server`; the lead signs in and serves. |
| `record_session` in `run_delivery.py` | Decision 14. |
| `config.md`, "Host hooks", after the sentence on `sessions.json` | One added sentence: a session the record holds as the lead stays the lead when `lane-start` runs in it (decision 16). |

The brief's new section uses none of the scheduling words `MachineBriefWordingTests` searches for, or the story adds
its finds to that test's allowed list with the reason.

**Search by meaning.** Before its first round the lane searches every skill of the `linear`, `jira`, `run-delivery`,
`core` and `delivery-views` profiles for text that states or assumes the old ruling, by meaning and not only by the
pinned words: a lane as a session, the operator opening a lane, messaging a lane, archiving a lane. This plan's own
search found the six places above and nothing else to change. Run again at e7ab22a3, it found no new statement:
operator messaging and review rounds added nothing about lane sessions. The messages `lead-assign` prints name the
lane, its stories and `lane-start`, and hold for either pattern. The config reference's "Host hooks" sentence on
`sessions.json` describes `record_session`, not the ruling; decision 16 adds one sentence to it. A place the lane finds
beyond these goes to the lead.

**Acceptance criteria.** As in "Tracker changes before setup".

**Pins that move in `tests/test_lane_ruling_corpus.py`.**

| Pin today | After |
| --- | --- |
| `RULING`, "never a subagent, and never the lead working in its own session" | Two presence pins. `NEVER_THE_LEAD`: "never the lead working in its own session". `NARROW`: one phrase that carries "a session of its own by default" and, after it, the subagent exception for a host that can't start or message sessions, so the pin holds the order and not only the permission. Both in the skill and the guide. |
| `STOP`, "no lane starts" | Kept, and pinned inside the sentence for a host that can start neither sessions nor subagents. |
| `OPERATOR_CHOICE` | Kept as it is, in that same sentence. |
| `LENSES` | Unchanged. |
| `HOST_BLOCKER` | "- a host that can start neither sessions nor subagents, so no lane can start;" on both operator lists. |
| `OLD_FALLBACK` | Loses "lanes as subagents" and "lane as a subagent", which the narrow rule may now say. Keeps the rest: "may also take tickets", "degraded mode", "a subagent or the lead itself", "lanes in sequence", "or in sequence", "undelivered messages in its own notes", "whatever the host offers for sessions", "relayed by the lead" and "carries the lead's message". |
| `OTHER_WORDS` | Unchanged: a subagent lane has one name. |
| `RUN_DELIVERY_STOP`, and "never a subagent and never the lead working in its own session" at both host tables | The run-delivery wording of the narrow rule and of the blocker for a host that can start neither. |
| `test_the_lane_role_states_the_ruling` | The Lane role's new sentence, whole. |
| `test_the_guide_section_stops_rather_than_falling_back` | The section holds `NARROW`, `NEVER_THE_LEAD`, `decision.recorded`, each loss with its cover, and `STOP`, `OPERATOR_CHOICE` and `blocker.recorded` for a host that can start neither. |
| `test_the_catalog_states_the_ruling` | Both catalog sentences. |
| `test_a_host_that_loses_the_ability_midway_is_the_blocker` | "is this blocker", "is the same blocker" and "takes no new assignment" go. The pins on a hand-off checked as a claim and on running lanes that keep working stay. A new pin: a lane not yet started starts as a subagent lane. |

**New absence pins**, each a search by meaning over the six documents, both brief templates and the catalog, and each
shown able to fail by planted sentences:

- **A subagent lane on a host that can start sessions.** No sentence offers a choice ("a session or a subagent",
  "may run a lane as a subagent", "prefer", "faster", "cheaper", "to save") or allows one without the host condition.
  Every sentence that names a subagent lane as allowed also names the host that cannot start or message sessions.
  Its planted sentences include the operator-turn host (decision 18): "A host that cannot start sessions outside a
  turn the operator began runs its lanes as subagent lanes", and a sentence that allows subagent lanes on Remote
  Control without starting every lane up front. The pin fails on each.
- **The lead working a lane.** No sentence lets the lead take a ticket, a story or a lane's work itself, in its own
  session, in sequence or otherwise.
- **A relayed approval.** No sentence that names a sign-in, a password, a credential or an approval lets a lane act
  on an agent's word ("may", "can", "once the lead", "when the lead", "on the lead's word", and their synonyms).

**A presence pin on the narrow reading.** In the guide's "Without a session capability" and in run-delivery's
"Running lanes", the narrow rule's statement names starting every lane up front before it names the subagent
exception, and the pin holds that order. `tests/test_live_address_corpus.py` already pins `LANES_UP_FRONT` in "Running
lanes" and reads that passage and "Host behaviour" for host names (`HOST_NAMES`): lane 2 keeps each of those
sentences whole and names no host tool there.

Each pin is proved red once by changing the pinned text and refreshing that file's digest together, as AGENTS.md
says, so the build succeeds and the pin's own assertion fails. A red run carrying `release.source_validation` is not
a proof.

**Test scenarios.**

- every presence pin above passes, in each document it names, read whitespace-normalized;
- each absence pin fails on its planted sentences and passes on the delivered text;
- the pins that stay (`LENSES`, `OTHER_WORDS`, the kept `OLD_FALLBACK` phrases, "Review with two lenses as
  subagents") pass unchanged;
- **`record_session`** (`SessionSeatTests` in `tests/test_run_delivery_hooks.py`, on the fixture it already builds):
  - characterization first: today a `lane-start` under the lead's recorded session id replaces the lead's entry;
  - after: the entry still says `lead`, `lead.may-stop` holds that session's stop while the lane works, and
    `delivery.orient` names it the lead;
  - `HookDocumentationTests` keeps its pin on the config reference's session sentence and gains one on the added
    sentence (decision 16);
  - a `lane-start` under an id of its own is recorded as the story's lane, as today;
  - `lane-start FX-2` under `LANE_SESSION`, then `lane-start` for a second story under the same `LANE_SESSION`: the
    entry now names the second story, and `delivery.orient` names it, so only a `lead` entry is kept;
  - a session taking a story over from another lane session is recorded, as today;
- the rendered lane brief (`tests/test_run_delivery.py`) holds the pattern section, and the in-app section's two
  sets of steps when the repository declares in-app checks.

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
     Deleted files, symlinks, submodules, the installed release, the work and record folders, the delivery file, the
     plan with its lane brief, notes and review record, and files `exclude` matches are never passed. With no file
     left, the fix command does not run.
  3. `gate` fails an unformatted head and `handoff` and `lead-accept` refuse it, each saying the head isn't
     formatted and naming `run_delivery.py format <key>`. A formatted head gates and hands off as today. Another
     guard's failure never reads as formatting.
  4. `lead-push` refuses to publish a commit the format check fails, with the same words.
  5. The merge queue stops an unformatted candidate as `check_failed`, naming the format check. "Needs you" and the
     lane's next command name the format command. A formatted candidate passes.
  6. With `format` declared, the lane brief names the format command. With `format.laneHooks: "bypass"`, a commit in
     a lane checkout runs no repository hook, and a commit in the main checkout runs every hook. Without it, a
     lane's commit runs every hook.
  7. `doctor` warns for each tracked path the tool writes or digests that `format` never passes, where `ignoreFile`
     leaves it unexcluded: the delivery files folder, the plan, its lane brief, its review record
     `<plan stem>.review.json` and the installed release. It warns that every hook is skipped in lane checkouts under
     the bypass. With `--run-gates` it runs the format check on the base.
  8. A repository with no `format` behaves exactly as before.
  9. The config reference and the adoption guide describe the key, the command, the bypass and the ignore file.
- **Test Scenarios:** this plan's list for the story.
- **Execution Posture:** `test-first`.
- **Expected Sensors:** the run-delivery tests named in Sensors below; the full suite per AGENTS.md before release.
- **Compounding Opportunity:** a solution note if the worktree configuration or the guard wording teaches something
  reusable.
- **Dependencies:** V26-3645 (Done). V26-3980 (epic V26-4115, merged): it made hand-off's gate refusal name a failed
  guard, and this item adds to that refusal.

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
     A copy left half-applied by a killed run is reset before the next run judges anything, and the killed run's
     lock never refuses a later run.
  7. The command prints one line citing the record by path and sha256, and exits 0 only when every mutant was killed.
     A mutant list with no entries is refused as a usage error. The round brief names the command, and so does the
     lane brief's "Local load".
- **Test Scenarios:** add "The check fails with no mutant: refused" and "A mutant in a generated-digest file that the
  test's assertion doesn't catch: survived with regenerators, killed without, and the checkout's lock unchanged".
- **Compounding Opportunity:** change "Point the adversarial-testing lens charter at the command" to "Point the lens
  round brief at the command" (decision 8).

**V26-4064.**

The title stands. Replace Summary's last paragraph, Scope, Acceptance Criteria, Test Scenarios, Execution Posture and
Expected Sensors. No new item is filed: the amendment is carried here (decision 10).

- **Summary:** add: the lane ruling, already in v4.6.0, said a lane is never a subagent, so that delivery ran against
  the written text. The operator ruled on 2026-12-08 that subagent lanes are allowed where the host cannot start
  sessions. This item amends the ruling and describes the pattern.
- **Scope:**
  1. Amend the lane ruling in orchestrate-work's skill and guide, run-delivery's skill and adoption guide, and the
     catalog: a lane is a session of its own by default; it runs as a subagent of the lead only when the host can't
     start or message sessions; never the lead working in its own session. "No lane starts" stays for a host that can
     start neither.
  2. Say what a subagent lane gives up and what covers each loss: no operator channel, no messages while it runs
     (`<KEY> NEEDS: <what>` and a resume), no session id of its own, reviewers, and in-app checks (the lead signs the
     shared browser in and serves each lane's checkout on the shared port).
  3. The lane brief names both patterns and the rule for which applies, and its in-app section gives each pattern's
     steps.
  4. `lane-start` never records the lead's session as a lane, and the config reference's "Host hooks" says so.
  5. Out of scope: credential handling itself; a subagent lane on a host that can start sessions; a stored field for
     the pattern.
- **Acceptance Criteria:**

  1. orchestrate-work's skill and guide, run-delivery's skill and adoption guide and the catalog state the amended
     rule: a lane is a session of its own by default, runs as a subagent of the lead only when the host can't start
     or message sessions, and is never the lead working in its own session. Corpus tests pin it in each, with
     "default" in the pinned phrase.
  2. On a host that can start neither sessions nor subagents, no lane starts, and the operator may choose
     `$execute-work` one ticket at a time. The lead journals `decision.recorded` once when it runs subagent lanes.
  3. The guide and the brief state, in their own words, each loss of a subagent lane and its cover: it never acts on
     an approval passed on in an agent's message, the lead's included, and never signs in or enters a credential; it
     ends its run with `<KEY> NEEDS: <what>` and the lead resumes it; the lead starts its reviewers where it can
     start none; the lead signs the shared browser in once and serves each lane's checkout on the shared port.
  4. The lane brief names both patterns and says which applies, and its in-app section gives each pattern's steps.
  5. Absence pins hold that nothing allows a subagent lane on a host that can start sessions, lets the lead work a
     lane itself, or lets a lane sign in or act on a relayed approval. Planted sentences show each pin can fail.
  6. A `lane-start` run under the lead's session id leaves that session recorded as the lead, and the host hooks
     still seat it as the lead. The config reference's "Host hooks" says so in a sentence a corpus test pins.
- **Test Scenarios:** corpus pins on the amended rule in each document and the catalog; absence pins with planted
  sentences, the operator-turn host among them; `lane-start` under the lead's session id, under its own, taking a
  story over, and a lane session moving to its next story; the rendered brief.
- **Execution Posture:** `characterization-first`.
- **Expected Sensors:** `tests/test_lane_ruling_corpus.py`, `tests/test_run_delivery_hooks.py`,
  `tests/test_live_address_corpus.py`, the run-delivery brief tests, `scripts/validate-registry.py`; the full suite
  per AGENTS.md before release.

## Shared resources

- **`run_delivery.py`.** Lane 1's. Lane 2 is granted one function, `record_session`, which no lane 1 story edits:
  V26-3652 changes `lane_start`, its caller, and not the call. Epic 8 runs in the same wave and edits `lead_close`,
  `lead_cleanup`, `lead_wait` and `lead_may_stop`. This epic's only edit near them is `record_needs`. Epic 8's
  V26-3646 also reads the session ids `record_session` writes, so V26-4064's change to it is one epic 8 reads as
  merged, or the other way round. Whichever epic integrates second takes the other's merge at its integration step,
  as the program plan says. Epics that land before this wave touch the same file: epic 2 (setup content, still
  running on `integrate/setup-content`) makes `push_guards` run with no record and adds a `doctor` row, where
  V26-3652 changes `push_guards`'s refusal and adds the `format` row; epic 6 (check failures, wave 3, still being
  planned) adds `lead-known-failure`, a parser entry and a commands-table row beside the two this epic adds. Each
  story is written on whatever of those has merged when it starts.
- **`gates_summary` and `handoff`.** Epic 5's V26-3980 changed them, and has merged. V26-3652 is written on that text.
- **`skills/run-delivery/SKILL.md` and `adopting.md`.** Lane 1's. Lane 2 is granted, by heading, "Running lanes" and
  "Host behaviour" in the skill, and "9. Host notes" and "10. Operating rules" in the guide. Lane 1 edits the
  commands table, the setup-check table, section 4, the worked adopter and troubleshooting.
- **`skills/run-delivery/references/config.md`.** Lane 1's, for the `format` key and "The repository's git hooks".
  Lane 2 is granted one region: the line after the sentence on `sessions.json` in "Host hooks", for decision 16's
  added sentence, granted with `--insert after` at that sentence's edge. Epic 8 edits the same file in the same wave.
- **`skills/run-delivery/templates/lane-brief.md`.** Lane 1's, for the `{{format}}` placeholder in step 2 and, in
  V26-4062, the mutant command's name in "Local load" (decision 17). Lane 2 is granted the new pattern section before
  "Your turn".
- **`tests/test_run_delivery_hooks.py` and `tests/test_run_delivery.py`.** Lane 1's. Lane 2 is granted
  `SessionSeatTests` in the first and its brief cases in the second. `MachineBriefWordingTests` reads the whole lane
  brief: whichever lane lands second runs it again at the base. Epic 8 edits `LeadMayStopTests` and
  `HookDocumentationTests` in the first, in the same wave.
- **Region grants.** The lead grants each part above at assignment, by anchor, with `lead-own --region` and
  `--around`. Epic 4's `lead-assign --grant` claims whole files only, so it serves a story's solution note, not these
  regions. Epic 3 (base moves, wave 3, planned on `claude/wave-3-epic-plans`) changes how a region is granted at a
  lane's fork point, and lands before this wave.
- **`catalog.json` and `profiles/`.** Lane 2's. V26-4064 changes `orchestrate-work`'s `degradedBehavior`, and
  `run-delivery`'s if the search by meaning finds a sentence there. A profile's `description` repeats catalog
  sentences by convention, as operator messaging's were repeated in `core`, `delivery-views`, `jira` and `linear`;
  no validator compares them, so the lane checks each profile that selects the skill by reading it. No profile
  repeats the ruling's sentence today. Lane 1's stories add no capability or dependency and are not expected to touch
  either.
- **`.agents/orchestration.json`.** Lane 1's, for its two catalogue entries. Lane 2 adds no test module.
- **`provenance.lock.json`.** Both lanes refresh it through `.venv/bin/python scripts/update-provenance.py`, each for
  its own outputs. The queue lands one story at a time. On a conflict confined to the lock, take either side and run
  the writer, then validate the registry.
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
- **`sessions.json`.** Its shape is unchanged. What changes is when `lane-start` writes to it (decision 14).
- **The lane ruling.** Wording in two skills and one catalog sentence, and no record. The lead's notice uses the
  existing kind `decision.recorded`.
- **Release.** Additive: a minor version, since no adopter must act. The release notes say the ruling changed. On its
  own account this epic needs no candidate. It goes out in wave 4's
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
- **V26-4064:** `.venv/bin/python scripts/run-tests.py --workers 4 -p test_lane_ruling_corpus.py`, the same for
  `test_run_delivery_hooks.py`, `test_run_delivery.py` and `test_live_address_corpus.py` (the pin on the up-front
  sentences in "Running lanes" that the story must keep whole), and the corpus checks the binding's reader for
  `skills/**/*.md` brings. `.venv/bin/python tests/test_registry.py` for the catalog and profiles.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, and the lane gates of `.agents/run-delivery.json` (`validate-registry`, `provenance`, `catalogue`), after
  the guards `tests.test_linear_qualification` and `tests.test_registry`. Before its first round each lane runs
  `check <key> --proposed` (epic 5), which adds what the binding's readers bring: `tests.test_journal_shape` for a
  change to `run_delivery.py`, `tests.test_own_deliveries` for a new test module, and the corpus checks for
  `skills/**/*.md`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11.
- **Inside the budget.** No number in `tests/suite-budget.json` moves.
  - The format cases at `gate`, hand-off, `lead-push`, `lane-start` and `doctor` join classes that already build
    their fixture. The `gates_summary` cases join `BlockedGateTests`, which builds no repository. The file-list cases
    use small git repositories and start no release build.
  - The mutants cases share the delivery fixture and installed release `tests/test_run_delivery.py` builds once, and
    their check is one short Python command. Only the interruption and after-kill cases wait on a real process: their
    class is marked `run_quietly`, never `run_serially`.
  - V26-4064 adds text reads to a corpus module, and its `record_session` and brief cases join classes that already
    build their fixture. It starts no process of its own.
  - If the run still goes over, the lane makes its own cases cheaper in the same change.

## Approval handoffs

1. The operator ruled on decision 9, and on its shape (sessions the default), on 2026-12-08. They rule on decisions
   1 to 8 and 10 to 14 when approving this plan. Decisions 11 and 12 set how narrow the amended ruling is, and are
   theirs above all. Decisions 15 to 18, the four questions the update to e7ab22a3 left open, are recorded: the lead
   ruled on them on 2026-12-09 under the operator's standing delegation of judgement calls for this program, taking
   each recommendation. Decisions 19 and 20 settle the two alternatives plan review round 1 offered, ruled by the
   lead the same day under the same delegation. Decision 18 is the lead's reading of the operator's decision 9, and
   the operator may overrule it, or any of 15 to 20, at approval like any delegated call.
2. The tracker edits above are made before `lead-setup`, by the lead, once the plan is approved.
3. Epic 5 (V26-4115), which this epic depends on, is on main: it merged at 25d39404.
4. The wave's release, its candidate and its promotion are the operator's, as the program plan says.

## Risks

- **The amendment read wide.** A document that allows subagent lanes at all may be read as allowing them anywhere.
  The rule names its one condition in every place it is stated, the lead journals the host limit, and three absence
  pins forbid the wide readings. A pin by meaning can still miss a wording no one planted.
- **A subagent that shares the lead's session id** was not verified on any host. Decision 14 is made either way. If a
  host gives a subagent no session id at all, `lane-start` records nothing, as today.
- **Hosts differ on what a subagent can do.** Whether one can start reviewers, be resumed, or run in the background
  is the host's. The text gives the cover for each case and names no host but Remote Control. A host that can run
  only one subagent at a time is not described: the kept absence pins forbid "lanes in sequence", so the lane raises
  it with the lead if the text needs it.
- **Seven files shared by region.** Lane 2 works inside files lane 1 owns. A grant that misses a line stops lane 2's
  hand-off until the lead widens it.
- **The program plan's words.** Its epic row says the guide says "how a subagent lane runs an in-app check". This
  story now also amends a ruling in four documents and the catalog, which the row doesn't say.
- **A lead's hook in its own checkout** (decision 15). After this epic a plain `git commit` by the lead can still
  fail on a hook, since only the tool's own commits there skip them. It is left so on purpose, and a failure seen in
  a delivery becomes a follow-up with its evidence.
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
- **Epic 5's text was assumed, and has landed as assumed.** The refusal stayed in `gates_summary` and `--blocked`
  refuses a guard (see "Confirmed from epic 5"). What the first draft didn't foresee is that `lead-accept` reads the
  same refusal, so the formatting words reach it too, and the stories now say so.
- **Epic 6 changes how a failed check reads.** It records what a failed check found and words `check.failed` and the
  Stopped post from it, while a check with no report reads as at e7ab22a3. A format check usually has no report, so
  V26-3652's line in "Needs you" sits beside epic 6's words without changing them. If epic 6's merged text moves the
  stopped item's `detail`, V26-3652 follows it.
- **Pinned brief wording.** Both briefs are searched whole for scheduling words. A new sentence that says "before
  running" or "in turn" fails `MachineBriefWordingTests`. The stories' sentences avoid them.
