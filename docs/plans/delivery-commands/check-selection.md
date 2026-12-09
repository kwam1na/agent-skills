---
title: Select the checks a change needs, and hand off what ran - Plan
type: feat
date: 2026-12-08
topic: check-selection
reviewSlug: delivery-commands-check-selection
execution: code
status: approved
approved: 2026-12-08
---

# Select the checks a change needs, and hand off what ran - Plan

## Goal

A lead and a lane pick the checks that read a change before the queue is the first to run them, and a hand-off says
plainly what ran and what did not. The reader map covers the journal-shape test. The lead's refusal and a lane command
both show the checks `select` will add for a diff, and lens checkouts are set up to run them. `--checks` says why it
drops or refuses an id, a re-queue applies or keeps the lead's selection, and a lane can hand off a failed gate for the
lead to accept as blocked.

This is epic 5 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4115. Its
stories are V26-3674, V26-3983, V26-4063, V26-3671, V26-3950, V26-3980, V26-3435 and V26-3592.

## How it works today

These facts were read from main at `16e8f879`. The tool is `skills/run-delivery/scripts/run_delivery.py`; the state
tool is `skills/orchestrate-work/scripts/delivery_state.py`.

- **Who applies the reader map.** The state tool's `resolve_selection`, called by `select_checks`, adds the binding's
  `selection.guards`, each `selection.readers` entry whose `paths` the candidate's diff touches, and each added check's
  prerequisites, and `check.selected` names each one with its reason (`a guard`, `reads <path>`, `a prerequisite of
  <id>`). `lead-accept --checks` reaches it through `state_tool("select", ...)` in `accept_named`.
- **What the lead's proposal holds.** `proposed_checks` returns the catalogue ids of the `tests/test_*.py` modules the
  diff changes, then the checks the hand-off named. It never consults the readers, so the printed `proposed:` line shows
  nothing of what `select` will add.
- **V26-3674.** `.agents/orchestration.json` has five `selection.readers` entries. None names
  `tests.test_journal_shape`, which is a catalogue id. `tests/test_journal_shape.py` walks four scripts, not three: its
  `SCRIPTS` holds `delivery_state.py`, `merge_queue.py`, `run_delivery.py` and
  `skills/orchestrate-work/scripts/collab.py`. `tests/test_own_deliveries.py` pins the readers by position: the first
  three, `readers[-2]` (the test-module reader) and `readers[-1]` (the hosted service's).
- **V26-3983.** `check_ids` refuses an id in neither the base's catalogue nor the head's additions, naming both
  catalogues. `catalogue_additions` already knows the `alwaysRun` and `fallback` ids (it never counts one as added),
  but the refusal says nothing of them. `handoff` and `accept_named` both call `check_ids`.
- **V26-4063.** With no catalogue at all, `check_ids` refuses with "takes catalogue ids, and the binding declares no
  selection.catalogue", which names no fix. `skills/run-delivery/templates/lane-brief.md` names `[--checks <catalogue
  ids you ran>]` and explains it unconditionally; `lead_brief` fills the template and has no value for it.
- **V26-3671.** `reuse_lines` catches a `Stop` from `applies_lines` and returns one line, "checks: <error>, so whether
  a hand-off record applies isn't shown". `LeadAcceptChoosesChecksTests` in `tests/test_run_delivery_supervisor.py` has
  `test_acceptance_refuses_what_select_refuses_and_records_nothing`, which asserts the selection's refusal and not
  that line.
- **V26-3950.** `accept_named` hands `--requeue` to `requeue(c, key)` before it reads any other flag, so `--checks`,
  `--reason`, `--reuse`, `--why` and `--full-suite` are dropped without a word. `requeue` puts a stopped item back to
  `queued` and journals `handoff.requeued`. An earlier `leadSelection` at the same head stays on the item, but nothing
  prints it. `handed_additions` already reads the catalogue entries a candidate adds from the binding at its handed
  head; only the acceptance path uses it.
- **V26-3980.** `gate` stops at the first inline gate that fails, so later gates have no result. `gates_summary`
  refuses any record that did not pass every gate. `parse_blocked` takes `LABEL=REASON`; `handoff` writes the labels to
  the story's `blocked.json`, and they excuse in-app checks (`in_app_evidence`) and a silent PR reviewer
  (`PR_REVIEW_BLOCK`). `accept_named` lists each blocked label as a problem until `--accept-blocked LABEL` names it,
  then records "accepted blocked ..." in the `handoff.checked` notes. `handoff_records` already carries a failed
  record as evidence, so the queue never reads a failed gate as a pass.
- **V26-3435.** The binding's `alwaysRun` already holds `plan-record-fixtures`, the check the ticket's incident
  missed. The guide's "The check catalogue" section says to name every reader of a file under `selection.readers`,
  captured fixtures included; it does not say where a fixture check goes when no path list bounds what writes its
  records. The ticket's cited source, `docs/delivery/v26-3306-friction.md`, does not exist.
- **V26-3592.** `check <key> <ids>` runs named checks through `merge_queue.py run-checks` and keeps each record in the
  story's `checks.jsonl`; with no ids it refuses. No command proposes ids. `handoff` shows `--checks` and the kept
  records, and says nothing of a reader check the lane never ran. `ready_lens_checkout` runs only the binding's
  `prepare` commands (here `scripts/bootstrap-test-environment.py`, which installs the root page lane's packages, not
  `hosted/delivery-viewer`'s), and `review_prepare` prints the guards' records and nothing about readers. The hosted
  checks are catalogue entries whose shared root prerequisite is `hosted.install`.

## Scope

- **V26-3674.** One `selection.readers` entry maps the four scripts `tests/test_journal_shape.py` walks, and the
  kinds registry it checks them against, to `tests.test_journal_shape`, placed after the skill-prose reader so the
  position pins hold. A test proves it through the state tool's own resolver against this repository's binding, and
  holds the entry's paths equal to the test's `SCRIPTS` and `REGISTRY`. `docs/own-deliveries.md` names it.
- **V26-3983.** `--checks` naming an `alwaysRun` id drops it with a note (decision 1).
- **V26-4063.** The brief names `handoff --checks` only for a binding with a catalogue, and names its ids (decision
  2). The no-catalogue refusal from `handoff` says to drop `--checks`.
- **V26-3671.** One assertion, proven by the mutant the ticket names.
- **V26-3950.** `lead-accept --requeue KEY --checks ...` records the selection at the candidate's head before it
  re-queues, `--full-suite` clears it, and without either the re-queue prints what it keeps (decision 3).
- **V26-3980.** `gate --keep-going` runs every gate after a failure. `handoff --blocked gate:<id>=<reason>` hands off
  a failed gate as blocked, and `lead-accept` refuses it until `--accept-blocked gate:<id>` (decisions 4 and 5).
- **V26-3435.** The guide says where a record-comparing fixture check is declared, with a corpus pin, and
  `lead-accept`'s refusal shows what `select` will add for the diff (decision 6).
- **V26-3592.** `check <key> --proposed` prints the checks that read the story's diff and which have passed at HEAD.
  `handoff` names any it holds no record of, `lead-accept` notes them, and `review-prepare` prints the proposal and
  sets each lens checkout up for it (decisions 7 to 9).

## Decisions recorded here

Each is proposed, the operator's to rule on at approval.

1. **V26-3983: drop the id with a note.** An `alwaysRun` id named in `--checks` is taken out of the list, and one line
   says it runs on every candidate and needn't be selected. At acceptance the note also joins the `handoff.checked`
   notes. When nothing is left to select, the command refuses and says to name a catalogue id or pass `--full-suite`.
   Why: the check runs either way, so a refusal costs the lead a second acceptance and changes nothing the queue does.
   A `fallback` id is still refused as before.
2. **V26-4063: the brief names at most twenty ids.** With a catalogue of up to twenty ids the brief lists them. With
   more, it gives the count and says they are the ids under `selection.catalogue` in the binding. This repository's
   catalogue has 134. The ticket says "names the valid ids"; a brief with 134 ids buries the hand-off command.
3. **V26-3950: a re-queue applies every selection flag it is given.** `--checks` (with `--reason`, and `--reuse` with
   `--why`) goes through the state tool's `select` at the item's handed head, exactly as acceptance does, with the
   candidate's own catalogue entries read by `handed_additions`. `--full-suite` clears a standing selection, as
   acceptance does. This also settles V26-3842's first criterion in epic 6 as "applied", not "refused by name".
4. **V26-3980: the label is `gate:<id>`.** A bare gate id could equal an in-app check's name or requirement label,
   and one `--blocked` would then excuse both. The `gate:` prefix keeps the two apart. The ticket writes `--blocked
   <gate>: <reason>`; the existing form is `LABEL=REASON` and stays.
5. **V26-3980: `gate --keep-going`.** A hand-off blocked on one gate must still show every other gate passing, and
   `gate` stops at the first failure today. With `--keep-going` it runs them all, records each and still exits 1.
   Without it nothing changes. A failed guard is never blockable: it joins every selection, so the queue would fail
   it anyway.
6. **V26-3435: declared, not derived.** Nothing in a diff says which committed records its code would rewrite, so a
   derived proposal would guess. `selection.readers`, added after the ticket was filed, is the declared form of the
   ticket's "catalogue field that names what each check reads". The story takes the guide option, with its corpus
   pin, and also prints what `select` will add under the proposal, so a declared fixture check is seen before the
   lead accepts.
7. **V26-3592: a flag, not a new command.** `check <key> --proposed` prints the proposal and runs nothing; the lane
   then runs ids with `check <key> <ids>` as today. The proposal is the state tool's `resolve_selection` over the
   base's binding, the changed test modules and the story's own catalogue entries: the selection the lead's `select`
   makes.
8. **V26-3592: no new record field.** The hand-off message and its tracker post name each proposed check the lane
   holds no record of at the handed head. On the record, `lead-accept` derives the same list from the records the
   lane keeps in its checkout, the source the hand-off read, and writes it as a `handoff.checked` note. The
   alternative, an `unrun` member on `candidate.handed`, changes a journal kind's shape and would make this epic a
   release candidate.
9. **V26-3592: a lens checkout is set up by root prerequisites.** For the proposed checks, `review-prepare` runs in
   each lens checkout every catalogue prerequisite that has no prerequisite of its own, here `hosted.install`. That is
   what sets a service up from nothing; a build or a browser download on top of it the lens runs when it needs it.
   The alternatives are the whole prerequisite chain, which builds and downloads browsers in every lens checkout, or
   a new binding key, which changes the binding's shape.

## Out of scope

- How the queue selects checks: `resolve_selection`, the readers rule and `merge_queue.py` are not changed.
- V26-3812, reusing checks across a moved base from measured reads. The reader map is used as it stands.
- V26-3842's known-base-failure declaration, and V26-3652's formatting check, which epics 6 and 7 build on this one.
- The catalogue's contents, beyond the one reader entry of V26-3674.
- What a gate checks, and making a failed guard blockable.
- V26-3428's `cost` field and ceiling, which the program plan leaves out.

## Finish line

All of the following hold at the integration base's head when it merges into `main`.

1. With this repository's binding, the state tool's resolver adds `tests.test_journal_shape`, as `reads <path>`, for
   a diff touching any one of the four scripts its test walks or `journal-kinds.json`, and for no other path.
2. In this delivery's own record, the `check.selected` entry of a later story that changes `run_delivery.py` lists
   `tests.test_journal_shape` under `added`.
3. `lead-accept --checks` with an `alwaysRun` id and a catalogue id selects the catalogue id and prints that the
   other always runs.
4. A brief for a binding with no catalogue has no `--checks` in it, and `handoff --checks X` there refuses naming the
   missing catalogue and the fix.
5. The mutant returning `[]` from `reuse_lines` fails `LeadAcceptChoosesChecksTests`.
6. A re-queue with `--checks` leaves `leadSelection` holding those checks at the handed head; without it, the
   command prints the checks it keeps.
7. A failed gate named `gate:<id>` hands off, shows as blocked in the message, and is refused by `lead-accept` until
   `--accept-blocked gate:<id>`. An unnamed failed gate still refuses the hand-off.
8. `lead-accept` with no choice prints, under its proposal, each check `select` will add and why.
9. `check <key> --proposed` for a diff touching `skills/delivery-views/assets/line-map.js` names the hosted checks.
   A hand-off that holds no record of one says so, and the lead's `handoff.checked` notes carry it.
10. A lens checkout prepared for such a diff has run `hosted.install`, proven on a fixture binding, and this
    repository's binding resolves that set to exactly `hosted.install`.
11. Catalog, profiles and provenance are current, and the full suite passes on macOS with Python 3.11 inside
    `tests/suite-budget.json`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3983, V26-4063, V26-3671, V26-3950, V26-3980 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_declared_mechanics_corpus.py`, `tests/test_round_brief_template_corpus.py`, `catalog.json`, `profiles/` |
| 1 | 2 | V26-3674 | `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `docs/own-deliveries.md` |
| 2 | 1 | V26-3435, V26-3592 | `docs/own-deliveries.md`, `tests/test_own_deliveries.py` |

Seven stories edit `run_delivery.py`, and five of them edit `accept_named` or `handoff`, so they run in turn in lane
1. V26-3674 touches only this repository's binding, its pins and its page, and runs beside them. Lane 1 gains that
page and its pins once V26-3674 merges, for the sentences V26-3435 rewrites.

## Stories

### V26-3674. Map run_delivery.py to tests.test_journal_shape in the selection readers

Lane 2, tier 1, not blocked. Test-first. Files: `.agents/orchestration.json`, `tests/test_own_deliveries.py` and
`docs/own-deliveries.md`.

Add one `selection.readers` entry whose `paths` are the four scripts in `tests/test_journal_shape.py`'s `SCRIPTS`
and its `REGISTRY`, `skills/orchestrate-work/references/journal-kinds.json`, and whose `checks` is
`tests.test_journal_shape`. The test also reads every module under `tests/`; the entry leaves those out, a limit
recorded under Risks. Place it fourth, after the skill-prose reader and before the
test-module reader, so `StandingBinding`'s position pins hold unchanged. Add a sentence to the Checks section of
`docs/own-deliveries.md`. No code changes, and no shipped skill changes.

The proof is a resolver test, not a read of the entry: a plan reviewer asked for that. A lead's selection is what
`select` resolves, so the test calls the installed state tool's `resolve_selection` with this repository's binding, as
`test_a_changed_note_brings_the_corpus_check_and_only_a_note_does` does. The printed proposal names reader checks only
once V26-3435 lands; finish-line item 2 then shows it on a real candidate in this delivery.

Acceptance criteria:

1. `selection.readers` maps each script `tests/test_journal_shape.py` walks, and the kinds registry it reads, to
   `tests.test_journal_shape`.
2. For a diff touching any one of them, the state tool's resolver adds `tests.test_journal_shape`, as `reads <path>`.
3. A script added to the test's `SCRIPTS` without the reader entry fails a test that names it.

Test scenarios:

- Each of the five paths alone, and one beside an unrelated path: the check is added with `reads <that path>`.
- `docs/own-deliveries.md` and a test module alone: it is not added.
- The entry's `paths` equal the `SCRIPTS` values and `REGISTRY`, relative to the root, so a fifth script fails here
  first.
- The existing position pins (`readers[:2]`, `readers[2]`, `readers[-2]`, `readers[-1]`) and the integration
  recipe's test still pass.
- The Checks section names the new reader, pinned like its neighbours.

### V26-3983. Say why lead-accept --checks refuses an id that runs through alwaysRun

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md` and `tests/test_run_delivery.py`.

`check_ids` learns the binding's `alwaysRun` ids. One it is given is dropped from the returned list, and the caller
prints one line: the id runs on every candidate through `alwaysRun` and needn't be selected. `accept_named` adds the
line to its decisions, so the `handoff.checked` notes keep it. `handoff`, which shares `check_ids`, prints the same
line and leaves the id out of the checks it records. When every named id was dropped, `lead-accept` refuses, naming
them and saying to choose a catalogue id or `--full-suite`; `handoff` goes on with none. An id in no catalogue and
not in `alwaysRun` is refused exactly as today, and a `fallback` id with it. The `lead-accept` and `handoff` rows of
`SKILL.md` say so.

Acceptance criteria:

1. `lead-accept --checks` naming an `alwaysRun` id and a catalogue id selects the catalogue id, and prints that the
   other always runs and needn't be selected.
2. The note is in the acceptance's `handoff.checked` notes.
3. `--checks` naming only `alwaysRun` ids is refused, saying each always runs and what to pass instead.
4. An id in neither catalogue and not in `alwaysRun` is refused as before, naming both catalogues.

Test scenarios, in `AddedCatalogueEntryTests`, whose repository already declares `validate-registry` under
`alwaysRun`, with no new fixture:

- An `alwaysRun` id with a catalogue id: the catalogue id is returned, and the note names the other.
- Only `alwaysRun` ids, for `--checks` at acceptance: refused with the reason.
- An `alwaysRun` id beside an unknown id: refused for the unknown id, as today.
- A `fallback` id: refused as today.
- A no-change acceptance still refuses an unknown id (the existing case stays green).

And two at the commands, on a fixture `LeadAcceptChoosesChecksTests` already builds:

- `lead-accept --checks <alwaysRun id>,<catalogue id>`: accepted, the `leadSelection` checks are the catalogue id's,
  and the last `handoff.checked` entry's notes hold the always-runs note.
- `handoff --checks <alwaysRun id>` alone: it hands off, prints the line and records no named check. `lead-accept`
  with the same list is refused.

### V26-4063. Don't tell lanes to pass handoff --checks when the binding declares no selection catalogue

Lane 1, tier 1, after V26-3983. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/templates/lane-brief.md`, `skills/run-delivery/SKILL.md` and `tests/test_run_delivery.py`.

The template's hand-off command and its `--checks` paragraph become two fills that `lead_brief` supplies. With no
catalogue both are empty, so the brief never mentions `--checks`. With one, the command carries `[--checks <catalogue
ids you ran>]` and the paragraph names the ids, by decision 2. `check_ids`'s no-catalogue refusal, when `handoff`
calls it, says the binding declares no `selection.catalogue` and that the hand-off needs no `--checks`: run it again
without. From `lead-accept` the refusal keeps its present words.

Pins: `tests/test_declared_mechanics_corpus.py`, `tests/test_review_and_compounding.py`, `tests/test_lead_wait.py`
and `tests/test_orchestration_state.py` each pin phrases of the lane brief template. None pins the `--checks` text
today; the story re-reads them and moves any that its edit touches. `AddedCatalogueEntryTests` pins "declares no
selection.catalogue", which stays in the message.

Acceptance criteria:

1. A brief rendered for a binding with no catalogue does not contain `--checks`.
2. `handoff --checks X` on such a binding refuses, naming the missing catalogue and the fix: drop `--checks`.
3. A brief for a binding with a catalogue of up to twenty ids names them; with more, it gives the count and where
   they are declared.
4. `handoff --checks` with catalogue ids is accepted as today.

Test scenarios:

- No catalogue: the rendered brief, and the refusal's wording from `handoff`.
- A two-id catalogue: the brief names both; `handoff --checks` takes them.
- Exactly twenty ids: the brief lists all twenty.
- Twenty-one ids: the brief gives the count, not the list.
- A brief rendered twice is byte for byte the same.
- They reuse a fixture that already runs `lead-brief`, and the in-process `AddedCatalogueEntryTests` for the refusal.

### V26-3671. Pin lead-accept's line saying a hand-off record's applicability isn't shown

Lane 1, tier 1, after V26-4063. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

In `LeadAcceptChoosesChecksTests.test_acceptance_refuses_what_select_refuses_and_records_nothing`, after the
assertion on "the selection was refused", assert that the output holds "so whether a hand-off record applies isn't
shown". No production code changes. If the line is not printed in that case at the base, the lane says so to the lead
rather than changing `reuse_lines`.

Acceptance criteria:

1. The assertion is in that test, in the unknown-profile case.
2. With `reuse_lines` changed to return `[]` and that file's provenance digest refreshed, the test fails on the new
   assertion; restored, it passes.

Test scenarios: the test green at the base's code, and red under the mutant. `run_delivery.py` is a listed output,
so the mutant is planted with its digest refreshed through `scripts/update-provenance.py`, and both are restored: a
red run showing `release.source_validation` is a failed proof. The round's evidence names both runs.

### V26-3950. Keep the lead's focused checks when it re-queues a stopped candidate

Lane 1, tier 1, after V26-3671. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md` and `tests/test_run_delivery_supervisor.py`.

`accept_named` no longer returns to `requeue` before reading the selection flags. The same usage refusals apply as
at acceptance (`--checks` with `--full-suite`, `--reuse` without `--checks` or `--why`, a binding without
`selection.lead`). The order is fixed:

1. The stopped item is found, and refused as today when it isn't stopped, still waits for acceptance, or its branch
   moved.
2. With `--checks`, the ids are checked by `check_ids` against the base's catalogue and `handed_additions` at the
   item's head, then recorded through the state tool's `select` at that head, with the reason and any reuse grant.
   A refusal from `select` ends the command with the item still stopped and nothing written.
3. With `--full-suite`, a standing selection is cleared.
4. The item goes back to `queued` and `handoff.requeued` is journalled, as today.
5. The command prints what will run: the checks it selected, or the earlier selection it keeps (its checks, head and
   reason), or that none stands and the fallback or the provider's answer runs.

If step 4 is refused after step 2 wrote, the selection that stood before is put back, or the new one cleared, as a
refused acceptance does. `requeue` gains no journal write, so `tests/test_journal_shape.py`'s inventory line for it
is unchanged. The `lead-accept` row of `SKILL.md` shows the flags `--requeue` takes.

Acceptance criteria:

1. A re-queue with `--checks` leaves the item `queued` with `leadSelection` set to those checks at the candidate's
   head, and one `check.selected` entry.
2. A re-queue without `--checks` keeps an earlier lead selection at that head, and prints the checks it keeps.
3. A check id that only the candidate's own binding catalogues is accepted, read from the binding at the candidate's
   head, not the lead checkout's.
4. A re-queue with `--full-suite` clears a standing selection, and says the fallback runs.
5. A `--checks` the state tool refuses leaves the item stopped and the record unchanged.

Test scenarios, on `LeadAcceptChoosesChecksTests`' kept fixture, stopped by a failing fixture check:

- Re-queue with `--checks`: the selection, its journal entry, and the queue's run by it (`checkSelection.by` is
  `lead`).
- Re-queue with none, after an accepted selection: the printed line names the kept checks, and the record's
  selection is unchanged.
- Re-queue with none and no selection: the line says the fallback runs.
- An id the story's head adds: accepted on re-queue.
- An unknown id, and `--checks` with `--full-suite`: refused, the item still stopped, the journal byte for byte.
- Interrupted between the selection and the re-queue (the selection written, the item still stopped): running the
  same command again completes it, with one selection standing.
- The branch moved off the handed head: refused before any selection is written.
- Re-queue with `--full-suite` after an accepted selection: `leadSelection` is gone, one `check.selection.cleared`
  is journalled, the output says the fallback runs, and the queue's `checkSelection` is the fallback's.
- Re-queue with `--checks X --reuse X --why <text>`: the recorded selection carries the grant.
- The ids pass `check_ids` and `select` itself refuses, as with `--reuse` naming a check the hand-off carries no
  record of: the item is still `stopped`, any earlier `leadSelection` is unchanged, and the journal is byte for byte.
- In process, with the re-queue write made to refuse after the selection was written: the selection that stood
  before is restored.

### V26-3980. Let a lane hand off with a gate the lead has accepted as blocked

Lane 1, tier 1, after V26-3950. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md`,
`skills/run-delivery/references/config.md` and `tests/test_run_delivery.py`.

- **`gate --keep-going`.** After a gate fails, the remaining gates still run, each recorded in `gates.json`. That
  holds for a gate named by a binding check id too: such gates run as one `run-checks` group, and a failure in the
  group no longer ends the gates after it. The record says `passed: false` and the command exits 1. The in-app
  build is stamped only when every gate passed, as now. A failed guard still ends the run before any gate.
- **`handoff`.** `--blocked gate:<id>=<reason>` names a declared gate. `gates_summary` takes the blocked labels and
  passes a record at the head in which every gate has a result and each one that did not pass is named. Its line
  then reads each gate as `ok` or `BLOCKED` with the reason, and that line is in the message and the tracker post.
  It refuses, naming the gate, when the label names no declared gate, a guard, a gate that passed at the head, or a
  gate with no result at the head (and then says to run `gate --keep-going`). A failed gate no label names refuses
  the hand-off as today, and the refusal now names the failed gates and the label that would block each.
- **`lead-accept`.** It reads the labels from the lane's `blocked.json` at the handed head, as it does now, and hands
  them to `gates_summary`. The existing loop then lists `gate:<id>` as the lane's block and refuses until
  `--accept-blocked gate:<id>`, which records "accepted blocked ..." in the `handoff.checked` notes: the lead's
  journalled decision. The queue runs its own checks unchanged, and the gate's failed record travels as evidence, so
  nothing reuses it as a pass.
- A `gate:` label is left out of the in-app lines `in_app_evidence` prints.
- The brief's hand-off section, the `gate`, `handoff` and `lead-accept` rows of `SKILL.md`, the usage text at the
  top of `run_delivery.py` and `config.md`'s gates text say so.

Acceptance criteria:

1. A failed gate named under `--blocked gate:<id>=<reason>` hands off, and the message and tracker post show it
   blocked, not passed.
2. `lead-accept` refuses that hand-off until `--accept-blocked gate:<id>`, and the acceptance is in the
   `handoff.checked` notes.
3. A failed gate that no label names still refuses the hand-off.
4. A label naming a gate that passed, a guard, an undeclared gate, or a gate with no result at the head is refused,
   and nothing is handed off.

Test scenarios:

- Two gates, the first failing: `gate` stops at it; `gate --keep-going` records both and exits 1.
- The failed gate named: the hand-off succeeds; accept without the flag is refused and records nothing; with it,
  accepted. The printed hand-off and the tracker post hold `<failed id> BLOCKED` with the reason and `<other id>
  ok`, and do not hold `<failed id> ok`. The in-app lines hold no `BLOCKED gate:<id>` line, while an in-app label
  beside it still prints.
- A gate named by check id failing in a group, with an inline gate after it: `--keep-going` records the inline gate
  too.
- The failed gate not named; two failed gates with one named: refused, naming the unnamed one.
- A label for a passed gate, for a guard, for no gate: refused.
- Gates run without `--keep-going`, the later gate with no result: refused, naming the flag.
- HEAD moved after the gate run: refused as today, whatever is blocked.
- A `--blocked` in-app label and `pr-review` behave as before, alone and beside a gate label.
- The in-process cases build no repository; the one end-to-end case reuses a class that already hands a story off.

### V26-3435. Propose the test modules that read what a candidate's code writes when the lead selects its checks

Lane 1, tier 2, after V26-3980 and V26-3674. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`docs/own-deliveries.md`, `tests/test_declared_mechanics_corpus.py`, `tests/test_own_deliveries.py` and
`tests/test_run_delivery_supervisor.py`.

- **The guide.** The Readers entry of "The check catalogue" gains the rule: a check that compares committed records
  with what the code writes today is declared as a reader of the paths of the code that writes them, and where no
  path list bounds its writers it belongs in `alwaysRun`. `tests/test_declared_mechanics_corpus.py` pins the
  sentence.
- **The proposal.** One helper answers "what does `select` add for this diff". It first applies the state tool's
  `catalogue_problems` to the binding, as `select_checks` does, and gives those problems as the line's reason. Only
  otherwise does it call `resolve_selection` with the proposed ids, the binding the acceptance already reads and the
  candidate's changed paths. `lead-accept`'s refusal prints one more line under `proposed:`, naming each added check
  and its reason. The `--checks` it proposes is unchanged, since `select` adds the rest whatever the lead names. When
  the helper cannot answer, the line gives its reason, and the proposal is still printed. V26-3592 reuses the
  helper.
- `docs/own-deliveries.md`'s sentence on what the refusal prints, and the `lead-accept` row of `SKILL.md`, follow.
  This repository's binding is not changed: `plan-record-fixtures` is already in `alwaysRun`.

Acceptance criteria:

1. The guide says where a record-comparing fixture check is declared, a reader of the writing code's paths or
   `alwaysRun`, and a corpus pin holds that wording.
2. A candidate whose diff touches a path a reader names gets, under its proposal, a line naming that reader's check
   and the path it reads.
3. The line names the guards too, each as a guard, and is absent for a binding with no catalogue.
4. A resolver failure prints its reason on that line and never hides the proposal.

Test scenarios, on `LeadAcceptChoosesChecksTests`, whose fixture already takes `readers`:

- A reader of the changed file: the line names its check with `reads <path>`; the `proposed:` line is as before.
- No reader matches, on a binding with a guard: the line names the guard, as `a guard`, and nothing else. The
  fixture's `selection` takes a `guards` setting for it, as it takes `readers`.
- No reader matches and no guard is declared: the line is absent.
- The binding's catalogue is invalid (the unknown-profile case): the reason is on the line under `proposed:`, not
  merely somewhere in the output, and the proposal stays.
- The printed line against the record: after the refusal, the acceptance with the proposed `--checks` journals a
  `check.selected` entry whose `added` list holds the same ids and reasons the line named.
- A refused acceptance still records nothing.
- The corpus pin is proven red by rewording the guide sentence with its provenance digest refreshed, then restored.

### V26-3592. Run the checks that read a changed file before the queue does, and prepare lens checkouts for them

Lane 1, tier 2, after V26-3435. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md`, `docs/own-deliveries.md`,
`tests/test_run_delivery.py` and `tests/test_run_delivery_supervisor.py`.

- **The proposal.** `check <key> --proposed` reads the story's diff from its merge base with the delivery base to
  HEAD, and prints what V26-3435's helper returns for it: the changed test modules, the guards, each reader's check
  with the path it reads, and the story's own catalogue entries. A prerequisite is named with the check that needs
  it. Each line says whether the lane keeps a record of that check that passed at this head's tree, from
  `kept_records`, so a guard the gate ran counts. It ends with the one `check <key> <ids>` command that runs the
  rest. It runs nothing, needs no review round and no clean checkout beyond a commit, and exits 0. `--proposed` with
  ids is a usage error.
- **`review-prepare`** prints the same proposal for the round's candidate, after the guards' lines. It never refuses
  a round for an unrun check: the lane decides.
- **`handoff`** names each proposed check it holds no record of at the handed head's tree, in the message and in the
  tracker post. It refuses nothing for it. `lead-accept` derives the list again from the records the lane keeps in
  its checkout, read with `kept_records` as it reads the lane's gate run and blocked labels, prints it, and writes
  it as a `handoff.checked` note (decision 8). It does not read the queue item's evidence for this: that carries no
  record of a check the story's own catalogue entry adds or `reuse.exclude` names, so a list drawn from it would
  name checks the lane ran.
- **Lens checkouts.** `ready_lens_checkout` also runs the root prerequisites of the proposed checks (decision 9), in
  catalogue order, each in its `cwd` under the checkout, with the binding's `environment`, bounded by its
  `timeoutSeconds`. The prepared stamp records the ids set up, so a later round whose diff newly reads a service runs
  only what is missing, and a dependency change re-runs them with the prepare commands. A setup step that fails
  stops `review-prepare`, naming the check and the end of its output, before the round is journalled. The stamp is
  written last, as now, so an interrupted preparation is redone. The round brief's checks fill names the reader
  checks with each one's `cwd` and argv, and which the checkout is set up for.
- The lane brief tells lanes to run `check <key> --proposed` before their first round, and the `check`,
  `review-prepare`, `handoff` and `lead-accept` rows of `SKILL.md` and the Checks section of `docs/own-deliveries.md`
  follow. No command is added, so `test_every_command_the_guide_names_exists` needs nothing.

Acceptance criteria:

1. For a story that changes `skills/delivery-views/assets/line-map.js`, `check <key> --proposed` names the hosted
   checks, each with the path it reads.
2. The proposal is printed before any review round exists, and `review-prepare` prints it with which checks have
   passed at the candidate.
3. A hand-off that holds no record of a proposed check at its head names it in its message and tracker post, and the
   lead's `handoff.checked` notes carry it.
4. A lens checkout for a story whose diff a service's checks read has that service's root prerequisite run in it, so
   `hosted.test` can run there.
5. A setup step that fails stops `review-prepare`, naming it, with no round journalled.
6. The checks the queue selects are unchanged.

Test scenarios:

- The proposal for a diff a reader names, one it doesn't, and one that adds a catalogue entry; with and without a
  passing record at the head; a record at an ancestor counts as not run at the head.
- A failed record at the head: the line says the check has not passed, and the closing `check <key> <ids>` command
  includes it.
- `check <key> --proposed` with ids: a usage error, and nothing runs.
- With this repository's binding and `line-map.js` changed, the proposal holds the nine hosted ids and the setup set
  is exactly `hosted.install`. This is an in-process read of the binding; nothing is installed.
- A fixture binding whose root prerequisite declares a non-root `cwd` and writes an ignored marker relative to its
  working directory, recording in it a variable from the binding's `environment`. After `review-prepare` the marker
  is at `<checkout>/<cwd>/<marker>` in every lens checkout and absent at the checkout root, it holds the variable,
  the checkout is clean, and a second round does not run it again. `review-prepare`'s output holds the proposal
  line for the reader's check, with `reads <path>` and whether it passed at the candidate, and the written
  `brief-r1-*.md` names that check with its `cwd` and argv and says the checkout is set up for it.
- A later round whose diff newly touches the reader's path runs the setup then.
- A failing setup step: `review-prepare` exits non-zero naming it, no `review.started` is journalled, and the next
  `review-prepare` runs the setup again.
- A hand-off with one proposed check unrun, one whose only record is failed and one whose record is at an ancestor:
  all three are named in the message, the tracker post and the `handoff.checked` note. With all run: no line and no
  note.
- A check the story's own catalogue entry adds, run and passed at the head: no line and no note for it.
- A binding with no catalogue: `--proposed` says there is nothing to propose, and the other commands print nothing
  new.
- The lens cases extend `test_a_lens_checkout_gone_between_rounds_is_made_and_prepared_afresh` and
  `test_what_makes_a_lens_checkout_prepare_again`; the hand-off case reuses `LeadAcceptChoosesChecksTests`' fixture.

### V26-4130. Keep a stopped run's passed checks when the lead re-queues the candidate at the same head

Lane 1, tier 2, after V26-3950. Added mid-delivery: A re-queue at the same head reruns every check, though the stopped run passed most of them minutes earlier; V26-3983's re-queue after one load-sensitive failure reran about 15 minutes of passed checks. The operator asked to include it in the program, and it builds on V26-3950's re-queue

### V26-4138. Draw a running integration suite on the Now page as a live run, and keep its own checkout out of Needs you

Lane 1, tier 2, after V26-3592. Added mid-delivery: While the lead's integration suite runs, the Now page shows Suite as done and says the change request comes next, and it lists the suite's own checkout as a blocker holding the finish; the operator asked to add it to this delivery after seeing V26-4115's close-out

## Tracker changes before setup

`lead-setup` drafts each story's criteria from its ticket. The ticket template's eight required sections are Summary,
Scope, Acceptance Criteria, Test Scenarios, Execution Posture, Expected Sensors, Compounding Opportunity and
Dependencies. Where a section is added below, its text is this plan's for that story.

- **V26-3674.** Add Scope, Test Scenarios, Execution Posture (`test-first`), Expected Sensors, Compounding Opportunity
  (`None expected`) and Dependencies (`None`). Say four scripts, adding `collab.py`, and the kinds registry. Replace
  the Acceptance Criteria with:
  1. `.agents/orchestration.json`'s `selection.readers` maps each script `tests/test_journal_shape.py` walks
     (`run_delivery.py`, `merge_queue.py`, `delivery_state.py` and `collab.py`), and the kinds registry it reads
     (`journal-kinds.json`), to `tests.test_journal_shape`.
  2. For a diff touching any one of them, the state tool's resolver, which makes the lead's selection, adds
     `tests.test_journal_shape` as a reader of that path.
  3. A script added to the test's `SCRIPTS` without the reader entry fails a test that names it.
- **V26-3983.** Add Compounding Opportunity (`None expected`). Remove "Optionally" from Scope. Replace the
  Acceptance Criteria with:
  1. `lead-accept --checks` naming an `alwaysRun` id and a catalogue id selects the catalogue id, and prints that the
     other always runs and needn't be selected.
  2. The note is in the acceptance's `handoff.checked` notes.
  3. `--checks` naming only `alwaysRun` ids is refused, saying each always runs and what to pass instead.
  4. An id in neither catalogue and not in `alwaysRun` is refused as before, naming both catalogues.
- **V26-4063.** Add two criteria to the two it has:
  3. A brief for a binding with a catalogue of up to twenty ids names them; with more, it gives the count and where
     they are declared.
  4. `handoff --checks` with catalogue ids is accepted as today.
- **V26-3671.** Add Scope, Test Scenarios, Execution Posture (`characterization-first`), Expected Sensors
  (`tests.test_run_delivery_supervisor`), Compounding Opportunity (`None expected`) and Dependencies (`None`).
  Replace the second criterion with:
  2. With `reuse_lines` changed to return `[]` and that file's provenance digest refreshed, the test fails on the
     new assertion; restored, it passes.
- **V26-3950.** Rename Problem to Summary and fold Outcome into it. Add Scope, Test Scenarios, Compounding
  Opportunity (`None expected`) and Dependencies (`None`; epic 6's V26-3842 builds on it). Add to the Acceptance
  Criteria:
  4. A re-queue with `--full-suite` clears a standing selection, and says the fallback runs.
  5. A `--checks` the state tool refuses leaves the item stopped and the record unchanged.
- **V26-3980.** Add Compounding Opportunity (`None expected`). In Scope, write the flag as `--blocked
  gate:<id>=<reason>` and add `gate --keep-going`. Replace the Acceptance Criteria with:
  1. A failed gate named under `--blocked gate:<id>=<reason>` hands off, and the message and tracker post show it
     blocked, not passed.
  2. `lead-accept` refuses that hand-off until `--accept-blocked gate:<id>`, and the acceptance is in the
     `handoff.checked` notes.
  3. A failed gate that no label names still refuses the hand-off.
  4. A label naming a gate that passed, a guard, an undeclared gate, or a gate with no result at the head is refused,
     and nothing is handed off.
- **V26-3435.** Add Test Scenarios, Execution Posture (`test-first`), Compounding Opportunity (`None expected`) and
  Dependencies (V26-3674, for the files it shares). Remove the Source line, whose file does not exist. Rewrite Scope
  to the guide rule and the line under the proposal. Add `tests.test_declared_mechanics_corpus` and
  `tests.test_run_delivery_supervisor` to Expected Sensors. Replace the Acceptance Criteria with:
  1. The guide says where a record-comparing fixture check is declared, a reader of the writing code's paths or
     `alwaysRun`, and a corpus pin holds that wording.
  2. A candidate whose diff touches a path a reader names gets, under its proposal, a line naming that reader's
     check and the path it reads.
  3. The line names the guards too, each as a guard, and is absent for a binding with no catalogue.
  4. A resolver failure prints its reason on that line and never hides the proposal.
- **V26-3592.** Add Test Scenarios and Dependencies (V26-3435, whose helper it reuses). Fold the comment of
  2026-11-19 into Scope: the proposal is usable before any round, and `review-prepare` prints it. Name the command
  `check <key> --proposed`. Replace the Acceptance Criteria with:
  1. For a story that changes `skills/delivery-views/assets/line-map.js`, `check <key> --proposed` names the hosted
     checks, each with the path it reads.
  2. The proposal is printed before any review round exists, and `review-prepare` prints it with which checks have
     passed at the candidate.
  3. A hand-off that holds no record of a proposed check at its head names it in its message and tracker post, and
     the lead's `handoff.checked` notes carry it.
  4. A lens checkout for a story whose diff a service's checks read has that service's root prerequisite run in it,
     so `hosted.test` can run there.
  5. A setup step that fails stops `review-prepare`, naming it, with no round journalled.
  6. The checks the queue selects are unchanged.

## Shared resources

- **`run_delivery.py`.** Only lane 1 edits it, one story at a time. `check_ids` is V26-3983's then V26-4063's.
  `accept_named` is edited by V26-3983, V26-3950, V26-3980, V26-3435 and V26-3592, and `handoff` by V26-3980 and
  V26-3592, in that order. Epic 1 runs beside this epic and edits `integration_checkout` and `setup_head`, which no
  story here touches; the second of the two epics to merge takes the first's at its integration step.
- **`docs/own-deliveries.md` and `tests/test_own_deliveries.py`.** Lane 2's until V26-3674 merges, then lane 1's.
- **`provenance.lock.json`.** A declared regenerable output: each story that changes a listed file refreshes it with
  `scripts/update-provenance.py`, and no lane owns it. On a conflict confined to the lock, take either side and run
  the writer, as AGENTS.md says. The queue lands one story at a time.
- **`catalog.json` and `profiles/`.** Lane 1's. A story changes them only when its change adds or rewords a line the
  run-delivery entry carries.
- **Corpus pins outside the lanes' files.** A pin that moves in `tests/test_review_and_compounding.py`,
  `tests/test_lead_wait.py` or `tests/test_orchestration_state.py` is taken at acceptance with `lead-accept --take`.
- **The machine.** Gate and check runs claim slots through `gate` and `check`. Test servers bind port 0 and are
  stopped by recorded pid.
- **Sensors against the base.** `tests.test_own_deliveries` reads the binding and `docs/own-deliveries.md`, so lane
  1 runs it again at the base once V26-3674 has merged.

## Record shape and release

This epic adds no journal kind, no record field, no delivery-file field and no binding key. What it adds:

- one `selection.readers` entry in this repository's own binding, which is data under an existing key and is not
  shipped;
- two flags, `check --proposed` and `gate --keep-going`;
- the `gate:<id>` label, held in the lane's `blocked.json` and the acceptance log beside in-app labels, and a member
  of the lens checkout's prepared stamp, both files of a checkout and not of the record;
- prose in `handoff.checked` notes, which is an existing list.

So it needs no release candidate of its own, and the change is a minor version. It goes out in wave 1's release with
epic 1. Decision 8's alternative would change `candidate.handed` and make it a candidate.

This repository's deliveries run the installed generation, so the epic's own lanes use today's commands. The reader
entry of V26-3674 takes effect as soon as it is on the integration base; everything else is proven by tests and used
once the release is applied.

## Sensors

- **V26-3674:** `.venv/bin/python -m unittest tests.test_own_deliveries.StandingBinding`, then
  `.venv/bin/python scripts/run-tests.py --workers 4 -p test_own_deliveries.py` and `-p test_journal_shape.py`.
- **V26-3983, V26-4063:** `.venv/bin/python -m unittest tests.test_run_delivery.AddedCatalogueEntryTests`, then
  `-p test_run_delivery.py`; for the brief, `-p test_declared_mechanics_corpus.py`.
- **V26-3671, V26-3950, V26-3435:** `.venv/bin/python -m unittest
  tests.test_run_delivery_supervisor.LeadAcceptChoosesChecksTests`; V26-3950 also `-p test_merge_queue.py` and
  `-p test_journal_shape.py`; V26-3435 also `-p test_declared_mechanics_corpus.py` and `-p test_own_deliveries.py`.
- **V26-3980, V26-3592:** `-p test_run_delivery.py` and `-p test_run_delivery_supervisor.py`; V26-3592 also
  `-p test_round_brief_template_corpus.py` and `-p test_own_deliveries.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, and the binding's guards, which run at `gate`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11.

The budget is not raised. Every new case rides a fixture its class already builds:
`LeadAcceptChoosesChecksTests`' kept fixtures, `AddedCatalogueEntryTests`' in-process repository, and the lens
checkout cases of `RunDeliveryCharacterizationTests`. No story adds a test module, a class that builds a new
delivery, or a serial unit. If the run goes over, the story that tipped it makes its cases cheaper in the same change.

## Approval handoffs

1. The operator rules on decisions 1 to 9 and approves this plan after its review aligns.
2. The tracker edits above are made before `lead-setup`, by the operator or with their say-so.
3. The integration change request into `main` is merged by the operator. The wave's release is cut at the batch
   boundary, with epic 1.

## Risks

- **The ticket for V26-3674 counts three scripts; the test walks four.** The plan maps all four. If `collab.py` was
  left out on purpose, the operator says so and the pin against `SCRIPTS` is dropped.
- **The reader entry leaves out the test modules `tests.test_journal_shape` reads.** That test also walks every
  `tests/**/*.py`, to hold that no test journals a sentence. Naming them would add the check to nearly every
  story's selection, so V26-3674 leaves them out: a test-only change that journals a sentence still reaches the base
  without the check, and the full suite catches it. The kinds registry is covered. Widening it is the operator's
  call.
- **Open question: the page lane in V26-3592's first criterion.** The ticket says the proposal names the hosted
  checks "alongside the page lane". No reader maps `skills/delivery-views/assets/**` to
  `tests.test_delivery_views_page`, and adding one changes what the queue selects, which the ticket puts out of
  scope. The plan drops those words from the criterion. Adding that reader is a one-entry change like V26-3674's,
  and is the operator's call.
- **V26-3671's case was read, not run.** The line should print there, because the queue's reader refuses the same
  binding. If it doesn't, the story reports it instead of forcing the assertion.
- **Lens setup costs time.** `hosted.install` is an `npm ci` in each lens checkout, once per story whose diff the
  hosted checks read, since ignored files are kept across rounds. It runs outside a machine claim, as the prepare
  commands do.
- **A `--keep-going` gate run is longer.** It is opt-in, and only a lane about to hand off blocked needs it.
- **Epics 6 and 7 build on this.** Epic 6's plan should take V26-3842's first criterion as met by V26-3950. Epic 7's
  formatting refusal joins `gates_summary` as V26-3980 leaves it.
- **Two sources named by tickets are stale.** V26-3435 cites a document that does not exist, and V26-3592's former
  parent, V26-3553, is still open in the backlog. Neither changes the work.
- **`run_delivery.py` is shared with epic 1.** The functions differ, but both epics refresh the same provenance
  digest, so the second to integrate re-runs the writer.
