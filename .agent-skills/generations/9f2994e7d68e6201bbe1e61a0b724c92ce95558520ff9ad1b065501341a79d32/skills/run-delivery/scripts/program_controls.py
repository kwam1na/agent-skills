"""Preview a private program change. A missing membership reader always holds confirmation."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import controls
from controls import writer, decisions, digest, require

UNKNOWN = "Membership unverified. Ask the lead to check the roster and refresh every member."
DENIED = "Check the registered program, account, writer and unexpired permissions in the original checkout."
ACTIONS = ("pause", "resume", "limit", "default")
MEMBER_ACTIONS = (*ACTIONS[:3], "inspect", "budget")


def private_root():
    return writer.model.store().parent.resolve() / "program-controls"


def authority(name):
    """Only the original installed checkout of the explicitly named writer may act."""
    root = writer.model.store().parent.resolve().parent
    require(root == Path.cwd() and re.fullmatch("[a-zA-Z0-9_-]{1,64}", name), DENIED)
    return authority_for_reader(name)


def writer_id(name, *, create=False):
    """The registered identifier belongs to one private Git store, never to its clones."""
    directory = private_root()
    path = directory / (digest(name) + ".identity")
    if create:
        require(decisions.terminal_identity() and directory.parent.parent == Path.cwd()
                and re.fullmatch("[a-zA-Z0-9_-]{1,64}", name), DENIED)
        with locked(name):
            if not writer.present(path):
                decisions.persist(path, dict(nonce=secrets.token_hex(32)))
    require(writer.present(path), DENIED)
    stat = directory.parent.stat()
    return digest([name, str(directory), stat.st_dev, stat.st_ino, os.geteuid(), decisions.saved(path)["nonce"]])


def registration_scope(grant):
    # Renewal changes the deadline. Explicit withdrawal and re-enrollment
    # change the owner epoch even at the very same registered commit.
    return digest({k: v for k, v in grant.items() if k != "expires"})


def registered(name):
    commit = writer.model.registered_commit()
    programs = writer.model.registered_document(commit, ".agents/program-controls.json", "programs", {})
    grant = programs.get(name)
    if grant and "budget" in grant:
        validate_budget(grant["budget"])
        require({"budget", "inspect"} <= set(grant["actions"]), LIMIT_HOLD)
    else:
        require(not grant or "budget" not in grant["actions"], LIMIT_HOLD)
    require(commit and grant and set(grant) - {"budget"} == {"plan", "members", "actions", "writerId"}
            and grant["writerId"] == writer_id(name)
            and isinstance(grant["plan"], str) and grant["plan"]
            and isinstance(grant["members"], dict) and grant["members"]
            and isinstance(grant["actions"], list) and grant["actions"] and set(grant["actions"]) <= {*ACTIONS, *MEMBER_ACTIONS}
            and all(re.fullmatch("[A-Za-z0-9_.-]+", key) and isinstance(plan, str) and plan
                    for key, plan in grant["members"].items()), DENIED)
    return dict(grant, registration=commit)


def binding(name):
    import rehearse
    root = writer.model.store().parent.resolve().parent
    return dict(program=name, writer=str(root), account=os.geteuid(), scope=digest(registered(name)),
                installation=digest(rehearse.dashboard_installation(root)))


def enroll(name, withdraw):
    require(re.fullmatch("[a-zA-Z0-9_-]{1,64}", name)
            and writer.model.store().parent.resolve().parent == Path.cwd(), DENIED)
    if not withdraw:
        scope = registered(name)
        require(writer.model.git("rev-parse", "--verify", "HEAD").decode().strip() == scope["registration"], DENIED)
        owner = binding(name)
        writer.confirm(f"Enable one writer for {name} for one hour in {writer.label(Path.cwd())} · "
                       + writer.label(scope))
    else:
        writer.confirm("Withdraw this writer for " + name)
    with locked(name) as (path, state), launch_lock(name):
        grant = path.with_suffix(".grant")
        if withdraw:
            grant.unlink(missing_ok=True)
        else:
            require(owner == binding(name) and scope == registered(name), DENIED)
            previous = decisions.saved(grant) if writer.present(grant) else {}
            epoch = previous.get("epoch") if all(previous.get(k) == v for k, v in owner.items()) else None
            decisions.persist(grant, dict(owner, epoch=epoch or secrets.token_hex(16), expires=int(time.time()) + 3600))


def authority_for_reader(name):
    path = private_root() / (digest(name) + ".grant")
    require(writer.present(path), DENIED)
    permit = decisions.saved(path)
    expiry = permit.pop("expires")
    epoch = permit.pop("epoch")
    require(type(expiry) is int and expiry > time.time() and permit == binding(name), DENIED)
    scope = registered(name)
    require(digest(scope) == permit["scope"], DENIED)
    return dict(scope, owner=digest([permit, epoch]), expires=expiry)


def observe(grant):
    """Read current_members(root, plan) from the installed producer on every call.

    Cross-check its rows against the committed table. The table alone cannot
    establish completeness, even when it happens to match the registered roster.
    """
    import rehearse
    directory = Path(__file__).resolve().parents[2] / "delivery-views/scripts"
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    import program
    root = writer.model.store().parent.resolve().parent
    head = writer.model.git("-C", str(root), "rev-parse", "--verify", "HEAD").decode().strip()
    plan = grant["plan"]
    text = rehearse.committed(head, Path(plan))
    entries = program.program_rows(plan, text)
    reader = getattr(program, "current_members", None)
    evidence = reader(root, plan) if reader else None
    if not isinstance(evidence, dict) or not isinstance(evidence.get("members"), list):
        return dict(complete=False, members=[], problems=["unavailable"])
    listed = {entry["key"]: entry["plan"] for entry in entries}
    valid = (len(listed) == len(entries) and listed == grant["members"]
             and (root / plan).resolve() == root / plan and (root / plan).read_bytes() == text.encode()
             and all(link and (root / link).is_file() and (root / link).resolve() == root / link
                     for link in listed.values()))
    return dict(evidence, complete=valid and evidence.get("complete") is True)


def coverage(grant):
    """Only a unique, current observation of every registered member permits a change."""
    try:
        evidence = observe(grant)
    except (OSError, ValueError, KeyError, TypeError):
        return {}, ["Membership unavailable"]
    expected = grant["members"]
    rows = evidence.get("members") if isinstance(evidence, dict) else None
    if not isinstance(rows, list):
        return {}, ["Membership unavailable"]
    by_plan = {}
    for key, plan in expected.items():
        by_plan.setdefault(plan, []).append(key)
    found = {}
    extra = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("plan"), str):
            extra += 1
            continue
        key = row.get("key")
        if key is None and row.get("stage") == "planning" and len(by_plan.get(row["plan"], [])) == 1:
            key = by_plan[row["plan"]][0]
        if not isinstance(key, str) or key not in expected:
            extra += 1
            continue
        found.setdefault(key, []).append(row)
    current = {}
    sources = {"planning": ("plan", "preview"), "running": ("record", "card"),
               "closed": ("record", "archive", "card"), "ended": ("record", "archive", "card")}
    for key, candidates in found.items():
        row = candidates[0]
        if (len(candidates) == 1 and len(by_plan[expected[key]]) == 1
                and "key" in row and row["plan"] == expected[key] and "slug" in row
                and isinstance(row.get("stage"), str) and row.get("source") in sources.get(row["stage"], ())
                and isinstance(row.get("revision"), str) and row["revision"].strip()
                and row.get("marks") == []):
            current[key] = row
    gaps = []
    if extra:
        gaps.append(f"{extra} unlisted row" + ("s" if extra != 1 else ""))
    missing = len(expected) - len(current)
    if missing:
        gaps.append(f"{missing} member" + ("s" if missing != 1 else "") + " unverified")
    if not gaps and (evidence.get("complete") is not True or evidence.get("problems") != []):
        gaps.append("Membership unverified")
    return current, gaps


def original_member(pin, row):
    """Only the member writer holds the private approval identity."""
    source = pin["source"]
    require(row["source"] == "record" and pin["delivery"] == source.get("record") == row["key"]
            and source.get("delivery") == row["slug"]
            and source["plan"] == row["plan"] and isinstance(source.get("identity"), str)
            and source["identity"], DENIED)


@contextlib.contextmanager
def locked(name):
    directory = private_root()
    directory.mkdir(mode=0o700, exist_ok=True)
    decisions.private_path(directory, directory=True)
    path = directory / (digest(name) + ".json")
    with os.fdopen(os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path, decisions.saved(path) if writer.present(path) else {"version": 0}


class Member(controls.Control):
    """Use the approved delivery writer and its original revision as the idempotency key."""

    def __init__(self, key, action, slots):
        super().__init__(key, action, slots=slots)

    def context(self, data):
        self.integration = False
        return writer.verified(data, lead=False)

    def describe(self, data, context):
        # A time extension alone does not change an approved effect. Keep
        # permission epoch, writer, roster and actions in its receipt key.
        grants = dict(data.get("programGrants", {}))
        if self.program in grants:
            grants[self.program] = dict(grants[self.program], expires=None)
        return super().describe(dict(data, programGrants=grants), context)

    @contextlib.contextmanager
    def committing(self, data, context):
        with writer.committing(data, context, lead=False):
            grant = data["programGrants"][self.program]
            require(self.action in grant["actions"] and grant["expires"] > time.time()
                    and grant.get("scope") == registration_scope(authority(self.program)))
            self.deadline = grant["expires"]
            yield

    def inspect(self, program, row, held=None):
        self.program = program
        guard = writer.locked(self.delivery) if held is None else contextlib.nullcontext(held[self.delivery])
        with guard as data:
            require(data, writer.UNAVAILABLE)
            pin = data["pin"]
            original_member(pin, row)
            grant = data.get("programGrants", {}).get(program, {})
            if (self.action not in grant.get("actions", []) or grant["expires"] <= time.time()
                    or grant.get("scope") != registration_scope(authority(program))):
                return "Excluded", "Member permission required", None
            view = self.describe(data, self.context(data))
            paused = data.get("controls", {}).get("*", {}).get("paused", False)
            if (self.action == "limit" and data.get("limit", pin["limit"]) == self.slots
                    or self.action in ("pause", "resume") and paused == (self.action == "pause")):
                return "Already set", view["current"], None
            return "Eligible", view["current"], view["revision"]

    def receipt(self, token):
        with writer.locked(self.delivery) as data:
            require(data, writer.UNAVAILABLE)
            receipt = data.get("history", {}).get(token)
            if receipt:
                require(receipt["revision"] == token and receipt["choice"] == self.action
                        and receipt["scope"] == "*" and receipt["status"] == "Confirmed")
                return True
            return False

    def apply(self, program, row, token, via, authorize):
        self.program = program
        self.original = token
        # The delivery control enters committing before calling authorize.
        receipt = self.answer(1, token, via, self.action, authorize=lambda: authorize(self.deadline))
        require(receipt["revision"] == token and receipt["choice"] == self.action)
        return receipt["status"]


class Change:
    def __init__(self, name, action, value=None):
        require(action in ACTIONS)
        if action == "default":
            require(value in writer.strategy.AXES["intelligence"])
        elif action == "limit":
            require(type(value) is int and value > 0)
        else:
            require(value is None)
        self.name, self.action, self.value = name, action, value
        self.terminal = decisions.terminal_identity()
        self.original = None

    def permission(self):
        require(self.terminal and decisions.terminal_identity() == self.terminal, DENIED)
        grant = authority(self.name)
        require(self.action in grant["actions"], DENIED)
        return grant

    def inspect(self, row, held=None):
        if row["stage"] in ("closed", "ended"):
            return "Excluded", "Delivery " + row["stage"], None
        if self.action == "default":
            return ("Already running", "Keep pinned choices", None) if row["stage"] == "running" else (
                "Eligible", "Future comparison only", None)
        if row["stage"] == "planning":
            return "Excluded", "No approved delivery yet", None
        if row["source"] != "record":
            return "Unreachable", "Use the original member writer", None
        # A newly running delivery was never part of the ordered lock set.
        # Do not acquire it out of order or inspect it without its lock.
        decisions.require(held is None or row["key"] in held, decisions.STALE)
        try:
            return Member(row["key"], self.action, self.value).inspect(self.name, row, held)
        except (OSError, ValueError):
            return "Unreachable", "Check the registered member writer", None

    def preview(self, state, held=None):
        grant = self.permission()
        expected = grant["members"]
        current, gaps = coverage(grant)
        members = []
        for key in sorted(expected):
            row = current.get(key)
            if row is None:
                status, reason, token = "Unverified", "Check membership, plan link and report age", None
            else:
                status, reason, token = self.inspect(row, held)
            members.append(dict(key=key, status=status, reason=reason, token=token, observed=row))
        selected = [m for m in members if m["status"] == "Eligible"]
        blocked = " · ".join([*gaps, UNKNOWN]) if gaps else None
        if not blocked and not selected:
            blocked = "No eligible members. Check permissions and current settings."
        if state.get("pending"):
            blocked = "Recover the accepted change before making another."
        source = dict(delivery=self.name, action=self.action, value=self.value, writer=digest(str(private_root())))
        return dict(source=source, grant=grant, members=members, blocked=blocked,
                    revision=digest([source, state["version"], grant, members]))

    def read(self, number=1):
        with locked(self.name) as (_, state):
            grant = self.permission()
            batch = state.get("last")
            if state.get("pending"):
                require(batch["source"]["action"] == self.action and batch["source"]["value"] == self.value,
                        "Recover the outstanding program request with its original action and value.")
            applied = bool(batch and (state.get("pending") or batch["revision"] == self.original))
            if applied:
                require(registration_scope(grant) == registration_scope(batch["grant"]), DENIED)
                view = batch
            else:
                view = self.preview(state)
            if self.original is None:
                self.original = view["revision"]
            action = view["source"]["action"]
            label, effect = (("Set future intelligence", "Only eligible future comparisons use this preference.")
                             if action == "default" else controls.ACTIONS[action])
            if view["source"]["value"] is not None:
                label += " to " + str(view["source"]["value"])
            members = [{k: m[k] for k in ("key", "status", "reason")} for m in view["members"]]
            count = sum(m["status"] in ("Eligible", "Confirmed", "Unknown", "Accepted", "Held") for m in members)
            current = f"{count} selected of {len(members)} listed"
            blocked = view["blocked"]
            if self.original != view["revision"]:
                blocked = "Inputs changed. Start another preview."
            return dict(source=view["source"], sourceRevision=view["revision"], revision=view["revision"],
                        number=1, title=self.name, headline="Program members", text=label + "?", effect=effect,
                        current=current, control=True, continues=[], waiting=[], subject=None, restricted=bool(blocked),
                        unavailable=blocked, receipt=view.get("receipt"), status="recorded" if applied else "open",
                        members=members, default=(state.get("default") if state.get("defaultScope") == registration_scope(grant)
                                                 else None), options=[dict(id=action, label=label)])

    @contextlib.contextmanager
    def accepting(self, view, authorize):
        # The member lock treats ValueError as a storage failure. Raise a
        # stale comparison only after all member locks have been released.
        refusal = None
        with contextlib.ExitStack() as stack:
            held = {}
            for m in view["members"]:
                if (self.action != "default" and m["observed"]["stage"] == "running"
                        and m["observed"]["source"] == "record"):
                    held[m["key"]] = stack.enter_context(writer.locked(m["key"]))
            try:
                with authorize():
                    yield held
            except decisions.Refused as error:
                refusal = error
        if refusal:
            raise refusal

    def answer(self, number, revision, via, choice, *, authorize=contextlib.nullcontext):
        with locked(self.name) as (path, state):
            view = self.preview(state)
            decisions.require(choice == self.action and self.original == revision == view["revision"]
                              and not view["blocked"], decisions.STALE)
            with self.accepting(view, authorize) as held:
                decisions.require(self.preview(state, held) == view, decisions.STALE)
                state["version"] += 1
                state["last"] = view
                state["pending"] = self.action != "default"
                if self.action == "default":
                    state["default"] = self.value
                    state["defaultScope"] = registration_scope(view["grant"])
                    state["targets"] = {m["key"]: m["observed"] for m in view["members"]
                                        if m["status"] == "Eligible"}
                view["receipt"] = dict(status="Accepted" if state["pending"] else "Confirmed",
                                       label="Program change · " + choice, reason="See each member below.",
                                       effectAt=int(time.time()*1000), by=decisions.account(), via=via,
                                       before="Preview", revision=revision)
                for member in view["members"]:
                    if member["status"] == "Eligible":
                        member["status"] = "Accepted" if state["pending"] else "Confirmed"
                decisions.persist(path, state)
            if state["pending"]:
                self.finish(path, state, authorize)

    def recover(self):
        with locked(self.name) as (path, state):
            grant = self.permission()
            batch = state["last"]
            require(registration_scope(grant) == registration_scope(batch["grant"]), DENIED)
            require((self.action, self.value) == (batch["source"]["action"], batch["source"]["value"]))
            self.original = batch["revision"]
            if state["pending"]:
                self.finish(path, state, contextlib.nullcontext)

    def retire(self):
        """Close only unapplied work. Re-enrollment can never replay earlier approvals."""
        with locked(self.name) as (_, state):
            grant = self.permission()
            require(state.get("pending"), "No outstanding change.")
            batch = state["last"]
            require((self.action, self.value) == (batch["source"]["action"], batch["source"]["value"]))
            # The designated writer and registered roster must be unchanged,
            # even after revocation and a fresh local enrollment.
            def registration(rule):
                return {k: v for k, v in rule.items() if k not in ("owner", "expires")}
            require(registration(grant) == registration(batch["grant"])
                    and batch["source"]["writer"] == digest(str(private_root())), DENIED)
            version = digest(state)
        statuses = {item["key"]: item["status"] for item in batch["members"]}
        writer.confirm("Retire outstanding " + self.action + " requests for " + writer.label(self.name)
                       + " at " + batch["revision"] + " · " + writer.label(statuses)
                       + ". Keep confirmed effects. Unknown results need the original receipts.")
        with locked(self.name) as (path, state):
            require(digest(state) == version and self.permission() == grant, DENIED)
            batch = state["last"]
            for item in batch["members"]:
                if item["status"] == "Unknown":
                    member = Member(item["key"], self.action, self.value)
                    require(member.receipt(item["token"]),
                            "Original result unknown. Restore the original receipt before retirement.")
                    item.update(status="Confirmed", reason="Original receipt verified")
                elif item["status"] in ("Accepted", "Held"):
                    item.update(status="Retired", reason="No effect requested again")
            require(self.permission() == grant, DENIED)
            batch["receipt"].update(status="Partial" if any(m["status"] == "Retired" for m in batch["members"])
                                    else "Confirmed", retiredAt=int(time.time()*1000), retiredBy=decisions.account())
            state.setdefault("retired", {})[batch["revision"]] = batch
            state.update(pending=False, version=state["version"] + 1)
            decisions.persist(path, state)
            return {item["key"]: item["status"] for item in batch["members"]}

    def finish(self, path, state, authorize):
        batch = state["last"]
        for item in batch["members"]:
            if item["status"] not in ("Accepted", "Held", "Unknown"):
                continue
            key, token = item["key"], item["token"]
            member = Member(key, self.action, self.value)
            try:
                if item["status"] == "Unknown" and member.receipt(token):
                    item.update(status="Confirmed", reason="Original receipt verified")
                    decisions.persist(path, state)
                    continue
                grant = self.permission()
                current, gaps = coverage(grant)
                row = item["observed"]
                if (registration_scope(grant) != registration_scope(batch["grant"]) or gaps
                        or current.get(key) != row
                        or self.inspect(row)[2] != token):
                    if item["status"] != "Unknown":
                        item.update(status="Held", reason="Check membership, report, permission and revision")
                    decisions.persist(path, state)
                    continue
                uncertain = item["status"] == "Unknown"

                @contextlib.contextmanager
                def checked(member_deadline):
                    nonlocal uncertain
                    deadline = min(member_deadline, grant["expires"])
                    actual, changed = coverage(grant)
                    require(not changed and actual.get(key) == row)
                    require(time.time() < deadline, DENIED)
                    # A crash after the effect must never leave a retirable request.
                    item.update(status="Unknown", reason="Verify the original receipt before continuing")
                    decisions.persist(path, state)
                    # The atomic replacement and flush can outlive a grant or a
                    # membership revision. Take the tab lock only after those reads.
                    actual, changed = coverage(grant)
                    require(not changed and actual.get(key) == row)
                    require(self.permission() == grant, DENIED)
                    with authorize():
                        require(time.time() < deadline, DENIED)
                        uncertain = True
                        yield

                try:
                    status = member.apply(self.name, row, token, batch["receipt"]["via"], checked)
                except (OSError, ValueError):
                    if not uncertain:
                        item.update(status="Held", reason="Stopped before writing. Check storage, permission and revision.")
                    break
                item.update(status=status, reason="Member receipt verified")
                decisions.persist(path, state)
            except (OSError, ValueError):
                break
        state["pending"] = any(m["status"] in ("Accepted", "Held", "Unknown") for m in batch["members"])
        if not state["pending"]:
            batch["receipt"]["status"] = "Confirmed"
        decisions.persist(path, state)


LIMIT_HOLD = "Shared launches held. Verify the writer, every participant and their current permissions."
MONITOR = "Tokens and money · Monitoring only · Remaining credit unknown"


def validate_budget(limits):
    require(isinstance(limits, dict) and set(limits) == {"launches", "concurrent"}
            and all(type(value) is int and value > 0 for value in limits.values()),
            "Set positive launch and concurrent counts only. " + MONITOR)


def selected_budget(delivery, source):
    """Pin the common writer requirement before this delivery can have any operations."""
    programs = writer.model.registered_document(source["policyCommit"], ".agents/program-controls.json", "programs", {})
    selected = None
    for name, settings in programs.items():
        if "budget" not in settings or delivery not in settings["members"]:
            continue
        grant = registered(name)
        require(not selected and grant["registration"] == source["policyCommit"]
                and grant["members"][delivery] == source["plan"], LIMIT_HOLD)
        selected = dict(name=name, limits=grant["budget"])
    return selected


@contextlib.contextmanager
def launch_lock(name):
    # Member locks precede this lock. Never acquire another member lock inside it.
    # Changes to the program itself take the program lock before member locks.
    directory = private_root()
    decisions.private_path(directory, directory=True)
    path = directory / (digest(name) + ".launch-lock")
    with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


ROUTES = ["executor", "review", "retry", "consultation", "recovery", "message"]


def driver_path(name):
    return private_root() / (digest(name) + ".launches")


def driver_proof(receiver, identity):
    check = getattr(receiver, "coverage", None)
    require(callable(check), LIMIT_HOLD)
    expected = dict(identity=identity, exclusive=True, routes=ROUTES)
    try:
        import copy
        proof = check(copy.deepcopy(identity))
    except Exception as error:
        raise writer.Held(LIMIT_HOLD) from error
    require(isinstance(proof, dict) and isinstance(proof.get("driver"), str) and proof["driver"].strip()
            and digest(proof) == digest(dict(expected, driver=proof["driver"])), LIMIT_HOLD)
    return proof["driver"]


def enroll_driver(name, receiver):
    """Trusted host adapter only. A second enrollment must prove the original agreement."""
    with launch_lock(name):
        grant = authority_for_reader(name)
        path = driver_path(name)
        if writer.present(path):
            launch_usage(name, grant, receiver=receiver, repair=True)
            return
        usage = launch_usage(name, grant, receiver=receiver, initial=True)
        decisions.persist(path, usage["record"])


def installation(pin):
    import rehearse
    return digest(rehearse.dashboard_installation(Path(pin["root"])))


def reservation_digest(item):
    return digest([item["envelope"], item["action"], item["slot"], item["reviewSlots"]])


def launch_usage(name, grant, *, receiver=None, initial=False, repair=False):
    """Read atomic approval records under the shared reservation lock.

    Only reserve can increase the amount held. An acknowledgement converts a
    reservation to spend, while a fence or completion can only free capacity.
    """
    limits = grant["budget"]
    validate_budget(limits)
    rows, gaps = coverage(grant)
    require(not gaps and "budget" in grant["actions"], LIMIT_HOLD)
    spent = unknown = messages = 0
    running = set()
    pins, reservations, fenced = {}, {}, set()
    deadline = grant["expires"]
    for key in grant["members"]:
        data = writer.approved_record(key)
        pin, row = data["pin"], rows[key]
        original_member(pin, row)
        permission = data.get("programGrants", {}).get(name, {})
        require(data["initialized"] and pin.get("budget") == dict(name=name, limits=limits)
                and row["stage"] in ("running", "closed", "ended")
                and pin["installation"] == installation(pin)
                and "budget" in permission.get("actions", [])
                and permission.get("scope") == registration_scope(grant), LIMIT_HOLD)
        pins[key] = digest(pin)
        deadline = min(deadline, permission["expires"])
        # A missing session is never completion. A live session must refer
        # back to the last receipt for this slot, including after a message.
        for slot, session in data["sessions"].items():
            latest = data["operations"][session["operation"]]
            require(latest["slot"] == slot and latest["status"] == "received" and "ended" not in latest
                    and latest["receipt"]["session"] == session["session"], LIMIT_HOLD)
            running.add((key, slot))
        for operation, item in data["operations"].items():
            token = digest([key, operation])
            reservations[token] = reservation_digest(item)
            status = item["status"]
            require(status in ("pending", "absent", "received", "ended")
                    and item["action"] in ("start", "message"), LIMIT_HOLD)
            if status == "absent":
                require(item["ended"]["evidence"], LIMIT_HOLD)
                if not item.get("sending"):
                    fenced.add(token)
                continue
            if status == "ended" or "ended" in item:
                require(item["ended"]["evidence"] and status in ("received", "ended"), LIMIT_HOLD)
            elif status == "received":
                session = data["sessions"].get(item["slot"])
                require(session and session["session"] == item["receipt"]["session"], LIMIT_HOLD)
            if item["action"] == "message":
                messages += int("receipt" in item)
            elif "receipt" in item:
                spent += 1
            else:
                unknown += 1
            slot = item["slot"]
            if status == "pending" or data["sessions"].get(slot, {}).get("operation") == operation:
                running.add((key, slot))
                running.update((key, other) for other in item["reviewSlots"])
    require(len(running) <= limits["concurrent"] and spent + unknown <= limits["launches"], LIMIT_HOLD)
    identity = dict(writer=grant["writerId"], program=name, pins=pins, budget=limits)
    if initial:
        require(not reservations and receiver is not None, LIMIT_HOLD)
        record = dict(identity=identity, driver=driver_proof(receiver, identity), reservations={})
    else:
        record = decisions.saved(driver_path(name))
        require(record["identity"] == identity, LIMIT_HOLD)
        if record["reservations"] != reservations:
            # Only an interrupted second write can leave an unsent reservation
            # outside the manifest. Reattach after a trusted host fence. Never
            # remove or overwrite an existing entry, even on re-enrollment.
            missing = reservations.keys() - record["reservations"].keys()
            require(repair and receiver is not None and missing and missing <= fenced
                    and record["reservations"].items() <= reservations.items(), LIMIT_HOLD)
            record = dict(record, reservations=reservations)
        if receiver is not None:
            require(driver_proof(receiver, identity) == record["driver"], LIMIT_HOLD)
    require(authority_for_reader(name) == grant and deadline > time.time(), LIMIT_HOLD)
    if repair and record != decisions.saved(driver_path(name)):
        decisions.persist(driver_path(name), record)
    allowance = limits["launches"]
    return dict(active={key for key, row in rows.items() if row["stage"] == "running"},
                deadline=deadline, record=record, spent=spent, unknown=unknown, messages=messages, running=running,
                remaining=max(0, allowance - spent - unknown),
                warnings=[n for n in (75, 90, 100) if spent * 100 >= n * allowance])


def launch_summary(name, grant):
    try:
        with launch_lock(name):
            usage = launch_usage(name, grant)
        limits = grant["budget"]
        slots = limits["concurrent"] - len(usage["running"])
        warning = max(usage["warnings"], default=None)
        hold = ""
        if usage["spent"] >= limits["launches"]:
            hold = "Launch allowance exhausted · Continue existing sessions only"
        elif not usage["remaining"]:
            hold = "New launches held · Reconcile unconfirmed starts"
        elif slots <= 0:
            hold = "All slots reserved · Confirm completion or reconcile pending starts"
        return dict(hold=hold, warning=warning, spent=usage["spent"], allowance=limits["launches"],
                    unconfirmed=usage["unknown"], remaining=usage["remaining"], free=slots,
                    slots=limits["concurrent"], messages=usage["messages"], monitor=MONITOR,
                    guidance="Driver verification required at dispatch")
    except (ValueError, OSError, KeyError, TypeError):
        return dict(hold=LIMIT_HOLD, monitor=MONITOR)


def launch_text(usage):
    lines = [usage["hold"]]
    if "spent" in usage:
        if usage["warning"]:
            lines.append(f'{usage["warning"]}% reached')
        lines.extend([f'{usage["spent"]} of {usage["allowance"]} launches spent',
                      f'{usage["unconfirmed"]} unconfirmed', f'{usage["remaining"]} launches left',
                      f'{usage["free"]} of {usage["slots"]} slots free', f'{usage["messages"]} messages',
                      usage["guidance"]])
    return " · ".join(filter(None, [*lines, usage["monitor"]]))


@contextlib.contextmanager
def admitting(data, slot, group, operation, receiver, *, message=False, sending=False):
    budget = data["pin"].get("budget")
    if not budget:
        yield
        return
    name = budget["name"]
    with launch_lock(name):
        grant = authority_for_reader(name)
        require(callable(receiver), LIMIT_HOLD)
        usage = launch_usage(name, grant, receiver=receiver)
        key = data["pin"]["delivery"]
        require(key in usage["active"] and usage["record"]["identity"]["pins"].get(key) == digest(data["pin"]), LIMIT_HOLD)
        if not sending and not message:
            needed = {(key, other) for other in [slot, *group]}
            require(usage["remaining"], "Shared launch allowance exhausted. Continue existing sessions only."
                    if not usage["unknown"] else "All remaining launches reserved. Reconcile unconfirmed starts.")
            require(len(usage["running"] | needed) <= budget["limits"]["concurrent"], writer.CAPACITY)
        yield
        if sending:
            record = usage["record"]
            require(driver_proof(receiver, record["identity"]) == record["driver"]
                    and authority_for_reader(name) == grant and usage["deadline"] > time.time(), LIMIT_HOLD)
        else:
            # No effect can be sent until both durable copies agree. A partial
            # write holds the program instead of silently restoring credit.
            record = usage["record"]
            item = data["operations"][operation]
            record["reservations"][digest([key, operation])] = reservation_digest(item)
            decisions.persist(driver_path(name), record)


def member_permission(name, delivery, actions):
    """A program registration grants no delivery authority. Confirm at the registered member separately."""
    require(re.fullmatch("[a-zA-Z0-9_-]{1,64}", name) and set(actions) <= set(MEMBER_ACTIONS))
    with writer.locked(delivery) as data:
        require(data and Path(data["pin"]["root"]) == Path.cwd(), DENIED)
        revision = digest(data)
        if actions:
            program = authority_for_reader(name)
            if "budget" in actions:
                require(data["pin"].get("budget") == dict(name=name, limits=program["budget"])
                        and "inspect" in actions, LIMIT_HOLD)
            require(program["members"].get(delivery) == data["pin"]["source"]["plan"]
                    and set(actions) <= set(program["actions"]), DENIED)
    writer.confirm(f"{writer.label(delivery)} · {writer.label(name)} · "
                   + ("Permit for five minutes · " + ", ".join(actions) if actions else "Withdraw member permission"))
    with writer.locked(delivery) as data, launch_lock(name):
        require(digest(data) == revision)
        grants = data.get("programGrants", {})
        if actions:
            require(authority_for_reader(name) == program, DENIED)
            previous = grants.get(name, {})
            scope = registration_scope(program)
            epoch = previous.get("epoch") if (previous.get("scope") == scope
                                              and previous.get("actions") == actions) else None
            grant = dict(actions=actions, expires=time.time() + 300, scope=scope, epoch=epoch or secrets.token_hex(16))
        accounting = False
        if set(actions) == {"inspect", "budget"}:
            import rehearse
            directory = Path(data["pin"]["directory"])
            with decisions.state.file_lock(directory / decisions.state.STATE_LOCK, shared=True):
                accounting = bool(rehearse.flow.latest_close(decisions.state.read_journal(directory)))
            if accounting:
                rows, gaps = coverage(program)
                require(not gaps and rows[delivery]["stage"] in ("closed", "ended"), LIMIT_HOLD)
                original_member(data["pin"], rows[delivery])
        if set(actions) == {"inspect"} or accounting:
            # A closed delivery has no more starts to approve. Read-only consent
            # still requires the originating lead and the original record.
            source = decisions.source(delivery)
            require(source["directory"] == data["pin"]["directory"])
            data.setdefault("programGrants", {})[name] = grant
            writer.save(data)
        elif actions:
            context = writer.verified(data)
            with writer.committing(data, context):
                data.setdefault("programGrants", {})[name] = grant
                writer.save(data)
        else:
            grants.pop(name, None)
            writer.save(data)


def future_default(delivery, plan):
    """Only newly rehearsed members explicitly selected when the preference was saved."""
    directory = private_root()
    if not writer.present(directory):
        return None
    registered = writer.model.registered_document(writer.model.registered_commit(),
                                                   ".agents/program-controls.json", "programs", {})
    choices = []
    for name, rule in registered.items():
        if not isinstance(rule, dict) or not isinstance(rule.get("members"), dict) or rule["members"].get(delivery) != plan:
            continue
        # The member writer may already hold its own lock. Read the atomic preference
        # snapshot without inverting the program -> member order.
        path = directory / (digest(name) + ".json")
        if writer.present(path):
            state = decisions.saved(path)
            target = state.get("targets", {}).get(delivery)
            if not isinstance(target, dict) or target.get("plan") != plan or target.get("stage") != "planning":
                continue
            try:
                grant = authority_for_reader(name)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            if "default" not in grant["actions"] or state.get("defaultScope") != registration_scope(grant):
                continue
            current, gaps = coverage(grant)
            if gaps or current.get(delivery) != target:
                continue
            choices.append(state["default"])
    require(len(choices) <= 1, "Resolve competing program defaults before approval.")
    return next(iter(choices), None)


def show(view):
    print(writer.label(view["title"]), view["text"], view["current"])
    if view["default"]:
        print("Saved future intelligence", view["default"])
    print(view["effect"])
    if view["unavailable"]:
        print(view["unavailable"])
    for item in view["members"]:
        print(writer.label(item["key"]), item["status"], writer.label(item["reason"]))
    if view["receipt"] and view["receipt"]["status"] == "Accepted":
        print("Repeat with --recover to check results or --retire-held to close unapplied requests.")


def main():
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("program")
    parser.add_argument("action", choices=(*ACTIONS, "identify", "inspect", "permit", "withdraw", "enroll", "revoke"))
    parser.add_argument("--member")
    parser.add_argument("--history")
    parser.add_argument("--allow", choices=MEMBER_ACTIONS, action="append")
    parser.add_argument("--slots", type=int)
    parser.add_argument("--intelligence", choices=writer.strategy.AXES["intelligence"])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--confirm", action="store_true")
    mode.add_argument("--recover", action="store_true")
    mode.add_argument("--retire-held", action="store_true")
    args = parser.parse_args()
    try:
        require(not args.retire_held or args.action in MEMBER_ACTIONS[:3])
        if args.action == "inspect":
            import program_desk
            require(not (args.member or args.allow or args.confirm or args.recover or args.intelligence
                         or args.slots is not None or args.history and not args.serve))
            desk = program_desk.Desk(args.program)
            with program_desk.connected(desk, args.history):
                view = desk.read()
                print(view["current"])
                print(view["effect"])
                if "launches" in view:
                    print(launch_text(view["launches"]))
                for item in view["attention"]:
                    print(writer.label(item["key"]), writer.label(item.get("subject") or ""),
                          "Blocking" if item["holding"] else "Open", "· Since", item["since"] or "unknown",
                          "·", item.get("label") or
                          f'{item["reference"]} · Notification {item["notice"]} · Question {item["number"]}')
                for party, keys in view["parties"].items():
                    print("Waiting on", writer.label(party), writer.label(keys), "· Since", view["waitSince"][party] or "unknown")
                for member in view["members"]:
                    print(writer.label(member["key"]), member["status"], member.get("reason", ""))
                    for item in member.get("lead", []):
                        print("Lead ·", item)
                return decisions.serve(desk, 1) if args.serve else 0
        require(not args.history)
        if args.action in ("identify", "enroll", "revoke"):
            require(not (args.member or args.allow or args.serve or args.confirm or args.recover
                         or args.intelligence or args.slots is not None))
            if args.action == "identify":
                print("writerId", writer_id(args.program, create=True))
            else:
                enroll(args.program, args.action == "revoke")
            return 0
        if args.action in ("permit", "withdraw"):
            require(args.member and bool(args.allow) == (args.action == "permit")
                    and not (args.serve or args.confirm or args.recover or args.intelligence or args.slots is not None))
            member_permission(args.program, args.member, args.allow or [])
            return 0
        require(not args.member and not args.allow and (args.slots is not None) == (args.action == "limit")
                and bool(args.intelligence) == (args.action == "default"))
        change = Change(args.program, args.action, args.slots if args.action == "limit" else args.intelligence)
        if args.retire_held:
            for key, status in change.retire().items():
                print(writer.label(key), status)
            return 0
        if args.recover:
            writer.confirm("Reconcile and complete outstanding members of " + writer.label(args.program)
                           + " · " + args.action + " · " + writer.label(change.value))
            change.recover()
        view = change.read()
        show(view)
        if args.serve:
            decisions.serve(change, 1)
        elif args.confirm:
            require(not view["restricted"] and not view["receipt"], UNKNOWN)
            writer.confirm("Confirm this exact selection and revision " + view["revision"])
            change.answer(1, view["revision"], "session", args.action)
            show(change.read())
        return 0
    except (writer.Held, decisions.Refused) as error:
        print(str(error), file=sys.stderr)
        return 1
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        print("Program writer unavailable. Restore the original installation and check the private registration.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
