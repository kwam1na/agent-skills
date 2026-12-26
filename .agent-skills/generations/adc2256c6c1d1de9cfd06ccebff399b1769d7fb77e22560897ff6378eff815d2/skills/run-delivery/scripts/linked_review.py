"""Verify an existing product link. The original files and their canonical reduction decide the review."""

import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import model_review

policy = model_review.policy


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def run_for(state, key):
    rows = [*state.get("planned", []), *state["queue"]]
    runs = [item.get("runId") for item in rows if item["subject"] == key]
    if not any(runs):
        return None
    require(len(runs) == 1 and sum(item.get("runId") == runs[0] for item in rows) == 1,
            "the run must identify just this story")
    return runs[0]


def export(flow, c, key, run_id):
    """Use the installed product at the registered writer, including its configured store.

    The export command validates the journal, binding and retained attachments. A reference
    without an attachment is still checked below against the original bounded review file.
    """
    registration = policy.read_json(flow.registry_path(c.root, c.delivery), "registration")
    root = Path(registration["lead"])
    require(registration["key"] == c.delivery and registration["state"] == str(c.state.resolve())
            and registration["base"] == c.base_branch and root.resolve() == root
            and root in (c.main.resolve(), c.lane_checkout(c.delivery).resolve()),
            "restore the registered lead checkout")
    release = flow.release_tuple()
    installed = policy.read_json(root / flow.RECEIPT, "installation")
    require(all(installed["release"].get(k) == v for k, v in release.items())
            and installed["generation"] == c.release.resolve().name, "restore the installed release")
    require(isinstance(run_id, str) and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", run_id),
            "invalid run identifier")
    with tempfile.TemporaryDirectory(prefix="delivery-review-") as folder:
        path = Path(folder) / "run.json"
        done = flow.run([sys.executable, "-I", "-B", str(root / ".agent-skills/current"), "--root", ".",
                         "harness", "runs", "export", run_id, "--output", str(path)],
                        cwd=root, check=False, timeout=60)
        require(not done.returncode and path.is_file() and path.stat().st_size <= 16 * 1024 * 1024,
                "the product cannot verify the registered run and attachments")
        archive = policy.read_json(path, "run")
    events = archive["events"]
    require(archive["runId"] == run_id and archive["spec"] == "delivery-run-export/2"
            and events and events[0]["kind"] == "run.started"
            and sum(e["kind"] == "run.started" for e in events) == 1,
            "restore the original version-two run")
    start = events[0]["payload"]
    require(start.get("ticket") == key and start["workflow"] == {k: release[k] for k in ("profile", "releaseId")},
            "run subject or release differs from the review")
    return policy.digest([c.delivery, key, events[0], release, flow.graph_digest()]), events


def prepare(flow, c, key, meta):
    """A pending publication retains this identity across interruption and restart."""
    try:
        run_id = run_for(c.record_state(), key)
        if run_id:
            meta["runBinding"], _ = export(flow, c, key, run_id)
        if run_id or meta["round"] > 1:
            require(all(entry.get("runBinding") == meta.get("runBinding")
                        for entry in flow.read_log("prepares", key)), "the run changed after preparation")
    except (Invalid, OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as error:
        raise flow.Stop(f"linked review unavailable: {reason(error)}") from error


def reason(error):
    return str(error) if isinstance(error, Invalid) else "check the original review files and installed run reader"


def check_reports(events, rounds):
    """Require a unique, complete file reference per reviewer and reduction, in round order."""
    artifacts, reports, report_ids, seen, openings = {}, {}, set(), set(), set()
    current = None
    closed = 0
    activities = []
    for event in events:
        kind, data = event["kind"], event["payload"]
        if kind == "review.round.opened":
            number = data["round"]
            # Native restarts replace an unconsumed preparation. They never reopen a product round.
            require(current is None and number == closed + 1 and number <= len(rounds)
                    and data["roundId"] not in openings and "reopensRoundId" not in data,
                    "ambiguous, reopened or stale round opening")
            current = rounds[number - 1]
            openings.add(data["roundId"])
            binding = {k: data[k] for k in ("round", "roundId", "candidateTreeSha")}
            require(binding["candidateTreeSha"] == current["tree"]
                    and sorted(data["lenses"]) == sorted(current["verdicts"])
                    and data.get("bound") == current["bound"]
                    and data.get("grace", False) is (number == current["bound"] + 1),
                    "round candidate, bound, grace or reviewers differ")
        elif kind == "review.round.closed":
            require(current and all(data[k] == v for k, v in binding.items())
                    and data["outcome"] == current["outcome"] and data["findings"] == current["findings"],
                    "round closure differs from the reduction")
            closed += 1
            current = None
        elif kind == "artifact.referenced":
            identifier = data["artifactId"]
            require(identifier not in artifacts, "ambiguous artifact")
            artifacts[identifier] = data
        elif kind == "report.referenced":
            report_id = data["reportId"]
            require(report_id not in report_ids, "ambiguous report")
            report_ids.add(report_id)
            if data["role"] not in ("review", "reduction"):
                continue
            lens = data.get("lensId")
            require(current and all(data.get(k) == v for k, v in binding.items())
                    and (data["role"] == "review") == (lens is not None)
                    and lens in current["files"] and data["availability"] == "referenced",
                    "unavailable or mismatched reviewer or reduction")
            identifier = data.get("artifactId")
            file_key = (binding["round"], lens)
            require(identifier in artifacts and identifier not in reports and file_key not in seen,
                    "missing or ambiguous reviewer file")
            seen.add(file_key)
            artifact = artifacts[identifier]
            require(all(artifact.get(k) == data.get(k) for k in
                        (*binding, "activityId", "attemptId", "lensId"))
                    and artifact["mediaType"] == "application/json"
                    and (artifact["digest"], artifact["sizeBytes"]) == current["files"][lens],
                    "the original report binding, digest or length differs")
            reports[identifier] = data
        elif kind == "activity.observed" and "lensId" in data and "verdict" in data:
            activities.append(data)
    require(current is None and closed == len(rounds)
            and len(seen) == sum(len(row["files"]) for row in rounds), "incomplete review history")
    # Activity telemetry is optional. Where it names this same attempt it cannot contradict the report.
    for data in activities:
        for report in reports.values():
            if data["attemptId"] != report["attemptId"] or data["activityId"] != report["activityId"]:
                continue
            require(all(report.get(k) == data.get(k) for k in ("round", "roundId", "candidateTreeSha", "lensId"))
                    and data["verdict"] == ("approved" if rounds[data["round"] - 1]["verdicts"][data["lensId"]]
                                            == "approve" else "changes-requested"), "conflicting attempt verdict")


def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest(), len(raw)


def verified_files(flow, c, key, lane, head, lenses, folder, doc, binding):
    validator = flow._validator()

    def read(path):
        return validator._read_review_file(path, validator.REVIEW_SOURCE_LIMIT)

    paths = flow.round_files(folder)
    require(1 <= len(paths) <= 32 and not folder.is_symlink(), "missing or ambiguous original review folder")
    journal = [e for e in doc["journal"] if e.get("subject") == key]
    require(not any(e["kind"] == "review.recorded" for e in journal), "conflicting native and product reviews")
    records = [e for e in journal if e["kind"] == "review.round"]
    prepares = flow.read_log("prepares", key)
    starts = [e for e in journal if e["kind"] == "review.started"]
    require(len(records) == len(paths) and len(starts) == len(prepares)
            and all(e.get("runBinding") == binding for e in prepares)
            and all(e["data"]["round"] in range(1, len(paths) + 1) for e in starts),
            "missing or changed run preparation")
    prior, rounds = [], []
    latest = policy.decode(read(folder / f"round-{len(paths)}.meta.json"))
    selected = model_review.current(latest, "story", key, len(paths))
    for n, path in enumerate(paths, 1):
        meta_path = folder / f"round-{n}.meta.json"
        meta = policy.decode(read(meta_path))
        candidate, tree = meta["candidate"], meta["tree"]
        require(path.name == f"round-{n}.json" and meta["round"] == n and meta.get("runBinding") == binding
                and meta["lenses"] == lenses and re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", candidate)
                and flow.git("--no-replace-objects", "rev-parse", "--verify", candidate + "^{tree}") == tree,
                "the original candidate, tree or preparation differs")
        prepared = [e for e in prepares if e["round"] == n]
        begun = [e for e in starts if e["data"]["round"] == n]
        record = records[n - 1]
        if n > c.bound + 1:
            previous = prior[-1]["entries"][0]["binding"]["candidateRef"]
            require(any(e["kind"] == flow.GRANT_KIND and e["data"]["round"] == n
                        and e["data"]["from"] == previous and records[n - 2]["id"] < e["id"] < begun[0]["id"]
                        for e in journal), "no matching lead grant for the additional round")
        require(len(prepared) == len(begun) == 1 + len(meta.get("restarts", []))
                and all(p["candidate"] == b["data"]["head"] and p["restart"] == b["data"]["restart"]
                        for p, b in zip(prepared, begun))
                and prepared[-1]["candidate"] == candidate and begun[-1]["data"]["head"] == candidate
                and begun[-1]["data"]["lenses"] == lenses and record["lane"] == begun[-1]["lane"] == lane
                and record.get("answers") == [begun[-1]["id"]] and record["id"] > begun[-1]["id"]
                and (n == 1 or begun[0]["id"] > records[n - 2]["id"]), "stale or interrupted review round")
        results = {}
        if selected:
            matches = [row for row in [*selected["history"], selected] if row.get("consumed")
                       and row["identity"] == model_review.identity(meta)]
            require(len(matches) == 1 and prepared[-1].get("preparation") == meta["selection"]["preparation"],
                    "missing qualified review attempt")
            state = dict(selected, **matches[0])
            for lens in lenses:
                active = state["active"][lens]
                require(state["consumed"][lens] == dict(attempt=active["attempt"], digest=active["digest"])
                        and model_review.review_file(state, active).parent == folder.resolve(),
                        "review attempt does not match the original files")
                results[lens] = model_review.qualified(state, lens)
        else:
            require("selection" not in meta and "preparation" not in prepared[-1], "missing selected review state")
            results = {lens: read(flow.result_path(folder, n, c.lenses[lens][0])) for lens in lenses}
        for raw_result in results.values():
            policy.decode(flow.strip_fence(raw_result.decode()))  # also refuse duplicate fields in a source report
        raw = read(path)
        saved = policy.decode(raw)
        replay = dict(prior=prior, results=results, finishedAt=saved["finishedAt"])
        outcome = flow.reduce_outcome(c, key, n, folder, meta, meta_path, lenses, "", selected, replay=replay)
        require(policy.digest(outcome) == policy.digest(saved), "the saved round differs from its original reports")
        verdicts, counts = flow.round_counts(outcome)
        facts = record["data"]
        require(facts["round"] == n and facts["verdicts"] == verdicts and facts["findings"] == counts
                and facts["startedAt"] == outcome["startedAt"] and facts["finishedAt"] == outcome["finishedAt"]
                and facts.get("restarts", 0) == len(outcome["restarts"])
                and facts.get("refused", 0) == outcome["attempts"], "round and journal disagree")
        files = {lens: fingerprint(data) for lens, data in results.items()}
        files[None] = fingerprint(raw)
        rounds.append(dict(files=files, tree=tree, bound=c.bound, outcome=outcome["outcome"],
                           findings=counts, verdicts=verdicts))
        prior.append(outcome)
    require(latest["candidate"] == head and prior[-1]["outcome"] == "aligned"
            and all(verdict == "approve" for verdict in rounds[-1]["verdicts"].values()),
            "the original review does not approve the current head")
    return rounds


def verify(flow, c, key, lane, head, lenses, folder, doc):
    try:
        run_id = run_for(doc["state"], key)
        if not run_id:
            require(not any("runBinding" in row for row in flow.read_log("prepares", key)),
                    "the original run binding is missing")
            return False
        binding, events = export(flow, c, key, run_id)
        rounds = verified_files(flow, c, key, lane, head, lenses, folder, doc, binding)
        check_reports(events, rounds)
        return run_id
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError,
            subprocess.TimeoutExpired, flow._validator().StateError) as error:
        raise flow.Stop(f"linked review refused: {reason(error)}") from error
