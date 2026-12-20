#!/usr/bin/env python3
"""Private delivery history for the originating operator. No provider calls or changes to execution settings."""
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
from types import SimpleNamespace


sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rehearse  # noqa: E402

model, strategy, flow, pairing = rehearse.model, rehearse.strategy, rehearse.flow, rehearse.preview_dashboard
_spec = importlib.util.spec_from_file_location("private_history", pairing.ASSETS.parent / "scripts/private_history.py")
history = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(history)
observer = history.observer
UNREADABLE = (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError, RuntimeError, OverflowError)
HOLD = "Study unavailable. Check the private study, matching manifest and current receipts."
CHOICES = strategy.AXES["intelligence"]


def private_json(path):
    """Read one owner-only document. A symlink, hard link or FIFO is never a study or a decision."""
    observer.require(path.absolute() == path.resolve(strict=True))
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        observer.private(parent, stat.S_ISDIR)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            observer.private(fd, stat.S_ISREG)
            raw = stream.read(4_194_305)
            observer.require(len(raw) <= 4_194_304)
            return model.decode(raw)
    finally:
        os.close(parent)


def optional(path):
    try:
        return private_json(path)
    except FileNotFoundError:
        return None


def observations(common, delivery, now):
    try:
        directory = os.open(common / "model-observations", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    try:
        observer.private(directory, stat.S_ISDIR)
        return list(history.current(observer.read_store(directory).values(), delivery, now))
    finally:
        os.close(directory)


def consumption(rows):
    live = observer.evidence(rows)
    ends = [a["receipt"] for a in live["attempts"] if a["receipt"]]
    return dict(known=live["knownAttempts"], meters=live["meters"], conflicts=len(live["disputes"]),
                pending=len(live["attempts"]) - len(ends),
                retries=sum(bool(a.get("previous")) for a in rows),
                subscriptions=sum("billing" in e for e in ends))


def lifetime(record, document, start, archived):
    """Only a completed close binds the upper limit, independently of page publication."""
    meta, journal = document["state"]["meta"], document["journal"]
    closing = meta.get("closing") or {}
    finished = (closing.get("finished") or {}).get("entry")
    closes = {e["id"] for e in journal if e["kind"] == "delivery.closed"}
    if finished is not None and finished not in closes:
        return None, None
    event = flow.latest_close(journal)
    if flow.close_progress(document) == "finished":
        return history.interval(start, event) or (None, None)
    # write_closed writes the archive marker *after* copying the lead log. The copy can be older.
    config = SimpleNamespace(flow_log=record.parent / "flow-log", delivery=meta["trackerParent"])
    markers = [record.parent / "closed.json"] if archived else []
    markers.append(flow.lead_file(config, "closed.json"))
    for path in markers:
        observer.require(path.resolve() == path)
        if not path.exists():
            continue
        # Even an unnumbered marker requires a complete close line. A torn final line is not journaled.
        if not closes:
            return None, None
        observer.require(path.is_file())
        marker = flow.load_json(path)
        observer.require(isinstance(marker, dict) and marker)
        entry = marker.get("entry")
        # As in kept_close, the oldest markers name no entry. A named close must still be in this journal.
        if entry is not None and (type(entry) is not int or entry not in closes):
            return None, None
        if event and (entry is None or entry == event["id"]):
            return history.interval(start, event) or (None, None)
        # A previous close cannot confirm pending work. The copied log cannot supersede the archive.
        break
    return history.occurred(start), None


def consultations(common, delivery, now, started, closed=None):
    folder = common / "model-selection"
    seen, repairs, outcomes = set(), set(), []
    for path in folder.glob("consult-*.json"):
        row = private_json(path)
        binding = row["binding"]
        if binding["delivery"] != delivery or started is None:
            continue
        identity = {k: observer.token(binding[k]) for k in ("delivery", "story", "obligation")}
        if path.name != "consult-" + model.digest(identity) + ".json":
            continue
        if row["phase"] == "closed":
            ended = observer.integer(row["endedAt"])
            if ended < started or ended <= now - observer.MONTH or ended > now or (closed is not None and ended > closed):
                continue
        elif closed is not None:
            # Pending and open obligations have no timestamp tying them to this closed record.
            continue
        repairs.update((binding["story"], tree) for tree in row["repairs"].values())
        aid = row.get("attempt")
        if not aid or aid in seen or row["phase"] not in ("pending", "closed"):
            continue
        seen.add(aid)
        outcome = "pending" if row["phase"] == "pending" else observer.choice(row.get("outcome", "unknown"),
            "unknown advice timeout failed disagreement interrupted unqualified stale no-stronger-pair")
        outcomes.append(dict(task=binding["story"], outcome=outcome))
    return dict(repairs=len(repairs), consultations=sorted(outcomes, key=lambda r: (r["task"], r["outcome"])))


def publication(record, doc):
    if not (record / "hosted-terminal.json").exists():
        return None
    hosted = flow.hosted_module(flow.GENERATION)
    try:
        terminal = hosted.read_terminal(record, record)
        if (terminal and terminal["state"] == "published" and terminal["entry"] == hosted.finished_entry(doc)
                and terminal["recordDigest"] == hosted.record_digest(doc)):
            receipt = hosted.read_json(record / hosted.IDENTITY)["receipt"]
            hosted.receipt(receipt)
            if all(receipt[k] == terminal[k] for k in ("digest", "sourceFingerprint")):
                return receipt["publishedAt"]
    except (*UNREADABLE, hosted.PublishError):
        pass
    return None


def document(record, delivery):
    reader = flow.state_reader(flow.GENERATION / flow.STATE_TOOL)
    observer.require(reader is not None)
    for name in ("state.json", "journal.jsonl"):
        path = record / name
        observer.require(path.resolve(strict=True) == path and path.is_file())
    try:
        state = reader.read_state(record)
        observer.require(state["meta"].get("trackerParent") == delivery)
        entries = reader.read_journal(record)
        observer.require(state == reader.read_state(record))
    except reader.StateError as error:
        raise ValueError("record unavailable") from error
    return dict(state=state, journal=entries)


def defaults(commit):
    policy = model.registered_document(commit, ".agents/model-policy.json", "policy", model.OFF)
    model.validate(policy)
    settings = model.registered_document(commit, ".agents/delivery-strategy.json", "strategy", {"version": 1})
    options, _ = strategy.settings({}, {}, policy, settings)
    return {axis: item["value"] for axis, item in options.items()}, model.digest(policy) if policy["mode"] == "select" else None


class Reader:
    """One originating checkout, delivery and optional study. All file choices are terminal-only."""

    def __init__(self, args):
        self.args = args
        model.token(args.delivery, "delivery")
        observer.require(not any(k in os.environ for k in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")))
        self.root = Path.cwd()
        self.common = model.store().parent.resolve(strict=True)
        observer.require(self.common == self.root / ".git")
        rehearse.dashboard_installation(self.root)
        self.folder = self.common / "delivery-history"
        self.start = next((e for e in document(self.record(), args.delivery)["journal"]
                           if e["kind"] == "record.started"), None)
        self.key = model.digest([args.delivery, self.start])
        self.audit = self.folder / (self.key + ".audit.json")
        self.draft = self.folder / (self.key + ".draft.json")

    def record(self):
        if self.args.archive:
            return flow.archived_record(self.args.archive)
        # No configuration command or network adapter runs. Resolve only the ordinary record locations.
        own, binding, _ = rehearse.settings(model.git("rev-parse", "--verify", "HEAD").decode().strip())
        local = rehearse.record_directory({}, own, binding)
        if (local / "state.json").is_file():
            return local
        return rehearse.record_directory({"delivery": self.args.delivery}, own, binding)

    def read(self):
        args = self.args
        observer.require(model.store().parent.resolve(strict=True) == self.common and Path.cwd() == self.root)
        installation = rehearse.dashboard_installation(self.root)
        record = self.record()
        doc = document(record, args.delivery)
        now = time.time_ns() // 1_000_000
        commit = model.registered_commit()
        choices, policy = defaults(commit)
        source = dict(kind="private-history", repo=str(self.common), record=str(record), delivery=args.delivery,
                      installation=installation, registration=commit, study=str(args.study), frozen=str(args.frozen),
                      start=next((e for e in doc["journal"] if e["kind"] == "record.started"), None))
        observer.require(source["start"] == self.start)
        scope = model.digest(source)
        notes, result, study_key = [], None, None
        rows, meters, advice = [], None, None
        try:
            started, closed = lifetime(record, doc, self.start, args.archive is not None)
        except UNREADABLE:
            started = None
        if started is None:
            notes.append("Delivery start or close unavailable. Attempts and consultations cannot be attributed.")
        else:
            try:
                rows = [row for row in observations(self.common, args.delivery, now)
                        if started <= row["startedAt"] <= (now if closed is None else closed)]
                meters = consumption(rows)
            except UNREADABLE:
                notes.append("Private attempt receipts unavailable. Ask the operator to check this clone.")
            try:
                advice = consultations(self.common, args.delivery, now, started, closed)
            except UNREADABLE:
                notes.append("Consultation history unavailable.")
        if args.study:
            try:
                study = private_json(args.study)
                cases = history.protocol.frozen(args.frozen)
                approved = None
                if isinstance(study, dict) and started is not None and commit and policy and study["cohort"]["policy"] == policy:
                    ids = {aid for outcome in study["outcomes"] for aid in outcome.get("attempts") or []}
                    bound = {r["attemptId"]: history.observed_by(r, study["asOf"])
                             for r in rows if r["attemptId"] in ids}
                    study_key = model.digest([self.key, study, commit, installation, history.protocol.MANIFEST, bound])
                    audit = optional(self.audit)
                    if audit and audit.get("study") == study_key and audit.get("choice") in CHOICES:
                        approved = audit["choice"]
                result = history.comparison(cases, study, rows, args.delivery, now, approved)
            except UNREADABLE:
                notes.append(HOLD)
                study_key = None
        try:
            saved = optional(self.draft) if self.start else None
            if saved:
                strategy.version(saved, "draft", "delivery preferences")
                observer.require(saved["delivery"] == args.delivery)
                strategy.preferences(saved["preferences"], "draft")
        except UNREADABLE:
            saved = None
            notes.append("Private draft unavailable.")
        timing = history.timeline(doc, publication(record, doc))
        report = dict(delivery=args.delivery, headline=doc["state"]["meta"]["headline"], timeline=timing,
                      consumption=meters, rework=advice, comparison=result, defaults=choices, draft=saved,
                      notes=notes, canAudit=bool(study_key and result and "unaudited" in result["reasons"]))
        revision = model.digest([scope, report, study_key, rows])
        return dict(source=source, sourceRevision=revision, report=report, study=study_key)

    def save(self, action, choice, revision):
        """The original operator explicitly reviews or drafts. Never store comparison results or receipts."""
        observer.require(pairing.terminal())
        self.folder.mkdir(mode=0o700, exist_ok=True)
        directory = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            observer.private(directory, stat.S_ISDIR)
            fcntl.flock(directory, fcntl.LOCK_EX)
            context = self.read()
            observer.require(context["sourceRevision"] == revision and pairing.terminal())
            report = context["report"]
            if action == "withdraw":
                self.audit.unlink(missing_ok=True)
                return
            if action == "discard":
                self.draft.unlink(missing_ok=True)
                return
            observer.require(choice in CHOICES)
            if action == "audit":
                observer.require(report["canAudit"])
                target, value = self.audit, dict(study=context["study"], choice=choice)
            else:
                observer.require(action == "save" and (report["comparison"] or {}).get("recommendation") == choice)
                target = self.draft
                value = dict(version=1, delivery=self.args.delivery, preferences=dict(report["defaults"], intelligence=choice))
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.folder, delete=False) as pending:
                try:
                    json.dump(value, pending, indent=2)
                    pending.write("\n")
                    pending.flush()
                    os.fsync(pending.fileno())
                    os.replace(pending.name, target)
                finally:
                    Path(pending.name).unlink(missing_ok=True)
        finally:
            os.close(directory)


class HistoryDashboard(pairing.Dashboard):
    """Same pairing, proof, sequencing, revocation and terminal as rehearsal, with a distinct read scope."""

    def __init__(self, read, **kwargs):
        engine = SimpleNamespace(model=model, strategy=strategy, compare=compare, presentation=history.presentation)
        super().__init__(read, engine, {}, **kwargs)
        self.static = {k: self.static[k] for k in ("/tokens.css", "/page.js", "/preview.css")}
        for ext, mime in (("html", "text/html"), ("js", "text/javascript"), ("css", "text/css")):
            name = "retrospective." + ext
            self.static["/" if ext == "html" else "/" + name] = (mime, (pairing.ASSETS / name).read_bytes())

    def identity(self, context):
        # A meter disappearing changes the view revision, not the authority to read that delivery.
        return model.digest([self.origin, context["source"]])

    def request(self, path, body):
        if path == "/read" and body.get("edit") is not None:
            return pairing.DENIED
        return super().request(path, body)


def compare(context, edit):
    return dict(context["report"], sourceRevision=context["sourceRevision"])


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery")
    parser.add_argument("--archive", type=Path, help="record folder or its archive")
    parser.add_argument("--study", type=Path, help="owner-private paired scores or live study")
    parser.add_argument("--frozen", type=Path, help="verified protocol directory for --study")
    parser.add_argument("--revision", help="exact current report revision for a terminal change")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dashboard", action="store_true")
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--save-draft", choices=CHOICES)
    mode.add_argument("--discard-draft", action="store_true")
    mode.add_argument("--audit-study", choices=CHOICES)
    mode.add_argument("--withdraw-audit", action="store_true")
    args = parser.parse_args(argv)
    if bool(args.study) != bool(args.frozen):
        parser.error("Use --study and --frozen together.")
    return args


def serve(reader):
    observer.require(pairing.terminal())
    with HistoryDashboard(reader.read) as panel:
        print(f"Private delivery history {panel.origin}/\n{ascii(reader.root.name)} · {reader.args.delivery} · "
              "Read only for 5 minutes. Pair your own tab. Never enter a relayed code.")
        thread = threading.Thread(target=panel.serve_forever, daemon=True)
        thread.start()
        try:
            while pairing.terminal():
                command = input("allow CODE · save CHOICE REVISION · revoke · quit > ").strip()
                if not pairing.terminal() or command == "quit":
                    break
                if command == "revoke":
                    panel.revoke()
                    print("Access revoked.")
                elif command.startswith("allow ") and panel.authorize(command[6:].upper()):
                    print("Tab approved for read-only history.")
                elif command.startswith("save ") and len(command.split()) == 3:
                    try:
                        reader.save(*command.split())
                        print("Private draft saved. Refresh this tab. Active settings are unchanged.")
                    except UNREADABLE:
                        print("Draft unavailable or stale. Refresh and check the recommendation again.")
                else:
                    print("Check the request on your own page.")
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            panel.revoke()
            panel.shutdown()
            thread.join()
    return 0


def describe(view):
    text = history.presentation(view)
    timing = view["timeline"]
    lines = [view["headline"], text["clock"], *timing["accepted"], text["title"], text["reason"],
             *text["details"], *view["notes"], *text["status"],
             f"Summed tasks {history.duration(timing['taskMs'])} · parallel {history.duration(timing['parallelMs'])} · "
             f"distinct recorded waits {history.duration(timing['waitMs'])}"]
    if timing["publishedAt"] is not None:
        lines.append("Final page published · " + history.timestamp(timing["publishedAt"]))
    for task in timing["tasks"]:
        lines.append(f"{task['title']} · {history.duration(task['durationMs'])}")
        lines.extend(f"{w['reason']} · {history.duration(history.span([w['interval']]))}" for w in task["waits"])
    lines.extend([*text["activity"], *text["measured"], *text["checks"]])
    for label, values in (("Current project settings", view["defaults"]),
                          ("Private draft", (view["draft"] or {}).get("preferences"))):
        if values:
            lines.append(label + " · " + " · ".join(f"{k} {v}" for k, v in values.items()))
    lines.append("Active settings are unchanged. Revision " + view["sourceRevision"])
    # Journal text is data, including terminal control characters.
    return "\n".join("".join(c if c.isprintable() else " " for c in line) for line in lines)


def main(argv):
    args = arguments(argv)
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    try:
        reader = Reader(args)
        if args.dashboard:
            return serve(reader)
        for action, value in (("save", args.save_draft), ("audit", args.audit_study),
                              ("withdraw", args.withdraw_audit), ("discard", args.discard_draft)):
            if value:
                reader.save(action, value, args.revision)
        view = compare(reader.read(), {})
        print(json.dumps(view, indent=2, allow_nan=False) if args.json else describe(view))
        return 0
    except (*UNREADABLE, flow.Stop, ImportError):
        print("History unavailable. Use a verified installation in the originating project root. Check the matching "
              "delivery or archive. Changes need the current revision in the operator terminal.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
