#!/usr/bin/env python3
"""The delivery views' pages, printed from the delivery record on stdin.

    python3 -B render.py line-map --config .agents/delivery-views.json --binding .agents/orchestration.json
    python3 -B render.py history --config .agents/delivery-views.json --binding .agents/orchestration.json

``line-map`` prints the live line map: one page whose style and program are
inline, loading only its three typefaces from Google Fonts. The page carries the
live opt-in marker, so the state tool's live server serves it at
``/view/<output>`` and the page follows every record write by itself; opened
as a file, it shows the record as it was rendered.

``runs`` prints the runs page: every run the configured ``runs`` command lists,
open runs first under "Now", then ended ones, each newest first, with its line of
workflow stages, what it is doing, what it waits on, and a detail panel of its
gates, decisions, blockers, change request, review rounds and result. It reads
each run with ``runs show`` and ``runs view``, and serves with or without a record:
the live server renders it from ``{"spec": "delivery-state-absent/1"}`` while there
is none. ``line-map`` and ``history`` given that document each print one page that
says no delivery is under way and links to the runs page.

``history`` prints the delivery history: every run the configured ``runs``
command lists, read with ``runs show``, and every export in the configured
``exports`` directory, newest first, each opening the line map's run summary.
A run in both is listed once, from the product. It also opts in to the live
stream, and links back to the binding's line map.

``program --folder <name>`` prints the program hub: every delivery under a program plan as one network map, from
the `delivery-program/1` document `run-delivery program-view` keeps at
``<main checkout>/<workRoot's folder>/program/<name>/program.json`` (``--program <path>`` names one directly). Each
record and archive line is read afresh from its member's record, its state and flags and the program's state with it,
while where each member was found, its release and how the lines stack stay as program-view built them. Each line
opens the live view or plan preview a live server shows it at, as the server names them in ``DELIVERY_LIVE_SERVERS``.
The live server draws it on request at ``/program/<name>``; ``--stamp`` prints the tag of what it is drawn from.

Each page's script and styles are the skill's ``assets/`` files, inlined as they are.

A stop whose queue or planned element names a ``runId`` also shows that run's
summary, read through the configured ``runs`` command and cached per run in the
state directory. The summaries, and the links the configuration allows, are
embedded beside the record; a live page reads both again from the re-rendered
view after each push. Every value reaches the page as a text node or an
attribute set through the DOM, and the embedded blocks are escaped so no text
in them can close their script elements.

Standard library only.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import base64
import binascii
import contextlib
import copy
import fnmatch
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

import program_state  # noqa: E402
import review_projection  # noqa: E402
import views_common  # noqa: E402
from views_common import ConfigError, RunUnavailable, programs_folder  # noqa: E402

# Delivery views ship over core, which owns the native observation grammar.
_state_spec = importlib.util.spec_from_file_location(
    "delivery_review_state", Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts" / "delivery_state.py")
review_state = importlib.util.module_from_spec(_state_spec)
_state_spec.loader.exec_module(review_state)
# And the narrator, which tells the record's story; the page draws that story and words no entry itself.
_narrator_spec = importlib.util.spec_from_file_location(
    "delivery_narrator", Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts" / "narrator.py")
narrator = importlib.util.module_from_spec(_narrator_spec)
_narrator_spec.loader.exec_module(narrator)


SCRIPT = "render.py"
ASSETS = Path(__file__).resolve().parent.parent / "assets"
DEFAULT_DEADLINE_SECONDS = 20
PAGE_BUDGET_BYTES = 4 * 1024 * 1024
TEXT_LIMIT_BYTES = 64 * 1024
# A plan's fixed share of the page, taken from the runs' budget only when a plan is present.
PLAN_SHARE_BYTES = 512 * 1024
SEVERITIES = ("P0", "P1", "P2", "P3")
ROUNDS_KEPT = 12
# How many runs are read at once; every read still shares the render's one deadline.
READ_WORKERS = 6
NOTES_KEPT = 5
FIELDS_KEPT = 4
VALUE_LENGTH = 90
REPORT_NOTES_KEPT = 50
SUMMARY_LENGTH = 280
ISSUE_LENGTH = 64
COMMIT = re.compile(r"^[0-9a-f]{40}$")
# Fields that identify or qualify an observation rather than say what it is. "Elapsed since start"
# is the view's own clock, so a cached summary would keep showing the time it was read at.
QUIET_FIELDS = frozenset({"Attempt", "Authority", "Candidate", "Cost", "Elapsed since start", "Freshness", "History",
                          "Last observed", "Lifecycle history", "Owner", "Phase"})
# The report's own states, in the run's words, for a finding the run observed no state for.
RAISED_STATES = {"open": "unresolved", "deferred": "deferred", "dropped": "resolved"}
CONTROL_RUN = re.compile("[\u0000-\u001f\u007f]+")
# What the live server gives every view while its state directory holds no record.
ABSENT_SPEC = "delivery-state-absent/1"
# The workflow stages a run's line draws, read only from activities named stage-<name> with that phase.
STAGES = ("route", "plan", "diagnose", "execute", "review", "compound")
ENDED_STATES = frozenset({"completed", "failed", "interrupted"})
# What the live server tells its views of the run store, when the binding names liveRuns.
RUNS_FLAG = "DELIVERY_LIVE_RUNS"
# The plan previews the live server serves, as JSON, which the runs page lists under "Plans in review".
PREVIEWS_FLAG = "DELIVERY_PLAN_PREVIEWS"
PREVIEW_LIMIT = 20
PREVIEW_TEXT_LIMIT = 2000
# A preview server's address as the live server names it: a host name or a bracketed IPv6 address, and a port.
PREVIEW_ADDRESS = re.compile(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\]):[0-9]{1,5}")
SAFE_INTEGER = 2 ** 53 - 1


# Values


def _is_object(value: object) -> bool:
    return isinstance(value, dict)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value != "" else None


def _count(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _number_equal(left: object, right: object) -> bool:
    """JSON number equality, which a boolean never meets."""
    return _count(left) is not None and _count(right) is not None and left == right


def _clip(value: str) -> str:
    return value[:VALUE_LENGTH - 1] + "\u2026" if len(value) > VALUE_LENGTH else value


_plain = review_projection.plain


def _milliseconds(value: object) -> float | None:
    """A timestamp's epoch milliseconds, or None when it does not read as one."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp() * 1000


def embed(value: object) -> str:
    """The value as JSON that is safe inside a ``<script>`` element."""
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


# Run summaries


def findings_of(value: object) -> dict | None:
    """Findings by severity; None unless at least one severity is a number."""
    if not _is_object(value) or not any(_count(value.get(severity)) is not None for severity in SEVERITIES):
        return None
    return {severity: (_count(value.get(severity)) if _count(value.get(severity)) is not None else 0)
            for severity in SEVERITIES}


outcome_word = review_projection.outcome_word


def _view_items(view: dict, section_id: str) -> list[tuple[str, dict]]:
    """A run view section's items as (label, fields), the first value of each field label winning."""
    sections = [entry for entry in view.get("sections", []) if _is_object(entry)] if isinstance(view.get("sections"), list) else []
    section = next((entry for entry in sections if entry.get("id") == section_id), None)
    items = section.get("items") if section is not None else None
    result = []
    for item in (entry for entry in items if _is_object(entry)) if isinstance(items, list) else ():
        fields: dict[str, str] = {}
        for field in item.get("fields") if isinstance(item.get("fields"), list) else ():
            if not _is_object(field):
                continue
            label, value = _text(field.get("label")), _text(field.get("value"))
            if label and value and label not in fields:
                fields[label] = value
        result.append((_text(item.get("label")) or "", fields))
    return result


def _note(label: str, fields: dict) -> dict:
    shown = [(name, value) for name, value in fields.items() if name not in QUIET_FIELDS][:FIELDS_KEPT]
    return {"label": _clip(label), "detail": " · ".join(f"{_clip(name)}: {_clip(value)}" for name, value in shown)}


def _round_number(value: object) -> int | None:
    if isinstance(value, str):
        parsed = int(value) if re.fullmatch(r"[0-9]+", value) else None
    else:
        parsed = _count(value)
    if parsed is None or parsed != int(parsed) or abs(parsed) > SAFE_INTEGER:
        return None
    return int(parsed)


def _observation(fields: dict) -> dict:
    try:
        parsed = json.loads(fields.get("Observation", ""))
    except (json.JSONDecodeError, RecursionError):
        return {}
    return parsed if _is_object(parsed) else {}


def summarize_run_view(view: object, listed: dict) -> dict | None:
    """A run view's summary for the line map, or None when the value is not a run view."""
    if not _is_object(view) or view.get("spec") != "run-view/1":
        return None
    rounds: dict[int, dict] = {}

    def round_for(number: int) -> dict:
        if number not in rounds:
            rounds[number] = {"round": number, "at": None, "outcome": None, "findings": None, "verdicts": {}}
        return rounds[number]

    for label, fields in _view_items(view, "reviews"):
        number = _round_number(fields.get("Round"))
        if number is None:
            continue
        entry = round_for(number)
        verdict = fields.get("Verdict")
        if label != "Declared review round" and label and verdict:
            entry["verdicts"][_clip(label)] = _clip(outcome_word(verdict) or verdict)
    for label, fields in _view_items(view, "evidence"):
        if label != "review.round.closed":
            continue
        closed = _observation(fields)
        number = _round_number(closed.get("round"))
        if number is None:
            continue
        entry = round_for(number)
        entry["at"] = fields.get("Reported at")
        entry["outcome"] = outcome_word(closed.get("outcome"))
        entry["findings"] = findings_of(closed.get("findings"))
    # Work still running is the latest activity as much as the attempts already finished.
    timed = [(label, fields, fields.get("Last observed")) for label, fields in
             _view_items(view, "work") + _view_items(view, "activity-history")]
    timed = [entry for entry in timed if entry[2] is not None and _milliseconds(entry[2]) is not None]
    timed.sort(key=lambda entry: _milliseconds(entry[2]))
    latest = timed[-1] if timed else None
    ordered = [rounds[number] for number in sorted(rounds)]
    activity = None
    if latest is not None:
        label, fields, at = latest
        words = " · ".join(part for part in (fields.get("Phase"), fields.get("State")) if part)
        activity = {"label": _clip(words or label), "at": at}
    return {
        "runId": _text(listed.get("runId")),
        "ticket": None,
        "open": listed.get("open") if isinstance(listed.get("open"), bool) else None,
        "status": _text(listed.get("status")),
        "startedAt": None,
        "lastAt": latest[2] if latest is not None else None,
        "durationSeconds": _count(listed.get("durationSeconds")),
        "rounds": ordered[-1]["round"] if ordered else None,
        "findings": None,
        "roundDetail": ordered[-ROUNDS_KEPT:],
        "waits": [_note(label, fields) for label, fields in _view_items(view, "waiting")[:NOTES_KEPT]],
        "work": [_note(fields.get("Phase") or label, fields) for label, fields in _view_items(view, "work")[:NOTES_KEPT]],
        "activity": activity,
    }


def _reports_section(view: object) -> list[dict]:
    if not _is_object(view) or not isinstance(view.get("sections"), list):
        return []
    section = next((entry for entry in view["sections"] if _is_object(entry) and entry.get("id") == "reports"), None)
    items = section.get("items") if section is not None else None
    return [item for item in items if _is_object(item)] if isinstance(items, list) else []


def _available(item: dict) -> bool:
    fields = item.get("fields") if isinstance(item.get("fields"), list) else []
    availability = next((field for field in fields if _is_object(field) and field.get("label") == "Availability"), None)
    return availability is not None and availability.get("value") == "referenced"


def report_references(view: object) -> dict[int, list[str | None]]:
    """A run view's round report references by round: each is the attachment to read, or None when the
    run marks it unavailable. Brief and result references are never round reports."""
    references: dict[int, list[str | None]] = {}
    for item in _reports_section(view):
        matched = re.fullmatch(r"report-round-([0-9]+)", _text(item.get("id")) or "")
        if not matched:
            continue
        artifact_id = _text(item.get("artifactId")) if _available(item) else None
        references.setdefault(int(matched.group(1)), []).append(artifact_id)
    return references


def _referenced_artifacts(view: object) -> set[str]:
    """Every attachment the run view marks referenced, whatever its report."""
    return {item["artifactId"] for item in _reports_section(view) if _text(item.get("artifactId")) and _available(item)}


def finding_states(view: object) -> dict[str, str]:
    """Each finding's latest state, from the run view's finding history in the order the run holds it."""
    states: dict[str, str] = {}
    if _is_object(view):
        for label, fields in _view_items(view, "finding-history"):
            if label and fields.get("State"):
                states[label] = fields["State"]
    return states


def _reading_bytes(reading: object) -> bytes | None:
    """A ``runs artifact --json`` reading's bytes, when they match their digest."""
    if not _is_object(reading) or not _is_object(reading.get("metadata")) or not isinstance(reading.get("base64"), str):
        return None
    try:
        data = base64.b64decode(reading["base64"])
    except (binascii.Error, ValueError):
        return None
    return data if hashlib.sha256(data).hexdigest() == reading["metadata"].get("digest") else None


def _report_from(reading: object, run_id: str | None, number: int, specs: list[str]) -> dict | None:
    """The reading as this round's report: one of the configured specs, naming this run, this round and the
    capture's own round id and candidate tree. Anything else is None."""
    data = _reading_bytes(reading)
    if data is None:
        return None
    metadata = reading["metadata"]
    try:
        report = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    if (not _is_object(report) or report.get("spec") not in specs or report.get("runId") != run_id
            or not _number_equal(report.get("round"), number) or not _number_equal(metadata.get("round"), number)
            or _text(report.get("roundId")) is None or report.get("roundId") != metadata.get("roundId")
            or _text(report.get("candidateTreeSha")) is None
            or report.get("candidateTreeSha") != metadata.get("candidateTreeSha")):
        return None
    return report


_issue = review_projection.issue


def _raised(report: dict, states: dict[str, str]) -> list[dict]:
    raised = []
    for note in report.get("raised") if isinstance(report.get("raised"), list) else ():
        if not _is_object(note):
            continue
        identifier, lens = _text(note.get("id")), _text(note.get("lens"))
        severity, said = _text(note.get("severity")), _text(note.get("summary"))
        if not (identifier and lens and severity and said):
            continue
        state = states.get(identifier) or RAISED_STATES.get(_text(note.get("state")) or "") or "unresolved"
        # How the report filed it stays beside the state the run last observed.
        raised.append({"id": _clip(identifier), "lens": _clip(lens), "severity": severity,
                       "summary": _plain(said)[:SUMMARY_LENGTH], "state": _clip(state),
                       "filed": "deferred" if note.get("state") == "deferred" else "open",
                       "deferredIssue": _issue(note.get("deferredIssue"))})
    return raised[:REPORT_NOTES_KEPT]


def _settled(report: dict) -> list[dict]:
    settled = []
    for note in report.get("resolved") if isinstance(report.get("resolved"), list) else ():
        if not _is_object(note):
            continue
        identifier, state, fix = _text(note.get("id")), _text(note.get("state")), _text(note.get("fixCommit"))
        if identifier and state:
            settled.append({"id": _clip(identifier), "state": _clip(state),
                            "fixCommit": fix if fix and COMMIT.fullmatch(fix) else None,
                            "deferredIssue": _issue(note.get("deferredIssue"))})
    return settled[:REPORT_NOTES_KEPT]


def _brief_text(data: bytes) -> dict:
    """A brief or result as page text: at most 64 KiB, cut at a character boundary, shortened beyond."""
    shortened = len(data) > TEXT_LIMIT_BYTES
    if shortened:
        cut = TEXT_LIMIT_BYTES
        while cut > TEXT_LIMIT_BYTES - 3 and data[cut] & 0xC0 == 0x80:
            cut -= 1
        data = data[:cut]
    return {"text": data.decode("utf-8", "replace"), "shortened": shortened}


def with_round_reports(summary: dict, view: object, readings: dict[str, object], specs: list[str]) -> dict:
    """The summary with each round's report attached. ``readings`` holds each attachment's
    ``runs artifact --json`` output, or None where the read failed. Of a round's references that read
    as its report, the one whose spec comes first in ``specs`` wins; a round whose references all fail
    is marked ``detailsUnavailable``; a round with no reference is left as it is. A report's ``briefs``
    name the attachments that hold what each lens was told and returned; each becomes its text, None
    when not recorded, or ``{"unavailable": true}`` when it cannot be read."""
    references = report_references(view)
    states = finding_states(view)
    referenced = _referenced_artifacts(view)
    detail = []
    for entry in summary["roundDetail"]:
        number = entry.get("round")
        found = references.get(number) if number is not None else None
        if not found:
            detail.append(entry)
            continue
        reports = [_report_from(readings.get(artifact), summary["runId"], number, specs) for artifact in found if artifact]
        reports = [report for report in reports if report is not None]
        if not reports:
            detail.append({**entry, "detailsUnavailable": True})
            continue
        report = min(reports, key=lambda candidate: specs.index(candidate["spec"]))
        attached = {**entry, "raised": _raised(report, states), "settled": _settled(report)}
        if _is_object(report.get("briefs")):
            briefs = {}
            for lens, pair in report["briefs"].items():
                pair = pair if _is_object(pair) else {}
                briefs[lens] = {}
                for part in ("brief", "result"):
                    artifact = _text(pair.get(part))
                    if artifact is None:
                        briefs[lens][part] = None
                        continue
                    data = _reading_bytes(readings.get(artifact)) if artifact in referenced else None
                    briefs[lens][part] = _brief_text(data) if data is not None else {"unavailable": True}
            attached["briefs"] = briefs
        detail.append(attached)
    return {**summary, "roundDetail": detail}


def _artifact_ids(view: object) -> list[str]:
    """The attachments a round needs: its report references, in order, once each."""
    ids = []
    for found in report_references(view).values():
        for artifact in found:
            if artifact and artifact not in ids:
                ids.append(artifact)
    return ids


def _brief_ids(report: dict) -> list[str]:
    briefs = report.get("briefs")
    ids = []
    for pair in briefs.values() if _is_object(briefs) else ():
        for part in ("brief", "result"):
            artifact = _text(pair.get(part)) if _is_object(pair) else None
            if artifact and artifact not in ids:
                ids.append(artifact)
    return ids


# Collecting runs


def named_runs(document: object) -> list[str]:
    """The run ids the record's queue and planned elements name, once each, in order."""
    state = document.get("state") if _is_object(document) and _is_object(document.get("state")) else {}
    named = []
    for key in ("queue", "planned"):
        for item in state.get(key) if isinstance(state.get(key), list) else ():
            run_id = item.get("runId") if _is_object(item) else None
            if isinstance(run_id, str) and run_id and run_id not in named:
                named.append(run_id)
    return named


class Product:
    """The configured ``runs`` command, bounded per command and by one deadline for the whole render."""

    def __init__(self, argv: list[str], timeout: float, scrub: list[str], cwd: Path, deadline: float):
        self.argv, self.timeout, self.scrub, self.cwd, self.deadline = argv, timeout, scrub, cwd, deadline
        self.late = False

    def __call__(self, *args: str) -> object | None:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.late = True
            return None
        limit = min(self.timeout, remaining)
        try:
            return views_common.run_json([*self.argv, *args], timeout=limit, scrub=self.scrub, cwd=self.cwd)
        except RunUnavailable:
            # A run with any failed read is read again next render, not kept with that failure.
            self.late = True
            return None


def _unavailable(run_id: str) -> dict:
    return {"runId": run_id, "unavailable": True}


def _read_run(product: Product, run_id: str, row: dict, specs: list[str]) -> dict | None:
    view = product("runs", "view", run_id, "--json")
    summary = summarize_run_view(view, row)
    if summary is None:
        return None
    readings = {artifact: product("runs", "artifact", run_id, artifact, "--json")
                for artifact in _artifact_ids(view)}
    # Each report's briefs and results are read once, after the reports that name them.
    for number, found in report_references(view).items():
        for artifact in found:
            report = _report_from(readings.get(artifact), summary["runId"], number, specs) if artifact else None
            for brief in _brief_ids(report) if report is not None else ():
                if brief not in readings and brief in _referenced_artifacts(view):
                    readings[brief] = product("runs", "artifact", run_id, brief, "--json")
    return with_round_reports(summary, view, readings, specs)


def native_review_summaries(document: dict) -> dict:
    """Project verified state observations into the existing cards; never invent a run."""
    observed = document.get("reviewEvidence", {})
    summaries = {}
    for subject, observation in observed.items() if isinstance(observed, dict) else ():
        if not isinstance(observation, dict) or observation.get("unavailable"):
            summaries[subject] = {"unavailable": True}
            continue
        try:
            if not isinstance(observation.get("digest"), str) or not re.fullmatch(r"[0-9a-f]{64}", observation["digest"]):
                raise ValueError("invalid review digest")
            review_state.validate_review_outcomes(observation.get("outcomes"), subject, observation.get("candidateRef"))
            if len(embed(observation).encode("utf-8")) > review_state.REVIEW_ARTIFACT_LIMIT:
                raise ValueError("oversized review observation")
            journal = document.get("journal", [])
            if not isinstance(journal, list) or any(not isinstance(entry, dict) for entry in journal):
                raise ValueError("malformed review journal")
            events = [entry for entry in journal if entry.get("subject") == subject
                      and entry.get("kind") in ("review.round", *REVIEW_KEPT)]
            if any(type(entry.get("id")) is not int or not 0 < entry["id"] <= SAFE_INTEGER for entry in events):
                raise ValueError("malformed review journal boundary")
            evidence = next((entry for entry in reversed(events) if entry["kind"] in REVIEW_KEPT), None)
            boundary = max((entry.get("id", 0) for entry in events), default=0)
            if evidence is not None and (_kept_review(evidence) != {
                    "digest": observation["digest"], "candidateRef": observation["candidateRef"]}
                    or evidence.get("id", 0) != boundary):
                raise ValueError("review observation is stale")
        except (review_state.StateError, ValueError, TypeError, UnicodeError, RecursionError):
            summaries[subject] = {"unavailable": True}
            continue
        carried = observation.get("carried")
        if carried is not None and not (isinstance(carried, dict) and set(carried) == {"from", "to", "note"}
                                        and all(isinstance(carried[key], str) and carried[key] for key in carried)):
            summaries[subject] = {"unavailable": True}
            continue
        rounds = review_projection.round_detail(observation.get("outcomes", []))
        summaries[subject] = {"observationKey": subject + ":" + observation["digest"],
                              "digest": observation["digest"],
                              "journalId": boundary,
                              "candidateRef": observation["candidateRef"], "roundDetail": rounds,
                              "observational": True, "open": False,
                              # The lead carried the evidence to a later head: shown as carried, never as its review.
                              **({"carried": dict(carried)} if carried is not None else {})}
    return summaries


def collect_runs(document: object, config: dict, root: Path, cache_path: Path, deadline: float) -> dict:
    """Each named run's summary, or its unavailability, keyed by run id. A run is read only when the
    inventory shows it changed since its cached summary; a run read past the deadline stays uncached."""
    named = named_runs(document)
    argv = views_common.runs_argv(config, root)
    if not named or argv is None:
        return {}
    product = Product(argv, config["runs"]["timeoutSeconds"], config["scrubEnv"], root, deadline)
    specs = config["findings"]["reportSpecs"]
    inventory = product("runs", "list", "--json")
    if not _is_object(inventory) or not isinstance(inventory.get("runs"), list):
        return {run_id: _unavailable(run_id) for run_id in named}
    rows = {row["runId"]: row for row in inventory["runs"] if _is_object(row) and isinstance(row.get("runId"), str)}
    cached = views_common.read_runs_cache(cache_path)
    kept, runs, unread = {}, {}, []
    for run_id in named:
        row = rows.get(run_id)
        if row is None:
            runs[run_id] = _unavailable(run_id)
            continue
        size = row.get("bytes") if _count(row.get("bytes")) is not None else None
        hit = cached.get(run_id)
        # A summary is reused only while the run is unchanged and the report specs it was read with still apply.
        if (size is not None and _is_object(hit) and _number_equal(hit.get("bytes"), size) and hit.get("reportSpecs") == specs
                and _is_object(hit.get("summary"))):
            # An unchanged run keeps its summary; only the inventory's own facts move with time.
            summary = {**hit["summary"], "open": row.get("open") if isinstance(row.get("open"), bool) else None,
                       "status": _text(row.get("status")), "durationSeconds": _count(row.get("durationSeconds"))}
            kept[run_id] = {"bytes": size, "reportSpecs": specs, "summary": summary}
            runs[run_id] = summary
            continue
        unread.append((run_id, row, size))

    def read(item: tuple) -> tuple:
        run_id, row, _ = item
        # Each run reads through its own product, so one run's late read never marks another's.
        own = Product(argv, config["runs"]["timeoutSeconds"], config["scrubEnv"], root, deadline)
        return _read_run(own, run_id, row, specs), own.late

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        for (run_id, _, size), (summary, late) in zip(unread, pool.map(read, unread)):
            if summary is None:
                runs[run_id] = _unavailable(run_id)
                continue
            if size is not None and not late:
                kept[run_id] = {"bytes": size, "reportSpecs": specs, "summary": summary}
            runs[run_id] = summary
    views_common.write_runs_cache(cache_path, kept)
    return {run_id: runs[run_id] for run_id in named}


def _texts(runs: dict, named: list[str]):
    """Every brief and result text slot, newest round first: (run id, round index, lens, part)."""
    for run_id in reversed(named):
        summary = runs.get(run_id)
        detail = summary.get("roundDetail") if _is_object(summary) and not summary.get("unavailable") else None
        for index in reversed(range(len(detail))) if isinstance(detail, list) else ():
            briefs = detail[index].get("briefs") if _is_object(detail[index]) else None
            for lens in briefs if _is_object(briefs) else ():
                for part in ("brief", "result"):
                    if _is_object(briefs[lens]) and _is_object(briefs[lens].get(part)) and "text" in briefs[lens][part]:
                        yield run_id, index, lens, part


def within_budget(runs: dict, named: list[str], budget: int = PAGE_BUDGET_BYTES) -> dict:
    """The runs as the page embeds them, within the page budget: run summaries first, the oldest stops'
    runs unavailable when they alone are over it; then brief and result texts from the newest round
    backwards, each one past the budget unavailable."""
    runs = copy.deepcopy(runs)
    texts = {}
    for slot in list(_texts(runs, named)):
        run_id, index, lens, part = slot
        holder = runs[run_id]["roundDetail"][index]["briefs"][lens]
        texts[slot] = holder[part]
        holder[part] = {"unavailable": True}
    size = len(embed(runs).encode("utf-8"))
    for run_id in named:
        if size <= budget:
            break
        if run_id in runs and not runs[run_id].get("unavailable"):
            # Each run is measured once; swapping it for its unavailability changes the page by the difference.
            unavailable = _unavailable(runs[run_id]["runId"]) if runs[run_id].get("runId") else {"unavailable": True}
            size -= len(embed(runs[run_id]).encode("utf-8")) - len(embed(unavailable).encode("utf-8"))
            runs[run_id] = unavailable
    for slot in _texts_order(texts, named):
        run_id, index, lens, part = slot
        if runs.get(run_id, {}).get("unavailable"):
            continue
        grown = len(embed(texts[slot]).encode("utf-8")) - len(embed({"unavailable": True}).encode("utf-8"))
        if size + grown <= budget:
            runs[run_id]["roundDetail"][index]["briefs"][lens][part] = texts[slot]
            size += grown
    return runs


def _texts_order(texts: dict, named: list[str]) -> list:
    rank = {run_id: position for position, run_id in enumerate(named)}
    return sorted(texts, key=lambda slot: (-rank.get(slot[0], 0), -slot[1]))


# Links


COMMIT_ID = re.compile(r"^[0-9a-f]{40}$")
# A commit named in words, cut short as a person writes one: seven or more hex digits, at least one of them a number.
SHORT_COMMIT = re.compile(r"\b(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7,39}\b")
# The entry that says a review was kept: review.recorded, with its digest and reviewed commit as facts.
REVIEW_KEPT = ("review.recorded",)


def _kept_review(entry: dict) -> object:
    data = entry.get("data")
    if entry.get("kind") == "review.recorded" and isinstance(data, dict):
        return {"digest": data.get("digest"), "candidateRef": data.get("candidateRef")}
    return None


def _facts_named(value: object, commits: list, changes: list) -> None:
    """The commits and change requests a journal entry's facts name, by the registry's types: a commit is a full id, and a
    change request is the value of a changeRequest field. A commit that a fact's words name cut short is taken too."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "changeRequest" and isinstance(inner, str):
                changes.append(inner)
            else:
                _facts_named(inner, commits, changes)
    elif isinstance(value, list):
        for inner in value:
            _facts_named(inner, commits, changes)
    elif isinstance(value, str) and COMMIT_ID.match(value):
        commits.append(value)
    elif isinstance(value, str):
        # Words that name a commit cut short, such as a decision's text: the forge opens a short id as it does a full one.
        commits.extend(SHORT_COMMIT.findall(value))


# A review note's reference to a file's lines, as the words mark it: in parentheses, one or several, "(path:12-18)".
FILE_REFS = re.compile(r"\(([\w./-]+:\d+(?:-\d+)?(?:,\s*[\w./-]+:\d+(?:-\d+)?)*)\)")
FILE_REF = re.compile(r"([\w./-]+):(\d+)(?:-\d+)?")
FILE_LINKS_MAX = 2000
TREE_TIMEOUT_SECONDS = 5


def _review_words(runs: dict, reviews: dict | None, plan: dict | None):
    """Each review note's words with the commit they were written about: a raised finding's at the round's reviewed
    commit, a settled note's resolution at its fix."""
    summaries = [*runs.values(), *(reviews.values() if isinstance(reviews, dict) else ())]
    planned = plan.get("plan") if _is_object(plan) and _is_object(plan.get("plan")) else None
    review = planned.get("planReview") if planned and _is_object(planned.get("planReview")) else None
    rounds = [entry for summary in summaries if _is_object(summary) for entry in summary.get("roundDetail") or []]
    rounds += list(review.get("rounds") or []) if review else []
    for entry in rounds:
        if not _is_object(entry):
            continue
        for note in entry.get("raised") if isinstance(entry.get("raised"), list) else ():
            if _is_object(note):
                yield entry.get("candidateRef"), note.get("summary")
        for note in entry.get("settled") if isinstance(entry.get("settled"), list) else ():
            if _is_object(note):
                yield note.get("fixCommit"), note.get("resolution")


def file_links(runs: dict, reviews: dict | None, plan: dict | None, forge: dict | None,
               repository: Path | None) -> dict:
    """The files review notes refer to, each opened at its line in the commit the words were written about, by
    "<commit> <reference as written>". A reference names a file the commit holds, by its path from the repository's
    root or, failing that, by a path only one of its files ends with; a reference that names no file, or several,
    stays words. Nothing is linked without a forge fileUrl or the repository to read the commits from."""
    if repository is None or forge is None or not forge.get("fileUrl"):
        return {}
    trees: dict[str, list[str] | None] = {}

    def tree(sha: str) -> list[str] | None:
        if sha not in trees:
            try:
                listed = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", sha, "--"], cwd=repository,
                                        capture_output=True, timeout=TREE_TIMEOUT_SECONDS)
                trees[sha] = (listed.stdout.decode("utf-8", "replace").split("\0")
                              if listed.returncode == 0 else None)
            except (OSError, subprocess.SubprocessError):
                trees[sha] = None
        return trees[sha]

    links: dict[str, str] = {}
    for sha, words in _review_words(runs, reviews, plan):
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{7,40}", sha) or not isinstance(words, str):
            continue
        for group in FILE_REFS.findall(words):
            for ref in re.split(r",\s*", group):
                key = f"{sha} {ref}"
                found = FILE_REF.fullmatch(ref)
                if key in links or not found or len(links) >= FILE_LINKS_MAX:
                    continue
                paths = tree(sha)
                if paths is None:
                    continue
                path = found.group(1).removeprefix("./")
                named = [path] if path in paths else [each for each in paths if each.endswith("/" + path)]
                if len(named) == 1:
                    href = views_common.file_link(sha, named[0], found.group(2), forge)
                    if href:
                        links[key] = href
    return links


def page_links(document: object, runs: dict, config: dict, reviews: dict | None = None, *,
               plan: dict | None = None, repository: Path | None = None) -> dict:
    """The links the page may open, worked out here so the page holds no link rules of its own:
    ticket ids by key, change requests by value, and by hash the fix commits, the commits a round reviewed and those the
    journal's facts name."""
    state = document.get("state") if _is_object(document) and _is_object(document.get("state")) else {}
    keys, changes, commits = [], [], []
    meta = state.get("meta") if _is_object(state.get("meta")) else {}
    keys.append(meta.get("trackerParent"))
    commits.append(meta.get("baseHead"))
    for key in ("queue", "planned"):
        for item in state.get(key) if isinstance(state.get(key), list) else ():
            if _is_object(item):
                keys.append(item.get("subject"))
                changes.append(item.get("changeRequest"))
    for item in state.get("followups") if isinstance(state.get("followups"), list) else ():
        if _is_object(item):
            keys.extend((item.get("reference"), item.get("id")))
    for item in state.get("outside") if isinstance(state.get("outside"), list) else ():
        if _is_object(item):
            keys.append(item.get("subject"))
    # A sibling delivery's stories are tickets of the same parent, drawn in its group.
    for row in state.get("siblings") if isinstance(state.get("siblings"), list) else ():
        for item in row.get("stories") if _is_object(row) and isinstance(row.get("stories"), list) else ():
            if _is_object(item):
                keys.append(item.get("subject"))
    journal = document.get("journal") if _is_object(document) else None
    for entry in journal if isinstance(journal, list) else ():
        if _is_object(entry):
            keys.append(entry.get("subject"))
            # An entry's facts: each commit and change request they name opens on the forge, from the words that name it.
            _facts_named(entry.get("data"), commits, changes)
    for summary in [*runs.values(), *(reviews.values() if isinstance(reviews, dict) else ())]:
        for entry in summary.get("roundDetail", []) if _is_object(summary) else ():
            if _is_object(entry):
                commits.append(entry.get("candidateRef"))
            for note in entry.get("settled", []) if _is_object(entry) else ():
                if _is_object(note):
                    commits.append(note.get("fixCommit"))
    forges = config["forges"]
    issues = {key: href for key in keys if isinstance(key, str)
              for href in [views_common.issue_link(key, config["tracker"])] if href}
    pulls = {}
    for value in changes:
        if isinstance(value, str) and value not in pulls:
            identity = views_common.change_request_identity(value, forges)
            if identity:
                pulls[value] = {"label": "#" + identity["number"], "href": identity["href"],
                                "repository": identity["repository"]}
    fixes = {sha: href for sha in commits if isinstance(sha, str)
             for href in [views_common.commit_link(sha, forges[0] if forges else None)] if href}
    links = {"issues": issues, "changes": pulls, "commits": fixes}
    # Only a page made where the commits can be read links files; the key is left out otherwise.
    files = file_links(runs, reviews, plan, forges[0] if forges else None, repository)
    if files:
        links["files"] = files
    return links


def _renderer_output(binding: dict, subcommand: str) -> str | None:
    """The output of the binding's ``render.py <subcommand>`` renderer, when it declares one."""
    state = binding.get("state") if _is_object(binding) else None
    for renderer in state.get("renderers", []) if _is_object(state) and isinstance(state.get("renderers"), list) else ():
        argv = renderer.get("argv") if _is_object(renderer) else None
        if (isinstance(argv, list) and subcommand in argv
                and any(isinstance(part, str) and PurePosixPath(part).name == SCRIPT for part in argv)
                and isinstance(renderer.get("output"), str)):
            return renderer["output"]
    return None


# The history


def _unknown_summary(run_id: str | None) -> dict:
    return {"runId": run_id, "ticket": None, "open": None, "status": None, "startedAt": None, "lastAt": None,
            "durationSeconds": None, "rounds": None, "findings": None, "roundDetail": []}


def summarize_run_export(exported: object) -> dict | None:
    """A run export's summary for the history, or None when the value is not a run export."""
    if not _is_object(exported) or not isinstance(exported.get("spec"), str) or not exported["spec"].startswith("delivery-run-export/"):
        return None
    summary = exported.get("summary") if _is_object(exported.get("summary")) else {}
    readout = exported.get("readout") if _is_object(exported.get("readout")) else {}
    events = [event for event in exported.get("events", []) if _is_object(event)] if isinstance(exported.get("events"), list) else []
    detail = []
    for event in events:
        if event.get("kind") != "review.round.closed":
            continue
        payload = event.get("payload") if _is_object(event.get("payload")) else {}
        detail.append({"round": _count(payload.get("round")), "at": _text(event.get("at")),
                       "outcome": outcome_word(payload.get("outcome")), "findings": findings_of(payload.get("findings"))})
    return {
        "runId": _text(exported.get("runId")),
        "ticket": _text(summary.get("ticket")),
        "open": summary.get("open") if isinstance(summary.get("open"), bool) else None,
        "status": _text(readout.get("status")),
        "startedAt": _text(summary.get("startedAt")),
        "lastAt": _text(summary.get("lastAt")),
        "durationSeconds": _count(summary.get("durationSeconds")),
        "rounds": _count(summary.get("roundsClosed")),
        "findings": findings_of(summary.get("findings")),
        "roundDetail": detail,
    }


def _branch_ticket(branch: str | None, tracker: dict | None) -> str | None:
    """The tracker key a branch name carries, found by the key pattern without its anchors, in either case."""
    if branch is None or tracker is None or not tracker.get("keyPattern"):
        return None
    pattern = tracker["keyPattern"]
    try:
        found = re.search(pattern.removeprefix("^").removesuffix("$"), branch, re.IGNORECASE)
    except re.error:
        return None
    key = found.group(0).upper() if found else None
    return key if key is not None and re.fullmatch(pattern.removeprefix("^").removesuffix("$"), key, re.IGNORECASE) else None


def _legacy_summary(record: dict, tracker: dict | None) -> dict:
    """An older delivery telemetry record (``schemaVersion: 1``), from before runs, as a summary."""
    loop = record.get("reviewLoop") if _is_object(record.get("reviewLoop")) else {}
    return {**_unknown_summary(None), "ticket": _branch_ticket(_text(record.get("branch")), tracker), "open": False,
            "status": _text(record.get("status")), "lastAt": _text(record.get("generatedAt")),
            "rounds": _count(loop.get("iterationCount")), "findings": findings_of(loop.get("findingCounts"))}


def deliveries_of(document: object) -> dict[str, dict]:
    """The deliveries the record names, by run id: its headline, tracker parent and the element's subject."""
    state = document.get("state") if _is_object(document) and _is_object(document.get("state")) else {}
    meta = state.get("meta") if _is_object(state.get("meta")) else {}
    found: dict[str, dict] = {}
    for key in ("queue", "planned"):
        for element in state.get(key) if isinstance(state.get(key), list) else ():
            run_id = _text(element.get("runId")) if _is_object(element) else None
            if run_id and run_id not in found:
                found[run_id] = {"headline": _text(meta.get("headline")), "parent": _text(meta.get("trackerParent")),
                                 "subject": _text(element.get("subject"))}
    return found


def _export_files(config: dict, root: Path) -> list[tuple[str, str]]:
    """The export directory's JSON files and their text, by name, skipping the configured patterns."""
    exports = config.get("exports")
    if exports is None:
        return []
    folder = root / exports["directory"]
    try:
        names = sorted(entry.name for entry in folder.iterdir() if entry.name.endswith(".json") and entry.is_file())
    except OSError:
        return []
    files = []
    for name in names:
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in exports["ignore"]):
            continue
        try:
            files.append((name, (folder / name).read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            files.append((name, ""))
    return files


def _history_order(row: dict) -> tuple:
    at = _milliseconds(row["summary"].get("lastAt") or row["summary"].get("startedAt"))
    return (at is None, -(at or 0), row["key"])


def collect_history(document: object, config: dict, root: Path, cache_path: Path, deadline: float, as_of: str) -> dict:
    """The history: each listed run's summary from ``runs show`` (reused from the cache while the inventory shows
    it unchanged), then each export not already listed, newest first."""
    notes: list[str] = []
    rows: dict[str, dict] = {}
    deliveries = deliveries_of(document)

    def row(key: str, source: str, summary: dict, *, file: str | None = None, label: str | None = None,
            note: str | None = None) -> None:
        rows[key] = {"key": key, "delivery": deliveries.get(summary.get("runId") or key), "source": source,
                     "file": file, "label": label, "note": note, "summary": summary}

    argv = views_common.runs_argv(config, root)
    if argv is not None:
        product = Product(argv, config["runs"]["timeoutSeconds"], config["scrubEnv"], root, deadline)
        inventory = product("runs", "list", "--json")
        readable = _is_object(inventory) and isinstance(inventory.get("runs"), list)
        if not readable:
            notes.append("The product's run list could not be read; only the tracked exports are listed."
                         if config.get("exports") else "The product's run list could not be read.")
        listed = [entry for entry in inventory["runs"] if _is_object(entry) and _text(entry.get("runId"))] if readable else []
        cached = views_common.read_runs_cache(cache_path)
        kept = {}

        def fresh(entry: dict) -> bool:
            size, hit = entry.get("bytes"), cached.get(entry["runId"])
            return (_count(size) is not None and _is_object(hit) and _number_equal(hit.get("bytes"), size)
                    and _is_object(hit.get("summary")))

        unread = [entry["runId"] for entry in listed if not fresh(entry)]
        with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
            shown = dict(zip(unread, pool.map(lambda run_id: product("runs", "show", run_id, "--json"), unread)))
        for entry in listed:
            run_id = entry["runId"]
            size = entry.get("bytes") if _count(entry.get("bytes")) is not None else None
            if run_id not in shown:
                summary = cached[run_id]["summary"]
            else:
                summary = summarize_run_export(shown[run_id])
            if summary is not None:
                if size is not None:
                    kept[run_id] = {"bytes": size, "summary": summary}
                row(run_id, "product", {**summary, "runId": run_id})
                continue
            row(run_id, "product", {**_unknown_summary(run_id),
                                    "open": entry.get("open") if isinstance(entry.get("open"), bool) else None,
                                    "status": _text(entry.get("status")),
                                    "durationSeconds": _count(entry.get("durationSeconds"))},
                note="Its run could not be read from the product.")
        # An unreadable inventory leaves the cache as it was, so the next render need not read every run again.
        if readable:
            views_common.write_runs_cache(cache_path, kept)

    for name, body in _export_files(config, root):
        named = re.fullmatch(r"(run-[A-Za-z0-9_-]+)\.json", name)
        named = named.group(1) if named else None
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, RecursionError):
            if (named or name) not in rows:
                row(named or name, "export", _unknown_summary(named), file=name, note="This export could not be read.")
            continue
        summary = summarize_run_export(parsed)
        if summary is not None:
            key = summary["runId"] or named or name
            if key not in rows:
                row(key, "export", {**summary, "runId": summary["runId"] or named}, file=name)
        elif _is_object(parsed) and _number_equal(parsed.get("schemaVersion"), 1) and _text(parsed.get("branch")):
            row(name, "telemetry", _legacy_summary(parsed, config["tracker"]), file=name, label=_text(parsed.get("branch")))
        else:
            row(name, "export", _unknown_summary(None), file=name, note="This file is not a run export.")
    return {"asOf": as_of, "rows": sorted(rows.values(), key=_history_order), "notes": notes}


def is_absent(document: object) -> bool:
    """Whether the document is the live server's word that there is no record."""
    return _is_object(document) and document.get("spec") == ABSENT_SPEC


def _payload(event: dict) -> dict:
    return event["payload"] if _is_object(event.get("payload")) else {}


def _stage_of(payload: dict) -> str | None:
    """The stage an activity marks: an activity named stage-<name> whose phase is that stage, or None."""
    activity, phase = _text(payload.get("activityId")), _text(payload.get("phase"))
    return phase if activity is not None and activity.startswith("stage-") and phase in STAGES else None


def _cost(value: object) -> dict | None:
    if not _is_object(value):
        return None
    return {"unit": _text(value.get("unit")), "total": _count(value.get("total")), "coverage": _text(value.get("coverage"))}


def run_of_events(exported: object) -> dict | None:
    """What the runs page shows of a run, from its exported events: its stages in first-entry order and the current
    one, its current activity, its unresolved waits, gates, decisions, blockers, change request, result, and the run
    its start displaced. None when the value is not a run export."""
    summary = summarize_run_export(exported)
    if summary is None:
        return None
    events = sorted((event for event in exported.get("events", []) if _is_object(event)) if isinstance(exported.get("events"), list) else (),
                    key=lambda event: _count(event.get("seq")) or 0)
    stages: list[str] = []
    entered: list[str] = []
    # Each activity still open, by id, in the order it last moved: the current one is the last.
    running: dict[str, dict] = {}
    waits: dict[str, dict] = {}
    gates, decisions, blockers = [], [], []
    change, result, displaces = None, None, None
    for event in events:
        kind, payload = event.get("kind"), _payload(event)
        if kind == "run.started":
            displaces = _text(payload.get("displacedRunId")) or displaces
        elif kind == "activity.observed":
            stage, state = _stage_of(payload), _text(payload.get("state"))
            if stage is not None:
                if stage not in stages:
                    stages.append(stage)
                if stage in entered:
                    entered.remove(stage)
                if state not in ENDED_STATES:
                    # The innermost stage open is the current one; one entered again is innermost again.
                    entered.append(stage)
            named = _text(payload.get("activityId")) or ""
            if state in ("queued", "running", "waiting"):
                previous = running.pop(named, None)
                # A later state that names no next step keeps the one it had.
                step = _text(payload.get("nextStep")) or (previous or {}).get("nextStep")
                running[named] = {"activityId": _text(payload.get("activityId")), "phase": _text(payload.get("phase")),
                                  "state": state, "nextStep": step, "at": _text(event.get("at"))}
            else:
                # An activity that ended hands back to the one it ran inside, still open.
                running.pop(named, None)
        elif kind == "wait.started" and _text(payload.get("waitId")):
            waits[payload["waitId"]] = {"waitId": payload["waitId"], "waitingOn": _text(payload.get("waitingOn")),
                                        "reason": _text(payload.get("reason")), "nextAction": _text(payload.get("nextAction")),
                                        "owner": _text(payload.get("owner")), "since": _text(event.get("at"))}
        elif kind == "wait.resolved" and _text(payload.get("waitId")):
            waits.pop(payload["waitId"], None)
        elif kind == "gate.reported":
            gates.append({"command": _text(payload.get("command")), "outcome": _text(payload.get("outcome")),
                          "durationMs": _count(payload.get("durationMs"))})
        elif kind == "decision.recorded":
            decisions.append({"fork": _text(payload.get("fork")), "choice": _text(payload.get("choice")),
                              "text": _text(payload.get("text")), "why": _text(payload.get("why"))})
        elif kind == "blocker.recorded":
            blockers.append({"code": _text(payload.get("code")), "summary": _text(payload.get("summary"))})
        elif kind == "pr.opened":
            change = _text(payload.get("url")) or change
        elif kind == "run.ended":
            cost = _cost(payload.get("cost")) or {"unit": None, "total": None, "coverage": None}
            result = {"result": _text(payload.get("result")), **cost}
    shown_waits = [{**wait, "needsYou": wait["waitingOn"] == "human"} for wait in waits.values()]
    return {"runId": summary["runId"], "ticket": summary["ticket"], "startedAt": summary["startedAt"],
            "lastAt": summary["lastAt"], "stages": stages, "currentStage": entered[-1] if entered else None,
            "activity": list(running.values())[-1] if running else None, "waits": shown_waits, "needsYou": any(wait["needsYou"] for wait in shown_waits),
            "gates": gates, "decisions": decisions, "blockers": blockers, "changeRequest": change, "result": result,
            "displaces": displaces}


def _listed_facts(row: dict) -> dict:
    return {"open": row.get("open") if isinstance(row.get("open"), bool) else None, "status": _text(row.get("status")),
            "current": row.get("current") is True, "durationSeconds": _count(row.get("durationSeconds"))}


def _read_page_run(product: Product, run_id: str, row: dict, specs: list[str]) -> dict | None:
    """A run as the runs page shows it, from ``runs show`` and ``runs view``, or None when either can't be read."""
    shown = run_of_events(product("runs", "show", run_id, "--json"))
    if shown is None:
        return None
    rounds = _read_run(product, run_id, row, specs)
    if rounds is None:
        return None
    return {**shown, "runId": run_id, "summary": rounds}


def _page_order(entry: dict) -> tuple:
    at = _milliseconds(entry.get("startedAt") if entry.get("section") == "now" else entry.get("lastAt") or entry.get("startedAt"))
    return (entry.get("section") != "now", at is None, -(at or 0), entry["runId"])


def collect_run_page(document: object, config: dict, root: Path, cache_path: Path, deadline: float) -> dict:
    """Every listed run as the runs page shows it, each read again only when the inventory shows it changed: open
    runs first, then ended ones and those a later start displaced, each newest first."""
    argv = views_common.runs_argv(config, root)
    if argv is None:
        return {"runs": [], "notes": []}
    product = Product(argv, config["runs"]["timeoutSeconds"], config["scrubEnv"], root, deadline)
    specs = config["findings"]["reportSpecs"]
    inventory = product("runs", "list", "--json")
    if not _is_object(inventory) or not isinstance(inventory.get("runs"), list):
        return {"runs": [], "notes": ["The product's run list could not be read."]}
    rows = [row for row in inventory["runs"] if _is_object(row) and _text(row.get("runId"))]
    pieces = {run_id: _text(item.get("subject")) for key in ("queue", "planned")
              for item in ((document.get("state") or {}).get(key) or [] if _is_object(document) and not is_absent(document)
                           and _is_object(document.get("state")) else [])
              if _is_object(item) for run_id in [_text(item.get("runId"))] if run_id}
    cached = views_common.read_runs_cache(cache_path)
    kept, read, unread = {}, {}, []
    for row in rows:
        size = row.get("bytes") if _count(row.get("bytes")) is not None else None
        hit = cached.get(row["runId"])
        if (size is not None and _is_object(hit) and _number_equal(hit.get("bytes"), size)
                and hit.get("reportSpecs") == specs and _is_object(hit.get("summary"))):
            kept[row["runId"]] = hit
            read[row["runId"]] = hit["summary"]
        else:
            unread.append(row)

    def one(row: dict) -> tuple:
        own = Product(argv, config["runs"]["timeoutSeconds"], config["scrubEnv"], root, deadline)
        return _read_page_run(own, row["runId"], row, specs), own.late

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        for row, (entry, late) in zip(unread, pool.map(one, unread)):
            size = row.get("bytes") if _count(row.get("bytes")) is not None else None
            if entry is None:
                continue
            if size is not None and not late:
                kept[row["runId"]] = {"bytes": size, "reportSpecs": specs, "summary": entry}
            read[row["runId"]] = entry
    views_common.write_runs_cache(cache_path, kept)
    displaced = {entry["displaces"]: run_id for run_id, entry in read.items() if entry.get("displaces")}
    shown = []
    for row in rows:
        run_id = row["runId"]
        facts = _listed_facts(row)
        entry = {**read[run_id], **facts} if run_id in read else {"runId": run_id, "unavailable": True, **facts}
        entry["displacedBy"] = displaced.get(run_id)
        # A run a later start displaced was left open: it is listed with the ended runs, never under Now.
        entry["section"] = "now" if facts["open"] is True and entry["displacedBy"] is None else "ended"
        entry["piece"] = pieces.get(run_id)
        shown.append(entry)
    return {"runs": sorted(shown, key=_page_order), "notes": []}


def run_page_within_budget(page: dict, budget: int = PAGE_BUDGET_BYTES) -> dict:
    """The runs page within its budget: ended runs give up their details first, oldest first, then open ones."""
    page = copy.deepcopy(page)
    size = len(embed(page).encode("utf-8"))
    ended = [entry for entry in page["runs"] if entry.get("section") == "ended"]
    current = [entry for entry in page["runs"] if entry.get("section") != "ended"]
    for entry in [*reversed(ended), *reversed(current)]:
        if size <= budget:
            break
        before = len(embed(entry).encode("utf-8"))
        kept = {name: entry.get(name) for name in ("runId", "section", "open", "status", "current", "startedAt", "lastAt",
                                                  "displacedBy", "piece")}
        entry.clear()
        entry.update({**kept, "clipped": True})
        size -= before - len(embed(entry).encode("utf-8"))
    return page


def _page_head(title: str, styles: str) -> list[str]:
    return ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="color-scheme" content="light dark">', '<meta name="delivery-state-live">',
            f"<title>{_html_text(title)}</title>", f'<link rel="stylesheet" href="{FONTS}">',
            f"<style>\n{styles}</style>", "</head>", "<body>"]


def plan_previews(given: str | None) -> list[dict]:
    """The plan previews the live server named, as the runs page lists them: at most PREVIEW_LIMIT objects, each with
    a ``live`` link to its server's address and a ``plan``, and a ``title`` and an https ``hosted`` link where given.
    Anything else, or a value that isn't such a list, is left out."""
    try:
        named = json.loads(given) if given else []
    except (ValueError, RecursionError):
        return []
    if not isinstance(named, list):
        return []

    def said(entry: dict, name: str) -> str | None:
        value = entry.get(name)
        return value if isinstance(value, str) and value.strip() and len(value) <= PREVIEW_TEXT_LIMIT else None

    previews = []
    for entry in named[:PREVIEW_LIMIT]:
        if not _is_object(entry):
            continue
        live, plan = said(entry, "live"), said(entry, "plan")
        if not (live and plan and PREVIEW_ADDRESS.fullmatch(live)):
            continue
        row = {"live": f"http://{live}/", "plan": plan}
        if said(entry, "title"):
            row["title"] = said(entry, "title")
        if (said(entry, "hosted") or "").startswith("https://"):
            row["hosted"] = said(entry, "hosted")
        previews.append(row)
    return previews


def render_runs(page: dict, config: dict, *, line_map: str | None, history: str | None, watched: str | None,
                as_of: str, own: str | None = None, previews: list[dict] | None = None) -> str:
    """The runs page. ``watched`` is what the live server said of the run store: watched, unwatched, or None. ``own``
    is this page's own output, which a live page reads itself again from, wherever it was opened. ``previews``, the
    plan previews being served, are left out of the page's view while there is none."""
    view = {"lineMap": line_map, "history": history, "own": own, "runs": config["runs"] is not None, "asOf": as_of,
            "watched": watched if watched in ("watched", "unwatched") else None, "lenses": config["lenses"],
            "links": page_links({}, {}, config) | {"changes": {
                entry["changeRequest"]: link for entry in page["runs"] if _text(entry.get("changeRequest"))
                for link in [views_common.change_request_identity(entry["changeRequest"], config["forges"])] if link}}}
    if previews:
        view["previews"] = previews
    return "\n".join([
        *_page_head("Runs", _asset("runs.css") + _asset("run-summary.css")),
        '<main id="app"></main>',
        f'<script type="application/json" id="delivery-run-page">{embed(page)}</script>',
        f'<script type="application/json" id="delivery-run-page-view">{embed(view)}</script>',
        f"<script>\n{_asset('page.js')}{_asset('run-summary.js')}{_asset('runs.js')}</script>",
        "</body>",
        "</html>",
        "",
    ])


# The page a view prints while there is no record: it says so, links to the runs page, and reloads once a record
# reaches it, so the live server's next render of the view takes its place.
_ABSENT_PROGRAM = """(function () {
  "use strict";
  var link = document.getElementById("runs-link");
  if (link && typeof location === "object" && /^https?:$/.test(location.protocol)) {
    link.setAttribute("href", "/view/" + link.getAttribute("data-output").split("/").map(encodeURIComponent).join("/"));
  }
  var store = globalThis.deliveryStateStore;
  if (store && typeof store.subscribe === "function") {
    try { store.subscribe(function () { location.reload(); }); } catch (error) { /* the page stays as it is */ }
  }
})();
"""


def render_absent(title: str, runs_page: str | None) -> str:
    """A view's page while there is no record: no delivery is under way, and the runs page is where runs show."""
    link = ""
    if runs_page is not None:
        href = "/".join(_url_segment(part) for part in runs_page.split("/"))
        link = (f'<p class="say"><a id="runs-link" href="{_html_attribute(href)}" '
                f'data-output="{_html_attribute(runs_page)}">See the runs</a></p>')
    return "\n".join([
        *_page_head(title, _asset("history.css")),
        '<main id="app"><div class="page">',
        f'<div class="kicker"><span>{_html_text(title)}</span></div>',
        '<h1 class="title">No delivery is under way.</h1>',
        *([link] if link else ['<p class="say">No runs page is configured.</p>']),
        "</div></main>",
        f"<script>\n{_ABSENT_PROGRAM}</script>",
        "</body>",
        "</html>",
        "",
    ])


def _url_segment(part: str) -> str:
    return urllib.parse.quote(part, safe="")


def history_within_budget(history: dict, budget: int = PAGE_BUDGET_BYTES) -> dict:
    """The history within the page budget: the oldest rows give up their summaries first."""
    history = copy.deepcopy(history)
    size = len(embed(history).encode("utf-8"))
    for row in reversed(history["rows"]):
        if size <= budget:
            break
        before = len(embed(row).encode("utf-8"))
        row["summary"] = _unknown_summary(row["summary"].get("runId"))
        row["label"], row["delivery"] = None, None
        row["note"] = "Its details are over the page's size budget."
        size -= before - len(embed(row).encode("utf-8"))
    return history


def render_history(history: dict, config: dict, *, line_map: str | None, runs_page: str | None = None) -> str:
    view = {"lineMap": line_map, **({"runsPage": runs_page} if runs_page is not None else {}), "runs": config["runs"] is not None,
            "exports": config["exports"]["directory"] if config.get("exports") else None}
    return "\n".join([
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="delivery-state-live">',
        "<title>Delivery history</title>",
        f'<link rel="stylesheet" href="{FONTS}">',
        f"<style>\n{_asset('history.css')}{_asset('run-summary.css')}</style>",
        "</head>",
        "<body>",
        '<main id="app"></main>',
        f'<script type="application/json" id="delivery-history">{embed(history)}</script>',
        f'<script type="application/json" id="delivery-history-view">{embed(view)}</script>',
        f"<script>\n{_asset('page.js')}{_asset('run-summary.js')}{_asset('history.js')}</script>",
        "</body>",
        "</html>",
        "",
    ])


# The plan


def plan_block(plan: dict, share: int = PLAN_SHARE_BYTES) -> dict:
    """A valid plan as the page embeds it, within its share: the plan review's texts are clipped first, the oldest
    rounds' resolutions then their summaries, then the oldest changes' text, then other text outside the approved
    snapshot. The snapshot, every count, and each review entry's coverage, verdicts and listed fix commits are kept, and
    the block says what was clipped."""
    plan = json.loads(json.dumps(plan))  # independent parts: clipping current text never touches the snapshot
    # Measured against the largest clipped note the block can carry, so the note never pushes it over.
    size = len(embed({"plan": plan, "clipped": {"changes": len(plan["changes"]), "texts": 99999,
                                                "overShare": True}}).encode("utf-8"))
    clipped = {"changes": 0, "texts": 0}

    def clip(holder: dict, key: str) -> int:
        before = len(embed(holder[key]).encode("utf-8"))
        holder[key] = [] if isinstance(holder[key], list) else ""
        return before - len(embed(holder[key]).encode("utf-8"))

    # Oldest first, by time: every time gets a fraction of nine digits, so "…:00Z" sorts before "…:00.5Z".
    def when(at: str) -> str:
        seconds, _, fraction = at.rstrip("Z").partition(".")
        return f"{seconds}.{fraction.ljust(9, '0')}"

    review = plan.get("planReview")
    for key, notes in (("resolution", "settled"), ("summary", "raised")):
        for entry in review["rounds"] if review else ():
            for note in entry[notes]:
                if size <= share:
                    break
                if note[key]:
                    size -= clip(note, key)
                    clipped["texts"] += 1
    order = sorted(range(len(plan["changes"])), key=lambda index: (when(plan["changes"][index]["at"]), index))
    for index in order:
        if size <= share:
            break
        change = plan["changes"][index]
        for key in ("why", "title", "source", "ref", "before", "after"):
            if isinstance(change.get(key), str) and change[key]:
                size -= clip(change, key)
        size += len(embed({"clipped": True}).encode("utf-8")) - 1  # ',"clipped":true'

        change["clipped"] = True
        clipped["changes"] += 1
    # Then text outside the snapshot, the least needed first: a decision keeps its number and headline.
    holders = [*((part, "text") for part in plan.get("superseded", [])),
               *((decision, key) for key in ("said", "body") for name in ("removedDecisions", "decisions")
                 for decision in plan.get(name, [])),
               *((entry, "reason") for kinds in plan["evidence"].values() for entry in kinds.values()),
               *((approval, "text") for approval in plan.get("approvals", [])),
               *((line, "text") for line in plan["finish"]),
               *((criterion, "text") for unit in plan["units"] for criterion in unit["criteria"]),
               *((unit, "title") for unit in plan["units"]),
               (plan["outcome"], "text")]
    for holder, key in holders:
        if size <= share:
            break
        if isinstance(holder.get(key), (str, list)) and holder[key]:
            size -= clip(holder, key)
            clipped["texts"] += 1
    if size > share and plan.get("outOfScope"):
        for index, text in enumerate(plan["outOfScope"]):
            if size <= share:
                break
            if text:
                size -= clip(plan["outOfScope"], index)
                clipped["texts"] += 1
    block = {"plan": plan, "clipped": clipped}
    # The running count is an upper bound; the block itself decides. Only the approved snapshot and the counts are
    # left past this point, and those are never dropped.
    if len(embed(block).encode("utf-8")) > share:
        clipped["overShare"] = True
    if not (clipped["changes"] or clipped["texts"] or clipped.get("overShare")):
        del block["clipped"]
    return block


def read_plan_block(state_directory: Path, document: object = None) -> dict | None:
    """The page's plan block: None with no plan.json, what the record names when it says a plan is on file, one line
    naming the key path for a file that can't be trusted, or the valid plan within its share."""
    path = state_directory / "plan.json"
    state = document.get("state") if isinstance(document, dict) else None
    meta = state.get("meta") if isinstance(state, dict) else None
    if not path.exists() and not path.is_symlink():
        named = meta.get("planFile") if isinstance(meta, dict) else None
        return {"absent": named} if isinstance(named, str) and named else None
    # Only a shared record's plan may carry endorsements: a record that isn't shared is no planning record.
    planning = None if not isinstance(meta, dict) else bool(meta.get("collab"))
    try:
        plan = views_common.read_plan(path, planning=planning, for_display=True)
    except views_common.ConfigError as error:
        return {"unreadable": str(error).replace(str(path), "plan.json")}
    return plan_block(plan)


# The supervisor's "Needs you" list: written into the record by each pass, replaced whole, and only read here.

NEEDS_FILE = "needs-you.json"
NEEDS_SPEC = "delivery-needs-you/1"
NEEDS_LIMIT_BYTES = 256 * 1024
NEEDS_ITEMS = 100
NEEDS_TEXT = 600
_MOMENT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$")


# What a "Needs you" row is drawn from beside its words: its facts, each text when present, and the story it waits on.
NEED_FACTS = ("kind", "who", "lane", "subject", "state", "since", "scope", "seat")
NEED_SAID = ("headline", "why", "clears", "who")
# On a shared record each item is worded three ways: for the seat that wrote the list, for a reader with no seat, and
# by role alone. The page picks one; it never words an item itself.
NEED_WORDINGS = ("said", "saidAll", "saidRole")
NEEDS_WORDS = ("heading", "holding", "age")


def need_row(item: dict, cut) -> dict:
    """One item as the page reads it: holding, its source, text and what clears it, and the facts and words its row
    is drawn from where they are text. Anything else the item carries is left out."""
    row = {"holding": item["holding"], **{name: cut(item[name]) for name in ("source", "text", "clears")}}
    row.update({name: cut(item[name]) for name in NEED_FACTS if isinstance(item.get(name), str)})
    blocker = item.get("blocker")
    if isinstance(blocker, dict) and isinstance(blocker.get("subject"), str):
        row["blocker"] = {name: cut(blocker[name]) for name in ("subject", "lane", "state") if isinstance(blocker.get(name), str)}
    for wording in NEED_WORDINGS:
        said = item.get(wording)
        if isinstance(said, dict):
            row[wording] = {name: cut(said[name]) for name in NEED_SAID if isinstance(said.get(name), str)}
    return row


# The kinds of item that hold the close while nobody can act on them, such as a tracker behind the record, which
# catches up on its own: the page keeps them in "Needs you", never as holding up the finish.
NEEDS_QUIET = ("trackerLag",)


def needs_summary(items: list[dict]) -> str:
    """The sentence "Needs you" opens with, said again from the table of wait sentences as the supervisor says it: how
    many items wait on whom, the operator first, and how many of them hold up the finish."""
    table = review_state.load_wait_words()
    if not items:
        return review_state.wait_said(table, "needsYou", "summary", {"shape": "empty", "parts": [], "holding": 0})
    whom: dict[str, int] = {}
    for item in sorted(items, key=lambda item: item.get("who") != "operator"):
        whom[item.get("who") or "lead"] = whom.get(item.get("who") or "lead", 0) + 1
    parts = [review_state.wait_said(table, "needsYou", "part", {
        "count": count, "whom": review_state.wait_said(table, "needsYou", "whom", {"who": who})}) for who, count in whom.items()]
    holding = sum(1 for item in items if item["holding"])
    shape = ("none" if not holding else "it" if len(items) == 1 else "all" if holding == len(items)
             else "one" if holding == 1 else "some")
    return review_state.wait_said(table, "needsYou", "summary", {"shape": shape, "parts": parts, "holding": holding})


def read_needs_block(state_directory: Path) -> dict | None:
    """The page's "Needs you" block: None when no supervisor wrote a list, {"unreadable": True} for one that can't be
    trusted, or the list as written, its texts cut to their share. The page decides whether it is current."""
    path = state_directory / NEEDS_FILE
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > NEEDS_LIMIT_BYTES:
            raise ValueError("not a bounded regular file")
        written = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(written, dict) or written.get("spec") != NEEDS_SPEC or type(written.get("running")) is not bool:
            raise ValueError("not a Needs you list")
        moments = ("at", "staleAfter") if written["running"] else ("at",)
        if any(not isinstance(written.get(name), str) or not _MOMENT.match(written[name]) for name in moments):
            raise ValueError("its times are not readable")
        items = written.get("items")
        if not isinstance(items, list) or any(
                not isinstance(item, dict) or type(item.get("holding")) is not bool
                or any(not isinstance(item.get(name), str) for name in ("source", "text", "clears")) for item in items):
            raise ValueError("its items are not readable")
    except (OSError, UnicodeError, ValueError):
        return {"unreadable": True}
    cut = lambda value: value if len(value) <= NEEDS_TEXT else value[:NEEDS_TEXT - 1] + "…"
    block = {"running": written["running"], "at": written["at"],
             "items": [need_row(item, cut) for item in items[:NEEDS_ITEMS]]}
    if written["running"]:
        block["staleAfter"] = written["staleAfter"]
    # The list's own words: its opening sentence, and its heading, holding mark and age form, each text or left out.
    for name in ("summary", "summaryAll"):
        if isinstance(written.get(name), str):
            block[name] = cut(written[name])
    if isinstance(written.get("words"), dict):
        block["words"] = {name: cut(value) for name, value in written["words"].items()
                          if name in NEEDS_WORDS and isinstance(value, str)}
    if len(items) > NEEDS_ITEMS:
        block["more"] = len(items) - NEEDS_ITEMS
    # An item nobody can act on keeps its row, and stops claiming to hold up the finish: the opening sentence is said
    # again without it, or left out when the table can't say it.
    quiet = [item for item in written["items"] if item.get("kind") in NEEDS_QUIET and item["holding"]]
    if quiet:
        for row, item in zip(block["items"], items):
            if item.get("kind") in NEEDS_QUIET:
                row["holding"] = False
        # A shared list's sentences name seats, which only the pass that wrote them can say: both go rather than keep
        # the claim, as when the table can't say one.
        if "summaryAll" in written or any("scope" in item for item in items):
            block.pop("summary", None)
            block.pop("summaryAll", None)
            return block
        try:
            block["summary"] = cut(needs_summary([{**item, "holding": item["holding"] and item.get("kind") not in NEEDS_QUIET}
                                                  for item in items]))
        except (OSError, ValueError, KeyError, TypeError):
            block.pop("summary", None)
    return block


def viewer_seat(state_directory: Path, document: object) -> str | None:
    """The seat the local page is drawn for: this checkout's seat on a shared record, when it is one of the record's
    seats. None for a record nobody shares, whatever seat the checkout holds, and never on the hosted page."""
    state = document.get("state") if isinstance(document, dict) else None
    collab = review_state.collab_of(state) if isinstance(state, dict) else None
    if not isinstance(collab, dict) or not isinstance(collab.get("key"), str) or not isinstance(collab.get("seats"), dict):
        return None
    seat = review_state.local_seat(state_directory, collab["key"])
    return seat if seat is not None and seat in collab["seats"] else None


# The page


# What each lane has pushed, as the supervisor's branch read wrote it beside the record: per lane its story, branch
# and head, or why the branch can't be read, and per changed file what the lane holds of it and each change; and, when
# lanes share files by lines, the delivery's claimed files with each claim's stretch. Only read here, for the files view.

LANE_CHANGES_FILE = "lane-changes.json"
LANE_CHANGES_SPEC = "delivery-lane-changes/1"
LANE_CHANGES_LIMIT_BYTES = 1024 * 1024
LANE_FILES = 400
LANE_CHANGES = 100
LANE_HOLDS = ("file", "span", "shared", "none")


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _lane_read(read: dict, cut) -> dict:
    """One lane's read as the page draws it: its names, and why it can't be read or what it changed."""
    shown = {name: cut(read[name]) for name in ("story", "branch", "head", "readAt") if isinstance(read.get(name), str)}
    if "unreadable" in read:
        return {**shown, "unreadable": cut(str(read["unreadable"]))}
    files = []
    for entry in read.get("files") if isinstance(read.get("files"), list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or entry.get("holds") not in LANE_HOLDS:
            continue
        changes = []
        for change in entry.get("changes") if isinstance(entry.get("changes"), list) else []:
            numbers = {name: _count(change.get(name)) for name in ("start", "added", "removed")} if isinstance(change, dict) else {}
            if not numbers or None in numbers.values() or type(change.get("inside")) is not bool:
                continue
            changes.append({**numbers, "inside": change["inside"],
                            **({"name": cut(change["name"])} if isinstance(change.get("name"), str) else {})})
        files.append({"path": cut(entry["path"]), "holds": entry["holds"], "changes": changes[:LANE_CHANGES]})
    return {**shown, "files": files[:LANE_FILES]}


def _claimed_file(entry: object, cut) -> dict | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or _count(entry.get("lines")) is None:
        return None
    shown = {"path": cut(entry["path"]), "lines": entry["lines"]}
    if isinstance(entry.get("spans"), list):
        spans = [{"lane": cut(span["lane"]), "start": span["start"], "end": span["end"], **({"regrant": True} if span.get("regrant") is True else {})}
                 for span in entry["spans"] if isinstance(span, dict) and isinstance(span.get("lane"), str)
                 and _count(span.get("start")) and _count(span.get("end")) and span["start"] < span["end"]]
        return {**shown, "spans": spans}
    if isinstance(entry.get("lanes"), list):
        return {**shown, "lanes": [cut(lane) for lane in entry["lanes"] if isinstance(lane, str)]}
    return None


def read_lane_changes_block(state_directory: Path) -> dict | None:
    """The page's files view block: None when no pass wrote lane-changes.json, {"unreadable": True} for one that can't
    be trusted, or the reads and claimed files as written, bounded and cut to their share."""
    path = state_directory / LANE_CHANGES_FILE
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > LANE_CHANGES_LIMIT_BYTES:
            raise ValueError("not a bounded regular file")
        written = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(written, dict) or written.get("spec") != LANE_CHANGES_SPEC or not isinstance(written.get("lanes"), dict):
            raise ValueError("not a lane changes file")
        if not isinstance(written.get("at"), str) or not _MOMENT.match(written["at"]):
            raise ValueError("its time is not readable")
    except (OSError, UnicodeError, ValueError):
        return {"unreadable": True}
    cut = lambda value: value if len(value) <= NEEDS_TEXT else value[:NEEDS_TEXT - 1] + "…"
    block = {"at": written["at"], "lanes": {cut(lane): _lane_read(read, cut) for lane, read in written["lanes"].items()
                                           if isinstance(read, dict)}}
    if isinstance(written.get("files"), list):
        block["files"] = [shown for shown in (_claimed_file(entry, cut) for entry in written["files"][:LANE_FILES]) if shown]
        more = _count(written.get("more")) or 0
        if more or len(written["files"]) > LANE_FILES:
            block["more"] = more + max(0, len(written["files"]) - LANE_FILES)
    return block


def with_story(document: dict, plan: object) -> dict:
    """The record with its story: the one the wrapper told, or, for a record given without one, the narrator's now."""
    if isinstance(document.get("story"), dict):
        return document
    try:
        return {**document, "story": narrator.narrate(document.get("journal") or [], state=document.get("state"),
                                                      plan=plan if isinstance(plan, dict) else None)}
    except (ValueError, KeyError, TypeError):
        return document


def with_waits(document: dict) -> dict:
    """The record with what everything waits on and who waits on each story, as the state tool derives them, for a
    record given without them; the page prints these sentences and words none of its own. One they cannot be derived
    from is left without."""
    if isinstance(document.get("waits"), list):
        return document
    try:
        found = review_state.waits(document)
        holding = review_state.waited_on(document, found)
        # Left out when there are none, so a record that waits on nothing reads as it did.
        return {**document, **({"waits": found} if found else {}), **({"waitedOn": holding} if holding else {})}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return document


# The entries that reopen a closed delivery, as the page reads them.
REOPENING = ("lane.assigned", "candidate.handed", "check.started")


def left_open(document: dict) -> dict | None:
    """What a closed delivery left open, from its record: each stopped piece, the base when its last word is a break,
    and each source's report, with its heading and each row's headline and why said from the table of wait sentences.
    None while the delivery is open, when nothing was left open, or when the record can't be read for it."""
    try:
        journal = [entry for entry in document.get("journal") or [] if isinstance(entry, dict)]
        closed = None
        for entry in journal:
            closed = entry if entry.get("kind") == "delivery.closed" else None if entry.get("kind") in REOPENING else closed
        if closed is None:
            return None
        table = review_state.load_wait_words()
        state = document["state"]

        def said(entry: dict) -> str:
            try:
                made = review_state.journal_words.words(entry)
            except review_state.journal_words.WordsError:
                return ""
            return made["line"] or made["head"]

        rows = []
        for item in state.get("queue") or []:
            if not isinstance(item, dict) or item.get("stage") != "stopped":
                continue
            failed = [f"{check.get('title') or check.get('id')} {'timed out' if check.get('state') == 'timed_out' else 'failed'}"
                      for check in item.get("checks") or [] if isinstance(check, dict) and check.get("state") in ("failed", "timed_out")]
            stops = [e for e in journal if e.get("kind") == "candidate.stopped" and e.get("subject") == item.get("subject")]
            rows.append({"kind": "stopped", "subject": item["subject"], "lane": item.get("assignedLane", item.get("lane")),
                         "state": "stopped", "detail": "; ".join(failed) or (said(stops[-1]) if stops else "")})
        base = [e for e in journal if e.get("kind") in ("base.broken", "base.repaired")]
        if base and base[-1]["kind"] == "base.broken":
            rows.append({"kind": "baseBroken", "detail": said(base[-1])})
        meta = state.get("meta") if isinstance(state.get("meta"), dict) else {}
        for report in meta.get("sourceReports") or []:
            if isinstance(report, dict):
                rows.append({"kind": "report", "about": str(report.get("subject") or ""), "detail": str(report.get("note") or "")})
        if not rows:
            return None
        shown = []
        for row in rows:
            fields = {name: value for name, value in row.items() if value not in ("", None)}
            words = {**fields, "who": "lead", "whom": review_state.wait_said(table, "needsYou", "whom", {"who": "lead"})}
            shown.append({**{name: row[name] for name in ("kind", "subject", "lane", "state") if row.get(name)},
                          "said": {name: review_state.wait_said(table, "needsYou", name, words) for name in ("headline", "why")}})
        return {"heading": review_state.wait_said(table, "needsYou", "leftOpen", {}), "rows": shown}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


# A running lead-suite's progress, which the binding's fullHealth keeps beside the record as each unit finishes: read
# only while its commit is the head of the integration suite that is running, for the local page alone, since its
# logs are paths on the lead's machine.

SUITE_PROGRESS_FILE = "suite-progress.json"
SUITE_PROGRESS_FORMAT = "suite-progress/1"
SUITE_PROGRESS_LIMIT_BYTES = 256 * 1024
SUITE_FAILURES = 10
SUITE_TEXT = 600


def running_suite_head(document: object) -> str | None:
    """The head of the integration suite that is running: the latest integration.suite.started, when no
    integration.suite has ended a run since. None otherwise."""
    head = None
    for entry in document.get("journal") if _is_object(document) and isinstance(document.get("journal"), list) else ():
        if not _is_object(entry) or not _is_object(entry.get("data")):
            continue
        if entry.get("kind") == "integration.suite.started":
            head = entry["data"].get("head") if isinstance(entry["data"].get("head"), str) else None
        elif entry.get("kind") == "integration.suite":
            head = None
    return head or None


def read_suite_block(state_directory: Path, document: object) -> dict | None:
    """The running suite's progress, ``suite-progress/1`` cut to what the page draws: its commit, units done of all,
    tests passed and the failures so far, each with its id, first line and log. None unless the record names a
    running integration suite whose head the file's commit is, the file is this run's (not final) and it reads."""
    head = running_suite_head(document)
    path = state_directory / SUITE_PROGRESS_FILE
    if head is None:
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > SUITE_PROGRESS_LIMIT_BYTES:
            return None
        written = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    if not _is_object(written) or written.get("version") != SUITE_PROGRESS_FORMAT or written.get("commit") != head \
            or written.get("final") is not False:
        return None
    count = lambda value: value if type(value) is int and value >= 0 else None
    cut = lambda value: value if len(value) <= SUITE_TEXT else value[:SUITE_TEXT - 1] + "…"
    block: dict = {"version": SUITE_PROGRESS_FORMAT, "commit": head, "final": False}
    units = written.get("units")
    if _is_object(units) and count(units.get("done")) is not None and count(units.get("total")) is not None:
        block["units"] = {"done": units["done"], "total": units["total"]}
    if count(written.get("passed")) is not None:
        block["passed"] = written["passed"]
    found = written.get("found") if _is_object(written.get("found")) else {}
    failures = [failure for failure in found.get("failures") if _is_object(failure) and isinstance(failure.get("id"), str)
                and failure["id"]] if isinstance(found.get("failures"), list) else []
    shown = {"failures": [{name: cut(failure[name]) for name in ("id", "message", "log") if isinstance(failure.get(name), str)}
                          for failure in failures[:SUITE_FAILURES]]}
    more = (count(found.get("more")) or 0) + max(0, len(failures) - SUITE_FAILURES)
    if more:
        shown["more"] = more
    totals = found.get("totals")
    if _is_object(totals):
        shown["totals"] = {name: totals[name] for name in ("ran", "failed", "skipped") if count(totals.get(name)) is not None}
    block["found"] = shown
    return block


def read_lane_runs_block(state_directory: Path, document: object) -> dict | None:
    """Where each lane's `gate` or `check` still going on this machine is, by story, from the files beside the record
    (`program_state.lane_runs`): its counts, results, check in hand and last advance, never its process or a path of
    the machine's. None when no run goes here, or once the delivery closed."""
    journal = document.get("journal") if _is_object(document) else None
    journal = journal if isinstance(journal, list) else []
    if any(_is_object(entry) and entry.get("kind") == "delivery.closed" for entry in journal):
        return None
    return program_state.lane_runs(state_directory, journal) or None


# The machine: its ledger of claims. orchestrate-work's `machine_view` is the one function that reads the ledger; this
# cuts its reading to what the line map and the hub draw. Claims name other repositories' and deliveries' work, so a
# hosted cut takes this through `public_projection`, which keeps only the slots of a claim that isn't the page's own.

MACHINE_TEXT = 200
_state_views = None


def state_views():
    """orchestrate-work's render_state.py, loaded on first use: only a page that draws the machine needs it."""
    global _state_views
    if _state_views is None:
        # It shares the state tool and narrator this file already loaded, rather than reading each again.
        sys.modules.setdefault("delivery_state", review_state)
        sys.modules.setdefault("narrator", narrator)
        spec = importlib.util.spec_from_file_location(
            "delivery_state_views", Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts" / "render_state.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _state_views = module
    return _state_views


def _claimants(directory: Path) -> tuple[set[str], str | None]:
    """The names a claim may give the delivery whose record is `directory`, as the lead's wait knows its own claims (its
    headline, as the merge queue names it, its key and its folder's name), and the repository it is in. No names for a
    record that can't be read."""
    text = _bounded_text(directory / "state.json", PROGRAM_RECORD_BYTES)
    try:
        state = json.loads(text) if text is not None else None
    except (ValueError, RecursionError):
        state = None
    return claimants_of(directory, state)


def claimants_of(directory: Path, state: object) -> tuple[set[str], str | None]:
    """`_claimants` of the record in `directory` whose state, already read, is `state`."""
    if not _is_object(state):
        return set(), None
    meta = state.get("meta") if _is_object(state.get("meta")) else {}
    return ({name for name in (meta.get("headline"), meta.get("trackerParent"), directory.name) if isinstance(name, str) and name},
            _repository(directory))


def _repository(directory: Path) -> str | None:
    """The repository `directory` is in, as its claims name it (`machine.repository_identity`): git's common directory,
    read from the files that say where it is, since a view starts no process to draw the machine. None outside one."""
    directory = Path(directory).resolve()
    for folder in (directory, *directory.parents):
        mark = folder / ".git"
        if mark.is_dir():
            return str(mark.resolve())
        said = _bounded_text(mark, 4096) if mark.is_file() else None
        if said is None:
            continue
        # A worktree's or a submodule's file, naming its own git directory; a worktree's names the common one from there.
        if not said.startswith("gitdir: "):
            return None
        own = folder / said[len("gitdir: "):].strip()
        common = _bounded_text(own / "commondir", 4096) if (own / "commondir").is_file() else None
        return str((own / common.strip() if common is not None else own).resolve())
    return None


def program_machine(doc: dict) -> dict | None:
    """The machine as the hub draws it: the same block as the line map's, from one reading, where a claim is `ours` when
    it is any member's whose record is on this machine. None for a program with nothing left to run."""
    if _is_object(doc.get("program")) and doc["program"].get("state") == "Complete":
        return None
    found = [line["found"] for line in doc.get("lines") or [] if _is_object(line) and _is_object(line.get("found"))]
    return read_machine_block(*[Path(each["path"]) for each in found
                                if each.get("source") == "record" and isinstance(each.get("path"), str)])


def read_machine_block(*directories: Path, owners: list | None = None) -> dict | None:
    """The machine as the page draws it, for the record or records in ``directories``: its name, slots, running claims,
    waiters in order, last overrides, load, swap, the nearest limits a lead's live wait reports for them, and when it was
    read. A claim of one of those deliveries, in its own repository, is ``ours``. ``{name, unavailable}`` when the ledger
    can't be read, and None when it holds no claim, waiter or override. ``owners``, each directory's ``claimants_of``,
    is what a caller holding the records already read gives in place of reading each state again."""
    views = state_views()
    reading = views.machine_view(directories[0] if directories else None)
    if reading is None:
        return None
    cut = lambda value: value if not isinstance(value, str) or len(value) <= MACHINE_TEXT else value[:MACHINE_TEXT - 1] + "…"
    said = lambda value: cut(value) if isinstance(value, str) and value else None
    amount = lambda value: value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None
    if "unavailable" in reading:
        return {"name": said(reading.get("name")), "unavailable": cut(str(reading["unavailable"]))}
    if not (reading["running"] or reading["waiting"]):
        owners = []
    elif owners is None:
        owners = [_claimants(directory) for directory in directories]

    def claim(record: dict) -> dict:
        estimate = record.get("estimate") if _is_object(record.get("estimate")) else {}
        return {"label": said(record.get("label")), "delivery": said(record.get("delivery")), "story": said(record.get("story")),
                "repository": cut(views._repository_name(record.get("repository"))), "slots": record["slots"],
                "exclusive": record.get("exclusive") is True, "enqueuedAt": said(record.get("enqueuedAt")),
                "startedAt": said(record.get("startedAt")), "expectedEnd": said(record.get("expectedEnd")),
                "usualSeconds": amount(estimate.get("seconds")),
                # Every story a queue's turn lands, in the order they land.
                **({"stories": [cut(each) for each in record["stories"] if isinstance(each, str) and each]}
                   if isinstance(record.get("stories"), list) else {}),
                **({"ours": True} if any(record.get("delivery") in names and repository is not None
                                         and record.get("repository") == repository for names, repository in owners) else {})}

    pressure = reading["pressure"]
    limits = dict(reading.get("limits") or {})
    for directory in directories[1:]:
        for name, limit in (views.wait_limits(directory, pressure.get("cores")) or {}).items():
            limits[name] = min(limit, limits.get(name, limit))
    return {"name": said(reading["name"]), "capacity": reading["capacity"], "used": reading["used"],
            "running": [claim(record) for record in reading["running"]],
            "waiting": [claim(record) for record in reading["waiting"]],
            "overrides": [{"label": said(entry.get("label")), "how": said(entry.get("admittedBy")), "at": said(entry.get("at")),
                           "why": said(entry.get("why"))} for entry in reading["overrides"]],
            "load": amount(pressure.get("load5")), "cores": amount(pressure.get("cores")),
            "swapUsedBytes": amount(pressure.get("swapUsedBytes")), "limits": limits or None,
            "readAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def line_map_data(document: object, runs: dict, config: dict, *, theme_key: str, history: str | None,
                  plan: dict | None = None, needs: dict | None = None, story: bool = True,
                  files: dict | None = None, repository: Path | None = None, lane_runs: dict | None = None) -> dict:
    """The shared bounded view data; the local page and the hosted snapshot consume the same cut. Without ``story``,
    the record is not narrated."""
    reviews = native_review_summaries(document)
    # One review payload budget, in stop order, regardless of its backing store.
    combined = {**{"run:" + key: value for key, value in runs.items()},
                **{"native:" + key: value for key, value in reviews.items()}}
    ordered = []
    # The page draws whatever a malformed record has, so its stop order is read as leniently.
    state = document.get("state") if isinstance(document.get("state"), dict) else {}
    stops = [item for name in ("queue", "planned") if isinstance(state.get(name), list)
             for item in state[name] if isinstance(item, dict)]
    for item in stops:
        key = "run:" + item["runId"] if isinstance(item.get("runId"), str) and item["runId"] else "native:" + str(item.get("subject", ""))
        if key in combined and key not in ordered:
            ordered.append(key)
    ordered.extend(key for key in combined if key not in ordered)
    # A readable plan takes its share from the runs; one that can't be read leaves the page as if it were absent.
    share = 0
    if plan is not None and "plan" in plan:
        share = max(PLAN_SHARE_BYTES, len(embed(plan).encode("utf-8")))
    bounded = within_budget(combined, ordered, PAGE_BUDGET_BYTES - 2 - share)
    runs = {key: bounded["run:" + key] for key in runs}
    reviews = {key: bounded["native:" + key] for key in reviews}
    document = {key: value for key, value in document.items() if key != "reviewEvidence"}
    if story:
        # The waits go with the story: a cut without one says nothing the lead wrote about a hold either.
        document = with_waits(with_story(document, plan.get("plan") if isinstance(plan, dict) else None))
        # Each lane's line comes from the entries the story tells.
        document = state_views().with_lane_lines(document)
    view = {
        "title": config["title"],
        "themeKey": theme_key,
        "history": history,
        "runs": config["runs"] is not None,
        "lenses": config["lenses"],
    }
    # The repository the delivery's work lands in, for the page's kicker: only when the configuration names exactly one.
    # With several forges it doesn't say which this delivery's is, so the kicker names none rather than guess.
    repositories = {forge.get("repository") for forge in config["forges"] if isinstance(forge, dict)
                    and isinstance(forge.get("repository"), str) and forge.get("repository")}
    if len(repositories) == 1:
        view["repository"] = next(iter(repositories))
    data = {"document": document, "runs": runs, "reviews": reviews, "view": view,
            "links": page_links(document, runs, config, reviews, plan=plan, repository=repository), "plan": plan,
            "needs": needs}
    if files is not None:
        # The lanes' branches, as the supervisor's pass read them beside the record: a cut made without them has none.
        data["files"] = files
    if lane_runs is not None:
        # The lanes' runs going now: a cut with none has no such block.
        data["laneRuns"] = lane_runs
    if story:
        # What a closed delivery left open goes with the story too.
        data["leftOpen"] = left_open(document)
    return data


def render_line_map(document: object, runs: dict, config: dict, *, theme_key: str, history: str | None,
                    plan: dict | None = None, needs: dict | None = None, files: dict | None = None,
                    operator: str | None = None, repository: Path | None = None,
                    viewer: str | None = None, program: dict | None = None, suite: dict | None = None,
                    machine: dict | None = None, lane_runs: dict | None = None) -> str:
    """The local page. ``viewer`` is the seat it is drawn for, embedded on its own: the hosted cut never carries one.
    ``program`` is the crumb of the program the delivery belongs to (`program_crumb`), the local page's own: the hosted
    cut takes its `view.program` from the hub's link instead."""
    data = line_map_data(document, runs, config, theme_key=theme_key, history=history, plan=plan, needs=needs,
                         files=files, repository=repository, lane_runs=lane_runs)
    document, runs, reviews, view = (data[key] for key in ("document", "runs", "reviews", "view"))
    if program is not None:
        view = {**view, "program": program}
    return "\n".join([
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="delivery-state-live">',
        f"<title>{_html_text(config['title'])}</title>",
        f'<link rel="stylesheet" href="{FONTS}">',
        f"<style>\n{_asset('line-map.css')}{_asset('run-summary.css')}</style>",
        "</head>",
        "<body>",
        corner(operator),
        '<main id="app" data-source="embedded"></main>',
        f'<script type="application/json" id="delivery-state">{embed(document)}</script>',
        f'<script type="application/json" id="delivery-runs">{embed(runs)}</script>',
        f'<script type="application/json" id="delivery-reviews">{embed(reviews)}</script>',
        f'<script type="application/json" id="delivery-links">{embed(data["links"])}</script>',
        f'<script type="application/json" id="delivery-view">{embed(view)}</script>',
        *([f'<script type="application/json" id="delivery-plan">{embed(plan)}</script>'] if plan is not None else []),
        *([f'<script type="application/json" id="delivery-needs">{embed(needs)}</script>'] if needs is not None else []),
        *([f'<script type="application/json" id="delivery-viewer">{embed({"seat": viewer})}</script>']
          if viewer is not None else []),
        *([f'<script type="application/json" id="delivery-files">{embed(files)}</script>'] if files is not None else []),
        *([f'<script type="application/json" id="delivery-lane-runs">{embed(lane_runs)}</script>']
          if lane_runs is not None else []),
        *([f'<script type="application/json" id="delivery-left-open">{embed(data["leftOpen"])}</script>']
          if data.get("leftOpen") is not None else []),
        # The running suite's progress is the local page's alone: its logs are paths on the lead's machine.
        *([f'<script type="application/json" id="delivery-suite">{embed(suite)}</script>'] if suite is not None else []),
        # The machine as this page draws it, whose claims name other repositories' and deliveries' work: a hosted cut
        # carries its own cut of it.
        *([f'<script type="application/json" id="delivery-machine">{embed(machine)}</script>'] if machine is not None else []),
        f"<script>\n{_asset('page.js')}{_asset('run-summary.js')}{_asset('machine.js')}{_asset('line-map.js')}</script>",
        "</body>",
        "</html>",
        "",
    ])


def _asset(name: str) -> str:
    """One of the skill's page assets, inlined into the page as it is."""
    return (ASSETS / name).read_text(encoding="utf-8")


def checkout_operator(root: Path) -> str | None:
    """The checkout's git identity, for the local page's corner; the hosted page never reads it."""
    try:
        found = subprocess.run(["git", "config", "user.email"], cwd=root, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    email = found.stdout.strip() if found.returncode == 0 else ""
    return email if 0 < len(email) <= 254 and "@" in email and not any(c.isspace() for c in email) else None


def corner(operator: str | None) -> str:
    """The page's top-right corner: the theme switch, joined by whose checkout drew the page when that is known."""
    if not operator:
        return THEME_SWITCH
    local, _, domain = operator.partition("@")
    return ("<div class=\"corner\">"
            "<div class=\"operator\">"
            "<button type=\"button\" class=\"operator-mark\" aria-expanded=\"false\" aria-controls=\"operator-email\""
            " aria-label=\"Whose checkout drew this page\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\">"
            "<path d=\"M8 7a4 4 0 1 0 8 0a4 4 0 0 0 -8 0\"/><path d=\"M6 21v-2a4 4 0 0 1 4 -4h4a4 4 0 0 1 4 4v2\"/>"
            "</svg></button>"
            f"<span class=\"operator-email\" id=\"operator-email\" title=\"Drawn from {_html_attribute(operator)}'s checkout\">"
            "<span class=\"visually-hidden\">Drawn from the checkout of </span>"
            f"<span class=\"operator-local\">{_html_text(local)}</span>"
            f"<span class=\"operator-domain\">@{_html_text(domain)}</span></span></div>"
            f"{THEME_SWITCH}</div>")


def _html_attribute(value: str) -> str:
    return _html_text(value).replace('"', "&quot;").replace("'", "&#39;")


def _html_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _runs_deadline(binding: dict, subcommand: str, requested: float) -> float:
    """The runs deadline: the requested seconds, capped at this renderer's declared timeout less a margin."""
    state = binding.get("state") if _is_object(binding) else None
    renderers = state.get("renderers") if _is_object(state) else None
    for renderer in renderers if isinstance(renderers, list) else ():
        argv = renderer.get("argv") if _is_object(renderer) else None
        if isinstance(argv, list) and subcommand in argv and any(
                isinstance(part, str) and PurePosixPath(part).name == SCRIPT for part in argv):
            return views_common.runs_deadline({"state": {"renderers": [renderer]}}, SCRIPT, requested)
    return views_common.runs_deadline({}, SCRIPT, requested)


def line_map(arguments: argparse.Namespace) -> int:
    inputs = views_common.load_inputs(arguments.config, arguments.binding, state_dir=arguments.state_dir)
    try:
        document = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        print("line-map: the delivery document on stdin is not JSON", file=sys.stderr)
        return 1
    if not _is_object(document):
        print("line-map: the delivery document on stdin is not an object", file=sys.stderr)
        return 1
    if is_absent(document):
        sys.stdout.write(render_absent(inputs.config["title"], _renderer_output(inputs.binding, "runs")))
        return 0
    seconds = _runs_deadline(inputs.binding, "line-map", arguments.deadline_seconds)
    runs = collect_runs(document, inputs.config, inputs.root, views_common.runs_cache_path(inputs.state_directory),
                        time.monotonic() + seconds)
    page = render_line_map(document, runs, inputs.config,
                           theme_key=views_common.theme_key(inputs.state_directory),
                           history=_renderer_output(inputs.binding, "history"),
                           plan=read_plan_block(inputs.state_directory, document),
                           needs=read_needs_block(inputs.state_directory),
                           files=read_lane_changes_block(inputs.state_directory),
                           suite=read_suite_block(inputs.state_directory, document),
                           machine=read_machine_block(inputs.state_directory),
                           lane_runs=read_lane_runs_block(inputs.state_directory, document),
                           operator=checkout_operator(inputs.root), repository=inputs.root,
                           viewer=viewer_seat(inputs.state_directory, document),
                           program=program_crumb(inputs.state_directory, inputs.root, inputs.binding,
                                                 live_servers(os.environ.get(LIVE_SERVERS_FLAG))))
    sys.stdout.write(page)
    return 0


def history(arguments: argparse.Namespace) -> int:
    inputs = views_common.load_inputs(arguments.config, arguments.binding, state_dir=arguments.state_dir)
    try:
        document = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        print("history: the delivery document on stdin is not JSON", file=sys.stderr)
        return 1
    if is_absent(document):
        sys.stdout.write(render_absent("Delivery history", _renderer_output(inputs.binding, "runs")))
        return 0
    seconds = _runs_deadline(inputs.binding, "history", arguments.deadline_seconds)
    as_of = arguments.now or datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    collected = collect_history(document, inputs.config, inputs.root,
                                views_common.runs_cache_path(inputs.state_directory).with_name("history.json"),
                                time.monotonic() + seconds, as_of)
    sys.stdout.write(render_history(history_within_budget(collected), inputs.config,
                                    line_map=_renderer_output(inputs.binding, "line-map"),
                                    runs_page=_renderer_output(inputs.binding, "runs")))
    return 0


def runs(arguments: argparse.Namespace) -> int:
    inputs = views_common.load_inputs(arguments.config, arguments.binding, state_dir=arguments.state_dir)
    try:
        document = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        print("runs: the delivery document on stdin is not JSON", file=sys.stderr)
        return 1
    seconds = _runs_deadline(inputs.binding, "runs", arguments.deadline_seconds)
    as_of = arguments.now or datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    collected = collect_run_page(document, inputs.config, inputs.root,
                                 views_common.runs_cache_path(inputs.state_directory).with_name("runs-page.json"),
                                 time.monotonic() + seconds)
    sys.stdout.write(render_runs(run_page_within_budget(collected), inputs.config,
                                 line_map=_renderer_output(inputs.binding, "line-map"),
                                 history=_renderer_output(inputs.binding, "history"),
                                 watched=os.environ.get(RUNS_FLAG), as_of=as_of,
                                 own=_renderer_output(inputs.binding, "runs"),
                                 previews=plan_previews(os.environ.get(PREVIEWS_FLAG))))
    return 0


# The program hub

# Tells `program` where this repository's live servers serve, as JSON: a list of {"stateDirectory", "live"}, the
# address each serves its state directory at. A member's line opens its live view, or its plan preview, only through it.
LIVE_SERVERS_FLAG = "DELIVERY_LIVE_SERVERS"
# What the hub reads of a member's record, at most: its state.json and its journal.
PROGRAM_RECORD_BYTES = 8 * 1024 * 1024
PROGRAM_JOURNAL_BYTES = 32 * 1024 * 1024
PROGRAM_STORIES = 200
# The most lane runs a line on the hub names.
PROGRAM_RUNS = 20
PROGRAM_TEXT = 200


def _program_model():
    """delivery-views' program model, program.py beside this file, loaded on first use: only the hub needs it."""
    import program as model  # noqa: E402  (program.py sits beside this file)
    return model


def _bounded_text(path: Path, limit: int) -> str | None:
    """A regular file's text when it is at most `limit` bytes, else None."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _short_text(value: object, limit: int = PROGRAM_TEXT) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def member_stories(folder: Path) -> list[dict]:
    """A member's stories, as the hub's stops draw them, from its record or archived or hosted copy at `folder`: each
    story in the order it lands (the queue by its order, then the planned work), less a candidate the queue stopped,
    with its title, lane, whether it landed and when, and whether it is handed off: in the queue, not yet merged. Empty
    when the record can't be read."""
    text = _bounded_text(folder / "state.json", PROGRAM_RECORD_BYTES)
    try:
        state = json.loads(text) if text is not None else None
    except (ValueError, RecursionError):
        state = None
    state = state.get("state") if _is_object(state) and _is_object(state.get("state")) else state
    if not _is_object(state):
        return []
    landed_at: dict[str, str] = {}
    journal = _bounded_text(folder / "journal.jsonl", PROGRAM_JOURNAL_BYTES) or ""
    for line in journal.splitlines():
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if _is_object(entry) and entry.get("kind") == "candidate.merged" and isinstance(entry.get("subject"), str) \
                and isinstance(entry.get("at"), str):
            landed_at[entry["subject"]] = entry["at"]
    tickets = state.get("tickets") if _is_object(state.get("tickets")) else {}
    queue = sorted((item for item in state.get("queue") or [] if _is_object(item)),
                   key=lambda item: item.get("order") if isinstance(item.get("order"), (int, float)) else 0)
    planned = [item for item in state.get("planned") or [] if _is_object(item)]
    stories, seen = [], set()
    for item, is_planned in [(item, False) for item in queue] + [(item, True) for item in planned]:
        subject = item.get("subject")
        if not isinstance(subject, str) or not subject or subject in seen or item.get("stage") == "stopped":
            continue
        seen.add(subject)
        ticket = tickets.get(subject) if _is_object(tickets.get(subject)) else {}
        landed = item.get("stage") == ("settled" if is_planned else "merged")
        stories.append({"subject": _short_text(subject, ISSUE_LENGTH), "title": _short_text(item.get("title"))
                        or _short_text(ticket.get("title")) or _short_text(subject, ISSUE_LENGTH),
                        "lane": _short_text(item.get("lane"), ISSUE_LENGTH), "landed": landed,
                        "landedAt": landed_at.get(subject) if landed else None,
                        "handed": not is_planned and not landed})
        if len(stories) == PROGRAM_STORIES:
            break
    return stories


def member_runs(folder: Path) -> list[dict]:
    """A member's lane runs going now, as the hub draws them (`program_state.runs_going`), from the record at `folder`.
    None once it closed."""
    journal = _bounded_text(folder / "journal.jsonl", PROGRAM_JOURNAL_BYTES) or ""
    if f'"{program_state.RUN_STARTED}"' not in journal:
        return []
    entries = []
    for line in journal.splitlines():
        try:
            entries.append(json.loads(line))
        except (ValueError, RecursionError):
            continue
    if any(_is_object(entry) and entry.get("kind") == "delivery.closed" for entry in entries):
        return []
    return program_state.runs_going(folder, entries)[:PROGRAM_RUNS]


def live_servers(given: str | None) -> dict[str, str]:
    """{resolved state directory: address} from the live servers the server says serve; empty when it says none."""
    try:
        listed = json.loads(given) if given else []
    except (ValueError, RecursionError):
        return {}
    found = {}
    for entry in listed if isinstance(listed, list) else ():
        if _is_object(entry) and isinstance(entry.get("stateDirectory"), str) and isinstance(entry.get("live"), str) \
                and re.fullmatch(r"(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+):[0-9]{1,5}", entry["live"]):
            found[str(Path(entry["stateDirectory"]).resolve())] = entry["live"]
    return found


def program_lines(doc: dict, servers: dict[str, str]) -> dict[str, dict]:
    """What the hub draws for each line beyond program.json: its stories, from its record, archive or hosted copy, or a
    card's copy of its page, the lane runs going now on a record (`runs`, left out when none goes), and where it opens: the live server showing it (its live view, or its plan preview), when
    one serves it, else the page its card names, which is newer than its row's link, else the hosted page a member from
    another repository links."""
    lines = {}
    for line in doc["lines"]:
        found = line["found"]
        path = found.get("path")
        carded = found["source"] == "card"
        delivered = found["source"] in ("record", "archive", "hosted") or carded and found.get("phase") != "planning"
        live = servers.get(str(Path(path).resolve())) if isinstance(path, str) and found["source"] in (
            "record", "preview") else None
        page = (found.get("page") if carded else None) or line.get("hosted")
        going = member_runs(Path(path)) if found["source"] == "record" and isinstance(path, str) else []
        lines[str(line["row"])] = {"stories": member_stories(Path(path)) if delivered and isinstance(path, str) else [],
                                   **({"runs": going} if going else {}),
                                   "live": f"http://{live}/" if live else page,
                                   "opens": ("live" if found["source"] == "record" else "preview") if live
                                   else "hosted" if page else None}
    return lines


def member_name(line: dict) -> str:
    """A line as the hub names it: its key and title, or its title while it has no key."""
    return f"{line['key']}: {line['title']}" if line.get("key") else line["title"]


def program_crumb(state_directory: Path, root: Path, binding: object, servers: dict[str, str]) -> dict | None:
    """The crumb of the one program whose hub names this record as a line's live record: the program's name, its hub
    on this live server (`/program/<folder>/`), the members before and after this one in the program's table, and
    every member, each with its live view's address when a live server shows it. None when no hub names the record,
    or more than one does, as for a delivery two program plans name, which program-view refuses."""
    folder = programs_folder(root, binding)
    try:
        hubs = sorted(path for path in folder.iterdir() if path.is_dir()) if folder is not None else []
    except OSError:
        return None
    here = str(Path(state_directory).resolve())
    model = None
    found = []
    for hub in hubs:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", hub.name):
            continue
        model = model or _program_model()
        text = _bounded_text(hub / PROGRAM_DOCUMENT, model.PROGRAM_LIMIT_BYTES)
        try:
            doc = model.validate(json.loads(text)) if text is not None else None
        except (ValueError, RecursionError):
            doc = None
        if doc is None:
            continue
        mine = [index for index, line in enumerate(doc["lines"]) if line["found"]["source"] == "record"
                and isinstance(line["found"].get("path"), str) and str(Path(line["found"]["path"]).resolve()) == here]
        if len(mine) == 1:
            found.append((hub.name, doc, mine[0]))
    if len(found) != 1:
        return None
    name, doc, at = found[0]
    lines = doc["lines"]

    def member(index: int) -> dict:
        line = lines[index]
        path = line["found"].get("path")
        live = servers.get(str(Path(path).resolve())) if isinstance(path, str) and line["found"]["source"] in (
            "record", "preview") else None
        return {"name": member_name(line), "href": f"http://{live}/" if live else None}

    return {"name": doc["program"]["name"], "href": f"/program/{name}/",
            "previous": member(at - 1) if at > 0 else None,
            "next": member(at + 1) if at + 1 < len(lines) else None,
            "members": [{**member(index), "current": index == at} for index in range(len(lines))]}


def render_program(doc: dict, lines: dict[str, dict], *, theme_key: str, operator: str | None = None,
                   heard: str | None = None, machine: dict | None = None) -> str:
    """The hub's page: the program's document, what each line draws, when any member was last heard from and the machine,
    embedded, drawn by program.js."""
    view = {"title": doc["program"]["name"], "themeKey": theme_key}
    return "\n".join([
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="delivery-state-live">',
        f"<title>{_html_text(doc['program']['name'])}</title>",
        f'<link rel="stylesheet" href="{FONTS}">',
        f"<style>\n{_asset('line-map.css')}{_asset('program.css')}</style>",
        "</head>",
        "<body>",
        corner(operator),
        '<main id="app" class="program" data-source="embedded"></main>',
        f'<script type="application/json" id="delivery-program">{embed(doc)}</script>',
        f'<script type="application/json" id="program-lines">{embed(lines)}</script>',
        f'<script type="application/json" id="program-heard">{embed(heard)}</script>',
        *([f'<script type="application/json" id="delivery-machine">{embed(machine)}</script>'] if machine is not None else []),
        f'<script type="application/json" id="delivery-view">{embed(view)}</script>',
        f"<script>\n{_asset('page.js')}{_asset('machine.js')}{_asset('program.js')}</script>",
        "</body>",
        "</html>",
        "",
    ])


PROGRAM_DOCUMENT = "program.json"


def program_facts(found: dict, now: datetime) -> dict | None:
    """The state sheet's facts for a delivered line from what its folder holds now: a record's, an archive's or a
    hosted copy's files, or for a card the copy of its page when one was read, else the card itself (`card.json`).
    None when they can't be read."""
    sheet = _program_model().program_state
    path = Path(found["path"]) if isinstance(found.get("path"), str) else None
    if found["source"] != "card":
        return sheet.folder_facts(path, live=found["source"] == "record", copied=found["source"] == "hosted", now=now)
    if path is None:
        return None
    if (path / "state.json").is_file():
        return sheet.folder_facts(path, live=False, copied=True, now=now)
    text = _bounded_text(path / PROGRAM_CARD_FILE, PROGRAM_RECORD_BYTES)
    try:
        card = json.loads(text) if text is not None else None
    except (ValueError, RecursionError):
        card = None
    return sheet.card_facts(card, now, sheet.unread(path)) if _is_object(card) else None


def refreshed_program(doc: dict, now: datetime, heard: list | None = None) -> dict:
    """The hub's document with each record, archive and hosted line read again: its state, health marks, stops and
    the parties it waits on from what its folder holds now, and the program's state, headline, note, closed count and
    attention list from the lines. Where each member was found, its release from its ship pull requests (its state,
    branch and whether one is open) and how the lines stack stay as program-view built them; a hosted copy is as fresh
    as program-view last read it, and a card line from the copy of its page or its card kept beside the hub. A line
    whose folder can't be read now keeps the line program-view built, with the `stale` mark unless it closed. What an
    earlier build wrote beside a state (its flags and asks) goes. `heard`, when given, gains the times each member read
    was heard from: a live record's list, when a copy was last read, its last journal entry, and when a lane's run on it
    last got further."""
    model = _program_model()
    sheet = model.program_state
    lines, read = [], []
    for line in doc["lines"]:
        line = {name: value for name, value in line.items() if name not in ("flags", "asks")}
        found = line["found"]
        release = line["release"] if _is_object(line["release"]) else None
        if not model.delivered(found):
            # A plan-side line keeps the stale mark program-view gave it for a record it couldn't read, the unfound
            # mark of a member it hasn't seen yet, and the unlisted mark of a line no Epics row names.
            marks = [dict(mark) for mark in line.get("marks") or []
                     if mark.get("kind") in ("stale", "unfound", "unlisted")]
            lines.append({**line, "marks": marks})
            plan_side = sheet.line(line["row"], line["state"], None, release, now)
            read.append({**plan_side, "marks": [dict(mark) for mark in marks]})
            continue
        facts = program_facts(found, now)
        if facts is None:  # its folder can't be read now: the line stays as program-view built it
            kept, drawn = model.kept_line(line, doc["program"].get("attention"), doc["updated"], row=line["row"])
            lines.append({**line, **kept, "marks": model.keep_unlisted(line, kept["marks"])})
            read.append(drawn)
            continue
        if heard is not None:
            heard.extend((facts.get("listAt") if facts.get("live") else facts.get("readAt"), facts.get("lastEntry"),
                          facts.get("advancedAt")))
        drawn = sheet.line(line["row"], line["state"], facts, release, now)
        again = model.sheet_line(drawn, True)
        lines.append({**line, **again, "marks": model.keep_unlisted(line, again["marks"])})
        read.append(drawn)
    # Its membership is counted again from the lines read again; what failed to read, and its oldest evidence, stay.
    program = model.recounted({**doc["program"], **sheet.program_state(read), **model.attention(read)}, lines)
    return model.validate({**doc, "program": program, "lines": lines})


PROGRAM_MEMBER_FILES = ("state.json", "journal.jsonl", "needs-you.json")
# A member card the hub read, kept beside the copy of its page.
PROGRAM_CARD_FILE = "card.json"


def hub_stamp(path: Path, doc: dict | None, servers: str | None, now: datetime) -> str:
    """What the hub's page is drawn from, as one tag: program.json's and each record, archive and hosted line's files,
    a record's lane-run files among them, by size and mtime, the live servers the server named, the machine's live claims, and the minute, since Quiet, Out of date and the
    machine's load move with the clock. The live server answers a page's check with 304 while it stands."""
    def seen(file: Path) -> list:
        try:
            stat = file.stat()
        except OSError:
            return [str(file), None]
        return [str(file), stat.st_size, stat.st_mtime_ns]
    parts: list = [seen(path), servers or "", int(now.timestamp() // 60), state_views().ledger_key()]
    for line in (doc or {}).get("lines") or []:
        found = line.get("found") if _is_object(line) else None
        if _is_object(found) and found.get("source") in ("record", "archive", "hosted", "card") \
                and isinstance(found.get("path"), str):
            parts.extend(seen(Path(found["path"]) / name) for name in (
                *PROGRAM_MEMBER_FILES, *((PROGRAM_CARD_FILE,) if found["source"] == "card" else ())))
            if found["source"] == "record":
                with contextlib.suppress(OSError):
                    parts.extend(seen(file) for file in sorted((Path(found["path"]) / program_state.LANE_RUNS).glob("*.json")))
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:32]


def program(arguments: argparse.Namespace) -> int:
    """`program --program PATH`, or `program --folder NAME` for the hub program-view keeps under the binding's work
    directory: the hub's page, its record and archive lines read afresh from the members' records now. With
    `--stamp`, only the tag of what that page would be drawn from."""
    model = _program_model()
    if arguments.program:
        path = Path(arguments.program)
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", arguments.folder or ""):
        print("program: --folder must name one program folder", file=sys.stderr)
        return 2
    else:
        root = Path.cwd()
        try:
            binding = json.loads((root / arguments.binding).read_text(encoding="utf-8")) if arguments.binding else {}
        except (OSError, UnicodeError, ValueError, RecursionError):
            binding = {}
        folder = programs_folder(root, binding)
        if folder is None:
            print("program: not inside a git repository, so there is no program folder", file=sys.stderr)
            return 1
        path = folder / arguments.folder / PROGRAM_DOCUMENT
    text = _bounded_text(path, model.PROGRAM_LIMIT_BYTES + 1)
    now = datetime.fromisoformat(arguments.now.replace("Z", "+00:00")) if arguments.now else datetime.now(timezone.utc)
    servers = os.environ.get(LIVE_SERVERS_FLAG)
    if arguments.stamp:
        # Cheap, as the server asks it every few seconds for every open hub: program.json is read only for the folders
        # it names, never checked, and each member's files are only looked at, never read.
        try:
            listed = json.loads(text) if text is not None else None
        except (ValueError, RecursionError):
            listed = None
        sys.stdout.write(hub_stamp(path, listed if _is_object(listed) else None, servers, now) + "\n")
        return 0
    try:
        doc = model.validate(json.loads(text)) if text is not None else None
    except (ValueError, RecursionError) as error:
        said = error if isinstance(error, model.ProgramError) else "not JSON"
        print(f"program: {path} is no {model.SCHEMA_VERSION} document: {said}", file=sys.stderr)
        return 1
    if doc is None:
        print(f"program: no program document at {path}", file=sys.stderr)
        return 1
    heard: list = []
    doc = refreshed_program(doc, now, heard)
    folder = path.resolve().parent
    sys.stdout.write(render_program(doc, program_lines(doc, live_servers(servers)), theme_key=views_common.theme_key(folder),
                                    operator=checkout_operator(folder),
                                    heard=model.program_state.latest(heard), machine=program_machine(doc)))
    return 0


def main(argv: list[str] | None = None) -> int:
    # The pages are UTF-8 with plain newlines whatever the console uses: a Windows default can't hold their characters.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description="Print a delivery view for the delivery record on stdin.")
    commands = parser.add_subparsers(dest="command", required=True)
    drawn = commands.add_parser("line-map", help="the live line map")
    views_common.add_input_arguments(drawn)
    drawn.add_argument("--deadline-seconds", type=float, default=DEFAULT_DEADLINE_SECONDS,
                       help="the time all runs commands share, capped at the renderer's timeout less 5 seconds")
    listed = commands.add_parser("history", help="the delivery history")
    views_common.add_input_arguments(listed)
    listed.add_argument("--deadline-seconds", type=float, default=DEFAULT_DEADLINE_SECONDS,
                        help="the time all runs commands share, capped at the renderer's timeout less 5 seconds")
    listed.add_argument("--now", help="the history's as-of time, for tests; the clock otherwise")
    paged = commands.add_parser("runs", help="the runs page")
    views_common.add_input_arguments(paged)
    paged.add_argument("--deadline-seconds", type=float, default=DEFAULT_DEADLINE_SECONDS,
                       help="the time all runs commands share, capped at the renderer's timeout less 5 seconds")
    paged.add_argument("--now", help="the page's as-of time, for tests; the clock otherwise")
    hub = commands.add_parser("program", help="the program hub, from a program document program-view built")
    where = hub.add_mutually_exclusive_group(required=True)
    where.add_argument("--program", help="the delivery-program/1 document, program.json")
    where.add_argument("--folder", help="the program's folder name, under the binding's work directory's program/")
    hub.add_argument("--binding", default=".agents/orchestration.json",
                     help="the orchestration binding, relative to the repository top level, for --folder")
    hub.add_argument("--now", help="the clock, for tests; the clock otherwise")
    hub.add_argument("--stamp", action="store_true", help="print only the tag of what the page is drawn from")
    arguments = parser.parse_args(argv)
    try:
        return {"line-map": line_map, "history": history, "runs": runs,
                "program": program}[arguments.command](arguments)
    except ConfigError as error:
        print(f"{arguments.command}: {error}", file=sys.stderr)
        return 2


# Page assets

# The pages' three faces are the only thing they load; offline, the type falls back to the system's.
FONTS = "https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,300;0,6..72,400;0,6..72,500;1,6..72,400&family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500;600&display=swap"
THEME_SWITCH = ("<div class=\"theme-switch\" role=\"group\" aria-label=\"Theme\"><button type=\"button\" data-theme-pick=\"light\" aria-label=\"Light\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0 -8 0\"/><path d=\"M3 12h1m8 -9v1m8 8h1m-9 8v1m-6.4 -15.4l.7 .7m12.1 -.7l-.7 .7m0 11.4l.7 .7m-12.1 -.7l-.7 .7\"/></svg></button><button type=\"button\" data-theme-pick=\"dark\" aria-label=\"Dark\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M12 3c.132 0 .263 0 .393 0a7.5 7.5 0 0 0 7.92 12.446a9 9 0 1 1 -8.313 -12.454z\"/></svg></button></div>")


if __name__ == "__main__":
    raise SystemExit(main())
