#!/usr/bin/env python3
"""One private question in the registered lead checkout. The only effect here is recording its answer."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile
import threading

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orchestrate-work/scripts"))
import delivery_state as state
import messaging
import preview_dashboard as dashboard
import rehearsal
from run_delivery import latest_close, reopened_at

model = rehearsal.model
MONITOR = "Monitor Needs you with the lead. Return to the original conversation to answer."
RESTRICTED = "This decision requires a direct answer in the original terminal."
UNAVAILABLE = "The private question is unavailable. Check the original lead checkout and writer."
STALE = "This decision changed. Check the latest record with the lead before answering."
REPLACE = ("The earlier answer is out of date and was never recorded. Review the choices and confirm a new "
           "answer in the original terminal.")
DENIED = "This request cannot answer the private question. Check the original terminal and permissions."


class Refused(ValueError):
    """Safe operator wording only. Never include a request, credential or diagnostic."""


def require(condition, reason=DENIED):
    if not condition:
        raise Refused(reason)


def terminal_identity():
    if not dashboard.terminal():
        return None
    return model.digest([os.geteuid(), os.getsid(0), os.ttyname(sys.stdin.fileno())])


def account():
    return "Local account " + str(os.geteuid())


def source(delivery):
    """Resolve exactly the registered lead and ordinary state location. No Config, hooks or network reads."""
    import rehearse
    model.token(delivery, "delivery")
    root = Path.cwd()
    main = model.store().parent.resolve().parent
    require(not model.git("rev-parse", "--show-prefix").strip())
    registration = rehearse.flow.registry_path(main, delivery)
    require(registration.resolve() == registration)
    registered = model.read_json(registration, "registration")
    branch = model.git("branch", "--show-current").decode().strip()
    require(branch and registered.get("key") == delivery and registered.get("base") == branch
            and registered.get("lead") == str(root))
    installation = rehearse.dashboard_installation(root)
    if root != main:
        require(installation == rehearse.dashboard_installation(main))
    head = model.git("rev-parse", "--verify", "HEAD").decode().strip()
    setup = model.registered_document(head, f".agents/deliveries/{delivery}.json", "delivery", {})
    require(setup.get("delivery") == delivery and setup.get("schemaVersion") == "delivery-flow-delivery/1"
            and setup.get("baseBranch") == branch)
    own, binding, _ = rehearse.settings(head)
    directory = rehearse.record_directory(setup, own, binding)
    require(str(directory) == registered.get("state"))
    # A candidate or lane cannot replace the project's roster, lift session restrictions or redirect the state.
    base = model.git("-C", str(main), "rev-parse", "--verify", "HEAD").decode().strip()
    trusted, rules, _ = rehearse.settings(base)
    require(rehearse.record_directory(setup, trusted, rules) == directory
            and own.get("messaging") == trusted.get("messaging"))
    route = messaging.settings(trusted)
    require(not route["problems"])
    return dict(directory=str(directory), root=str(root), repository=model.digest(str(main)), delivery=delivery,
                lead=f"Lead for {delivery}", head=head, branch=branch, policy=model.registered_commit(),
                rules=model.digest([trusted, rules, installation]), route=route["conf"])


def registered_lead(delivery, directory=None):
    authority = source(delivery)
    here = Path(authority["directory"])
    require(directory is None or here == directory.resolve())
    return Lead(here, lambda: source(delivery))


def trusted_receiver(root, directory, delivery, route):
    """The same adapter argv in an unrelated checkout does not identify the configured receiver."""
    try:
        trusted = source(delivery)
        return (trusted["root"] == str(root.resolve()) and trusted["directory"] == str(directory.resolve())
                and trusted["delivery"] == delivery and trusted["route"] == route)
    except Exception:
        return False


entry_ref = messaging.tracker_publisher.entry_ref


def question_marker(delivery, start, question):
    ref = entry_ref(question)
    return messaging.marker(delivery, start, f"j{ref}" if isinstance(ref, int) else ref)


def question_reference(delivery, start, question):
    """A public display reference from the notification marker. It grants no access."""
    return "Q-" + question_marker(delivery, start, question)[3:15].upper()


def destination(route):
    """Provider references and cursors belong to one destination, even when the roster changes."""
    return model.digest([route.get(key) for key in ("adapter", "conversation", "tokenEnv")])


def question_post(lines, delivery, start, question, route):
    """The matching post, {} if still owed, or None when the evidence cannot authorize this route."""
    stamp = question_marker(delivery, start, question)
    target, policy = destination(route), model.digest(route)
    post = {}
    for line in lines:
        if line["outcome"] == "routing":
            if line.get("destination") != target or (line.get("marker") == stamp and line.get("route") != policy):
                return None
        if line.get("journal") != question["id"] or line.get("outcome") not in ("post", "failed"):
            continue
        if post or line.get("action") != "post" or line.get("marker") != stamp or line.get("route") != policy:
            return None
        ref = line.get("messageRef")
        if line["outcome"] == "post" and (not isinstance(ref, str) or not ref):
            return None
        post = line
    return post


def thread_held(lines, post):
    """A historical receipt stays valid while the provider cannot verify its thread."""
    return next((line.get("held") is not False for line in reversed(lines)
                 if line["outcome"] == "verification" and line.get("marker") == post["marker"]
                 and line.get("route") == post["route"]), False)


def private_file(directory, question, message=None, *, journal=None):
    """A sibling of the live record. Neither archives, partitions nor view builders traverse it."""
    folder = directory.resolve().parent / ".operator-questions"
    identity = [directory.name, entry_ref(question), question["at"], message]
    if "origin" in question:
        # Two histories can use the same seat sequence, and a rebuild may interleave peers differently.
        identity.append(model.digest((journal or state.read_journal(directory))[0]))
    name = model.digest(identity)
    return folder / (name + ".json")


def private_path(path, *, directory=False):
    info = path.lstat()
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o077 and
            (stat.S_ISDIR(info.st_mode) if directory else
             stat.S_ISREG(info.st_mode) and info.st_nlink == 1), UNAVAILABLE)


def saved(path):
    private_path(path.parent, directory=True)
    private_path(path)
    return model.read_json(path, "private")


def persist(path, data):
    """Keep accepted intent across a process loss before the journal append or its acknowledgement."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    private_path(path.parent, directory=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        try:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
            folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def keep_message(directory, question, data, route):
    """Called only by the configured receiver after its roster and secret checks."""
    path = private_file(directory, question, data["messageRef"])
    public = dict(sender="The operator", senderRef="private", messageRef=data["messageRef"],
                  replyTo=data["replyTo"], truncated=data["truncated"], question=question["id"])
    if "withheld" in data:
        public["withheld"] = data["withheld"]
    else:
        public["text"] = state.PRIVATE_REPLY
    detail = dict(route=model.digest(route), message=dict(data, question=entry_ref(question)),
                  public=dict(public, question=entry_ref(question)))
    if path.exists():
        require(saved(path) == detail)
    else:
        persist(path, detail)
    return public


def option(details, choice):
    chosen = next((item for item in details["options"] if item["id"] == choice), None)
    require(chosen)
    return chosen


def roster_answer(directory, question, details, journal, route, number):
    """Match the exact original response and receiving route. A journal line on its own proves neither."""
    received = next((e for e in journal if e["id"] == number and e["kind"] == "message.received"), None)
    require(received and received["data"].get("question") == question["id"] and route)
    public = received["data"]
    require("withheld" not in public and not public["truncated"])
    path = private_file(directory, question, public["messageRef"], journal=journal)
    require(path.exists())
    record = saved(path)
    require(record["route"] == model.digest(route) and record["public"] == dict(public, question=entry_ref(question)))
    message = record["message"]
    require("withheld" not in message and all(message[key] == record["public"][key]
                                             for key in ("question", "messageRef", "replyTo", "truncated")))
    require({"sender": message["senderRef"], "label": message["sender"]} in route["roster"])
    lines = ledger(directory, journal)
    require(any(line.get("outcome") == "received" and line.get("journal") == number
                and line.get("inbound") == message["messageRef"] for line in lines))
    post = question_post(lines, details["source"]["delivery"], messaging.tracker_publisher.init_id(journal),
                         question, route)
    require(post and post["outcome"] == "post" and post["messageRef"] == message["replyTo"])
    # A temporary hold prevents new effects. Exact replay still has to match the stored response below.
    if details["status"] != "recorded":
        require(not thread_held(lines, post), "The original thread cannot be verified. Use the original terminal.")
    choice = next((item["id"] for item in details["options"]
                   if item["id"].casefold() == message["text"].strip().casefold()), None)
    require(choice)
    return dict(via="message", actor=message["senderRef"], by=message["sender"], message=number,
                answer=message["text"], choice=choice)


def ledger(directory, journal):
    start = messaging.tracker_publisher.init_id(journal)
    return [line for line in messaging.read_ledger(directory) if line.get("init") == start]


def local_receipt(accepted, question, journal):
    """Resolve a saved reference only against this record, including a pending retry after a rebuild."""
    require(accepted["question"] == entry_ref(question), UNAVAILABLE)
    local = dict(accepted, question=question["id"])
    if "message" in accepted:
        message = next((e for e in journal if e["kind"] == "message.received"
                        and entry_ref(e) == accepted["message"] and e["data"].get("question") == question["id"]), None)
        require(message, UNAVAILABLE)
        local["message"] = message["id"]
    return local


def notice(directory, journal, question, trusted):
    # A route receipt confirms a post, never the recipient's attention or the requested work.
    status = "absent"
    if trusted["route"]:
        lines = ledger(directory, journal)
        line = question_post(lines, trusted["delivery"], messaging.tracker_publisher.init_id(journal),
                             question, trusted["route"])
        if line is None:
            return dict(status="unconfirmed", guidance="Monitor Needs you with the lead. Check the original notification route.")
        if line.get("outcome") == "post" and thread_held(lines, line):
            return dict(status="held", guidance="Posted earlier. The original thread cannot be verified now. "
                        "Check the decision in the original terminal.")
        status = {"post": "sent", "failed": "failed"}.get(line.get("outcome"), "unconfirmed")
    return dict(status=status, guidance=MONITOR)


def stale_acceptance(view):
    return view["status"] == "accepted" and view["receipt"]["revision"] != view["revision"]


class Lead:
    """Single point of admission. The credential guard is acquired inside the record lock and held through commit."""

    def __init__(self, directory, authority):
        self.directory, self.authority = directory.resolve(), authority

    @contextlib.contextmanager
    def locked(self):
        with state.file_lock(self.directory / state.WRITER_LOCK, shared=True), \
                state.file_lock(self.directory / state.STATE_LOCK):
            current = state.read_state(self.directory, for_write=True)
            journal = state.read_journal(self.directory)
            shared = state.collab_of(current)
            meta = current["meta"]
            require(journal and journal[0]["kind"] == "record.started" and not latest_close(journal), UNAVAILABLE)
            # The close starts before its journal append. New work can only reopen a close that actually landed.
            if meta.get("closing"):
                started = meta["closing"].get("started") or {}
                require(any(e["kind"] == "delivery.closed" and e["id"] == started.get("entry")
                            and e["at"] == started.get("at") for e in journal), UNAVAILABLE)
            if shared:
                require(not shared.get("heldReason") and state._collab().delivery_taken(self.directory, journal),
                        "Only the connected lead holding this delivery can answer. Return to that lead.")
                state.require_private_recovery_complete(self.directory, current, journal)
            trusted = self.authority()
            require(trusted["directory"] == str(self.directory)
                    and meta.get("trackerParent", trusted["delivery"]) == trusted["delivery"], STALE)
            yield current, journal, trusted

    def ask(self, details, subject=None):
        ids = [item["id"].casefold() for item in details.get("options", [])]
        require(2 <= len(ids) <= 6 and len(set(ids)) == len(ids),
                "Give this private question two to six options with distinct IDs and their consequences.")
        with self.locked() as (current, journal, trusted):
            answered = {e["data"]["question"] for e in journal if e["kind"] == "question.answered"}
            require(not any(e["kind"] == "question.asked" and not e["data"].get("private")
                            and e["id"] not in answered for e in journal),
                    "Resolve the earlier public question before enabling private answers.")
            require(not subject or any(r["subject"] == subject for r in rows(current)))
            restricted = session_only(details, trusted)
            terminal = terminal_identity()
            require(not restricted or terminal, RESTRICTED)
            entry = {"id": len(journal) + 1, "kind": "question.asked", "at": state.now(), "subject": subject,
                     "lane": None, "data": details}
            require(not state.journal_errors([*journal, state._originate(self.directory, current, journal, [entry])[0]]))
            title = "A question" if state.collab_of(current) else f"Question {entry['id']}"
            entry["data"] = dict(private=True, reason=details["reason"], holding=details["holding"],
                                 text=f"{title} needs an operator decision.",
                                 recommendation="Review the choices privately with the lead in the original conversation.")
            entry = state._originate(self.directory, current, journal, [entry])[0]
            private = dict(details=details, record=model.digest(journal[0]), repository=trusted["repository"],
                           request=question_revision(current, journal, trusted, entry, details),
                           delivery=trusted["delivery"], subject=subject, terminal=terminal, restricted=restricted)
            persist(private_file(self.directory, entry, journal=journal), private)
            state._append_journal_locked(self.directory, current, journal, entry, private_question=True)
            return entry["id"]

    def decision(self, number, current, journal, trusted):
        question = next((e for e in journal if e["id"] == number and e["kind"] == "question.asked"), None)
        require(question and question["data"].get("private"))
        path = private_file(self.directory, question, journal=journal)
        require(path.exists(), UNAVAILABLE)
        private = saved(path)
        require(private["repository"] == trusted["repository"] and private["delivery"] == trusted["delivery"]
                and private["subject"] == question["subject"] and private["record"] == model.digest(journal[0]), STALE)
        subject = question["subject"]
        row = next((item for item in rows(current) if item["subject"] == subject), None)
        require(not subject or row, STALE)
        meta = current["meta"]
        revision = question_revision(current, journal, trusted, question, private["details"])
        answer = next((e for e in journal if e["kind"] == "question.answered"
                       and e["data"]["question"] == number), None)
        pending = private.get("accepted")
        if pending:
            pending = local_receipt(pending, question, journal)
        receipt = None
        if answer:
            require(pending and answer["data"] == public_answer(pending)
                    and answer["at"] == pending["effectAt"], UNAVAILABLE)
            receipt = dict(pending, status="recorded", entry=answer["id"])
        elif pending:
            receipt = dict(pending, status="accepted")
            receipt.pop("effectAt", None)
        # A policy change can narrow access. Later changes cannot release an answer or its history.
        restricted = (private.get("restricted") is not False or session_only(private["details"], trusted)
                      or any(restricted_intent(intent) for intent in [pending, *private.get("superseded", [])]
                             if intent is not None))
        view = dict(source={"delivery": trusted["delivery"], "question": number,
                            "repository": trusted["repository"], "actor": account()},
                    reference=question_reference(trusted["delivery"], messaging.tracker_publisher.init_id(journal), question),
                    sourceRevision=revision, revision=revision, number=number, at=question["at"],
                    headline=meta["headline"], subject=subject, title=row.get("title", subject) if row else None,
                    continues=[r.get("title", r["subject"]) for r in rows(current)
                               if r != row and r["stage"] in ("building", "review")],
                    owner="Operator", restricted=restricted, receipt=receipt,
                    status=receipt["status"] if receipt else "open",
                    notice=notice(self.directory, journal, question, trusted), **private["details"])
        if view["notice"]["status"] == "held":
            return question, private, view
        if stale_acceptance(view):
            view["notice"]["guidance"] = REPLACE
        elif receipt:
            view["notice"]["guidance"] = ("Return to the lead to discuss the next step." if answer else
                                          "Check the pending answer with the lead before continuing.")
        return question, private, view

    def read(self, number, *, direct=False):
        with self.locked() as record:
            _, private, view = self.decision(number, *record)
            if view["restricted"]:
                if not direct:
                    # Build a status-only projection before handing anything to a caller outside the terminal.
                    guidance = {"open": RESTRICTED,
                                "accepted": "Return to the original terminal to complete the pending answer.",
                                "recorded": "Check the receipt in the original terminal."}
                    return dict(source={"delivery": view["source"]["delivery"], "question": number},
                                sourceRevision=view["revision"], revision=view["revision"], number=number,
                                reference=view["reference"], restricted=True, status=view["status"],
                                unavailable=REPLACE if stale_acceptance(view) else guidance[view["status"]])
                require(private["terminal"] and terminal_identity() == private["terminal"], RESTRICTED)
            return view

    def answer(self, number, revision, via, choice=None, *, message=None, authorize=None, supersede=None):
        with self.locked() as (current, journal, trusted):
            question, private, view = self.decision(number, current, journal, trusted)
            require(view["revision"] == revision, STALE)
            require(not view["restricted"] or via == "session", RESTRICTED)
            if via == "message":
                require(choice is None)
                require(private["request"] == revision, STALE)
                response = roster_answer(self.directory, question, view, journal, trusted["route"], message)
            else:
                require(via in ("session", "dashboard") and message is None)
                if via == "session":
                    terminal = terminal_identity()
                    require(terminal and (not view["restricted"] or terminal == private["terminal"]), RESTRICTED)
                else:
                    require(authorize is not None)
                response = dict(via=via, actor=account(), by=account(), choice=choice, answer=option(view, choice)["label"])
            guard = authorize if via == "dashboard" else contextlib.nullcontext
            with guard():
                accepted = private.get("accepted")
                if supersede is not None and not (accepted and accepted.get("supersedes") == supersede):
                    # Only a new direct confirmation naming this exact stale intent can replace it. The
                    # validated, locked journal proves absence. Archive it in the same write as the new intent.
                    require(via == "session" and stale_acceptance(view) and accepted["operation"] == supersede, STALE)
                    previous = dict(accepted, status="superseded")
                    previous.pop("effectAt")
                    private.setdefault("superseded", []).append(previous)
                    accepted = None
                if accepted:
                    accepted = local_receipt(accepted, question, journal)
                    require(accepted["revision"] == revision and all(accepted.get(k) == v for k, v in response.items()),
                            "Another response is already recorded or pending. Refresh to see it.")
                    if view["status"] == "recorded":
                        return view["receipt"]
                else:
                    accepted = dict(response, question=number, revision=revision, operation=secrets.token_hex(16),
                                    subject=view["subject"], delivery=trusted["delivery"], repository=trusted["repository"],
                                    reason=view["reason"], appliedBy=trusted["lead"], acceptedAt=state.now(),
                                    prior="open", effect="Record the answer for the lead")
                    if supersede is not None:
                        accepted["supersedes"] = supersede
            # The only effect is an append to this locked journal. A clean, validated journal without
            # that entry proves absence. A retry still requires the exact request and fresh authority.
            accepted["restricted"] = view["restricted"]
            accepted["effectAt"] = state.now()
            stored = dict(accepted, question=entry_ref(question))
            if "message" in stored:
                stored["message"] = entry_ref(journal[accepted["message"] - 1])
            persist(private_file(self.directory, question, journal=journal), dict(private, accepted=stored))
            with contextlib.ExitStack() as admission:
                if via == "message":
                    # The receiver may own the ledger while waiting to journal a reply. Never wait back.
                    taken = admission.enter_context(messaging.ledger_lock(self.directory, wait=False))
                    require(taken, "The receiver is busy. Retry the same pending reply when it is ready.")
                    require(roster_answer(self.directory, question, view, journal, trusted["route"], message)
                            == response, STALE)
                require(self.authority() == trusted, STALE)
                if via == "session":
                    require(terminal_identity() == terminal, RESTRICTED)
                admission.enter_context(guard())
                entry = {"id": len(journal) + 1, "at": accepted["effectAt"], "kind": "question.answered",
                         "lane": None, "subject": question["subject"], "data": public_answer(accepted)}
                written = state._append_journal_locked(self.directory, current, journal, entry, private_question=True)
                return dict(accepted, status="recorded", entry=written["id"])


def rows(current):
    return [*current.get("planned", []), *current["queue"]]


def question_revision(current, journal, trusted, question, details):
    """Bind the original notice and every preview to the same decision and authority."""
    subject = question["subject"]
    row = next((r for r in rows(current) if r["subject"] == subject), None)
    meta = current["meta"]
    origins = state.journal_origins(journal)
    if row and origins:
        row = {name: state.carried_value("/" + name, value, origins) for name, value in row.items()}
    scopes = {"delivery"}
    if row:
        scopes.update(f"lane:{row[name]}" for name in ("lane", "assignedLane") if row.get(name))
    owners = {}
    for scope in scopes:
        holder = state.holder(journal, scope)
        transfer = next((entry_ref(e) for e in reversed(journal) if e["kind"] == "scope.transferred"
                         and e["data"]["scope"] == scope and e["data"]["to"] == holder), None)
        owners[scope] = [holder, transfer]
    scope = [trusted, journal[0], dict(question, id=entry_ref(question)), details, row, account(),
             meta.get("writerGeneration"), meta.get("baseHead"), meta.get("integration"),
             owners, current.get("laneOwnership"), current.get("laneRegions"),
             state.carried_value("regionsSettled", current.get("regionsSettled"), origins)]
    reopened = reopened_at(journal)
    if reopened:
        scope.append(entry_ref(journal[reopened - 1]))
    return model.digest(scope)


def public_answer(accepted):
    data = dict(state.PRIVATE_ANSWER, question=accepted["question"], via=accepted["via"])
    if accepted["via"] == "message":
        data["message"] = accepted["message"]
    return data


def session_only(details, trusted):
    return details["reason"] in (trusted["route"] or {}).get("sessionOnly", [])


def restricted_intent(intent):
    # Earlier writers admitted roster and dashboard responses only for unrestricted questions.
    # A session response without a saved policy could have been accepted under a stricter rule.
    return intent.get("restricted", intent.get("via") not in ("dashboard", "message")) is not False


def terminal_text(value):
    """Question and message text cannot change the terminal or imitate a second prompt."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in value)


def describe(view):
    number, receipt = view["number"], view["receipt"]
    print(f"{terminal_text(view['source']['delivery'])} · {view['reference']} · Question {number} · "
          f"{terminal_text(view['title'] or view['headline'])}")
    print(terminal_text(view["text"]))
    if stale_acceptance(view):
        print(REPLACE)
        receipt = None
    if receipt:
        print(f"{view['status'].capitalize()} · {terminal_text(receipt['answer'])} · "
              f"{terminal_text(receipt['by'])} via {receipt['via']}")
        print(f"See lead-answer {number} --show for the receipt.")
        if view["status"] == "recorded":
            return
        require(receipt["via"] == "session" and receipt["revision"] == view["revision"],
                "Check the pending answer with the lead on the original route.")
    else:
        print("The lead recommends · " + terminal_text(view["recommendation"]))
        if view["continues"]:
            print("Can continue · " + terminal_text(", ".join(view["continues"])))
        status = view["notice"]["status"]
        if status != "sent":
            coverage = {"absent": "No notification route is configured.", "failed": "The notification failed.",
                        "unconfirmed": "The notification is unconfirmed.", "held": view["notice"]["guidance"]}
            print(coverage[status] + " Monitor Needs you with the lead.")
    for item in view["options"]:
        if not receipt or receipt["choice"] == item["id"]:
            print(f"  {terminal_text(item['id'])} · {terminal_text(item['label'])}")


def command(config, args, stop, question=None, details=None):
    """Use the installed lead path. No caller can turn a relay into an interactive response."""
    try:
        writer = registered_lead(getattr(config, "delivery", None), config.state)
        if details is not None:
            number = writer.ask(details, args.subject)
            print(f"recorded question {number}. Use lead-answer {number} --show in the original terminal.")
            return
        number = question["id"]
        view = writer.read(number, direct=getattr(args, "session", False) or getattr(args, "show", False))
        require(all(getattr(args, key, None) is None for key in ("by", "text", "choice")), DENIED)
        if getattr(args, "show", False):
            require(terminal_identity(), RESTRICTED)
            return print(json.dumps(view, ensure_ascii=True, indent=2))
        if args.message is not None:
            receipt = writer.answer(number, view["revision"], "message", message=args.message)
        else:
            require(args.session and terminal_identity(), RESTRICTED)
            describe(view)
            if view["status"] == "recorded":
                return
            choice = input("Choose an option by its ID, or press Enter to leave it open > ").strip()
            if not choice:
                return
            consequence = option(view, choice)["label"]
            supersede = view["receipt"]["operation"] if stale_acceptance(view) else None
            prompt = "Replace the earlier answer and record this one?" if supersede else "Record this answer for the lead?"
            print(prompt + " " + terminal_text(consequence))
            if input("Type yes to confirm > ").strip() != "yes":
                return
            receipt = writer.answer(number, view["revision"], "session", choice, supersede=supersede)
        evidence = f" Receipt {receipt['operation']}." if terminal_identity() else ""
        print(f"Answer recorded for question {number}.{evidence} No work was started.")
    except Refused as error:
        raise stop(str(error)) from None
    except Exception:
        raise stop(UNAVAILABLE) from None


class QuestionDashboard(dashboard.Dashboard):
    """A separate service, with the preview's one pairing flow and a single operation on a single question."""

    def __init__(self, lead, number, **options):
        self.lead, self.number = lead, number
        self.terminal = terminal_identity()
        require(self.terminal, RESTRICTED)
        super().__init__(self.question, rehearsal, {}, **options)
        self.static["/"] = ("text/html", (dashboard.ASSETS / "decisions.html").read_bytes())
        self.static["/decisions.js"] = ("text/javascript", (dashboard.ASSETS / "decisions.js").read_bytes())
        self.static["/decisions.css"] = ("text/css", (dashboard.ASSETS / "decisions.css").read_bytes())

    def question(self):
        require(terminal_identity() == self.terminal, RESTRICTED)
        return self.lead.read(self.number)

    def authorize_answer(self, code):
        return self._authorize(code, "answer")

    def reading(self, context, edit):
        return {"view": context}

    def present(self, response, grant):
        view = response["view"]
        unavailable = None
        if view["restricted"]:
            unavailable = view["unavailable"]
        elif stale_acceptance(view):
            unavailable = REPLACE
        elif grant["permission"] != "answer":
            unavailable = "Read only. Answer with the lead or pair a new tab with permission to answer."
        elif view["status"] == "accepted" and view["receipt"]["via"] != "dashboard":
            unavailable = "Return to the original terminal to complete the pending answer."
        controls = {}
        if not unavailable and view["status"] != "recorded":
            for item in view["options"]:
                if not view["receipt"] or view["receipt"]["choice"] == item["id"]:
                    controls[item["id"]] = secrets.token_urlsafe(32)
        grant["controls"] = controls
        return {"view": dict(view, controls=controls, unavailable=unavailable)}

    def eligible(self, body):
        grant = self.credentials(body)
        return (grant and grant["permission"] == "answer" and body["question"] == self.number
                and body["revision"] == self.revision and grant["serial"] == body["serial"]
                and grant.get("controls", {}).get(body["choice"]) == body["confirmation"])

    @contextlib.contextmanager
    def admission(self, body):
        # No lock is held on the way into the writer. A revoke, timeout or newer read wins while queued.
        with self.lock:
            require(self.eligible(body) and terminal_identity() == self.terminal)
            yield

    def request(self, path, body):
        if path != "/answer":
            if path == "/read" and body.get("edit") is not None:
                return dashboard.DENIED
            return super().request(path, body)
        keys = {"grant", "scope", "proof", "serial", "question", "revision", "choice", "confirmation"}
        if (set(body) != keys or type(body["serial"]) is not int or type(body["question"]) is not int
                or not all(isinstance(body[k], str) for k in keys - {"serial", "question"})):
            return dashboard.DENIED
        with self.lock:
            if not self.eligible(body):
                return dashboard.DENIED
            grant = self.grants[body["grant"]]
            if grant.get("submitting"):
                return dashboard.DENIED
            grant["submitting"] = True
        try:
            self.lead.answer(self.number, self.revision, "dashboard", body["choice"],
                             authorize=lambda: self.admission(body))
        except Refused as error:
            if str(error) == STALE:
                with self.lock:
                    self.grants.pop(body["grant"], None)
                return dashboard.STALE
            return dashboard.DENIED
        finally:
            with self.lock:
                grant.pop("submitting", None)
                if grant["serial"] == body["serial"]:
                    grant["controls"] = {}
        return 200, {"status": "recorded"}


def serve(lead, number):
    with QuestionDashboard(lead, number) as panel:
        control = hasattr(lead, "action")
        subject = lead.action if control else f"question {number}"
        print(f"Private decision {panel.origin}/\n{account()} · {ascii(Path.cwd().name)} · "
              f"{panel.source['delivery']} · {subject} · revision {panel.revision[:10]}")
        print("Check the question in your own terminal. Never approve another person's code or a relayed code.")
        history = getattr(lead, "history", None)
        if history:
            print("Use allow CODE for the program first, then history KEY CODE for its separate history tab.")
        if getattr(lead, "action", None) == "inspect":
            print("allow grants five minutes of reading. Use the member terminal to answer.")
        elif control:
            print("allow grants five minutes of reading. answer permits only this change. No host command will run.")
        else:
            print("allow grants five minutes of reading. answer permits only recording this answer. No work starts.")
        thread = threading.Thread(target=panel.serve_forever, daemon=True)
        thread.start()
        try:
            while terminal_identity() == panel.terminal:
                command = input("allow CODE · answer CODE · revoke · quit > ").strip()
                if command == "quit" or terminal_identity() != panel.terminal:
                    break
                action, _, code = command.partition(" ")
                if command == "revoke":
                    panel.revoke()
                    if history:
                        history.panel.revoke()
                    print("Access revoked.")
                elif action == "history" and history and history.authorize(panel, code):
                    print("History approved for reading only.")
                elif action == "answer" and getattr(lead, "action", None) != "inspect" and panel.authorize_answer(code.upper()):
                    print("Tab approved for this decision.")
                elif action == "allow" and panel.authorize(code.upper()):
                    print("Tab approved for reading only.")
                else:
                    print("No matching request. Check your own tab.")
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            panel.revoke()
            panel.shutdown()
            thread.join()
    return 0


class DecisionParser(argparse.ArgumentParser):
    def error(self, message):
        super().error("Use --delivery with the registered delivery and --question with its question number.")


def main(argv):
    parser = DecisionParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--question", type=int, required=True)
    args = parser.parse_args(argv)
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    try:
        return serve(registered_lead(args.delivery), args.question)
    except Refused as error:
        print(error)
    except Exception:
        print(UNAVAILABLE)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
