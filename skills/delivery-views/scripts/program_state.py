#!/usr/bin/env python3
"""A program's state sheet: each line's one state, its health marks, whom it waits on and what it needs from the
operator, which line it branches off, and the program's state and attention list.

Pure over what program.py finds for each member, what its record or archive holds (`record_facts`), and each member's
release from its ship pull requests: `{"state": "On main" | "In QA" | None, "branch": ..., "waiting": bool}`, where
`waiting` is an open ship pull request. The clock is passed in. Stacking reads the program plan's `Cut from` column and
asks git one question through `check`; `git_check` answers it from a repository's remote branches.

Standard library only.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path


# A line's state, the first that holds: a record that closed, then a record still running, then the plan side.
CLOSED_STATES = ("On main", "In QA", "Ended", "Closed")
RUNNING_STATES = ("Needs you", "Waiting", "Merging", "In review", "Building", "Idle")
PLAN_STATES = ("Ready", "Planning", "Proposed")
STATES = CLOSED_STATES + RUNNING_STATES + PLAN_STATES
# What a document an earlier build wrote may still hold: its one running state, and the flags it set beside a state.
LEGACY_STATES = ("Running",)
LEGACY_FLAGS = ("Needs you", "Waiting", "Quiet", "Out of date")
# A line's health marks, in the order it carries them. A mark never changes the state or reaches the attention list.
MARKS = ("listener", "stale", "quiet")
PROGRAM_STATES = ("Needs you", "Underway", "Releasing", "Drafting", "Complete")
QUIET_SECONDS = 6 * 3600
STALE_SECONDS = 3600
# Queue stages whose candidate is still with a reviewer or a pipeline.
IN_FLIGHT = ("queued", "syncing", "synced", "checking", "checked", "merging")
# Whom a lane may wait on without naming a party: the lead, and the operator, whose wait is a Needs you item. The
# operator's names are run-delivery's OPERATOR_NAMES.
UNNAMED = ("lead", "operator", "user", "you")
# The words of the one need a closed line still adds: its open ship pull request is the operator's to merge.
SHIP_NEED = "Merge its ship pull request"
SHIP_KIND = "shipPullRequest"
# The most rows each half of the program's attention list holds; the page does the capping below that.
MAX_ATTENTION = 200


def parse_time(value: object) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def latest(values: Iterable[object]) -> str | None:
    """The latest of the timestamps given, as written; None when none parses."""
    best: tuple[datetime.datetime, str] | None = None
    for value in values:
        parsed = parse_time(value)
        if parsed is not None and (best is None or parsed > best[0]):
            best = (parsed, value)  # type: ignore[assignment]
    return best[1] if best else None


def _earlier(one: str | None, other: str | None) -> str | None:
    """The earlier of two timestamps, as written; a time beats none."""
    first, second = parse_time(one), parse_time(other)
    if first is None:
        return other if second is not None else None
    return one if second is None or first <= second else other


def _since_key(since: str | None) -> tuple[int, datetime.datetime]:
    """Longest wait first: the earliest time first, and none last."""
    parsed = parse_time(since)
    return (0, parsed) if parsed is not None else (1, datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))


def _said(value: object) -> str | None:
    """A string on one line with its spaces collapsed; None when it says nothing."""
    return " ".join(value.split()) or None if isinstance(value, str) else None


# -- what a record holds -------------------------------------------------------------------------------------------

def need_words(item: dict) -> str:
    """How a "Needs you" item is said on the hub: the supervisor's own headline for it when it words one, since the
    item's text is written for a row and repeats what waits on it; its text otherwise."""
    said = item.get("said")
    headline = said.get("headline") if isinstance(said, dict) else None
    return headline.strip() if isinstance(headline, str) and headline.strip() else item["text"]


def record_facts(state: dict, journal: Iterable[dict], needs: dict | None, *, live: bool,
                 read: str | None = None) -> dict:
    """What the sheet reads from a member's record (`live`) or its archived or hosted copy, and `read`, when the hub
    last read a hosted copy: whether it closed, whether every finish line is met, the operator's items on its "Needs
    you" list (`needs`, each {text, kind, since}) and whether the lead's not-listening item is there (`listener`), its
    last journal entry, when its list was last written (`listAt`), its stops (stories done of planned), whether a
    candidate is merging (`queued`), in review (`review`) or being built (`building`), the parties it waits on
    (`waits`, each {party, since}), and its integration branch. A record that closed needs and waits on nothing."""
    state = state if isinstance(state, dict) else {}
    entries = [entry for entry in journal if isinstance(entry, dict)]
    closed = any(entry.get("kind") == "delivery.closed" for entry in entries)
    finish = [line for line in state.get("finish") or [] if isinstance(line, dict)]
    last_entry = latest(entry.get("at") for entry in entries)
    items = []
    if isinstance(needs, dict) and needs.get("running") is not False and not closed:
        items = [item for item in needs.get("items") or []
                 if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]
    asked = [{"text": need_words(item), "kind": item["kind"] if isinstance(item.get("kind"), str) else None,
              "since": item["since"] if isinstance(item.get("since"), str) else None}
             for item in items if item.get("who") == "operator"]
    planned = [entry for entry in state.get("planned") or [] if isinstance(entry, dict)]
    queue = [entry for entry in state.get("queue") or [] if isinstance(entry, dict)]
    lanes = [lane for lane in state.get("lanes") or [] if isinstance(lane, dict)]
    # A story leaves the planned list when it is handed to the queue, so its stops are the stories in either, less a
    # candidate the queue stopped; done are the settled ones and the merged ones.
    total = {entry.get("subject") for entry in planned} | {
        entry.get("subject") for entry in queue if entry.get("stage") != "stopped"}
    done = {entry.get("subject") for entry in planned if entry.get("stage") == "settled"} | {
        entry.get("subject") for entry in queue if entry.get("stage") == "merged"}
    queued = any(entry.get("stage") in IN_FLIGHT and not entry.get("pending") for entry in queue)
    review = any(lane.get("state") == "reviewing" for lane in lanes) or any(
        entry.get("stage") == "review" for entry in planned) or any(
        entry.get("pending") and entry.get("stage") != "merged" for entry in queue)
    building = any(lane.get("state") == "working" for lane in lanes) or any(
        entry.get("stage") == "building" for entry in planned)
    integration = ((state.get("meta") or {}).get("integration") or {}).get("base")
    return {"live": live, "closed": closed, "finishMet": all(line.get("met") is True for line in finish),
            "needs": asked, "listener": any(item.get("kind") == "listener" for item in items),
            "lastEntry": last_entry, "listAt": needs.get("at") if isinstance(needs, dict) else None,
            "readAt": read, "stops": [len(done & total), len(total)], "queued": queued, "review": review,
            "building": building, "waits": [] if closed else named_waits(
                state, entries, {entry.get("subject") for entry in planned} | {entry.get("subject") for entry in queue}),
            "integration": integration if isinstance(integration, str) and integration else None}


def named_waits(state: dict, journal: list[dict], subjects: set) -> list[dict]:
    """The parties the delivery waits on, each {party, since} once with its earliest `since`, longest wait first: whom
    a lane `waiting` or `blocked` names (`waitingOn`, from the lane's `since`), and whom a standing story hold names
    (`story.held`'s `on`, from its entry's time). Never one of the delivery's own stories or lanes, the lead, the
    operator (whose wait is a Needs you item), or nobody: a wait is only what the record says."""
    lanes = [lane for lane in state.get("lanes") or [] if isinstance(lane, dict)]
    own = {subject for subject in subjects if isinstance(subject, str)} | {
        lane["id"] for lane in lanes if isinstance(lane.get("id"), str)}
    found: dict[str, str | None] = {}

    def add(who: object, since: object) -> None:
        party = _said(who)
        if party is None or party in own or party.lower() in UNNAMED:
            return
        since = since if isinstance(since, str) else None
        found[party] = _earlier(found[party], since) if party in found else since
    for lane in lanes:
        if lane.get("state") in ("blocked", "waiting"):
            add(lane.get("waitingOn"), lane.get("since"))
    held: dict[str, dict] = {}
    for entry in journal:
        subject = entry.get("subject")
        if entry.get("kind") == "story.held" and subject:
            held[subject] = entry
        elif entry.get("kind") in ("story.unheld", "lane.assigned"):
            held.pop(subject, None)
    for entry in held.values():
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        add(data.get("on"), entry.get("at"))
    order = list(found)
    return [{"party": party, "since": found[party]}
            for party in sorted(found, key=lambda party: (_since_key(found[party]), order.index(party)))]


NEEDS_FILE = "needs-you.json"


def folder_facts(folder: Path, *, live: bool, copied: bool = False) -> dict | None:
    """`record_facts` for the record (`live`), archived copy or hosted copy (`copied`) in `folder`: its state.json, its
    journal.jsonl (lines that aren't JSON are skipped) and its "Needs you" list. A hosted copy was last read when its
    state.json was last written. None when its state.json can't be read as JSON."""
    folder = Path(folder)
    try:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        written = os.stat(folder / "state.json").st_mtime if copied else None
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    journal = []
    try:
        lines = (folder / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    for text in lines:
        try:
            journal.append(json.loads(text))
        except (ValueError, RecursionError):
            continue
    try:
        needs = json.loads((folder / NEEDS_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        needs = None
    read = None if written is None else datetime.datetime.fromtimestamp(written, datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return record_facts(state, journal, needs, live=live, read=read)


# -- a line --------------------------------------------------------------------------------------------------------

def line_state(plan_state: str, facts: dict | None, release: dict | None) -> str:
    """The line's state, the first that holds. A record that closed: On main or In QA as its ship pull requests say,
    Ended (closed without every finish line met), else Closed. A record still running, or an archived or hosted copy
    that never closed: Needs you (an operator item), Waiting (no story building, in review or merging, and a named
    party), Merging (a candidate in the queue's flight), In review, Building, else Idle. Without a record, the plan-side
    state (Ready, Planning, Proposed)."""
    if facts is None:
        return plan_state
    if facts.get("closed"):
        released = (release or {}).get("state")
        if released in ("On main", "In QA"):
            return released
        return "Closed" if facts.get("finishMet") else "Ended"
    active = facts.get("queued") or facts.get("review") or facts.get("building")
    if facts.get("needs"):
        return "Needs you"
    if facts.get("waits") and not active:
        return "Waiting"
    if facts.get("queued"):
        return "Merging"
    if facts.get("review"):
        return "In review"
    return "Building" if facts.get("building") else "Idle"


def line_marks(state: str, facts: dict | None, now: datetime.datetime) -> list[dict]:
    """A running line's health marks, each {kind, since?}: `listener` (the lead's not-listening item is on its list),
    `stale` (a live record whose list wasn't rewritten for over an hour, or a hosted copy read over an hour ago) and
    `quiet` (no journal entry for 6 hours, and it waits on nobody). A closed or plan-side line has none."""
    if facts is None or state not in RUNNING_STATES:
        return []
    marks = []
    if facts.get("listener"):
        marks.append({"kind": "listener"})
    heard = facts.get("listAt") if facts.get("live") else facts.get("readAt")
    if facts.get("live") or facts.get("readAt") is not None:
        at = parse_time(heard)
        if at is None or (now - at).total_seconds() > STALE_SECONDS:
            marks.append({"kind": "stale", **({"since": heard} if at is not None else {})})
    last = parse_time(facts.get("lastEntry"))
    if last is not None and (now - last).total_seconds() > QUIET_SECONDS and not facts.get("waits"):
        marks.append({"kind": "quiet", "since": facts["lastEntry"]})
    return marks


def line(row: int, plan_state: str, facts: dict | None, release: dict | None, now: datetime.datetime) -> dict:
    """One line as the program sheet reads it: its state and marks, its stops, the operator's needs, the parties it
    waits on (`waits`, and their names in that order as `waitingOn`) and its release. A closed line keeps none of
    its record's needs or waits."""
    state = line_state(plan_state, facts, release)
    running = state in RUNNING_STATES
    waits = [dict(wait) for wait in (facts or {}).get("waits") or []] if running else []
    return {"row": row, "state": state, "marks": line_marks(state, facts, now),
            "stops": list((facts or {}).get("stops") or [0, 0]),
            "needs": [dict(need) for need in (facts or {}).get("needs") or []] if running else [],
            "waits": waits, "waitingOn": [wait["party"] for wait in waits],
            "release": dict(release) if release and (release.get("state") or release.get("waiting")) else None}


# -- the program -----------------------------------------------------------------------------------------------------

def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _rows(rows: list[int]) -> str:
    said = [str(n) for n in rows]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def program_state(lines: list[dict]) -> dict:
    """The program's state and headline, the first that holds, from its lines in table order, and the note a stale
    line adds beneath it. The headline and note stay for older readers; the page draws the attention list instead."""
    stale = [entry["row"] for entry in lines if any(mark["kind"] == "stale" for mark in entry.get("marks") or [])]
    note = None
    if stale:
        note = (f"Line {stale[0]} is out of date: nothing new from it for over an hour." if len(stale) == 1 else
                f"Lines {_rows(stale)} are out of date: nothing new from them for over an hour.")
    states = [entry["state"] for entry in lines]
    asking = next((entry for entry in lines if entry["state"] == "Needs you" and entry.get("needs")), None)
    if asking is not None:
        item = asking["needs"][0]["text"].strip().rstrip(".")
        return {"state": "Needs you", "headline": f"Line {asking['row']} needs you: {item}.", "note": note}
    running = [entry for entry in lines if entry["state"] in RUNNING_STATES]
    if running:
        def along(entry: dict) -> tuple[float, int]:
            done, total = entry["stops"]
            return (done / total if total else 0.0, done)
        best = max(running, key=along)  # max keeps the first of equals: the earliest row
        done, total = best["stops"]
        return {"state": "Underway", "headline": f"Line {best['row']} is running: {done} of {total} stops.",
                "note": note}
    closed = sum(1 for state in states if state in CLOSED_STATES)
    in_qa = states.count("In QA")
    if "Closed" in states or in_qa:
        return {"state": "Releasing", "headline": f"{_count(closed, 'line', 'lines')} closed; {in_qa} in QA.",
                "note": note}
    if not lines:
        return {"state": "Drafting", "headline": "No lines yet.", "note": note}
    unstarted = next((entry for entry in lines if entry["state"] in PLAN_STATES), None)
    if unstarted is not None:
        return {"state": "Drafting", "headline": f"Planning line {unstarted['row']}.", "note": note}
    ended = states.count("Ended")
    headline = f"Delivered: {_count(states.count('On main'), 'line', 'lines')} on main."
    return {"state": "Complete", "headline": headline + (f" {ended} ended." if ended else ""), "note": note}


def closed_count(lines: list[dict]) -> list[int]:
    """[closed lines, lines]: how many lines are On main, In QA, Ended or Closed, of all of them."""
    return [sum(1 for entry in lines if entry["state"] in CLOSED_STATES), len(lines)]


def attention(lines: list[dict]) -> dict:
    """What needs the operator, from the lines in table order. `needs`: every operator item of a running line, each
    {rows, text, kind, since}, in line order, and a closed line's open ship pull request, which only the operator
    merges. `waiting`: one row per named party across the lines, {party, rows, since} with its earliest `since`,
    longest wait first. Each holds at most MAX_ATTENTION rows."""
    needs = []
    waiting: dict[str, dict] = {}
    for entry in lines:
        if entry["state"] in CLOSED_STATES:
            if (entry.get("release") or {}).get("waiting"):
                needs.append({"rows": [entry["row"]], "text": SHIP_NEED, "kind": SHIP_KIND, "since": None})
            continue
        needs.extend({"rows": [entry["row"]], "text": need["text"], "kind": need.get("kind"),
                      "since": need.get("since")} for need in entry.get("needs") or [])
        for wait in entry.get("waits") or []:
            row = waiting.setdefault(wait["party"], {"party": wait["party"], "rows": [], "since": wait.get("since")})
            if entry["row"] not in row["rows"]:
                row["rows"].append(entry["row"])
            row["since"] = _earlier(row["since"], wait.get("since"))
    order = list(waiting)
    rows = sorted(waiting.values(), key=lambda row: (_since_key(row["since"]), order.index(row["party"])))
    return {"needs": needs[:MAX_ATTENTION], "waiting": rows[:MAX_ATTENTION]}


# -- stacking ------------------------------------------------------------------------------------------------------

def branches_of(member: dict) -> Callable[[str], bool]:
    """Whether a branch name is one of the member's: its integration branch (recorded, or `integration-<KEY>`),
    `ship/<KEY>`, or `ship/<KEY>-…`."""
    key = member.get("key")
    own = {member.get("integration"), f"integration-{key}" if key else None} - {None}

    def names(branch: str) -> bool:
        return branch in own or bool(key) and (branch == f"ship/{key}" or branch.startswith(f"ship/{key}-"))
    return names


def stacking(members: list[dict], *, default: str,
             check: Callable[[str, str], bool | None]) -> tuple[dict[int, dict], list[str]]:
    """Which line each line branches off, and the warnings stacking raises.

    Each member is {row, key, cutFrom, dependsOn, state, integration}: `integration` is its integration branch, None
    while it has none. A line is drawn off the line whose branch its `Cut from` names, whatever the table order; an
    empty `Cut from`, or the default branch, draws it from the default branch. A `Cut from` naming no line's branch,
    the line's own, or one in a cycle, is drawn from the default branch with a warning. `check(cut, branch)` says
    whether the line's integration branch shares work with the branch its `Cut from` names (False: their merge-base is
    on the default branch; None: it can't tell); it is asked only while the parent isn't On main. A line with no
    integration branch yet is dashed, drawn from its `Cut from` when it has one (the default branch included), else
    from the last line its `Depends on` names; a line with an integration branch and no `Cut from` is drawn from the
    default branch whatever its `Depends on` says."""
    rows = {member["row"]: member for member in members}
    parent: dict[int, int | None] = {}
    warnings: list[str] = []
    for member in members:
        row, cut = member["row"], member.get("cutFrom")
        if not cut or cut == default:
            named = None
            if not cut and member.get("integration") is None:  # a Cut from naming the default branch is drawn so
                named = next((n for n in reversed(member.get("dependsOn") or []) if n in rows and n != row), None)
            parent[row] = named
            continue
        if branches_of(member)(cut):
            warnings.append(f"row {row}'s Cut from, {cut}, names its own branch, so it is drawn from {default}")
            parent[row] = None
            continue
        owner = next((other["row"] for other in members if other["row"] != row and branches_of(other)(cut)), None)
        if owner is None:
            warnings.append(f"row {row}'s Cut from, {cut}, names no line's branch and not {default}, so it is drawn "
                            f"from {default}")
        parent[row] = owner
    # A cycle: following parents from a row comes back to it. Every row on it is drawn from the default branch.
    cycles: list[list[int]] = []
    seen: set[int] = set()
    for start in parent:
        path, row = [], start
        while row is not None and row not in seen and row not in path:
            path.append(row)
            row = parent.get(row)
        if row is not None and row in path:
            cycle = sorted(path[path.index(row):])
            cycles.append(cycle)
        seen.update(path)
    for cycle in cycles:
        for row in cycle:
            parent[row] = None
        warnings.append(f"rows {_rows(cycle)} name each other's branches in Cut from, a cycle, so they are drawn from "
                        f"{default}")
    for member in members:
        row, owner, cut = member["row"], parent[member["row"]], member.get("cutFrom")
        branch = member.get("integration")
        if owner is None or not branch or not cut or rows[owner].get("state") == "On main":
            continue
        if check(cut, branch) is False:
            warnings.append(f"row {row} shares no work with {cut}, which its Cut from names: its integration branch "
                            f"was cut from {default}'s history, so check its Cut from")
    drawn = {member["row"]: {"from": parent[member["row"]], "dashed": member.get("integration") is None}
             for member in members}
    return drawn, warnings


def git_check(root: Path, remote: str, default: str) -> Callable[[str, str], bool | None]:
    """`check` for stacking, from the remote's branches as last fetched in the repository at `root`: True when the
    merge-base of `<remote>/<cut>` and `<remote>/<branch>` isn't reachable from `<remote>/<default>`, False when it
    is (or they share no history), None when a branch isn't there to ask."""
    def git(*argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *argv], cwd=root, capture_output=True, text=True, check=False)

    def ref(name: str) -> str | None:
        full = f"refs/remotes/{remote}/{name}"
        return full if git("rev-parse", "--verify", "--quiet", full).returncode == 0 else None

    def check(cut: str, branch: str) -> bool | None:
        cut_ref, branch_ref, default_ref = ref(cut), ref(branch), ref(default)
        if not (cut_ref and branch_ref and default_ref):
            return None
        base = git("merge-base", cut_ref, branch_ref)
        if base.returncode != 0 or not base.stdout.strip():
            return False
        return git("merge-base", "--is-ancestor", base.stdout.strip(), default_ref).returncode != 0
    return check
