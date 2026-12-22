#!/usr/bin/env python3
"""The tracker publisher: posts every tracker update the orchestration guide names, and makes every move the
configuration names, once each, through a `tracker-adapter/1` command (references/config.md).

    python3 -B tracker_publisher.py --state-dir <dir> [--repo <checkout>] [--delivery <key>]

The binding names it in `state.publishers`, with `{stateDirectory}` for `--state-dir`, so it runs whenever the render
wrapper runs and reads the record the wrapper shows it on stdin. It keeps `tracker-published.jsonl` beside the record:
one line per journal id and outcome (`comment`, `transition`, `create`, `skip`, `handled`, `failed`). A run that
finds another holding the ledger's lock exits 0 and leaves the entries to it. A transient failure stops the run, to be
retried from there by the next; a permanent one writes `failed` and the run goes on. run_delivery.py imports the
ledger, lock, mark and settings helpers from here, so lane and lead commands write the same ledger.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

CONTRACT = "tracker-adapter/1"
LEDGER = "tracker-published.jsonl"
LOCK = "tracker-published.lock"
# The last transient failure, for "Needs you"; removed by a run that reaches the end of the journal.
ERROR_FILE = "tracker-publisher.json"
# Flow-log files, named with the delivery key as every lead-side log is.
MARKS = "tracker-marks"
LANE_STARTS = "lane-starts"
OUTCOMES = ("comment", "transition", "create", "skip", "handled", "failed", "held")
ACTIONS = ("comment", "transition", "create")
# When the lane's review move is made (C5): once the gates pass at the PR's head, as the PR opens, or once the
# pipeline's review is current and its checks green. Absent, the lane commands print the move for the lane to make.
REVIEW_WHEN = ("gates-passed", "pr-open", "pipeline-green")
# A lane command's review move journals nothing: its ledger lines carry this journal id, which covers no entry.
LANE_MOVE = 0
ADAPTER_TIMEOUT_SECONDS = 60
# Statuses retried by a later run; any other 4xx is permanent. A 403 is transient only when the site refuses it too.
TRANSIENT = (401, 409, 423, 429)
LINEAR_TOKEN_ENV = "LINEAR_API_KEY"
# The fields each shipped adapter sets on a create itself, which `tracker.createFields` can't give.
ADAPTER_SETS = {"jira": ("project", "summary", "issuetype", "labels", "description", "parent"),
                "linear": ("teamId", "title", "labelIds", "description", "parentId")}
TRACKER_NAMES = {"jira": "Jira", "linear": "Linear"}
# What an earlier generation's `ack` left beside a record whose updates it posted by hand: the last journal entry.
PUBLISHED = "published.json"
SEEDED = "published before the tracker publisher"
JIRA_KEY = re.compile(r"^([A-Z][A-Z0-9_]*)-[0-9]+$")
TOOL = Path(__file__).resolve().parent.parent

# Each journal kind's update, and its words, come from the registry of kinds, read through journal_words beside the
# state tool, which a test may point at a copy.
sys.path.insert(0, str(TOOL.parent / "orchestrate-work" / "scripts"))
import journal_words  # noqa: E402


def kind_updates(registry: dict | None = None) -> dict[str, tuple[str, str] | None]:
    """Each registered kind's update: where it goes ("ticket", "epic", "ticket-or-epic") and the heading it carries,
    or None for no update."""
    kinds = (journal_words.load_registry() if registry is None else registry)["kinds"]
    return {kind: (described["tracker"]["posts"], described["tracker"]["heading"]) if described.get("tracker") else None
            for kind, described in kinds.items()}


def posts_on(state: dict, kind: str, subject: str | None, updates: dict | None = None) -> tuple[str | None, str | None]:
    """Where an update of ``kind`` about ``subject`` posts: (ticket, outside). A kind that posts on the ticket or the
    epic takes its subject as the ticket when the subject is the epic or a story the record holds, and otherwise posts
    on the epic, naming the subject as ``outside``. ticket is None where there is nowhere to post."""
    update = (kind_updates() if updates is None else updates).get(kind)
    if update is None:
        return None, None
    epic = (state.get("meta") or {}).get("trackerParent") or None
    if update[0] == "epic":
        return epic, None
    if update[0] == "ticket" or not subject or subject == epic:
        return subject or (epic if update[0] != "ticket" else None), None
    held = {item["subject"] for item in [*state.get("queue", []), *state.get("planned", [])]}
    return (subject, None) if subject in held else (epic, subject)


def outside_words(subject: str) -> str:
    """The line an update posted on the epic carries about a subject that isn't a ticket."""
    return f"About {subject}, which isn't a ticket of this delivery."


# Kinds the guide gives a move to; with no `lead` moves for one, its update says the move belongs to people.
MOVING = ("candidate.merged", "delivery.closed")
# The kinds whose mark may carry a follow-up to file: the follow-up's own entry.
FILING = ("followup.filed",)
# What ends a story's wait for its start: its hand-off or its merge.
PAST_START = ("candidate.handed", "candidate.merged")


class Stop(Exception):
    """A refusal: the configuration or the record can't be published."""


class Transient(Exception):
    """A failure the next run retries from."""


class Permanent(Exception):
    """A failure that won't pass on a retry: written as `failed`, never retried."""


class Held(Exception):
    """A create the tracker refused for good: written as `held`, and its entry waits until what the create sends
    changes, or `tracker-retry --archive` tries it again. `fields` are the fields the refusal named: [{id, name}]."""

    def __init__(self, message: str, fields: list[dict]):
        super().__init__(message)
        self.fields = fields


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def moment(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


# The ledger, its lock and the flow-log marks: shared with run_delivery.py's lane and lead commands.

@contextlib.contextmanager
def ledger_lock(state_dir: Path, wait: bool):
    """The ledger's lock. Yields whether it was taken: a try (wait=False) yields False while another run holds it."""
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / LOCK, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def read_ledger(state_dir: Path) -> list[dict]:
    path = state_dir / LEDGER
    if not path.exists():
        return []
    lines = []
    for text in path.read_text(encoding="utf-8").splitlines():
        # A line a crash cut short is ignored: its entry is processed again, and the markers keep that from posting twice.
        with contextlib.suppress(ValueError):
            line = json.loads(text)
            if isinstance(line, dict) and isinstance(line.get("journal"), int) and line.get("outcome") in OUTCOMES:
                lines.append(line)
    return lines


def _fresh_line(path: Path) -> str:
    """A newline first when a crash left the file's last line unended, so the cut line never swallows the next."""
    try:
        with open(path, "rb") as stream:
            stream.seek(-1, os.SEEK_END)
            return "" if stream.read(1) == b"\n" else "\n"
    except OSError:
        return ""


def append_ledger(state_dir: Path, line: dict) -> dict:
    """Add one line; the caller holds the ledger's lock. Every line names the record's `init` id, so a ledger left
    beside a replaced record never covers the new record's entries."""
    if line.get("outcome") not in OUTCOMES or not isinstance(line.get("journal"), int):
        raise ValueError(f"a ledger line needs a journal id and one of {', '.join(OUTCOMES)}")
    if not isinstance(line.get("init"), str):
        raise ValueError("a ledger line names the record's init id (init_id of its journal)")
    line = {**line, "at": now()}
    with open(state_dir / LEDGER, "a", encoding="utf-8") as ledger:
        ledger.write(_fresh_line(state_dir / LEDGER) + json.dumps(line, ensure_ascii=True, sort_keys=True) + "\n")
        ledger.flush()
        os.fsync(ledger.fileno())
    return line


def covered(ledger: list[dict], init: str) -> set[int]:
    """The journal ids of the record with this init id that the ledger covers: every line a command wrote, and every
    publisher line that ends its entry."""
    return {line["journal"] for line in ledger
            if line.get("init") == init and (line.get("writer") != "publisher" or line.get("final"))}


def flow_file(flow_log: Path, delivery: str, name: str) -> Path:
    return flow_log / f"{delivery}.{name}.jsonl"


# Each flow log a shared record carries (D21): the scope whose holder writes its entries, so its entries are ordered by
# that holder's tenure; the fields an entry is known by, the latest one with them winning (none keeps every entry, in
# order); the fields naming journal entries, which travel by origin; and which entries it carries. On a shared record
# each entry written here is stamped with its seat (`by`) and the local id of the transfer that began its writer's
# tenure (`tenureId`); peers' carried entries are kept beside each log, in a file ending PEERS, already translated.
# The `targets` log is not among them: its journal ids, clock and paths are its machine's own, so delivery carries the
# integration target's settle as heads instead (run_delivery's target_settle_carried).
CARRIED_LOGS = {
    "acceptance": {"scope": "lane", "key": ("head",), "journal": ()},
    "app-checks": {"scope": "lane", "key": None, "journal": ()},
    LANE_STARTS: {"scope": "lane", "key": ("subject", "assigned"), "journal": ("assigned",)},
    "videos": {"scope": "lane", "key": ("name", "head"), "journal": ()},
    MARKS: {"scope": "delivery", "key": ("journal",), "journal": ("journal",)},
    "full-health": {"scope": "queue", "key": None, "journal": (), "only": "result"},
    "resolutions": {"scope": None, "key": ("journal",), "journal": ("journal",)},
}
PEERS = ".peers"


def peers_file(flow_log: Path, delivery: str, name: str) -> Path:
    """Where a carried log's peers' entries are kept beside this machine's own."""
    return flow_log / f"{delivery}.{name}{PEERS}.jsonl"


def read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for text in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            entry = json.loads(text)
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


def carried_order(name: str, entries: list[dict]) -> list[dict]:
    """A carried log's entries from every seat in causal order: by the tenure each was written in, which only its
    scope's holder writes in and which passes only by transfer, then in its writer's own order; never by `at`. Where the
    log is keyed, the latest entry for each key stands, in its place."""
    rule = CARRIED_LOGS[name]
    ordered = sorted(enumerate(entries), key=lambda pair: (pair[1].get("tenureId") or 0, pair[0]))
    entries = [entry for _, entry in ordered]
    if rule["key"] is None:
        return entries
    last = {tuple(entry.get(field) for field in rule["key"]): at for at, entry in enumerate(entries)}
    return [entry for at, entry in enumerate(entries) if last[tuple(entry.get(field) for field in rule["key"])] == at]


def read_flow(flow_log: Path, delivery: str, name: str, *, peers: bool = True) -> list[dict]:
    """A flow log's entries; on a shared record a carried log's also hold every peer's, in their carried order.
    ``peers`` false reads this machine's own entries only, as its partition carries them."""
    path = flow_file(flow_log, delivery, name)
    entries = read_lines(path)
    if not peers or name not in CARRIED_LOGS:
        return entries
    theirs = peers_file(flow_log, delivery, name)
    if not theirs.exists():
        return entries
    return carried_order(name, [*entries, *read_lines(theirs)])


def append_flow(flow_log: Path, delivery: str, name: str, entry: dict) -> dict:
    flow_log.mkdir(parents=True, exist_ok=True)
    entry = {**entry, "at": now()}
    with open(flow_file(flow_log, delivery, name), "a", encoding="utf-8") as log:
        log.write(_fresh_line(flow_file(flow_log, delivery, name)) + json.dumps(entry, sort_keys=True) + "\n")
        log.flush()
        os.fsync(log.fileno())
    return entry


def mark(flow_log: Path, delivery: str, journal_id: int, followup: dict | None = None,
         stamp: dict | None = None) -> dict:
    """Mark a `decision.recorded` entry as one to post: the marking command holds the ledger's lock, waiting for it,
    across its journal write and this mark. A deferral names its follow-up, {story, finding, title}, to be filed.
    ``stamp``: on a shared record, the writer's seat and tenure (CARRIED_LOGS)."""
    entry: dict = {"journal": journal_id, **(stamp or {})}
    if followup is not None:
        entry["followup"] = {key: followup[key] for key in ("story", "finding", "title")}
    return append_flow(flow_log, delivery, MARKS, entry)


def record_lane_start(flow_log: Path, delivery: str, subject: str, lane: str | None = None,
                      assigned: int | None = None, stamp: dict | None = None) -> dict:
    """A story's start: what its `lane.assigned` waits for before its start move and update. On a shared record it
    names that assignment, by its journal id, and carries the writer's ``stamp``: no reader compares clocks."""
    return append_flow(flow_log, delivery, LANE_STARTS, {"subject": subject, **({"lane": lane} if lane else {}),
                                                         **({"assigned": assigned} if assigned is not None else {}),
                                                         **(stamp or {})})


def followup_label(story: str, finding: str) -> str:
    """The marker a created follow-up carries, searchable without an app: lowercased, as Jira labels require."""
    return re.sub(r"[^a-z0-9_.-]+", "-", f"agent-followup-{story}-{finding}".lower())


def init_id(journal: list[dict]) -> str:
    """The record's init id: the time of its first journal entry, the "Record starts at base" decision. On a shared
    record, the time of its `record.started`, which every seat's journal holds as its opener wrote it."""
    started = next((entry for entry in journal if entry.get("origin") and entry["kind"] == "record.started"), None)
    first = started or (journal[0] if journal else None)
    return re.sub(r"[^0-9A-Za-z]", "", first["at"]) if first else "0"


def entry_ref(entry: dict) -> int | str:
    """How a marker and a ledger line name an entry: its journal id, or on a shared record its origin, `<seat>.<seq>`,
    which is the same on every seat's machine."""
    origin = entry.get("origin")
    return f"{origin['seat']}.{origin['seq']}" if isinstance(origin, dict) else entry["id"]


def marker(delivery: str, init: str, ref: int | str, action: str) -> str:
    return f"agent-delivery:{delivery}:{init}:{ref}:{action}"


# Delivery passed between the seats of a shared record: how far one seat's ledger covered, for the seat that takes it.

TAKEN = "posted by the seat that passed delivery on"


def through_by_seat(journal: list[dict], ledger: list[dict]) -> dict[str, int]:
    """For each seat, the last seq up to which this ledger covers every entry of that seat: what a seat that passes
    delivery on carries, so the seat taking it posts none of them again."""
    done, through, stopped = covered(ledger, init_id(journal)), {}, set()
    for entry in sorted(journal, key=lambda e: e["id"]):
        origin = entry.get("origin")
        if not isinstance(origin, dict) or origin["seat"] in stopped:
            continue
        if entry["id"] in done:
            through[origin["seat"]] = origin["seq"]
        else:
            stopped.add(origin["seat"])
    return through


def take_through(state_dir: Path, journal: list[dict], through: dict[str, int], giver: str) -> int:
    """Cover in this seat's ledger every entry the seat ``giver`` had posted, by the position it carried: each one
    this ledger doesn't cover yet gets a final skip. The caller holds the ledger's lock. Returns how many."""
    init, ledger = init_id(journal), read_ledger(state_dir)
    done, taken = covered(ledger, init), 0
    for entry in sorted(journal, key=lambda e: e["id"]):
        origin = entry.get("origin")
        if entry["id"] in done or not isinstance(origin, dict) or origin["seq"] > through.get(origin["seat"], 0):
            continue
        append_ledger(state_dir, {"journal": entry["id"], "init": init, "outcome": "skip", "writer": "publisher",
                                  "kind": entry["kind"], "final": True, "origin": entry_ref(entry), "reason": TAKEN,
                                  "from": giver})
        taken += 1
    return taken


# Settings: `tracker` in .agents/run-delivery.json, with Jira's derived from the binding's tracker snapshot.

def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def own_config(root: Path) -> tuple[dict, str]:
    explicit = os.environ.get("RUN_DELIVERY_CONFIG") or os.environ.get("DELIVERY_FLOW_CONFIG")
    if explicit:
        return _json(Path(explicit)), explicit
    for rel in (".agents/run-delivery.json", ".agents/flow.json"):
        if (root / rel).exists():
            return _json(root / rel), rel
    return {}, ".agents/run-delivery.json"


def _flag(argv: list, name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


def settings(root: Path, own: dict | None = None, binding: dict | None = None) -> dict:
    """How this repository's tracker is updated:
    {mode: publisher|manual|None, adapter: {name, argv?, site?, userEnv?, tokenEnv?} | None, project, transitions,
    publisher: the binding's tracker publisher id | None, unrunnable: the ids of publishers this generation can't run,
    problems}."""
    named = None
    if own is None:
        own, named = own_config(root)
    binding = _json(root / ".agents/orchestration.json") if binding is None else binding
    tracker = own.get("tracker") or {}
    problems = []
    if not isinstance(tracker, dict):
        return {"mode": None, "adapter": None, "project": None, "transitions": {}, "publisher": None, "unrunnable": [],
                "snapshot": False,
                "problems": [f"{named or 'run-delivery.json'} tracker must be an object"]}
    # A binding of the wrong shape is the schema check's to refuse: it reads here as one naming nothing.
    state = binding.get("state") if isinstance(binding, dict) else None
    state = state if isinstance(state, dict) else {}
    reader = state.get("trackerSnapshot")
    snapshot = reader.get("argv") if isinstance(reader, dict) else None
    snapshot = snapshot if isinstance(snapshot, list) and all(isinstance(part, str) for part in snapshot) else []
    kind = _flag(snapshot, "--kind")
    adapter = None
    if tracker.get("argv") is not None:
        if not isinstance(tracker["argv"], list) or not tracker["argv"] or not all(isinstance(a, str) for a in tracker["argv"]):
            problems.append("tracker.argv must be a non-empty list of strings")
        else:
            adapter = {"name": "argv", "argv": tracker["argv"]}
    elif tracker.get("adapter") not in (None, "jira", "linear"):
        problems.append(f"tracker.adapter {tracker['adapter']!r} isn't one run-delivery ships (jira, linear); give "
                        "tracker.argv")
    elif tracker.get("adapter") == "linear" or (tracker.get("adapter") is None and kind == "linear"):
        # A Linear snapshot implies Linear's adapter, as a Jira one implies Jira's: the same site and personal key,
        # or the adapter's own defaults when neither names them.
        linear = kind == "linear"
        adapter = {"name": "linear", "site": tracker.get("site") or (_flag(snapshot, "--site") if linear else None),
                   "tokenEnv": tracker.get("tokenEnv") or (_flag(snapshot, "--token-env") if linear else None)
                   or LINEAR_TOKEN_ENV}
    elif tracker.get("adapter") == "jira" or kind == "jira":
        adapter = {"name": "jira", "site": tracker.get("site") or _flag(snapshot, "--site"),
                   "userEnv": tracker.get("userEnv") or _flag(snapshot, "--user-env"),
                   "tokenEnv": tracker.get("tokenEnv") or _flag(snapshot, "--token-env")}
        missing = [field for field in ("site", "tokenEnv") if not adapter[field]]
        if missing:
            problems.append(f"the Jira tracker adapter needs tracker.{' and tracker.'.join(missing)} (or a jira "
                            "trackerSnapshot in the binding that names them)")
    updates = tracker.get("updates")
    if updates not in (None, "publisher", "manual"):
        problems.append(f"tracker.updates is publisher or manual, not {updates!r}: every tracker posts through the "
                        "tracker publisher, which lead-setup adds, unless its updates are made by hand")
        updates = None
    mode = updates or ("publisher" if adapter else None)
    if mode == "publisher" and adapter is None and not problems:
        problems.append("tracker.updates is publisher, but no tracker adapter is configured (tracker.adapter or tracker.argv)")
    publisher = None
    unrunnable = []
    entries = state.get("publishers")
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        if "kind" in entry and "argv" not in entry:
            # A publisher that runs nothing: this generation leaves no outbox for anyone to post.
            unrunnable.append(entry.get("id"))
        elif isinstance(entry.get("argv"), list) and any(
                isinstance(part, str) and part.endswith("tracker_publisher.py") for part in entry["argv"]):
            publisher = entry.get("id")
    transitions = tracker.get("transitions") or {}
    if not isinstance(transitions, dict):
        problems.append("tracker.transitions must be an object")
        transitions = {}
    for part in ("start", "review", "refine"):
        value = transitions.get(part, [])
        if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
            problems.append(f"tracker.transitions.{part} must be a list of transition names")
    when = transitions.get("reviewWhen")
    if when is not None and when not in REVIEW_WHEN:
        problems.append(f"tracker.transitions.reviewWhen must be one of {', '.join(REVIEW_WHEN)}, not {when!r}")
    elif when == "pipeline-green" and not (own.get("review") or {}).get("pr"):
        problems.append("tracker.transitions.reviewWhen is pipeline-green, which waits for the pipeline's review, but "
                        "review.pr declares none")
    targets = transitions.get("targets", {})
    if not isinstance(targets, dict) or not all(isinstance(v, str) and v for v in targets.values()):
        problems.append("tracker.transitions.targets must map transition names to the status each moves to")
    refine = transitions.get("refine")
    if isinstance(refine, list) and refine and all(isinstance(name, str) and name for name in refine) \
            and isinstance(targets, dict) and refine[-1] not in targets:
        # A refine move already made must read as made on a tracker that lists only the moves out of a status.
        problems.append(f"tracker.transitions.refine's last move, {refine[-1]!r}, needs a tracker.transitions.targets "
                        "entry naming the status it moves to")
    create_fields = tracker.get("createFields", {})
    if not isinstance(create_fields, dict):
        problems.append("tracker.createFields must map issue types to objects of field ids and values")
        create_fields = {}
    sets = ADAPTER_SETS.get((adapter or {}).get("name"), ())
    for kind, fields in create_fields.items():
        if not isinstance(fields, dict) or not all(isinstance(key, str) and key for key in fields):
            problems.append(f"tracker.createFields.{kind} must be an object of field ids and values")
            continue
        problems += [f"tracker.createFields.{kind}.{key} can't be given: the adapter sets it itself"
                     for key in fields if key in sets]
    lead = transitions.get("lead", {})
    if not isinstance(lead, dict) or not all(isinstance(names, list) and all(isinstance(n, str) and n for n in names)
                                             for names in lead.values()):
        problems.append("tracker.transitions.lead must map journal kinds to lists of transition names")
    elif set(lead) - set(kind_updates()):
        problems.append(f"tracker.transitions.lead names kinds the journal doesn't have: {sorted(set(lead) - set(kind_updates()))}")
    return {"mode": mode, "adapter": adapter, "project": tracker.get("project"), "transitions": transitions,
            "snapshot": bool(snapshot),
            "followupType": tracker.get("followupType", "Task"), "createFields": create_fields,
            "publisher": publisher, "unrunnable": unrunnable,
            "problems": problems}


def untargeted(conf: dict) -> list[str]:
    """The configured moves with no `targets` entry: one a person already made reads as `handled` on a tracker that
    lists only the moves out of a ticket's status, as Jira does."""
    if conf.get("problems"):
        return []  # A malformed `tracker` is refused first; its moves can't be read.
    transitions = conf.get("transitions") or {}
    targets = transitions.get("targets") or {}
    names = [*(transitions.get("start") or []), *(transitions.get("refine") or []),
             *(n for moves in (transitions.get("lead") or {}).values() for n in moves)]
    return sorted({name for name in names if name not in targets})


def refusal(conf: dict) -> str | None:
    """Why this repository's tracker updates would be forgotten, with its fix, or None: doctor's row and lead-init's
    refusal."""
    if conf.get("unrunnable"):
        return (f"the binding names a publisher that runs nothing ({', '.join(map(str, conf['unrunnable']))}: a kind "
                "and no argv), which this generation doesn't support; fix: replace it in state.publishers with "
                "run-delivery's tracker publisher (lead-setup adds it), and export the tracker's token")
    if conf["problems"]:
        return "; ".join(conf["problems"]) + "; fix: correct `tracker` in the configuration (references/config.md)"
    if conf["mode"] == "publisher" and not conf["publisher"]:
        return ("the tracker has an adapter, but the binding has no tracker publisher, so nothing posts the delivery's "
                "updates and moves to it; fix: add one to state.publishers (lead-setup adds run-delivery's tracker "
                "publisher), or set tracker.updates to \"manual\" to post them by hand")
    if conf["mode"] is None and conf.get("snapshot") and not conf["publisher"]:
        # A tracker the binding reads with no adapter run-delivery knows: some publisher must post to it.
        return ("the tracker is configured, but the binding has no tracker publisher, so nothing posts the delivery's "
                "moves to it; fix: give the tracker an adapter (tracker.argv) and add run-delivery's tracker "
                "publisher to state.publishers (lead-setup adds it), or set tracker.updates to \"manual\"")
    return None


def publisher_entry(release_tool: str) -> dict:
    """The binding's `state.publishers` entry lead-setup adds: this script, from the release the repository runs."""
    return {"id": "tracker", "argv": ["python3", "-B", release_tool, "--state-dir", "{stateDirectory}"],
            "timeoutSeconds": 600}


def project_of(conf: dict, delivery: str | None) -> str | None:
    if conf.get("project"):
        return conf["project"]
    match = JIRA_KEY.match(delivery or "")
    return match.group(1) if match else None


# The adapter.

class Adapter:
    """One `tracker-adapter/1` command. Each operation prints one JSON object; a failure exits non-zero and prints
    {"error", "httpStatus"}, httpStatus null for a network error or a timeout."""

    def __init__(self, conf: dict, root: Path, environ: dict | None = None):
        spec = conf["adapter"]
        if spec is None:
            raise Stop("no tracker adapter is configured")
        if spec["name"] == "jira":
            self.prefix = [sys.executable, "-B", str(TOOL / "adapters" / "tracker_jira.py"), "--site", spec["site"],
                           "--token-env", spec["tokenEnv"], *(["--user-env", spec["userEnv"]] if spec.get("userEnv") else [])]
        elif spec["name"] == "linear":
            self.prefix = [sys.executable, "-B", str(TOOL / "adapters" / "tracker_linear.py"),
                           *(["--site", spec["site"]] if spec.get("site") else []), "--token-env", spec["tokenEnv"]]
        else:
            self.prefix = [os.path.expanduser(part) for part in spec["argv"]]
        self.root, self.environ = root, environ if environ is not None else dict(os.environ)
        self.limits: dict[str, int] = {}

    def call(self, *args: str) -> dict:
        try:
            done = subprocess.run([*self.prefix, *args], capture_output=True, text=True, cwd=self.root, env=self.environ,
                                  timeout=ADAPTER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise Transient(f"the tracker adapter's {args[0]} timed out after {ADAPTER_TIMEOUT_SECONDS}s") from None
        except OSError as error:
            raise Transient(f"the tracker adapter {self.prefix[0]} could not run: {error}") from None
        try:
            answer = json.loads(done.stdout or "null")
        except ValueError:
            answer = None
        if done.returncode == 0 and isinstance(answer, dict):
            return answer
        if done.returncode == 0:
            raise Transient(f"the tracker adapter's {args[0]} printed no JSON object (ran {' '.join(self.prefix)})")
        status = answer.get("httpStatus") if isinstance(answer, dict) else None
        reason = (answer.get("error") if isinstance(answer, dict) else None) or (done.stderr or done.stdout).strip()[-300:]
        failure = AdapterFailure(f"{args[0]}: {reason or f'exited {done.returncode}'}", status,
                                 named_fields(answer.get("fields") if isinstance(answer, dict) else None))
        raise failure

    def status(self, ticket: str) -> dict:
        answer = self.call("status", "--ticket", ticket)
        if isinstance(answer.get("commentLimit"), int):
            self.limits["comment"] = answer["commentLimit"]
        return answer

    def markers(self, ticket: str) -> set[str]:
        return set(self.call("markers", "--ticket", ticket).get("markers") or [])

    def labelled(self, project: str, label: str) -> list[str]:
        return [item["key"] for item in self.call("markers", "--project", project, "--marker", label).get("items") or []]


class AdapterFailure(Exception):
    def __init__(self, message: str, status: int | None, fields: list[dict] | None = None):
        super().__init__(message)
        self.status, self.fields = status, fields or []


def named_fields(fields) -> list[dict]:
    """A failed create's `fields`, ids or {id, name} objects, as [{id, name}]: a field the tracker named only by its
    id is named by it."""
    named = []
    for field in fields if isinstance(fields, list) else []:
        if isinstance(field, str) and field:
            named.append({"id": field, "name": field})
        elif isinstance(field, dict) and isinstance(field.get("id"), str) and field["id"]:
            named.append({"id": field["id"], "name": field.get("name") if isinstance(field.get("name"), str)
                          and field.get("name") else field["id"]})
    return named


def create_settings(conf: dict, project: str | None, epic: str | None) -> str:
    """A digest of every setting a follow-up's create sends: the project, the epic it files under, the type and the
    type's fields. A held create is tried again once it changes."""
    kind = conf.get("followupType", "Task")
    given = {"project": project, "epic": epic, "type": kind, "fields": (conf.get("createFields") or {}).get(kind)}
    return hashlib.sha256(json.dumps(given, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def crash_seam(action: str) -> None:
    """For tests: die after the tracker took an action and before its ledger line, as a killed run would."""
    if os.environ.get("TRACKER_PUBLISHER_EXIT_AFTER") == action:
        os._exit(9)


# What each entry gets.

def units(text: str) -> int:
    """Length as trackers count it: UTF-16 code units (Jira's 32,767 is one)."""
    return len(text.encode("utf-16-le")) // 2


def cut(text: str, limit: int) -> str:
    return text.encode("utf-16-le")[:2 * max(0, limit)].decode("utf-16-le", errors="ignore")


def said(entry: dict, registry: dict | None = None) -> str:
    """What an update says of its entry: the kind's head and line in the registry's words."""
    try:
        made = journal_words.words(entry, registry)
    except journal_words.WordsError:
        return entry["kind"]  # An entry whose words can't be made still posts, under its kind.
    return made["head"] + (f"\n\n{made['line']}" if made["line"] else "")


def code(text: str) -> str:
    """``text`` as one inline code span, fenced with one backtick more than its longest run, so nothing in it closes
    the span early; padded where it starts or ends with a backtick or a space, as CommonMark strips one of each."""
    runs = [len(run) for run in re.findall(r"`+", text)]
    fence = "`" * (max(runs, default=0) + 1)
    padded = f" {text} " if text[:1] in ("`", " ") or text[-1:] in ("`", " ") else text
    return f"{fence}{padded}{fence}"


def found_notes(entry: dict, journal: list[dict], registry: dict | None = None) -> list[str]:
    """What a candidate.stopped post adds for each check.failed it names as a cause that holds a found: that failure's
    words, then each failure with its place, message and failed sub-cases, and its id and rerun command to copy.
    A cause without a found adds nothing, so its post reads as before."""
    if entry["kind"] != "candidate.stopped":
        return []
    by_id = {item["id"]: item for item in journal}
    notes = []
    for cause in (by_id.get(number) for number in entry.get("because") or []):
        if cause is None or cause["kind"] != "check.failed" or "found" not in (cause.get("data") or {}):
            continue
        lines = [said(cause, registry).replace("\n\n", ": ", 1)]
        for failure in cause["data"]["found"].get("failures", []):
            where = failure.get("where") or {}
            place = where.get("file", "") + (f":{where['line']}" if where.get("file") and where.get("line") else "")
            text = f"- {failure.get('title') or failure['id']}" + (f" ({place})" if place else "")
            if failure.get("message"):
                text += f": {failure['message']}"
            cases = failure.get("cases") or []
            if cases:
                more = f" and {failure['moreCases']} more" if failure.get("moreCases") else ""
                text += f". Failed cases: {', '.join(cases)}{more}"
            text += f". Id {code(failure['id'])}" + (f", rerun {code(failure['rerun'])}" if failure.get("rerun") else "")
            lines.append(text)
        notes.append("\n".join(lines))
    return notes


def body_of(entry: dict, heading: str, notes: list[str], delivery: str, limit: int | None,
            registry: dict | None = None) -> str:
    who = f" ({entry['lane']})" if entry.get("lane") else ""
    text = f"{heading}{who}: {said(entry, registry)}"
    if notes:
        text += "\n\n" + "\n".join(notes)
    footer = f"\n\n{delivery} delivery record, journal entry {entry['id']} ({entry['kind']})."
    if limit is not None and units(text) + units(footer) > limit:
        pointer = (f"\n\n[Cut to the tracker's {limit}-character limit; the rest is in the {delivery} delivery "
                   f"record, journal entry {entry['id']}.]")
        text = cut(text, limit - units(pointer) - units(footer)) + pointer
    return cut(text + footer, limit) if limit is not None else text + footer


class Publisher:
    def __init__(self, doc: dict, state_dir: Path, conf: dict, adapter, delivery: str, flow_log: Path,
                 writer: str = "publisher"):
        # writer: "publisher", or "lane" when a lane command makes a move with these rules. A lane's moves share the
        # journal id LANE_MOVE, so their lines are told apart by ticket.
        self.writer = writer
        self.ticket: str | None = None
        self.state, self.journal = doc["state"], sorted(doc["journal"], key=lambda e: e["id"])
        self.state_dir, self.conf, self.adapter, self.delivery, self.flow_log = state_dir, conf, adapter, delivery, flow_log
        self.epic = self.state.get("meta", {}).get("trackerParent") or None
        self.project = project_of(conf, self.epic or delivery)
        self.init = init_id(self.journal)
        self.registry = journal_words.load_registry()
        self.updates = kind_updates(self.registry)
        self.marks = {m["journal"]: m for m in read_flow(flow_log, delivery, MARKS) if isinstance(m.get("journal"), int)}
        self.starts = read_flow(flow_log, delivery, LANE_STARTS)
        self.held = {item["subject"] for item in [*self.state.get("queue", []), *self.state.get("planned", [])]}
        self.ledger = read_ledger(state_dir)
        self.posted = 0
        # Whether this is `tracker-retry --archive`'s run, which tries a held create again whatever its settings.
        self.retrying = False
        self.settings = create_settings(conf, self.project, self.epic)

    # The ledger.

    def write(self, entry: dict, outcome: str, final: bool = False, **detail) -> dict:
        line = append_ledger(self.state_dir, {"journal": entry["id"], "init": self.init, "outcome": outcome,
                                              "writer": self.writer, "kind": entry["kind"],
                                              **({"origin": entry_ref(entry)} if entry.get("origin") else {}),
                                              **({"final": True} if final else {}), **detail})
        self.ledger.append(line)
        return line

    def done(self, entry: dict, action: str) -> dict | None:
        """This entry's line for the action, from a run that stopped before the entry ended, or None."""
        return next((line for line in self.ledger if line["journal"] == entry["id"] and line.get("init") == self.init
                     and line.get("action") == action and (self.ticket is None or line.get("ticket") == self.ticket)),
                    None)

    # The start wait (C3).

    def start_decision(self, entry: dict) -> str | None:
        """None to act; "wait" while the story hasn't started; otherwise the skip reason."""
        subject = entry.get("subject")
        if not subject:
            return "no story to start"
        for line in self.ledger:
            if (line.get("ticket") == subject and line.get("move") == "review"
                    and line["outcome"] in ("transition", "skip", "handled")):
                # A review move owed (`failed`) isn't one made: the start still goes ahead.
                return "the story is already in review"
            if line.get("ticket") == subject and line.get("move") == "start" and line["outcome"] == "transition":
                return "the story already started"
        later = [e for e in self.journal if e["id"] > entry["id"] and e.get("subject") == subject]
        if (entry.get("data") or {}).get("backfilled"):
            # Recorded late, for a story already running: any start recorded for it is its start, at any time, and a
            # hand-off before the entry came before it was written.
            if any(e["kind"] == "lane.assigned" for e in later):
                return "reassigned before it started"
            if any(s.get("subject") == subject for s in self.starts):
                return None
            if any(e["kind"] in PAST_START for e in later):
                return "start never recorded: the story was handed off or merged first"
            return "wait" if subject in self.held else "removed before it started"
        if entry.get("origin"):
            # A shared record's start names the assignment it follows, so no clocks from two machines are compared.
            if any(s.get("subject") == subject and s.get("assigned") == entry["id"] for s in self.starts):
                return None
            if any(e["kind"] == "lane.assigned" for e in later):
                return "reassigned before it started"
            if any(e["kind"] in PAST_START for e in later):
                return "start never recorded: the story was handed off or merged first"
            return "wait" if subject in self.held else "removed before it started"
        at = moment(entry["at"])
        started = [moment(s["at"]) for s in self.starts if s.get("subject") == subject and moment(s["at"]) >= at]
        past = [moment(e["at"]) for e in later if e["kind"] in PAST_START]
        reassigned = [moment(e["at"]) for e in later if e["kind"] == "lane.assigned"]
        # Only the story's last assignment before its first start takes that start.
        if started and reassigned and min(reassigned) <= min(started):
            return "reassigned before it started"
        if started and not (past and min(past) < min(started)):
            return None
        if past:
            return "start never recorded: the story was handed off or merged first"
        if reassigned:
            return "reassigned before it started"
        if subject not in self.held:
            return "removed before it started"
        return "wait"

    # One entry.

    def decide(self, entry: dict) -> tuple[str | None, str | None]:
        """(ticket, None) to post, (None, reason) to skip, or (None, "wait")."""
        update = self.updates.get(entry["kind"])
        if update is None:
            return None, f"{entry['kind']} has no tracker update"
        if entry["kind"] == "lane.assigned":
            reason = self.start_decision(entry)
            if reason is not None:
                return None, reason
        ticket, outside = posts_on(self.state, entry["kind"], entry.get("subject"), self.updates)
        if ticket is None:
            if outside:
                return None, f"{outside} isn't a ticket of this delivery, and the record names no epic to post on"
            return None, "no ticket or epic to post on"
        return ticket, None

    def moves(self, entry: dict) -> tuple[str | None, list[str]]:
        transitions = self.conf.get("transitions") or {}
        if entry["kind"] == "lane.assigned":
            return "start", list(transitions.get("start") or [])
        if entry["kind"] == "story.approved":
            return "refine", list(transitions.get("refine") or [])
        return "lead", list((transitions.get("lead") or {}).get(entry["kind"]) or [])

    def started_before(self, entry: dict, names: list[str], markers: set[str]) -> bool:
        """The ticket carries this delivery's start marker from another entry, under this init id or an earlier one."""
        own = marker(self.delivery, self.init, entry_ref(entry), "")
        return any(m.startswith(f"agent-delivery:{self.delivery}:") and not m.startswith(own)
                   and ":transition:" in m and m.split(":transition:", 1)[1] in names for m in markers)

    def move(self, entry: dict, ticket: str, move: str, names: list[str], markers: set[str], notes: list[str]) -> None:
        status = self.adapter.status(ticket)
        offered = {t.get("name"): t for t in status.get("transitions") or [] if isinstance(t, dict)}
        targets = (self.conf.get("transitions") or {}).get("targets") or {}
        # A tracker lists only the moves out of the current status: the configured target names the rest.
        target = lambda name: (offered.get(name) or {}).get("to") or targets.get(name)
        whole = f"transition:{names[-1]}:made"
        earlier = self.done(entry, whole)
        if earlier:
            notes.append(f"Its move to {earlier.get('status')} was already made by someone else.")
            return
        ours = any(marker(self.delivery, self.init, entry_ref(entry), f"transition:{name}") in markers for name in names)
        last = target(names[-1])
        if last is not None and last == status.get("status") and not ours and not any(
                self.done(entry, f"transition:{name}") for name in names):
            notes.append(f"Its move to {last} was already made by someone else.")
            self.write(entry, "skip", move=move, ticket=ticket, action=whole, status=last,
                       reason=f"already {last}: made by someone else")
            return
        for name in names:
            action = f"transition:{name}"
            stamp = marker(self.delivery, self.init, entry_ref(entry), action)
            line = self.done(entry, action)
            if line is None and stamp in markers:
                line = self.write(entry, "transition", move=move, ticket=ticket, transition=name, action=action,
                                  found=True)
            if line is not None:
                # What an earlier run did for this move, said again in the update it never posted.
                if line["outcome"] == "transition":
                    notes.append(f"Moved with \"{name}\".")
                elif line["outcome"] == "skip":
                    notes.append(f"Its move \"{name}\" was already made by someone else.")
                else:
                    notes.append(f"The move \"{name}\" isn't offered from {line.get('status')}; it belongs to people now.")
                    return
                status = self.adapter.status(ticket)
                offered = {t.get("name"): t for t in status.get("transitions") or [] if isinstance(t, dict)}
                continue
            transition = offered.get(name)
            if target(name) is not None and target(name) == status.get("status"):
                notes.append(f"Its move \"{name}\" was already made by someone else.")
                self.write(entry, "skip", move=move, ticket=ticket, transition=name, action=action,
                           reason="made by someone else")
                continue
            if not transition or transition.get("offered") is False:
                notes.append(f"The move \"{name}\" isn't offered from {status.get('status')}; it belongs to people now.")
                self.write(entry, "handled", move=move, ticket=ticket, transition=name, action=action,
                           status=status.get("status"))
                return
            self.adapter.call("transition", "--ticket", ticket, "--name", name, "--marker", stamp)
            crash_seam("transition")
            self.write(entry, "transition", move=move, ticket=ticket, transition=name, action=action)
            notes.append(f"Moved with \"{name}\".")
            status = self.adapter.status(ticket)
            offered = {t.get("name"): t for t in status.get("transitions") or [] if isinstance(t, dict)}

    def followup(self, entry: dict, wanted: dict, notes: list[str]) -> None:
        label = followup_label(wanted["story"], wanted["finding"])
        line = self.done(entry, "create")
        if line:
            notes.append(f"Follow-up: {line.get('ticket')}.")
            return
        if self.project is None:
            raise Permanent("no tracker project to file the follow-up in (set tracker.project)")
        try:
            found = self.adapter.labelled(self.project, label)
        except AdapterFailure as failure:
            # A search the tracker refuses for good (a project it doesn't know, say) is the create's refusal too.
            verdict = self.classify(failure, self.project)
            if isinstance(verdict, Permanent):
                raise Held(str(failure), failure.fields) from None
            raise verdict from None
        if found:
            key = found[0]
            self.write(entry, "create", ticket=key, action="create", label=label, found=True)
        else:
            kind = self.conf.get("followupType", "Task")
            given = (self.conf.get("createFields") or {}).get(kind)
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as body:
                body.write(f"{wanted['title']}\n\nDeferred in {wanted['story']} (finding {wanted['finding']}), "
                           f"{self.delivery} delivery record, journal entry {entry['id']}.")
            fields = None
            if given:
                with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fields:
                    json.dump(given, fields)
            try:
                answer = self.adapter.call("create", "--project", self.project, "--title", wanted["title"],
                                           "--body-file", body.name, "--marker", label,
                                           *(["--parent", self.epic] if self.epic else []), "--type", kind,
                                           *(["--fields-file", fields.name] if fields else []))
            except AdapterFailure as failure:
                verdict = self.classify(failure, self.project)
                if isinstance(verdict, Permanent):
                    # The one write whose loss loses work: held, never failed, until what it sends changes.
                    raise Held(str(failure), failure.fields) from None
                raise verdict from None
            finally:
                os.unlink(body.name)
                if fields:
                    os.unlink(fields.name)
            crash_seam("create")
            key = answer.get("key")
            self.write(entry, "create", ticket=key, action="create", label=label)
        notes.append(f"Follow-up: {key}.")

    def publish(self, entry: dict) -> None:
        ticket, reason = self.decide(entry)
        if reason == "wait":
            return
        notes: list[str] = []
        wanted = (self.marks.get(entry["id"]) or {}).get("followup") if entry["kind"] in FILING else None
        if ticket is None:
            # A follow-up's own entry posts nothing, as the registry says, but its follow-up is still filed.
            if wanted:
                self.followup(entry, wanted, notes)
            self.write(entry, "skip", final=True, reason=reason)
            return
        if wanted:
            self.followup(entry, wanted, notes)
        outside = posts_on(self.state, entry["kind"], entry.get("subject"), self.updates)[1]
        if outside:
            notes.append(outside_words(outside))
        move, names = self.moves(entry)
        markers = self.adapter.markers(ticket)
        if entry["kind"] == "lane.assigned" and names and self.started_before(entry, names, markers):
            # Started under an earlier record of this delivery, before a --replace: never moved back, never restarted.
            self.write(entry, "skip", final=True, ticket=ticket, reason="started under an earlier record")
            return
        if names:
            self.move(entry, ticket, move, names, markers, notes)
        elif entry["kind"] == "lane.assigned":
            notes.append("No start move is configured: moving the ticket belongs to people.")
        elif entry["kind"] in MOVING:
            notes.append("No move is configured for this: moving the ticket belongs to people.")
        stamp = marker(self.delivery, self.init, entry_ref(entry), "comment")
        if stamp in markers:
            self.write(entry, "comment", final=True, ticket=ticket, action="comment", found=True)
            return
        limit = self.adapter.limits.get("comment")
        if limit is None:
            limit = self.adapter.status(ticket).get("commentLimit")
        notes = [*found_notes(entry, self.journal, self.registry), *notes]
        text = body_of(entry, self.updates[entry["kind"]][1], notes, self.delivery,
                       limit if isinstance(limit, int) else None, self.registry)
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as body:
            body.write(text)
        try:
            self.adapter.call("comment", "--ticket", ticket, "--marker", stamp, "--body-file", body.name)
        finally:
            os.unlink(body.name)
        crash_seam("comment")
        self.write(entry, "comment", final=True, ticket=ticket, action="comment")
        self.posted += 1

    def classify(self, failure: AdapterFailure, ticket: str | None) -> Exception:
        status = failure.status
        if status is None or status >= 500 or status in TRANSIENT:
            return Transient(str(failure))
        if status == 403:
            # The whole site refusing the credentials is retried; one ticket refusing them is that ticket's.
            if self.site_refuses(ticket):
                return Transient(str(failure))
            return Permanent(str(failure))
        return Permanent(str(failure)) if 400 <= status < 500 else Transient(str(failure))

    def site_refuses(self, ticket: str | None) -> bool:
        reads = []
        if self.epic and self.epic != ticket:
            reads.append(("--ticket", self.epic))
        if self.project:
            reads.append(("--project", self.project))
        for flag, value in reads:
            try:
                self.adapter.call("status", flag, value)
                return False
            except AdapterFailure as failure:
                if failure.status == 403:
                    return True
                # An epic that is itself unreadable: ask the project instead.
            except Transient:
                return True
        return False

    def published_through(self) -> int:
        """The last journal entry an earlier generation's `ack` recorded for this record, or 0. Only the publisher's first
        run over the record reads `published.json`: its seeding lines carry the value it read, so a run that stopped
        partway finishes with it, and a later `ack` never covers an entry the publisher hasn't. A record the publisher
        has written other lines for was never seeded. One acknowledged before the record's first entry belongs to an
        earlier record."""
        own = [line for line in self.ledger if line.get("init") == self.init and line.get("writer") == "publisher"]
        seeded = [line["through"] for line in own if line.get("reason") == SEEDED and isinstance(line.get("through"), int)]
        if seeded:
            return max(seeded)
        if own:
            return 0
        path = self.state_dir / PUBLISHED
        if not path.exists():
            return 0
        published = _json(path)
        through, at = published.get("journalThrough"), published.get("at")
        if (not isinstance(through, int) or isinstance(through, bool) or through < 0 or not isinstance(at, str)):
            raise Stop(f"{PUBLISHED} is malformed: the entries posted before the tracker publisher can't be told from the rest")
        try:
            if self.journal and moment(at) < moment(self.journal[0]["at"]):
                return 0
        except ValueError:
            raise Stop(f"{PUBLISHED} is malformed: its time can't be read") from None
        return through

    def run(self) -> tuple[int, str | None]:
        done = covered(self.ledger, self.init)
        try:
            through = self.published_through()
        except Stop as failure:
            return 1, str(failure)
        for entry in self.journal:
            if entry["id"] in done:
                continue
            last = next((line for line in reversed(self.ledger)
                         if line["journal"] == entry["id"] and line.get("init") == self.init), None)
            if (last and last["outcome"] == "held" and last.get("settings") == self.settings and not self.retrying):
                continue  # Held, and nothing its create sends has changed: the tracker would refuse it again.
            if entry["id"] <= through:
                # Posted by hand under an earlier generation, and acknowledged: never posted again.
                self.write(entry, "skip", final=True, reason=SEEDED, through=through)
                continue
            try:
                try:
                    self.publish(entry)
                except AdapterFailure as failure:
                    # Classified against the ticket the post went to: an outside subject's is the epic.
                    ticket = posts_on(self.state, entry["kind"], entry.get("subject"), self.updates)[0]
                    raise self.classify(failure, ticket or entry.get("subject") or self.epic) from None
            except Transient as failure:
                return 1, f"journal entry {entry['id']} ({entry['kind']}): {failure}"
            except Held as failure:
                wanted = (self.marks.get(entry["id"]) or {}).get("followup") or {}
                self.write(entry, "held", error=str(failure)[:500], fields=failure.fields, settings=self.settings,
                           followup=f"{wanted.get('story')}-{wanted.get('finding')}",
                           type=self.conf.get("followupType", "Task"))
            except (Permanent, Stop) as failure:
                self.write(entry, "failed", final=True, error=str(failure)[:500])
        return 0, None


def ready_to_publish(state_dir: Path) -> bool:
    """On a shared record, whether this machine's seat holds delivery and has taken what the seat that passed it here
    carried; an unshared record is always ready."""
    import delivery_state  # beside journal_words

    return delivery_state._collab().delivery_taken(state_dir) is not False


def posts_here(doc: dict, state_dir: Path) -> bool:
    """Whether this machine's publisher posts the record ``doc`` holds: always on an unshared record, and on a shared
    one only where ``ready_to_publish`` holds, judged from ``doc``'s own journal."""
    import delivery_state  # beside journal_words

    if not (doc["state"].get("meta") or {}).get("collab"):
        return not delivery_state.private_recovery_pending(state_dir)
    return delivery_state._collab().delivery_taken(state_dir, doc["journal"]) is not False


def write_error(state_dir: Path, error: str | None) -> None:
    path = state_dir / ERROR_FILE
    if error is None:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_name(f".{ERROR_FILE}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"at": now(), "error": error}, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_error(state_dir: Path) -> dict | None:
    value = _json(state_dir / ERROR_FILE)
    return value or None


# "Needs you", for the supervisor and doctor: derived from the ledger and the journal, never stored.

def waiting(doc: dict, state_dir: Path, flow_log: Path, delivery: str) -> tuple[list[dict], list[dict]]:
    """(lagging, waiting starts): the entries the ledger doesn't cover, split into those the publisher owes and the
    `lane.assigned` entries that wait for their story's start, which aren't lag."""
    ledger = read_ledger(state_dir)
    publisher = Publisher(doc, state_dir, {"transitions": {}}, None, delivery, flow_log)
    publisher.ledger = ledger
    done = covered(ledger, publisher.init)
    lagging, starts = [], []
    for entry in sorted(doc["journal"], key=lambda e: e["id"]):
        if entry["id"] in done:
            continue
        if entry["kind"] == "lane.assigned" and publisher.start_decision(entry) == "wait":
            starts.append(entry)
        else:
            lagging.append(entry)
    return lagging, starts


def needs_you(doc: dict, state_dir: Path, flow_log: Path, delivery: str, conf: dict, closing: bool = False) -> list[dict]:
    """The tracker's "Needs you" items: {holding, text}. Nothing here holds: the tracker mirrors the record, and a
    mirror never holds the close. A publisher whose ledger lags the journal is shown, marked `lag`, naming the entries
    and its last error; `failed` and `handled` lines are shown. A start that waits is shown only while closing. On a
    shared record only the seat that posts, holding delivery and having taken it, judges what the ledger owes: no
    other seat writes this ledger, so on any other it would owe everything."""
    items: list[dict] = []
    if conf.get("mode") == "publisher":
        lagging, starts = waiting(doc, state_dir, flow_log, delivery) if posts_here(doc, state_dir) else ([], [])
        if lagging:
            error = (read_error(state_dir) or {}).get("error")
            ids = ", ".join(str(e["id"]) for e in lagging[:10]) + (" and more" if len(lagging) > 10 else "")
            items.append({"holding": False, "lag": True, "text": f"The tracker publisher hasn't posted journal entries {ids}"
                          + (f"; its last error: {error}" if error else "")})
        if closing:
            for entry in starts:
                items.append({"holding": False, "text": f"{entry.get('subject')}: start never recorded "
                              f"(journal entry {entry['id']} waits for its lane-start)"})
        init = init_id(sorted(doc["journal"], key=lambda e: e["id"]))
        ledger = read_ledger(state_dir)
        last = {line["journal"]: line for line in ledger if line.get("init") == init}
        for line in ledger:
            if line.get("init") != init:
                continue
            if line["outcome"] == "held" and last.get(line["journal"]) is line:
                items.append({"holding": False, "held": True, "text": held_words(line, conf, closing)})
            elif line["outcome"] == "failed" and line.get("move") == "review":
                items.append({"holding": False, "text": f"{line.get('ticket')}: its review move "
                              f"({', '.join(line.get('transitions') or [])}) couldn't be made at hand-off: "
                              f"{line.get('error')}; make it by hand"})
            elif line["outcome"] == "failed":
                items.append({"holding": False, "text": f"Tracker update for journal entry {line['journal']} was "
                              f"refused: {line.get('error')}"})
            elif line["outcome"] == "handled":
                items.append({"holding": False, "text": f"{line.get('ticket')}: the move \"{line.get('transition')}\" "
                              f"isn't offered from {line.get('status')}; make it by hand if it still applies"})
    return items


def held_words(line: dict, conf: dict, closing: bool) -> str:
    """What a held create's "Needs you" item says: the field the tracker asked for and the key that gives it, or the
    tracker's refusal, and what files it."""
    tracker = TRACKER_NAMES.get((conf.get("adapter") or {}).get("name"), "the tracker")
    said = f"the follow-up {line.get('followup')} (journal entry {line['journal']}) wasn't filed: "
    fields = line.get("fields") or []
    if fields:
        names = ", ".join(field["name"] for field in fields)
        keys = ", ".join(f"`tracker.createFields.{line.get('type', 'Task')}.{field['id']}`" for field in fields)
        said += f"{tracker} requires {names}; set {keys} in `.agents/run-delivery.json`, and the next pass files it"
    else:
        said += (f"{tracker} refused it: {line.get('error')}; correct what the tracker refused (a setting in "
                 "`.agents/run-delivery.json` is retried on the next pass)")
    if closing:
        said += "; once the record is closed, run `tracker-retry --archive PATH` with the close's archive to file it"
    return said


def retry(doc: dict, state_dir: Path, flow_log: Path, delivery: str, conf: dict, root: Path,
          environ: dict | None = None) -> tuple[int, list[str]]:
    """Post what a closed delivery's archived ledger doesn't cover, from the archive (`tracker-retry --archive`): the
    same run the live publisher makes, over the archive's own ledger and marks. The markers on the tracker keep it from
    posting twice: an entry the tracker already holds is written as found. Returns (1 while an entry is still unposted,
    else 0; what it did). On a shared record it posts only where the archive's seat held delivery, as the live
    publisher does."""
    if not posts_here(doc, state_dir):
        return 0, ["posted nothing: this archive's seat didn't hold delivery, and only the holder's ledger posts; run "
                   "it on the archive the delivery's holder made"]
    with ledger_lock(state_dir, wait=False) as taken:
        if not taken:
            return 1, [f"posted nothing: another run holds {state_dir / LOCK}; run it again once that one ends"]
        before = len(read_ledger(state_dir))
        publisher = Publisher(doc, state_dir, conf, Adapter(conf, root, environ), delivery, flow_log)
        publisher.retrying = True
        code, error = publisher.run()
        write_error(state_dir, error)
    lines = []
    for line in read_ledger(state_dir)[before:]:
        entry, ticket = line["journal"], line.get("ticket")
        if line["outcome"] == "create":
            lines.append(f"{'found' if line.get('found') else 'filed'} follow-up {ticket} for journal entry {entry}"
                         + (": the tracker already had it, so it wasn't filed again" if line.get("found") else ""))
        elif line["outcome"] in ("comment", "transition"):
            what = "comment" if line["outcome"] == "comment" else f"move \"{line.get('transition')}\""
            lines.append(f"found journal entry {entry}'s {what} on {ticket} already: not posted again"
                         if line.get("found") else f"posted journal entry {entry}: its {what} on {ticket}")
        elif line["outcome"] == "failed":
            lines.append(f"journal entry {entry} was refused: {line.get('error')}")
        elif line["outcome"] == "held":
            lines.append(f"journal entry {entry} was held: {held_words(line, conf, closing=False)}")
    lagging, _ = waiting(doc, state_dir, flow_log, delivery)
    if error:
        lines.append(f"stopped at {error}; run it again once the tracker answers")
    if lagging:
        lines.append("still unposted: journal entries " + ", ".join(str(e["id"]) for e in lagging))
    elif not lines:
        lines.append("nothing to post: the tracker has every entry the archive holds")
    return (1 if error or lagging else 0), lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--repo", type=Path, help="the checkout whose configuration to read (default: the current one)")
    parser.add_argument("--delivery", help="the delivery key (default: the record's meta.trackerParent)")
    args = parser.parse_args(argv)
    try:
        doc = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(doc, dict) or not isinstance(doc.get("journal"), list) or not isinstance(doc.get("state"), dict):
            raise ValueError("not a shown record")
    except ValueError as error:
        print(f"tracker publisher: stdin isn't the record the render wrapper shows: {error}", file=sys.stderr)
        return 2
    root = args.repo or Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
                             .stdout.strip() or os.getcwd())
    conf = settings(root)
    delivery = args.delivery or doc["state"].get("meta", {}).get("trackerParent")
    if conf["mode"] in (None, "manual"):
        return 0  # Nothing for this publisher to do: the updates are made by hand.
    if conf["problems"] or not delivery:
        print("tracker publisher: " + ("; ".join(conf["problems"]) or "the record names no delivery "
              "(meta.trackerParent); pass --delivery"), file=sys.stderr)
        return 2
    state_dir = args.state_dir
    shared = bool(doc["state"].get("meta", {}).get("collab"))
    with ledger_lock(state_dir, wait=False) as taken:
        if not taken:
            return 0  # Another run holds the ledger: it, or the next pass, posts these.
        # A handover can change the holder while this run waits for the ledger. Even an unshared
        # render can predate recovery of a shared record in the same directory.
        ready = ready_to_publish(state_dir) if shared else posts_here(doc, state_dir)
        if not ready:
            return 0
        publisher = Publisher(doc, state_dir, conf, Adapter(conf, root), delivery, state_dir.parent / "flow-log")
        code, error = publisher.run()
        write_error(state_dir, error)
    if error:
        print(f"tracker publisher: stopped at {error}; the next run retries from there", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
