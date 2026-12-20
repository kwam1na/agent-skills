# Choosing a model for delegated work

Selection is opt-in. Start with the installed kernel's
[policy guide](../skills/compound-delivery-kernel/references/model-policy.md)
for registration, activation, host limits and rollback. Use the installed
kernel's `model_observation.py inspect SUBJECT` for attempt receipts.
A missing receipt leaves execution unknown.

With delivery views installed, replace PATH below with the rendered Runs
or line-map HTML path from the same checkout.

```sh
python3 -B .agent-skills/current/skills/orchestrate-work/scripts/render_state.py models PATH
```

The private JSON includes consultation outcomes. With the local server
running, append `--live` for a private link. Anyone on this machine holding
the link can use it for 30 minutes or until the server stops. Never share,
log or publish it. Reloading drops access. Expand the assignment on Runs
or in Who's doing what. Compare requested and host-reported model and effort
for substitutions. Check the story's consultations for timeouts, failures
or stale results that return the decision to the lead. Only this clone
contributes evidence. Hosted and archived views omit it.

## Reproduce the comparison

Use a trusted copy of this repository and an installed product containing
the comparator. The commands below never launch a model. Keep study inputs
outside the repository in an owner-only directory named by `PRIVATE`.

```sh
set -eu
umask 077
commit=5ffc3637745a5f9684c972fb4f9db931ad817eaf
folder=docs/plans/model-selection/pilot
tool=.agent-skills/current/skills/compound-delivery-kernel/scripts/model_comparison.py
git --no-replace-objects show "$commit:$folder/SHA256SUMS" | cmp - "$folder/SHA256SUMS"
python3 -B "$tool" pilot "$folder" < "$PRIVATE/metrics.json"
python3 -B "$tool" compare "$folder" < "$PRIVATE/study.json"
```

The first report requires local adjudicated scores. The second needs a
separate matched study. See the guide for input fields and the
[frozen protocol](plans/model-selection/pilot/protocol.md) for isolation
and scoring. No paid comparisons were authorized. Do not rerun the pilot
using the original allowance. Raw answers, mappings and scores remain private.

Without private data, run the synthetic comparison and rollback rehearsal
from a bootstrapped source checkout.

```sh
.venv/bin/python -B -m unittest tests.test_workflow_observation.ModelComparisonTests
```

The rehearsal installs a verified core archive in a disposable repository,
checks both host projections and compares a complete synthetic cohort with
the installed command. Equal elapsed time and quality with costs of 10 and
7 favor selection. Removing only a consultation meter leaves two of three
selected attempts metered and no savings claim. The exercise checks off,
select and off again. A fresh pin inherits after rollback while the prior
pin resolves its original pairing. An expired completed attempt disappears
on the next write while pending work and the policy pin remain. This uses
simulated host evidence and time, with no inference calls.

## Paired pilot on 2026-12-19

**Inconclusive. Keep the defaults.** Four exploration pairs suggest a
follow-up. Plan review missed an obligation and implementation review added
unsupported findings. No matched live cohort or 14-day follow-up exists.
Live cost, late findings, repeat repairs, defects and rounds remain unknown.
Historical round counts cannot establish cause.

| Role | Arm | Correct | Missed | Unsupported | Invalid closures | Critical misses | Median wall ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Exploration | Inherited | 10 | 1 | 1 | 0 | 0 | 10827.5 |
| Exploration | Selected | 10 | 0 | 0 | 0 | 0 | 3483.5 |
| Plan review | Inherited | 10 | 0 | 14 | 0 | 0 | 26031.5 |
| Plan review | Selected | 9 | 1 | 13 | 0 | 0 | 23199.5 |
| Implementation review | Inherited | 12 | 0 | 2 | 0 | 0 | 15500.5 |
| Implementation review | Selected | 12 | 0 | 7 | 0 | 0 | 17035.0 |

All 12 pairs completed. The judge counted an excluded claim on inherited
case 2 as a miss despite equal correct counts. Selected case 8 conditioned
closure on a given premise. A lower total of unsupported plan findings
hides an increase on an individual case. Inherited ran first on odd cases,
including **all four** seeded critical cases. Order effects remain possible.

The installed linear product came from
`2cd58bfce8b0681e8e6e2c0dff1211e9574bc23d` with archive SHA-256
`0268919fed08803120cc19c7255e0e7073131ac6fce69995177aaae67ad9cc9f`.
Claude Code 2.1.263 Max used fresh sessions with
`--print --safe-mode --restricted --no-session-persistence --disable-slash-commands --strict-mcp-config --tools ""`.
Inherited omitted overrides. The installed balanced policy requested experimental
Fast Sonnet 5 low for exploration and Advanced Opus 5 high for review. Controls
were accepted. Pair 1 reported multiple models in JSON modelUsage. Both
identities remain unknown. Pairs 2–12 used verbose stream JSON on both arms.
Assistant message metadata confirmed Sonnet 5 versus inherited Opus 5 on
exploration pairs 2–4 and Opus 5 on both sides of every review.

One independent Codex CLI 0.160.1 judge scored all 24 shuffled anonymous
answers together with cases and key using `codex exec --ephemeral --ignore-user-config --sandbox read-only --json`.
No tools were used. The requested Advanced gpt-6-astra high override was
accepted. Execution pairing remains unknown. A lower-only gpt-6-luna low
offer produced a handoff with empty arguments and no launch. No effort or
billing confirmation, live resume or subagent qualification follows from
these sessions. The sample is small, models overlap and only one judge scored it.
