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
import re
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
# `unfound` is a plan-side line's: a member the hub looked for and hasn't seen yet, with why. `unlisted` is a line's
# that no Epics row names, drawn from a delivery that claims the program, with why, whatever its state.
MARKS = ("listener", "stale", "quiet", "page", "unfound", "unlisted")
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
NAMED_KIND = "namedWait"
FOLLOW_UP_STATES = ("waiting", "merged", "stopped")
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
    item's text is written for a row and repeats what waits on it; its text otherwise. A lead's item overdue at the
    operator's level says, in the table of wait sentences' words, since when the lead hasn't acted on it."""
    said = item.get("said")
    headline = said.get("headline") if isinstance(said, dict) else None
    words = headline.strip() if isinstance(headline, str) and headline.strip() else item["text"]
    if not escalated(item):
        return words
    return _wait_said("needsYou", "leadOverdue", {"since": item.get("since") or "it was listed", "headline": words})


def escalated(item: dict) -> bool:
    """Whether a lead's item stood past the operator's limit: only the operator can move a lead who isn't acting."""
    overdue = item.get("overdue")
    return item.get("who") == "lead" and isinstance(overdue, dict) and overdue.get("level") == "operator"


_WAIT_WORDS: list = []


def _wait_said(group: str, name: str, fields: dict) -> str:
    """One sentence from orchestrate-work's table of wait sentences, read through its own state tool once."""
    if not _WAIT_WORDS:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "program_wait_words", Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts" / "delivery_state.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        _WAIT_WORDS.append((tool, tool.load_wait_words()))
    tool, table = _WAIT_WORDS[0]
    return tool.wait_said(table, group, name, fields)


def record_facts(state: dict, journal: Iterable[dict], needs: dict | None, *, live: bool,
                 read: str | None = None) -> dict:
    """What the sheet reads from a member's record (`live`) or its archived or hosted copy, and `read`, when the hub
    last read a hosted copy: whether it closed, whether every finish line is met, the operator's items on its "Needs
    you" list and each lead's item overdue at the operator's level (`needs`, each {text, kind, since, waitingOn},
    `waitingOn` the operator or the lead) and whether the lead's not-listening item is there (`listener`), its
    last journal entry, when its list was last written (`listAt`), its stops (stories done of planned), whether a
    candidate is merging (`queued`, never one a standing merge wait holds), in review (`review`) or being built
    (`building`), the parties it waits on (`waits`, each {party, since}), and its integration branch. A need keeps its
    journal entry's id (`entry`) when its item names a whole one. A `namedWait` item on a named party is no need: its
    party is a wait; one on the operator or the lead stays a need.
    A record that closed needs and waits on nothing, but keeps its standing release waits (`releaseWaits`), which
    outlive the close until its release reads On main. `landed` is the branches its integration landed on since the last
    story merged (`landed_on`)."""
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
              "since": item["since"] if isinstance(item.get("since"), str) else None,
              "waitingOn": "operator" if item.get("who") == "operator" else "lead",
              **({"entry": entry} if (entry := need_entry(item)) is not None else {})}
             for item in items if (item.get("who") == "operator" or escalated(item)) and not named_party(item)]
    planned = [entry for entry in state.get("planned") or [] if isinstance(entry, dict)]
    queue = [entry for entry in state.get("queue") or [] if isinstance(entry, dict)]
    lanes = [lane for lane in state.get("lanes") or [] if isinstance(lane, dict)]
    # A story leaves the planned list when it is handed to the queue, so its stops are the stories in either, less a
    # candidate the queue stopped; done are the settled ones and the merged ones.
    total = {entry.get("subject") for entry in planned} | {
        entry.get("subject") for entry in queue if entry.get("stage") != "stopped"}
    done = {entry.get("subject") for entry in planned if entry.get("stage") == "settled"} | {
        entry.get("subject") for entry in queue if entry.get("stage") == "merged"}
    standing = standing_waits(entries)
    held, every = merge_holds(standing)
    queued = not every and any(entry.get("stage") in IN_FLIGHT and not entry.get("pending")
                               and entry.get("subject") not in held for entry in queue)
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
            "releaseWaits": release_waits(standing) if closed else [], "landed": landed_on(entries),
            "integration": integration if isinstance(integration, str) and integration else None}


def landed_on(entries: list[dict]) -> list[str]:
    """The target of each `integration.landed` after the last `candidate.merged`, in the record's own order, never by
    `at`: two machines' clocks can disagree. A story merged after a landing hasn't landed with it."""
    targets: list[str] = []
    for entry in entries:
        if entry.get("kind") == "candidate.merged":
            targets = []
        elif entry.get("kind") == "integration.landed" and isinstance(entry.get("data"), dict):
            target = entry["data"].get("target")
            if isinstance(target, str) and target:
                targets.append(target)
    return targets


def landed_release(facts: dict | None, release: dict | None, default: str | None) -> dict | None:
    """A member's release: On main when it closed and its record says it landed on the `default` branch, whatever that
    branch was merged from, else `release` as it is. Ship pull requests that say anything, a state or one open, are
    the release's word."""
    if release is not None and (release.get("state") is not None or release.get("waiting")):
        return release
    if not facts or not facts.get("closed") or not default or default not in (facts.get("landed") or []):
        return release
    return {"state": "On main", "branch": None, "waiting": False}


def named_party(item: dict) -> bool:
    """Whether a "Needs you" item is a named wait on a party the hub lists as a wait: a `namedWait` whose `on` is no
    one `named_waits` leaves out, so a wait on the operator or the lead stays a need."""
    fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
    party = _said(fields.get("on"))
    return item.get("kind") == NAMED_KIND and party is not None and party.lower() not in UNNAMED


def need_entry(item: dict) -> int | None:
    """The journal entry a "Needs you" item came from, when its fields name a whole one: with the delivery's key, a
    question's identity."""
    fields = item.get("fields")
    entry = fields.get("entry") if isinstance(fields, dict) else None
    return entry if type(entry) is int and entry > 0 else None


def standing_waits(journal: list[dict]) -> list[dict]:
    """The named waits still standing, in journal order: each `wait.named` no `wait.cleared` answers."""
    cleared = {answered for entry in journal if entry.get("kind") == "wait.cleared"
               for answered in entry.get("answers") or [] if isinstance(entry.get("answers"), list)}
    return [entry for entry in journal if entry.get("kind") == "wait.named" and entry.get("id") not in cleared
            and isinstance(entry.get("data"), dict)]


def merge_holds(standing: list[dict]) -> tuple[set, bool]:
    """The stories standing merge waits hold, and whether one holds every merge: an approval's naming no story."""
    held: set = set()
    every = False
    for entry in standing:
        data = entry["data"]
        if data.get("holds") != "merge":
            continue
        stories = data.get("stories") or []
        if "approval" in data and isinstance(stories, list):
            held.update(story for story in stories if isinstance(story, str))
            every = every or not stories
        elif isinstance(entry.get("subject"), str):
            held.add(entry["subject"])
    return held, every


def release_waits(standing: list[dict]) -> list[dict]:
    """The parties standing release waits name, each {party, since} once with its earliest `since`, longest first."""
    found: dict[str, str | None] = {}
    for entry in standing:
        party = _said(entry["data"].get("on"))
        if entry["data"].get("holds") != "release" or party is None or party.lower() in UNNAMED:
            continue
        since = entry.get("at") if isinstance(entry.get("at"), str) else None
        found[party] = _earlier(found[party], since) if party in found else since
    order = list(found)
    return [{"party": party, "since": found[party]}
            for party in sorted(found, key=lambda party: (_since_key(found[party]), order.index(party)))]


def follow_up(key: str, state: object, member: str) -> dict | None:
    """`key`'s follow-up record read for `member`, {key, merged, total, state}: how many of its pull requests merged, of
    how many, and its state, stopped when one stopped, merged when every one merged, else waiting. None when its
    `meta.followUp` isn't `member`'s, or names no pull request it can read."""
    follow = ((state.get("meta") or {}) if isinstance(state, dict) else {}).get("followUp")
    prs = follow.get("prs") if isinstance(follow, dict) and follow.get("of") == member else None
    if not isinstance(prs, list) or not prs or not all(
            isinstance(pr, dict) and pr.get("state") in FOLLOW_UP_STATES for pr in prs):
        return None
    states = [pr["state"] for pr in prs]
    merged = states.count("merged")
    return {"key": key, "merged": merged, "total": len(prs),
            "state": "stopped" if "stopped" in states else "merged" if merged == len(prs) else "waiting"}


def card_facts(card: dict, now: datetime.datetime, unread: str | None = None) -> dict:
    """`record_facts` from a member card (`member-card/1`) alone, for a member whose page can't be read: closed when its
    phase is closed or ended, every finish line met when closed, its stops and integration branch as it says, and no
    needs or waits. Its `at` is when it was last heard from, so a running card older than an hour draws `stale`; an `at`
    after `now` reads as `now`. When the page it names couldn't be read, `unread` is why, and its `page` mark says so
    since that time."""
    phase = card.get("phase")
    at = parse_time(card.get("at"))
    heard = (min(at, now).strftime("%Y-%m-%dT%H:%M:%SZ") if at is not None else None)
    stops = card.get("stops")
    stops = (list(stops) if isinstance(stops, list) and len(stops) == 2 and all(
        type(n) is int and n >= 0 for n in stops) and stops[0] <= stops[1] else [0, 0])
    integration = card.get("integration")
    return {"live": False, "closed": phase in ("closed", "ended"), "finishMet": phase == "closed", "needs": [],
            "listener": False, "lastEntry": heard, "listAt": heard, "readAt": heard, "stops": stops, "queued": False,
            "review": False, "building": False, "waits": [], "releaseWaits": [],
            "integration": integration if isinstance(integration, str) and integration else None,
            "page": unread_mark("card", unread, heard) if unread and card.get("page") else None}


def named_waits(state: dict, journal: list[dict], subjects: set) -> list[dict]:
    """The parties the delivery waits on, each {party, since} once with its earliest `since`, longest wait first: whom
    a lane `waiting` or `blocked` names (`waitingOn`, from the lane's `since`), whom a standing story hold names
    (`story.held`'s `on`, from its entry's time), and whom a standing named wait names (`wait.named`'s `on`, from its
    entry's time). Never one of the delivery's own stories or lanes, the lead, the operator (whose wait is a Needs
    you item), or nobody: a wait is only what the record says."""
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
    for entry in [*held.values(), *standing_waits(journal)]:
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        add(data.get("on"), entry.get("at"))
    order = list(found)
    return [{"party": party, "since": found[party]}
            for party in sorted(found, key=lambda party: (_since_key(found[party]), order.index(party)))]


# A lane's run: its two entries, and the file beside the record that says where one is while it goes, as run-delivery's
# `gate` and `check` write it. A file of any other version is read as no run.
RUN_STARTED, RUN_FINISHED = "lane.run.started", "lane.run.finished"
LANE_RUNS = "lane-runs"
LANE_RUN_FORMAT = "lane-run/1"
LANE_RUN_LIMIT_BYTES = 2 * 1024 * 1024
LANE_RUN_RESULTS = 400
LANE_RUN_FAILING = 10
LANE_RUN_TEXT = 600
LANE_RUN_RESULT = ("passed", "failed", "skipped")


def open_runs(journal: Iterable[dict]) -> dict[str, dict]:
    """Each story's latest `lane.run.started` that no `lane.run.finished` answers, by story, in the journal's order."""
    latest_start: dict[str, dict] = {}
    answered = set()
    for entry in journal:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") == RUN_STARTED and isinstance(entry.get("subject"), str) and isinstance(entry.get("data"), dict):
            latest_start[entry["subject"]] = entry
        elif entry.get("kind") == RUN_FINISHED and isinstance(entry.get("answers"), list):
            answered.update(number for number in entry["answers"] if type(number) is int)
    return {story: entry for story, entry in latest_start.items() if entry.get("id") not in answered}


def run_results(results: object) -> list[dict]:
    """A run's results cut to what a view draws of each: its check, result, seconds, whether only some of its tests ran,
    and at most ten failing tests with how many more. Nothing else a result holds is kept."""
    kept = []
    for result in results if isinstance(results, list) else ():
        if not isinstance(result, dict) or not _said(result.get("check")) or result.get("result") not in LANE_RUN_RESULT:
            continue
        failing = [name for name in result.get("failing") or [] if isinstance(name, str) and name] if isinstance(
            result.get("failing"), list) else []
        more = (_whole(result.get("more")) or 0) + max(0, len(failing) - LANE_RUN_FAILING)
        kept.append({"check": _cut(result["check"]), "result": result["result"],
                     **({"seconds": result["seconds"]} if _amount(result.get("seconds")) else {}),
                     **({"partial": True} if result.get("partial") is True else {}),
                     **({"failing": [_cut(name) for name in failing[:LANE_RUN_FAILING]]} if failing else {}),
                     **({"more": more} if more else {})})
        if len(kept) == LANE_RUN_RESULTS:
            break
    return kept


def _cut(words: str) -> str:
    return words if len(words) <= LANE_RUN_TEXT else words[:LANE_RUN_TEXT - 1] + "…"


def _whole(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2 ** 53 else None


def _amount(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value < 2 ** 53


def lane_runs(folder: Path, journal: Iterable[dict]) -> dict[str, dict]:
    """Where each run still going on this machine is, by story: the file beside the record that names the story's latest
    unanswered start, cut to the run's id, start, counts, results, check in hand, wait for slots and last advance. Its
    process, head and anything else the file holds are left out. A run with no such file, as one started on another
    seat has none, isn't here: its entry alone says it goes."""
    runs = {}
    for story, start in open_runs(journal).items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", story):
            continue
        path = Path(folder) / LANE_RUNS / f"{story}.json"
        try:
            if path.parent.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size > LANE_RUN_LIMIT_BYTES:
                continue
            said = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue
        if (not isinstance(said, dict) or said.get("version") != LANE_RUN_FORMAT or not isinstance(said.get("run"), str)
                or said["run"] != start["data"].get("run") or None in (_whole(said.get("total")), _whole(said.get("done")))):
            continue
        time = lambda value: value if isinstance(value, str) and len(value) <= 64 and parse_time(value) is not None else None
        run = {"run": _cut(said["run"]), "total": said["total"], "done": said["done"], "results": run_results(said.get("results")),
               "preparing": said.get("preparing") is True}
        for name in ("startedAt", "advancedAt", "finishedAt"):
            if time(said.get(name)):
                run[name] = said[name]
        check, waiting = said.get("check"), said.get("waiting")
        if isinstance(check, dict) and _said(check.get("id")):
            run["check"] = {"id": _cut(check["id"]), **({"startedAt": check["startedAt"]} if time(check.get("startedAt")) else {}),
                            **({"usualSeconds": check["usualSeconds"]} if _amount(check.get("usualSeconds")) else {})}
        if isinstance(waiting, dict) and _said(waiting.get("check")):
            run["waiting"] = {"check": _cut(waiting["check"]), **({"since": waiting["since"]} if time(waiting.get("since")) else {})}
        runs[story] = run
    return runs


def runs_going(folder: Path, journal: list[dict]) -> list[dict]:
    """A member's lane runs as the hub draws them, oldest first: each run's story and kind, and, from its file, its
    counts, how many checks failed, and the check in hand or the one waiting for slots. A run with no file here has its
    story and kind alone."""
    held = lane_runs(folder, journal)
    going = []
    for story, start in open_runs(journal).items():
        run = held.get(story)
        if run is not None and "finishedAt" in run:
            continue
        going.append({"story": story[:64], "kind": "gate" if start["data"].get("kind") == "gate" else "check",
                      **({} if run is None else {
                          "total": run["total"], "done": run["done"],
                          "failed": sum(1 for result in run["results"] if result["result"] == "failed"),
                          **({"check": run["check"]["id"]} if "check" in run else {}),
                          **({"waiting": run["waiting"]["check"]} if "waiting" in run else {})})})
    return going


NEEDS_FILE = "needs-you.json"
# What a member's hosted publisher writes beside its record, as delivery-views' hosted.py names each, and, for a hosted
# copy, when its page's viewer last confirmed the cut the hub read.
HOSTED_IDENTITY = "hosted-identity.json"
HOSTED_STATUS = "hosted-status.json"
HOSTED_OWNER = "hosted-owner.json"
HOSTED_TERMINAL = "hosted-terminal.json"
HOSTED_CURRENT = "hosted-current.json"
PAGE_AWAY = ("failed", "stopped", "final-publication-pending")
PAGE_WATCHED = ("current", "pending", "retrying")


def _json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None


def _stamp(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _millis(value: object) -> str | None:
    return _stamp(value / 1000) if type(value) is int and value > 0 else None


def page_mark(state: str | None, *, since: str | None, owner_running: bool, heard: str | None) -> dict | None:
    """The `page` mark for a member whose hosted page has fallen behind, from its publisher's `state` as the publisher
    reads its own status: {kind, since, why}. `failed`, `stopped` and `final-publication-pending` are behind since
    `since`; `current`, `pending` and `retrying` are behind only once its watcher no longer runs (`owner_running`),
    since it was last `heard` from, as `owner_gone`. Any other state, or none, has no mark."""
    if state in PAGE_AWAY:
        return {"kind": "page", **({"since": since} if since else {}), "why": state}
    if state in PAGE_WATCHED and not owner_running:
        return {"kind": "page", **({"since": heard} if heard else {}), "why": "owner_gone"}
    return None


def hosted_page(folder: Path, *, closed: bool, alive: Callable[[object], bool] | None) -> dict | None:
    """`page_mark` for a record or archive whose hosted identity sits beside it, as its publisher left its status, its
    owner and its final cut. A closed member's state is its final cut's: final-published once the publisher accepted
    the terminal cut it asked for, else final-publication-pending. A watcher is running while `alive` (delivery-views'
    hosted.process_matches unless given) says its owner record matches a running process, and was last heard from at
    the newest of its owner, status and identity files' writes, or its last confirmation when that is later."""
    identity = _json(folder / HOSTED_IDENTITY)
    terminal = _json(folder / HOSTED_TERMINAL)
    if not isinstance(identity, dict) and not isinstance(terminal, dict):
        return None
    status = _json(folder / HOSTED_STATUS)
    status = status if isinstance(status, dict) else {}
    receipt = identity.get("receipt") if isinstance(identity, dict) and isinstance(identity.get("receipt"), dict) else {}
    state = status.get("state") if isinstance(status.get("state"), str) else None
    if closed or isinstance(terminal, dict):
        published = (isinstance(terminal, dict) and terminal.get("state") == "published"
                     and terminal.get("digest") is not None and terminal.get("digest") == receipt.get("digest"))
        state = "final-published" if published or state == "final-published" and terminal is None else \
            "final-publication-pending"
    since = _millis(status.get("since")) or _millis(receipt.get("publishedAt"))
    if state not in PAGE_WATCHED:
        return page_mark(state, since=since, owner_running=True, heard=None)
    if alive is None:
        if str(Path(__file__).resolve().parent) not in __import__("sys").path:
            __import__("sys").path.insert(0, str(Path(__file__).resolve().parent))
        import hosted  # noqa: E402  (delivery-views' publisher, beside this file)
        alive = hosted.process_matches
    owner = _json(folder / HOSTED_OWNER)
    written = []
    for name in (HOSTED_OWNER, HOSTED_STATUS, HOSTED_IDENTITY):
        try:
            written.append(os.stat(folder / name).st_mtime)
        except OSError:
            continue
    confirmed = status.get("sourceConfirmedAt")
    if type(confirmed) is int and confirmed > 0:
        written.append(confirmed / 1000)
    return page_mark(state, since=since, owner_running=alive(owner), heard=_stamp(max(written)) if written else None)


def unread(folder: Path) -> str | None:
    """Why the hub's last read of the hosted page kept in `folder` failed ("answered 403"); None when it was read."""
    current = _json(Path(folder) / HOSTED_CURRENT)
    said = current.get("unread") if isinstance(current, dict) else None
    return said if isinstance(said, str) and said else None


def unread_mark(standing: str, said: str, since: str | None) -> dict:
    """The `page` mark of a line that stands on its member's `card` or an earlier `copy` because the page couldn't be
    read, with what was `said`, since the time its facts are from: `unread-card: answered 403`."""
    return {"kind": "page", **({"since": since} if since else {}), "why": f"unread-{standing}: {said}"}


def copy_page(folder: Path, now: datetime.datetime, read: str | None = None) -> tuple[dict | None, bool]:
    """The `page` mark for a member from another repository, read from its hosted page, and whether its viewer has
    confirmed the cut the hub read within STALE_SECONDS. A page the hub couldn't read last time is marked with why
    (`unread_mark`), since that confirmation, else since the copy was `read`; one read but not confirmed that long is
    `unconfirmed`, since its last confirmation. No mark otherwise."""
    current = _json(folder / HOSTED_CURRENT)
    confirmed = current.get("sourceConfirmedAt") if isinstance(current, dict) else None
    since = _millis(confirmed)
    fresh = since is not None and now.timestamp() - confirmed / 1000 <= STALE_SECONDS
    said = unread(folder)
    if said:
        return unread_mark("copy", said, since or read), fresh
    return None if fresh else {"kind": "page", **({"since": since} if since else {}), "why": "unconfirmed"}, fresh


def folder_facts(folder: Path, *, live: bool, copied: bool = False, alive: Callable[[object], bool] | None = None,
                 now: datetime.datetime | None = None) -> dict | None:
    """`record_facts` for the record (`live`), archived copy or hosted copy (`copied`) in `folder`: its state.json, its
    journal.jsonl (lines that aren't JSON are skipped) and its "Needs you" list, and its `page` mark, from its hosted
    publisher's files (`hosted_page`, with `alive`) or, for a hosted copy, its last confirmation at `now`
    (`copy_page`). A record with a lane's run going on this machine is building, and carries when the run last got
    further (`advancedAt`). A hosted copy unconfirmed that long lists none of its items. A hosted copy was last read when its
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
    if copied:
        page, fresh = copy_page(folder, now or datetime.datetime.now(datetime.timezone.utc), read)
        facts = record_facts(state, journal, needs if fresh else None, live=live, read=read)
    else:
        facts = record_facts(state, journal, needs, live=live, read=read)
        page = hosted_page(folder, closed=facts["closed"], alive=alive)
        going = [run for run in lane_runs(folder, journal).values() if "finishedAt" not in run] if not facts["closed"] else []
        if going:
            # A lane whose gate or check goes is building, and was heard from when that run last got further.
            facts = {**facts, "building": True, "advancedAt": latest(run.get("advancedAt") for run in going)}
    return {**facts, "page": page}


# -- a line --------------------------------------------------------------------------------------------------------

def line_state(plan_state: str, facts: dict | None, release: dict | None) -> str:
    """The line's state, the first that holds. A record that closed: On main or In QA as its release says (landed_release),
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
    `stale` (a live record whose list wasn't rewritten for over an hour, or a hosted copy read over an hour ago),
    `quiet` (no journal entry for 6 hours, no lane's run got further in them, and it waits on nobody) and `page` (its hosted page has fallen behind, with
    `why`). A closed line carries only its `page` mark, while its final cut isn't published; a plan-side line none."""
    if facts is None:
        return []
    page = [dict(facts["page"])] if isinstance(facts.get("page"), dict) else []
    if state not in RUNNING_STATES:
        return page if state in CLOSED_STATES else []
    marks = []
    if facts.get("listener"):
        marks.append({"kind": "listener"})
    heard = facts.get("listAt") if facts.get("live") else facts.get("readAt")
    if facts.get("live") or facts.get("readAt") is not None:
        at = parse_time(heard)
        if at is None or (now - at).total_seconds() > STALE_SECONDS:
            marks.append({"kind": "stale", **({"since": heard} if at is not None else {})})
    moved = latest((facts.get("lastEntry"), facts.get("advancedAt")))
    if moved is not None and (now - parse_time(moved)).total_seconds() > QUIET_SECONDS and not facts.get("waits"):
        marks.append({"kind": "quiet", "since": moved})
    return marks + page


def line(row: int, plan_state: str, facts: dict | None, release: dict | None, now: datetime.datetime) -> dict:
    """One line as the program sheet reads it: its state and marks, its stops, the operator's needs, the parties it
    waits on (`waits`, and their names in that order as `waitingOn`) and its release. A closed line keeps none of
    its record's needs, and waits only on its standing release waits' parties, until it reads On main."""
    state = line_state(plan_state, facts, release)
    running = state in RUNNING_STATES
    waits = [dict(wait) for wait in (facts or {}).get("waits" if running else "releaseWaits") or []] if (
        state in RUNNING_STATES + CLOSED_STATES and state != "On main") else []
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


READY_STATES = ("ready", "failing", "stale", "unchecked")
READY_ITEMS = 200
READY_WORDS = 600


def _ready_words(value: object) -> str | None:
    """A failure's last line as the hub keeps it: one line, at most READY_WORDS characters, or None."""
    said = " ".join(str(value).split()) if isinstance(value, str) else ""
    return said[-READY_WORDS:] or None


def readiness(record: object, head: Callable[[str], str | None]) -> dict:
    """The program's `ready`, from program-ready's `program-ready/1` record and `head(branch)`, the remote's head of a
    branch now (None when it has none): `ready` when nothing failed, `failing` naming each conflict, build and the
    suite that failed, `stale` once either head differs from the one the record names, and `unchecked` with no record
    or one that can't be read."""
    unchecked = {"state": "unchecked", "base": None, "default": None, "behind": None, "at": None, "items": [],
                 "resolved": []}
    if not isinstance(record, dict) or record.get("spec") != "program-ready/1":
        return unchecked
    base, default = record.get("base"), record.get("default")
    if not all(isinstance(name, str) and name for name in (base, default, record.get("baseHead"),
                                                           record.get("defaultHead"))):
        return unchecked
    items = [{"kind": "conflict", "name": str(path)[:READY_WORDS], "why": None}
             for path in record.get("conflicts") or [] if isinstance(path, str) and path]
    for build in record.get("builds") or []:
        if isinstance(build, dict) and build.get("exit") != 0:
            items.append({"kind": "build", "name": str(build.get("id"))[:READY_WORDS],
                          "why": _ready_words((build.get("tail") or [None])[-1])})
    suite = record.get("suite")
    if isinstance(suite, dict) and suite.get("exit") != 0:
        items.append({"kind": "suite", "name": "fullHealth", "why": _ready_words((suite.get("tail") or [None])[-1])})
    stale = head(base) != record["baseHead"] or head(default) != record["defaultHead"]
    behind = record.get("behind")
    at = record.get("at")
    return {"state": "stale" if stale else "failing" if items else "ready", "base": base[:255], "default": default[:255],
            "behind": behind if type(behind) is int and behind >= 0 else None,
            "at": at if isinstance(at, str) and parse_time(at) else None, "items": items[:READY_ITEMS],
            "resolved": [path[:READY_WORDS] for path in record.get("resolved") or [] if isinstance(path, str)
                         and path][:READY_ITEMS]}


def attention(lines: list[dict]) -> dict:
    """What needs the operator, from the lines in table order. `needs`: every operator item of a running line, and each
    lead's item overdue at the operator's level, each {rows, text, kind, since, waitingOn} and its journal `entry`
    when it names one, in line order, and a closed line's open ship pull request, which only the operator merges.
    `waiting`: one row per named party across the lines, a closed line's release waits among them, {party, rows,
    since} with its earliest `since`, longest wait first. Each holds at most MAX_ATTENTION rows."""
    needs = []
    waiting: dict[str, dict] = {}
    for entry in lines:
        if entry["state"] in CLOSED_STATES:
            if (entry.get("release") or {}).get("waiting"):
                needs.append({"rows": [entry["row"]], "text": SHIP_NEED, "kind": SHIP_KIND, "since": None,
                              "waitingOn": "operator"})
        needs.extend({"rows": [entry["row"]], "text": need["text"], "kind": need.get("kind"),
                      "since": need.get("since"), "waitingOn": need.get("waitingOn") or "operator",
                      **({"entry": need["entry"]} if type(need.get("entry")) is int else {})}
                     for need in entry.get("needs") or [])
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
