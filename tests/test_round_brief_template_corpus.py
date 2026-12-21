from __future__ import annotations

import importlib.util
import itertools
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]

SKILL = "skills/obtain-review/SKILL.md"
TEMPLATE = "skills/obtain-review/references/round-brief-template.md"
# run-delivery's filled copy of the same contract, which it renders for each lens.
RUN_DELIVERY_BRIEF = "skills/run-delivery/templates/round-brief.md"

MEMBER_SENTENCE = re.compile(r"its members are (.+?)\.\s")
QUOTED_MEMBER = re.compile(r"`([^`]+)`")
TEMPLATE_MEMBER = re.compile(r"^## (.+)$", re.MULTILINE)
ROUND_STATEMENT = re.compile(
    r"^- `([^`]+)`: (.*?)(?=\n- `|\n\n)", re.MULTILINE | re.DOTALL
)

REQUIRED_SKILL_PHRASES = (
    "The brief is [the round brief template]"
    "(references/round-brief-template.md) filled in, not composed",
    "An executor realizing a lens fills the template's members rather than"
    " composing the brief's shape from this text",
)

SKILL_MEMBER_PHRASES = {
    "Binding tuple": "Obtain the trusted comparison context from the harness",
    "Round and bound": "The brief uses exactly one of these round statements",
    "Round kind and scope": (
        "The brief also states the round kind and its resulting scope"
    ),
    "Fewest-rounds mandate": "The brief carries the mandate",
    "Carry-forward entries": (
        "For a verification round the caller supplies each lens"
    ),
    "Candidate reference resolutions": (
        "The caller also supplies, for each of the two `candidateRef` values"
    ),
    "Charter": (
        "Its `Charter` member contains the selected charter verbatim inside the brief"
    ),
    "Result shape": (
        "`review-lens-result/1`: `outcome`, `findings`, `evidence`"
    ),
    "Observation binding and selected output": (
        "Every selected lens runs in its own clean checkout of the prepared"
        " candidate tree"
    ),    "Checks this lens runs": (
        "The brief's `Checks this lens runs` member carries this rule"
    ),
}

REQUIRED_MEMBERS = tuple(SKILL_MEMBER_PHRASES)
ROUND_STATEMENTS = ("ordinary counted", "grace", "granted", "reopened", "unbounded")

REQUIRED_TEMPLATE_PHRASES = (
    "Fill every member below",
    "`review-lens-result/1`",
    "`lateFindings`",
    "round k of N",
    "round N+1 with declared bound N",
    "reopened round k",
    "unbounded round k",
    "supplied verbatim",
)

MEMBER_BODY_PHRASES = {
    "Binding tuple": (
        "prepared candidate tree SHA",
        "Opaque references are reproduced exactly",
    ),
    "Round and bound": (
        "Use exactly one of these statements",
        "round N+1 with declared bound N",
    ),
    "Round kind and scope": (
        "assessment round",
        "verification round",
    ),
    "Fewest-rounds mandate": (
        "conscious effort to find everything the lens can in this round",
        "Round N, the last counted round",
    ),
    "Carry-forward entries": (
        "every prior round in which this lens was selected",
        "result-less state where the acquisition failed",
        "most recent result-carrying entry",
    ),
    "Candidate reference resolutions": (
        "For each of the two `candidateRef` values the delta spans",
        "matches each pair by exact text",
    ),
    "Charter": (
        "The selected lens's charter, supplied verbatim inside this brief",
    ),
    "Result shape": (
        "reviewed tree SHA and the successful start and end identity checks",
        "When this lens was realized by the host convention",
    ),
    "Observation binding and selected output": (
        "own clean checkout of the prepared candidate tree",
        "Repeat both checks after the review",
    ),    "Checks this lens runs": (
        "never the repository's full suite",
        "scoped sensor commands",
        "test files in scope for this round",
    ),
}


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    marker = f"## {heading}"
    start = text.index(marker) + len(marker)
    end = text.find("\n## ", start)
    return text[start:] if end == -1 else text[start:end]


def _round_statements(text: str, heading: str) -> dict[str, str]:
    return {
        label: " ".join(body.split())
        for label, body in ROUND_STATEMENT.findall(_section(text, heading))
    }


# Every place obtain-review's template and run-delivery's rendered briefs say a thing differently, each with why:
# (section, the template's items, run-delivery's items, the reason). An item is a sentence or a whole fenced block.
# run-delivery's side is what run_delivery.py renders, taken together across every round it renders, so drift in its
# rendering code shows here as well as drift in either template. A sentence added to one side only, a shared one
# removed from either, or a fenced block changed in one, makes the briefs differ where nothing declares it: make the
# other side match, or declare the difference here with its reason.
DIVERGENCES = (
    (
        'Round kind and scope',
        (),
        (
            "Carry no prior entries or candidate resolution pairs.",
            "`<lead commit>` <its subject>, read as `git show <lead commit>`",
            (
                "`<merge>` <the merge's subject>, a merge read as `git show --cc <merge>`, never as the branch it "
                "brought in"
            ),
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject, the lead's "
                "integration changes from `<start>` (<where the start came from>) to `<candidate>`, walked "
                "first-parent: each commit below, and each merge of the target read as `git show --cc`, never as the "
                "branch it brought in."
            ),
            (
                "`verification round`: re-check every carried finding and its approval condition against the delta "
                "from the previous candidate `<prior candidate>` to `<candidate>`, walked first-parent: each commit "
                "below, and each merge of the target read as `git show --cc`, never as a plain range over it; then "
                "review that delta."
            ),
        ),
        "An integration round's scope: the lead's own commits by id, each merge of the target read as `git show --cc`.",
    ),
    (
        'Checks this lens runs',
        (),
        (
            (
                "scoped sensor commands: none named here, and no reader module: the integration candidate's full-suite "
                "run (`lead-suite --at <candidate>`) covers the checks."
            ),
            "test files in scope for this round: those the commits listed under Round kind and scope change.",
        ),
        "An integration round names no checks of its own: the integration candidate's full-suite run covers them.",
    ),
    (
        'Checks this lens runs',
        (),
        (
            "The machine's ledger is shared by every repository on this machine.",
            (
                '`python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery EX-1 claim '
                '[--slots N] [--label L] -- <argv>`, run in your checkout, is the default way to start a heavy '
                'command, such as a module or mutation run: it claims slots, waits while the machine is full, names '
                'the claims ahead of it, and then runs argv under its claim.'
            ),
            '`python3 -B .agent-skills/current/skills/orchestrate-work/scripts/machine.py status` shows the machine.',
            '`--now --why <reason>` steps off the default and runs at once, and the reason is recorded.',
            'Which runs to start, and when, is your call.',
        ),
        "The machine ledger and run-delivery's claim are run-delivery's own; the brief names them for a lens's heavy runs.",
    ),
    (
        'Binding tuple',
        (
            'The trusted comparison context, obtained from the harness and never from a reviewer result:',
        ),
        (),
        (
            'Addressed to the executor who fills the template; run-delivery reads the tuple from the installed '
            'release itself.'
        ),
    ),
    (
        'Binding tuple',
        (
            '`<exact opaque text>`',
            '`<lens identifier>`',
            '`<positive integer>`',
            '`<tree SHA from the preparation receipt>`',
            '`<value>`',
        ),
        (
            '`1`',
            '`2`',
            '`5`',
            '`6`',
            '`<candidate>`',
            '`<graph>` (SHA-256 of workflows/delivery-v1.json in the installed release)',
            '`<tree>`',
            '`EX-1.plan`',
            '`EX-1`',
            '`lens.example`',
        ),
        "The template's placeholders, which run-delivery fills with the round's own values.",
    ),
    (
        'Round and bound',
        (
            'Fill k with `<round>` and N with `<declared bound>` wherever they apply.',
            'Use exactly one of these statements:',
        ),
        (),
        'Instructions to whoever fills the template; run-delivery renders only the statement that applies.',
    ),
    (
        'Round and bound',
        (
            '`ordinary counted`: round k of N, counted against the declared bound;',
        ),
        (
            '`ordinary counted`: round 1 of 4, counted against the declared bound.',
            '`ordinary counted`: round 2 of 4, counted against the declared bound.',
        ),
        'The ordinary counted statement, filled with the round and the bound and ended as a sentence.',
    ),
    (
        'Round and bound',
        (
            '`grace`: round N+1 with declared bound N, outside the count;',
        ),
        (
            '`grace`: round 5 with declared bound 4, outside the count.',
        ),
        'The grace statement, filled with the round and the bound and ended as a sentence.',
    ),
    (
        'Round and bound',
        (
            (
                '`granted`: round k past the grace round with declared bound N, obtained under a grant recorded for '
                'one subject and one delta, outside the count;'
            ),
        ),
        (
            (
                '`granted`: round 6 with declared bound 4, past the grace round, granted by journal entry 7 for the '
                'delta from `<prior candidate>`, outside the count.'
            ),
        ),
        'The granted statement, filled with the round, the bound, the granting entry and the delta, ended as a sentence.',
    ),
    (
        'Round and bound',
        (
            '`unbounded`: unbounded round k, with no bound supplied or invented.',
        ),
        (
            '`unbounded`: unbounded round 1, with no bound supplied or invented.',
            '`unbounded`: unbounded round 2, with no bound supplied or invented.',
        ),
        'The unbounded statement, filled with the round and ended as a sentence.',
    ),
    (
        'Round and bound',
        (
            "`reopened`: reopened round k, preserving that round's number and naming why it reopened; or",
        ),
        (),
        "run-delivery never reopens a round: a prepared round is reduced, or restarted with the lead's say-so.",
    ),
    (
        'Round kind and scope',
        (
            'State exactly one kind and its scope:',
        ),
        (),
        'Instructions to whoever fills the template; run-delivery renders only the kind that applies.',
    ),
    (
        'Round kind and scope',
        (
            'The whole subject is the delivered diff for delivery review or the plan for plan review.',
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject and carry no "
                'prior entries or candidate resolution pairs.'
            ),
        ),
        (
            (
                "`assessment round`: this lens's first result-carrying round; review the whole plan, "
                '`docs/plans/example.md` in your checkout, and carry no prior entries or candidate resolution '
                'pairs.'
            ),
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject, the "
                'delivered diff `git diff <merge base>..<candidate>` in your checkout, and carry no prior entries '
                'or candidate resolution pairs.'
            ),
        ),
        (
            'The assessment statement, naming its subject itself: the plan for a plan review, the delivered diff '
            'otherwise.'
        ),
    ),
    (
        'Round kind and scope',
        (
            (
                '`verification round`: re-check every carried finding and its approval condition against the delta '
                'this lens derives itself from its most recent result-carrying entry and this round, then review '
                'that delta; the executor adds no list.'
            ),
        ),
        (
            (
                '`verification round`: re-check every carried finding and its approval condition against the delta '
                'you derive yourself (`git diff <prior candidate>..<candidate>`), then review that delta.'
            ),
            (
                "`verification round`: re-check every carried finding and its approval condition against the plan's "
                'revision, the delta you derive yourself (`git diff <prior candidate>..<candidate>`), then review '
                'that delta.'
            ),
        ),
        (
            'The verification statement, naming the delta the lens derives as a git diff; run-delivery adds no list '
            'either.'
        ),
    ),
    (
        'Round kind and scope',
        (
            'A grace round is a verification round, and so is a granted round, over its granted delta.',
        ),
        (),
        'run-delivery renders a grace or granted round as a verification round, so it states the result, not the rule.',
    ),
    (
        'Round kind and scope',
        (
            'A reopened round keeps its original kind and scope.',
        ),
        (),
        "run-delivery never reopens a round: a prepared round is reduced, or restarted with the lead's say-so.",
    ),
    (
        'Round kind and scope',
        (
            (
                'The approval conditions add to the carried-finding re-check and the late-finding marking; they '
                'replace neither.'
            ),
        ),
        (),
        (
            "run-delivery's verification round asks for the re-check here and the approval conditions in Result "
            'shape, so neither stands in for the other.'
        ),
    ),
    (
        'Carry-forward entries',
        (
            (
                "A delivery's fixed lens set makes that every prior logical round; another loop requires no "
                'nonexistent entry for a round in which this lens was not selected.'
            ),
            (
                "A replay's active entry replaces its superseded entry here, while the superseded entry remains "
                'retained in delivery history.'
            ),
            'Nothing else, nothing narrower.',
            (
                'Supply one active retained entry from every prior round in which this lens was selected: binding '
                'tuple and result together where the state is `obtained`, and binding tuple with its result-less '
                'state where the acquisition failed.'
            ),
            'These entries are contiguous across the rounds in which this lens was selected.',
        ),
        (),
        'Rules for whoever assembles the entries; run-delivery assembles them from its own round files.',
    ),
    (
        'Carry-forward entries',
        (
            'An assessment round carries none.',
        ),
        (
            'None: this is an assessment round, which carries no prior entries.',
        ),
        'The same rule, stated for the assessment round it renders.',
    ),
    (
        'Carry-forward entries',
        (
            (
                'The lens re-derives its carried set from these entries and derives the delta itself from the '
                "`candidateRef` of its most recent result-carrying entry and this round's, so a round in which its "
                'acquisition failed is spanned rather than skipped.'
            ),
        ),
        (),
        "run-delivery's verification statement has the lens derive the delta itself from the two commits it names.",
    ),
    (
        'Carry-forward entries',
        (
            '`<entry>`',
        ),
        (
            '`{"binding":{"round":1},"state":"obtained","result":{"outcome":"aligned"}}`',
        ),
        "The template's entry placeholder, filled with the prior round's retained entry.",
    ),
    (
        'Carry-forward entries',
        (
            'round 2:',
        ),
        (),
        "The template's second example row; run-delivery lists only rounds that happened.",
    ),
    (
        'Candidate reference resolutions',
        (
            (
                'For each of the two `candidateRef` values the delta spans, a pair of the exact `candidateRef` text '
                "(its `opaque` member) and the revision the adopting repository's instructions declare it resolves "
                'to:'
            ),
            '`<exact opaque text>` resolves to `<revision>`',
        ),
        (
            '`<candidate>` resolves to git commit `<candidate>`',
            '`<prior candidate>` resolves to git commit `<prior candidate>`',
        ),
        "The template's rule and placeholder, filled with the two commits the delta spans.",
    ),
    (
        'Candidate reference resolutions',
        (
            'An assessment round spans no delta and needs no resolution pair.',
        ),
        (
            'None: an assessment round spans no delta and needs no resolution pair.',
        ),
        'The same rule, stated for the assessment round it renders.',
    ),
    (
        'Candidate reference resolutions',
        (
            'The lens matches each pair by exact text, never by parsing.',
        ),
        (),
        "run-delivery's references are commits that resolve to themselves, so there is no opaque text to match.",
    ),
    (
        'Charter',
        (
            'The executor composes nothing about the charter itself.',
            "The selected lens's charter, supplied verbatim inside this brief.",
        ),
        (),
        'Addressed to the executor; run-delivery puts the charter verbatim in the fence below.',
    ),
    (
        'Result shape',
        (
            'Return `review-lens-result/1` with `outcome`, `findings`, `evidence`, and the optional `lateFindings`.',
        ),
        (
            'Return `review-lens-result/1` as one JSON object, and nothing else, as your final message:',
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 1, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r1-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 2, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r2-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 5, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r5-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 6, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r6-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": '
                '"EX-1.plan", "candidateRef": "<candidate>", "round": 1, "outcome": "aligned | changes-requested", '
                '"findings": [{"id": "example-r1-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": '
                '"path:line", "failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": '
                '"EX-1.plan", "candidateRef": "<candidate>", "round": 2, "outcome": "aligned | changes-requested", '
                '"findings": [{"id": "example-r2-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": '
                '"path:line", "failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
        ),
        (
            "run-delivery asks for the result as the lens's only output and shows its exact shape, filled for the "
            'round.'
        ),
    ),
    (
        'Result shape',
        (
            'Only `changes-requested` carries nonempty findings; both carry evidence.',
        ),
        (
            'Only `changes-requested` carries open P0 or P1 findings; both carry evidence.',
        ),
        (
            "The same rule, read for run-delivery's results, which carry deferred P2 and P3 findings beside the "
            'open ones.'
        ),
    ),
    (
        'Result shape',
        (
            "`findings`: only P0 and P1 findings inside the round's scope are actionable.",
        ),
        (
            'P0 and P1 are actionable, and a P0 is never deferred.',
            'P0 and P1 are actionable, and a plan review never defers them.',
            (
                'P2 and P3 are deferrable: file each with `"state": "deferred"` and `"deferredIssue": "<what its '
                'follow-up item must say>"`, and so is that P1, which also lists its id in `lateFindings`.'
            ),
            (
                'P2 and P3 notes belong in `evidence`, never in `findings`: a plan review has no deferral path, so '
                'a result carries no `state` or `deferredIssue` on any finding.'
            ),
            '`findings`: every finding, with a unique id starting `example-r1-` and one severity, P0 to P3.',
            '`findings`: every finding, with a unique id starting `example-r2-` and one severity, P0 to P3.',
            '`findings`: every finding, with a unique id starting `example-r5-` and one severity, P0 to P3.',
            '`findings`: every finding, with a unique id starting `example-r6-` and one severity, P0 to P3.',
        ),
        "run-delivery states its story and plan reviews' severity rules, with finding ids its review-reduce checks.",
    ),
    (
        'Result shape',
        (
            (
                'A late finding the out-of-delta rule keeps out of `findings` is marked late in the deferral that '
                'records it instead.'
            ),
        ),
        (),
        (
            'How a late deferral is recorded, not what the rule is: run-delivery keeps the deferred P1 in `findings` '
            'with `"state": "deferred"` and lists its id in `lateFindings`, as its severities say.'
        ),
    ),
    (
        'Result shape',
        (
            (
                'End `evidence` with the approval conditions: for each finding this result raises, deferrals '
                'included, whether the change that finding proposes, adopted as written, resolves it.'
            ),
            (
                'When this lens was realized by the host convention, also record the realization basis '
                '`host-convention`; otherwise record the harness-supplied basis.'
            ),
            (
                '`evidence`: the reviewed tree SHA and the successful start and end identity checks; the re-check '
                'of every carried finding of this lens, deferrals included, each reported closed, open, raised with '
                'its new severity, withdrawn with its reason, or still deferred; for delivery review, the '
                "deferrable findings, each with what its follow-up item must say, that item's outcome, the "
                "deferral's identifier, and this lens; and the model class the lens ran under."
            ),
        ),
        (
            "A deferred finding doesn't block `aligned`.",
            (
                'End `evidence` with the approval conditions: for each finding you raise, whether its proposed '
                'change, adopted as written, resolves it.'
            ),
            (
                '`evidence` (strings, required): the reviewed tree SHA `<tree>` and the successful start and end '
                'identity checks; the re-check of every carried finding; the model class you ran under; the '
                'realization basis `host-convention`.'
            ),
        ),
        (
            "The same evidence and approval conditions, addressed to the lens; run-delivery's lenses run only by "
            'host convention.'
        ),
    ),
    (
        'Result shape',
        (
            (
                'Approval conditions are report text inside `evidence`; the result shape does not change, and '
                'nothing enforces them.'
            ),
        ),
        (),
        'Explains the approval conditions to whoever reads the template; the lens needs only the rule.',
    ),
    (
        'Result shape',
        (
            'A lens carries none on its assessment round.',
            "`lateFindings`: each names one of this same result's own `findings` that the lens raised late.",
        ),
        (
            (
                "`lateFindings`: ids of this result's own findings you raised late (against lines unchanged since "
                'your previous round); omit when none.'
            ),
            '`lateFindings`: none on an assessment round; omit it.',
        ),
        'The same late-finding rule, rendered for the round.',
    ),
    (
        'Result shape',
        (),
        (
            (
                "Every finding this lens raised in an earlier round that is still open must appear; one closed in an "
                "earlier round may be listed again or left out."
            ),
            (
                "Re-check each finding this lens deferred in an earlier round, and list each one you find fixed as "
                "`closed`, `fixed` or `withdrawn`: only that listing records a deferral as fixed, and one listed as "
                "`deferred` or `open`, or not listed, stays deferred and is filed as a follow-up at close."
            ),
            (
                "A finding this lens deferred in an earlier round is never repeated under `findings`: list it in "
                "`resolvedFindings` under its original id, or leave it out."
            ),
            'A deferral (P2/P3 only) also carries `deferredIssue`.',
            'Every carried finding must appear; a plan review defers none.',
            (
                'One entry for every finding this lens raised in an earlier round and has not closed, `{"id", '
                '"state": "closed|fixed|withdrawn|dropped|open", "resolution": "..."}`.'
            ),
            (
                'One entry per finding, `{"id", "state": "closed|fixed|withdrawn|deferred|open", "resolution": '
                '"..."}`.'
            ),
            '`resolvedFindings`: required.',
        ),
        (
            "run-delivery's own resolvedFindings record, which its review-reduce checks; the template carries "
            'findings forward as entries.'
        ),
    ),
    (
        'Result shape',
        (),
        (
            'Still open for this lens, so each listed in `resolvedFindings` exactly once: none.',
            'Closed in an earlier round, so `resolvedFindings` may leave them out: none.',
            'Deferred in an earlier round, to re-check as above: none.',
            'Closed in an earlier round, so left out of `resolvedFindings`: none.',
            (
                'The reduce ignores one listed again as closed, fixed, withdrawn or dropped, with a warning, and '
                'refuses a result that lists one as open, or that leaves out one still open.'
            ),
        ),
        "run-delivery names the ids its reduce carries, so a lens never has to work them out from the entries.",
    ),
    (
        'Result shape',
        (),
        (
            (
                'Its one permitted write, when its prompt asks for it, is its final JSON to `<result>` as its last '
                'step, before it replies with the same JSON: an exception to the read-only rule and to touching no '
                'checkout but its own.'
            ),
        ),
        "run-delivery's lane waits on its lenses' result files in the foreground, so each lens writes its own.",
    ),
    (
        'Observation binding and selected output',
        (
            'Capture actual review, dissent, clarification and available partial-output bytes before cleanup.',
            'Name a superseded attempt only for an actual replacement.',
            (
                'Permission observations never grant authority; reviewer verdict and acquisition completion remain '
                'distinct.'
            ),
            'Record the host handle and any progress/permission signal limitation; do not parse transcripts.',
            'Return stable artifact/report references or an explicit unavailable reason.',
            (
                'Supply actual run ID, candidate tree from prepared context, activity ID, attempt ID, '
                'roundId/round/lensId, stable event IDs, and selected bounded output paths.'
            ),
            'Use the shared `$execute-work/references/run-observation-contract.md`.',
        ),
        (
            (
                'Host: a native subagent; no progress or permission signals are exposed to you; record that '
                'limitation in evidence.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1.plan`, '
                'attemptId `1`, roundId `EX-1.plan-r1`, round `1`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1.plan`, '
                'attemptId `1`, roundId `EX-1.plan-r2`, round `2`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r1`, round `1`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r2`, round `2`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r5`, round `5`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r6`, round `6`, lensId `lens.example`.'
            ),
        ),
        (
            'Addressed to the executor recording the run; run-delivery records no run events and says so in the Run '
            'ID line.'
        ),
    ),
    (
        'Observation binding and selected output',
        (
            (
                'Run this lens in its own clean checkout of the prepared candidate tree, separate from the executor '
                'and every other lens.'
            ),
        ),
        (
            'Run every command there, never in any other checkout.',
            'Your private checkout:',
            (
                "`<checkout>` (detached at `<candidate>`, prepared with the repository's own prepare commands, so "
                'its tests can run there).'
            ),
        ),
        'The same private checkout, named for the lens.',
    ),
    (
        'Observation binding and selected output',
        (
            (
                'A failed check fails the acquisition; do not return a lens result from a checkout that moved or '
                'stayed dirty.'
            ),
            (
                'Before the lens reads the checkout, verify that its tree SHA equals the prepared candidate tree '
                'SHA and its status is clean.'
            ),
            'Repeat both checks after the review.',
            (
                "Temporary probes are permitted only in this private checkout, never in the executor's checkout or "
                'another shared checkout, and must be removed before the ending checks.'
            ),
        ),
        (
            (
                'Before reading: verify `git rev-parse HEAD^{tree}` equals `<tree>` and `git status --porcelain` is '
                'empty.'
            ),
            'If either fails, report that instead of a result.',
            'Repeat both after the review.',
            (
                'Temporary probes (e.g. mutants) are permitted only in this private checkout and must be reverted '
                '(`git checkout -- .` and removing any file you added) before the ending checks.'
            ),
        ),
        'The same identity checks, probe rule and failure, as the commands the lens runs.',
    ),
    (
        'Observation binding and selected output',
        (),
        (
            (
                '`python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery EX-1 mutants '
                '<key> <name> --mutants <file> --out <path> -- <argv>`, run in your checkout, proves that a check kills '
                'named mutants without changing your checkout: it applies each one in a copy of its own, runs the '
                'check there, and writes a record at `<path>`, beside your result, to cite by its path and sha256.'
            ),
            (
                '`python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery EX-1 mutants '
                'EX-1 <name> --mutants <file> --out <path> -- <argv>`, run in your checkout, proves that a check kills '
                'named mutants without changing your checkout: it applies each one in a copy of its own, runs the '
                'check there, and writes a record at `<path>`, beside your result, to cite by its path and sha256.'
            ),
        ),
        "run-delivery's mutant command is its own; the brief names it beside the probe rule for a lens's mutants.",
    ),
    (
        'Observation binding and selected output',
        (),
        (
            'Do NOT spawn subagents.',
            'Do not push, commit, or touch any checkout other than yours.',
        ),
        "run-delivery's lenses are subagents of a lane's session, so they spawn none and touch no other checkout.",
    ),
    (
        'Checks this lens runs',
        (
            (
                'A lens needing evidence beyond that set names each additional test file, one path at a time, with '
                'what it is evidence for, and never widens a run to a directory.'
            ),
            (
                "A lens that mutates or injects faults limits both to the candidate's changed lines and the code "
                'that calls them, and says so in its evidence.'
            ),
            (
                "The lens runs the adopting repository's scoped check set in its own checkout, never the "
                "repository's full suite: the full suite runs once, outside the round, at the delivery's tail."
            ),
        ),
        (
            (
                'Evidence beyond that set names each additional test file, one path at a time, with what it is '
                'evidence for; never widen a run to a directory.'
            ),
            (
                "Mutation and fault injection stay on the candidate's changed lines and the code that calls them, "
                'and your `evidence` says so.'
            ),
            (
                "Run the scoped check set below in your checkout, never the repository's full suite: the full suite "
                "runs once, outside the round, at the delivery's tail."
            ),
        ),
        'The same rules, addressed to the lens.',
    ),
    (
        'Checks this lens runs',
        (
            'The executor fills both, per round:',
            '`<commands>`',
            '`<paths>`',
            'scoped sensor commands:',
            'test files in scope for this round:',
        ),
        (
            '`tests/test_example.py`.',
            'scoped sensor commands: none; a plan review runs no checks, since the plan is the whole subject.',
            'scoped sensor commands: the sensors the plan unit names, in the context refs below.',
            'test files in scope for this round: none.',
            (
                'test files in scope for this round: the tests among the files `git diff <merge base>..<candidate>` '
                'changes, and the tests that cover the rest:'
            ),
            (
                'test files in scope for this round: the tests among the files `git diff <prior '
                'candidate>..<candidate>` changes, and the tests that cover the rest:'
            ),
        ),
        (
            "The template's placeholders, filled per round: the plan unit's sensors and the files the diff changes, "
            'or none for a plan review.'
        ),
    ),
)


# What an integration round's brief renders that a story's doesn't, and the reverse, with why: (kind, section, its
# items, the reason). The two are otherwise one brief, so a line run_delivery.py drops from either shows here.
INTEGRATION_KIND = (
    (
        'integration review',
        'Round kind and scope',
        (
            "Carry no prior entries or candidate resolution pairs.",
            "`<lead commit>` <its subject>, read as `git show <lead commit>`",
            (
                "`<merge>` <the merge's subject>, a merge read as `git show --cc <merge>`, never as the branch it "
                "brought in"
            ),
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject, the lead's "
                "integration changes from `<start>` (<where the start came from>) to `<candidate>`, walked "
                "first-parent: each commit below, and each merge of the target read as `git show --cc`, never as the "
                "branch it brought in."
            ),
            (
                "`verification round`: re-check every carried finding and its approval condition against the delta "
                "from the previous candidate `<prior candidate>` to `<candidate>`, walked first-parent: each commit "
                "below, and each merge of the target read as `git show --cc`, never as a plain range over it; then "
                "review that delta."
            ),
        ),
        "An integration round reviews the lead's own commits by id, each merge of the target read as `git show --cc`.",
    ),
    (
        'integration review',
        'Checks this lens runs',
        (
            (
                "scoped sensor commands: none named here, and no reader module: the integration candidate's full-suite "
                "run (`lead-suite --at <candidate>`) covers the checks."
            ),
            "test files in scope for this round: those the commits listed under Round kind and scope change.",
        ),
        "An integration round runs no scoped checks: the integration candidate's full-suite run covers them.",
    ),
    (
        'integration review',
        'Observation binding and selected output',
        (
            (
                '`python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery EX-1 mutants '
                'EX-1 <name> --mutants <file> --out <path> -- <argv>`, run in your checkout, proves that a check kills '
                'named mutants without changing your checkout: it applies each one in a copy of its own, runs the '
                'check there, and writes a record at `<path>`, beside your result, to cite by its path and sha256.'
            ),
        ),
        "An integration round's lens runs `mutants` under the delivery's key, while the round is prepared.",
    ),
    (
        'story review',
        'Observation binding and selected output',
        (
            (
                '`python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery EX-1 mutants '
                '<key> <name> --mutants <file> --out <path> -- <argv>`, run in your checkout, proves that a check kills '
                'named mutants without changing your checkout: it applies each one in a copy of its own, runs the '
                'check there, and writes a record at `<path>`, beside your result, to cite by its path and sha256.'
            ),
        ),
        "A story's lens runs `mutants` under the story's key, which its brief leaves to the lens.",
    ),
    (
        'story review',
        'Round kind and scope',
        (
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject, the delivered "
                "diff `git diff <merge base>..<candidate>` in your checkout, and carry no prior entries or candidate "
                "resolution pairs."
            ),
            (
                "`verification round`: re-check every carried finding and its approval condition against the delta "
                "you derive yourself (`git diff <prior candidate>..<candidate>`), then review that delta."
            ),
        ),
        "A story's round reads its lane's diff from the delivery base, which a lens derives itself.",
    ),
    (
        'story review',
        'Checks this lens runs',
        (
            '`tests/test_example.py`.',
            'scoped sensor commands: the sensors the plan unit names, in the context refs below.',
            (
                'test files in scope for this round: the tests among the files `git diff <merge base>..<candidate>` '
                'changes, and the tests that cover the rest:'
            ),
            (
                'test files in scope for this round: the tests among the files `git diff <prior candidate>..<candidate>` '
                'changes, and the tests that cover the rest:'
            ),
        ),
        "A story's round names its plan unit's sensors and the tests its diff touches.",
    ),
)


# What only one kind of review renders, with why: (kind, section, its items, the reason). Taken together the two kinds
# could stand in for each other, so each kind's renders must match this exactly: a line run_delivery.py drops from one
# kind while the other still renders it shows here.
KIND_ONLY = (
    (
        'story review',
        'Binding tuple',
        (
            '`5`',
            '`EX-1`',
        ),
        "A story is keyed by its ticket, and only a story's review reaches a grace round.",
    ),
    (
        'plan review',
        'Binding tuple',
        (
            '`EX-1.plan`',
        ),
        "A plan review is keyed by its delivery's plan.",
    ),
    (
        'story review',
        'Round and bound',
        (
            '`grace`: round 5 with declared bound 4, outside the count.',
            '`ordinary counted`: round 1 of 4, counted against the declared bound.',
            '`ordinary counted`: round 2 of 4, counted against the declared bound.',
        ),
        "A story's review is bounded, so its rounds are counted, then grace.",
    ),
    (
        'plan review',
        'Round and bound',
        (
            '`unbounded`: unbounded round 1, with no bound supplied or invented.',
            '`unbounded`: unbounded round 2, with no bound supplied or invented.',
        ),
        'A plan review is unbounded.',
    ),
    (
        'story review',
        'Round kind and scope',
        (
            (
                "`assessment round`: this lens's first result-carrying round; review the whole subject, the "
                'delivered diff `git diff <merge base>..<candidate>` in your checkout, and carry no prior entries '
                'or candidate resolution pairs.'
            ),
            (
                '`verification round`: re-check every carried finding and its approval condition against the delta '
                'you derive yourself (`git diff <prior candidate>..<candidate>`), then review that delta.'
            ),
        ),
        "A story's subject is its delivered diff.",
    ),
    (
        'plan review',
        'Round kind and scope',
        (
            (
                "`assessment round`: this lens's first result-carrying round; review the whole plan, "
                '`docs/plans/example.md` in your checkout, and carry no prior entries or candidate resolution '
                'pairs.'
            ),
            (
                "`verification round`: re-check every carried finding and its approval condition against the plan's "
                'revision, the delta you derive yourself (`git diff <prior candidate>..<candidate>`), then review '
                'that delta.'
            ),
        ),
        "A plan review's subject is the plan.",
    ),
    (
        'story review',
        'Result shape',
        (
            "A deferred finding doesn't block `aligned`.",
            'Closed in an earlier round, so `resolvedFindings` may leave them out: none.',
            'Deferred in an earlier round, to re-check as above: none.',
            (
                "Every finding this lens raised in an earlier round that is still open must appear; one closed in an "
                "earlier round may be listed again or left out."
            ),
            (
                "Re-check each finding this lens deferred in an earlier round, and list each one you find fixed as "
                "`closed`, `fixed` or `withdrawn`: only that listing records a deferral as fixed, and one listed as "
                "`deferred` or `open`, or not listed, stays deferred and is filed as a follow-up at close."
            ),
            (
                "A finding this lens deferred in an earlier round is never repeated under `findings`: list it in "
                "`resolvedFindings` under its original id, or leave it out."
            ),
            'A deferral (P2/P3 only) also carries `deferredIssue`.',
            (
                'One entry per finding, `{"id", "state": "closed|fixed|withdrawn|deferred|open", "resolution": '
                '"..."}`.'
            ),
            'P0 and P1 are actionable, and a P0 is never deferred.',
            (
                'P2 and P3 are deferrable: file each with `"state": "deferred"` and `"deferredIssue": "<what its '
                'follow-up item must say>"`, and so is that P1, which also lists its id in `lateFindings`.'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 1, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r1-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 2, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r2-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1", '
                '"candidateRef": "<candidate>", "round": 5, "outcome": "aligned | changes-requested", "findings": '
                '[{"id": "example-r5-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": "path:line", '
                '"failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            '`findings`: every finding, with a unique id starting `example-r5-` and one severity, P0 to P3.',
        ),
        "A story's review defers P2 and P3 and keys its result by the ticket, up to a grace round.",
    ),
    (
        'plan review',
        'Result shape',
        (
            'Every carried finding must appear; a plan review defers none.',
            'Closed in an earlier round, so left out of `resolvedFindings`: none.',
            (
                'The reduce ignores one listed again as closed, fixed, withdrawn or dropped, with a warning, and '
                'refuses a result that lists one as open, or that leaves out one still open.'
            ),
            (
                'One entry for every finding this lens raised in an earlier round and has not closed, `{"id", '
                '"state": "closed|fixed|withdrawn|dropped|open", "resolution": "..."}`.'
            ),
            'P0 and P1 are actionable, and a plan review never defers them.',
            (
                'P2 and P3 notes belong in `evidence`, never in `findings`: a plan review has no deferral path, so '
                'a result carries no `state` or `deferredIssue` on any finding.'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": '
                '"EX-1.plan", "candidateRef": "<candidate>", "round": 1, "outcome": "aligned | changes-requested", '
                '"findings": [{"id": "example-r1-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": '
                '"path:line", "failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
            (
                '```json {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": '
                '"EX-1.plan", "candidateRef": "<candidate>", "round": 2, "outcome": "aligned | changes-requested", '
                '"findings": [{"id": "example-r2-1", "severity": "P0|P1|P2|P3", "summary": "...", "location": '
                '"path:line", "failureScenario": "...", "proposedChange": "..."}], "evidence": ["..."]}```'
            ),
        ),
        "A plan review defers nothing and keys its result by the delivery's plan.",
    ),
    (
        'story review',
        'Observation binding and selected output',
        (
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r1`, round `1`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r2`, round `2`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1`, attemptId '
                '`1`, roundId `EX-1-r5`, round `5`, lensId `lens.example`.'
            ),
        ),
        "Each kind's Run ID line names its own subject and rounds.",
    ),
    (
        'plan review',
        'Observation binding and selected output',
        (
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1.plan`, '
                'attemptId `1`, roundId `EX-1.plan-r1`, round `1`, lensId `lens.example`.'
            ),
            (
                'Run ID: none (the repository declares no run-event command). activityId `review-EX-1.plan`, '
                'attemptId `1`, roundId `EX-1.plan-r2`, round `2`, lensId `lens.example`.'
            ),
        ),
        "Each kind's Run ID line names its own subject and rounds.",
    ),
    (
        'story review',
        'Checks this lens runs',
        (
            '`tests/test_example.py`.',
            'scoped sensor commands: the sensors the plan unit names, in the context refs below.',
            (
                'test files in scope for this round: the tests among the files `git diff <merge base>..<candidate>` '
                'changes, and the tests that cover the rest:'
            ),
            (
                'test files in scope for this round: the tests among the files `git diff <prior '
                'candidate>..<candidate>` changes, and the tests that cover the rest:'
            ),
        ),
        "A story's lens runs the plan unit's sensors over the files its diff changes.",
    ),
    (
        'plan review',
        'Checks this lens runs',
        (
            'scoped sensor commands: none; a plan review runs no checks, since the plan is the whole subject.',
            'test files in scope for this round: none.',
        ),
        'A plan review runs no checks, since the plan is the whole subject.',
    ),
)

# Sections only run-delivery's brief has, each filled whole from one placeholder by run_delivery.py.
RUN_DELIVERY_ONLY_SECTIONS = (
    "In-app evidence so far",
    "Context refs (caller-retained material: ticket contract and plan unit)",
)


def _brief_sections(text: str) -> dict[str, str]:
    parts = re.split(r"(?m)^## (.+)$", text)
    return dict(zip(parts[1::2], parts[2::2]))


FENCE = re.compile(r"```.*?```", re.DOTALL)


def _items(body: str) -> list[str]:
    """A section as compared items, whitespace-normalized: its prose split at list items, paragraphs and sentence
    ends, and each fenced block whole, in place."""
    fences = []

    def mark(match: re.Match) -> str:
        fences.append("```" + " ".join(match.group(0).strip("`").split()) + "```")
        return f"\n\n\x00{len(fences) - 1}\x00\n\n"

    found = []
    for item in re.split(r"(?m)^\s*-\s+|\n\s*\n", FENCE.sub(mark, body)):
        item = " ".join(item.split())
        if re.fullmatch(r"\x00\d+\x00", item):
            found.append(fences[int(item.strip("\x00"))])
        elif item:
            found += [part for part in re.split(r"(?<=[.;:])\s+(?=[A-Z`(])", item) if part]
    return found


_TOOL = None


def _tool():
    """run_delivery.py, loaded once without writing bytecode, for rendering briefs the way a delivery does."""
    global _TOOL
    if _TOOL is None:
        spec = importlib.util.spec_from_file_location("run_delivery_for_round_briefs",
                                                      ROOT / "skills/run-delivery/scripts/run_delivery.py")
        module = importlib.util.module_from_spec(spec)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = previous
        _TOOL = module
    return _TOOL


def _render(brief_template: str, no_deferrals: bool = False, prior: list[dict] | None = None,
            results: bool = False) -> list[str]:
    """run-delivery's brief as run_delivery.py renders it from `brief_template`, for every round it writes: a story's
    assessment, verification and grace rounds, a plan review's assessment and verification rounds, and an integration
    review's assessment, verification and grace rounds, and a story's round the lead granted past its grace round.
    Only what a delivery would read from its release, settings, review
    folder and git is stood in for. Each result path is `<result>`, or with `results`, the real one: in the story's
    review folder, or its `plan` folder for a plan, or its `integration` folder for the integration."""
    tool = _tool()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "templates").mkdir()
        (root / "templates/round-brief.md").write_text(brief_template, encoding="utf-8")
        (root / "charter.md").write_text("<charter text, verbatim>\n", encoding="utf-8")
        (root / "context.md").write_text("<context refs>\n", encoding="utf-8")
        config = types.SimpleNamespace(lenses={"lens.example": ("example", str(root / "charter.md"))}, bound=4,
                                       plan="docs/plans/example.md", delivery="EX-1", plan_store=None,
                                       no_deferrals=no_deferrals, base_branch="<integration base>")
        release = {name: "<value>" for name in ("releaseId", "profile", "archiveSha256", "metadataSha256")}
        prior = prior or [{"binding": {"round": 1}, "state": "obtained", "result": {"outcome": "aligned"}}]
        story = ("EX-1", "lens.example", "<candidate>", "<tree>", "<merge base>", Path("<checkout>"))
        scope = [("<lead commit>", False, "<its subject>"), ("<merge>", True, "<the merge's subject>")]
        stubs = {} if results else {"result_path": lambda folder, n, short: Path("<result>")}
        with mock.patch.multiple(tool, TOOL=root, cfg=lambda: config, release_tuple=lambda: release,
                                 graph_digest=lambda: "<graph>",
                                 review_dir=lambda key, root=None: Path(folder),
                                 in_app_summary=lambda key: "<in-app evidence>",
                                 git=lambda *args, **kwargs: "tests/test_example.py",
                                 plan_review_subject=lambda c: "EX-1.plan",
                                 plan_review_dir=lambda c: Path(folder) / "plan" if results else Path(folder),
                                 **stubs):
            key, lens, candidate, tree, merge_base, checkout = story
            return [
                tool.brief(key, 1, lens, candidate, tree, merge_base, checkout, [], None),
                tool.brief(key, 2, lens, candidate, tree, merge_base, checkout, prior, "<prior candidate>"),
                tool.brief(key, 5, lens, candidate, tree, merge_base, checkout, prior, "<prior candidate>"),
                tool.plan_brief(config, 1, lens, candidate, tree, checkout, [], None),
                tool.plan_brief(config, 2, lens, candidate, tree, checkout, prior, "<prior candidate>"),
                tool.integration_brief(config, 1, lens, candidate, tree, checkout, [], None, "<start>",
                                       "<where the start came from>", scope, "<target>"),
                tool.integration_brief(config, 2, lens, candidate, tree, checkout, prior, "<prior candidate>", None,
                                       "the previous round's candidate", scope, "<target>"),
                tool.integration_brief(config, 5, lens, candidate, tree, checkout, prior, "<prior candidate>", None,
                                       "the previous round's candidate", scope, "<target>"),
                tool.brief(key, 6, lens, candidate, tree, merge_base, checkout, prior, "<prior candidate>",
                           grant={"id": 7, "data": {"round": 6, "from": "<prior candidate>"}}),
            ]


def _divergence(template: str, renders: list[str]) -> dict[str, tuple[set[str], set[str]]]:
    """For each template section, the items only the template has and the items only run-delivery's rendered briefs
    have, those taken together across every round it renders."""
    found = {}
    for heading, body in _brief_sections(template).items():
        theirs = {item for render in renders for item in _items(_brief_sections(render).get(heading, ""))}
        mine = set(_items(body))
        found[heading] = (mine - theirs, theirs - mine)
    return found


# A deferral a lens fixed is recorded only by that lens listing it later; nothing may excuse a lens from re-checking one.
DEFERRAL_RECHECK = (
    "Re-check each finding this lens deferred in an earlier round, and list each one you find fixed as `closed`, "
    "`fixed` or `withdrawn`: only that listing records a deferral as fixed, and one listed as `deferred` or `open`, or "
    "not listed, stays deferred and is filed as a follow-up at close."
)
DEFERRAL_EXCUSE = (
    r"(?:needn'?t|need not|needs not|does not need|doesn't need|do not need|don't need|is not required|isn't required"
    r"|are not required|aren't required|may be omitted|can be omitted|may be left out|can be left out|may omit|can omit"
    r"|may skip|can skip|is excused|are excused|is exempt|are exempt|optional)"
)
DEFERRAL_EXCUSES = (
    re.compile(rf"deferr\w*[^.;:]{{0,60}}\b{DEFERRAL_EXCUSE}", re.IGNORECASE),
    re.compile(rf"{DEFERRAL_EXCUSE}[^.;:]{{0,60}}\bdeferr\w*", re.IGNORECASE),
)


# Where a carried deferral goes: review-reduce refuses one repeated under `findings`, naming this rule.
DEFERRAL_CARRY = (
    "A finding this lens deferred in an earlier round is never repeated under `findings`: list it in "
    "`resolvedFindings` under its original id, or leave it out."
)


class DeferralRecheckTests(unittest.TestCase):
    """The verification brief asks each lens to re-check its earlier deferrals and list each it finds fixed, and no
    skill's text or rendered brief excuses a lens from listing one."""

    def renders(self) -> list[str]:
        return [" ".join(text.split()) for text in _render((ROOT / RUN_DELIVERY_BRIEF).read_text(encoding="utf-8"))]

    def test_a_story_verification_brief_asks_for_each_deferral_found_fixed(self) -> None:
        assessment, verification, grace, *_ = self.renders()
        self.assertIn(DEFERRAL_RECHECK, verification)
        self.assertIn(DEFERRAL_RECHECK, grace)
        self.assertNotIn(DEFERRAL_RECHECK, assessment)

    def test_a_story_verification_brief_says_where_a_carried_deferral_goes(self) -> None:
        renders = self.renders()
        assessment, verification, grace = renders[:3]
        plans, (integration_assessment, integration_verification, integration_grace), granted = (
            renders[3:5], renders[5:8], renders[8])
        self.assertEqual(len(renders), 9)
        for render in (verification, grace, integration_verification, integration_grace, granted):
            self.assertIn(DEFERRAL_CARRY, render)
            self.assertIn(DEFERRAL_RECHECK, render)
        for render in (assessment, *plans, integration_assessment):
            self.assertNotIn(DEFERRAL_CARRY, render)
        for pattern in DEFERRAL_EXCUSES:
            self.assertIsNone(pattern.search(DEFERRAL_CARRY))

    def test_nothing_excuses_a_lens_from_listing_a_deferral(self) -> None:
        texts = {f"rendered brief {n}": text for n, text in enumerate(self.renders())}
        for path in sorted((ROOT / "skills").rglob("*")):
            if path.is_file() and path.suffix in (".md", ".py", ".json", ".js", ".mjs", ".html"):
                texts[str(path.relative_to(ROOT))] = " ".join(path.read_text(encoding="utf-8", errors="replace").split())
        for name, text in texts.items():
            for pattern in DEFERRAL_EXCUSES:
                with self.subTest(text=name, pattern=pattern.pattern[:40]):
                    self.assertIsNone(pattern.search(text))

    def test_the_excuse_patterns_catch_the_withdrawn_wording_and_its_synonyms(self) -> None:
        for excuse in ("must appear (one deferred earlier needn't)", "a deferred finding need not be listed",
                       "listing a deferral is optional", "deferrals may be left out", "one deferred earlier is exempt"):
            with self.subTest(excuse=excuse):
                self.assertTrue(any(pattern.search(excuse) for pattern in DEFERRAL_EXCUSES))


# Under noDeferrals each story round's brief asks a lens that left nothing unfixed to say so in these words.
NO_DEFERRALS_EVIDENCE = (
    'This delivery takes no deferrals: when you declined nothing, left nothing unfiled and left no mutant alive, say '
    'so in `evidence` in the words "nothing left unfixed". Write "Declined", "not filed" or "surviving mutant" in '
    "`evidence` only for something you left unfixed: the hand-off refuses a round whose evidence carries one."
)


class NoDeferralsBriefTests(unittest.TestCase):
    def test_a_story_brief_under_no_deferrals_asks_for_nothing_left_unfixed_and_one_without_it_does_not(self) -> None:
        template = (ROOT / RUN_DELIVERY_BRIEF).read_text(encoding="utf-8")
        under = [" ".join(text.split()) for text in _render(template, no_deferrals=True)]
        for text in under[:3] + under[5:]:  # a story's assessment, verification and grace rounds, and an integration's
            self.assertIn(NO_DEFERRALS_EVIDENCE, text)
        for text in [" ".join(text.split()) for text in _render(template)] + under[3:5]:  # without it, or a plan review
            self.assertNotIn("nothing left unfixed", text)


class PermittedWriteTests(unittest.TestCase):
    """Each round brief names its own round's result path, in its review folder, as the lens's one permitted write."""

    def test_story_plan_and_integration_briefs_name_their_rounds_result_path(self) -> None:
        renders = _render((ROOT / RUN_DELIVERY_BRIEF).read_text(encoding="utf-8"), results=True)
        said = re.compile(r"Its one permitted write, when its prompt asks for it, is its final JSON to `(/[^`]+)` as its "
                          r"last step")
        for render, (folder, name) in zip(renders, (("", "result-r1-example.json"), ("", "result-r2-example.json"),
                                                    ("", "result-r5-example.json"), ("plan", "result-r1-example.json"),
                                                    ("plan", "result-r2-example.json"),
                                                    ("integration", "result-r1-example.json"),
                                                    ("integration", "result-r2-example.json"),
                                                    ("integration", "result-r5-example.json"),
                                                    ("", "result-r6-example.json")), strict=True):
            with self.subTest(folder=folder, name=name):
                path = Path(said.search(" ".join(render.split())).group(1))
                self.assertEqual(path.name, name)
                # The plan's and the integration's stores are their own folders; a story's result sits in the review
                # folder itself.
                self.assertEqual(path.parent.name if folder else "", folder, path)


class CarriedFindingIdsTests(unittest.TestCase):
    """A verification brief names the ids its reduce will require in `resolvedFindings` and the ones already closed,
    so a lens never re-lists a finding an earlier round closed."""

    @staticmethod
    def entry(n: int, findings: list[dict], **closures: list[dict]) -> dict:
        return {"lens": "lens.example", "binding": {"round": n}, "state": "obtained",
                "result": {"outcome": "changes-requested", "findings": findings, **closures}}

    @staticmethod
    def finding(i: str, **extra: str) -> dict:
        return {"id": f"example-{i}", "severity": "P1", "summary": "s", **extra}

    @staticmethod
    def closure(i: str, state: str) -> dict:
        return {"id": f"example-{i}", "state": state, "resolution": "r"}

    @staticmethod
    def ids(*names: str) -> str:
        return ", ".join(f"`example-{name}`" for name in names)

    def renders(self, prior: list[dict]) -> list[str]:
        return [" ".join(text.split()) for text in
                _render((ROOT / RUN_DELIVERY_BRIEF).read_text(encoding="utf-8"), prior=prior)]

    # Raised in an order sorting would change (`r1-10` sorts before `r1-2`), and closed with every state a lens writes.
    RAISED = ("r1-1", "r1-2", "r1-10", "r1-3", "r1-6")
    STILL_OPEN = ("r1-2", "r1-10", "r2-1")
    CLOSED = ("r1-1", "r1-3", "r1-6")

    def test_a_plan_brief_after_a_closing_round_names_only_the_ids_its_reduce_carries(self) -> None:
        tool = _tool()
        prior = [
            self.entry(1, [self.finding(i) for i in self.RAISED]),
            self.entry(2, [self.finding("r2-1")],
                       resolvedFindings=[self.closure("r1-1", "fixed"), self.closure("r1-2", "open"),
                                         self.closure("r1-3", "closed"), self.closure("r1-6", "withdrawn")]),
            # A plan review's reduce never reads the older key, so neither does its brief, even with no other.
            self.entry(3, [], resolutions=[self.closure("r1-10", "fixed")]),
        ]
        plan = self.renders(prior)[4]
        self.assertIn("Still open for this lens, so each listed in `resolvedFindings` exactly once: "
                      f"{self.ids(*self.STILL_OPEN)}.", plan)
        self.assertIn(f"Closed in an earlier round, so left out of `resolvedFindings`: {self.ids(*self.CLOSED)}.",
                      plan)
        self.assertIn("The reduce ignores one listed again as closed, fixed, withdrawn or dropped, with a warning", plan)
        self.assertNotIn("Deferred in an earlier round", plan)

        carried = {f["id"] for f in tool.plan_review_open([{"entries": [e]} for e in prior]).values()}
        self.assertEqual(carried, {f"example-{i}" for i in self.STILL_OPEN})
        meta = {"candidate": "c", "tree": "t"}
        result = {"schemaVersion": "review-lens-result/1", "lensId": "lens.example", "subjectRef": "EX-1.plan",
                  "candidateRef": "c", "round": 3, "outcome": "aligned", "evidence": ["tree t"], "findings": [],
                  "resolvedFindings": [{"id": i, "state": "fixed", "resolution": "r"} for i in sorted(carried)]}
        # Every id the lens raised, and one another lens raised.
        known = {**{f"example-{i}": "lens.example" for i in (*self.RAISED, "r2-1")}, "other-r1-1": "lens.other"}

        def check(r, warnings=None):
            return tool.plan_check_result(r, subject="EX-1.plan", lens="lens.example", short="example", n=3,
                                          meta=meta, carried=carried, known=known, warnings=warnings)

        self.assertEqual(check(result), [])
        # A closed finding listed again with any closing state is ignored with a warning, whatever its resolution says.
        for (closed, state), resolution in zip(itertools.product(self.CLOSED, tool.PLAN_REVIEW_CLOSED),
                                               itertools.cycle(("r", "", None))):
            with self.subTest(relisted=closed, state=state, resolution=resolution):
                entry = {**self.closure(closed, state), "resolution": resolution}
                relisted = {**result, "resolvedFindings": [*result["resolvedFindings"], entry]}
                warnings: list[str] = []
                self.assertEqual(check(relisted, warnings), [])
                self.assertEqual(warnings, [f"resolvedFindings entry 'example-{closed}' was closed in an earlier "
                                            "round; ignored"])
                self.assertEqual(check(relisted), [], "a caller that keeps no warnings was refused")
        self.assertEqual(set(tool.PLAN_REVIEW_CLOSED), {"closed", "fixed", "withdrawn", "dropped"})
        # A closed one listed again with a state that closes nothing is refused for its state, with no warning.
        warnings = []
        self.assertIn("resolvedFindings entry 'example-r1-1' has state 'gone': closed, fixed, withdrawn, dropped or open",
                      check({**result, "resolvedFindings": [*result["resolvedFindings"], self.closure("r1-1", "gone")]},
                            warnings))
        self.assertEqual(warnings, [])
        # Reopening a closed one, an id another lens raised and an id never raised are refused as before.
        not_open = "isn't an open finding this lens raised earlier"
        for name, entry in (("reopened", self.closure("r1-1", "open")),
                            ("another lens's", {"id": "other-r1-1", "state": "fixed", "resolution": "r"}),
                            ("never raised", self.closure("r9-9", "fixed"))):
            with self.subTest(refused=name):
                warnings = []
                problems = check({**result, "resolvedFindings": [*result["resolvedFindings"], entry]}, warnings)
                self.assertIn(f"resolvedFindings entry {entry['id']!r} {not_open}", problems)
                self.assertEqual(warnings, [])
        # Leaving out one still open is refused as before, and `dropped` is a state the check names.
        self.assertEqual(check({**result, "resolvedFindings": result["resolvedFindings"][1:]}),
                         [f"resolvedFindings leaves out carried finding(s) ['{sorted(carried)[0]}']"])
        bad = {**result, "resolvedFindings": [{**x, "state": "gone"} if k == 0 else x
                                              for k, x in enumerate(result["resolvedFindings"])]}
        self.assertIn(f"resolvedFindings entry '{sorted(carried)[0]}' has state 'gone': closed, fixed, withdrawn, "
                      "dropped or open", check(bad))

    def test_a_story_brief_names_the_ids_its_reduce_carries_and_its_deferrals(self) -> None:
        tool = _tool()
        prior = [
            self.entry(1, [*(self.finding(i) for i in self.RAISED), self.finding("r1-5"),
                           self.finding("r1-4", severity="P3", state="deferred", deferredIssue="d"),
                           self.finding("r1-7", severity="P3", state="deferred", deferredIssue="d")]),
            # A story's results may still carry the older `resolutions` key, which its reduce reads.
            self.entry(2, [self.finding("r2-1")],
                       resolutions=[self.closure("r1-1", "fixed"), self.closure("r1-2", "open"),
                                    self.closure("r1-3", "closed"), self.closure("r1-6", "withdrawn"),
                                    self.closure("r1-5", "deferred")]),
            # A deferral a later round finds fixed is closed, no longer one to re-check.
            self.entry(3, [self.finding("r3-1", severity="P3", state="deferred", deferredIssue="d")],
                       resolvedFindings=[self.closure("r1-2", "open"), self.closure("r1-10", "open"),
                                         self.closure("r2-1", "open"), self.closure("r1-7", "fixed")]),
        ]
        story = self.renders(prior)[1]
        self.assertIn("Still open for this lens, so each listed in `resolvedFindings` exactly once: "
                      f"{self.ids(*self.STILL_OPEN)}.", story)
        self.assertIn("Closed in an earlier round, so `resolvedFindings` may leave them out: "
                      f"{self.ids(*self.CLOSED, 'r1-7')}.", story)
        self.assertIn(f"Deferred in an earlier round, to re-check as above: {self.ids('r1-5', 'r1-4', 'r3-1')}.",
                      story)
        self.assertEqual(tool.carried_findings([{"entries": [e]} for e in prior], "lens.example"),
                         {f"example-{i}" for i in self.STILL_OPEN})

    def test_a_lens_with_nothing_carried_is_told_so(self) -> None:
        plan = " ".join(_render((ROOT / RUN_DELIVERY_BRIEF).read_text(encoding="utf-8"))[4].split())
        self.assertIn("Still open for this lens, so each listed in `resolvedFindings` exactly once: none.", plan)


class RoundBriefTemplateCorpusTests(unittest.TestCase):
    """Pin the shipped round brief template against the skill text that names it."""

    def test_only_the_dispatcher_handles_private_receipts(self):
        skill = " ".join((ROOT / SKILL).read_text().split())
        self.assertIn("Run `start` immediately before dispatch", skill)
        self.assertIn("On return run `receipt` for its attempt", skill)
        self.assertIn("Neither write changes dispatch, retry, acquisition, reduction or verdict", skill)
        self.assertIn("Keep private observation fields out of reviewer prompts, results, evidence and journals", skill)
        for relative in (TEMPLATE, RUN_DELIVERY_BRIEF):
            self.assertNotRegex((ROOT / relative).read_text(), r"model_observation|assignmentId|Private start fields")

    def test_template_ships_beside_the_skill(self) -> None:
        self.assertTrue((ROOT / TEMPLATE).is_file(), TEMPLATE)

    def test_skill_text_points_at_the_template(self) -> None:
        normalized = " ".join(_read(SKILL).split())
        for phrase in REQUIRED_SKILL_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, normalized)

    def test_template_carries_its_declared_phrases(self) -> None:
        normalized = " ".join(_read(TEMPLATE).split())
        for phrase in REQUIRED_TEMPLATE_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, normalized)

    def test_member_sets_match_in_both_directions(self) -> None:
        normalized_skill = " ".join(_read(SKILL).split())
        sentence = MEMBER_SENTENCE.search(normalized_skill + " ")
        self.assertIsNotNone(sentence, "the skill text names no template members")
        named = QUOTED_MEMBER.findall(sentence.group(1))
        self.assertTrue(named, "the member sentence quotes no member")
        self.assertEqual(len(named), len(set(named)), named)
        self.assertEqual(set(named), set(REQUIRED_MEMBERS))

        shipped = TEMPLATE_MEMBER.findall(_read(TEMPLATE))
        self.assertTrue(shipped, "the template declares no member heading")
        self.assertEqual(len(shipped), len(set(shipped)), shipped)
        self.assertEqual(set(shipped), set(REQUIRED_MEMBERS))

        self.assertEqual(
            set(named) - set(shipped),
            set(),
            "the skill text names a member the template omits",
        )
        self.assertEqual(
            set(shipped) - set(named),
            set(),
            "the template ships a member the skill text does not name",
        )

        for member, phrase in SKILL_MEMBER_PHRASES.items():
            with self.subTest(member=member, phrase=phrase):
                self.assertIn(phrase, normalized_skill)

    def test_round_statement_sets_match_in_both_directions(self) -> None:
        skill_statements = _round_statements(_read(SKILL), "The round brief")
        template_statements = _round_statements(_read(TEMPLATE), "Round and bound")
        self.assertEqual(tuple(skill_statements), ROUND_STATEMENTS)
        self.assertEqual(tuple(template_statements), ROUND_STATEMENTS)
        self.assertEqual(skill_statements, template_statements)

    def test_each_required_member_carries_its_normative_body(self) -> None:
        template = _read(TEMPLATE)
        matches = list(TEMPLATE_MEMBER.finditer(template))
        bodies: dict[str, str] = {}
        for index, match in enumerate(matches):
            end = (
                matches[index + 1].start()
                if index + 1 < len(matches)
                else len(template)
            )
            bodies[match.group(1)] = " ".join(template[match.end() : end].split())

        self.assertEqual(set(MEMBER_BODY_PHRASES), set(REQUIRED_MEMBERS))
        for member, phrases in MEMBER_BODY_PHRASES.items():
            for phrase in phrases:
                with self.subTest(member=member, phrase=phrase):
                    self.assertIn(phrase, bodies[member])


class RoundBriefDriftTests(unittest.TestCase):
    """obtain-review's template and run-delivery's brief, as run_delivery.py renders it, are two copies of one
    contract: neither drifts alone, and every place they differ says why."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.template, cls.brief = _read(TEMPLATE), _read(RUN_DELIVERY_BRIEF)
        cls.renders = _render(cls.brief)

    def declared(self) -> dict[str, tuple[set[str], set[str]]]:
        found: dict[str, tuple[set[str], set[str]]] = {}
        for heading, ours, theirs, _ in DIVERGENCES:
            mine, filled = found.setdefault(heading, (set(), set()))
            mine.update(ours)
            filled.update(theirs)
        return found

    def assertDeclared(self, found: dict[str, tuple[set[str], set[str]]]) -> None:
        declared = self.declared()
        for heading, (only_template, only_brief) in found.items():
            with self.subTest(section=heading):
                expected = declared.get(heading, (set(), set()))
                self.assertEqual(only_template, expected[0],
                                 "obtain-review's template differs from run-delivery's brief where nothing declares it")
                self.assertEqual(only_brief, expected[1], "run-delivery's rendered brief differs from obtain-review's "
                                                          "template where nothing declares it")

    def test_run_delivery_carries_every_template_section_and_only_its_declared_extras(self) -> None:
        # Raw template bodies, fences included, so no rule can sit in a section the comparison doesn't walk.
        # Above the first section run-delivery's brief carries only its title, so no rule sits outside every section.
        preamble = self.brief[:self.brief.index("\n## ")]
        self.assertRegex(preamble, r"^# Round brief: [^\n]*\n*$")
        self.assertEqual(re.sub(r"\{\{\w+\}\}", "", preamble.splitlines()[0]), "# Round brief: ,  round ")
        extras = set(_brief_sections(self.brief)) - set(_brief_sections(self.template))
        self.assertEqual(set(_brief_sections(self.template)) - set(_brief_sections(self.brief)), set())
        self.assertEqual(extras, set(RUN_DELIVERY_ONLY_SECTIONS))
        for heading in RUN_DELIVERY_ONLY_SECTIONS:
            with self.subTest(extra=heading):
                self.assertRegex(_brief_sections(self.brief)[heading].strip(), r"^\{\{\w+\}\}$")

    def test_the_briefs_differ_only_where_declared(self) -> None:
        self.assertEqual(len(self.renders), 9)
        found = _divergence(self.template, self.renders)
        self.assertEqual(set(self.declared()) - set(found), set(), "a declared section isn't in the template")
        self.assertDeclared(found)

    def test_each_kind_of_review_renders_what_it_shares_with_the_other(self) -> None:
        # Taken together, one kind of review could stand in for the other: a line run_delivery.py drops from a story's
        # brief would still be found in a plan review's. So what each kind renders alone is declared, exactly.
        declared = {(kind, heading): set(items) for kind, heading, items, _ in KIND_ONLY}
        kinds = {"story review": self.renders[:3], "plan review": self.renders[3:5]}
        for heading in _brief_sections(self.template):
            carried = {kind: {item for render in renders for item in _items(_brief_sections(render)[heading])}
                       for kind, renders in kinds.items()}
            for kind, other in (("story review", "plan review"), ("plan review", "story review")):
                with self.subTest(section=heading, kind=kind):
                    self.assertEqual(carried[kind] - carried[other], declared.get((kind, heading), set()),
                                     f"a {kind} renders, or no longer renders, a line the other kind does")
        for kind, heading, items, reason in KIND_ONLY:
            with self.subTest(kind=kind, section=heading):
                self.assertIn(kind, kinds)
                self.assertTrue(items)
                self.assertRegex(reason, r"^[A-Za-z`].{19,199}$")

    def test_an_integration_brief_differs_from_a_story_s_only_where_declared(self) -> None:
        declared = {(kind, heading): set(items) for kind, heading, items, _ in INTEGRATION_KIND}
        kinds = {"story review": self.renders[:3], "integration review": self.renders[5:8]}
        for heading in _brief_sections(self.template):
            carried = {kind: {item for render in renders for item in _items(_brief_sections(render)[heading])}
                       for kind, renders in kinds.items()}
            for kind, other in (("story review", "integration review"), ("integration review", "story review")):
                with self.subTest(section=heading, kind=kind):
                    self.assertEqual(carried[kind] - carried[other], declared.get((kind, heading), set()),
                                     f"a {kind} renders, or no longer renders, a line the other kind does")
        for kind, heading, items, reason in INTEGRATION_KIND:
            with self.subTest(kind=kind, section=heading):
                self.assertTrue(items)
                self.assertRegex(reason, r"^[A-Za-z`].{19,199}$")

    def test_every_difference_says_why(self) -> None:
        seen: set[tuple[str, str, str]] = set()
        for heading, ours, theirs, reason in DIVERGENCES:
            with self.subTest(section=heading, reason=reason[:50]):
                self.assertTrue(ours or theirs, "an entry declares nothing")
                self.assertRegex(reason, r"^[A-Za-z`].{19,199}$", "a reason is one line, of 20 to 200 characters")
                self.assertNotIn("\n", reason)
                for side, items in (("template", ours), ("brief", theirs)):
                    for item in items:
                        self.assertNotIn((heading, side, item), seen, "an item is declared twice")
                        seen.add((heading, side, item))

    def test_the_rules_both_carry_are_compared(self) -> None:
        # The stopping rule nearly shipped in one brief only: it is a shared sentence, so it is compared.
        rendered = {item for render in self.renders for item in _items(_brief_sections(render)["Result shape"])}
        shared = [item for item in _items(_brief_sections(self.template)["Result shape"]) if item in rendered]
        self.assertIn("A lens is read-only, files no tracked item itself, and cannot return `failed`.", shared)
        self.assertTrue(any(item.startswith("It stops only processes it started") for item in shared))
        mandate = _items(_brief_sections(self.template)["Fewest-rounds mandate"])
        self.assertTrue(mandate)
        self.assertEqual(_divergence(self.template, self.renders)["Fewest-rounds mandate"], (set(), set()))
        # The charter's fence is compared too: the template's placeholder is what run-delivery puts there.
        self.assertIn("```<charter text, verbatim>```", _items(_brief_sections(self.template)["Charter"]))

    def test_removing_any_shared_sentence_from_either_brief_is_seen(self) -> None:
        baseline = _divergence(self.template, self.renders)
        checked = 0
        for heading, ours in _brief_sections(self.template).items():
            theirs = _brief_sections(self.brief)[heading]
            rendered = {item for render in self.renders for item in _items(_brief_sections(render)[heading])}
            for sentence in [s for s in _items(ours) if s in rendered and s in _items(theirs)]:
                for side in ("template", "brief"):
                    with self.subTest(section=heading, side=side, sentence=sentence[:60]):
                        body = ours if side == "template" else theirs
                        # Cut the item alone, leaving the section's lists and paragraphs as they were.
                        cut = re.sub(r"\s+".join(map(re.escape, sentence.split())), "", body, count=1)
                        self.assertNotEqual(cut, body)
                        if side == "template":
                            changed = _divergence(self.template.replace(ours, cut), self.renders)
                        else:
                            changed = _divergence(self.template, _render(self.brief.replace(theirs, cut)))
                        self.assertNotEqual(changed, baseline)
                        # It is now the uncut side's alone, and named as such.
                        self.assertIn(sentence, changed[heading][1 if side == "template" else 0])
                        checked += 1
        self.assertGreater(checked, 40)

    def test_a_fenced_block_changed_in_either_brief_is_seen(self) -> None:
        baseline = _divergence(self.template, self.renders)
        checked = 0
        for side, text in (("template", self.template), ("brief", self.brief)):
            for heading, body in _brief_sections(text).items():
                if heading in RUN_DELIVERY_ONLY_SECTIONS:
                    continue
                for fence in FENCE.findall(body):
                    with self.subTest(side=side, section=heading, fence=fence[:40]):
                        edited = fence[:-3] + "an added rule\n```"
                        changed_text = text.replace(fence, edited, 1)
                        if side == "template":
                            changed = _divergence(changed_text, self.renders)
                        else:
                            changed = _divergence(self.template, _render(changed_text))
                        self.assertNotEqual(changed, baseline)
                        named = changed[heading][0 if side == "template" else 1]
                        self.assertTrue(any("an added rule" in item for item in named))
                        checked += 1
        # The charter's fence in both, and run-delivery's result shape.
        self.assertGreaterEqual(checked, 3)


if __name__ == "__main__":
    unittest.main()
