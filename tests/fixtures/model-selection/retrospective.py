"""Build an isolated, synthetic delivery and an unreviewed study. No provider, shared store or real data."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
DAY = 86_400_000
MINUTE = 60_000
DELIVERY = "SHOP-10"


def tool():
    import importlib.util
    from unittest.mock import patch
    path = ROOT / "skills/run-delivery/scripts/retrospective.py"
    spec = importlib.util.spec_from_file_location("retrospective", path)
    reader = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", sys.path.copy()), patch.object(sys, "dont_write_bytecode", True), patch.dict(sys.modules):
        spec.loader.exec_module(reader)
    return reader


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)


def example(now, *, long_title=False):
    """Two lanes need fourteen minutes between them. Neither publication nor a review extends acceptance."""
    start = now - 28 * DAY
    def at(minute):
        return datetime.fromtimestamp((start + minute * MINUTE) / 1000, timezone.utc).isoformat().replace("+00:00", "Z")

    head = "a" * 40
    state = dict(schemaVersion="delivery-state/1", version=1, meta=dict(
        headline="Show the remaining credit at checkout", trackerParent=DELIVERY, updatedAt=at(12),
        checking=dict(now=None, next=[]), baseHead=head, releasedHead=None,
        integration=dict(base="integrate/credit", target="main", remote="origin")),
        lanes=[], queue=[], planned=[], leases=[], extensions={}, followups=[],
        finish=[dict(id="balance", text="Customers can see their remaining credit.", met=True)])
    events = []
    def add(minute, kind, task=None, **data):
        events.append(dict(id=len(events)+1, at=at(minute), kind=kind, data=data,
                           lane=f"lane-{task}" if task else None, subject=f"SHOP-{task}" if task else None))
        return events[-1]

    add(0, "record.started", base=dict(ref="main", head=head))
    for i, title in enumerate(("Balance rules", "Customer view" if not long_title else "Receipt" * 80), 1):
        state["lanes"].append(dict(id=f"lane-{i}", title=title, focus="", state="idle", waitingOn=None, since=at(10)))
        state["queue"].append(dict(order=i, subject=f"SHOP-{i}", lane=f"lane-{i}", title=title, head=head,
                                   syncedHead=None, stage="merged", checks=[], leadInputs=[], reportedRounds=0 if i == 2 else None,
                                   runId=None))
        add(0 if i == 1 else 3, "lane.assigned", i, title=title)
    add(3, "review.round", 1, round=1, startedAt=at(2), finishedAt=at(3),
        verdicts={"lens.correctness": "approve"}, findings=dict(P0=0, P1=0, P2=0, P3=0))
    add(3, "candidate.handed", 1, checks=["totals"], head=head)
    add(4, "candidate.handed", 2, checks=["ui"], head=head)
    add(5, "check.started", 1)
    add(6, "check.started", 2)
    add(6, "check.excused", 1, check="totals", tests=["existing"], repair="SHOP-80", onBase=False)
    add(7, "candidate.merged", 1, head=head)
    add(8, "question.asked", text="Include the receipt?", recommendation="Include it.",
        reason="scope-change", holding=False)
    add(10, "candidate.merged", 2, head=head)
    add(10, "finish.met", finish="balance", by="lead")["subject"] = "balance"
    close = add(10, "delivery.closed")
    state["meta"]["closing"] = dict(started=dict(entry=close["id"], at=at(10)),
                                   finished=dict(entry=close["id"], at=at(11)))
    return dict(state=state, journal=events)


def check_samples():
    """Exercise the real history projection without a checkout or operator data."""
    reader = tool()
    samples = {}
    for name in ("short", "archive", "budget", "exceptions"):
        doc = example(1_800_000_000_000)
        first, second = doc["state"]["queue"]
        entries = doc["journal"]
        if name != "short":
            entries[:] = [e for e in entries if e["kind"] != "check.excused"]
            handoff = next(e for e in entries if e["kind"] == "candidate.handed")
        if name == "exceptions":
            handoff["data"]["evidence"] = [dict(check="totals", head=first["head"], result="failed")]
            base = dict(head="c"*40, ref="main")
            entries.append(dict(entries[-1], id=90, kind="base.flaky",
                                data=dict(head=base["head"], source="fullHealth", failing=["test_retry"])))
            for number, verdict in ((91, "candidate_failed"), (92, "pre_existing")):
                entries.append(dict(handoff, id=number, kind="base.rerun.finished",
                                    data=dict(base=base, verdict=verdict, results=[])))
            entries.append(dict(handoff, id=93, kind="check.failed",
                                data=dict(check="slow", timedOut=True, log="private-log", failing=[], more=0)))
            first["checks"] = [dict(id="slow", state="timed_out", log="private-log")]
            second["checks"] = [dict(id="ui", state="passed")]
        elif name != "short":
            handoff["data"]["evidence"] = [dict(check=f"lane-{i}", head=first["head"], result="passed")
                                            for i in range(17)]
            first["checks"] = [dict(id=key, state="passed") for key in ["totals", *[f"sensor-{i}" for i in range(26)]]]
            second["checks"] = [dict(id=key, state="reused") for key in ["ui", *[f"prior-{i}" for i in range(14)]]]
        else:
            first["checks"] = [dict(id="local", state="partial"), dict(id="external", state="unavailable"),
                               dict(id="totals", state="failed", known="SHOP-80", log="private-log")]
        result = {"budget": "over-budget", "exceptions": "unreadable"}.get(name, "failed")
        entries.extend([dict(entries[-1], id=96, subject=None, kind="integration.suite", data=dict(head="b"*40, result=result)),
                        dict(entries[-1], id=97, subject=None, kind="decision.recorded", data=dict(text="Private decision"))])
        view = dict(delivery=DELIVERY, headline=doc["state"]["meta"]["headline"], sourceRevision="complete",
                    timeline=reader.history.timeline(doc), comparison=None, defaults={}, draft=None, notes=[],
                    consumption=reader.consumption([]), rework=dict(repairs=0, consultations=[]))
        samples[name] = dict(view=view, presentation=reader.history.presentation(view))
    return samples


def pilot():
    # Reproduce the published denominators and role totals, without answers, prompts or real identities.
    totals = ((10, 1, 1, 10827.5), (10, 0, 0, 3483.5),
              (10, 0, 14, 26031.5), (9, 1, 13, 23199.5),
              (12, 0, 2, 15500.5), (12, 0, 7, 17035))
    scores = []
    for i, (correct, missed, unsupported, wall) in enumerate(totals):
        for j in range(4):
            scores.append(dict(case=1 + 4 * (i//2) + j, arm=("inherited", "selected")[i%2],
                               correct=correct//4 + int(j < correct%4), missed=missed if j == 1 else 0,
                               unsupported=unsupported if not j else 0, critical=0, invalid=0,
                               confirmed=i > 1 or j > 0, elapsedMs=int(wall + (0.5 if j >= 2 else 0))))
    return scores


def cohort(now, policy):
    start = now - 28 * DAY
    group = dict(role="plan-review", risk="high", host="codex", policy=digest(policy), windowStart=start)
    study = dict(cohort=group, asOf=now, minimumPairs=2, expected=["first", "second"], outcomes=[],
                 scores=[dict(row, correct=2, missed=0, unsupported=0, confirmed=True, elapsedMs=100) for row in pilot()])
    rows = []
    for i, name in enumerate(study["expected"], 1):
        for arm in ("inherited", "selected"):
            selected = arm == "selected"
            work = dict(group, pair=name, arm=arm, status="accepted", confirmed=True, startedAt=start,
                        endedAt=start + 10 * MINUTE, defects=[], defectsThrough=now, late=0,
                        repairs=0, rounds=1, attempts=[])
            study["outcomes"].append(work)
            for pos, amount in enumerate(([7] if i == 1 else [6, 1]) if selected else [10]):
                aid = f"{len(rows)+1:032x}"
                work["attempts"].append(aid)
                model = "sample-small" if selected else "sample-careful"
                effort = "normal" if selected else "deep"
                rows.append(dict(attemptId=aid, assignmentId=aid, startedAt=start + i * MINUTE,
                                 subject="consultation" if pos else f"SHOP-{i}", story=f"SHOP-{i}", delivery=DELIVERY,
                                 role="explorer" if pos else "reviewer", stage="explore" if pos else "plan-review",
                                 **({"parent": rows[-1]["assignmentId"]} if pos else {}), conflict=False,
                                 requested=dict(policyVersion="1", policyDigest=digest(policy), posture="economy",
                                                floor="standard", preference="standard", capabilities=["read"],
                                                effort="medium", reasons=["role"]) if selected else None,
                                 selected=dict(host="codex", model=model if selected else None, effort=effort if selected else None,
                                               disposition="explicit" if selected else "inherited", bindingDigest=None, surface="session"),
                                 receipt=dict(status="completed", reported=None, observed=dict(
                                     source="host-response", model=model, effort=effort), cost=dict(
                                     value=amount, unit="USD", coverage="full"), usage=dict(
                                     value=0, unit="tokens", coverage="full"), elapsedMs=100,
                                     endedAt=start + i * MINUTE + 100)))
    return study, rows


def setup(root, *, long_title=False):
    from tests.quiet_git import quieten
    root.mkdir(mode=0o700)
    def git(*args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root, text=True).strip()

    git("init", "--quiet", "--initial-branch=main")
    quieten(root)
    policy = json.loads((Path(__file__).parent / "strategy.json").read_text())["model"]
    write(root / ".agents/model-policy.json", policy)
    write(root / ".agents/delivery-strategy.json",
          dict(version=1, defaults=dict(autonomy="guided", assurance="thorough", concurrency=3)))
    git("add", ".agents")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "Fixture", "--no-gpg-sign")
    common = root / ".git"
    write(common / "model-selection/source.json", dict(commit=git("rev-parse", "HEAD")))
    now = time.time_ns()//1_000_000
    study, rows = cohort(now, policy)
    write(common / "model-observations/v1.json", dict(schemaVersion="model-observations/1", attempts=rows))
    identity = dict(delivery=DELIVERY, story="SHOP-2", obligation="balance")
    write(common / "model-selection" / ("consult-" + digest(identity) + ".json"),
          dict(binding=dict(identity, policyDigest=digest(policy), work="retrospective"),
               repairs={"first": "a"*40, "second": "b"*40}, phase="closed", attempt=rows[-1]["attemptId"],
               outcome="advice", endedAt=rows[-1]["receipt"]["endedAt"]))
    doc = example(now, long_title=long_title)
    record = root / ".orchestration/state"
    write(record / "state.json", doc["state"])
    (record / "journal.jsonl").write_text("".join(json.dumps(e) + "\n" for e in doc["journal"]))
    write(common / "fixture/study.json", study)
    write(common / "fixture/pilot.json", pilot())
    return study, rows


if __name__ == "__main__":
    import os
    sys.path.insert(0, str(ROOT))
    if len(sys.argv) not in (2, 3) or any(k in os.environ for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        sys.exit("Choose a new disposable checkout. Pass --long for the phone case.")
    setup(Path(sys.argv[1]).resolve(), long_title="--long" in sys.argv)
    print("Synthetic only. Install in the new checkout. Review .git/fixture/study.json for SHOP-10.")
