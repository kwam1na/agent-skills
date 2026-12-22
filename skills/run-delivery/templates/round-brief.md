# Round brief: {{lens}}, {{key}} round {{round}}

## Binding tuple

- release: `releaseId` `{{releaseId}}`, `profile` `{{profile}}`, `archiveSha256`
  `{{archiveSha256}}`, `metadataSha256` `{{metadataSha256}}`
- graph digest: `{{graph}}` (SHA-256 of workflows/delivery-v1.json in the installed release)
- `subjectRef`: `{{key}}`
- `candidateRef`: `{{candidate}}`
- prepared candidate tree SHA: `{{tree}}`
- round: `{{round}}`
- lens: `{{lens}}`

Opaque references are reproduced exactly and are never parsed or abbreviated.

## Round and bound

{{bound_text}}

## Round kind and scope

{{kind}}

## Fewest-rounds mandate

Every reviewer, in plan review and delivery review alike, optimizes for the lowest number of rounds. A finding the
lens can raise now is raised now. Beside those rules, the mandate asks for a conscious effort to find everything the
lens can in this round.

Every finding the lens can raise against lines unchanged since its own most recent result-carrying round was expected
in that round. Such a finding raised later is still a finding, judged on its merits, and the lens marks it late in its
own report. The mark is dissent about the lens, not about the candidate.

For bounded delivery review, Round N, the last counted round, is judged exactly as any other. A grace round is judged
under the same mandate. The lens neither aligns because no repair room remains nor blocks to force an escalation.

## Carry-forward entries

{{carry}}

## Candidate reference resolutions

{{resolutions}}

## Charter

```
{{charter}}
```

## Result shape

Return `review-lens-result/1` as one JSON object, and nothing else, as your final message:

```json
{"schemaVersion": "review-lens-result/1", "lensId": "{{lens}}", "subjectRef": "{{key}}", "candidateRef": "{{candidate}}",
 "round": {{round}}, "outcome": "aligned | changes-requested",
 "findings": [{"id": "{{short}}-r{{round}}-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line",
   "failureScenario": "...", "proposedChange": "..."}],
 "evidence": ["..."]}
```

- `outcome`: `aligned` or `changes-requested`. Only `changes-requested` carries open P0 or P1 findings; both carry
  evidence.
- `findings`: every finding, with a unique id starting `{{short}}-r{{round}}-` and one severity, P0 to P3.
{{severities}}
- Words a reader sees (a finding's summary, failure scenario and proposed change, and each resolution): put a name
  from the code (a function, field, flag, command or file name) in backticks, and cite lines in parentheses as
  `(path:line)` or `(path:start-end)`, the path from the repository's root, so a view can set the one as code and link
  the other to the file at the commit.
- `evidence` (strings, required): the reviewed tree SHA `{{tree}}` and the successful start and end identity checks;
  the re-check of every carried finding; the model class you ran under; the realization basis `host-convention`.
  End `evidence` with the approval conditions: for each finding you raise, whether its proposed change, adopted as
  written, resolves it.
{{later}}

A lens is read-only, files no tracked item itself, and cannot return `failed`.
Its one permitted write, when its prompt asks for it, is its final JSON to `{{result}}` as its last step, before it
replies with the same JSON: an exception to the read-only rule and to touching no checkout but its own.
It stops only processes it started, by the pid it recorded, never by pattern with
`pkill` or `killall`, because it shares the machine with other work.

## Observation binding and selected output

- Your private checkout: `{{checkout}}` (detached at `{{candidate}}`, prepared with the repository's own prepare
  commands, so its tests can run there). Run every command there, never in any other checkout.
- Before reading: verify `git rev-parse HEAD^{tree}` equals `{{tree}}` and `git status --porcelain` is empty. Repeat
  both after the review. If either fails, report that instead of a result.
- Temporary probes (e.g. mutants) are permitted only in this private checkout and must be reverted
  (`git checkout -- .` and removing any file you added) before the ending checks.
- `{{flow}}{{delivery_option}} mutants {{mutants_key}} <name> --mutants <file> --out <path> -- <argv>`, run in your checkout,
  proves that a check kills named mutants without changing your checkout: it applies each one in a copy of its own,
  runs the check there, and writes a record at `<path>`, beside your result, to cite by its path and sha256.
- Run ID: none (the repository declares no run-event command). activityId `review-{{key}}`, attemptId `1`, roundId
  `{{key}}-r{{round}}`, round `{{round}}`, lensId `{{lens}}`. Host: a native subagent; no progress or permission
  signals are exposed to you; record that limitation in evidence.
- Do NOT spawn subagents. Do not push, commit, or touch any checkout other than yours.

## Checks this lens runs

Run the scoped check set below in your checkout, never the repository's full suite: the full suite runs once, outside
the round, at the delivery's tail. Evidence beyond that set names each additional test file, one
path at a time, with what it is evidence for; never widen a run to a directory. Mutation and fault injection stay on
the candidate's changed lines and the code that calls them, and your `evidence` says so.

The machine's ledger is shared by every repository on this machine. `{{flow}}{{delivery_option}} claim [--slots N] [--label L] -- <argv>`,
run in your checkout, is the default way to start a heavy command, such as a module or mutation run: it claims slots,
waits while the machine is full, names the claims ahead of it, and then runs argv under its claim. `{{machine}} status`
shows the machine. `--now --why <reason>` steps off the default and runs at once, and the reason is recorded. Which
runs to start, and when, is your call.

{{checks}}

## In-app evidence so far

{{in_app}}

## Context refs (caller-retained material: ticket contract and plan unit)

{{context}}
