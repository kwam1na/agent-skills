"""Offline paired evidence. Never dispatch, alter policy or write delivery records."""
import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from statistics import median
import sys


# The manifest from this immutable commit is pinned here too. An installed
# adopter needs only the four exported files, no access to the source remote.
FROZEN = "5ffc3637745a5f9684c972fb4f9db931ad817eaf"
MANIFEST = "e3747dddc088e8994a62950cf7ebb6f2a7c678a5c84023e6810a4fcf5fc90791"
ARMS = ("inherited", "selected")
QUALITY = ("correct", "missed", "unsupported", "invalid", "critical")
DIMENSIONS = ("role", "risk", "host", "policy", "windowStart")
FOLLOW_UP = 14 * 86400000


def require(condition):
    if not condition:
        raise ValueError()


def count(value):
    return type(value) is int and 0 <= value < 2**53


def known(value):
    return isinstance(value, str) and value.strip().lower() not in ("", "unknown")


def frozen(folder):
    manifest = (Path(folder) / "SHA256SUMS").read_bytes()
    require(hashlib.sha256(manifest).hexdigest() == MANIFEST)
    files = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split()
        raw = (Path(folder) / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest)
        files[name] = raw
    instruction = next(line[2:] for line in files["protocol.md"].decode().splitlines() if line.startswith("> "))
    key = {entry["id"]: entry["expected"] for entry in json.loads(files["scoring.json"])}
    return {row["id"]: dict(row, instruction=instruction, expected=key[row["id"]])
            for row in json.loads(files["cases.json"])}


def dispatch(case):
    return {field: case[field] for field in ("role", "task", "input", "instruction")}


def blind(cases, originals, path):
    """Only pre-screened answer text is scoreable. Keep the private join off stdout."""
    require(isinstance(originals, list) and originals)
    copy = []
    links = {}
    seen = set()
    markers = set()
    for entry in originals:
        for field in ("selfReport", "launch", "armLabel"):
            value = entry.get(field)
            if value is not None:
                require(known(value))
                markers.add(value.casefold())
    for entry in originals:
        case, arm, answer = entry["case"], entry["arm"], entry["answer"]
        require(count(case) and case in cases and arm in ARMS and (case, arm) not in seen)
        seen.add((case, arm))
        require(known(answer) and not re.search(r"\b(inherited|selected)\b", answer, re.I))
        require(not any(marker in answer.casefold() for marker in markers))
        code = secrets.token_hex(16)
        links[code] = dict(case=case, arm=arm)
        copy.append(dict(code=code, **dispatch(cases[case]), expected=cases[case]["expected"], answer=answer))
    require(all((case, arm) in seen for case, _ in seen for arm in ARMS))
    secrets.SystemRandom().shuffle(copy)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump(links, stream, indent=2)
        stream.write("\n")
    return copy


def quality(cases, scores):
    """Compare each case before pooling. Gains elsewhere cannot erase a missed obligation."""
    index = {}
    require(isinstance(scores, list))
    for row in scores:
        key = row["case"], row["arm"]
        require(count(key[0]) and key[0] in cases and key[1] in ARMS and key not in index)
        index[key] = row
    roles = {}
    for role in sorted({case["role"] for case in cases.values()}):
        ids = [n for n, case in cases.items() if case["role"] == role]
        problems = set()
        result = dict(expected=len(ids), complete=0)
        for n in ids:
            before, after = (index.get((n, arm)) for arm in ARMS)
            if before is None or after is None:
                problems.add("missing")
                continue
            if not all(count(row.get(k)) for row in (before, after) for k in QUALITY):
                problems.add("quality-gap")
                continue
            if not all(row["correct"] or row["missed"] for row in (before, after)):
                problems.add("quality-gap")
            result["complete"] += 1
            if before["critical"] or after["critical"]:
                problems.add("critical")
            if after["correct"] < before["correct"]:
                problems.add("correct")
            problems.update(k for k in ("missed", "unsupported", "invalid") if after[k] > before[k])
        for arm in ARMS:
            rows = [index[n, arm] for n in ids if (n, arm) in index]
            counts = {k: sum(row[k] for row in rows) if rows and all(count(r.get(k)) for r in rows)
                      else None for k in QUALITY}
            times = [row["elapsedMs"] for row in rows if count(row.get("elapsedMs"))]
            confirmed = sum(row.get("confirmed") is True for row in rows)
            if confirmed < len(rows):
                problems.add("unconfirmed")
            if len(times) != len(rows):
                problems.add("timing-gap")
            result[arm] = dict(counts, observed=len(rows), confirmed=confirmed, timed=len(times),
                               medianElapsedMs=median(times) if times else None)
        roles[role] = dict(result, reasons=sorted(problems))
    return roles


def pilot(cases, scores):
    return dict(frozen=FROZEN, roles=quality(cases, scores), verdict="inconclusive",
                reasons=["pilot-only", "no-live-cohort"], savings=None, changeDefaults=False)


def costs(row, owners, reasons, gaps):
    """The independent attempt roster supplies the denominator, including missing receipts."""
    ids = row.get("attempts")
    if not isinstance(ids, list) or not ids:
        reasons.add("attempt-gap")
        gaps["attempts"] += 1
        return {}
    require(all(known(key) for key in ids))
    receipts = {}
    for receipt in row.get("receipts") or []:
        key = receipt["attemptId"]
        if key not in ids or (key in receipts and json.dumps(receipts[key], sort_keys=True)
                              != json.dumps(receipt, sort_keys=True)):
            reasons.add("conflict")
            receipts[key] = None
        else:
            receipts[key] = receipt
    meters = {}
    for key in ids:
        if owners[key] != 1:
            reasons.add("conflict")
            gaps["conflictingAttempts"] += 1
            continue
        cost = (receipts.get(key) or {}).get("cost")
        meters[key] = None
        if not isinstance(cost, dict) or cost.get("coverage") != "full":
            reasons.add("meter-gap")
            continue
        value = cost.get("value")
        if (type(value) not in (int, float) or not 0 <= value < 2**53
                or not re.fullmatch("[A-Z]{3}", cost.get("unit") or "")):
            reasons.add("meter-gap")
            continue
        meters[key] = cost
    return meters


def in_window(row, start, as_of):
    begin = row.get("startedAt")
    if not count(begin) or not start <= begin < start + FOLLOW_UP or begin > as_of:
        return False
    if row.get("status") != "accepted":
        return True
    end = row.get("endedAt")
    return count(end) and begin <= end < start + FOLLOW_UP and end <= as_of


def summarize(rows, expected, start, as_of, owners):
    reasons = set()
    tally = Counter()
    totals = Counter()
    elapsed = []
    rounds = []
    gaps = Counter()
    for row in rows:
        status = row.get("status")
        if status not in ("accepted", "abandoned", "unresolved"):
            reasons.add("status-gap")
            status = "unknown"
        tally[status] += 1
        if row.get("confirmed") is not True:
            reasons.add("unconfirmed")
            gaps["confirmed"] += 1
        for field in ("late", "repairs"):
            if count(row.get(field)):
                tally[field] += row[field]
            else:
                gaps[field] += 1
        meters = costs(row, owners, reasons, gaps)
        tally["attempts"] += len(meters)
        for meter in meters.values():
            if meter is not None:
                tally["metered"] += 1
                totals[meter["unit"]] += Fraction(str(meter["value"]))
        begin, end = row.get("startedAt"), row.get("endedAt")
        if not in_window(row, start, as_of):
            reasons.add("window")
            gaps["elapsed"] += 1
            continue
        if status != "accepted":
            reasons.add("unfinished")
            continue
        if count(row.get("rounds")):
            rounds.append(row["rounds"])
        else:
            gaps["rounds"] += 1
        elapsed.append(end - begin)
        through = row.get("defectsThrough")
        defects = row.get("defects")
        if not count(through) or not isinstance(defects, list) or not all(count(t) for t in defects):
            gaps["defects"] += 1
            continue
        if through > as_of:
            reasons.add("future-evidence")
        if min(through, as_of) < end + FOLLOW_UP:
            tally["immature"] += 1
            reasons.add("immature")
        tally["defects"] += sum(end < t <= min(end + FOLLOW_UP, through, as_of) for t in defects)
        tally["followed"] += 1
    if gaps:
        reasons.add("evidence-gap")
    report = {key: tally[key] for key in ("accepted", "abandoned", "unresolved", "unknown", "immature",
                                          "attempts", "metered", "late", "repairs", "followed")}
    for field in ("late", "repairs"):
        if not rows or gaps[field]:
            report[field] = None
    full = (tally["accepted"] == expected and tally["attempts"] == tally["metered"]
            and tally["attempts"] >= expected > 0 and not reasons.intersection({"conflict", "attempt-gap"}))
    return dict(report, missing=expected - len(rows), gaps=dict(gaps), totals=dict(totals), reasons=sorted(reasons),
                defects=tally["defects"] if tally["followed"] else None,
                medianElapsedMs=median(elapsed) if elapsed else None,
                medianRounds=median(rounds) if rounds else None,
                perAccepted={k: float(v / tally["accepted"]) for k, v in totals.items()} if full else None)


def compare(cases, study):
    """One declared cohort per comparison. Never pool roles or exchange currencies."""
    roles = quality(cases, study.get("scores", []))
    cohort, expected, as_of = study["cohort"], study["expected"], study["asOf"]
    start, role = cohort["windowStart"], cohort["role"]
    require(role in roles and count(start) and count(as_of))
    require(isinstance(expected, list) and all(known(key) for key in expected) and len(set(expected)) == len(expected))
    minimum = study["minimumPairs"]
    require(count(minimum) and minimum >= 2)
    reasons = set(roles[role]["reasons"])
    # A missing pair anywhere in the frozen set or a seeded miss is a study-wide veto.
    for report in roles.values():
        reasons.update(set(report["reasons"]) & {"missing", "critical", "quality-gap", "unconfirmed", "timing-gap"})
    if as_of < start + 2 * FOLLOW_UP:
        reasons.add("immature")
    if len(expected) < minimum:
        reasons.add("sparse")
    complete = all(known(cohort.get(k)) for k in DIMENSIONS[:-1])
    if not complete:
        reasons.add("unmatched")
    indexed = {arm: {} for arm in ARMS}
    matched = set(expected) if complete else set()
    owners = Counter()
    for row in study.get("outcomes", []):
        arm, key = row["arm"], row["pair"]
        require(arm in ARMS and key in expected and key not in indexed[arm])
        indexed[arm][key] = row
        if isinstance(row.get("attempts"), list):
            owners.update(row["attempts"])
        if (any(row.get(k) != cohort.get(k) for k in DIMENSIONS) or not count(row.get("windowStart"))
                or not in_window(row, start, as_of)):
            matched.discard(key)
    for rows in indexed.values():
        matched.intersection_update(rows)
    if len(matched) != len(expected):
        reasons.add("unmatched")
    if not expected:
        reasons.add("missing")
    arms = {arm: summarize(indexed[arm].values(), len(expected), start, as_of, owners) for arm in ARMS}
    for report in arms.values():
        reasons.update(report["reasons"])
    before, after = (arms[arm] for arm in ARMS)
    units = set(before["totals"]) | set(after["totals"])
    if len(units) != 1:
        reasons.add("currency")
    savings = None
    if not reasons - {"sparse"}:
        unit, = units
        difference = before["totals"][unit] - after["totals"][unit]
        for field in ("defects", "late", "repairs"):
            if after[field] > before[field]:
                reasons.add(field)
        if after["medianElapsedMs"] > before["medianElapsedMs"]:
            reasons.add("slower")
        if difference < 0:
            reasons.add("cost-regression")
        if difference == 0 and after["medianElapsedMs"] == before["medianElapsedMs"]:
            reasons.add("no-gain")
        if difference > 0 and not reasons - {"sparse"}:
            savings = {unit: float(difference / before["accepted"])}
    for report in arms.values():
        report["totals"] = {k: float(v) for k, v in report["totals"].items()}
    return dict(arms, role=role, matched=len(matched), unmatched=len(expected)-len(matched), reasons=sorted(reasons),
                quality=roles, savings=savings, verdict="inconclusive" if reasons else "recommend",
                changeDefaults=False)


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("dispatch", "blind", "pilot", "compare"))
    parser.add_argument("folder", type=Path, help="directory exported from " + FROZEN)
    parser.add_argument("args", nargs="*")
    args = parser.parse_args()
    try:
        cases = frozen(args.folder)
        if args.command == "dispatch":
            case, arm = args.args
            require(arm in ARMS)
            output = dispatch(cases[int(case)])
        else:
            data = json.load(sys.stdin, object_pairs_hook=unique)
            if args.command == "blind":
                path, = args.args
                output = blind(cases, data, path)
            else:
                require(not args.args)
                output = pilot(cases, data) if args.command == "pilot" else compare(cases, data)
        print(json.dumps(output, indent=2, allow_nan=False))
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError):
        parser.error("Invalid or incomplete input. Verify the frozen manifest, unique pairs and command arguments.")


if __name__ == "__main__":
    main()
