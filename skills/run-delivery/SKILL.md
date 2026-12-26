---
name: run-delivery
description: Run the mechanical steps of an agent-skills (orchestrate-work) delivery as commands, in any repository - lens round briefs and round files for review, gate runs, in-app checks under a lease, draft PRs, lane hand-offs, and the lead's init, brief, assignment, acceptance and ship. Use as a lane or lead in a delivery whose repository has `.agents/run-delivery.json`, or to set one up.
---

# run-delivery

## Rehearse a plan

For “Show me what would run if we used the project settings,” use the
[private rehearsal](references/rehearsal.md) from the trusted project root.
Pass the host for the current session.

```sh example
# This example uses Codex. For Claude Code, replace --host codex with --host claude-code.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/rehearse.py --plan docs/plans/customer-credit.md --host codex --project
```

This read-only request ends at the comparison. Skip observation, setup,
run events and dispatch. The lead identifies the committed plan, adds known
risks and translates the operator's preferences. Keep missing evidence
unknown. Show the outcome, first decision, changed work and manual monitoring
path. Discard on request. Starting work needs a separate authorized request.

When the operator asks “Open a private comparison for this plan,” offer the
[paired dashboard](references/rehearsal.md#pair-a-private-tab) using the same
command with `--dashboard`. Use the originating operator’s interactive terminal.
They compare the local page with that terminal and approve the tab directly.
Never accept a code by relay or approve on the operator’s behalf. If that
terminal is unavailable, keep the comparison in the conversation.

## Private delivery history

For a completed delivery, use [private history](references/retrospective.md) in the originating
project root. Show the accepted outcomes, overlapping waits, actual check results and limits on
comparison. Keep study review and draft saving in the operator's original terminal. An observation
or draft never changes policy or authorizes new work.

## Use an approved strategy

For a new delivery with a verified private host driver, ask the operator to
[confirm the starting proposal](references/rehearsal.md#approve-a-starting-proposal)
in the original terminal before `lead-init`. The paired tab and a conversation
can explain the choices. Neither can approve them. If the host lacks a
driver or the required controls, keep the comparison advisory.

For an approved delivery, follow the [private dispatcher](references/rehearsal.md#connect-the-host-driver)
for every new lane, message, reviewer and consultation. Recheck current grants
and capability, honor each hold and keep integration decisions separate.
If the driver or a receipt is missing, hold the work in the original session.
Do not send a printed assignment by hand or substitute a new native launch.
The ordinary selected commands below continue to serve other deliveries.

## Private model observation

Follow the installed kernel’s private model observation even without a run.
On standalone entry record the existing lead once with `start`, then `receipt`
at the end of the assignment. Reuse it across commands. The actual dispatcher
writes both records from the originating checkout, including for a reviewer
working in another clone. Use the kernel’s `model_observation.py` script.

Run start before each native launch or resume and run receipt after the host returns.
Keep private observation fields out of reviewer prompts, results, evidence and journals.
Never change launch arguments, retry work or change a verdict because observation failed.

For plan, story and integration reviews use the printed private fields, adding
the lens, selected host and actual surface. Retain the prompt verbatim. Close
the attempt with the known status, keeping host confirmation and agent reports
separate. Link real retries with `previous`. Preparation alone records nothing.

## Focused advice

A lane using selected assignments may ask for one read-only consultation
per story and failing obligation. For approved strategies use
`admission.dispatch_advice` with the same input and a trusted receiver.
For other selected work use the originating installed
`run_delivery.py consult KEY OBLIGATION WORK DIGEST` in that story's checkout.
Reuse the delivery's pinned work id and policy digest and a stable obligation
identifier across restarts, new candidates and returns. Off and observe keep
inherited behavior. The command launches nothing.

Send JSON on stdin as the owner. For an unresolved design choice use
`event` of `design`, for conflicting conclusions use `conflict`. For each
distinct completed repair that failed the same check use `repair-failed`
and supply its stable `repair` identifier. Commit the candidate first.
The second distinct failure triggers the request. An unchanged tree or a
replayed repair id does not count. Report missing credentials, infrastructure
failures, permission waits, unfinished work and successful checks as
`credential`, `infrastructure`, `permission`, `incomplete` and `passed`
respectively. These need only `caller` and `event`.

For a trigger supply `caller` of `owner`, the `event`, one focused `question`,
and two current launch objects from the kernel model-policy guide without
the role field. Use `owner` for the current executor with modelControl false
and the host-confirmed inherited pairing. Use `live` for the isolated
consultant on the same host with only permitted read-only capabilities. Include applicable
floors, required tools, pins and ceilings. The tool checks the current
executor, then raises the specialist floor to the next class, at least
Advanced. A consultation never satisfies an executor requirement.

Only `launch` authorizes one native dispatch with the returned arguments and
prompt. Verify the printed story, obligation and candidate still match.
Keep the attempt id and decision private. Restrict the consultant's actual
tools to read-only access, give it fresh isolated context, no review material
or authority, and never reuse it as a reviewer. A consultant cannot edit,
accept, close a finding or request more help. The dispatcher enforces caller
identity, isolation, truthful completion and tool access. The command locks
the clone's private state and records the pending attempt before returning.
Preserve the consultation files under the private model-selection directory.
Use `{"caller":"owner","event":"status"}` after an interruption. Reconcile
`pending` with the host. Never relaunch, even if the launch response was lost.

The owner reports `event` of `return` with `caller`, the exact `attempt`,
the final host `response` for kernel qualification, and the consultant's
`advice` with only a nonempty decision string and nonempty lists of evidence
and checks. Use only a qualified `advice` result on its unchanged candidate.
The owner verifies the evidence, runs the checks and retains all authority.
For timeout, failure, interruption or continued disagreement send the same
attempt with `timeout`, `failed`, `interrupted` or `disagreement`. On
`handoff`, stale or unavailable advice, exhaustion or an unrecoverable error,
escalate to the lead or operator. Keep review results separate.

## Selected reviewer dispatch

On the originating installation follow the kernel's
`$compound-delivery-kernel/references/model-policy.md`.
Keep a review already open at adoption under its original behavior. New
preparations with an approved strategy name `admission.dispatch_review`
and the usual qualification command. Other selected preparations print
`review-model dispatch` and `review-model qualify`
commands for each lens instead of an unconditional prompt. The actual dispatcher,
including a lead acting for a lane, runs them in the originating checkout.
A preparation pins the trusted policy. A missing snapshot or mismatch requires
restoration or explicit replanning. Each dispatch takes fresh JSON on stdin.
Supply the guide's launch fields **without** role, resume or exclude. The
command derives those from the lens and attempt. Declare the tool and visual
requirements of the work. Persist no host output or credentials in this input.

```sh
review_tool=(".agent-skills/current/skills/run-delivery/scripts/run_delivery.py" review-model)
lens_args=(--meta "$meta" --preparation "$preparation" --lens "$lens")
python3 -B "${review_tool[@]}" dispatch "${lens_args[@]}" < live.json
python3 -B "${review_tool[@]}" qualify "${lens_args[@]}" --attempt "$attempt" < final.json
```

Use the printed metadata path, preparation id and lens. A dispatch returns
the decision with its argument object, attempt id, unique result path and
verbatim prompt. Stop on handoff. Use only the native controls authorized by
that decision. Pass its requested and selected fields to the private recorder.
An observer failure never supplies or invalidates qualification. To continue
the same reviewer pass `--resume` plus a live inherited pairing at the original
surface, including confirmation of continued isolation. A conflict with its
binding, permissions or assessment floor requires handoff. This also applies
on amendments, grace rounds, restarts and reopenings.

Run the lens with its returned prompt. For a returned message add
`--attempt ID` to the usual save command. Direct writes and saves only stage
bytes. Compare those bytes with the returned result before qualifying.
Pass `{"status":"completed","resultDigest":"SHA256"}` plus any confirmed
model and effort fields on stdin to qualify. Use the lowercase hexadecimal
SHA-256 of the exact result bytes you checked, including whitespace, stripping
a surrounding fence as save does. Do not rehash an unchecked path. If the
file changes, reconcile it before retrying. Repeat prepare to recover an
interruption while publishing preparation metadata. If a reducer stops after
consumption, repeat reduction to publish its sealed verdict. It cannot consume
a replacement or a later change to the result file. Only `qualified` allows wait and reduction. A conflict or
unconfirmed result stays out. Report `{"status":"interrupted"}` for uncertain
launches and reconcile that same attempt before another launch. Only a known
pre-launch refusal uses `{"status":"refused"}`. It permits one linked retry
with a different eligible binding. For that retry or an authorized replacement
of a completed attempt use dispatch with `--replace ID` and fresh live facts.
When a completed message fails save validation, run qualify with
`--invalid-result` and the final response to close the attempt ineligible.
For a rejected direct write follow the reducer's replacement command.
Keep previous bytes. Never reuse a path. No new round, retry authority or
change in independence follows from qualification. On a stale preparation
return to the current printed commands. Never retry work with effects silently.

## Reviewing work linked to a product run

Bind the story to its original version-two product run before the first review preparation.
Keep the reviewer files and every round file in place. In that same run record each round
opening and closure and the matching report and artifact references for each lens and the
reduction. Follow the shared workflow observation contract in `$execute-work`.
At handoff and acceptance the installed reader verifies that link, including the file digests
and lengths. It replays the original files through the review validator at the exact reviewed
head. A reference can have no attached copy. A missing original, conflicting reference or
unfinished round holds the handoff. Restore the exact files and reconcile the existing run.
Never create a second run or count the run summary as an approval. Unlinked work keeps its
usual native review capture.

## Lane ownership

`lead-init` seeds the record's ownership, story lanes and lane rows in its first state write: one row per lane
of the delivery file, assigned its first planned story, else idle, so a lane starts its first story with no
`lead-assign`. `lane-start` refuses a story the record doesn't show on its lane with `lane.unassigned`, before it
makes or records anything, and prints the `lead-assign` that fixes it. From the lead checkout,
use `lead-own --lane L --grant PATTERN` for a new claim and
`lead-own --lane L --move PATTERN --from L` to transfer an existing claim by its exact pattern. Use
`lead-assign <key> --lane L --title T` to move a story. These writes leave the base ref and the running check alone.
An existing hand-off keeps its original lane, head and evidence. The lead checks that lane's current ownership
at acceptance. Returning a pending candidate routes the story to its new lane.

For a shared text file, grant each lane a disjoint span with
`lead-own --lane L --region PATH --base COMMIT --start FIRST --end AFTER_LAST`.
The record stores the resolved commit and one-based coordinates. An insertion must be inside a span, or at its
edge: at its first line or just past its last, when the line on the far side of that edge is the file's edge, one of
the lane's own lines, or no other lane's. So replacing a span's last line with that line and new ones is the span's,
an insertion between two spans of one lane is theirs, and one between two lanes' spans is refused, naming the other
lane. Another lane's claim that no longer maps counts as covering the far side; it never refuses a change inside a
span. Each deletion or replacement must consume lines from a single span. File creation, deletion,
rename, mode changes and binary changes need a whole-file claim. A whole-file pattern and a region cannot
both claim the same path. Use `--revoke PATTERN` to remove an exact whole-file pattern, or
`--revoke-region PATH` with the original lane and coordinates to remove a region. If a base edit intersects
a span or its mapping is ambiguous, revoke the old claim and grant the intended span against the current
base. The lane's candidate needs a merge base that the new claim can map to.
A grant made after a lane forked, by a regrant or a carry, holds for that lane while its own lines read the same at
the fork: a claim at a base the lane's branch does not hold counts as recorded when the path's mode and contents are
the same at the lane's fork, and otherwise maps back to the fork by the rules a base edit maps forward by, holding
where the claimed lines read the same there. When they don't, the claim is refused, naming each commit that changed the
file since the fork; the lead's regrant at the lane's fork always holds, and once the story has an aligned round,
merging the base is the other way out.

A region grant may name its story with `--story KEY`, a story of this delivery assigned to that lane; a claim
without one is the lane's. When a story lands, each supervisor pass settles its merge, in journal order and once,
under the ownership lock: the story's own claims go, journalled as `ownership.released`. Another claim on a path the
merge changed that still maps stays as it is. One of the landed story's lane that no longer maps is carried to the
merge commit when every landed hunk that touches it lies wholly inside it, journalled as `ownership.carried`, which
names the lane's stories in flight on a branch older than the merge: until one merges the base, its review and
hand-off judge the claim as it stood before the carry, at its old base and span, and after that by the carried claim. Any other claim that no longer maps stays, and "Needs you" names it as needing a regrant, holding nothing; a
grant to its lane and story on that path, or its revocation, clears it. A grant checks overlap against the claims that
map at the current base, so a claim that no longer maps refuses no grant and is printed as needing a regrant. A
grant whose span touches a claim of the same lane and story makes the two one claim at the grant's base.

A grant may name its lines by anchor: `--around TEXT` stands in for `--start` and `--end`, and names the enclosing
block of the one line at `--base` that holds TEXT as an exact substring. No matching line, or more than one, is
refused, listing each match's line number and text (at most 10). In a Python file the block is the outermost
statement starting on that line, with its decorators, or on a line inside one, the smallest statement around it; in a
Markdown file, a heading's section up to the next heading of the same or a higher level, or another line's paragraph;
in any other text file, the line, the lines indented deeper after it, and a closing `}`, `]` or `)` line at its own
indentation. In a Python file each edge of a granted or carved span must start a logical line or end the file, so no
span cuts a statement in two; the grant is refused naming the statement and its lines. `--insert before` or
`--insert after` widens the span by one unclaimed line past that edge, so an insertion there falls strictly inside it;
a line past the file's end, or another claim's, is refused. `--anchor TEXT --through TEXT` names the span from the one
line at `--base` holding the anchor to the first line at or after it holding the through text, both exact substrings,
inclusive. No anchor line, more than one, or no through line at or after it, is refused, listing the matches as
`--around` does; the statement check applies unchanged, and the pair is refused beside `--start`, `--end` or
`--around`. Every grant, carve and carry prints each span it writes with its first and last line as text at its
base, each cut to 100 characters.

`lead-own --carve PATH --base B --give LANE:START-END[@KEY] [--give ...]` recomputes a file's claims in one write:
every claim on the path mapped to B, each give's lines cut out of the claims it overlaps, the remnants kept with their
lanes and stories, and the gives added. It writes all of that or nothing: an existing claim that doesn't map to B,
gives that overlap, a give to a lane the record doesn't hold, or a result that doesn't map to the current base
refuses it, changing nothing. A give may name its lines by anchor and widen them too, as
`LANE[+before|+after]:around=TEXT[@KEY]` or `LANE[+before|+after]:anchor=TEXT..through=TEXT[@KEY]`. B defaults to the current base head. Only the claims the carve cuts or merges
are anchored at B; the others keep their own base. It journals one `ownership.carved` with the claims
removed and added. Revoke-then-grant still works.
`lead-own --carry PATH --lane L [--story KEY]` carries each claim of that lane on the path, of that story when named,
from its own base to the current base head, when every base hunk since lies wholly outside its lines: for a span a
base edit shifted, or one an insertion at its edge left needing a regrant. A hunk that touches any of them refuses
the whole carry, naming each such hunk and writing nothing, so the lead regrants that claim. Each carried claim is
journalled as `ownership.carried` with `by: lead`.

Review preparation, hand-off and acceptance list every path and every hunk outside the lane's claims in one refusal.
Before review, a lane runs `claims-check KEY` in its checkout: the committed change from its merge base, or from the
newest base it merged with the lead's authorization, each path and hunk its claims hold, and each one it still
needs a claim for, with the request for the lead to run: by
`--around` and a quoted line, never by bare line numbers. An insertion at the edge of a span the lane holds needs
nothing unless another lane claims the far side: then the request overlaps that lane and only a carve gives it, and
it carries `--insert` only when that claim no longer maps. It writes
nothing, and exits 1 while anything is needed. `claims-check KEY --wait SECONDS` waits for the lead's grants instead
of being run again by hand: it fetches and reads the record every 2 seconds, prints the report again only when it
changes, and exits 0 as soon as nothing needs a claim, or 1 naming what is still needed when the time runs out.
`lead-claims [KEY...]` previews the queue's own ownership check on the
tree the queue would sync, built with `git merge-tree --write-tree` against the current base head, from each story's
handed head, or its pushed branch before a hand-off.

Assignment output names mapped spans in plan files. Review preparation and acceptance check the candidate's
committed diff against its merge base. Queue sync checks the merged tree against the current base before
publishing it.

A lane can keep an aligned review when it merges the delivery base before hand-off. Hand-off refuses a head
that doesn't merge cleanly into the current base outside the binding's regenerable paths, checked with
`git merge-tree --write-tree`; a conflicted path with a listing is refused only when both sides changed what it
lists, as the queue judges it. A base that moved without a conflict needs no merge: the queue syncs it. The lane
then runs `base-merge KEY` in its checkout, which records its own authorization of the base head, with `by: lane`,
and prints the merge and its finishing command; from a head already carried across one merge, it authorizes the
next. Once the queue holds the story, a base merge is the lead's:
from the lead checkout, run `lead-authorize-base-merge KEY --reviewed HEAD --base COMMIT` before the merge.
Repeat `--base` to authorize multiple exact base commits. Give the lane the printed merge commands, which bind
the authorization to the resulting commits through their commit-message trailer. The lane runs them and reruns
its gates and any required in-app and PR checks at its new head. Hand-off carries the original review when
each first-parent commit since review is an authorized two-parent base merge and the story's own change reads
the same after each merge as before it: the same paths, statuses and modes, and the same removed and added lines
in each hunk, where a separator an append adds to the line before it reads as one marker. Who owns what the base
changed does not matter. The hand-off records the reviewed and handed heads and the base commits.
A merge the lane already made is authorized after the fact with
`lead-authorize-base-merge KEY --reviewed HEAD --base COMMIT --merge MERGE`, one `--base`: MERGE must be on the
story's branch with exactly the reviewed head (or a head carried from it) and that base as its parents, in that
order. The command prints the paths the merge changed beyond its parents and records the merge, and the hand-off
carries the review across that exact commit with no trailer. Commits after the last authorized merge hand off with
no new round when every hunk lies inside a region of the lane granted at a merged-in base or later, on a file
unchanged since that base; a region at the lane's fork or an older base holds none of them. The hand-off records
their paths as `grantedPaths` and prints them with their line counts, and acceptance finds them again itself.
Use `lead-carry-review` for its existing queued-work flow.

A legacy record reads assignments and ownership from the delivery file until the lead runs `lead-own --seed`.
Lanes may share declared regenerable files with listing guards for digest refreshes. Listing changes still require
an explicit ownership decision, and the queue applies its conflict and listing guards. `handoff` asks the queue's own
listing check first: a candidate that adds or removes an output a listing names, in a listing its lane doesn't own, is
refused before anything is recorded, naming the file, the outputs and the `lead-own` to ask the lead for: a `--grant`
for a listing no lane holds, or a `--move` from each other lane that holds it. The
lane brief names each declared listing once, and says nothing when the binding declares none. A change to an output
the base binding declares under `regenerable.shared` needs no claim: `review-prepare`, `review-reduce`, `handoff` and
`lead-accept` verify it on the candidate's commit in a temporary worktree, with the base binding's own generators, and
refuse with `shared_output_irreproducible` or `shared_output_generator_failed`, naming the path or the step. The close-out archive
includes the delivery configuration with the record's effective ownership and assignments.

The agent-skills delivery workflow (`deliver-work` → `orchestrate-work`, `obtain-review`/`review-work`) leaves its
mechanical steps to the agent:
- filling a round brief per lens per round
- assembling round files that `capture-review` accepts
- journaling rounds
- capturing review evidence after hand-off
- checking each hand-off's claims
- running in-app checks without colliding over shared ports and sign-ins
- building the product-only branch

This skill does them as commands, so agents spend their attention on the work. It wraps the release it is installed
with, and replaces none of it: the `orchestrate-work` state tool and its round validator, the `obtain-review`
round-brief template and the lens charters, all found in the installed generation the tool runs from. Each brief
carries that generation's release identity, read from its own entry in the repository's receipt
(`.agent-skills/active.json`). It runs on POSIX hosts only.

Run it from the repository's top level, by the path every checkout of the delivery base resolves:

```bash
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py <command> ...
```

**New to it?** Start with [the adoption guide](references/adopting.md): installation, the configuration files, the
setup check, a first delivery as lead and as lane, host notes, the operating rules and troubleshooting. This page is
the command reference.

## Hosted delivery progress

When the binding shelf's `.agents/delivery-views.json` enables `hosted`, `lead-init`
and the supervisor start or adopt one independent hosted watcher. A normal
`lead-run --resume` keeps its public identity and explicitly resumes its writer
lease. Stopping the supervisor leaves this watcher alive. The watcher checks its
record, generation and recorded PID identity; a generation transition replaces
the verified owner. Generic renderers and tracker children receive no publishing
credential. The detached supervisor receives that credential through a private
pipe, never a command argument or a stored sidecar.
Before the binding shelf names its credential, discovery git runs with a
restricted OS/session environment. This also protects a token name changed on
the shelf. The hosted page shows what the local live view shows, from the same
record; a cut holding a configured secret's value or a credential-named field is
refused with its code.

Explicit lead status output, `doctor` and `view` show the hosted URL and local
publication status. These links grant public read access. Supervisor logs do not
print them. Local live views continue to run no publishers.

After `close-finished` marks the same `delivery.closed` entry in the record and
its archive, close records a durable terminal request. Publication adds at most
30 seconds to local close. The independent watcher retries the frozen terminal
cut for up to 10 minutes, then exits with `final-publication-pending`. Only a
matching receipt for that finished cut yields `final-published`.

Close notifies the existing owner before waiting for lifecycle control. The
credential-free notification fixes the original retry deadline even under lock
contention; repeated close commands do not extend it or replace an acknowledged
cut. Live pending status keeps the known URL and preceding receipt. During
active archive updates, status may briefly report bounded unavailability; stable
post-exit reads still validate the archived identity and receipt strictly.

The archive retains the identity, status, referenced pending bytes and frozen
terminal cut. `view --archive PATH` needs no token and starts no uploader.
From a configured checkout, `hosted-retry --archive PATH` reconciles and retries
that exact terminal cut with the same public ID; add `--resume` only to resume
an expired writer lease. It uses the checkout's trusted configuration and refuses
an archive while its original watcher remains alive. It waits up to a minute for
the cut to publish, else prints why it is pending and whether the archive's
watcher is still trying (`running`), waits for `--resume` (`halted`) or has
`stopped`. `hosted-retry --pending`
retries every archive whose final cut is still pending with no watcher, as a
close that ends pending already does for its own archive. A plain `hosted-retry`
retries the current delivery. The `hosted:` line never says `current` for a
publisher whose watcher has gone: it reads `stopped` (`owner_gone`), with the
code and since when for any state but `current` and the finals, and the fix for
a `failed` or `stopped` one on the seat that publishes it, and "Needs you" lists a `hostedStopped` item for one that stopped. Publishing failures leave local delivery execution
and tracker publishing independent.

## Integration bases

From any checkout at the target's tip, run `lead-setup KEY --plan PATH --integration BRANCH` with the usual
authority options. The target is the binding's base, and the checkout's HEAD must be its fetched remote tip, on any
branch or detached. A checkout behind, ahead of or diverged from that tip is refused, naming both, as is a target
the remote doesn't have. The branch must match a served base in the binding. The command creates the lead's
delivery checkout, drafts the delivery with `baseBranch` and `integrationTarget`, and points that
checkout's binding at the integration branch. Rerun the same setup to resume an existing matching checkout; a resume
asks nothing of the checkout's HEAD or branch. A delivery already running on the default branch keeps its key: move it
onto its own integration base with `lead-sync --to-integration BRANCH --reason TEXT` from its lead checkout, rather
than setting up a new delivery.

To join an integration base another delivery cut and published, run `lead-setup KEY --plan PATH --base BRANCH` from
any checkout but one on BRANCH. It adds KEY's lead checkout at its lane checkout path on a new `lead/KEY` branch at
BRANCH's remote tip, records both in KEY's resource ledger, names the worktree that holds BRANCH and leaves it there,
and drafts in the new checkout. That checkout reads its own delivery file, so `lead-push`, `lead-init` and `lead-brief`
with `--delivery KEY` run there, and `lead-push` publishes to BRANCH fast-forward under the merge slot. When BRANCH's
tip lacks the plan and the default branch's tip has it, setup commits the default branch's plan, and its review
record when there is one, on `lead/KEY` first, a commit `plans.home` exempts (references/adopting.md).

Add `--merge REF`, repeatable, to cut the base from the target's tip plus named work: a branch on the remote, or an
open change request's address, which the forge resolves to its head. Each is merged in the order given, as a merge
commit whose second parent is the ref's fetched head, all before the branch or the lead checkout exist, so a ref that
conflicts, isn't on the remote or is a change request that isn't open stops setup with nothing written. The plan and
the key are judged on the merged tree, so a plan only a merged branch holds is found. The target is never written.
The delivery file records the merges as `mergedAtSetup`, and a rerun with `--merge` resumes only with those refs in
that order; a rerun with none resumes too. `--merge` needs `--integration`.

Add `--stacked-on BRANCH` to build on another epic's candidate that hasn't landed: the base is cut at BRANCH's
fetched remote tip, and any `--merge` refs are merged on top. The target stays the binding's base, and the delivery
records `stackedOn` with the branch and the commit it was cut at. BRANCH must be on the remote, share history with the
target, and be neither the target nor the new base; its binding, which the lead checkout drafts with, must serve the
new base, and it must not already carry a delivery file for the key. Setup never adopts a branch cut by hand: a
rerun on an existing branch without a matching setup is refused and names `--stacked-on`. A rerun with no
`--stacked-on`, or naming the recorded branch, resumes; another is refused. Setup's closing line names the branch to
write in the program plan's `Cut from` column. Until the stacked-on epic lands, the delivery's change request into
the target carries that epic's work too, and `lead-integrate merged` and `lead-integrate requested` say whether the
fetched target holds it yet. `--stacked-on` needs `--integration`.
Review and commit the initial files there, push the integration branch, then run `--delivery KEY lead-init` and
`--delivery KEY lead-brief` there. The brief names the lead checkout and record used by the lanes.

At close-out, follow **Reviewing an integration base for the default branch** in the orchestrate-work guide.

## Program hubs

**Private program changes.** A hub is a report. Use the original trusted terminal and the
[private writer](references/rehearsal.md#program-changes) to compare member effects. Keep changes
unavailable if current coverage cannot be proved. A member permission never authorizes the program.

A program is a plan whose `## Epics` table names its member deliveries (plan-work's **Plan Format for a Program**).
`program-view --plan <program plan>` builds its hub, `delivery-program/1`, into the main checkout's
`<work directory>/program/<folder>/program.json`, where `<folder>` is the program plan's folder name. It needs no
delivery file, record or tracker. With `plans.home` set, it reads the program plan, the folder's other plans and each
member's plan and review record from the default branch's tip on the remote, wherever it runs, and under `integration`
a member's from its integration branch's tip once the remote has it, and it refuses while the remote's default
branch isn't known here, naming `git remote set-head`; without it, from the working tree. Each member is found by its live record, else its archive, else its member card on
the remote, else its plan preview, by its slug or its plan path, else its plan file; a keyed member found nowhere is
marked `unfound`, with why. A member card (`member-card/1`) is pushed fast-forward to `refs/agent-skills/cards/` on
the member's own remote by `plan-view`'s hosted preview, by `lead-init` and `lead-close`, and by the supervisor's `card`
step when its page or phase moves, where a program plan here claims the plan or `program.cards` is set; the hub reads
another repository's cards from that repository's remote, fetched into `refs/agent-skills-peers/cards/`. Its state and flags come from what that holds. Its release comes from the program's own forge
snapshot: the binding's `state.forgeSnapshot`, a `github` or `bitbucket` one, run with `--program`, kept as `forge.json`
beside `program.json`. A snapshot that fails keeps the last `forge.json` and is said as a warning, never failing the
command. An archived member is read from `latest`, or from its newest close's archive when that one's last journal entry is
later; its hosted page is published from `latest` either way. The hub reads members only from this machine's records and archives, so a member led from another machine
shows only once its record or archive reaches this checkout. Until then its line shows what its plan says. A member
whose record or archive folder can no longer be read, or is gone, keeps the line the hub last built from it: a closed
line stays as it closed, with no marks, and any other line keeps its state with the `stale` mark. With no earlier build,
its line shows what its plan says, with the `stale` mark; it never reads as a delivery under way.

A member from another repository, whose row names that repository, is read from the hosted page its row links:
`program-view` asks the page's `/current` for its cut's digest, reads `/snapshots/<digest>`, checks it against that
digest, and keeps its record, journal and "Needs you" list in `members/<KEY>/` beside `program.json`, read as an archive
is. A page that can't be read is said as a warning, never failing the command, and the line keeps the copy from its last
read, or stays plan-side without one. Every page is asked for under one client name, `delivery-hub/1`, the same on every
machine. A line standing on that copy, or on its member's card, says so with the reason and the time those facts are
from, until the page is read again. The hub's watcher reads each such page again when it takes the program's forge
snapshot, at most every 5 minutes; the local page shows the copy as last read. Its hosted page opens from its line, on
the local hub and the hosted one.

Every live view this repository runs serves the hub locally at `/program/<folder>`, drawn on request from
`program.json`. Each member's state is read afresh from its record. The page asks again every 3 seconds, and the server
answers 304 while `program.json`, every member's record and the minute stand still.

The workflows keep the hosted hub current, and the operator runs nothing for it. Where `.agents/delivery-views.json`
configures `hosted` and the publishing credential is held, these commands rebuild the hub and start its own hosted
watcher, or adopt the running one:

- `program-view` on the program plan;
- `plan-view` on the program plan or on a member's plan;
- `lead-init` and `lead-close` of any member;
- each pass of a member's own hosted watcher, while the hub's watcher isn't running and the hub hasn't published its
  Complete cut, at most once a minute.

A background publish writes what it says to `hosted-hub.log` in the hub's folder. A member's watcher learns its
program's hub when it starts, so a watcher already running when a release holding the hub is applied publishes the hub
only once it restarts.

A publish the workflows start runs from the main checkout when that holds the program plan and an installed generation,
so the hub's watcher outlives any lead checkout a member's close removes. Otherwise it runs from the command's own
checkout, as `program-view` run by hand does. The watcher re-reads the program through `program-cut`. Each watcher is recorded in the
repository's hub registry, `agent-skills/programs/` beside the delivery registry in the git common directory. Any
run-delivery command run in the repository brings back a registered hub whose watcher died, unless its program is
Complete. Once the viewer holds a Complete cut, that cut is the hub's last, and its watcher stops for good.
The hub's watcher resumes its own lease when it lapsed, as a viewer redeploy leaves it. A watcher that stopped on a
failure is retried by the next `program-view`, which says the failure and its code, and `doctor` names each such hub.
`lead-retire` keeps a checkout a hub publishes from until its program is Complete.

After each hub cut the viewer accepts, the watcher runs `program-links`, which leaves the hub's link beside each member
record whose hosted identity this publisher holds. A live member's next cut links up to the hub, and a member that
closes later carries the link in its final cut. A member already archived when the hub first publishes is republished
once from its archive, as `hosted-retry --archive --resume` does, with one cut that adds only the hub's link. Its
archive's `hosted-program-republish.json` records the republish once the viewer accepts that cut, so it never repeats.
A republish that fails is tried again on each hub pass. A viewer deployed before the program type refuses a hub cut
with `unsupported_renderer`, so redeploy the hosted viewer before applying a release that publishes hubs.

The program session listens with `program-wait --plan <program plan>`, which wakes once for each new item of the hub's
attention: an operator's item, a lead's item the supervisor marked overdue at the operator's level, a lead not
listening, or a member whose hosted page has fallen behind, or couldn't be read and whose line's facts are over an hour
old. Each wake runs the binding's `program.notify` once, when
it is set, with the new items (references/config.md). `program-wake` prints the wakes not yet read. A viewer deployed
before the `page` mark refuses a hub cut that carries one, so redeploy the hosted viewer before applying a release that
marks pages.

The program lead checks the integration base with `program-ready --plan <program plan> [--base B]` when the members
have landed; nothing runs it by itself. It merges the default branch into a dry-run checkout of the base under the work
directory's `program-ready/`, resolving plan files to their home as `lead-sync` does, and a conflict anywhere else, or
in a member's own plan its base amended, ends the run there with no build or suite. On a clean merge it runs each
`program.builds` (references/config.md), then the binding's `fullHealth` under the machine claim `lead-suite` takes,
and writes `ready.json` (`program-ready/1`) in the hub's folder, each failure's whole log in `ready-logs/` beside it,
then rebuilds the hub. The hub's "Ready for release" line reads `ready`, `failing` with each conflict, build and the
suite that failed, `stale` once either remote head moves past the one checked, or `unchecked`. A viewer deployed before
the readiness line refuses a hub cut that carries one, so redeploy the hosted viewer before applying a release that
checks readiness.

## Commands

| Who | Command | What it does |
| --- | --- | --- |
| Lane | `consult KEY OBLIGATION WORK DIGEST` | Check one owner's event on stdin. See Focused advice for dispatch and return. |
| Lane | `lane-start <key> [--base B]` | Begins a story: its own checkout from the base, the prepare step, the lane's focus and the story's start. Refuses first, before it makes or records anything, when neither the first `node` on `PATH` nor any nvm Node meets the runtime's `nodeMinimum` (an nvm Node that meets it is put first on the tool's own `PATH` instead, as every command does), or the interpreter running it or the first `python3` on `PATH` is below Python 3.11, naming each and its fix. With `format.laneHooks: "bypass"`, it sets `core.hooksPath` in the lane worktree's own git configuration to an empty folder, so that checkout's plain-git commits run no repository hook while the main checkout's still do, and says so; run once the setting is gone, it removes its own. Run again, it changes nothing. |
| Lane | `review-prepare <key> --round N [--grace] [--restart] [--lenses IDS --lenses-reason T]` | The story's lenses are the mandated pair plus the declared story lenses the lane chooses at round 1 with `--lenses` (the mandated pair named too, each once) and `--lenses-reason` (at most 600 characters); without `--lenses`, every declared story lens not on request, plus the lenses the story's brief names: a lens on request (`"default": false`) runs only when `--lenses` or the story's brief names it, and `--lenses` leaving out a brief lens is refused. The meta's `requested` says who asked for each lens on request, `lane` or `brief`. The set and reason are fixed at round 1 and printed: later rounds keep them and refuse a different `--lenses`, and a restart of round 1 may choose again, recording the set it replaced. A lens declared for plan review only is never a story lens. Private, prepared checkout per lens at HEAD, kept across the story's rounds: each round resets it to exactly that round's candidate, keeping its ignored environment unless the prepare commands or a dependency file changed, which prepares it again; the review's last reduction removes it. One filled round brief per lens (with the story's in-app records); prints the reviewer prompts. A prepared round is only redone with `--restart`, which is recorded for the lead. Shows each of the binding's guards as the lane's last gate run recorded it at the candidate, or its recorded skip; it never runs them. After them, under a binding with a `selection.catalogue`, it prints the candidate's proposal as `check <key> --proposed` prints it, and never refuses for a check not run. Each lens checkout is set up for the proposed checks: each catalogue prerequisite of one that has none of its own (`hosted.install`, say) runs in catalogue order, in its `cwd` under the checkout, with the binding's `environment`, bounded by its `timeoutSeconds`. The prepared stamp, written last, records the ids set up, so a later round runs only what is missing and a dependency change runs them again. A failed setup stops the preparation, naming the check and the end of its output, before the round is journalled. The brief's checks fill names each reader's check with its `cwd` and `argv`, and whether the checkout is set up for it. |
| Lane | `review-reduce <key> --round N` | Checks each lens result against its brief, assembles and validates the round file, journals it, cleans up. A mismatched result is kept as an attempt and only that lens re-runs. Idempotent. Like `review-prepare` and `handoff`, it judges the story's change from the merge base with the base, or, once the head merged a base the record authorized for the story, from the newest such merged-in base, read from the record and the head's history, never from a remote-tracking ref the checkout hasn't fetched. A base merged with no authorization for the story counts as its own change only while the checkout's base ref is older than it; fetched past it, the merge base is that base, as before. A refused path that an authorized merge's resolution changed names that merge. |
| Lane | `review-wait <key> --round N [--seconds S]` | Waits in the foreground, inside the lane's turn, until every lens's result path in the round's meta holds JSON that parses, then exits 0. When `S` runs out (default 540, inside a host's ten-minute command limit) it exits 4 naming the lenses still out, and the lane runs it again. `review-prepare`'s prompts tell each reviewer to write its final JSON to its result path as its last step; a reviewer that returned without writing it has its final message saved with `review-save`. |
| Lane | `review-save <key> --round N --lens ID [--from FILE]` | Saves a lens's final message, from `--from FILE` or stdin, to the prepared round's result path: one surrounding code fence, with or without a `json` tag, is stripped and nothing else, and the rest is checked against the round's brief by the reduce's own checker before it is written whole, through a temporary file and a rename. It refuses, writing nothing, a message that isn't JSON or doesn't match its brief, naming each problem, a round that isn't prepared, a lens outside the round's set, and a result path that already holds other bytes; the same bytes again change nothing. A refusal is no attempt. `plan-review save --lens ID [--plan PATH]` and `lead-integrate review-save --round N --lens ID` save a plan review's and an integration round's the same way. |
| Lane | `claims-check <key> [--wait SECONDS]` | Reports the committed change from the merge base with the current base, or the newest base an authorized merge brought in, to `HEAD` against the lane's claims: each path a whole-file claim holds, each hunk inside one of its spans, and every hunk, creation, deletion, rename, mode or binary change it still needs a claim for, with the `lead-own` request for each. Writes and journals nothing. Exits 0 when nothing is needed, 1 otherwise. `--wait SECONDS` reads the record again every 2 seconds, printing the report only when it changes, until nothing is needed (0) or the time runs out (1, naming what is still needed). |
| Lane | `gate <key> [--keep-going] [--skip-guards --why T] [--now --why T]` | First runs the binding's `selection.guards` through `merge_queue.py run-checks` at HEAD, printing each guard's result and median and the prepare time; a guard whose latest kept record at this tree still applies, as the queue's `applies` answers without the facts, is reused rather than run again. A guard that fails stops `gate` before the repository's gates run. Guard records, or a skip and its reason, sit under `guards` in `gates.json`, so `results` and the hand-off's gate check are unchanged; `--skip-guards` without `--why` is a usage error, and the hand-off shows the skip. Then runs the repository's gates in order (each in its own process group), recorded against HEAD. An inline gate past its `timeoutSeconds` is sent `SIGTERM`, given up to 5 seconds to stop, and its group then killed; it is recorded as a failed gate with `timedOut`, its `limitSeconds` and what it printed, `gates.json` is written as for any failure, `--keep-going` goes on after it, and the hand-off names it as `<id> timed out at its <N>s limit`. A gate or guard run through run-checks that its limit stopped is recorded the same way, and run-checks says first when a check's slowest passed run reached 90% of its limit. A failed or timed-out inline gate keeps its whole output, byte for byte, at `review/<key>/gate-logs/<head>-<id>.log`, which its result names as `log` and the printed result names after the tail, and names its failing tests from the binding's failure pattern; a gate run through run-checks prints its failing tests as `check` does. A failed gate stops the run; with `--keep-going` the gates after it still run, id gates and inline ones alike, each recorded, so every gate has a result at the head; the record says `passed: false`, `gate` exits 1, and only a run where every gate passed stamps the in-app build. A failed guard still stops it before any gate. A gate named by a binding check id runs through `merge_queue.py run-checks`; `gates.json` keeps each gate's run record, `where: runner` for an id gate and `where: checkout` for an inline one. Each guard and id gate claims machine slots there and waits while the machine is full; `--now --why` runs them at once, `--now` without `--why` is a usage error, `--why` goes with `--skip-guards` or `--now`, and one `--why` gives the reason for both. Inline gates claim nothing. A story's `gate` journals `lane.run.started` when it starts and `lane.run.finished` when it ends, with every result, and keeps the run's progress file while it goes (the orchestration guide's "A lane's run as it goes"); it first ends the story's own earlier run when that one was killed. |
| Lane | `format [<key>]` | With `format` declared in `.agents/run-delivery.json`, runs its `fix` in the current checkout over the files that differ from the merge base with the delivery's base, committed or not, and the untracked files git doesn't ignore, and prints each file whose bytes it changed. It stages and commits nothing. It never passes a deleted file, a symlink, a submodule, the installed release, the work and record folders, the delivery files, the plan with its lane brief, notes and review record, or what `format.exclude` matches; with no file left the fix doesn't run, and a long list is passed in several runs. A fix program that doesn't resolve is refused, naming the binding's prepare step, and changes nothing. When the format check is the guard that failed, `gate`, `handoff`, `lead-accept`, `lead-push` and "Needs you" name this command, then a commit and `gate <key>`. |
| Lane | `check <key> <ids> [--now --why T] [--tests IDS]` or `check <key> --proposed` | Runs checks by id at HEAD through `merge_queue.py run-checks`, the way the queue does, and appends each record it prints to `checks.jsonl` in the story's review folder. Prints each check's result and its median from the record's check history, and the time the prepare steps and checkout took. A failed check's line names its failing tests, from its declared report or the binding's failure pattern (the first five, then how many more), and the report's totals; one that names none and declares no report is followed by one line saying so, pointing at config.md's "A check's `report`". Exits 1 when a check didn't pass. Each check claims machine slots in `run-checks` and waits while the machine is full: what it says while it waits, naming the claims it waits behind, reaches this command's stderr as it arrives. `--now --why` runs them at once, and the machine's history records the reason. `--proposed` runs nothing and needs no review round: it prints the checks the story's diff, from its merge base with the delivery base to `HEAD`, brings as the lead's `select` would choose them over the base's binding (the state tool's `resolve_selection`): the test modules the diff changes; the test modules that name what it changes in a Python source outside the test folders, a changed definition, a direct caller of one or a sub-command whose parser line or handler changed, each with the name and the file (a name more than 25 modules match is named with its count instead), which the queue's `select` never adds; the story's own catalogue entries, each guard, each reader's check with the path it reads, and each prerequisite, named with the check that needs it. Each line says whether the lane keeps a record of that check that passed at `HEAD`'s tree, from `checks.jsonl` and the last gate run, its guards included; a record at an ancestor counts as not run, and a failed one as not passed. It ends with the one `check <key> <ids>` command that runs the rest, with their prerequisites, and exits 0. With ids, `--now` or `--why`, it is a usage error. The delivery's own key is taken in the lead's checkout once the record has an integration step: its records go to `integration/checks.jsonl` in the delivery's review folder, and `--proposed` prints the modules both sides of the latest `lead-integrate merged` merge touch, each with its record at `HEAD`'s tree. Elsewhere that key is refused, writing nothing. With `--tests IDS`, the one check named, which must declare `namedTests` and a `report`, runs only those tests through `run-checks --tests`, after its prerequisites run whole; it passes only when its report shows each ran and passed, and its record says `only`. Such a record never counts as the check's run: the hand-off's evidence, `gate`'s reuse and the proposal leave it out, and it shows as partial. Run every test module the story touches whole before you hand off; `--proposed` names them, and a `--tests` run is for working. A story's `check` journals its start and end and keeps its progress file as `gate` does; the delivery's own key journals neither. |
| Lane or lens | `mutants <key> <name> --mutants FILE [--out PATH] [--timeout S] [--no-regenerate] [--now --why T] -- ARGV...` | Proves that a check kills named mutants. `FILE` is a JSON list of `{"file", "find", "replace"}`, each with an optional `id`; an empty or malformed list is a usage error that writes nothing. Refuses uncommitted or untracked files, as `review-prepare` does, and never writes the checkout it runs from: under one machine claim it brings a private copy of `HEAD` under the work folder (`mutants/<key>`, kept and reset across runs like a lens checkout, prepared again only when a dependency file changed) and runs ARGV there with the binding's `environment`. ARGV must pass with no mutant first, or the command refuses and judges nothing. Then each mutant is applied (`find` is literal and must match exactly once in a tracked regular file inside the checkout, and `replace` must change it), the binding's regenerators run unless `--no-regenerate`, ARGV runs bounded by `--timeout` (default 600 seconds), and the copy is restored, or made afresh when it isn't clean at `HEAD`'s tree. Each mutant is `killed` (ARGV exited non-zero), `survived` (it exited 0), `not applied` or `not judged` (a timeout or a failed regenerator), the last two with a reason; a judged one carries the exit and seconds. One run uses a copy at a time: a lock beside it, released by the kernel however its holder ends, names the holder's pid to a second run, which stops. The record, `mutants/<name>.json` in the story's review folder or at `--out`, is rewritten after each mutant, and says `finished` and `interrupted`. The last line cites it by path and sha256 with the counts. Exits 0 when every mutant was killed, 1 otherwise, 2 on a usage error, and 130 on SIGINT or SIGTERM, after stopping the check, restoring the copy and marking the unrun mutants not judged. The delivery's own key is taken, in any checkout, a lens's included, while an integration review round is prepared: the delivery key's latest `review.started` has no `review.round` journalled for its round, a restart being the same round. Its record then goes to `integration/mutants/<name>.json` in the delivery's review folder, and its copy is `mutants/<delivery>`. Otherwise that key is refused, writing nothing. |
| Any | `claim [--slots N] [--label L] [--exclusive] [--now --why T] [--wait-seconds S] -- ARGV...` | Claims machine slots in the ledger every repository on the machine shares (orchestrate-work's `machine.py`), naming this delivery and the story whose checkout it runs in, or, with no delivery it can tell and no `--delivery`, no delivery at all, saying "no delivery: the claim is unattributed"; waits while the machine is full, saying on stderr what it waits behind, when that should free up and how many slots are free now; then runs ARGV under the claim, measures it into the machine's cost record, so the next claim of its label carries a measured estimate, and releases the claim whatever happens to the run. ARGV and everything it starts run under the claim (`AGENT_SKILLS_MACHINE_CLAIM`), so a claiming command inside, such as `check`, never waits behind it. `--now --why` runs at once: the machine's history records the reason, and a delivery with a record journals it as a decision; with no delivery, the machine's history alone records it. `--wait-seconds` caps the wait: a wait that ends unadmitted runs nothing and exits 75. With a machine ledger that can't be used, it says so and runs ARGV unclaimed. Exits with ARGV's exit. |
| Lane | `build [<key>]` | The in-app build, stamped with its commit. With no key, the delivery's integration build, whose `{key}` is the delivery's own key. |
| Lane | `app-check <key> <name> --mode hold\|fail\|loaded --path P ... [--baseline \| --probe]` | One in-app check under the lease, scored against strict rules and logged. `--probe` looks things up without making evidence. |
| Lane | `push <key>` | Pushes the story's own branch from its own checkout, never forced. Refused unless the delivery grants `push`. |
| Lane | `app-video <key> <name> --mode hold\|fail\|loaded --path P ... [--after-build DIR]` | Records the same steps on the baseline build and on this build (or `--after-build`), and stitches a before/after clip. Required at hand-off for stories marked `"evidence": "video"`. |
| Lane | `open-pr <key> --title T --body-file F` | The story's draft PR into the delivery base, through the forge adapter. Refused unless the delivery grants `draftPullRequests`. |
| Lane | `pr-review <key> [--wait]` | With `review.pr`: waits for the pipeline at HEAD and its review comment, saves it and prints it for triage. With a list of reviewers, each required or optional, it waits for every one, records an optional one that posts nothing within the settle as absent, and prints each review under its id. A transient forge failure inside the wait is retried. A required reviewer that posts nothing within the settle after the pipeline goes green stops it with exit 3 and a `silent reviewer` line, which the lane hands off blocked on rather than waiting again. Reported as unsupported by a forge adapter without a `reviews` command. |
| Merge queue | `pr-review-current (--branch B \| --url U) --head H [--wait]` | The binding's `reviewGate`, finding the pull request by its source branch, or named by `--url` with no `find`: exits 0 only when `review.pr`'s review is current and its pipeline passed at that head (with a list, every required reviewer's; an optional one never blocks), waiting up to `waitSeconds` with `--wait`; otherwise exits non-zero with one line on stderr saying why: 4 when the wait ended before every required review arrived or with the pipeline still pending, 75 when its last forge call failed transiently, 3 when a required reviewer is silent after the settle, 2 for anything else. |
| Lead | `followup start <key> --of EPIC --base B --pr URL... [--after URL...] --strategy merge\|squash` | Opens a follow-up's own small record at the work directory's `deliveries/<key>/`, never the closed delivery's: `<key>` is the follow-up's own tracker item, and `meta.followUp` holds EPIC, the served base B its pull requests merge into, how the forge merges them, and the `--pr` pull requests in the order given, each merged after the one before. `--after` names pull requests, of this repository or another, that must read merged before the first merges. A `--pr` must be this repository's, by the forge settings' `repository` in its address: another repository's is refused, naming `--after`, and no record is opened. Journals `followup.opened`. |
| Lead | `followup run <key>` | In the foreground, until every pull request merged or one stopped: for each in order, reads each `--after` pull request through the forge's `get --url` until it reads merged, then the pull request's head, and waits there as `pr-review-current --url --wait` does for its pipeline and every required review, waiting again at a new head when it is pushed to (`followup.reviewed` with `movedFrom`). Once the gates pass (`followup.reviewed` with the verdict), it merges through the forge's `merge --url --head`, so a head that moved is never merged (`followup.merged`). A blocking verdict, a failed pipeline, an `--after` pull request that closed or a merge the forge refuses stops that pull request with the forge's or the reviewer's words (`followup.stopped`), and the ones after it keep waiting. It never pushes. Run again, it resumes at the first pull request not merged, at the head it last recorded. |
| Lane | `handoff <key> --pr URL [--checks IDS] [--pr-review-triage [ID=]T]... [--findings T] [--blocked LABEL=REASON]...` | Verifies everything, captures review evidence, hands off, prints the messages; the last round must carry every lens of the story's set, which the message names with its reason. `--checks` names the checks the lane ran, by the binding's catalogue ids, comma-separated: the base's ids, and the entries the story adds, which are the ids in `selection.catalogue` of the binding committed at `HEAD` that the base's catalogue doesn't hold and no binding check of the base's uses (an uncommitted edit, or a binding at `HEAD` that is missing or doesn't parse, adds none). An id that runs on every candidate through the binding's `alwaysRun`, and is in no catalogue, is left out of the checks it records, and one line says it always runs and needn't be selected; with nothing left, it hands off naming none. A `fallback` id is refused like any other. On a binding that declares no `selection.catalogue`, `--checks` is refused, saying the hand-off needs none: run it again without it. An id in neither is refused, naming both catalogues. An id the lane has no record of at all, from `check` or a gate, is refused, naming every such id and the `check` command that records them. The ids are shown in the message, each added one marked `(added by this story)`, then each as recorded, with its head and result, a check the story adds included, a record at an older head shown with that head, or as recorded with none the hand-off carries, and kept on the record as given, for the lead's acceptance to propose. For each check the binding defines and `reuse.exclude` doesn't name, the hand-off carries as evidence the latest record from `check` or `gate` at the handed head or its nearest ancestor, whatever its result, so a later failure replaces an earlier pass; whether it applies is the queue's to answer, and a missing record refuses nothing. Guard records from the gate run count alike. The message shows each guard's record at the head, or the recorded skip and its reason, which the tracker post carries too. The message and the tracker post name each check `check <key> --proposed` would propose at the handed head that the lane keeps no pass of at its tree, each marked `(not run)` or with its failed result (a record at an ancestor only is not run at the tree); that refuses nothing. With `review.pr`, `--pr-review-triage` says how each current PR review was handled: `ID=TEXT` once per current reviewer, or a bare text when exactly one is current. `--blocked gate:<id>=<reason>` hands off with that gate failed at the head: the gate run there must give every gate a result (`gate --keep-going`), and the validation line, in the message and the tracker post, reads each gate `ok` or `BLOCKED` with its reason; a label naming no declared gate, a guard, a gate that passed at the head, or a gate with no result there is refused, naming it, and a failed gate no label names is refused, naming the label that would block it. A `gate:` label is left out of the in-app lines. A refused hand-off keeps no labels. A `--checks` id whose only record is a `--tests` run counts as recorded, and shows as partial in "checks run, as recorded" and among the proposed checks not passed, never as passed; its evidence carries no record of it. Nothing refuses a hand-off for that, but each test module the story touches is run whole first. Under `noDeferrals` it refuses a last round whose evidence holds a note, a string with "Declined", "not filed" or "surviving mutant" in any case, naming each note and its lens. |
| Lane or lead | `note-gap --class workflow\|repo\|host --text T --why W [--subject KEY] [--evidence FILE] [--command TEXT] [--same-as N]` | Journals friction as it happens, as `gap.noted`. A lane notes on its current story under its own writer; the lead on the delivery's key unless `--subject` names a story. A workflow gap needs `--evidence`, records the running release id and generation, and is matched only against workflow gaps of that release; repo and host gaps match on class alone. It first lists the open gaps of the class, by journal id; a note whose text equals one's (casefolded, whitespace collapsed) or that names `--same-as N` is journalled as an occurrence, `occurrenceOf: N`. `--same-as` naming no `gap.noted`, or one of another class, is refused. The evidence is copied into the record's `gaps/<id>/` with its sha256. At close-out repo gaps become follow-ups keyed `gap-<id>`, workflow gaps go into `<archive>.workflow-gaps.md` by release, and every gap is listed in the friction stub's "Gaps noted". Nothing is posted to the tracker for a note. |
| Lane | `base-merge <key> [--finish [--keep PATH:LINE]... [--why T]]` | Before hand-off, when HEAD conflicts with the moved base: authorizes the lane's own merge of the base head from its last aligned review (`base.merge.authorized` with `by: lane`), and prints the merge and its finishing command. Refuses a story the queue holds (queued, checking or merged: that is `lead-authorize-base-merge`), a base head already in `HEAD`'s history, and a checkout neither at the last aligned round's head nor at a head carried from it. `--finish`, the finishing command it prints for a merge that stopped on a conflict, commits that merge with its authorization's trailer once every conflict is staged and the merge check passes for each path both sides changed, except a listing the base binding declares regenerable, which is recomputed from the merged tree so neither side's digests survive: each side's inserted or replaced hunks against their merge base appear in the staged result, read once the other side's additions inside them are set aside (a result that deletes the file keeps none), and a Python file parses and defines no test more times than either side does. It refuses, naming each missing hunk by `PATH:LINE` with its side and first lines, each test defined twice, or the parse error, and refuses a merge of a commit no authorization for the story names; a hunk left out on purpose is named with `--keep PATH:LINE --why T`, written with its reason in the merge's own message, before its trailer. |
| Lane or lead | `merge-check [PATH]...` | During a conflicted merge, before or after `git add`: runs the merge check on each path both sides changed, or each PATH, less the binding's regenerable listings, reading the sides from the merge base, `HEAD` and `MERGE_HEAD` rather than git's index stages, and the result from the working tree. It writes nothing, and exits 2 naming what it finds. |
| Lane | `handoff <key> --no-change --evidence TEXT\|@FILE` | A story whose criteria already hold on the base: hands it off with the evidence, naming each criterion by id, and the base head it ran at (the checkout's HEAD, which the base must hold). No branch, PR or review round, and it never enters the merge queue. |
| Lead | `lead-setup <key> --plan P (--base B \| --integration B [--stacked-on BRANCH] [--merge REF]...) [--base-chosen-by WHO] [--pattern RE] (--authority push,draftPullRequests[,readyPullRequests] --granted-by WHO \| --no-authority) [--tracker-snapshot F] [--ship-from REF] [--approvals-section S] [--out-of-scope-section S] [--headline T] [--why TEXT]` | Drafts `.agents/deliveries/<key>.json` from the plan's headings (by default plan-work's `### KEY. Title` under `## Stories`; `--pattern` names groups `key`, `title`, optional `label`, `pinned`), cross-checked with the tracker. From a plan in plan-work's format it drafts each story's lane and `after` keys, each lane's `owns` from the `Units and order` table's lowest-tier row, and each story's criteria from its tracker item's Acceptance Criteria (the snapshot file, else the binding's `trackerSnapshot`), and notes what it couldn't draft, and the approvals and out-of-scope list from the named sections' list items; drafts one finish line per top-level item of the plan's `## Finish line` section, `finish-1` onwards in order, read as the plan preview reads it, each with empty `covers` so only the lead marks it met, and says how many it drafted, or notes a plan with no such section or no list in it; finds the tooling commit. Writes nothing until it has the operator's grant to lanes, or `--no-authority`; `readyPullRequests` is the lead's grant, which `lead-accept` marks drafts ready under. `--force` keeps `planReview`, `approvals`, `outOfScope`, `finish`, `stackedOn`, `mergedAtSetup` and the grant, adding the `evidence-page` finish line to the kept lines when a story has video evidence and they lack it. On a binding that serves several bases, a setup naming none refuses with the question for the operator, naming each served base once, and `--base` or `--integration` needs `--base-chosen-by WHO`, which drafts the approval `base`, done, naming the base and who chose it; a file drafted again keeps it. With `--integration`, each `--merge REF` (a branch on the remote, or an open change request's address) is merged into the new base, in order, before anything is drafted, and recorded as `mergedAtSetup`; `--stacked-on BRANCH` cuts the base at another epic's candidate branch instead of the target's tip, recorded as `stackedOn`. Before it writes anything, and with `--integration` before it cuts a branch or adds a checkout, it stops on each story the plan names whose tracker item's `sections` lack one of the ticket template's eight (Summary, Scope, Acceptance Criteria, Test Scenarios, Execution Posture, Expected Sensors, Compounding Opportunity and Dependencies, by exact title), naming each story's missing sections and the configured tracker's ticketing skill; an existing item is fixed in the tracker. `--why TEXT` sets up anyway: the decision is held per delivery key in the work directory, as `held-decisions/<key>.jsonl`, wherever the delivery file later puts the record, and `lead-init`, or the next lead command after an interrupted one, journals it as a recorded decision, with any an older generation held in the flow log folder's `held-decisions.jsonl`, once each; `--force` replaces setup's own held decision, and `lead-init --replace` leaves the file for the fresh record. A snapshot that gives a story no `sections`, or no snapshot, stops nothing: setup notes the sections weren't checked, and `--why` is then a usage error, as it is with nothing missing. It drafts the `headline` from `--headline`, else the plan's title or first `# ` heading without " - Plan", and refuses with `setup.no_headline`, before anything is written or cut, when there is none or it is only the key. It drafts `outcome` from the epic's `## Outcome` in the snapshot's `parent`, else the plan's `## Goal`, and notes when it drafts none; `--force` keeps the file's `outcome` (references/config.md). |
| Lead | `plan-review prepare [--restart]` | Reviews the plan before it is approved, with the delivery file's `planReview.lenses`, fixed at round 1: a clean checkout of the committed plan per lens, identity-checked, and one unbounded round brief each; prints the reviewer prompts. A round whose candidate is the last one's is refused. With `--plan`, ends by rebuilding the plan's preview and printing its links, as `plan-view` does. |
| Lead | `plan-review save --lens ID [--plan PATH] [--from FILE]` | Saves a plan lens's final message to the prepared round's result path, checked against its brief, as `review-save` does for a story. |
| Lead | `plan-review reduce` | Checks each lens result (P2 and P3 notes belong in evidence; nothing is deferred), the end identity checks, then records the round, removes its checkouts, and says when the review isn't converging. Rebuilds the plan once the record exists. With `--plan`, a round that leaves every lens aligned writes the plan's review record beside it, `<plan>.review.json`, and keeps a hand-written one, then rebuilds the plan's preview and prints its links, as `plan-view` does. It names the next step, the configured tracker's ticketing skill with the plan's path (for example `next: $create-linear-ticket docs/plans/x.md`), or that no ticketing skill is configured and why; a reduce run again on the aligned review prints it again, and a delivery's own plan review, a round left open and `plan-review end` print none. Nothing is refused. |
| Lead | `plan-review end --reason T` | Ends a review that isn't converging, with the operator's reason (at most 600 characters). No round count ends one. With `--plan`, writes the review record as `reduce` does, with the reason and the findings left open among its residual risks, then rebuilds the plan's preview and prints its links. A preview that can't be built is said in one line and never changes a `plan-review` command's outcome. |
| Any | `plan-view --plan P [--stop]` | Builds or rebuilds a plan's preview, with no delivery file, record, tracker or forge: the plan as committed at `HEAD` (uncommitted edits are left out; a plan `HEAD` doesn't hold is refused) and its `plan-review` store, as the line map's plan chapter, marked agent review only. It keeps the preview's record in the work directory's `plan-preview/<reviewSlug>/`, which a rebuild never replaces; a preview built by an older release is moved to the applied one, saying `plan preview: moved the preview record to <releaseId>`, and one rebuilt by a generation the receipt names only as `previous` is refused as before. It serves it on its own live view with the binding's `liveHome` renderer alone on a port derived from `plan-<reviewSlug>`, publishes it where `.agents/delivery-views.json` configures `hosted`, every sidecar in that folder, and prints `plan preview: <local>` and `plan preview (hosted): <link>`, or one line saying why it wasn't published. Prints nothing where the repository has neither. Once a delivery adopts the review, the preview is rebuilt once as handed to it, and its processes stop when the hosted page shows that. `--stop` stops the preview's live view and hosted publisher, by the pids its folder records. |
| Any | `program-view --plan P` | Builds a program's hub from the program plan `P` and its members, with no delivery file, record or tracker (**Program hubs**), and takes the program's forge snapshot so each line reads its release. Prints the program's name, how many lines and members it has, and whether it wrote `program.json`. It then prints the program's state and headline, any note and warnings, and, where the repository publishes a hosted view, `hosted hub: <link>`, or why it wasn't published. Last it prints `local hub: <address>/program/<folder>/` when a live server runs for the repository, else the live view command that starts one. Refuses a plan with no Epics table, a key two program plans name, and a plan that would replace the hub of another program plan in a folder of the same name. `program-cut` and `program-links` are the hub watcher's own steps, never run by hand. |
| Any | `program-members --plan P` | Prints the members of the program plan `P` as its hub reads them now, one `program-members/1` JSON document: whether its membership is `complete`, each member's key, plan, slug (delivery-views' `program.member_slug`: its plan's `reviewSlug` when one starts with a letter and is at most 63 long, else `plan-` and the first 20 hex digits of the sha256 of its plan path as compact JSON, quotes and escapes included), stage (`planning`, `running`, `closed` or `ended`), revision, source and `unfound`, `stale` and `unlisted` marks with why, and the reads that failed, a delivery whose record claims another program, or a program plan no longer there, among them. With `plans.home` set, a member's slug and plan revision are read where the hub reads its plan, the home's tip or, under `integration`, its integration branch's tip, and a member whose plan isn't there is a read that failed. It fetches as `program-view` does, writes nothing in the hub's folder and publishes nothing. A read that fails is that document with no member. delivery-views' `program.current_members(root, plan)` runs it. |
| Any | `program-wait --plan P [--follow] [--poll S] [--timeout S]` | The program session's wait (**Program hubs**). It reads the hub of the program plan `P` every `--poll` seconds (default 60), as `program-view` builds it, so it needs no hosted hub. It wakes once for each item of the hub's attention it hasn't seen, by token `row@kind@since@level`: an operator's item, a lead's item overdue at the operator's level, and each line's `listener`, `page`, `unfound` and `unlisted` marks. Each wake, `program-wake/1`, is logged to `program-wakes.jsonl` beside `program.json`, with what the notifier said. With `--follow` it prints one JSON line a wake until stopped; without, it prints the wake and ends, or ends with exit 3 after `--timeout` seconds (default 3600) with nothing new. What it has seen is kept beside the hub, so the next wait goes on from there, and a token gone from the hub is forgotten. It holds no lease and no delivery's stop. A host that can't keep a background command running runs it without `--follow`, as it does `lead-wait`. |
| Any | `program-ready --plan P [--base B]` | Checks whether the program's integration base is ready for release (**Program hubs**). `--base` defaults to the one integration branch every member that names one shares, and is refused, naming them, when they differ. It fetches, counts the commits the base lacks from the default branch, and merges the default branch into a detached checkout of the base under the work directory's `program-ready/<folder>-<random>/`, with an `owner.json` as `lead-suite`'s, so the supervisor removes one a run left behind. Plan files resolve to their home's side and are listed; any other conflict, or a member's own plan the base amended with its own `lead-plan` commit, lists its files and ends the run there. On a clean merge it commits the merge with a tool identity, runs the prepare steps, each `program.builds` in order and then `fullHealth` with its budget, under the machine claim `lead-suite` takes; a failure keeps its whole log in `ready-logs/` and its last lines in `ready.json` (`program-ready/1`: `base`, `default`, `baseHead`, `defaultHead`, `behind`, `conflicts`, `resolved`, `builds`, `suite`, `at`), written in the hub's folder. It removes its checkout, rebuilds the hub and prints each failing item; exits 1 when anything failed. |
| Any | `program-wake --plan P` | Each wake of `program-wait` not yet read, oldest first, in words: each item's line, key, what it is, since when and whom it waits on, and what the notifier said. It marks the last one shown read (`program-wakes.read`), and says so when nothing is unread. |
| Lead | `plan-review check RECORD...` | Validates `plan-review-evidence/1` records, hand-written or written by a review: their shape, and for a written one its rounds, each lens's final result and its outcome agreeing. |
| Lead | `lead-init [--replace] [--no-supervisor]` | Creates the record: headline, planned stories, finish lines, acceptance policy, then starts the delivery's supervisor and prints the live view's address. Refuses stories without lanes, refuses to freeze the plan while its review is open, and refuses each setup gap `doctor --delivery` reports. It refuses first, before it writes anything, when the first `node` on `PATH` is below the runtime's `nodeMinimum`, as `lead-run` does. Among those gaps, a delivery file whose `headline` is missing, empty or only the key, naming both fixes. A planning record it takes over gets the delivery file's headline. Refuses a state directory that holds a record or a flow log that holds a snapshot or a supervisor's lock; `--replace` records `replaced` in the record's `supervisor.json`, stops that supervisor and its live view, and archives both. |
| Lead | `lead-run [--resume] [--once]` | The supervisor: keeps `serve` and the live view running, and each pass reconciles, cleans up merged stories once their lane moves off them, journals `finish.met`, journals a `lane.assigned` marked `backfilled` for a running story that has none, so its start move is made, renders with publishers, copies the record to `latest`, and runs the close-out once nothing holds it (references/config.md). A pass that finds only the operator able to move the delivery parks it: it writes `parked.json` beside the record and a `parked` item in "Needs you", and `serve` reads the forge and tracker every `state.parkedRefreshSeconds` instead, until a journal entry other than a snapshot note unparks it (references/config.md). The tracker never holds it: the close-out files follow-ups and journals `delivery.closed` without waiting for the publisher, and lists what the tracker lacked when it archives, as `lead-close` does. It journals a blocker, which wakes the lead's `lead-wait`, when a child first won't stay up, naming the child, its log and the log's last line, and resolves it once the child has stayed up for a pass; while the child flaps, its "won't stay up" item in "Needs you" stands for that blocker. Before it starts `serve`, and on every pass, it removes a checkout an interrupted `lead-suite` left under the work folder, which the merge queue's `serve` refuses to run beside, when its run has ended, no process works inside it, it is detached and it holds no change; a checkout it can't remove safely is recorded as a blocker naming it, why it stays and the command that removes it, resolved once it is gone. A live run's checkout, which `serve` runs beside, it neither removes nor records. `--resume` stops what a killed one left and starts it again; `--once` runs one pass. The live view runs in a session of its own and keeps one address across restarts: a starting supervisor adopts the view `live.json` records while it serves from this generation, replaces one of another generation on its port, and otherwise asks for the recorded port, else one derived from the main checkout's path and the delivery key, else a free one, which it records and names (`RUN_DELIVERY_LIVE_PORT=0`: a free one instead of the derived one). It records `running`, and who stopped it, in `supervisor.json`, which the view's banner reads (references/config.md). It refuses before it takes the lock, stops anything or starts a child when the first `node` on its `PATH` is below the runtime's `nodeMinimum`, or there is none, and no nvm Node meets it either, naming the `PATH` entry, the version and the minimum: its children run the Node first on its `PATH`, an nvm Node that meets the minimum once the tool has put it there. The supervisor records that Node's path and version in its lock. On macOS it holds `caffeinate -i -w <its pid>` while it runs, so the machine doesn't idle-sleep under the delivery. At each pass, and while it waits between passes, it compares the generation it runs with the one `.agent-skills/current` resolves to; once a newly applied release is there, it stops its children and starts again on it, through `lead-upgrade-writer` when the record pins its writer generation, else `lead-run --resume`, and records `upgrade` as why it stopped. Every other lead command but `lead-setup` and `lead-init` ends with the supervisor's status line, which reads the record's close marks: a stopped supervisor whose close has both marks says the delivery is closed, and one whose close has only its `started` mark says the close stopped partway and names `lead-run --resume` or `lead-close` to finish it. Otherwise the line names the live view's address while the view serves, also with the supervisor down: `supervisor: down (<why>); live view <address>; restart it with ... lead-run --resume`. While a `base.broken` stands, the status line also says the queue runs no candidate until a repair is named, with `lead-accept KEY --repair` and the state tool's `repair --subject KEY`, or names the repair once one is. |
| Lead | `lead-wait [--follow] [<wait arguments>]` | The lead's wake: `delivery_state.py wait`, which it wraps and whose arguments, output and exit it keeps, with a lease in the record, `<state>/lead-wait.json`, rewritten every 60 seconds while it runs and removed when it ends. A second `lead-wait` refuses while another process's lease is live, unless that lease names another known session: then it takes the lease, stopping the old listener only while its pid's start time matches the lease's `pidStarted`, and says which it did. The lease records the load and swap limits the wait was started with and the swap it measures growth from, the listener's own start time, the process that started it, the host's session and the host; a listener whose starting process is gone ends itself, and counts as no listener meanwhile; before it exits it logs a `listener_ended` wake saying why, which `lead-wake` shows with the `lead-wait` to start, while one whose close finished or whose record is gone ends saying nothing. Each result that is a wake goes into the flow log's `<delivery>.wakes.jsonl`. With `--follow` it keeps one process and one lease across wakes, restarting the wait with each result's `restart`, prints one line a wake, and ends when stopped, when the process that started it is gone, when the close has finished or when its record is gone. Where the host sets `CLAUDECODE` or `CLAUDE_CODE_SESSION_ID` it refuses `--follow`, whose lines may reach nobody there (references/config.md, "Which `lead-wait` a host uses"), and names the one-shot to run; a `--follow` lease from there, or from an earlier release that named no host, counts as no listener, and a one-shot stops that listener, once its start time proves it is the lease's own, and takes its place. Without `--after` it starts where the last wait into the default output stopped, from that wait's `restart` while it fits the journal, beneath any argument the lead gives, and otherwise after the journal's last entry; on a terminal it says on standard error after which entry it listens, and why, and to a host's capture nothing, so the wait's one document stays alone. Without `--output` it writes the result to the flow log's `<delivery>.wait.json`. A `candidate.stopped` that put its candidate back in the queue, `requeued` true, is a pause and wakes no wait. A live lease whose wait sits behind an entry it should have woken for, for longer than `attention.deafSeconds` (default 120), is the supervisor's `listenerDeaf` item in "Needs you", naming the entry and the listener's pid (references/config.md). A lead's item standing past `attention.leadSeconds` is marked overdue, and past `attention.operatorSeconds` at the operator's level; a wake unread past `attention.unreadWakeSeconds` is overdue at the operator's level even while a listener's lease is live, until `lead-wake` reads it; a lane at work unmoved past `attention.laneQuietSeconds` is a `laneQuiet` item, judged by its `gate` or `check` while one runs: a run that advances is never quiet, and one that stopped is named with the check it stands on, how long it has stood and that it clears when the run advances or ends; the wait reads the running supervisor's fresh list and wakes once for each such item at each level, as `attention`, carrying `--seen-attention` in its `restart`. A lead never ends its turn while a lane works or a candidate is queued unless `lead-wait` runs in the background: `lead-init`, `lead-assign`, `lead-accept` and `lead-run --resume` then end with the exact `lead-wait` to start, from the last wait's `restart` so nothing journalled since is missed, and every lead command's status line says when the lead isn't listening, and when a wake is unread, until `lead-wake` reads it. While no live lease exists, the supervisor's "Needs you", as its `listener` item, and the live view say which lanes the lead won't hear, in the words of orchestrate-work's table of wait sentences, with no command; on a shared record, only the lanes this seat holds and the queue's pieces on them, and a piece on no lane where it holds the queue. A lease is live while its pid is alive and it is under 180 seconds old. |
| Lead | `lead-wake [--json]` | Each wake of `lead-wait` not yet read, oldest first, in the lead's words or as documents, and marks the last one shown read beside the wake log. For a one-shot wait it ends with the exact `lead-wait` to start next; while a `--follow` listener runs it says that one keeps listening. With nothing unread it says so. |
| Lead | `lead-suite [--at COMMIT] [--now --why T] [-- ARG...]` | Claims machine slots (`suite` / `lead-suite`) before its checkout is made, waiting while the machine is full unless `--now --why` steps off, which is journaled as the lead's decision, and holds the claim until its checkout is gone. Runs the binding's `fullHealth`, with any extra arguments appended, after the prepare steps, in a detached checkout of the commit (the base head on the remote when none is named) under the binding's work folder, under any posture, and removes it. Its folder names its pid, so a checkout an interrupted run leaves is the supervisor's to remove once that run has ended, and when that pid started, as `pidStarted`: while the process that started then runs, the merge queue's `serve` runs beside the checkout and the supervisor records no blocker for it. "Needs you" lists the run meanwhile as a `suiteRunning` item for the lead, holding nothing, which goes when the run ends. A pid that has ended, or that another process now holds, leaves the checkout behind, as does a run stopped by a signal once its pid has ended; a folder an older run wrote without `pidStarted` is refused by `serve` and kept by the supervisor while its pid runs, and a blocker the supervisor recorded for a checkout whose run is still alive stays out of "Needs you" and holds nothing until that run ends; the merge queue's refusal of a work folder holding one left behind names it as a `lead-suite` checkout of its commit, with the command that removes it. Appends one line to the flow log's `<delivery>.suite.jsonl`: the commit, the result, the argv, the seconds, the output's tail, the platform and the interpreter's version, or why it could not be read. The result is `passed` on exit 0; `over-budget` on exit 3 when the argv carries `--budget FILE` and that file, read in the run's checkout, is the suite's budget, holding its `wallSeconds`; `unreadable` when the checkout or a prepare step failed before the suite started; `flaky` when it failed and every failure is a known flake, a named test a declaration with `tests` (the binding's `flakes`, or `lead-flake --test`) names, in a module the commit doesn't change since its merge base with the integration target, else with the base branch, by its file or a path its readers name; and `failed` otherwise. A `flaky` run passes for the next step and exits 0, with no rerun: its line and `integration.suite` carry `flakes`, each `{id, ref}`, and it prints "only known flakes failed", naming each with its reference to cite in the change request's Validation. Any other failed run prints why each failure holds and exits non-zero. On a record with an integration step, which `lead-init` writes for a delivery with an `integrationTarget`, it also journals `integration.suite` under the delivery's key with the commit, the result, the seconds and the budget's `wallSeconds`, after journalling the run's start before its checkout is made as `integration.suite.started`: the commit, when it began, the budget's `wallSeconds` as the commit holds it, and, as `expectedSeconds`, how long the last run that finished (`passed`, `over-budget`, `flaky` or `failed`) under that same budget took. A start the journal refuses never holds the run. A run stopped part way journals its finish as `failed` with `stopped`, so the record never shows it running on, and no later run takes it as its usual time. Otherwise it journals nothing. A `failed` line also names what failed, as `failed`, each `{check?, found}`: with the binding's `fullHealthReports`, read in the run's checkout before it is removed, each check whose report lists a failure or could not be read; without, the failures `fullHealthRerun`'s failure pattern reads in the whole output, else `checkOutput`'s, under no check. It keeps the whole output in `<delivery>.suite-logs/<stamp>-<commit>.log` beside the flow log, names it as `log`, and never removes one; `integration.suite` names the failing checks as `checks`. It prints the failures, in place of the tail where a check's report names one, then the log's path. A report changes neither the result nor the exit, except that its failures may all be known flakes. While it runs it keeps a `suite-progress/1` record beside the record, `suite-progress.json`: it starts it naming the commit, not final, names its path to the fullHealth run in `RUN_DELIVERY_SUITE_PROGRESS`, and marks it `final` when the run ends, and `stopped` too when the run is stopped part way. A fullHealth that writes to that path replaces the record whole as each of its units finishes, with the units done of all, the tests passed and the failures so far in the `check-failures/1` shape, each with its unit's log; the agent-skills repository's own test runner does, and one that doesn't leaves the record as `lead-suite` started it. The live view draws it under the suite's run row. Exits non-zero when the suite does. |
| Lead | `lead-integrate merged --head H [--conflict PATH]... [--keep PATH:LINE... --why T]`, `lead-integrate requested --change-request URL --head H` or `lead-integrate landed --head H` | Journals one fact of the integration step under the delivery's own key, as the orchestration guide's close-out names each: the target merged in, as `integration.merged` with the target's head read from the merge's second parent and each path whose conflict was resolved by hand; the change request into the target, as `integration.requested`, recorded again when a fix moves its head; and its merge, as `integration.landed` with the target's new head, which with no supervisor running also copies the record to the archive's `latest`, so the hub reads the landing. Each fetches the target from the remote first. It refuses, journalling nothing, on a record without an integration step, for a head that isn't a commit in the lead checkout, and for a `merged` head without two parents. `requested` refuses too, journalling nothing, while no compound-learning decision is recorded since the delivery last reopened (a `skipped` one counts), naming the friction stub and `lead-compound`, and while a `required` decision's reference names a file (a `/`, no whitespace, no `://`) that `--head`'s tree doesn't hold as a file. Once it records, it says when that note changed since `meta.baseHead` and no reduced integration round's candidate holds it, naming what reviews it: the next round, `--grace --why` at the bound; reducing a prepared round first; `review-prepare --round 1 --note --why` when no round ran; and past the grace round, that no round remains and the operator rules. While no decision stands, `merged` ends with a `next:` line naming the decision as the step before the change request, as `review-prepare` and `review-reduce` do. `merged` first runs the merge check, as `base-merge --finish` describes it, on each `--conflict` path other than a regenerable listing, between the merge's two parents and the merge itself, and refuses while a hunk is missing or a test is defined twice; `--keep PATH:LINE --why T` names a hunk left out on purpose, journalled as a decision caused by the merge (a `--keep` naming no missing hunk is refused), and the integration review's brief lists each hand-resolved merge and its named hunks first. The live view draws the integration step from these facts. After it journals, `merged` prints the test modules both sides of the merge touch, from their merge base: each one a side changes, or reads through a reader's check (guards left out), that the other side also changes or reads, with the `check <delivery> <ids>` command that runs them, as `check <delivery> --proposed` prints them. |
| Lead | `lead-integrate review-prepare --round N [--restart] [--grace --why T [--answer ID]] [--since COMMIT] [--note --why T]` | Prepares an integration review round in the lead's checkout, once every story is merged or settled: fetches the target and records its head with the round, takes the clean HEAD as the candidate, gives each story lens not on request a private checkout there prepared by the binding's prepare commands, and writes one brief per lens in `.orchestration/review/<delivery>/integration/`. Round 1 reviews the lead's changes from the record's `meta.baseHead`, or `--since`, walked first-parent: each commit by id, and each merge of the target read as `git show --cc`. A later round reviews the delta from the previous candidate, listed alike, and carries each lens's earlier findings by id. Its briefs name no reader checks: the integration candidate's full-suite run covers them. It journals `review.started` under the delivery's key before it writes the round's meta, holding `--why` and, with `--answer`, naming that `question.answered` entry. The lenses are fixed at round 1. It refuses, writing nothing, from a lane's checkout, on a record without an integration step, while a story is not merged or settled, for a round past the bound without `--grace --why`, and for an `--answer` that names no `question.answered` entry. `--restart` sets a prepared round's results aside and the reduced round records it. `--note --why T`, for an integration review skipped on a ruling, narrows round 1 to the standing `required` compound-learning decision's note, read whole at HEAD, with the first lens alone, and journals `--why` as the round's reason; later rounds review the delta as usual. It is refused, writing nothing, past round 1, beside `--since`, without `--why`, with no such note, when HEAD lacks it, and once round 1 ran without `--note`, naming what reviews the note instead. It prints each module both sides of the merge touch, with its state at the candidate's tree, and prepares the round whatever that state is. |
| Lead | `lead-integrate review-reduce --round N` | Reduces a prepared integration round: refuses it, naming the target's new head, when the target moved since it was prepared; checks each lens's result against its brief, keeping one that fails as an attempt and naming only its lens to re-run; writes the round file, validated by the release's validator; journals it once as `review.round` under the delivery's key with its head and the verdicts and counts read from the results; and posts it on the epic through the tracker publisher, or prints the post with manual tracker updates. A round already reduced skips the target check and only finishes the journal write and the post. The lens checkouts go once the review aligns or reaches its bound. |
| Lead | `lead-decide --text T --why W [--because N] [--subject KEY] [--carries FINDING --into KEY] [--supersedes HEADING]... [--decides N]... [--outcome settled\|changed\|not-met\|widened] [--by lead\|operator]` | Records what the lead decided and why, as a decision with its text and reason, naming the entries it was decided because of. It is the way to record a decision. It refuses a reason that is absent, empty or only spaces, before it journals anything. `--carries FINDING --into KEY` records that a finding `--subject`'s review deferred is carried into the story `KEY`: once `KEY` merges, the close files no follow-up for it, and the friction note lists it under "Carried, not filed"; carried into a story that doesn't merge, it is filed. It refuses, journalling nothing, a finding the story's review doesn't hold deferred and a `KEY` that isn't a story of the delivery. `--decides N` names a decision of the plan the call acts on, by its number, `--outcome` says what it did to it and `--by` who made the call. The plan chapter shows the call under that decision, and marks one the lead made on a decision the plan kept for the operator: one an item under its `## Approval handoffs` names as "decision N". Name each in full there: "decision 4 or 6" keeps only 4, "decisions 2 to 5" keeps none, and "program decision 4" is the program plan's. It refuses, journalling nothing, a number the plan doesn't have and an `--outcome` with no `--decides`. After `--decides` or `--supersedes` it rebuilds `plan.json`, or on a shared record leaves that to the delivery holder; a rebuild that fails is said, and the decision stays recorded. With `--subject`, it posts on the story's ticket; otherwise on the epic. A subject that isn't a ticket of the record, the epic or a story it holds, posts on the epic with a line naming it, and the command says so; nothing is refused. Each `--supersedes` names a `## ` or `### ` heading of the delivery's plan the decision supersedes, recorded as its `supersedes`, and refused, journalling nothing, when the plan has no such heading; the plan chapter gives each superseded heading a row under "Changed since you approved it", and a superseded story's row and the finish line say "Superseded" and the day, and link to it. |
| Lead | `lead-finish LINE --evidence TEXT\|@FILE` | Marks a finish line the record can't prove met, the one whose `covers` names no criteria and no proofs, and journals `finish.met` with the line, the lead's evidence and `by: lead`, in one write of the state tool's, so a failure leaves neither. `@FILE` reads the evidence from a file. It refuses a line the record doesn't hold, a line the record proves (the supervisor marks that one when its criteria and proofs are done), a line already met, and empty evidence, journalling nothing. It then renders the live view once, as a pass does, and its status line no longer names the line. The status line reads the finish lines not met from the record, not from the last pass. |
| Lead | `lead-compound --required --ref REF` \| `lead-compound --not-required --why T` | Records the delivery's compound-learning decision as `compounding.recorded`, `{outcome: required, reference}` or `{outcome: not-required, why}`. The close waits on it as on an unmet finish line: the supervisor's pass log, the status line and "Needs you" name it, and "Needs you" gives the path of the friction stub the supervisor writes once only the decision holds the close. It refuses a missing or empty reference or reason, and any run while a planned story isn't settled or a queued one isn't merged, leaving out what a plan change removed, naming what is open, journalling nothing. It refuses too, journalling nothing, while the friction stub's "What was hard" holds its placeholder `- (yours: what was hard, and why)` or a line starting `- (to confirm) `, naming the note and each such line, and writes the stub first when no pass has. Until the lead edits that section, each write fills it from the record: a prompt to confirm per queue stop, check or full run run again, refused tracker update, file given and base break, at most ten per source, then the placeholder. `Nothing was hard.` is a write-up. A delivery reopened after a close needs a new decision. The status line it prints reads the decision from the record. On a record with an integration step, a `required` decision naming a note ends with a `next:` line: commit the note on the base, since the change request into the target must hold it, and, while no reduced integration round's candidate holds it, what reviews it. |
| Lead | `lead-docs --required --ref REF` \| `lead-docs --not-required --why T` | Records the delivery's docs response as `docs.recorded`, `{outcome: required, reference}`, naming the story, file or tracked item that carries the docs, or `{outcome: not-required, why}`. It refuses a missing or empty reference or reason, journalling nothing, and may run while work is open; the latest since the delivery last reopened stands. Nothing waits on it: once no work is open and none stands, "Needs you" shows a non-holding `docsResponse` item until it is recorded. `plan-review prepare` flags a plan with no `## Docs response` section, and prepares the round anyway. |
| Lead | `lead-block --text T [--because N] [--subject KEY]` | Records what blocks the work, as a blocker with its text, naming the entries it is blocked because of. It is the way to record a blocker, and it holds the close until `lead-resolve` resolves it. It refuses empty words. Its tracker update posts as `lead-decide`'s does: a subject that isn't a ticket of the record posts on the epic, naming it, and the command says so. |
| Lead | [Private questions](references/adopting.md#private-questions) | For private operator decisions use `lead-ask --private` with two to six options. This binds the record to private questions. The operator uses `lead-answer N --show` to see choices and the receipt in the original terminal, then `--session` to choose and confirm directly, or a separately paired decision page. The lead may use `--message M` for an eligible roster reply exactly as received. Never supply respondent, words or choice by relay. Honor `sessionOnly` for every other path. Recording an answer starts no work. |
| Lead | `lead-ask --text T --recommend R --reason KIND [--option ID=LABEL ...] [--not-holding] [--subject KEY]` | For public questions only. Records the lead's question to the operator as `question.asked`, with its recommendation and reason, and prints its journal id. It is the way to bring the operator a question, recorded before the lead waits on it. `KIND` is one of `release-approval`, `scope-change`, `irreversible-action`, `access-grant`, `no-lane-can-start` and `ambiguous-intent`. It refuses an empty recommendation, an unknown reason, one option or more than six, and two option ids that are equal compared without case, and journals nothing. An open question is a `question` item in "Needs you", the operator's, holding the close unless asked `--not-holding`. |
| Lead | `lead-answer <question id> --session --text T --by WHO [--choice ID]` or `lead-answer <question id> --message N [--text T] [--by WHO] [--choice ID]` | For public questions only. Records the operator's answer to a question as `question.answered`, which clears its "Needs you" item. With `--session` the answer was given in the lead's session, `via: session`. With `--message` it was the roster `message.received` with journal id N, which the messaging loop recorded replying to that question, `via: message`: the message's text, sender and choice stand where `--text`, `--by` and `--choice` aren't given, and `--text` is required when the message's text was withheld. `--choice` names one of the question's options by its id, in any case. It refuses a question already answered, a choice the question didn't offer, a message that replies to another question or to none, and a message answering a question whose reason `messaging.sessionOnly` lists, and journals nothing. |
| Lead | `lead-reply --to N --text T` | Records the lead's reply to a recorded message or question as `message.sent`, which the messaging loop posts where one is configured. A recorded message no reply, answer or decision names is an `unansweredMessage` item in "Needs you", the lead's, holding nothing; an automatic reply never clears it. |
| Lead | `lead-hold <key> --text T [--on PARTY]` \| `lead-hold <key> --clear` | Records why the lead holds a planned story back, as `story.held` with its text, which every view shows with the story and its ticket shows under "Waiting". `--on` names whom the hold waits on, one line of at most 120 characters kept as the entry's `on`, which the program hub names as the story's party; the delivery views keep their words for the hold. `--clear` records `story.unheld`, which answers it. A hold also ends when the story is assigned, with nothing more recorded. It refuses a story the record doesn't hold, one that has landed or settled, a hold on a story already started (naming `lead-wait-on`, which holds a started story's merge), empty words, a party that isn't one line of 1 to 120 characters or comes with `--clear`, and a clear with no hold standing. |
| Lead | `lead-wait-on [<key>] --on PARTY --text T` \| `lead-wait-on --clear ENTRY` | Records a wait on a named party as `wait.named`, `on` one line of at most 120 characters. With a story, its merge waits: the merge queue leaves it `queued` and takes the rest (on a row the queue has already taken, the command says the wait holds the merge only once the row is back in `queued`), and the line map reads its queue row as held for the party. Without one, the delivery's release waits: `lead-close` warns naming the party and keeps it in `closed.json`'s `releaseWaits`. A wait never pauses or reassigns a lane. Each standing wait is a `namedWait` item in "Needs you", the operator's, holding the close for a merge wait only. `--clear` records `wait.cleared`, which answers the wait its journal entry names. It refuses a story the record doesn't hold or that has landed or settled, empty words, a party that isn't one line of 1 to 120 characters, `--clear` with a story or `--on`, a clear of an entry that is no standing wait, and a clear of an approval's wait (naming `lead-plan approval ID --state done`, which clears it), and journals nothing. |
| Lead | `lead-sibling add --link L --name N` \| `lead-sibling remove --name N` | Names a sibling delivery of the same epic in another repository by its hosted live view, `https://<origin>/d/<64 hex>`, as `sibling.added`, or stops reading one, as `sibling.removed`. serve's refresh reads each sibling through the binding's `state.siblingSnapshot` (delivery-views' `hosted.py siblings`), and the record keeps its stories and last read. It refuses a record with no tracker parent, a link that isn't a hosted live view over HTTPS (or `http://127.0.0.1:<port>` for a loopback test receiver), and a name or link the record already holds or, for a removal, doesn't. |
| Lead | `lead-resolve <journal id>\|full-health --why T` | Resolves a recorded blocker, or asks the supervisor's next pass to rerun a failed `fullHealth` (under the `focused` posture, once the base returns to `gate`). When the failed head is no longer the base head, it says so and names what stands at the new head: a run running there, a run due there, a `base.broken` that still awaits `base.repaired`, or none of these. On a shared record any seat asks for it: its `fullhealth.rerun` names the failed result's `at`, and the queue holder's machine runs it. |
| Lead | `lead-hints` | Prints the delivery's `work-hints/1` for orchestrate-work's `next`: each story's files from its plan section's `Files:` sentence and its blockers from its `after` keys. Name it as the binding's `state.workHints` so `next` ranks by the plan's order without the tracker. |
| Lead | `lead-brief` | Renders the lane brief from the templates and the config, and enters any story the record doesn't hold yet as planned work. The brief's hand-off command names `--checks` only when the binding declares a `selection.catalogue`, and then names its ids, or with more than twenty, their count and where they are declared. Every run-delivery command in the brief and in `lead-assign`'s assignment message carries `--delivery <key>`, so it holds once a second delivery opens; the machine ledger's command doesn't. It says to hand each lane its assignment message from `lead-assign`, which names the brief, and names each startable story the record doesn't show assigned with the `lead-assign` that assigns it. |
| Lead | `lead-sync --merge --archive ZIP --metadata JSON [--resume] [--no-supervisor]`, `lead-sync --to-integration BRANCH --reason TEXT [--resume] [--no-supervisor]`, `lead-sync --abandon` | Park the supervisor and merge the declared integration target under the queue lock. Apply its verified archive, regenerate provenance, publish normally and reconcile the applied writer and record base once. Each merged story must be on the prepared base by its recorded `landedSha`, or, without one, by its head or its change request merged at that head. Conflicts retain a resume instruction. With `plans.home` set, each conflicted file under the plans folder is taken from its home's side (the default branch's under `default`, the integration base's under `integration`), and the move prints those files and its `base.moved` entry lists them as `plansResolved`; any other conflict stops for the lead as before, the plans already resolved. Under `default`, the delivery's own plan, or its review record, is left for the lead when a `lead-plan` or `lead-add-lane` commit of this delivery amended it on the integration base since the merge base: the move stops, naming the file and that commit, rather than drop the amendment. `--abandon` drops a pending move that published nothing and says what it left in the checkout. `--to-integration` moves a running delivery from the default branch onto a new integration base: it creates BRANCH at the default branch's published tip, commits the delivery file and the binding there as `lead-setup --integration` writes them, puts the lead checkout on BRANCH, publishes it, reconciles the record once (`meta.baseHead`, `meta.integration`, one `base.switched` entry with the reason, a plan `changed` entry), and then retargets each open story's PR through the forge's `retarget`, retrying a transient failure for up to 120 seconds, records the new base in each lane checkout here and prints what each lane still does. It refuses, writing nothing, a delivery already on an integration base, a branch not served, the default branch, a branch that exists, a candidate checking or merging and a pending move. `--abandon` drops a switch that published nothing, putting the lead checkout back. |
| Lead | `lead-upgrade-writer --expected DIGEST\|unpinned --reason TEXT [--no-supervisor]` | From the lead checkout after applying a release, parks its supervisor, takes the queue and state locks, validates the record with the new reader, and pins that archive digest. Resumes the applied generation unless left parked explicitly. |
| Lead | `lead-push [--wait-seconds N] [--skip-guards --why T] [--now --why T]` | Publishes committed lead changes with a normal fast-forward push while holding the base's merge slot and, once `lead-init` has started the record, the delivery's queue lock. Before `lead-init` it publishes setup commits under the slot alone and journals nothing. When the remote lacks the base and the delivery file names an `integrationTarget`, it creates the base at the commit, reading the checks' changed paths against the target's remote tip, and refuses if the branch appears while it waits; without an `integrationTarget`, a missing base is refused. If the base moves while waiting, update the lead checkout and retry. With `plans.home` set, it refuses, publishing nothing, a commit that changes a file under the plans folder on a base that isn't that file's home, naming the commit, the paths and the home; a lane's `handoff` refuses the same before it checks anything. This delivery's own `lead-plan` and `lead-add-lane` commits, which change only its delivery file, plan and plan review record, and a commit that brings its plan or review record to the default branch's bytes, are not refused. Before it waits, it runs the guards of the binding at the commit through `merge_queue.py run-checks`, since the lead's checkout isn't assumed prepared, and refuses, publishing nothing, when one fails, naming it. With them it runs the checks of every setup reader, a `selection.readers` entry naming the configuration file or the binding, when the push changes a path that entry names, matched as `select` matches a reader's, and refuses a failure the same way, naming each failed check and its output; a changed setup file no entry names is said, and the push goes on. `--skip-guards --why` publishes anyway, skipping the setup checks too, and the reason is journalled as the lead's decision, naming each check skipped; before `lead-init` the decision is held, and `lead-init` journals it. The guards claim machine slots in `run-checks`, before the merge slot is taken, and `lead-push` claims none itself, so nothing waits for the machine while holding the merge slot; `--now --why` runs the guards at once, and one `--why` gives the reason for both `--skip-guards` and `--now`. |
| Lead | `lead-flake --check ID --ref REF [--test REGEX ...]` | Records a temporary declaration for the current remote base commit. A running check sees it at retry time. An applicable declaration in the binding takes precedence. `--test` is what lets a known flake proceed: a failure a `--test` pattern names in full, in a module the change touches neither by its file nor by a path its readers name, passes the merge queue with no retry (`check.excused` with `flake`), makes `lead-suite` record `flaky` and exit 0, and lets the full run journal `base.flaky` with no rerun. A declaration without `--test` names the whole check and only earns its failure a retry. At a release tag no declaration applies, only an open flake ticket. |
| Lead | `lead-known-failure --check ID --test REGEX [--test REGEX ...] --repair REF --why TEXT` | Declares a check the base itself fails on the named tests, at the current remote base commit, and journals the lead's decision with its reason and repair. The queue lets a candidate whose only failures of that check are those tests through, journaled as `check.excused`, and re-run on the base, those failures don't break it. A running check reads it as it ends. The declaration carries across the queue's own landings until one runs the check and passes it, and lapses when the base moves any other way. It is never a flake: `lead-flake` is for a failure that passes on retry. |
| Lead | `lead-own --lane L (--grant PATTERN \| --move PATTERN --from L)`, `lead-own --claim PATTERN` or `lead-own --seed` | Grants or transfers a whole-file claim in the record. Use the region and revoke forms under Lane ownership to share a text file or remove a claim. `--claim` claims whole files on the base for the delivery itself, in its own record, so another delivery on the base warns, without refusing, when its `lead-assign` or `lead-accept` touches one; a region or a line range is refused. `--seed` upgrades a legacy record using the delivery file. |
| Lead | `lead-own --region PATH --lane L --base B (--start FIRST --end AFTER_LAST \| --around TEXT \| --anchor TEXT --through TEXT) [--insert before\|after] [--story KEY]`, `lead-own --carve PATH [--base B] --give LANE[+before\|+after]:(START-END\|around=TEXT\|anchor=TEXT..through=TEXT)[@KEY]...` or `lead-own --carry PATH --lane L [--story KEY]` | Grants a span of a shared text file, for one of the lane's stories with `--story`, recomputes every claim on the path in one write with a carve, or carries the lane's stale claims on the path to the current base. All are described under Lane ownership. |
| Lead | `lead-claims [KEY...]` | For each named story, or every story with a hand-off or a pushed branch: whether the queue would accept its ownership, judged by the queue's own check on the tree `git merge-tree --write-tree` builds from its handed head (else its pushed branch) and the current base head, and the lane's touched lines against its claims. A head that conflicts with the base is reported as conflicting, with no verdict. Writes nothing. |
| Lead | `lead-assign <key...> --lane L --title T [--after BLOCKER] [--note N] [--own-co-changed] [--grant PATH]...`, or `lead-assign <key...> --withdraw` | Reassigns planned work in the record and retains the handing lane for any existing candidate; prints the assignment message. First it warns, without refusing, of the files outside the lane that `lead-accept` would refuse: those the story's plan section names, and those that have often changed with them (in at least 3 and a quarter of a named file's recent changes), with each one's owner, so the lead can move them before the lane starts; a warning of co-changed files ends by naming `--own-co-changed`. With `--own-co-changed` it claims each co-changed file for the lane in the record, by `lead-own --grant`'s checks, and adds it to the lane's `owns` in the delivery file, in one commit as `lead-plan` makes, never pushed: it checks the lead's checkout as `lead-plan` does before anything is written. A file another lane holds isn't added and is named with the `lead-own --move` that would take it; one lanes share by lines is named and left. A declared shared output, which every lane may change, is never in the warning. `--grant PATH`, repeatable, claims each path for the lane as a whole file in the record before anything is assigned, by `lead-own --grant`'s checks and journalled as its grant, and the assignment message names each one: it is how a story's solution note is granted with its assignment, so `review-prepare` doesn't refuse it. A path the lane holds already is passed over, so the same assignment run again grants nothing new; one another lane holds is refused, naming the holder and the `lead-own --move` that would take it, as is a declared shared output, one lanes share by lines, and any `--grant` on a record with no lane ownership. A refusal assigns nothing, and the paths granted before it stay granted. When the story's plan section names a file no lane holds, the warning, without `--own-co-changed`, ends with the `lead-assign` that claims it with `--grant`. `--after BLOCKER`, another story of the delivery, queues the assignment instead when BLOCKER has no merged queue row: it checks the plan and readiness now, journals one `assignment.queued` per story with its lane, title, blocker, note and grants, and assigns nothing. The supervisor's `assignments` step gives it once BLOCKER's merge is on the base, a merge landed beside outside commits included, through the same writes, its `lane.assigned` answering the queued entry with the merge commit as `base`; it keeps the lane's message as `<delivery>.assignments/<KEY>.md` beside the flow logs, and `lead-wait` wakes on it, its `lead-wake` naming that file. When BLOCKER has merged already it assigns at once and says so. `--after` with `--own-co-changed`, or naming a key that isn't another story, is refused. A plain `lead-assign` of a story with one queued assigns it now and ends the queued one. `--withdraw` ends each story's queued assignment, journalling `assignment.withdrawn`, and refuses a story with none queued. A queued assignment whose blocker leaves the delivery's stories, settles with no change, or reads completed or canceled in the tracker snapshot with no merged row, is one `assignmentStranded` item in "Needs you" until the story is assigned or withdrawn. |
| Lead | `lead-accept <key> [--checks IDS [--reuse IDS --why T] \| --full-suite] [--reason T] [--take PATH... --why T] [--accept-blocked LABEL]... [--accept-restarts] [--repair]` or `lead-accept --requeue <key> [--checks IDS [--reuse IDS --why T] \| --full-suite] [--reason T] [--repair]` | On a no-change hand-off, checks that the base still holds the head its evidence ran at and that the evidence names every one of the story's criteria (a story with none is refused, naming the fix), then settles it: never queued, counted by the close and the finish lines, no base commit. Otherwise prints the story's review lenses and their reason (`reason not found` when round 1's meta, in the lane's checkout or its kept evidence, records none), and verifies a hand-off's claims (head, PR, rounds, evidence, owned files, gates, in-app, and a last round approved by every lens of the story's set: its latest round 1 start's, or every declared lens for a story prepared before lenses were chosen), makes the lead decide every blocked item and restart (a `gate:<id>` label among them, checked against the lane's gate run at the handed head and accepted with `--accept-blocked gate:<id>`, which the `handoff.checked` notes keep), marks the draft ready under the `readyPullRequests` grant, retrying a transient failure of the forge's `ready` for up to 120 seconds, then accepts and journals the decisions. Without that grant, where the binding's merge step refuses a draft (`forge.mergeNeedsReady`), each candidate accepted as a draft is listed in the operator's `drafts` item in "Needs you", which holds the close until each is marked ready. Under a binding with `selection.lead`, the lead chooses the candidate's checks as it accepts: `--checks` records them through the state tool's `select` at the handed head, in the order given, refused as `select` refuses: a base catalogue id as the base defines it, and an entry the story adds, read from the binding committed at the handed head as `handoff` reads it, as that entry, so the queue runs a check the story adds before its entry reaches the base; an id in neither catalogue is refused, naming both. An `alwaysRun` id in no catalogue is left out of the selection, and one line, which joins the acceptance's `handoff.checked` notes, says it runs on every candidate and needn't be selected; `--checks` naming only such ids is refused, saying to name a catalogue id or, where the binding names no provider, pass `--full-suite`. A `fallback` id is refused as before. The selection is put back as it was when the acceptance then fails; `--reuse IDS --why T`, with `--checks`, passes a reuse grant to `select`, which records it in the lead selection at the handed head and journals it as the lead's decision. For each selected or proposed check it prints whether the hand-off's record applies at the handed head, as the queue's `applies` answers (a granted id with the grant's own-diff bound; a record missing its `where`, `environment` or `host` is named so, and the facts themselves are the queue's to compare), or every reason it doesn't, with the check's measured median; and each guard's record at the head, or its recorded skip. It derives the proposal again from the records the lane's checkout keeps, as the hand-off did, never from the queue item's evidence, and prints each proposed check with no pass at the handed head's tree on one line, as the hand-off names them, which joins the `handoff.checked` notes. `--full-suite` accepts it on the binding's `fallback`, journalled as the lead's decision, clearing a selection still standing at the head. Under a binding that names a provider, a candidate with no selection runs the provider's answer, so `--full-suite` is refused there and the lead chooses with `--checks`. With neither, it is refused, records nothing, and prints a proposed `--checks`: the catalogue ids of the test modules the diff changes and the checks the hand-off named, each in the base's catalogue or added by the story. A line under it names what `select` adds to that proposal for the diff, as the state tool's `catalogue_problems` and `resolve_selection` answer over the binding `select` reads: each guard, as `a guard`, and each reader's check, as `reads <path>`. With no catalogue, or nothing to add, there is no line; when it can't be said (a catalogue `select` refuses, say), the line gives the reason, and the proposal still prints. A binding without `selection.lead` refuses both, and accepts as before. `--take PATH --why T`, repeatable with one `--why`, is for a file the lead narrowed out of the lane's claims after the lane handed off, and accepts its change: review-prepare, review-reduce and handoff already refuse a change to a file outside the lane, and the `lead-own --grant` that refusal names, or `--move` for a file another lane holds, clears it before review. The hand-off is judged as if the lane held each file, and once it is accepted the lane gets a whole-file claim on each in the record, by `lead-own --grant`'s checks, with the reason journalled as the lead's decision. It is refused, writing nothing, when another lane holds the file, lanes share it by lines, it is a declared shared output, the lane holds it already, or the candidate doesn't change it. `--requeue` puts a stopped candidate the lead has resolved back in the queue at its handed head, with no new hand-off. It takes the selection flags as an acceptance does, with the same refusals, first, at the handed head: `--checks` is recorded through the state tool's `select`, reading the entries the story adds from the binding at that head, and a refusal leaves the candidate stopped with nothing written; `--full-suite` clears a standing selection; with neither, an earlier selection at that head stands. A re-queue refused after its selection was written puts back the selection that stood before. It ends saying what will run: the checks selected, the selection it keeps, or that the fallback (or the provider's answer) runs. On work already merged outside the queue it checks the merged PR instead of the open one, can't check owned files, marks nothing ready, and records the decisions once; work merged with no hand-off is refused, for the lead to journal a decision instead. A hand-off made while the queue still checks a run of which a check has failed is verified at its own head; accepting it journals `check.superseded` and queues the new head in one write, so the queue ends the rest of the run. A candidate stopped with `lead-base-broken --self-repair` becomes the named repair when its accepted hand-off is at another head. While a `base.broken` stands, `--repair` names the candidate it accepts or re-queues the base's repair, through the state tool's `repair`, which the queue takes first and alone and whose merge journals `base.repaired`; it is refused, accepting nothing, when no break stands, another candidate is the named repair, or the story is merged or a no-change hand-off. Under `noDeferrals` it prints the last round's evidence notes in plain text, each with its lens. |
| Lead | `lead-base-broken --head H --check ID --test T --why W [--repair KEY \| --self-repair]` | Names the base broken before a base re-run's verdict, through the state tool's `base-broken`: journals `base.broken` with source `lead` and the check, test and reason. When a base re-run runs at that head, the same write journals `check.superseded` naming the break and stops the candidate under it as `base_broken`, and the queue ends the re-run; any other re-run goes on. `--repair` names another queued candidate the repair; `--self-repair` says the candidate under the re-run holds the fix, so its failed head is never queued again and its next hand-off accepted at another head becomes the repair. Use it only when you know the cause or hold the fix: the entry is then the evidence for the base's state. |
| Lead | `lead-authorize-base-merge <key> --reviewed HEAD --base COMMIT [--base COMMIT]... [--merge MERGE]` | Records the exact base commits a lane can merge from its latest aligned review. With `--merge`, one `--base`, records a merge the lane already made, whose parents are the reviewed head (or a head carried from it) and that base, and prints its resolutions. |
| Lead | `lead-grant-round <key> --from HEAD --why T [--answer ID]` | Grants a story one review round past its grace round, on the lead's own judgement: the operator's approval is not required. `--from` must be the candidate of the story's last reduced round, read from the record, and that round must be the grace round or later. It journals `review.granted` under the story with the round it permits, the delta's base commit, the reason, and with `--answer` the `question.answered` entry the grant follows. It refuses, journalling nothing, a story below its grace round, another head, an empty reason, a round already granted, and an `--answer` that names no `question.answered` entry. `review-prepare` then prepares exactly that round, with no `--grace`, over the delta from that commit, under the brief's `granted` round statement; any other round past the grace round is refused as before. |
| Lead | `lead-carry-review <key> --from HEAD --to HEAD --reason T` | Prints the files changed from the head the captured review covers to the queued head, then carries the review there through the state tool's `carry-review`; its refusal is passed through and nothing is written. |
| Lead | `lead-cleanup [key...]` | After a story merges: keeps its lane evidence beside the record, then removes its checkout and local branch, and its remote branch only if `run-delivery.json` allows it and its PR is closed. With a resource ledger, it removes only what the ledger lists, and names a checkout or branch of the story's pattern that no command recorded making, with its command. Removes nothing unless the checkout is clean and every tip is on the base, or, for a story merged by squash, its recorded PR is merged and every tip is at or below the PR's head; the forge is asked only then. With no keys, sweeps every story and skips the unmerged ones. |
| Lead | `lead-reconcile` | One sweep: takes the binding's forge and tracker snapshots and reconciles the record with them, so a story's stop leaves "Not started" once its ticket starts or its draft PR opens, and reaches "In review" if the PR is opened for review. The supervisor runs one every pass. |
| Lead | `lead-evidence record\|page\|published\|status [key...]` | Records missing before/after clips against a stamped build of the merged base, reusing each story's passing hold and fail checks, then builds the delivery's evidence page (index.html plus videos/) to publish and link from the tracker. On a shared record `record`, `page` and `published` need `delivery`, refused elsewhere with `scope.not_held` before anything is written; `record` takes each story's spec from its carried app-check log, the last eligible entry in lane-tenure order, and only the merged base's recordings count. |
| Lead | `lead-plan change\|why\|approval\|headline ...` | Records a change to the approved plan (`change --kind added` on a new key adds the whole story: plan heading, delivery-file story with its `why`, planned entry; `--kind removed` with `--criterion` drops that one criterion and keeps the story; `--kind lenses --subjects KEY --lenses IDS` sets the story's brief lenses, declared story lenses only, adding none once its round 1 is prepared, and `--lenses ''` removes them; `--kind changed --subjects KEY --after [KEYS...]`, with no `--criterion` or `--text`, sets a story's dependencies in the delivery file and its planned entry, recorded as "after FX-1" or "not blocked" before and after, refusing an unknown key, a cycle and a merged story, and leaving the plan's own text as it reads; a flag the kind doesn't use is refused by name), its reason, or an approval marked done or waiting (`approval <id> --state done\|waiting [--who W] [--gates merge] [--stories KEY ...]`; `--gates merge` makes it hold merges while it waits, of the `--stories` it names or of every story, refusing a story the delivery lacks; in the same command, after the commit and `plan.json`'s rebuild, it journals the approval's `wait.named` or its `wait.cleared`, only what the record lacks, so run again it repairs a journal write that failed, as its refusal says; `lead-init` journals the wait of each merge-gating approval waiting at the start), committing the delivery file in the lead's clean checkout of the base, or in a lead worktree of its own at the base's tip or ahead with only this delivery's own plan commits; never pushes. `headline --text T` changes the delivery's headline, never to its key: the delivery file in one such commit and the record's `meta.headline`, which the live view's title reads, and rebuilds the plan; it records no plan change. An outcome summary drafted from the old headline, which is the headline cut to 600 characters with "…", becomes the new headline's drafted form; a summary the lead wrote stays. Run again after a record patch that failed, it commits nothing and patches the record. With any `--kind`, `--decision N --amendment TEXT` also amends the plan's decision N, the item numbered N in its level-2 section whose title starts "Decisions": a nested bullet "Amended during delivery (plan change cN): TEXT", marked with this change's id, committed with the delivery file. One without the other, a plan with no such section, an unnumbered list or no item N is refused by name, writing nothing. |
| Lead | `lead-add-lane --lane lane-N [--grant PATTERN]... [--why T]` | Adds a lane to a running delivery in one commit in the lead's checkout and one state-tool patch: the lane in the delivery file's `lanes`, owning its grants; its row in the plan's `Units and order` table, at the highest tier, with no items; and its `/laneOwnership` and `lanes[]` row in the record. The name must be `lane-N`. Each grant takes `lead-own --grant`'s checks, a lane the delivery already holds is refused, and any refusal writes nothing. `lead-own`, `lead-assign` and `lead-plan change --kind added --lane` then take the lane. |
| Lead | `lead-close [--without-compounding WHY]` | To close early, or with the supervisor down, after `delivery.closed`: asks a running supervisor to stop after its pass, stops a post-merge `fullHealth` run still going, which records no result, records a `fullHealth` skipped under the base's `focused` posture, then cleans up every story, renders the views, archives the record, logs, plan review and evidence, stops this delivery's merge queue and `lead-reconcile` sweep, removes the runner's and the ship checkouts, frees the in-app lease, stops the live view last by the pid `live.json` records, and lists what's left for the operator. Its stop request records `held` in `supervisor.json`. It closes the latest `delivery.closed` that no new work has reopened, lists the tracker updates still owed without waiting for them, in its summary, in `closed.json`'s `tracker`, in the archive's copy of `closed.json` and in the archived friction note, with the `tracker-retry --archive` that posts them, writes the close's `finished` mark in the record and the archived copy once the archive has landed, names the closing entry in `closed.json`, and copies the record to the archive's `latest`, saying so when it can't. It finishes a close that stopped partway. It refuses, before it stops anything, while no compound-learning decision stands since the delivery last reopened; `--without-compounding WHY` records the decision as skipped, with the reason in the journal and in its summary, and closes. Its summary says the friction note's state, `friction note: <path>: written`, `still holds its placeholder`, `has N unconfirmed prompts`, `has no "What was hard" section` or `none was written`, and never refuses on it. |
| Any | `tracker-retry --archive PATH` | Posts what a closed delivery's tracker didn't have when it closed, from its archive: the journal entries `closed.json`'s `tracker` lists as unposted and the follow-ups it lists as unfiled. It runs the tracker publisher over the archived record, with the archive's own ledger, marks and delivery and the tracker settings of the checkout it runs in, so it needs no lead checkout. A follow-up whose create the tracker refused, held, it tries again whatever its settings, so it files one held at the close once the tracker takes it. An entry whose marker the tracker already holds is written to the archive's ledger as found and not posted again, so a second run posts nothing. It prints what it posted, what the tracker already had and what still fails, and exits 1 while an entry is unposted. On a shared record it posts only from the archive of the seat that held delivery, and otherwise posts nothing and says so. It refuses a folder with no record, or with several. |
| Lead | `lead-retire` | The lead's last step after a close: removes what the delivery's resource ledger lists, once it is safe, and the lead's own checkout. Each command that makes a checkout or a branch for a delivery records it in the ledger, `<git-common-dir>/agent-skills/resources/<key>.jsonl`, as it makes it: `lead-setup --integration` the lead's checkout and the integration branch, `lead-sync --to-integration` the integration branch it makes, local and remote, `lane-start` a story's checkout and branch, the lane's `push` its remote branch, `lead-integrate review-prepare` each lens checkout, `ship` its checkout and branch, and `lead-made` one the lead made by hand. It removes other checkouts first, lens checkouts before the checkout they sit in, then the lead's checkout, then local branches, then remote branches. A checkout goes by its recorded path when it is a checkout of this repository, has no change or untracked file, no checkout inside it and no process working in it, and its head is on a remote branch or merged; a lens checkout needs only no change and no process. A branch goes once its tip is merged into the integration target, or into a branch that merged into it, or its change request merged with the tip at or below the merged head; a remote branch only under `cleanup.deleteRemoteBranches`, with no change request open from it. The lead's own checkout goes once the close's archive has landed, the record has no journal entry the archive lacks but the integration step's facts, no process of the delivery runs from it (its supervisor, queue, live view, sweep or hosted watcher), and it has no uncommitted or untracked file and its head is on a remote branch. With it goes the checkout's local branch: the delivery's base only once its tip is merged into the integration target, or the default branch when the delivery names none, and kept, said so, until then; another branch once the remote has the same tip. It never removes the operator's main checkout, nor anything the ledger doesn't list. What it can't remove yet it names with why and the command that would, in its output and the archived friction note, and exits 1. Run again, from the main checkout with `--delivery KEY` once the lead's checkout is gone and the change request into the target has landed, it finishes from the ledger alone, and removes the ledger once nothing in it stands. A delivery with no ledger, started before it, has its lead's checkout removed as before, and the close says its other branches are unlisted. `lead-close` runs the same step last. |
| Lead | `lead-made (--branch NAME \| --checkout PATH) --why TEXT` | Records a branch or a checkout the lead made by hand for the delivery, such as the integration review's branch and checkout, in the delivery's resource ledger, so `lead-retire` removes it once it is safe; a branch is recorded here and on the remote, wherever it is. It refuses the delivery's base, the integration target, the default branch, the main checkout, the branch the delivery is stacked on, anything another delivery's ledger lists, and a branch or checkout that doesn't exist. |
| Lead | `ship [--no-gates]` | Builds the product-only branch from the delivery base's ship paths, then prepares it and runs the gates there. Gate scripts that only the delivery base has are lent for the run and removed after. Commits nothing, pushes nothing. |
| Host | `hook NAME` | A host hook's decision, run by the generation's dispatcher with the host's payload on stdin, printing one verdict. NAME lead-may-stop holds a lead's stop while a lane works or a candidate is queued and no `lead-wait` this session can hear listens, or while a wake is unread until `lead-wake` reads it, journalling `hook.held`; NAME delivery-orient tells a session its role and next command. Each is switched by `hooks` in `.agents/run-delivery.json`: `off`, `warn` or `enforce` (references/config.md, "Host hooks"). |
| Setup | `config` | Every resolved setting and the file it came from. |
| Setup | `adapter-test` | Proves the repository's in-app serve and check adapters keep the contract, on a fixture page. |
| Setup | `doctor [--delivery K] [--offline] [--run-adapters] [--run-gates]` | The setup check: one line per check, with the fix for each that fails. See below. |

## The setup check

```bash
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py doctor [--delivery <key>] [--offline] [--run-adapters] [--run-gates]
```

It prints one line per check: `ok`, `missing` or `wrong` with its fix, `warn` for a finding that doesn't fail it, or
`skipped` with the check it depends on or the flag that turns it on. A check whose prerequisite failed is skipped, so one missing prerequisite shows as one line.
It exits 0 when no check is `missing` or `wrong`, 1 when one is, and 2 on a usage error or a non-POSIX host.

| Check | When |
| --- | --- |
| The host is POSIX, with git 2.31 or newer, Python 3.11 or newer, `ps` and `lsof` | always |
| The binding validates against `orchestration-binding/1` | always |
| `.agents/run-delivery.json` resolves with no conflicts, and no earlier name is in use | always |
| The running generation is the receipt's current one | always |
| `hooks` names only `lead.may-stop` and `delivery.orient`, each `off`, `warn` or `enforce`. Reported as `warn`, without failing: a host settings file lacking an entry the receipt records, and a `python3` on `PATH` below 3.11 | always |
| The installed generation is committed on the delivery base, so lanes resolve the tool | always |
| Gates are declared, or the configuration says there are none; each gate named by id is a binding check; gate and prepare programs resolve, an untracked relative one counting as made by the prepare steps | always |
| The lane checkout folder is ignored by git | always |
| The tracker issue URL is set | always |
| `review.pr` isn't configured with an adapter that lacks `reviews` | `review.pr` is configured |
| `gh` is installed and signed in | the GitHub adapter is configured |
| The forge adapter answers `find` | a forge is configured, and not `--offline` |
| Forge write access: reported as not verified, since the check never writes to a forge | a forge is configured |
| The forge rate budget of the account the adapter calls with: its calls in the last hour by class, the limit and reset the forge last said, an operator's set budget, and an active backoff, which is reported as `warn` | the shipped GitHub or Bitbucket adapter is configured |
| The tracker snapshot's and tracker adapter's token variables are set | the binding declares a tracker snapshot, or the configuration names a tracker adapter |
| The in-app build, serve and check programs resolve; the lease and baseline folders are writable | in-app checks are declared |
| The in-app adapters keep their contract on the fixture page | `--run-adapters`; skipped at once if the lease is held |
| ffmpeg and ffprobe, with the filters video evidence uses | a story is marked for video evidence |
| A Node meets the runtime's `nodeMinimum`: the first `node` on `PATH`, or, when that one is below it or missing, the newest nvm Node that meets it, which every command puts first on its own `PATH` as it starts, for itself and every process it starts, saying so once; the line then names it and what it stands in for. `wrong` below the minimum, `missing` with none, when no nvm Node meets it either | the generation carries a runtime |
| Keep awake: on macOS, `lead-run` holds `caffeinate -i -w <its pid>` while it runs; `warn` with no `caffeinate` on `PATH`, and skipped elsewhere, where it keeps nothing awake | always |
| Node 22.6 or newer reads the harness configuration, through the generation's runtime loader | `harness.config.ts` exists |
| `.agents/knowledge-properties.json` is valid `knowledge-properties/1`, or absent: an `ok` line that says the optional knowledge library isn't consulted. Shape only; the first search shows whether the library holds the project | always |
| The delivery file: every story has a lane, and lanes own disjoint files | `--delivery` |
| Formatting: `format.check` is a binding check in `selection.guards`, `selection.lead` is on, the check uses no placeholder but `{treeSha}` and `{workRoot}`, and `format.fix`'s program resolves, an untracked relative one counting as made by the prepare steps. Reported as `warn`, without failing: each tracked path the tool writes or digests (the delivery files, the plan, its lane brief, its review record and the installed release) that `format.ignoreFile` leaves unexcluded, or all of them with no `ignoreFile`, and `format.laneHooks: "bypass"`, which skips every hook on lane checkouts' commits | `format` is declared |
| The delivery supervisor is running, with the Node its lock records beside its pid and address (`wrong` below the runtime's `nodeMinimum`, `warn` when an older generation's supervisor recorded none), or the delivery is closed. A close with its `started` mark and no `finished` mark, and no supervisor running, is `wrong`: it stopped partway, and the row names what finishes it | `--delivery` |
| Story files: each file a story's plan section names is its lane's. A file outside the lane is reported as `warn`, which doesn't fail the check, since a plan may move files between lanes as stories merge | `--delivery` |
| Story summaries: each story the kept tracker snapshot lists carries a summary, which the live view's card reads from the ticket's `## Summary`. A story without one is reported as `warn`, which doesn't fail the check, naming the story and the fix; `lead-setup` notes the same | `--delivery`, with a tracker snapshot kept |
| The gates pass on the base, in a fresh prepared checkout that is removed afterwards, and so does the format check when `format` is declared | `--run-gates` |

What it changes: it fetches the delivery base (not with `--offline`, which reads the local remote-tracking refs), runs
Node on `harness.config.ts` when there is one, and creates and removes one temporary file to test each folder it needs
to write. It writes no tracked, delivery or record file and leaves nothing running. Its messages are explained in the
troubleshooting section of [the adoption guide](references/adopting.md).

## Running lanes

Each lane runs as **its own session, linked to the lead's**, by default, never as a reviewer inside the lead and never
as the lead working in its own session. The operator can then open, watch and steer each lane, and stop it on its
own.

With an approved strategy, the private driver enforces the session limit and
the prepared assignments. Send every outstanding story together on the first
launch. Keep held lanes idle until their assignment or empty start is approved.
For other deliveries with registered policy follow the kernel's model-policy guide and run
`model_policy.py assignment WORK DIGEST` before starting or resuming work.
Check the lead and each lane before launch and before every later assignment or return.
Use all preassigned stories at launch, including blocked work. Recheck the
same confirmed binding on continuation. A handoff pauses affected selected
work before sending the assignment or starting its checkout. The dispatcher
enforces this boundary. Neither lead-assign nor lane-start launches an agent.

Record each session or subagent lane launch under the delivery subject with
role lane and stage delivery. For later stories record the assignment to the
same lane with surface existing. Include lane and story when known. A message
to an active session is no new launch. Record existing exploration the same
way with role explorer and stage explore.

- One session per lane, started fresh. Its prompt is exactly what `lead-assign` prints, plus anything the lead decides
  for that lane (an order, a wait). The brief and the record carry everything else.
- The following startup schedule assumes the delivery permits all lane launches.
  Apply approved holds, consent and reserved review capacity before each launch.
- Every lane starts up front. In the same turn that starts the delivery, the lead starts one session for every lane of
  the delivery file, including a lane whose first story is blocked, which it tells to wait. A blocked lane stays idle
  until the lead messages it its story, and every later story reaches a lane as a message to that lane's session, never
  as a new session. Some hosts let the lead start a session only in a turn the operator began, not in one a lane's
  report or a wake began, so a lane started later can sit waiting on the operator.
- The session shares the main checkout: the lane makes each story's checkout itself, at `laneCheckout`
  (`.orchestration/lanes/<key>` by default, beside the binding's state and ignored by git), and touches nothing
  outside it.
- A lane ends its turn after each hand-off, or when blocked, with the report `lead-assign` asks for. The lead reads
  that report as a claim, checks it with `lead-accept`, and sends the lane its next story. Follow-ups and returned
  candidates go to the same session, never a new one.
- Lens reviewers belong to the lane, as the brief says.
- **Subagent lanes.** Starting every lane up front comes first. A lane runs as a subagent of the lead only when the
  host can't start or message sessions: when the lead can't start it as a session at all, up front included, or
  can't message it once started. A host that starts a session only in a turn the operator began still runs session
  lanes, started up front. The lead records the host limit once as a decision and tells the operator once, as a
  notice. A subagent lane's prompt is exactly what `lead-assign --note "Pattern: subagent lane."` prints, which
  carries its role, its next command and its pattern. It ends its run with one line, `<KEY> NEEDS: <what>`, and the lead resumes it with the answer, and with
  any later story or returned candidate. Where a subagent can start no reviewer, it runs `review-prepare` and ends
  with `<KEY> NEEDS: reviewers for round N`; the lead starts one reviewer a lens from the printed prompts and
  reviews nothing itself. When an in-app check reports it signed out, it ends with `<KEY> NEEDS: dev server`; the
  lead signs the shared browser in once and serves each lane's checkout on the lease's port, one at a time. It never acts on an approval
  passed on in an agent's message, the lead's included, and never signs in or enters a credential.

## Host behaviour

No command calls a host's own interface. A lane is a session of its own by default, and runs as a subagent of the
lead only when the host can't start or message sessions, as "Running lanes" says; never the lead working in its own
session. On a host that can start neither sessions nor subagents, no lane starts: the lead records the blocker and
brings it to the operator, who may choose to deliver the stories one at a time through `$execute-work`. Where a host
offers less otherwise, the workflow takes the path on the right:

| Host behaviour | Without it |
| --- | --- |
| Publishing the evidence page | A local page the operator shares |
| Tracker moves | The lane reports the move in its hand-off, and the lead makes it |

**Live addresses open in a browser.** Each live view or hosted address a command prints is opened for the operator in
the same turn, unasked: `lead-init`'s and `lead-run`'s live view, the hosted URL `doctor` and `view` show, the live
view a status line names, and the `plan preview` links `plan-view` and the `plan-review` commands print. Where the host has an in-app browser pane, the agent
opens the address there, and also presents it as a card that opens it in that pane where the host can show one. Where
the host has no such pane, the agent opens the address in the operator's own browser, and only prints it when it can
open it in neither. Opening is the agent's step, through whatever the host offers; no command opens anything.

**The live view opens when a delivery begins.** `lead-init` and `lead-run --resume` end with one next step, `Next
step: open <url> in the host's browser pane now, unasked.`, and the lead opens that view in the same turn, without
being asked: the hosted view's URL when `.agents/delivery-views.json` enables `hosted` and the watcher has one, the
local live view's address otherwise. The `delivery.orient` hook names the same view to a lead session that starts,
resumes or compacts. With no supervisor running, as after `--no-supervisor`, there is no view and nothing is named.
Lanes never open it.

## Where lanes read the delivery

A lane reads the delivery's settings, plan and brief notes from the delivery base on the remote, not from its
checkout. Every lane sees lead changes as soon as they reach the remote base. The merge queue syncs candidates at
merge time. A lane can merge the base into its story branch with a recorded authorization, as the brief explains.

## Authority

Who may push and open pull requests is the operator's grant, written in the delivery file as `authority`
(`push`, `draftPullRequests`, `grantedBy`, `grantedOn`). `lead-brief` states it in the lane brief, and `push` and
`open-pr` refuse anything it doesn't grant. Without it, the lead pushes. The lead's merge queue merges pull requests.
A local base merge into a story branch needs the separate authorization recorded by `lead-authorize-base-merge`.

## Evidence (video, when relevant)

- **When it's relevant.** `lead-setup` marks a story `"evidence": "video"` when its in-app checks hold or fail a
  request (it pins a pattern), because then the story changes what the page shows while it loads or fails. It also adds
  the finish line `evidence-page`. The lead removes the mark where the change isn't visible, and can add it elsewhere.
- **Lane.** A marked story's hand-off needs a current before/after clip (`app-video`); `lead-accept` re-checks it.
- **Lead, after each marked story merges:**
  1. `lead-evidence record <key> --after-build <stamped build of the merged base>` for any story without a clip.
  2. `lead-evidence page --out <dir>` (with `--note KEY=TEXT` for a story that has no clip and why). The page's
     `--title`, `--intro` and notes are kept in the record (`evidence-notes.json`) and reused on every rebuild; a flag
     given again replaces what was kept, and `--note KEY=` removes that story's note.
  3. Publish the page privately, at the same address each time (with the host's publishing, or as a local page the
     operator shares), then `lead-evidence published --url <address> --out <dir>`. The page shows application
     content.
  4. Link it from the epic once, and each story's section (`<address>#<key in lowercase>`) from its ticket.
- **Close-out.** `lead-evidence status` says whether the page carries every merged marked story's latest clip;
  `lead-close` lists any gap, and the `evidence-page` finish line is met only when it's current.

## Cleaning up

- After each merge, the lead runs `lead-cleanup <key>` (or a bare `lead-cleanup` to sweep).
- Note gaps as they happen. When the last story lands, write up the friction stub, run `$compound-learning` and
  record its decision; a note it preserves rides the integration change request and is reviewed with it. Then the
  close. The change request into the target waits on the decision: `lead-integrate requested` refuses without it, or without the note on its head. A lead who skips the integration review on a ruling still reviews the note, alone, with `lead-integrate review-prepare --round 1 --note --why <the ruling>`; once an integration round has run without the note, the next round reviews it. The supervisor writes the stub once only the decision holds the close, and "Needs you" names its path;
  `lead-compound` records the decision.
- At close-out, after orchestrate-work's `delivery.closed`, the lead runs `lead-close`, or the supervisor closes. The
  close fast-forwards the operator's main checkout when it is clean and on the delivery's base or its integration
  target, and otherwise names why it left it. The lead then ends or archives each lane session it started, where its
  host lets it, naming any it can't to the operator, and runs `lead-retire` last: it removes what the delivery's
  resource ledger lists once it is safe, and the lead's own checkout once nothing of the delivery runs from it, the
  archive holds every journal entry, and the checkout has no change and its head is pushed, and otherwise names what
  keeps each. `lead-close` runs it too. Once the archive is written, the close also removes the main checkout's review
  store for the delivery, and the plan-review pointer its adoption left, when the archive holds every file in them.

## Setting up a repository

[The adoption guide](references/adopting.md) takes a repository through it, block by block. In short:

1. Install a release and commit it on the delivery base, so every lane's checkout resolves the tool.
2. Most settings come from what the repository already declares: the orchestrate-work binding (base, gates,
   prepare, record, leases), `.agents/delivery-views.json` (tracker, forge) and `harness.config.ts` (extra lenses,
   cross-checked against the binding). `.agents/run-delivery.json` holds only the rest: branch and checkout patterns,
   the never-touch list, and the in-app adapters (see `references/config.md`). `run_delivery.py config` shows each
   setting and where it came from, and `doctor` checks the whole setup.
3. Per delivery, after the plan is approved and the tracker items exist: ask the operator which base the delivery
   lands on, offering only the bases the binding serves, each once: the default branch, where stories land one at a
   time, or a named integration branch, reviewed into the default branch at close-out. `lead-setup` without a base, on
   a binding that serves several, refuses with that question and what each choice means for review, for conflicts with
   other deliveries and for the close. Pass the base the operator named, with `--base-chosen-by` naming them; never pass
   a base the operator did not name. `lead-setup` drafts `.agents/deliveries/<key>.json`, with an approval `base`
   recording the base and who chose it. From a plan in plan-work's format it drafts each story's lane, criteria and `after`
   keys and the files each lane owns, and its finish lines from the plan's `## Finish line` list, each the lead's to mark
   until its `covers` names what the record proves, and notes anything it couldn't. Check those against the plan, narrow
   `covers` on any finish line the record can prove, complete the rest (in-app requirements, brief notes), commit it
   with the delivery's tooling, then `lead-init` and
   `lead-brief`.
   To add a story mid-delivery in one command, run `lead-plan change --kind added --subjects <new-key> --title T --text C
   --why W --lane L`: it adds the plan heading, the delivery-file story with its `why` and the planned entry, and
   commits; push it, and `lead-assign` accepts the story. By hand, add it to that file (and the plan) with a `why`,
   one line saying why it joins the delivery, commit and push, then run `lead-brief`. It, the `lead-reconcile` sweep and `lead-assign` all enter a story
   the record doesn't hold as planned work for its lane, moving it out of the follow-ups if the tracker reconcile filed
   it there, so the live view shows it straight away, and the plan records it as an `added` change carrying that
   `why`. A story added after `lead-init` froze the plan with no `why` is refused, by name and with the fix, and
   nothing is registered; the supervisor's sweep leaves it unregistered and says so. A story already in the file at
   `lead-init` is part of the frozen plan and needs none. `doctor --delivery` names a story waiting without its `why`,
   and an `added` change a record already holds with no reason, until `lead-plan why` records one.

## Adapters

- **Forge:** `forge.adapter` is `bitbucket` or `github`, the reference adapters in `adapters/`, or `forge.argv`
  names your own command with the same contract: `find`, `open` and `get`, printing JSON, and `reviews` where the forge
  has it. The reference adapters also answer `candidate`, which a binding's candidate step can call for the
  conventional `feature/<key>` branch. A reference adapter's only write is opening a draft change request, which `open-pr` does only under the
  delivery's `authority`; neither prints a token. The GitHub adapter uses `gh` and its own sign-in, and has no
  `reviews`.
- **Sign-in values** come only from the environment or the adopter's own adapter. `app-check` and `app-video` refuse an
  adapter argument whose flag name or assignment key looks like one (password, token, secret, API key, credential).
- **In-app:** `inApp.build`, `inApp.serve` and `inApp.check` are argv commands. The check reads a JSON spec
  (`{spec}`) and prints a report with `ready`, `build` (the served stamp), `held`, `failed`, `evals`, `afterEvals`,
  `pageErrors` and `consoleErrors`. The contract is in `references/config.md`.

## Collaboration

Two engineers can write one plan together, each in their own clone, with no delivery record. The plan's branch is
`plan/<reviewSlug>` until a delivery file names the plan, then `lead/<key>`, pushed to the base remote and never forced.
Run `run_delivery.py plan-sync --plan P` after an edit, and follow a peer's edits with `run_delivery.py plan-watch
--plan P` under the host's monitor. `run_delivery.py plan-open --plan P --key KEY` gives a plan a planning record, a
delivery's shared record from the first draft: each seat then changes only the plan sections it holds, every approver
seat endorses one plan commit, and `lead-setup` and `lead-init` take the record over in place. A second engineer runs
`run_delivery.py collab join --key KEY` on a fresh clone, raises feedback on the plan's sections with `collab feedback`,
and follows the peer's entries with `collab watch` under the host's monitor. `references/config.md` has the rules and
the `collab` settings.

On a shared record, "you" is the seat that holds the call. Each seat's supervisor stamps every item of its "Needs you"
list with `scope`, whose call it is (`delivery`, `queue`, `lane:<id>`, `plan:<anchor>`, or `seat:<id>` for what only
that machine can do or read), and `seat`, the seat holding that scope at the pass, left out when no seat can be named.
It words each item three ways: `said` for itself, saying "you" or "the lead" only for its own calls and the holder's
label for another seat's; `saidAll` for a reader with no seat, naming every owner by label; and `saidRole` by role
alone, "Someone" or "the lead". The list's `summary` is worded for the writing seat and its `summaryAll` for a reader
with no seat. An unshared record's list carries none of these and says "you" for every person's call.

On a shared record only the seat holding `delivery` posts tracker updates, so only it says in "Needs you" that the
tracker lags the record, once it has taken what the seat that passed `delivery` to it carried. No other seat writes
the tracker ledger, so no other seat lists a tracker lag.

| Who | Command | What it does |
| --- | --- | --- |
| Lead | `plan-sync --plan P [--message M]` | From a checkout on the plan's branch: composes the working copy's plan with the remote branch section by section, commits and pushes it. A section changed on both sides is refused with `plan.sections_overlap`, naming it with both diffs, before anything is written. A push rejected because a peer pushed first composes again, up to 5 times; the sixth rejection is `plan.push_exhausted`. Once it has synced, it rebuilds the plan's one view: the planning record's `plan.json` when one holds the plan, else the plan's own preview while it has one, saying `plan view: ...` when that changed something. On a shared record, an admitted seat's sync journals `plan.seen` for the commit it left, so another seat that read an earlier one has a `planChanged` item in Needs you until it reads the plan again. |
| Lead | `plan-watch --plan P [--timeout S] [--until RE]` | Prints one flushed line per peer push of the plan's branch, and nothing else, fetching it every `collab.pollSeconds` (default 5, at least 2). Exits 0 at the timeout (default 1800), or with `--until`, 0 after the first matching line and 3 at the timeout. Never pushes. |
| Lead | `plan-open --plan P --key KEY [--headline H] [--label L]` | Opens KEY's planning record under the work directory's `deliveries/KEY/`: `meta.phase: "planning"`, `record.started` as entry 1, no planned work, and this checkout's seat, admitted and an approver, holding every scope. It starts the record's supervisor in planning mode: the live view, the sync loop (`collab.py serve`) and hosted publishing, with no queue or tracker, hosted publishing running as its own owner process as for any record, and each pass drawing the views and copying the record only; `lead-init` stops it and starts the delivery's. Refused with `plan.uncommitted` for a plan not committed as it stands, `plan.no_review_slug` for one without a `reviewSlug`, and `collab.record_exists` when the key or the plan has a record already, which is left as it was. A preview the plan already has is handed to the planning record: its handed finish leaves the preview's last cut `handed` to KEY and stops its live view and publisher. From then on `plan-view`, `plan-sync` and the `plan-review` commands with `--plan` rebuild only the planning record's `plan.json`, built by the same preview builder, with its `endorsements` and `approval` from the record's journal, and print the planning record's links. |
| Lead | `lead-plan endorse [--plan P]` | On a shared record: this seat endorses the plan at its current commit, the last commit on HEAD that changed it (`plan.endorsed`). Sync first, so the commit is the one peers have. The endorsement that completes the plan's joint approval, for a plan reviewed in its own store, ends with the same ticketing step as the aligned `plan-review reduce --plan`; one that leaves an approval rule refusing prints none. |
| Lead | `plan-rekey --plan P --map OLD=NEW[,OLD=NEW...]` | The `delivery` holder replaces placeholder story keys with tracker keys, whole keys only, in one commit, journals `plan.rekeyed` and syncs it. That commit may change sections other seats hold; any later commit to them is checked as any is. Another seat is refused with `scope.not_held`. |
| Lead | `lead-share [--label L]` | From the lead checkout, shares this running delivery's record where it stands, so another machine can join it with `collab join --key KEY`. Under the state lock the state tool's `share` writes `meta.collab` with this checkout's seat as the first, admitted approver, holding every scope; gives each existing journal entry its origin in one rewrite of `journal.jsonl`, every other byte kept; makes every current value that seat's last entry's; and journals `record.shared` and `seat.admitted`. It then pushes the partition and asks a running supervisor to restart its children, so its sync loop starts, and prints the join and admit lines. A missing remote, a shared record (`collab.record_shared`, naming it) and a record with a base move or close in progress (`collab.share_busy`) are refused, writing nothing. |
| Lead | `collab join --key KEY [--label L]` | On a clone with no record of KEY, fetches every seat's partition and builds the record from them, so the first seat's `record.started` is its entry 1; starts the record's supervisor; then gives the clone a seat, labelled from git's `user.name`, that journals `seat.requested` for the `delivery` holder to admit. Every join prints, in this order, what is new since this seat's last: the story, the plan's diff since the seat last read it (`plan.seen`, journalled once the seat is admitted), the feedback still open, and the scopes it holds. Run again, it prints only what is new. |
| Lead | `collab feedback add --anchor SECTION --text T [--blocking] [--key KEY]` or `collab feedback resolve --id N --outcome accepted\|declined\|answered --reason R [--key KEY]` | Feedback on one of the plan's sections, by its heading line, or `(preamble)`: `feedback.raised`, which wakes every seat's `lead-wait`. Blocking feedback holds approval and shows in Needs you until it is settled; feedback that doesn't block shows there too, for the same holder, holding nothing. Only the holder of the section's `plan:` scope settles it (`feedback.resolved`), once; another seat is refused with `scope.not_held`, and an anchor that isn't a section with `feedback.anchor_unknown`. |
| Lead | `collab give --scope S --to SEAT [--wait SECONDS]`, `collab request --scope S --reason R` or `collab admit --seat SEAT [--no-approver]`, each `[--key KEY]` | The state tool's `scope give`, `scope request` and `seat admit` on this checkout's shared record. Giving `delivery` waits up to `--wait` for no tracker post in flight and no hosted publication pending; then, holding the tracker ledger's lock, it stops this machine's hosted publisher, keeps the hosted identity and the ledger's position in this seat's partition, and journals the transfer, and the seat taking it writes them as its own before it publishes. Giving `queue` waits up to `--wait` for this machine's fullHealth run, if one is in flight, to record its result; then, holding the run's lock so none starts, it keeps what this seat carries, the result with it, and hands the queue over once it is idle, so the seat taking it runs nothing at that head. Giving a lane is refused while one of its merged or settled stories has its checkout on this machine. Either, busy, is refused with `scope.handover_busy`, naming what is busy. Without `--key`, each `collab` command acts on the one shared record the checkout keeps. |
| Lead | `collab label --label L [--key KEY]` | Changes the label this seat shows (`seat.labeled`); display only. |
| Lead | `collab watch [--timeout S] [--until RE] [--key KEY]` | Prints one flushed line per peer entry the sync loop ingests into this checkout's record, `#ID KIND by LABEL: ...`, and nothing else, reading it every `collab.pollSeconds`. Exits 0 at the timeout (default 1800), or with `--until`, 0 after the first matching line and 3 at the timeout. Never pushes or ingests. A watch with `--until` stops at its first match, so a lead following a shared plan reads the open feedback in Needs you or `collab join`, not one watch line. |
