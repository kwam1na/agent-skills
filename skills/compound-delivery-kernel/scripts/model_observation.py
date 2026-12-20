"""Optional, private assignment receipts. No dispatch, review or run-event authority."""
import fcntl
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid

VERSION = "model-observations/1"
FILE = "v1.json"
MONTH = 30 * 86400 * 1000
ID = r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}"
OPAQUE = r"[0-9a-f]{32}"
DIGEST = r"[0-9a-f]{64}"
CLASSES = "fast standard advanced frontier"
HOSTS = "host-response host-metadata host-session"
USAGE = "tokens|input-tokens|output-tokens|seconds"
RISKS = "data security financial contract design cross-system weak-verification disputed-invariant"


def require(condition):
    if not condition:
        raise ValueError()


def token(value, pattern=ID):
    require(isinstance(value, str) and re.fullmatch(pattern, value))
    return value


def choice(value, options):
    require(value in options.split())
    return value


def codes(values, options):
    require(type(values) is list and len(values) <= 16)
    return [choice(value, options) for value in values]


def integer(value, limit=2**53):
    require(type(value) is int and 0 <= value < limit)
    return value


def request(data):
    if data is None:
        return None
    result = dict(policyVersion=token(data["policyVersion"]), policyDigest=token(data["policyDigest"], DIGEST),
                posture=choice(data["posture"], "balanced quality economy"),
                floor=choice(data["floor"], CLASSES), preference=choice(data["preference"], CLASSES),
                capabilities=codes(data["capabilities"], "vision tools reasoning write read"),
                effort=choice(data["effort"], "low medium high"),
                reasons=codes(data["reasons"], "role risk task-minimum complexity verification retry availability operator"))
    if "roleFloor" in data:
        result["roleFloor"] = choice(data["roleFloor"], CLASSES)
    if "risks" in data:
        result["risks"] = codes(data["risks"], RISKS)
    return result


def pairing(data):
    return {key: token(data[key]) if data.get(key) is not None else None for key in ("model", "effort")}


def assignment(data):
    selected = data["selected"]
    binding = selected.get("bindingDigest")
    result = dict(
        subject=token(data["subject"]),
        stage=choice(data["stage"], "plan execute diagnose learn review plan-review story-review integration-review delivery explore"),
        role=choice(data["role"], "lead planner executor diagnostician learner reviewer lane explorer"),
        requested=request(data.get("requested")),
        selected=dict(host=choice(selected["host"], "codex claude-code"),
                      surface=choice(selected["surface"], "existing session subagent resume"),
                      disposition=choice(selected.get("disposition", "inherited"),
                                         "inherited explicit substituted refused"),
                      bindingDigest=None if binding is None else token(binding, DIGEST),
                      **pairing(selected)))
    if "class" in selected:
        result["selected"]["class"] = choice(selected["class"], CLASSES)
    for key in ("run", "delivery", "story", "lane", "reviewSlug", "lens", "candidate"):
        if key in data:
            result[key] = token(data[key])
    for key in ("parent", "previous"):
        if key in data:
            result[key] = token(data[key], OPAQUE)
    if "round" in data:
        result["round"] = integer(data["round"], 1000000)
        require(result["round"] > 0)
    return result


def meter(data, units):
    if data is None:
        return None
    value = data["value"]
    require(type(value) in (int, float) and 0 <= value < 2**53)
    return dict(value=value, unit=token(data["unit"], units),
                coverage=choice(data["coverage"], "full partial"))


def receipt(data):
    observed = data.get("observed")
    if observed is not None:
        observed = dict(source=choice(observed["source"], HOSTS),
                        **pairing(observed))
    reported = data.get("reported")
    result = dict(status=choice(data["status"], "completed interrupted refused"),
                  observed=observed, reported=None if reported is None else pairing(reported),
                  usage=meter(data.get("usage"), USAGE), cost=meter(data.get("cost"), "[A-Z]{3}"))
    if "billing" in data:
        bill = data["billing"]
        require(result["cost"] is None)
        result["billing"] = dict(kind=choice(bill["kind"], "subscription"), source=choice(bill["source"], HOSTS + " account"))
    return result


def confirmed(row):
    """Read additions without changing either the original receipt or its confirmation time."""
    end = row["receipt"]
    if not row.get("supplements"):
        return end
    end = dict(end)
    for key, fact in row["supplements"].items():
        source, value = fact["source"], fact["value"]
        choice(source, HOSTS + " account" if key == "billing" else HOSTS)
        require(set(fact) == {"source", "value", "at"} and integer(fact["at"]) >= end["endedAt"])
        if key in ("model", "effort"):
            observed = end["observed"] or dict(source=source, model=None, effort=None)
            require(observed[key] is None)
            end["observed"] = {**observed, key: token(value)}
        else:
            require(key in ("usage", "cost", "billing") and end.get(key) is None and value is not None)
            if key == "billing":
                require(value["source"] == source)
            end[key] = value
    require(dict(receipt(end), endedAt=end["endedAt"], elapsedMs=end["elapsedMs"]) == end)
    return end


def supplement(row, result, data, now):
    """A replay can repeat any known subset. A different known fact disputes just this attempt."""
    end = confirmed(row)
    before, after = end["observed"] or {}, result["observed"] or {}
    additions = {}
    conflict = end["status"] != result["status"]
    for key in ("model", "effort", "usage", "cost", "billing"):
        old, new = (before, after) if key in ("model", "effort") else (end, result)
        value = new.get(key)
        if value is None:
            continue
        if old.get(key) is not None:
            # Two trusted reports of the same subscription can come from different sources.
            conflict |= (value["kind"] != old[key]["kind"] if key == "billing" else value != old[key])
        elif (key == "billing" and end["cost"] is not None) or (key == "cost" and "billing" in end):
            conflict = True
        else:
            source = value["source"] if key == "billing" else choice(after.get("source"), HOSTS)
            additions[key] = dict(value=value, source=source, at=now)
    if conflict or additions:
        require(data.get("assignmentId") == row["assignmentId"])
    if conflict:
        row["conflict"] = True
    elif additions and not row["conflict"]:
        require(now >= end["endedAt"])
        row.setdefault("supplements", {}).update(additions)


def evidence(rows):
    """Count known attempts, including retries. Never count a disputed receipt towards a meter."""
    valid, disputes, meters = [], [], {}
    for row in rows:
        if row["conflict"]:
            # Keep the attempt and retry visible, without either disputed pair or meter.
            disputes.append({key: value for key, value in row.items()
                             if key not in ("selected", "requested", "receipt", "supplements")})
            continue
        end = confirmed(row)
        valid.append(dict(row, receipt=end))
        for key in ("usage", "cost"):
            value = (end or {}).get(key)
            if value is not None:
                total = meters.setdefault(value["unit"], dict(total=0, measured=0, partial=0))
                total["total"] += Decimal(str(value["value"]))
                total["measured"] += 1
                total["partial"] += int(value["coverage"] == "partial")
    for meter in meters.values():
        amount = meter["total"]
        meter["total"] = int(amount) if amount == int(amount) else float(amount)
    return dict(attempts=valid, disputes=disputes, knownAttempts=len(valid) + len(disputes), meters=meters)


def validate(row):
    # Rebuild the allowlist on reads too. Never export arbitrary on-disk fields.
    require(type(row["conflict"]) is bool)
    end = row["receipt"]
    if end is not None:
        end = dict(receipt(end), endedAt=integer(end["endedAt"]), elapsedMs=integer(end["elapsedMs"]))
    expected = dict(assignment(row), assignmentId=token(row["assignmentId"], OPAQUE),
                    attemptId=token(row["attemptId"], OPAQUE), startedAt=integer(row["startedAt"]),
                    receipt=end, conflict=row["conflict"])
    if "supplements" in row:
        require(end and isinstance(row["supplements"], dict) and row["supplements"])
        confirmed(row)
        expected["supplements"] = row["supplements"]
    require(row == expected)


def apply(rows, command, data, now):
    if command == "start":
        fields = assignment(data)
        if "previous" in fields:
            previous = rows[fields["previous"]]
            for key in ("subject", "stage", "role", "parent", "run", "delivery", "story",
                        "lane", "reviewSlug", "round", "lens", "candidate"):
                require(previous.get(key) == fields.get(key))
            assignment_id = previous["assignmentId"]
        else:
            assignment_id = uuid.uuid4().hex
        ids = dict(assignmentId=assignment_id, attemptId=uuid.uuid4().hex)
        require(ids["attemptId"] not in rows)
        rows[ids["attemptId"]] = dict(fields, **ids, startedAt=now, receipt=None, conflict=False)
        return ids
    if command == "receipt":
        row = rows[token(data["attemptId"], OPAQUE)]
        for key in ("assignmentId", "subject", "role", "stage", "run", "delivery", "story", "lane", "candidate",
                    "parent", "previous", "lens", "round", "reviewSlug"):
            require(key not in data or key in row and type(data[key]) is type(row[key]) and data[key] == row[key])
        result = receipt(data)
        if row["receipt"] is None:
            row["receipt"] = dict(result, endedAt=now, elapsedMs=max(0, now - row["startedAt"]))
        else:
            supplement(row, result, data, now)
        return dict(conflict=row["conflict"])
    if command == "purge":
        matching = [key for key, row in rows.items() if row["subject"] == data]
        for key in matching:
            del rows[key]
        return dict(purged=len(matching))
    matching = [r for r in rows.values() if data is None or r["subject"] == data]
    local = evidence(matching)
    return dict(schemaVersion=VERSION, **local, expected=None,
                coverage="unknown" if matching else "no-evidence",
                conflicts=len(local["disputes"]),
                pending=sum(r["receipt"] is None for r in local["attempts"]))


def private(fd, kind):
    info = os.fstat(fd)
    require(kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    if kind is stat.S_ISREG:
        require(info.st_nlink == 1)


def read_store(directory):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, encoding="utf-8") as stream:
        private(fd, stat.S_ISREG)
        store = json.load(stream)
    require(store["schemaVersion"] == VERSION)
    rows = {}
    for row in store["attempts"]:
        validate(row)
        require(row["attemptId"] not in rows)
        rows[row["attemptId"]] = row
    return rows


def replace_store(directory, rows):
    name = uuid.uuid4().hex + ".tmp"
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(dict(schemaVersion=VERSION, attempts=list(rows.values())), stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(fd)
        os.replace(name, FILE, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        os.unlink(name, dir_fd=directory)
        raise


def record(command, data):
    require(not any(key in os.environ for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")))
    common = Path(subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        stderr=subprocess.DEVNULL, text=True, timeout=5).rstrip("\n"))
    require(common.is_absolute() and common.resolve(strict=True) == common)
    location = common / "model-observations"
    location.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(location, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        private(directory, stat.S_ISDIR)
        # The directory stays put across atomic replacements by other worktrees.
        deadline = time.monotonic() + 3
        while True:
            try:
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                require(time.monotonic() < deadline)
                time.sleep(0.01)
        rows = read_store(directory)
        now = time.time_ns() // 1000000
        writing = command in ("start", "receipt", "purge")
        if writing:
            # A killed writer may have left a full snapshot before replacement.
            # The lock excludes active writers. Only reclaim our UUID4 names.
            for name in os.listdir(directory):
                if re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}\.tmp", name):
                    os.unlink(name, dir_fd=directory)
            rows = {k: r for k, r in rows.items()
                    if r["receipt"] is None or r["receipt"]["endedAt"] > now - MONTH}
        result = apply(rows, command, data, now)
        if writing:
            replace_store(directory, rows)
        return result
    finally:
        os.close(directory)


def main(command, *args):
    choice(command, "start receipt list inspect export purge")
    if command in ("start", "receipt"):
        require(not args)
        raw = sys.stdin.buffer.read(16385)
        require(len(raw) <= 16384)
        data = json.loads(raw)
    elif command == "list" and not args:
        data = None
    else:
        require(len(args) == 1)
        data = token(args[0])
    print(json.dumps(record(command, data), indent=2))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError,
            RecursionError, RuntimeError):
        sys.exit("Model observation unavailable. Check input and private Git storage.")
