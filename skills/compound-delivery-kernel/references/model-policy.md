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

Only fresh explorers and review lenses participate in this pilot. Mechanical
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
