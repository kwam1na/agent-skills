"""Resolve an operator-pinned policy. No host calls, observation reads or candidate imports."""
import argparse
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
# Ordinary minimum and balanced preference. Only fresh exploration and review dispatch today.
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


def resolve(policy, live):
    validate(policy)
    if policy["mode"] != "select":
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
    rejected = []
    eligible = []
    for row in policy["hosts"].get(host, []):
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
                selected=dict(host=host, surface=surface, disposition=disposition, bindingDigest=binding, **args))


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


def trusted():
    try:
        source = read_json(store() / "source.json", "source")
    except FileNotFoundError:
        return OFF
    fields(source, "source", "commit")
    commit = source["commit"]
    require(isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}([a-f0-9]{24})?", commit)
            and git("rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit,
            "source.commit", "register an exact commit id")
    # Distinguish absent paths from inaccessible trees and non-directory ancestors.
    directory = git("ls-tree", "--full-tree", commit, "--", ".agents")
    if not directory:
        return OFF
    require(directory.startswith(b"040000 tree "), "source.commit", "use a real .agents directory")
    entry = git("ls-tree", "--full-tree", commit, "--", ".agents/model-policy.json")
    if not entry:
        return OFF
    require(entry.startswith((b"100644 blob ", b"100755 blob ")), "policy", "use a regular file")
    try:
        policy = decode(git("cat-file", "blob", commit + ":.agents/model-policy.json"))
    except ValueError as exc:
        raise ValueError(f"policy: repair the trusted JSON ({exc})") from exc
    validate(policy)
    return policy


def snapshot_path(work):
    token(work, "work")
    require(work.lower() != "source", "work", "choose a unique work id")
    return store() / (work + ".json")


def pin(work):
    policy = trusted()
    path = snapshot_path(work)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as stream:
        stream.write((json.dumps(policy, indent=2) + "\n").encode())
        stream.flush()
        try:
            os.link(stream.name, path)
        except FileExistsError as exc:
            raise ValueError("snapshot exists: resume with its original digest or explicitly replan") from exc
    return dict(policyDigest=digest(policy), mode=policy["mode"])


def resume(work, expected):
    try:
        policy = read_json(snapshot_path(work), "snapshot")
    except OSError as exc:
        raise ValueError("snapshot: restore the original file or explicitly replan") from exc
    require(digest(policy) == expected, "snapshot", "restore the original policy or explicitly replan")
    validate(policy)
    return policy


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
    args = parser.parse_args()
    try:
        if args.command == "qualify":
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
    except (OSError, ValueError, RecursionError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
