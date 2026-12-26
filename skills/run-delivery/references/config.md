# Configuration

## Optional hosted progress

`hosted` is read from `.agents/delivery-views.json` on the delivery's binding
shelf, alongside the delivery-views settings. It has `origin` (an HTTPS origin),
`repositoryId` (the receiver's repository scope) and `tokenEnv` (the publishing
credential's environment variable name). Omit it to disable hosted publishing.
The owned watcher is separate from `state.publishers`; do not add it there.
The credential is handed only to the publishing process, and never stored in
the record, archive, view or supervisor log.

`lead-init` and `lead-run` start or adopt the watcher using the current
generation. Supervisor stop leaves it running; record or generation loss ends
it. A delivery's watcher resumes its own lapsed writer lease while its seat
publishes the delivery (an unshared record, or a shared one whose seat holds
delivery and has taken what was carried); a seat that passed delivery on never
takes it back, and needs `--resume`. A status away from `current` (`retrying`,
`failed`, `stopped`, `final-publication-pending`) carries `since`, the moment
that stretch began, kept across the stretch. Close records the terminal request
after matching `close-finished` marks, waits at most 30 additional seconds, and
leaves the watcher up to 10 minutes to finish. A close that ends
`final-publication-pending` stops the live record's watcher and only then starts
the archive's own, resumed, so the retry outlives `lead-retire`.
`hosted-retry --pending` retries, resumed, every archive under the archive
location whose final cut is pending with no watcher running, one line each, and
a program hub's pass does the same for its own archived members. The `hosted:`
line that `doctor`, `status` and `lead-init` print reads the publisher's own
state and whether its watcher still runs: a status its watcher left as
`current`, `pending` or `retrying` reads `stopped` (`owner_gone`) once that
watcher is gone, dated from the newest of its files or its last confirmation.
Any state but `current` and the finals shows its code and since when, and a
`failed` or `stopped` one its fix, `hosted-retry --resume`, or `lead-run
--resume` while the token is unset; `doctor` warns on it. Neither the fix nor the
warning shows on a shared record's seat that doesn't publish it, or for an archive. Needs you lists a
`hostedStopped` item, holding nothing, for a publisher this seat runs that is
`failed` or `stopped`, or `retrying` longer than `attention.leadSeconds`.
`final-publication-pending` survives archive and retry. Only the matching
terminal receipt changes it to `final-published`. `hosted-retry --archive PATH`
uses the current checkout's trusted settings and the archive's existing public
identity, with `--resume` for an expired writer lease. While the archive's
watcher runs, it prints the archive's status and starts nothing, unless
`--resume` finds that watcher `failed` or `stopped`, when it replaces it. A cut
the viewer already holds is final whatever the local state says, and a record
written after its close, with the same finished entry, is cut again rather than
refused; only a changed finished entry, or a reopened record, refuses with
`terminal_source_changed`. Each watcher appends one line per failed attempt,
`{at, code, transient}`, to `hosted-watch.log` beside the record it watches, and
a fault that ends it leaves its code there and in the status. `hosted-retry
--archive` waits up to 60 seconds for the final cut. It prints one line: the cut
published, or `final-publication-pending` with the newest failure's `code` and
`watcher`: `running` while it still tries, `halted` until a retry with
`--resume`, or `stopped`. A publisher call that takes longer reads
`failed` with `publisher_timeout`, and whatever it started goes on.
`view --archive PATH` only reads the archived link and status and needs no
credential.
Terminal notification is independent of lifecycle-lock acquisition. It carries
no credentials, fixes one deadline per finished cut, and cannot overwrite an
acknowledged cut. The watcher observes it even during a blocked capture/upload;
archive copies retain the selected cut and referenced bodies, not unused notice
files. Active status reads may report bounded transitional unavailability, while
stable archived sidecars remain strictly validated.

Most of what run-delivery needs, the repository already declares for agent-skills. `run_delivery.py` reads it from there,
in this order of precedence:

1. **The orchestrate-work binding** (`.agents/orchestration.json`), because it is what the merge queue actually runs:
   - remote and delivery base: `base.remote`, `base.ref`, and the other bases the binding serves, `bases`: exact
     branch names or patterns whose `*` matches within one segment of the name, such as `["main", "integration-*"]`.
     A delivery file's `baseBranch` must be `base.ref` or match `bases`, and `lead-setup` requires `--base` or
     `--integration` once `bases` is declared
   - lane gates: the `fallback` checks, with `{baseHead}` meaning the base, each run in its `cwd` with its timeout
     (default: the binding's `checkTimeoutSeconds`). If the binding also selects checks with a `provider`,
     `alwaysRun` or `profiles`, the lane gates must be listed in `run-delivery.json` `gates`.
   - lens-checkout preparation: `prepare`
   - work folder: the folder of `workRoot`
   - record folder: `state.directory`, inside the lead's checkout
   - the forge token variable: `state.forgeSnapshot`'s `--token-env`
   - the in-app lease's name, which must be one of `leases`
2. **The delivery-views config** (`.agents/delivery-views.json`): the tracker's `issueUrl`, and the forge from
   `forges[0]` (name and repository).
3. **The harness config** (`harness.config.ts`), loaded with Node >= 22.6 through the release's own module hook:
   - extra review lenses: `additionalReviewLenses`, whose `charterPath` is a file in the repository
   - if the file exists but can't be read, every command except `config` stops, unless `run-delivery.json` says
     `"harness": "ignore"`
   - a cross-check: its `baseRef` and `preparationCommands` must agree with the delivery's base and the fallback
     checks, or `run_delivery.py` refuses and shows both. The delivery's base is the binding's `base.ref` unless the
     binding declares `bases`, when it is the delivery file's
4. **`.agents/run-delivery.json`** (`delivery-flow/1`), for what none of them declares, written once per repository.
   A `run-delivery.json` value that a higher source also declares, with a different value, is refused as a conflict: one
   side never wins silently.
5. Defaults.

`run_delivery.py config` prints every resolved setting and the file it came from.

**Where a lane reads them.** In the lead's checkout (on a base the binding serves), these files are read from the working
tree. In a lane's checkout they are read from the delivery base on the remote (`<remote>/<base>:<path>`): `run-delivery.json`,
the binding, `delivery-views.json`, the delivery file, the plan and the brief notes. So the lead's pushed changes
reach every lane at once without a merge into its story branch. The lane's base is `RUN_DELIVERY_BASE`, the base its checkout recorded when it started, or the binding's `base.ref`; a base the binding doesn't serve is refused. `RUN_DELIVERY_LOCAL=1` reads the lane's working
tree instead (for working on the tooling itself); `RUN_DELIVERY_CONFIG` names an explicit configuration file.

**Earlier names.** A repository set up under the tool's earlier name keeps working: `.agents/flow.json` is read when
`.agents/run-delivery.json` is absent, and `DELIVERY_FLOW_CONFIG`, `DELIVERY_FLOW_DELIVERY` and `DELIVERY_FLOW_LOCAL`
are read when their `RUN_DELIVERY_` names are unset. The schema names `delivery-flow/1` and
`delivery-flow-delivery/1`, the build stamp `.flow-build.json` and the forge adapters' `FLOW_FORGE_REPOSITORY` and
`FLOW_FORGE_TOKEN_ENV` keep their names. Archives written under the earlier default folder are not moved.

One delivery's own settings live in **`.agents/deliveries/<key>.json`** (`delivery-flow-delivery/1`).
`run_delivery.py lead-setup` drafts it from the approved plan, and the lead completes it from the same plan. Both files are
kept with the delivery's tooling, so they never ship.

`run_delivery.py` picks the delivery from `--delivery KEY` or `RUN_DELIVERY_DELIVERY`. Failing that, it uses the only
delivery file there is, or the one whose base branch or story branches match the current branch.
Failing those, it takes the only delivery not known to be closed. A delivery is known to be closed when this machine
holds its `closed.json`, or when the binding's `state.trackerSnapshot` shows its parent completed or canceled. That
tracker answer is asked once a command. A closed one is kept in the repository's git common directory, at
`run-delivery/tracker-closed/<key>.json`, which every checkout of the repository shares and none tracks. It holds the
answer, when it was asked, the blob of the delivery file it was asked for and the record's last journal id then.
Writing it makes no record folder and no lead checkout path. The tracker is asked again once the delivery file changes,
the record holds a `lane.assigned`, `candidate.handed` or `check.started` after it, or a command names the delivery
with `--delivery` or `RUN_DELIVERY_DELIVERY`. An open answer and a failed ask are never kept. A delivery reopened only
in the tracker, with no record here and an unchanged file, stays known closed until a command names it.

Paths are relative to the repository root unless noted. `~` is expanded. Placeholders are filled where listed.

## `.agents/run-delivery.json`

Only what the repository doesn't already declare elsewhere. Every field is optional; a repository without in-app
checks may need no file at all.

```jsonc
{
  "schemaVersion": "delivery-flow/1",
  "branchPattern": "feature/{key}",           // a story's branch (default feature/{key})
  "laneCheckout": ".orchestration/lanes/{key}", // a story's checkout (and the lead's, by the delivery key), from the main checkout
  "deliveries": ".agents/deliveries",
  "release": "../tooling/.agent-skills/current", // default: the generation the tool runs from; set it to use another
  "review": {
    "bound": 4,                               // default: review-work's 4
    "pr": { "author": "Bitbucket Pipelines", "waitSeconds": 1800 },  // a review the forge's pipeline posts on each PR:
                                              // lanes read and triage it before hand-off (pr-review); lead-accept
                                              // requires it current at the handed head. Or several reviewers: see
                                              // "Several PR reviewers" below
    "lenses": { "lens.x": { "short": "x", "charter": "docs/review/x.md", "use": ["story"] } },
                                              // added; the charter is a repository file. use: plan, story or both
                                              // (the default): which reviews may take it ("Review lenses" below)
    "use": { "lens.h": ["plan"] },            // the use of a harness.config.ts lens, whose entry can't carry one
    "default": { "lens.h": false }            // false puts a harness.config.ts story lens on request; a
                                              // review.lenses entry says the same with "default": false
  },
  "tracker": {                                // optional
    "updates": "publisher",                   // publisher | manual (below); default: publisher with an adapter,
                                              // otherwise none
    "adapter": "jira",                        // a shipped adapter, jira or linear; or "argv": [...], an adopter's
                                              // own. Default: the binding's jira or linear trackerSnapshot's kind
    "site": "https://example.atlassian.net", "userEnv": "JIRA_USER", "tokenEnv": "JIRA_TOKEN",
                                              // Jira's: default, the binding's jira trackerSnapshot's flags.
                                              // Linear's: tokenEnv, default the binding's linear
                                              // trackerSnapshot's --token-env, else LINEAR_API_KEY; site, default
                                              // its --site, else https://api.linear.app
    "project": "APP",                         // where follow-ups are filed; default: the delivery key's prefix
    "followupType": "Task",                   // the issue type a follow-up is filed as
    "createFields": {"Task": {"components": [{"name": "Core"}]}},
                                              // per issue type, fields a create sets as given (Jira's `fields`,
                                              // Linear's IssueCreateInput); never one the adapter sets itself
    "transitions": {                          // every status move; absent: none
      "source": "https://wiki/workflow",      // the team's workflow page
      "start": ["Refined", "Start work"],     // a story's start, in order: the publisher makes it on lane.assigned
      "review": ["Submit for review"],        // the lane's review move; when, by reviewWhen
      "reviewWhen": "gates-passed",           // gates-passed: open-pr makes it once the gates pass at the PR's
                                              // head; pr-open: as the PR opens; pipeline-green: pr-review makes it
                                              // once the pipeline's review is current and its checks green (needs
                                              // review.pr). Absent: nothing moves by itself, and open-pr prints it
      "refine": ["Accept"],                   // optional: the moves that refine a story when its plan is
                                              // approved, in order; the publisher makes them on each story's
                                              // story.approved. Its last move needs a targets entry
      "lead": {                               // later journal kinds to the moves the publisher makes for them
        "candidate.merged": ["Complete"],     // absent, or an empty list: no move, and the update says the move
        "delivery.closed": ["Close epic"]     // belongs to people (the default)
      },
      "targets": { "Accept": "Accepted",      // the status a move leads to, for a move the tracker doesn't list
                   "Complete": "Done" }       // from the ticket's status, so one already made reads as made
    }
  },
  "harness": "ignore",                        // only to skip an unreadable harness.config.ts on purpose
  "gates": "none",                            // only if the repository truly has no gates (otherwise a hand-off needs a gate run)
  "neverTouch": [".agents", "scripts/"],      // shown in the lane brief
  "planReach": [                              // optional: the files a path a story names must also reach
    { "when": "src/registry.json", "alsoTouches": ["tests/test_registry.py", "docs/registry.md"] },
    { "when": "tests/test_*.py", "new": true, "alsoTouches": ["tests/catalogue.py"] }
  ],                                          // `when` is a path pattern; `new` (default false) matches only a path
                                              // not tracked at the base; a folder in alsoTouches ends in `/`. For
                                              // each path a story's plan section (or a table row naming it) names
                                              // that a rule matches, lead-setup notes, and doctor's story files row
                                              // warns of, each alsoTouches path the story neither names nor its lane
                                              // owns. Neither refuses; without the key nothing is reached
  "plans": { "folder": "docs/plans",          // optional: where a program's plans live (folder, default docs/plans)
             "home": "default" },             // and the one branch they are edited on: `default`, the default
                                              // branch, or `integration`, where a delivery's own plan is edited on
                                              // its integration base and every other plan on the default branch.
                                              // lead-push and a lane's handoff refuse a change under the folder on
                                              // a base that isn't its home, but for the delivery's own lead-plan and
                                              // lead-add-lane commits and a byte-for-byte copy of the default
                                              // branch's plan; lead-sync --merge takes each conflicted plan from its
                                              // home's side. Save and edit a plan only on its home; a sync brings the
                                              // other branch's copy. Without the key there is no rule
  "format": {                                 // optional: formatting through the delivery ("Formatting" below)
    "check": "format",                        // the binding check that is formatting: one of selection.guards
    "fix": ["node_modules/.bin/prettier", "--write", "--ignore-unknown", "{files}"],
                                              // the formatter's write command; {files} is one whole element
    "exclude": ["vendor/"],                   // optional: patterns left out of {files}, beyond its ignore file
    "ignoreFile": ".prettierignore",          // optional: the formatter's ignore file, which doctor reads
    "laneHooks": "run"                        // optional: run (the default) or bypass, the repository's git hooks
                                              // on lane checkouts' plain-git commits
  },
  // Fallbacks, used only where the binding and delivery-views.json declare nothing: "remote", "workDirectory",
  // "tracker": {"issueUrl"}, "forge": {"adapter"|"argv", "repository", "tokenEnv"}, "review.prepare",
  // "gates": [{"id", "argv", "timeoutSeconds"}] (argv placeholders {base}, {key}, {delivery}).
  // A gate may instead be a string naming a binding check by id (selection.catalogue, alwaysRun or fallback): `gate`
  // runs it through merge_queue.py run-checks at HEAD, the way the queue does, so its record says where: runner.
  // An inline gate runs in the lane's checkout, and its record says where: checkout, with no environment or host.
  // `gates.json` keeps each gate's record under its result; doctor reports an id the binding doesn't define.
  // Before them, `gate` runs the binding's `selection.guards` through run-checks, reusing a guard's pass at the same
  // tree; `gate --skip-guards --why` skips them, and `gates.json` keeps either under `guards`.
  // A gate whose argv equals inApp.build.argv also stamps the in-app build when every gate passes.
  // A failed gate stops the run; `gate --keep-going` runs the rest still, recording each, and a hand-off may then
  // block a failed gate with `--blocked gate:<id>=<reason>`, which the lead accepts with `--accept-blocked gate:<id>`.
  // An inline gate past its timeoutSeconds is stopped as the queue stops a check (SIGTERM, a grace of up to 5s for
  // the gate to stop itself, then SIGKILL to its group) and recorded as a failed gate: exit null, timedOut, its
  // limitSeconds and seconds, and what it printed; a gate or `check` run through run-checks records timedOut and
  // limitSeconds on its failed record. A binding check that is diff-scoped may add timeoutPerPath seconds to its limit
  // for each path its scope holds; run-checks says before a check runs when its slowest passed run reached 90% of it.
  "cleanup": {                                // optional
    "deleteRemoteBranches": false,            // lead-cleanup and lead-retire delete a merged remote branch only if true
    "archive": "~/.local/share/run-delivery/archive/{repo}/{delivery}"  // where the record is archived, and where
                                              // the supervisor keeps its current copy, `latest`;
                                              // `lead-suite --covers` reads the suite logs there
  },
  "forge": { "mergeNeedsReady": true },       // optional: the binding's merge step refuses a draft pull request
  "supervisor": { "passSeconds": 60 },        // optional: how long the supervisor waits between passes
  "leadWait": { "graceSeconds": 120 },        // optional: how long after a one-shot lead-wait wakes the views still
                                              // count the lead as listening, until its next lease (default 120)
  "attention": {                              // optional: how long what needs the lead may stand. Each a whole
                                              // number of seconds from 0 to 86400, 0 turning its rule off;
                                              // anything else is read as its default, and doctor reports it
    "leadSeconds": 1800,                      // a lead's item standing longer is marked overdue at the lead's
                                              // level, and wakes the lead's wait once
    "operatorSeconds": 3600,                  // longer still, overdue at the operator's level, for the hub;
                                              // doctor reports one below leadSeconds
    "laneQuietSeconds": 3600,                 // a lane at work whose row stood still longer is a `laneQuiet` item.
                                              // While its `gate` or `check` runs, the run is judged instead: it is
                                              // quiet once no check has started or ended for this long, or for twice
                                              // the usual time of the check in hand when that is longer, and never
                                              // while it waits for machine slots. An ended run counts as a move
    "deafSeconds": 120,                       // a live lead-wait sitting behind an entry it should have woken for
                                              // longer is its `listenerDeaf` item
    "unreadWakeSeconds": 1800                 // a wake unread longer, whatever listens, is overdue at the
                                              // operator's level, until `lead-wake` reads it
  },
  "program": {                                // optional: the program session's wait (program-wait)
    "cards": true,                            // write member cards though no program plan here claims the plan: set
                                              // where deliveries are members of another repository's program
    "notify": ["./scripts/notify-operator"]   // an argv run once a wake that holds new items, from the main checkout,
                                              // with a `program-digest/1` document on standard input, under 30 s:
                                              // {spec, program, hub (the hosted hub's link, or null), items: [{row,
                                              // key, what, since, waitingOn, token, entry?}]}, waitingOn `lead` or
                                              // `operator`. token is the wake key only, `row@kind@since@level`, as
                                              // program-wait compares: it says this line's attention changed, and
                                              // two items can share one. entry, on an item from a journal entry, is
                                              // that entry's id in the member's record: with the key, a question's
                                              // identity, which an escalation leaves as it was. Its
                                              // exit and last line of output go into the wake; a failure is said,
                                              // never retried, and the item comes again only if its level changes.
                                              // Without it nothing runs; no messaging adapter ships with run-delivery
    "builds": [                               // optional: what program-ready builds at the merged tree, in order,
                                              // before the binding's fullHealth. A build that fails is named with its
                                              // error's last line, and the suite still runs
      { "id": "web", "argv": ["npm", "run", "build"], "cwd": "web", "timeoutSeconds": 900 }
    ]                                         // cwd optional, relative to the checkout's top
  },
  "collab": {                                 // optional: co-authoring ("Co-authored plans" below)
    "pollSeconds": 5,                         // how often plan-watch fetches the plan's branch; at least 2
    "autoGrant": false                        // true: the delivery holder's supervisor grants a requested
                                              // plan section nobody holds on its next pass (default false)
  },
  "hooks": {                                  // optional: each host hook's mode, off, warn or enforce (below)
    "lead.may-stop": "enforce",               // default warn
    "delivery.orient": "enforce"              // default enforce
  },
  "inApp": {                                  // optional; its "lease" must name one of the binding's leases
    "lease": "app-session",
    "lock": "~/.cache/my-app-session.lock",   // an OS lock, held for each check; the serve's output is kept
                                              // beside it, in <lock>.serve.log
    "port": 4201,                             // the lock is what keeps runs on this port apart: checkouts that
                                              // share a port share one lock path. A check whose serve finds the
                                              // port answered by another listener refuses, naming it
    "build": { "argv": ["npm", "run", "build"], "artifact": "dist", "timeoutSeconds": 1800 },
    "serve": { "argv": ["my-static-server", "{dir}", "--port", "{port}"] },
    "check": { "argv": ["my-check", "--spec", "{spec}", "{args}"] },   // {args}: what the lane passes after --
    "baseline": "~/.cache/my-app-baseline",   // a build of the base, with a .flow-build.json stamp
    "consoleErrorPattern": "^ERROR",          // console errors that fail a check (default: any)
    "testFilePattern": "\\.(spec|test)\\.[^/]+$",  // changes to these don't make in-app records stale
    "lockWaitSeconds": 480,
    "checkTimeoutSeconds": 300
  }
}
```

### Review lenses

The declared lenses are the workflow's two, `lens.outcome-correctness` and `lens.adversarial-testing`, then each
`additionalReviewLenses` entry in `harness.config.ts`, then each `review.lenses` entry here. Declared means available,
not run: a lens whose use includes `story` is available to a story's review, and one whose use includes `plan` to the
plan's. A `review.lenses` entry gives its use in `use`; a `harness.config.ts` lens takes its use from `review.use`, a
map of lens id to that list. A lens with no use declared has both. The two workflow lenses are mandated: their use is
both, and naming either with any other use is a conflict, as are a use that is empty or names anything but `plan` and
`story`, and a `review.use` entry for a lens nobody declares. `doctor` lists every declared lens on its own line with
its use and where it was declared; `config` shows each lens's use.

A story lens with `"default": false` is on request: available to every story, it runs only when the lane's `--lenses`
or the story's brief names it. A `review.lenses` entry says so in `default`; a `harness.config.ts` lens takes it from
`review.default`, a map of lens id to `false`, as it takes its use from `review.use`. `true` is the same as leaving it
out. A default on a mandated lens, on a lens whose use is plan only, or on a lens nobody declares is a conflict, as is a
default that isn't `true` or `false`, and so are `review.lenses` and `review.default` giving one lens two defaults.
`doctor`, `config` and `lead-brief` list the lenses on request on a line of their own, each with its charter's
purpose.

A story's brief asks for a lens in its delivery-file entry: `"lenses": ["lens.data"]`, declared story lens ids only.
`lead-setup` drafts it from a `Lenses:` sentence in the story's plan section, naming each lens in backticks, as it
drafts files from `Files:`. It is part of the plan, frozen at `lead-init`; after that, `lead-plan change --kind lenses
--subjects <key> --lenses <ids> --why "<why>"` changes it, `--lenses ''` removes it, and the plan chapter shows the
change as a `changed` one from the old lenses to the new. A hand edit after `lead-init` shows there as an unrecorded
plan change.

A story's review runs the mandated pair plus the story lenses its lane chooses, at round 1:
`review-prepare <key> --round 1 --lenses <ids> --lenses-reason "<why>"`. `--lenses` names the mandated pair too,
each lens once, and only story lenses, on request or not; the reason is required, and at most 600 characters. Without
`--lenses`, round 1 runs the mandated pair, every story lens not on request, and every lens the story's brief names,
with the reason `every story lens not on request`, followed by `, and the brief's <ids>` when the brief names any.
With no lens on request and no brief lenses, that is every declared story lens, with the reason `every declared story
lens`, so with no use declared anywhere every declared lens runs, as before. Round 1's meta records, in `requested`,
each lens on request in the set and who asked for it, `lane` or `brief` (a lens both name is `brief`). A round 1
`--lenses` that leaves out a lens the story's brief names is refused, naming it. The set and its reason are fixed at
round 1, in its meta: later rounds copy them, take `--lenses` only when it names the same set, and refuse any other.
Once a story's round 1 is prepared, `lead-plan change --kind lenses` refuses to add a lens to its brief, naming the
story, the lens and the fixed set, and records nothing; removing one is accepted, and a review the story missed
belongs in a follow-up. A story whose set lacks a lens its entry names, which only a hand edit after round 1 leaves,
is refused by `handoff` and `lead-accept`, naming the lens and its removal with `lead-plan change --kind lenses`.
A restart of round 1 may choose again; its restart entry records the set it replaced, and it discards that set's results. A story whose
round 1 was prepared before lenses could be chosen (its meta has no reason) runs every declared lens.
`review-reduce` and `handoff` refuse a round outside the story's set, the hand-off message names the set, its reason
and who asked for each lens on request, and `lead-accept` prints them before its decisions and checks the last round
against the latest round 1 start's set. `lead-brief` lists each story lens not on request with its charter's purpose,
the first line after the title that isn't blank or a heading, cut to 160 characters, then the lenses on request, each
with the stories whose brief asks for it.

### Several PR reviewers

`review.pr` takes either the single `{author, waitSeconds}` above, read exactly as it always was, or a list:

```jsonc
"pr": {
  "waitSeconds": 1800,                        // how long pr-review --wait and pr-review-current --wait wait (default 1800)
  "settleSeconds": 300,                       // how long after the pipeline goes green an optional reviewer has to post
                                              // before it is absent (default 300)
  "reviewers": [
    { "id": "gatekeeper", "account": "{a1b2...}", "required": true },
    { "id": "pipeline-bot", "account": ["{c3d4...}", "{e5f6...}"], "required": true },
                                              // posts under either account, run to run: either one counts
    { "id": "second-look", "author": "Review Bot", "signature": "<!-- second-look -->", "required": false }
  ]
}
```

- **A reviewer** is `{id, account?, author?, signature?, required?, gate?, report?}`. `id` is lowercase letters, digits
  and hyphens, starting with a letter, and each is its own. It needs `account`, the forge's account id (Bitbucket's
  `user.uuid`, GitHub's login), or `author`, the display name it posts as. Either takes one string, or a non-empty
  list of distinct non-empty strings for a reviewer that posts under any one of several identities, such as a pipeline
  bot whose runs post under different accounts. `required` is `true` unless set `false`.
  `gate` is `"approval"` or `"verdict"`, and `"approval"` needs `account`. `report` is a non-empty string.
- **What is refused.** Any other member, a duplicate or malformed `id`, an empty `reviewers` list, an `account` or
  `author` list that is empty or holds an empty string, a duplicate or anything but a string, a negative or non-integer number
  (a string among them) and an `"approval"` gate without `account` are refused by every reader, naming the reviewer and
  the member: `pr-review`, `pr-review-current`, `handoff`, `lead-accept`, `lead-brief`, and the doctor, which reports it
  `wrong`. The doctor warns, without failing, when a reviewer has neither `account` nor `signature`, since a display
  name alone also matches another bot posting under it, and when two reviewers share an `account` or an `author`,
  one of a list's values included, and neither has a `signature`.
- **Matching.** A PR comment is a reviewer's when its `account` is the reviewer's `account`, or any one of its list, if
  set, else when its author is the reviewer's `author`, or any one of its list; with `signature`, its body must also
  contain that text, as plain text, not a pattern. An `"approval"` gate is met by an approval from any one of the
  reviewer's accounts. The record keeps the matched comment's own `account`. A comment with an empty body never matches. The reviewer's review is its latest matching comment.
- **Current, pending, absent, silent.** Each read classifies every reviewer. It is `current` once every check at the head
  passed and its review is no earlier than the latest check. The settle starts when every check has passed, at the
  latest `doneAt` among them (a check without one counts its `at`), and ends `settleSeconds` later, the end itself
  inside it. After it, an optional reviewer with no current review is `absent`, and a required one is `silent`. Before
  it, or while any check is pending, a reviewer with no current review is `pending`. `pr-review --wait` waits until none
  is pending and no check is, or until `waitSeconds`; without `--wait`, it reads once. A failed check refuses at once.
  The legacy shape has no settle, so its reviewer is `pending` until current.
- **A silent reviewer.** A required reviewer `silent` stops `pr-review`, with or without `--wait`, and
  `pr-review-current`, with exit 3 where a refusal exits 2. The stderr line starts `run-delivery: silent
  reviewer`: the pipeline is green at the head but that reviewer posted nothing since. Before it exits, `pr-review`
  records every reviewer, the silent one as `silent`. The lane doesn't run the wait again: it hands off with
  `--blocked pr-review="<that line>"` and a `--pr-review-triage` for every current review, as any hand-off. `handoff`
  takes the block only while a required reviewer is silent at the head, and refuses a record holding a silent
  reviewer without it. `lead-accept` re-checks the current reviews as for any hand-off. The lead decides the silent
  reviewer, with `--accept-blocked pr-review` or by sending the story back. Re-running the reviewer's step is the
  usual answer; once it has posted, `lead-accept` refuses the block and sends the lane back to read and triage the
  review. An optional reviewer never stops a wait this way, and the legacy shape takes no such block.
  A silent reviewer and another review's unmet gate are separate refusals: the silent line names the unmet gate too,
  and a block on the silent reviewer never covers a gate, at hand-off or at acceptance.
  Every wait reads its time, sleeps and poll interval through one clock, which `RUN_DELIVERY_CLOCK` replaces with
  a file's for the tool's own tests; never set it in a delivery.
- **What the adapter must return.** A reviewer with `account` needs `account` on each comment from `reviews`; a gate
  `"approval"` without `report` needs `approvals`; `report` needs `reports`. A member the adapter doesn't return at all is refused,
  naming it; one returned empty is not. The single `{author}` shape reads none of them.
- **The record.** `pr-review` saves `{schema: "pr-review/2", head, url, reviewers: {<id>: {state, required, author?,
  account?, at?, body?, triage?}}}`, `state` being `current`, `absent` or `silent`, and prints each review under its id. It makes
  the `pipeline-green` review move once every required reviewer is current. The single shape keeps its own record,
  `{head, url, author, at, body}`.
- **Triage.** `handoff` takes `--pr-review-triage ID=TEXT` once for each current review. A bare `TEXT` is accepted only
  when exactly one review is current. An absent or unknown reviewer takes none.
- **Acceptance and the gate.** `lead-accept` re-checks every reviewer at the handed head: each recorded current is still
  current, triaged and unchanged; and an optional one recorded absent whose review has since arrived sends the lane
  back to read it. It reads a record of the single shape as reviewer `review`. `pr-review-current` passes when every
  required reviewer is current; an optional one never blocks it.

### Co-authored plans

`plan-sync --plan P` and `plan-watch --plan P` let two engineers write one plan, each in their own clone, before or
after a delivery adopts it. The plan's branch is `plan/<reviewSlug>`, named by its front matter, until a delivery file
names the plan, and `lead/<key>` from then on. Both are pushed to the base remote, never forced, and no fetch setting
changes: the branch comes down by an explicit refspec into its remote-tracking ref.

- **Composing.** `plan-sync` runs in a checkout on that branch. It takes the working copy's plan, committed or not, and
  composes it with the remote branch section by section, not by git's three-way merge. A section is a heading's own
  text up to the next heading, found by the orchestration scripts' Markdown region rules, and the text before the
  first heading, front matter included, is one more, `(preamble)`. A section changed on one side only takes that
  side's text: an addition lands after its nearest earlier section that still exists on the other side, or right after
  `(preamble)`. A section changed differently on both sides, or deleted on one and edited on the other, is refused
  with `plan.sections_overlap`, naming each section with both diffs, before anything is committed; one found on a
  retry puts the branch and the working copy back as they were. An uncommitted plan
  edit is committed first, under the author's own git identity, and a composed result is a merge commit of both
  heads.
- **Retries.** A push rejected because a peer pushed first composes again and retries, up to 5 times. The sixth
  rejection stops with `plan.push_exhausted`, leaving the branch at its last composed commit and the remote as the peer
  left it: sync again.
- **Watching.** `plan-watch [--timeout S] [--until RE]` fetches the branch once every `collab.pollSeconds` and prints
  one flushed line per peer push, with its head, author, subject and the sections it changed, and nothing else, so a
  host monitor or a terminal can follow it. A push is a peer's unless every commit it brings is one this clone's own
  `plan-sync` pushed, which the clone records under its git common directory: seats, not people, so two clones under
  one git identity are still each other's peers. A sync from here shows nothing, and a peer's push still shows when a
  sync here composed over it first. With no `--until` it exits 0 at its timeout (default 1800 seconds); with `--until` it exits 0 after the
  first matching line, and 3 at the timeout if none matched. A watch none of whose fetches reached the remote ends with
  `plan.git_failed` instead. It never pushes.
- **Sections a seat holds.** Once a plan has a shared record, the planning record `plan-open` opens or the delivery
  record it becomes, `plan-sync` checks every change this clone makes, each of its commits the remote hasn't got and
  the working copy's edit, against the sections its seat holds (`plan:<heading>` scopes, and every section nobody holds
  is the `delivery` holder's). A change to any other section is refused with `plan.section_not_held` before anything is
  committed or pushed, naming each section and the `scope request` command that asks for it. A composing merge is not
  this clone's change. A commit a `plan.rekeyed` entry names, whose plan is its parent's with that map applied, is
  exempt: the exemption is the commit's, so a later commit to the same sections is checked as any is.
- **Joint approval.** On a shared record `lead-init` refuses, before anything is written, with the first of these the
  plan fails: an admitted approver seat that hasn't endorsed it (`plan.endorsement_missing`); one whose endorsement is
  of an older commit (`plan.endorsement_stale`); a current plan commit whose text is neither the one plan review aligned
  on nor that text with each recorded re-keying applied in turn (`plan.not_aligned`); and open feedback that stops
  approval (`plan.feedback_blocking`). A seat admitted with `--no-approver` holds nothing up. `lead-setup` then
  `lead-init` take the planning record over in place: its journal, partitions and `hosted-identity.json` carry on,
  `lead-init`'s entries follow the planning ones, and `meta.phase` becomes `delivery`, once. A delivery file whose
  `stateDirectory` points elsewhere is refused with `collab.record_elsewhere`.
- **Joining and feedback.** `collab join` builds a clone's record only from partitions, so every seat's journal starts
  with the first seat's `record.started` and the tracker's init id agrees across machines. A seat that isn't admitted
  writes only its own `seat.requested`; once admitted, each join journals `plan.seen` for the commit it showed, and
  so does each `plan-sync` and `plan-rekey` for the commit it left. Where its last join left off is kept in the
  clone's own git config, as `agent-skills.joined.<key>`. Feedback is on a section, settled by the holder of that
  section's `plan:` scope. Blocking feedback is a Needs you item that holds until it is; feedback that doesn't block
  is an item for the same holder that holds nothing (`feedbackOpen`). A seat that has read the plan, once another seat
  journals reading a later commit, has an item of its own naming the commits and the feedback settled since
  (`planChanged`), holding nothing, until its next `plan.seen`.
- **Settings.** `collab.pollSeconds` is a number of seconds, at least 2, default 5; `collab.autoGrant` is true or false,
  default false: when true, on a shared record the `delivery` holder's supervisor grants a requested plan section
  nobody holds on its next pass. Any other value is refused by both commands, naming the setting.

### A check's `report`

A binding check may declare `report: {path, format, rerun?}`, the file its runner writes naming each failing test, in
`junit` or `check-failures/1` (the orchestration guide's "A check's report"). `check`, and `gate` for a gate or guard
named by a check id, run it through `merge_queue.py run-checks`, which clears the report before the run and, after a
failed or timed-out one, reads it as the queue does, then clears it. The record keeps what it found as `found`, and
its failing tests as `failures`: the report's, else those the binding's `checkOutput.failurePattern` matches in the
output, at most 10, with `more` counting the rest. A passing run reads nothing. The printed line names the first five
and how many more, and the report's totals when it was read (`its report: 2 of 7 failed`) or why it wasn't.

A failed run that names no failing test and declares no report gets `hint: "no-report"`, and its line is followed,
once, by `<id> names no failing test and declares no report, so a flake or a known failure can't be matched to it`:
a declared flake with test patterns and a known failure match failing tests by id. Declare a report to fix it. A jest,
pytest or go suite names its failures through its runner's JUnit output (`jest-junit`, `pytest --junitxml`,
`go-junit-report`); console output isn't parsed, since its form varies by version and reporter.

A failed or timed-out inline gate has no report. Its whole output, stdout and stderr merged, is kept byte for byte at
`review/<key>/gate-logs/<head>-<id>.log`; the gate's result in `gates.json` names it as `log`, beside the last 15 lines
in `tail`, and the printed result names it after the tail. Its failing tests are those the failure pattern matches,
as `failures` and `more`.

## `.agents/deliveries/<key>.json`

```jsonc
{
  "schemaVersion": "delivery-flow-delivery/1",
  "delivery": "EPIC-1",                       // the parent tracker item: the record's tracker parent
  "headline": "Greet returning visitors",     // what the delivery delivers, never only its key: see below
  "outcome": {                                // optional, drafted by lead-setup: see below
    "summary": "Greet returning visitors",
    "text": "Visitors are greeted on the front page, by name once they return."
  },
  // "baseBranch" and "stateDirectory" are optional overrides: the binding names the base (baseBranch must be its
  // base.ref or match its bases), and the record lives in the lead's checkout (laneCheckout with the delivery key)
  // under the binding's state.directory. Integration setup writes baseBranch and integrationTarget, the standing
  // branch that receives the reviewed integration at close-out. With that step recorded, check runs under the
  // delivery's own key in the lead's checkout, keeping its records in review/<delivery>/integration/checks.jsonl.
  // Those runs are whole; a story's check then runs each check that lists its files with only those (run-checks
  // --sealed), and lead-integrate requested is refused until each check that passed that way has passed whole at the
  // request's tree, in such a run or in a lead-suite run when its catalogue entry says inFullHealth.
  // "stackedOn": optional, written only by lead-setup --integration --stacked-on BRANCH: {"branch": the other epic's
  // candidate branch the base was cut from, "head": the commit it was cut at, its fetched remote tip}. A rerun resumes
  // with no --stacked-on or naming this branch, and --force keeps the field. lead-integrate merged and requested say
  // whether the fetched target holds that head yet.
  // "mergedAtSetup": optional, written only by lead-setup --integration --merge REF: each ref merged into the new
  // base before the draft, in order, as {"ref": the branch or change request's address as named, "head": the merged
  // head, "commit": its merge commit, whose first parent is the previous entry's commit or the start}. A rerun with
  // --merge resumes only with these refs in this order, and --force keeps the field.
  "plan": "docs/plans/epic-1.md",
  "laneBrief": "docs/plans/epic-1.lane-brief.md",          // written by lead-brief
  "brief": { "notes": "docs/plans/epic-1.lane-notes.md" }, // this delivery's own rules, appended to the brief
  "context": { "sections": ["Decisions"] },  // plan sections every review brief carries, besides the story's own
  "lanes": { "lane-1": { "owns": ["src/feature/**"] } },   // fnmatch globs (* crosses /); lead-accept enforces them
  "stories": {
    "EPIC-2": {
      "title": "What the story does",
      "lane": "lane-1",
      "label": "S1",                          // optional short name the plan uses
      "why": "Review found the gap it closes", // a story added after lead-init: its reason, which its `added`
                                              // change carries; registration refuses one added without it
      "after": ["EPIC-1"],                    // the stories it comes after; once running, lead-plan change --kind
                                              // changed --subjects EPIC-2 --after [KEYS...] changes it, none for not
                                              // blocked, and the plan chapter shows the change
      "pinned": ["/api/things/[^/?]+$"],      // request patterns its in-app checks may hold or fail
      "inApp": "checks"
      // none | loaded | checks (a passing hold, a passing fail, and every pinned pattern used; the default when
      // anything is pinned) | a list of requirements, each {mode: hold|fail|loaded|any, pattern?, args?}.
      // `args` absent: any adapter arguments; `args: []`: none; otherwise those arguments, in order. Each mode
      // requirement needs its own passing run; `any` only asks that some passing run used the pattern. E.g.
      // "evidence": "video" also requires a before/after clip at hand-off (run_delivery.py app-video). lead-setup sets it
      // for every story with a pinned pattern (its checks hold or fail a request), and adds the evidence-page finish line.
      // [{"mode": "fail", "pattern": "/api/things/[^/?]+$", "args": []},
      //  {"mode": "fail", "pattern": "/api/things/[^/?]+$", "args": ["--fail-body", ""]}]
    }
  },
  "finish": [ { "id": "acs", "label": "Acceptance on the delivery base",
                "text": "Every acceptance criterion met on the delivery base" } ],
                                              // lead-setup drafts one line per top-level item of the plan's
                                              // `## Finish line`. Start each item with a distinct outcome, e.g.
                                              // "- Refunds appear on statements. Check a partial refund too."
                                              // plan-view and lead-setup use "Refunds appear on statements" as the
                                              // label and keep the full text. Long outcomes use a short opening
                                              // clause if possible. Similar names can include the ending too.
                                              // An explicit label wins. Use the id for lead-plan and lead-finish.
                                              // Each draft uses `finish-N` with `covers: {criteria: [],
                                              // proofs: []}`: the lead's to mark (lead-finish) until it narrows
                                              // covers to what the record proves. A line with no `covers` covers
                                              // every criterion. --force keeps the file's finish lines,
                                              // adding evidence-page when a story has video evidence
  "planReview": { "lenses": ["lens.outcome-correctness", "lens.adversarial-testing"] }, // the plan's own review
  "noDeferrals": true,                        // optional: the delivery takes no deferrals. A finding still deferred
                                              // when its story merges is a deferral.breached the lead resolves with
                                              // lead-resolve, never a follow-up; false or absent, it is filed as one
                                              // It also has each round brief ask a lens to say "nothing left
                                              // unfixed", refuses a hand-off whose last round's evidence holds a
                                              // note ("Declined", "not filed" or "surviving mutant", in any case),
                                              // and has lead-accept print the last round's notes
  "approvals": [                              // drafted by lead-setup --approvals-section; optional
    { "id": "approval-1", "text": "The Product Owner signs off the copy", "state": "waiting", "blocking": true },
    { "id": "approval-2", "text": "Legal clears the terms", "state": "waiting", "who": "Legal",
      "gates": "merge", "stories": ["FX-2"] }    // holds FX-2's merge while waiting; no stories: every merge;
                                              // needs an id; lead-init and lead-plan approval journal its wait,
                                              // and doctor's approvals row checks the two agree
  ],
  "outOfScope": ["A per-delivery base branch"], // drafted by lead-setup --out-of-scope-section; optional
  "authority": {                              // the operator's grant to lanes; absent: lanes don't push
    "push": true,                             // each lane's own story branch, never forced (run_delivery.py push)
    "draftPullRequests": true,                // its draft PR into the delivery base (run_delivery.py open-pr)
    "readyPullRequests": true,                // the lead's, never a lane's: lead-accept marks each draft ready
    "grantedBy": "the operator", "grantedOn": "2026-01-01"
  },
  "ship": {                                   // optional
    "from": "origin/main",                    // the product branch's base
    "toolingCommit": "abc1234",               // the last delivery-only commit: its files never ship, see below
    "paths": ["src/"],
    "branch": "ship/{delivery}",
    "checkout": ".orchestration/lanes/{branch}", // default: beside the lane checkouts
    "gateTooling": ["scripts/ci/"]            // optional: more of the base's files to lend for ship's gate run
  }
}
```

`ship` builds the product-only branch from the delivery's changes under `paths` since the base and `ship.from` last
met, so changes the base merged from the default branch aren't shipped again. The tooling never ships, whenever it
changed: every file the tooling commits touched (from that meeting point to `toolingCommit`), `.agents`,
`.agent-skills` and `gateTooling` are left out. A file the tooling commits touched that changed again after
`toolingCommit` is left out too, and `ship` names each one, since a product change there doesn't ship.

`ship` runs the prepare steps and the gates in the ship checkout, with `{base}` as `ship.from`. The ship tree carries
only the ship paths, so a gate script that lives with the delivery's tooling isn't there. `ship` lends it for the run:
each file a gate or prepare step names that only the delivery base has, every file beside it that only the base has,
and anything under `gateTooling`. The ship's own files are never replaced, so the gates check what ships. Lent files
are removed after the run, and the run is logged as `<delivery>.ship-gates.jsonl` with the lead's logs.

A story's plan context is the plan section whose heading names its key, plus table rows naming its key or label,
plus the `context.sections`. The plan has no required format beyond that.

`planReview.lenses` names the lenses that review the plan itself, through `run_delivery.py plan-review
prepare|reduce|end`: 1 to 12 of the repository's declared lenses whose use includes `plan`, each with its charter; a
story-only lens is refused, naming the declared plan lenses. They are fixed at round 1; a
different set later is refused, so an amendment after `lead-init` is judged by the lenses that reviewed the plan, and
continues the round numbering. The review has no round bound. Its store, `<workDirectory>/review/<delivery>/plan/`
without `checkouts/`, keeps every round in full, and `lead-close` archives it with the delivery. `lead-init` refuses to
freeze the plan while the review is open; with no recorded round it freezes as before.

`approvals` and `outOfScope` reach the plan chapter as they are. `lead-setup --approvals-section NAME` drafts one
approval per top-level list item of that plan section, ids `approval-1`, `approval-2` and so on, each `waiting`;
`--out-of-scope-section NAME` drafts one text per item. A named section that is missing, or holds no list, drafts
nothing and says so. `lead-setup --force` keeps `planReview`, `approvals` and `outOfScope` from the existing file. Set
`"blocking": true` on an approval that blocks work while completing the file: the plan chapter then says "Approvals
are blocking work" until `run_delivery.py lead-plan approval <id> --state done` marks it done. An approval that isn't
blocking stays in the chapter's "Approvals ahead" fold. `lead-plan approval` commits the delivery file in the lead's
clean checkout, as `lead-plan change` does, and never pushes; an approval without an `id` is changed by hand.
`"gates": "merge"` makes an approval hold merges while it waits: the merges of the stories its `stories` names, or
of every story when it names none (`stories` needs `gates`). The plan chapter says it gates merges and lists the
stories it holds. `lead-plan approval <id> --gates merge [--stories KEY ...]` sets both and refuses a story the
delivery lacks.

### The headline and the outcome

`headline` names what the delivery delivers. The record's `meta.headline` starts as it, and the live view's title, the
delivery history and the program hub show it. `lead-setup` drafts it from `--headline`, else the plan's front matter
`title`, else its first `# ` heading, each without a trailing " - Plan". It refuses, with `setup.no_headline` and before
anything is written, when there is none or it is only the delivery key. `lead-init` refuses a delivery file whose
`headline` is missing, empty or the key, and `doctor --delivery` reports the same as `wrong`. A delivery already
started keeps the headline it started with, and `lead-plan headline --text T` changes it in the delivery file and the
record together.

`outcome`, `{summary, text}`, is what the delivery is for: the live view's plan chapter shows its summary as the outcome
line and its text beneath it, and shows the headline in its place when there is none. `lead-setup` drafts it with the
headline as the summary, at most 600 characters, and as the text, at most 2000, the first paragraph of the epic's
`## Outcome` when the tracker snapshot's `parent` gives one, else the first paragraph of the plan's `## Goal`. With
neither it drafts none and says so, and `doctor --delivery` warns, without failing. A redraft with `--force` keeps the
`outcome` the delivery file holds.

## The forge contract

The command is called with one of:

- `find --source BRANCH` prints `{"url"}` for the branch's open PR, or `{}`.
- `open --source B --destination D --title T --body-file F` opens a draft and prints `{"url"}`.
- `reviews --url URL --head SHA` prints `{"checks": [{name, state: passed|failed|pending, at, doneAt?}], "reviews": [{author,
  account, at, body}]}`: the head commit's pipeline checks and the PR's top-level comments, `account` being the
  author's account id (Bitbucket's `user.uuid`, GitHub's login). Needed only with `review.pr`; a reviewer matched by
  `account` needs `account` on each comment. `doneAt` is when a check finished, once it has: Bitbucket's `updated_on`
  for a status no longer in progress, GitHub's `completedAt`. A check without it counts its `at` for the settle, and
  Bitbucket's `at` is when a status was created, so without `doneAt` an optional reviewer could turn absent the moment
  a long pipeline went green.
- `get --url URL` prints `{"url", "state": "open"|"merged"|"closed", "draft", "head", "source", "destination"}`. It
  refuses a URL that isn't one of the repository's PRs. `head` may be abbreviated, to 7 characters at least.
  `followup run` reads an `--after` pull request of another repository through it alone, with
  `FLOW_FORGE_REPOSITORY` set to the repository its address names (the first two parts of its path) and the same
  token, so that repository must be one the token can read.
- `ready --url URL` marks a draft ready and prints `{"url", "draft": false}`. `lead-accept` calls it, before the queue
  may take the candidate, when the delivery's `authority` grants `readyPullRequests`, retrying a transient failure for
  up to 120 seconds. A refusal, or a transient failure past those 120 seconds, leaves the hand-off pending.
- `retarget --url URL --destination D` moves an open PR to the base `D` and prints `{"url", "destination"}`. It
  refuses a PR that is not open, and leaves one already on `D` as it is. `lead-sync --to-integration` calls it for each
  open story, retrying a transient failure for up to 120 seconds. A repository's own forge command need not answer it: where it doesn't, the move names the PR and the base
  to move it to, and goes on.
- `merge --url URL --strategy merge|squash [--head SHA]` merges the PR through the forge and prints `{"url", "state":
  "merged"}`, refusing a PR whose head moved from `--head`. It prints merged only once the PR reads merged: after the
  forge's answer it reads the PR every 5 seconds for at most `FLOW_FORGE_MERGE_WAIT_SECONDS` (120 by default),
  following a Bitbucket merge answered 202 through the merge task its `Location` names first. A PR still open at that
  bound exits 75, saying the forge accepted the merge and hasn't finished it; one that reads declined or closed, or a
  merge task that reads failed, exits 1 with the reason. A PR already merged with its head at `--head` prints merged
  without merging again, so a merge step tried again after exit 75 finds the merge done; without `--head`, a PR that
  reads merged prints merged, its head unchecked. One merged at another head is refused.
- `merge --source BRANCH --head SHA --strategy merge|squash [--destination D]` merges the branch's one open PR, at
  exactly `--head`. It refuses a branch with no open PR or with more than one, and a PR whose head isn't `--head`. With
  `--destination`, it also refuses a PR that doesn't target `D`, naming the base it does target. A branch with no open
  PR but one merged at `--head` (and targeting `D`, with `--destination`) prints merged without merging again. `--destination` is
  optional, but a binding that serves several bases should pass it as `{base}`, or a PR retargeted in the forge merges
  into another base. A binding's `merge` step, which knows the branch and the checked head but not the PR, calls it
  directly: `["python3", "-B", ".agent-skills/current/skills/run-delivery/adapters/forge_bitbucket.py", "merge",
  "--source", "{branch}", "--head", "{expectedHead}", "--strategy", "merge", "--destination", "{base}"]`, with `FLOW_FORGE_REPOSITORY` and
  `FLOW_FORGE_TOKEN_ENV` in the binding's `environment`. A repository that merges through its forge needs no merge
  script of its own.
- `candidate --key KEY [--prefix P]` prints `{"branch", "head"}` for the branch named `P` + `KEY` (`P` is `feature/`
  unless given) and its tip, a full commit hash, read from the forge. It refuses when no branch has that name, and when
  several answer to it, differing only in case. A binding's `candidate` step can call it directly, so a repository
  whose story branches follow the convention needs no candidate script of its own:
  `["python3", "-B", ".agent-skills/current/skills/run-delivery/adapters/forge_bitbucket.py", "candidate", "--key",
  "{candidate}"]`.

`FLOW_FORGE_REPOSITORY` and `FLOW_FORGE_TOKEN_ENV` carry the `forge` settings. Both shipped adapters answer every
command.

An adapter exits 0 with its JSON, 1 with a message on stderr, or 75 (`EX_TEMPFAIL`) when the failure is transient: a
timeout, a connection error, an HTTP 5xx or 429, a 403 the forge marks as a rate limit, or a call the forge budget held
past its wait (below). Any other 4xx, and anything else, is exit 1. A `forge.argv` adapter of
your own should do the same. Among run-delivery's commands a PR-review wait retries exit 75: `find` and `reviews` in
`pr-review --wait`, and `find`, `get` and `reviews` in `pr-review-current --wait`, from 5 seconds doubling to at most
60, until the wait's deadline, where the refusal carries the last transient message. `lead-accept`'s `ready` and
`lead-sync --to-integration`'s `retarget`, writes that are safe to repeat, are retried the same way for at most 120
seconds, and so is each `get` of `followup run`. run-delivery never retries `open` or `merge`, except that `followup
run`, after a `merge` that exited 75, reads the pull request again: one that reads merged is done, and one still open
is waited on and merged again at its head, which an adapter answers without merging twice. `pr-review-current` exits 75 for a
last call that failed transiently, with or without `--wait`, and 4 when its wait ended before every required review
arrived or with the pipeline still pending, so the merge queue can tell either from a refusal, which exits 2. Every call without `--wait`, and every
other command, refuse at once. The merge queue tries the binding's `candidate`, `ready`,
`reviewGate` and `merge` steps again on exit 75 the same way, for the binding's `forgeRetrySeconds` (300 by default),
then puts the candidate back to the queue as `forge_unavailable` and leaves the base alone. So a `reviewGate`'s `timeoutSeconds` must exceed `review.pr`'s `waitSeconds` by at least 120,
so that the last backoff and one adapter call fit inside it. With `forge.mergeNeedsReady` set, `doctor` reports a delivery without the `readyPullRequests` grant, and
`lead-init` refuses it.

### The forge rate budget

Every process on a machine that calls a forge with one account shares one rate budget, kept by orchestrate-work's
`forge_budget.py` in the machine directory under `forge/`: one `forge-budget/1` file per account, mode 0600, keyed by
the forge's web host and the SHA-256 of the token, cut to 24 characters, so no token is written. Both shipped adapters
and the delivery views' forge snapshots take it. Each call waits for admission, and its answer is reported: the forge's
`x-ratelimit-*` numbers where it sends them, and a rate-limit answer, which backs off every process on the account
until the forge's `Retry-After` or reset, else for 60 seconds, doubling inside a backoff to at most 900. Calls go by
class, highest first: `merge` (`merge`, `ready`, `retarget`, `candidate`, `open` and `get`), `review` (`reviews` and
`find`) and `snapshot`. Under pressure a snapshot waits while a quarter of the forge's limit is left and a review while
a tenth is, so a merge goes first; waiting callers go by class, then by arrival.

- `FLOW_FORGE_WAIT_SECONDS` (60 by default) bounds an adapter's wait for admission; held past it, the adapter exits 75
  naming the account and when the budget opens, so a wait or the merge queue tries it again as any transient failure.
- `FLOW_FORGE_PRIORITY` names a class other than the subcommand's. `pr-review-current` passes `merge`, since a merge
  waits on it, and so does `followup run` for its gates and its merges.
- An adapter of your own (`forge.argv`) takes the budget by importing `forge_budget.py` and calling
  `Budget(host, token).acquire(class, deadline)` before each call and `report(status=..., headers=...)` after it, or
  `report(limited=True)` when it can tell only that the forge rate-limited it.
- For a forge that publishes no limit, `python3 -B .agent-skills/current/skills/orchestrate-work/scripts/forge_budget.py
  budget --host H --token-env NAME --calls N --window-seconds S` sets one for the account, and `--clear` removes it;
  `forge_budget.py status` shows every account's calls in the last hour, limit, set budget and backoff, and `doctor`'s
  forge-budget row shows the configured adapter's.

A budget it can't use, such as an unwritable machine directory, is said once, and the call goes ahead.

Beside the budget, `forge/cache/` keeps the delivery views' forge snapshot answers for their `--cache-seconds` (60 by
default, at most 600), per account and address, so the deliveries on one repository share each listing page within
that age at the cost of one call. The adapters' own calls are never served from it.

### A PR reviewer's gate

A reviewer in `review.pr.reviewers` may take `gate`, checked only on its current review; an absent optional reviewer's
gate is checked nowhere. Without `gate`, the review only has to be current, as before.

- `"verdict"` is met when the review's verdict says approve. The verdict is the body's first line matching
  `^\*\*Verdict:\*\*\s*(.+)$`; later lines are ignored. It says approve when its first word, lowercased and stripped of
  punctuation, is `approve` or `approved`: `Approve`, `Approved.` and `APPROVE` do, `Not approved` and `Request changes`
  don't. A review with no such line is unmet, saying the line is missing.
- `"approval"` needs the reviewer's `account`, and is met when one of the PR's approvals has that `account`, or any one
  of the reviewer's listed accounts. Display
  names are never compared. For it, `reviews` also prints `"approvals": [{account, name, at, commit?}]`: the GitHub
  adapter's are each account's latest deciding review (approved, changes requested or dismissed) when it approved,
  each with the `commit` it was given at, and the Bitbucket
  adapter's are the PR's participants with `approved`, with no `commit`. An approval that names a `commit` counts only
  when that commit is the head. **On Bitbucket an approval is only as fresh as the forge makes it:** Bitbucket ties no
  approval to a commit, so an approval given at an earlier head still counts after a new push. An adapter that prints no
  `approvals` member is refused for an approval gate without `report`, naming the member; an empty list is not refused, and the gate is
  unmet.

With `report` (Bitbucket's Code Insights reports, in the adopting guide), the verdict is the report's data item titled
`Verdict`, in any case, when it has one, and wins over the body's line; an `"approval"` gate then reads the report's
result and verdict instead of the PR's approvals, since a report is tied to its commit.

`pr-review` prints each gate beside its review, met or unmet, with why. With a gate unmet, `handoff`, `lead-accept` and
the `pr-review-current` reviewGate refuse, naming the reviewer and what it needs: fix and push, so the reviewer runs
again. The record keeps each gate as `{kind, met, why}`.

## The supervisor

`lead-init` starts `lead-run`, the delivery's supervisor: one detached process per record, in a session of its own,
started with SIGINT, SIGHUP and SIGQUIT at their defaults. It holds the flow log's `<delivery>.supervisor.lock`, which
records its pid, its start time, its children and the live view's address. Its first line of output is that address,
and every lead command repeats it. It keeps the merge queue's `serve` and the live view running, and every
`supervisor.passSeconds` it runs one pass:

1. the reconcile sweep, as `lead-reconcile` runs it;
2. what `lead-cleanup` does, for each merged story whose lane has moved off it;
3. the post-merge tier: once the delivery has merged anything, and unless the base declares the `focused` posture,
   the binding's `fullHealth` at the base head when no run at that head has happened, or the lead asked for a rerun,
   in a fresh checkout of the head, under the binding's `fullHealthTimeoutSeconds` (`checkTimeoutSeconds` when
   absent; `checkTimeoutCeiling` doesn't bound it). Its result goes to the full-health log, and the journal gets
   `base.verified` on a pass, `base.broken` on a failure, or `base.repaired` on the first pass after a failed run,
   each naming the merge the run follows. A `base.broken` stops the queue until a `base.repaired`, and a pass repairs
   only a break `fullHealth` found. The run is `full-health-run`, in a session of its own that holds the flow log's
   `<delivery>.full-health.lock` while it runs, recording its pid, head and start; the pass starts it and passes
   that follow see it running, so the supervisor keeps passing beside it and the run holds the close until it ends.
   A start that finds the lock held runs nothing, a run that outlives its supervisor is adopted by the next one, and
   `lead-close` or `lead-init --replace` stops it, recording no result. A queue give holds the same lock while it
   hands the queue over, without writing it, so the last run's record stays as it was; it records itself beside it
   in `<delivery>.full-health.give`. Meanwhile a pass says the queue is being handed over and names no run, a stop
   signals nothing and refuses at once, naming the give, and a start runs nothing. A give killed mid-way leaves that
   file, which counts for nothing once its lock is free, and the next run removes it. Under the lock, once no result stands at the
   head, the run claims machine slots (`fullHealth` / `fullHealth`) and records the claim's id in the lock, so a run
   waiting for the machine is the run the passes see; it waits with no cap while the machine is full, and holds the
   claim, not the supervisor, so a supervisor restart neither releases it nor blocks on it. `lead-run --once` waits for the run it
   starts;
4. `finish.met`, once for each finish line whose covered criteria have every covered proof done;
5. the binding's `state` publishers; then each lane's pushed branch, read into the record's `lane-changes.json`
   (below); then "Needs you", written over the last pass's list in the record's `needs-you.json`; then the binding's
   renderers, so the line map shows this pass's list;
6. a copy of the record and the flow log into `latest` at the archive location, under the state lock, never over a copy
   whose last journal entry is later, and never while the hub publishes a closed member's page from it;
7. the close-out, when the close condition holds. When the only thing holding it is a merged story's checkout still there, the pass first runs that cleanup once more and reads the condition again, so a lane that moved off its story during the pass doesn't leave its checkout behind a closed delivery, and a checkout the cleanup can't remove holds the close until a later pass removes it.

The close condition: every planned and queued story merged or removed, every merged story's checkout cleaned up, every
finish line met, every lane idle or done, and no "Needs you" item holding. "Needs you" is derived each pass, and its file is only that pass's view of it,
never read back: a failed `fullHealth` at the
current base head, unless the base declares the `focused` posture, a broken base, a blocked lane or one waiting on the lead, an unresolved `blocker.recorded`, a
child that won't stay up, and the tracker publisher's own items. A child that won't stay up is also journalled, once,
as a `blocker.recorded` naming the child, its log and that log's last line, so a running `lead-wait` wakes on it; while
it flaps its "won't stay up" item stands for that blocker, and the supervisor journals a `blocker.resolved` answering
it once the child has stayed up for a pass. A checkout an interrupted `lead-suite` left under the binding's work folder,
which the merge queue's `serve` refuses to run beside, is removed before `serve` starts and on each pass when its run
has ended, no process works inside it, it is detached and it holds no change; otherwise it is recorded as a blocker
naming it, why it stays and the command that removes it, resolved once it is gone. A live `lead-suite` run's checkout,
which `serve` runs beside, is neither removed nor recorded. `lead-resolve <journal id> --why
TEXT` resolves a blocker; `lead-resolve full-health --why TEXT` asks the next pass to rerun a failed `fullHealth` (under the `focused` posture, once
the base returns to `gate`). The runner's own
blocker clears when its hold does, or with `base.repaired`. Each item says whether it holds the close or is only
shown, where it comes from and what clears it. The line map's Now chapter lists the holding items first. A list
from a supervisor that has stopped, or one more than a pass overdue, is shown as unavailable rather than stale.

A delivery only the operator can move is parked, so the forge and tracker are read slowly while it waits on people.
When no queue row is to take or under way (`queued`, `syncing`, `synced`, `checking`, `checked` or `merging`), no
hand-off waits for the lead's acceptance, no lane is assigned, working, reviewing or handed off, and at least one "Needs
you" item holds the close, every holding item the operator's, the pass writes `parked.json` beside the record
(`parked/1`: `since`, `through`, the journal's last id, and `why`, the holding items' texts) and adds a `parked` item,
holding nothing, to "Needs you"; otherwise it removes the file. While the file stands, `serve` reads the sources every
`state.parkedRefreshSeconds` (1800 when absent, at most 86400; 0 never parks) instead of every `refreshSeconds`. Any
journal entry after `through` other than a `snapshot.stale` or `snapshot.retaken` note unparks the delivery at once:
`serve` reads the sources on the loop that finds it, and the next pass parks it again only if the operator alone can
still move it.

Each pass reads every assigned lane's story branch on the remote, as a diff from its merge base with the delivery
base, and writes `lane-changes.json` beside the record, replaced whole, with spec `delivery-lane-changes/1`. It
refuses nothing: acceptance still decides. It holds `at`, the base head as `base`, and `lanes`, keyed by lane:

- a branch it read: `story`, `branch`, `head`, `base`, `mergeBase`, `readAt`, and `files`, one per changed path,
  each with `holds`, what the lane holds of it by the ownership acceptance uses (`file`, `span`, `shared` for a
  declared shared output, or `none`), and `changes`, one per hunk: `old` and `removed`, its first line and size on
  the merge base's side, `start` and `added` on the branch's side, `name`, the nearest enclosing `def` or `class` in
  Python, `function` or `const NAME =` in JavaScript, or heading in Markdown, and `inside`, whether the lane's ground
  holds it;
- a branch that exists but can't be read: `story`, `branch`, what of `head` and `base` it got, and `unreadable`,
  saying why, with no files.

A story with no pushed branch has no entry. A branch whose head and base are those of the last pass's read is not
read again: the read, with its `readAt`, is kept, and only what the lane holds is judged afresh, so a grant shows on
the next pass. When the record has region claims, `files` also lists the delivery's claimed files at the base, at
most 400, with `more` counting the rest: a file whole-file claims name, with `lines` and its `lanes`, and a file
lanes share by lines, with `lines` and `spans`, each claim's `lane`, `start` and `end` mapped to the base, or its
granted lines with `regrant` when it no longer maps. The line map's files view draws this.

"Needs you" names, from that file, each changed file a lane doesn't hold ("Lane 1 changed `foo.py`, which it doesn't
hold."), each change outside the spans of a file it holds by span, naming its lines at the merge base, as the span
check and a grant read them ("Lane 1 changed lines 40-44 of `foo.py`, outside its span.", or "Lane 1 added 2 lines
before line 40 of `foo.py`, outside its span."), and a branch that can't be read, in place of that lane's items. None of these holds the
close. A declared shared output and a change inside a span raise nothing. An item clears when a pass no longer sees
the change, or once the lead grants the file or the lines.

The close-out runs in order, each step succeeding before the next: `fullHealth`, once per base head, in a fresh
checkout of the base, or skipped under the `focused` posture, which after a merge has already run at that head, so
it starts a run only for a delivery that merged nothing or a head that moved since; a follow-up for each deferred finding, keyed `<story>-<finding id>`; `delivery.closed`, never
waiting for the tracker, which mirrors the record and holds nothing; releasing the lead's leases, archiving the record and fast-forwarding the
operator's checkout if it is clean and on the base; a friction note stub beside the archive; then the supervisor
stops. Each pass writes what it did to the flow log's `<delivery>.supervisor.jsonl`.

The lead's commands keep working while it is down, and the supervisor skips what is already done when it comes
back. `lead-run --resume` stops what an earlier supervisor left running and starts it again; `lead-run --once` runs one
pass in the foreground. A release applied to `.agent-skills/current` while it runs is found at its next pass: it stops
and starts again on that generation by itself. On macOS it holds `caffeinate -i -w <its pid>` while it runs. `lead-close` asks a running supervisor to stop after its pass, and refuses while the lead's
settings have uncommitted changes. `lead-init --no-supervisor`, or `RUN_DELIVERY_SUPERVISOR=off`, starts none.

### The live view's address

The live view keeps one address for the whole delivery, across supervisor restarts:

- **It outlives the supervisor.** The supervisor starts the view in a session of its own, so a stopped or killed
  supervisor, a signal to its whole group included, leaves it serving. The view stays read-only.
- **`live.json` says where it is.** The supervisor writes `live.json` in the record's folder: the view's `port`, its
  `pid`, the resolved path of the `render_state.py` it runs (`renderState`), when it started and its address.
- **A starting supervisor adopts it.** When `live.json`'s pid runs, listens on its recorded port and runs this
  generation's `render_state.py`, the supervisor adopts that view rather than starting another. A view of another
  generation, as after `.agent-skills/current` moved, is stopped by its recorded pid and replaced on the same port. A
  recorded pid that runs but doesn't listen on its port is left alone, and a new view is started and recorded.
- **The port is derived, then recorded.** A new view asks for the port `live.json` records, else the delivery's derived
  port: the first eight bytes of the sha256 of `<main checkout's top-level path>\0<delivery key>`, read as a big-endian
  integer, modulo 10000, plus 20000. The same delivery in the same checkout always asks for the same port.
- **A held port falls back.** When another process holds that port, the view binds a free one, which is recorded, so
  later restarts keep it. The supervisor says so on its output, and the status line names the port it wanted and who
  holds it until a view starts on its own port again.
- **`RUN_DELIVERY_LIVE_PORT=0`** makes a view with no recorded port bind a free one instead of the derived one, for
  tests or a lead who wants that; it is recorded and kept as any other. It takes `0` alone.
- **The close stops it last.** The supervisor's own close-out and `lead-close` each stop the view by its recorded pid,
  after the final render and the archive. `lead-init --replace` stops the replaced delivery's view with its supervisor.
  Nothing stops it by pattern.

### Why the supervisor is down

The supervisor writes `supervisor.json` beside `live.json`: its `pid`, `running` or `stopped`, when (`at`), why, and
the command that restarts it. Each reason is written by what stops it:

- `close`: the supervisor's own close-out, before it stops the view;
- `replaced`: `lead-init --replace`, before it signals the supervisor, so it lands in the archived record;
- `held`: `lead-close`'s stop request, which carries the reason to the supervisor;
- `signal`: any other SIGTERM, SIGINT or SIGHUP the supervisor receives, naming it.

The view reads the file on every page it serves (`render_state.py live --status-file`). While the supervisor runs, the
page shows no banner. Once it is down, the banner says, in a person's words, that updates stopped, when, and for a
reason it knows (`close`, `replaced`, `held`, `upgrade`, `signal`) why; a file still marked `running` for a pid that no
longer runs says updates stopped without warning, as a killed one leaves it. People never restart it by hand, so the
banner names neither `lead-run --resume` nor the pid: it says the lead restarts them, except after a stop for closing.
The lead's own status line, below, keeps the command.

Every lead command's status line names the view's address while the view serves:

- running: `supervisor: running (pid N); live view <address>`;
- down, with the view serving: `supervisor: down (<why>); live view <address>; restart it with ... lead-run --resume`;
- down, with the view gone too: the same line with no address;
- never started, as after `lead-init --no-supervisor`: `supervisor: down (not started); restart it with ...`;
- closed, or a close stopped partway: as before, that line.

## Host hooks

run-delivery declares two hooks in its `hooks.json`. Where the installed generation installs host hooks, the host runs
them through the generation's dispatcher, which hands each the host's payload and reads one verdict back. `hooks` in
`.agents/run-delivery.json` switches each, by its id, to `off`, `warn` or `enforce`; `doctor` refuses any other id or
mode, naming the fix.

| Id | Event | Default | What it does |
| --- | --- | --- | --- |
| `lead.may-stop` | stop | `warn` | Holds a lead's stop while a lane works or a candidate is queued and no `lead-wait` this session can hear listens, naming the delivery and its exact `lead-wait` command, and while a wake of `lead-wait` is unread, naming `lead-wake`. `enforce` holds it; `warn` says the same without holding; `off` says nothing. |
| `delivery.orient` | session start | `enforce` | Tells a session in a delivery its role and next command, on every start: a new, resumed, cleared, compacted or forked session. It only ever allows, so `warn` and `enforce` are alike; `off` says nothing. |

A hook seats a session by its id first: `lane-start` records the session it runs in, from `CLAUDE_CODE_SESSION_ID`
when the host sets it, as its story's lane in the record's `sessions.json`, and `lead-init`, `lead-run --resume` and
`lead-wait` record the lead's.
A session the record holds as the lead stays the lead when `lane-start` runs in it, since the lead never works a lane.
A payload's `session_id` that file holds seats the session by the recorded role,
whatever folder its last command ran in, so a lane that ran a command from the lead's checkout is still a lane and is
never told to start `lead-wait`. An unknown id, or a payload with none, is seated by its working folder as below.

A session's role comes from the payload's working folder, never the hook's own: the folder's checkout is the deepest
one holding it, after resolving symlinks. A story's checkout of an open delivery is that story's lane, matched first,
so a lane checkout nested in the lead's is a lane. The checkout holding an open delivery's record is that delivery's
lead. Any other session, and a closed delivery, is neither, and both hooks allow it.

- **When a stop is held.** With one open delivery in the lead's checkout, a lane not idle or done, or a candidate not
  merged, and no live `lead-wait` lease whose listener can tell this session, `lead.may-stop` returns `block` under
  `enforce` and `warn` under `warn`. A live lease can't tell the session when the process that started its listener is
  gone, so the wait runs detached, or when the lease names another session and the payload's `session_id` is known and
  differs; the reason says which, with the listener's pid. A lease with no `parent` or `session` is judged by its pid
  and age alone. A wake in the wake log that `lead-wake` hasn't shown holds the stop too, whether or not anything still
  needs a listener: the reason counts the unread wakes, names the latest and what woke it, and names `lead-wake`, which
  reads them all at once. When
  two or more open deliveries share the checkout, which one the session leads can't be told, so it returns `warn`
  even under `enforce`, naming each delivery without a listener: lead each from its own checkout. A session seated as
  the lead by its folder alone while `sessions.json` records another session as the lead is doubted: it may be a lead
  restarted under a new id, or a lane working in the lead's checkout. It gets `warn`, not `block`, saying it isn't the
  recorded lead and naming both roles' commands: the `lead-wait` that makes it the recorded lead, and the
  `lane-start` a lane runs. A payload with no id, or a record naming no lead, is seated as before. The host holds a
  stop at most once in a row: the next stop, which the host marks as following a hold, is a warn.
- **What a hold records.** A hold or warn that doesn't follow another appends one `hook.held` entry to each named
  delivery's journal, naming the hook, its verdict and what needed the listener. `hook.held` never wakes a `wait`.
- **What orientation says.** Structured fields only, cut at 4,000 characters. For a lead: the delivery key, its stage
  (`starting`, `delivering` or `finishing`), how many items "Needs you" holds, and the exact `lead-wait` command when
  a listener is needed and none listens. For a lane: the delivery key, the story key, the lane brief's path, and the
  next lane command. It never repeats journal, hand-off or tracker text.
- **What doctor reports.** Besides refusing a bad `hooks`, it reports as `warn`, without refusing, a host settings file
  that lacks an entry the receipt records, and a `python3` on `PATH` below 3.11, which the installed command runs.

### Which `lead-wait` a host uses

The lead commands print the one-shot `lead-wait`, which every host can use. `--follow` keeps one process across wakes
and helps only where the host passes a running command's lines to its session. It is refused on a host that sets
`CLAUDECODE` or `CLAUDE_CODE_SESSION_ID`, since nothing there tells the command how it was started.

```text example
On Claude Code, use the one-shot form: run the printed lead-wait as a background Bash command, read its wake with
lead-wake, then start the lead-wait that names. A background Bash command reports only its end. Monitor passes each line
on, but ends its command after at most 30 minutes.
```

### The repository's git hooks

These are not the host hooks above. run-delivery's own commits run none of the repository's git hooks: `lead-plan
change` and `lead-plan approval`, which commit the delivery file and the plan, and `lead-sync --merge`, which merges
the default branch and commits the prepared merge, `lead-sync --to-integration`, which commits the delivery file
and the binding on the new integration base, and `base-merge --finish`, which commits a lane's authorized base merge
once the merge check passes, on text the lane resolved by hand that its `gate` guards check instead. Each runs git with `core.hooksPath` set to an empty folder,
`run-delivery/empty-hooks` under the git common directory, as the merge queue does under `hooks: "bypass"`, and does so
whatever the binding's `hooks` says. Every hook is skipped, `pre-commit`, `commit-msg` and a secret scanner's included,
not only a formatter: the tool wrote the files it commits, and a merge brings in commits that already passed their
authors' hooks. The setting is passed on the command line and never written to the repository's shared configuration.
A commit the lead makes with plain git still runs every hook, and so does the operator checkout's fast-forward at
close. So does a lane's own commit, other than `base-merge --finish`, unless `format.laneHooks` is `bypass`: then `lane-start` turns on git's
`extensions.worktreeConfig` and sets `core.hooksPath` to the same empty folder in the lane worktree's own
configuration, and says so, so that worktree's plain-git commits run no hook while the main checkout and every other
worktree keep theirs. It does this on every run, so a lane checkout made before the setting gets it on its next
`lane-start`, and run again once the setting goes, `lane-start` removes it. The bypass skips every hook on a lane's
commits, a secret scanner's included, which `doctor` warns of; a delivery formats through `format` and its guard
instead ("Formatting" below).

### Formatting

A repository formats through the delivery, so no checkout needs a git hook installed for a candidate to arrive
formatted. Its formatter's check is an ordinary binding check, listed in `selection.guards`, so it runs wherever guards
run: first at `gate`, at `lead-push`, and in every queue selection, which is why `format` needs `selection.lead`. The
check covers the whole tree, scoped by the formatter's own ignore file: a check over changed files would need the base,
and could neither run at `gate` nor have its record reused. `format` in `.agents/run-delivery.json` says which check is
formatting and how to fix it:

- `format [<key>]` runs `fix` in the current checkout over its changed files and prints each file it changed. It stages
  and commits nothing. `{files}` is every file that differs from the merge base with the delivery's base, committed or
  not, and every untracked file git doesn't ignore. It never passes a deleted file, a symlink, a submodule, the
  installed release, the work and record folders, the delivery files, the plan with its lane brief, notes and review
  record (`<plan stem>.review.json`, whose `planSha256` digests the plan), or anything `exclude` matches. With no file
  left, the fix doesn't run; a long list is passed in several runs. Where the fix program doesn't resolve, as in a
  checkout no prepare step ran in, it says so, names the binding's prepare step and changes nothing.
- When the format check is the one that failed, `gate`, `handoff`, `lead-accept` and `lead-push` say the head isn't
  formatted and name the fix: `format <key>`, then a commit and `gate <key>` again. A stopped candidate's "Needs you"
  line says the same, and a lane whose story stopped on it gets that as its next command. Another guard's failure never
  reads as formatting, and a gate run with the guards skipped is shown as a skip, with its reason.
- The lane brief names `format <key>` in its gate step.
- `exclude` and `ignoreFile` take gitignore-style patterns: a trailing `/` is a folder, a pattern with a `/` is
  anchored at the root, and one without matches any part of a path.
- `doctor` reports the `format` row as wrong when `check` names no binding check or one that isn't a guard, when
  `selection.lead` is off, when the check uses a placeholder other than `{treeSha}` and `{workRoot}`, which a run at a
  commit can't fill, or when `fix`'s program doesn't resolve (an untracked relative program counts as one the prepare
  steps make). It warns for each tracked path the tool writes or digests that `ignoreFile` leaves unexcluded, or names
  them all when there is no `ignoreFile`, and warns of `laneHooks: "bypass"`. With `--run-gates` it runs the format check
  on the base too: an unformatted base would stop every candidate, so format it once, or narrow the check, first.

## The delivery posture

`.agents/delivery-posture.json`, read from the tip of the delivery's own `<remote>/<base>` and nowhere else, decides
whether the post-merge tier and the close-out run `fullHealth`. It lives outside this file and the binding because a branch or a lead's
checkout mustn't be able to change it, and because `"harness": "ignore"` must still reach it:

```json
{
  "schemaVersion": "delivery-posture/1",
  "posture": "focused",
  "reason": "The gate is still being optimized."
}
```

`schemaVersion`, `posture` (`gate` or `focused`) and a non-blank `reason` are required for either posture, and any other
member is ignored. `full_health_step`, "Needs you" and `lead-close` each read it fresh, with a fetch bounded at 15 seconds;
offline, the last fetched tip decides.

| What the base holds | Posture | Code |
| --- | --- | --- |
| A valid `focused` declaration | `focused` | none |
| A valid `gate` declaration | `gate` | none |
| No file at the tip | `gate` | `posture_undeclared` |
| Not valid UTF-8 JSON, JSON nesting arrays or objects more than 64 levels deep (the top-level object being 1), an object failing the shape above, or an unknown `posture` | `gate` | `posture_malformed` |
| A symlink, tree or submodule at that path, or a blob over 64 KiB | `gate` | `posture_malformed` |
| The base ref can't be resolved or read, or `git` fails or times out | `gate` | `posture_unreadable` |

Under `focused` no run starts and a failed run at that head holds nothing; nothing runs instead. Before it skips, the
close-out reads the suite log: a `lead-suite` run whose commit is the head, or whose commit's tree is the head's tree,
is recorded as the head's result, `{head, result, source: "lead-suite", commit, log}`, whatever its result, and no skip
is recorded; under `focused` a failed one holds nothing. Otherwise the skip goes in the
full-health log with no `result`. The first skip journals one `fullhealth.skipped`, and each later change of posture at close-out
one `posture.changed`. The close-out summary, `delivery.closed`, `closed.json` on both close paths and the plan chapter's `closeOut` say
the run was skipped, naming the source and a reason made of this delivery's facts: "the base declares the focused
posture on <source> at <tip>; no full run at <head>". The declaration's own `reason` is never copied into the skip, its
`fullhealth.skipped` or `closed.json`; only `posture.changed`, which reports the declaration, carries it. A later `gate` starts a real run, even at the same head, unless a
`lead-suite` result was recorded there, which is that head's result, and a result clears `closeOut`. Under `gate` nothing changes, and `posture_malformed` or `posture_unreadable` is named once in
the journal and on each close-out line.

## Tracker updates

How a delivery's tracker updates (the orchestration guide's tracker-update table) and moves get made, by
`tracker.updates`:

- **`publisher`**: the tracker publisher, `tracker_publisher.py` beside `run_delivery.py`, posts them through a tracker adapter. The
  binding names it in `state.publishers`, so it runs whenever the render wrapper runs; `lead-setup` adds it when the
  configuration names an adapter: `{"id": "tracker", "argv": ["python3", "-B",
  ".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py", "--state-dir", "{stateDirectory}"]}`.
- **`manual`**: the lead and the lanes make them by hand, as the commands print them. Without it, `doctor` fails and
  `lead-init` refuses a tracker with an adapter but no tracker publisher, or a tracker the binding reads with none.

A binding whose publisher has a `kind` and no `argv` runs nothing, and nothing posts the updates it once left for the
lead: the render wrapper refuses it, and `doctor`, `lead-init` and `lead-setup` refuse it naming the fix: replace it
with run-delivery's tracker publisher (`lead-setup` adds it), and export the tracker's token. Any other
`tracker.updates` value is refused the same way.

**From updates posted by hand to the tracker publisher.** A record whose updates an earlier generation left for the
lead to post, and acknowledged with `ack`, has no ledger. The tracker publisher's first run over it writes a final `skip`, "published before the tracker publisher", for every entry at or
below the `journalThrough` its last `ack` left in `published.json`, and posts nothing for them; the entries after it
are posted as usual. Only that first run reads it: each seeding line carries the `through` it read, so a run that
stopped partway finishes with the same value, and a later `ack` covers none of the publisher's entries. A record the
publisher has already written other lines for is never seeded, and a lane or lead command's own lines don't count. A
`published.json` acknowledged before the record's first entry belongs to an earlier record and is ignored, and one that
can't be read stops the run until it is repaired.

**The ledger.** The publisher keeps `tracker-published.jsonl` beside the record, one JSON line per journal id and
outcome: `{"journal", "init", "outcome", "writer", "at", "ticket"?, "action"?, "move"?, "transition"?, "reason"?, "error"?,
"final"?}`. The outcomes are `comment`, `transition` and `create` for an action taken, `skip` for an entry with nothing
to post, `handled` for a move not offered from the ticket's status, `failed` for a permanent rejection, and `held` for a
follow-up's create the tracker refused for good, which is never final. Every entry
gets at least one line; the ledger covers an entry once a command's line names it or the publisher's line for it is
`final`. `init` is the record's init id (below): a ledger left beside a replaced record covers none of the new
record's entries. A lane or lead command that posts or moves for an entry it journals takes the ledger's lock
(`tracker-published.lock`, waiting for it) across its journal write, its tracker call and its line, writes the line
with its own `writer` and the `ticket`, and `"move": "review"` for a review move; when the call fails it writes no line
and the publisher posts it later. A run that finds the lock held exits 0 at once.

**What is posted.** Entries are taken in id order. A transient failure stops the run, and the next retries from there:
a network error, a timeout, a 5xx, 409, 423, 429 or 401, or a 403 that the status read of the epic (or, with no epic or
an unreadable one, of the project) also gets. Any other 4xx writes `failed` and the run goes on; nothing is journalled,
and the failure shows in "Needs you". A follow-up's create is the exception, the one write whose loss loses work: a
create refused so is `held`, with the `error`, the `fields` its refusal named (`[{"id", "name"}]`), the `followup` and
its `type`, and `settings`, a digest of what the create sends: the project, the epic it files under, the follow-up type
and that type's `createFields`. The whole entry waits, and a later one goes on. A run skips a held entry while that
digest is unchanged and files it on the first run after it changes; `tracker-retry --archive` always tries it again.
"Needs you" shows it as the `trackerHeld` item, holding nothing: the field the tracker named and the
`tracker.createFields.<type>.<field id>` key that gives it, or the tracker's refusal when it named none. A comment or
move refused permanently is `failed`, as before. Each comment is cut to the adapter's `commentLimit`, with a pointer to the record.
Where each kind posts, and under what heading, is its `tracker` in the registry of kinds
(`skills/orchestrate-work/references/journal-kinds.json`), which the publisher reads each run and keeps no copy of: a
kind with none gets a `skip` line. An entry is posted in its kind's words, its head and then its line, as the
registry's `journal_words.py` makes them. The close-out journals each deferred finding as a `followup.filed` whose
journal id is marked in the flow log's `<delivery>.tracker-marks.jsonl`
(`{"journal", "followup": {"story", "finding", "title"}}`), written while it holds the ledger's lock. The mark files
one follow-up item, labelled `agent-followup-<story>-<finding id>`; the entry itself posts nothing, as the registry
says, and its follow-up is still filed.

**Moves.** A story's `lane.assigned` waits for its start, a line `{"subject", "lane"?, "at"}` in the flow log's
`<delivery>.lane-starts.jsonl`, at or after the entry. It then gets the start update and the `start` moves, once per
story: never after the ledger holds the story's start or review move, and never when the ticket carries a start
marker from the same delivery under an earlier record. An entry whose story is handed off, merged, reassigned or
removed before it starts gets a `skip` line. `lead-init` journals a `lane.assigned` for each story it seeds on a
lane, its lane's first planned story, after the `story.approved` entries, so the refine moves come before the start.
Each supervisor pass journals one, with `backfilled: true`, for a story running with none: a start recorded for it,
or a stage past planned, and not merged or settled. A story with a review round in flight or a standing hold waits for
a later pass. A backfilled entry's start is any start recorded for its story, at any time, and a hand-off before it
doesn't skip it; a story whose review move is made already is never moved back. With `refine` set, the plan's approval refines each story:
`lead-init` journals a `story.approved` on each planned story, in plan order, after `record.started`, and a story added
later, by `lead-plan change --kind added` or by the registration `lead-brief`, `lead-assign` and the sweep share,
journals one after its `story.added`. Its data is `{title, plan, review?}`, the plan's path and its review record's,
and its update on the story's ticket says the plan holding it was approved for delivery and names both. The publisher
makes the `refine` moves for it; without `refine` nothing journals it. The tooling assumes no move names, statuses or
step count: `refine` names the adopter's own. The `lead` moves are made for their kinds. Each move reads the ticket's
status first: a move whose target status the ticket already has is skipped and reported as made by someone else, and
one the tracker doesn't offer from the current status is `handled`: shown, never retried or journalled. A move's
target is what the tracker lists for it, or else its `targets` entry; with neither, a move not listed is `handled`.

**Markers.** Each comment and move carries a marker the adapter stores on the ticket:
`agent-delivery:<delivery>:<init id>:<journal id>:<action>`, where the init id is the time of the record's first
journal entry, digits and letters only, and the action is `comment` or `transition:<name>`. Before writing, the
publisher reads the ticket's markers, so a run that died between a write and its line never posts it twice.

**Lane commands.** `lane-start <key> --base <base>` begins a story: it checks the base against the binding's, makes
the story's checkout from it, runs the prepare step, sets the lane's focus, and records the story's start in the
`lane-starts` file. It makes no tracker call: the publisher's start move and update follow the record. Run again, it
changes nothing. `open-pr` and `pr-review` make the review move at the moment `reviewWhen` names, through the
publisher's move rules, with ledger lines of journal id 0 (`move: "review"`, the story as `ticket`), since that move
journals nothing; a refused move writes no line, and running the command again, or `handoff`, retries it. `handoff`
posts the hand-off update on the story, under its `candidate.handed` entry, holding the ledger's lock across the
journal write, the post and the line; when the tracker refuses it, the hand-off stands and the publisher posts it
later. With `tracker.updates` manual, the commands print each move and post for the lane to make; with the
publisher, they print none. `lead-setup --review-when` records `reviewWhen`;
it is never inferred from `review.pr`.

**The close never waits on the tracker.** A publisher whose ledger lags the journal is shown in "Needs you" as the
`trackerLag` item, naming the unposted entries and its last error, and it holds nothing; the close-out files its
follow-ups into the record and journals `delivery.closed` without waiting for the publisher. What the ledger didn't
cover when the close archived the record goes into `closed.json` as `tracker`: `{"unposted": [journal ids],
"unfiled": [follow-up ids], "held": [{"followup", "type", "fields": [field ids]}], "error"}`, absent when the tracker had
everything; `held` lists the follow-ups whose create was held, and the close's words name the key each field needs. The same `closed.json` is written at the
archive's top, and the close-out summary and the archived friction note's "What the close-out left to you" list them
with the command that posts them: `tracker-retry --archive PATH`. It runs the publisher over the archived record, its
ledger, its marks and its delivery, with the tracker settings of the checkout it runs in, and needs no lead checkout.
It prints what it posted, what the tracker already had, which it writes to the archive's ledger as found and doesn't
post again, and what still fails, and exits 1 while an entry is unposted. A second run posts nothing. On a shared
record it posts only from the archive of the seat that held delivery.

### A Jira parent shared across repositories

When one epic's children are split by codebase, and each repository runs its own delivery for its own children, scope
the binding's Jira `trackerSnapshot` to this repository's tickets, next to `--canceled-statuses`:

```json
"argv": ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py", "--kind", "jira",
         "--site", "https://example.atlassian.net", "--parent", "{parent}", "--user-env", "JIRA_EMAIL",
         "--token-env", "JIRA_API_TOKEN", "--state-dir", "{stateDirectory}",
         "--scope", "component=Mobile App",
         "--status-state", "Ready for QA=completed", "--status-state", "In QA=completed",
         "--status-state", "Ready for Release=completed", "--status-state", "QA Return=started"]
```

- `--scope` is repeatable, and a child matching any value is in scope. `component=`, `label=` and `prefix=` are its
  kinds. `--state-dir` keeps every story the delivery file lists in scope, whatever the tracker marks it with. Without
  it, a story the tracker files elsewhere is kept only by what the record knows, such as its lane, files or order.
  Lane-less, its ticket's start doesn't move it.
- Another repository's children are `outside`. The sweep never adds them as planned work or follow-ups and never
  reports on them. A copy an earlier sweep added is cleared once, journaled as `work.cleared`. The line map lists
  them in its collapsed "Elsewhere in KEY" fold, and a tracker snapshot without `--scope` empties it. A child with
  no value of a scoped kind stays in scope, flagged.
- `--status-state` reads a named status as a state in place of its Jira category. A delivery's work ends at merge,
  so map post-merge statuses in the In Progress category to `completed`. `next` then counts another repository's
  deployed work as done when it reaches them. Map a status that sends work back to `started`: the sweep reports a
  merged story whose ticket moves to it, "returned after merge".
- `doctor`'s `tracker snapshot scope` row runs the snapshot with `--check`:
  - it is `wrong` for a component, label or mapped status the project doesn't know;
  - it warns for In Progress statuses left unmapped, so a new status gets a decision, and for in-scope children
    with no scoped value;
  - it warns for `--scope` without `--state-dir`.

  Without `--scope` or `--status-state` the row doesn't apply, and the snapshot reads as before.

## The tracker adapter contract (`tracker-adapter/1`)

The command is called with one of these, and prints one JSON object on stdout:

- `status --ticket KEY` prints `{"status", "transitions": [{"name", "to", "offered"}], "commentLimit"}`: the ticket's
  status, and the transitions the tracker lists for it, each with its target status (or null) and whether it is
  offered now. A tracker may list only the moves out of the current status, as Jira does; `commentLimit` counts
  UTF-16 code units.
  `status --project P` prints `{}` when the project can be read.
- `markers --ticket KEY` prints `{"markers": [...]}`, every marker stored on the ticket, its comments' included.
  `markers --project P --marker LABEL` prints `{"items": [{"key"}]}`, the project's items carrying that label.
- `comment --ticket KEY --marker M --body-file F` posts the file as a comment, storing the marker with it.
- `transition --ticket KEY --name NAME --marker M` makes the move, storing the marker with it.
- `create --project P --title T --body-file F --marker LABEL [--parent KEY] [--type TYPE] [--fields-file F]` files an
  item carrying the label, and prints `{"key"}`. `--fields-file` is a JSON object of fields the create sets as given,
  the type's `createFields`; the publisher passes it only when the type has some.
- `fields --project P --type TYPE` prints `{"required": [{"id", "name"}]}`: the fields a create of that type requires
  that have no default and that the adapter doesn't set itself. Doctor's `tracker-fields` row asks it. It is optional:
  an adapter that doesn't answer it leaves that row skipped.

A failure exits non-zero and prints `{"error", "httpStatus"}`, `httpStatus` null when the tracker wasn't reached. A
failed `create` may add `fields`, the fields the tracker's refusal named, as ids or as `{"id", "name"}`; it is optional,
and the contract stays `tracker-adapter/1`. The
shipped Jira adapter, `tracker_jira.py` in the skill's adapters folder, takes `--site`, `--user-env` and `--token-env` before the operation,
as the delivery-views Jira snapshot does; it stores markers as issue properties and on the comment or move itself,
and labels follow-ups, which it finds by JQL within the project. Its `fields` reads the type's create metadata
(`issue/createmeta/{project}/issuetypes`, then the type's), and a refused create names each key of Jira's `errors`,
with its name from that metadata.

The shipped Linear adapter, `tracker_linear.py` beside it, takes `--token-env` (default `LINEAR_API_KEY`) before the
operation, and sends that personal key to Linear's GraphQL API as it is, as the delivery-views Linear snapshot does.
It keeps this contract exactly:

- A status is a workflow state on the ticket's team. `status` lists each state as a transition named for it, `to` the
  same name, `offered` only for a state whose workflow type is the current one's or later (triage, backlog,
  unstarted, started, completed, canceled), and none once the ticket is completed or canceled. So a story moves from
  In Progress to In Review or Done, but a replayed start move never sends a Done ticket back.
- Linear has no per-issue properties, so a marker is carried in the comment body, as a trailing
  `<!-- run-delivery:<marker> -->`. `markers --ticket` reads every page of the ticket's comments.
- A move is the state update, then a short comment carrying its marker, in that order: a failure between the two
  leaves the ticket in its target status with no marker, which the publisher reads as made by someone else.
- `--project` is the team key; `create` labels the item with its marker, reusing a workspace label or the team's own
  of that name and making one otherwise, cuts its title to 255 characters, and ignores `--type`, as Linear has no
  issue types. `--fields-file` sets its keys in the IssueCreateInput, and `fields` names none: Linear's create
  requires nothing of the caller.
- `commentLimit` is 99,000 UTF-16 code units: Linear refuses a body over 100,000, and the rest is the marker's room.
- Linear reports a failure as GraphQL `errors`, at HTTP 200 or otherwise. The adapter maps it whatever the HTTP status:
  `RATELIMITED` to 429, `AUTHENTICATION_ERROR` to 401 and `FORBIDDEN` to 403, in that order when an answer carries
  several, so the publisher classes them as it does Jira's, and any other error to 400, a permanent `failed`. An
  answer carrying `errors`, or a mutation not reporting success, is never success, and `markers --ticket` refuses
  past 50 pages of comments rather than answer in part.

## The messaging channel

`messaging` in `.agents/run-delivery.json`, beside `tracker`, brings the operator the lead's questions, their answers
and the "Needs you" items only the operator clears, in a messaging channel. Without it, questions and answers are
recorded and shown in "Needs you", and nothing is posted. The adoption guide's messaging channel section sets Discord
up.

```jsonc
{
  "messaging": {
    "adapter": "discord",                 // or the argv of a messaging-adapter/1 command
    "conversation": "1234567890",         // where posts go, opaque to the tool: for Discord, the channel's id
    "tokenEnv": "DISCORD_BOT_TOKEN",      // the variable holding the adapter's token; required for discord
    "roster": [{ "sender": "987654321", "label": "Ama" }], // the operators whose replies count, and the name shown
    "pollSeconds": 15,                    // default 15, at least 5
    "quietSeconds": 300,                  // default 300, at least 60
    "sessionOnly": [],                    // question reasons whose answer is given only in the lead's session
    "link": "none",                       // none, or hosted: the home post carries the hosted view's link
    "keepCharacters": 2000                // the most of a reply's text the record keeps
  }
}
```

The supervisor starts the messaging loop as a child, `messaging.py`, when the block names an adapter, and on
a shared record only on the seat holding `delivery`. Every `pollSeconds` it posts what is due. It posts the delivery's
home post first, whenever none is posted. Then, in journal order, each fact whose kind the journal kind registry
marks for messaging, in the registry's words: a question is a post of its own, with its options, and its answer a
reply to it reading "Recorded:". Then the operator's "Needs you" items, as replies to the home post, each amended
to end "Cleared." when it clears. A post longer than the adapter's `postLimit` is cut to it, ending with a pointer to the record, and a
post holding a configured secret's value is never sent. No agent posts to or reads the channel itself: the loop is the
only path.

Then, where the adapter's `describe` says it reads replies, the loop fetches the replies to its home post and its
question posts since its cursor. A reply from a sender outside `roster` is counted and dropped, never recorded, and
wakes nothing. A roster reply is recorded once as `message.received`, with the sender's label and at most
`keepCharacters` of its text, which wakes the lead's `lead-wait`. A reply in a question's thread names that question,
and one whose text is exactly one of its option ids, in any case, is that choice. A message never runs anything: the
lead reads it, then records the operator's answer with `lead-answer <question id> --message <id>`, a decision, or a
reply with `lead-reply`, which the loop posts. The loop itself replies at most once to a message, recording the reply
before it posts it:

- a message holding a configured secret's value is recorded with its text withheld, and the sender is asked to
  revoke the secret;
- a reply to a question whose reason `sessionOnly` lists is told the answer is given in the lead's session, and
  `lead-answer --message` refuses it;
- a message that arrives while the lead has not been listening, no `lead-wait` lease live for `quietSeconds`, is
  told so, once in each such stretch.

`messaging.jsonl`, beside the record and under its own lock, is the loop's ledger: one line per post or change, with
its `messageRef` and outcome, `post`, `amend`, `skip` or `failed`; one per reply fetched, `received` with the journal
id it became, or `dropped`; and the fetch cursor. Failures are classed as the tracker publisher
classes them: a transient one stops the pass, and the next pass retries it; a permanent one is a `failed` line, shown
in "Needs you". A post whose answer was lost is settled by the adapter's `markers`, so it is never posted twice.
On a shared record a post's marker names its journal entry by origin, the same on every seat, and a `delivery`
handover carries the ledger in the giving seat's partition, so the seat taking delivery continues it rather than
starting again. The giving seat's loop posts nothing more once the handover is journalled, and stops.

`doctor`, `lead-setup` and `lead-init` refuse a malformed block, naming the field, and none of them writes it. They
refuse an empty roster when the adapter's `describe` says it reads replies, and accept one when it can't. A missing
token variable is refused on an unshared record and on the seat holding `delivery`, and is a warning on any other
seat, which runs no loop.

## The messaging adapter contract (`messaging-adapter/1`)

A messaging adapter is called the way a tracker adapter is: the configured command, then one of these operations, and
it prints one JSON object on stdout. The contract speaks of a conversation, a post, a reply and a sender, and each
reference it carries is opaque: the tool stores and passes back what the adapter printed, and reads nothing inside it.
Every provider field lives in its adapter.

- `describe` prints `{"postLimit", "fetch"}`: the longest post the adapter sends, in characters, and whether it can
  read replies. An adapter that cannot fetch is outbound-only, and `doctor` says so.
- `post --conversation C --marker M --body-file F [--reply-to REF]` prints `{"messageRef"}`. It posts the file in the
  conversation, storing the marker with the post. With `--reply-to`, the post is a reply to that post, and lands where
  the provider keeps that post's replies.
- `amend --message REF --body-file F` prints `{}`. It replaces the text of one of the adapter's own posts.
- `markers --conversation C [--reply-to REF]` prints `{"markers": [{"marker", "messageRef"}]}`: the markers stored
  with the adapter's own posts, among the replies to that post with `--reply-to`, and at the top of the conversation
  without it. The tool settles a post whose answer it never read by these: a marker listed is a post made.
- `fetch --conversation C --roots REF,... [--after CURSOR]` prints
  `{"messages": [{"messageRef", "senderRef", "replyTo", "text", "at"}], "cursor"}`: the replies to the named posts
  only, each `replyTo` the named post it answers, after the cursor, oldest first, never the adapter's own posts.
  `senderRef` is the sender's identity as the provider gives it, which a configuration's roster names, and `at` the
  time the provider stamped. The `cursor` it prints is taken before its first read, by the provider's own clock where
  it has one and otherwise a little early, so a message posted while `fetch` runs is returned by this fetch or the
  next; the tool's own check of each `messageRef` drops one returned twice. A named root that has no replies yet is not
  a failure.

A failure exits non-zero and prints `{"error", "httpStatus"}`, `httpStatus` null when the provider wasn't reached.
Transient and permanent failures are classed by `httpStatus` as the tracker publisher classes them. A post whose
answer was lost may still have been made, which is why every post carries a marker.

## The in-app check contract

**The spec.** `{spec}` is a JSON file:

```json
{"path", "holds": [re], "fails": [re], "clicks": [css], "evals": [js], "afterEvals": [js], "for": css, "wait": ms, "afterFor": css}
```

The spec alone decides these. The check must ignore the same flags in `{args}`, and `run_delivery.py` refuses them there.

The check must behave as follows:

- Patterns match request URLs without their query strings, and only API (XHR/fetch) requests.
- Held requests stay pending until every eval has run. A matching request that starts after the release isn't held:
  it is listed with `afterRelease: true`.
- Failed requests get an error response the app can read, CORS included.
- Evals return JSON values. A rule passes only on exactly `true`.

**Video (optional).** A spec may carry `"video": DIR` and `"settle": ms`. The check then records the whole run
into DIR, keeps the page on screen for `settle` ms after the last step, and reports the file as `"video"`.
It may also report `"signedIn"`: a video's "before" page may legitimately render nothing, so `app-video`
checks `signedIn` (falling back to `ready`) rather than `ready`.
`app-video` and `lead-evidence` need it; `adapter-test` doesn't check it. ffmpeg stitches the two recordings.

**The report.** The check prints JSON on stdout:

```json
{"ready", "build", "held": [{"regex", "url", "heldAt", "releasedAt", "afterRelease"}],
 "failed": [{"regex", "url", "status", "at"}], "evals": [{"expr", "result", "evalAt"}],
 "afterEvals": [{"expr", "result", "afterAt", "firstResult", "polls"}], "afterForFound", "alertsSeen",
 "pageErrors", "consoleErrors"}
```

- `ready` means the app rendered and is signed in.
- `build` is the `/.flow-build.json` the server served.
- `alertsSeen` lists every `[role=alert]` with text seen during the check: added, made an alert, or changed. It is
  required: a hold check fails without it, or on any entry.
- Each `failed` entry has its time (`at`). A fail check needs every failure to come before the first eval.

**The build.** `run_delivery.py build` writes `<artifact>/.flow-build.json` with `{head, tree}`, and so does a gate that is
the build. It takes a story key, or none for the integration build of the whole delivery, which fills `{key}` with the
delivery's own key. The serve command must serve that file at `/.flow-build.json`.

`run_delivery.py adapter-test` runs a repository's serve and check adapters against a fixture page (the skill's `assets/adapter-fixture/` folder), under
the lease, and fails if they break this contract.


## The checks a diff brings

`check <key> --proposed`, `review-prepare`, the lead's acceptance and an integration merge's proposal name each check a
change brings, with why. Besides the test modules the change edits and the checks `selection.readers` declares, they name
each test module whose code reads what the change touches in a Python file outside the test folders:

- **What changes** is each definition whose source differs, each definition in the same file that uses one of those, and
  each sub-command whose parser or handler changed.
- **What reads it** is code that names the changed file, itself or through a test helper it imports at any depth, and
  that imports a changed definition, refers to it by name, patches it, passes a changed command to the tool's entry
  point, holds a Python program that does, or reads the file's text beside a string that names the change. A docstring, a
  comment or an unrelated string is no reference.
- **The module's own text** must also hold the file's name. A module that reaches the file only through a helper and
  never names it isn't proposed.

Each reason carries the kind of reference and its line:

```text
tests.test_one: patches forge, which the story changes in tools/app.py (tests/test_one.py line 41)
tests.test_two: runs the "open-pr" command, which the story changes in tools/app.py (tests/test_two.py line 12)
```

A name that more than 25 test modules hold is listed with its count and proposes none of them. A test module that
doesn't parse is read by its text alone, and its reason says so. A module that polices a file without naming what changed
in it, such as one that scans every call, isn't found this way: give it a `selection.readers` entry.

For another language or layout, `selection.callers` in the binding says how a changed file maps to its tests. A changed
file that an entry's `sources` match, Python or not, is read by that entry and not by the rule above. It matches text, so
prose in a test can count. Its reasons name the entry, and the proposal also says what an entry left out:

```text
web.cart.spec: names total, which the story changes in web/cart.ts (web/cart.spec.ts line 4, by selection.callers/0)
web/tax.spec.ts names total, which changes in web/cart.ts, but its check web.tax.spec isn't in the catalogue (selection.callers/0)
```

The orchestration guide's "The check catalogue" gives its members.

## Integration-base updates

`baseMove.provenanceWriter` is a non-empty argv array for the adopting repository's provenance writer.
`lead-sync --merge` runs it in the lead checkout after merging source and applying the default branch's
verified generation. The writer must recompute the listed output digests without adding or removing outputs.

```json
{"baseMove": {"provenanceWriter": ["python3", "-B", "path/to/provenance-writer.py"]}}
```

The delivery's `integrationTarget` names the default branch. The command takes `--archive` and `--metadata`
files whose digests equal that branch's applied receipt. It uses the supported product apply and recovery
lifecycle. Its pending intent is in the repository's common Git metadata at `run-delivery/base-move-<delivery>.json`.
It remains discoverable when a merged binding changes configuration. Keep it through an interrupted publication and run `lead-sync --merge --resume` from the same checkout. The supervisor stays parked until
record reconciliation finishes. `--no-supervisor` also leaves it parked after success. Otherwise the supervisor
restarts on its own, and so does `lead-sync --to-integration`'s. That restart is handed the hosted publishing token
through the same private pipe as `lead-run --resume`, so the hosted page keeps publishing. When the merge rewrote
the binding's `origin` or `repositoryId`, the restart takes the one value held under its `tokenEnv`, which is
what the lead's shell exports. When that variable holds two different values it hands nothing, and the publisher
reads stopped until a `lead-run --resume` from the lead's shell. A variable exported empty is no token. A move that published
nothing can be dropped with `lead-sync --abandon`, which removes the intent and changes neither the record nor
the remote. Before publishing, each merged queue item must be on the prepared base by its `landedSha`, or, for an
item without one, by its head or by its change request the forge's `get` shows merged into the base at that head,
or into the branch a `base.switched` entry says the delivery left.

`lead-sync --to-integration BRANCH --reason TEXT` moves a running delivery from the default branch onto its own
integration base, keeping its key, record, landed stories and review evidence. Run it in the lead checkout, clean and
at the default branch's published tip. It refuses, before writing anything, a delivery that already has an
`integrationTarget`, a branch the binding doesn't serve, the default branch itself, a branch that exists here or on the
remote, a candidate the queue is checking or merging, and a pending base move. Under the supervisor lock, the default
branch's merge slot and the queue lock, it creates BRANCH at that tip, commits the delivery file with `baseBranch` and
`integrationTarget` and the binding with `base.ref` set to BRANCH, puts the lead checkout on BRANCH and publishes it.
The record then reconciles once: `meta.baseHead`, `meta.integration` and one `base.switched` entry with the reason; the
plan log gets a `changed` entry. Last, each open story follows: its PR is retargeted, its lane checkout here records the
new base, and a queued candidate stays queued, for the queue's next sync to bring the new base in. BRANCH starts at the stories' own
base plus that one commit, so their merge bases and deltas are unchanged and their aligned reviews carry. Landed stories
stay on the default branch, which a later `lead-sync --merge` brings in, and the close-out integrates BRANCH as for a
delivery set up on one. Its pending intent shares the base move's path; an interrupted switch resumes with
`lead-sync --to-integration BRANCH --resume`, and one that published nothing is dropped with `lead-sync --abandon`,
which puts the lead checkout back where the switch started and deletes BRANCH here.
