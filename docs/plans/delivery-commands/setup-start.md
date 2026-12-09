---
title: Start a delivery from where the work is - Plan
type: feat
date: 2026-12-08
topic: setup-start
reviewSlug: delivery-commands-setup-start
execution: code
status: approved
approved: 2026-12-08
---

# Start a delivery from where the work is - Plan

## Goal

`lead-setup --integration` starts a delivery from where the work already is. It runs from any checkout at the target's
tip, merges named branches and open change requests into the new base before it drafts, and can cut the base from
another epic's unmerged candidate. Its untracked-file check compares real paths, and a test proves where it stages the
binding.

This is epic 1 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4111. Its
stories are V26-3860, V26-3639, V26-3840, V26-4061 and V26-3475.

## How it works today

These facts were read from main at `16e8f879`, in `skills/run-delivery/scripts/run_delivery.py`.

- **The path.** `lead_setup` with `--integration` calls `integration_checkout`, which finds or creates the lead
  checkout and returns it with the target. `draft_delivery` then drafts there, and `add_tracker_publisher` points that
  checkout's binding at the new base.
- **The target** is the `base.ref` of the binding in the checkout setup runs in. The new base must differ from it and
  match a served base.
- **A new base** (no lead checkout, no local or remote branch of that name) is cut at `setup_head`'s answer: the HEAD
  of the checkout setup runs in. Before that, `integration_checkout` refuses unless that checkout's current branch is
  the target ("start integration setup on main"). The plan must exist at that HEAD, and the key must have no delivery
  file there.
- **Nothing compares HEAD with the remote.** A standing checkout behind `origin/<target>`, or ahead of it with
  unpushed commits, is accepted, and the base is cut from it.
- **An existing branch** resumes only when its tip holds a matching delivery file and binding (`integration_matches`).
  Otherwise: "already exists without a matching integration setup". The branch-name refusal above runs before this,
  so a resume also needs a checkout on the target.
- **An existing lead checkout** goes through `verify_integration_checkout`. It resumes a matching setup, and completes
  an interrupted first draft when the binding still names the target and the checkout's HEAD is an ancestor of the
  local branch `refs/heads/<target>`.
- **V26-3860.** `setup_head` reads `git status --porcelain --untracked-files=all` line by line and compares
  `line[3:]` with the guarded paths. Without `-z`, git C-quotes a path with a space or a non-ASCII character, so a
  guarded path with one never matches: it is printed under "left alone" and setup goes on. The guarded paths are the
  delivery file, the lane brief, `.agents/orchestration.json`, `.agents/run-delivery.json` and its legacy name,
  `.agents/delivery-views.json` and `harness.config.ts`.
- **V26-3639, the shipped half.** V26-3841 (commit `be06b64`) made `setup_head` refuse only a tracked change and an
  untracked file at a guarded path, and name every other untracked file as left alone.
  `test_integration_setup_runs_beside_untracked_files_it_never_reads` in `tests/test_run_delivery.py` pins it. The open
  half is the branch-name refusal.
- **V26-3840.** `lead-setup` has no option that names a start or a ref to merge. Its options are `--base` or
  `--integration`, and the drafting options.
- **V26-4061.** The delivery file gets `baseBranch` and `integrationTarget` and nothing about where the base was cut.
  `lead_init` copies the target into the record's `meta.integration` (`base`, `target`, `remote`; the schema allows no
  other key). `lead_integrate` journals `integration.merged`, `review.round`, `integration.requested` and
  `integration.landed` against that target and knows nothing of a stack.
- **V26-3475.** `add_tracker_publisher` stages the rewritten binding in a `TemporaryDirectory` under the worktree's own
  git metadata (the folder of `lane_base_file`) and moves it into place with `os.replace`.
  `test_integration_setup_runs_the_full_suite_and_closes_from_its_own_record` in
  `tests/test_run_delivery_supervisor.py` simulates the interruption by planting a file at
  `run-delivery/integration-setup-interrupted/orchestration.json` under the git directory. It never sees where
  production stages.
- **Other status readers.** Eleven other calls read `git status --porcelain`: in `clean_head`, `review_prepare`,
  `plan_checkout_problem`, `lead_plan_checkout`, `clean_story`, `lead_close` (twice), `align_operator`, `retire_lead`,
  `stale_suite_checkout` and `committed_plan`. Each only asks whether the output is empty, or prints it. None compares
  a path. The `git worktree list --porcelain` readers compare paths, and git does not quote those (checked with git
  2.43 on a path with a space and an accent).

## Scope

**One rule for what setup accepts.** The three stories that loosen the start build one rule, in one new function
(`setup_start`, new), not three patches:

1. **The checkout** setup runs in identifies the target and its settings. Its HEAD must be the fetched remote
   target's tip, on any branch or detached. It must be clean as `setup_head` judges it today. (V26-3639)
2. **The start** is the commit the new base is cut at. It is the fetched remote tip of one named branch: the target,
   or with `--stacked-on BRANCH` another epic's candidate. (V26-4061)
3. **Additions** are merges setup makes itself, from `--merge REF`, in the order given. Nothing else reaches the base
   before the draft. (V26-3840)
4. **The plan and the key** are checked on the resulting tree: the plan must exist there, and the key must have no
   delivery file there.
5. **A resume** asks nothing of the checkout's HEAD or branch. It needs a matching setup at the branch's tip or in the
   lead checkout, as today.

Per story:

- **V26-3860.** `setup_head` reads the status with `-z` and compares exact paths. It prints paths unquoted.
- **V26-3639.** Rule 1 and rule 5 replace the branch-name refusal. The history checks of an interrupted first draft
  read the remote target, not a local branch of that name. The shipped half is not reopened.
- **V26-3840.** `--merge REF`, repeatable, and rule 3 and rule 4. The delivery file records the merges.
- **V26-4061.** `--stacked-on BRANCH` and rule 2. The delivery file records the stack. `lead-integrate` says where a
  stacked delivery stands against its target. The orchestration guide documents stacked epics.
- **V26-3475.** The interruption test observes production's staging folder. No production change.

## Decisions recorded here

The program plan's decisions bind this plan. Its decision 5 leaves each item's own either-or to its epic's plan. Each
decision below is proposed, the operator's to rule on at approval.

1. **One start rule, as Scope states it.** The checkout names the target, one named branch's remote tip is the start,
   and only setup's own merges are added. Why: each story then adds one input to the same rule, and epic 3's V26-3629
   reads the same function.
2. **HEAD must be the remote target's tip, on the target branch too.** Today a standing checkout behind or ahead of the
   remote is accepted. V26-3639's c3 says such a checkout "is still refused", which is not what the code does. This
   plan makes it true: the refusal names the tip and the checkout's HEAD. Why: a base cut from a stale or unpushed
   target is the defect the tip rule exists to stop, and a rule with a branch-name exception is two rules. The other
   choice is to keep accepting any HEAD on the target branch.
3. **Cleanliness is checked before the tip.** A dirty checkout is told about its files first. Why: the existing cases
   that commit without pushing and then expect the cleanliness refusal keep their meaning.
4. **The other `git status --porcelain` readers are out of V26-3860.** None compares a path, so none shares the
   defect. The story's hand-off lists them as checked, which is the note its Compounding Opportunity asks for.
5. **One option, `--merge`, covers both of V26-3840's scope items.** A plan on an unmerged branch reaches the base by
   merging that branch, like any other named work. There is no separate option for "the plan's ref". Why: the story's
   own case is a plan change request that had to be merged first, and one option keeps rule 3 whole.
6. **What `--merge` takes.** A branch on the remote, or a change request's address, which the forge adapter's `get`
   resolves to its head and which must be open. A branch that exists only locally is refused. Why: lanes and
   reviewers read the base from the remote, so what it holds must be reachable there.
7. **Each merge is a merge commit, and all are made before the branch or the lead checkout exists.** A conflict or an
   interruption then leaves no branch, no checkout and no file. Why: "writing nothing" needs no cleanup to be true,
   and nothing half-merged is left to resume.
8. **A stack is named by branch: `--stacked-on BRANCH`, not a free start commit.** The start is that branch's remote
   tip. It is refused when it is the target, the new base, not on the remote, or shares no history with the target.
   A branch cut by hand, with no setup on it, stays refused, and the refusal names `--stacked-on`. Why: a named branch
   is what the record and the hub can show, and adopting a hand-cut branch would accept commits nobody named.
9. **The integration step names the stack. It does not wait on it.** V26-4061's scope says the change request into
   the target "waits on, or names" the other epic's merge, with no criterion. This plan takes "names":
   `lead-integrate merged` and `lead-integrate requested` print whether the fetched target holds the stacked-on head.
   Neither refuses. Why: a stacked-on epic that was squash-merged is never an ancestor of the target, so a refusal by
   ancestry would hold every squash-merging adopter forever, and recognising a squash is epic 3's subject. A step that
   waits is left out (see Out of scope).
10. **The stack and the merges are delivery-file fields, not record fields.** `stackedOn` and `mergedAtSetup`. The
    record's `meta.integration` is unchanged, and `lead-integrate` reads `stackedOn` from the delivery file. Why: the
    record's schema allows no other key there, and a record-shape change would make this epic a release candidate
    for one printed line.
11. **Setup never writes the program plan.** The plan's `Cut from` column stays the only place a program records a
    stacked base, as plan-work says. Setup prints the branch to write there. See Record shape and release.
12. **V26-3475 runs in its own lane.** It edits one test module no other story edits, and changes no production code.
13. **On a resume, the delivery file is the record of the merges.** A rerun with no `--merge` resumes. A rerun with
    `--merge` resumes only when its refs are the recorded ones, the same refs in the same order. A different ref, a
    subset, a longer list or a reordered list is refused, naming the recorded list, and changes nothing. Before the
    delivery file exists nothing records them, so the rerun must name the refs the checkout's merges hold, in the same
    order: fewer, more, others or another order is refused, and none is refused when the checkout holds merges. A plain
    setup interrupted before its delivery file still resumes with no `--merge`. Why: order is part of the history the base holds, and a rerun must
    never read as having changed it.
14. **On a resume, `stackedOn` is the record of the stack.** A rerun with no `--stacked-on` resumes from the recorded
    branch. A rerun naming the recorded branch resumes. A rerun naming another branch, or naming one where none is
    recorded, is refused, naming what is recorded. Before the delivery file exists the rerun must name the same
    branch. Why: the same reason as decision 13.
15. **`--merge` and `--stacked-on` each need `--integration`.** With `--base`, or with neither, each is refused with
    exit 2 and nothing is drafted. Why: only an integration setup cuts a base, and an option that is silently ignored
    reads as done.

## Out of scope

- An integration step that waits on, or refuses before, the stacked-on epic's merge (decision 9).
- Rebasing or re-merging a stacked delivery when the epic under it changes. V26-4061 excludes it.
- Adopting an integration branch cut by hand (decision 8).
- Any change to lanes or the queue once the base exists. V26-3840 excludes it.
- The cleanliness checks of other commands (decision 4), and V26-3639's shipped half.
- A record field, journal kind or binding key for the stack (decision 10).
- What setup drafts and refuses: headline, outcome and ticket sections are epic 2's.
- Moving a running delivery onto an integration base: V26-3629, in epic 3.

## Finish line

All of the following hold at the integration base's head when it merges into `main`.

1. From a detached worktree at `origin/<target>`, `lead-setup KEY --plan P --integration B` creates the lead checkout
   and drafts the delivery. From a checkout whose HEAD is not that tip it refuses, names the tip, and creates nothing.
2. An untracked file at a guarded path whose name has a space or a non-ASCII character refuses setup. An unrelated
   one is printed unquoted and left alone.
3. With `--merge`, the new base's tree holds the named work and the plan, the target's remote tip has not moved, and
   the delivery file lists each merge. A conflicting ref leaves no branch, no checkout and no file.
4. With `--stacked-on`, the base is cut at that branch's remote tip, the delivery file holds `integrationTarget` and
   `stackedOn`, and `lead-integrate requested` prints where the stack stands. An unrelated branch is refused.
5. Setup with none of the new options, from a checkout on the target at its remote tip, writes the same delivery file
   and binding as before this epic.
6. The interruption test fails when `add_tracker_publisher` is changed to stage beside the binding, and passes as the
   code stands.
7. Every story merged with its lenses aligned. Catalog, profiles and provenance are refreshed. The full suite passes
   on macOS with Python 3.11 inside `tests/suite-budget.json`, with no number in the budget raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3860, V26-3639, V26-3840, V26-4061 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `docs/own-deliveries.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-3475 | `tests/test_run_delivery_supervisor.py` |

The four lane-1 stories edit `setup_head`, `integration_checkout` and `verify_integration_checkout`, so they run in
turn. V26-3475 edits one test in another module and no production file, so it runs beside them.

## Stories

### V26-3860. Make lead-setup's untracked-file check read quoted paths

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py` and
`tests/test_run_delivery.py`.

`setup_head` reads the status NUL-separated, so every path is exact. A renamed or copied entry carries a second path,
which is read as part of its entry and never as an entry of its own. The three outcomes keep their words: a tracked
change and a colliding untracked file refuse, and every other untracked file is printed under "left alone", now
unquoted. A refusal still shows each entry's two status letters before its path.

The other eleven status readers are not changed (decision 4). The hand-off lists them.

Acceptance criteria:

1. An untracked file at a guarded path whose name has a space or a non-ASCII character is refused, writing nothing.
2. Unrelated untracked files with such names are listed unquoted and left alone.
3. An untracked `harness.config.ts` and an untracked `.agents/run-delivery.json` are each refused, writing nothing.

Test scenarios, as subtests of `test_integration_setup_runs_beside_untracked_files_it_never_reads`, on its fixture:

- A committed plan at `docs/my plans/p.md` with an untracked `docs/my plans/p.lane-brief.md`: refused, the path named.
- A committed plan at `docs/café/p.md` with an untracked `docs/café/p.lane-brief.md`: refused, the path named as
  written. This is the guarded path with a non-ASCII character.
- An untracked `docs/café.md`: setup succeeds, and the output holds that path as written, with no quotes or escapes.
- `harness.config.ts` and `.agents/run-delivery.json`, each untracked: refused.
- A staged rename of a tracked file: refused as a tracked change. The refusal lists exactly one entry for the
  rename, with its `R` status letters and its new path, and the old path appears on no line of its own.
- Failure case: each refusal leaves no lead checkout, no branch and one worktree, as `nothing_written` checks today.

### V26-3639. Let integration setup run from any checkout at the base's tip, and judge cleanliness on what it writes

Lane 1, tier 1, after V26-3860. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `docs/own-deliveries.md` and `tests/test_run_delivery.py`.

This story adds `setup_start` with rule 1 and rule 5. For a new base, setup fetches the target from the remote and
compares its tip with the checkout's HEAD. Equal, on any branch or detached: setup goes on, and the start is that
commit. Not equal: setup refuses, naming the remote tip, the checkout's HEAD and one of the words behind, ahead or
diverged, and creates nothing. When the target has no branch on the remote, there is no tip to compare: setup
refuses, saying the target is not on the remote and to push it first, and creates nothing. The branch-name refusal
is removed. The cleanliness check runs first (decision 3).

A rerun that finds the lead checkout, or the branch with a matching setup, resumes without looking at HEAD or the
branch. In `verify_integration_checkout`, the two history checks for an interrupted first draft read the fetched
remote target, so a stale local branch named like the target no longer decides them.

`SKILL.md`'s "Integration bases" section and `docs/own-deliveries.md`'s "Later deliveries" say "from any checkout at
the target's tip" in place of the standing checkout on the target.

Acceptance criteria:

1. `lead-setup KEY --plan P --integration B` succeeds from a detached worktree at `origin/<target>`, and from a
   checkout on another branch whose HEAD is that tip.
2. A checkout whose HEAD isn't the remote target's tip is refused, on the target branch too, naming the tip, and
   nothing is created.
3. A rerun that resumes a matching setup succeeds whatever the checkout's HEAD and branch are.

Test scenarios, on the same fixture as V26-3860's.

Two rules hold for every scenario of this story, V26-3840 and V26-4061:

- **The remote moves from a second clone.** Where a scenario says a branch moved or advanced on the remote, the
  commit is pushed from another clone and is never fetched in the checkout under test, as
  `test_lead_integrate_journals_each_fact_under_the_delivery_s_key` already does. Only the command's own fetch can
  see it.
- **The setup checkout is observed.** Every scenario, refusal or success, captures three things in the checkout setup
  runs in before the command and asserts them unchanged after: `git rev-parse HEAD`, `git rev-parse
  refs/heads/<target>` and `git status --porcelain`. It asserts `git ls-remote` for the target unchanged as well.

The scenarios:

- A detached worktree at the remote tip: setup succeeds, and the lead checkout's branch is the new base.
- A checkout on a branch other than the target whose HEAD is the remote tip: setup succeeds.
- The standing checkout one commit behind the remote: refused, naming the tip and the word "behind", and nothing is
  created.
- One unpushed commit ahead: refused, naming the tip and the word "ahead", and nothing is created.
- One unpushed commit on a checkout that is also behind: refused, naming the tip and the word "diverged", and nothing
  is created.
- The remote target advanced from another clone, the checkout's HEAD equal to its stale `origin/<target>`: refused,
  naming the new tip, and nothing is created.
- The target has no branch on the remote: refused, saying so and naming the push, and nothing is created.
- A dirty checkout that is also off the tip: refused for its files, as today.
- Resume through the branch: the base branch exists with a matching setup and there is no lead checkout. A rerun
  from a detached worktree resumes, and so does a rerun from a checkout off the tip.
- Interruption: the lead checkout exists with the delivery file written and the binding untouched, the remote target
  has moved on, and the local branch named like the target does not contain the lead checkout's HEAD (it is behind
  it, or absent). A rerun from a detached worktree completes it.
- A tracked change still refuses (the shipped half, kept as a regression case, not a criterion).

### V26-3840. Let lead-setup --integration cut the base from main plus pull requests already open

Lane 1, tier 1, after V26-3639. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md` and `tests/test_run_delivery.py`.

`lead-setup --integration B --merge REF` (repeatable) merges each named ref into the start, in the order given, before
anything is drafted. A ref is a branch on the remote or a change request's address (decision 6). Each merge is a merge
commit whose second parent is the ref's fetched head. All merges are made before the branch and the lead checkout
exist (decision 7). The plan and the key are then checked on the merged tree (rule 4), so a plan that only a merged
branch holds is found. The target is never written.

The delivery file records them as `mergedAtSetup`: a list, in order, of `{ref, head, commit}`, where `head` is the
merged head and `commit` the merge commit. `lead-setup --force` keeps the field. `--merge` without `--integration` is
refused with exit 2, and nothing is drafted (decision 15).

A rerun on a completed setup reads the delivery file (decision 13). With no `--merge` it resumes. With `--merge` it
resumes only when the refs are the recorded ones in the recorded order. A different ref, a subset, a longer list or
a reordered list is refused, naming the recorded list.

An interrupted first draft is resumed in one of two states:

- **No setup file yet.** The lead checkout is accepted only when it is clean and its HEAD is the start with nothing
  on top but merges of the refs the rerun names, in the order it names them. Any other commit on top, a subset, a
  longer list or another order is refused. A rerun with no `--merge` is refused only when the checkout holds merges:
  a plain setup interrupted here still resumes with no `--merge`, as it does today.
- **The delivery file written, the binding untouched.** The lead checkout is completed when it is clean apart from
  that file and its HEAD is the last `commit` in the file's `mergedAtSetup`, or the start when the file records none.
  Any commit on top is refused.

Whenever a rerun completes an interrupted draft, each `mergedAtSetup` `head` and `commit` it writes or keeps is read
from the lead checkout's own commits: the merge commits under its HEAD and their second parents. It is never taken
from the tips the rerun fetches, so a ref that advanced between the two runs changes neither the base nor the record.

In both states "the start" is judged as V26-3639 judges it: an ancestor of the start branch's fetched remote tip. A
target that moved on still resumes.

`SKILL.md`'s commands table and "Integration bases" section, and `config.md`'s delivery-file reference, gain the
option and the field.

Acceptance criteria:

1. Setup with `--merge` naming an unmerged branch that holds the plan creates a base whose tree holds the plan, and
   leaves the target's remote tip where it was.
2. Setup naming a further branch merges it before drafting, in the order given, and the delivery file's
   `mergedAtSetup` records each ref, its head and its merge commit.
3. A ref that conflicts, is not on the remote, or is a change request that is not open stops setup, with no branch, no
   lead checkout and no file written.
4. Setup without `--merge` writes the same delivery file and binding as before, with no `mergedAtSetup`.

Test scenarios, on one new fixture this story builds and V26-4061 extends. V26-3639's two rules apply: the remote
moves from a second clone, and the setup checkout is observed in every scenario.

- The plan only on a branch: `--merge` that branch, and the lead checkout's tree holds the plan.
- The plan branch and one more branch: both merged, in order, each recorded.
- The record against git, in both of those: for each `mergedAtSetup[i]`, `commit` has exactly two parents, the first
  is the previous entry's `commit` (or the start for the first entry), and the second equals both `head` and the
  ref's `git ls-remote` tip. The lead checkout's HEAD equals the last `commit`.
- The `--merge` branch advanced on the remote from another clone: the merge commit's second parent equals the
  `git ls-remote` tip.
- A conflicting branch; a branch that is only local; a closed change request: each refused, nothing created.
- A `--merge` branch whose tree holds the key's delivery file: refused with the delivery-file message, and nothing is
  created.
- A plan path absent from both the start and every merged ref: refused with "name a committed repository-relative
  plan", and nothing is created.
- A change request's address, resolved through the fixture's forge: merged at its head.
- No `--merge`: the delivery file equals today's, key for key.
- `--merge` without `--integration`: refused with exit 2, and nothing is drafted.
- Completed setup: a rerun with the same refs in the same order resumes, and so does a rerun with no `--merge`. A
  rerun with a different ref, with a subset, and with the same refs reordered is each refused, naming the recorded
  list, and the delivery file is unchanged.
- Completed setup with recorded merges: a rerun with the recorded refs plus one more is refused, naming the recorded
  list.
- Completed setup whose delivery file has no `mergedAtSetup`: a rerun with `--merge REF` is refused, naming that none
  is recorded, and the delivery file is unchanged.
- Interruption: setup stopped after the lead checkout exists and before the delivery file. A rerun with the same
  `--merge` completes it. A rerun naming other refs is refused, and so is a rerun with no `--merge`.
- Interruption, a commit on top: the same state with one more non-merge commit on the lead checkout: refused.
- Interruption, no merges: a setup without `--merge` stopped before the delivery file. A rerun with no `--merge`
  completes it.
- Interruption: setup with `--merge` stopped after the delivery file and before the binding. A rerun with the same
  `--merge` completes it.
- Interruption, a commit on top after the delivery file: the same state with one more commit on the lead checkout:
  refused.
- Interruption, a ref that advanced: setup with `--merge` stopped before the delivery file, then the merged branch
  advanced on the remote from another clone. The rerun completes it, the lead checkout's HEAD has not moved, and
  each recorded `head` equals its merge commit's second parent, not the branch's new `git ls-remote` tip.
- `--force` on the lead checkout keeps `mergedAtSetup`.

### V26-4061. Let lead-setup --integration stack an epic on another epic's unmerged candidate branch

Lane 1, tier 1, after V26-3840. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/orchestrate-work/references/orchestration-guide.md` and `tests/test_run_delivery.py`.

`lead-setup --integration B --stacked-on BRANCH` cuts the new base at BRANCH's fetched remote tip (rule 2). The
checkout setup runs in still stands at the target's tip and still names the target, so `integrationTarget` is kept.
BRANCH is refused when it is the target or the new base, is not on the remote, or shares no history with the target
(decision 8). `--merge` may follow, on top of that start. The refusal for a branch that exists without a matching
setup names `--stacked-on`. `--stacked-on` without `--integration` is refused with exit 2, and nothing is drafted
(decision 15).

The candidate's tree may hold a binding whose `base.ref` is the other epic's base, not the target. Setup rewrites
`base.ref` to the new base as today. The lead checkout reads that binding, not the standing one, so a candidate whose
binding does not serve the new base is refused before the branch or the lead checkout is created. A candidate whose
tree holds a delivery file for the same key is refused the same way, under rule 4.

The interrupted-first-draft checks use the target twice today: for ancestry, and for `binding.base.ref == target` as
the mark of a binding not yet rewritten. For ancestry they take the start's branch: from `--stacked-on` on the rerun
while no delivery file exists, and from the delivery file's `stackedOn` once it is written. The binding test becomes:
the binding is unchanged from HEAD and does not yet name the new base. It no longer asks which base it names.

When a rerun completes an interrupted stacked draft, `stackedOn.head` is read from the lead checkout's own commits:
the commit its base was cut at. It is never taken from the tip the rerun fetches.

A rerun on a stacked setup reads `stackedOn` (decision 14). With no `--stacked-on`, or naming the recorded branch, it
resumes. Naming another branch, or naming one where none is recorded, is refused, naming what is recorded.

The delivery file records `stackedOn`: `{branch, head}`, the branch and the tip the base was cut at. `--force` keeps
it. Setup's closing lines name the branch, and say to write it in the delivery's row of its program plan's `Cut from`
column when it has one.

`lead-integrate merged` and `lead-integrate requested`, on a delivery whose file holds `stackedOn`, print one more
line after fetching the target. The line speaks of the stacked-on work only, never of everything the change request
carries: the target holds the stacked-on branch's work; or the target does not hold it, so the change request
carries that branch's work too until it lands. Neither refuses, and no journal entry gains a field (decision 9).

The orchestration guide's "Reviewing an integration base for the default branch" gains a paragraph on a stacked
delivery: what the change request carries while the epic under it is unmerged, to merge the target in once it lands,
and that a squash-merged epic is never shown as held. Its pinned close-out order sentence stays as it is. The story
pins the new paragraph by a phrase of its own, in a new case
`test_the_guide_says_what_a_stacked_delivery_s_change_request_carries` (new) in `tests/test_run_delivery.py`.

Acceptance criteria:

1. Setup with `--stacked-on` naming another epic's unmerged candidate creates the base at that branch's remote tip and
   writes the delivery file, the binding and `integrationTarget`, with `stackedOn` naming the branch and that tip.
2. A `--stacked-on` branch that is not on the remote, is the target or the new base, shares no history with the
   target, or whose binding does not serve the new base is refused, naming why, and nothing is created.
3. `lead-integrate merged` and `lead-integrate requested` on a stacked delivery each print whether the fetched target
   holds the stacked-on head, and journal `integration.merged` and `integration.requested` as they do today.
4. An integration branch that exists without a matching setup is still refused, and the refusal names `--stacked-on`.

Test scenarios, on V26-3840's fixture, and for the integration step inside
`test_lead_integrate_journals_each_fact_under_the_delivery_s_key` (`IntegrationStepTests`, in
`tests/test_run_delivery.py`), on the record it already builds:

V26-3639's two rules apply: the remote moves from a second clone, and the setup checkout is observed in every
scenario.

- A candidate branch ahead of the target: stacked setup writes the three things criterion 1 names.
- The record against git, without `--merge`: the lead checkout's HEAD equals `stackedOn.head` and the candidate's
  `git ls-remote` tip, and differs from the target's tip.
- The `--stacked-on` branch advanced on the remote from another clone: the lead checkout's first-parent start equals
  the `git ls-remote` tip.
- A candidate whose binding names another base: the lead checkout's binding names the new base.
- A candidate whose binding does not serve the new base: refused, naming why, and nothing is created.
- A candidate that carries a delivery file for the same key: refused with the delivery-file message, and nothing is
  created.
- An orphan branch; the target itself; a branch only local: each refused, naming why.
- `--stacked-on` naming the new base: refused, naming why.
- `--stacked-on` without `--integration`: refused with exit 2, and nothing is drafted.
- `--stacked-on` with `--merge`: the merge sits on the candidate's tip.
- Interruption before the delivery file, on the candidate whose binding names another base: a rerun with
  `--stacked-on` completes it. A rerun without `--stacked-on` in that state is refused.
- The same interruption, then the candidate advanced on the remote from another clone: the rerun completes it, the
  lead checkout's HEAD has not moved, and `stackedOn.head` equals that HEAD, not the candidate's new `git ls-remote`
  tip.
- Interruption after the delivery file and before the binding, on the same candidate: the rerun omits
  `--stacked-on`, so only the recorded `stackedOn` can complete it, and it does.
- A rerun naming a different `--stacked-on` than the recorded one: refused, naming the recorded branch, and the
  delivery file is unchanged.
- Completed setup whose delivery file has no `stackedOn`: a rerun with `--stacked-on BRANCH` is refused, naming that
  none is recorded, and the delivery file is unchanged.
- `--force` on a stacked lead checkout keeps `stackedOn` byte for byte.
- The integration step, before the candidate is on the target: the output of `lead-integrate requested` and of
  `lead-integrate merged` contains the "does not hold" sentence and not the "holds" one. After it is merged there
  with ancestry, the reverse. Each sentence is asserted by its distinguishing words.
- The stacked-on head reaches the target on the remote only, pushed from another clone: `lead-integrate requested`
  prints the "holds" line.
- A delivery with no `stackedOn` prints neither sentence.
- The `lead-integrate` cases plant `stackedOn` in the literal `{branch, head}` shape setup's cases assert.
- A hand-cut branch with no setup: refused, the message naming `--stacked-on`.
- The guide's stacked-delivery paragraph holds its pinned phrase, under "Reviewing an integration base for the
  default branch".

No new record-building fixture is added for the integration step's cases.

### V26-3475. Prove integration setup stages its binding outside tracked files

Lane 2, tier 1, not blocked. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

No production change. In `test_integration_setup_runs_the_full_suite_and_closes_from_its_own_record`, the planted
debris is replaced by a real interruption. The test runs `lead-setup` in a child interpreter that imports the tool,
wraps `os.replace` so that the move of the staged binding records its source path and then stops the process, and
runs the command's entry point. The test then reads the recorded path. No test hook is added to `run_delivery.py`.

The test asserts that the recorded folder is inside the lead worktree's own git directory and not inside its work
tree, that no untracked file but the drafted delivery file is left, that a rerun resumes with the draft byte for byte
and the binding rewritten, and that the first integration commit's tree holds no staging artifact.

The proof for criterion 3 is a local mutation, never committed: stage in `c.binding_path.parent`, refresh that file's
digest with `scripts/update-provenance.py --skill run-delivery` so the release builds, see the test fail on its own
assertion, then restore both. `AGENTS.md` says why the digest moves with the text. The hand-off carries the red run.

Acceptance criteria:

1. The test observes the folder production stages the binding in during an interrupted integration setup.
2. It passes while that folder is in worktree-private git metadata.
3. Changing the staging folder to `c.binding_path.parent` makes the test fail on its own assertion.
4. A retry preserves the draft and commits no temporary binding artifact in the first integration commit.

Test scenarios:

- The interruption, observed, as above.
- The retry: resumes, draft unchanged, binding complete.
- The first commit: its tree lists the binding, the delivery file and nothing from staging.
- The mutation: red for the staging assertion, not for `release.source_validation`.

### V26-4129. Make two load-sensitive supervisor tests wait for what they assert

Lane 2, tier 1, not blocked. Added mid-delivery: Two existing supervisor tests fail under machine load and pass alone; one stopped V26-3983 in V26-4115's queue and cost about 35 minutes of checks. The operator asked for them fixed in this program, and lane-2 owns the module

### V26-4132. Copy the record to latest when a stopping supervisor's final render fails

Lane 1, tier 1, not blocked. Added mid-delivery: V26-4129's review traced the line-map test's flake to a copy_latest skipped by one suppress block in the supervisor's finally; run_delivery.py is lane-1's, and lane-1 is idle while V26-3860 is queued, and this doesn't touch setup_head

## Tracker changes before setup

`lead-setup` reads each story's criteria from its ticket's Acceptance Criteria section. Each edit below makes the
ticket match this plan. The template's eight sections are Summary, Scope, Acceptance Criteria, Test Scenarios,
Execution Posture, Expected Sensors, Compounding Opportunity and Dependencies, with Labels after them.

- **V26-3860.**
  - Acceptance Criteria gains a third item, from its own Test Scenarios: "3. An untracked `harness.config.ts` and an
    untracked `.agents/run-delivery.json` are each refused, writing nothing."
  - Scope item 2 becomes: "Out of scope: the other `git status --porcelain` readers in run-delivery. None compares a
    path; the hand-off lists them."
  - Test Scenarios gain the guarded path with a non-ASCII character and the staged rename, as this plan lists them.
  - Add `## Dependencies` ("None.") and `## Labels` ("None.").
- **V26-3639.**
  - Scope: remove item 2 (shipped with V26-3841). Item 1 becomes: "Integration setup runs from any checkout whose HEAD
    is the remote target's tip, on any branch or detached. A resume asks nothing of HEAD."
  - Replace Acceptance Criteria with:
    1. `lead-setup KEY --plan P --integration B` succeeds from a detached worktree at `origin/<target>`, and from a
       checkout on another branch whose HEAD is that tip.
    2. A checkout whose HEAD isn't the remote target's tip is refused, on the target branch too, naming the tip, and
       nothing is created.
    3. A rerun that resumes a matching setup succeeds whatever the checkout's HEAD and branch are.
  - Add `## Test Scenarios` (this plan's list), `## Execution Posture` (`test-first`), `## Expected Sensors`
    (`tests.test_run_delivery`, `tests.test_run_delivery_supervisor`, `tests.test_declared_mechanics_corpus`,
    `tests.test_own_deliveries`, `scripts/validate-registry.py`; refresh digests with
    `scripts/update-provenance.py`), `## Compounding Opportunity` ("None expected."), `## Dependencies` ("V26-3860,
    same function.") and `## Labels` ("None.").
- **V26-3840.**
  - Scope items 1 and 2 become one: "`--merge REF`, repeatable, names a branch on the remote or an open change
    request. Each is merged into the new base, in order, before anything is drafted, and recorded in the delivery
    file as `mergedAtSetup`. A plan on an unmerged branch reaches the base this way."
  - Replace Acceptance Criteria with this plan's four. Criterion 3 of the ticket ("behaves exactly as today") becomes
    this plan's criterion 4, since V26-3639 changes today's path first.
  - Test Scenarios become this plan's list. Expected Sensors gain `tests.test_run_delivery_supervisor`,
    `tests.test_declared_mechanics_corpus` and `tests.test_own_deliveries`.
  - Dependencies: "V26-3639."
- **V26-4061.**
  - Scope item 1 becomes: "`--stacked-on BRANCH` cuts the base at that branch's remote tip and records it in the
    delivery file as `stackedOn`." Scope item 2 becomes: "`lead-integrate merged` and `requested` print whether the
    target holds the stacked-on head. They do not wait or refuse."
  - Replace Acceptance Criteria with this plan's four, as revised: criterion 2 names a candidate whose binding does
    not serve the new base, and criterion 3 names both `lead-integrate merged` and `lead-integrate requested`.
  - Test Scenarios become this plan's list. Expected Sensors become this plan's for the story.
  - Dependencies: "V26-3840." Add `## Labels` ("None.").
- **V26-3475.** Its body has no headed sections, and its criteria sit under plain text, not a heading.
  - Add `## Summary` (its first paragraph), `## Scope` ("1. Replace the planted debris in the interruption test with
    an observed interruption. 2. No production change. 3. Out of scope: any change to where setup stages.").
  - Put its four criteria under `## Acceptance Criteria`, worded as this plan's four.
  - Add `## Test Scenarios` (this plan's list), `## Execution Posture` (`characterization-first`),
    `## Expected Sensors` (`tests.test_run_delivery_supervisor`), `## Compounding Opportunity` ("None expected."),
    `## Dependencies` ("None.") and `## Labels` ("None.").
- **V26-4111 (the epic).** Its text says the five stories run in one lane. Change it to: four in one lane, and
  V26-3475 beside them.

## Shared resources

- **`run_delivery.py`.** Only lane 1 edits it, one story at a time. Epic 5 edits it in the same wave, in other
  functions (`check_ids`, the selection proposal, `requeue`, `handoff`). The second of the two epics to finish takes
  the first's merge at its integration step, as the program plan says.
- **`catalog.json`, `profiles/` and `provenance.lock.json`.** Lane 1's. Every lane-1 story refreshes the digests of
  the outputs it changes with `scripts/update-provenance.py`, and updates the run-delivery and orchestrate-work catalog
  entries and their profiles where their text names the changed behaviour. A conflict confined to the lock is settled
  by taking either side and running the writer. Lane 2 changes no listed output.
- **`tests/test_run_delivery_supervisor.py`.** Lane 2's. Lane 1 runs it as a check and does not edit it. If a lane-1
  story finds it must, it asks the lead.
- **`tests/test_run_delivery.py`.** Lane 1's here. Epic 5 also adds cases to it. The cases sit in different classes,
  and the integration step settles any textual conflict.
- **Processes and ports.** No story starts a server. Fixtures' git repositories live in each test's own folder.
- **The machine.** Module runs and the full suite claim slots through the delivery's `gate` and `lead-suite`.

## Record shape and release

- **Journal kinds:** none added or changed. No story adds a journal write. V26-4061 edits `lead_integrate`, which
  writes the journal, so it names `tests.test_journal_shape` in its checks.
- **Record fields:** none. `meta.integration` keeps `base`, `target` and `remote`.
- **Binding keys:** none.
- **Delivery-file fields:** two, both optional and written only by setup. `mergedAtSetup` (V26-3840) is a list of
  `{ref, head, commit}`. `stackedOn` (V26-4061) is `{branch, head}`. A delivery file without them means what it means
  today. The delivery file is read without a key check (`Config.load_delivery`), so an older generation ignores them.
- **Command options:** `--merge` and `--stacked-on` on `lead-setup`. No command is added, so the commands pin
  `test_every_command_the_guide_names_exists` does not move.
- **Release:** additive, so minor. This epic changes no record's shape, so on its own account the wave's release
  needs no candidate. Epic 5's plan says the same or otherwise for its own changes.
- **`stackedOn` and the program plan's `Cut from`.** `stackedOn` is what git did for one delivery. `Cut from` is what
  the program says, and the hub draws only from it. Setup does not write the plan. The lead writes the branch into
  the epic's row when the base is chosen, and setup's closing line reminds it. The hub draws a stack only when
  `Cut from` names another member's integration branch. A delivery stacked on a ship branch, as in the case V26-4061
  records, is drawn from the default branch with the hub's existing warning.

## Sensors

- **V26-3860, V26-3639, V26-3840:** `tests.test_run_delivery` and `tests.test_run_delivery_supervisor`.
- **V26-4061:** those two, `tests.test_journal_shape`, and `tests.test_run_delivery_compounding`, which pins the
  guide section it edits. That module pins the section, not the new paragraph, so the story's own new case in
  `tests.test_run_delivery` pins the paragraph.
- **V26-3639, V26-3840 and V26-4061, for the documents:** `tests.test_declared_mechanics_corpus` and
  `tests.test_own_deliveries`. No pin there names the new options today, so V26-3840 and V26-4061 each add one case
  to `tests/test_run_delivery.py`, beside `test_every_command_the_guide_names_exists`: `SKILL.md`'s `lead-setup` row
  names `--merge` and `--stacked-on`, and `config.md`'s delivery-file reference names `mergedAtSetup` and `stackedOn`.
- **V26-3475:** `tests.test_run_delivery_supervisor`.
- **Every lane-1 story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python
  scripts/update-provenance.py --check` and `tests.test_registry`.
- **The epic, on the integration candidate:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json`, on macOS with Python 3.11, through `lead-suite --at <commit> -- --budget
  tests/suite-budget.json`.

The module runs are `.venv/bin/python -m unittest tests.test_run_delivery` and the like, after
`python3 scripts/bootstrap-test-environment.py`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised. V26-3860's and V26-3639's cases are
subtests on the fixture `test_integration_setup_runs_beside_untracked_files_it_never_reads` already builds.
V26-3840 adds one fixture, and V26-4061 extends it. V26-4061's two `lead-integrate` lines join a case that already
builds a record. The second clone the scenarios push from is one `git clone` in each of those fixtures. V26-3475
replaces part of an existing test and adds one child interpreter. No story adds a server,
a supervisor or a record-building fixture. `tests/test_run_delivery_supervisor.py`'s class is already `run_quietly`.
If the candidate's run goes over, the lane that added most makes its cases cheaper before the epic closes.

## Approval handoffs

1. The operator rules on decisions 1 to 15 and approves this plan after its review aligns.
2. The tracker edits above are made before `lead-setup`, so each ticket's criteria are this plan's.
3. The operator grants the lanes' authority at setup, and merges the integration change request into `main`.
4. The wave's release, and whether it is a candidate, is ruled on with epic 5's plan.

## Risks

- **V26-3639's c3 describes a refusal the code does not make.** Decision 2 makes it real, which newly refuses a
  standing checkout that is behind or ahead of the remote. If the operator rules the other way, criterion 2 of
  V26-3639 and criterion 4 of V26-3840 are reworded, and rule 1 gains a branch-name exception.
- **A stacked base carries the other epic's delivery-only files.** A base cut from an integration branch holds that
  epic's delivery file, lane brief and binding. Setup rewrites the binding, and `tests/test_own_deliveries.py` wants
  exactly one delivery declaration per base, which still holds. What happens to those files when the epic under it
  lands and removes them is the rebasing question V26-4061 leaves out. The guide paragraph says so.
- **Squash merges.** The printed line reports ancestry only. After a squash-merged epic it says "does not hold" for
  good. The guide says so, and the line refuses nothing.
- **Git version.** Making merges before a checkout exists needs `git merge-tree --write-tree`, which the tool already
  uses elsewhere, while `doctor` asks only for git 2.31. If a lane finds that gap matters, it stages the merges in a
  throwaway checkout under the git directory instead, with the same outcome.
- **Which files the setup checkout reads.** A checkout off its base's branch may read its settings from the remote
  base, not its working tree. With HEAD at the tip both hold the same committed text. The lane confirms this for a
  detached worktree in V26-3639's first case.
- **V26-3475's child interpreter.** Wrapping `os.replace` observes the move of the staged binding. If setup makes
  another `os.replace` first, the wrapper must pick the binding's by name. The test says which it picked.
- **Open question: catalog text.** Whether the run-delivery catalog entry's `degradedBehavior` lines need a line for
  the new refusals was not settled here. `scripts/validate-registry.py` decides what must match.
