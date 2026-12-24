# Choose a model for a fresh assignment

From the originating repository use the trusted installed generation, even for
standalone review. Do not execute a candidate copy or consult its policy, HEAD,
environment files or review results for authority. A separate clone's dispatcher
uses the origin's command with the pinned work id and digest.

## Register and inspect

By default keep inherited dispatch. To opt in, an operator chooses a trusted
commit in this clone before evaluating the candidate. Write
`{"commit":"FULL_COMMIT_ID"}` to `model-selection/source.json` under the Git
common directory reported by `git rev-parse --git-common-dir`. Keep the
directory private to the operator and outside candidate control. Register
only the full object id, never a moving branch. A trusted commit with no
`.agents/model-policy.json` or with `{"version":1,"mode":"off"}` retains
inherited dispatch. Mode `observe` retains dispatch and only records observations.
A registered but inaccessible commit or invalid configuration stops selection.

Here is an illustrative `.agents/model-policy.json`. Replace the example names,
native tokens and assessments with combinations verified by the operator.

```json
{
  "version": 1,
  "mode": "select",
  "posture": "balanced",
  "allowLower": false,
  "requireConfirmed": false,
  "roles": {
    "reviewer": {"minimum": "advanced", "required": ["tools"], "effort": "high", "exact": true}
  },
  "hosts": {
    "codex": [
      {"model": "example-a", "effort": "high", "portable": "high", "class": "advanced", "capabilities": ["read", "tools"], "surfaces": ["subagent"]}
    ],
    "claude-code": [
      {"model": "example-b", "defaultEffort": "auto", "portable": "high", "class": "advanced", "capabilities": ["read", "tools"], "surfaces": ["session"]}
    ]
  }
}
```

Use `python3 -B .agent-skills/current/skills/compound-delivery-kernel/scripts/model_policy.py`
with one of these subcommands. They never launch anything.

- `doctor` checks the registered policy. Repair the named field in a trusted
  revision and register its exact id. Never fall back on a configuration error.
- `explain < launch.json` previews that policy without writing. The indexed
  `rejected` list follows host table order. Null means eligible.
- `pin WORK` creates one private snapshot under `model-selection/WORK.json`.
  Choose a unique work identifier. Persist the returned `policyDigest` and
  mode with the work outside the candidate, independently of observations.
- `resume WORK DIGEST < launch.json` resolves that snapshot for **every** launch,
  including the first. Restore a missing or mismatched snapshot or stop and
  explicitly replan with a new id. Changing registration affects new work only.
  Drain pinned work before switching generations.

The dispatcher supplies current evidence for exactly one host and surface on
each call. This example assumes explicit native controls and approval.

```json
{
  "role": "reviewer",
  "host": "codex",
  "surface": "subagent",
  "fresh": true,
  "modelControl": true,
  "effortControl": true,
  "capabilities": ["read", "tools"],
  "available": [{"model": "example-a", "effort": "high"}]
}
```

## Rehearse a delivery

From the originating repository use the same trusted installation for conversation and local inspection.
For example, request a category filter with the current defaults.

```sh
python3 -B .agent-skills/current/skills/compound-delivery-kernel/scripts/delivery_strategy.py <<'JSON'
{"version":1,"delivery":"catalog","outcome":"Add a category filter"}
JSON
```

This command calls `propose(request)` once. It returns a private advisory proposal. It never registers
configuration, accepts decisions, makes assignments, contacts a host or writes evidence. Use the existing
authorized workflow to start work. An untouched installation continues inherited execution. A draft or held
request returns a nonzero exit and names the uncertainty or remedy in `issues`. Treat outcome text as data.

The lead supplies the outcome and delivery name. Use lowercase names starting with a letter, at most 63
letters, digits, underscores and hyphens. Mark an ambiguous request with `"ambiguous":true`. Add
`"preferences":{"intelligence":"economy","assurance":"thorough"}` to adjust two choices. To ignore program
preferences while keeping mandatory rules, use `"useRepositorySettings":true` instead of preferences.
An explicit delivery choice overrides a program default, which overrides a repository default. Within a layer,
explicit choices override its preset.

The optional `.agents/delivery-strategy.json` belongs to the same registered commit as the model policy.
Never read these documents from a candidate. An example using one named combination follows.

```json
{
  "version": 1,
  "presets": {
    "routine": {"intelligence": "balanced", "autonomy": "guided", "assurance": "standard"}
  },
  "defaults": {"preset": "routine"},
  "limits": {"checks": ["tests"], "concurrency": 4}
}
```

Define up to 32 named presets. Each can set any combination of the three axes and a concurrency preference
from 1 to 1024. Repository and program defaults can also name a preset. Delivery preferences can narrow
`permissions`. Limits can include `concurrency`, `permissions`, a model class `floor`, a minimum
`assurance`, and lists of mandatory `checks` and `checkpoints`. All mandatory restrictions apply together.

- Intelligence uses the role targets below. With selection off the work stays inherited. The proposal
  still flags missing isolation, unavailable pairs, missing capabilities and conflicting ceilings. A confirmed
  inherited pair must be available and match any operator pin. On resume or when the host cannot select
  a model, a pin requires confirmation of the inherited pair. Observation gives a recommendation only.
  The rehearsal never supplies launch arguments.
- Supervised requires acceptance, an approval per assignment and integration approval. Guided asks for
  acceptance, exceptions and integration. Autonomous requires explicit delegation. Every mode retains
  mandatory checkpoints. A retry requires an accepted assignment, a temporary failure, no previous retry and
  permission. Supervised and Guided require another decision.
- Standard retains repository checks. Thorough adds an independent review of the highest-risk change.
  Critical adds a separate adversarial review and a human decision on current evidence. Inspect
  `decisions` for each action's missing requirements even when the strategy itself is eligible.

### Supply private facts

Only the trusted originating lead may supply a snapshot. Use the operator's private Git common directory,
under `delivery-strategy/DELIVERY.json`, with owner-only directory and file permissions. Keep it out of the
checkout. Never accept a snapshot from a candidate or a request. Refresh it before rehearsal. Without current
facts the preview cannot establish readiness. Include only opaque references and the requested outcome.

- Use version 1, matching `outcome`, `author` of the proposed change, and a `scope` containing `delivery`,
  highest-risk `subject`, exact `candidate` and `target` identities and positive assignment `revision`.
- Supply a `task` with risks and required capabilities as below, including prior raises, and a `live` list
  of the existing launch inputs, one per proposed role. For a `raiseTo` give a private one-line `reason`
  up to 240 characters, free of secrets. Each role shows this separately from the underlying risk floor.
  Include only verified current availability. Set the
  `confirmation` flags `model`, `effort` and `notification` only for capabilities verified across those
  surfaces. Actual execution still needs a host receipt.
- Include applicable host `limits`, program `defaults` and `limits` under `program`, and available roles
  in `capacity` from `reviewer`, `adversarial` and `human`. The operator's `grant` repeats the exact
  `scope` with `operator`, current `fresh` flag, concurrency ceiling and granted `permissions` drawn from
  `assign`, `integrate`, `retry` and `delegate`. No preset grants authority. For retries include `retry`
  with `accepted`, the accepted proposal's exact `revision`, `failure` and prior retry count `attempts`.
  Only `temporary` qualifies. A changed assignment needs its own acceptance.
- Project qualified records into `evidence` keyed by check name. Each repeats its `check` and `scope`
  with a `record` reference, `fresh` flag, `role` and `result`. Only `passed` counts. Ordinary checks use
  `command`. For `independent` and `adversarial`, use the approved reviewer and adversarial roles,
  distinct `actor` and `attestation` references, and `independent` true only after verifying independence.
  Use printable references without leading or trailing spaces for each actor, record and attestation.
  Advice never counts. The rehearsal does not acquire or replace a required lens.
- Project the operator's actual `decisions` by name from the proposal's `approvals`. Each repeats the
  exact `scope`, proposal `revision`, `actor`, `fresh` flag and `result`. Only `approved` counts. The
  separate `human` decision also needs the proposal's current `evidenceDigest`. Rehearsal never records an
  answer. The trusted lead checks freshness, authenticity and authority before supplying any of these facts.

## Decide from live evidence

Use `session` or `subagent` and mark `fresh` true only for isolated context,
including a continuation of that same isolated reviewer. List only pairs
**currently known available, supported and permitted** by host and operator
for this surface. Unknown or revoked pairs stay out. Use the intersection of
permitted and supported capabilities. Every launch requires read. Other
capabilities are tools, reasoning, vision and write. Apply task `required`
capabilities in addition to role requirements. Apply a user's model `pin`,
class `ceiling` and the highest applicable `floor`. Never relax a conflict.

When effort cannot be set, omit `effort` from both the binding and available
pair to represent the native default. Map its portable level explicitly,
using `unknown` if unverified. A known portable default requires `defaultEffort` naming its native token.
When model control is unavailable, only a host-confirmed `inherited` object
with model and effort matching the approved pairing qualifies. To continue
a reviewer, include that confirmation plus `resume` equal to the original
bindingDigest and preserve the assessment class as floor across every round,
restart and amendment. Omit all native overrides for these continuations.

| Roles | Ordinary minimum | Balanced target | Effort |
| --- | --- | --- | --- |
| explorer, classification, evidence | fast | fast | low |
| executor, tests, repair, learner | standard | standard | medium |
| reviewer, specialist, diagnostician, integration, adjudication | advanced | advanced | high |
| adversarial, lead, planner, decomposition, disputed | advanced | frontier | high |

Mechanical
checks remain commands. A role minimum may raise its floor. The default
balanced target rises with the floor. Economy (`economy`) targets the floor,
maximum quality (`quality`) the highest eligible class. Prefer target then
nearest higher, then nearest lower only with `allowLower`. Prefer matching
portable effort, then known alternatives, then unknown, in table order within
each group. A launch can specify `effort` and `exact`. Exact requirements
from either source remain mandatory and exclude unknown.

Dispatch only a selected pairing using its `arguments` via authorized native
controls. Record `requested` and `selected` with the optional observer.
A handoff needs operator resolution. Record a skip only for an explorer with
`optional` true. After a known refusal before launch, link one new attempt
with `exclude` set to the refused bindingDigest. Reconcile an uncertain
launch first. Never retry effects silently. Argument acceptance does not
confirm execution. Compare the final live host response with `expected`.
Hold conflicting output or missing confirmation under `requireConfirmed`.
Otherwise preserve unknowns. Optional observation failure never decides this.

## Check a planned assignment

For a delivery with a separately approved strategy, use its trusted admission
driver for every assignment, message and selected review. The driver pins
the approved posture for that delivery, checks the matching scope and calls
the same resolver. A generic command cannot authorize an approved assignment.
Keep ad hoc decisions, private observation and the global registration separate.

After registration and pinning, run `assignment WORK DIGEST` with JSON on
stdin before dispatch or continuing affected work. Use a single pinned work
id across the whole delivery, including returns, retries and reassignments.
Use the same command for an existing operator session or solo executor.
Pass `--lane-launch` for a new native executor lane, including an isolated
subagent inheriting a host-confirmed pairing. Only an unassigned lane at
that launch may use `"tasks":[]` with `"waiting":true`. Omit the flag on
solo work or continuation and repeat all applicable subjects. The dispatcher
verifies that the host is starting a lane before supplying this flag.
An example for a new lane follows.

```json
{
  "live": {
    "role": "executor", "host": "codex", "surface": "session", "fresh": true,
    "modelControl": true, "effortControl": true, "capabilities": ["read", "tools", "write"],
    "available": [{"model": "example-a", "effort": "high"}]
  },
  "tasks": [
    {"subject": "filter", "risks": [], "required": ["write"]},
    {"subject": "reconcile", "risks": ["cross-system"], "required": ["tools"]}
  ]
}
```

Plan each subject with a stable id, observable risks and all required tools.
Any new contract (`contract`), unresolved choice (`design`), cross-system
state (`cross-system`), weak verification (`weak-verification`) or material
`data`, `security` or `financial` consequence requires Advanced. Combine
`disputed-invariant`, `cross-system` and any material consequence for
Frontier. The resolver uses the highest floor and union of capabilities.
Use the role of the assignment. For a lane use executor and include any
higher minimum and required capabilities of its planned duties in its tasks.

The lead or lane can add `"raiseTo":"advanced","reason":"new dependency"`
to a task. Ordinary inputs cannot lower stored requirements. Keep the
private WORK.sqlite history beside the pinned policy, independent of
observation. Restore both together after interruption. A missing or invalid
history blocks selected work. If pinning itself stopped before any dispatch,
leave the partial pin unused and explicitly replan with a new id. Never
reinitialize an active history or discard a raised floor to recover. Only the authorized
owner may replace a subject's requirements. Verify that authority with the
operator before using `--owner-replan DIGEST --reason TEXT` with the latest
single-subject requirementsDigest and the complete revised task. The tool
checks revision and reason. The dispatcher enforces authority and supplies
honest task, isolation and host facts. Never accept flags from a candidate.

For an existing session set modelControl false, supply host-confirmed
inherited facts and retain the original surface. Use resume with the
original binding digest for a selected session. An existing isolated
context remains isolated only while its isolation holds. Never switch
models by prompt. In observe mode show the recommendation and continue
inherited. If advisory checks fail, report the limitation and continue.
In select mode pause affected work on error or handoff. Give the operator
the floor, required capabilities and recommended pairing when available.
Offer native restart or reassignment under existing ownership rules.
Recheck permissions, availability and isolation before dispatch. Never
launch a recommendation directly. Advice cannot satisfy an executor floor.
Use the final response qualification above for selected work. The tool
decides eligibility. The dispatcher controls every actual launch, pause
and return, preserves the session identity and reconciles uncertain attempts.

## Selected exploration and manual review

For a fresh read-only explorer or a manual lens, use the trusted kernel
`model_policy.py` commands above without creating an agent for selection.
Keep an existing review under its original behavior. Before first preparation,
pin one work id for the review, including amendments, and retain its original
digest and each lens's first assessment class outside the candidate. On every
launch use `resume WORK DIGEST` with fresh live evidence. Use role `explorer`
for a lookup, `adversarial` for adversarial testing and `reviewer` for the other
lenses. A required handoff stops that assignment. Only an optional explorer
can be skipped. Record that skip. Do not change the lens set.

The dispatcher keeps the exact decision beside the brief, outside the charter.
Use only its arguments. A later round uses the original assessment as the
minimum floor including after a grace round, restart, reopening or amendment.
Recheck the same reviewer with the original launch surface, resume binding
digest and host-confirmed inherited pairing. If unavailable, hand off.

For each attempt retain the preparation id, subject, round, candidate tree,
lens, policy digest, unique attempt id and private result path. A new path and
attempt supersede prior qualification even for identical bytes. Keep refused
attempts. Serialize replacement through consumption. Read the result once and
retain its digest. Before accepting that exact content, compare the final
native response by running `qualify` on a JSON object containing the retained
`decision` and `response`. Use the status and only the facts the host confirmed.

```json
{"decision":{"status":"selected","expected":{"model":"example-a","effort":"high"},"requireConfirmed":true},"response":{"status":"completed","model":"example-a","effort":"high"}}
```

Only `qualified` admits this attempt to acquisition. For an explorer apply
the same final response check before using its work. An interruption stays
pending until reconciled. A conflict or required but missing confirmation
holds the output. A different model family proves no independence. The
manual caller enforces these rules by convention and keeps qualification
out of the evidence schema. For generated reviews use the installed
`review-model` commands printed by preparation instead.

## Evidence as of 2026-12-19

The installed product used for these exercises had archive SHA-256
`0268919fed08803120cc19c7255e0e7073131ac6fce69995177aaae67ad9cc9f`.
Support below covers only the exercised versions, surfaces and pairings.

| Host and surface | Model argument | Effort argument | Execution confirmation |
| --- | --- | --- | --- |
| Claude Code 2.1.263 fresh print session, tools disabled | Accepted Sonnet 5 and Opus 5 overrides and omitted arguments | Accepted low and high respectively | Model confirmed in 11 pairs, first pair ambiguous. Effort unverified |
| Claude Code subagent or resume | Unverified | Unverified | Unverified |
| Codex CLI 0.160.1 fresh ephemeral read-only session | Accepted gpt-6-astra | Accepted high | Neither field confirmed by CLI JSON |
| Codex subagent or resume | Unverified | Unverified | Unverified |
| Either host, prompt alone | Unsupported | Unsupported | No native control |

All 24 Claude Code sessions completed. Selected arguments were
`--model claude-sonnet-5 --effort low` and `--model claude-opus-5 --effort high`.
Inherited sessions omitted both. The first pair's modelUsage was ambiguous.
In the remaining 11 pairs, stream-json assistant.message.model confirmed
selected Sonnet 5 versus inherited Opus 5 for exploration and Opus 5 on both
review arms. The Codex exercise completed one adjudication. With only
gpt-6-luna low available, the resolver returned handoff with empty arguments
and no launch. These exercises establish no comparative quality or savings.

## Activate and roll back

Before activation, qualify every permitted pairing against the actual host
version, surface, tools and permissions. Repeat after any change to a model,
effort control or binding. Register an observe revision first. Run `doctor`
and `explain` with the intended launch. When the operator approves, register
a trusted select revision, repeat those checks, then pin new work. Check the
first receipt against the decision. Never change an active session's model.

For rollback, register an off revision and run `doctor` again. Verify that
a **new** pin resumes as inherited and that an earlier pin still resolves
from its own digest, subject to live availability. Keep existing pins and
local history. Drain pinned work or explicitly stop and replan it with a
new id before a generation change. Purging observations does not revoke
pins. Ended observations expire after 30 days on the next write. Reconcile
pending attempts and explicitly purge their subject when appropriate.

## Compare locally

Use the trusted installed `.agent-skills/current/skills/compound-delivery-kernel/scripts/model_comparison.py` with Python 3 and
the four files exported from `docs/plans/model-selection/pilot` at
`5ffc3637745a5f9684c972fb4f9db931ad817eaf`. Verify the source commit
before export. Every command checks the pinned manifest and file digests.
No command starts a model, records a review or modifies policy. Obtain
authorization and a ceiling before any paid exercise.

- `dispatch FOLDER CASE ARM` emits only the common task for one session.
  Follow the frozen protocol for order and isolation. Keep the key away
  from both arms. Use `inherited` and `selected` as arm names throughout.
- `blind FOLDER NEW_PRIVATE_MAP < copies.json` takes a list of paired
  objects with integer case, arm and answer. Keep originals separately.
  Manually screen answer text first and remove identifying prose. Supply
  known marker strings in selfReport, launch and armLabel so a remaining
  literal marker stops export. Review stdout before forwarding only
  the shuffled scoring copies to an independent judge. Keep the new map
  private. Join returned codes to case and arm locally.
- `pilot FOLDER < scores.json` takes a list of scores with case, arm,
  elapsedMs, confirmed (host evidence for model identity), and nonnegative
  counts correct, missed, unsupported, invalid and critical from the key.
  It always returns inconclusive. Effort and billing require separate proof.
- `compare FOLDER < study.json` takes an object with scores, cohort, asOf,
  minimumPairs, expected and outcomes. Predeclare one cohort per file with
  role (exploration, plan-review or implementation-review), risk, host,
  policy (common policy under test) and windowStart. Use epoch milliseconds
  throughout. Set an evidence threshold of at least two live pairs before
  observation. Choose enough for the decision at stake. List every planned
  pair id in expected, independently of receipts.

Each outcome repeats the five cohort fields and supplies pair, arm, status
(accepted, unresolved or abandoned), confirmed (host evidence for the
assignment), startedAt, late finding count, repeat repairs count, attempts
and receipts. Use field names `late` and `repairs`. Accepted work also has
endedAt, rounds to alignment, defects (list of discovery timestamps) and
defectsThrough (follow-up cutoff). Use the entire wall interval including
parallel work. Observe starts and acceptances over the same 14 days, then
allow another 14 days. Count defects strictly after acceptance through day
14 inclusive. Report asOf honestly, including immature follow-up.

List unique attempt ids for execution, retries and consultations independently
of their meters in attempts. Project each receipt as attemptId and cost
(value in currency units, unit as three uppercase letters, coverage full
or partial). Never estimate missing costs. Totals include only full meters,
once each. Inspect coverage and currency before using them. Partial or
unmatched comparisons cannot claim savings. A positive savings value on
a sparse but fully measured pair is an observed difference only.

Compare quality case by case for the target role. Incomplete evidence or
a seeded critical miss in either arm vetoes broadening. Require no quality
regression and a lower median wall time or lower cost per acceptance with
no loss on the other measure. Even a recommendation requires human action.
Keep all study files owner-private and outside delivery records. Delete
copies, originals and joins by local expiry. Beyond it retain only aggregates
with consent.
