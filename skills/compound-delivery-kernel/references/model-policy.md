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

## Evidence as of 2026-12-19

| Host | Surface | Model control | Effort control | Execution confirmation |
| --- | --- | --- | --- | --- |
| Codex | session | unverified | unverified | unverified |
| Codex | subagent | unverified | unverified | unverified |
| Claude Code | session | unverified | unverified | unverified |
| Claude Code | subagent | unverified | unverified | unverified |

The resolver fixtures exercise supported and unsupported input combinations.
They establish no live host capability. Require an actual exercise on the
same surface before asserting support. Recheck after binding or host changes.
