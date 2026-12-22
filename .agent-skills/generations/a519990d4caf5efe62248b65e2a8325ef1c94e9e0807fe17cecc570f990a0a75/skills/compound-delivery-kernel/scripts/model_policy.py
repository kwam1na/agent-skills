"""Resolve an operator-pinned policy. No host calls, observation reads or candidate imports."""
import argparse
from contextlib import closing
import sqlite3
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


CLASSES = ("fast", "standard", "advanced", "frontier")
EFFORTS = ("low", "medium", "high")
CAPABILITIES = ("vision", "tools", "reasoning", "write", "read")
HOSTS = ("codex", "claude-code")
SURFACES = ("session", "subagent")
# Ordinary minimum and balanced preference.
ROLES = {
    **dict.fromkeys(("explorer", "classification", "evidence"), ("fast", "fast")),
    **dict.fromkeys(("executor", "tests", "repair", "learner"), ("standard", "standard")),
    **dict.fromkeys(("reviewer", "specialist", "diagnostician", "integration", "adjudication"),
                    ("advanced", "advanced")),
    **dict.fromkeys(("adversarial", "lead", "planner", "decomposition", "disputed"),
                    ("advanced", "frontier")),
}


def require(ok, field, remedy):
    if not ok:
        raise ValueError(f"{field}: {remedy}")


KNOWN_KEYS = {"roles", "hosts", "available", "inherited", *HOSTS, *ROLES}


def decode(raw):
    class Pairs(list):
        pass

    def unique(value, path):
        if isinstance(value, Pairs):
            result = {}
            for index, (name, item) in enumerate(value):
                require(name not in result, path, f"remove duplicate key at position {index + 1}")
                result[name] = unique(item, path + "." + name if name in KNOWN_KEYS else path)
            return result
        if isinstance(value, list):
            return [unique(item, f"{path}[{index}]") for index, item in enumerate(value)]
        return value

    return unique(json.loads(raw, object_pairs_hook=Pairs), "document")


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fields(data, path, required, optional=""):
    require(isinstance(data, dict), path, "supply an object")
    for key in required.split():
        require(key in data, f"{path}.{key}", "supply this field")
    for index, key in enumerate(data):
        require(key in required.split() + optional.split(), path, f"remove unknown field at position {index + 1}")


def enum(value, options, path):
    require(isinstance(value, str) and value in options, path, "choose " + ", ".join(options))
    return value


def items(values, path, options):
    require(isinstance(values, list), path, "supply a list")
    for value in values:
        enum(value, options, path)
    require(len(values) == len(set(values)), path, "remove duplicates")
    return values


def token(value, path):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}", value),
            path, "supply a short identifier")


def options(data, path, flags):
    for key in flags.split():
        require(type(data.get(key, False)) is bool, f"{path}.{key}", "use true or false")
    enum(data.get("effort", "high"), EFFORTS, path + ".effort")
    items(data.get("required", []), path + ".required", CAPABILITIES)


def pair(data, path):
    token(data["model"], path + ".model")
    if "effort" in data:
        token(data["effort"], path + ".effort")
    return data["model"], data.get("effort")


def validate(policy):
    fields(policy, "policy", "version mode", "roles hosts posture allowLower requireConfirmed")
    require(type(policy["version"]) is int and policy["version"] == 1, "version", "use 1")
    mode = enum(policy["mode"], ("off", "observe", "select"), "mode")
    if mode == "off":
        return
    for flag in ("allowLower", "requireConfirmed"):
        require(type(policy.get(flag, False)) is bool, flag, "use true or false")
    enum(policy.get("posture", "balanced"), ("balanced", "quality", "economy"), "posture")
    roles = policy.get("roles", {})
    fields(roles, "roles", "", " ".join(ROLES))
    for role, rule in roles.items():
        path = "roles." + role
        fields(rule, path, "", "minimum effort exact required")
        options(rule, path, "exact")
        floor = ROLES[role][0]
        enum(rule.get("minimum", floor), CLASSES[CLASSES.index(floor):], path + ".minimum")

    hosts = policy.get("hosts", {})
    fields(hosts, "hosts", "", " ".join(HOSTS))
    require(mode != "select" or hosts, "hosts", "supply approved bindings")
    for host, rows in hosts.items():
        require(isinstance(rows, list) and rows, "hosts." + host, "supply an ordered nonempty list")
        seen = set()
        for index, row in enumerate(rows):
            path = f"hosts.{host}[{index}]"
            fields(row, path, "model class portable capabilities surfaces", "effort defaultEffort")
            model, effort = pair(row, path)
            if "defaultEffort" in row:
                require(effort is None, path, "omit effort when mapping the default")
                token(row["defaultEffort"], path + ".defaultEffort")
            if effort is None and "defaultEffort" not in row:
                require(row["portable"] == "unknown", path + ".defaultEffort",
                        "map the native default or use unknown portable effort")
            enum(row["class"], CLASSES, path + ".class")
            enum(row["portable"], EFFORTS + ("unknown",), path + ".portable")
            items(row["capabilities"], path + ".capabilities", CAPABILITIES)
            require(items(row["surfaces"], path + ".surfaces", SURFACES), path + ".surfaces",
                    "supply a launch surface")
            for surface in row["surfaces"]:
                # Both the omitted argument and its known native meaning must be unambiguous.
                for native in {effort, row.get("defaultEffort", effort)}:
                    key = surface, model, native
                    require(key not in seen, path, "remove ambiguous pairing")
                    seen.add(key)


def validate_launch(live):
    fields(live, "launch", "role host surface fresh modelControl effortControl capabilities available",
           "floor ceiling effort exact required pin optional inherited resume exclude")
    enum(live["role"], ROLES, "role")
    enum(live["host"], HOSTS, "host")
    enum(live["surface"], SURFACES, "surface")
    options(live, "launch", "fresh modelControl effortControl exact optional")
    enum(live.get("floor", "fast"), CLASSES, "floor")
    enum(live.get("ceiling", "frontier"), CLASSES, "ceiling")
    items(live["capabilities"], "capabilities", CAPABILITIES)
    if "pin" in live:
        token(live["pin"], "pin")
    for key in ("resume", "exclude"):
        if key in live:
            require(isinstance(live[key], str) and re.fullmatch("[a-f0-9]{64}", live[key]),
                    key, "supply the binding digest")
    if "inherited" in live:
        fields(live["inherited"], "inherited", "model effort")
        pair(live["inherited"], "inherited")
    require(isinstance(live["available"], list), "available", "list only live permitted pairings")
    available = set()
    for entry in live["available"]:
        fields(entry, "available", "model", "effort")
        available.add(pair(entry, "available"))
    return available


def resolve(policy, live, *, advisory=False):
    validate(policy)
    if policy["mode"] != "select" and not (advisory and policy["mode"] == "observe"):
        return dict(status="inherited", mode=policy["mode"], arguments={})
    available = validate_launch(live)
    host, surface, role = live["host"], live["surface"], live["role"]
    rule = policy.get("roles", {}).get(role, {})
    minimum, preference = ROLES[role]
    floor = max(CLASSES.index(rule.get("minimum", minimum)), CLASSES.index(live.get("floor", "fast")))
    ceiling = CLASSES.index(live.get("ceiling", "frontier"))
    role_effort = rule.get("effort", EFFORTS[min(2, CLASSES.index(preference))])
    effort = live.get("effort", role_effort)
    required = sorted({"read", *rule.get("required", []), *live.get("required", [])})
    posture = policy.get("posture", "balanced")
    target = {"economy": floor, "quality": len(CLASSES)-1,
              "balanced": max(floor, CLASSES.index(preference))}[posture]
    requested = dict(policyVersion="1", policyDigest=digest(policy), posture=posture,
                     floor=CLASSES[floor], preference=CLASSES[target], capabilities=required,
                     effort=effort, reasons=["role"] + (["verification"] if "resume" in live else []))
    if requested["floor"] != minimum:
        requested["roleFloor"] = minimum
    rejected = []
    eligible = []
    for row in policy.get("hosts", {}).get(host, []):
        binding = digest([host, surface, row])
        model, native = pair(row, "binding")
        tier = CLASSES.index(row["class"])
        inherited = "resume" in live or not live["modelControl"]
        expected = dict(model=model, effort=row.get("defaultEffort", native))
        if surface not in row["surfaces"] or not live["fresh"]:
            rejected.append("surface-or-isolation")
        elif live.get("pin", model) != model:
            rejected.append("operator-pin")
        elif (model, native) not in available or binding == live.get("exclude"):
            rejected.append("unavailable-or-refused")
        elif not set(required) <= set(row["capabilities"]).intersection(live["capabilities"]):
            rejected.append("capabilities")
        elif not floor <= tier <= ceiling:
            rejected.append("class-limit")
        elif inherited and (expected != live.get("inherited") or live.get("resume", binding) != binding):
            rejected.append("unconfirmed-inheritance")
        elif not inherited and native is not None and not live["effortControl"]:
            rejected.append("effort-control")
        elif ((live.get("exact") and row["portable"] != effort) or
              (rule.get("exact") and row["portable"] != role_effort)):
            rejected.append("exact-effort")
        elif tier < target and posture != "quality" and not policy.get("allowLower"):
            rejected.append("substitution-denied")
        else:
            rank = (tier < target, abs(tier-target), row["portable"] != effort, row["portable"] == "unknown")
            eligible.append((rank, row, binding, inherited, expected))
            rejected.append(None)

    if not eligible:
        status = "skip" if role == "explorer" and live.get("optional") else "handoff"
        return dict(status=status, requested=requested, reason="no-eligible-binding",
                    rejected=rejected or ["unsupported-host"], selected=dict(host=host, surface=surface,
                    disposition="refused"), arguments={})

    _, row, binding, inherited, expected = min(eligible, key=lambda item: item[0])
    args = {} if inherited else {key: row[key] for key in ("model", "effort") if key in row}
    if posture == "quality":
        requested["preference"] = row["class"]
    substituted = row["class"] != requested["preference"] or row["portable"] != effort
    disposition = "inherited" if inherited else "substituted" if substituted else "explicit"
    return dict(status="selected", requested=requested, arguments=args, expected=expected,
                assessment=row["class"], portable=row["portable"], rejected=rejected,
                requireConfirmed=policy.get("requireConfirmed", False),
                selected={"host": host, "surface": surface, "disposition": disposition, "bindingDigest": binding,
                          "class": row["class"], **args})


def git(*args):
    try:
        return subprocess.check_output(["git", "--no-replace-objects", *args], stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as exc:
        raise ValueError("source.commit: restore the exact trusted commit in this clone") from exc


def store():
    directory = Path(os.fsdecode(git("rev-parse", "--git-common-dir").rstrip(b"\n"))) / "model-selection"
    try:
        require(stat.S_ISDIR(directory.lstat().st_mode), "source", "use a real private directory")
    except FileNotFoundError:
        pass
    return directory


def read_json(path, label):
    require(stat.S_ISREG(path.lstat().st_mode), label, "use a regular private file")
    try:
        return decode(path.read_bytes())
    except ValueError as exc:
        raise ValueError(f"{label}: repair the JSON ({exc})") from exc


OFF = {"version": 1, "mode": "off"}


def registered_commit():
    """Resolve the private registration once for all documents in a rehearsal."""
    try:
        source = read_json(store() / "source.json", "source")
    except FileNotFoundError:
        return None
    fields(source, "source", "commit")
    commit = source["commit"]
    require(isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}([a-f0-9]{24})?", commit)
            and git("rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit,
            "source.commit", "register an exact commit id")
    return commit


def registered_document(commit, name, label, default):
    """Read a fixed path at the registered object, ignoring the worktree and replacement objects."""
    if commit is None:
        return default
    # Distinguish absent paths from inaccessible trees and non-directory ancestors.
    directory = git("ls-tree", "--full-tree", commit, "--", ".agents")
    if not directory:
        return default
    require(directory.startswith(b"040000 tree "), "source.commit", "use a real .agents directory")
    entry = git("ls-tree", "--full-tree", commit, "--", name)
    if not entry:
        return default
    require(entry.startswith((b"100644 blob ", b"100755 blob ")), label, "use a regular file")
    try:
        return decode(git("cat-file", "blob", commit + ":" + name))
    except ValueError as exc:
        raise ValueError(f"{label}: repair the trusted JSON ({exc})") from exc


def trusted():
    policy = registered_document(registered_commit(), ".agents/model-policy.json", "policy", OFF)
    validate(policy)
    return policy


def snapshot_path(work):
    token(work, "work")
    require(work.lower() != "source", "work", "choose a unique work id")
    return store() / (work + ".json")


def pin(work, *, approved=None, scope=None):
    """Only the trusted delivery writer supplies an already validated, delivery-specific policy."""
    require((approved is None) == (scope is None), "scope", "use the approved delivery and policy together")
    policy = trusted() if approved is None else approved
    validate(policy)
    path = snapshot_path(work)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as stream:
        stream.write((json.dumps(policy, indent=2) + "\n").encode())
        stream.flush()
        try:
            os.link(stream.name, path)
        except FileExistsError as exc:
            raise ValueError("snapshot exists: resume with its original digest or explicitly replan") from exc
    if policy["mode"] != "off":
        init_requirements(path.with_suffix(".sqlite"), policy, scope=scope)
    return dict(policyDigest=digest(policy), mode=policy["mode"])


def resume(work, expected):
    try:
        policy = read_json(snapshot_path(work), "snapshot")
    except OSError as exc:
        raise ValueError("snapshot: restore the original file or explicitly replan") from exc
    require(digest(policy) == expected, "snapshot", "restore the original policy or explicitly replan")
    validate(policy)
    return policy


MATERIAL = {"data", "security", "financial"}
ADVANCED = MATERIAL | {"contract", "design", "cross-system", "weak-verification"}


def risk_floor(risks):
    if {"cross-system", "disputed-invariant"} <= risks and risks & MATERIAL:
        return "frontier"
    return "advanced" if risks & ADVANCED else "fast"


def requirement(task, prior):
    risks = set(items(task["risks"], "risks", sorted(ADVANCED | {"disputed-invariant"})))
    risks.update(prior.get("risks", []))
    required = items(task["required"], "required", CAPABILITIES)
    floor = risk_floor(risks)
    if "raiseTo" in task:
        enum(task["raiseTo"], CLASSES, "raiseTo")
        require(isinstance(task.get("reason"), str) and task["reason"].strip(), "reason", "explain the raise")
    return dict(risks=sorted(risks), floor=max(floor, prior.get("floor", "fast"), task.get("raiseTo", "fast"), key=CLASSES.index),
                required=sorted(set(required).union(prior.get("required", []))))


def snapshot_identity(work, policy, scope):
    return digest([work, policy] if scope is None else [work, policy, scope])


def init_requirements(path, policy, *, scope=None):
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE history (revision INTEGER PRIMARY KEY, snapshot TEXT, subject TEXT, "
                   "requirement TEXT, evidence TEXT)")
        db.execute("INSERT INTO history(snapshot) VALUES (?)", (snapshot_identity(path.stem, policy, scope),))


def assignment(args, payload, *, scope=None):
    policy = resume(args.work, args.digest)
    if policy["mode"] == "off":
        return resolve(policy, {})
    fields(payload, "assignment", "tasks live", "waiting")
    live, tasks = payload["live"], payload["tasks"]
    validate_launch(live)
    require(isinstance(tasks, list), "tasks", "list every assigned subject")
    if args.lane_launch:
        require(live["role"] == "executor" and "resume" not in live,
                "lane-launch", "use only for a new executor lane")
    if tasks:
        require(payload.get("waiting", False) is False, "waiting", "omit when work is assigned")
    else:
        require(args.lane_launch and payload.get("waiting") is True,
                "waiting", "use --lane-launch and waiting=true only for an unassigned lane")
    require(not args.owner_replan or (len(tasks) == 1 and args.reason and args.reason.strip()),
            "owner-replan", "name one subject and give the owner's reason")
    path = snapshot_path(args.work).with_suffix(".sqlite")
    require(stat.S_ISREG(path.lstat().st_mode), "requirements", "restore the trusted history")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expected = snapshot_identity(args.work, policy, scope)
        require(db.execute("SELECT snapshot FROM history WHERE revision=1").fetchone() == (expected,),
                "requirements", "restore the matching history")
        aggregate = dict(floor=live.get("floor", "fast"), required=live.get("required", []))
        revisions, risks, task_minima = {}, set(), set()
        for task in tasks:
            fields(task, "task", "subject risks required", "raiseTo reason")
            key = task["subject"]
            token(key, "subject")
            require(key not in revisions, "subject", "remove duplicate assignments")
            row = db.execute("SELECT revision, requirement FROM history WHERE subject=? "
                             "ORDER BY revision DESC LIMIT 1", (key,)).fetchone()
            prior = decode(row[1]) if row else {}
            if args.owner_replan:
                require(row and digest([args.work, {key: row[0]}]) == args.owner_replan, "owner-replan",
                        "use the current single-subject requirementsDigest")
                prior = {}
            current = requirement(task, prior)
            risks.update(current["risks"])
            # A stored increase survives a resume even if this request omitted raiseTo.
            if CLASSES.index(current["floor"]) > CLASSES.index(risk_floor(set(current["risks"]))):
                task_minima.add(current["floor"])
            if current != prior or args.owner_replan:
                evidence = dict(task=task, ownerReplan=args.reason if args.owner_replan else None)
                revisions[key] = db.execute("INSERT INTO history(subject, requirement, evidence) VALUES (?, ?, ?)",
                                            (key, json.dumps(current), json.dumps(evidence))).lastrowid
            else:
                revisions[key] = row[0]
            aggregate["floor"] = max(current["floor"], aggregate["floor"], key=CLASSES.index)
            aggregate["required"] = sorted(set(current["required"]).union(aggregate["required"]))

    def explain(launch):
        decision = resolve(policy, launch, advisory=True)
        requested = decision["requested"]
        if risks:
            requested["risks"] = sorted(risks)
            requested["reasons"].append("risk")
        if requested["floor"] in task_minima:
            requested["reasons"].append("task-minimum")
        return decision

    launch = dict(live, **aggregate)
    result = explain(launch)
    if result["status"] == "handoff":
        restart = dict(launch, modelControl=True, fresh=True)
        restart.pop("resume", None)
        restart.pop("inherited", None)
        recommendation = explain(restart)
        if policy["mode"] == "select":
            result.update(recommendation=recommendation, action="pause for operator restart or reassignment")
    else:
        recommendation = result
    if policy["mode"] == "observe":
        result = dict(status="inherited", mode="observe", arguments={}, recommendation=recommendation)
    return dict(result, requirementsDigest=digest([args.work, revisions]))


def disposition(decision, response):
    """Only a completed native response can qualify a selected assignment."""
    require(decision["status"] == "selected", "decision", "dispatch a selected binding first")
    fields(response, "response", "status", "model effort")
    status = enum(response["status"], ("completed", "refused", "interrupted"), "status")
    if status != "completed":
        return status
    expected = decision["expected"]
    for key in ("model", "effort"):
        if key in response:
            token(response[key], key)
            if expected[key] is not None and response[key] != expected[key]:
                return "conflict"
    if decision["requireConfirmed"] and any(expected[k] is None or k not in response for k in expected):
        return "unconfirmed"
    return "qualified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="validate the registered revision")
    commands.add_parser("explain", help="resolve current policy against launch JSON on stdin")
    commands.add_parser("pin", help="create the work snapshot").add_argument("work")
    launch = commands.add_parser("resume", help="resolve pinned work against fresh launch JSON on stdin")
    launch.add_argument("work")
    launch.add_argument("digest")
    commands.add_parser("qualify", help="compare a retained decision and final native response on stdin")
    assign = commands.add_parser("assignment", help="check work requirements before launch or continuation")
    assign.add_argument("work")
    assign.add_argument("digest")
    assign.add_argument("--lane-launch", action="store_true", help="check a new native executor lane")
    assign.add_argument("--owner-replan")
    assign.add_argument("--reason")
    args = parser.parse_args()
    try:
        if args.command == "assignment":
            result = assignment(args, decode(sys.stdin.read()))
        elif args.command == "qualify":
            evidence = decode(sys.stdin.read())
            result = dict(status=disposition(evidence["decision"], evidence["response"]))
        elif args.command == "doctor":
            policy = trusted()
            result = dict(mode=policy["mode"], policyDigest=digest(policy))
        elif args.command == "pin":
            result = pin(args.work)
        else:
            policy = trusted() if args.command == "explain" else resume(args.work, args.digest)
            result = resolve(policy, decode(sys.stdin.read()))
        print(json.dumps(result, indent=2))
    except (sqlite3.Error, OSError, ValueError, RecursionError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
