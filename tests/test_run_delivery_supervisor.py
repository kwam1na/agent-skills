"""The delivery's supervisor: `lead-run`, which does every mechanical lead duty pass after pass.

Each case builds a throwaway repository with a local bare remote, a binding whose queue really merges (git only),
and a fake forge whose pull requests open as drafts. The process cases start the real supervisor and stop every
process they start; the pass cases run `lead-run --once`, one pass at a time, so what each pass does is exact.
"""

from __future__ import annotations

import datetime
import errno
import fcntl
import html
import io
import importlib.util
import inspect
import json
import os
import platform
import re
import shlex
import shutil
import signal
import socket
import contextlib
import copy
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from tests.test_run_delivery import (PATTERN, POSIX_ONLY, Fixture, add_story, commit, doctor_binding, installed_release,
                                     node_environment, plan_delivery, setup_delivery, sh, stop_supervisors,
                                     write_results)
from tests.test_run_delivery import stop_and_reap  # a process the case started: stopped, then waited for
from tests.test_run_delivery import lock_record  # (whether a process holds a lock, what it records)
from tests.test_run_delivery import CACHED_MAIN, kept_fixture, nothing_was_hard, watch_case
from tests.test_run_delivery import case_machine, machine, set_capacity  # the case's own machine ledger
from tests.test_run_delivery import ROOT, fresh_tool
from tests import test_collab_partitions as partitions
from tests import test_collab_colead_runtime as colead_runtime
from tests.quiet_git import quieten
from tests.test_run_delivery_tracker import FileBackend, JiraBackend

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "orchestrate-work" / "scripts"))
import delivery_state  # noqa: E402


def older_shape_refused(case: unittest.TestCase, *entries: dict) -> None:
    """Each entry, a sentence alone or an entry without facts, is refused at the journal as the older shape."""
    errors = delivery_state.journal_errors(list(entries))
    case.assertEqual(len(errors), len(entries), errors)
    case.assertTrue(all("in the older journal shape" in error for error in errors), errors)

# Each class that starts supervisors marks itself run_quietly, so its cases run one at a time and beside other quiet
# units only: each keeps to its own fixture folder and stops what it started by the pid it recorded, but its waits on
# real processes are bounded. The two that stage a 0.2 s race, and the one that binds a recorded port, mark themselves
# run_serially and run alone on the machine.

FORGE = r'''
import argparse, json, os, subprocess, sys
state = os.environ["FAKE_FORGE_STATE"]
prs = json.load(open(state)) if os.path.exists(state) else {}
p = argparse.ArgumentParser(); sub = p.add_subparsers(dest="c")
a = sub.add_parser("find"); a.add_argument("--source")
a = sub.add_parser("open"); a.add_argument("--source"); a.add_argument("--destination"); a.add_argument("--title"); a.add_argument("--body-file")
a = sub.add_parser("get"); a.add_argument("--url")
a = sub.add_parser("ready"); a.add_argument("--url")
args = p.parse_args()
def head(branch):
    line = subprocess.run(["git", "ls-remote", "origin", "refs/heads/" + branch], capture_output=True, text=True).stdout
    return line.split("\t")[0][:12]
if args.c == "find":
    url = next((u for u, pr in prs.items() if pr["source"] == args.source and pr["state"] == "open"), None)
    print(json.dumps({"url": url} if url else {}))
elif args.c == "open":
    url = "https://forge.test/pr/%d" % (len(prs) + 1)
    prs[url] = {"source": args.source, "destination": args.destination, "state": "open", "draft": True, "title": args.title}
    json.dump(prs, open(state, "w")); print(json.dumps({"url": url}))
elif args.c == "ready":
    if os.environ.get("FAKE_FORGE_READY") == "refuse":
        sys.exit("ready refused: the token may not edit pull requests")
    if os.environ.get("FAKE_FORGE_READY", "").startswith("transient"):
        # "transient" fails every time; "transient:N" the first N times, counted beside the state.
        counted = state + ".readies"
        failed = int(open(counted).read()) if os.path.exists(counted) else 0
        limit = os.environ["FAKE_FORGE_READY"].partition(":")[2]
        if not limit or failed < int(limit):
            open(counted, "w").write(str(failed + 1))
            sys.stderr.write("forge: 503 Service Unavailable\n")
            sys.exit(75)
    prs[args.url]["draft"] = False
    json.dump(prs, open(state, "w")); print(json.dumps({"url": args.url, "draft": False}))
else:
    pr = prs.get(args.url)
    if not pr:
        sys.exit("no such PR " + args.url)
    print(json.dumps({**pr, "url": args.url, "head": head(pr["source"])}))
'''

CANDIDATE = r'''
import json, subprocess, sys
branch = "feature/" + sys.argv[1]
tip = subprocess.run(["git", "ls-remote", "--heads", "origin", "refs/heads/" + branch],
                     capture_output=True, text=True, check=True).stdout.split()
if not tip:
    sys.exit(3)
print(json.dumps({"branch": branch, "head": tip[0]}))
'''

# The merge step refuses a draft, as some adopters' do; otherwise the checked head lands on the base.
MERGE = r'''
import json, os, subprocess, sys
base, branch, expected, base_head = sys.argv[1:5]
state = os.environ["FAKE_FORGE_STATE"]
prs = json.load(open(state))
pr = next((p for p in prs.values() if p["source"] == branch and p["state"] == "open"), None)
if pr is None or pr.get("draft", True):
    sys.exit("merge refused: " + branch + "'s pull request is a draft")
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
tip = git("ls-remote", "--heads", "origin", "refs/heads/" + branch).split()
if not tip or tip[0] != expected:
    sys.exit(branch + " moved after its check")
git("fetch", "--quiet", "origin", "+refs/heads/" + branch + ":refs/merge-queue/candidate")
tree = git("rev-parse", expected + "^{tree}")
# A squash, as this repository's own binding merges: the base gains the tree, and no commit of the branch.
parents = ["-p", base_head] + ([] if os.environ.get("FAKE_MERGE_SQUASH") else ["-p", expected])
commit = git("commit-tree", tree, *parents, "-m", "Merge " + branch)
git("push", "--quiet", "--force-with-lease=refs/heads/" + base + ":" + base_head, "origin", commit + ":refs/heads/" + base)
pr["state"] = "merged"
json.dump(prs, open(state, "w"))
'''

# The check every candidate runs records the signal dispositions it started with, and where it ran.
CHECK = r'''
import json, os, signal, time
time.sleep(float(os.environ.get("FX_CHECK_SECONDS", "0")))
out = os.environ.get("FX_SIGNALS")
if out:
    ignored = [name for name in ("SIGINT", "SIGHUP", "SIGQUIT") if signal.getsignal(getattr(signal, name)) == signal.SIG_IGN]
    with open(out, "a") as log:
        log.write(json.dumps({"cwd": os.getcwd(), "ignored": ignored}) + "\n")
'''

FULL_HEALTH = r'''
import os, pathlib, sys, time
verdict = pathlib.Path(os.environ["FX_HEALTH"])
with open(str(verdict) + ".runs", "a") as runs:
    runs.write("run\n")
# The machine claim the run's argv sees, so a case can tell it is the run's own.
with open(str(verdict) + ".claims", "a") as claims:
    claims.write(os.environ.get("AGENT_SKILLS_MACHINE_CLAIM", "") + "\n")
said = verdict.read_text().strip() if verdict.exists() else ""
if said == "slow":
    time.sleep(float(os.environ.get("FX_HEALTH_SECONDS", "30")))
if said == "gated":
    # Held open until the test writes the release file beside the verdict; a gate never opened fails the run.
    bound = float(os.environ.get("FX_GATE_SECONDS", "300"))
    release, deadline = pathlib.Path(str(verdict) + ".release"), time.monotonic() + bound
    while not release.exists():
        if time.monotonic() >= deadline:
            print(f"fullHealth: the gate was never opened within {bound:g}s")
            sys.exit(1)
        time.sleep(0.1)
if said == "lane-done":
    # The lane's last word lands while the pass waits on fullHealth: after its cleanup, before it reads the close.
    import subprocess
    subprocess.run([sys.executable, "-B", os.environ["FX_STATE_TOOL"], "--dir", os.environ["FX_RECORD"], "focus",
                    "--lane", "lane-1", "--text", "done", "--state", "done"], check=True, capture_output=True)
if said == "fail-moving":
    # The queue lands a commit while the run fails: the base moves on the remote and in the lead's checkout.
    import subprocess
    main = os.environ["FX_MAIN"]
    git = lambda *args: subprocess.run(["git", "-C", main, *args], check=True, capture_output=True, text=True).stdout.strip()
    landed = git("commit-tree", "origin/feature/FX-1^{tree}", "-p", "origin/feature/FX-1", "-m", "landed meanwhile")
    git("push", "-q", "origin", f"{landed}:refs/heads/feature/FX-1")
    git("fetch", "-q", "origin")
    said = "fail"
if said == "fail":
    print("fullHealth: test_parser failed")
if said == "flaky":
    # A failure the binding's fullHealthRerun names, which the rerun decides.
    print("FAIL: tests.fx.T.test_flaky")
if said == "defer":
    # The runner's own deferral: a slot it waited on and gave up, with the holder's label.
    print("deferred: a slot waited on behind lane-9's suite")
    sys.exit(75)
sys.exit(1 if said in ("fail", "flaky") else 0)
'''

# Runs run_delivery.py's command line with the lead's patch of a row's pending landing right after accept_named: the
# moment between a re-queue's acceptance and accept_story's read of the row it left. argv: tool, state tool, record, args.
PENDING_AFTER_ACCEPT = r'''
import importlib.util, json, subprocess, sys
from pathlib import Path
tool, state_tool, record, *argv = sys.argv[1:]
sys.path.insert(0, str(Path(tool).parent))
spec = importlib.util.spec_from_file_location("run_delivery", tool)
rd = importlib.util.module_from_spec(spec)
sys.modules["run_delivery"] = rd
spec.loader.exec_module(rd)
accept_named = rd.accept_named


def accepted_then_pending(c, args):
    accept_named(c, args)
    print("accepted for the wrapper", flush=True)
    version = rd.load_state()["state"]["version"]
    subprocess.run([sys.executable, "-B", state_tool, "--dir", record, "patch", "--writer", "lead", "--version",
                    str(version), "--element", f"queue[subject={args.requeue}]", "--set", json.dumps({"/pending": True})],
                   check=True, capture_output=True)


rd.accept_named = accepted_then_pending
rd.main(argv)
'''

# Holds a lock as a supervisor would, recording what it is given.
HOLDER = r'''
import fcntl, sys, time
lock = open(sys.argv[1], "a+")
fcntl.flock(lock, fcntl.LOCK_EX)
lock.truncate(0)
lock.write(sys.argv[2])
lock.flush()
print("holding", flush=True)
time.sleep(120)
'''

SNAPSHOT = r'''
import datetime, json
print(json.dumps({"takenAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "source": "forge", "items": []}))
'''


def supervised(fx: Fixture, *, grant_ready: bool = True, merge_needs_ready: bool = True) -> Path:
    """The fixture delivery, with a binding whose queue merges for real and a merge step that refuses drafts."""
    path = setup_delivery(fx)
    m = fx.main
    tools = {"fake_forge.py": FORGE, "candidate.py": CANDIDATE, "merge.py": MERGE, "check.py": CHECK,
             "full_health.py": FULL_HEALTH, "snapshot.py": SNAPSHOT, "rerun.py": RERUN}
    for name, text in tools.items():
        (m / "tools" / name).write_text(text)
    py = lambda name: [sys.executable, "-B", f"tools/{name}"]
    binding = doctor_binding()
    binding.update(candidate=[*py("candidate.py"), "{candidate}"], merge=[*py("merge.py"), "{base}", "{branch}",
                   "{expectedHead}", "{baseHead}"], fullHealth=py("full_health.py"))
    binding["fallback"] = [{"id": "check", "argv": py("check.py"), "cwd": ".", "reasons": ["every candidate"],
                            "prerequisites": []}]
    # The check reads these from the queue's environment, which a check gets only for the names inherit lists.
    binding["inherit"] = ["FX_SIGNALS", "FX_CHECK_SECONDS"]
    binding["state"] = {"directory": ".orchestration/state", "publishers": [], "renderers": [],
                        "forgeSnapshot": {"argv": py("snapshot.py")}, "refreshSeconds": 0}
    (m / ".agents/orchestration.json").write_text(json.dumps(binding, indent=2))
    conf_path = m / ".agents/run-delivery.json"
    conf = json.loads(conf_path.read_text())
    for name in ("inApp", "gates"):
        conf.pop(name, None)
    conf["forge"] = {**conf["forge"], **({"mergeNeedsReady": True} if merge_needs_ready else {})}
    conf["supervisor"] = {"passSeconds": 1}
    conf["cleanup"] = {"archive": str(fx.tmp / "archive/{delivery}")}
    conf_path.write_text(json.dumps(conf, indent=2))
    d = json.loads(path.read_text())
    d["stories"]["FX-3"].pop("inApp", None)
    if grant_ready:
        d["authority"]["readyPullRequests"] = True
    path.write_text(json.dumps(d, indent=2))
    (m / ".gitignore").write_text(".orchestration/\nout/\nlanes/\n")
    commit(m, "FX-1: a binding whose queue merges")
    sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
    fx.env.update(FX_SIGNALS=str(fx.tmp / "signals.jsonl"), FX_HEALTH=str(fx.tmp / "health"),
                  FX_RERUN_RUNS=str(fx.tmp / "reruns.jsonl"))
    return path


def running(fx: Fixture) -> dict[str, str]:
    """The fixture's environment with the supervisor allowed to start."""
    return {key: value for key, value in fx.env.items() if key != "RUN_DELIVERY_SUPERVISOR"}


def hand_off(fx: Fixture, key: str, lane: str, assign: bool = True, deferred: bool = False,
             files: dict | None = None, checks: str | None = None, before=None, lenses: tuple = (),
             prepared=None):
    """A lane's whole flow for one story: its change (and any `files` beside it), its gate, one approved review round
    (with one finding deferred to a follow-up, when asked), its draft PR, its hand-off, naming `checks` when given.
    `lenses` are round 1's preparations, each `(ids, reason)`, the later ones restarts; `prepared(review)` runs after
    them. `before(wt, url)` runs just before the hand-off. Returns the checkout, or with `checks` the hand-off's
    output."""
    m = fx.main
    if assign:
        code, out = fx.flow("lead-assign", key, "--lane", lane, "--title", lane, cwd=m)
        assert code == 0, out
    wt = fx.lane(key)
    name = {"lane-1": "one", "lane-2": "two"}[lane]
    (wt / f"src/{name}.txt").write_text(f"{name}\n")
    for rel, text in (files or {}).items():
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text(text)
    commit(wt, f"{key}: {name}")
    review = wt / ".orchestration/review" / key
    review.mkdir(parents=True, exist_ok=True)
    (review / "context.md").write_text("- fixture evidence\n")
    preparations = [("review-prepare", key, "--round", "1", *(("--restart",) if i else ()), "--lenses", ",".join(ids),
                     "--lenses-reason", reason) for i, (ids, reason) in enumerate(lenses)]
    for argv in (("gate", key), *(preparations or [("review-prepare", key, "--round", "1")])):
        code, out = fx.flow(*argv, cwd=wt)
        assert code == 0, out
    if prepared is not None:
        prepared(review)
    meta = json.loads((review / "round-1.meta.json").read_text())
    lenses = [entry for entry in fx.lenses(wt) if entry[0] in meta["lenses"]]
    write_results(review, 1, key, lenses)
    if deferred:
        short = lenses[0][1][0]
        path = review / f"result-r1-{short}.json"
        result = json.loads(path.read_text())
        result["findings"] = [{"id": f"{short}-r1-1", "severity": "P3", "summary": "later", "state": "deferred",
                               "deferredIssue": "Tidy the one copy"}]
        path.write_text(json.dumps(result))
    code, out = fx.flow("review-reduce", key, "--round", "1", cwd=wt)
    assert code == 0, out
    sh("git", "push", "-q", "-u", "origin", f"HEAD:feature/{key}", cwd=wt)
    body = fx.tmp / f"{key}.md"
    body.write_text(f"{key}\n")
    code, out = fx.flow("open-pr", key, "--title", f"{key}: {name}", "--body-file", body, cwd=wt)
    assert code == 0, out
    url = next(u for u, pr in json.loads((fx.tmp / "forge.json").read_text()).items() if pr["source"] == f"feature/{key}")
    if before is not None:
        before(wt, url)
    if checks:
        skipped_before(wt, key, checks)
    code, out = fx.flow("handoff", key, "--pr", url, *(["--checks", checks] if checks is not None else []), cwd=wt)
    assert code == 0, out
    return out if checks is not None else wt


def skipped_before(wt: Path, key: str, checks: str) -> None:
    """A skipped record, at the head's parent, of each check `checks` names that the lane keeps no record of: a
    hand-off refuses a named check with no record at all, and a skipped one is carried as no evidence and is no run at
    the head's tree, so a hand-off and its proposals read as they would without it."""
    review = wt / ".orchestration/review" / key
    kept = review / "checks.jsonl"
    gates = json.loads((review / "gates.json").read_text()) if (review / "gates.json").exists() else {}
    have = {json.loads(line).get("check") for line in (kept.read_text().splitlines() if kept.exists() else [])}
    have |= {r["record"].get("check") for r in gates.get("results", []) if isinstance(r.get("record"), dict)}
    parent, tree = (sh("git", "rev-parse", ref, cwd=wt).stdout.strip() for ref in ("HEAD~1", "HEAD~1^{tree}"))
    with kept.open("a") as out:
        for name in (part.strip() for part in checks.split(",")):
            if name and name not in have:
                out.write(json.dumps({"check": name, "head": parent, "tree": tree, "result": "skipped",
                                      "at": "2026-01-01T00:00:00Z", "where": "runner"}) + "\n")


def remove_live_record(folder: Path) -> None:
    """Remove a record its running supervisor may be writing into: a write's temporary file can be renamed away after
    the removal lists it, or land in a folder it has just emptied, so the removal goes on until the folder is gone."""
    deadline = time.monotonic() + 10
    while True:
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            if not folder.exists():
                return
        except OSError as error:
            if error.errno != errno.ENOTEMPTY:
                raise
        if time.monotonic() > deadline:
            raise AssertionError(f"{folder} could not be removed while its supervisor wrote into it")


def record(fx: Fixture) -> dict:
    """What `delivery_state.py show` prints, read in this process: a start of the tool per read cost the polling cases
    most of their waits. `shown` reads it across the process boundary, as an adopter does."""
    directory = fx.tmp / "record"
    return json.loads(json.dumps({**delivery_state.show(directory), "publication": delivery_state.publication(directory)}))


def shown(fx: Fixture) -> dict:
    return json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                         "--dir", fx.tmp / "record", "show").stdout)


def state_tool(fx: Fixture, *argv) -> None:
    sh(sys.executable, "-B", CACHED_MAIN, fx.release / "skills/orchestrate-work/scripts/delivery_state.py", "--dir",
       fx.tmp / "record", *argv, cwd=fx.main)


def held_by_the_queue(fx: Fixture, words: str) -> None:
    """The queue's hold on serving, as it journals it: serving.held with its facts."""
    state_tool(fx, "journal", "--kind", "serving.held", "--data", json.dumps({"why": words}))


# New work after a close, as each kind's facts.
REOPENING = {"lane.assigned": {"title": "more work"}, "candidate.handed": {"head": "a" * 40, "checks": []},
             "check.started": {}}


def decided(fx: Fixture, why: str = "the fixture taught nothing new") -> None:
    """The lead's compound-learning decision, which the close waits on, recorded once the work is done, over the friction
    note's write-up."""
    nothing_was_hard(fx.tmp / "flow-log")
    code, out = fx.flow("lead-compound", "--not-required", "--why", why, cwd=fx.main)
    assert code == 0, out


def kinds(fx: Fixture, kind: str) -> list[dict]:
    return [e for e in record(fx)["journal"] if e["kind"] == kind]


def assert_facts(case: unittest.TestCase, entry: dict, kind: str, data: dict, because: tuple = (),
                 answers: tuple = ()) -> None:
    """An entry's kind, the exact value of every field, and the entries it names as its cause and answers."""
    case.assertEqual(entry["kind"], kind, entry)
    case.assertEqual(entry.get("data"), data, entry)
    case.assertEqual(entry.get("because", []), [named["id"] for named in because], entry)
    case.assertEqual(entry.get("answers", []), [named["id"] for named in answers], entry)


def passes(fx: Fixture) -> list[dict]:
    log = fx.tmp / "flow-log/FX-1.supervisor.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def listed(case: unittest.TestCase, last: dict) -> dict:
    """A pass, after checking that every "Needs you" item it found says whether it holds, where it comes from and
    what clears it: the line map refuses a whole list over one item that doesn't."""
    for item in last.get("needsYou", []):
        case.assertIs(type(item.get("holding")), bool, item)
        for name in ("source", "text", "clears"):
            case.assertTrue(isinstance(item.get(name), str) and item[name].strip(), (name, item))
    return last


def queue_run(fx: Fixture, key: str) -> None:
    """The merge queue, run once by hand, as a lead does with the supervisor stopped."""
    sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/merge_queue.py", "--repo", fx.main,
       "--state", fx.tmp / "record", "--remote", "origin", "--base", "feature/FX-1", "run", key, cwd=fx.main,
       env=fx.env, check=False)


def wait_for(condition, what: str, seconds: float = 120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError(f"{what} didn't happen within {seconds}s")


def lock_of(fx: Fixture) -> dict:
    path = fx.tmp / "flow-log/FX-1.supervisor.lock"
    return json.loads(path.read_text() or "{}") if path.exists() else {}


def settled_lock(fx: Fixture, seconds: float = 10) -> dict:
    """The supervisor's lock as written: `write_lock` truncates and then writes on every restart, so a read can land
    between the two and find it empty. Retries within the bound, and fails naming the file past it."""
    deadline = time.monotonic() + seconds
    while True:
        lock = lock_of(fx)
        if lock:
            return lock
        if time.monotonic() >= deadline:
            raise AssertionError(f"{fx.tmp / 'flow-log/FX-1.supervisor.lock'} stayed empty for {seconds}s")
        time.sleep(0.02)


def lock_address(fx: Fixture, seconds: float = 30) -> str:
    """The live view's address, once the supervisor's lock records one. Guards against reading the lock too early:
    `write_lock` truncates and then writes on every change, and a supervisor writes its lock before it has a view, so
    a read can find the file empty or the address still null. Retries within the bound, and past it fails naming what
    the lock held, so a supervisor that never records an address still fails."""
    deadline = time.monotonic() + seconds
    while True:
        lock = lock_of(fx)
        if lock.get("address"):
            return lock["address"]
        if time.monotonic() >= deadline:
            raise AssertionError(f"{fx.tmp / 'flow-log/FX-1.supervisor.lock'} recorded no address within {seconds}s: "
                                 f"{lock}")
        time.sleep(0.02)


class LockAddressTests(unittest.TestCase):
    """`lock_address` against lock files the case writes: an empty lock, or one whose address is still null, is waited
    on, returns the address once one is written, and fails past the bound naming what it held."""

    def test_it_waits_for_a_recorded_address_and_fails_naming_the_lock_without_one(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="lock-address-"))
        self.addCleanup(shutil.rmtree, folder, True)
        fx = types.SimpleNamespace(tmp=folder)
        lock = folder / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir()
        held = {"empty": ("", {}), "null": (json.dumps({"pid": 1, "address": None}), {"pid": 1, "address": None})}
        for case, (text, parsed) in held.items():
            with self.subTest(lock=case):
                lock.write_text(text)
                with self.assertRaises(AssertionError) as caught:
                    lock_address(fx, 0.1)
                self.assertEqual(str(caught.exception), f"{lock} recorded no address within 0.1s: {parsed}")
            with self.subTest(lock=case, then="an address"):
                lock.write_text(text)
                timer = threading.Timer(0.3, lock.write_text, [json.dumps({"pid": 1, "address": "http://127.0.0.1:1/"})])
                timer.start()
                self.addCleanup(timer.cancel)
                self.assertEqual(lock_address(fx, 10), "http://127.0.0.1:1/")
                timer.join()


def supervisor_log_with(fx: Fixture, line: str, seconds: float = 30) -> str:
    """The supervisor's log, once it holds this line. Guards against reading the log too early: the supervisor holds
    every line it says before its address and prints them after it, and `lead-run` returns once it has read the address,
    so a read right after it can find only the address. Retries within the bound, and past it fails naming the line and
    what the log held, so a supervisor that never writes the line, or writes another, still fails."""
    log = fx.tmp / "flow-log/FX-1.supervisor.log"
    deadline = time.monotonic() + seconds
    while True:
        text = log.read_text() if log.exists() else ""
        if line in text:
            return text
        if time.monotonic() >= deadline:
            raise AssertionError(f"{log} didn't say {line!r} within {seconds}s; it held:\n{text}")
        time.sleep(0.05)


class SupervisorLogWithTests(unittest.TestCase):
    """`supervisor_log_with` against logs the case writes: no log, or a log without the line, fails past the bound naming
    both; a line written later, after the first, is waited for and the log returned."""

    def test_it_waits_for_the_line_and_fails_naming_the_log_without_it(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="supervisor-log-"))
        self.addCleanup(shutil.rmtree, folder, True)
        fx = types.SimpleNamespace(tmp=folder)
        log = folder / "flow-log/FX-1.supervisor.log"
        log.parent.mkdir()
        wanted = "the live view serves on http://127.0.0.1:2/: it wanted port 1, held by pid 7"
        for case, text in (("no log", None), ("another holder", "http://127.0.0.1:2/\n" + wanted.replace("pid 7", "pid 8"))):
            with self.subTest(case):
                log.unlink(missing_ok=True)
                if text is not None:
                    log.write_text(text)
                started = time.monotonic()
                with self.assertRaises(AssertionError) as caught:
                    supervisor_log_with(fx, wanted, 0.1)
                self.assertLess(time.monotonic() - started, 5, "it didn't keep to its bound")
                self.assertEqual(str(caught.exception),
                                 f"{log} didn't say {wanted!r} within 0.1s; it held:\n{text or ''}")
        log.write_text("http://127.0.0.1:2/\n")
        later = f"http://127.0.0.1:2/\n{wanted}\n"
        timer = threading.Timer(0.3, log.write_text, [later])
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertEqual(supervisor_log_with(fx, wanted, 10), later)
        timer.join()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def stop_and_wait(fx: Fixture, seconds: float = 60) -> None:
    """Stop the case's supervisor, then wait until it is gone and its lock is free, before anything starts another.
    Guards against a start that runs beside the stopped supervisor: `stop_supervisors` reads the lock once, and
    `write_lock` truncates and then writes it whenever the children change, so a read between the two finds no pid
    and stops nothing; and a killed supervisor holds the lock until it has exited. So it stops again while the lock is
    held, and fails naming the holder past the bound."""
    lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
    def free() -> bool:
        stop_supervisors(fx.tmp)
        read = lock_record(lock)
        return read is None or not read[0]
    try:
        wait_for(free, "the stopped supervisor gone and its lock free", seconds)
    except AssertionError as error:
        raise AssertionError(f"{error}: {lock} still held, recording {lock_record(lock)}") from None


def supervisor_gone(fx: Fixture, pid: int) -> bool:
    """Whether the supervisor with this pid has exited and no process holds the supervisor's lock. A killed supervisor
    holds the lock until it has exited, and a start beside it is refused, so a case that kills one waits for both."""
    if alive(pid):
        return False
    lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
    if not lock.exists():
        return True
    with open(lock, "rb") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(probe, fcntl.LOCK_UN)
    return True


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorGoneTests(unittest.TestCase):
    """`supervisor_gone` against processes the case starts: neither a live pid with no lock held, nor a dead pid with
    the lock still held, reads as gone; a dead pid with no lock file, or with the lock free, does."""
    HOLD = "import fcntl, sys, time; f = open(sys.argv[1], 'a+'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(600)"

    def test_gone_needs_both_the_pid_exited_and_the_lock_free(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="supervisor-gone-"))
        self.addCleanup(shutil.rmtree, folder, True)
        fx = types.SimpleNamespace(tmp=folder)
        lock = folder / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir()
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
        self.addCleanup(stop_and_reap, sleeper)
        self.assertFalse(supervisor_gone(fx, sleeper.pid), "a live pid read as gone while no lock was held")
        sleeper.kill()
        sleeper.wait(timeout=30)
        self.assertFalse(lock.exists())
        self.assertTrue(supervisor_gone(fx, sleeper.pid), "an exited pid with no lock file read as still there")
        holder = subprocess.Popen([sys.executable, "-c", self.HOLD, str(lock)], stdout=subprocess.PIPE, text=True,
                                  start_new_session=True)
        self.addCleanup(stop_and_reap, holder)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        self.assertFalse(supervisor_gone(fx, sleeper.pid), "an exited pid read as gone while its lock was held")
        holder.kill()
        holder.wait(timeout=30)
        self.assertTrue(supervisor_gone(fx, sleeper.pid))


class PrivateQuestionRecovery(unittest.TestCase):
    """An accepted operation is private. The locked journal is independent evidence of its only effect."""

    def test_losing_the_terminal_after_acceptance_requires_the_original_authority_on_retry(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        state = decisions.state
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        state.init(directory, "Recovery")
        state.append_journal(directory, kind="record.started", data={"base": {"ref": "main", "head": "b" * 40}})
        lead = questions.private_lead(self, directory)
        self.authority["route"] = {"sessionOnly": ["ambiguous-intent"]}
        number = lead.ask(questions.private_question())
        revision = lead.read(number, direct=True)["revision"]
        before = state.read_journal(directory)
        persist = decisions.persist

        def interrupt(*args):
            persist(*args)
            decisions.terminal_identity.return_value = "another-terminal"

        with mock.patch.object(decisions, "persist", side_effect=interrupt), self.assertRaises(decisions.Refused):
            lead.answer(number, revision, "session", "wait")
        with self.assertRaises(decisions.Refused):
            lead.answer(number, revision, "session", "wait")
        self.assertEqual(state.read_journal(directory), before)
        decisions.terminal_identity.return_value = "originating-session"
        pending = lead.read(number, direct=True)["receipt"]
        self.assertEqual(pending["status"], "accepted")
        done = lead.answer(number, revision, "session", "wait")
        self.assertEqual(done["operation"], pending["operation"])
        self.assertEqual(lead.answer(number, revision, "session", "wait"), done)
        self.assertEqual(len(state.read_journal(directory)), len(before) + 1)

    def test_reopen_before_and_after_the_answer_is_durable(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        state = decisions.state
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        state.init(directory, "Recovery")
        state.append_journal(directory, kind="record.started", data={"base": {"ref": "main", "head": "b" * 40}})
        lead = questions.private_lead(self, directory)
        number = lead.ask(questions.private_question())
        revision = lead.read(number)["revision"]
        before = state.read_journal(directory)
        with mock.patch.object(decisions, "persist", side_effect=OSError("disk interrupted")), \
                self.assertRaises(OSError):
            lead.answer(number, revision, "session", "wait")
        self.assertEqual(lead.read(number)["status"], "open")
        self.assertEqual(state.read_journal(directory), before)
        append = state._append_journal_locked
        with mock.patch.object(state, "_append_journal_locked", side_effect=OSError("interrupted after acceptance")), \
                self.assertRaises(OSError):
            lead.answer(number, revision, "session", "wait")
        restarted = questions.private_lead(self, directory)
        accepted = restarted.read(number)
        self.assertEqual(accepted["status"], "accepted")
        self.assertNotIn("effectAt", accepted["receipt"])
        # A crash can leave part of the next line, including an incomplete character.
        with (directory / state.JOURNAL_FILE).open("ab") as stream:
            stream.write(b'{"kind":"question.answered","data":"\xc2')
        self.assertEqual(state.read_journal(directory), before)
        with self.assertRaises(decisions.Refused):
            restarted.answer(number, revision, "session", "replan")
        with mock.patch.dict(self.authority, head="d" * 40), self.assertRaises(decisions.Refused):
            restarted.answer(number, revision, "session", "wait")
        self.assertEqual(state.read_journal(directory), before)

        def lost(*args, **kwargs):
            append(*args, **kwargs)
            raise OSError("reply lost")
        with mock.patch.object(state, "_append_journal_locked", side_effect=lost) as called, self.assertRaises(OSError):
            restarted.answer(number, revision, "session", "wait")
        called.assert_called_once()
        resumed = questions.private_lead(self, directory)
        journal = directory / state.JOURNAL_FILE
        original = journal.read_bytes()
        confirmed = state.read_journal(directory)[-1]
        with decisions.QuestionDashboard(resumed, number) as panel:
            for change in ({"data": dict(confirmed["data"], via="dashboard")}, {"at": "2026-01-02T03:04:05Z"}):
                disputed = dict(confirmed, **change)
                journal.write_text("".join(json.dumps(e) + "\n" for e in [*before, disputed]))
                self.assertEqual(state.read_journal(directory)[-1], disputed)
                with self.assertRaises(decisions.Refused):
                    resumed.read(number, direct=True)
                with self.assertRaises(decisions.Refused):
                    panel.question()
                with self.assertRaises(decisions.Refused):
                    resumed.answer(number, revision, "session", "wait")
                self.assertEqual(state.read_journal(directory), [*before, disputed])
            journal.write_bytes(original)
            self.assertEqual(panel.question()["receipt"], resumed.read(number, direct=True)["receipt"])
        receipt = resumed.read(number)["receipt"]
        self.assertEqual(receipt, dict(accepted["receipt"], status="recorded",
                                       entry=confirmed["id"], effectAt=confirmed["at"]))
        self.assertEqual((receipt["prior"], receipt["effect"]), ("open", "Record the answer for the lead"))
        self.assertEqual((receipt["question"], receipt["revision"], receipt["via"], receipt["choice"],
                          receipt["delivery"], receipt["repository"], receipt["actor"]),
                         (number, revision, confirmed["data"]["via"], "wait", "APP", "test-repository",
                          decisions.account()))
        self.assertEqual(resumed.answer(number, revision, "session", "wait"), receipt)
        self.assertEqual(len(state.read_journal(directory)), len(before) + 1)


class ModuleUnitsTests(unittest.TestCase):
    """The runner plans this module as one unit per class, and runs every class that starts supervisors on a quiet
    machine, or alone."""

    def test_each_supervisor_class_is_a_quiet_or_serial_unit_of_its_own(self) -> None:
        root = Path(__file__).resolve().parents[1]
        listed = subprocess.run([sys.executable, "-B", str(root / "scripts/run-tests.py"), "--list", "-p", Path(__file__).name],
                                cwd=root, capture_output=True, text=True, timeout=120, check=True).stdout
        units = {line.split()[0]: "(serial)" in line or "(quiet)" in line for line in listed.splitlines() if line.strip()}
        self.assertNotIn(__name__, units, "the module is planned as one unit")
        starters = [name for name, cls in sorted(globals().items()) if isinstance(cls, type)
                    and issubclass(cls, unittest.TestCase) and "setUpClass" in vars(cls)]
        self.assertGreaterEqual(len(starters), 8, starters)
        for name in starters:
            self.assertIs(units.get(f"{__name__}.{name}"), True, f"{name} isn't a quiet or serial unit of its own: {listed}")


def loaded_run_delivery(case: unittest.TestCase, name: str) -> types.ModuleType:
    """run_delivery.py, loaded in this process under its own name, and unloaded when the case ends."""
    path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    case.addCleanup(sys.modules.pop, spec.name, None)
    spec.loader.exec_module(module)
    return module


class QueueHandoverTests(unittest.TestCase):
    """The two refusals that keep fullHealth to one run a head while the queue moves between seats, in this process
    with the record and the state tool stood in for: a give past its wait, and a start that got its lock too late."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_for_queue_handover")
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lock = self.tmp / "full-health.lock"
        self.enterContext(mock.patch.object(self.tool, "full_health_lock_path", lambda c: self.lock))

    def test_a_give_past_its_wait_on_a_run_is_refused_and_moves_nothing_until_the_run_lets_go(self) -> None:
        tool, moved = self.tool, []
        self.enterContext(mock.patch.object(tool, "inputs_step", lambda c: moved.append("inputs")))
        self.enterContext(mock.patch.object(tool, "state_tool_at", lambda c, folder, *argv: moved.append(argv)))
        self.lock.write_text(json.dumps({"pid": 4242, "head": "a" * 40, "startedAt": "2026-12-19T00:00:00Z"}))
        # A second open file is a lock of its own, so this process holds the run's lock against the give.
        with open(self.lock, "a+") as run:
            fcntl.flock(run, fcntl.LOCK_EX)
            raised = []

            def give() -> None:
                try:
                    tool.give_queue(None, self.tmp, "seat-b", 0.3)
                except tool.Stop as stopped:
                    raised.append(str(stopped))

            # In a thread of its own, so a give that waits on past its --wait fails here rather than hangs the case.
            giving = threading.Thread(target=give, daemon=True)
            giving.start()
            # A give waiting on the run doesn't hold its lock, so it is no give yet: the run is what holds it, for as
            # long as the give waits.
            deadline = time.monotonic() + 10
            while giving.is_alive() and time.monotonic() < deadline:
                self.assertIsNone(tool.full_health_giving(None), "a give waiting on the run was taken for one holding it")
                time.sleep(0.02)
            giving.join(10)
            self.assertFalse(giving.is_alive(), "the give waited past its --wait for the run")
            self.assertEqual(moved, [], "the give moved something while the run held its lock")
        self.assertEqual(len(raised), 1, "the give wasn't refused")
        self.assertRegex(raised[0], r"^scope\.handover_busy: fullHealth running at aaaaaaaaaa .*\(pid 4242\)")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if "give" in p.name), [],
                         "a give refused before it held the lock left its record")
        tool.give_queue(None, self.tmp, "seat-b", 0.3)
        self.assertEqual(moved[0], "inputs", "the give handed over before keeping what this seat carries")
        self.assertEqual(moved[1][:6], ("scope", "give", "--scope", "queue", "--to", "seat-b"))
        self.assertFalse(tool.read_lock(self.lock)[0], "the give kept the run's lock")

    def test_a_start_that_gets_its_lock_after_the_queue_moved_runs_nothing(self) -> None:
        tool = self.tool
        seats = mock.Mock()
        seats.holds.return_value = False
        seats.holder.return_value = "seat-b"
        # No shelf: a start that went on to read the binding would fail here.
        self.enterContext(mock.patch.object(tool, "cfg", lambda: types.SimpleNamespace()))
        self.enterContext(mock.patch.object(tool, "record_identity", lambda c: "the record"))
        self.enterContext(mock.patch.object(tool, "shared_seat", lambda c: (seats, "doc", "seat-a")))
        self.enterContext(mock.patch.object(tool.signal, "signal"))
        out = io.TextIOWrapper(io.BytesIO(), write_through=True)
        with contextlib.redirect_stdout(out):
            tool.full_health_run(types.SimpleNamespace(head="b" * 40, record="the record"))
        self.assertIn("the queue moved to seat seat-b, whose machine runs fullHealth at bbbbbbbbbb; this start runs "
                      "nothing", out.buffer.getvalue().decode())
        seats.holds.assert_called_once_with("doc", "seat-a", "queue")
        self.assertFalse(tool.read_lock(self.lock)[0], "the start kept the run's lock")


GIVE_IN_A_PROCESS = """\
import importlib.util, json, sys, time
from pathlib import Path
script, lock, ending = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
spec = importlib.util.spec_from_file_location("run_delivery_for_a_give", script)
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool
spec.loader.exec_module(tool)
tool.full_health_lock_path = lambda c: lock
tool.inputs_step = lambda c: None
def hand_over(c, folder, *argv):
    if ending == "refused":
        raise tool.Stop("scope.refused: the seat taking it isn't admitted")
    if ending == "killed":
        print("giving", flush=True)
        time.sleep(600)
    return {}
tool.state_tool_at = hand_over
try:
    tool.give_queue(None, lock.parent, "seat-b", 30)
    print("given", flush=True)
except tool.Stop as stopped:
    print(f"refused: {stopped}", flush=True)
"""


def give_in_a_process(case: unittest.TestCase, lock: Path, ending: str) -> tuple[subprocess.Popen, str]:
    """A queue give in a process of its own, run_delivery.py's own `give_queue` with the state tool stood in for,
    holding fullHealth's lock at `lock`: it hands over ("given"), is refused by the state tool ("refused"), or is held
    mid-way ("killed", which the case then kills). Returns the process and the first line it printed."""
    script = Path(__file__).resolve().parents[1] / "skills/run-delivery/scripts/run_delivery.py"
    proc = subprocess.Popen([sys.executable, "-B", "-c", GIVE_IN_A_PROCESS, str(script), str(lock), ending],
                            stdout=subprocess.PIPE, text=True, start_new_session=True)
    case.addCleanup(proc.stdout.close)
    case.addCleanup(stop_and_reap, proc)
    return proc, proc.stdout.readline().strip()


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class QueueGiveHoldsTheLockTests(unittest.TestCase):
    """A queue give holds fullHealth's lock without writing it, so the lock still records the last run. Guards against
    taking the give for that run: a pass naming it as running, and a stop that waits on it, then refuses or signals
    it. The give is recorded beside the run's record, never over it, and only while it holds the lock."""

    # Takes the lock within 30s or says it couldn't, so a lock something else keeps fails the case, never hangs it.
    HOLD = ("import fcntl, sys, time\nf = open(sys.argv[1], 'a+')\nend = time.monotonic() + 30\nwhile True:\n"
            "    try:\n        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n        break\n"
            "    except BlockingIOError:\n        if time.monotonic() > end:\n            print('not held', flush=True)\n"
            "            sys.exit(1)\n        time.sleep(0.05)\nprint('held', flush=True)\ntime.sleep(600)")

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_for_a_give_holding_the_lock")
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lock = self.tmp / "FX-1.full-health.lock"
        self.enterContext(mock.patch.object(self.tool, "full_health_lock_path", lambda c: self.lock))
        self.enterContext(mock.patch.object(self.tool, "inputs_step", lambda c: None))

    def last_run(self) -> tuple[subprocess.Popen, dict]:
        """A last run's record naming a live process that leads its group, so a stop that took the give for it would
        signal it."""
        run = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
        self.addCleanup(stop_and_reap, run)
        record = {"pid": run.pid, "pidStarted": wait_for(lambda: self.tool.process_started(run.pid), "its start", 10),
                  "head": "a" * 40, "startedAt": "2026-12-19T00:00:00Z", "command": run.pid,
                  "commandStarted": self.tool.process_started(run.pid), "checkout": "/nowhere/base"}
        self.lock.write_text(json.dumps(record))
        return run, record

    def test_during_a_give_a_pass_names_the_hand_over_and_a_stop_signals_nothing_and_says_so_at_once(self) -> None:
        tool = self.tool
        run, record = self.last_run()
        inside, release = threading.Event(), threading.Event()

        def hand_over(c, folder, *argv):
            inside.set()
            release.wait(60)

        self.enterContext(mock.patch.object(tool, "state_tool_at", hand_over))
        giving = threading.Thread(target=tool.give_queue, args=(None, self.tmp, "seat-b", 30), daemon=True)
        giving.start()
        self.addCleanup(giving.join, 10)
        self.addCleanup(release.set)
        self.assertTrue(inside.wait(10), "the give never reached the hand-over")
        self.assertIsNone(tool.full_health_running(None), "the give was taken for the last run")
        busy = tool.full_health_busy(None)
        self.assertRegex(busy, r"^fullHealth: the queue is being handed over to seat seat-b since \S+ \(pid \d+\); "
                               r"no run starts until it ends$")
        self.assertNotIn(str(run.pid), busy)
        signalled = []
        started = time.monotonic()
        with mock.patch.object(tool.os, "killpg", lambda *a: signalled.append(a)):
            with self.assertRaises(tool.Stop) as caught:
                tool.stop_full_health_run(None)
        self.assertLess(time.monotonic() - started, 1, "the stop waited on the give")
        self.assertEqual(signalled, [])
        self.assertIsNone(run.poll(), "the last run's process was stopped")
        self.assertIn(f"{self.lock} is held by no fullHealth run: the queue is being handed over to seat seat-b",
                      str(caught.exception))
        self.assertIn("so nothing was stopped; run this again once it ends", str(caught.exception))
        release.set()
        giving.join(10)
        self.assertEqual(json.loads(self.lock.read_text()), record, "the give wrote over the last run's record")
        self.assertFalse((self.tmp / "FX-1.full-health.give").exists(), "the give left its record behind")
        self.assertEqual(tool.full_health_busy(None), None)

    def test_during_a_give_both_pass_steps_say_the_hand_over_and_name_no_run(self) -> None:
        tool = self.tool
        run, _ = self.last_run()
        inside, release = threading.Event(), threading.Event()

        def hand_over(c, folder, *argv):
            inside.set()
            release.wait(60)

        self.enterContext(mock.patch.object(tool, "state_tool_at", hand_over))
        giving = threading.Thread(target=tool.give_queue, args=(None, self.tmp, "seat-b", 30), daemon=True)
        giving.start()
        self.addCleanup(giving.join, 10)
        self.addCleanup(release.set)
        self.assertTrue(inside.wait(10), "the give never reached the hand-over")
        c = types.SimpleNamespace(shelf=types.SimpleNamespace(json=lambda name: {"fullHealth": ["true"]}),
                                  remote="origin", base_branch="main", delivery="FX-1")
        # Past the busy check, a pass fetches and launches: either means it took the give for no run at all.
        with mock.patch.object(tool, "load_state", lambda: {"journal": [{"kind": "candidate.merged"}]}), \
                mock.patch.object(tool, "delivery_posture", lambda c: {"posture": "gate"}), \
                mock.patch.object(tool, "plan_lock", lambda c: contextlib.nullcontext()), \
                mock.patch.object(tool, "note_posture", lambda c, posture: None), \
                mock.patch.object(tool, "declared_words", lambda posture: ""), \
                mock.patch.object(tool, "reap_full_health_starts", lambda: None), \
                mock.patch.object(tool, "git", side_effect=AssertionError("fetched")), \
                mock.patch.object(tool, "launch_full_health", side_effect=AssertionError("launched")):
            said = tool.post_merge_step(c)
            stepped = tool.full_health_step(c)
        self.assertRegex(said, r"^fullHealth: the queue is being handed over to seat seat-b since \S+ \(pid \d+\); "
                               r"no run starts until it ends$")
        self.assertNotIn(str(run.pid), said)
        self.assertEqual(stepped, (False, said))

    def test_during_a_give_a_close_and_a_records_replacement_refuse_naming_it(self) -> None:
        tool = self.tool
        self.lock.write_text(json.dumps({"pid": 4242, "pidStarted": "x", "head": "a" * 40}))
        inside, release = threading.Event(), threading.Event()

        def hand_over(c, folder, *argv):
            inside.set()
            release.wait(60)

        self.enterContext(mock.patch.object(tool, "state_tool_at", hand_over))
        giving = threading.Thread(target=tool.give_queue, args=(None, self.tmp, "seat-b", 30), daemon=True)
        giving.start()
        self.addCleanup(giving.join, 10)
        self.addCleanup(release.set)
        self.assertTrue(inside.wait(10), "the give never reached the hand-over")
        record, flow = self.tmp / "record", self.tmp / "flow-log"
        record.mkdir()
        c = types.SimpleNamespace(state=record, flow_log=flow, delivery="FX-1", root=self.tmp,
                                  binding_path=self.tmp / ".agents/orchestration.json")
        said = "is held by no fullHealth run: the queue is being handed over to seat seat-b"
        with mock.patch.object(tool, "supervisor_lock_path", lambda c: self.tmp / "supervisor.lock"), \
                mock.patch.object(tool, "stop_supervisor", lambda c: None), \
                mock.patch.object(tool, "stop_view", lambda state: None), \
                mock.patch.object(tool, "archive_root", lambda c: self.tmp / "archive"):
            with self.assertRaises(tool.Stop) as caught:
                tool.replace_record(c)
        self.assertIn(said, str(caught.exception))
        self.assertTrue(record.exists(), "the record was archived past the refusal")
        self.assertFalse((self.tmp / "archive").exists())
        # A close stops the run while its supervisor finishes its pass: the refusal there comes through too.
        doc = {"journal": [], "state": {"queue": [], "meta": {}}}
        with mock.patch.object(tool, "cfg", lambda: c), mock.patch.object(tool, "git", lambda *a, **k: ""), \
                mock.patch.object(tool, "load_state", lambda: doc), \
                mock.patch.object(tool, "latest_close", lambda journal: {"id": 1}), \
                mock.patch.object(tool, "decision_owed", lambda c, doc: False), \
                mock.patch.object(tool, "ask_supervisor_to_stop",
                                  lambda c, meanwhile=None, why="held": meanwhile() if meanwhile else None):
            with self.assertRaises(tool.Stop) as caught:
                tool.lead_close(types.SimpleNamespace(without_compounding=None))
        self.assertIn(said, str(caught.exception))

    def test_the_last_runs_record_survives_a_give_that_hands_over_is_refused_or_is_killed(self) -> None:
        tool = self.tool
        record = {"pid": 4242, "pidStarted": "Thu Jan  1 00:00:00 2026", "head": "a" * 40,
                  "startedAt": "2026-12-19T00:00:00Z", "command": 4243, "commandStarted": "x",
                  "checkout": "/nowhere/base"}
        text = json.dumps(record)
        self.lock.write_text(text)
        give = self.tmp / "FX-1.full-health.give"
        for ending, said in (("given", "given"), ("refused", "refused: scope.refused: the seat taking it isn't admitted")):
            with self.subTest(ending):
                proc, line = give_in_a_process(self, self.lock, ending)
                self.assertEqual(line, said)
                self.assertEqual(proc.wait(30), 0)
                self.assertEqual(self.lock.read_text(), text)
                self.assertFalse(give.exists(), "the give left its record behind")
        with self.subTest("killed"):
            proc, line = give_in_a_process(self, self.lock, "killed")
            try:
                self.assertEqual(line, "giving")
                self.assertEqual(tool.full_health_giving(None)["pid"], proc.pid)
            finally:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(30)
            self.assertEqual(self.lock.read_text(), text)
            self.assertTrue(give.exists(), "a killed give can't take its record away")
            left = give.read_text()
            # Its lock free, a killed give isn't reported.
            self.assertFalse(tool.read_lock(self.lock)[0])
            self.assertIsNone(tool.full_health_giving(None))
            self.assertIsNone(tool.full_health_busy(None))
        with self.subTest("a record with its lock free"):
            # Even one naming a process that runs as it started: only a give holding the lock is one.
            give.write_text(json.dumps({"pid": os.getpid(), "pidStarted": tool.process_started(os.getpid()),
                                        "to": "seat-b", "startedAt": "2026-12-20T00:00:00Z"}))
            self.assertIsNone(tool.full_health_giving(None))
            give.unlink()
        with self.subTest("a run after it"):
            # A real run that takes the lock after the killed give is named by a pass, and can still be stopped.
            holder = subprocess.Popen([sys.executable, "-c", self.HOLD, str(self.lock)], stdout=subprocess.PIPE,
                                      text=True, start_new_session=True)
            self.addCleanup(holder.stdout.close)
            self.addCleanup(stop_and_reap, holder)
            self.assertEqual(holder.stdout.readline().strip(), "held")
            # The killed give's record is still there, naming a process that no longer runs, while another holds the lock.
            give.write_text(left)
            self.lock.write_text(json.dumps({"pid": holder.pid, "pidStarted": tool.process_started(holder.pid),
                                             "head": "b" * 40, "startedAt": "2026-12-20T00:00:00Z"}))
            self.assertIsNone(tool.full_health_giving(None))
            self.assertEqual(tool.full_health_busy(None),
                             f"fullHealth running at bbbbbbbbbb since 2026-12-20T00:00:00Z (pid {holder.pid})")
            with mock.patch.object(tool, "read_log", lambda *a, **k: []):
                said = tool.stop_full_health_run(types.SimpleNamespace(delivery="FX-1"))
            self.assertEqual(said, f"stopped the fullHealth run at bbbbbbbbbb (pid {holder.pid}); it recorded no result")
            self.assertIsNotNone(holder.poll(), "the run wasn't stopped")


class DeferredFindingTests(unittest.TestCase):
    """A deferred finding is fixed only when a later round of the lens that filed it lists it in `resolvedFindings`
    as closed, fixed or withdrawn; any other deferral is still deferred, and is filed once, or is a breach under
    noDeferrals."""

    def test_a_breach_whose_follow_up_has_no_title_is_still_journalled_with_one(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_a_blank_breach")
        c = types.SimpleNamespace(no_deferrals=True)
        doc = {"state": {"queue": [{"subject": "S", "stage": "merged"}]}, "journal": []}
        written: list[tuple] = []
        with mock.patch.object(tool, "deferred_findings", return_value=[{"story": "S", "finding": "F1", "title": "  "}]), \
                mock.patch.object(tool, "state_tool", side_effect=lambda *args, **_: written.append(args)):
            tool.deferral_breaches(c, doc)
        self.assertEqual(written, [("journal", "--kind", "deferral.breached", "--subject", "S",
                                    "--data", json.dumps({"finding": "F1", "title": "no title given"}))])

    def test_an_entry_whose_words_cannot_be_made_is_still_said_and_posted_under_its_kind(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_unworded_entries")
        words = tool.tracker_publisher.journal_words
        registry = json.loads(Path(words.REGISTRY_FILE).read_text(encoding="utf-8"))
        registry["kinds"]["finish.met"]["words"] = {"head": "{finish} met at {nothing}", "line": "{nothing}"}
        planted = Path(self.enterContext(tempfile.TemporaryDirectory())) / "journal-kinds.json"
        planted.write_text(json.dumps(registry), encoding="utf-8")
        entry = {"id": 1, "at": "2026-11-16T10:00:00Z", "kind": "finish.met", "lane": None, "subject": "acs", "data": {"finish": "acs"}}
        self.assertEqual(tool.entry_said(entry), "acs")
        self.assertEqual(tool.tracker_publisher.said(entry), "A finish line was met\n\nacs")
        with mock.patch.object(words, "REGISTRY_FILE", planted):
            self.assertEqual(tool.entry_said(entry), "finish.met")
            self.assertEqual(tool.tracker_publisher.said(entry), "finish.met")

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_for_deferred_findings")
        self.tmp = Path(tempfile.mkdtemp(prefix="deferred-findings-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def config(self, *rounds: dict, no_deferrals: bool = False) -> types.SimpleNamespace:
        """One story, S-1, whose kept evidence holds these rounds, each {lens: (findings, resolvedFindings)}."""
        folder = self.tmp / "evidence" / "S-1"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for n, lenses in enumerate(rounds, 1):
            entries = [{"lens": lens, "state": "obtained", "result": {"lensId": lens, "round": n, "findings": found,
                                                                       **({"resolvedFindings": resolved} if n > 1 else {})}}
                       for lens, (found, resolved) in lenses.items()]
            (folder / f"round-{n}.json").write_text(json.dumps({"round": n, "entries": entries}))
        self.enterContext(mock.patch.object(self.tool, "evidence_dir", lambda key: self.tmp / "evidence" / key))
        return types.SimpleNamespace(stories={"S-1": {}}, lane_checkout=lambda key: self.tmp / "gone", work="work",
                                     no_deferrals=no_deferrals)

    @staticmethod
    def deferred(ident: str) -> dict:
        return {"id": ident, "severity": "P3", "summary": "later", "state": "deferred", "deferredIssue": f"Follow {ident}"}

    def found(self, *rounds: dict) -> list[str]:
        return [f["finding"] for f in self.tool.deferred_findings(self.config(*rounds))]

    def test_a_deferral_the_same_lens_lists_closed_fixed_or_withdrawn_later_is_fixed(self) -> None:
        for state in ("closed", "fixed", "withdrawn"):
            with self.subTest(state=state):
                self.assertEqual(self.found({"lens.a": ([self.deferred("a-r1-1")], [])},
                                            {"lens.a": ([], [{"id": "a-r1-1", "state": state, "resolution": "done"}])}), [])

    def test_a_deferral_still_deferred_at_the_last_round_is_found_once(self) -> None:
        listed = lambda state: [{"id": "a-r1-1", "state": state, "resolution": "not yet"}]
        for name, rounds in (
                ("deferred in the last round", ({"lens.a": ([self.deferred("a-r1-1")], [])},)),
                ("raised in round 2, the last", ({"lens.a": ([], [])}, {"lens.a": ([self.deferred("a-r1-1")], [])})),
                ("left out of round 2", ({"lens.a": ([self.deferred("a-r1-1")], [])}, {"lens.a": ([], [])})),
                ("listed deferred in round 2", ({"lens.a": ([self.deferred("a-r1-1")], [])},
                                                {"lens.a": ([], listed("deferred"))})),
                ("listed open in round 2", ({"lens.a": ([self.deferred("a-r1-1")], [])}, {"lens.a": ([], listed("open"))})),
                ("listed fixed by another lens only", ({"lens.a": ([self.deferred("a-r1-1")], []), "lens.b": ([], [])},
                                                       {"lens.a": ([], []), "lens.b": ([], listed("fixed"))}))):
            with self.subTest(name):
                self.assertEqual(self.found(*rounds), ["a-r1-1"])

    def breached(self) -> tuple[types.SimpleNamespace, dict, list]:
        """S-1 merged with a-r1-3 and b-r1-1 still deferred (a-r1-1 fixed, a-r1-2 withdrawn), an unrelated blocker
        already on S-1, and a state tool that journals into the doc."""
        c = self.config({"lens.a": ([self.deferred("a-r1-1"), self.deferred("a-r1-2"), self.deferred("a-r1-3")], []),
                         "lens.b": ([self.deferred("b-r1-1")], [])},
                        {"lens.a": ([], [{"id": "a-r1-1", "state": "fixed", "resolution": "fixed"},
                                         {"id": "a-r1-2", "state": "withdrawn", "resolution": "not a defect"}]),
                         "lens.b": ([], [])},
                        no_deferrals=True)
        doc = {"state": {"queue": [{"subject": "S-1", "stage": "merged"}], "followups": []},
               "journal": [{"id": 1, "kind": "blocker.recorded", "subject": "S-1",
                            "data": {"text": "lane-1 is blocked on the fixture"}}]}
        calls = []

        def journal(*argv, **_):
            calls.append(argv)
            doc["journal"].append({"id": len(doc["journal"]) + 1, "kind": argv[argv.index("--kind") + 1],
                                   "subject": argv[argv.index("--subject") + 1],
                                   "data": json.loads(argv[argv.index("--data") + 1])})
        self.enterContext(mock.patch.object(self.tool, "state_tool", journal))
        return c, doc, calls

    def test_under_no_deferrals_a_merged_storys_deferral_is_journalled_as_a_blocker_once(self) -> None:
        c, doc, calls = self.breached()
        said = self.tool.deferral_breaches(c, doc)
        self.assertEqual(self.tool.deferral_breaches(c, doc), [])
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(sorted(said), ["blocker: deferred finding a-r1-3 of S-1", "blocker: deferred finding b-r1-1 of S-1"])
        self.assertEqual(sorted(((e["kind"], e["subject"], e["data"], e.get("because"), e.get("answers"))
                                 for e in doc["journal"][1:]), key=lambda e: e[2]["finding"]),
                         [("deferral.breached", "S-1", {"finding": ident, "title": f"Follow {ident}"}, None, None)
                          for ident in ("a-r1-3", "b-r1-1")])
        self.assertTrue(all("--because" not in argv and "--answers" not in argv for argv in calls), calls)
        # A story not yet merged, at any stage short of it, or a delivery that takes deferrals, journals none.
        for stage in ("queued", "checking", "stopped"):
            with self.subTest(stage=stage):
                self.assertEqual(self.tool.deferral_breaches(c, {"state": {"queue": [{"subject": "S-1", "stage": stage}]},
                                                                 "journal": []}), [])
        self.assertEqual(self.tool.deferral_breaches(types.SimpleNamespace(**{**vars(c), "no_deferrals": False}),
                                                     {**doc, "journal": []}), [])
        self.assertEqual(len(calls), 2, calls)

    def test_under_no_deferrals_the_close_out_journals_a_breach_the_pass_missed_and_holds(self) -> None:
        c, doc, calls = self.breached()
        self.enterContext(mock.patch.object(self.tool, "tracker_conf", lambda c: {"mode": "hand"}))
        done, said = self.tool.followups_step(c, doc)
        self.assertFalse(done, said)
        self.assertIn("blocker: deferred finding a-r1-3 of S-1", said)
        self.assertIn("(the close waits for lead-resolve)", said)
        self.assertEqual(len(calls), 2, calls)
        # Journalled, the breaches are the blocker loop's to hold; the step files no follow-up and lets the close go on.
        self.assertEqual(self.tool.followups_step(c, doc), (True, "follow-ups: 0 recorded"))
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(doc["state"]["followups"], [])


# A fullHealth rerun as a binding declares it: each named test passes alone unless FX_RERUN_FAILS names it, or names
# "first" and this is the rerun's first run. It records its cwd and arguments, one line per run.
RERUN = r'''
import json, os, pathlib, sys, time
runs = pathlib.Path(os.environ["FX_RERUN_RUNS"])
earlier = runs.read_text().splitlines() if runs.exists() else []
with open(runs, "a") as out:
    out.write(json.dumps({"cwd": os.getcwd(), "tests": sys.argv[1:]}) + "\n")
fails = os.environ.get("FX_RERUN_FAILS", "").split(",")
failing = [name for name in sys.argv[1:] if name in fails] or (["first"] if "first" in fails and not earlier else [])
print("\n".join(f"FAIL: {name}" for name in failing))
if os.environ.get("FX_RERUN_HANGS") == "1":
    time.sleep(60)
if os.environ.get("FX_RERUN_SILENT") != "1":
    print(f"Ran {len(sys.argv) - 1} tests in 0.1s")
sys.exit(1 if failing else 0)
'''


# The fixture binding's fullHealthRerun: the RERUN tool, read as this repository's runner prints.
FLAKY_RERUN = {"argv": [sys.executable, "-B", "tools/rerun.py", "{tests}"],
               "failurePattern": r"(?m)^(?:FAIL|ERROR|UNEXPECTED SUCCESS): (\S+)$",
               "ranPattern": r"(?m)^Ran [1-9]\d* tests? in ",
               "unrecheckedPattern": r"(?m)^(?:CRASHED|TIMED OUT): |^(?:FAIL|ERROR|UNEXPECTED SUCCESS): \S+ "}


class FullHealthRerunTests(unittest.TestCase):
    """Decision 20: a failed fullHealth is flaky only when the binding declares fullHealthRerun, nothing in its output
    matches unrecheckedPattern, failurePattern names a test, and one run of argv with those tests, in the failed run's
    checkout, exits 0 with output ranPattern matches."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_for_full_health_rerun")
        self.tmp = Path(tempfile.mkdtemp(prefix="full-health-rerun-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.checkout = self.tmp / "checkout"
        self.checkout.mkdir()
        (self.tmp / "rerun.py").write_text(RERUN)
        self.runs = self.tmp / "runs.jsonl"
        self.enterContext(mock.patch.dict(os.environ, {"FX_RERUN_RUNS": str(self.runs)}))
        for name in ("FX_RERUN_FAILS", "FX_RERUN_SILENT", "FX_RERUN_HANGS"):
            self.enterContext(mock.patch.dict(os.environ, {name: ""}))
        self.member = {"argv": [sys.executable, "-B", str(self.tmp / "rerun.py"), "{tests}"],
                       "failurePattern": r"(?m)^(?:FAIL|ERROR|UNEXPECTED SUCCESS): (\S+)$",
                       "ranPattern": r"(?m)^Ran [1-9]\d* tests? in ",
                       "unrecheckedPattern": r"(?m)^(?:CRASHED|TIMED OUT): "}

    def flaky(self, out: str, member: dict | None = "declared", timeout: int = 60, started=None, **env: str):
        with mock.patch.dict(os.environ, env):
            return self.tool.flaky_tests(self.member if member == "declared" else member, out, self.checkout, timeout,
                                         started=started)

    def reruns(self) -> list[dict]:
        return [json.loads(line) for line in self.runs.read_text().splitlines()] if self.runs.exists() else []

    def test_a_failing_test_that_passes_alone_is_flaky(self) -> None:
        self.assertEqual(self.flaky("FAIL: tests.a.A.test_one\nFAILED (failures=1)\n"), ["tests.a.A.test_one"])
        # Once, in the checkout the failed run used, with each test one argument.
        self.assertEqual(self.reruns(), [{"cwd": str(self.checkout.resolve()), "tests": ["tests.a.A.test_one"]}])

    def test_a_failure_that_reproduces_alone_or_any_of_two_that_does_is_not_flaky(self) -> None:
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\n", FX_RERUN_FAILS="tests.a.A.test_one"))
        two = "ERROR: tests.a.A.test_one\nUNEXPECTED SUCCESS: tests.b.B.test_two\n"
        self.assertIsNone(self.flaky(two, FX_RERUN_FAILS="tests.b.B.test_two"))
        self.assertEqual(self.reruns()[-1]["tests"], ["tests.a.A.test_one", "tests.b.B.test_two"])

    def test_a_failure_the_rerun_cannot_recheck_starts_no_rerun(self) -> None:
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\nCRASHED: tests.c.C (exit 9)\n"))
        self.assertIsNone(self.flaky("TIMED OUT: tests.c.C after 3s\n"))
        self.assertEqual(self.reruns(), [])

    def test_no_named_test_no_member_or_a_rerun_that_ran_nothing_is_not_flaky(self) -> None:
        self.assertIsNone(self.flaky("Traceback: the runner itself failed\n"))
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\n", member=None))
        self.assertEqual(self.reruns(), [])
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\n", FX_RERUN_SILENT="1"))
        self.assertEqual(len(self.reruns()), 1)

    def test_the_rerun_runs_once_though_a_second_would_pass(self) -> None:
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\n", FX_RERUN_FAILS="first"))
        self.assertEqual(len(self.reruns()), 1)

    def test_a_rerun_stopped_by_its_timeout_is_not_flaky_and_its_pid_reaches_the_run_s_stop(self) -> None:
        pids = []
        self.assertIsNone(self.flaky("FAIL: tests.a.A.test_one\n", timeout=1, started=pids.append, FX_RERUN_HANGS="1"))
        self.assertEqual(len(pids), 1, pids)
        self.assertEqual(len(self.reruns()), 1)

    def test_a_failure_named_far_from_the_output_s_end_is_found(self) -> None:
        out = "FAIL: tests.a.A.test_one\n" + "x" * 5000 + "\nFAILED (failures=1)\n"
        self.assertEqual(self.flaky(out), ["tests.a.A.test_one"])

    # Known flakes: a failure a test-scoped declaration names, in a module the merges since the last pass don't touch
    # by its file or a path its readers name, needs no rerun. Anything else goes to the rerun, as above.
    FLAKY = "tests.test_flaky.Case.test_a"
    DECLARED = {"check": "tests.test_flaky", "tests": [r"tests\.test_flaky\.Case\.test_a"], "ref": "FLAKE-1"}

    def known(self, out: str, declarations: list[dict], changed: list[str] | None = ("src/app.txt",)) -> list | None:
        (self.checkout / "tests").mkdir(exist_ok=True)
        (self.checkout / "tests/test_flaky.py").write_text("")
        binding = {"fullHealthRerun": self.member, "selection": {
            "catalogue": [{"id": "tests.test_flaky"}],
            "readers": [{"paths": ["src/reads/**"], "checks": ["tests.test_flaky"]}]}}
        # The checkout's own merge queue, so the judgement needs no delivery configured around the test: a detached
        # checkout, as the queue's own check runs in, names none.
        from tests.test_merge_queue import queue
        with mock.patch.object(self.tool, "_merge_queue", lambda: queue):
            return self.tool.full_health_flakes(binding, declarations, None if changed is None else list(changed), out,
                                                self.checkout)

    def test_a_failure_that_is_only_known_flakes_needs_no_rerun(self) -> None:
        self.assertEqual(self.known(f"FAIL: {self.FLAKY}\n", [self.DECLARED]), [{"id": self.FLAKY, "ref": "FLAKE-1"}])

    def test_any_other_failure_is_no_known_flake_and_goes_to_the_rerun(self) -> None:
        eleven = "".join(f"FAIL: tests.test_flaky.Case.test_{n}\n" for n in range(11))
        wide = {**self.DECLARED, "tests": [r"tests\.test_flaky\..*"]}
        for name, out, declarations, changed in (
                ("a whole-check declaration", f"FAIL: {self.FLAKY}\n", [{"check": "tests.test_flaky", "ref": "F"}],
                 ["src/app.txt"]),
                ("its module changed", f"FAIL: {self.FLAKY}\n", [self.DECLARED], ["tests/test_flaky.py"]),
                ("a path its readers name changed", f"FAIL: {self.FLAKY}\n", [self.DECLARED], ["src/reads/input.txt"]),
                ("a failure no declaration names", f"FAIL: {self.FLAKY}\nFAIL: tests.test_flaky.Case.test_b\n",
                 [self.DECLARED], ["src/app.txt"]),
                ("an incomplete list", eleven, [wide], ["src/app.txt"]),
                ("what the merges changed can't be read", f"FAIL: {self.FLAKY}\n", [self.DECLARED], None)):
            with self.subTest(name):
                self.assertIsNone(self.known(out, declarations, changed))

    def test_a_timed_out_run_is_never_only_known_flakes_whatever_its_report_lists(self) -> None:
        failed = [{"check": "tests.test_flaky", "found": {"failures": [{"id": self.FLAKY}]}}]
        (self.checkout / "tests").mkdir(exist_ok=True)
        (self.checkout / "tests/test_flaky.py").write_text("")
        from tests.test_merge_queue import queue
        with mock.patch.object(self.tool, "_merge_queue", lambda: queue):
            judge = lambda timed_out: self.tool.suite_flakes(
                {}, [self.DECLARED], [], failed, lambda path: (self.checkout / path).is_file(), timed_out=timed_out)
            self.assertTrue(judge(False)["proceed"])
            self.assertEqual(judge(True)["held"], [{"check": "tests.test_flaky",
                                                    "why": "the run timed out, so its failures aren't all named"}])

    def test_a_flaky_suite_names_no_check_as_failed_though_its_reports_name_the_flakes(self) -> None:
        failed = [{"check": "web", "found": {"failures": [{"id": "web.sum.test_flaky"}]}},
                  {"check": "api", "found": {"failures": [], "unread": "no report"}}]
        self.assertEqual(self.tool.suite_checks(failed, None), ["web"])
        self.assertEqual(self.tool.suite_checks(failed, [{"id": "web.sum.test_flaky", "ref": "FLAKE-1"}]), [])
        self.assertEqual(self.tool.suite_checks(None, None), [])

    def test_the_merges_compared_reach_back_to_the_last_head_that_passed_or_was_flaky(self) -> None:
        started = {"kind": "record.started", "data": {"base": {"ref": "feature/FX-1", "head": "s" * 40}}}
        doc = {"journal": [started]}
        self.assertEqual(self.tool.full_health_since(doc, []), "s" * 40)
        before = [{"head": "a" * 40, "result": "passed"}, {"head": "b" * 40, "result": "failed"}]
        # A failed run at the first merge leaves the range reaching back past it, to the last pass.
        self.assertEqual(self.tool.full_health_since(doc, before), "a" * 40)
        before.append({"head": "c" * 40, "result": "flaky"})
        self.assertEqual(self.tool.full_health_since(doc, before), "c" * 40)
        self.assertIsNone(self.tool.full_health_since({"journal": []}, []))

    def test_a_second_unrelated_merge_still_compares_from_the_last_pass_so_a_touched_flake_holds(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        git = lambda *args: subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout
        git("init", "-q")
        quieten(repo)
        (repo / "tests").mkdir()

        def landed(path: str, text: str) -> str:
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)
            git("add", "-A")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", path)
            return git("rev-parse", "HEAD").strip()
        passed = landed("tests/test_flaky.py", "one\n")
        landed("tests/test_flaky.py", "two\n")
        second = landed("src/unrelated.txt", "x\n")
        c = types.SimpleNamespace(root=repo)
        changed = self.tool.changed_between(c, passed, second)
        self.assertEqual(sorted(changed), ["src/unrelated.txt", "tests/test_flaky.py"])
        self.assertIsNone(self.known(f"FAIL: {self.FLAKY}\n", [self.DECLARED], changed))
        self.assertIsNone(self.tool.changed_between(c, None, second))
        self.assertIsNone(self.tool.changed_between(c, "f" * 40, second))


    # A deferred run, which its runner ends with exit 75, reached no verdict: the log keeps it, a head whose runs all
    # deferred reads as unrun, and the journal says it once at a head until a verdict comes there.
    HEAD = "d" * 40

    def deferral(self, log: list[dict], journaled: list, out: str = "deferred: behind lane-9's suite") -> tuple[bool, str]:
        with mock.patch.multiple(self.tool, read_log=lambda name, key: list(log),
                                 append_full_health=lambda c, entry: log.append(entry),
                                 plan_lock=lambda c: contextlib.nullcontext(),
                                 state_tool=lambda *argv: journaled.append(argv)):
            return self.tool.record_full_health(types.SimpleNamespace(delivery="FX-1"), self.HEAD, "unverified", out,
                                                {"code": "declared"}, {"subject": "FX-2"}, "", 3, [], {"journal": []}, "")

    def test_a_deferral_journals_base_unverified_once_at_a_head_until_a_verdict_comes_there(self) -> None:
        log: list[dict] = []
        journaled: list = []
        passed, line = self.deferral(log, journaled)
        self.assertFalse(passed)
        self.assertEqual(line, f"fullHealth not yet verified at {self.HEAD[:10]}: its runner deferred it (exit 75): "
                               "deferred: behind lane-9's suite; it runs again on the next pass")
        [(_, _, kind, _, data, *rest)] = journaled
        self.assertEqual((kind, json.loads(data), rest), ("base.unverified", {
            "source": "fullHealth", "head": self.HEAD, "after": "FX-2", "detail": "deferred: behind lane-9's suite"},
            ["--subject", "FX-2"]))
        self.assertEqual(log[-1]["result"], "unverified")
        # A second deferral at the head goes only to the log.
        self.assertFalse(self.deferral(log, journaled)[0])
        self.assertEqual((len(journaled), len(log)), (1, 2))
        # Once a verdict stands at the head, a later deferral there is said again.
        log.append({"head": self.HEAD, "result": "failed"})
        self.deferral(log, journaled, out="")
        self.assertEqual(json.loads(journaled[-1][4])["detail"], "no output")
        # A long runner log is said by its end, where it says why it deferred.
        log.append({"head": self.HEAD, "result": "failed"})
        _, line = self.deferral(log, journaled, out="x" * 400 + "\ndeferred: no slot came")
        self.assertTrue(json.loads(journaled[-1][4])["detail"].endswith("x\ndeferred: no slot came"))
        self.assertEqual(len(json.loads(journaled[-1][4])["detail"]), 300)
        self.assertTrue(line.endswith("x\ndeferred: no slot came; it runs again on the next pass"), line)

    def test_a_deferred_run_reads_no_known_flake_and_rechecks_nothing_though_its_output_names_a_failure(self) -> None:
        out = "FAIL: tests.fx.T.test_flaky\ndeferred: behind lane-9's suite"
        read: list = []
        recorded: list = []
        with mock.patch.multiple(
                self.tool, load_state=lambda: {"journal": [], "state": {}}, read_log=lambda name, key: [],
                merge_words=lambda c, doc, head, since: ({"subject": "FX-2"}, ""),
                flake_declarations=lambda binding, state: [{"tests": [{"id": "tests.fx.T.test_flaky"}]}],
                changed_between=lambda c, since, head: [], run_group=lambda argv, cwd, timeout, started=None: (75, out),
                in_detached_checkout=lambda c, head, checkout, work, timeout: work(checkout),
                full_health_flakes=lambda *args: read.append("known"),
                flaky_tests=lambda *args, **kwargs: read.append("rerun"),
                record_full_health=lambda c, head, result, *rest: recorded.append(result) or (False, result)):
            self.tool.run_full_health(types.SimpleNamespace(delivery="FX-1"), {"fullHealth": ["run"],
                                      "fullHealthRerun": self.member}, self.HEAD, {"code": "declared"}, "",
                                      checkout=self.checkout)
        self.assertEqual((read, recorded), ([], ["unverified"]))

    def test_a_rerun_that_deferred_at_a_failed_head_is_said_as_not_yet_verified(self) -> None:
        failed = {"head": self.HEAD, "result": "failed", "at": "2026-01-01T00:00:00Z"}
        deferred = {"head": self.HEAD, "result": "unverified", "at": "2026-01-02T00:00:00Z", "output": "no slot came"}
        with mock.patch.multiple(self.tool, read_log=lambda name, key: [failed, deferred], shared_seat=lambda c: None,
                                 lead_file=lambda c, name: self.tmp / name, start_full_health=lambda c, head, wait: None):
            said = self.tool.launch_full_health(types.SimpleNamespace(delivery="FX-1"), self.HEAD, "", False)
        self.assertEqual(said, f"fullHealth not yet verified at {self.HEAD[:10]}: its runner deferred it (exit 75): "
                               "no slot came; it runs again on the next pass")

    def test_a_head_whose_runs_all_deferred_reads_as_unrun_and_otherwise_its_last_verdict_stands(self) -> None:
        def results(log: list[dict]):
            with mock.patch.multiple(self.tool, read_log=lambda name, key: log, shared_seat=lambda c: None):
                return self.tool.full_health_results(types.SimpleNamespace(delivery="FX-1"), self.HEAD)
        deferred = {"head": self.HEAD, "result": "unverified", "at": "2026-01-02T00:00:00Z"}
        self.assertEqual(results([deferred, dict(deferred)]), (None, False))
        failed = {"head": self.HEAD, "result": "failed", "at": "2026-01-01T00:00:00Z"}
        self.assertEqual(results([failed, deferred]), (failed, False))
        self.assertFalse(self.tool.full_health_verdict(deferred))
        self.assertTrue(self.tool.full_health_verdict(failed))


class MovedHeadTests(unittest.TestCase):
    """Decision 22: at a base head past a failed fullHealth's, lead-resolve names what stands there."""

    def stands(self, running=None, posture="gate", last=None, journal=()) -> str:
        tool = loaded_run_delivery(self, "run_delivery_for_moved_heads")
        with mock.patch.multiple(tool, full_health_running=lambda c: running,
                                 delivery_posture=lambda c: {"posture": posture}):
            return tool.moved_head_stands(None, {"journal": list(journal)}, "b" * 40, last)

    def test_a_run_running_at_the_new_head_is_named_and_none_is_due_under_focused(self) -> None:
        said = self.stands(running={"head": "b" * 40, "pid": 4321, "startedAt": "2026-11-15T10:00:00Z"})
        self.assertTrue(said.startswith("a run is running (fullHealth running at bbbbbbbbbb since 2026-11-15T10:00:00Z "
                                        "(pid 4321)): wait for its result"), said)
        self.assertNotIn("due", said)
        # A run at another head is not this one's; under focused no run comes.
        self.assertTrue(self.stands(running={"head": "a" * 40, "pid": 1}).startswith("a run is due"))
        self.assertTrue(self.stands(posture="focused").startswith("nothing stands"))

    def test_a_pass_is_named_as_the_repair_only_of_a_break_full_health_found(self) -> None:
        # The breaks as facts, with other text in their prose: the source says whose break it is.
        fullhealth = {"id": 7, "kind": "base.broken", "data": {"source": "fullHealth", "head": "a" * 40,
                                                                "detail": "base_broken: other text"}}
        other = {"id": 7, "kind": "base.broken", "data": {"source": "queue", "reason": "base_broken",
                                                           "detail": "fullHealth failed at aaaaaaaaaa"}}
        by_pass = "a fullHealth pass there journals it, or, once you have checked the base"
        self.assertIn(by_pass, self.stands(last={"result": "passed"}, journal=[fullhealth]))
        said = self.stands(last={"result": "passed"}, journal=[other])
        self.assertIn("base.broken (journal entry 7) still awaits base.repaired: once you have checked the base", said)
        self.assertNotIn("a fullHealth pass", said)
        # The same breaks as sentences alone are refused at the journal, so no reader tells them apart by their words.
        older_shape_refused(self, *({"id": 7, "at": "2026-01-01T00:00:00Z", "kind": "base.broken", "lane": None,
                                     "subject": None, "summary": words}
                                    for words in ("fullHealth failed at aaaaaaaaaa after FX-2's merge: x",
                                                  "base_broken: lint also fails on the base")))


class FullHealthClaimWaitTests(unittest.TestCase):
    """fullHealth's claim waits with no cap: with the clock advanced past an hour it is still waiting, gives nothing
    up, and is admitted once the claim ahead of it is released."""

    def test_the_claim_still_waits_past_an_hour_and_is_admitted_once_the_machine_frees(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_full_health_claims")
        directory = Path(tempfile.mkdtemp(prefix="full-health-claim-"))
        self.addCleanup(shutil.rmtree, directory, True)
        set_capacity(directory, 1)
        holder = machine.Ledger(directory).acquire("run", "holder", label="holder", slots=1)
        self.addCleanup(holder.release)
        clock = [1_000_000.0]
        began = clock[0]

        def sleep(seconds: float) -> None:
            clock[0] += 60
            if clock[0] - began > 3700:
                holder.release()
        ledger = machine.Ledger(directory, clock=lambda: clock[0], sleep=sleep)
        recorded: dict = {}
        with mock.patch.multiple(tool, machine_module=lambda: machine, machine_ledger=lambda: ledger,
                                 machine_repository=lambda: None), \
                contextlib.redirect_stdout(io.StringIO()) as said, mock.patch.object(ledger, "say"):
            claim = tool.claim_full_health(types.SimpleNamespace(delivery="FX-1"), "a" * 40, recorded.update)
        self.addCleanup(claim.release)
        self.assertGreater(clock[0] - began, 3600)
        self.assertEqual((claim.record["kind"], claim.record["state"], claim.record["admittedBy"]),
                         ("fullHealth", "running", "capacity"))
        self.assertEqual(recorded, {"claim": claim.id})
        self.assertIn(f"fullHealth at aaaaaaaaaa waits for the machine (claim {claim.id})", said.getvalue())
        events = [e["event"] for e in ledger.read_history()]
        self.assertNotIn("gave-up", events)


class FlakyFullHealthWordingTests(unittest.TestCase):
    """The guide's close-out and run-delivery's skill say what a flaky fullHealth is and what lead-resolve names."""

    @staticmethod
    def normal(path: str) -> str:
        return " ".join((Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8").split())

    def test_the_guide_and_the_skill_say_what_a_flaky_run_does_and_what_stands_at_a_moved_head(self) -> None:
        guide = self.normal("skills/orchestrate-work/references/orchestration-guide.md")
        close_out = guide[guide.index("### 8. Close out"):guide.index("## Lane brief template")]
        stands = ("names what stands at the new head: a run running there, a run due there, a `base.broken` that still "
                  "awaits `base.repaired`, or none of these")
        for phrase in (
                "A binding that declares `fullHealthRerun` has a failed run re-checked once, in the checkout it ran in, "
                "before it breaks the base",
                "It journals `base.flaky`, naming the tests and the head, and no `base.broken`.",
                "A flaky run is that head's result: it pauses nothing and holds nothing at the close, and \"Needs you\" "
                "lists its tests without holding.",
                "It is not a pass either: it repairs nothing, so a `base.broken` that still stands keeps serve paused, and "
                "the first pass after it journals `base.repaired` when a `fullHealth` break still stands, and "
                "`base.verified` when none does.",
                stands):
            with self.subTest(phrase=phrase[:50]):
                self.assertIn(phrase, close_out)
        self.assertIn(stands, self.normal("skills/run-delivery/SKILL.md"))
        self.assertIn('| `base.flaky` | None: the post-merge `fullHealth` failed only on known flakes, named tests a flake '
                      'declaration names that the merges since its last pass don\'t touch, or its failing tests passed when '
                      're-run alone, so the base isn\'t broken;', guide)
        self.assertIn("A failed run whose failures are all known flakes (see \"Known flakes\") is flaky with no rerun",
                      close_out)


class LeadSuiteWordingTests(unittest.TestCase):
    """The guide's integration step and run-delivery's skill name lead-suite for the lead's own full suite."""

    def test_the_guide_s_integration_step_and_the_skill_name_lead_suite(self) -> None:
        normal = lambda path: " ".join((Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8").split())
        guide = normal("skills/orchestrate-work/references/orchestration-guide.md")
        step = guide[guide.index("1. **Integrate.**"):guide.index("2. **Review the integration.**")]
        for phrase in ("Run the lead's own full suite with run-delivery's `lead-suite --at <commit>`",
                       "in a detached checkout of that commit under the binding's work folder, so nothing done in the "
                       "lead's checkout while it runs reaches it, and appends its result to the flow log's "
                       "`<delivery>.suite.jsonl`."):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, step)
        skill = normal("skills/run-delivery/SKILL.md")
        self.assertIn("| Lead | `lead-suite [--at COMMIT] [--now --why T] [-- ARG...]` | Claims machine slots (`suite` / "
                      "`lead-suite`) before its checkout is made", skill)
        self.assertIn("and holds the claim until its checkout is gone. Runs the binding's `fullHealth`", skill)


class FinishMarkOrderTests(unittest.TestCase):
    def test_a_pass_whose_journal_fails_leaves_the_line_for_the_next_pass_to_journal_once(self) -> None:
        path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
        spec = importlib.util.spec_from_file_location("run_delivery_for_finish_marks", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        doc = {"state": {"finish": [{"id": "merged", "text": "Every story merged", "met": False}]}, "journal": []}
        marks, calls = [], []

        def journal(*argv, **_):
            calls.append(argv)
            if len(calls) == 1:
                raise subprocess.CalledProcessError(1, "delivery_state.py journal")
            doc["journal"].append({"kind": "finish.met", "subject": argv[argv.index("--subject") + 1],
                                   "data": json.loads(argv[argv.index("--data") + 1])})

        def patch(compute, what):
            doc["state"] = {**doc["state"], **compute(doc)}
        c = types.SimpleNamespace(state=Path("/nonexistent"), delivery="FX-1")
        with mock.patch.multiple(module, load_json=lambda _: {"finish": []}, finished_lines=lambda *_: ["merged"],
                                 patch_from=patch, state_tool=journal, read_log=lambda *_: [{"line": l} for l in marks],
                                 append_log=lambda _, __, entry: marks.append(entry["line"])):
            with self.assertRaises(subprocess.CalledProcessError):
                module.journal_finish_met(c, doc)
            self.assertEqual(marks, [], "a line whose journal failed was logged as marked")
            self.assertEqual(module.journal_finish_met(c, doc), ["finish line merged met"])
            self.assertEqual(module.journal_finish_met(c, doc), [])
        self.assertEqual([(e["subject"], e["data"]) for e in doc["journal"]],
                         [("merged", {"finish": "merged", "by": "supervisor"})])
        self.assertEqual(marks, ["merged"])
        self.assertTrue(doc["state"]["finish"][0]["met"])
        # A line met by hand, with no subject, is found by its facts; one journalled as a sentence alone is refused at
        # the journal.
        found = {"kind": "finish.met", "subject": None, "data": {"finish": "merged"}}
        self.assertTrue(module.finish_met_names(found, "merged"))
        self.assertFalse(module.finish_met_names(found, "other"))
        older_shape_refused(self, {"id": 1, "at": "2026-01-01T00:00:00Z", "kind": "finish.met", "lane": None,
                                      "subject": None, "summary": "merged: met by hand"})


class ProofStateTests(unittest.TestCase):
    def test_a_merged_item_is_past_waiting_as_the_line_map_reads_it(self) -> None:
        path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
        spec = importlib.util.spec_from_file_location("run_delivery_for_proofs", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        def handed(item: dict) -> str:
            return module.proof_state(None, {"proofKinds": [{"id": "handed"}]}, {"state": {"queue": [{"subject": "A", **item}]}}, {"subject": "A"}, "handed")
        self.assertEqual(handed({"stage": "merged", "pending": True}), "done")
        self.assertEqual(handed({"stage": "queued", "pending": True}), "open")
        self.assertEqual(handed({"stage": "stopped"}), "open")
        self.assertEqual(handed({"stage": "queued"}), "done")


class ArchiveNameTests(unittest.TestCase):
    """Two close-outs' archives in one second: each gets its own folder, and the folders sort in the order made."""

    def setUp(self) -> None:
        path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
        spec = importlib.util.spec_from_file_location("run_delivery_for_archive_names", path)
        self.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(self.module)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "record").mkdir()
        (self.root / "record/state.json").write_text("{}\n")
        (self.root / "flow-log").mkdir()
        self.c = types.SimpleNamespace(state=self.root / "record", flow_log=self.root / "flow-log",
                                       raw={"lanes": {}, "stories": {}}, delivery_path=Path("FX-1.json"),
                                       effective_ownership=lambda state: {}, stories={}, main=self.root, delivery="FX-1")
        for name, value in (("archive_root", lambda c: self.root / "archive"), ("archive_plan_review", lambda archive: None),
                            ("archive_integration_review", lambda c, archive: None),
                            ("archive_adopted_pointers", lambda c, archive: None), ("read_resources", lambda root, key: None)):
            patcher = mock.patch.object(self.module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def archive_at(self, *instants: datetime.datetime) -> list[Path]:
        """Archive once per instant, with the clock reading that instant."""
        made = []
        for instant in instants:
            clock = types.SimpleNamespace(datetime=types.SimpleNamespace(now=lambda instant=instant: instant))
            with mock.patch.object(self.module, "datetime", clock):
                made.append(self.module.archive_delivery(self.c)[0])
        return made

    def test_two_archives_in_one_second_each_get_their_own_folder(self) -> None:
        second = datetime.datetime(2026, 11, 4, 23, 47, 25)
        made = self.archive_at(second.replace(microsecond=1000), second.replace(microsecond=2000))
        self.assertEqual(len(set(made)), 2, made)
        self.assertTrue(all((path / "record/state.json").is_file() for path in made), made)
        self.assertEqual(sorted(made), made, "the archives don't sort in the order they were made")

    def test_the_same_instant_twice_still_gets_two_folders_in_order(self) -> None:
        instant = datetime.datetime(2026, 11, 4, 23, 47, 25, 1000)
        made = self.archive_at(instant, instant, instant)
        self.assertEqual(len(set(made)), 3, made)
        self.assertTrue(all((path / "record/state.json").is_file() for path in made), made)
        self.assertEqual(sorted(made), made, "the archives don't sort in the order they were made")
        self.assertTrue(all(path.name.startswith("20261104T234725") for path in made), made)

    def test_a_dozen_at_one_instant_still_sort_in_the_order_made(self) -> None:
        instant = datetime.datetime(2026, 11, 4, 23, 47, 25, 1000)
        made = self.archive_at(*[instant] * 12)  # past -009, where an unpadded -10 would sort before -2
        self.assertEqual(len(set(made)), 12, made)
        self.assertEqual(sorted(made), made, "the archives don't sort in the order they were made")

    def test_every_name_at_one_instant_taken_stops_without_a_folder(self) -> None:
        instant = datetime.datetime(2026, 11, 4, 23, 47, 25, 1000)
        stamp = instant.strftime("%Y%m%dT%H%M%S.%f")
        root = self.root / "archive"
        for n in range(1, 1000):
            (root / (stamp if n == 1 else f"{stamp}-{n:03d}")).mkdir(parents=True)
        before = sorted(path.name for path in root.iterdir())
        with self.assertRaises(self.module.Stop) as refused:
            self.archive_at(instant)
        self.assertIn(str(root), str(refused.exception))
        self.assertEqual(sorted(path.name for path in root.iterdir()), before, "an exhausted root still made a folder")
        self.assertFalse((root / "record").exists(), "the record was archived into the root itself")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LatestCopyOrderTests(unittest.TestCase):
    """Two copies of the record into `latest`, as a stopping supervisor and a detached run make them, forced out of
    order: the first pauses after reading the record until the second has copied or is waiting on the state lock."""

    def setUp(self) -> None:
        self.module = loaded_run_delivery(self, "run_delivery_for_latest_order")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "record").mkdir()
        (self.root / "flow-log").mkdir()
        self.c = types.SimpleNamespace(state=self.root / "record", flow_log=self.root / "flow-log")
        self.archive = self.root / "archive"

    def record(self, running: bool) -> None:
        (self.c.state / "needs-you.json").write_text(json.dumps({"running": running, "items": []}) + "\n")

    def test_a_copy_that_read_first_cannot_replace_a_later_copy(self) -> None:
        threads = {}
        first_read, second_waits, second_done = threading.Event(), threading.Event(), threading.Event()
        real_flock = fcntl.flock

        def flock(fd, operation):
            # The second copy says when the lock it wants is held, then waits for it as copy_latest does.
            if threading.current_thread() is threads.get("second") and operation == fcntl.LOCK_EX:
                try:
                    return real_flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    second_waits.set()
            return real_flock(fd, operation)

        def copy_hosted(c, target):
            if threading.current_thread() is threads.get("first"):
                first_read.set()
                while not (second_waits.is_set() or second_done.is_set()):
                    time.sleep(0.01)

        class Os:  # a pid a thread, so the two copies stage apart as two processes do
            def __getattr__(self, name):
                return getattr(os, name)

            def getpid(self):
                return 1000 + list(threads).index(threading.current_thread().name)

        failures = []

        def copy(name: str, done: threading.Event | None = None) -> None:
            try:
                self.module.copy_latest(self.c)
            except BaseException as error:  # reported on the test's own thread
                failures.append(f"{name}: {error!r}")
            finally:
                if done is not None:
                    done.set()

        patches = (mock.patch.object(self.module, "archive_root", lambda c: self.archive),
                   mock.patch.object(self.module, "copy_hosted", copy_hosted),
                   mock.patch.object(self.module, "fcntl", types.SimpleNamespace(
                       flock=flock, LOCK_EX=fcntl.LOCK_EX, LOCK_UN=fcntl.LOCK_UN, LOCK_NB=fcntl.LOCK_NB)),
                   mock.patch.object(self.module, "os", Os()))
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.record(True)
        threads["first"] = threading.Thread(target=copy, args=("first",), name="first", daemon=True)
        threads["first"].start()
        self.assertTrue(first_read.wait(30), "the first copy never read the record")
        self.record(False)  # the stopping supervisor's write, after the first copy read
        threads["second"] = threading.Thread(target=copy, args=("second", second_done), name="second", daemon=True)
        threads["second"].start()
        for thread in threads.values():
            thread.join(30)
            self.assertFalse(thread.is_alive(), f"the {thread.name} copy never finished")
        self.assertEqual(failures, [])
        latest = json.loads((self.archive / "latest/record/needs-you.json").read_text())
        self.assertFalse(latest["running"], "the copy that read first replaced the later one")
        self.assertEqual(sorted(path.name for path in self.archive.iterdir()), ["latest"], "a staging copy was left")

    def test_a_copy_that_fails_every_attempt_raises_its_error_and_leaves_latest_as_it_was(self) -> None:
        self.record(False)
        with mock.patch.object(self.module, "archive_root", lambda c: self.archive):
            self.module.copy_latest(self.c)
            self.record(True)

            def failing(*args, **kwargs):
                raise OSError("a file vanished while it was copied")

            with mock.patch.object(self.module.shutil, "copytree", failing), \
                    mock.patch.object(self.module.time, "sleep", lambda seconds: None):
                with self.assertRaisesRegex(OSError, "vanished"):
                    self.module.copy_latest(self.c, attempts=2)
        self.assertEqual(sorted(path.name for path in self.archive.iterdir()), ["latest"], "a staging copy was left")
        latest = json.loads((self.archive / "latest/record/needs-you.json").read_text())
        self.assertFalse(latest["running"], "the failed copy changed latest")


def journal_of(folder: Path, *kinds: str, start: int = 1, at: int = 0, targets: str = "main") -> None:
    """A record in `folder` whose journal holds `kinds`, a minute apart from `at` minutes past twelve."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text("{}\n")
    (folder / "journal.jsonl").write_text("".join(json.dumps(
        {"id": n, "kind": kind, "at": f"2026-12-25T12:{at + n - start:02d}:00.000000Z", "subject": None,
         "data": {"target": targets, "head": "a" * 40} if kind == "integration.landed" else {}}) + "\n"
        for n, kind in enumerate(kinds, start=start)))


CLOSED = ("candidate.merged", "delivery.closed")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LatestCopyTests(unittest.TestCase):
    """What `latest` holds: never an older record over a newer one, whole after a stop at any point, with what the hub
    published from it carried on; and which of an archive's copies the hub reads."""

    PAGE = {"spec": "hosted-delivery-identity/1", "origin": "https://views.example", "repositoryId": "acme", "publicId": "a" * 64}

    def setUp(self) -> None:
        self.module = loaded_run_delivery(self, "run_delivery_for_latest")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.record, self.archive = self.root / "state", self.root / "archive/FX-1"
        (self.root / "flow-log").mkdir()
        self.c = types.SimpleNamespace(state=self.record, flow_log=self.root / "flow-log", delivery="FX-1", main=self.root,
                                       state_rel="state", release=ROOT, root=self.root,
                                       flow_raw={"cleanup": {"archive": str(self.root / "archive/{delivery}")}})

    def kinds(self, folder: Path | None) -> list[str]:
        return [json.loads(line)["kind"] for line in (folder / "journal.jsonl").read_text().splitlines()]

    def names(self) -> list[str]:
        return sorted(path.name for path in self.archive.iterdir())

    def test_an_older_record_never_replaces_a_newer_copy_and_one_as_new_does(self) -> None:
        journal_of(self.record, *CLOSED, "integration.landed")
        self.module.copy_latest(self.c)
        journal_of(self.record, *CLOSED)
        with self.assertRaisesRegex(self.module.Stop, "newer"):
            self.module.copy_latest(self.c)
        self.assertEqual(self.kinds(self.archive / "latest/state"), [*CLOSED, "integration.landed"])
        # The same journal beside a list written since, as a stopping supervisor leaves it, is copied.
        journal_of(self.record, *CLOSED, "integration.landed")
        (self.record / "needs-you.json").write_text("{}")
        self.module.copy_latest(self.c)
        self.assertTrue((self.archive / "latest/state/needs-you.json").exists())
        # A record replaced since starts its ids again: its times say it is newer.
        journal_of(self.record, "delivery.started", at=30)
        self.module.copy_latest(self.c)
        self.assertEqual(self.kinds(self.archive / "latest/state"), ["delivery.started"])
        self.assertEqual(self.names(), ["latest"])

    def test_a_supervisors_copy_beside_a_landings_never_leaves_the_landing_out(self) -> None:
        """A supervisor's copy and the landing's overlap, each way round: `latest` ends with the landing. Both copies
        and the journal's writer take the record's one lock, and a copy reads the record only once it holds it."""
        journal_of(self.record, *CLOSED)
        self.module.copy_latest(self.c)
        # The supervisor holds the lock and has read the record without the landing; the landing is journalled once it
        # lets go, and copied by its own command, which was already waiting.
        read, go, real, seen = threading.Event(), threading.Event(), self.module.copy_hosted, []

        def held_open(c, target) -> None:
            if threading.current_thread().name == "supervisor":
                seen.append(self.kinds(target))
                read.set()
                go.wait(20)
            real(c, target)

        def land() -> None:
            with open(self.record / "state.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                journal_of(self.record, *CLOSED, "integration.landed")
            self.module.copy_latest(self.c)
        with mock.patch.object(self.module, "copy_hosted", held_open):
            supervisor = threading.Thread(target=self.module.copy_latest, args=(self.c,), name="supervisor")
            landing = threading.Thread(target=land)
            supervisor.start()
            self.assertTrue(read.wait(20))
            landing.start()
            landing.join(0.2)
            self.assertTrue(landing.is_alive(), "the landing didn't wait for the supervisor's copy")
            go.set()
            for thread in (supervisor, landing):
                thread.join(20)
                self.assertFalse(thread.is_alive())
        self.assertEqual((seen, self.kinds(self.archive / "latest/state")), ([[*CLOSED]], [*CLOSED, "integration.landed"]))
        # The other way round: a supervisor that read its record before the landing waits for the lock, and copies last.
        journal_of(self.record, *CLOSED)
        shutil.rmtree(self.archive)
        before = self.kinds(self.record)
        with open(self.record / "state.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            supervisor = threading.Thread(target=self.module.copy_latest, args=(self.c,))
            supervisor.start()
            supervisor.join(0.2)
            self.assertTrue(supervisor.is_alive(), "the supervisor's copy didn't wait for the lock")
            journal_of(self.record, *CLOSED, "integration.landed")
        supervisor.join(20)
        self.assertEqual((before, self.kinds(self.archive / "latest/state")), ([*CLOSED], [*CLOSED, "integration.landed"]))

    def test_a_copy_stopped_at_either_rename_leaves_a_whole_record_the_hub_reads_and_the_next_copy_recovers(self) -> None:
        class Killed(BaseException):
            pass
        for stopped_at in (1, 2):
            with self.subTest(rename=stopped_at):
                shutil.rmtree(self.archive, ignore_errors=True)
                journal_of(self.record, *CLOSED)
                self.module.copy_latest(self.c)
                journal_of(self.record, *CLOSED, "integration.landed")
                real, renames = os.replace, []

                def replace(source, target):
                    renames.append(target)
                    if len(renames) == stopped_at:
                        raise Killed
                    real(source, target)
                with mock.patch.object(self.module.os, "replace", replace), self.assertRaises(Killed):
                    self.module.copy_latest(self.c)
                self.assertEqual((self.archive / "latest").exists(), stopped_at == 1)
                self.assertEqual(self.kinds(self.module.program_archive(self.c, "FX-1")), [*CLOSED])
                # What was set aside is `latest` again first, so an older record still can't take its place.
                journal_of(self.record, "candidate.merged")
                with self.assertRaisesRegex(self.module.Stop, "newer"):
                    self.module.copy_latest(self.c)
                self.assertEqual(self.names(), ["latest"])
                journal_of(self.record, *CLOSED, "integration.landed")
                self.module.copy_latest(self.c)
                self.assertEqual(self.kinds(self.archive / "latest/state"), [*CLOSED, "integration.landed"])
                self.assertEqual(self.names(), ["latest"])

    def test_the_hub_reads_the_newest_closed_archive_only_when_latest_is_older_or_gone(self) -> None:
        read = lambda: self.module.program_archive(self.c, "FX-1")
        self.assertIsNone(read())
        latest, first, second = (self.archive / name / "state" for name in (
            "latest", "20261225T125409.703032", "20261225T143619.228747-002"))
        journal_of(latest, *CLOSED)
        journal_of(first, *CLOSED)
        self.assertEqual(read(), latest)  # as new as each other: `latest`
        # Closed again after it landed, from a branch the lead named, before `latest` was brought up to date. Its files
        # are the newer ones all the same: the hub publishes from it.
        journal_of(second, *CLOSED, "integration.requested", "integration.landed")
        os.utime(latest / "state.json", (time.time() + 3600,) * 2)
        self.assertEqual(read(), second)
        # A replaced record is no close, and an archive that holds none is passed over.
        journal_of(self.archive / "20261225T160000.000000-replaced/state", *CLOSED, "note.added", at=40)
        journal_of(self.archive / "20261225T170000.000000/state", "candidate.merged", at=40)
        (self.archive / "20261225T180000.000000").mkdir()
        self.assertEqual(read(), second)
        journal_of(latest, *CLOSED, "integration.requested", "integration.landed", "note.added")
        self.assertEqual(read(), latest)
        shutil.rmtree(self.archive / "latest")
        self.assertEqual(read(), second)

    def test_a_claim_is_read_from_the_same_copy_of_an_archive_as_its_row_is(self) -> None:
        plan = "docs/plans/hub/plan.md"
        c = types.SimpleNamespace(**{**vars(self.c), "state_rel": str(self.root / "none/state"), "deliveries_rel": "deliveries",
                                     "delivery": None})
        for name, kinds in (("latest", CLOSED), ("20261225T143619.228747", (*CLOSED, "integration.landed"))):
            journal_of(self.archive / name / "state", *kinds)
            (self.archive / name / "state/state.json").write_text(json.dumps(
                {"meta": {"program": plan, "planFile": "docs/plans/hub/FX-1.md"}}))
        with mock.patch.object(self.module, "cards_at", lambda *_: []), \
                mock.patch.object(self.module, "member_slug", lambda *_: "x"):
            [claim] = self.module.program_claims(c, self.root / "hub", plan, {})
        self.assertEqual((claim["key"], claim["source"], claim["path"]),
                         ("FX-1", "archive", str(self.archive / "20261225T143619.228747/state")))

    def published(self, folder: Path, epoch: int, sequence: int, **change) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("hosted-*"):
            path.unlink()
        (folder / "hosted-identity.json").write_text(json.dumps(
            {**self.PAGE, "receipt": {"epoch": epoch, "sequence": sequence}, **change}))
        (folder / f"hosted-from-{epoch}-{sequence}.json").write_text("{}")

    def held(self) -> list[str]:
        return sorted(path.name for path in (self.archive / "latest/state").glob("hosted-*"))

    def test_what_the_hub_published_from_latest_is_carried_on_unless_the_record_published_later_or_elsewhere(self) -> None:
        cases = (("the record has none", None, ["hosted-from-3-1.json", "hosted-identity.json"], ""),
                 ("the record's is older", {"epoch": 1, "sequence": 794}, ["hosted-from-3-1.json", "hosted-identity.json"], ""),
                 ("the record's is later", {"epoch": 3, "sequence": 2}, ["hosted-from-3-2.json", "hosted-identity.json"], ""),
                 ("the record's is another page", {"epoch": 1, "sequence": 1, "publicId": "b" * 64},
                  ["hosted-from-1-1.json", "hosted-identity.json"], "another hosted page"))
        for name, own, held, said in cases:
            with self.subTest(name):
                shutil.rmtree(self.archive, ignore_errors=True)
                journal_of(self.record, *CLOSED)
                mirror = lambda c, target, own=own: self.published(target, **own) if own else None
                with mock.patch.object(self.module, "copy_hosted", mirror), contextlib.redirect_stderr(io.StringIO()) as err:
                    self.module.copy_latest(self.c)
                    self.published(self.archive / "latest/state", 3, 1)
                    self.module.copy_latest(self.c)
                self.assertEqual(self.held(), held)
                self.assertIn(said, err.getvalue())
                self.assertEqual(bool(err.getvalue()), bool(said))

    def test_latest_is_left_while_the_hub_publishes_from_it(self) -> None:
        journal_of(self.record, *CLOSED)
        self.module.copy_latest(self.c)
        latest = self.archive / "latest/state"
        self.published(latest, 1, 1)
        journal_of(self.record, *CLOSED, "integration.landed")
        with open(latest / "hosted-owner.lock", "a") as owner, mock.patch.object(self.module.time, "sleep", lambda _: None):
            fcntl.flock(owner, fcntl.LOCK_EX)
            with self.assertRaisesRegex(self.module.Stop, "publishing from"):
                self.module.copy_latest(self.c)
        self.assertEqual(self.kinds(latest), [*CLOSED])
        # The hub lets go between two attempts, so the copy is made; and it can't start again from a folder being replaced.
        owner = open(latest / "hosted-owner.lock", "a")
        self.addCleanup(owner.close)
        fcntl.flock(owner, fcntl.LOCK_EX)
        started = []

        def start(*_) -> None:
            with open(latest / "hosted-owner.lock", "a") as hub:
                try:
                    fcntl.flock(hub, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    started.append(True)
                except BlockingIOError:
                    started.append(False)
        with mock.patch.object(self.module.time, "sleep", lambda _: fcntl.flock(owner, fcntl.LOCK_UN)), \
                mock.patch.object(self.module, "copy_hosted", start):
            self.module.copy_latest(self.c)
        self.assertEqual((self.kinds(latest), started), ([*CLOSED, "integration.landed"], [False]))

    def test_the_hub_goes_on_publishing_from_latest_when_it_reads_a_dated_archive(self) -> None:
        latest, dated = self.archive / "latest/state", self.archive / "20261225T143619.228747/state"
        self.published(latest, 3, 1)
        self.published(dated, 1, 794, publicId="b" * 64)
        found = {"source": "archive", "path": str(dated)}
        self.assertEqual(self.module.published_record(found), latest)
        member = {"origin": self.PAGE["origin"], "repositoryId": "acme"}
        self.assertEqual(self.module.member_hosted_page(found, member), "https://views.example/d/" + "a" * 64)
        # Its link to the hub and its republish go there too, and the dated copy gets neither.
        hub, linked, republished = self.root / "hub", [], []
        hub.mkdir()
        (hub / "program.json").write_text(json.dumps({"lines": [{"key": "FX-1", "title": "One", "found": found}]}))
        module = types.SimpleNamespace(PROGRAM_DOCUMENT="program.json", PROGRAM_LINK="link.json", PublishError=OSError,
                                       program_link=lambda *_: None, atomic=lambda path, _: linked.append(path))
        with mock.patch.multiple(self.module, hosted_settings=lambda _: ({}, member), hosted_module=lambda _: module,
                                 hub_folder=lambda *_: hub, hub_link=lambda *_: {"name": "Hub", "href": "x"},
                                 republish_archived=lambda c, record, *_: republished.append(record) or "sent"):
            self.assertEqual(self.module.program_links(self.c, "plan.md"), ["sent"])
        self.assertEqual((linked, republished), ([latest / "link.json"], [latest]))
        (latest / "hosted-identity.json").unlink()
        self.assertEqual(self.module.published_record(found), dated)
        self.assertEqual(self.module.published_record({"source": "record", "path": str(self.record)}), self.record)

    def test_a_copy_that_fails_is_said_and_never_raised(self) -> None:
        journal_of(self.record, *CLOSED)
        self.assertEqual(self.module.refresh_latest(self.c), (True, f"copied the record to {self.archive / 'latest'}"))
        for error in (OSError("disk full"), self.module.Stop("it is newer")):
            with mock.patch.object(self.module, "copy_latest", mock.Mock(side_effect=error)):
                done, said = self.module.refresh_latest(self.c)
            self.assertFalse(done)
            self.assertIn(str(error), said)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class RecordedPidGuardTests(unittest.TestCase):
    """The guard against stopping a recorded pid of -1, 0 or 1, or one that isn't an integer. Every signal call is
    patched: a real kill(-1, sig) would signal every process the user may signal, and kill(1, sig) init."""

    def setUp(self) -> None:
        path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
        spec = importlib.util.spec_from_file_location("run_delivery_for_pid_guard", path)
        self.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(self.module)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.c = types.SimpleNamespace(flow_log=Path(folder.name), delivery="FX-1")
        self.lock = self.module.supervisor_lock_path(self.c)
        self.sent: list[tuple[str, object, object]] = []
        self.held = None
        # Nothing reaches the operating system: every call is recorded, and answers that no such process exists.
        def refuse(name):
            def call(pid, sig):
                self.sent.append((name, pid, sig))
                if self.held is not None:  # the positive control's stand-in "exits" on the first signal
                    self.release()
                raise ProcessLookupError
            return call
        for name in ("kill", "killpg"):
            patcher = mock.patch.object(self.module.os, name, side_effect=refuse(name))
            patcher.start()
            self.addCleanup(patcher.stop)
        # Membership, not truthiness: a recorded group of 0 must reach the guard as 0.
        patcher = mock.patch.object(self.module.os, "getpgid", side_effect=lambda pid: self.groups[pid] if pid in self.groups
                                    else (_ for _ in ()).throw(ProcessLookupError()))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.groups: dict[int, int] = {}
        self.addCleanup(self.release)

    def record(self, recorded: dict, held: bool) -> None:
        self.lock.write_text(json.dumps(recorded))
        if held:
            self.held = open(self.lock, "a+")
            fcntl.flock(self.held, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def release(self) -> None:
        if self.held is not None:
            fcntl.flock(self.held, fcntl.LOCK_UN)
            self.held.close()
            self.held = None

    def test_a_held_lock_with_an_unsafe_pid_is_refused_without_a_signal(self) -> None:
        for pid in (-1, 0, 1, True, "123", None, 2.5):
            with self.subTest(pid=pid):
                self.sent.clear()
                self.record({"pid": pid}, held=True)
                with self.assertRaises(self.module.Stop) as refused:
                    self.module.stop_supervisor(self.c)
                self.assertIn("records no pid to stop", str(refused.exception))
                self.assertEqual(self.sent, [], f"a recorded pid of {pid!r} was signalled")
                self.release()

    def test_a_held_lock_with_a_real_pid_is_signalled(self) -> None:
        # The positive control: the same patched calls do see a pid the guard lets through.
        self.record({"pid": 424242}, held=True)
        self.assertEqual(self.module.stop_supervisor(self.c), "stopped the supervisor (pid 424242)")
        self.assertEqual(self.sent[0], ("killpg", 424242, signal.SIGTERM))

    def test_orphans_under_an_unsafe_group_or_with_unsafe_pids_are_left_alone(self) -> None:
        for group, child in ((-1, 424243), (0, 424243), (1, 424243), (True, 424243), (424242, -1), (424242, 0),
                             (424242, 1), (424242, True)):
            with self.subTest(group=group, child=child):
                self.sent.clear()
                self.groups = {424243: group, -1: 424242, 0: 424242, 1: 424242}
                self.record({"pid": group, "children": [{"name": "queue", "pid": child}]}, held=False)
                self.assertEqual(self.module.stop_orphans(self.c), [])
                self.assertEqual(self.sent, [], f"group {group!r} or child {child!r} was signalled")

    def test_an_orphan_in_a_real_group_is_stopped_by_its_group(self) -> None:
        self.groups = {424243: 424242}
        self.record({"pid": 424242, "children": [{"name": "queue", "pid": 424243}]}, held=False)
        def gone(pid, sig):
            self.sent.append(("killpg", pid, sig))
            self.groups.clear()
        with mock.patch.object(self.module.os, "killpg", side_effect=gone):
            said = self.module.stop_orphans(self.c)
        self.assertEqual(self.sent, [("killpg", 424242, signal.SIGTERM)])
        self.assertEqual(said, ["stopped queue (pid 424243), left by the earlier supervisor (pid 424242)"])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorProcessTests(unittest.TestCase):
    """The real supervisor: detached, holding its lock, keeping serve and the live view running."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self) -> Fixture:
        """The supervised delivery before lead-init, which starts the supervisor each case is about. Built once and put
        back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture)

    def build_fixture(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        return fx

    def test_one_supervisor_per_record_and_its_first_line_is_the_live_view(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        first = lock_of(fx)
        self.assertIn(f"supervisor: running; live view {first['address']}", out)
        self.assertTrue(first["address"].startswith("http://127.0.0.1:"))
        log = fx.tmp / "flow-log/FX-1.supervisor.log"
        lines = wait_for(lambda: log.exists() and log.read_text().splitlines(), "the supervisor log's first line", 30)
        self.assertEqual(lines[0], first["address"], "the first line isn't the live view")
        with urllib.request.urlopen(first["address"], timeout=10) as page:
            self.assertEqual(page.status, 200)
        # `lead-init` returns once the lock holds the address, before `serve` starts; the log's first line comes after.
        self.assertEqual(sorted(child["name"] for child in settled_lock(fx)["children"]), ["live", "serve"])
        # Each pass reconciles, renders and copies the record to `latest`.
        done = wait_for(lambda: [p for p in passes(fx) if p.get("render") == "rendered"], "a rendered pass")[0]
        self.assertTrue(any(line.startswith("forgeSnapshot:") for line in done["reconcile"]), done)
        latest = fx.tmp / "archive/FX-1/latest"
        self.assertTrue((latest / "record/state.json").exists() and (latest / "flow-log").is_dir(), done)
        code, out = fx.flow("lead-brief", cwd=m)
        self.assertIn(f"supervisor: running (pid {first['pid']}); live view {first['address']}", out)
        code, out = fx.flow("lead-close", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("journal delivery.closed first", out)
        self.assertTrue(alive(first["pid"]) and lock_of(fx)["pid"] == first["pid"], "a refused lead-close stopped it")
        # A second supervisor and a second lead-init are refused; --replace swaps the first for one other.
        code, out = fx.flow("lead-run", cwd=m, env=running(fx))
        self.assertEqual(code, 2, out)
        self.assertIn(f"a supervisor already runs (pid {first['pid']})", out)
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 2, out)
        view = live_of(fx)["pid"]
        self.assertIn({"name": "live", "pid": view}, first["children"])
        self.assertNotEqual(os.getpgid(view), first["pid"])
        code, out = fx.flow("lead-init", "--replace", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        second = lock_of(fx)
        self.assertNotEqual(second["pid"], first["pid"])
        for pid in [first["pid"], *(child["pid"] for child in first["children"])]:
            wait_for(lambda: not alive(pid), f"the first supervisor's process {pid} to stop", 30)
        self.assertIn(f"stopped the live view (pid {view})", out)
        self.assertNotEqual(live_of(fx)["pid"], view)
        self.assertEqual(len(list(fx.tmp.rglob("*.supervisor.lock"))), 2, "the archive keeps the first lock")
        # The replaced record says who stopped its supervisor; the fresh one's says it runs.
        archived = [path.parent for path in (fx.tmp / "archive").rglob("supervisor.json") if "-replaced" in str(path)]
        self.assertEqual(len(archived), 1, archived)
        replaced = status_of(archived[0])
        self.assertEqual((replaced["pid"], replaced["state"], replaced["why"]), (first["pid"], "stopped", "replaced"))
        self.assertEqual((status_of(fx.tmp / "record")["pid"], status_of(fx.tmp / "record")["state"]),
                         (second["pid"], "running"))

    def test_children_start_with_default_signals_and_an_accepted_draft_is_made_ready_and_merged(self) -> None:
        fx = self.fixture()
        m = fx.main
        # Started from a parent that ignores SIGINT, SIGHUP and SIGQUIT, as nohup and a background `&` leave them.
        ignoring = lambda: [signal.signal(number, signal.SIG_IGN)
                            for number in (signal.SIGINT, signal.SIGHUP, signal.SIGQUIT)]
        done = subprocess.run([sys.executable, "-B", str(fx.tool), "lead-init"], cwd=m, env=running(fx), text=True,
                              capture_output=True, preexec_fn=ignoring, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertFalse(json.loads((fx.tmp / "forge.json").read_text())["https://forge.test/pr/1"]["draft"],
                         "lead-accept didn't mark the draft ready")
        wait_for(lambda: kinds(fx, "candidate.merged"), "serve merging FX-2")
        self.assertEqual([e for e in kinds(fx, "candidate.stopped")], [], "the merge step refused the candidate")
        runs = [json.loads(line) for line in (fx.tmp / "signals.jsonl").read_text().splitlines()]
        under_serve = [r for r in runs if "/.orchestration/work" in r["cwd"]]
        self.assertTrue(under_serve, runs)
        self.assertEqual([r["ignored"] for r in under_serve], [[]] * len(under_serve))

    def test_doctor_names_a_child_that_ignores_a_signal_where_the_host_shows_it(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        ignorer = subprocess.Popen(["sleep", "60"], start_new_session=True,
                                   preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
        self.addCleanup(ignorer.wait)
        self.addCleanup(ignorer.kill)
        lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        holder = subprocess.Popen([sys.executable, "-B", "-c", HOLDER, str(lock), json.dumps(
            {"pid": os.getpid(), "startedAt": "2026-01-01T00:00:00Z", "address": "http://127.0.0.1:1/",
             "node": {"path": "/fixture/bin/node", "version": "22.6.0"},
             "children": [{"name": "serve", "pid": ignorer.pid}]})], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "holding")
        holder.stdout.close()
        code, out = fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=m)
        line = next(l for l in out.splitlines() if "delivery supervisor:" in l)
        if Path("/proc/self/status").exists():
            self.assertIn(f"serve (pid {ignorer.pid}) ignores SIGINT", line)
            self.assertTrue(line.startswith("wrong"), line)
        else:
            self.assertIn("can't be read on this host", line)
            self.assertTrue(line.startswith("ok"), line)

    def test_a_killed_supervisor_is_reported_and_resume_stops_its_orphans_and_repeats_nothing(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: passes(fx), "a first pass")
        first = lock_of(fx)
        os.kill(first["pid"], signal.SIGKILL)
        wait_for(lambda: not alive(first["pid"]), "the supervisor to die")
        # The view runs in a session of its own: not an orphan of the supervisor's group, and never swept as one.
        view = live_of(fx)["pid"]
        orphans = [child["pid"] for child in first["children"] if child["pid"] != view]
        self.assertTrue(all(alive(pid) for pid in orphans), "its children died with it")
        code, out = fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=m)
        self.assertIn("the supervisor is down; fix:", out)
        self.assertIn("lead-run --resume", out)
        code, out = fx.flow("lead-brief", cwd=m)
        self.assertIn(f"supervisor: down (stopped without recording why); live view {first['address']}; restart it with",
                      out)
        code, out = fx.flow("lead-run", cwd=m, env=running(fx))
        self.assertEqual(code, 2, out)
        self.assertIn("left children running", out)
        decisions = len([e for e in record(fx)["journal"] if e["kind"] in NOTED + ("cleanup.done",)])
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        for pid in orphans:
            self.assertIn(f"(pid {pid}), left by the earlier supervisor (pid {first['pid']})", out)
            wait_for(lambda: not alive(pid), f"orphan {pid} to stop", 30)
        second = lock_of(fx)
        self.assertNotEqual(second["pid"], first["pid"])
        count = len(passes(fx))
        wait_for(lambda: len(passes(fx)) > count + 1, "two more passes")
        self.assertEqual(len([e for e in record(fx)["journal"] if e["kind"] in NOTED + ("cleanup.done",)]), decisions,
                         "a resumed supervisor journalled again")

    def test_a_running_supervisor_restarts_its_children_and_reports_one_that_wont_stay_up(self) -> None:
        fx = self.fixture()
        m = fx.main
        path = m / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["finish"] = []
        path.write_text(json.dumps(d, indent=2))
        conf_path = m / ".agents/run-delivery.json"
        conf_path.write_text(json.dumps({**json.loads(conf_path.read_text()), "supervisor": {"passSeconds": 4}}))
        commit(m, "FX-1: no finish lines, a pass every four seconds")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        # A checkout an interrupted lead-suite left, its run ended: cleared before serve first starts, so serve never
        # meets it.
        ended = subprocess.Popen(["true"])
        ended.wait()
        left = m / ".orchestration/work/suite/0123456789ab-left/checkout"
        left.parent.mkdir(parents=True)
        sh("git", "worktree", "add", "--detach", "-q", str(left), "HEAD", cwd=m)
        (left.parent / "owner.json").write_text(json.dumps({"pid": ended.pid, "commit": "0123456789ab"}))
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: passes(fx), "a first pass")
        self.assertFalse(left.parent.exists(), "the stale suite checkout outlived the supervisor's start")
        self.assertNotIn("must not contain a checkout", (fx.tmp / "flow-log/FX-1.supervisor.serve.log").read_text(),
                         "serve started beside the stale suite checkout")
        # A lead-wait listening from here wakes on the blocker the supervisor journals once serve won't stay up.
        calm = ("--load-multiple", "1000000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2 ** 62))
        waiting = subprocess.Popen([sys.executable, "-B", str(fx.tool), "lead-wait", "--after",
                                    str(record(fx)["journal"][-1]["id"]), "--timeout", "300", "--poll", "0.5", *calm],
                                   cwd=m, env=fx.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (waiting.poll() is None and waiting.kill(), waiting.communicate()))
        serve = lambda: next(child["pid"] for child in settled_lock(fx)["children"] if child["name"] == "serve")
        for _ in range(3):
            before = serve()
            os.kill(before, signal.SIGKILL)
            wait_for(lambda: serve() != before and alive(serve()), "serve to be restarted", 30)
        # Three exits in the window: a fourth rests until a pass's interval has gone by since the last restart.
        before = serve()
        os.kill(before, signal.SIGKILL)
        time.sleep(1.5)
        self.assertEqual(serve(), before, "a child that won't stay up was restarted at once")
        wait_for(lambda: serve() != before and alive(serve()), "serve to be restarted after its rest", 30)
        seen = len(passes(fx))
        flapping = wait_for(lambda: [p for p in passes(fx)[seen:] if any("serve won't stay up" in item["text"]
                                                                         for item in p.get("needsYou", []))],
                            "a pass reporting serve won't stay up", 60)
        self.assertTrue(flapping)
        self.assertTrue(alive(settled_lock(fx)["pid"]), "a child that won't stay up ended the supervisor")
        recorded = wait_for(lambda: [e for e in record(fx)["journal"] if e["kind"] == "blocker.recorded"
                                     and "serve won't stay up" in e["data"]["text"]], "the flap's blocker", 60)
        self.assertEqual(len(recorded), 1, recorded)
        self.assertIn(str(fx.tmp / "flow-log/FX-1.supervisor.serve.log"), recorded[0]["data"]["text"])
        out, err = waiting.communicate(timeout=120)
        self.assertEqual(waiting.returncode, 0, out + err)
        woke = json.loads(out)
        self.assertEqual(woke["woke"], "event", woke)
        self.assertIn(recorded[0]["id"], [event.get("id") for event in woke["events"]], woke)
        # While serve flaps, its "won't stay up" item stands for that blocker: the lead sees it once.
        later = wait_for(lambda: [p for p in passes(fx) if p.get("blockers") is not None
                                  and any("serve won't stay up" in item["text"] for item in p.get("needsYou", []))
                                  and p["startedAt"] > recorded[0]["at"]], "a pass after the blocker", 60)
        said = [item["text"] for item in later[-1]["needsYou"]]
        self.assertEqual(len([text for text in said if "serve won't stay up" in text]), 1, said)
        self.assertFalse([text for text in said if f"Blocker {recorded[0]['id']}" in text], said)
        # A restart that fails is logged, and the supervisor carries on.
        binding_path = m / ".agents/orchestration.json"
        good = binding_path.read_text()
        binding = json.loads(good)
        binding["state"]["renderers"] = "not a list"
        binding_path.write_text(json.dumps(binding))
        live = next(child["pid"] for child in settled_lock(fx)["children"] if child["name"] == "live")
        os.kill(live, signal.SIGKILL)
        log = fx.tmp / "flow-log/FX-1.supervisor.live.log"
        wait_for(lambda: "restart failed" in log.read_text(), "the failed restart to be logged", 60)
        self.assertTrue(alive(settled_lock(fx)["pid"]), "a failed restart ended the supervisor")
        binding_path.write_text(good)

    def test_lead_close_stops_a_running_supervisor_after_its_pass(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: passes(fx), "a first pass")
        first, live = lock_of(fx), live_of(fx)
        self.assertEqual(listeners(live["port"]), [live["pid"]])
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", "--without-compounding", "an early close, with work still open", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"stopped the supervisor (pid {first['pid']}) after its pass", out)
        status = status_of(fx.tmp / "record")
        self.assertEqual((status["pid"], status["state"], status["why"]), (first["pid"], "stopped", "held"))
        # The view last, by its recorded pid: after the final render and the archive.
        done = [line for line in out.splitlines() if line.startswith("  done: ")]
        self.assertEqual(done[-1], f"  done: stopped the live view (pid {live['pid']}) on port {live['port']}")
        self.assertFalse(alive(live["pid"]))
        self.assertFalse(answers(live["port"]), "something still listens on the view's port")
        for pid in [first["pid"], *(child["pid"] for child in first["children"])]:
            wait_for(lambda: not alive(pid), f"process {pid} to stop", 30)
        self.assertIn("supervisor: stopped; the delivery is closed. Archive", out)
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 2, out)
        self.assertIn("the delivery is closed: lead-close closed it", out)

    def test_a_supervisor_that_closes_the_delivery_stops(self) -> None:
        fx = self.fixture()
        m = fx.main
        path = m / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["finish"] = []
        path.write_text(json.dumps(d, indent=2))
        commit(m, "FX-1: no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        wait_for(lambda: kinds(fx, "candidate.merged"), "serve merging FX-2")
        first = lock_of(fx)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        # While it runs, every lead command and doctor say what the close waits on now: the latest pass, not the first.
        # lead-init seeded lane-2 assigned to FX-3, so its lane holds the close beside the story until FX-3 is removed.
        latest = lambda p: p.get("closeHeldBy") == ["not handed off: FX-3", "lanes not idle or done: lane-2",
                                                    "the compound-learning decision"]
        wait_for(lambda: passes(fx) and latest(passes(fx)[-1]), "a pass held only by FX-3, its lane and the decision")
        code, out = fx.flow("lead-brief", cwd=m)
        # lane-2, seeded assigned to FX-3, still needs the lead to listen, which the status line says first.
        self.assertIn(f"supervisor: running (pid {first['pid']}); live view {first['address']}; the lead isn't listening: "
                      "no lead-wait runs while lane-2 (assigned). The close waits on: not handed off: FX-3", out)
        code, out = fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=m)
        row = next(line for line in out.splitlines() if "delivery supervisor:" in line)
        self.assertIn("The close waits on: not handed off: FX-3", row)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        live = live_of(fx)
        self.assertEqual(listeners(live["port"]), [live["pid"]])
        wait_for(lambda: (fx.tmp / "flow-log/FX-1.closed.json").exists(), "the supervisor to close the delivery")
        for pid in [first["pid"], *(child["pid"] for child in first["children"])]:
            wait_for(lambda: not alive(pid), f"process {pid} to stop once the delivery closed", 30)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1)
        status = status_of(fx.tmp / "record")
        self.assertEqual((status["pid"], status["state"], status["why"]), (first["pid"], "stopped", "close"))
        self.assertFalse(answers(live["port"]), "something still listens on the view's port")
        log = (fx.tmp / "flow-log/FX-1.supervisor.log").read_text()
        stopped = log.index(f"supervisor: stopped the live view (pid {live['pid']}) on port {live['port']}")
        self.assertLess(log.index("supervisor: drew the views and copied the record one last time"), stopped,
                        "the view was stopped before the final render")



@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class KeptFixtureRestoreTests(unittest.TestCase):
    """A delivery built once and put back for each case: what a case starts and what it changes never reaches the
    next. Each case finds the delivery as it was built, starts a supervisor that keeps its queue's serve and its live
    view running, and breaks the delivery. Before the next case's copy goes back into the folder, the processes the
    case left, found by the folder from the process table rather than from the locks the cleanup reads, are gone,
    and so is every pid the process table showed for the folder while the case ran. The cases are alike, so they hold
    in any order. A case's later passes get the same build put back again through `kept_again`, closing what the pass
    before left running, or closing nothing when it left nothing running."""

    run_quietly = True
    # (folder, the pids `case_processes` found, its rows) for each case that left a supervisor running.
    left: list = []

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        cls.left = []
        cls.addClassCleanup(cls.assert_nothing_left)

    @classmethod
    def assert_nothing_left(cls) -> None:
        """After the last case's cleanup, what it started is gone too: no restore follows it to check."""
        still = [(folder, pid) for folder, pids, _ in cls.left for pid in pids if pid_alive(pid)]
        found = [row for folder, _, _ in cls.left for row in case_processes(folder)]
        stop_pids(found)
        if still or found:
            raise AssertionError(f"the last case left its supervisor running: {still} {found}")

    def fixture(self) -> Fixture:
        """Put back over the folder the last case or pass used, through `kept_again`: the check runs as its copy
        starts."""
        real = shutil.copytree

        def checked(source, destination, *args, **kwargs):
            for folder, pids, rows in self.left:
                if Path(destination) == folder:
                    alive = [pid for pid in pids if pid_alive(pid)]
                    found = case_processes(folder)
                    stop_pids(found)
                    self.assertEqual((alive, found), ([], []),
                                     f"the restore copies over a folder whose case left these running: {rows}")
            return real(source, destination, *args, **kwargs)

        with mock.patch.object(shutil, "copytree", checked):
            return kept_again(self, self.build_fixture)

    def build_fixture(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        supervised(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx

    def as_built(self, fx: Fixture) -> None:
        self.assertFalse((fx.main / "src/broken.txt").exists(), "an earlier case's change was left in the folder")
        self.assertTrue((fx.main / ".agents/run-delivery.json").exists(), "an earlier case's removal was left")
        self.assertNotIn("FX_BROKEN", fx.env, "an earlier case's environment was left")
        self.assertEqual(lock_of(fx), {}, "an earlier case's supervisor lock was left")
        self.assertEqual(case_processes(fx.tmp), [], "an earlier case's processes run in the folder")
        self.assertEqual(sh("git", "status", "--porcelain", cwd=fx.main).stdout, "", "an earlier case left changes")
        self.assertEqual([e["kind"] for e in kinds(fx, "delivery.closed")], [])

    def leave_running_and_break(self, fx: Fixture, before_check=None) -> None:
        """`before_check`, given, sees the rows the folder found before the check reads which still run."""
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        children = wait_for(lambda: len((settled_lock(fx).get("children") or [])) == 2 and settled_lock(fx)["children"],
                            "the supervisor's serve and live view", 60)
        self.assertEqual(sorted(child["name"] for child in children), ["live", "serve"])
        seen: list = []

        def all_three() -> list | None:
            seen[:] = case_processes(fx.tmp)
            # A row cuts its command short, so each script is read from the full command of the pid it names.
            commands = [subprocess.run(["ps", "-o", "command=", "-p", row.split(" ", 1)[0]], capture_output=True,
                                       text=True).stdout for row in seen]
            return seen if all(any(script in command for command in commands) for script in SUPERVISOR_SCRIPTS) else None

        try:
            rows = wait_for(all_three, "the supervisor, its queue and its live view in the process table", 60)
        except AssertionError as error:
            raise AssertionError(f"{error}; found {seen}") from None
        if before_check is not None:
            before_check(rows)
        recorded = [lock_of(fx)["pid"], *(child["pid"] for child in children)]
        # What the restore checks are the pids the folder found, not the ones the lock records: the cleanup reads the
        # lock, and a check that read it too would miss what the cleanup misses.
        # A pass also starts short-lived renders, so a row the table showed may have exited since. The restore checks
        # every pid still running now, and the lock's three must be among them.
        rows = [row for row in rows if pid_alive(int(row.split(" ", 1)[0]))]
        pids = [int(row.split(" ", 1)[0]) for row in rows]
        self.assertTrue(set(recorded) <= set(pids), (recorded, rows))
        type(self).left.append((fx.tmp, pids, rows))
        self.break_it(fx)

    def break_it(self, fx: Fixture) -> None:
        (fx.main / "src/broken.txt").write_text("broken\n")
        (fx.main / ".agents/run-delivery.json").unlink()
        fx.env["FX_BROKEN"] = "1"

    def test_a_case_finds_the_delivery_as_built_and_leaves_it_running_and_broken(self) -> None:
        fx = self.fixture()
        self.as_built(fx)
        self.leave_running_and_break(fx)

    def test_a_second_case_finds_the_delivery_as_built_and_leaves_it_running_and_broken(self) -> None:
        fx = self.fixture()
        self.as_built(fx)
        self.leave_running_and_break(fx)

    def test_a_third_case_finds_the_delivery_as_built_and_leaves_it_running_and_broken(self) -> None:
        fx = self.fixture()
        self.as_built(fx)
        self.leave_running_and_break(fx)

    def test_a_short_lived_child_that_exits_before_the_check_is_left_out_of_what_the_restore_checks(self):
        fx = self.fixture()
        self.as_built(fx)
        # As a supervisor pass's own render is: a child in the case's folder, named as one, that exits on its own.
        go = fx.tmp / "child-may-exit"
        child = subprocess.Popen([sys.executable, "-c", "import os, sys, time\nwhile not os.path.exists(sys.argv[1]): "
                                  "time.sleep(0.05)", str(go), str(fx.tmp / "render_state.py")], cwd=fx.main)
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))

        def exits(rows: list) -> None:
            self.assertIn(str(child.pid), [row.split(" ", 1)[0] for row in rows], "the folder never found the child")
            go.write_text("")
            child.wait(timeout=30)

        self.leave_running_and_break(fx, before_check=exits)
        self.assertNotIn(child.pid, type(self).left[-1][1])
        self.assertTrue(type(self).left[-1][1], "the supervisor's own pids are still what the restore checks")

    def test_each_pass_of_a_loop_finds_the_delivery_as_built_after_the_one_before_left_it_running_and_broken(self):
        folders = []
        for turn in (1, 2):
            with self.subTest(turn=turn):
                fx = self.fixture()
                folders.append(fx.tmp)
                self.as_built(fx)
                self.leave_running_and_break(fx)
        self.assertEqual(folders[0], folders[1], "the later pass got a new build beside the first")

    def test_a_pass_after_one_that_left_nothing_running_still_finds_the_delivery_as_built(self):
        folders = []
        for turn in (1, 2):
            with self.subTest(turn=turn):
                fx = self.fixture()
                folders.append(fx.tmp)
                self.as_built(fx)
                self.assertEqual(case_processes(fx.tmp), [])
                self.break_it(fx)  # changed, with nothing running to close
        self.assertEqual(folders[0], folders[1], "the later pass got a new build beside the first")


class SupervisorNodeTests(unittest.TestCase):
    """lead-run, --resume included, refuses a Node below the runtime's nodeMinimum first on its PATH, or none, with no
    nvm Node that meets it, before it takes the lock, stops anything or starts a child; a supervisor records its Node in
    its lock, and doctor --delivery judges it. A running supervisor keeps the machine awake, and starts again on a
    generation applied while it runs."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self) -> Fixture:
        """Built once and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture)

    def build_fixture(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        code, out = fx.flow("lead-init", cwd=fx.main, env=node_environment(fx, fx.env, "22.6.0"))
        self.assertEqual(code, 0, out)
        return fx

    def supervisor_row(self, fx: Fixture) -> tuple[str, str]:
        code, out = fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=fx.main,
                            env=node_environment(fx, fx.env, "22.6.0"))
        line = next(l for l in out.splitlines() if "delivery supervisor:" in l)
        status, said = line.split(None, 1)
        return status, said.split("delivery supervisor: ", 1)[1]

    def test_lead_run_refuses_a_node_below_the_minimum_or_none_before_the_lock_or_a_child(self) -> None:
        fx = self.fixture()
        lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
        for node, said in (("20.0.0", "Node 20.0.0 is below the runtime's nodeMinimum 22.6.0: it is "
                                      f"{fx.tmp / 'stubs/node-20.0.0-python-None/node'}, the first node on PATH, from "
                                      f"the PATH entry {fx.tmp / 'stubs/node-20.0.0-python-None'}, and no nvm Node "
                                      "meets it"),
                           (None, "no node on PATH or in nvm, and the runtime needs Node 22.6.0")):
            for argv in (["lead-run"], ["lead-run", "--resume"]):
                with self.subTest(node=node, argv=argv):
                    code, out = fx.flow(*argv, cwd=fx.main, env=node_environment(fx, running(fx), node, nvm=None))
                    self.assertEqual(code, 2, out)
                    self.assertIn(f"{' '.join(argv)} refuses: {said}", out)
                    self.assertIn("fix: install Node 22.6.0 or newer, through nvm", out)
                    self.assertFalse(lock.exists(), f"the lock was taken: {out}")
                    self.assertEqual(sorted(p.name for p in (fx.tmp / "flow-log").glob("FX-1.supervisor*")), [], out)

    def test_a_supervisor_records_its_node_and_resume_below_the_minimum_stops_nothing(self) -> None:
        fx = self.fixture()
        good = node_environment(fx, running(fx), "22.6.0")
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=good)
        self.assertEqual(code, 0, out)
        lock_address(fx)
        first = settled_lock(fx)
        stub = fx.tmp / "stubs/node-22.6.0-python-None/node"
        self.assertEqual(first["node"], {"path": str(stub), "version": "22.6.0"})
        status, said = self.supervisor_row(fx)
        self.assertEqual(status, "ok", said)
        self.assertIn(f"running (pid {first['pid']}); live view {first['address']}; Node 22.6.0 at {stub}", said)
        # Killed, it leaves its children and its live view; a resume with an old Node stops none of them.
        os.kill(first["pid"], signal.SIGKILL)
        wait_for(lambda: not alive(first["pid"]), "the supervisor to die")
        children = {child["name"]: child["pid"] for child in first["children"]}
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main,
                            env=node_environment(fx, running(fx), "20.0.0", nvm=None))
        self.assertEqual(code, 2, out)
        self.assertIn("lead-run --resume refuses: Node 20.0.0 is below the runtime's nodeMinimum 22.6.0", out)
        self.assertNotIn("stopped", out)
        self.assertTrue(all(alive(pid) for pid in children.values()), children)
        self.assertEqual(lock_of(fx)["pid"], first["pid"], "a supervisor started")
        with urllib.request.urlopen(first["address"], timeout=10) as page:
            self.assertEqual(page.status, 200)
        # With the Node put right, the resume stops what the killed one left, starts again and adopts the view.
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=good)
        self.assertEqual(code, 0, out)
        view = children.pop("live")
        for pid in children.values():
            wait_for(lambda: not alive(pid), f"orphan {pid} to stop", 30)
        self.assertEqual(live_of(fx)["pid"], view)
        # The resumed supervisor rewrites its lock as it starts each child, so a single read can land on it empty.
        self.assertEqual(lock_address(fx), first["address"])

    def test_it_keeps_the_machine_awake_and_starts_again_on_a_generation_applied_while_it_runs(self) -> None:
        fx = self.fixture()
        # A caffeinate that notes how it was asked, then waits on the pid it was given, as the real one does.
        awake = fx.tmp / "caffeinate.log"
        stubs = fx.tmp / "stubs/caffeinate"
        stubs.mkdir(parents=True)
        (stubs / "caffeinate").write_text(f'#!/bin/sh\necho "$*" >> {shlex.quote(str(awake))}\n'
                                          'while kill -0 "$3" 2>/dev/null; do sleep 0.2; done\n')
        (stubs / "caffeinate").chmod(0o755)
        env = node_environment(fx, running(fx), "22.6.0")
        env["PATH"] = f"{stubs}{os.pathsep}{env['PATH']}"
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=env)
        self.assertEqual(code, 0, out)
        first = settled_lock(fx)
        held = lambda pid: awake.exists() and f"-i -w {pid}" in awake.read_text().splitlines()
        if sys.platform == "darwin":
            wait_for(lambda: held(first["pid"]), "the supervisor to hold caffeinate", 30)
        pinned = record(fx)["state"]["meta"].get("writerGeneration")
        # A release applied while it runs: another generation, with its receipt naming the running one as previous,
        # and `.agent-skills/current` moved to it in one step, as the lifecycle does.
        applied = fx.tmp / "applied/.agent-skills"
        receipt = json.loads((fx.main / ".agent-skills/active.json").read_text())
        name = "f" * 64
        shutil.copytree(self.generation, applied / "generations" / name, symlinks=True)
        moved = {**receipt, "generation": name, "previous": {key: receipt[key] for key in ("files", "generation",
                                                                                          "release")}}
        for path in (applied / "active.json", fx.main / ".agent-skills/active.json"):
            path.write_text(json.dumps(moved, indent=2) + "\n")
        swap = fx.main / ".agent-skills/current.next"
        swap.symlink_to(applied / "generations" / name)
        os.replace(swap, fx.main / ".agent-skills/current")
        # It stops, its children with it, and the new generation's supervisor takes the lock and the view's address.
        log = fx.tmp / "flow-log/FX-1.supervisor.log"
        try:
            second = wait_for(lambda: (lambda lock: lock if lock.get("pid") not in (None, first["pid"])
                                       and lock.get("address") else None)(lock_of(fx)),
                              "a supervisor on the applied generation", 120)
        except AssertionError as error:
            raise AssertionError(f"{error}; its log ends: {log.read_text()[-3000:]}") from None
        wait_for(lambda: not alive(first["pid"]), "the first supervisor to exit", 60)
        for child in first["children"]:
            if child["name"] != "live":
                wait_for(lambda: not alive(child["pid"]), f"the first supervisor's {child['name']} to stop", 30)
        self.assertEqual(second["address"], first["address"])
        command = subprocess.run(["ps", "-o", "command=", "-p", str(second["pid"])], capture_output=True, text=True)
        target = (applied / "generations" / name).resolve()
        self.assertIn(f" {target / 'skills/run-delivery/scripts/run_delivery.py'} ", command.stdout)
        wait_for(lambda: live_of(fx).get("renderState") == str(target / "skills/orchestrate-work/scripts/render_state.py"),
                 "the live view to serve from the applied generation", 60)
        log = log.read_text()
        self.assertIn(f"now resolves to {name}, not {self.generation.name}: stopping to start again on it", log)
        self.assertIn("lead-upgrade-writer --expected", log)
        # The pin already named the applied archive, which the copy shares: the transition left it, and the record,
        # as they were, and the new supervisor writes the record as the old one did.
        self.assertEqual(record(fx)["state"]["meta"].get("writerGeneration"), pinned)
        count = len(passes(fx))
        wait_for(lambda: len(passes(fx)) > count, "a pass on the applied generation", 60)
        if sys.platform == "darwin":
            wait_for(lambda: held(second["pid"]), "the new supervisor to hold caffeinate", 30)

    def test_doctor_marks_a_recorded_node_below_the_minimum_wrong_and_none_recorded_warn(self) -> None:
        fx = self.fixture()
        lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        cases = [
            ({"node": {"path": "/old/bin/node", "version": "20.0.0"}}, "wrong",
             "it runs Node 20.0.0 at /old/bin/node, below the runtime's nodeMinimum 22.6.0; fix: stop it (pid"),
            ({"node": None}, "wrong", "it runs with no node on its PATH, and the runtime needs Node 22.6.0; fix:"),
            ({}, "warn", "it recorded no Node, as an older generation's supervisor doesn't; fix: stop it (pid"),
            ({"node": {"path": "/new/bin/node", "version": "100.0.0"}}, "ok", "Node 100.0.0 at /new/bin/node"),
        ]
        for recorded, status, said in cases:
            with self.subTest(recorded=recorded):
                holder = subprocess.Popen([sys.executable, "-B", "-c", HOLDER, str(lock), json.dumps(
                    {"pid": os.getpid(), "startedAt": "2026-01-01T00:00:00Z", "address": "http://127.0.0.1:1/",
                     "children": [], **recorded})], stdout=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(holder.stdout.readline().strip(), "holding")
                    found, words = self.supervisor_row(fx)
                finally:
                    holder.kill()
                    holder.wait()
                    holder.stdout.close()
                self.assertEqual(found, status, words)
                self.assertIn(said, words)
                if status != "ok":
                    self.assertIn("lead-run --resume", words)


def tool_module(name: str):
    """run_delivery.py from this tree, imported under its own name."""
    path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


class LivePortTests(unittest.TestCase):
    """Decision 2's port: derived from the repository's top-level path and the delivery key, until one is recorded."""

    def setUp(self) -> None:
        self.module = tool_module("run_delivery_for_live_port")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)

    def test_the_port_is_derived_from_the_path_and_the_key_until_one_is_recorded(self) -> None:
        derive = self.module.derived_live_port
        # sha256("<path>\0<key>"), first eight bytes big-endian, modulo 10000, plus 20000.
        self.assertEqual(derive("/fixture/one", "FX-1"), 24756)
        self.assertEqual(derive("/fixture/two", "FX-1"), 24737)
        # Two deliveries in one checkout each derive their own.
        self.assertEqual(derive("/fixture/one", "FX-2"), 22114)
        wanted = self.module.wanted_live_port
        self.assertEqual(wanted(self.state, "/fixture/one", "FX-1"), 24756)
        self.assertEqual(wanted(self.state, "/fixture/one", "FX-1"), 24756, "deriving again moved the port")
        # A recorded port, as after a fallback, is asked for before the derived one.
        (self.state / "live.json").write_text(json.dumps({"port": 51234, "pid": 4242}))
        self.assertEqual(wanted(self.state, "/fixture/one", "FX-1"), 51234)
        for broken in ({"port": 0, "pid": 4242}, {"port": 51234, "pid": 1}, {"port": True, "pid": 4242}, []):
            with self.subTest(broken=broken):
                (self.state / "live.json").write_text(json.dumps(broken))
                self.assertEqual(wanted(self.state, "/fixture/one", "FX-1"), 24756)

    def test_only_zero_is_taken_from_the_environment(self) -> None:
        for value, port in (("", None), ("0", 0), (" 0 ", 0)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"RUN_DELIVERY_LIVE_PORT": value}):
                self.assertEqual(self.module.live_port_setting(), port)
        with mock.patch.dict(os.environ, {"RUN_DELIVERY_LIVE_PORT": "24756"}):
            with self.assertRaisesRegex(self.module.Stop, "it takes 0 alone"):
                self.module.live_port_setting()


class LiveViewStopTests(unittest.TestCase):
    """stop_view stops live.json's pid only while it runs the live view: a pid the host has given to another process
    is left alone. Each process here is started detached, as a view outlives what started it, so none is this case's
    child and none lingers as one."""

    def setUp(self) -> None:
        self.module = tool_module("run_delivery_for_live_stop")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)

    def detached(self, *argv: str) -> int:
        pid = int(subprocess.run(["sh", "-c", '"$@" >/dev/null 2>&1 & echo $!', "sh", *argv], capture_output=True,
                                 text=True, check=True).stdout.strip())
        def stop() -> None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        self.addCleanup(stop)
        # Until the background shell has handed the pid to the program itself.
        expected = "render_state.py" if any(arg.endswith("render_state.py") for arg in argv) else argv[0]
        command = lambda: subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        wait_for(lambda: expected in command(), f"{expected} to run as pid {pid}", 10)
        return pid

    def test_a_recorded_pid_that_no_longer_runs_the_view_is_left_alone_and_one_that_does_is_stopped(self) -> None:
        other = self.detached("sleep", "300")
        (self.state / "live.json").write_text(json.dumps({"port": 24756, "pid": other}))
        said = self.module.stop_view(self.state)
        self.assertEqual(said, f"left pid {other} alone: live.json names it, but it no longer runs the live view")
        time.sleep(0.5)
        self.assertTrue(alive(other), "a pid that isn't the view was signalled")
        # A process that runs a render_state.py live is the view: stopped by that pid.
        script = self.state / "render_state.py"
        script.write_text("import time\ntime.sleep(300)\n")
        view = self.detached(sys.executable, "-B", str(script), "live", "--dir", str(self.state))
        (self.state / "live.json").write_text(json.dumps({"port": 24756, "pid": view}))
        self.assertEqual(self.module.stop_view(self.state), f"stopped the live view (pid {view}) on port 24756")
        self.assertFalse(alive(view))
        self.assertTrue(alive(other))


def live_of(fx: Fixture) -> dict:
    path = fx.tmp / "record/live.json"
    return json.loads(path.read_text()) if path.exists() else {}


def status_of(folder: Path) -> dict:
    path = folder / "supervisor.json"
    return json.loads(path.read_text()) if path.exists() else {}


def page_of(address: str) -> str:
    with urllib.request.urlopen(address, timeout=10) as page:
        return page.read().decode("utf-8")


def banner_of(address: str) -> str | None:
    with urllib.request.urlopen(address + "supervisor", timeout=10) as answer:
        return json.loads(answer.read())["banner"]


def port_of(address: str) -> int:
    return int(address.rstrip("/").rsplit(":", 1)[1])


def listeners(port: int) -> list[int]:
    found = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout
    return sorted(int(pid) for pid in found.split() if pid.isdigit())


def answers(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def without_live_port(env: dict[str, str]) -> dict[str, str]:
    """The environment with no RUN_DELIVERY_LIVE_PORT: the view asks for its recorded port, else the derived one."""
    return {key: value for key, value in env.items() if key != "RUN_DELIVERY_LIVE_PORT"}


# Listens on 127.0.0.1:<port> until stopped, as another delivery's server or anything else on the port would.
HOLD_PORT = r"""
import socket, sys, time
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1])))
s.listen()
print("listening", flush=True)
time.sleep(300)
"""


class LiveViewAddressTests(unittest.TestCase):
    """The live view runs in a session of its own, keeps one address across supervisor restarts, and says why the
    supervisor is down. Cases that bind a derived or recorded port run here, serially."""

    run_serially = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self) -> Fixture:
        """Built once and put back for each case: see `kept_fixture`. A case's derived port comes from its folder's
        path, which the copy put back keeps."""
        return kept_fixture(self, self.build_fixture)

    def build_fixture(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        return fx

    def started(self, argv: list[str], **kwargs) -> subprocess.Popen:
        """A process the case starts and stops itself, by the pid it holds."""
        proc = subprocess.Popen(argv, start_new_session=True, **kwargs)
        self.addCleanup(stop_and_reap, proc)
        return proc

    def hold(self, port: int) -> subprocess.Popen:
        holder = self.started([sys.executable, "-B", "-c", HOLD_PORT, str(port)], stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "listening")
        holder.stdout.close()
        return holder

    def stop_supervisor(self, fx: Fixture, sig: int = signal.SIGTERM) -> int:
        """Signal the supervisor's process group, as a stop does, and wait until it is gone. Returns its pid."""
        pid = settled_lock(fx)["pid"]
        os.killpg(pid, sig)
        wait_for(lambda: not alive(pid), f"the supervisor (pid {pid}) to stop", 30)
        return pid

    def stop_view(self, fx: Fixture) -> int:
        """Stop the view live.json names, by that pid, and wait until it is gone and its port is free."""
        live = live_of(fx)
        os.kill(live["pid"], signal.SIGTERM)
        wait_for(lambda: not alive(live["pid"]) and not answers(live["port"]), "the view to stop", 30)
        return live["pid"]

    def test_a_restart_keeps_the_address_and_the_view_and_the_view_says_why_the_supervisor_is_down(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        first, live = settled_lock(fx), live_of(fx)
        view, address = live["pid"], first["address"]
        self.assertEqual(live["address"], address)
        self.assertEqual(live["port"], port_of(address))
        self.assertEqual(listeners(live["port"]), [view])
        self.assertNotEqual(os.getpgid(view), first["pid"], "the view runs in the supervisor's group")
        self.assertEqual(live["renderState"],
                         str((self.generation / "skills/orchestrate-work/scripts/render_state.py").resolve()))
        status = status_of(fx.tmp / "record")
        self.assertEqual((status["pid"], status["state"]), (first["pid"], "running"))
        self.assertIsNone(banner_of(address))
        self.assertNotIn("The supervisor", page_of(address))
        # Stopped on a named signal: recorded, and the same view says so in a person's words, with when and that the lead
        # restarts them; the command and the pid stay in the lead's own status line.
        self.stop_supervisor(fx)
        status = status_of(fx.tmp / "record")
        self.assertEqual((status["pid"], status["state"], status["why"], status["signal"]),
                         (first["pid"], "stopped", "signal", "SIGTERM"))
        said = banner_of(address)
        self.assertTrue(said.startswith("Updates stopped on "), said)
        self.assertTrue(said.endswith(" UTC: they were stopped from outside. The lead restarts them."), said)
        self.assertNotIn("lead-run", said)
        self.assertNotIn(str(first["pid"]), said)
        self.assertIn(html.escape(said), page_of(address))
        # Every lead command's line names the address while the view serves.
        down = f"supervisor: down (it received SIGTERM); live view {address}; restart it with "
        code, out = fx.flow("lead-reconcile", cwd=m)
        self.assertIn(down, out)
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(down, out)
        hand_off(fx, "FX-2", "lane-1", assign=False)
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(down, out)
        # A resume keeps the address, and the view is the same process.
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertIn(f"supervisor: running; live view {address}", out)
        second = settled_lock(fx)
        self.assertNotEqual(second["pid"], first["pid"])
        self.assertEqual(second["address"], address)
        self.assertEqual(live_of(fx)["pid"], view)
        self.assertEqual(listeners(port_of(address)), [view])
        self.assertIn({"name": "live", "pid": view}, second["children"])
        self.assertEqual(status_of(fx.tmp / "record")["state"], "running")
        self.assertIsNone(banner_of(address))
        # SIGHUP and SIGINT are recorded the same way, each named in the record; the banner says, for people, that they
        # were stopped from outside; the view stays and is adopted again.
        for sig, name in ((signal.SIGHUP, "SIGHUP"), (signal.SIGINT, "SIGINT")):
            with self.subTest(signal=name):
                stopped = self.stop_supervisor(fx, sig)
                status = status_of(fx.tmp / "record")
                self.assertEqual((status["pid"], status["state"], status["why"], status["signal"]),
                                 (stopped, "stopped", "signal", name))
                self.assertIn(": they were stopped from outside. The lead restarts them.", banner_of(address))
                code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
                self.assertEqual(code, 0, out)
                self.assertEqual((live_of(fx)["pid"], settled_lock(fx)["address"]), (view, address))

    def test_a_supervisor_never_started_reads_not_started(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", "--no-supervisor", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertFalse((fx.tmp / "record/supervisor.json").exists())
        code, out = fx.flow("lead-reconcile", cwd=m)
        line = next(l for l in out.splitlines() if l.startswith("supervisor:"))
        self.assertTrue(line.startswith("supervisor: down (not started); restart it with "), line)
        self.assertNotIn("live view", line)

    def test_a_killed_group_leaves_the_view_and_a_dead_or_deaf_view_is_replaced_without_a_signal(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        address, view = settled_lock(fx)["address"], live_of(fx)["pid"]
        # SIGKILL to the whole group: the supervisor records nothing, and its view still serves the same address.
        self.stop_supervisor(fx, signal.SIGKILL)
        self.assertTrue(alive(view))
        self.assertEqual(listeners(port_of(address)), [view])
        self.assertEqual(status_of(fx.tmp / "record")["state"], "running")
        said = banner_of(address)
        self.assertEqual(said, "Updates stopped without warning. The lead restarts them.")
        self.assertIn(html.escape(said), page_of(address))
        code, out = fx.flow("lead-reconcile", cwd=m)
        self.assertIn(f"supervisor: down (stopped without recording why); live view {address}; restart it with ", out)
        # The view gone too: the line names no address.
        self.stop_view(fx)
        code, out = fx.flow("lead-reconcile", cwd=m)
        line = next(l for l in out.splitlines() if l.startswith("supervisor:"))
        self.assertTrue(line.startswith("supervisor: down (stopped without recording why); restart it with "), line)
        self.assertIn("lead-run --resume", line)
        self.assertNotIn("live view", line)
        # live.json naming a pid that runs but doesn't listen on its port: a new view, and that pid is never signalled.
        deaf = self.started(["sleep", "300"])
        record = live_of(fx)
        (fx.tmp / "record/live.json").write_text(json.dumps({**record, "pid": deaf.pid}))
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        new = live_of(fx)
        self.assertNotEqual(new["pid"], deaf.pid)
        self.assertEqual(listeners(new["port"]), [new["pid"]])
        self.assertIsNone(deaf.poll(), "the deaf pid was signalled")
        log = (fx.tmp / "flow-log/FX-1.supervisor.log").read_text()
        self.assertIn(f"live.json's pid {deaf.pid} runs but doesn't listen on port {record['port']}", log)

    def test_a_retargeted_generation_replaces_the_view_on_its_port_and_the_same_one_is_adopted(self) -> None:
        fx = self.fixture()
        m = fx.main
        other = fx.tmp / "generation-b" / self.generation.name
        shutil.copytree(self.generation, other, symlinks=True)
        link = m / ".agent-skills/current"
        through = link / "skills/run-delivery/scripts/run_delivery.py"
        code, out = fx.flow("lead-init", cwd=m, tool=through, env=running(fx))
        self.assertEqual(code, 0, out)
        address, first = settled_lock(fx)["address"], live_of(fx)
        # Not retargeted: the resumed supervisor adopts the same view.
        self.stop_supervisor(fx)
        code, out = fx.flow("lead-run", "--resume", cwd=m, tool=through, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertEqual(live_of(fx)["pid"], first["pid"])
        self.assertEqual(settled_lock(fx)["address"], address)
        # Retargeted: the view of the old generation is stopped by its pid and replaced on the same port.
        self.stop_supervisor(fx)
        link.unlink()
        link.symlink_to(other)
        code, out = fx.flow("lead-run", "--resume", cwd=m, tool=through, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertIn(f"supervisor: running; live view {address}", out)
        second = live_of(fx)
        self.assertNotEqual(second["pid"], first["pid"])
        wait_for(lambda: not alive(first["pid"]), "the old generation's view to stop", 30)
        self.assertEqual(second["port"], first["port"])
        self.assertEqual(second["renderState"], str((other / "skills/orchestrate-work/scripts/render_state.py").resolve()))
        self.assertEqual(listeners(second["port"]), [second["pid"]])
        self.assertEqual(settled_lock(fx)["address"], address)

    def test_a_recorded_port_is_kept_and_a_held_one_falls_back_to_a_free_port_and_says_who_holds_it(self) -> None:
        fx = self.fixture()
        m = fx.main
        derived = tool_module("run_delivery_for_live_fallback").derived_live_port(str(m.resolve()), "FX-1")
        # A first start on a free port records it, as a fallback would.
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        recorded = live_of(fx)["port"]
        self.assertNotEqual(recorded, derived)
        self.stop_supervisor(fx)
        self.stop_view(fx)
        # With the supervisor and its view both stopped, a restart binds the recorded port, not the derived one.
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=without_live_port(running(fx)))
        self.assertEqual(code, 0, out)
        self.assertEqual(live_of(fx)["port"], recorded)
        self.assertEqual(settled_lock(fx)["address"], f"http://127.0.0.1:{recorded}/")
        self.assertNotIn("it wanted port", out)
        # That port held by another process: a free port, recorded, and said on its output and the next status line.
        self.stop_supervisor(fx)
        self.stop_view(fx)
        holder = self.hold(recorded)
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=without_live_port(running(fx)))
        self.assertEqual(code, 0, out)
        moved = live_of(fx)
        self.assertNotEqual(moved["port"], recorded)
        self.assertEqual(listeners(moved["port"]), [moved["pid"]])
        self.assertEqual(moved["fallback"]["wanted"], recorded)
        self.assertEqual([item["pid"] for item in moved["fallback"]["heldBy"]], [holder.pid])
        words = f"the live view it wanted port {recorded}, held by pid {holder.pid} ("
        self.assertIn(f"supervisor: running; live view {moved['address']}; {words}", out)
        # The supervisor prints this line after its address, which `lead-run` returns on, so it can come later.
        supervisor_log_with(fx, f"the live view serves on {moved['address']}: it wanted port {recorded}, held by pid "
                                f"{holder.pid}")
        code, out = fx.flow("lead-reconcile", cwd=m)
        self.assertIn(f"live view {moved['address']}; {words}", out)
        # Because the new port is recorded, the next restart keeps it.
        self.stop_supervisor(fx)
        self.stop_view(fx)
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=without_live_port(running(fx)))
        self.assertEqual(code, 0, out)
        self.assertEqual(live_of(fx)["port"], moved["port"])

    def test_a_delivery_whose_derived_port_another_delivery_s_view_holds_binds_a_free_one(self) -> None:
        fx = self.fixture()
        m = fx.main
        module = tool_module("run_delivery_for_two_deliveries")
        derived = module.derived_live_port(str(m.resolve()), "FX-1")
        self.assertNotEqual(module.derived_live_port(str(m.resolve()), "FX-2"), derived)
        code, out = fx.flow("lead-init", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        self.stop_supervisor(fx)
        self.stop_view(fx)
        (fx.tmp / "record/live.json").unlink()
        # Another delivery's view, of its own record, serving on the port this delivery derives.
        neighbour = fx.tmp / "neighbour-record"
        shutil.copytree(fx.tmp / "record", neighbour)
        view = self.started([sys.executable, "-B", str(self.generation / "skills/orchestrate-work/scripts/render_state.py"),
                             "live", "--dir", str(neighbour), "--port", str(derived)], stdout=subprocess.PIPE, text=True)
        self.assertTrue(json.loads(view.stdout.readline())["ok"])
        view.stdout.close()
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=without_live_port(running(fx)))
        self.assertEqual(code, 0, out)
        moved = live_of(fx)
        self.assertNotEqual(moved["port"], derived)
        self.assertEqual(moved["fallback"]["wanted"], derived)
        self.assertEqual([item["pid"] for item in moved["fallback"]["heldBy"]], [view.pid])
        self.assertIn(f"it wanted port {derived}, held by pid {view.pid} (", out)
        self.assertIsNone(view.poll(), "the other delivery's view was signalled")


class SettledLockTests(unittest.TestCase):
    """A read during a restart finds the truncated file: the test's reads retry, within their bound."""

    # The race it stages is 0.2 s wide: on a loaded machine, a parallel worker could close it before the plain read.
    run_serially = True

    def fixture(self) -> tuple[types.SimpleNamespace, Path]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        lock = Path(folder.name) / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir()
        lock.write_text("")
        return types.SimpleNamespace(tmp=Path(folder.name)), lock

    def test_a_read_during_a_restart_waits_for_the_write(self) -> None:
        fx, lock = self.fixture()
        writer = threading.Timer(0.2, lock.write_text, ['{"pid": 7, "children": []}'])
        writer.start()
        self.addCleanup(writer.join)
        self.assertEqual(lock_of(fx), {}, "the plain read this guards against no longer finds the race")
        self.assertEqual(settled_lock(fx)["children"], [])

    def test_the_live_view_cases_read_the_lock_only_once_it_is_written(self) -> None:
        # Each of their reads follows a start or a restart, which rewrites the lock: a bare read there can find it empty.
        source = inspect.getsource(LiveViewAddressTests)
        self.assertNotIn("lock_of(", source)
        self.assertIn("settled_lock(fx)", source)

    def test_a_lock_that_stays_empty_fails_within_the_bound(self) -> None:
        fx, lock = self.fixture()
        started = time.monotonic()
        with self.assertRaisesRegex(AssertionError, "stayed empty for 0.2s"):
            settled_lock(fx, seconds=0.2)
        self.assertLess(time.monotonic() - started, 5)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class StopAndWaitTests(unittest.TestCase):
    """`stop_and_wait` against a lock its holder rewrites: held, its record empty at the first stop, as `write_lock`'s
    truncate leaves it, and naming the holder only after. A single stop finds no pid and stops nothing; the helper
    stops again until the holder is gone and the lock is free."""

    # A holder of the case's own, in a session of its own as a supervisor runs: it takes the lock with an empty record,
    # waits for the gate, then records its pid and stays.
    HOLDER = ("import fcntl, json, os, pathlib, sys, time\n"
              "lock, gate = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
              "handle = open(lock, 'a+')\n"
              "fcntl.flock(handle, fcntl.LOCK_EX)\n"
              "handle.seek(0); handle.truncate(); handle.flush()\n"
              "print('held', flush=True)\n"
              "while not gate.exists(): time.sleep(0.01)\n"
              "handle.write(json.dumps({'pid': os.getpid(), 'children': []})); handle.flush()\n"
              "time.sleep(600)\n")

    def test_a_lock_read_between_truncate_and_write_is_stopped_on_a_later_read(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        fx = types.SimpleNamespace(tmp=Path(folder.name))
        lock, gate = fx.tmp / "flow-log/FX-1.supervisor.lock", fx.tmp / "gate"
        lock.parent.mkdir()
        holder = subprocess.Popen([sys.executable, "-B", "-c", self.HOLDER, str(lock), str(gate)],
                                  stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(stop_and_reap, holder)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        holder.stdout.close()
        stops = []
        real = stop_supervisors

        def stop(root: Path) -> None:
            # The gate opens only after the first stop has read the empty record, so that read always finds no pid.
            real(root)
            stops.append(lock.read_text())
            gate.touch()
        with mock.patch(f"{__name__}.stop_supervisors", stop):
            stop_and_wait(fx, seconds=30)
        self.assertEqual(stops[0], "", "the first stop didn't read the empty record")
        self.assertGreater(len(stops), 1, stops)
        self.assertEqual(holder.wait(timeout=30), -signal.SIGKILL)
        self.assertFalse(lock_record(lock)[0])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class HeldRunLockTests(unittest.TestCase):
    """A read of the fullHealth run's lock while it's held and empty, between taking and writing it, retries within its
    bound: the reads SupervisorBackgroundHealthTests makes through run_lock."""

    # Like SettledLockTests, it stages a 0.2 s race.
    run_serially = True

    def held_empty_lock(self) -> tuple[types.SimpleNamespace, Path]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        lock = Path(folder.name) / "flow-log/FX-1.full-health.lock"
        lock.parent.mkdir()
        lock.write_text("")
        holder = open(lock, "a+")  # a second open file: its flock conflicts with run_lock's probe, as a run's would
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        return types.SimpleNamespace(tmp=Path(folder.name)), lock

    def run_lock(self, fx: types.SimpleNamespace, **kwargs) -> dict:
        return SupervisorBackgroundHealthTests.run_lock(self, fx, **kwargs)

    def test_a_read_before_the_run_writes_waits_for_the_write(self) -> None:
        fx, lock = self.held_empty_lock()
        writer = threading.Timer(0.2, lock.write_text, ['{"pid": 7, "head": "h"}'])
        writer.start()
        self.addCleanup(writer.join)
        self.assertEqual(self.run_lock(fx, seconds=0), {"held": True}, "the single read this guards against no longer finds the race")
        self.assertEqual(self.run_lock(fx), {"pid": 7, "head": "h", "held": True})

    def test_a_lock_that_stays_empty_reads_held_within_the_bound(self) -> None:
        fx, _ = self.held_empty_lock()
        started = time.monotonic()
        self.assertEqual(self.run_lock(fx, seconds=0.5), {"held": True})
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertLess(time.monotonic() - started, 5)


class GatedFullHealthTests(unittest.TestCase):
    """The fixture's `gated` fullHealth run: it passes once the test opens its gate, and fails rather than hangs or
    passes when a test never does."""

    def run_gated(self, opened: bool) -> subprocess.CompletedProcess:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        script, verdict = Path(folder.name) / "full_health.py", Path(folder.name) / "health"
        script.write_text(FULL_HEALTH)
        verdict.write_text("gated")
        if opened:
            Path(str(verdict) + ".release").touch()
        return subprocess.run([sys.executable, "-B", str(script)], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "FX_HEALTH": str(verdict), "FX_GATE_SECONDS": "0.3"})

    def test_a_gate_never_opened_fails_the_run_within_its_bound(self) -> None:
        shut = self.run_gated(opened=False)
        self.assertEqual((shut.returncode, shut.stdout.strip()),
                         (1, "fullHealth: the gate was never opened within 0.3s"), shut.stderr)
        opened = self.run_gated(opened=True)
        self.assertEqual((opened.returncode, opened.stdout), (0, ""), opened.stderr)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LeadAcceptChoosesChecksTests(unittest.TestCase):
    """Under selection.lead, the lead's acceptance chooses a candidate's checks or the fallback, never neither; the
    lane's hand-off names the checks it ran; and a binding without the option accepts as before."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, *args, **settings) -> Fixture:
        """Built once for each set of settings and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture, *args, **settings)

    def build_fixture(self, lead: bool = True, catalogue_extra: dict | None = None, provider: bool = False,
                readers: list | None = None, guards: list | None = None) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        m = fx.main
        binding_path = m / ".agents/orchestration.json"
        binding = json.loads(binding_path.read_text())
        entry = lambda name: {"id": name, "argv": [sys.executable, "-B", "tools/check.py"], "cwd": ".",
                              "reasons": [name], "prerequisites": []}
        if lead:
            binding["selection"] = {"lead": True, "catalogue": [entry("tests.test_one"), entry("tests.test_two"),
                                                                 *([{**entry("tests.test_odd"), **catalogue_extra}]
                                                                   if catalogue_extra else [])],
                                    **({"readers": readers} if readers else {}),
                                    **({"guards": guards} if guards else {})}
        else:
            binding["selection"] = {"catalogue": [entry("tests.test_one"), entry("tests.test_two")]}
        if provider:
            binding["provider"] = {"argv": [sys.executable, "-B", "tools/check.py"], "cwd": ".", "timeoutSeconds": 30,
                                   "providerInputs": []}
            # With a provider, the lane gates are no longer the fallback, so the configuration names them.
            conf_path = m / ".agents/run-delivery.json"
            conf_path.write_text(json.dumps({**json.loads(conf_path.read_text()), "gates": [
                {"id": "check", "argv": [sys.executable, "-B", "tools/check.py"]}]}, indent=2))
        binding_path.write_text(json.dumps(binding, indent=2))
        d = json.loads(path.read_text())
        d["lanes"]["lane-1"]["owns"] = [*d["lanes"]["lane-1"]["owns"], "tests/test_one.py", "tests/test_three.py",
                                        "tests/test_new.py", ".agents/orchestration.json"]
        path.write_text(json.dumps(d, indent=2))
        commit(m, "FX-1: lead selection, with a catalogue")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        return fx

    def handed_fixture(self) -> Fixture:
        """The delivery with FX-2 handed off, built once and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_handed)

    def build_handed(self) -> Fixture:
        fx = self.build_fixture()
        hand_off(fx, "FX-2", "lane-1")
        return fx

    def item(self, fx: Fixture, key: str = "FX-2") -> dict:
        return next(q for q in record(fx)["state"]["queue"] if q["subject"] == key)

    @staticmethod
    def under_proposal(out: str) -> str:
        """The line a refusal prints right after its `proposed:` line, or "" when that is the last."""
        lines = out.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("  proposed: lead-accept "))
        return lines[at + 1] if at + 1 < len(lines) else ""

    def draft(self, fx: Fixture) -> bool:
        return json.loads((fx.tmp / "forge.json").read_text())["https://forge.test/pr/1"]["draft"]

    def test_ownership_transfer_keeps_the_running_queue_check(self) -> None:
        fx = self.fixture()
        m = fx.main
        delivery = m / ".agents/deliveries/FX-1.json"
        add_story(fx, delivery, "FX-4", why="Exercise the lane that transferred its claim.")
        started, release = fx.tmp / "check-started", fx.tmp / "check-release"
        (m / "tools/check.py").write_text(CHECK + f"""
from pathlib import Path
if Path({str(started.with_suffix(".armed"))!r}).exists():
    Path({str(started)!r}).touch()
    while not Path({str(release)!r}).exists():
        time.sleep(0.05)
""")
        commit(m, "FX-1: hold the queue sensor")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", cwd=m)
        self.assertEqual(code, 0, out)
        base = sh("git", "rev-parse", "origin/feature/FX-1", cwd=m).stdout.strip()
        argv = [sys.executable, "-B", str(fx.release / "skills/orchestrate-work/scripts/merge_queue.py"),
                "--repo", str(m), "--state", str(fx.tmp / "record"), "--remote", "origin", "--base", "feature/FX-1",
                "run", "FX-2"]
        started.with_suffix(".armed").touch()
        with subprocess.Popen(argv, cwd=m, env=fx.env, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as runner:
            try:
                wait_for(lambda: started.exists() or runner.poll() is not None, "the queue sensor to start", seconds=20)
                if runner.poll() is not None:
                    self.fail(runner.communicate()[0])
                before = record(fx)
                running_check = before["state"]["meta"]["checking"]
                check_started = [e["id"] for e in before["journal"] if e["kind"] == "check.started"]
                self.assertTrue(check_started)
                def candidate(key: str) -> Path:
                    wt = fx.lane(key)
                    (wt / "src/one.txt").write_text("next story\n")
                    commit(wt, f"{key}: edit the transferred file")
                    review = wt / ".orchestration/review" / key
                    review.mkdir(parents=True)
                    (review / "context.md").write_text("- fixture evidence\n")
                    return wt

                new_owner = candidate("FX-3")
                old_owner = candidate("FX-4")
                code, out = fx.flow("review-prepare", "FX-4", "--round", "1", cwd=old_owner)
                self.assertEqual(code, 0, out)
                code, out = fx.flow("review-prepare", "FX-3", "--round", "1", cwd=new_owner)
                self.assertEqual(code, 2, out)
                self.assertIn("writer_not_owned", out)
                code, out = fx.flow("lead-own", "--lane", "lane-2", "--move", "src/one*", "--from", "lane-1", cwd=m)
                self.assertEqual(code, 0, out)
                code, out = fx.flow("review-prepare", "FX-4", "--round", "1", "--restart", cwd=old_owner)
                self.assertEqual(code, 2, out)
                self.assertIn("outside lane-1", out)
                code, out = fx.flow("review-prepare", "FX-3", "--round", "1", cwd=new_owner)
                self.assertEqual(code, 0, out)
                after = record(fx)
                self.assertEqual(after["state"]["meta"]["checking"], running_check)
                self.assertEqual([e["id"] for e in after["journal"] if e["kind"] == "check.started"], check_started)
                self.assertEqual(sh("git", "ls-remote", "origin", "refs/heads/feature/FX-1", cwd=m).stdout.split()[0], base)
            finally:
                release.touch()
                out, _ = runner.communicate(timeout=30)
            self.assertEqual(runner.returncode, 0, out)
        self.assertEqual(self.item(fx)["stage"], "merged")
        self.assertEqual([e["id"] for e in kinds(fx, "check.started")], check_started)

    def test_two_lanes_share_provenance_refreshes_and_queue_rechecks_the_listing(self) -> None:
        from tests.test_merge_queue import REAL_LISTING, REGEN_LOCK, fixture_lock

        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        path = supervised(fx)
        m = fx.main
        binding_path = m / ".agents/orchestration.json"
        binding = json.loads(binding_path.read_text())
        binding["regenerable"] = {
            "paths": ["gen/lock.json"],
            "regenerators": [[sys.executable, "-B", "tools/regen_lock.py"]],
            "listings": [{"path": "gen/lock.json", "argv": REAL_LISTING}],
        }
        binding_path.write_text(json.dumps(binding, indent=2))
        (m / "tools/regen_lock.py").write_text(REGEN_LOCK)
        (m / "gen").mkdir()
        files = {f"src/{stem}.txt": f"old {stem}\n" for stem in ("one", "two")}
        for rel, content in files.items():
            (m / rel).write_text(content)
        (m / "gen/lock.json").write_text(fixture_lock(files))
        delivery = json.loads(path.read_text())
        for lane in delivery["lanes"].values():
            lane["owns"].append("gen/lock.json")
        path.write_text(json.dumps(delivery, indent=2))
        commit(m, "FX-1: both lanes may refresh the provenance lock")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        add_story(fx, path, "FX-4")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)

        for key, lane, stem in (("FX-2", "lane-1", "one"), ("FX-3", "lane-2", "two")):
            hand_off(fx, key, lane, files={"gen/lock.json": fixture_lock({**files, f"src/{stem}.txt": f"{stem}\n"})})
            code, out = fx.flow("lead-accept", key, cwd=m)
            self.assertEqual(code, 0, out)
        for key in ("FX-2", "FX-3"):
            queue_run(fx, key)
            self.assertEqual(self.item(fx, key)["stage"], "merged")
        actual = sh("git", "show", "origin/feature/FX-1:gen/lock.json", cwd=m).stdout
        self.assertEqual(actual, fixture_lock({"src/one.txt": "one\n", "src/two.txt": "two\n"}))

        # A clean merge would preserve the candidate's changed listing without the queue's shared-output guard. The
        # hand-off asks that guard first, so a listing both lanes own is refused there, naming the move that makes it
        # lane-1's alone; moved, FX-4 hands off and is accepted.
        sh("git", "merge", "-q", "--ff-only", "origin/feature/FX-1", cwd=m)
        base = sh("git", "rev-parse", "HEAD", cwd=m).stdout

        def refused_then_moved(wt, url):
            journal = (fx.tmp / "record/journal.jsonl").read_bytes()
            code, out = fx.flow("handoff", "FX-4", "--pr", url, cwd=wt)
            self.assertEqual(code, 2, out)
            self.assertIn("gen/lock.json (removed src/two.txt): it is shared with lane-2", out)
            self.assertIn("lead-own --lane lane-1 --move gen/lock.json --from lane-2", out)
            self.assertEqual((fx.tmp / "record/journal.jsonl").read_bytes(), journal, "a refused hand-off was recorded")
            code, out = fx.flow("lead-own", "--lane", "lane-1", "--move", "gen/lock.json", "--from", "lane-2", cwd=m)
            self.assertEqual(code, 0, out)
        hand_off(fx, "FX-4", "lane-1", files={"gen/lock.json": fixture_lock({"src/one.txt": "one\n"})}, before=refused_then_moved)
        code, out = fx.flow("lead-accept", "FX-4", cwd=m)
        self.assertEqual(code, 0, out)
        # Shared again after the acceptance, which no hand-off can see: the queue's own guard still stops it.
        code, out = fx.flow("lead-own", "--lane", "lane-2", "--grant", "gen/lock.json", cwd=m)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-4")
        self.assertEqual(self.item(fx, "FX-4")["stage"], "stopped")
        stop = kinds(fx, "candidate.stopped")[-1]
        self.assertEqual((stop["subject"], stop["data"]["reason"]), ("FX-4", "source_conflict"), stop)
        self.assertIn("removed src/two.txt", stop["data"]["detail"])
        self.assertEqual(sh("git", "rev-parse", "origin/feature/FX-1", cwd=m).stdout, base)

    def test_reassigning_a_handed_story_preserves_the_handing_lanes_authorization(self) -> None:
        fx = self.handed_fixture()
        before = self.item(fx)
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-2", "--title", "Lane 2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.item(fx), {**before, "assignedLane": "lane-2"})
        rows = {lane["id"]: lane["state"] for lane in record(fx)["state"]["lanes"]}
        # lane-2 keeps the row lead-init seeded for its own story, FX-3.
        self.assertEqual(rows, {"lane-1": "handed", "lane-2": "assigned"})
        code, out = fx.flow("lead-own", "--lane", "lane-2", "--move", "src/one*", "--from", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("outside lane-1", out)
        self.assertEqual(self.item(fx), {**before, "assignedLane": "lane-2"})
        code, out = fx.flow("lead-own", "--lane", "lane-1", "--move", "src/one*", "--from", "lane-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.item(fx)["lane"], "lane-1")
        self.assertFalse(self.item(fx).get("pending"))
        queue_run(fx, "FX-2")
        self.assertEqual(self.item(fx)["stage"], "merged")
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", "--without-compounding", "an early close, with work still open", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        archives = list(Path(closed_of(fx)["archive"]).glob("FX-1.json"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(json.loads(archives[0].read_text())["stories"]["FX-2"]["lane"], "lane-2")

    def test_without_a_choice_acceptance_is_refused_records_nothing_and_proposes_checks(self) -> None:
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1", files={"tests/test_one.py": "# one\n", "tests/test_three.py": "# three\n"},
                 checks="tests.test_two,tests.test_one")
        before = (record(fx), self.draft(fx))
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("NOT accepted: FX-2", out)
        self.assertIn("choose FX-2's checks: the binding enables lead selection, and a candidate accepted with none "
                      "checks on the fallback (check)", out)
        self.assertIn('proposed: lead-accept FX-2 --checks tests.test_one,tests.test_two --reason "<why these cover '
                      'the diff>", or --full-suite', out)
        self.assertNotIn("select adds", out, "with no reader or guard, select adds nothing and no line says so")
        self.assertFalse(self.under_proposal(out).startswith("    "), "a line follows the proposal with nothing to add")
        self.assertEqual((record(fx), self.draft(fx)), before, "a refused acceptance records nothing, and marks no draft")
        self.assertTrue(self.item(fx)["pending"])
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--full-suite", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("choose one", out)

    def test_checks_are_recorded_through_select_at_the_handed_head_and_the_queue_runs_them(self) -> None:
        fx = self.handed_fixture()
        head = self.item(fx)["head"]
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_nope", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("--checks names checks in neither the base's catalogue nor the one at the candidate's head: "
                      "tests.test_nope (the base's has tests.test_one, tests.test_two; the head adds none)", out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--reason", "only one changed",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        item = self.item(fx)
        self.assertEqual((item["leadSelection"]["head"], [c["id"] for c in item["leadSelection"]["checks"]],
                          item["leadSelection"]["reason"]), (head, ["tests.test_one"], "only one changed"))
        selected = kinds(fx, "check.selected")
        self.assertEqual(len(selected), 1)
        self.assertEqual((selected[0]["subject"], selected[0]["data"], selected[0].get("because"), selected[0].get("answers")),
                         ("FX-2", {"head": head, "checks": ["tests.test_one"], "why": "only one changed", "added": []},
                          None, None))
        decision = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertIn(f"checks selected at {head[:10]}: tests.test_one", decision["data"]["notes"])
        queue_run(fx, "FX-2")
        item = self.item(fx)
        self.assertEqual((item["stage"], item["checkSelection"]),
                         ("merged", {"by": "lead", "head": head, "reason": "only one changed"}))

    def select(self, fx: Fixture, checks: str, reason: str) -> None:
        state_tool(fx, "select", "--subject", "FX-2", "--binding", str(fx.main / ".agents/orchestration.json"),
                   "--head", self.item(fx)["head"], "--checks", checks, "--reason", reason, "--repo", str(fx.main))

    def test_a_selection_standing_before_a_refused_ready_is_put_back_and_one_made_by_it_cleared(self) -> None:
        fx = self.handed_fixture()
        self.select(fx, "tests.test_two", "the lead's earlier choice")
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--reason", "only one changed",
                            cwd=fx.main, env={**fx.env, "FAKE_FORGE_READY": "refuse"})
        self.assertEqual(code, 1, out)
        kept = self.item(fx)["leadSelection"]
        self.assertEqual(([c["id"] for c in kept["checks"]], kept["reason"]), (["tests.test_two"], "the lead's earlier choice"))

    def test_a_selection_made_before_a_refused_ready_is_cleared_so_nothing_is_left_selected(self) -> None:
        fx = self.handed_fixture()
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--reason", "only one changed",
                            cwd=fx.main, env={**fx.env, "FAKE_FORGE_READY": "refuse"})
        self.assertEqual(code, 1, out)
        self.assertIn("couldn't be marked ready, so the hand-off stays pending", out)
        item = self.item(fx)
        self.assertTrue(item["pending"])
        self.assertNotIn("leadSelection", item, "a selection for a hand-off not accepted is cleared")
        self.assertEqual([(e["subject"], e["data"]) for e in kinds(fx, "check.selected")],
                         [("FX-2", {"head": item["head"], "checks": ["tests.test_one"], "why": "only one changed",
                                    "added": []})])
        self.assertEqual([(e["subject"], e["data"], e.get("because"), e.get("answers"))
                          for e in kinds(fx, "check.selection.cleared")], [("FX-2", {}, None, None)])

    def test_acceptance_refuses_what_select_refuses_and_records_nothing(self) -> None:
        # A catalogue entry naming a profile the binding lacks: select refuses every selection under this binding.
        fx = self.fixture(catalogue_extra={"environmentProfile": "missing"})
        hand_off(fx, "FX-2", "lane-1", checks="tests.test_one")
        before = (record(fx), self.draft(fx))
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn('  proposed: lead-accept FX-2 --checks tests.test_one --reason "<why these cover the diff>", or '
                      "--full-suite\n    select adds: can't say: the binding's catalogue is refused: /selection/catalogue: "
                      "tests.test_odd names unknown environment profile missing\n", out)
        self.assertEqual((record(fx), self.draft(fx)), before)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--reason", "why", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("the selection was refused: /selection/catalogue: tests.test_odd names unknown environment "
                      "profile missing", out)
        # The queue can't read this binding either, so the acceptance says it can't show whether a record applies, and
        # why.
        self.assertIn("  checks: the merge queue can't answer: binding_invalid: /selection/catalogue: tests.test_odd names "
                      "unknown environment profile missing, so whether a hand-off record applies isn't shown\n", out)
        self.assertEqual((record(fx), self.draft(fx)), before)

    def test_full_suite_accepts_on_the_fallback_as_the_lead_s_decision_and_the_row_says_so(self) -> None:
        fx = self.handed_fixture()
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", "--reason", "a shared file moved", cwd=fx.main)
        self.assertEqual(code, 0, out)
        item = self.item(fx)
        self.assertNotIn("leadSelection", item)
        decision = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertIn("checks: the binding's fallback (check), the lead's decision: a shared file moved",
                      decision["data"]["notes"])
        self.assertFalse(kinds(fx, "check.selected"))
        queue_run(fx, "FX-2")
        self.assertEqual(self.item(fx)["checkSelection"], {"by": "provider", "fallback": ["check"]})

    def test_full_suite_clears_a_selection_still_standing_so_the_fallback_runs(self) -> None:
        fx = self.handed_fixture()
        head = self.item(fx)["head"]
        self.select(fx, "tests.test_one", "a narrower choice, made before accepting")
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", "--reason", "run everything after all", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("leadSelection", self.item(fx))
        decision = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertIn(f"cleared the lead selection recorded at {head[:10]}, so the fallback runs", decision["data"]["notes"])
        queue_run(fx, "FX-2")
        self.assertEqual(self.item(fx)["checkSelection"], {"by": "provider", "fallback": ["check"]})

    def test_with_a_provider_full_suite_is_refused_and_the_refusal_says_the_provider_selects(self) -> None:
        fx = self.fixture(provider=True)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", "--full-suite", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the binding names a provider", out)
        self.assertIn("choose the checks with --checks", out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("checks on the provider's selection, widened to the fallback (check) only when it fails; accept "
                      "with --checks", out)
        self.assertIn('proposed: lead-accept FX-2 --reason "<why these cover the diff>"', out)
        self.assertNotIn("--full-suite", out.split("proposed:", 1)[1])

    def test_work_merged_outside_the_queue_is_accepted_with_no_choice(self) -> None:
        fx = self.fixture()
        wt = hand_off(fx, "FX-2", "lane-1")
        head = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:refs/heads/feature/FX-1", cwd=wt)
        forge = json.loads((fx.tmp / "forge.json").read_text())
        url = next(u for u, pr in forge.items() if pr["source"] == "feature/FX-2")
        forge[url].update(state="merged", head=head)
        (fx.tmp / "forge.json").write_text(json.dumps(forge))
        (fx.main / "tools/snapshot.py").write_text(
            "import datetime, json\n"
            "print(json.dumps({'takenAt': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), "
            f"'source': 'forge', 'items': [{{'subject': 'FX-2', 'state': 'merged', 'head': {head!r}, "
            f"'changeRequest': {url!r}}}]}}))\n")
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.item(fx)["stage"], "merged")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("accepted FX-2 after its merge", out)
        self.assertNotIn("choose", out)

    NEW_ENTRY = {"id": "tests.test_new", "argv": [sys.executable, "-B", "tests/test_new.py"], "cwd": ".",
                 "reasons": ["the story's own module"], "prerequisites": []}


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class HandOffNamesChecksTests(unittest.TestCase):
    """Under selection.lead, the proposal names the checks the change's readers and guards need, and the lane's hand-off names the ones it ran."""

    run_quietly = True
    setUpClass = classmethod(LeadAcceptChoosesChecksTests.setUpClass.__func__)
    build_fixture = LeadAcceptChoosesChecksTests.build_fixture
    fixture = LeadAcceptChoosesChecksTests.fixture
    item = LeadAcceptChoosesChecksTests.item
    under_proposal = staticmethod(LeadAcceptChoosesChecksTests.under_proposal)

    def test_checks_are_selected_with_the_readers_of_the_change_from_anywhere_in_the_checkout(self) -> None:
        fx = self.fixture(readers=[{"paths": ["src/one.txt"], "checks": ["tests.test_two"]}])
        hand_off(fx, "FX-2", "lane-1", checks="tests.test_one")
        before = record(fx)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn('  proposed: lead-accept FX-2 --checks tests.test_one --reason "<why these cover the diff>", or '
                      "--full-suite\n    select adds: tests.test_two (reads src/one.txt)\n", out)
        self.assertEqual(record(fx), before, "a refused acceptance records nothing")
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one", "--reason", "one changed",
                            cwd=fx.main / "src")
        self.assertEqual(code, 0, out)
        self.assertEqual([c["id"] for c in self.item(fx)["leadSelection"]["checks"]], ["tests.test_one", "tests.test_two"])
        assert_facts(self, kinds(fx, "check.selected")[-1], "check.selected", {
            "head": self.item(fx)["head"], "checks": ["tests.test_one", "tests.test_two"], "why": "one changed",
            "added": [{"id": "tests.test_two", "why": "reads src/one.txt"}]})

    def test_a_reader_s_check_the_proposal_holds_is_added_by_nothing(self) -> None:
        fx = self.fixture(readers=[{"paths": ["src/one.txt"], "checks": ["tests.test_two"]}])
        hand_off(fx, "FX-2", "lane-1", checks="tests.test_one,tests.test_two")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn('  proposed: lead-accept FX-2 --checks tests.test_one,tests.test_two --reason "<why these cover the '
                      'diff>", or --full-suite\n', out)
        self.assertNotIn("select adds", out)
        self.assertFalse(self.under_proposal(out).startswith("    "), out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one,tests.test_two", "--reason", "both",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(kinds(fx, "check.selected")[-1]["data"]["added"], [])

    def test_a_guard_is_named_under_a_proposal_holding_a_check_the_story_adds(self) -> None:
        fx = self.fixture(guards=["tests.test_two"])
        head = json.loads((fx.main / ".agents/orchestration.json").read_text())
        head["selection"]["catalogue"].append({"id": "tests.test_new", "argv": [sys.executable, "-B", "tools/check.py"],
                                               "cwd": ".", "reasons": ["the story's own module"], "prerequisites": []})
        hand_off(fx, "FX-2", "lane-1", checks="tests.test_one,tests.test_new",
                 files={".agents/orchestration.json": json.dumps(head, indent=2), "tests/test_new.py": "# new\n"})
        before = record(fx)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn('  proposed: lead-accept FX-2 --checks tests.test_new,tests.test_one --reason "<why these cover the '
                      'diff>", or --full-suite\n    select adds: tests.test_two (a guard)\n', out)
        self.assertEqual(record(fx), before, "a refused acceptance records nothing")
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_new,tests.test_one", "--reason", "both",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(kinds(fx, "check.selected")[-1]["data"]["added"], [{"id": "tests.test_two", "why": "a guard"}])

    def test_a_proposed_check_not_run_failed_or_passed_only_at_an_ancestor_is_named_at_hand_off_and_by_the_lead(self) -> None:
        fx = self.fixture(readers=[{"paths": ["src/one.txt"], "checks": ["tests.test_one", "tests.test_two",
                                                                         "tests.test_odd"]}],
                          catalogue_extra={"argv": [sys.executable, "-B", "-c", "raise SystemExit('fails')"]})
        shown = {}

        def ran(wt: Path, url: str) -> None:
            code, out = fx.flow("check", "FX-2", "tests.test_odd", cwd=wt)
            self.assertEqual(code, 1, out)
            code, out = fx.flow("check", "FX-2", "tests.test_two", cwd=wt)
            self.assertEqual(code, 0, out)
            # tests.test_two's pass moved to the head's parent: a record at an ancestor only.
            parent = sh("git", "rev-parse", "HEAD~1", cwd=wt).stdout.strip()
            tree = sh("git", "rev-parse", "HEAD~1^{tree}", cwd=wt).stdout.strip()
            kept = wt / ".orchestration/review/FX-2/checks.jsonl"
            kept.write_text("".join(json.dumps({**r, "head": parent, "tree": tree} if r["check"] == "tests.test_two"
                                               else r) + "\n" for r in map(json.loads, kept.read_text().splitlines())))
            code, shown["out"] = fx.flow("check", "FX-2", "--proposed", cwd=wt)
            self.assertEqual(code, 0, shown["out"])

        out = hand_off(fx, "FX-2", "lane-1", checks="tests.test_one", before=ran)
        head = self.item(fx)["head"]
        self.assertIn("  tests.test_two: reads src/one.txt; not run at this tree", shown["out"])
        self.assertIn("  tests.test_odd: reads src/one.txt; failed at this tree, not passed", shown["out"])
        self.assertIn("run the rest: python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py "
                      "check FX-2 tests.test_one,tests.test_two,tests.test_odd", shown["out"])
        note = (f"proposed checks not passed at {head[:10]}: tests.test_one (not run), tests.test_two (not run), "
                "tests.test_odd (failed)")
        self.assertIn(f"- {note}\n", out)
        self.assertIn(f" {note[0].upper() + note[1:]}.", out.split("Tracker post")[1])
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one,tests.test_two", "--reason", "both",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"  {note}", out)
        checked = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertIn(note, checked["data"]["notes"])

    def test_a_check_run_only_in_part_is_named_partial_at_hand_off_and_by_the_lead_and_carried_as_no_evidence(self):
        # tests.test_odd names its tests through a template, whose run writes a report of each id it ran.
        named = ("import json, pathlib, sys; pathlib.Path('reports').mkdir(exist_ok=True); "
                 "pathlib.Path('reports/odd.json').write_text(json.dumps({'version': 'check-failures/1', 'failures': [], "
                 "'totals': {'ran': len(sys.argv) - 1, 'failed': 0, 'skipped': 0}}))")
        fx = self.fixture(readers=[{"paths": ["src/one.txt"], "checks": ["tests.test_odd"]}], catalogue_extra={
            "namedTests": [sys.executable, "-B", "-c", named, "{ids}"],
            "report": {"path": "reports/odd.json", "format": "check-failures/1"}})
        shown = {}

        def ran(wt: Path, url: str) -> None:
            # The lane's only record of tests.test_odd is a run of one of its tests.
            code, shown["check"] = fx.flow("check", "FX-2", "tests.test_odd", "--tests", "Odd.test_a", cwd=wt)
            self.assertEqual(code, 0, shown["check"])
            code, shown["refused"] = fx.flow("check", "FX-2", "--proposed", "--tests", "Odd.test_a", cwd=wt)
            self.assertEqual(code, 2, shown["refused"])
            shown["kept"] = [json.loads(line) for line in
                             (wt / ".orchestration/review/FX-2/checks.jsonl").read_text().splitlines()]

        out = hand_off(fx, "FX-2", "lane-1", checks="tests.test_odd", before=ran)
        head = self.item(fx)["head"]
        self.assertIn("(ran only Odd.test_a, not the whole check)", shown["check"])
        self.assertIn("it takes no ids, --now, --why or --tests", shown["refused"])
        self.assertEqual([(r["check"], r["result"], r.get("only")) for r in shown["kept"]],
                         [("tests.test_odd", "passed", ["Odd.test_a"])])
        self.assertIn(f"- checks run, as recorded: tests.test_odd ran only Odd.test_a at {head[:10]}: passed; the rest "
                      "of tests.test_odd didn't run\n", out)
        note = f"proposed checks not passed at {head[:10]}: tests.test_odd (partial)"
        self.assertIn(f"- {note}\n", out)
        self.assertNotIn("tests.test_odd", [entry["check"] for entry in self.item(fx).get("evidence") or []])
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_odd", "--reason", "read", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"  {note}", out)

    def test_a_hand_off_that_ran_every_proposed_check_names_none_and_the_lead_reads_the_lane_s_records(self) -> None:
        fx = self.fixture(readers=[{"paths": ["src/one.txt"], "checks": ["tests.test_two"]}])

        def ran(wt: Path, url: str) -> None:
            code, out = fx.flow("check", "FX-2", "tests.test_two", cwd=wt)
            self.assertEqual(code, 0, out)

        out = hand_off(fx, "FX-2", "lane-1", checks="tests.test_two", before=ran)
        self.assertNotIn("proposed checks not passed", out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_two", "--reason", "ran", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("proposed checks", out, "the lead read records other than the lane's")
        checked = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertFalse([n for n in checked["data"]["notes"] if "proposed checks" in n], checked["data"]["notes"])

    def test_handoff_names_the_checks_the_lane_ran_and_refuses_an_unknown_one(self) -> None:
        fx = self.fixture()

        def refused(wt: Path, url: str) -> None:
            for bad, said in (("tests.test_two,tests.test_nope", "the candidate's head: tests.test_nope (the base's "
                                                                  "has tests.test_one, tests.test_two; the head adds none)"),
                              ("tests.test_two,tests.test_two", "each once"), ("", "each once")):
                code, out = fx.flow("handoff", "FX-2", "--pr", url, "--checks", bad, cwd=wt)
                self.assertEqual(code, 2, out)
                self.assertIn(said, out)
            self.assertNotIn("FX-2", [q["subject"] for q in record(fx)["state"]["queue"]], "nothing was handed off")

        out = hand_off(fx, "FX-2", "lane-1", checks="tests.test_two, tests.test_one", before=refused)
        self.assertIn("- checks run: tests.test_two, tests.test_one", out)
        self.assertEqual(self.item(fx)["namedChecks"], ["tests.test_two", "tests.test_one"])
        handed = kinds(fx, "candidate.handed")[-1]
        item = self.item(fx)
        assert_facts(self, handed, "candidate.handed", {
            "head": item["head"], "changeRequest": item["changeRequest"], "rounds": 1, "checks": ["tests.test_two", "tests.test_one"],
            "evidence": [{**{k: v for k, v in item["evidence"][0].items() if k != "recordedAt"}, "check": "check", "where": "checkout", "head": item["head"]}]})

    def test_an_always_run_id_is_left_out_of_the_checks_with_a_note_and_never_selected_alone(self) -> None:
        fx = self.fixture()
        m = fx.main
        binding_path, conf_path = m / ".agents/orchestration.json", m / ".agents/run-delivery.json"
        binding = json.loads(binding_path.read_text())
        binding["alwaysRun"] = [{"id": "always", "argv": [sys.executable, "-B", "tools/check.py"], "cwd": ".",
                                 "reasons": ["every candidate"], "prerequisites": []}]
        binding_path.write_text(json.dumps(binding, indent=2))
        # With alwaysRun, the lane gates are no longer the fallback, so the configuration names them.
        conf_path.write_text(json.dumps({**json.loads(conf_path.read_text()), "gates": [
            {"id": "check", "argv": [sys.executable, "-B", "tools/check.py"]}]}, indent=2))
        commit(m, "FX-1: one check on every candidate")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        note = ("always runs on every candidate through the binding's alwaysRun, so --checks needn't select it: left "
                "out of the checks")
        out = hand_off(fx, "FX-2", "lane-1", checks="always")
        self.assertIn(note, out)
        self.assertNotIn("- checks run:", out)
        self.assertEqual(self.item(fx).get("namedChecks") or [], [])
        self.assertEqual(kinds(fx, "candidate.handed")[-1]["data"].get("checks") or [], [])
        before = record(fx)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "always", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("--checks names only checks that run on every candidate through the binding's alwaysRun: "
                      "always; each always runs and needn't be selected: name a catalogue id with --checks, or pass "
                      "--full-suite to run the fallback", out)
        self.assertEqual(record(fx), before, "a refused acceptance records nothing")
        head = self.item(fx)["head"]
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "always,tests.test_one", "--reason", "one changed",
                            cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(note, out)
        selection = self.item(fx)["leadSelection"]
        self.assertEqual((selection["head"], [check["id"] for check in selection["checks"]]), (head, ["tests.test_one"]))
        checked = [e for e in kinds(fx, "handoff.checked") if e.get("subject") == "FX-2"][-1]
        self.assertIn(note, checked["data"]["notes"])

    def test_a_check_the_story_adds_is_named_at_handoff_selected_at_acceptance_and_run_by_the_queue(self) -> None:
        fx = self.fixture()
        base = json.loads((fx.main / ".agents/orchestration.json").read_text())
        catalogue = {entry["id"]: entry for entry in base["selection"]["catalogue"]}
        ran = fx.tmp / "test_new-ran"
        new = {"id": "tests.test_new", "argv": [sys.executable, "-B", "tests/test_new.py"], "cwd": ".",
               "reasons": ["the story's own module"], "prerequisites": []}
        needy = {**new, "id": "tests.test_needy", "prerequisites": ["tests.test_one"]}
        head = copy.deepcopy(base)
        # The candidate redefines a base entry, adds two of its own, and reuses a binding check's id: only its own count.
        head["selection"]["catalogue"] = [{**catalogue["tests.test_one"]},
                                          {**catalogue["tests.test_two"], "argv": [sys.executable, "-B", "tools/gone.py"]},
                                          new, needy, {**new, "id": "check"}]
        lane = {}

        def ran_new(wt: Path, url: str) -> None:
            # A pass of the check the story adds, at the head, as the lane's runner records one: the candidate's
            # catalogue here reuses a binding check's id on purpose, which run-checks refuses, so it can't run it.
            lane["head"] = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
            tree = sh("git", "rev-parse", "HEAD^{tree}", cwd=wt).stdout.strip()
            with (wt / ".orchestration/review/FX-2/checks.jsonl").open("a") as kept:
                kept.write(json.dumps({"check": "tests.test_new", "head": lane["head"], "tree": tree,
                                       "result": "passed", "at": "2026-01-01T00:00:00Z", "where": "runner"}) + "\n")

        out = hand_off(fx, "FX-2", "lane-1", checks="tests.test_two,tests.test_new", before=ran_new, files={
            ".agents/orchestration.json": json.dumps(head, indent=2),
            "tests/test_new.py": f"from pathlib import Path\nPath({str(ran)!r}).write_text('ran')\n",
            "tests/test_three.py": "# a module in neither catalogue\n"})
        self.assertIn("- checks run: tests.test_two, tests.test_new (added by this story)", out)
        # The added check's record is shown with its head, as a base check's is.
        self.assertIn(f"tests.test_new recorded at {lane['head'][:10]}: passed", out)
        self.assertEqual(self.item(fx)["namedChecks"], ["tests.test_two", "tests.test_new"])
        handed = self.item(fx)["head"]
        # The lane's working tree, not its head, now says otherwise: acceptance reads the head.
        wt = fx.main / "lanes/FX-2"
        (wt / ".agents/orchestration.json").write_text(json.dumps(base, indent=2))
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn('proposed: lead-accept FX-2 --checks tests.test_new,tests.test_two --reason', out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_needy", "--reason", "why", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("the selection was refused: ", out)
        self.assertIn("tests.test_needy: prerequisites name unselected checks", out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "check", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the candidate's head: check (", out)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_two,tests.test_new", "--reason",
                            "the new module and its neighbour", cwd=fx.main)
        self.assertEqual(code, 0, out)
        selection = self.item(fx)["leadSelection"]
        self.assertEqual((selection["head"], selection["checks"]), (handed, [catalogue["tests.test_two"], new]))
        self.assertEqual(kinds(fx, "check.selected")[-1]["data"]["checks"], ["tests.test_two", "tests.test_new"])
        sh("git", "checkout", "-q", "--", ".agents/orchestration.json", cwd=wt)
        queue_run(fx, "FX-2")
        item = self.item(fx)
        self.assertEqual((item["stage"], item["checkSelection"]["by"]), ("merged", "lead"))
        self.assertEqual(ran.read_text(), "ran", "the queue ran the story's own check at its head")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LeadRequeueChecksTests(unittest.TestCase):
    """Under selection.lead, a re-queue records its checks at the handed head, and says which the stopped run lets the queue reuse; a binding without the option accepts as before."""

    run_quietly = True
    setUpClass = classmethod(LeadAcceptChoosesChecksTests.setUpClass.__func__)
    NEW_ENTRY = LeadAcceptChoosesChecksTests.NEW_ENTRY
    build_fixture = LeadAcceptChoosesChecksTests.build_fixture
    build_handed = LeadAcceptChoosesChecksTests.build_handed
    fixture = LeadAcceptChoosesChecksTests.fixture
    handed_fixture = LeadAcceptChoosesChecksTests.handed_fixture
    item = LeadAcceptChoosesChecksTests.item

    def stopped(self) -> tuple[Fixture, Path]:
        """FX-2 handed off with its own catalogue entry and a lane record of tests.test_one, accepted on tests.test_two,
        which has no record and so runs, then stopped by a check that fails on the candidate while the returned flag
        file exists."""
        fx = self.fixture()
        m = fx.main
        flag = fx.tmp / "fail-checks"
        (m / "tools/check.py").write_text(CHECK + f"""
from pathlib import Path
if Path({str(flag)!r}).exists() and Path("src/one.txt").read_text() == "one\\n":
    raise SystemExit("failing on demand")
""")
        commit(m, "FX-1: a check that fails on the candidate on demand")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        head = json.loads((m / ".agents/orchestration.json").read_text())
        head["selection"]["catalogue"].append(self.NEW_ENTRY)

        def recorded(wt: Path, url: str) -> None:
            code, out = fx.flow("check", "FX-2", "tests.test_one", cwd=wt)
            self.assertEqual(code, 0, out)

        hand_off(fx, "FX-2", "lane-1", checks="tests.test_one", before=recorded, files={
            ".agents/orchestration.json": json.dumps(head, indent=2), "tests/test_new.py": "# the story's module\n"})
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_two", "--reason", "the first choice", cwd=m)
        self.assertEqual(code, 0, out)
        self.stop_again(fx, flag)
        return fx, flag

    def stop_again(self, fx: Fixture, flag: Path) -> None:
        flag.touch()
        try:
            queue_run(fx, "FX-2")
        finally:
            flag.unlink()
        self.assertEqual(self.item(fx)["stage"], "stopped", self.item(fx))

    def reuse_line(self, binding: dict, rows: list[str], kept: list[str], selection: dict | None = None,
                   changed: bool = False, base: str | None = None) -> str:
        """The re-queue's forecast of what the queue reuses from a stopped run, which reads as stopped_reuse rules."""
        module = loaded_run_delivery(self, "run_delivery_for_requeue_reuse")
        self.addCleanup(setattr, module, "remote_head", module.remote_head)
        module.remote_head = lambda branch: base or "b" * 40
        c = types.SimpleNamespace(binding=binding, base_branch="main")
        record = {"head": "h" * 40, "syncedHead": "s" * 40, "baseHead": "b" * 40,
                  "checks": [{"id": name} for name in kept]}
        item = {"head": "h" * 40, "stoppedRun": record, "checks": [{"id": name} for name in rows]}
        return module.requeue_reuse(c, item, selection, changed=changed)

    @staticmethod
    def reuse_entry(name: str, *needs: str) -> dict:
        return {"id": name, "argv": ["x"], "cwd": ".", "reasons": [name], "prerequisites": list(needs)}

    def test_a_requeue_records_its_checks_at_the_handed_head_and_refuses_what_select_refuses(self) -> None:
        fx, _ = self.stopped()
        m = fx.main
        journal = fx.tmp / "record/journal.jsonl"
        head, before = self.item(fx)["head"], self.item(fx)["leadSelection"]
        unchanged = journal.read_bytes()
        for argv, code_, said in (
                (["--checks", "tests.test_nope"], 2, "neither the base's catalogue nor the one at the candidate's head: "
                                                      "tests.test_nope"),
                (["--checks", "tests.test_one", "--full-suite"], 2, "choose one"),
                (["--checks", "tests.test_two", "--reuse", "tests.test_two", "--why", "w"], 2,
                 "FX-2 stays stopped: the selection was refused: ")):
            with self.subTest(argv=argv):
                code, out = fx.flow("lead-accept", "--requeue", "FX-2", *argv, cwd=m)
                self.assertEqual(code, code_, out)
                self.assertIn(said, out)
                if "--reuse" in argv:
                    self.assertIn("carries no record of tests.test_two, so there is nothing to reuse", out)
                self.assertEqual((self.item(fx)["stage"], self.item(fx)["leadSelection"]), ("stopped", before))
                self.assertEqual(journal.read_bytes(), unchanged, "a refused re-queue wrote to the journal")
        # The branch moved off the handed head: refused before any selection is written.
        wt = m / "lanes/FX-2"
        (wt / "src/one-more.txt").write_text("more\n")
        commit(wt, "FX-2: after the hand-off")
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-2", cwd=wt)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--checks", "tests.test_two", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn(f"moved from the handed head {head[:10]}", out)
        self.assertEqual(journal.read_bytes(), unchanged, "a re-queue of a moved branch wrote to the journal")
        sh("git", "push", "-q", "-f", "origin", f"{head}:feature/FX-2", cwd=wt)
        # Interrupted after its selection was written, with the candidate still stopped: the same command completes.
        checks = ["tests.test_one", "tests.test_new"]
        argv = ["--checks", ",".join(checks), "--reason", "one and the story's own", "--reuse", "tests.test_one",
                "--why", "the stop was a load flake"]
        state_tool(fx, "select", "--subject", "FX-2", "--binding", str(m / ".agents/orchestration.json"), "--head",
                   head, "--checks", json.dumps(["tests.test_one", self.NEW_ENTRY]), "--reason",
                   "one and the story's own", "--repo", str(m))
        self.assertEqual(self.item(fx)["stage"], "stopped")
        selections = len(kinds(fx, "check.selected"))
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", *argv, cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"checks: selected at {head[:10]}: tests.test_one, tests.test_new (one and the story's own)", out)
        item = self.item(fx)
        self.assertEqual((item["stage"], item["leadSelection"]["head"],
                          [check["id"] for check in item["leadSelection"]["checks"]],
                          item["leadSelection"]["reuse"]["checks"]),
                         ("queued", head, checks, ["tests.test_one"]))
        self.assertEqual(item["leadSelection"]["checks"][1], self.NEW_ENTRY, "the head's entry, read at the head")
        self.assertEqual(len(kinds(fx, "check.selected")), selections + 1)
        self.assertEqual(kinds(fx, "check.selected")[-1]["data"]["checks"], checks)
        queue_run(fx, "FX-2")
        item = self.item(fx)
        self.assertEqual((item["stage"], item["checkSelection"]["by"]), ("merged", "lead"))

    def test_a_requeue_keeps_a_selection_or_clears_it_with_full_suite_and_says_what_runs(self) -> None:
        fx, flag = self.stopped()
        m = fx.main
        head, before = self.item(fx)["head"], self.item(fx)["leadSelection"]
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"checks: the lead selection it keeps at {head[:10]}: tests.test_two (the first choice)", out)
        # The base fails the check too, so the stop was the base's and kept nothing for the queue to reuse.
        self.assertIn("reuse: the stop kept no passed checks, so every check runs again", out)
        self.assertEqual(self.item(fx)["leadSelection"], before)
        self.stop_again(fx, flag)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--full-suite", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"cleared the lead selection recorded at {head[:10]}, so the fallback runs (check)", out)
        self.assertNotIn("leadSelection", self.item(fx))
        self.assertEqual(len(kinds(fx, "check.selection.cleared")), 1)
        self.stop_again(fx, flag)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"checks: no lead selection stands at {head[:10]}, so the fallback runs (check)", out)
        queue_run(fx, "FX-2")
        self.assertEqual((self.item(fx)["stage"], self.item(fx)["checkSelection"]),
                         ("merged", {"by": "provider", "fallback": ["check"]}))

    def test_the_requeue_line_names_a_kept_check_another_selected_check_needs_as_run(self) -> None:
        binding = {"selection": {"lead": True, "catalogue": [self.reuse_entry("a"), self.reuse_entry("b"),
                                                             self.reuse_entry("c", "a")]}}
        self.assertEqual(self.reuse_line(binding, ["a", "b", "c"], ["a", "c"]),
                         "reuse: c from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: a, b")
        # Under a provider, whose choice isn't known, a check any declared check needs is left out of the reuse too.
        self.assertEqual(self.reuse_line({**binding, "provider": {"argv": ["p"]}}, ["a", "b", "c"], ["a", "c"],
                                         changed=True),
                         "reuse: c from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: what the provider selects, apart from those")
        # A check the story adds reaches the selection as its own entry, and its prerequisites count too.
        selection = {"head": "h" * 40, "checks": ["b", self.reuse_entry("d", "a")]}
        self.assertEqual(self.reuse_line(binding, ["a", "b", "d"], ["a"], selection=selection, changed=True),
                         "reuse: nothing from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: b, d, a")
        # A declared check that isn't selected needs nothing of the run: what it would need is still reused.
        self.assertEqual(self.reuse_line(binding, ["a", "b"], ["a"]),
                         "reuse: a from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: b")
        # A re-queue that selects again says the same of the checks it selects now, in the order it selects them.
        selection = {"head": "h" * 40, "checks": ["c", "b", "a"]}
        self.assertEqual(self.reuse_line(binding, ["a", "b", "c"], ["b"], selection=selection, changed=True),
                         "reuse: b from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: c, a")
        # On the fallback, which none of the stopped run's checks is, the line names nothing reused.
        fallback = {**binding, "fallback": [self.reuse_entry("check")]}
        self.assertEqual(self.reuse_line(fallback, ["a", "b"], ["a"], changed=True),
                         "reuse: nothing from the run that stopped at ssssssssss, each while its definition and "
                         "facts still match; runs: check")

    def test_the_requeue_line_forecasts_no_reuse_for_another_head_or_a_moved_base(self) -> None:
        binding = {"selection": {"lead": True, "catalogue": [self.reuse_entry("a")]}}
        self.assertEqual(self.reuse_line(binding, ["a"], ["a"], base="m" * 40),
                         f"reuse: none, since main moved from bbbbbbbbbb to {'m' * 10} after the stop, so every "
                         "check runs again")
        module = loaded_run_delivery(self, "run_delivery_for_requeue_reuse_none")
        c = types.SimpleNamespace(binding=binding, base_branch="main")
        for item in ({"head": "h" * 40, "checks": []},
                     {"head": "h" * 40, "checks": [], "stoppedRun": {"head": "o" * 40}}):
            self.assertEqual(module.requeue_reuse(c, item, None, changed=False),
                             "reuse: the stop kept no passed checks, so every check runs again")

    def test_a_requeue_says_which_checks_the_stopped_run_lets_the_queue_reuse_and_which_it_runs(self) -> None:
        # The first check to run on the candidate fails once while the flag is armed; the base's re-run of it passes,
        # so the stop is the candidate's own and keeps what passed. FX-2 is handed off already; the base then gains the
        # check, which the queue's sync brings to the candidate before any run.
        fx = self.handed_fixture()
        m = fx.main
        flag = fx.tmp / "fail-once"
        (m / "tools/check.py").write_text(CHECK + f"""
from pathlib import Path
if Path({str(flag)!r}).exists() and Path("src/one.txt").exists():
    Path({str(flag)!r}).unlink()
    raise SystemExit("failing once on demand")
""")
        commit(m, "FX-1: a check that fails once on the candidate on demand")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-accept", "FX-2", "--checks", "tests.test_one,tests.test_two", "--reason", "both",
                            cwd=m)
        self.assertEqual(code, 0, out)

        def stop() -> dict:
            flag.touch()
            queue_run(fx, "FX-2")
            item = self.item(fx)
            self.assertEqual(item["stage"], "stopped", item)
            return item

        item = stop()
        kept = item["stoppedRun"]
        passed = [row["id"] for row in kept["checks"]]
        others = [row["id"] for row in item["checks"] if row["id"] not in passed]
        self.assertTrue(passed and others, item["checks"])
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"reuse: {', '.join(passed)} from the run that stopped at {kept['syncedHead'][:10]}, each while "
                      f"its definition and facts still match; runs: {', '.join(others)}", out)
        # The queue does as the line said: what passed is reused, and the check that failed runs, failing once more.
        # What a re-queue that selects again, one after the base moved and one on the fallback say is pinned by
        # the in-process cases beside this one, which read the same line.
        item = stop()
        reused = [e["data"]["check"] for e in kinds(fx, "check.reused") if e.get("subject") == "FX-2"]
        self.assertEqual(reused, passed)
        # Stopped again, it keeps what passed again, for the next re-queue.
        self.assertTrue(item["stoppedRun"]["checks"], item)
        # A re-queue on the fallback clears the lead's selection, and the line it prints is for the checks it runs now:
        # none of the stopped run's is the fallback's.
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--full-suite", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"reuse: nothing from the run that stopped at {item['stoppedRun']['syncedHead'][:10]}, each while "
                      "its definition and facts still match; runs: check", out)

    def test_without_lead_selection_acceptance_is_as_before_and_refuses_a_choice(self) -> None:
        fx = self.fixture(lead=False)
        hand_off(fx, "FX-2", "lane-1")
        for flags in (["--checks", "tests.test_one"], ["--full-suite"]):
            with self.subTest(flags=flags):
                code, out = fx.flow("lead-accept", "FX-2", *flags, cwd=fx.main)
                self.assertEqual(code, 2, out)
                self.assertIn("the binding doesn't enable lead selection (selection.lead)", out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("accepted FX-2; the runner may take it", out)
        self.assertNotIn("choose", out)
        self.assertNotIn("leadSelection", self.item(fx))
        queue_run(fx, "FX-2")
        self.assertNotIn("checkSelection", self.item(fx), "a binding without the option gains nothing on its rows")


OC, AT = "lens.outcome-correctness", "lens.adversarial-testing"


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class FormatNeedsTests(unittest.TestCase):
    """A candidate the queue stopped on the check the own config's `format` names reads as formatting in "Needs you",
    with the fix as one step; one stopped on another check reads as before."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_format_needs")
        root = Path(__file__).resolve().parents[1]
        self.c = types.SimpleNamespace(release=root, state=None, delivery="FX-1",
                                       format={"check": "format", "fix": ["fmt", "{files}"], "exclude": [],
                                               "laneHooks": "run"})

    def needs(self, failed: str, c=None, state: str = "failed") -> dict:
        doc = {"state": {"queue": [{"subject": "FX-2", "stage": "stopped", "lane": "lane-1", "checks": [
                   {"id": "unit", "state": "passed"}, {"id": failed, "state": state, "detail": "exit 1"}]}],
                         "planned": [], "lanes": [], "meta": {}},
               "journal": [{"id": 7, "kind": "candidate.stopped", "subject": "FX-2", "at": "2026-12-10T00:00:00Z",
                            "data": {"reason": "check_failed"}}]}
        c = c or self.c
        with mock.patch.object(self.tool, "flow_command", lambda: "run_delivery.py"):
            [item] = self.tool.say_needs(c, doc, self.tool.format_needs(c, doc, self.tool.record_needs(doc, [])))
        return item

    def test_a_stop_on_the_format_check_names_the_fix(self) -> None:
        item = self.needs("format")
        line = ("format checks formatting: the head isn't formatted; run run_delivery.py format FX-2, then commit what "
                "it changed and run_delivery.py gate FX-2")
        self.assertEqual(item["text"], f"FX-2 stopped: format failed; {line}")
        self.assertEqual(item["said"]["headline"], "FX-2 was stopped")
        self.assertIn(line, item["said"]["why"])

    def test_a_stop_on_another_check_or_with_no_format_reads_as_before(self) -> None:
        for failed, c in (("lint", self.c), ("format", types.SimpleNamespace(**{**vars(self.c), "format": None}))):
            with self.subTest(failed=failed, format=c.format):
                item = self.needs(failed, c)
                self.assertEqual(item["text"], f"FX-2 stopped: {failed} failed")
                self.assertNotIn("formatting", json.dumps(item))
        item = self.needs("format", state="timed_out")
        self.assertEqual(item["text"], "FX-2 stopped: format timed out", "a timeout gave no verdict on formatting")


class ParkedByTests(unittest.TestCase):
    """A delivery is parked when only the operator can move it: nothing to take or under way, no lane at work, and
    every "Needs you" item holding the close the operator's."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_parked_by")

    def parked(self, queue: list[dict] = (), lanes: list[dict] = (), needs: list[dict] = ()) -> list[str]:
        doc = {"state": {"queue": list(queue), "planned": [], "lanes": list(lanes), "meta": {}}, "journal": []}
        return self.tool.parked_by(doc, list(needs))

    def test_only_the_operator_holding_an_idle_delivery_parks_it(self) -> None:
        question = {"holding": True, "who": "operator", "text": "Question 4 for the operator", "kind": "question"}
        idle = [{"id": "lane-1", "state": "idle"}, {"id": "lane-2", "state": "done"}]
        merged = [{"subject": "FX-2", "stage": "merged"}, {"subject": "FX-3", "stage": "stopped"}]
        note = {"holding": False, "who": "lead", "text": "a suite run", "kind": "suiteRunning"}
        self.assertEqual(self.parked(merged, idle, [question, note]), ["Question 4 for the operator"])
        lead = {"holding": True, "who": "lead", "text": "fullHealth failed", "kind": "healthFailed"}
        for name, queue, lanes, needs in (
                ("a lead-held item beside it", merged, idle, [question, lead]),
                ("a queued candidate", [{"subject": "FX-4", "stage": "queued"}], idle, [question]),
                ("a hand-off waiting for acceptance", [{"subject": "FX-4", "stage": "stopped", "pending": True}], idle,
                 [question]),
                ("a candidate being checked", [{"subject": "FX-4", "stage": "checking"}], idle, [question]),
                ("a candidate checked", [{"subject": "FX-4", "stage": "synced"}], idle, [question]),
                ("a candidate merging", [{"subject": "FX-4", "stage": "merging"}], idle, [question]),
                ("an assigned lane", merged, [{"id": "lane-1", "state": "assigned"}], [question]),
                ("a working lane", merged, [{"id": "lane-1", "state": "working"}], [question]),
                ("a lane in review", merged, [{"id": "lane-1", "state": "reviewing"}], [question]),
                ("a lane handed off", merged, [{"id": "lane-1", "state": "handed"}], [question]),
                ("nothing holding", merged, idle, [note])):
            with self.subTest(name):
                self.assertEqual(self.parked(queue, lanes, needs), [])

    def test_each_standing_wait_is_one_operator_item_holding_the_close_for_a_merge_wait_only(self) -> None:
        journal = [{"id": 3, "at": "2026-12-01T10:00:00Z", "kind": "wait.named", "subject": "FX-4",
                    "data": {"on": "Finance", "text": "the budget", "holds": "merge"}},
                   {"id": 4, "at": "2026-12-01T11:00:00Z", "kind": "wait.named", "subject": None,
                    "data": {"on": "Legal", "text": "the terms", "holds": "release"}},
                   {"id": 5, "at": "2026-12-01T12:00:00Z", "kind": "wait.named", "subject": "FX-5",
                    "data": {"on": "Ops", "text": "a window", "holds": "merge"}},
                   {"id": 6, "at": "2026-12-01T13:00:00Z", "kind": "wait.cleared", "subject": "FX-5",
                    "data": {"on": "Ops"}, "answers": [5]}]
        items = self.tool.named_wait_needs({"state": {"queue": []}, "journal": journal})
        self.assertEqual([(item["kind"], item["who"], item["holding"], item.get("subject"), item["since"],
                           item["fields"]) for item in items],
                         [("namedWait", "operator", True, "FX-4", "2026-12-01T10:00:00Z",
                           {"entry": 3, "on": "Finance", "holds": "merge", "detail": "the budget"}),
                          ("namedWait", "operator", False, None, "2026-12-01T11:00:00Z",
                           {"entry": 4, "on": "Legal", "holds": "release", "detail": "the terms"})])
        self.assertTrue(items[0]["clears"].endswith("lead-wait-on --clear 3"), items[0]["clears"])

    def test_a_delivery_whose_only_queued_row_a_merge_wait_holds_is_parked(self) -> None:
        item = {"holding": True, "who": "operator", "text": "Waiting on Finance before FX-4's merge: the budget",
                "kind": "namedWait"}
        idle = [{"id": "lane-1", "state": "idle"}]
        wait = {"id": 3, "kind": "wait.named", "subject": "FX-4", "data": {"on": "Finance", "text": "t", "holds": "merge"}}
        queued = [{"subject": "FX-2", "stage": "merged"}, {"subject": "FX-4", "stage": "queued"}]

        def parked(journal: list[dict]) -> list[str]:
            doc = {"state": {"queue": queued, "planned": [], "lanes": idle, "meta": {}}, "journal": journal}
            return self.tool.parked_by(doc, [item])
        self.assertEqual(parked([wait]), [item["text"]])
        # With no wait the same row is in flight, and so it is once the wait clears or when it holds only the release.
        self.assertEqual(parked([]), [])
        self.assertEqual(parked([wait, {"id": 4, "kind": "wait.cleared", "subject": "FX-4", "data": {"on": "Finance"},
                                        "answers": [3]}]), [])
        self.assertEqual(parked([{**wait, "data": {**wait["data"], "holds": "release"}, "subject": None}]), [])
        # An approval's wait naming no story holds the row though the journal never names it.
        self.assertEqual(parked([{**wait, "subject": None, "data": {**wait["data"], "approval": "a1"}}]), [item["text"]])
        # A held row the queue has already taken is under way whatever the wait says.
        queued[1]["stage"] = "checking"
        self.assertEqual(parked([wait]), [])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SpentLaneCloseTests(unittest.TestCase):
    """A lane lead-init seeded assigned to its first story holds the close only while one of its stories is open: one
    whose stories are all settled, queued and merged, or removed by a plan change, holds nothing. A lane that started
    holds it whatever its stories."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_spent_lanes")
        flow_log = Path(tempfile.mkdtemp(prefix="spent-lanes-"))
        self.addCleanup(shutil.rmtree, flow_log, True)
        self.c = types.SimpleNamespace(flow_log=flow_log, stories={}, delivery="FX-1",
                                       lane_checkout=lambda key: flow_log / "lanes" / key)
        for name, value in {"open_work": lambda c, doc: [], "peer_checkouts_left": lambda c: [],
                            "decision_owed": lambda c, doc: False}.items():
            patcher = mock.patch.object(self.tool, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def holds(self, lane: str, planned: list[dict], queue: list[dict]) -> list[str]:
        state = {"finish": [], "lanes": [{"id": "lane-2", "state": lane}], "planned": planned, "queue": queue}
        return self.tool.close_holds(self.c, {"state": state, "journal": []}, [])

    def test_an_assigned_lane_holds_the_close_only_while_one_of_its_stories_is_open(self) -> None:
        story = lambda stage: {"subject": "FX-3", "lane": "lane-2", "stage": stage}
        held = ["lanes not idle or done: lane-2"]
        for lane, planned, queue, holds in (
                ("assigned", [story("settled")], [], []),
                ("assigned", [], [story("merged")], []),
                ("assigned", [story("planned")], [], held),
                ("assigned", [story("building")], [], held),
                ("assigned", [], [story("queued")], held),
                ("assigned", [], [story("stopped")], held),
                ("working", [story("settled")], [], held),
                ("working", [], [story("merged")], held)):
            with self.subTest(lane=lane, planned=planned, queue=queue):
                self.assertEqual(self.holds(lane, planned, queue), holds)

    def test_a_story_a_plan_change_removed_is_closed_and_a_dropped_criterion_keeps_its_story(self) -> None:
        planned = [{"subject": "FX-3", "lane": "lane-2", "stage": "planned"}]
        log = self.c.flow_log / "plan-changes.jsonl"
        log.write_text(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"],
                                   "criteria": ["fx-3-works"], "by": "lead", "why": "One criterion dropped."}) + "\n")
        self.assertEqual(self.holds("assigned", planned, []), ["lanes not idle or done: lane-2"])
        with open(log, "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c2", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope."}) + "\n")
        self.assertEqual(self.holds("assigned", planned, []), [])
        self.assertEqual(self.tool.listener_needed({"lanes": [{"id": "lane-2", "state": "assigned"}], "planned": planned,
                                                    "queue": []}, removed=self.tool.removed_subjects(self.c)), [])


class SupervisorBlockerTests(unittest.TestCase):
    """The supervisor journals what holds the delivery so the lead's wait hears it: a child that won't stay up, once,
    resolved once it has stayed up for a pass; and a lead-suite checkout left under the work folder, removed when its
    run has ended and nothing works in it, else recorded with its fix."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_supervisor_blockers")
        self.tmp = Path(tempfile.mkdtemp(prefix="supervisor-blockers-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=self.repo)
        quieten(self.repo)
        (self.repo / "a.txt").write_text("a\n")
        commit(self.repo, "a")
        self.head = sh("git", "rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        shelf = types.SimpleNamespace(json=lambda rel: {"workRoot": "work"} if rel == ".agents/orchestration.json" else None)
        self.c = types.SimpleNamespace(root=self.repo, work=".orchestration", shelf=shelf, delivery="FX-1")

    def suite_checkout(self, owner: dict | None = None) -> Path:
        suite = self.tool.suite_folder(self.c)
        suite.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{self.head[:12]}-", dir=suite))
        checkout = folder / "checkout"
        sh("git", "worktree", "add", "--detach", "-q", str(checkout), self.head, cwd=self.repo)
        if owner is not None:
            (folder / self.tool.SUITE_OWNER).write_text(json.dumps(owner))
        return checkout

    def test_a_suite_checkout_is_removed_only_when_nothing_uses_it(self) -> None:
        gone_pid = subprocess.Popen(["true"])
        gone_pid.wait()
        left = self.suite_checkout({"pid": gone_pid.pid, "commit": self.head})
        legacy = self.suite_checkout()  # written before runs marked their folder
        running = self.suite_checkout({"pid": os.getpid(), "commit": self.head})
        held = self.suite_checkout()
        (held / "deep").mkdir()
        worker = subprocess.Popen(["sleep", "60"], cwd=held / "deep")  # working below the checkout's top
        self.addCleanup(lambda: (worker.kill(), worker.wait()))
        dirty = self.suite_checkout()
        (dirty / "a.txt").write_text("changed\n")
        branched = self.suite_checkout({"pid": gone_pid.pid, "commit": self.head})
        sh("git", "switch", "-q", "-c", "someone-s-branch", cwd=branched)
        removed, kept = self.tool.clear_suite_checkouts(self.c)
        self.assertEqual(sorted(removed), sorted(f"removed the lead-suite checkout of {self.head[:12]} that a run left "
                                                 f"at {path}" for path in (left, legacy)))
        self.assertFalse(left.parent.exists() or legacy.parent.exists())
        listed = sh("git", "worktree", "list", "--porcelain", cwd=self.repo).stdout
        self.assertNotIn(str(left), listed)
        self.assertEqual(set(kept), {str(running), str(held), str(dirty), str(branched)})
        self.assertIn("it is on a branch, not detached", kept[str(branched)])
        self.assertIn(f"its run (pid {os.getpid()}) is still going", kept[str(running)])
        self.assertIn(f"process {worker.pid} works inside it", kept[str(held)])
        self.assertIn("it holds uncommitted changes", kept[str(dirty)])
        for path in (running, held, dirty, branched):
            self.assertTrue(path.exists(), f"{path} was removed while in use")
            self.assertIn(f"git worktree remove --force {path}", kept[str(path)])
            self.assertIn("the merge queue's serve refuses to run while it is under the work folder", kept[str(path)])

    def test_a_live_run_s_checkout_is_left_with_no_blocker_and_one_its_run_left_is_removed(self) -> None:
        # The owner files the merge queue's guard reads, each way: a live run's checkout is neither removed nor
        # recorded, since serve runs beside it; an older run's folder whose pid runs is kept and recorded, as before;
        # any other is left behind and removed.
        ended = subprocess.Popen(["true"])
        ended.wait()
        values = {"live": os.getpid(), "ended": ended.pid, "started": self.tool.process_started(os.getpid())}
        cases = json.loads((Path(__file__).resolve().parent / "fixtures/suite-owner/owners.json").read_text())["cases"]
        made = {}
        for case in cases:
            owner = case["owner"] and {key: values.get(value, value) for key, value in case["owner"].items()}
            made[case["name"]] = self.suite_checkout(owner and {**owner, "commit": self.head})
            self.assertEqual(self.tool.suite_run_state(made[case["name"]]) == "alive", case["alive"], case["name"])
        journal: list[dict] = []
        sup, written, _ = self.supervisor(journal)
        sup.blockers()
        recorded = [entry["data"]["text"] for entry in written if entry["kind"] == "blocker.recorded"]
        for case in cases:
            checkout = made[case["name"]]
            with self.subTest(case["name"]):
                self.assertEqual(checkout.exists(), case["supervisor"] != "removes")
                self.assertEqual(any(str(checkout) in text for text in recorded), case["supervisor"] == "keeps")
        [older] = [made[case["name"]] for case in cases if case["supervisor"] == "keeps"]
        [kept] = [text for text in recorded if str(older) in text]
        self.assertIn(f"its run (pid {os.getpid()}) is still going", kept)

    def supervisor(self, journal: list[dict], flapping=(), children=None, started=0.0):
        """A Supervisor with the record, flow log and state tool stood in for: what it journals is returned."""
        tool = self.tool
        written, resolutions = [], []
        flow = self.tmp / "flow-log"
        flow.mkdir(exist_ok=True)

        def state_tool(*argv, **_):
            kind = argv[argv.index("--kind") + 1]
            number = (journal[-1]["id"] if journal else 0) + 1
            data = (json.loads(argv[argv.index("--data") + 1]) if "--data" in argv
                    else {"text": argv[argv.index("--text") + 1]})
            journal.append({"id": number, "kind": kind, "data": data, "at": "t",
                            **({"answers": [int(argv[argv.index("--answers") + 1])]} if "--answers" in argv else {})})
            written.append(journal[-1])
            return types.SimpleNamespace(stdout=json.dumps({"ok": True, "entry": {"id": number}}), returncode=0)

        patches = [mock.patch.object(tool, name, value) for name, value in {
            "state_tool": state_tool, "journal_id": lambda done: json.loads(done.stdout)["entry"]["id"],
            "load_state": lambda: {"journal": journal, "state": {"meta": {}}},
            "read_log": lambda name, delivery: list(resolutions) if name == "resolutions" else [],
            "append_log": lambda name, delivery, entry: resolutions.append(entry),
            "lead_file": lambda c, name: flow / f"FX-1.{name}",
            "supervisor_pass_seconds": lambda c: 5}.items()]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        sup = tool.Supervisor.__new__(tool.Supervisor)
        sup.c = self.c
        sup.view, sup.view_pid = None, None
        sup.children = children or {}
        sup.started_at = {name: started for name in sup.children}
        sup.flapping = lambda: tuple(flapping)
        (flow / "FX-1.supervisor.serve.log").write_text("serve: binding_invalid: workRoot must not contain a checkout\n")
        return sup, written, resolutions

    def test_a_flapping_child_is_recorded_once_and_resolved_once_it_has_stayed_up(self) -> None:
        journal: list[dict] = []
        alive = types.SimpleNamespace(poll=lambda: None)
        sup, written, resolutions = self.supervisor(journal, flapping=("serve",), children={"serve": alive},
                                                    started=time.monotonic())
        sup.blockers()
        sup.blockers()  # a later pass while it still flaps records nothing more
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded"])
        text = written[0]["data"]["text"]
        self.assertIn("The supervisor's serve won't stay up; its log is", text)
        self.assertIn("FX-1.supervisor.serve.log, whose last line is: serve: binding_invalid", text)
        # No longer flapping, but up for less than a pass: still open.
        sup.flapping = lambda: ()
        sup.blockers()
        self.assertEqual(len(written), 1)
        # Down: still open.
        sup.children = {"serve": types.SimpleNamespace(poll=lambda: 1)}
        sup.started_at = {"serve": 0.0}
        sup.blockers()
        self.assertEqual(len(written), 1)
        # Up for a pass: resolved, answering the blocker, its reason in the resolutions log.
        sup.children = {"serve": alive}
        sup.blockers()
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded", "blocker.resolved"])
        self.assertEqual(written[1]["answers"], [written[0]["id"]])
        self.assertEqual(resolutions, [{"journal": written[0]["id"],
                                        "why": "the supervisor's serve has stayed up for a pass"}])
        sup.blockers()
        self.assertEqual(len(written), 2, "a settled blocker was journalled again")

    def test_a_flapping_live_view_held_apart_from_the_children_is_resolved_once_it_has_stayed_up(self) -> None:
        journal: list[dict] = []
        sup, written, resolutions = self.supervisor(journal, flapping=("live",))
        view = types.SimpleNamespace(poll=lambda: None)
        sup.view, sup.view_pid = view, 4242
        sup.started_at = {"live": time.monotonic()}
        sup.blockers()
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded"])
        self.assertIn("The supervisor's live won't stay up", written[0]["data"]["text"])
        sup.flapping = lambda: ()
        sup.blockers()  # up for less than a pass
        sup.view = types.SimpleNamespace(poll=lambda: 1)
        sup.started_at = {"live": 0.0}
        sup.blockers()  # down
        self.assertEqual(len(written), 1)
        sup.view = view
        sup.blockers()  # up for a pass
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded", "blocker.resolved"])
        self.assertEqual(resolutions[-1]["why"], "the supervisor's live has stayed up for a pass")

    def test_the_live_view_s_start_is_noted_whether_adopted_or_started(self) -> None:
        tool = self.tool
        sup, _, _ = self.supervisor([])
        state = self.tmp / "state"
        state.mkdir()
        sup.c = types.SimpleNamespace(**vars(self.c), release=self.tmp, state=state)
        sup.started_at, sup.write_lock, sup.say = {}, lambda: None, lambda line: None
        script = str((self.tmp / "skills/orchestrate-work/scripts/render_state.py").resolve())
        before = time.monotonic()
        with mock.patch.multiple(tool, recorded_live=lambda state: {"pid": 4242, "port": 1, "renderState": script},
                                 pid_runs=lambda pid: True, listens=lambda pid, port: True,
                                 live_address=lambda port: f"http://127.0.0.1:{port}/"):
            sup.start_live()  # adopted
        self.assertEqual(sup.view_pid, 4242)
        self.assertGreaterEqual(sup.started_at.get("live", 0.0), before)
        sup.started_at, sup.view, sup.view_pid = {}, None, None
        before = time.monotonic()
        sup.spawn_view = lambda port: (types.SimpleNamespace(pid=4343), 5555)
        with mock.patch.multiple(tool, recorded_live=lambda state: None, live_port_setting=lambda: 0,
                                 live_address=lambda port: f"http://127.0.0.1:{port}/"):
            sup.start_live()  # started
        self.assertEqual(sup.view_pid, 4343)
        self.assertGreaterEqual(sup.started_at.get("live", 0.0), before)

    def test_a_blocker_the_lead_resolved_is_not_resolved_again_nor_recorded_while_it_flaps(self) -> None:
        journal: list[dict] = []
        alive = types.SimpleNamespace(poll=lambda: None)
        sup, written, resolutions = self.supervisor(journal, flapping=("serve",), children={"serve": alive})
        sup.blockers()
        resolutions.append({"journal": written[0]["id"], "why": "the lead's"})
        sup.blockers()
        self.assertEqual(len(written), 1, "a flap the lead resolved was recorded again while it flaps")
        sup.flapping = lambda: ()
        sup.blockers()
        self.assertEqual(len(written), 1, "a blocker the lead resolved was resolved again")

    def test_only_a_flapping_child_s_blocker_is_left_to_its_won_t_stay_up_item(self) -> None:
        flow = self.tmp / "flow-log"
        flow.mkdir(exist_ok=True)
        (flow / "FX-1.supervisor.blockers.json").write_text(json.dumps({"child:serve": 3, "child:live": 5,
                                                                         f"suite:{self.tmp}/x/checkout": 4}))
        with mock.patch.object(self.tool, "lead_file", lambda c, name: flow / f"FX-1.{name}"):
            self.assertEqual(self.tool.flapping_blockers(self.c, ("serve",)), {3})
            self.assertEqual(self.tool.flapping_blockers(self.c, ("serve", "live")), {3, 5})
            # Once it no longer flaps, or with no supervisor to say so, its blocker shows as any other; a suite
            # checkout's blocker always does.
            self.assertEqual(self.tool.flapping_blockers(self.c, ()), set())
        # needs_you applies that filter, and no wider one: with serve flapping only its blocker is left to the "won't
        # stay up" item, and with nothing flapping both blockers show and hold.
        doc = {"journal": [{"id": n, "kind": "blocker.recorded", "data": {"text": f"blocker {n}"}, "at": "t"}
                           for n in (3, 4)], "state": {"queue": [], "meta": {}}}
        c = types.SimpleNamespace(**vars(self.c), state=self.tmp, flow_log=flow, forge={})
        stand_ins = {"tracker_conf": lambda c: {}, "base_head": lambda c: None, "full_health_running": lambda c: None,
                     "lane_needs": lambda state: [], "listener_needed": lambda state, removed=frozenset(): False,
                     "record_needs": lambda doc, items: [], "waits_needing": lambda c, doc, items: [],
                     "say_needs": lambda c, doc, items: items, "read_log": lambda name, delivery: [],
                     "lead_file": lambda c, name: flow / f"FX-1.{name}"}
        with mock.patch.multiple(self.tool, **stand_ins), \
                mock.patch.object(self.tool.tracker_publisher, "needs_you", lambda *a, **k: []):
            blockers = lambda flapping: {item["fields"]["entry"]: item["holding"] for item in
                                         self.tool.needs_you(c, doc, flapping) if item["kind"] == "blocker"}
            self.assertEqual(blockers(("serve",)), {4: True})
            self.assertEqual(blockers(()), {3: True, 4: True})

    def test_a_suite_checkout_blocker_holds_nothing_while_its_run_is_alive_and_is_listed_once_it_has_ended(self) -> None:
        # A blocker the supervisor recorded for a lead-suite checkout while its run went on: the run's own checkout is
        # left out of Needs you and the close while the pid its folder names runs, and listed, holding, once it ends.
        running = self.suite_checkout({"pid": os.getpid(), "commit": self.head})
        legacy = self.suite_checkout()  # written before runs marked their folder: judged as any blocker
        flow = self.tmp / "flow-log"
        flow.mkdir(exist_ok=True)
        (flow / "FX-1.supervisor.blockers.json").write_text(json.dumps({f"suite:{running}": 6, f"suite:{legacy}": 7,
                                                                         "child:serve": 8}))
        doc = {"journal": [{"id": n, "kind": "blocker.recorded", "data": {"text": f"blocker {n}"}, "at": "t"}
                           for n in (6, 7, 8)], "state": {"queue": [], "meta": {}}}
        c = types.SimpleNamespace(**vars(self.c), state=self.tmp, flow_log=flow, forge={})
        stand_ins = {"tracker_conf": lambda c: {}, "base_head": lambda c: None, "full_health_running": lambda c: None,
                     "lane_needs": lambda state: [], "listener_needed": lambda state, removed=frozenset(): False,
                     "record_needs": lambda doc, items: [], "waits_needing": lambda c, doc, items: [],
                     "say_needs": lambda c, doc, items: items, "read_log": lambda name, delivery: [],
                     "lead_file": lambda c, name: flow / f"FX-1.{name}"}
        with mock.patch.multiple(self.tool, **stand_ins), \
                mock.patch.object(self.tool.tracker_publisher, "needs_you", lambda *a, **k: []):
            blockers = lambda: {item["fields"]["entry"]: item["holding"] for item in self.tool.needs_you(c, doc)
                                if item["kind"] == "blocker"}
            self.assertEqual(self.tool.live_suite_blockers(c), {6})
            self.assertEqual(blockers(), {7: True, 8: True})
            gone = subprocess.Popen(["true"])
            gone.wait()
            (running.parent / self.tool.SUITE_OWNER).write_text(json.dumps({"pid": gone.pid, "commit": self.head}))
            self.assertEqual(self.tool.live_suite_blockers(c), set())
            self.assertEqual(blockers(), {6: True, 7: True, 8: True})

    def test_the_lead_s_own_suite_run_is_a_suite_running_item_and_no_blocker_until_it_ends(self) -> None:
        """While a lead-suite run that marked its folder goes on, its checkout journals no blocker and Needs you lists
        one suiteRunning item for the lead, holding nothing. Once the run ends the item goes, and the checkout it left
        is handled as any other: removed here, since nothing uses it. A checkout without the mark whose pid runs still
        journals one blocker."""
        started = self.tool.process_started(os.getpid())
        self.assertTrue(started, "this system can't tell when a process started")
        marked = self.suite_checkout({"pid": os.getpid(), "pidStarted": started, "commit": self.head,
                                      "startedAt": "2026-12-15T01:00:00Z"})
        unmarked = self.suite_checkout({"pid": os.getpid(), "commit": self.head})
        journal: list[dict] = []
        sup, written, _ = self.supervisor(journal)
        sup.blockers()
        recorded = [entry["data"]["text"] for entry in written if entry["kind"] == "blocker.recorded"]
        self.assertEqual([str(unmarked) in text for text in recorded], [True])
        self.assertTrue(marked.exists())
        flow = self.tmp / "flow-log"
        c = types.SimpleNamespace(**vars(self.c), state=self.tmp, flow_log=flow, forge={})
        stand_ins = {"tracker_conf": lambda c: {}, "base_head": lambda c: None, "full_health_running": lambda c: None,
                     "lane_needs": lambda state: [], "listener_needed": lambda state, removed=frozenset(): False,
                     "record_needs": lambda doc, items: [], "waits_needing": lambda c, doc, items: [],
                     "say_needs": lambda c, doc, items: items, "read_log": lambda name, delivery: []}
        doc = {"journal": [], "state": {"queue": [], "meta": {}}}
        with mock.patch.multiple(self.tool, **stand_ins), \
                mock.patch.object(self.tool.tracker_publisher, "needs_you", lambda *a, **k: []):
            running = lambda: [item for item in self.tool.needs_you(c, doc) if item["kind"] == "suiteRunning"]
            [item] = running()
            self.assertEqual((item["holding"], item["who"], item["since"], item["fields"]),
                             (False, "lead", "2026-12-15T01:00:00Z", {"head": self.head}))
            self.assertIn(str(marked.parent / self.tool.SUITE_OWNER), item["source"])
            self.assertNotIn("blocker", [entry["kind"] for entry in self.tool.needs_you(c, doc)])
            ended = subprocess.Popen(["true"])
            ended.wait()
            (marked.parent / self.tool.SUITE_OWNER).write_text(json.dumps(
                {"pid": ended.pid, "pidStarted": started, "commit": self.head, "startedAt": "2026-12-15T01:00:00Z"}))
            self.assertEqual(running(), [])
        sup.blockers()
        self.assertFalse(marked.exists(), "the checkout an ended run left was not handled as any other")

    def test_suite_runs_looks_only_where_a_configuration_names_the_work_folder_s_place(self) -> None:
        # A live, marked run is there to find: a configuration missing any one of the three names finds nothing and
        # raises nothing, and the whole one finds it.
        self.suite_checkout({"pid": os.getpid(), "pidStarted": self.tool.process_started(os.getpid()),
                             "commit": self.head})
        self.assertEqual(len(self.tool.suite_runs(self.c)), 1)
        for name in ("shelf", "root", "work"):
            with self.subTest(missing=name):
                given = types.SimpleNamespace(**{key: value for key, value in vars(self.c).items() if key != name})
                self.assertEqual(self.tool.suite_runs(given), [])

    def test_the_supervisor_s_blockers_are_pinned_where_the_lead_reads_them(self) -> None:
        root = Path(__file__).resolve().parents[1]
        normal = lambda path: " ".join((root / path).read_text(encoding="utf-8").split())
        config = normal("skills/run-delivery/references/config.md")
        self.assertIn("A child that won't stay up is also journalled, once, as a `blocker.recorded` naming the child, its "
                      "log and that log's last line, so a running `lead-wait` wakes on it", config)
        self.assertIn("is removed before `serve` starts and on each pass when its run has ended, no process works inside "
                      "it, it is detached and it holds no change; otherwise it is recorded as a blocker naming it, why it "
                      "stays and the command that removes it, resolved once it is gone.", config)
        skill = normal("skills/run-delivery/SKILL.md")
        self.assertIn("It journals a blocker, which wakes the lead's `lead-wait`, when a child first won't stay up", skill)
        self.assertIn("Its folder names its pid, so a checkout an interrupted run leaves is the supervisor's to remove once "
                      "that run has ended", skill)
        self.assertIn("are journalled as blockers, so your `lead-wait` wakes on them",
                      normal("skills/run-delivery/references/adopting.md"))

    def test_a_suite_checkout_in_use_is_recorded_and_resolved_once_it_has_gone(self) -> None:
        journal: list[dict] = []
        running = self.suite_checkout({"pid": os.getpid(), "commit": self.head})
        sup, written, resolutions = self.supervisor(journal)
        sup.blockers()
        sup.blockers()
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded"])
        self.assertIn(f"A lead-suite checkout of {self.head[:12]} is left at {running}", written[0]["data"]["text"])
        (running.parent / self.tool.SUITE_OWNER).write_text(json.dumps({"pid": 999999999, "commit": self.head}))
        sup.blockers()  # its run has ended: removed, and the blocker resolved
        self.assertFalse(running.exists())
        self.assertEqual([e["kind"] for e in written], ["blocker.recorded", "blocker.resolved"])
        self.assertEqual(resolutions[-1]["why"], f"the lead-suite checkout {running} is gone")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class StoryLensAcceptanceTests(unittest.TestCase):
    """`lead-accept` checks the last round against the story's lenses, its latest round 1 start's when round 1's meta
    says they were chosen and every declared lens otherwise, and prints them with their reason."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def build_fixture(self) -> Fixture:
        """The supervised delivery with two more story lenses, `lens.x` and `lens.y`, and a plan-only `lens.q`."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        m = fx.main
        (m / "docs/review").mkdir()
        conf_path = m / ".agents/run-delivery.json"
        conf = json.loads(conf_path.read_text())
        conf["review"]["lenses"] = {}
        for short, use in (("x", ["story"]), ("y", ["story"]), ("q", ["plan"])):
            (m / f"docs/review/{short}.md").write_text(f"# Lens {short}\n\nWhat {short} asks.\n")
            conf["review"]["lenses"][f"lens.{short}"] = {"short": short, "charter": f"docs/review/{short}.md", "use": use}
        conf_path.write_text(json.dumps(conf, indent=2))
        commit(m, "FX-1: story and plan lenses")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        return fx

    def fixture(self) -> Fixture:
        return kept_fixture(self, self.build_fixture)

    def test_a_chosen_set_is_accepted_and_shown_with_its_reason(self) -> None:
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1", lenses=[((OC, AT, "lens.x"), "x covers the change")])
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"review lenses: {OC}, {AT}, lens.x; reason: x covers the change", out)

    def test_a_last_round_off_the_story_s_set_is_refused(self) -> None:
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1", lenses=[((OC, AT, "lens.x"), "x covers the change")])
        # The story's latest round 1 start names lens.y; its last round carries lens.x instead.
        state_tool(fx, "journal", "--writer", "lane", "--kind", "review.started", "--subject", "FX-2", "--lane",
                   "lane-1", "--data", json.dumps({"round": 1, "head": "0" * 40, "lenses": [OC, AT, "lens.y"],
                                                    "restart": True}))
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn(f"the last journaled round is not approved by every lens of the story's set, {OC}, {AT}, lens.y",
                      out)

    def test_a_restart_s_set_is_the_one_accepted(self) -> None:
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1", lenses=[((OC, AT, "lens.x"), "x first"), ((OC, AT, "lens.y"), "y instead")])
        code, out = fx.flow("lead-accept", "FX-2", "--accept-restarts", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"review lenses: {OC}, {AT}, lens.y; reason: y instead", out)

    def test_a_story_prepared_before_lenses_were_chosen_is_accepted_on_every_declared_lens(self) -> None:
        fx = self.fixture()
        every = [OC, AT, "lens.x", "lens.y", "lens.q"]

        def as_before(review: Path) -> None:
            path = review / "round-1.meta.json"
            meta = {k: v for k, v in json.loads(path.read_text()).items() if k != "lensesReason"}
            path.write_text(json.dumps({**meta, "lenses": every}))

        hand_off(fx, "FX-2", "lane-1", prepared=as_before)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"review lenses: {', '.join(every)}; reason: reason not found", out)

    def test_the_reason_is_read_from_the_kept_evidence_once_the_checkout_is_gone(self) -> None:
        fx = self.fixture()
        m = fx.main
        wt = hand_off(fx, "FX-2", "lane-1", lenses=[((OC, AT, "lens.x"), "x covers the change")])
        kept = Path(fx.call("evidence_dir", "FX-2", cwd=m, delivery="FX-1"))
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(wt / ".orchestration/review/FX-2", kept)
        sh("git", "worktree", "remove", "--force", str(wt), cwd=m)
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 1, out)
        self.assertIn("no checkout at", out)
        self.assertIn(f"review lenses: {OC}, {AT}, lens.x; reason: x covers the change", out)

    def test_with_no_round_1_start_or_a_legacy_meta_every_declared_lens_is_required(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_accepted_lenses")
        declared = [OC, AT, "lens.x", "lens.y", "lens.q"]
        start = lambda lenses, subject="FX-2", n=1: {"kind": "review.started", "subject": subject,
                                                     "data": {"round": n, "lenses": lenses}}
        chosen = {"lenses": [OC, AT, "lens.x"], "lensesReason": "R"}
        for what, journal, meta, expected in (
                ("no start journaled", [], chosen, declared),
                ("only another story's or round's start", [start([OC, AT], "FX-3"), start([OC, AT], n=2)], chosen,
                 declared),
                ("a legacy meta, its start naming a lens no longer declared", [start([OC, AT, "lens.gone"])],
                 {"lenses": [OC, AT, "lens.gone"]}, declared),
                ("no meta found", [start([OC, AT, "lens.x"])], None, declared),
                ("a chosen set, restarted", [start([OC, AT, "lens.y"]), start([OC, AT, "lens.x"])], chosen,
                 [OC, AT, "lens.x"])):
            with self.subTest(what=what):
                self.assertEqual(tool.accepted_lenses(declared, journal, "FX-2", meta), expected)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class RegionOwnershipTests(unittest.TestCase):
    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, file: str, lines: list[str]) -> tuple[Fixture, str]:
        """The delivery with a third lane and FX-4 on it, built once and put back for each case (see `kept_fixture`),
        then `file` added to FX-4's plan and the repository, and lead-init run on it."""
        fx = kept_fixture(self, self.build_lanes)
        plan = fx.main / "docs/plan.md"
        plan.write_text(plan.read_text().replace("- Scenarios: it works.", f"- Scenarios: it works.\n- Files: `{file}`."))
        (fx.main / file).write_text("".join(lines))
        commit(fx.main, "Add the shared file")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx, sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout.strip()

    def build_lanes(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        path = supervised(fx)
        d = json.loads(path.read_text())
        d["lanes"]["lane-3"] = {"owns": []}
        path.write_text(json.dumps(d, indent=2))
        add_story(fx, path, "FX-4", lane="lane-3")
        return fx

    def grant(self, fx: Fixture, file: str, base: str, lane: str, start: int, end: int, *, revoke: bool = False):
        return fx.flow("lead-own", "--revoke-region" if revoke else "--region", file,
                       "--lane", lane, "--base", base, "--start", start, "--end", end, cwd=fx.main)

    def test_disjoint_regions_land_and_a_trespass_gets_no_review_brief(self) -> None:
        for ext in ("txt", "js"):
            with self.subTest(ext=ext):
                file = f"src/shared.{ext}"
                lines = [f"entry {i}\n" if ext == "txt" else f"export const entry{i} = {i};\n" for i in range(32)]
                fx, base = self.fixture(file, lines)
                for lane, start, end in (("lane-1", 2, 8), ("lane-2", 14, 20), ("lane-3", 25, 30)):
                    code, out = self.grant(fx, file, base, lane, start, end)
                    self.assertEqual(code, 0, out)
                code, out = self.grant(fx, file, base, "lane-3", 7, 10)
                self.assertNotEqual(code, 0, out)
                self.assertIn("overlaps", out)
                code, out = fx.flow("lead-own", "--grant", "src/shared.*", "--lane", "lane-1", cwd=fx.main)
                self.assertNotEqual(code, 0, out)
                self.assertIn("conflicts with region claims", out)

                code, out = fx.flow("lead-assign", "FX-4", "--lane", "lane-3", "--title", "Third", cwd=fx.main)
                self.assertEqual(code, 0, out)
                self.assertIn(f"lane-3 [25, 30) at {base[:12]}", out)
                third = fx.lane("FX-4")
                (third / file).write_text("".join(lines[:3] + lines[4:]))
                commit(third, "Delete another lane's line")
                review = third / ".orchestration/review/FX-4"
                review.mkdir(parents=True)
                (review / "context.md").write_text("- fixture evidence\n")
                code, out = fx.flow("review-prepare", "FX-4", "--round", "1", cwd=third)
                self.assertNotEqual(code, 0, out)
                self.assertIn("writer_not_owned", out)
                self.assertFalse(list(review.glob("brief-*")))

                inserted = ["inserted first\n", "inserted second\n"] if ext == "txt" else ["// first\n", "// second\n"]
                hand_off(fx, "FX-2", "lane-1", files={file: "".join(lines[:4] + inserted + lines[4:])})
                hand_off(fx, "FX-3", "lane-2", files={file: "".join(lines[:18] + lines[19:])})
                for key in ("FX-2", "FX-3"):
                    code, out = fx.flow("lead-accept", key, cwd=fx.main)
                    self.assertEqual(code, 0, out)
                    queue_run(fx, key)
                    item = next(item for item in record(fx)["state"]["queue"] if item["subject"] == key)
                    self.assertEqual(item["stage"], "merged", record(fx)["journal"][-5:])
                sh("git", "fetch", "-q", "origin", cwd=fx.main)
                combined = sh("git", "show", f"origin/feature/FX-1:{file}", cwd=fx.main).stdout
                self.assertEqual(combined, "".join(lines[:4] + inserted + lines[4:18] + lines[19:]))

    def test_grant_refuses_overlap_after_mapping_to_a_newer_base(self) -> None:
        file = "src/shared.txt"
        lines = [f"line {i}\n" for i in range(16)]
        fx, base = self.fixture(file, lines)
        code, out = self.grant(fx, file, base, "lane-1", 4, 8)
        self.assertEqual(code, 0, out)
        initial = record(fx)["state"]["laneRegions"]
        (fx.main / file).write_text("above one\nabove two\nabove three\n" + "".join(lines))
        commit(fx.main, "Shift the first claim down three lines")
        code, out = fx.flow("lead-push", cwd=fx.main)
        self.assertEqual(code, 0, out)
        newer = sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout.strip()
        code, out = self.grant(fx, file, newer, "lane-2", 8, 10)
        self.assertNotEqual(code, 0, out)
        self.assertIn("overlaps lane-1's [7, 11)", out)
        self.assertEqual(record(fx)["state"]["laneRegions"], initial)
        code, out = self.grant(fx, file, newer, "lane-2", 11, 14)
        self.assertEqual(code, 0, out)

    def test_accepted_whole_file_candidate_survives_an_unrelated_transfer(self) -> None:
        file = "src/shared.txt"
        fx, base = self.fixture(file, ["first\n", "second\n", "third\n"])
        code, out = self.grant(fx, file, base, "lane-3", 1, 3)
        self.assertEqual(code, 0, out)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-own", "--move", "src/one*", "--from", "lane-1", "--lane", "lane-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        doc = record(fx)
        item = next(item for item in doc["state"]["queue"] if item["subject"] == "FX-2")
        self.assertEqual(item["stage"], "merged", doc["journal"][-3:])

    def test_revocation_blocks_acceptance_and_a_queued_candidate(self) -> None:
        file = "src/shared.txt"
        lines = [f"line {i}\n" for i in range(12)]
        fx, base = self.fixture(file, lines)
        code, out = self.grant(fx, file, base, "lane-1", 3, 8)
        self.assertEqual(code, 0, out)
        checkout = hand_off(fx, "FX-2", "lane-1", files={file: "".join(lines[:4] + ["inserted\n"] + lines[4:])})
        handed = sh("git", "rev-parse", "HEAD", cwd=checkout).stdout.strip()
        code, out = self.grant(fx, file, base, "lane-1", 3, 8, revoke=True)
        self.assertEqual(code, 0, out)
        region = {"path": file, "span": {"first": 3, "after": 8}, "base": {"ref": base, "head": base}}
        [granted] = kinds(fx, "ownership.granted")
        [revoked] = kinds(fx, "ownership.revoked")
        self.assertEqual([(e["lane"], e["data"]) for e in (granted, revoked)], [("lane-1", region)] * 2)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertNotEqual(code, 0, out)
        self.assertIn(file, out)
        code, out = self.grant(fx, file, base, "lane-1", 3, 8)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The check names the hand-off, and is journaled before the acceptance, which may name it.
        [check] = kinds(fx, "handoff.checked")
        [handoff] = kinds(fx, "candidate.handed")
        assert_facts(self, check, "handoff.checked", {"head": handed, "rounds": 1, "afterMerge": False, "noChange": False,
                                                      "notes": ["review evidence captured at that head",
                                                                "marked https://forge.test/pr/1 ready under the "
                                                                "delivery's readyPullRequests grant"]},
                     because=(handoff,))
        self.assertEqual(check["subject"], "FX-2")
        code, out = self.grant(fx, file, base, "lane-1", 3, 8, revoke=True)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        stop = record(fx)["journal"][-1]
        self.assertEqual((stop["kind"], stop["subject"], stop["data"]["reason"]), ("candidate.stopped", "FX-2", "unreviewed_change"), stop)
        self.assertIn("no current whole-file or region claim", stop["data"]["detail"])
        code, out = self.grant(fx, file, base, "lane-1", 8, 12)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The re-queue answers the stop it resolves.
        [requeued] = kinds(fx, "handoff.requeued")
        assert_facts(self, requeued, "handoff.requeued", {"head": handed}, answers=(kinds(fx, "candidate.stopped")[-1],))
        queue_run(fx, "FX-2")
        doc = record(fx)
        item = next(item for item in doc["state"]["queue"] if item["subject"] == "FX-2")
        self.assertEqual(item["stage"], "stopped", item)
        self.assertIsNone(item["syncedHead"], item)
        stop = doc["journal"][-1]
        self.assertEqual((stop["kind"], stop["subject"], stop["data"]["reason"]), ("candidate.stopped", "FX-2", "unreviewed_change"), stop)
        self.assertIn("outside a single owned span", stop["data"]["detail"])
        for branch, head in (("FX-1", base), ("FX-2", handed)):
            remote = sh("git", "ls-remote", "origin", f"refs/heads/feature/{branch}", cwd=fx.main)
            self.assertEqual(remote.stdout.split()[0], head)
        # Stopped again, a second re-queue answers the latest stop, not the one the first already answered.
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        first, second = kinds(fx, "handoff.requeued")
        stops = kinds(fx, "candidate.stopped")
        self.assertEqual((first["answers"], second["answers"]), ([stops[-2]["id"]], [stops[-1]["id"]]))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorPassTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: acceptance, the finish lines, "Needs you" and the close-out."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, *args, **settings) -> Fixture:
        """Built once for each set of settings and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture, *args, **settings)

    def build_fixture(self, **settings) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx, **settings)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx

    def once(self, fx: Fixture) -> dict:
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return listed(self, passes(fx)[-1])

    def handed_fixture(self, **settings) -> tuple[Fixture, Path]:
        """The delivery with FX-2 handed off by lane-1, and its checkout: built once for each set of settings and put
        back for each case, see `kept_fixture`."""
        return kept_fixture(self, self.build_handed, **settings)

    def build_handed(self, **settings) -> tuple[Fixture, Path]:
        fx = self.build_fixture(**settings)
        return fx, hand_off(fx, "FX-2", "lane-1")

    def merged(self, fx: Fixture, key: str, lane: str) -> Path:
        wt = hand_off(fx, key, lane)
        code, out = fx.flow("lead-accept", key, cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, key)
        self.assertTrue([e for e in kinds(fx, "candidate.merged") if e.get("subject") == key], record(fx)["journal"][-3:])
        return wt

    def queue_after(self, fx: Fixture, key: str = "FX-3", after: str = "FX-2", lane: str = "lane-2") -> dict:
        """The lead queues ``key``'s assignment on ``after``'s merge; returns its assignment.queued."""
        code, out = fx.flow("lead-assign", key, "--lane", lane, "--title", "Lane 2", "--after", after, cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"queued {key} for {lane}: the supervisor assigns it when {after} merges", out)
        return kinds(fx, "assignment.queued")[-1]

    def given(self, fx: Fixture, key: str = "FX-3") -> list[dict]:
        # lead-init's seeded assignment of a lane's first story is not one the lead or the supervisor gave.
        return [entry for entry in kinds(fx, "lane.assigned")
                if entry["subject"] == key and not entry["data"].get("seeded")]

    def test_a_pass_ends_a_killed_lanes_run_with_the_results_its_file_holds_and_a_later_pass_leaves_it(self) -> None:
        fx = self.fixture()
        run = {"run": "r1", "kind": "check", "head": "a" * 40}
        state_tool(fx, "journal", "--writer", "lane", "--kind", "lane.run.started", "--subject", "FX-2", "--lane", "lane-1",
                   "--data", json.dumps({**run, "total": 52}))
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        results = [{"check": f"check-{n}", "result": "passed", "seconds": 2} for n in range(9)] + [
            {"check": "check-9", "result": "failed", "seconds": 3, "failing": ["tests.a.B.test_c"]}]
        folder = fx.tmp / "record/lane-runs"
        folder.mkdir()
        (folder / "FX-2.json").write_text(json.dumps({
            "version": "lane-run/1", **run, "story": "FX-2", "pid": gone.pid, "startedAt": "2026-12-01T09:00:00Z",
            "total": 52, "done": 10, "results": results, "preparing": False, "waiting": None, "check": None,
            "advancedAt": "2026-12-01T09:10:00Z"}))
        self.assertEqual(self.once(fx)["laneRuns"], "FX-2's check run, stopped after 10 of 52 checks")
        [start], [end] = kinds(fx, "lane.run.started"), kinds(fx, "lane.run.finished")
        assert_facts(self, end, "lane.run.finished", {**run, "result": "stopped", "stopped": True, "failed": ["check-9"],
                                                      "results": results}, answers=(start,))
        self.assertEqual(self.once(fx)["laneRuns"], "none")
        self.assertEqual(kinds(fx, "lane.run.finished"), [end])

    def test_a_queued_assignment_of_a_story_lead_init_never_seeded_waits_through_the_starts_step(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        # Lane 2's second story: lead-init seeds only each lane's first, so nothing assigns FX-4.
        add_story(fx, fx.main / ".agents/deliveries/FX-1.json", "FX-4", lane="lane-2")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("FX-4", [item["subject"] for item in record(fx)["state"]["planned"]])
        self.assertEqual(self.given(fx, "FX-4"), [])
        self.queue_after(fx, key="FX-4")
        # A pass before the blocker merges: the starts step journals no assignment, recorded late, for a story whose
        # assignment is still queued, and the queued one stands.
        self.once(fx)
        self.assertEqual([e for e in kinds(fx, "lane.assigned") if e["subject"] == "FX-4"], [])
        self.assertIn("FX-4", delivery_state.pending_assignments(record(fx)))

    def test_queued_assignment_and_dispatch_both_observe_a_hold_and_a_changed_revision(self):
        from tests.test_run_delivery import StrategyDelivery

        def setup(fx):
            path = supervised(fx)
            value = json.loads(path.read_bytes())
            value["stories"]["FX-2"]["inApp"] = "none"
            path.write_text(json.dumps(value, indent=2) + "\n")
            return path

        example = StrategyDelivery(self, setup=setup)
        fx = example.fx
        example.accept()
        example.go("lead-init")
        (fx.tmp / "record").symlink_to(example.record, target_is_directory=True)
        (fx.tmp / "flow-log").symlink_to(example.record.parent / "flow-log", target_is_directory=True)
        queued = self.queue_after(fx)
        hold = ["lead-hold", "FX-3"]
        self.assertIn("unassigned", example.go("lane-start", "FX-3", ok=False))
        self.assertFalse((example.root / "lanes/FX-3").exists())
        example.go(*hold, "--text", "Wait for the operator")
        self.assertIn("waits", self.once(fx)["assignments"])
        # A real commit on the local forge. The supervisor still checks that its tree actually landed.
        wt = fx.lane("FX-2")
        (wt / "src/one.txt").write_text("landed\n")
        commit(wt, "FX-2: blocker")
        landed = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-1", cwd=wt)
        state_tool(fx, "journal", "--kind", "candidate.merged", "--subject", "FX-2",
                   "--data", json.dumps({"head": landed}))
        # The incoming branch alone cannot authorize this new scope. Reconcile the queue's
        # base and the lead checkout, then renew the affected grants against the landing.
        self.assertIn("base moved", self.once(fx)["assignments"])
        self.assertEqual(self.given(fx), [])
        state_tool(fx, "patch", "--writer", "runner", "--version", str(example.show()["version"]),
                   "--patch", json.dumps({"meta": {"baseHead": landed}}))
        sh("git", "merge", "--ff-only", landed, cwd=fx.main)
        example.refresh_grants(example.scope())
        self.assertIn("paused", self.once(fx)["assignments"])
        self.assertEqual(self.given(fx), [])
        self.assertIn("FX-3", delivery_state.pending_assignments(record(fx)))
        example.dispatch("FX-3", ok=False)
        example.go(*hold, "--clear")
        self.assertIn("consent", self.once(fx)["assignments"])
        self.assertEqual(self.given(fx), [])
        self.assertIn(landed, example.consent("FX-3"))
        self.assertIn("assigned FX-3", self.once(fx)["assignments"])
        [given] = self.given(fx)
        self.assertEqual((given["answers"], given["data"]["base"]), ([queued["id"]], landed))
        example.go(*hold, "--text", "Hold the first launch")
        self.assertIn("paused", example.dispatch("FX-3", ok=False))
        changed = ["lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", "--note", "New instructions"]
        self.assertIn("paused", example.go(*changed, ok=False))
        example.go(*hold, "--clear")
        self.assertIn("consent", example.dispatch("FX-3", ok=False))
        self.assertEqual(example.received(), [])
        self.assertIn("New instructions", example.consent("FX-3"))
        example.go(*changed)
        receipt = example.dispatch("FX-3")
        self.assertEqual(example.dispatch("FX-3"), receipt)
        self.assertEqual([row["action"] for row in example.received()], ["start"])
        more = [*changed[:-1], "One more"]
        example.go(*hold, "--text", "Hold a continuation")
        self.assertIn("paused", example.go(*more, ok=False))
        example.go(*hold, "--clear")
        example.dispatch("FX-3", ok=False)
        self.assertIn("Continue", example.consent("FX-3"))
        example.go(*more)
        example.go(*hold, "--text", "Still waiting")
        self.assertIn("paused", example.dispatch("FX-3", ok=False))
        self.assertEqual(len(example.received()), 1)
        example.go(*hold, "--clear")
        self.assertIn("unconfirmed", example.dispatch("FX-3", lose=True, ok=False))
        self.assertIn("unconfirmed", example.dispatch("FX-3", ok=False))
        first, second = example.received()
        self.assertEqual([first["assignments"][0]["note"], second["assignments"][0]["note"]],
                         ["New instructions", "One more"])
        self.assertNotEqual(first["assignments"][0]["revision"], second["assignments"][0]["revision"])
        self.assertEqual((second["action"], second["arguments"], second["session"]),
                         ("message", {}, receipt["session"]))
        self.assertNotEqual(first["operation"], second["operation"])

    def test_a_queued_assignment_is_given_once_its_blocker_merges_from_its_merge_commit(self) -> None:
        fx = self.fixture()
        m = fx.main
        for argv, said in ((("--after", "FX-2", "--own-co-changed"), "--after with --own-co-changed is refused"),
                           (("--after", "FX-9"), "--after FX-9 isn't another story of FX-1"),
                           (("--after", "FX-3"), "--after FX-3 isn't another story of FX-1")):
            code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", *argv, cwd=m)
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
        self.assertEqual(kinds(fx, "assignment.queued"), [])
        queued = self.queue_after(fx)
        assert_facts(self, queued, "assignment.queued", {"lane": "lane-2", "title": "Lane 2", "after": "FX-2"})
        self.assertEqual(self.given(fx), [])
        [wait] = [w for w in delivery_state.waits(record(fx)) if w["subject"] == "FX-3"]
        self.assertEqual((wait["cause"], wait["on"], wait["words"]), ("queued", "FX-2", "Starts on Lane 2 when FX-2 merges."))
        # Another pass before the blocker merges gives nothing.
        last = self.once(fx)
        self.assertEqual(last["assignments"], "FX-3 waits for FX-2 to merge")
        self.assertEqual(self.given(fx), [])
        self.merged(fx, "FX-2", "lane-1")
        sh("git", "fetch", "-q", "origin", cwd=m)
        landed = sh("git", "rev-parse", "origin/feature/FX-1", cwd=m).stdout.strip()
        last = self.once(fx)
        message = fx.tmp / "flow-log/FX-1.assignments/FX-3.md"
        self.assertEqual(last["assignments"], f"assigned FX-3 to lane-2 from {landed[:12]}, where FX-2 landed; its "
                         f"message is {message}")
        [given] = self.given(fx)
        assert_facts(self, given, "lane.assigned", {"title": "Thing two", "base": landed}, answers=(queued,))
        said = message.read_text()
        self.assertTrue(said.startswith("You are lane-2 in the FX-1 delivery."), said)
        self.assertIn(f"Its blocker landed at {landed[:12]}; feature/FX-1 holds it, so begin from there.", said)
        self.assertEqual(next(row for row in record(fx)["state"]["lanes"] if row["id"] == "lane-2")["state"], "assigned")
        self.assertEqual(delivery_state.pending_assignments(record(fx)), {})
        # The next pass gives nothing more.
        last = self.once(fx)
        self.assertEqual(last["assignments"], "none queued")
        self.assertEqual(len(self.given(fx)), 1)

    def stranded(self, last: dict) -> list[dict]:
        return [item for item in last["needsYou"] if item.get("kind") == "assignmentStranded"]

    def test_a_queued_assignment_ends_at_a_withdrawal_or_a_plain_assignment_and_strands_on_a_canceled_blocker(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-assign", "FX-3", "--withdraw", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("FX-3 has no queued assignment to withdraw; nothing was withdrawn", out)
        first = self.queue_after(fx)
        # The tracker reads the blocker canceled with no merged row: one item in Needs you, from the pass itself.
        snapshot = fx.tmp / "record/snapshots/tracker.json"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(json.dumps({"source": "tracker", "takenAt": "2026-12-20T00:00:00Z",
                                        "items": [{"subject": "FX-2", "state": "canceled"}]}))
        [item] = self.stranded(self.once(fx))
        self.assertEqual((item["subject"], item["holding"], item["text"]),
                         ("FX-3", False, "FX-3 was to start on lane-2 when FX-2 merged, and FX-2 closed without merging"))
        code, out = fx.flow("lead-assign", "FX-3", "--withdraw", "--lane", "lane-2", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("--withdraw takes the stories alone", out)
        self.assertIn("FX-3", delivery_state.pending_assignments(record(fx)))
        code, out = fx.flow("lead-assign", "FX-3", "--withdraw", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("withdrew FX-3's queued assignment: it was to start on lane-2 when FX-2 merged", out)
        assert_facts(self, kinds(fx, "assignment.withdrawn")[-1], "assignment.withdrawn", {}, answers=(first,))
        self.assertEqual(self.stranded(self.once(fx)), [])
        snapshot.unlink()
        second = self.queue_after(fx)
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", cwd=m)
        self.assertEqual(code, 0, out)
        [given] = self.given(fx)
        self.assertEqual(given["answers"], [second["id"]])
        self.assertNotIn("base", given["data"])
        self.assertEqual(delivery_state.pending_assignments(record(fx)), {})
        self.merged(fx, "FX-2", "lane-1")
        self.assertEqual(self.once(fx)["assignments"], "none queued")
        self.assertEqual(len(self.given(fx)), 1)
        # --after a blocker that has merged already assigns at once, and queues nothing.
        queued = len(kinds(fx, "assignment.queued"))
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", "--after", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("FX-2 has merged already, so FX-3 is assigned now", out)
        self.assertEqual(len(kinds(fx, "assignment.queued")), queued)
        self.assertEqual(len(self.given(fx)), 2)

    def test_a_blocker_landed_beside_two_outside_commits_gives_the_assignment_from_its_landed_commit(self) -> None:
        fx = self.fixture()
        m = fx.main
        queued = self.queue_after(fx)
        wt = hand_off(fx, "FX-2", "lane-1")
        head = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        for name in ("outside-a", "outside-b"):
            (m / f"{name}.txt").write_text(f"{name}\n")
            commit(m, f"FX-1: {name}, outside the queue")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        beside = sh("git", "rev-list", "--reverse", "HEAD~2..HEAD", cwd=m).stdout.split()
        # Another story's merge, already on the base, gives nothing: only the blocker's merge does.
        state_tool(fx, "journal", "--kind", "candidate.merged", "--subject", "FX-4", "--data", json.dumps({"head": beside[0]}))
        self.assertEqual(self.once(fx)["assignments"], "FX-3 waits for FX-2 to merge")
        self.assertEqual(self.given(fx), [])
        self.assertIn("FX-3", delivery_state.pending_assignments(record(fx)))
        state_tool(fx, "journal", "--kind", "candidate.merged", "--subject", "FX-2",
                   "--data", json.dumps({"head": head, "beside": beside}))
        # The base holds the outside commits, not the landing: nothing is given, and the pass says why.
        last = self.once(fx)
        self.assertEqual(last["assignments"], "FX-3 waits for FX-2's merge to reach origin/feature/FX-1")
        self.assertEqual(self.given(fx), [])
        sh("git", "fetch", "-q", "origin", "feature/FX-2", cwd=m)
        sh("git", "merge", "-q", "--no-ff", "-m", "FX-1: land FX-2 beside the outside commits", "FETCH_HEAD", cwd=m)
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        landed = sh("git", "rev-parse", "HEAD", cwd=m).stdout.strip()
        self.once(fx)
        [given] = self.given(fx)
        self.assertEqual((given["data"]["base"], given["answers"]), (landed, [queued["id"]]))
        self.assertNotEqual(landed, beside[-1])

    def test_a_story_added_without_its_why_holds_neither_an_acceptance_nor_a_pass(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = plan_delivery(fx, supervised(fx))
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        hand_off(fx, "FX-2", "lane-1")
        add_story(fx, path, "FX-4")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        changes = fx.tmp / "flow-log/plan-changes.jsonl"
        logged = changes.read_bytes()
        # The acceptance stands, and says the plan waits for the story's reason.
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("plan: not rebuilt: FX-4 has no `why`", out)
        self.assertIn("accepted FX-2", out)
        # The supervisor's pass goes on with the story unregistered, and says why.
        last = self.once(fx)
        self.assertIn("registration refused: FX-4 has no `why`", "; ".join(last["reconcile"]))
        self.assertTrue(any(line.startswith("forgeSnapshot:") for line in last["reconcile"]), last["reconcile"])
        self.assertNotIn("FX-4", [p["subject"] for p in record(fx)["state"]["planned"]])
        self.assertEqual(changes.read_bytes(), logged, "an added change with no reason was recorded")

    def test_a_pass_parks_a_delivery_only_the_operator_can_move_and_unparks_it_once_answered(self) -> None:
        fx = self.fixture()
        for lane in ("lane-1", "lane-2"):
            state_tool(fx, "focus", "--lane", lane, "--text", "waits on the operator", "--state", "idle")
        code, out = fx.flow("lead-ask", "--text", "Ship the candidate?", "--recommend", "Ship it.", "--reason",
                            "release-approval", cwd=fx.main)
        self.assertEqual(code, 0, out)
        directory = fx.tmp / "record"
        member = json.loads((fx.main / ".agents/orchestration.json").read_text())["state"]
        last = self.once(fx)
        [parked] = [item for item in last["needsYou"] if item["kind"] == "parked"]
        self.assertFalse(parked["holding"])
        self.assertIn("every 1800 seconds until something happens", parked["text"])
        written = json.loads((directory / delivery_state.PARKED_FILE).read_text())
        self.assertEqual(written["why"], [item["text"] for item in last["needsYou"] if item["kind"] == "question"])
        self.assertEqual(delivery_state.parked_interval(directory, member), 1800)
        # A second pass parked keeps when it was parked.
        self.once(fx)
        self.assertEqual(json.loads((directory / delivery_state.PARKED_FILE).read_text())["since"], written["since"])
        # The answer is a journal entry: serve reads the sources at once, and the next pass unparks the delivery.
        question = max(entry["id"] for entry in record(fx)["journal"] if entry["kind"] == "question.asked")
        code, out = fx.flow("lead-answer", str(question), "--text", "Ship it.", "--by", "ama", "--session", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIsNone(delivery_state.parked_interval(directory, member))
        last = self.once(fx)
        self.assertFalse([item for item in last["needsYou"] if item["kind"] == "parked"], last["needsYou"])
        self.assertFalse((directory / delivery_state.PARKED_FILE).exists())
        self.assertIsNone(delivery_state.parked_interval(directory, member))
        # A binding that never parks: the same wait writes no file and no item.
        binding = fx.main / ".agents/orchestration.json"
        kept = binding.read_text()
        self.addCleanup(binding.write_text, kept)
        binding.write_text(json.dumps({**json.loads(kept), "state": {**member, "parkedRefreshSeconds": 0}}, indent=2))
        code, out = fx.flow("lead-ask", "--text", "Ship the next one?", "--recommend", "Ship it.", "--reason",
                            "release-approval", cwd=fx.main)
        self.assertEqual(code, 0, out)
        last = self.once(fx)
        self.assertTrue([item for item in last["needsYou"] if item["kind"] == "question"], last["needsYou"])
        self.assertFalse([item for item in last["needsYou"] if item["kind"] == "parked"], last["needsYou"])
        self.assertFalse((directory / delivery_state.PARKED_FILE).exists())

    def test_a_transient_ready_is_retried_for_120_seconds(self) -> None:
        outs = {}
        for readies, code, sleeps in (("transient", 1, [5, 10, 20, 40, 45]), ("transient:2", 0, [5, 10])):
            with self.subTest(readies):
                fx, _ = self.handed_fixture()
                clocked = fx.tmp / "clock.json"
                clocked.write_text(json.dumps({"now": 1_800_000_000}))
                said, outs[readies] = fx.flow("lead-accept", "FX-2", cwd=fx.main, env={
                    **fx.env, "FAKE_FORGE_READY": readies, "RUN_DELIVERY_CLOCK": str(clocked)})
                self.assertEqual(said, code, outs[readies])
                self.assertEqual(json.loads(clocked.read_text())["sleeps"], sleeps)
                item = next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")
                draft = json.loads((fx.tmp / "forge.json").read_text())["https://forge.test/pr/1"]["draft"]
                self.assertEqual((bool(item.get("pending")), draft), (code != 0, code != 0), outs[readies])
        self.assertIn("couldn't be marked ready, so the hand-off stays pending", outs["transient"])
        self.assertIn("forge ready failed transiently (exit 75): forge: 503 Service Unavailable", outs["transient"])
        self.assertIn("retried for 120 seconds", outs["transient"])
        self.assertIn("accepted FX-2", outs["transient:2"])

    def test_a_failed_ready_leaves_the_hand_off_pending_and_names_the_adapter(self) -> None:
        fx, _ = self.handed_fixture()
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main, env={**fx.env, "FAKE_FORGE_READY": "refuse"})
        self.assertEqual(code, 1, out)
        self.assertIn("couldn't be marked ready, so the hand-off stays pending", out)
        self.assertIn("tools/fake_forge.py", out)
        item = next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")
        self.assertTrue(item.get("pending"), item)
        # An acceptance refused for another reason never marks the draft ready.
        wt = fx.main / "lanes/FX-2"
        (wt / "src/one.txt").write_text("one, moved on\n")
        commit(wt, "FX-2: moved after its hand-off")
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-2", cwd=wt)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("is not at the handed head", out)
        self.assertTrue(json.loads((fx.tmp / "forge.json").read_text())["https://forge.test/pr/1"]["draft"],
                        "a refused acceptance marked the draft ready")

    def merged_by_hand(self, fx: Fixture, key: str, lane: str, wt: Path | None = None) -> Path:
        """A story handed off and waiting for the lead (from its checkout `wt`, when it already is), then merged outside
        the queue with its head landing on the base."""
        wt = wt or hand_off(fx, key, lane)
        head = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:refs/heads/feature/FX-1", cwd=wt)
        forge = json.loads((fx.tmp / "forge.json").read_text())
        url = next(u for u, pr in forge.items() if pr["source"] == f"feature/{key}")
        forge[url].update(state="merged", head=head)
        (fx.tmp / "forge.json").write_text(json.dumps(forge))
        (fx.main / "tools/snapshot.py").write_text(
            "import datetime, json\n"
            "print(json.dumps({'takenAt': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), "
            f"'source': 'forge', 'items': [{{'subject': {key!r}, 'state': 'merged', 'head': {head!r}, "
            f"'changeRequest': {url!r}}}]}}))\n")
        return wt

    def test_a_merge_before_the_lead_accepted_keeps_its_checkout_and_says_so_until_accepted(self) -> None:
        fx, wt = self.handed_fixture()
        wt = self.merged_by_hand(fx, "FX-2", "lane-1", wt)
        last = self.once(fx)
        self.assertTrue(wt.exists(), "the pass removed the checkout lead-accept reads")
        self.assertIn("FX-2: waits for the lead's decision on its merge", last["cleanup"])
        self.assertTrue(any("before the lead accepted it" in line for line in last["reconcile"]), last["reconcile"])
        waiting = [item for item in last["needsYou"] if "merged before you accepted" in item["text"]]
        self.assertEqual([item["holding"] for item in waiting], [True], last["needsYou"])
        self.assertIn("(candidate.merged)", waiting[0]["source"])
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # Checked after its merge, the check still names the hand-off, not the merge recovered after it.
        [check] = kinds(fx, "handoff.checked")
        [handed] = kinds(fx, "candidate.handed")
        self.assertEqual((check["data"]["afterMerge"], check["because"]), (True, [handed["id"]]))
        self.assertLess(handed["id"], kinds(fx, "candidate.merged")[-1]["id"])
        last = self.once(fx)
        self.assertEqual([item for item in last["needsYou"] if "merged before you accepted" in item["text"]], [])
        self.assertFalse(wt.exists(), "the checkout outlived the lead's decision")

    def test_a_journaled_decision_also_ends_the_wait_on_a_merge_before_the_lead_accepted(self) -> None:
        fx, wt = self.handed_fixture()
        wt = self.merged_by_hand(fx, "FX-2", "lane-1", wt)
        self.once(fx)
        self.assertTrue(wt.exists())
        code, out = fx.flow("lead-decide", "--subject", "FX-3", "--text", "About other work", "--why", "FX-3 changed",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        # A story of the record is its own ticket: nothing more is said. A subject that isn't one posts on the epic,
        # and lead-decide and lead-block say so; nothing is refused.
        self.assertNotIn("isn't a ticket of this delivery", out)
        epic = json.loads((fx.tmp / "record/state.json").read_text())["meta"]["trackerParent"]
        where = f"main-pr isn't a ticket of this delivery: its tracker update posts on the epic {epic}, naming it"
        code, out = fx.flow("lead-decide", "--subject", "main-pr", "--text", "Merge it as it stands", "--why",
                            "its review covers it", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[:2], [f"recorded decision {kinds(fx, 'decision.recorded')[-1]['id']}", where])
        code, out = fx.flow("lead-block", "--subject", "main-pr", "--text", "the PR's check is down", cwd=fx.main)
        self.assertEqual(code, 0, out)
        blocker = kinds(fx, "blocker.recorded")[-1]
        self.assertEqual(blocker["subject"], "main-pr")
        self.assertEqual(out.splitlines()[1], where)
        code, out = fx.flow("lead-resolve", str(blocker["id"]), "--why", "it answers again", cwd=fx.main)
        self.assertEqual(code, 0, out)
        last = self.once(fx)
        self.assertTrue(wt.exists(), "a decision on other work released this checkout")
        self.assertTrue([item for item in last["needsYou"] if "merged before you accepted" in item["text"]])
        [merge] = kinds(fx, "candidate.merged")
        code, out = fx.flow("lead-decide", "--subject", "FX-2", "--text", "Merged as it stands", "--why",
                            "its review already covers it", "--because", str(merge["id"]), cwd=fx.main)
        self.assertEqual(code, 0, out)
        decided = kinds(fx, "decision.recorded")[-1]
        self.assertEqual(out.splitlines()[0], f"recorded decision {decided['id']}")
        self.assertEqual(decided["subject"], "FX-2")
        assert_facts(self, decided, "decision.recorded",
                     {"text": "Merged as it stands", "why": "its review already covers it"}, because=(merge,))
        last = self.once(fx)
        self.assertEqual([item for item in last["needsYou"] if "merged before you accepted" in item["text"]], [])
        self.assertFalse(wt.exists())

    def test_lead_cleanup_leaves_the_checkout_a_decision_still_needs(self) -> None:
        fx, wt = self.handed_fixture()
        wt = self.merged_by_hand(fx, "FX-2", "lane-1", wt)
        self.once(fx)
        code, out = fx.flow("lead-cleanup", "FX-2", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertIn("waits for the lead's decision", out)
        code, out = fx.flow("lead-cleanup", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("FX-2: waits for the lead's decision", out)
        self.assertIn("FX-3:", out, "the sweep stopped at the story it held")
        self.assertTrue(wt.exists(), "lead-cleanup removed the checkout lead-accept reads")
        self.assertTrue([item for item in self.once(fx)["needsYou"] if "merged before you accepted" in item["text"]],
                        "cleaning up released the hold with no decision")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-cleanup", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertFalse(wt.exists())

    def test_what_counts_as_a_merge_still_awaiting_the_lead(self) -> None:
        fx = self.fixture()
        self.merges_awaiting_the_lead(fx)
        # The same cases in this process: the installed tool reads its acceptance log as the module does.
        tool = loaded_run_delivery(self, "run_delivery_for_skipped_merges")
        accepted: list[dict] = []
        with mock.patch.object(tool, "read_log", lambda name, subject: list(accepted) if name == "acceptance" else []):
            self.merges_awaiting_the_lead(fx, lambda doc, item, head: (
                accepted.clear(), accepted.extend([{"head": head}] if head else []), tool.unaccepted_merge(doc, item))[2])

    def merges_awaiting_the_lead(self, fx: Fixture, found_by=None) -> None:
        """As facts with other text in every prose field: the acceptance the merge skipped is read from its facts, and
        what settles it from the kind the lead journals. As sentences alone, the entries are refused at the journal."""
        skipped = "Recorded from a forge snapshot: merged at x, not recorded by the runner before the lead accepted it"
        merge = lambda id, summary=skipped, subject="S": {
            "id": id, "kind": "candidate.merged", "subject": subject,
            "data": {"head": "a" * 40, **({"acceptanceSkipped": True} if summary == skipped else {})}}
        decision = lambda id, subject="S": {"id": id, "kind": "handoff.checked", "subject": subject, "data": {
            "head": "a" * 40, "rounds": 1, "afterMerge": True, "noChange": False, "notes": [skipped]}}
        older_shape_refused(self, *({"id": id, "at": "2026-01-01T00:00:00Z", "kind": kind, "lane": None, "subject": "S",
                                     "summary": words}
                                    for id, kind, words in ((5, "candidate.merged", skipped), (6, "decision.recorded", "d"))))
        item = {"subject": "S", "stage": "merged", "head": "h1"}
        log = fx.tmp / "flow-log/S.acceptance.jsonl"
        for name, journal, accepted, queued, awaits in (
                ("a merge that skipped the lead", [merge(5)], None, item, 5),
                ("a merge through the queue, unaccepted", [merge(5, "Merged at x")], None, item, None),
                ("no merge entry yet", [], None, item, None),
                ("another story's skipped merge", [merge(5, subject="T")], None, item, None),
                ("a decision follows it", [merge(5), decision(6)], None, item, None),
                ("a decision before it", [decision(4), merge(5)], None, item, 5),
                ("a decision on another story", [merge(5), decision(6, "T")], None, item, 5),
                ("a later entry of another kind", [merge(5), {"id": 6, "kind": "review.round", "subject": "S", "data": {
                    "round": 1, "startedAt": "2026-01-01T00:00:00Z", "finishedAt": "2026-01-01T00:01:00Z",
                    "verdicts": {}, "findings": []}}],
                 None, item, 5),
                ("the latest merge is what counts, skipped", [merge(4, "Merged at x"), merge(5)], None, item, 5),
                ("the latest merge is what counts, not skipped", [merge(4), merge(5, "Merged at x")], None, item, None),
                ("an acceptance at its head", [merge(5)], "h1", item, None),
                ("an acceptance at another head", [merge(5)], "h0", item, 5),
                ("put back in the queue since", [merge(5)], None, {**item, "stage": "queued"}, None)):
            with self.subTest(name, in_process=found_by is not None):
                doc = {"state": {"queue": []}, "journal": journal}
                if found_by is not None:
                    found = found_by(doc, queued, accepted)
                else:
                    log.unlink(missing_ok=True)
                    if accepted:
                        log.write_text(json.dumps({"head": accepted}) + "\n")
                    found = fx.call("unaccepted_merge", doc, queued, cwd=fx.main, delivery="FX-1")
                self.assertEqual(found and found["id"], awaits)

    def test_a_reconciles_reports_are_read_from_its_output_and_anything_else_reports_nothing(self) -> None:
        fx = self.fixture()
        for output, lines in ((json.dumps({"reports": [{"subject": "S", "note": "n"}, {"subject": None, "note": "m"}]}),
                               ["S: n", "the record: m"]),
                              (json.dumps({"ok": False, "code": "x"}), []), ("", []), (None, []), ("not json", []), ("[1]", [])):
            with self.subTest(output=output):
                self.assertEqual(fx.call("reconcile_report_lines", output, cwd=fx.main), lines)

    def test_a_merge_through_the_queue_needs_no_decision_and_cleans_up(self) -> None:
        fx = self.fixture()
        wt = self.merged(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        last = self.once(fx)
        self.assertEqual([item for item in last["needsYou"] if "merged before you accepted" in item["text"]], [])
        self.assertFalse(wt.exists())
        # The record this module reads in-process is the one the installed tool prints across the process boundary.
        read, printed = record(fx), shown(fx)
        for part in ("state", "journal", "publication", "focus"):
            self.assertEqual(read[part], printed[part], part)

    def test_a_leftover_wait_on_a_merged_item_does_not_open_its_handed_proof(self) -> None:
        fx = self.fixture()
        doc = {"state": {"queue": [{"subject": subject, "stage": stage, **({"pending": True} if waits else {})}
                                   for subject, stage, waits in (("left", "merged", True), ("done", "merged", False),
                                                                 ("waits", "queued", True), ("taken", "queued", False),
                                                                 ("stopped", "stopped", False))]}, "journal": []}
        states = {subject: fx.call("proof_state", None, {}, doc, {"subject": subject}, "handed", cwd=fx.main)
                  for subject in ("left", "done", "waits", "taken", "stopped", "absent")}
        self.assertEqual(states, {"left": "done", "done": "done", "waits": "open", "taken": "done", "stopped": "open",
                                  "absent": "open"})

    def test_a_settled_storys_checkout_is_cleaned_when_its_lane_is_reassigned_before_the_pass(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = plan_delivery(fx, supervised(fx))
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wt = fx.lane("FX-2")
        code, out = fx.flow("handoff", "FX-2", "--no-change", "--evidence", "one-loads and one-fails hold", cwd=wt)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The lane takes its next story before any pass runs: it is no longer idle.
        add_story(fx, path, "FX-4", why="The lane's next story.")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-assign", "FX-4", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(next(l for l in record(fx)["state"]["lanes"] if l["id"] == "lane-1")["state"], "assigned")
        self.once(fx)
        self.assertFalse(wt.exists(), "the settled story's checkout stayed once its lane took other work")

    def test_a_story_settled_with_no_change_counts_for_the_close_and_the_stories_finish_line(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = plan_delivery(fx, supervised(fx))
        d = json.loads(path.read_text())
        d["finish"] = [{"id": "stories", "label": "Every story", "text": "Each item merged, or closed with a recorded reason",
                        "covers": {"criteria": "all", "proofs": ["review", "merged"]}}]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: the stories finish line")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wt = fx.lane("FX-2")
        code, out = fx.flow("handoff", "FX-2", "--no-change", "--evidence",
                            "one-loads: test_one_loads passes; one-fails: test_one_fails passes", cwd=wt)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        held = self.once(fx)["closeHeldBy"]
        self.assertFalse([hold for hold in held if "FX-2" in hold], f"the settled story still holds the close: {held}")
        self.assertIn("not handed off: FX-3", held)
        self.assertFalse(wt.exists(), "the settled story's checkout outlived its lane moving off it")
        self.merged(fx, "FX-3", "lane-2")
        state_tool(fx, "focus", "--lane", "lane-2", "--text", "done", "--state", "done")
        decided(fx)
        last = self.once(fx)
        self.assertEqual([e["subject"] for e in kinds(fx, "finish.met")], ["stories"], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        settled = next(p for p in record(fx)["state"]["planned"] if p["subject"] == "FX-2")
        self.assertEqual(settled["stage"], "settled", "the close removed the settled story from the record")

    def closable(self, fx: Fixture) -> None:
        """No finish lines, FX-2 merged, its lane done, FX-3 removed: nothing holds the close."""
        path = fx.main / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["finish"] = []
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.merged(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)

    def holds_alone(self, fx: Fixture, words: str) -> None:
        """One pass, held by exactly what the case opened, and the delivery isn't closed."""
        held = self.once(fx)["closeHeldBy"]
        self.assertTrue(any(words in h for h in held), held)
        self.assertEqual(kinds(fx, "delivery.closed"), [], "the delivery closed while something held it")

    def holds(self, fx: Fixture) -> list[str]:
        return self.once(fx)["closeHeldBy"]


class PassReadsKeptTests(unittest.TestCase):
    """The reads a pass keeps, in this process, on the tool's own source: each kept file read is read again when its
    file is replaced, even at the same size and time, or replaced as it is read; each caller gets a copy of its own;
    and the base head is read again after a child that may move it."""

    def setUp(self) -> None:
        self.rd = loaded_run_delivery(self, "run_delivery_pass_reads")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.record = self.tmp / "record"
        delivery_state.init(self.record, "FX-1")
        delivery_state.append_journal(self.record, kind="decision.recorded", data={"text": "First.", "why": "A case."})
        self.c = types.SimpleNamespace(state=self.record, release=ROOT, flow_log=self.tmp / "flow-log", delivery="FX-1")
        self.reads = self.rd.PassReads(self.c)

    def replaced(self, path: Path, text: str, *, same_time: bool = False) -> None:
        """`path` replaced by a new file holding `text`, as the state tool writes, at the old time when asked."""
        before = path.stat()
        fresh = path.with_name(path.name + ".new")
        fresh.write_text(text)
        if same_time:
            os.utime(fresh, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(fresh, path)

    def kept_files(self):
        """Each kind of file read a pass keeps, with what reads it through the pass and the text it reads as two values."""
        binding = self.tmp / "orchestration.json"
        log = self.tmp / "FX-1.full-health.jsonl"
        return ((binding, lambda: self.reads.text(binding), ('{"a": 1}\n', '{"b": 2}\n'), ('{"a": 1}\n', '{"b": 2}\n')),
                (log, lambda: self.reads.lines(log), ('{"head": "1"}\n', '{"head": "2"}\n'), ([{"head": "1"}], [{"head": "2"}])))

    def test_a_file_replaced_at_the_same_size_and_time_is_read_again(self) -> None:
        for path, read, (first, second), (was, now) in self.kept_files():
            with self.subTest(path=path.name):
                path.write_text(first)
                self.assertEqual(read(), was)
                before = path.stat()
                self.replaced(path, second, same_time=True)
                after = path.stat()
                self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns))
                self.assertNotEqual(after.st_ino, before.st_ino)
                self.assertEqual(read(), now)
        self.assertEqual(self.reads.record()["state"]["meta"]["headline"], "FX-1")
        state = self.record / "state.json"
        self.replaced(state, state.read_text().replace('"FX-1"', '"FX-9"'), same_time=True)
        self.assertEqual(self.reads.record()["state"]["meta"]["headline"], "FX-9")

    def test_a_file_replaced_as_it_is_read_is_read_again_next_time(self) -> None:
        for path, read, (first, second), (was, now) in self.kept_files():
            with self.subTest(path=path.name):
                path.write_text(first)
                kept = self.rd.PassReads.kept
                def replaced_mid_read(reads, at, parse, _path=path, _second=second):
                    def parse_then_replace(data):
                        value = parse(data)
                        self.replaced(_path, _second)
                        return value
                    return kept(reads, at, parse_then_replace)
                with mock.patch.object(self.rd.PassReads, "kept", replaced_mid_read):
                    self.assertEqual(read(), was)
                self.assertEqual(read(), now)
        shown = self.rd.shown_record
        def journalled_after_the_read(release, state):
            doc = shown(release, state)
            delivery_state.append_journal(state, kind="decision.recorded", data={"text": "Later.", "why": "A case."})
            return doc
        with mock.patch.object(self.rd, "shown_record", journalled_after_the_read):
            self.assertEqual(self.reads.record()["journal"][-1]["data"]["text"], "First.")
        self.assertEqual(self.reads.record()["journal"][-1]["data"]["text"], "Later.")

    def test_a_caller_that_changes_what_it_was_handed_leaves_the_next_caller_s_copy_untouched(self) -> None:
        log = self.tmp / "FX-1.full-health.jsonl"
        log.write_text('{"head": "1"}\n')
        self.reads.lines(log)[0]["head"] = "changed"
        self.assertEqual(self.reads.lines(log), [{"head": "1"}])
        self.reads.record()["state"]["meta"]["headline"] = "changed"
        self.reads.record()["journal"].clear()
        doc = self.reads.record()
        self.assertEqual((doc["state"]["meta"]["headline"], len(doc["journal"])), ("FX-1", 1))
        derived = {"lanes": {"lane-1"}}
        self.reads.roles("seat roles", lambda: derived)["lanes"].add("lane-2")
        self.assertEqual(self.reads.roles("seat roles", lambda: self.fail("worked out again")), {"lanes": {"lane-1"}})
        journal = [{"id": 1}]
        self.reads.roles("shared seat", lambda: (delivery_state, journal, "a"))[1].clear()
        self.assertEqual(self.reads.roles("shared seat", lambda: self.fail("worked out again"))[1], [{"id": 1}])

    def test_a_write_to_the_record_is_seen_by_the_next_read_and_the_roles_are_worked_out_again(self) -> None:
        self.assertEqual(len(self.reads.record()["journal"]), 1)
        worked = []
        self.reads.roles("seat roles", lambda: worked.append(1))
        delivery_state.append_journal(self.record, kind="decision.recorded", data={"text": "Then.", "why": "A case."})
        self.assertEqual(self.reads.record()["journal"][-1]["data"]["text"], "Then.")
        self.reads.roles("seat roles", lambda: worked.append(2))
        self.assertEqual(worked, [1, 2])

    def test_a_kept_record_s_publication_is_worked_out_again_from_the_files_beside_it(self) -> None:
        self.assertFalse(self.reads.record()["publication"]["recoveryPending"])
        (self.record / delivery_state.RECOVERY_FILE).write_text("{}\n")
        self.assertTrue(self.reads.record()["publication"]["recoveryPending"])

    def test_the_base_head_is_read_again_after_a_child_that_may_move_it_and_at_each_step(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=repo)
        quieten(repo)
        (repo / "a.txt").write_text("a\n")
        commit(repo, "first")
        sh("git", "update-ref", "refs/remotes/origin/main", "HEAD", cwd=repo)
        first = sh("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()
        (repo / "a.txt").write_text("b\n")
        commit(repo, "second")
        second = sh("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()
        self.c.base_ref = "origin/main"
        rev_parses = []
        run = self.rd.run
        def counted(argv, cwd=None, **kwargs):
            rev_parses.append(argv[1]) if argv[:2] == ["git", "rev-parse"] else None
            return run(argv, cwd=repo if cwd is None else cwd, **kwargs)
        with mock.patch.object(self.rd, "PASS_READS", self.reads), mock.patch.object(self.rd, "run", counted):
            self.assertEqual(self.reads.base_head(), first)
            sh("git", "update-ref", "refs/remotes/origin/main", second, cwd=repo)  # moved by another process
            self.rd.run(["git", "rev-parse", "HEAD"])  # a read: the head stands
            self.assertEqual(self.reads.base_head(), first)
            self.assertEqual(rev_parses, ["rev-parse", "rev-parse"])
            sh("git", "update-ref", "refs/remotes/origin/main", first, cwd=repo)
            self.rd.run(["git", "update-ref", "refs/remotes/origin/main", second])
            self.assertEqual(self.reads.base_head(), second)
            sh("git", "update-ref", "refs/remotes/origin/main", first, cwd=repo)  # moved by another process
            self.assertEqual(self.reads.base_head(), second, "within a step with no child, one read serves")
            self.reads.step()
            self.assertEqual(self.reads.base_head(), first)

    def test_the_state_tool_a_read_loads_is_the_validator_and_another_file_is_not(self) -> None:
        scripts = ROOT / "skills/orchestrate-work/scripts"
        self.addCleanup(setattr, sys, "path", list(sys.path))
        saved = sys.modules.pop("delivery_state", None)
        self.addCleanup(lambda: sys.modules.__setitem__("delivery_state", saved) if saved is not None
                        else sys.modules.pop("delivery_state", None))
        # A read first, then the validator: one load.
        reader = self.rd.state_reader(scripts / "delivery_state.py")
        self.assertIsNotNone(reader)
        self.assertIs(self.rd._validator(ROOT), reader)
        # The validator first, then a read, in a tool loaded afresh: one load.
        sys.modules.pop("delivery_state")
        again = loaded_run_delivery(self, "run_delivery_pass_reads_again")
        validator = again._validator(ROOT)
        self.assertIsNot(validator, reader)
        self.assertIs(again.state_reader(scripts / "delivery_state.py"), validator)
        # A read of another file is its own load.
        other = self.tmp / "release/delivery_state.py"
        other.parent.mkdir()
        shutil.copy(scripts / "delivery_state.py", other)
        self.assertIsNot(again.state_reader(other), validator)
        # A validator loaded first that lacks what a read takes doesn't serve a read: the read runs the command.
        sys.modules.pop("delivery_state")
        release = self.tmp / "lacking"
        lacking = release / "skills/orchestrate-work/scripts"
        lacking.mkdir(parents=True)
        source = (scripts / "delivery_state.py").read_text(encoding="utf-8")
        (lacking / "delivery_state.py").write_text(source.replace("def publication(", "def publication_renamed("),
                                                    encoding="utf-8")
        shutil.copy(scripts / "journal_words.py", lacking / "journal_words.py")
        third = loaded_run_delivery(self, "run_delivery_pass_reads_lacking")
        self.assertFalse(hasattr(third._validator(release), "publication"))
        self.assertIsNone(third.state_reader(lacking / "delivery_state.py"))

    def test_a_launched_full_health_run_has_its_log_and_the_base_head_read_again(self) -> None:
        log = self.c.flow_log / "FX-1.full-health.jsonl"
        self.c.flow_log.mkdir()
        log.write_text('{"head": "1", "result": "passed"}\n')
        self.reads.lines(log)
        self.reads.head, self.reads.fetched = "1" * 40, True
        with mock.patch.object(self.rd, "PASS_READS", self.reads), \
                mock.patch.object(self.rd, "started_full_health", lambda c, head, wait: None):
            self.assertIsNone(self.rd.start_full_health(self.c, "1" * 40, True))
        self.assertEqual((self.reads.head, self.reads.fetched, [name for name in self.reads.files if "full-health" in name]),
                         (None, False, []))

    def test_a_base_head_moved_mid_pass_gives_the_posture_at_the_new_head(self) -> None:
        origin, clone, author = self.tmp / "origin.git", self.tmp / "clone", self.tmp / "author"
        sh("git", "init", "-q", "--bare", "-b", "main", origin)
        sh("git", "clone", "-q", origin, author)
        quieten(author)
        (author / "a.txt").write_text("a\n")
        commit(author, "gate")
        sh("git", "push", "-q", "origin", "main", cwd=author)
        sh("git", "clone", "-q", origin, clone)
        quieten(clone)
        c = types.SimpleNamespace(root=clone, remote="origin", base_branch="main", base_ref="origin/main")
        reads = self.rd.PassReads(c)
        with mock.patch.object(self.rd, "PASS_READS", reads):
            self.assertEqual(self.rd.delivery_posture(c)["posture"], "gate")
            path = author / self.rd.POSTURE_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"schemaVersion": "delivery-posture/1", "posture": "focused", "reason": "Fast."}))
            commit(author, "focused")
            sh("git", "push", "-q", "origin", "main", cwd=author)
            self.assertEqual(self.rd.delivery_posture(c)["posture"], "gate", "the step fetched the base once")
            reads.step()
            moved = self.rd.delivery_posture(c)
            self.assertEqual((moved["posture"], moved["baseTipSha"]),
                             ("focused", sh("git", "rev-parse", "HEAD", cwd=author).stdout.strip()))
            self.assertTrue(reads.fetched)
            # A fetch that failed serves no head: the step fetches the base again before it reads one.
            reads.step()
            with mock.patch.object(self.rd, "fetch_for_posture", lambda *args: False):
                self.assertEqual(self.rd.delivery_posture(c)["posture"], "focused")
            self.assertFalse(reads.fetched)


class SeatHandedOverMidPassTests(colead_runtime.PublisherFixture, colead_runtime.AcrossSeatsFixture):
    """A pass keeps the seat roles it read at its start, but the step a hand-over governs reads them again under its
    lock: delivery given away mid-pass stops the target's settle there, however the kept roles read."""

    def setUp(self) -> None:
        super().setUp()
        rd = colead_runtime.rd
        for name, value in (("integration_target", lambda c: "main"), ("settle_clock", lambda: time.time() + 1000)):
            patcher = mock.patch.object(rd, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.peers = Path(folder.name)

    def peer(self, machine) -> None:
        """``machine``'s record of a delivery P that merged into the target, registered there."""
        rd = colead_runtime.rd
        state = self.peers / f"{machine.repo.name}-P"
        colead_runtime.state_tool.init(state, "P")
        registry = rd.registry_path(machine.repo, "P")
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(json.dumps({"key": "P", "base": "main", "state": str(state)}))
        colead_runtime.state_tool.append_journal(state, kind="candidate.merged", subject="P-2", data={"head": "1" * 40})

    def test_a_seat_handed_over_mid_pass_stops_the_step_it_governs(self) -> None:
        rd = colead_runtime.rd
        self.peer(self.a)
        self.peer(self.b)
        c = self.config(self.a)
        reads = rd.PassReads(c)
        with self.on(self.a), mock.patch.object(rd, "PASS_READS", reads):
            kept = rd.seat_roles(c)
        self.assertTrue(kept["delivery"])
        self.hand_over()  # the pass began before it, and reaches its target step now
        # Kept as the pass began, as a key that hadn't changed would keep them.
        reads.kept_derived["seat roles"] = (reads.record_key(), kept)
        with self.on(self.a), mock.patch.object(rd, "PASS_READS", reads):
            self.assertTrue(rd.seat_roles(c)["delivery"])
            said = rd.Supervisor(c, True).target_settles({})
        self.assertEqual(said, "delivery passed on during this pass, so main isn't settled here")
        self.assertEqual([entry for entry in self.a.journal() if entry["kind"] == "target.settled"], [])


# One pass of the real supervisor, in its own interpreter, counted: every child it starts and every `git` among them, by
# subcommand, and the views drawn, the publishers' and the renderers'; each parse of the record's state and journal,
# validated or not; and each read of the binding and of the full-health log. Prints the counts as one JSON object. argv: the generation's run-delivery scripts folder.
PASS_COUNTS = r"""
import collections, json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_delivery as flow
flow.CFG = c = flow.Config(Path.cwd(), "FX-1")
counts = collections.Counter()
record, state_file = c.state.resolve(), (c.state / "state.json")
def on_record(directory):
    return Path(directory).resolve() == record
# The read's module and the validator, each once: one load can serve both.
tools = (flow.state_reader(c.release / flow.STATE_TOOL), flow._validator(c.release))
for tool in {id(tool): tool for tool in tools}.values():
    for name, counter in (("read_state", "state parses"), ("read_journal", "journal parses")):
        def counted(directory, *args, _read=getattr(tool, name), _counter=counter, **kwargs):
            counts[_counter] += on_record(directory)
            return _read(directory, *args, **kwargs)
        setattr(tool, name, counted)
json_object = flow.json_object
def counted_object(path):
    counts["state parses"] += Path(path) == state_file
    return json_object(path)
flow.json_object = counted_object
# A read the pass keeps opens the file for its key every time, and reads it only when the key has changed: only those
# reads count.
keeping = [False]
if hasattr(flow, "PassReads"):
    kept = flow.PassReads.kept
    def counted_kept(self, path, parse):
        before = self.files.get(str(path))
        keeping[0] = True
        try:
            return kept(self, path, parse)
        finally:
            keeping[0] = False
            if self.files.get(str(path)) is not before:
                read(str(path))
    flow.PassReads.kept = counted_kept
def read(name):
    counts["binding reads"] += name.endswith("/.agents/orchestration.json")
    counts["full-health log reads"] += name.endswith(".full-health.jsonl")
supervisor = flow.Supervisor(c, once=True)
def hook(event, args):
    if event == "subprocess.Popen":
        argv = [str(arg) for arg in (args[1] or [])]
        counts["children"] += 1
        counts["views drawn"] += any(arg.endswith("/render_state.py") for arg in argv)
        if argv and os.path.basename(argv[0]) == "git":
            counts["git"] += 1
            counts["git " + argv[1]] += 1
    elif event == "open" and isinstance(args[0], (str, bytes)) and str(args[1] or "r").startswith("r") and not keeping[0]:
        read(os.fsdecode(args[0]))
sys.addaudithook(hook)
supervisor.one_pass(len(flow.read_log("supervisor", c.delivery)) + 1)
print(json.dumps({name: number for name, number in sorted(counts.items()) if number}))
"""


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PassReadsTests(unittest.TestCase):
    """What a supervisor pass reads, counted on a record that hasn't changed since the pass before."""

    run_quietly = True

    # One pass over the merged fixture, at the base this story started from.
    AT_BASE = {"binding reads": 8, "children": 20, "full-health log reads": 4, "git": 16, "git fetch": 4,
               "git ls-remote": 1, "git ls-tree": 1, "git merge-base": 1, "git rev-parse": 9, "journal parses": 13,
               "state parses": 24, "views drawn": 2}

    # The same pass now. Its one fetch is the post-merge step's, which its posture makes for it, and the cleaned story
    # costs only the pass's one for-each-ref and ls-remote. The record is read again only once a write has changed it;
    # the binding and the full-health log are each read once, and the log is copied once more into the latest copy. It
    # still draws both halves of the views.
    AT_HEAD = {"binding reads": 1, "children": 14, "full-health log reads": 2, "git": 10, "git fetch": 1,
               "git for-each-ref": 1, "git ls-remote": 1, "git ls-tree": 1, "git rev-parse": 6, "journal parses": 2,
               "state parses": 4, "views drawn": 2}

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def merged(self) -> Fixture:
        """FX-2 handed off, accepted, merged and cleaned up by a pass, and one pass more: built once, see `kept_fixture`."""
        return kept_fixture(self, self.build_merged)

    def build_merged(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        for _ in range(2):
            code, out = fx.flow("lead-run", "--once", cwd=fx.main)
            self.assertEqual(code, 0, out)
        self.assertEqual([e["subject"] for e in kinds(fx, "cleanup.done")], ["FX-2"])
        return fx

    def counted(self, fx: Fixture) -> dict:
        done = sh(sys.executable, "-B", "-c", PASS_COUNTS, fx.release / "skills/run-delivery/scripts", cwd=fx.main,
                  env=fx.env)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def once(self, fx: Fixture) -> dict:
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return listed(self, passes(fx)[-1])

    def test_a_cleaned_story_whose_checkout_or_branch_came_back_is_cleaned_again(self) -> None:
        fx = self.merged()
        m = fx.main
        tip = sh("git", "rev-parse", "origin/feature/FX-2", cwd=m).stdout.strip()
        self.assertEqual(self.once(fx)["cleanup"], [])
        # Its local branch, packed, as `git pack-refs --all` leaves it.
        sh("git", "branch", "feature/FX-2", tip, cwd=m)
        sh("git", "pack-refs", "--all", cwd=m)
        self.assertFalse((m / ".git/refs/heads/feature/FX-2").exists())
        self.once(fx)
        self.assertEqual(sh("git", "branch", "--list", "feature/FX-2", cwd=m).stdout.strip(), "")
        self.assertEqual(len(kinds(fx, "cleanup.done")), 2)
        # Its checkout, detached, so no local branch comes back with it.
        sh("git", "worktree", "add", "-q", "--detach", m / "lanes/FX-2", tip, cwd=m)
        self.once(fx)
        self.assertFalse((m / "lanes/FX-2").exists())
        self.assertEqual(len(kinds(fx, "cleanup.done")), 3)
        # Its remote branch, which the configuration keeps, pushed again at a tip neither its cleanup nor its merge named:
        # the story is looked at again, its base and its branch fetched, though what it finds is still nothing to say.
        other = sh("git", "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "pushed again", cwd=m).stdout.strip()
        sh("git", "push", "-q", "origin", f"{other}:refs/heads/feature/FX-2", cwd=m)
        counted = self.counted(fx)
        self.assertEqual(counted["git fetch"], self.AT_HEAD["git fetch"] + 2, counted)
        self.assertIn("git merge-base", counted)

    def test_a_base_moved_during_the_full_health_wait_is_seen_by_the_needs(self) -> None:
        fx = self.merged()
        m = fx.main
        moved_to = sh("git", "commit-tree", "origin/feature/FX-1^{tree}", "-p", "origin/feature/FX-1", "-m", "next",
                      cwd=m).stdout.strip()
        sh("git", "push", "-q", "origin", f"{moved_to}:refs/heads/feature/FX-1", cwd=m)
        (fx.tmp / "health").write_text("fail-moving")
        fx.env["FX_MAIN"] = str(m)
        last = self.once(fx)
        self.assertIn(f"fullHealth failed at {moved_to[:10]}", last["fullHealth"])
        head = sh("git", "rev-parse", "origin/feature/FX-1", cwd=m).stdout.strip()
        self.assertNotEqual(head, moved_to)
        self.assertEqual([item for item in last["needsYou"] if item.get("kind") == "healthFailed"], [], last["needsYou"])
        # The pass after it reads the same head, where no run has failed, and starts one there.
        self.assertIn(head[:10], self.once(fx)["fullHealth"])

    def test_a_remote_branch_kept_while_its_request_is_open_is_deleted_once_it_closes(self) -> None:
        fx = self.merged()
        m = fx.main
        settings = m / ".agents/run-delivery.json"
        settings.write_text(json.dumps({**json.loads(settings.read_text()), "cleanup": {"deleteRemoteBranches": True}},
                                       indent=2))
        commit(m, "FX-1: clean up remote branches")
        forge = fx.tmp / "forge.json"
        prs = json.loads(forge.read_text())
        url = next(u for u, pr in prs.items() if pr["source"] == "feature/FX-2")
        prs[url]["state"] = "open"
        forge.write_text(json.dumps(prs))
        remote = lambda: sh("git", "ls-remote", "--heads", "origin", "feature/FX-2", cwd=m).stdout.strip()
        self.assertTrue(remote())
        # A story that was cleaned is looked at again while the repository deletes remote branches: its request open,
        # its branch stays, and nothing new is journalled.
        self.once(fx)
        self.assertTrue(remote())
        self.assertEqual(len(kinds(fx, "cleanup.done")), 1)
        prs[url]["state"] = "merged"
        forge.write_text(json.dumps(prs))
        self.once(fx)
        self.assertFalse(remote())
        self.assertEqual(len(kinds(fx, "cleanup.done")), 2)

    def test_a_pass_over_an_unchanged_record_is_counted(self) -> None:
        fx = self.merged()
        counted = self.counted(fx)
        self.assertEqual(counted, self.AT_HEAD)
        self.assertEqual([passes(fx)[-1][name] for name in ("publish", "render")], ["rendered", "rendered"])
        for name in ("git", "children", "state parses", "journal parses", "binding reads", "full-health log reads"):
            self.assertLess(counted[name], self.AT_BASE[name], name)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LaneRunSeatTests(partitions.SharedFixture):
    """On a shared record a lane's run names the seat it runs on, and only that seat ends it once it is killed."""

    def test_the_other_seats_pass_closes_nothing_and_the_runs_own_seat_closes_it(self) -> None:
        tool = fresh_tool("run_delivery_for_lane_run_seats")
        seat = self.open()
        self.join(self.b)
        self.a.patch({"lanes": [partitions.LANE], "planned": [partitions.planned_element("APP-1")]})
        config = lambda machine: types.SimpleNamespace(state=machine.directory, release=ROOT, delivery="APP",
                                                       stories={"APP-1": {}}, lane_of=lambda key: "lane-1")
        own, other = config(self.a), config(self.b)
        self.enterContext(mock.patch.object(tool, "cfg", lambda: own))
        run = tool.LaneRun(own, "APP-1", "check", "a" * 40, 2)
        self.assertEqual(run.start["data"]["seat"], seat)
        run.took([{"check": "lint", "result": "passed", "seconds": 1}])
        self.exchange(self.a, self.b)
        ends = lambda machine: [e for e in machine.journal() if e["kind"] == "lane.run.finished"]
        with mock.patch.object(tool, "lane_run_alive", lambda said: False):
            # b has the start entry and no file; and even given the file, as on a disk both seats read, it isn't b's run.
            self.assertEqual(tool.close_dead_lane_runs(other), [])
            shutil.copytree(self.a.directory / "lane-runs", self.b.directory / "lane-runs")
            self.assertEqual(tool.close_dead_lane_runs(other), [])
            start = next(e for e in self.b.journal() if e["kind"] == "lane.run.started")
            with self.assertRaises(delivery_state.StateError) as refused:
                tool.end_lane_run(other, tool._validator(ROOT), start, run.progress.document)
            self.assertEqual(refused.exception.code, "lane_run_not_owned")
            self.assertEqual(ends(self.b), [])
            self.assertEqual(len(tool.close_dead_lane_runs(own)), 1)
        self.exchange(self.a, self.b)
        [end] = ends(self.b)
        self.assertEqual((end["origin"]["seat"], end["data"]["stopped"], end["answers"]), (seat, True, [start["id"]]))
        self.assertConverged(self.a, self.b)

    def test_a_run_going_when_the_record_is_shared_is_ended_by_the_first_seat_and_no_other(self) -> None:
        tool = fresh_tool("run_delivery_for_a_run_shared_midway")
        delivery_state.init(self.a.directory, "Shared midway")
        delivery_state.append_journal(self.a.directory, kind="record.started", data={"base": self.base})
        self.a.patch({"lanes": [partitions.LANE], "planned": [partitions.planned_element("APP-1")]})
        config = lambda machine: types.SimpleNamespace(state=machine.directory, release=ROOT, delivery="APP",
                                                       stories={"APP-1": {}}, lane_of=lambda key: "lane-1")
        own, other = config(self.a), config(self.b)
        self.enterContext(mock.patch.object(tool, "cfg", lambda: own))
        killed, going = (tool.LaneRun(own, "APP-1", kind, "a" * 40, 1) for kind in ("check", "gate"))
        self.assertNotIn("seat", going.start["data"])
        partitions.collab.share_record(self.a.directory, key=partitions.KEY)
        self.a.push()
        self.join(self.b)
        shutil.copytree(self.a.directory / "lane-runs", self.b.directory / "lane-runs")
        ends = lambda: [e["answers"] for e in self.a.journal() if e["kind"] == "lane.run.finished"]
        with mock.patch.object(tool, "lane_run_alive", lambda said: said["run"] == going.progress.document["run"]):
            self.assertEqual(tool.close_dead_lane_runs(other), [])
            self.assertEqual(len(tool.close_dead_lane_runs(own)), 1)
        self.assertEqual(ends(), [[killed.start["id"]]])
        going.finish()
        self.assertEqual(ends(), [[killed.start["id"]], [going.start["id"]]])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorCloseHoldTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: what holds the close, each on its own, and what lets it go."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    build_fixture = SupervisorPassTests.build_fixture
    closable = SupervisorPassTests.closable
    fixture = SupervisorPassTests.fixture
    holds_alone = SupervisorPassTests.holds_alone
    merged = SupervisorPassTests.merged
    once = SupervisorPassTests.once

    def closable_fixture(self) -> Fixture:
        """The closable delivery, built once and put back for each case and each pass of its subTest loop, after what
        the case or the pass before left running is stopped: see `kept_again`."""
        return kept_again(self, self.build_closable)

    def build_closable(self) -> Fixture:
        fx = self.build_fixture()
        self.closable(fx)
        return fx

    def test_a_landing_after_the_supervisor_stopped_and_each_later_close_reach_latest(self) -> None:
        fx = self.closable_fixture()
        latest, own = fx.tmp / "archive/FX-1/latest/record", fx.tmp / "record"
        last = lambda folder: json.loads((folder / "journal.jsonl").read_text().splitlines()[-1])
        state = json.loads((own / "state.json").read_text())
        state["meta"]["integration"] = {"target": "main", "remote": "origin", "base": "feature/FX-1"}
        (own / "state.json").write_text(json.dumps(state, indent=2) + "\n")
        self.once(fx)
        self.assertTrue(kinds(fx, "delivery.closed"))
        landed = lambda: fx.flow("lead-integrate", "landed", "--head", "HEAD", cwd=fx.main)
        # A supervisor finishing its close still holds its lock after its last copy, so the landing copies all the same.
        with open(fx.tmp / "flow-log/FX-1.supervisor.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            code, out = landed()
        self.assertEqual((code, "copied the record to" in out), (0, True), out)
        self.assertEqual((last(latest), last(latest)["kind"]), (last(own), "integration.landed"))
        code, out = landed()
        self.assertEqual((code, "copied the record to" in out), (0, True), out)
        self.assertEqual(last(latest), last(own))
        self.assertEqual((last(latest)["kind"], last(latest)["data"]["target"]), ("integration.landed", "main"))
        # Closed again by hand: `latest` holds that close, marked finished.
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn("done: copied the record to", out)
        self.assertEqual(last(latest), last(own))
        closing = json.loads((latest / "state.json").read_text())["meta"]["closing"]
        self.assertEqual(closing["finished"]["entry"], kinds(fx, "delivery.closed")[-1]["id"])
        # A copy that can't be made is said, and the landing and the close stand.
        journal = (latest / "journal.jsonl").read_text()
        (latest / "journal.jsonl").write_text(journal + json.dumps({**last(latest), "at": "2099-01-01T00:00:00Z"}) + "\n")
        code, out = landed()
        self.assertEqual(code, 0, out)
        self.assertIn("the archive's latest copy wasn't brought up to date", out)
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        _, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn("note: the archive's latest copy wasn't brought up to date", out)
        self.assertIn("closed out", out)

    def test_each_condition_holds_the_close_on_its_own(self) -> None:
        fx = self.closable_fixture()
        lane = lambda *argv: state_tool(fx, "focus", "--lane", "lane-1", "--text", "x", *argv)
        lane("--state", "working")
        self.holds_alone(fx, "lanes not idle or done: lane-1")
        lane("--state", "blocked")
        self.holds_alone(fx, "lane-1 is blocked")
        lane("--state", "done", "--waiting-on", "lead")
        self.holds_alone(fx, "lane-1 waits on you")
        lane("--state", "done", "--waiting-on", "")
        doc = record(fx)
        state_tool(fx, "patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--patch",
                   json.dumps({"finish": [{"id": "late", "text": "A late line", "met": False}]}))
        self.holds_alone(fx, "finish lines not met: late")
        doc = record(fx)
        state_tool(fx, "patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--patch",
                   json.dumps({"finish": []}))
        # A handed-off story that isn't merged: FX-3 back in the plan, handed off and accepted.
        log = fx.tmp / "flow-log/plan-changes.jsonl"
        log.write_text("".join(line + "\n" for line in log.read_text().splitlines() if '"removed"' not in line))
        hand_off(fx, "FX-3", "lane-2")
        code, out = fx.flow("lead-accept", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "focus", "--lane", "lane-2", "--text", "done", "--state", "done")
        self.holds_alone(fx, "not merged: FX-3")
        # A lane waiting on a story goes on by itself when it lands: it holds nothing while the story does.
        state_tool(fx, "focus", "--lane", "lane-2", "--text", "waiting for FX-3", "--state", "waiting", "--waiting-on", "FX-3")
        held = self.once(fx)["closeHeldBy"]
        self.assertTrue(any("not merged: FX-3" in h for h in held), held)
        self.assertEqual([h for h in held if "lanes not idle or done" in h], [], held)
        queue_run(fx, "FX-3")
        self.once(fx)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, passes(fx)[-1])

    def test_a_merged_story_whose_checkout_is_still_there_holds_the_close(self) -> None:
        fx = self.closable_fixture()
        # Everything else is met, but cleanup can't remove FX-2's checkout this pass: the close waits for it, as it
        # does when the merge lands after the pass's cleanup has read the record.
        wt = fx.main / "lanes/FX-2"
        (wt / "stray.txt").write_text("not committed\n")
        self.holds_alone(fx, "not cleaned up: FX-2")
        self.assertTrue(wt.exists())
        (wt / "stray.txt").unlink()
        last = self.once(fx)
        self.assertFalse(wt.exists(), "the pass closed without cleaning up the merged story's checkout")
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)

    def test_a_story_its_forge_merged_by_squash_is_cleaned_by_the_pass_and_the_close_follows(self) -> None:
        fx = self.fixture()
        fx.env["FAKE_MERGE_SQUASH"] = "1"
        self.closable(fx)
        wt = fx.main / "lanes/FX-2"
        head = next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")["head"]
        sh("git", "fetch", "-q", "origin", cwd=fx.main)
        self.assertFalse(sh("git", "merge-base", "--is-ancestor", head, "origin/feature/FX-1", cwd=fx.main,
                            check=False).returncode == 0, "the fixture's merge wasn't a squash")
        # Not merged, as the forge says: cleanup leaves the checkout, and the close waits for it.
        prs = json.loads((fx.tmp / "forge.json").read_text())
        prs["https://forge.test/pr/1"]["state"] = "open"
        (fx.tmp / "forge.json").write_text(json.dumps(prs))
        self.holds_alone(fx, "not cleaned up: FX-2")
        self.assertTrue(wt.exists(), "the pass removed a story its forge doesn't report merged")
        prs["https://forge.test/pr/1"]["state"] = "merged"
        (fx.tmp / "forge.json").write_text(json.dumps(prs))
        last = self.once(fx)
        self.assertFalse(wt.exists(), "the pass left the squash-merged story's checkout")
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        [cleaned] = [e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]
        sh("git", "fetch", "-q", "origin", cwd=fx.main)
        base = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        assert_facts(self, cleaned, "cleanup.done", {"base": {"ref": "origin/feature/FX-1", "head": base}, "head": head,
                                                     "changeRequest": "https://forge.test/pr/1"})

    def test_only_the_delivery_s_merged_stories_hold_the_close_for_their_checkouts(self) -> None:
        fx = self.closable_fixture()
        # FX-3 was handed off, then removed from the plan: it never merges, so cleanup never takes its checkout.
        unmerged = hand_off(fx, "FX-3", "lane-2")
        code, out = fx.flow("lead-accept", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "focus", "--lane", "lane-2", "--text", "done", "--state", "done")
        # A merged subject that isn't a story of the delivery, with a folder where a story's checkout would be.
        doc = record(fx)
        merged = next(q for q in doc["state"]["queue"] if q["subject"] == "FX-2")
        state_tool(fx, "patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--patch", json.dumps(
            {"planned": doc["state"]["planned"] + [{"subject": "FX-9", "title": "Not a story", "lane": "lane-1",
                                                    "stage": "building"}]}))
        state_tool(fx, "handoff", "--lane", "lane-1", "--subject", "FX-9", "--head", merged["head"], "--change-request",
                   merged["changeRequest"], "--rounds", "1")
        doc = record(fx)
        state_tool(fx, "patch", "--writer", "runner", "--version", str(doc["state"]["version"]), "--patch", json.dumps(
            {"queue": [{**q, "stage": "merged"} if q["subject"] == "FX-9" else q for q in doc["state"]["queue"]]}))
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        (fx.main / "lanes/FX-9").mkdir(parents=True)
        last = self.once(fx)
        self.assertFalse([h for h in last["closeHeldBy"] if "not cleaned up" in h], last["closeHeldBy"])
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        self.assertTrue(unmerged.exists(), "the pass removed an unmerged story's checkout")

    def test_what_the_close_waits_on_is_cut_to_five_and_a_pass_still_writing_is_passed_over(self) -> None:
        fx = self.fixture()
        log = fx.tmp / "flow-log/FX-1.supervisor.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        held = [f"hold {n}" for n in range(1, 8)]
        log.write_text(json.dumps({"pass": 1, "closeHeldBy": held}) + "\n")
        code, out = fx.flow("lead-brief", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The finish lines not met, acs here, and the compound-learning decision are read from the record, in
        # close_holds' places, and count in the five.
        self.assertIn("The close waits on: finish lines not met: acs; the compound-learning decision; hold 1; hold 2; "
                      "hold 3; and 4 more", out)
        self.assertNotIn("hold 4", out)
        # A pass still writing its line: the line is passed over, never a crash.
        with open(log, "a") as partial:
            partial.write('{"pass": 2, "closeHeldBy": ["hold')
        code, out = fx.flow("lead-brief", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("The close waits on", out)

    def test_the_runner_s_blocker_clears_with_its_hold_or_with_base_repaired(self) -> None:
        fx = self.closable_fixture()
        # A lane still working keeps the delivery open throughout, so each pass shows what else holds.
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "working", "--state", "working")
        held = lambda reason: state_tool(fx, "patch", "--writer", "runner", "--version",
                                         str(record(fx)["state"]["version"]), "--set",
                                         json.dumps({"/meta/hold": {"reason": reason, "since": "2026-01-01T00:00:00Z"}}))
        # Cleared by the hold clearing, with no base.repaired.
        held("the setup broke")
        held_by_the_queue(fx, "Serving is held: the setup broke.")
        self.holds_alone(fx, "Serving is held: the setup broke")
        runner = [item for item in passes(fx)[-1]["needsYou"] if "Serving is held" in item["text"]]
        self.assertEqual(len(runner), 1, passes(fx)[-1]["needsYou"])
        self.assertTrue(runner[0]["source"].endswith("(serving.held)"), runner)
        self.assertTrue(runner[0]["clears"].startswith("the runner's hold clearing, journalling base.repaired, or "), runner)
        state_tool(fx, "patch", "--writer", "lead", "--version", str(record(fx)["state"]["version"]), "--set",
                   json.dumps({"/meta/hold": None}))
        self.assertFalse(any("Serving is held" in h for h in self.once(fx)["closeHeldBy"]))
        # Cleared by base.repaired, with the hold still set.
        # The hold the queue wrote as a blocker's sentence, before it had a kind of its own, is refused at the journal.
        older_shape_refused(self, {"id": 1, "at": "2026-01-01T00:00:00Z", "kind": "blocker.recorded", "lane": None,
                                   "subject": None, "summary": "Serving is held: the base broke."})
        held("the base broke")
        held_by_the_queue(fx, "Serving is held: the base broke.")
        self.holds_alone(fx, "Serving is held: the base broke")
        runner = [item for item in passes(fx)[-1]["needsYou"] if "Serving is held" in item["text"]]
        self.assertTrue(runner and runner[0]["clears"].startswith("the runner's hold clearing"), runner)
        state_tool(fx, "journal", "--kind", "base.repaired", "--data", json.dumps({"source": "lead", "head": "a" * 40}))
        self.assertFalse(any("Serving is held" in h for h in self.once(fx)["closeHeldBy"]))
        # Resolved by the lead, as its needsYou item offers, with the hold still set and no repair after it.
        self.assertTrue(record(fx)["state"]["meta"]["hold"])
        held_by_the_queue(fx, "Serving is held: the base broke again.")
        hold = kinds(fx, "serving.held")[-1]["id"]
        self.assertTrue(any("Serving is held: the base broke again" in h for h in self.once(fx)["closeHeldBy"]))
        code, out = fx.flow("lead-resolve", str(hold), "--why", "set up by hand", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertFalse(any("Serving is held" in h for h in self.once(fx)["closeHeldBy"]))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorDraftRequeueTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: drafts the merge step refuses, and a stopped candidate the lead re-queues."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    build_fixture = SupervisorPassTests.build_fixture
    build_handed = SupervisorPassTests.build_handed
    handed_fixture = SupervisorPassTests.handed_fixture
    holds_alone = SupervisorPassTests.holds_alone
    once = SupervisorPassTests.once

    def test_accepted_drafts_hold_the_close_when_the_merge_step_refuses_them(self) -> None:
        fx, _ = self.handed_fixture(grant_ready=False, merge_needs_ready=False)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        conf_path = fx.main / ".agents/run-delivery.json"
        conf = json.loads(conf_path.read_text())
        conf["forge"]["mergeNeedsReady"] = True
        conf_path.write_text(json.dumps(conf, indent=2))
        commit(fx.main, "FX-1: the merge step refuses drafts now")
        self.holds_alone(fx, "Accepted as drafts while the merge step refuses drafts: FX-2")

    def test_a_merge_step_that_refuses_drafts_needs_the_grant(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        supervised(fx, grant_ready=False)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("forge.mergeNeedsReady says the merge step refuses a draft", out)
        self.assertIn('add "readyPullRequests": true to `authority`', out)
        code, out = fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=fx.main)
        self.assertIn("wrong    pull requests marked ready: forge.mergeNeedsReady says", out)

    def test_a_stopped_candidate_merges_after_requeue_without_a_new_hand_off(self) -> None:
        fx, wt = self.handed_fixture(grant_ready=False, merge_needs_ready=False)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("isn't stopped (queued)", out)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The base moves first, so the queue syncs the candidate and pushes it before its merge step refuses it.
        (fx.main / "docs/elsewhere.md").write_text("moved\n")
        commit(fx.main, "FX-1: the base moves on")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        queue_run(fx, "FX-2")
        item = next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")
        self.assertTrue(item.get("syncedHead") and item["syncedHead"] != item["head"], item)
        stopped = kinds(fx, "candidate.stopped")
        self.assertTrue(stopped and stopped[-1]["data"]["reason"] == "merge_refused", stopped)
        self.assertTrue(stopped[-1]["data"]["detail"].startswith(f"merge refused FX-2 at {item['syncedHead']}: "), stopped)
        # The refused merge moved the branch back to the handed head, so the stop names nothing left on it, and the
        # synced head waits on the queue's own ref.
        self.assertNotIn("leftOnBranch", stopped[-1]["data"])
        def remote_head(ref: str) -> list[str]:
            return sh("git", "ls-remote", "origin", ref, cwd=wt).stdout.split()[:1]

        self.assertEqual(remote_head("refs/heads/feature/FX-2"), [item["head"]])
        self.assertEqual(remote_head("refs/merge-queue/FX-2"), [item["syncedHead"]])
        handed = len(kinds(fx, "candidate.handed"))
        forge = json.loads((fx.tmp / "forge.json").read_text())
        forge["https://forge.test/pr/1"]["draft"] = False  # the lead marks it ready by hand
        (fx.tmp / "forge.json").write_text(json.dumps(forge))
        # A branch that moved on from the handed head is the lane's to hand off again.
        sh("git", "fetch", "-q", "origin", "feature/FX-2", cwd=wt)
        sh("git", "reset", "-q", "--hard", "origin/feature/FX-2", cwd=wt)
        (wt / "src/one.txt").write_text("one, again\n")
        commit(wt, "FX-2: moved on")
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-2", cwd=wt)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the lane hands it off again", out)
        # Back at the handed head, the stopped candidate is requeued as it was handed off, and merges.
        sh("git", "push", "-q", "-f", "origin", f"{item['head']}:refs/heads/feature/FX-2", cwd=wt)
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.assertTrue(kinds(fx, "candidate.merged"))
        self.assertEqual(len(kinds(fx, "candidate.handed")), handed, "the requeue needed a new hand-off")
        self.assertEqual(remote_head("refs/merge-queue/FX-2"), [], "the merged candidate's queue ref stayed")
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("isn't stopped (merged)", out)
        # A stopped candidate whose new hand-off waits for acceptance is accepted, never requeued.
        record_now = record(fx)
        state_tool(fx, "patch", "--writer", "runner", "--version", str(record_now["state"]["version"]), "--element",
                   "queue[subject=FX-2]", "--set", json.dumps({"/stage": "stopped"}))
        record_now = record(fx)
        state_tool(fx, "patch", "--writer", "lead", "--version", str(record_now["state"]["version"]), "--element",
                   "queue[subject=FX-2]", "--patch", json.dumps({"pending": True}))
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("still waits for acceptance", out)

    def test_a_requeue_drops_the_stop_from_the_status_line_and_the_close_hold(self) -> None:
        """After the lead requeues a stopped candidate, the lane row no longer says it stopped and waits on the lead,
        so neither the close's hold nor a lead command's status line names the resolved stop. check.started writes no
        lane row, so the row the requeue put back is the one the status line reads until the outcome. The requeue
        leaves every other candidate in the queue as it was."""
        fx, _ = self.handed_fixture(grant_ready=False, merge_needs_ready=False)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.assertEqual([e["data"]["reason"] for e in kinds(fx, "candidate.stopped")], ["merge_refused"])
        stopped = "lane-1 waits on you: FX-2 stopped: merge_refused"
        self.assertTrue(any(stopped in h for h in self.once(fx)["closeHeldBy"]))
        # Another candidate stands in the queue, accepted and not yet run.
        hand_off(fx, "FX-3", "lane-2")
        code, out = fx.flow("lead-accept", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # Held at a stage the requeue would write differently, so a requeue that resets every item is seen.
        state_tool(fx, "patch", "--writer", "runner", "--version", str(record(fx)["state"]["version"]), "--element",
                   "queue[subject=FX-3]", "--set", json.dumps({"/stage": "checking"}))
        other = next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-3")
        self.assertEqual(other["stage"], "checking", other)
        forge = json.loads((fx.tmp / "forge.json").read_text())
        forge["https://forge.test/pr/1"]["draft"] = False  # the lead marks it ready by hand
        (fx.tmp / "forge.json").write_text(json.dumps(forge))
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-3"), other)
        state_tool(fx, "patch", "--writer", "runner", "--version", str(record(fx)["state"]["version"]), "--element",
                   "queue[subject=FX-3]", "--set", json.dumps({"/stage": "queued"}))
        row = next(lane for lane in record(fx)["state"]["lanes"] if lane["id"] == "lane-1")
        self.assertFalse(row.get("focus", "").startswith("FX-2 stopped:"), row)
        self.assertNotEqual(row.get("waitingOn"), "lead", row)
        self.assertFalse(any("waits on you" in h for h in self.once(fx)["closeHeldBy"]))
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("FX-2 stopped", out)
        queue_run(fx, "FX-2")
        requeued = kinds(fx, "handoff.requeued")[-1]["id"]
        self.assertTrue([e for e in kinds(fx, "check.started") if e["subject"] == "FX-2" and e["id"] > requeued])
        self.assertFalse(any("FX-2 stopped" in h for h in self.once(fx)["closeHeldBy"]))

    def test_a_stop_the_lead_requeues_narrates_to_one_setback_closed_at_the_requeue(self) -> None:
        fx, _ = self.handed_fixture(grant_ready=False, merge_needs_ready=False)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        forge = json.loads((fx.tmp / "forge.json").read_text())
        forge["https://forge.test/pr/1"]["draft"] = False  # the lead marks it ready by hand
        (fx.tmp / "forge.json").write_text(json.dumps(forge))
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.assertTrue(kinds(fx, "candidate.merged"))
        [stop], [requeued] = kinds(fx, "candidate.stopped"), kinds(fx, "handoff.requeued")
        self.assertEqual((stop["subject"], stop["data"]["reason"]), ("FX-2", "merge_refused"), stop)
        path = Path(__file__).resolve().parents[1] / "skills" / "orchestrate-work" / "scripts" / "narrator.py"
        spec = importlib.util.spec_from_file_location("narrator_for_requeue", path)
        narrator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(narrator)
        story = narrator.narrate(record(fx)["journal"])
        # One setback, opened by the stop and closed by the re-queue that answers it, costing the time between them.
        instant = {entry["id"]: datetime.datetime.fromisoformat(entry.get("occurredAt") or entry["at"])
                   for entry in (stop, requeued)}
        cost = round((instant[requeued["id"]] - instant[stop["id"]]).total_seconds())
        self.assertEqual([(t["opening"], t["closing"], t["state"], t["cost"]) for t in story["threads"]],
                         [(stop["id"], requeued["id"], "closed", cost)])
        self.assertEqual(story["digest"]["setbacks"], {"closed": 1, "cost": cost, "standing": []})


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorFinishLineTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: the finish lines, and the close waiting for its condition."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    build_fixture = SupervisorPassTests.build_fixture
    fixture = SupervisorPassTests.fixture
    holds = SupervisorPassTests.holds
    merged = SupervisorPassTests.merged
    once = SupervisorPassTests.once

    def test_each_finish_line_is_journalled_once_when_its_proofs_are_done(self) -> None:
        fx = self.fixture()
        path = fx.main / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["stories"]["FX-2"]["criteria"] = [{"id": "one-works", "text": "One works"}]
        d["stories"]["FX-3"]["criteria"] = [{"id": "two-works", "text": "Two works"}]
        d["finish"] = [{"id": "one", "text": "One is done", "covers": {"criteria": ["one-works"], "proofs": ["merged"]}},
                       {"id": "two", "text": "Two is done", "covers": {"criteria": ["two-works"], "proofs": ["merged"]}},
                       {"id": "three", "text": "Two ships", "covers": {"criteria": ["two-works"], "proofs": ["merged"]}}]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: two finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.once(fx)
        self.assertEqual(kinds(fx, "finish.met"), [])
        self.merged(fx, "FX-2", "lane-1")
        # The lead journals lines two and three by hand, ahead of their proofs, one by its subject and one by its
        # facts alone: the supervisor journals neither again.
        state_tool(fx, "journal", "--kind", "finish.met", "--subject", "two", "--data", json.dumps({"finish": "two"}))
        state_tool(fx, "journal", "--kind", "finish.met", "--data", json.dumps({"finish": "three"}))
        # Written by an older tool, as a sentence alone, which named the line by its id: refused at the journal.
        older_shape_refused(self, {"id": 1, "at": "2026-01-01T00:00:00Z", "kind": "finish.met", "lane": None,
                                   "subject": None, "summary": "Finish line three met by hand."})
        for _ in range(2):
            self.once(fx)
        met = kinds(fx, "finish.met")
        self.assertEqual([e.get("subject") for e in met], ["two", None, "one"], met)
        self.assertEqual({line["id"]: line["met"] for line in record(fx)["state"]["finish"]},
                         {"one": True, "two": False, "three": False})
        self.merged(fx, "FX-3", "lane-2")
        self.once(fx)
        self.assertEqual([e.get("subject") for e in kinds(fx, "finish.met")], ["two", None, "one"])
        self.assertTrue(all(line["met"] for line in record(fx)["state"]["finish"]))

    def test_a_line_that_covers_nothing_is_the_leads_and_a_line_is_marked_met_once(self) -> None:
        fx = self.fixture()
        path = fx.main / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["stories"]["FX-2"]["criteria"] = [{"id": "one-works", "text": "One works"}]
        d["stories"]["FX-3"]["criteria"] = [{"id": "two-works", "text": "Two works"}]
        lead_lines = {"empty": {}, "null": None, "nothing": {"criteria": [], "proofs": []}}
        d["finish"] = [*({"id": ident, "text": f"The lead checks {ident}", "covers": covers}
                         for ident, covers in lead_lines.items()),
                       {"id": "merged", "text": "Every story merged", "covers": {"criteria": [], "proofs": ["merged"]}},
                       {"id": "every", "text": "Every criterion, no covers"},
                       {"id": "all", "text": "Every criterion", "covers": {"criteria": "all", "proofs": []}}]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: finish lines the lead checks, and lines the record proves")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The lead journals `every` by hand ahead of its proofs, without marking it: the supervisor marks it later.
        state_tool(fx, "journal", "--kind", "finish.met", "--subject", "every", "--data", json.dumps({"finish": "every"}))
        self.merged(fx, "FX-2", "lane-1")
        self.merged(fx, "FX-3", "lane-2")
        for lane in ("lane-1", "lane-2"):
            state_tool(fx, "focus", "--lane", lane, "--text", "done", "--state", "done")
        decided(fx)
        for _ in range(2):
            held = self.holds(fx)
        # Every unit's proofs are done, so the lines the record proves are met, and only the lead's lines hold the close.
        met = lambda: {line["id"]: line.get("met", False) for line in record(fx)["state"]["finish"]}
        self.assertEqual(met(), {"empty": False, "null": False, "nothing": False, "merged": True, "every": True,
                                 "all": True})
        self.assertEqual(sorted(e["subject"] for e in kinds(fx, "finish.met")), ["all", "every", "merged"])
        self.assertIn("finish lines not met: empty, null, nothing", held)
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        # The lead unmarks a line the supervisor journalled and one it only marked: neither is marked again.
        for ident in ("all", "every"):
            doc = record(fx)
            state_tool(fx, "patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--patch",
                       json.dumps({"finish": [{**line, "met": False} if line["id"] == ident else line
                                              for line in doc["state"]["finish"]]}))
        # A record an older generation kept, whose journal of `all` is a sentence alone with no facts, is refused at
        # the journal rather than read as its mark.
        [journalled] = [e for e in map(json.loads, (fx.tmp / "record/journal.jsonl").read_text().splitlines())
                        if e["kind"] == "finish.met" and e["subject"] == "all"]
        older_shape_refused(self, {k: v for k, v in journalled.items() if k != "data"})
        for _ in range(2):
            held = self.holds(fx)
        self.assertEqual(met(), {"empty": False, "null": False, "nothing": False, "merged": True, "every": False,
                                 "all": False})
        self.assertIn("finish lines not met: empty, null, nothing, every, all", held)
        self.assertEqual(len(kinds(fx, "finish.met")), 3)
        # Once the lead marks and journals each line, the close follows.
        doc = record(fx)
        state_tool(fx, "patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--patch",
                   json.dumps({"finish": [{**line, "met": True} for line in doc["state"]["finish"]]}))
        for ident in (*lead_lines, "all"):
            state_tool(fx, "journal", "--kind", "finish.met", "--subject", ident, "--data", json.dumps({"finish": ident}))
        last = self.once(fx)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)

    def test_the_close_waits_for_its_condition_and_each_failure_path_holds_it(self) -> None:
        fx = self.fixture()
        m = fx.main
        path = m / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["finish"] = []
        path.write_text(json.dumps(d, indent=2))
        commit(m, "FX-1: no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", "--replace", cwd=m)
        self.assertEqual(code, 0, out)
        # A planned story nobody took holds the close, and every lead command says what the close waits on.
        self.assertIn("not handed off: FX-2, FX-3", self.holds(fx))
        code, out = fx.flow("lead-brief", cwd=m)
        self.assertIn("The close waits on: not handed off: FX-2, FX-3", out)
        # The lane is still at work on its story after handing it off, and a pass sees it say so before the merge.
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        self.once(fx)
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        # The queue rests the lane's row once FX-2 merges; that is the queue's word, not the lane moving off.
        row = next(lane for lane in record(fx)["state"]["lanes"] if lane["id"] == "lane-1")
        self.assertEqual((row["state"], row.get("focusBy")), ("idle", "runner"), row)
        held = self.holds(fx)
        self.assertIn("not handed off: FX-3", held)
        # Cleanup waits until the lane moves off its merged story.
        self.assertTrue(wt.exists())
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        self.once(fx)
        self.assertFalse(wt.exists(), "the merged story wasn't cleaned up once its lane moved off it")
        cleaned = [e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]
        self.once(fx)
        self.assertEqual(len([e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]),
                         len(cleaned), "a story already cleaned up was cleaned up again")
        # A story removed from the plan doesn't hold it.
        code, out = fx.flow("lead-plan", "change", "--kind", "removed", "--subjects", "FX-3", "--why", "Out of scope.", cwd=m)
        if code != 0:  # the plan chapter is off without criteria: the removal is recorded in the changes log by hand
            log = fx.tmp / "flow-log/plan-changes.jsonl"
            with open(log, "a") as changes:
                changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"],
                                          "by": "lead", "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        # The work is done: the lead records the compound-learning decision the close waits on.
        decided(fx)
        # A lane's blocker holds it until lead-resolve resolves it.
        code, out = fx.flow("lead-block", "--text", "the API is down", cwd=m)
        self.assertEqual(code, 0, out)
        blocker = kinds(fx, "blocker.recorded")[-1]["id"]
        assert_facts(self, kinds(fx, "blocker.recorded")[-1], "blocker.recorded", {"text": "the API is down"})
        self.assertIn(f"recorded blocker {blocker}; resolve it with", out)
        held = self.holds(fx)
        self.assertTrue(any(h.startswith(f"Blocker {blocker}") for h in held), held)
        # Only the runner's own blocker clears with its hold or base.repaired; this one clears with lead-resolve alone.
        mine = [item for item in passes(fx)[-1]["needsYou"] if item["text"].startswith(f"Blocker {blocker}")]
        self.assertEqual(len(mine), 1, passes(fx)[-1]["needsYou"])
        self.assertIn("the API is down", mine[0]["text"])
        self.assertTrue(mine[0]["clears"].endswith(f"lead-resolve {blocker} --why TEXT"), mine)
        self.assertNotIn("runner's hold", mine[0]["clears"])
        self.assertFalse(any(h.startswith("not handed off") for h in held), held)
        # A broken base holds it until it's repaired; the runner's own blocker clears with base.repaired.
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "lead", "detail": "the base fails its check"}))
        held_by_the_queue(fx, "Serving is held: the base broke.")
        broken = self.once(fx)
        held = broken["closeHeldBy"]
        self.assertTrue(any(h.startswith("The delivery base is broken") for h in held), held)
        # The break is a Needs you item of its own kind that names both repairs.
        [item] = [item for item in broken["needsYou"] if item.get("kind") == "baseBroken"]
        self.assertIn("delivery_state.py repair --subject KEY", item["text"])
        self.assertIn("journal base.repaired", item["text"])
        self.assertEqual(item["clears"], "journalling base.repaired")
        state_tool(fx, "journal", "--kind", "base.repaired", "--data", json.dumps({"source": "lead", "head": "a" * 40, "why": "repaired"}))
        held = self.holds(fx)
        self.assertFalse(any("broken" in h or "Serving is held" in h for h in held), held)
        code, out = fx.flow("lead-resolve", str(blocker), "--why", "the API is back", cwd=m)
        self.assertEqual(code, 0, out)
        # The resolution answers the blocker it names, and no other entry; the registry posts it, with no mark.
        [resolution] = kinds(fx, "blocker.resolved")
        assert_facts(self, resolution, "blocker.resolved", {"why": "the API is back"},
                     answers=(kinds(fx, "blocker.recorded")[-1],))
        code, out = fx.flow("lead-resolve", str(blocker), "--why", "again", cwd=m)
        self.assertEqual(code, 2, out)
        # FX-2's merge already ran fullHealth at its head, so a pass there finds nothing more to run.
        runs = lambda: len((fx.tmp / "health.runs").read_text().splitlines())
        self.assertEqual(runs(), 1, "fullHealth didn't run after FX-2's merge")
        # A commit landed on the base is a new head: the post-merge tier runs there, fails and holds the close, and
        # isn't run again at that head until lead-resolve asks.
        (fx.tmp / "health").write_text("fail")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        held = self.holds(fx)
        self.assertTrue(any(h.startswith("fullHealth failed at") for h in held), held)
        self.assertTrue(all(h.startswith(("fullHealth failed at", "The delivery base is broken")) for h in held), held)
        self.holds(fx)
        self.assertEqual(runs(), 2, "fullHealth ran again at the same head")
        code, out = fx.flow("lead-resolve", "full-health", "--why", "flaky", cwd=m)
        self.assertEqual(code, 0, out)
        # The request names the standing break and answers nothing: only a pass repairs it.
        [rerun] = kinds(fx, "fullhealth.rerun")
        broken = kinds(fx, "base.broken")[-1]
        assert_facts(self, rerun, "fullhealth.rerun", {"head": broken["data"]["head"], "why": "flaky"}, because=(broken,))
        code, out = fx.flow("lead-resolve", "full-health", "--why", "again", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("already asked for; it runs on the supervisor's next pass", out)
        self.holds(fx)
        self.assertEqual(runs(), 3)
        self.holds(fx)
        self.assertEqual(runs(), 3, "a rerun that failed again ran a third time")
        code, out = fx.flow("lead-resolve", "full-health", "--why", "flaky twice", cwd=m)
        self.assertEqual(code, 0, out)
        (fx.tmp / "health").write_text("pass")
        last = self.once(fx)
        self.assertEqual(runs(), 4)
        # The pass repairs the breaks fullHealth found at that head, and answers each.
        found = [e for e in kinds(fx, "base.broken") if e["data"]["source"] == "fullHealth"]
        self.assertTrue(found)
        repaired = kinds(fx, "base.repaired")[-1]
        assert_facts(self, repaired, "base.repaired", {"source": "fullHealth", "head": found[-1]["data"]["head"]},
                     answers=tuple(found))
        self.assertEqual(repaired.get("subject"), "FX-2", repaired)
        # Then it closes: delivery.closed, the archive with its friction note, and the supervisor's stop.
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        closed = json.loads((fx.tmp / "flow-log/FX-1.closed.json").read_text())
        archive = Path(closed["archive"])
        self.assertTrue((archive / "record/journal.jsonl").exists())
        note = archive / "flow-log/FX-1.friction.md"
        self.assertEqual(closed["friction"], str(note))
        self.assertTrue(note.exists(), last)
        code, out = fx.flow("lead-brief", cwd=m)
        self.assertIn(f"supervisor: stopped; the delivery is closed. Archive {archive}; its friction note is {note}; "
                      "the lead archives the lane sessions it started and runs ", out)
        self.assertIn(" lead-retire", out)
        # A further pass closes nothing twice.
        self.once(fx)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1)
        self.assertEqual(json.loads((fx.tmp / "flow-log/FX-1.closed.json").read_text())["archive"], str(archive))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorLaneMovedOffTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: when a lane has moved off its merged story, and its checkout goes."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    build_fixture = SupervisorPassTests.build_fixture
    fixture = SupervisorPassTests.fixture
    holds = SupervisorPassTests.holds
    once = SupervisorPassTests.once

    def lane_with_two_stories(self) -> Fixture:
        """lane-1 takes both stories, so the lead can give it the second around the first's merge."""
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-own", "--lane", "lane-1", "--move", "src/two*", "--from", "lane-2", cwd=m)
        self.assertEqual(code, 0, out)
        return fx

    def test_a_lane_that_goes_quiet_after_its_hand_off_is_cleaned_up_when_its_story_merges(self) -> None:
        fx = self.fixture()
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # A pass saw the lane at work before it handed off; its hand-off is its last word, and no pass runs after it.
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "building FX-2", "--state", "working")
        self.once(fx)
        wt = hand_off(fx, "FX-2", "lane-1", assign=False)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        held = self.holds(fx)
        self.assertFalse(wt.exists(), "a lane quiet since its hand-off kept its checkout after the merge")
        self.assertEqual(len([e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]), 1)
        self.assertFalse(any("lane-1" in h for h in held), held)

    def test_an_assignment_before_the_merge_isnt_the_lane_moving_off(self) -> None:
        fx = self.lane_with_two_stories()
        m = fx.main
        wt = hand_off(fx, "FX-2", "lane-1")
        # The lead gives lane-1 its next story before FX-2 merges, and the lane is still at work on FX-2.
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-1", "--title", "lane-1", cwd=m)
        self.assertEqual(code, 0, out)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.once(fx)
        self.assertTrue(wt.exists(), "an assignment made before the merge counted as the lane moving off it")
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])

    def test_another_lanes_assignment_after_the_merge_isnt_this_lane_moving_off(self) -> None:
        fx = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-init", "--replace", cwd=m)
        self.assertEqual(code, 0, out)
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        # After the merge the lead gives lane-2, not lane-1, its story: lane-1 hasn't moved off FX-2.
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "lane-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.once(fx)
        self.assertTrue(wt.exists(), "another lane's assignment counted as lane-1 moving off its merged story")
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])

    def test_a_lane_assigned_other_work_after_its_story_merges_has_moved_off_it(self) -> None:
        fx = self.lane_with_two_stories()
        m = fx.main
        # The lane says it is still at work on FX-2 after handing it off, so the merge alone doesn't move it off.
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        self.once(fx)
        code, out = fx.flow("lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.once(fx)
        self.assertTrue(wt.exists())
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])
        # The lead gives lane-1 its next story: an assignment after the merge is the lane moving off FX-2.
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-1", "--title", "lane-1", cwd=m)
        self.assertEqual(code, 0, out)
        row = next(lane for lane in record(fx)["state"]["lanes"] if lane["id"] == "lane-1")
        self.assertNotIn(row["state"], ("idle", "done"), "the row alone would read as moved off, so this proves nothing")
        self.once(fx)
        self.assertFalse(wt.exists(), "a lane assigned other work after its story merged kept that story's checkout")
        self.assertEqual(len([e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]), 1)

    def test_a_lane_at_work_with_no_pass_before_the_merge_keeps_its_checkout(self) -> None:
        fx = self.fixture()
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The lane says it is at work after its hand-off, and the story is accepted and merged before any pass runs:
        # the record itself has to carry the lane's word past the queue resting its row.
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        row = next(lane for lane in record(fx)["state"]["lanes"] if lane["id"] == "lane-1")
        self.assertEqual((row["state"], row["focus"], row.get("focusBy")), ("idle", "FX-2 merged", "runner"), row)
        self.assertEqual(row.get("restedFrom", {}).get("state"), "working", row)
        self.once(fx)
        self.assertTrue(wt.exists(), "the checkout of a lane still at work was removed after the merge")
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        self.once(fx)
        self.assertFalse(wt.exists(), "the merged story wasn't cleaned up once its lane moved off it")

    def test_a_lanes_word_kept_on_its_row_outranks_an_older_one_a_pass_remembered(self) -> None:
        fx = self.fixture()
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # A pass sees the lane just handed off and remembers that; the lane then says it is at work, and the story
        # merges before another pass. The record's kept word is newer than the pass log's and has to win.
        wt = hand_off(fx, "FX-2", "lane-1")
        self.once(fx)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing FX-2's docs", "--state", "working")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.assertEqual(passes(fx)[-1]["laneWords"]["lane-1"]["state"], "handed", "the pass didn't remember the older word")
        self.once(fx)
        self.assertTrue(wt.exists(), "an older word the pass remembered outranked the lane's word kept on its row")
        self.assertIn("FX-2: waits for lane-1 to move off it", passes(fx)[-1]["cleanup"])
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        self.once(fx)
        self.assertFalse(wt.exists(), "the merged story wasn't cleaned up once its lane moved off it")

    def test_a_lane_that_says_it_is_done_after_its_hand_off_is_cleaned_up_when_its_story_merges(self) -> None:
        fx = self.fixture()
        code, out = fx.flow("lead-init", "--replace", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The lane's own last word, since its hand-off and seen by a pass before the merge, is that it is done.
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "finished", "--state", "done")
        self.once(fx)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.once(fx)
        self.assertFalse(wt.exists(), "a lane done since its hand-off kept its checkout after the merge")
        self.assertEqual(len([e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]), 1)


def tracked(fx: Fixture, backend_class, updates: str | None = None):
    """The supervised fixture's tracker: a fake one the release's tracker publisher posts to."""
    m = fx.main
    backend = backend_class(fx.tmp)
    with backend.edit() as store:
        store["projects"] = ["FX"]
        for key, status in (("FX-1", "In Progress"), ("FX-2", "Backlog"), ("FX-3", "Backlog")):
            store["issues"][key] = {"status": status, "comments": [], "markers": [], "labels": [],
                                    "parent": None if key == "FX-1" else "FX-1", "summary": key}
    conf_path = m / ".agents/run-delivery.json"
    conf = json.loads(conf_path.read_text())
    conf["tracker"] = {**conf["tracker"], **backend.adapter(), **({"updates": updates} if updates else {})}
    conf_path.write_text(json.dumps(conf, indent=2))
    binding_path = m / ".agents/orchestration.json"
    binding = json.loads(binding_path.read_text())
    publisher = fx.release / "skills/run-delivery/scripts/tracker_publisher.py"
    binding["state"]["publishers"] = [{"id": "tracker", "argv": [sys.executable, "-B", str(publisher), "--state-dir",
                                                                 "{stateDirectory}"], "timeoutSeconds": 120}]
    binding_path.write_text(json.dumps(binding, indent=2))
    commit(m, "FX-1: a tracker the publisher posts to")
    sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
    fx.env.update(backend.env())
    return backend


def before_assignments_at_init(fx: Fixture) -> None:
    """The record as lead-init left it before it journaled an assignment for each story it seeds on a lane: those
    entries taken out, and the ones after them numbered on, as the journal numbers its entries."""
    path = fx.tmp / "record/journal.jsonl"
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    kept = [entry for entry in entries if entry["kind"] != "lane.assigned"]
    renumbered = {entry["id"]: number for number, entry in enumerate(kept, 1)}
    for entry in kept:
        entry["id"] = renumbered[entry["id"]]
        for name in ("because", "answers"):
            if name in entry:
                entry[name] = [renumbered[ref] for ref in entry[name]]
    path.write_text("".join(json.dumps(entry) + "\n" for entry in kept))


def epic_comments(backend) -> list[str]:
    return [comment["text"] for comment in backend.read()["issues"]["FX-1"]["comments"]]


def draw_line_map(fx: Fixture) -> None:
    """The binding also renders the line map into the record, as an adopter's live view does."""
    m = fx.main
    (m / ".agents/delivery-views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}))
    binding_path = m / ".agents/orchestration.json"
    binding = json.loads(binding_path.read_text())
    binding["state"]["renderers"] = [{"id": "line-map", "output": "line-map.html", "timeoutSeconds": 60, "argv": [
        sys.executable, "-B", str(fx.release / "skills/delivery-views/scripts/render.py"), "line-map", "--config",
        ".agents/delivery-views.json", "--binding", ".agents/orchestration.json", "--state-dir", "{stateDirectory}"]}]
    binding_path.write_text(json.dumps(binding, indent=2))
    commit(m, "FX-1: the line map in the record")
    sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)


def embedded_needs(case: unittest.TestCase, page: str) -> dict:
    found = re.search(r'<script type="application/json" id="delivery-needs">([^<]*)</script>', page)
    case.assertIsNotNone(found, "the line map embeds no Needs you list")
    return json.loads(found.group(1))


def run_delivery_module(name: str):
    path = Path(__file__).resolve().parents[1] / "skills" / "run-delivery" / "scripts" / "run_delivery.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


LISTENER = "can't reach the lead"


# A queued candidate keeps the lead listening at every stage short of merged. The supervisor's serve can move it on
# between the queue's write and a lead command's print, so a wake line is read for the candidate at any such stage.
LISTENING_STAGES = ("queued", "syncing", "synced", "checking", "checked")


def assert_wakes_on(case: unittest.TestCase, out: str, subject: str) -> None:
    """That the printed wake names `subject` at a stage that keeps the lead listening."""
    stages = "|".join(LISTENING_STAGES)
    case.assertRegex(out, rf"The lead's wake: [^\n]*\b{re.escape(subject)} \(({stages})\)")


class WakeLineReadingTests(unittest.TestCase):
    """The wake line's reading takes any listening stage, and still fails when the candidate is missing."""

    LINE = "The lead's wake: lane-1 (assigned), {} (queued), and no lead-wait is listening."

    def test_each_listening_stage_is_read_as_the_candidate(self) -> None:
        for stage in LISTENING_STAGES:
            with self.subTest(stage=stage):
                assert_wakes_on(self, self.LINE.replace("(queued)", f"({stage})").format("FX-2"), "FX-2")

    def test_a_missing_or_merged_candidate_fails(self) -> None:
        for out in (self.LINE.format("FX-3"), self.LINE.replace("(queued)", "(merged)").format("FX-2"),
                    "FX-2 (queued) with no wake line", "The lead's wake: lane-1 (assigned)\nFX-2 (queued)"):
            with self.subTest(out=out), self.assertRaises(AssertionError):
                assert_wakes_on(self, out, "FX-2")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LeadListenerTests(unittest.TestCase):
    """The lead's listener: the lead commands print the lead-wait to start, and while none runs the supervisor's "Needs
    you", the live view and the status line say so."""

    run_quietly = True
    # Every wait here is told the machine is calm, so it wakes on the record alone whatever the machine's load, free
    # disk or swap: thresholds no machine reaches, given last so they win over any the printed command carries.
    CALM = ("--load-multiple", "1000000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2 ** 62))

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        cls.flow = run_delivery_module("run_delivery_for_the_listener")

    def fixture(self) -> tuple[Fixture, str]:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        draw_line_map(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx, out

    def last_id(self, fx: Fixture) -> int:
        return record(fx)["journal"][-1]["id"]

    def printed(self, out: str) -> list[str]:
        """The lead-wait command a lead command printed, as words."""
        lines = [line.strip() for line in out.splitlines() if " lead-wait " in line and line.startswith("  ")]
        self.assertEqual(len(lines), 1, out)
        return shlex.split(lines[0])

    def start_lead_wait(self, fx: Fixture, *argv: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-B", str(fx.tool), "lead-wait", *argv, *self.CALM], cwd=fx.main, env=fx.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def stop() -> None:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
        self.addCleanup(stop)
        return proc

    def shown(self, fx: Fixture, present: bool) -> list[dict]:
        """Once a running supervisor's "Needs you" and the line map it drew both list the missing listener, or both
        don't: the listener's items, from the list."""
        page = fx.tmp / "record/line-map.html"
        needs_file = fx.tmp / "record/needs-you.json"
        mine = lambda items: [item for item in items if LISTENER in item["text"]]

        def agree():
            if not page.exists() or not needs_file.exists():
                return None
            embedded = re.search(r'<script type="application/json" id="delivery-needs">([^<]*)</script>', page.read_text())
            try:  # either may be read mid-write
                written, drawn = json.loads(needs_file.read_text()), json.loads(embedded.group(1)) if embedded else None
            except ValueError:
                return None
            if not (drawn and written["running"] and drawn["running"]):
                return None
            found = mine(written["items"])
            return (found or [True]) if bool(found) == present and bool(mine(drawn["items"])) == present else None
        found = wait_for(agree, f"the listener {'listed' if present else 'not listed'} in Needs you and the line map", 60)
        return found if present else []

    def idle_lanes(self, fx: Fixture) -> None:
        """Both lanes back to idle, as before any is assigned: lead-init seeds each assigned to its first story."""
        for lane in ("lane-1", "lane-2"):
            state_tool(fx, "focus", "--lane", lane, "--text", "", "--state", "idle")

    def test_each_lead_command_prints_the_lead_wait_while_something_needs_it_and_nothing_otherwise(self) -> None:
        fx, out = self.fixture()
        # lead-init seeds each lane assigned to its first story, so it already names the wait those lanes need.
        self.assertIn("The lead's wake: lane-1 (assigned), lane-2 (assigned), and no lead-wait is listening", out)
        self.idle_lanes(fx)
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertNotIn("lead-wait", out)
        self.assertNotIn("listening", out)
        # Stopped, and gone with its lock free before the next start: a resume beside it is refused, exit 2.
        first = settled_lock(fx)["pid"]
        stop_and_wait(fx)
        wait_for(lambda: not alive(first), f"the first supervisor (pid {first}) reaped", 10)
        # Assigned, a lane needs the lead to listen: the exact command, after the journal's last entry.
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("The lead's wake: lane-1 (assigned), and no lead-wait is listening", out)
        output = fx.tmp / "flow-log/FX-1.wait.json"
        words = self.printed(out)
        self.assertEqual(words[words.index("lead-wait") - 2:], ["--delivery", "FX-1", "lead-wait", "--after",
                                                                 str(self.last_id(fx)), "--output", str(output)])
        self.assertIn(f"the lead isn't listening: no lead-wait runs while lane-1 (assigned)", out)
        # The printed command runs as it stands: here it times out, and its result names the next one.
        done = subprocess.run([*words, "--timeout", "0.2", "--poll", "0.05", *self.CALM], cwd=fx.main, env=fx.env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(json.loads(output.read_text()), result)
        # A story handed off since then: the next command starts from what that wait read through, so it wakes on it.
        wt = hand_off(fx, "FX-2", "lane-1", assign=False)
        self.assertTrue(wt.exists())
        handed = kinds(fx, "candidate.handed")[-1]["id"]
        self.assertGreater(handed, result["through"])
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        assert_wakes_on(self, out, "FX-2")
        words = self.printed(out)
        self.assertEqual(words[words.index("lead-wait") + 1:], result["restart"])
        self.assertEqual(words[words.index("--after") + 1], str(result["through"]))
        woke = subprocess.run([*words, "--timeout", "5", *self.CALM], cwd=fx.main, env=fx.env, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(woke.returncode, 0, woke.stdout + woke.stderr)
        self.assertIn(handed, [event["id"] for event in json.loads(woke.stdout)["events"]])
        # Resumed with a candidate queued, the supervisor's start names it too. A last wait whose restart starts past
        # the journal (a record started again, say) isn't reprinted: the command starts after the journal's last entry.
        before = self.last_id(fx)
        output.write_text(json.dumps({**json.loads(woke.stdout), "restart": ["--after", str(before + 5),
                                                                           f"--output={output}"]}))
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        # The supervisor it started is a new one: the first is gone, never resumed beside.
        self.assertNotEqual(settled_lock(fx)["pid"], first)
        assert_wakes_on(self, out, "FX-2")
        words = self.printed(out)
        after = int(words[words.index("--after") + 1])
        # The supervisor it starts may journal as it goes, so the last entry is read on either side of the print.
        self.assertTrue(before <= after <= self.last_id(fx) < before + 5, (before, after, self.last_id(fx)))
        self.assertEqual(words[words.index("lead-wait") + 1:], ["--after", str(after), "--output", str(output)])
        # That wait woke moments ago, so while the lead starts the next the status line doesn't call it not listening;
        # the command to start is still printed.
        self.assertNotIn("the lead isn't listening", out)
        self.assertIn("lead-wait", self.printed(out))
        # While one listens, the commands say so and print no second one to start. Its lease keeps the --after it was
        # given, below the journal's last entry, not that entry.
        given = self.last_id(fx) - 2
        listening = self.start_lead_wait(fx, "--after", str(given), "--timeout", "60", "--poll", "0.1")
        wait_for(lambda: (fx.tmp / "record/lead-wait.json").exists(), "the lease")
        self.assertEqual(json.loads((fx.tmp / "record/lead-wait.json").read_text())["after"], given)
        code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "lane-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"lead-wait is listening (pid {listening.pid}, after journal entry {given})", out)
        self.assertNotIn(" lead-wait --", out)
        self.assertNotIn("isn't listening", out)

    def test_needs_you_and_the_live_view_name_a_missing_listener_until_lead_wait_runs(self) -> None:
        fx, _ = self.fixture()
        # lane-2 keeps the row lead-init seeded, assigned to FX-3, but a plan change removed FX-3: the lane will never
        # act, so nothing waits on the lead for it, in Needs you, the line map or the status line.
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "", "--state", "idle")
        (fx.tmp / "flow-log").mkdir(exist_ok=True)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        self.assertEqual([(row["id"], row["state"]) for row in record(fx)["state"]["lanes"]],
                         [("lane-1", "idle"), ("lane-2", "assigned")])
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertNotIn("The lead's wake", out)
        pid = wait_for(lambda: lock_of(fx).get("pid"), "a running supervisor")
        self.addCleanup(lambda: alive(pid) and os.kill(pid, signal.SIGTERM))
        self.shown(fx, False)
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertNotIn("isn't listening", out)
        code, out = fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "x", "--state", "working")
        found = self.shown(fx, True)
        self.assertEqual(len(found), 1, found)
        # The item says what the lead won't hear, in the table's words; the status line keeps the command.
        self.assertEqual(found[0]["text"], "Lane 1 can't reach the lead. A hand-off or question from it will wait unseen "
                                           "until the lead is watching again.")
        self.assertEqual(found[0]["clears"], "the lead is watching again")
        self.assertEqual((found[0]["source"], found[0]["holding"]), ("lead-wait.json in the record", False))
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertIn("the lead isn't listening: no lead-wait runs while lane-1 (working)", out)
        # A running lead-wait holds the lease the decision names, and clears both.
        through = self.last_id(fx)
        proc = self.start_lead_wait(fx, "--timeout", "120", "--poll", "0.1")
        lease_path = fx.tmp / "record/lead-wait.json"
        wait_for(lease_path.exists, "the lease")
        lease = json.loads(lease_path.read_text())
        self.assertEqual(set(lease), {"pid", "startedAt", "updatedAt", "after", "checkout", "follow", "pidStarted", "parent",
                                      "session", "limits", "host"})
        self.assertEqual(lease["parent"]["pid"], os.getpid())
        self.assertEqual((lease["pid"], lease["after"], lease["follow"]), (proc.pid, through, False))
        self.assertEqual(Path(lease["checkout"]).resolve(), fx.main.resolve())
        self.assertEqual(self.flow.lead_listener(fx.tmp / "record"), lease)
        self.shown(fx, False)
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertNotIn("isn't listening", out)
        # Stopped, it stops its wait and takes its lease with it, and the listener is missing again.
        proc.terminate()
        proc.communicate(timeout=60)
        self.assertFalse(lease_path.exists(), "the lease outlived its lead-wait")
        self.shown(fx, True)
        # Each planted lease below starts from views that show a listener, so it is what turns them back.
        fresh = lambda: lease_path.write_text(json.dumps({**lease, "pid": os.getpid(),
                                                          "updatedAt": self.flow.utc_stamp(time.time())}))
        fresh()
        self.shown(fx, False)
        # A lease whose pid has died is no listener: the lease function, the supervisor and the live view agree.
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        lease_path.write_text(json.dumps({**lease, "pid": dead.pid, "updatedAt": self.flow.utc_stamp(time.time())}))
        self.assertIsNone(self.flow.lead_listener(fx.tmp / "record"))
        self.shown(fx, True)
        fresh()
        self.shown(fx, False)
        # As is one whose last refresh is 180 seconds old, though its pid lives.
        lease_path.write_text(json.dumps({**lease, "pid": os.getpid(),
                                          "updatedAt": self.flow.utc_stamp(time.time() - 180)}))
        self.assertIsNone(self.flow.lead_listener(fx.tmp / "record"))
        self.shown(fx, True)
        # As is one whose starting process is gone, though its pid lives: the wait runs detached, and nobody hears it.
        lease_path.write_text(json.dumps({**lease, "pid": os.getpid(), "updatedAt": self.flow.utc_stamp(time.time()),
                                          "parent": {"pid": dead.pid, "started": None}}))
        self.assertIsNone(self.flow.lead_listener(fx.tmp / "record"))
        self.shown(fx, True)
        # A wake nobody has read is an item of its own, holding nothing, and the status line says it, until lead-wake.
        fresh()
        self.shown(fx, False)
        (fx.tmp / "flow-log/FX-1.wakes.jsonl").write_text(json.dumps({"wake": 1, "ok": True, "woke": "event"}) + "\n")

        def unread():
            with contextlib.suppress(OSError, ValueError):  # it may be read mid-write
                items = json.loads((fx.tmp / "record/needs-you.json").read_text())["items"]
                return [item for item in items if item["text"].startswith("The lead hasn't read")]
            return None

        [item] = wait_for(unread, "the unread wake in Needs you", 60)
        self.assertEqual(item["text"], "The lead hasn't read wake 1 of its wait (event). What woke it may need the lead.")
        self.assertEqual((item["kind"], item["holding"], item["source"], item["clears"]),
                         ("listener", False, "FX-1.wakes.jsonl beside the flow logs", "the lead has read its wakes"))
        # Its row is headed and cleared by its own words, never as a listener that isn't there.
        self.assertEqual((item["said"]["headline"], item["said"]["clears"]),
                         ("The lead hasn't read its wakes", "Clears when the lead has read its wakes."))
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertIn("1 unread wake, the latest wake 1 (event): lead-wake reads them", out)
        code, out = fx.flow("lead-wake", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wait_for(lambda: unread() == [], "the read wake gone from Needs you", 60)
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertNotIn("unread wake", out)
        # A wait that just woke left its mark as it dropped its lease: while the lead reads the wake and starts the
        # next, "Needs you" and the line map count it as listening, until the grace passes. The views first show the
        # dropped lease, so the mark is what turns them back.
        lease_path.unlink()
        self.shown(fx, True)
        woke = fx.tmp / "record/lead-woke.json"
        woke.write_text(json.dumps({"pid": os.getpid(), "at": self.flow.utc_stamp(time.time())}))
        self.shown(fx, False)
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertNotIn("isn't listening", out)
        woke.write_text(json.dumps({"pid": os.getpid(), "at": self.flow.utc_stamp(time.time() - 121)}))
        self.shown(fx, True)

    def test_lead_wait_is_the_wait_and_ends_with_it(self) -> None:
        fx, _ = self.fixture()
        code, out = fx.flow("lead-wait", "--timeout", "0.2", "--poll", "0.05", *self.CALM, cwd=fx.main)
        self.assertEqual(code, 3, out)
        result = json.loads(out)  # one document, the wait's, with nothing after it
        self.assertEqual(result["through"], self.last_id(fx))
        self.assertIn(f"--output={(fx.tmp / 'flow-log/FX-1.wait.json').resolve()}", result["restart"])
        self.assertFalse((fx.tmp / "record/lead-wait.json").exists())
        # The one-word --delivery form is run-delivery's, and the wait still gets what follows it.
        code, out = fx.flow("lead-wait", "--delivery=FX-1", "--timeout", "0.2", "--poll", "0.05", *self.CALM, cwd=fx.main)
        self.assertEqual(code, 3, out)
        self.assertEqual(json.loads(out)["restart"][2:6], ["--timeout", "0.2", "--poll", "0.05"])
        # A usage error is the wait's, and starts nothing.
        code, out = fx.flow("lead-wait", "--timeout", "never", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertFalse((fx.tmp / "record/lead-wait.json").exists())
        self.assertFalse((fx.tmp / "record/lead-woke.json").exists(), "an expiry or a usage error left a wake's mark")
        # A wake ends it with the wait's own exit, naming the event, and the lease goes with it.
        proc = self.start_lead_wait(fx, "--delivery", "FX-1", "--timeout", "60", "--poll", "0.1")
        wait_for((fx.tmp / "record/lead-wait.json").exists, "the lease")
        state_tool(fx, "journal", "--kind", "blocker.recorded", "--text", "a blocker")
        stdout, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual([event["kind"] for event in json.loads(stdout)["events"]], ["blocker.recorded"])
        self.assertFalse((fx.tmp / "record/lead-wait.json").exists())
        # It woke, so it left its mark as it dropped the lease; the expiries and the usage error above left none.
        self.assertTrue((fx.tmp / "record/lead-woke.json").exists(), "a wake's drop left no mark")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorTrackerTests(unittest.TestCase):
    """What the supervisor reads of the tracker publisher: its "Needs you", its follow-up filings, and its ledger's
    cover of delivery.closed."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, backend_class=FileBackend, updates: str | None = None, transitions: dict | None = None,
                **declared) -> tuple[Fixture, object]:
        """Built once for each set of settings and put back for each case, and for each pass of a case's subTest loop:
        see `kept_again`. A fake Jira keeps its store in this process rather than in the case's folder, so a case with
        one builds its own."""
        if backend_class is not FileBackend:
            return self.build_fixture(backend_class, updates, transitions, **declared)
        return kept_again(self, self.build_fixture, updates=updates, transitions=transitions, **declared)

    def build_fixture(self, backend_class=FileBackend, updates: str | None = None, transitions: dict | None = None,
                      **declared) -> tuple[Fixture, object]:
        """The tracked delivery with no finish lines; `declared` adds keys to its delivery file, as noDeferrals, and
        `transitions` sets the tracker's moves."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        supervised(fx)
        backend = tracked(fx, backend_class, updates)
        self.addCleanup(backend.close)
        if transitions is not None:
            conf_path = fx.main / ".agents/run-delivery.json"
            conf = json.loads(conf_path.read_text())
            conf["tracker"]["transitions"] = transitions
            conf_path.write_text(json.dumps(conf, indent=2))
        path = fx.main / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["finish"] = []
        d.update(declared)
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx, backend

    def once(self, fx: Fixture) -> dict:
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return listed(self, passes(fx)[-1])

    def closable(self, fx: Fixture, deferred: bool = False) -> None:
        """FX-2 merged, its lane done, and FX-3 removed: nothing but the tracker can hold the close."""
        wt = hand_off(fx, "FX-2", "lane-1", deferred=deferred)
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        self.assertTrue(kinds(fx, "candidate.merged"))
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        # The decision posts on the epic: posted now, as a pass's publisher would, so a case that fails the epic's
        # comments holds on the close's own updates alone.
        sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/render_state.py", "--dir", fx.tmp / "record",
           "--binding", fx.main / ".agents/orchestration.json", cwd=fx.main, env=fx.env)
        return wt

    def closed_listing(self, fx: Fixture) -> tuple[dict, Path]:
        """closed.json once the close has archived, after checking the archive holds the same object at its top and
        its friction note names what the tracker lacked with the command that posts it."""
        closed = closed_of(fx)
        archive = Path(closed["archive"])
        self.assertEqual(json.loads((archive / "closed.json").read_text()), closed)
        if "tracker" in closed:
            friction = Path(closed["friction"]).read_text()
            left = friction[friction.index("## What the close-out left to you"):]
            self.assertIn(f"tracker-retry --archive {archive}", left)
            self.assertIn(", ".join(map(str, closed["tracker"]["unposted"][:10])), left)
        return closed, archive

    def retried(self, fx: Fixture, archive: Path) -> tuple[int, str]:
        return fx.flow("tracker-retry", "--archive", str(archive), cwd=fx.main)

    def test_a_running_story_lead_init_never_assigned_gets_one_assignment_recorded_late_and_one_start_move(self) -> None:
        fx, backend = self.fixture(transitions={"start": ["Start work"], "review": ["Submit for review"],
                                                "reviewWhen": "pr-open"})
        before_assignments_at_init(fx)
        # FX-2 started by its lane; FX-3 handed off, its review move made at its PR's opening, with no start recorded.
        code, out = fx.flow("lane-start", "FX-2", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        hand_off(fx, "FX-3", "lane-2", assign=False)
        reviewed = [call for call in backend.read()["calls"] if call[:2] == ["transition", "FX-3"]]
        self.assertTrue(self.once(fx)["starts"], passes(fx)[-1])
        assigned = kinds(fx, "lane.assigned")
        self.assertEqual([(e["subject"], e["lane"], e["data"]) for e in assigned],
                         [("FX-2", "lane-1", {"title": "Thing one", "backfilled": True}),
                          ("FX-3", "lane-2", {"title": "Thing two", "backfilled": True})])
        for _ in range(3):
            self.assertEqual(self.once(fx)["starts"], [])
        self.assertEqual(len(kinds(fx, "lane.assigned")), 2)
        calls = backend.read()["calls"]
        self.assertEqual([call for call in calls if call[:2] == ["transition", "FX-2"]],
                         [["transition", "FX-2", "Start work"]])
        self.assertEqual([call for call in calls if call[:2] == ["transition", "FX-3"]], reviewed, "never moved back")
        issues = backend.read()["issues"]
        self.assertEqual(issues["FX-2"]["status"], "In Progress")
        self.assertEqual(len([c for c in issues["FX-2"]["comments"] if c["text"].startswith("Started")]), 1)
        self.assertFalse([c for c in issues["FX-3"]["comments"] if c["text"].startswith("Started")])
        ledger = [json.loads(line) for line in (fx.tmp / "record/tracker-published.jsonl").read_text().splitlines()]
        self.assertIn("the story is already in review",
                      [line.get("reason") for line in ledger if line["journal"] == assigned[1]["id"]])
        # Its lane starting it again changes nothing: the start before the late assignment is its start.
        code, out = fx.flow("lane-start", "FX-2", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("already started; nothing to do", out)
        starts = (fx.tmp / "flow-log/FX-1.lane-starts.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(line)["subject"] for line in starts], ["FX-2"])

    def test_a_failing_publisher_never_holds_the_close_and_tracker_retry_posts_what_it_lacked_once(self) -> None:
        fx, backend = self.fixture(JiraBackend)
        with backend.edit() as store:
            store["token"] = "revoked"
        self.closable(fx)
        for _ in range(3):
            last = self.once(fx)
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
        # Closed, archived and stopped, with "Needs you" showing the lag as holding nothing.
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertFalse(read_lock_held(fx))
        lag = [item for each in passes(fx) for item in each.get("needsYou", []) if item["source"] == "tracker publisher"]
        self.assertTrue(lag, passes(fx))
        self.assertEqual({item["holding"] for item in lag}, {False}, lag)
        self.assertTrue(all("unauthorized" in item["text"] for item in lag), lag)
        self.assertFalse(any(h.startswith("The tracker publisher") for each in passes(fx) for h in each.get("closeHeldBy", [])))
        [closing] = kinds(fx, "delivery.closed")
        closed, archive = self.closed_listing(fx)
        self.assertIn(closing["id"], closed["tracker"]["unposted"])
        self.assertIn("unauthorized", closed["tracker"]["error"])
        self.assertEqual(closed["tracker"]["unfiled"], [])
        self.assertTrue(any(line.startswith("the tracker hasn't had journal entries") for line in last["closeOut"]), last)
        self.assertFalse([text for text in epic_comments(backend) if "Delivery closed" in text])
        # From the archive while the tracker still refuses: nothing posted, and it exits 1.
        code, out = self.retried(fx, archive)
        self.assertEqual(code, 1, out)
        self.assertIn("still unposted: journal entries", out)
        self.assertFalse([text for text in epic_comments(backend) if "Delivery closed" in text])
        # From the archive afterwards, with the tracker answering: each once, and a second run posts nothing.
        with backend.edit() as store:
            store["token"] = "good"
        code, out = self.retried(fx, archive)
        self.assertEqual(code, 0, out)
        self.assertIn(f"posted journal entry {closing['id']}: its comment on FX-1", out)
        code, out = self.retried(fx, archive)
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to post", out)
        self.assertEqual(len([text for text in epic_comments(backend) if "Delivery closed" in text]), 1,
                         epic_comments(backend))
        # A folder with no record, or with two, is refused, naming the folder.
        empty = fx.tmp / "no-record"
        empty.mkdir()
        code, out = self.retried(fx, empty)
        self.assertNotEqual(code, 0, out)
        self.assertIn(f"{empty} holds no record", out)
        for name in ("one", "two"):
            shutil.copytree(archive / "record", empty / name)
        code, out = self.retried(fx, empty)
        self.assertNotEqual(code, 0, out)
        self.assertIn(f"{empty} holds several records (one, two)", out)

    def drawn(self, fx: Fixture) -> None:
        """The binding also renders the line map into the record, as an adopter's live view does."""
        m = fx.main
        (m / ".agents/delivery-views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}))
        binding_path = m / ".agents/orchestration.json"
        binding = json.loads(binding_path.read_text())
        binding["state"]["renderers"] = [{"id": "line-map", "output": "line-map.html", "timeoutSeconds": 60, "argv": [
            sys.executable, "-B", str(fx.release / "skills/delivery-views/scripts/render.py"), "line-map", "--config",
            ".agents/delivery-views.json", "--binding", ".agents/orchestration.json", "--state-dir", "{stateDirectory}"]}]
        binding_path.write_text(json.dumps(binding, indent=2))
        commit(m, "FX-1: the line map in the record")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)

    def embedded_needs(self, page: str) -> dict:
        found = re.search(r'<script type="application/json" id="delivery-needs">([^<]*)</script>', page)
        self.assertIsNotNone(found, "the line map embeds no Needs you list")
        return json.loads(found.group(1))

    def test_the_line_map_shows_each_pass_s_needs_you_and_none_once_the_supervisor_stops(self) -> None:
        fx, backend = self.fixture(JiraBackend)
        self.drawn(fx)
        self.closable(fx)
        (fx.tmp / "health").write_text("fail")
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        pid = wait_for(lambda: lock_of(fx).get("pid"), "a running supervisor")
        self.addCleanup(lambda: alive(pid) and os.kill(pid, signal.SIGTERM))
        # FX-2's merge runs fullHealth on the pass that sees it, before any close-out.
        wait_for(lambda: any(str(p.get("fullHealth", "")).startswith("fullHealth failed") for p in passes(fx)),
                 "a failed fullHealth")
        with backend.edit() as store:
            store["token"] = "revoked"
        state_tool(fx, "journal", "--kind", "release.started", "--data", json.dumps({"head": "a" * 40}))
        started = len((fx.tmp / "record/journal.jsonl").read_text().splitlines())
        state_tool(fx, "journal", "--kind", "release.finished", "--data", json.dumps({"head": "a" * 40}),
                   "--because", str(started))
        page = fx.tmp / "record/line-map.html"
        holding = lambda drawn: sorted("base.broken" if item["source"].endswith("(base.broken)") else item["source"]
                                       for item in drawn["items"] if item["holding"])
        # Each holds the close, and the line map the pass draws lists each, from the same list the close read. The
        # tracker publisher's lag, which nobody can act on, keeps its row there and stops claiming to hold up the finish.
        lagging = lambda drawn: [item for item in drawn["items"] if item["source"] == "tracker publisher"]
        drawn = wait_for(lambda: (lambda d: d if holding(d) == ["base.broken", "fullHealth"] and lagging(d) else None)(
            self.embedded_needs(page.read_text())), "each holding in the line map")
        self.assertEqual([item["holding"] for item in lagging(drawn)], [False], drawn)
        self.assertTrue(drawn["running"], drawn)
        # Stale once a pass is overdue: the interval (1s here) and once more the longer of it and the pass's own time.
        moment = lambda text: datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
        window = (moment(drawn["staleAfter"]) - moment(drawn["at"])).total_seconds()
        self.assertTrue(2 <= window <= 61, window)
        self.assertTrue(all(item["clears"] for item in drawn["items"]), drawn)
        # The break's row is said in the story's words for its entry, as the page's story says it.
        [base] = [item for item in drawn["items"] if item["source"].endswith("(base.broken)")]
        said = run_delivery_module("run_delivery_for_the_breaks_words").entry_said(kinds(fx, "base.broken")[-1])[:300]
        self.assertEqual((base["said"]["headline"], base["said"]["why"]), ("The main line is broken", said))
        last = passes(fx)[-1]
        for item in last["needsYou"]:
            if item["holding"]:
                self.assertIn(item["text"], last["closeHeldBy"])
        # The supervisor's own pass doesn't hold the close on the publisher's lag either: the tracker is a mirror.
        [publisher] = [item for item in last["needsYou"] if item["source"] == "tracker publisher"]
        self.assertFalse(publisher["holding"], publisher)
        self.assertNotIn(publisher["text"], last["closeHeldBy"])
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        # Clearing the holds closes the delivery with the tracker still refusing: the rerun passes, so it repairs the
        # base, and the supervisor closes, lists what the tracker lacked, and stops.
        (fx.tmp / "health").write_text("pass")
        code, out = fx.flow("lead-resolve", "full-health", "--why", "flaky", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wait_for(lambda: not alive(pid), "the supervisor to stop once the delivery closed")
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1)
        self.assertIn(kinds(fx, "delivery.closed")[0]["id"], closed_of(fx)["tracker"]["unposted"])
        # Stopped, it says so: the list, the line map and `latest` all say it isn't running, and keep no items.
        written = json.loads((fx.tmp / "record/needs-you.json").read_text())
        self.assertEqual((written["running"], written["items"]), (False, []), written)
        self.assertFalse(self.embedded_needs(page.read_text())["running"])
        latest = fx.tmp / "archive/FX-1/latest/record"
        self.assertFalse(json.loads((latest / "needs-you.json").read_text())["running"])
        self.assertFalse(self.embedded_needs((latest / "line-map.html").read_text())["running"])

    # A stopping supervisor's final steps, observed in a real `lead-run --once`: a child interpreter imports the tool,
    # wraps the three steps to record each call once the stop's write begins, makes the one named step fail (or, for
    # "render-returns", report a failed renderer as render_views does, and for "race", a flow-log file vanish during
    # the first copy), and runs the command's entry point.
    STOPPING = (
        "import os, shutil, sys\n"
        "tool, calls, fail, *argv = sys.argv[1:]\n"
        "sys.path.insert(0, os.path.dirname(tool))\n"
        "import run_delivery as flow\n"
        "stopping = []\n"
        "def called(step):\n"
        "    with open(calls, 'a') as out:\n"
        "        out.write(step + '\\n')\n"
        "write, render, copy, copytree = flow.write_needs, flow.render_views, flow.copy_latest, shutil.copytree\n"
        "def write_needs(c, items, *args, **kwargs):\n"
        "    if items is None:\n"
        "        stopping.append(True)\n"
        "        called('write')\n"
        "        if fail == 'write':\n"
        "            raise ValueError('the injected write failure')\n"
        "    return write(c, items, *args, **kwargs)\n"
        "def render_views(c, only=None):\n"
        "    if stopping:\n"
        "        called('render')\n"
        "        if fail == 'render':\n"
        "            raise OSError('the injected render failure')\n"
        "        if fail == 'render-returns':\n"
        "            return 'render failed (1): the injected renderer exit'\n"
        "    return render(c, only=only)\n"
        "def copy_latest(c, *args, **kwargs):\n"
        "    if stopping:\n"
        "        called('copy')\n"
        "    return copy(c, *args, **kwargs)\n"
        "def racing_copytree(src, dst, *args, **kwargs):\n"
        "    vanishing = os.path.join(src, 'detached-run.log')\n"
        "    if stopping and fail == 'race' and os.path.exists(vanishing):\n"
        "        called('vanished')\n"
        "        def copy_function(source, target, **options):\n"
        "            if os.path.exists(vanishing):\n"
        "                os.remove(vanishing)\n"
        "            return shutil.copy2(source, target, **options)\n"
        "        kwargs['copy_function'] = copy_function\n"
        "    return copytree(src, dst, *args, **kwargs)\n"
        "flow.write_needs, flow.render_views, flow.copy_latest = write_needs, render_views, copy_latest\n"
        "shutil.copytree = racing_copytree\n"
        "flow.main(argv)\n"
    )

    def stopping_once(self, fx: Fixture, fail: str) -> tuple[list[str], str, dict]:
        """One `lead-run --once` whose stop fails at `fail`: the final steps called, its output, and `latest`'s
        needs-you.json, which the pass itself has just copied saying running."""
        calls = fx.tmp / f"final-steps-{fail}.txt"
        done = subprocess.run([sys.executable, "-B", "-c", self.STOPPING, str(fx.tool), str(calls), fail,
                               "lead-run", "--once"], cwd=fx.main, env=fx.env, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("Traceback (most recent call last)", done.stdout)
        latest = json.loads((fx.tmp / "archive/FX-1/latest/record/needs-you.json").read_text())
        return calls.read_text().splitlines(), done.stdout, latest

    def test_a_stopping_supervisor_runs_each_final_step_and_copies_latest_whatever_fails_or_races(self) -> None:
        fx, _ = self.fixture()
        # Nothing fails: written, drawn and copied, in that order, and `latest` says it isn't running.
        steps, out, latest = self.stopping_once(fx, "none")
        self.assertEqual(steps, ["write", "render", "copy"], out)
        self.assertEqual((latest["running"], latest["items"]), (False, []), latest)
        self.assertNotIn("failed", "\n".join(line for line in out.splitlines() if "final" in line), out)
        # The render fails: the copy still runs, `latest` says it isn't running, and the log names the render.
        steps, out, latest = self.stopping_once(fx, "render")
        self.assertEqual(steps, ["write", "render", "copy"], out)
        self.assertFalse(latest["running"], latest)
        self.assertIn("supervisor: the final render failed: OSError: the injected render failure", out)
        # A renderer exits non-zero, which render_views reports rather than raises: logged as the render's failure,
        # and the copy still runs.
        steps, out, latest = self.stopping_once(fx, "render-returns")
        self.assertEqual(steps, ["write", "render", "copy"], out)
        self.assertFalse(latest["running"], latest)
        self.assertIn("supervisor: the final render failed: render failed (1): the injected renderer exit", out)
        # The write fails with an error that isn't an OSError: the render and the copy still run, and the log names
        # the write.
        steps, out, latest = self.stopping_once(fx, "write")
        self.assertEqual(steps, ["write", "render", "copy"], out)
        self.assertIn("supervisor: the final write of Needs you failed: ValueError: the injected write failure", out)
        # A detached run's log vanishes during the first copy: the copy tries again, and `latest` holds the stopped
        # record and not the vanished file.
        (fx.tmp / "flow-log/detached-run.log").write_text("a fullHealth rerun writing its log\n")
        steps, out, latest = self.stopping_once(fx, "race")
        self.assertEqual(steps, ["write", "render", "copy", "vanished"], out)
        self.assertFalse(latest["running"], latest)
        self.assertNotIn("failed", "\n".join(line for line in out.splitlines() if "final" in line), out)
        self.assertFalse((fx.tmp / "archive/FX-1/latest/flow-log/detached-run.log").exists())

    def test_a_closing_supervisor_whose_final_render_fails_doesnt_say_it_drew_the_views(self) -> None:
        # The render raises, or a renderer exits non-zero, which render_views reports rather than raises.
        for fail, said in (("render", "OSError: the injected render failure"),
                           ("render-returns", "render failed (1): the injected renderer exit")):
            with self.subTest(fail=fail):
                fx, _ = self.fixture()
                self.closable(fx)
                steps, out, _ = self.stopping_once(fx, fail)
                self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), out)
                # The pass that closed it ran its final steps, the render failing: it says so, and never that it
                # drew them.
                self.assertEqual(steps, ["write", "render", "copy"], out)
                self.assertIn(f"supervisor: the final render failed: {said}", out)
                self.assertNotIn("drew the views and copied the record one last time", out)

    def test_a_running_supervisor_posts_a_command_s_entry_within_one_pass_and_once_across_a_resume(self) -> None:
        fx, backend = self.fixture()
        m = fx.main
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: passes(fx), "a first pass")
        state_tool(fx, "journal", "--kind", "blocker.recorded", "--text", "the API is down")
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) > seen + 1, "a whole pass after the entry")
        self.assertEqual(len([t for t in epic_comments(backend) if "the API is down" in t]), 1, epic_comments(backend))
        first = lock_of(fx)
        os.kill(first["pid"], signal.SIGKILL)
        wait_for(lambda: not alive(first["pid"]), "the supervisor to die")
        code, out = fx.flow("lead-run", "--resume", cwd=m, env=running(fx))
        self.assertEqual(code, 0, out)
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) > seen + 1, "two passes after the resume")
        self.assertEqual(len([t for t in epic_comments(backend) if "the API is down" in t]), 1, "posted twice")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorFollowUpTests(unittest.TestCase):
    """What the supervisor reads of the tracker publisher's follow-up filings, and what holds the close while they wait."""

    run_quietly = True
    setUpClass = classmethod(SupervisorTrackerTests.setUpClass.__func__)
    closable = SupervisorTrackerTests.closable
    closed_listing = SupervisorTrackerTests.closed_listing
    build_fixture = SupervisorTrackerTests.build_fixture
    fixture = SupervisorTrackerTests.fixture
    once = SupervisorTrackerTests.once
    retried = SupervisorTrackerTests.retried

    def test_a_follow_up_whose_filing_fails_doesnt_hold_the_close_is_listed_unfiled_and_is_filed_once(self) -> None:
        # `"noDeferrals": false` is a delivery without the key: the deferred finding is filed as a follow-up.
        fx, backend = self.fixture(noDeferrals=False)
        self.closable(fx, deferred=True)
        with backend.edit() as store:
            store["failures"].append({"op": "create", "ticket": None, "status": 409, "times": -1})
        for _ in range(3):
            last = self.once(fx)
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        [filed] = kinds(fx, "followup.filed")
        self.assertIn(f"follow-ups: 1 recorded, 0 filed or refused; the tracker publisher hasn't filed journal entries "
                      f"{filed['id']} yet", last["closeOut"])
        closed, archive = self.closed_listing(fx)
        self.assertEqual(closed["tracker"]["unfiled"], [filed["data"]["followup"]])
        self.assertIn(filed["id"], closed["tracker"]["unposted"])
        self.assertTrue(any(line.startswith(f"the tracker hasn't filed follow-ups {filed['data']['followup']}")
                            for line in last["closeOut"]), last)
        self.assertEqual([call for call in backend.read()["calls"] if call[0] == "create"], [])
        with backend.edit() as store:
            store["failures"].clear()
        for _ in range(2):
            code, out = fx.flow("tracker-retry", "--archive", str(archive), cwd=fx.main)
            self.assertEqual(code, 0, out)
        created = [call for call in backend.read()["calls"] if call[0] == "create"]
        self.assertEqual(len(created), 1, created)
        followups = [f["id"] for f in record(fx)["state"]["followups"]]
        self.assertEqual(len(followups), 1, followups)
        self.assertTrue(followups[0].startswith("FX-2-"), followups)
        # Journalled as the follow-up's own kind, which posts nothing; the publisher files the follow-up from its mark.
        finding = followups[0][len("FX-2-"):]
        self.assertEqual((filed["subject"], filed["data"]["finding"], filed["data"]["followup"]), ("FX-2", finding, followups[0]))
        self.assertEqual(filed["data"]["title"], record(fx)["state"]["followups"][0]["title"])

    def test_under_no_deferrals_a_finding_still_deferred_at_merge_is_a_blocker_and_never_a_follow_up(self) -> None:
        fx, backend = self.fixture(noDeferrals=True)
        self.closable(fx, deferred=True)
        for _ in range(2):
            last = self.once(fx)
        # Journalled once across two passes, as a blocker on the story, naming the finding.
        [blocker] = kinds(fx, "deferral.breached")
        self.assertEqual(blocker["subject"], "FX-2", blocker)
        self.assertEqual(kinds(fx, "blocker.recorded"), [])
        self.assertRegex(blocker["data"]["finding"], r"^\S+-r1-1$")
        assert_facts(self, blocker, "deferral.breached", {"finding": blocker["data"]["finding"], "title": "Tidy the one copy"})
        source = f"journal entry {blocker['id']} (deferral.breached)"
        [item] = [item for item in last["needsYou"] if item["source"] == source]
        self.assertTrue(item["holding"], item)
        self.assertIn(item["text"], last["closeHeldBy"])
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        self.assertEqual(record(fx)["state"]["followups"], [])
        code, out = fx.flow("lead-resolve", str(blocker["id"]), "--why", "Fixed in FX-9.", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The resolution answers the breach it names, and no other entry.
        [resolution] = kinds(fx, "blocker.resolved")
        self.assertEqual(resolution["subject"], "FX-2")
        assert_facts(self, resolution, "blocker.resolved", {"why": "Fixed in FX-9."}, answers=(blocker,))
        for _ in range(3):
            last = self.once(fx)
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertEqual(len(kinds(fx, "deferral.breached")), 1)
        self.assertEqual(record(fx)["state"]["followups"], [])
        self.assertEqual([call for call in backend.read()["calls"] if call[0] == "create"], [])

    def test_a_follow_up_refused_for_good_is_shown_not_retried_and_doesnt_hold_the_close(self) -> None:
        fx, backend = self.fixture()
        self.closable(fx, deferred=True)
        with backend.edit() as store:
            store["failures"].append({"op": "create", "ticket": None, "status": 400, "times": -1})
        for _ in range(4):
            last = self.once(fx)
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertEqual([call for call in backend.read()["calls"] if call[0] == "create"], [])
        friction = Path(json.loads((fx.tmp / "flow-log/FX-1.closed.json").read_text())["friction"]).read_text()
        self.assertIn("wasn't filed: the tracker refused it", friction)

    def test_the_close_doesnt_wait_for_the_publisher_to_post_delivery_closed(self) -> None:
        fx, backend = self.fixture()
        self.closable(fx)
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "still here", "--state", "working")
        self.once(fx)  # every entry so far is posted, while the lane keeps the close open
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        # Refused at the close's render and at the archive step's one more run: listed, then posted by the stopping
        # supervisor's last render.
        with backend.edit() as store:
            store["failures"].append({"op": "comment", "ticket": "FX-1", "status": 409, "times": 2})
        last = self.once(fx)
        [closing] = kinds(fx, "delivery.closed")
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertFalse([line for line in last["closeOut"] if line.startswith("waiting for")], last)
        closed, archive = self.closed_listing(fx)
        self.assertEqual(closed["tracker"]["unposted"], [closing["id"]])
        # The stopping supervisor's last render posts it on the live record, after the archive was taken: the marker
        # on the tracker keeps tracker-retry from posting it again.
        code, out = fx.flow("tracker-retry", "--archive", str(archive), cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"found journal entry {closing['id']}'s comment on FX-1 already: not posted again", out)
        self.assertEqual(len([text for text in epic_comments(backend) if "Delivery closed" in text]), 1)

    def test_by_hand_the_close_doesnt_wait_on_the_tracker(self) -> None:
        fx, backend = self.fixture(updates="manual")
        self.closable(fx)
        last = self.once(fx)
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        closed, archive = self.closed_listing(fx)
        self.assertNotIn("tracker", closed)
        calls = len(backend.read()["calls"])
        code, out = self.retried(fx, archive)
        self.assertNotEqual(code, 0, out)
        self.assertIn("tracker-retry has nothing to post", out)
        self.assertEqual(len(backend.read()["calls"]), calls)
        self.assertFalse([i for i in last["needsYou"] if i["holding"] and i["source"].startswith("tracker")], last)


# A declaration written for another delivery, naming its key and a commit outside this one's history: the posture's
# change reports it, and no skip the close records carries it.
FOCUSED_REASON = "AB-9's close-out: the gate is still being optimized; the suite passed on 0badc0de."
OTHER_DELIVERY = ("AB-9", "0badc0de")
PASS_WORDING = re.compile(r"\bpass(ed|es|ing)?\b", re.IGNORECASE)


def skip_reason(tip: str) -> str:
    """What a focused close says of its skip at the base's tip, from this delivery's facts alone."""
    return f"the base declares the focused posture on origin/feature/FX-1 at {tip[:10]}; no full run at {tip[:10]}"


def suite_ran(fx: Fixture, commit: str, result: str, **more) -> None:
    """A lead-suite run's line in the suite log, as lead-suite writes it."""
    with open(fx.tmp / "flow-log/FX-1.suite.jsonl", "a") as log:
        log.write(json.dumps({"commit": commit, "result": result, "exit": 0 if result == "passed" else 1,
                              "argv": ["true"], "seconds": 1.0, "output": "", **more,
                              "at": "2026-01-01T00:00:00.000000Z"}) + "\n")


def health_log(fx: Fixture) -> list[dict]:
    path = fx.tmp / "flow-log/FX-1.full-health.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def declaration(posture: str = "focused", reason: str = FOCUSED_REASON) -> str:
    return json.dumps({"schemaVersion": "delivery-posture/1", "posture": posture, "reason": reason}) + "\n"


def declare(fx: Fixture, text: str, branch: str = "feature/FX-1", path: str = ".agents/delivery-posture.json") -> str:
    """Push a declaration to the remote's branch from a clone of its own, so the lead's checkout and tracking ref don't
    move: what the supervisor reads of it, it reads by fetching. Returns the new tip."""
    other = fx.tmp / "declaring"
    if not other.exists():
        origin = sh("git", "remote", "get-url", "origin", cwd=fx.main).stdout.strip()
        sh("git", "clone", "-q", origin, other)
        # A fixture repository like any other: quiet before anything commits in it, so no commit starts maintenance
        # that races the next one's index write.
        quieten(other)
    sh("git", "fetch", "-q", "origin", cwd=other)
    sh("git", "checkout", "-q", "-B", branch, f"origin/{branch}", cwd=other)
    target = other / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    commit(other, "the posture")
    sh("git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=other)
    return sh("git", "rev-parse", "HEAD", cwd=other).stdout.strip()


def health_runs(fx: Fixture) -> int:
    runs = fx.tmp / "health.runs"
    return len(runs.read_text().splitlines()) if runs.exists() else 0


# The kinds a lead-side note about the run or the posture is journalled as.
NOTED = ("decision.recorded", "posture.changed", "fullhealth.skipped", "fullhealth.rerun")
# The codes of a posture declaration that didn't take, which open its posture.changed's why.
REFUSED_POSTURES = ("posture_malformed", "posture_unreadable")


def noted(fx: Fixture, kind: str, test=lambda data: True) -> list[dict]:
    """The record's entries of one kind whose facts pass ``test``, in order."""
    return [e for e in record(fx)["journal"] if e["kind"] == kind and test(e["data"])]


def skips(fx: Fixture) -> list[dict]:
    """Each fullHealth skip journalled at close-out."""
    return noted(fx, "fullhealth.skipped")


def posture_moves(fx: Fixture) -> list[dict]:
    """Each change of posture: a posture.changed from one posture to another, not a declaration that didn't take."""
    return noted(fx, "posture.changed", lambda data: data["from"] != data["to"]
                 and not data["why"].startswith(tuple(f"{code}: " for code in REFUSED_POSTURES)))


def posture_refusals(fx: Fixture, code: str) -> list[dict]:
    """Each declaration that didn't take, by its code: a posture.changed to gate whose why opens with the code."""
    return noted(fx, "posture.changed", lambda data: data["to"] == "gate" and data["why"].startswith(f"{code}: "))


def plan_of(fx: Fixture) -> dict:
    return json.loads((fx.tmp / "record/plan.json").read_text())


def closed_of(fx: Fixture) -> dict:
    return json.loads((fx.tmp / "flow-log/FX-1.closed.json").read_text())


def fix_criteria(path: Path) -> None:
    """Criteria turn the plan chapter on; no finish lines leave the close to what a case opens."""
    d = json.loads(path.read_text())
    d["stories"]["FX-2"]["criteria"] = [{"id": "one-works", "text": "One works"}]
    d["stories"]["FX-3"]["criteria"] = [{"id": "two-works", "text": "Two works"}]
    d["finish"] = []
    path.write_text(json.dumps(d, indent=2))


class NeedsSummaryHolderTests(unittest.TestCase):
    """An item with no holder, or a null or empty one, is the lead's, as render.needs_summary counts it: the same
    items say the same sentence (tests/test_delivery_views_render.py's NeedsSummaryTests)."""

    def test_an_item_with_no_holder_is_the_leads(self) -> None:
        module = loaded_run_delivery(self, "run_delivery_for_needs_holder")
        items = [{"holding": True, "who": None}, {"holding": False, "who": ""}, {"holding": False}, {"holding": False, "who": "lead"}]
        release = types.SimpleNamespace(release=Path(__file__).resolve().parents[1])
        self.assertEqual(module.needs_summary(release, items), "4 things need the lead, and 1 of them is holding up the finish.")
        # On a shared record, read by the seat that holds them, the same items are that seat's lead's.
        seats = {"labels": {"s-aaaaaaaaaaaa": "Ama"}}
        held = [{**item, "seat": "s-aaaaaaaaaaaa"} for item in items]
        self.assertEqual(module.needs_summary(release, held, seats, "s-aaaaaaaaaaaa"),
                         "4 things need the lead, and 1 of them is holding up the finish.")


class SuiteAtTests(unittest.TestCase):
    """suite_at: the latest lead-suite run whose commit is the head, or whose tree is the head's tree."""

    TREES = {"head": "t1", "same": "t1", "other": "t2", "gone": None}

    def setUp(self) -> None:
        self.module = loaded_run_delivery(self, "run_delivery_for_suite_at")
        self.asked: list[str] = []

    def tree_of(self, commit: str) -> str | None:
        self.asked.append(commit)
        return self.TREES.get(commit)

    def at(self, *entries: dict, head: str = "head") -> dict | None:
        return self.module.suite_at(list(entries), head, self.tree_of)

    def test_a_run_at_the_head_or_its_tree_is_found_and_the_latest_wins(self) -> None:
        first, second = {"commit": "head", "result": "failed"}, {"commit": "same", "result": "passed"}
        self.assertIs(self.at(first), first)
        self.assertIs(self.at(second), second)
        self.assertIs(self.at(first, second), second)
        self.assertIs(self.at(second, first), first)

    def test_a_run_elsewhere_or_with_no_result_or_commit_is_no_run_at_the_head(self) -> None:
        for entries in ([], [{"commit": "other", "result": "passed"}], [{"commit": "head"}],
                        [{"result": "passed"}], [{"commit": "gone", "result": "passed"}],
                        [{"commit": "head", "result": "unreadable"}]):
            with self.subTest(entries=entries):
                self.assertIsNone(self.at(*entries))

    def test_a_run_that_never_started_hides_no_earlier_run_at_the_head(self) -> None:
        ran = {"commit": "head", "result": "passed"}
        self.assertIs(self.at(ran, {"commit": "head", "result": "unreadable"}), ran)
        for result in ("passed", "failed", "flaky", "over-budget"):
            with self.subTest(result=result):
                self.assertEqual(self.at({"commit": "same", "result": result})["result"], result)

    def test_an_unreadable_head_tree_matches_no_other_commit(self) -> None:
        self.assertIsNone(self.at({"commit": "gone", "result": "passed"}, head="gone2"))
        self.assertEqual(self.at({"commit": "gone2", "result": "passed"}, head="gone2"),
                         {"commit": "gone2", "result": "passed"})

    def test_a_run_at_the_head_s_own_commit_reads_no_tree(self) -> None:
        self.at({"commit": "head", "result": "passed"})
        self.assertEqual(self.asked, [])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorPostureTests(unittest.TestCase):
    """`focused` on the delivery's base: the close-out runs no fullHealth, says so everywhere, and never reads as a pass."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    merged = SupervisorPassTests.merged
    once = SupervisorPassTests.once

    def fixture(self, *args, **settings) -> Fixture:
        """Built once for each set of settings and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture, *args, **settings)

    def build_fixture(self, closable: bool = True) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        fix_criteria(path)
        commit(fx.main, "FX-1: criteria, no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        if closable:
            self.closable(fx)
        return fx

    def closable(self, fx: Fixture) -> None:
        self.merged(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)

    def lead_close(self, fx: Fixture) -> str:
        """It exits 1 for what it leaves to the operator, and the fixture keeps its remote branches."""
        code, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        self.assertIn("FX-1: closed out", out)
        self.assertNotIn("posture wasn't recorded", out)
        return out

    def assert_says_skipped(self, fx: Fixture, text: str) -> None:
        """The skip in this delivery's own words: the posture, its source, the tip and the head, and nothing of the
        declaration's text, which named another delivery and a commit outside this one's history."""
        tip = closed_of(fx)["fullHealth"]["head"]
        for words in ("skipped", "focused", "origin/feature/FX-1", skip_reason(tip)):
            self.assertIn(words, text)
        for words in OTHER_DELIVERY:
            self.assertNotIn(words, text)
        self.assertIsNone(PASS_WORDING.search(text), text)

    def assert_skip_recorded(self, fx: Fixture) -> None:
        tip = closed_of(fx)["fullHealth"]["head"]
        said = skips(fx)
        self.assertEqual(len(said), 1, said)
        assert_facts(self, said[0], "fullhealth.skipped", {"head": tip, "posture": "focused",
                                                           "source": "origin/feature/FX-1", "why": skip_reason(tip)})
        self.assertEqual(plan_of(fx)["closeOut"], {"fullHealth": "skipped", "posture": "focused",
                                                   "source": "origin/feature/FX-1", "reason": skip_reason(tip)})
        self.assertEqual(closed_of(fx)["fullHealth"], {"state": "skipped", "posture": "focused",
                                                       "source": "origin/feature/FX-1", "reason": skip_reason(tip),
                                                       "head": tip})
        self.assert_says_skipped(fx, json.dumps(closed_of(fx)["fullHealth"]))
        self.assertFalse([e for e in health_log(fx) if e.get("source") == "lead-suite"], health_log(fx))
        self.assertEqual(health_runs(fx), 0, "a run started under focused")

    def test_focused_on_the_base_closes_with_no_run_and_every_record_says_skipped(self) -> None:
        fx = self.fixture()
        # A lead-suite run that passed before the declaration, at a commit with another tree, is no run at the head.
        earlier = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        suite_ran(fx, earlier, "passed")
        declare(fx, declaration())
        last = self.once(fx)
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        self.assert_skip_recorded(fx)
        # The supervisor's close-out summary, in its pass log and in delivery.closed.
        self.assert_says_skipped(fx, last["closeOut"][0])
        [closed] = kinds(fx, "delivery.closed")
        assert_facts(self, closed, "delivery.closed", {"skipped": True})
        # No entry the log calls a result, so nothing can read it as a pass.
        entries = [json.loads(line) for line in (fx.tmp / "flow-log/FX-1.full-health.jsonl").read_text().splitlines()]
        self.assertTrue(entries)
        self.assertFalse([e for e in entries if "result" in e], entries)
        # Further passes write nothing more.
        self.once(fx)
        self.once(fx)
        self.assert_skip_recorded(fx)
        self.assertEqual(len(posture_moves(fx)), 0)

    def assert_suite_recorded(self, fx: Fixture, tip: str, commit: str, result: str, log: str, then: dict) -> None:
        """A focused close that found a lead-suite run at the head: the run is the head's result, and nothing skips. A
        later pass names the run again and records nothing new; a newer run at the head, `then`, is recorded in turn."""
        last = self.once(fx)
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        recorded = [e for e in health_log(fx) if e.get("source") == "lead-suite"]
        self.assertEqual([{key: e.get(key) for key in ("head", "result", "source", "commit", "log")} for e in recorded],
                         [{"head": tip, "result": result, "source": "lead-suite", "commit": commit, "log": log}])
        self.assertFalse([e for e in health_log(fx) if e.get("skipped")], health_log(fx))
        self.assertEqual(skips(fx) + posture_moves(fx), [])
        self.assertNotIn("closeOut", plan_of(fx))
        self.assertNotIn("fullHealth", closed_of(fx))
        said = last["closeOut"][0]
        for words in (f"fullHealth {result} at {tip[:10]}", f"lead-suite run at {commit[:10]}", log):
            self.assertIn(words, said)
        self.assertEqual(health_runs(fx), 0, "a run started under focused")
        # A later pass records it no second time, names the run, and reads no change of posture.
        again = self.once(fx)["closeOut"][0]
        for words in (f"fullHealth {result} at {tip[:10]}", f"lead-suite run at {commit[:10]}", log):
            self.assertIn(words, again)
        self.assertEqual(len([e for e in health_log(fx) if e.get("source") == "lead-suite"]), 1, health_log(fx))
        self.assertFalse([e for e in health_log(fx) if not e.get("source") == "lead-suite"], health_log(fx))
        self.assertEqual(noted(fx, "posture.changed"), [])
        # A newer run at the head with another result is the head's result now, with what it carried.
        suite_ran(fx, commit, then["result"], **{key: value for key, value in then.items() if key != "result"})
        newer = self.once(fx)["closeOut"][0]
        recorded = [e for e in health_log(fx) if e.get("source") == "lead-suite"]
        self.assertEqual(len(recorded), 2, recorded)
        self.assertEqual(recorded[-1]["result"], then["result"])
        self.assertEqual(recorded[-1].get("flakes"), then.get("flakes"))
        self.assertIn(f"fullHealth {then['result']} at {tip[:10]}", newer)
        self.assertEqual(skips(fx) + noted(fx, "posture.changed"), [])

    def test_a_passed_lead_suite_run_at_the_final_head_is_its_result_and_nothing_skips(self) -> None:
        fx = self.fixture()
        tip = declare(fx, declaration())
        suite_ran(fx, tip, "passed")
        flakes = [{"id": "tests.test_one.OneTests.test_it", "ref": "AB-1"}]
        self.assert_suite_recorded(fx, tip, tip, "passed", str(fx.tmp / "flow-log/FX-1.suite.jsonl"),
                                   then={"result": "flaky", "flakes": flakes})

    def test_a_failed_lead_suite_run_at_the_head_s_tree_is_its_result_and_holds_nothing(self) -> None:
        fx = self.fixture()
        tip = declare(fx, declaration())
        sh("git", "fetch", "-q", "origin", cwd=fx.main)
        # Another commit with the head's tree: a run there checked exactly what the head holds.
        same = sh("git", "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "the same tree", cwd=fx.main).stdout.strip()
        log = str(fx.tmp / "flow-log/FX-1.suite-logs/a-failed-run.log")
        suite_ran(fx, same, "failed", failed=[{"check": "tests.test_one"}], log=log)
        self.assert_suite_recorded(fx, tip, same, "failed", log, then={"result": "passed"})

    def recorded_suite_at_the_base(self, fx: Fixture, result: str) -> str:
        """A lead-suite result recorded as the base head's fullHealth result, as a focused close-out records it, with
        the base then read as gate at that same head. Returns the head."""
        sh("git", "fetch", "-q", "origin", cwd=fx.main)
        head = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        with open(fx.tmp / "flow-log/FX-1.full-health.jsonl", "a") as log:
            log.write(json.dumps({"head": head, "result": result, "source": "lead-suite", "commit": head,
                                  "log": str(fx.tmp / "flow-log/FX-1.suite.jsonl"), "posture": "gate",
                                  "at": "2026-01-01T00:00:00.000000Z"}) + "\n")
        return head

    def test_at_gate_an_over_budget_lead_suite_with_every_test_passed_frees_the_close_and_names_the_overrun(self) -> None:
        fx = self.fixture()
        head = self.recorded_suite_at_the_base(fx, "over-budget")
        last = self.once(fx)
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        said = last["closeOut"][0]
        self.assertTrue(said.startswith(f"fullHealth over-budget at {head[:10]}"), said)
        self.assertIn("every test passed", said)
        self.assertIn("over its time budget", said)
        # A run whose every test passed is never said to have failed, in the close's line or anything holding it.
        self.assertNotIn("failed", said)
        self.assertEqual(health_runs(fx), 0, "a run started over a result standing at the head")
        self.assertEqual([e["result"] for e in health_log(fx) if e.get("result")], ["over-budget"])

    def test_at_gate_a_failed_lead_suite_at_the_base_head_still_holds_the_close(self) -> None:
        fx = self.fixture()
        head = self.recorded_suite_at_the_base(fx, "failed")
        held = self.once(fx)["closeHeldBy"]
        self.assertTrue(any(h.startswith(f"fullHealth failed at {head[:10]}") for h in held), held)
        self.assertEqual(kinds(fx, "delivery.closed"), [])

    def test_at_gate_a_failed_lead_suite_asked_again_in_a_delivery_that_merged_nothing_runs_and_never_passes(self) -> None:
        # No merge, so no post-merge run answers the rerun: the close-out's own step must start it.
        fx = self.fixture(closable=False)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-2", "FX-3"],
                                      "by": "lead", "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        self.recorded_suite_at_the_base(fx, "failed")
        self.once(fx)
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        (fx.tmp / "health").write_text("fail")
        code, out = fx.flow("lead-resolve", "full-health", "--why", "asked again", cwd=fx.main)
        self.assertEqual(code, 0, out)
        last = self.once(fx)
        self.assertEqual(health_runs(fx), 1, last)
        self.assertEqual(kinds(fx, "delivery.closed"), [], last)
        self.assertNotIn("over-budget", json.dumps(last))

    def test_gate_or_nothing_declared_runs_and_holds_as_it_always_did(self) -> None:
        for name, text in (("undeclared", None), ("gate", declaration("gate", "The gate is on."))):
            with self.subTest(declared=name):
                fx = self.fixture()
                if text:
                    declare(fx, text)
                (fx.tmp / "health").write_text("fail")
                self.once(fx)
                self.assertEqual(health_runs(fx), 1)
                held = self.once(fx)["closeHeldBy"]
                self.assertTrue(any(h.startswith("fullHealth failed at") for h in held), held)
                self.assertEqual(health_runs(fx), 1)
                self.assertEqual(kinds(fx, "delivery.closed"), [])
                (fx.tmp / "health").write_text("pass")
                code, out = fx.flow("lead-resolve", "full-health", "--why", "flaky", cwd=fx.main)
                self.assertEqual(code, 0, out)
                last = self.once(fx)
                self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
                self.assertTrue(last["closeOut"][0].startswith("fullHealth passed at"), last)
                self.assertNotIn("closeOut", plan_of(fx))
                self.assertEqual(skips(fx) + noted(fx, "posture.changed"), [])
                self.assertNotIn("fullHealth", closed_of(fx))
                self.assertNotIn("skipped", json.dumps(closed_of(fx)))

    def test_a_failed_run_at_exactly_the_tip_that_says_focused_holds_nothing(self) -> None:
        fx = self.fixture()
        tip = declare(fx, declaration())
        with open(fx.tmp / "flow-log/FX-1.full-health.jsonl", "a") as log:
            log.write(json.dumps({"head": tip, "result": "failed", "output": "boom", "at": "2026-01-01T00:00:00.000000Z"}) + "\n")
        last = self.once(fx)
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        self.assertEqual(health_runs(fx), 0)
        self.assertEqual(plan_of(fx)["closeOut"]["fullHealth"], "skipped")
        # A lead-resolve rerun entry isn't a result: the skip stands while the base says focused.
        code, out = fx.flow("lead-resolve", "full-health", "--why", "one more", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("if the base returns to gate", out)
        [rerun] = kinds(fx, "fullhealth.rerun")
        assert_facts(self, rerun, "fullhealth.rerun", {"head": tip, "why": "one more"})
        # Asked again, the refusal says the same: no pass runs it while the base says focused.
        code, out = fx.flow("lead-resolve", "full-health", "--why", "again", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("already asked for; it runs if the base returns to gate", out)
        self.assertNotIn("next pass", out)
        self.assertEqual(plan_of(fx)["closeOut"]["fullHealth"], "skipped")
        self.once(fx)
        self.assertEqual(plan_of(fx)["closeOut"]["fullHealth"], "skipped")
        self.assertEqual(health_runs(fx), 0)

    def test_a_long_multi_line_reason_still_reaches_the_plan_and_every_record(self) -> None:
        fx = self.fixture()
        tip = declare(fx, declaration("focused", "first line\nsecond " + "x" * 700))
        last = self.once(fx)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        # The skip says this delivery's facts; the declaration's long text reaches none of its records.
        shown = plan_of(fx)["closeOut"]["reason"]
        self.assertEqual(shown, skip_reason(tip))
        self.assertEqual(closed_of(fx)["fullHealth"]["reason"], shown)
        [skip] = skips(fx)
        self.assertEqual(skip["data"]["why"], shown)

    def test_a_malformed_declaration_runs_with_the_reason_named_once(self) -> None:
        fx = self.fixture()
        declare(fx, '{"schemaVersion": "delivery-posture/1", "posture": "focused", "reason": "   "}\n')
        (fx.tmp / "health").write_text("fail")
        last = self.once(fx)
        self.assertEqual(health_runs(fx), 1)
        # The post-merge run after FX-2's merge is the one that ran, and its line names the declaration that didn't take.
        self.assertIn("posture_malformed", last["fullHealth"])
        self.assertIn(".agents/delivery-posture.json", last["fullHealth"])
        self.once(fx)
        named = posture_refusals(fx, "posture_malformed")
        self.assertEqual(len(named), 1, named)
        # The declaration didn't take: it runs as under gate, and the code is part of why.
        assert_facts(self, named[0], "posture.changed", {
            "from": "gate", "to": "gate", "source": "origin/feature/FX-1",
            "why": "posture_malformed: .agents/delivery-posture.json on origin/feature/FX-1: its reason is missing or blank; the posture is gate."})
        self.assertNotIn("closeOut", plan_of(fx))

    def test_lead_close_with_the_supervisor_down_records_the_skip_the_same_way(self) -> None:
        fx = self.fixture()
        declare(fx, declaration())
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        out = self.lead_close(fx)
        self.assert_skip_recorded(fx)
        self.assert_says_skipped(fx, next(line for line in out.splitlines() if "fullHealth skipped" in line))
        # Run again, it records nothing new.
        self.lead_close(fx)
        self.assert_skip_recorded(fx)

    def test_two_archives_in_the_same_second_each_get_a_folder(self) -> None:
        fx = self.fixture(closable=False)
        script = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nimport run_delivery as flow\n"
                  "flow.CFG = c = flow.Config(Path.cwd(), 'FX-1')\n"
                  "print(flow.archive_delivery(c)[0])\nprint(flow.archive_delivery(c)[0])\n")
        done = subprocess.run([sys.executable, "-B", "-c", script, str(fx.tool.parent)], cwd=fx.main, env=fx.env,
                              text=True, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        first, second = done.stdout.split()
        self.assertNotEqual(first, second)
        self.assertTrue((Path(first) / "record/journal.jsonl").exists())
        self.assertTrue((Path(second) / "record/journal.jsonl").exists())

    def test_lead_close_under_gate_does_what_it_did(self) -> None:
        fx = self.fixture()
        declare(fx, declaration("gate", "The gate is on."))
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        out = self.lead_close(fx)
        self.assertEqual(health_runs(fx), 0)
        self.assertNotIn("skipped", out)
        self.assertNotIn("fullHealth", closed_of(fx))
        self.assertFalse((fx.tmp / "flow-log/FX-1.full-health.jsonl").exists())
        self.assertNotIn("closeOut", plan_of(fx))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorPostureTipTests(unittest.TestCase):
    """The posture is read at the tip of the delivery's own remote base, and a running supervisor follows that tip as it moves."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPostureTests.setUpClass.__func__)
    build_fixture = SupervisorPostureTests.build_fixture
    closable = SupervisorPostureTests.closable
    fixture = SupervisorPostureTests.fixture
    merged = SupervisorPostureTests.merged
    once = SupervisorPostureTests.once

    def test_the_base_moving_to_focused_after_a_failed_run_frees_the_close_and_is_recorded_once(self) -> None:
        fx = self.fixture()
        ledger = case_machine(fx, 4)
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        # The failed run's cost is in its failed list, never a pass the machine's estimate would read.
        [cost] = [e for e in ledger.costs()["entries"] if e["kind"] == "fullHealth"]
        self.assertEqual(([run["result"] for run in cost["failed"]], cost["passed"]), (["failed"], []))
        self.assertTrue(any(h.startswith("fullHealth failed at") for h in self.once(fx)["closeHeldBy"]))
        self.assertEqual(health_runs(fx), 1)
        declare(fx, declaration())
        last = self.once(fx)
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        self.once(fx)
        self.assertEqual(health_runs(fx), 1, "a run started once the base said focused")
        changed = posture_moves(fx)
        self.assertEqual(len(changed), 1, changed)
        assert_facts(self, changed[0], "posture.changed",
                     {"from": "gate", "to": "focused", "source": "origin/feature/FX-1", "why": FOCUSED_REASON})
        self.assertEqual(len(skips(fx)), 1)
        self.assertEqual(plan_of(fx)["closeOut"]["fullHealth"], "skipped")

    def test_focused_anywhere_but_the_tip_of_the_remote_base_gets_nothing(self) -> None:
        fx = self.fixture()
        declare(fx, declaration("gate", "The gate is on."))
        # A candidate's branch, the lead's working tree, and a local commit nobody pushed.
        sh("git", "checkout", "-q", "-b", "feature/candidate", "origin/feature/FX-1", cwd=fx.tmp / "declaring")
        (fx.tmp / "declaring/.agents/delivery-posture.json").write_text(declaration())
        commit(fx.tmp / "declaring", "a candidate says focused")
        sh("git", "push", "-q", "origin", "feature/candidate", cwd=fx.tmp / "declaring")
        (fx.main / ".agents/delivery-posture.json").write_text(declaration())
        commit(fx.main, "a local commit nobody pushed")
        (fx.main / ".agents/delivery-posture.json").write_text(declaration("focused", "And the working tree."))
        self.once(fx)
        self.assertEqual(health_runs(fx), 1, "fullHealth didn't run under the base's gate")
        self.assertEqual(skips(fx), [])

    def build_based_elsewhere(self) -> Fixture:
        """A closable delivery on feature/FX-1 whose binding is based on main."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        fix_criteria(path)
        d = json.loads(path.read_text())
        d["baseBranch"] = "feature/FX-1"
        path.write_text(json.dumps(d, indent=2))
        binding_path = fx.main / ".agents/orchestration.json"
        binding = json.loads(binding_path.read_text())
        binding["base"]["ref"] = "main"
        binding["bases"] = ["feature/FX-1"]
        binding_path.write_text(json.dumps(binding, indent=2))
        commit(fx.main, "FX-1: a binding based elsewhere")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        fx.env["RUN_DELIVERY_BASE"] = "feature/FX-1"
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.closable(fx)
        return fx

    def test_the_delivery_s_base_decides_when_the_binding_names_another(self) -> None:
        for delivery_says, binding_says, runs in (("gate", "focused", 1), ("focused", "gate", 0)):
            with self.subTest(delivery=delivery_says, binding=binding_says):
                fx = kept_again(self, self.build_based_elsewhere)
                declare(fx, declaration(delivery_says, "Said on the delivery's base."))
                declare(fx, declaration(binding_says, "Said on the binding's base."), branch="main")
                self.once(fx)
                self.assertEqual(health_runs(fx), runs)

    def test_one_running_supervisor_honours_the_new_tip_with_no_help(self) -> None:
        fx = self.fixture()
        (fx.tmp / "health").write_text("fail")
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: any(h.startswith("fullHealth failed at") for p in passes(fx) for h in p.get("closeHeldBy", [])),
                 "a failed fullHealth holding the close")
        pid = settled_lock(fx)["pid"]
        tracking = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        declare(fx, declaration())
        self.assertEqual(sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip(), tracking,
                         "the fixture moved the tracking ref")
        wait_for(lambda: kinds(fx, "delivery.closed"), "the same supervisor to close on the new tip", 60)
        self.assertEqual(health_runs(fx), 1)
        self.assertEqual(len(posture_moves(fx)), 1)
        wait_for(lambda: not alive(pid), "the supervisor to stop", 60)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorPostureRestoredTests(unittest.TestCase):
    """A skip, then `gate`, with the close held open between the two passes: a real run starts, and once it passes
    nothing says skipped. The tracker never holds a close, so the first pass is stopped right after its skip, where a
    kill would stop it, and the later passes go on from there."""

    run_quietly = True
    setUpClass = classmethod(SupervisorTrackerTests.setUpClass.__func__)
    once = SupervisorTrackerTests.once
    closable = SupervisorTrackerTests.closable

    def fixture(self) -> tuple[Fixture, object]:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        backend = tracked(fx, FileBackend)
        self.addCleanup(backend.close)
        fix_criteria(path)
        commit(fx.main, "FX-1: criteria, no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx, backend

    def skipped_and_held_open(self, failed: bool = False) -> Fixture:
        """Built once for each `failed` and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_skipped_and_held_open, failed=failed)

    def build_skipped_and_held_open(self, failed: bool = False) -> Fixture:
        """With `failed`, a failed result already stands at the tip that says focused, from before the skip."""
        fx, backend = self.fixture()
        self.closable(fx, deferred=True)
        tip = declare(fx, declaration())
        if failed:
            with open(fx.tmp / "flow-log/FX-1.full-health.jsonl", "a") as log:
                log.write(json.dumps({"head": tip, "result": "failed", "output": "boom",
                                      "at": "2026-01-01T00:00:00.000000Z"}) + "\n")
        CloseStoppedPartwayTests.stopped_at(self, fx, "after the skip")
        self.assertEqual(len(skips(fx)), 1)
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        self.assertEqual(plan_of(fx)["closeOut"]["fullHealth"], "skipped")
        self.assertEqual(health_runs(fx), 0)
        return fx

    def assert_closed_on_a_pass(self, fx: Fixture) -> None:
        last = self.once(fx)
        for _ in range(3):
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
            last = self.once(fx)
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertEqual(health_runs(fx), 1)
        self.assertNotIn("closeOut", plan_of(fx))
        self.assertTrue(last["closeOut"][0].startswith("fullHealth passed at"), last)
        self.assertNotIn("fullHealth", closed_of(fx))
        self.assertNotIn("skipped", json.dumps(closed_of(fx)))
        assert_facts(self, kinds(fx, "delivery.closed")[0], "delivery.closed", {})

    def test_gate_at_a_later_head_starts_a_real_run_and_clears_the_skip(self) -> None:
        fx = self.skipped_and_held_open()
        added = len(noted(fx, "plan.updated", lambda data: "closeOut" in data["changed"]))
        declare(fx, declaration("gate", "The gate is back."))
        self.assert_closed_on_a_pass(fx)
        changed = posture_moves(fx)
        self.assertEqual(len(changed), 1, changed)
        assert_facts(self, changed[0], "posture.changed", {"from": "focused", "to": "gate",
                                                           "source": "origin/feature/FX-1", "why": "The gate is back."})
        self.assertEqual(len(noted(fx, "plan.updated", lambda data: "closeOut" in data["changed"])), added + 1, "the rebuild didn't name the member it removed")

    def test_focused_at_a_later_head_with_a_new_reason_replaces_the_skip_and_journals_nothing_new(self) -> None:
        fx = self.skipped_and_held_open()
        tip = declare(fx, declaration("focused", "A newer reason."))
        last = self.once(fx)
        for _ in range(3):
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
            last = self.once(fx)
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertEqual(plan_of(fx)["closeOut"]["reason"], skip_reason(tip))
        self.assertEqual((closed_of(fx)["fullHealth"]["reason"], closed_of(fx)["fullHealth"]["head"]), (skip_reason(tip), tip))
        self.assertEqual(len(skips(fx)), 1, "each skip after the first was journalled")
        self.assertEqual(posture_moves(fx), [])
        self.assertEqual(health_runs(fx), 0)

    def test_focused_at_a_later_head_with_the_same_reason_moves_the_skip_to_that_head(self) -> None:
        fx = self.skipped_and_held_open()
        said = json.loads(declaration())
        tip = declare(fx, json.dumps({**said, "since": "later"}) + "\n")
        last = self.once(fx)
        for _ in range(3):
            if (fx.tmp / "flow-log/FX-1.closed.json").exists():
                break
            last = self.once(fx)
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists(), last)
        self.assertEqual(closed_of(fx)["fullHealth"]["head"], tip)
        self.assertEqual(len(skips(fx)), 1)

    def test_lead_close_under_gate_after_a_skip_records_the_change_and_stops_saying_skipped(self) -> None:
        fx = self.skipped_and_held_open()
        declare(fx, declaration("gate", "The gate is back."))
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", "--without-compounding", "an early close, with work still open", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        self.assertNotIn("posture wasn't recorded", out)
        self.assertEqual(len(posture_moves(fx)), 1)
        self.assertNotIn("closeOut", plan_of(fx))
        self.assertNotIn("fullHealth", closed_of(fx))
        self.assertEqual(health_runs(fx), 0)

    def test_a_failed_result_then_a_skip_then_gate_at_the_same_head_holds_the_close_on_the_failure(self) -> None:
        fx = self.skipped_and_held_open(failed=True)
        tip = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        (fx.tmp / "health").write_text("fail")
        # The same head now reads as gate: its tree can't be listed.
        real = sh("sh", "-c", "command -v git").stdout.strip()
        stubs = fx.tmp / "stubs"
        stubs.mkdir()
        (stubs / "git").write_text(f'#!/bin/sh\nif [ "$1" = ls-tree ]; then exit 1; fi\nexec {real} "$@"\n')
        (stubs / "git").chmod(0o755)
        path = fx.env["PATH"]
        fx.env["PATH"] = f"{stubs}{os.pathsep}{path}"
        try:
            for _ in range(2):
                gated = self.once(fx)
                self.assertTrue(any(h.startswith(f"fullHealth failed at {tip[:10]}") for h in gated["closeHeldBy"]), gated)
            self.assertEqual(health_runs(fx), 0, "the failed head ran again with no rerun asked for")
            self.assertEqual(kinds(fx, "delivery.closed"), [])
            self.assertNotIn("closeOut", plan_of(fx))
            # The failed result reads as a gate word, so the skip journalled one change and gate the next.
            changed = posture_moves(fx)
            self.assertEqual([(d["data"]["from"], d["data"]["to"]) for d in changed],
                             [("gate", "focused"), ("focused", "gate")], changed)
            # Under gate the lead's rerun is the next pass's, and that pass runs it.
            (fx.tmp / "health").write_text("pass")
            code, out = fx.flow("lead-resolve", "full-health", "--why", "fixed", cwd=fx.main)
            self.assertEqual(code, 0, out)
            self.assertIn("on the supervisor's next pass", out)
            self.once(fx)
            self.assertEqual(health_runs(fx), 1)
        finally:
            fx.env["PATH"] = path

    def test_gate_at_the_same_head_starts_a_real_run_and_clears_the_skip(self) -> None:
        fx = self.skipped_and_held_open()
        # The tip can't be read once, so the same head resolves to gate with the code that says why.
        real = sh("sh", "-c", "command -v git").stdout.strip()
        stubs = fx.tmp / "stubs"
        stubs.mkdir()
        (stubs / "git").write_text(f'#!/bin/sh\nif [ "$1" = ls-tree ]; then exit 1; fi\nexec {real} "$@"\n')
        (stubs / "git").chmod(0o755)
        path = fx.env["PATH"]
        fx.env["PATH"] = f"{stubs}{os.pathsep}{path}"
        last = self.once(fx)
        fx.env["PATH"] = path
        self.assertEqual(health_runs(fx), 1, last)
        self.assertIn("posture_unreadable", last["closeOut"][0])
        self.assertEqual(len(posture_refusals(fx, "posture_unreadable")), 1)
        self.assert_closed_on_a_pass(fx)



@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class CloseStoppedPartwayTests(unittest.TestCase):
    """A close that stopped partway says so, by the record's two marks, and names what finishes it: each stop is made
    by the real commands, stopped where a kill would have stopped them, and then finished by the command named."""

    run_quietly = True
    setUpClass = classmethod(SupervisorTrackerTests.setUpClass.__func__)
    build_fixture = SupervisorTrackerTests.build_fixture
    fixture = SupervisorTrackerTests.fixture
    once = SupervisorTrackerTests.once
    closable = SupervisorTrackerTests.closable
    drawn = SupervisorTrackerTests.drawn

    def stopped_at(self, fx: Fixture, point: str, *command: str) -> str:
        """Run the real command, stopped at `point` as a kill there would stop it: a sitecustomize shim, first on the
        command's PYTHONPATH, watches run_delivery.py's own calls and exits at the named one. Nothing ships."""
        shim = fx.tmp / f"stop-{point.replace(' ', '-').replace('.', '-')}"
        shim.mkdir(exist_ok=True)
        (shim / "sitecustomize.py").write_text(STOP_SHIM.replace("POINT", repr(CLOSE_STOPS[point])))
        env = {**fx.env, "PYTHONPATH": os.pathsep.join(filter(None, [str(shim), fx.env.get("PYTHONPATH")]))}
        code, out = fx.flow(*(command or ("lead-run", "--once")), cwd=fx.main, env=env)
        self.assertEqual(code, 9, out)
        return out

    def marks(self, directory: Path) -> dict:
        return json.loads((directory / "state.json").read_text())["meta"].get("closing") or {}

    def closing_entry(self, fx: Fixture) -> int:
        return kinds(fx, "delivery.closed")[-1]["id"]

    def status(self, fx: Fixture) -> str:
        code, out = fx.flow("lead-brief", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return next(line for line in out.splitlines() if line.startswith("supervisor:"))

    def assert_partway(self, fx: Fixture, command: str) -> None:
        entry = self.closing_entry(fx)
        marks = self.marks(fx.tmp / "record")
        self.assertEqual(marks["started"]["entry"], entry, marks)
        self.assertNotEqual((marks.get("finished") or {}).get("entry"), entry, marks)
        said = self.status(fx)
        # The command named is the one after "finish it with", not one the line mentions anywhere else.
        named = re.search(r"stopped partway through the close; finish it with .*?(lead-run --resume|lead-close)(;|$)", said)
        self.assertIsNotNone(named, said)
        self.assertEqual(named.group(1), command, said)
        code, out = fx.flow("doctor", "--offline", "--delivery", "FX-1", cwd=fx.main)
        verdict = next(line for line in out.splitlines() if "stopped partway through the close" in line)
        self.assertTrue(verdict.startswith("wrong"), verdict)

    def assert_finished(self, fx: Fixture) -> Path:
        entry = self.closing_entry(fx)
        live = self.marks(fx.tmp / "record")
        self.assertEqual((live["started"]["entry"], live["finished"]["entry"]), (entry, entry), live)
        closed = closed_of(fx)
        self.assertEqual(closed["entry"], entry, closed)
        archive = Path(closed["archive"])
        kept = self.marks(archive / "record")
        self.assertEqual(kept["finished"]["entry"], entry, kept)
        self.assertTrue(self.status(fx).startswith("supervisor: stopped; the delivery is closed."))
        return archive

    def finish_with_resume(self, fx: Fixture) -> Path:
        """The command the record names, run: a resumed supervisor finishes the close with the tracker covered."""
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: (self.marks(fx.tmp / "record").get("finished") or {}).get("entry") == self.closing_entry(fx),
                 "the resumed supervisor to finish the close")
        wait_for(lambda: not read_lock_held(fx), "the supervisor to stop once the delivery closed")
        archive = self.assert_finished(fx)
        # A healthy tracker: nothing listed, and the archive holds the same closed.json.
        self.assertNotIn("tracker", closed_of(fx))
        self.assertEqual(json.loads((archive / "closed.json").read_text()), closed_of(fx))
        # The tracker has every close, each once.
        self.assertEqual(len([text for text in epic_comments(self.backend) if "Delivery closed" in text]),
                         len(kinds(fx, "delivery.closed")))
        return archive

    # The closable delivery, built once by the first case to ask and kept as a copy: (fixture, backend, copy).
    built: tuple | None = None

    def setUp(self) -> None:
        self.backend = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.built is not None:
            shutil.rmtree(cls.built[2].parent, ignore_errors=True)
            cls.built = None

    def closable_fixture(self) -> Fixture:
        """The closable delivery, each case's own. It is built once, by the real commands, and every case after the first
        gets that build put back in the same folder, so each path it holds, in its files, its config and its commits,
        is the one it was built with. A case's cleanup stops what it started and removes the folder before the next."""
        cls = type(self)
        if cls.built is None:
            fx, self.backend = self.fixture()
            self.closable(fx)
            kept = Path(tempfile.mkdtemp(prefix="closable-delivery-")) / "built"
            shutil.copytree(fx.tmp, kept, symlinks=True)
            cls.built = (copy.copy(fx), self.backend, kept)
            cls.built[0].env = dict(fx.env)
        else:
            original, self.backend, kept = cls.built
            shutil.rmtree(original.tmp, ignore_errors=True)
            shutil.copytree(kept, original.tmp, symlinks=True)
            watch_case(original.tmp)
            self.addCleanup(original.close)
            fx = copy.copy(original)
        # A case may change its fixture's environment; the next case starts from the one built.
        fx.env = dict(cls.built[0].env)
        return fx

    def test_a_supervisor_whose_tracker_refuses_the_close_finishes_it_in_one_pass(self) -> None:
        fx = self.closable_fixture()
        with self.backend.edit() as store:
            store["failures"].append({"op": "comment", "ticket": "FX-1", "status": 409, "times": 50})
        # The pass doesn't wait on the tracker: it closes, archives and reads finished.
        last = self.once(fx)
        self.assertFalse([line for line in last["closeOut"] if line.startswith("waiting for")], last)
        self.assert_finished(fx)
        self.assertIn(self.closing_entry(fx), closed_of(fx)["tracker"]["unposted"])

    def test_a_supervisor_stopped_in_the_archive_or_before_its_mark_reads_unfinished_and_a_resume_finishes_it(self) -> None:
        for point in ("archive", "closed.json"):
            with self.subTest(point=point):
                fx = self.closable_fixture()
                self.stopped_at(fx, point)
                self.assertEqual((fx.tmp / "flow-log/FX-1.closed.json").exists(), point == "closed.json")
                # A merged story's checkout still there holds a resumed supervisor only until its own cleanup, so the
                # record still names a resume.
                left = fx.main / "lanes/FX-2"
                left.mkdir(parents=True, exist_ok=True)
                self.assert_partway(fx, "lead-run --resume")
                left.rmdir()
                archive = self.finish_with_resume(fx)
                if point == "closed.json":
                    # The resume took the done-once return, and still wrote the mark in the kept archive.
                    self.assertEqual(len([path for path in archive.parent.glob("2*") if path.is_dir()]), 1,
                                     list(archive.parent.iterdir()))

    def test_a_supervisor_stopped_in_its_friction_step_reads_finished(self) -> None:
        fx = self.closable_fixture()
        self.stopped_at(fx, "friction")
        self.assert_finished(fx)

    def test_lead_close_stopped_before_its_mark_reads_unfinished_and_a_resume_finishes_it(self) -> None:
        for point in ("lead-close render", "lead-close archive"):
            with self.subTest(point=point):
                fx = self.closable_fixture()
                state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
                self.stopped_at(fx, point, "lead-close")
                self.assert_partway(fx, "lead-run --resume")
                self.finish_with_resume(fx)

    def test_lead_close_stopped_after_closed_json_reads_finished(self) -> None:
        fx = self.closable_fixture()
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        self.stopped_at(fx, "lead-close closed.json", "lead-close")
        self.assert_finished(fx)

    def test_a_close_stopped_partway_with_a_holding_need_names_lead_close_which_finishes_it(self) -> None:
        """A need that holds the close, and that no later pass clears on its own, holds a resumed supervisor for good:
        the close names lead-close, not a resume."""
        fx = self.closable_fixture()
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        self.stopped_at(fx, "lead-close render", "lead-close")
        self.assert_partway(fx, "lead-run --resume")
        state_tool(fx, "journal", "--kind", "blocker.recorded", "--text", "the API is down")
        self.assert_partway(fx, "lead-close")
        # A resumed supervisor holds on the blocker and writes no mark.
        self.once(fx)
        self.assertNotEqual((self.marks(fx.tmp / "record").get("finished") or {}).get("entry"), self.closing_entry(fx))
        code, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        self.assert_finished(fx)

    def test_a_close_held_only_by_a_running_full_health_still_names_a_resume(self) -> None:
        """A running fullHealth clears when it ends, on a pass of its own, so it alone doesn't name lead-close."""
        fx = self.closable_fixture()
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        self.stopped_at(fx, "lead-close render", "lead-close")
        lock = fx.tmp / "flow-log/FX-1.full-health.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            try:
                held.truncate(0)
                held.write(json.dumps({"pid": os.getpid(), "head": "0" * 40, "startedAt": "2026-01-01T00:00:00Z"}))
                held.flush()
                self.assert_partway(fx, "lead-run --resume")
            finally:
                fcntl.flock(held, fcntl.LOCK_UN)
        lock.unlink()
        self.finish_with_resume(fx)

    def test_an_early_close_stopped_in_lead_close_names_lead_close_which_finishes_it_and_reports_what_is_unposted(self) -> None:
        fx = self.closable_fixture()
        # A finish line the lead closed early without meeting.
        version = record(fx)["state"]["version"]
        state_tool(fx, "patch", "--writer", "lead", "--version", str(version), "--patch",
                   json.dumps({"finish": [{"id": "unmet", "text": "Something left unmet", "met": False}]}))
        with self.backend.edit() as store:
            store["failures"].append({"op": "comment", "ticket": "FX-1", "status": 409, "times": 50})
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        self.stopped_at(fx, "lead-close archive", "lead-close")
        self.assert_partway(fx, "lead-close")
        # A resumed supervisor holds on the unmet line and writes no mark.
        self.once(fx)
        self.assertNotIn("finished", self.marks(fx.tmp / "record"))
        code, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        archive = self.assert_finished(fx)
        closed = closed_of(fx)
        self.assertIn(self.closing_entry(fx), closed["tracker"]["unposted"])
        self.assertEqual(json.loads((archive / "closed.json").read_text()), closed)
        self.assertIn("left: the tracker hasn't had journal entries", out)
        self.assertIn(f"tracker-retry --archive {archive}", out)
        self.assertIn(f"tracker-retry --archive {archive}", (archive / "flow-log/FX-1.friction.md").read_text())

    def test_an_older_closed_json_without_an_entry_is_still_refused_and_still_returns_its_archive(self) -> None:
        fx = self.closable_fixture()
        self.once(fx)
        closed = closed_of(fx)
        older = {key: value for key, value in closed.items() if key != "entry"}
        (fx.tmp / "flow-log/FX-1.closed.json").write_text(json.dumps({**older, "by": "lead-close"}, indent=2) + "\n")
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the delivery is closed: lead-close closed it", out)
        (fx.tmp / "flow-log/FX-1.closed.json").write_text(json.dumps(older, indent=2) + "\n")
        self.once(fx)
        self.assertEqual(closed_of(fx)["archive"], closed["archive"])

    def test_lead_close_refuses_a_supervisor_until_a_later_close_is_journaled(self) -> None:
        fx = self.closable_fixture()
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        # New work alone doesn't undo lead-close's close: its entry is still the latest delivery.closed.
        state_tool(fx, "journal", "--kind", "lane.assigned", "--data", json.dumps({"title": "more work"}), "--lane", "lane-1")
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the delivery is closed: lead-close closed it", out)
        # A later close is a close closed.json doesn't speak for.
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class CloseMarkedOnEachPathTests(unittest.TestCase):
    """A clean close, a close journaled without marks, and a close reopened and closed again, each read by the record's two marks on each path."""

    run_quietly = True
    setUpClass = classmethod(CloseStoppedPartwayTests.setUpClass.__func__)
    assert_finished = CloseStoppedPartwayTests.assert_finished
    assert_partway = CloseStoppedPartwayTests.assert_partway
    closable = CloseStoppedPartwayTests.closable
    closable_fixture = CloseStoppedPartwayTests.closable_fixture
    closing_entry = CloseStoppedPartwayTests.closing_entry
    drawn = CloseStoppedPartwayTests.drawn
    finish_with_resume = CloseStoppedPartwayTests.finish_with_resume
    build_fixture = CloseStoppedPartwayTests.build_fixture
    fixture = CloseStoppedPartwayTests.fixture
    marks = CloseStoppedPartwayTests.marks
    once = CloseStoppedPartwayTests.once
    status = CloseStoppedPartwayTests.status
    stopped_at = CloseStoppedPartwayTests.stopped_at
    # Its own closable delivery, built once by the first case to ask: see `CloseStoppedPartwayTests.closable_fixture`.
    built: tuple | None = None
    setUp = CloseStoppedPartwayTests.setUp
    tearDownClass = classmethod(CloseStoppedPartwayTests.tearDownClass.__func__)

    def test_a_clean_close_and_a_clean_second_close_on_each_path(self) -> None:
        for path in ("supervisor", "lead-close"):
            with self.subTest(path=path):
                fx, self.backend = self.fixture()
                self.drawn(fx)
                self.closable(fx)
                for turn in (1, 2):
                    if turn == 2:
                        # Reopened by new work, then closed again: a new entry, a new archive, its own marks.
                        state_tool(fx, "journal", "--kind", "lane.assigned", "--data", json.dumps({"title": "more work"}), "--lane", "lane-1")
                        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
                        # Reopened, the delivery needs a new decision before it closes again.
                        decided(fx, "the reopened work taught nothing new")
                    if path == "supervisor":
                        self.once(fx)
                    else:
                        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
                        code, out = fx.flow("lead-close", cwd=fx.main)
                        self.assertIn(code, (0, 1), out)
                    self.assertEqual(len(kinds(fx, "delivery.closed")), turn)
                    archive = self.assert_finished(fx)
                    # The archived copy's own line map, as the close re-rendered it, reads the close finished: what the
                    # page draws from, and so no "stopped partway" box.
                    entry = self.closing_entry(fx)
                    for folder in (archive / "record", fx.tmp / "record"):
                        page = (folder / "line-map.html").read_text(encoding="utf-8")
                        embedded = re.search(r'<script type="application/json" id="delivery-state">(.*?)</script>', page, re.S)
                        drawn = json.loads(embedded.group(1).replace("\\u003c", "<"))
                        self.assertEqual(drawn["state"]["meta"]["closing"]["finished"]["entry"], entry, folder)

    def strip_marks(self, fx: Fixture) -> None:
        """As a delivery.closed a tool that wrote no marks journaled leaves the record."""
        state = fx.tmp / "record"
        written = json.loads((state / "state.json").read_text())
        written["meta"].pop("closing", None)
        (state / "state.json").write_text(json.dumps(written, indent=2) + "\n")

    def test_a_close_journaled_without_marks_still_closes_on_each_path_unmarked(self) -> None:
        for path in ("supervisor", "lead-close"):
            with self.subTest(path=path):
                fx = self.closable_fixture()
                state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
                self.strip_marks(fx)
                if path == "supervisor":
                    last = self.once(fx)
                    self.assertFalse(any("failed" in line for line in last.get("closeOut", [])), last)
                    # A close-out that raised is recorded under the pass's close, and never reaches its friction note.
                    self.assertFalse(str(last.get("close", "")).startswith("failed"), last)
                    self.assertIn("friction", closed_of(fx), last)
                else:
                    code, out = fx.flow("lead-close", cwd=fx.main)
                    self.assertIn(code, (0, 1), out)
                closed = closed_of(fx)
                self.assertEqual(closed["entry"], self.closing_entry(fx))
                self.assertNotIn("closing", json.loads((fx.tmp / "record/state.json").read_text())["meta"])
                self.assertTrue(self.status(fx).startswith("supervisor: stopped; the delivery is closed."))

    def test_a_live_supervisor_whose_tracker_refuses_the_close_finishes_it_and_stops(self) -> None:
        fx = self.closable_fixture()
        # The tracker refuses the close's own update, transiently, for good: the close is journaled, archived and
        # finished all the same, and the supervisor stops.
        with self.backend.edit() as store:
            store["failures"].append({"op": "comment", "ticket": None, "status": 503, "times": -1,
                                      "contains": "(delivery.closed)"})
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: (self.marks(fx.tmp / "record").get("finished") or {}).get("entry") is not None,
                 "the supervisor to finish the close")
        wait_for(lambda: not read_lock_held(fx), "the supervisor to stop once the delivery closed")
        self.assert_finished(fx)
        self.assertNotIn("stopped partway", self.status(fx))
        self.assertIn(self.closing_entry(fx), closed_of(fx)["tracker"]["unposted"])
        self.assertIn("503", closed_of(fx)["tracker"]["error"])
        # Each pass showed the publisher's lag, if it saw one, as holding nothing.
        lag = [item for each in passes(fx) for item in each.get("needsYou", []) if item["source"] == "tracker publisher"]
        self.assertEqual({item["holding"] for item in lag} - {False}, set(), lag)
        # Only the close's own update was refused: every other entry's reached the tracker.
        texts = [c["text"] for issue in self.backend.read()["issues"].values() for c in issue["comments"]]
        self.assertTrue(texts)
        self.assertFalse([text for text in texts if "(delivery.closed)" in text])
        self.assertTrue([text for text in texts if "(candidate.merged)" in text])

    def test_a_record_without_marks_reads_as_it_did(self) -> None:
        fx = self.closable_fixture()
        self.once(fx)
        state = fx.tmp / "record"
        written = json.loads((state / "state.json").read_text())
        written["meta"].pop("closing")
        (state / "state.json").write_text(json.dumps(written, indent=2) + "\n")
        self.assertTrue(self.status(fx).startswith("supervisor: stopped; the delivery is closed."))

    def test_a_delivery_closed_reopened_closed_again_and_stopped_is_judged_on_its_last_close(self) -> None:
        for kind in ("lane.assigned", "candidate.handed", "check.started"):
            with self.subTest(reopened_by=kind):
                fx = self.closable_fixture()
                self.once(fx)
                first, archive = self.closing_entry(fx), closed_of(fx)["archive"]
                state_tool(fx, "journal", "--kind", kind, "--lane", "lane-1", "--data", json.dumps(REOPENING[kind]),
                           *(["--subject", "FX-2"] if kind != "lane.assigned" else []))
                state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
                # Reopened, the delivery needs a new decision before it closes again.
                decided(fx, "the reopened work taught nothing new")
                self.stopped_at(fx, "archive")
                self.assertGreater(self.closing_entry(fx), first)
                self.assert_partway(fx, "lead-run --resume")
                self.assertNotEqual(self.finish_with_resume(fx), Path(archive))


# Where a row stops a close: (event, run_delivery.py function, the function that called it or None, which time).
CLOSE_STOPS = {
    "after the skip": ("call", "followups_step", None, 1),
    "archive": ("return", "archive_delivery", "archive_step", 1),
    "closed.json": ("return", "archive_step", None, 1),
    "friction": ("call", "archived_stub", None, 1),
    "lead-close render": ("call", "render", "lead_close", 1),
    "lead-close archive": ("return", "archive_delivery", "lead_close", 1),
    "lead-close closed.json": ("call", "render", "lead_close", 2),
}
STOP_SHIM = """
import os, sys
_EVENT, _NAME, _CALLER, _TIME = POINT
_seen = [0]
def _profile(frame, event, arg):
    if event != _EVENT or frame.f_code.co_name != _NAME:
        return
    if frame.f_globals.get("__name__") != "__main__" or not str(frame.f_globals.get("__file__", "")).endswith("run_delivery.py"):
        return
    if _CALLER is not None and (frame.f_back is None or frame.f_back.f_code.co_name != _CALLER):
        return
    _seen[0] += 1
    if _seen[0] == _TIME:
        sys.stdout.flush()
        os._exit(9)
sys.setprofile(_profile)
"""


def read_lock_held(fx: Fixture) -> bool:
    lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
    if not lock.exists():
        return False
    try:
        return alive(json.loads(lock.read_text() or "{}").get("pid") or 0)
    except ValueError:
        return False

class SupervisorPostMergeTests(unittest.TestCase):
    """The post-merge tier: under `gate`, the binding's fullHealth runs after each merge, not only at close-out."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    merged = SupervisorPassTests.merged
    once = SupervisorPassTests.once

    def fixture(self, *args, **settings) -> Fixture:
        """Built once for each set of settings and put back for each case: see `kept_fixture`."""
        return kept_fixture(self, self.build_fixture, *args, **settings)

    def build_fixture(self, **binding) -> Fixture:
        """The supervised delivery with no finish lines, so what holds the close is what each case leaves open."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        d = json.loads(path.read_text())
        d["finish"] = []
        path.write_text(json.dumps(d, indent=2))
        if binding:
            bound = fx.main / ".agents/orchestration.json"
            bound.write_text(json.dumps({**json.loads(bound.read_text()), **binding}, indent=2))
        commit(fx.main, "FX-1: no finish lines")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx

    def merged_fixture(self, **binding) -> Fixture:
        """The delivery with FX-2 merged, built once for each binding and put back for each case: see `kept_fixture`.
        The queue never runs fullHealth, so a case may set its verdict after the merge as well as before it."""
        return kept_fixture(self, self.build_merged, **binding)

    def build_merged(self, **binding) -> Fixture:
        fx = self.build_fixture(**binding)
        self.merged(fx, "FX-2", "lane-1")
        return fx

    def done(self, fx: Fixture, *lanes: str) -> None:
        """Every lane done once the work is: the lead then records the compound-learning decision too."""
        for lane in lanes:
            state_tool(fx, "focus", "--lane", lane, "--text", "done", "--state", "done")
        decided(fx)

    def base_events(self, fx: Fixture) -> list[dict]:
        return [e for e in record(fx)["journal"] if e["kind"] in ("base.verified", "base.broken", "base.repaired",
                                                                   "base.flaky", "base.unverified")]

    def serve_until_idle(self, fx: Fixture) -> None:
        """The merge queue's serve, until nothing more can be taken: what a held queue takes, and what it leaves."""
        sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/merge_queue.py", "--repo", fx.main,
           "--state", fx.tmp / "record", "--remote", "origin", "--base", "feature/FX-1", "serve", "--until-idle",
           "--poll", "0.1", cwd=fx.main, env=fx.env, check=False)

    def stage(self, fx: Fixture, key: str) -> str:
        return next(q for q in record(fx)["state"]["queue"] if q["subject"] == key)["stage"]

    def queued(self, fx: Fixture, key: str, lane: str) -> None:
        hand_off(fx, key, lane)
        code, out = fx.flow("lead-accept", key, cwd=fx.main)
        self.assertEqual(code, 0, out)

    def results(self, fx: Fixture) -> list[dict]:
        log = fx.tmp / "flow-log/FX-1.full-health.jsonl"
        return [e for e in map(json.loads, log.read_text().splitlines()) if e.get("result")] if log.exists() else []

    def base_tip(self, fx: Fixture) -> str:
        return sh("git", "ls-remote", "origin", "refs/heads/feature/FX-1", cwd=fx.main).stdout.split()[0]

    def test_integration_setup_runs_the_full_suite_and_closes_from_its_own_record(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        m = fx.main
        old = supervised(fx)
        tracked(fx, FileBackend)
        previous = json.loads(old.read_text())
        old.unlink()
        (old.parent / "FX-9.json").write_text(json.dumps({**previous, "delivery": "FX-9", "baseBranch": "main", "stories": {}}))
        binding = m / ".agents/orchestration.json"
        standing = json.loads(binding.read_text())
        standing["base"]["ref"] = "main"
        standing["state"]["publishers"] = []
        standing["bases"] = ["integrate/*"]
        standing["fullHealth"] = [sys.executable, "-B", "scripts/run-tests.py", "--workers", "4"]
        binding.write_text(json.dumps(standing, indent=2))
        script = m / "scripts/run-tests.py"
        script.parent.mkdir()
        script.write_text(
            'import json, pathlib, subprocess, sys\n'
            'assert sys.argv[1:] == ["--workers", "4"]\n'
            'binding = json.loads(pathlib.Path(".agents/orchestration.json").read_text())\n'
            'assert binding["base"]["ref"] == "integrate/fixture"\n'
            'delivery = json.loads(pathlib.Path(".agents/deliveries/FX-1.json").read_text())\n'
            'assert delivery["baseBranch"] == binding["base"]["ref"]\n'
            'assert delivery["integrationTarget"] == "main"\n'
            'assert pathlib.Path("src/one.txt").read_text() == "one\\n"\n'
        )
        commit(m, "Prepare the standing binding and the full suite")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=m)
        sh("git", "checkout", "-q", "main", cwd=m)
        sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=m)

        def flow(*args, cwd=m):
            code, out = fx.flow(*args, cwd=cwd)
            self.assertEqual(code, 0, out)
            return out

        setup = ("lead-setup", "FX-1", "--plan", "docs/plan.md", "--integration", "integrate/fixture",
                 "--base-chosen-by", "operator", "--pattern", PATTERN, "--authority", "push,draftPullRequests,readyPullRequests",
                 "--granted-by", "operator")
        rejected = list(setup)
        rejected[5] = "unserved/fixture"
        code, out = fx.flow(*rejected, cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("match a served base", out)
        self.assertFalse((m / "lanes/FX-1").exists())
        drafted = flow(*setup)
        self.assertIn("--delivery FX-1 lead-init", drafted)
        self.assertIn("--delivery FX-1 lead-brief", drafted)
        lead = (m / "lanes/FX-1").resolve()
        self.assertEqual(json.loads(binding.read_text()), standing)
        self.assertEqual(sh("git", "branch", "--show-current", cwd=m).stdout.strip(), "main")
        initial = lead / ".agents/deliveries/FX-1.json"
        d = json.loads(initial.read_text())
        self.assertEqual((d["baseBranch"], d["integrationTarget"]), ("integrate/fixture", "main"))
        expected = {**standing, "base": {**standing["base"], "ref": "integrate/fixture"},
                    "state": {**standing["state"], "publishers": [{"id": "tracker", "argv": [
                        "python3", "-B", ".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py",
                        "--state-dir", "{stateDirectory}"], "timeoutSeconds": 600}]}}
        self.assertEqual(json.loads((lead / ".agents/orchestration.json").read_text()), expected)
        self.assertIn("resume", flow(*setup).lower())
        lead_binding = lead / ".agents/orchestration.json"
        drafted_binding = lead_binding.read_bytes()
        foreign = json.dumps({**standing, "base": {"remote": "origin", "ref": "integrate/foreign"}})
        lead_binding.write_text(foreign)
        code, out = fx.flow(*setup, cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("does not hold the integration setup", out)
        self.assertEqual(lead_binding.read_text(), foreign)
        kept = initial.read_bytes()
        initial.write_text(json.dumps({**d, "integrationTarget": "other"}))
        lead_binding.write_bytes(drafted_binding)
        code, out = fx.flow(*setup, cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("does not hold the integration setup", out)
        self.assertEqual(json.loads(initial.read_text())["integrationTarget"], "other")
        self.assertEqual(lead_binding.read_bytes(), drafted_binding)
        initial.write_bytes(kept)
        sh("git", "restore", "--", ".agents/orchestration.json", cwd=lead)
        restored = lead_binding.read_bytes()
        # Stop a real setup at the move of its staged binding: a child interpreter imports the tool, wraps os.replace
        # to record where the binding was staged and end the process there, and runs the command's entry point.
        seen = fx.tmp / "staged-binding.txt"
        interrupt = (
            "import os, sys\n"
            "tool, seen, *argv = sys.argv[1:]\n"
            "sys.path.insert(0, os.path.dirname(tool))\n"
            "import run_delivery\n"
            "replace = os.replace\n"
            "def stop(src, dst, *args, **kwargs):\n"
            "    if os.fspath(dst).endswith(os.path.join('.agents', 'orchestration.json')):\n"
            "        with open(seen, 'w') as out:\n"
            "            out.write(os.path.abspath(os.fspath(src)))\n"
            "        os._exit(75)\n"
            "    return replace(src, dst, *args, **kwargs)\n"
            "os.replace = stop\n"
            "run_delivery.main(argv)\n"
        )
        stopped = subprocess.run([sys.executable, "-B", "-c", interrupt, str(fx.tool), str(seen), *setup], cwd=m,
                                 env=fx.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        self.assertEqual(stopped.returncode, 75, stopped.stdout)
        staged = Path(seen.read_text()).resolve()
        git_dir = Path(sh("git", "rev-parse", "--absolute-git-dir", cwd=lead).stdout.strip()).resolve()
        self.assertTrue(staged.parent.is_relative_to(git_dir), (staged, git_dir))
        self.assertFalse(staged.parent.is_relative_to(lead), (staged, lead))
        self.assertTrue(staged.is_file(), staged)
        self.assertEqual(lead_binding.read_bytes(), restored)
        self.assertEqual(sh("git", "ls-files", "--others", "--exclude-standard", cwd=lead).stdout.splitlines(),
                         [".agents/deliveries/FX-1.json"])
        (m / "main-advanced.txt").write_text("independent main work\n")
        commit(m, "Advance the standing branch after setup starts")
        self.assertIn("resume", flow(*setup).lower())
        self.assertEqual(lead_binding.read_bytes(), drafted_binding)
        self.assertEqual(initial.read_bytes(), kept)
        self.assertEqual(sh("git", "ls-files", "--others", "--exclude-standard", cwd=lead).stdout.splitlines(),
                         [".agents/deliveries/FX-1.json"])

        d["stories"] = {"FX-2": {**d["stories"]["FX-2"], "lane": "lane-1", "inApp": "none"}}
        d["lanes"] = {"lane-1": {"owns": ["src/one.txt"]}}
        initial.write_text(json.dumps(d, indent=2))
        commit(lead, "Configure the approved fixture story")
        # The first integration commit holds the binding and the delivery file, and nothing setup staged.
        self.assertEqual(sh("git", "rev-list", "--count", "origin/main..HEAD", cwd=lead).stdout.strip(), "1")
        self.assertEqual(sh("git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD", cwd=lead)
                         .stdout.splitlines(), [".agents/deliveries/FX-1.json", ".agents/orchestration.json"])
        tree = sh("git", "ls-tree", "-r", "--name-only", "HEAD", cwd=lead).stdout.splitlines()
        leftovers = [path for path in tree if "integration-setup-" in path
                     or (Path(path).name == staged.name and path != ".agents/orchestration.json")]
        self.assertEqual(leftovers, [])
        sh("git", "push", "-q", "-u", "origin", "integrate/fixture", cwd=lead)
        tip = sh("git", "rev-parse", "HEAD", cwd=lead).stdout.strip()
        sh("git", "worktree", "remove", lead, cwd=m)
        self.assertIn("resume", flow(*setup).lower())
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=lead).stdout.strip(), tip)
        sh("git", "worktree", "remove", lead, cwd=m)
        sh("git", "branch", "-d", "integrate/fixture", cwd=m)
        self.assertIn("resume", flow(*setup).lower())
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=lead).stdout.strip(), tip)
        flow("--delivery", "FX-1", "lead-init", cwd=lead)
        flow("--delivery", "FX-1", "lead-brief", cwd=lead)
        brief = " ".join((lead / d["laneBrief"]).read_text().split())
        directory = lead / ".orchestration/state"
        self.assertIn(f"`{directory}`", brief)
        self.assertIn(f"from the lead checkout `{lead}`", brief)
        flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "Lane 1", cwd=lead)
        flow("lane-start", "FX-2", "--base", "integrate/fixture", cwd=lead)
        lane = m / "lanes/FX-2"
        (lane / "src/one.txt").write_text("one\n")
        commit(lane, "FX-2: one")
        review = lane / ".orchestration/review/FX-2"
        review.mkdir(parents=True)
        (review / "context.md").write_text("- fixture evidence\n")
        flow("gate", "FX-2", cwd=lane)
        flow("review-prepare", "FX-2", "--round", 1, cwd=lane)
        write_results(review, 1, "FX-2", fx.lenses(lane))
        flow("review-reduce", "FX-2", "--round", 1, cwd=lane)
        flow("push", "FX-2", cwd=lane)
        body = fx.tmp / "body.md"
        body.write_text("Fixture change\n")
        url = flow("open-pr", "FX-2", "--title", "FX-2: one", "--body-file", body, cwd=lane).strip()
        flow("handoff", "FX-2", "--pr", url, cwd=lane)
        flow("lead-accept", "FX-2", cwd=lead)
        sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/merge_queue.py", "--repo", lead,
           "--state", directory, "--remote", "origin", "--base", "integrate/fixture", "run", "FX-2", cwd=lead,
           env=fx.env)
        nothing_was_hard(directory.parent / "flow-log")
        flow("lead-compound", "--not-required", "--why", "the fixture taught nothing new", cwd=lead)
        flow("lead-run", "--once", cwd=lead)
        closed = json.loads((directory.parent / "flow-log/FX-1.closed.json").read_text())
        archive = Path(closed["archive"])
        self.assertTrue((archive / "state/state.json").is_file())
        journal = [json.loads(line) for line in (archive / "state/journal.jsonl").read_text().splitlines()]
        self.assertTrue(any(e["kind"] == "delivery.closed" for e in journal))
        archived = json.loads((archive / "FX-1.json").read_text())
        self.assertEqual((archived["baseBranch"], archived["integrationTarget"]), ("integrate/fixture", "main"))
        self.assertTrue(any(e["kind"] == "base.verified" for e in journal))
        merged = sh("git", "ls-remote", "origin", "refs/heads/integrate/fixture", cwd=m).stdout.split()[0]
        results = [json.loads(line) for line in (archive / "flow-log/FX-1.full-health.jsonl").read_text().splitlines()]
        self.assertTrue(any(e.get("head") == merged and e.get("result") == "passed" for e in results), results)
        self.assertEqual(json.loads(binding.read_text()), standing)

    def test_a_failure_only_of_known_flakes_is_flaky_with_no_rerun_until_a_merge_touches_the_test(self) -> None:
        selection = {"lead": False, "catalogue": [{"id": "tests.fx", "argv": [sys.executable, "-c", "pass"], "cwd": ".",
                                                  "reasons": ["the fixture's tests"], "prerequisites": []}]}
        fx = self.fixture(fullHealthRerun=FLAKY_RERUN, selection=selection)
        flaky = "tests.fx.T.test_flaky"
        # The test's module lands, a merge follows, and a run passes at its head: the changes after that head are what
        # a known flake is read against.
        (fx.tmp / "health").write_text("pass")
        declare(fx, "the fixture's tests\n", path="tests/fx.py")
        self.merged(fx, "FX-2", "lane-1")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified"])
        code, out = fx.flow("lead-flake", "--check", "tests.fx", "--ref", "FLAKE-9", "--test", r"tests\.fx\.T\.test_flaky",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        (fx.tmp / "health").write_text("flaky")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified", "base.flaky"])
        facts = kinds(fx, "base.flaky")[0]["data"]
        self.assertEqual({key: facts[key] for key in ("source", "head", "failing", "flakes")},
                         {"source": "fullHealth", "head": self.base_tip(fx), "failing": [flaky], "flakes": ["FLAKE-9"]})
        self.assertEqual((self.results(fx)[-1]["result"], self.results(fx)[-1]["flakes"]),
                         ("flaky", [{"id": flaky, "ref": "FLAKE-9"}]))
        # Nothing re-ran it.
        self.assertFalse((fx.tmp / "reruns.jsonl").exists())
        [item] = [item for item in last["needsYou"] if item.get("kind") == "healthFlaky"]
        self.assertIn(f"only on known flakes, so the base isn't broken: {flaky} (FLAKE-9)", item["text"])
        self.assertFalse(item["holding"], item)
        # A head whose merges since the last pass touch the test's module: the failure is no known flake, so the
        # rerun decides, as it always has.
        declare(fx, "the fixture's tests, changed\n", path="tests/fx.py")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified", "base.flaky", "base.flaky"])
        self.assertNotIn("flakes", kinds(fx, "base.flaky")[-1]["data"])
        self.assertEqual(len((fx.tmp / "reruns.jsonl").read_text().splitlines()), 1)

    def test_a_deferred_run_is_unverified_runs_again_at_its_head_and_only_a_pass_repairs(self) -> None:
        fx = self.fixture()
        # The runner defers with exit 75 after FX-2's merge: no verdict, so nothing breaks and the queue keeps merging.
        (fx.tmp / "health").write_text("defer")
        self.merged(fx, "FX-2", "lane-1")
        head = self.base_tip(fx)
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.unverified"])
        [unverified] = kinds(fx, "base.unverified")
        self.assertEqual({key: unverified["data"][key] for key in ("source", "head", "after", "detail")},
                         {"source": "fullHealth", "head": head, "after": "FX-2",
                          "detail": "deferred: a slot waited on behind lane-9's suite"})
        self.assertEqual(self.results(fx)[-1]["result"], "unverified")
        self.assertTrue(last["fullHealth"].startswith(f"fullHealth not yet verified at {head[:10]}: its runner deferred "
                                                      "it (exit 75): deferred: a slot waited on"), last)
        self.queued(fx, "FX-3", "lane-2")
        self.serve_until_idle(fx)
        self.assertEqual(self.stage(fx, "FX-3"), "merged")
        # A failure at FX-3's head breaks the base, as it always has.
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        [broken] = kinds(fx, "base.broken")
        # A repair lands at a new head, where the runner defers: that repairs nothing.
        (fx.tmp / "health").write_text("defer")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        head, runs = self.base_tip(fx), health_runs(fx)
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.unverified", "base.broken", "base.unverified"])
        # The next pass at the same head runs it again, and a second deferral there goes only to the log.
        self.once(fx)
        self.assertEqual(health_runs(fx), runs + 2)
        self.assertEqual([e["result"] for e in self.results(fx) if e["head"] == head], ["unverified", "unverified"])
        self.assertEqual(len(kinds(fx, "base.unverified")), 2)
        # A pass at that head is the first verdict since the failure: it repairs the break.
        (fx.tmp / "health").write_text("pass")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.unverified", "base.broken", "base.unverified", "base.repaired"])
        self.assertEqual(kinds(fx, "base.repaired")[0].get("answers"), [broken["id"]])

    def test_a_close_out_run_of_its_own_that_is_flaky_holds_nothing(self) -> None:
        fx = self.fixture(fullHealthRerun=FLAKY_RERUN)
        (fx.tmp / "health").write_text("flaky")
        (fx.tmp / "flow-log").mkdir(parents=True, exist_ok=True)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-2", "FX-3"],
                                      "by": "lead", "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.flaky"])
        self.assertTrue(last["closeOut"][0].startswith("fullHealth flaky at"), last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)

    def test_a_merge_runs_full_health_with_the_close_still_held_and_once_at_its_head(self) -> None:
        fx = self.merged_fixture()
        for _ in range(3):
            self.assertTrue(self.once(fx)["closeHeldBy"])
        self.assertEqual(health_runs(fx), 1, "fullHealth didn't run after the merge, or ran again at its head")
        head = self.base_tip(fx)
        [result] = self.results(fx)
        self.assertEqual((result["head"], result["result"], result["merge"]["subject"]), (head, "passed", "FX-2"))
        self.assertEqual(passes(fx)[-1]["fullHealth"], f"fullHealth passed at {head[:10]}", passes(fx)[-1])

    def serving_waits(self, fx: Fixture) -> bool:
        """Whether serve waits for base.repaired, as the installed queue reads the journal."""
        said = sh(sys.executable, "-B", "-c", "import sys, pathlib; sys.path.insert(0, sys.argv[1]); import delivery_state; "
                  "print(delivery_state.base_awaits_repair(delivery_state.read_journal(pathlib.Path(sys.argv[2]))))",
                  fx.release / "skills/orchestrate-work/scripts", fx.tmp / "record").stdout.strip()
        return said == "True"

    def test_a_lane_that_says_done_during_the_pass_is_cleaned_up_before_the_close(self) -> None:
        fx = self.fixture()
        (fx.tmp / "flow-log").mkdir(parents=True, exist_ok=True)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        # The lane is still at work after its hand-off, so the pass's first cleanup leaves its checkout.
        wt = hand_off(fx, "FX-2", "lane-1")
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "fixing the docs", "--state", "working")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, "FX-2")
        decided(fx)
        (fx.tmp / "health").write_text("lane-done")
        fx.env.update(FX_STATE_TOOL=str(fx.release / "skills/orchestrate-work/scripts/delivery_state.py"),
                      FX_RECORD=str(fx.tmp / "record"))
        last = self.once(fx)
        self.assertIn("FX-2: waits for lane-1 to move off it", last["cleanup"])
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        self.assertTrue((fx.tmp / "flow-log/FX-1.closed.json").exists())
        self.assertFalse(wt.exists(), "the delivery closed with the lane's checkout left behind")
        cleaned = [e for e in kinds(fx, "cleanup.done") if e.get("subject") == "FX-2"]
        self.assertEqual(len(cleaned), 1)
        self.assertLess(cleaned[0]["id"], kinds(fx, "delivery.closed")[0]["id"])

    def test_its_own_timeout_bounds_it_and_not_the_queue_s_checks(self) -> None:
        fx = self.fixture(fullHealthTimeoutSeconds=1)
        # The queue's check takes longer than fullHealth may, and still passes under checkTimeoutSeconds.
        fx.env["FX_CHECK_SECONDS"] = "2"
        self.merged(fx, "FX-2", "lane-1")
        (fx.tmp / "health").write_text("slow")
        started = time.monotonic()
        self.once(fx)
        self.assertLess(time.monotonic() - started, 25, "fullHealth wasn't stopped at its own timeout")
        [result] = self.results(fx)
        self.assertEqual(result["result"], "failed")
        self.assertIn("took longer than 1s", result["output"])
        self.assertEqual(self.base_events(fx)[-1]["kind"], "base.broken")
        binding = {"checkTimeoutSeconds": 600, "checkTimeoutCeiling": 1200, "fullHealth": ["true"]}
        timeout = lambda **more: fx.call("full_health_timeout", {**binding, **more}, cwd=fx.main)
        self.assertEqual((timeout(), timeout(fullHealthTimeoutSeconds=60), timeout(fullHealthTimeoutSeconds=5400)),
                         (600, 60, 5400))

    def test_a_delivery_that_merged_nothing_runs_it_once_at_close_out(self) -> None:
        fx = self.fixture()
        (fx.tmp / "flow-log").mkdir(parents=True, exist_ok=True)
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-2", "FX-3"],
                                      "by": "lead", "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        last = self.once(fx)
        self.assertEqual(last["fullHealth"], "fullHealth: nothing merged yet", last)
        self.assertEqual(health_runs(fx), 1)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)
        [event] = self.base_events(fx)
        # With nothing merged, the run follows no merge: its facts name none, and it has no subject.
        assert_facts(self, event, "base.verified", {"source": "fullHealth", "head": self.results(fx)[-1]["head"]})
        self.assertIsNone(event.get("subject"), event)
        self.once(fx)
        self.assertEqual(health_runs(fx), 1)

    def test_nothing_runs_after_a_merge_under_focused(self) -> None:
        fx = self.fixture()
        declare(fx, declaration())
        self.merged(fx, "FX-2", "lane-1")
        last = self.once(fx)
        self.assertEqual(last["fullHealth"], "fullHealth: not run after merges under the focused posture", last)
        self.assertEqual(health_runs(fx), 0)
        self.assertEqual(self.base_events(fx), [])

    def test_a_break_yields_the_close_under_focused_stays_listed_and_holds_again_under_gate(self) -> None:
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        declare(fx, declaration())
        last = self.once(fx)
        [item] = [item for item in last["needsYou"] if "(base.broken)" in item["source"]]
        self.assertFalse(item["holding"], item)
        for words in ("focused posture on origin/feature/FX-1", FOCUSED_REASON[:40], "serve still waits for base.repaired"):
            self.assertIn(words, item["text"])
        self.assertFalse([h for h in last["closeHeldBy"] if "broken" in h or "fullHealth" in h], last["closeHeldBy"])
        self.assertTrue(self.serving_waits(fx), "serve stopped waiting under focused")
        self.assertEqual(health_runs(fx), 1)
        # Back to gate with the break unrepaired: it holds again, and the run at the new head decides.
        declare(fx, declaration("gate", "The gate is back."))
        last = self.once(fx)
        self.assertEqual(health_runs(fx), 2)
        [item] = [item for item in last["needsYou"] if "(base.broken)" in item["source"]]
        self.assertTrue(item["holding"], item)
        self.assertTrue(any(h.startswith("The delivery base is broken: The full run failed at ") for h in last["closeHeldBy"]))
        (fx.tmp / "health").write_text("pass")
        code, out = fx.flow("lead-resolve", "full-health", "--why", "fixed", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.once(fx)
        self.assertEqual(self.base_events(fx)[-1]["kind"], "base.repaired")
        self.assertFalse(self.serving_waits(fx))


class SupervisorFlakyBaseTests(unittest.TestCase):
    """The post-merge tier: a fullHealth failure that passes alone is flaky, holds nothing, and repairs nothing."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPostMergeTests.setUpClass.__func__)
    base_events = SupervisorPostMergeTests.base_events
    base_tip = SupervisorPostMergeTests.base_tip
    build_fixture = SupervisorPostMergeTests.build_fixture
    build_merged = SupervisorPostMergeTests.build_merged
    done = SupervisorPostMergeTests.done
    merged = SupervisorPostMergeTests.merged
    merged_fixture = SupervisorPostMergeTests.merged_fixture
    once = SupervisorPostMergeTests.once
    queued = SupervisorPostMergeTests.queued
    results = SupervisorPostMergeTests.results
    serve_until_idle = SupervisorPostMergeTests.serve_until_idle
    stage = SupervisorPostMergeTests.stage

    def test_a_failure_that_passes_alone_is_flaky_holds_nothing_and_the_next_pass_verifies(self) -> None:
        fx = self.merged_fixture(fullHealthRerun=FLAKY_RERUN)
        (fx.tmp / "health").write_text("flaky")
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.flaky"])
        head = self.base_tip(fx)
        assert_facts(self, kinds(fx, "base.flaky")[0], "base.flaky", {
            "source": "fullHealth", "head": head, "after": "FX-2", "failing": ["tests.fx.T.test_flaky"]})
        self.assertEqual((self.results(fx)[-1]["result"], self.results(fx)[-1]["tests"]), ("flaky", ["tests.fx.T.test_flaky"]))
        # Rerun once, alone, in the checkout the failed run used: not the lead's, and gone with the run.
        [rerun] = [json.loads(line) for line in (fx.tmp / "reruns.jsonl").read_text().splitlines()]
        self.assertEqual(rerun["tests"], ["tests.fx.T.test_flaky"])
        self.assertNotEqual(Path(rerun["cwd"]).resolve(), fx.main.resolve())
        self.assertTrue(rerun["cwd"].endswith("/base") and not Path(rerun["cwd"]).exists(), rerun)
        # "Needs you" names the flaky test, holding nothing, and serve takes the next candidate.
        [flaky] = [item for item in last["needsYou"] if "passed alone" in item["text"]]
        self.assertFalse(flaky["holding"], flaky)
        self.assertIn("tests.fx.T.test_flaky", flaky["text"])
        (fx.tmp / "health").write_text("pass")
        self.queued(fx, "FX-3", "lane-2")
        self.serve_until_idle(fx)
        self.assertEqual(self.stage(fx, "FX-3"), "merged")
        # The pass after it verifies the base: there is no break for it to repair. A lane at work keeps it from closing.
        state_tool(fx, "focus", "--lane", "lane-2", "--text", "still at work", "--state", "working")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.flaky", "base.verified"])
        assert_facts(self, self.base_events(fx)[-1], "base.verified",
                     {"source": "fullHealth", "head": self.base_tip(fx), "after": "FX-3"})
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        # A flaky head with no break standing holds nothing at the close: the close-out reads its result and closes.
        (fx.tmp / "health").write_text("flaky")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        self.done(fx, "lane-1", "lane-2")
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.flaky", "base.verified", "base.flaky"])
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(last["closeOut"][0], f"fullHealth flaky at {self.base_tip(fx)[:10]}", last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, last)

    def test_a_flaky_run_repairs_no_standing_break_and_lead_resolve_names_what_stands_at_a_moved_head(self) -> None:
        fx = self.merged_fixture(fullHealthRerun=FLAKY_RERUN)
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        [broken] = kinds(fx, "base.broken")
        resolve = lambda: fx.flow("lead-resolve", "full-health", "--why", "flaky", cwd=fx.main)
        # Head B, past the failed head A, with no run there yet: a run is due, and the break still stands.
        (fx.tmp / "health").write_text("flaky")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        code, out = resolve()
        self.assertEqual(code, 2, out)
        self.assertIn("which is no longer the base head", out)
        self.assertIn("a run is due on the supervisor's next pass", out)
        self.assertIn(f"base.broken (journal entry {broken['id']}) still awaits base.repaired", out)
        # Flaky at B: no base.repaired, and serve stays paused.
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.broken", "base.flaky"])
        self.queued(fx, "FX-3", "lane-2")
        self.serve_until_idle(fx)
        self.assertEqual(self.stage(fx, "FX-3"), "queued")
        code, out = resolve()
        self.assertNotIn("a run is due", out)
        self.assertIn("still awaits base.repaired", out)
        # A pass at head C repairs the break, and serve takes the next candidate.
        (fx.tmp / "health").write_text("pass")
        declare(fx, "landed again\n", path="src/landed.txt")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.broken", "base.flaky", "base.repaired"])
        self.serve_until_idle(fx)
        self.assertEqual(self.stage(fx, "FX-3"), "merged")
        # Its merge's head passes too, and then nothing stands.
        self.once(fx)
        code, out = resolve()
        self.assertEqual(code, 2, out)
        self.assertIn("nothing stands: no run is running or due, and no base.broken awaits repair", out)

    def test_a_pass_after_a_flaky_run_never_repairs_a_break_the_queue_journalled(self) -> None:
        fx = self.merged_fixture(fullHealthRerun=FLAKY_RERUN)
        self.once(fx)
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        for health, text in (("flaky", "landed by hand\n"), ("pass", "landed again\n")):
            (fx.tmp / "health").write_text(health)
            declare(fx, text, path="src/landed.txt")
            self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.verified", "base.broken", "base.flaky", "base.verified"])
        self.queued(fx, "FX-3", "lane-2")
        self.serve_until_idle(fx)
        self.assertEqual(self.stage(fx, "FX-3"), "queued")


class SupervisorBaseRepairTests(unittest.TestCase):
    """The post-merge tier: a standing break, what each lead command says of it, and the repair that clears it."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPostMergeTests.setUpClass.__func__)
    base_events = SupervisorPostMergeTests.base_events
    base_tip = SupervisorPostMergeTests.base_tip
    build_fixture = SupervisorPostMergeTests.build_fixture
    build_merged = SupervisorPostMergeTests.build_merged
    done = SupervisorPostMergeTests.done
    fixture = SupervisorPostMergeTests.fixture
    merged = SupervisorPostMergeTests.merged
    merged_fixture = SupervisorPostMergeTests.merged_fixture
    once = SupervisorPostMergeTests.once
    results = SupervisorPostMergeTests.results
    serve_until_idle = SupervisorPostMergeTests.serve_until_idle
    serving_waits = SupervisorPostMergeTests.serving_waits

    def test_a_standing_break_is_named_by_every_lead_command_and_lead_accept_names_the_repair(self) -> None:
        """While a base.broken stands, lead-accept, its --requeue, lead-flake, lead-known-failure and the status line say
        the queue runs nothing until a repair is named, with the commands that name one; without one their output is
        unchanged. lead-accept --repair queues the candidate as the repair, which the queue takes first and alone; its
        merge journals base.repaired, and the held candidate then goes through."""
        fx = self.fixture()
        hold = "the queue runs no candidate until a repair is named"
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("the base is broken", out)
        # --repair with no break standing is refused, accepting nothing.
        hand_off(fx, "FX-3", "lane-2")
        code, out = fx.flow("lead-accept", "FX-3", "--repair", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("the base isn't broken", out)
        self.assertTrue(next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-3").get("pending"))
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps(
            {"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        broken = kinds(fx, "base.broken")[-1]["id"]
        said = f"the base is broken (journal entry {broken}): {hold}"
        repair_commands = ("lead-accept KEY --repair", f"delivery_state.py --dir {fx.tmp / 'record'} repair --subject KEY")
        for argv in (["lead-flake", "--check", "lint", "--ref", "https://tracker.test/F-1"],
                     ["lead-known-failure", "--check", "lint", "--test", "test_known", "--repair", "https://tracker.test/F-2",
                      "--why", "the base fails it"]):
            code, out = fx.flow(*argv, cwd=fx.main)
            self.assertEqual(code, 0, out)
            self.assertIn(said, out)
            for command in repair_commands:
                self.assertIn(command, out)
        state_tool(fx, "patch", "--writer", "runner", "--version", str(record(fx)["state"]["version"]), "--element",
                   "queue[subject=FX-2]", "--set", json.dumps({"/stage": "stopped"}))
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(said, out)
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(said, out)
        # The running form says it too: a supervisor holds its lock (this process, standing in for one).
        lock = fx.tmp / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a+") as held:
            held.seek(0)
            held.truncate()
            held.write(json.dumps({"pid": os.getpid(), "address": "http://127.0.0.1:1"}))
            held.flush()
            fcntl.flock(held, fcntl.LOCK_EX)
            try:
                code, out = fx.flow("lead-hints", cwd=fx.main)
            finally:
                fcntl.flock(held, fcntl.LOCK_UN)
        lock.unlink()
        self.assertEqual(code, 0, out)
        self.assertIn("supervisor: running", out)
        self.assertIn(said, out)
        # Accepting FX-3 as the repair queues it with the mark, and the status line names it.
        code, out = fx.flow("lead-accept", "FX-3", "--repair", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("named FX-3 the repair", out)
        self.assertIn(f"the base is broken (journal entry {broken}): the queue runs only FX-3, the named repair", out)
        self.assertNotIn(hold, out)
        rows = {q["subject"]: q for q in record(fx)["state"]["queue"]}
        self.assertIn("repair", rows["FX-3"])
        self.assertNotIn("repair", rows["FX-2"])
        self.assertEqual((rows["FX-2"]["stage"], rows["FX-3"]["stage"]), ("queued", "queued"))
        # With FX-3 the named repair, another --repair is refused before anything is written.
        version = record(fx)["state"]["version"]
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--repair", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("FX-3 is already the base's named repair", out)
        self.assertEqual(record(fx)["state"]["version"], version)
        self.serve_until_idle(fx)
        journal = record(fx)["journal"]
        merged = [e["subject"] for e in journal if e["kind"] == "candidate.merged"]
        self.assertEqual(merged, ["FX-3", "FX-2"])
        [repaired] = [e for e in journal if e["kind"] == "base.repaired"]
        self.assertEqual(repaired["data"].get("repair"), "FX-3")
        first_fx2 = min(e["id"] for e in journal if e["kind"] == "check.started" and e["subject"] == "FX-2")
        fx3_merged = next(e["id"] for e in journal if e["kind"] == "candidate.merged" and e["subject"] == "FX-3")
        self.assertGreater(first_fx2, repaired["id"])
        self.assertGreater(repaired["id"], fx3_merged - 1)
        # With the break repaired, a lead command's output says nothing of it.
        code, out = fx.flow("lead-hints", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("the base is broken", out)
        # A merged story is never named the repair, and the refusal accepts nothing.
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps(
            {"source": "queue", "reason": "base_broken", "detail": "broken again"}))
        accepted = len(kinds(fx, "handoff.accepted"))
        code, out = fx.flow("lead-accept", "FX-2", "--repair", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("FX-2 is merged", out)
        self.assertEqual(len(kinds(fx, "handoff.accepted")), accepted)

    def test_a_requeue_with_repair_names_the_stopped_candidate_and_keeps_a_mark_it_already_carries(self) -> None:
        """lead-accept --requeue KEY --repair re-queues the stopped candidate as the repair; a row that already carries
        the mark, as a --self-repair hand-off's does, keeps it with no second write."""
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps(
            {"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        row = lambda: next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")
        stop = lambda: state_tool(fx, "patch", "--writer", "runner", "--version", str(record(fx)["state"]["version"]),
                                  "--element", "queue[subject=FX-2]", "--set", json.dumps({"/stage": "stopped"}))
        stop()
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--repair", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("named FX-2 the repair", out)
        self.assertEqual(row()["stage"], "queued")
        named = row()["repair"]
        self.assertIn("the queue runs only FX-2, the named repair", out)
        # Stopped again with its mark, and re-queued with --repair: the mark it carries stands, unwritten.
        stop()
        code, out = fx.flow("lead-accept", "--requeue", "FX-2", "--repair", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("named FX-2 the repair", out)
        self.assertEqual((row()["stage"], row()["repair"]), ("queued", named))

    def test_a_requeue_with_repair_of_a_row_left_pending_is_accepted_and_names_the_later_repair_command(self) -> None:
        """lead-accept --requeue KEY --repair whose row is pending once it is accepted names no repair: it stops, naming
        the state tool's repair command to run once the row is queued, and the row carries no mark."""
        fx = self.fixture()
        hand_off(fx, "FX-2", "lane-1")
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps(
            {"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        row = lambda: next(q for q in record(fx)["state"]["queue"] if q["subject"] == "FX-2")
        state_tool(fx, "patch", "--writer", "runner", "--version", str(record(fx)["state"]["version"]),
                   "--element", "queue[subject=FX-2]", "--set", json.dumps({"/stage": "stopped"}))
        # The lead's patch lands between the re-queue's acceptance and accept_story's read of the row it left.
        (fx.tmp / "pending_after_accept.py").write_text(PENDING_AFTER_ACCEPT)
        done = subprocess.run([sys.executable, "-B", str(fx.tmp / "pending_after_accept.py"), str(fx.tool),
                               str(fx.release / "skills/orchestrate-work/scripts/delivery_state.py"), str(fx.tmp / "record"),
                               "lead-accept", "--requeue", "FX-2", "--repair"],
                              cwd=fx.main, env=fx.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=300)
        out = done.stdout
        self.assertNotIn("Traceback", out)
        # Accepted: the re-queue ran, and the row is the queue's again, but pending, so --repair names nothing yet.
        self.assertIn("accepted for the wrapper", out)
        self.assertEqual(done.returncode, 2, out)
        self.assertIn("FX-2 was accepted, but it is", out)
        self.assertIn("so it isn't named the repair; name it once it is queued:", out)
        # The state tool's own command, on this record, to run once the row is queued.
        self.assertIn(f"delivery_state.py --dir {fx.tmp / 'record'} repair --subject FX-2", out)
        self.assertNotIn("named FX-2 the repair", out)
        self.assertEqual((row()["stage"], row().get("pending")), ("queued", True))
        self.assertNotIn("repair", row())

    def test_a_hand_repair_to_let_the_fix_through_is_followed_by_the_run_s_own_repair(self) -> None:
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        # The lead reopens the queue by hand so the fix, C, can go through it.
        state_tool(fx, "journal", "--kind", "base.repaired", "--data", json.dumps(
            {"source": "lead", "head": self.base_tip(fx), "why": "reopened to let the fix through"}))
        self.assertFalse(self.serving_waits(fx))
        (fx.tmp / "health").write_text("pass")
        self.merged(fx, "FX-3", "lane-2")
        self.done(fx, "lane-1", "lane-2")
        last = self.once(fx)
        events = self.base_events(fx)
        self.assertEqual([e["kind"] for e in events], ["base.broken", "base.repaired", "base.repaired"])
        # The run's own repair follows FX-3's merge, and answers nothing: the lead's repair already did.
        self.assertEqual(events[-1]["subject"], "FX-3")
        assert_facts(self, events[-1], "base.repaired", {"source": "fullHealth", "head": self.base_tip(fx)})
        # The second repair reopens nothing that was closed, holds nothing, and the run isn't counted twice.
        self.assertFalse(self.serving_waits(fx))
        self.assertFalse([item for item in last["needsYou"] if "base.broken" in item["source"]], last["needsYou"])
        self.assertEqual(health_runs(fx), 2)
        self.assertEqual([e["result"] for e in self.results(fx)], ["failed", "passed"])
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1)
        self.once(fx)
        self.assertEqual(len(self.base_events(fx)), 3, "a later pass journalled the base again")

    def test_the_first_pass_after_a_break_repairs_it_and_close_out_runs_nothing_more(self) -> None:
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.broken"])
        (fx.tmp / "health").write_text("pass")
        # The fix, C, lands through the queue run by hand, as the lead fixes forward on a broken base.
        self.merged(fx, "FX-3", "lane-2")
        self.done(fx, "lane-1", "lane-2")
        last = self.once(fx)
        events = self.base_events(fx)
        self.assertEqual([e["kind"] for e in events], ["base.broken", "base.repaired"])
        self.assertEqual(health_runs(fx), 2, "close-out ran fullHealth again at the repaired head")
        head = self.base_tip(fx)
        # The repair names the merge it follows as its subject, and answers the break it repairs.
        self.assertEqual(events[-1]["subject"], "FX-3")
        assert_facts(self, events[-1], "base.repaired", {"source": "fullHealth", "head": head}, answers=(events[0],))
        self.assertEqual(last["closeHeldBy"], [], last)
        self.assertEqual(last["closeOut"][0], f"fullHealth passed at {head[:10]}", last)
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1)
        self.assertEqual(self.results(fx)[-1]["merge"]["subject"], "FX-3")

    def test_a_pass_never_repairs_a_break_the_queue_found_after_a_hand_repair(self) -> None:
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text("fail")
        self.once(fx)
        state_tool(fx, "journal", "--kind", "base.repaired", "--data", json.dumps({"source": "lead", "head": "a" * 40, "why": "reopened to let the fix through"}))
        # The queue then finds a break of its own, and a fix lands by hand.
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        (fx.tmp / "health").write_text("pass")
        declare(fx, "landed by hand\n", path="src/landed.txt")
        last = self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.broken", "base.repaired", "base.broken", "base.verified"])
        self.assertTrue(self.serving_waits(fx), "a fullHealth pass reopened serve over the queue's break")
        needs = [item for item in last["needsYou"] if "(base.broken)" in item["source"]]
        self.assertEqual((needs[0]["holding"], needs[0]["clears"]), (True, "journalling base.repaired"), needs)


class SupervisorQueueBreakTests(unittest.TestCase):
    """The post-merge tier: what each run names after its merges, and a break the queue found that no fullHealth run repairs."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPostMergeTests.setUpClass.__func__)
    base_events = SupervisorPostMergeTests.base_events
    base_tip = SupervisorPostMergeTests.base_tip
    build_fixture = SupervisorPostMergeTests.build_fixture
    build_merged = SupervisorPostMergeTests.build_merged
    done = SupervisorPostMergeTests.done
    merged = SupervisorPostMergeTests.merged
    merged_fixture = SupervisorPostMergeTests.merged_fixture
    once = SupervisorPostMergeTests.once
    results = SupervisorPostMergeTests.results
    serving_waits = SupervisorPostMergeTests.serving_waits

    def test_two_merges_a_pass_names_the_first_and_a_break_names_the_second(self) -> None:
        fx = self.merged_fixture()
        self.once(fx)
        [verified] = self.base_events(fx)
        assert_facts(self, verified, "base.verified", {"source": "fullHealth", "head": self.base_tip(fx), "after": "FX-2"})
        (fx.tmp / "health").write_text("fail")
        self.merged(fx, "FX-3", "lane-2")
        self.done(fx, "lane-1", "lane-2")
        held = self.once(fx)["closeHeldBy"]
        self.assertEqual(health_runs(fx), 2)
        broken = self.base_events(fx)[-1]
        detail = self.results(fx)[-1]["output"].strip()[-300:]
        self.assertIn("test_parser failed", detail)
        assert_facts(self, broken, "base.broken",
                     {"source": "fullHealth", "head": self.base_tip(fx), "after": "FX-3", "detail": detail})
        self.assertTrue(any(h.startswith("fullHealth failed at") for h in held), held)
        self.assertTrue(any(h.startswith("The delivery base is broken: The full run failed at ") for h in held), held)
        needs = [item for item in passes(fx)[-1]["needsYou"] if "(base.broken)" in item["source"]]
        self.assertTrue(needs[0]["clears"].startswith("a fullHealth pass at a later base head"), needs)
        # Nothing else holds the close, and no pass runs it again at B's head: no third run until another merge.
        for _ in range(2):
            held = self.once(fx)["closeHeldBy"]
            self.assertEqual(len(held), 2, held)
        self.assertEqual(health_runs(fx), 2, "fullHealth ran again at the broken head")
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        # The break stops serving, as any base.broken does.
        self.assertTrue(self.serving_waits(fx))

    def test_a_pass_after_a_pass_verifies_and_never_repairs_a_break_the_queue_journalled(self) -> None:
        fx = self.merged_fixture()
        self.once(fx)
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        self.merged(fx, "FX-3", "lane-2")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified", "base.broken", "base.verified"])
        needs = [item for item in passes(fx)[-1]["needsYou"] if "(base.broken)" in item["source"]]
        self.assertEqual(needs[0]["clears"], "journalling base.repaired", needs)
        # The held queue says how a repair goes first, and that the stopped candidates resume by themselves.
        self.assertIn("name a queued candidate as its repair with", needs[0]["text"])
        self.assertIn("the candidates the break stopped resume on base.repaired, with no --requeue", needs[0]["text"])

    def test_a_pass_never_repairs_a_queue_break_that_fullHealth_s_own_break_followed(self) -> None:
        fx = self.merged_fixture()
        self.once(fx)
        # The queue finds a break; a fix landed by hand fails fullHealth on top of it; the next fix passes.
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        (fx.tmp / "health").write_text("fail")
        declare(fx, "first fix\n", path="src/landed.txt")
        held = self.once(fx)
        needs = [item for item in held["needsYou"] if "(base.broken)" in item["source"]]
        self.assertEqual(needs[0]["clears"], "journalling base.repaired", needs)
        (fx.tmp / "health").write_text("pass")
        declare(fx, "second fix\n", path="src/landed.txt")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.verified", "base.broken", "base.broken", "base.verified"])
        self.assertTrue(self.serving_waits(fx), "a fullHealth pass confirmed the queue's break")

    def test_a_queue_break_the_lead_confirmed_doesnt_keep_a_later_fullHealth_break_from_its_repair(self) -> None:
        fx = self.merged_fixture()
        self.once(fx)
        # The queue's break, confirmed by the lead; then a merge that fails fullHealth, and a fix that passes it.
        state_tool(fx, "journal", "--kind", "base.broken", "--data", json.dumps({"source": "queue", "reason": "base_broken", "detail": "lint also fails on the base"}))
        state_tool(fx, "journal", "--kind", "base.repaired", "--data", json.dumps({"source": "lead", "head": "a" * 40, "why": "lint fixed on the base"}))
        (fx.tmp / "health").write_text("fail")
        self.merged(fx, "FX-3", "lane-2")
        self.once(fx)
        (fx.tmp / "health").write_text("pass")
        declare(fx, "the fix\n", path="src/landed.txt")
        self.once(fx)
        self.assertEqual([e["kind"] for e in self.base_events(fx)],
                         ["base.verified", "base.broken", "base.repaired", "base.broken", "base.repaired"])
        self.assertFalse(self.serving_waits(fx), "a fullHealth break fullHealth itself repaired left serve waiting")

    def test_a_batch_names_every_merge_and_a_head_past_the_queue_says_so(self) -> None:
        fx = self.merged_fixture()
        self.merged(fx, "FX-3", "lane-2")
        self.once(fx)
        [verified] = self.base_events(fx)
        merges = {e["subject"]: e["id"] for e in kinds(fx, "candidate.merged")}
        # The run follows the batch's last merge, FX-3's, which landed with FX-2: the facts name FX-3, at its head.
        self.assertEqual(set(merges), {"FX-2", "FX-3"})
        assert_facts(self, verified, "base.verified",
                     {"source": "fullHealth", "head": self.results(fx)[-1]["head"], "after": "FX-3"})
        self.assertEqual(verified.get("subject"), "FX-3")
        tip = declare(fx, "landed by hand\n", path="src/landed.txt")
        self.once(fx)
        latest = self.base_events(fx)[-1]
        # A head past the queue is the run's head, still after FX-3's merge.
        assert_facts(self, latest, "base.verified", {"source": "fullHealth", "head": tip, "after": "FX-3"})
        self.assertEqual(latest.get("subject"), "FX-3")

@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class SupervisorBackgroundHealthTests(unittest.TestCase):
    """A running supervisor starts the post-merge fullHealth as a child of its own and keeps passing while it runs."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)
    merged = SupervisorPassTests.merged
    fixture = SupervisorPostMergeTests.fixture
    build_fixture = SupervisorPostMergeTests.build_fixture
    merged_fixture = SupervisorPostMergeTests.merged_fixture
    build_merged = SupervisorPostMergeTests.build_merged
    base_events = SupervisorPostMergeTests.base_events
    results = SupervisorPostMergeTests.results

    def run_lock(self, fx: Fixture, seconds: float = 5) -> dict:
        """What the fullHealth run's lock records, and whether a process holds it. The run takes the lock before it first
        writes it, and truncates it before each rewrite, so a held lock can read empty for a moment: such a read is
        retried within `seconds`, as settled_lock retries the supervisor's."""
        lock = fx.tmp / "flow-log/FX-1.full-health.lock"
        deadline = time.monotonic() + seconds
        while True:
            if not lock.exists():
                return {"held": False}
            with open(lock, "a+") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(probe, fcntl.LOCK_UN)
                    held = False
                except BlockingIOError:
                    held = True
            try:
                recorded = json.loads(lock.read_text() or "{}")
            except ValueError:
                recorded = {}
            if recorded or not held or time.monotonic() >= deadline:
                return {**recorded, "held": held}
            time.sleep(0.02)

    def slow_run_under_a_supervisor(self, seconds: str = "60", verdict: str = "slow") -> Fixture:
        """FX-2 merged by hand, then a running supervisor whose first pass starts a slow fullHealth after it: one that
        sleeps `seconds`, or with `verdict` "gated", one held open until the test writes `health.release`."""
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text(verdict)
        if verdict == "gated":
            # A case that fails before it opens the gate still lets the run end, before the fixture goes.
            self.addCleanup(lambda: (fx.tmp / "health.release").touch())
        fx.env["FX_HEALTH_SECONDS"] = seconds
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: self.run_started(fx), "the fullHealth run to start", 60)
        return fx

    def run_started(self, fx: Fixture) -> bool:
        """Whether a fullHealth run holds its lock and has written what it records there."""
        run = self.run_lock(fx)
        return run["held"] and "pid" in run and "head" in run

    def test_a_supervisor_keeps_passing_restarts_serve_and_keeps_needs_you_fresh_while_it_runs(self) -> None:
        fx = self.slow_run_under_a_supervisor(verdict="gated")
        run = self.run_lock(fx)
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) >= seen + 2, "two passes while fullHealth runs", 30)
        self.assertTrue(self.run_lock(fx)["held"], "the run ended before the passes it should run beside")
        running_pass = passes(fx)[-1]
        self.assertTrue(running_pass["fullHealth"].startswith("fullHealth running at "), running_pass)
        self.assertTrue(any(item["source"] == "fullHealth" and item["holding"] and "running" in item["text"]
                            for item in running_pass["needsYou"]), running_pass["needsYou"])
        needs = json.loads((fx.tmp / "record/needs-you.json").read_text())
        stale = datetime.datetime.strptime(needs["staleAfter"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
        self.assertGreater(stale, datetime.datetime.now(datetime.timezone.utc), needs)
        serve = lambda: next(child["pid"] for child in settled_lock(fx)["children"] if child["name"] == "serve")
        before = serve()
        os.kill(before, signal.SIGKILL)
        wait_for(lambda: serve() != before and alive(serve()), "serve to be restarted while fullHealth runs", 30)
        self.assertEqual(self.run_lock(fx).get("pid"), run["pid"], "the run was started again")
        self.assertEqual(health_runs(fx), 1)

    def test_passes_beside_a_run_and_a_second_start_never_run_it_twice(self) -> None:
        fx = self.slow_run_under_a_supervisor(verdict="gated")
        head = self.run_lock(fx)["head"]
        # A second start for the same head, as a racing pass would make, leaves the first run alone and runs nothing.
        code, out = fx.flow("full-health-run", "--head", head, "--record", self.identity(fx), cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("already runs", out)
        self.assertTrue(self.run_lock(fx)["held"], "the first run ended before the second start was refused")
        (fx.tmp / "health.release").touch()
        wait_for(lambda: self.results(fx), "the run's result", 60)
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) >= seen + 2, "two more passes", 30)
        self.assertEqual(health_runs(fx), 1, "fullHealth ran twice for one merge")
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified"])
        # A start that takes the lock just after a run let it go finds the result standing, and runs nothing.
        code, out = fx.flow("full-health-run", "--head", head, "--record", self.identity(fx), cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("already; this start runs nothing", out)
        self.assertEqual(health_runs(fx), 1)
        # One started for a record that was replaced since runs nothing either.
        self.assertTrue(self.serving_lock_free(fx))
        code, out = fx.flow("full-health-run", "--head", "f" * 40, "--record", "2000-01-01T00:00:00Z", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("the record was replaced since this run was started", out)
        self.assertEqual(health_runs(fx), 1)

    def test_a_supervisor_killed_mid_run_leaves_a_run_the_next_one_adopts(self) -> None:
        fx = self.slow_run_under_a_supervisor(verdict="gated")
        run = self.run_lock(fx)
        first = settled_lock(fx)["pid"]
        os.killpg(first, signal.SIGKILL)
        # The killed supervisor is gone, and its lock free, before the next starts: a resume beside it is refused.
        wait_for(lambda: supervisor_gone(fx, first), f"the killed supervisor (pid {first}) gone and its lock free", 30)
        self.assertTrue(alive(run["pid"]), "the run died with its supervisor")
        before = len(passes(fx))
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        self.assertNotEqual(settled_lock(fx)["pid"], first)
        # The resumed supervisor finds the run still going, and only then does it end.
        wait_for(lambda: len(passes(fx)) > before and passes(fx)[-1]["fullHealth"].startswith("fullHealth running at "),
                 "a resumed pass to report the run", 30)
        self.assertEqual(self.run_lock(fx).get("pid"), run["pid"], "the resumed supervisor started its own run")
        (fx.tmp / "health.release").touch()
        # The run logs its result before it journals it, and lets its lock go only after: wait for the lock, not passes.
        wait_for(lambda: not self.run_lock(fx)["held"], f"the adopted run (pid {run['pid']}) to record and end", 60)
        self.assertEqual(len(self.results(fx)), 1, self.results(fx))
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) >= seen + 2, "two passes after it", 30)
        self.assertEqual(health_runs(fx), 1, "the resumed supervisor started a second run")
        events = self.base_events(fx)
        self.assertEqual([e["kind"] for e in events], ["base.verified"],
                         [(e["id"], e["kind"], e["at"], e["data"].get("head")) for e in events])

    def test_a_run_killed_with_its_supervisor_is_started_again_once(self) -> None:
        fx = self.slow_run_under_a_supervisor("300")
        wait_for(lambda: health_runs(fx) == 1 and self.run_lock(fx).get("command"), "the run's command to start", 30)
        run = self.run_lock(fx)
        self.assertTrue(Path(run["checkout"]).exists())
        os.killpg(settled_lock(fx)["pid"], signal.SIGKILL)
        os.killpg(run["pid"], signal.SIGKILL)
        wait_for(lambda: not self.run_lock(fx)["held"], "the killed run to let its lock go", 15)
        # Its command, in a group of its own, outlived it; the restarted run stops it before running its own.
        self.assertTrue(alive(run["command"]))
        # A queue give after it, handed over, refused or killed mid-way, keeps the killed run's record, all that names
        # its command and checkout; a start during a give runs nothing and names the give, not the killed run.
        lock = fx.tmp / "flow-log/FX-1.full-health.lock"
        text = lock.read_text()
        for ending in ("given", "refused", "killed"):
            with self.subTest(give=ending):
                proc, line = give_in_a_process(self, lock, ending)
                if ending == "killed":
                    try:
                        self.assertEqual(line, "giving")
                        code, out = fx.flow("full-health-run", "--head", run["head"], "--record", self.identity(fx),
                                            cwd=fx.main)
                        self.assertEqual(code, 0, out)
                        self.assertIn("the queue is being handed over to seat seat-b since ", out)
                        self.assertIn(f"(pid {proc.pid}); this start runs nothing", out)
                        self.assertNotIn(f"pid {run['pid']}", out)
                    finally:
                        os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(30)
                self.assertEqual(lock.read_text(), text, f"a give {ending} wrote over the killed run's record")
        give = fx.tmp / "flow-log/FX-1.full-health.give"
        self.assertTrue(give.exists(), "the killed give left no record to clear")
        fx.env["FX_HEALTH_SECONDS"] = "2"
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: not alive(run["command"]), "the killed run's command to be stopped", 30)
        self.assertIn(f"stopped the command (pid {run['command']})", (fx.tmp / "flow-log/FX-1.full-health.log").read_text())
        wait_for(lambda: not Path(run["checkout"]).exists(), "the killed run's checkout to be removed", 30)
        wait_for(lambda: self.results(fx), "the restarted run's result", 60)
        self.assertNotIn(run["checkout"], sh("git", "worktree", "list", cwd=fx.main).stdout)
        self.assertFalse(give.exists(), "the restarted run left the killed give's record")
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) >= seen + 2, "two passes after it", 30)
        self.assertEqual(health_runs(fx), 2)
        self.assertEqual(len(self.results(fx)), 1)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified"])

    def test_a_run_waits_for_the_machine_in_its_own_process_and_is_still_the_one_run(self) -> None:
        fx = self.merged_fixture()
        ledger = case_machine(fx, 1)
        # Once admitted, the run holds until the case lets it go, so a pass can say what it does while it runs.
        (fx.tmp / "health").write_text("gated")
        holder = ledger.acquire("run", "holder", label="a lane's suite", slots=1, delivery="FX-9")
        self.addCleanup(holder.release)
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        waiting = lambda: [c for c in ledger.reading()["waiting"] if c["kind"] == "fullHealth"]
        wait_for(lambda: self.run_lock(fx).get("claim") and waiting(), "the run's claim to wait", 60)
        run = self.run_lock(fx)
        [claim] = waiting()
        self.assertEqual((claim["id"], claim["subject"], claim["delivery"], claim["pid"]),
                         (run["claim"], "fullHealth", "FX-1", run["pid"]))
        # The supervisor started it with no cap on the wait.
        started = sh("ps", "-o", "command=", "-p", str(run["pid"])).stdout
        self.assertIn("full-health-run", started)
        self.assertNotIn("--wait-seconds", started)
        # A second start runs nothing, and the waiting run is the one each pass reports.
        code, out = fx.flow("full-health-run", "--head", run["head"], "--record", self.identity(fx), cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("already runs", out)
        wait_for(lambda: passes(fx) and passes(fx)[-1]["fullHealth"].endswith("(waiting for the machine)"),
                 "a pass to report the waiting run", 30)
        self.assertEqual(health_runs(fx), 0, "fullHealth ran while it waited")
        self.assertEqual([c["kind"] for c in ledger.reading()["waiting"] + ledger.reading()["running"]].count(
            "fullHealth"), 1)
        holder.release()
        wait_for(lambda: (fx.tmp / "health.claims").exists(), "the admitted run's argv to start", 90)
        admitted_at = len(passes(fx))
        # A pass after admission names the run, and no longer says it waits for the machine.
        named = f"fullHealth running at {run['head'][:10]}"
        after = lambda: [p["fullHealth"] for p in passes(fx)[admitted_at:] if named in (p.get("fullHealth") or "")]
        wait_for(after, "a pass after admission to name the run", 60)
        self.assertIn(f"(pid {run['pid']})", after()[-1])
        wait_for(lambda: not after()[-1].endswith("(waiting for the machine)"),
                 "a pass after admission to stop saying the run waits", 30)
        (fx.tmp / "health.release").write_text("go")
        wait_for(lambda: self.results(fx), "the run's result once admitted", 90)
        self.assertEqual(health_runs(fx), 1)
        # The run journals its base event after it writes its result: wait for the event, not only the result.
        wait_for(lambda: self.base_events(fx), "the admitted run's base.verified event", 60)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified"])
        wait_for(lambda: not self.run_lock(fx)["held"], "the run to let its lock go", 30)
        self.assertEqual(ledger.reading()["running"] + ledger.reading()["waiting"], [])
        admitted = [e for e in ledger.read_history() if e.get("kind") == "fullHealth"]
        self.assertEqual([(e["event"], e["admittedBy"]) for e in admitted], [("admitted", "capacity")])
        # The run's argv saw the claim it was admitted under, the one that waited.
        self.assertEqual((fx.tmp / "health.claims").read_text().split(), [admitted[0]["claim"]])
        self.assertEqual(admitted[0]["claim"], claim["id"])
        self.assertNotIn("gave-up", [e["event"] for e in ledger.read_history()])
        [cost] = [e for e in ledger.costs()["entries"] if e["kind"] == "fullHealth"]
        self.assertEqual([r["result"] for r in cost["passed"]], ["passed"])

    def identity(self, fx: Fixture) -> str:
        return record(fx)["journal"][0]["at"]

    def serving_lock_free(self, fx: Fixture) -> bool:
        return not self.run_lock(fx)["held"]

    def test_the_close_waits_for_a_run_and_closes_on_its_result(self) -> None:
        fx = self.merged_fixture()
        state_tool(fx, "focus", "--lane", "lane-1", "--text", "done", "--state", "done")
        with open(fx.tmp / "flow-log/plan-changes.jsonl", "a") as changes:
            changes.write(json.dumps({"type": "change", "id": "c1", "kind": "removed", "subjects": ["FX-3"], "by": "lead",
                                      "why": "Out of scope.", "at": "2026-01-01T00:00:00Z"}) + "\n")
        decided(fx)
        (fx.tmp / "health").write_text("gated")
        self.addCleanup(lambda: (fx.tmp / "health.release").touch())
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        wait_for(lambda: self.run_lock(fx)["held"], "the fullHealth run to start", 60)
        seen = len(passes(fx))
        wait_for(lambda: len(passes(fx)) >= seen + 2, "two passes while it runs", 30)
        while_running = [p for p in passes(fx)[seen:] if self.run_lock(fx)["held"]]
        self.assertTrue(while_running)
        for held in (p["closeHeldBy"] for p in while_running):
            self.assertTrue(any(h.startswith("fullHealth running at ") for h in held), held)
        self.assertEqual(kinds(fx, "delivery.closed"), [], "the delivery closed while fullHealth ran")
        (fx.tmp / "health.release").touch()
        wait_for(lambda: kinds(fx, "delivery.closed"), "the close once the run passed", 90)
        self.assertEqual(health_runs(fx), 1)
        self.assertEqual([e["kind"] for e in self.base_events(fx)], ["base.verified"])

    def test_a_merge_during_a_run_is_checked_by_the_next_run_at_its_head(self) -> None:
        fx = self.slow_run_under_a_supervisor(verdict="gated")
        first = self.run_lock(fx)["head"]
        hand_off(fx, "FX-3", "lane-2")
        code, out = fx.flow("lead-accept", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wait_for(lambda: [e for e in kinds(fx, "candidate.merged") if e.get("subject") == "FX-3"], "serve merging FX-3", 90)
        self.assertTrue(self.run_lock(fx)["held"], "the first run ended before FX-3 landed")
        # The next run passes at once; then the gate opens and the first run ends.
        (fx.tmp / "health").write_text("pass")
        (fx.tmp / "health.release").touch()
        wait_for(lambda: len(self.results(fx)) == 2, "a run at FX-3's head", 120)
        second = self.results(fx)[-1]
        self.assertNotEqual(second["head"], first)
        self.assertEqual(second["merge"]["subject"], "FX-3")
        self.assertEqual(health_runs(fx), 2)
        # The run writes its result, then journals what it means for the base.
        wait_for(lambda: len(self.base_events(fx)) == 2, "the second run's base entry", 30)
        event = self.base_events(fx)[-1]
        assert_facts(self, event, "base.verified", {"source": "fullHealth", "head": second["head"], "after": "FX-3"})
        self.assertEqual(event.get("subject"), "FX-3")

    def test_lead_close_stops_a_run_a_once_pass_waits_on(self) -> None:
        fx = self.merged_fixture()
        (fx.tmp / "health").write_text("slow")
        fx.env["FX_HEALTH_SECONDS"] = "300"
        once = subprocess.Popen([sys.executable, "-B", str(fx.tool), "lead-run", "--once"], cwd=fx.main, env=fx.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(stop_and_reap, once)
        wait_for(lambda: self.run_lock(fx).get("command"), "the --once pass's run to start", 60)
        run = self.run_lock(fx)
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        started = time.monotonic()
        code, out = fx.flow("lead-close", "--without-compounding", "an early close, with work still open", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        self.assertLess(time.monotonic() - started, 120, "lead-close waited out the --once pass's run")
        self.assertIn(f"stopped the fullHealth run at {run['head'][:10]} (pid {run['pid']})", out)
        self.assertEqual(once.wait(timeout=60), 0)
        self.assertEqual(self.results(fx), [])

    def test_a_recorded_command_whose_start_time_differs_is_left_alone(self) -> None:
        fx = self.fixture()
        # A live group leader that reuses the recorded pid, as far as the lock can tell: its start time differs.
        other = subprocess.Popen(["sleep", "120"], start_new_session=True)
        self.addCleanup(stop_and_reap, other)
        lock = fx.tmp / "flow-log/FX-1.full-health.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": 99999, "head": "e" * 40, "command": other.pid,
                                    "commandStarted": "Thu Jan  1 00:00:00 1970"}))
        code, out = fx.flow("full-health-run", "--head", "f" * 40, "--record", "2000-01-01T00:00:00Z", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("stopped the command", out)
        self.assertIsNone(other.poll(), "a process that only shares the recorded pid was killed")

    def test_lead_close_stops_a_run_and_records_no_result(self) -> None:
        fx = self.slow_run_under_a_supervisor()
        wait_for(lambda: self.run_lock(fx).get("command"), "the run's command to start", 30)
        run = self.run_lock(fx)
        state_tool(fx, "journal", "--kind", "delivery.closed", "--data", "{}")
        code, out = fx.flow("lead-close", "--without-compounding", "an early close, with work still open", cwd=fx.main)
        self.assertIn(code, (0, 1), out)
        self.assertIn(f"stopped the fullHealth run at {run['head'][:10]} (pid {run['pid']}); it recorded no result", out)
        self.assertFalse(self.run_lock(fx)["held"])
        wait_for(lambda: not alive(run["pid"]), "the run to be gone", 15)
        self.assertEqual(self.results(fx), [])
        self.assertEqual(self.base_events(fx), [])
        # Stopped by SIGTERM, it stopped its command and removed its checkout itself.
        self.assertFalse(alive(run["command"]))
        self.assertFalse(Path(run["checkout"]).exists(), "the stopped run's checkout was left behind")
        self.assertNotIn("run-delivery-full-health-", sh("git", "worktree", "list", cwd=fx.main).stdout)



import tests.test_run_delivery as run_delivery_tests  # noqa: E402  (its case watch, patched in place)
from tests.test_run_delivery import SUPERVISOR_STAND_IN  # noqa: E402  (a lock holder that stands in for one)

# The processes a supervisor runs as: the tool, and the two children it keeps.
SUPERVISOR_SCRIPTS = ("run_delivery.py", "render_state.py", "merge_queue.py")
# A case the way the test runner runs one: a process of its own that builds a fixture, starts its supervisor, says
# where its folder is, and waits to be stopped.
INTERRUPTED_CASE = r"""
import importlib.util, json, signal, sys
from pathlib import Path
root, generation, receipt, mode = sys.argv[1:5]
sys.path[:0] = [root, root + "/tests"]
if mode == "runner":
    # The worker's own handler, as scripts/run-tests.py installs it in each --unit worker: it raises KeyboardInterrupt.
    spec = importlib.util.spec_from_file_location("run_tests_runner", root + "/scripts/run-tests.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    signal.signal(signal.SIGTERM, runner._interrupt)
import tests.test_run_delivery as m
fx = m.Fixture(Path(generation), Path(receipt))
m.setup_delivery(fx)
conf = fx.main / ".agents/run-delivery.json"
conf.write_text(json.dumps({**json.loads(conf.read_text()), "supervisor": {"passSeconds": 1}}, indent=2))
m.commit(fx.main, "FX-1: a pass a second")
m.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
env = {k: v for k, v in fx.env.items() if k != "RUN_DELIVERY_SUPERVISOR"}
code, out = fx.flow("lead-init", cwd=fx.main, env=env)
assert code == 0, out
print(json.dumps({"folder": str(fx.tmp)}), flush=True)
if mode == "exit":
    sys.exit(0)  # ends with its case still live, as a worker that returns early does: only the exit hook is left
import time
time.sleep(600)
"""
# One pass of the real supervisor, in its own interpreter, against a fixture's record, with every step stubbed so the
# pass is exact: the step named in argv[2] removes the record's state file as it runs, or, for "close", reading what
# holds the close needs a missing module. It prints the steps that ran, what the pass returned, how many pass lines the
# flow log has after it, and what the last one says of the close.
ONE_PASS = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_delivery as flow
flow.CFG = c = flow.Config(Path.cwd(), "FX-1")
remove_in, ran = sys.argv[2], []
def step(name, value=None):
    def run(*args, **kwargs):
        ran.append(name)
        if name == remove_in:
            (c.state / "state.json").unlink()
        return value
    return run
flow.reconcile_once = step("reconcile", [])
flow.cleanup_merged = step("cleanup", [])
flow.post_merge_step = step("fullHealth", "skipped")
flow.journal_finish_met = step("finish", [])
flow.write_lane_changes = step("laneChanges", "written")
flow.backfill_assignments = step("starts", [])
flow.needs_you = step("needs", [])
flow.write_needs = lambda *args, **kwargs: None
flow.copy_latest = step("latest", "latest")
renders = iter(["publish", "render"])
flow.render_views = lambda *args, **kwargs: step(next(renders, "views"), "rendered")()
flow.load_state = lambda: {"journal": [], "queue": [], "planned": []}
flow.lane_words = lambda doc, remembered: {}
def holds(*args):
    if remove_in == "close":
        import module_missing_at_close
    return ["held for this probe"]
flow.close_holds = holds
before = len(flow.read_log("supervisor", c.delivery))
supervisor = flow.Supervisor(c, once=True)
returned = supervisor.one_pass(before + 1)
print(json.dumps({"ran": ran, "returned": returned, "logged": len(flow.read_log("supervisor", c.delivery)) - before,
                  "lost": supervisor.lost, "close": (flow.read_log("supervisor", c.delivery) or [{}])[-1].get("close")}))
"""

# The real supervisor, in its own interpreter, with one change: what it serves goes at an exact point of its first pass.
# "install": the first step removes the install, then needs a module nothing has imported yet. "repository": the record
# and the repository go as the pass reads the delivery again, before any step. "unreadable": nothing goes, but the pass
# fails there and, as the supervisor exits, whether anything is gone can't be read.
GONE_MID_PASS = r"""
import shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_delivery as flow
flow.CFG = c = flow.Config(Path.cwd(), "FX-1")
def inputs(c):
    assert "views_common" not in sys.modules, "an earlier step imported it already"
    shutil.rmtree(flow.GENERATION)
    flow.plan_validator(c)
load = c.load_delivery
def load_delivery(key):
    shutil.rmtree(c.state)
    shutil.rmtree(c.root)
    load(key)
def unreadable(key):
    def refused(self):
        raise PermissionError("the record can't be read")
    flow.Supervisor.gone = refused
    raise RuntimeError("what ended the pass")
if sys.argv[2] == "install":
    flow.inputs_step = inputs
elif sys.argv[2] == "unreadable":
    c.load_delivery = unreadable
else:
    c.load_delivery = load_delivery
flow.Supervisor(c, once=False).run()
"""


def process_cwd(pid: int) -> str | None:
    done = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True)
    return next((line[1:] for line in done.stdout.splitlines() if line.startswith("n")), None)


def case_processes(folder: Path, install: Path | None = None) -> list[str]:
    """The supervisor processes tied to one case, found from the process table rather than from anything the case
    recorded: a run_delivery.py, render_state.py or merge_queue.py process whose command line names the case's folder,
    or that runs from inside it, or that names the case's install and a fixture delivery. So a supervisor whose
    children have died, or whose lock is gone, is still found."""
    names = {str(folder), os.path.realpath(folder)}
    found = []
    rows = subprocess.run(["ps", "-A", "-o", "pid=,command="], capture_output=True, text=True).stdout.splitlines()
    for row in rows:
        pid_text, _, command = row.strip().partition(" ")
        if not any(script in command for script in SUPERVISOR_SCRIPTS) or int(pid_text) == os.getpid():
            continue
        cwd = process_cwd(int(pid_text)) or ""
        if (any(name in command for name in names)
                or any(cwd == name or cwd.startswith(name + os.sep) for name in names)
                or (install is not None and str(install) in command and "--delivery FX-" in command)):
            found.append(f"{pid_text} (cwd {cwd}): {command[:300]}")
    return found


def pid_alive(pid: int) -> bool:
    """Whether a process this user may see still runs as `pid`."""
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kept_again(case: unittest.TestCase, build, *args, **settings):
    """`kept_fixture`'s fixture, and for a case that already holds it, as a subTest loop's later pass does, the same
    build put back again rather than a new one built beside it. What the earlier pass left running in the folder is
    closed first, as the case's own cleanup would close it, and then the kept copy goes back over the same folder. The
    case's cleanup, already registered, closes the last pass's copy."""
    builds = type(case).__dict__.get("kept_builds") or {}
    key = repr((build.__name__, args, sorted(settings.items())))
    if key not in builds or builds[key][4][0] is not case:
        return kept_fixture(case, build, *args, **settings)
    made, original, env, kept, _ = builds[key]
    original.close()
    shutil.copytree(kept, original.tmp, symlinks=True)
    watch_case(original.tmp)
    fx = copy.copy(original)
    fx.env = dict(env)
    return (fx, *made[1:]) if isinstance(made, tuple) else fx


def stop_pids(rows: list[str]) -> None:
    """Stop what case_processes found, by the pid each row names, and its group when it leads one."""
    for row in rows:
        pid = int(row.split(" ", 1)[0])
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class NoSupervisorOutlivesItsCaseTests(unittest.TestCase):
    """A case's supervisor never outlives it. The case stops what it started by the pid it recorded, even when the
    test runner interrupts it. And a supervisor whose record or install is gone exits on its own. Each guard is proved
    with the other out of the way."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def started(self, fx: Fixture, pass_seconds: float = 1) -> dict:
        """The fixture's own supervisor, started by lead-init: its lock as recorded."""
        setup_delivery(fx)
        conf = fx.main / ".agents/run-delivery.json"
        conf.write_text(json.dumps({**json.loads(conf.read_text()), "supervisor": {"passSeconds": pass_seconds}}, indent=2))
        commit(fx.main, "FX-1: the supervisor's pass")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        recorded = lock_of(fx)
        pids = [recorded["pid"], *(child["pid"] for child in recorded.get("children") or [])]
        # Only after the assertions: whatever they found, nothing this case started outlives it.
        self.addCleanup(stop_pids, [f"{pid} recorded" for pid in pids])
        return recorded

    def supervisor_log(self, fx: Fixture) -> str:
        path = fx.tmp / "flow-log/FX-1.supervisor.log"
        return path.read_text() if path.exists() else ""

    # -- the case stops what it started ---------------------------------------------------------------------------

    def interrupted(self, mode: str, sent: int | None) -> tuple[int, Path]:
        """Run a case as the test runner runs a worker, end it the way `mode` says, and return (its exit status, its
        folder). With a signal, it is sent to the case's group as the runner sends it, followed by the runner's grace."""
        case = subprocess.Popen([sys.executable, "-B", "-c", INTERRUPTED_CASE, str(Path(__file__).resolve().parents[1]),
                                 str(self.generation), str(self.receipt), mode],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(lambda: case.poll() is None and (os.killpg(case.pid, signal.SIGKILL), case.wait()))
        line = case.stdout.readline()
        self.assertTrue(line.startswith("{"), line + (case.stdout.read() if case.poll() is not None else ""))
        folder = Path(json.loads(line)["folder"])
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(lambda: stop_pids(case_processes(folder)))
        if sent is not None:
            self.assertTrue(case_processes(folder), "the case's supervisor wasn't running before the interrupt")
            os.killpg(case.pid, sent)
        try:
            status = case.wait(timeout=3)  # the runner's grace
        except subprocess.TimeoutExpired:
            os.killpg(case.pid, signal.SIGKILL)
            case.wait()
            self.fail(f"the case didn't end within the runner's grace: {case.stdout.read()[-1500:]}")
        case.stdout.close()
        self.assertTrue((folder / "record/state.json").is_file() and self.generation.is_dir(),
                        "the record or the install went: the supervisor's own exit could have stopped it")
        deadline = time.monotonic() + 10
        left = case_processes(folder)
        while left and time.monotonic() < deadline:
            time.sleep(0.5)
            left = case_processes(folder)
        self.assertEqual(left, [], f"the case ({mode}) left its supervisor running")
        return status, folder

    def test_an_interrupted_case_leaves_no_supervisor_running(self) -> None:
        """As the test runner stops a worker, whose own SIGTERM handler raises KeyboardInterrupt, which unittest lets
        past every cleanup: the case's supervisors are stopped first, then the worker's handler runs and the case
        ends inside the grace. The supervisor lives in a session of its own, outside the worker's group, so only the
        case can stop it; its folder, record and install all stay, so its own exit can't be what stops it."""
        status, _ = self.interrupted("runner", signal.SIGTERM)
        self.assertNotIn(status, (0, -signal.SIGKILL), "the case didn't end by the runner's interrupt")

    def test_a_hung_up_case_leaves_no_supervisor_running_and_ends_by_the_signal(self) -> None:
        status, _ = self.interrupted("default", signal.SIGHUP)
        self.assertEqual(status, -signal.SIGHUP, "the case didn't end as the signal would have ended it")

    def test_a_case_that_exits_with_its_case_live_leaves_no_supervisor_running(self) -> None:
        status, _ = self.interrupted("exit", None)
        self.assertEqual(status, 0)

    def test_an_interrupt_stops_the_live_cases_before_the_earlier_handler_runs(self) -> None:
        order = []
        earlier = lambda signum, frame: order.append(("earlier", signum))
        with mock.patch.object(run_delivery_tests, "stop_supervisors", lambda folder: order.append(("stop", folder))), \
                mock.patch.object(run_delivery_tests, "LIVE_CASES", [Path("/case-a"), Path("/case-b")]), \
                mock.patch.dict(run_delivery_tests._INTERRUPT_HANDLERS, {signal.SIGTERM: earlier}, clear=True):
            run_delivery_tests._interrupted(signal.SIGTERM, None)
        self.assertEqual(order, [("stop", Path("/case-a")), ("stop", Path("/case-b")), ("earlier", signal.SIGTERM)])

    def test_an_interrupt_with_no_earlier_handler_ends_as_the_signal_would(self) -> None:
        calls = []
        with mock.patch.object(run_delivery_tests, "stop_supervisors", lambda folder: calls.append(("stop", folder))), \
                mock.patch.object(run_delivery_tests, "LIVE_CASES", [Path("/case-a")]), \
                mock.patch.dict(run_delivery_tests._INTERRUPT_HANDLERS, {signal.SIGHUP: signal.SIG_DFL}, clear=True), \
                mock.patch.object(run_delivery_tests.signal, "signal", lambda *a: calls.append(("handler",) + a)), \
                mock.patch.object(run_delivery_tests.os, "kill", lambda *a: calls.append(("kill",) + a)):
            run_delivery_tests._interrupted(signal.SIGHUP, None)
        self.assertEqual(calls, [("stop", Path("/case-a")), ("handler", signal.SIGHUP, signal.SIG_DFL),
                                 ("kill", os.getpid(), signal.SIGHUP)])

    def test_watching_leaves_an_ignored_signal_ignored_and_registers_its_exit_hook_once(self) -> None:
        installed, hooks = {}, []
        dispositions = {signal.SIGTERM: signal.SIG_DFL, signal.SIGHUP: signal.SIG_IGN}
        with mock.patch.object(run_delivery_tests, "_WATCHING", []), \
                mock.patch.object(run_delivery_tests, "LIVE_CASES", []) as live, \
                mock.patch.dict(run_delivery_tests._INTERRUPT_HANDLERS, {}, clear=True), \
                mock.patch.object(run_delivery_tests.signal, "getsignal", dispositions.get), \
                mock.patch.object(run_delivery_tests.signal, "signal", lambda signum, h: installed.__setitem__(signum, h)), \
                mock.patch.object(run_delivery_tests.atexit, "register", hooks.append):
            run_delivery_tests.watch_case(Path("/case-a"))
            run_delivery_tests.watch_case(Path("/case-b"))
            self.assertEqual(installed, {signal.SIGTERM: run_delivery_tests._interrupted})
            self.assertEqual(hooks, [run_delivery_tests.stop_live_cases])
            self.assertEqual(live, [Path("/case-a"), Path("/case-b")])
            run_delivery_tests.forget_case(Path("/case-a"))
            self.assertEqual(live, [Path("/case-b")])
        # Both ignored: still one exit hook, and no handler.
        installed.clear(); hooks.clear()
        dispositions[signal.SIGTERM] = signal.SIG_IGN
        with mock.patch.object(run_delivery_tests, "_WATCHING", []), \
                mock.patch.object(run_delivery_tests, "LIVE_CASES", []), \
                mock.patch.dict(run_delivery_tests._INTERRUPT_HANDLERS, {}, clear=True), \
                mock.patch.object(run_delivery_tests.signal, "getsignal", dispositions.get), \
                mock.patch.object(run_delivery_tests.signal, "signal", lambda signum, h: installed.__setitem__(signum, h)), \
                mock.patch.object(run_delivery_tests.atexit, "register", hooks.append):
            run_delivery_tests.watch_case(Path("/case-a"))
            run_delivery_tests.watch_case(Path("/case-b"))
        self.assertEqual((installed, hooks), ({}, [run_delivery_tests.stop_live_cases]))

    def test_a_closed_fixture_is_no_longer_watched(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.assertIn(fx.tmp, run_delivery_tests.LIVE_CASES)
        fx.close()
        self.assertNotIn(fx.tmp, run_delivery_tests.LIVE_CASES)

    def test_stopping_a_cases_supervisors_survives_a_folder_or_a_lock_removed_mid_walk(self) -> None:
        """The merge queue removes a work checkout whenever it likes, so the cleanup's walk of the case's folder can
        meet a folder that is gone, a lock that goes between being listed and being read, or a lock half written. The
        walk goes on, and the supervisor its lock names is still stopped."""
        folder = Path(tempfile.mkdtemp(prefix="run-delivery-walk-"))
        self.addCleanup(shutil.rmtree, folder, True)
        doomed = folder / ".orchestration/work/checkouts/03-resolve"
        (doomed / "src").mkdir(parents=True)
        vanishing_lock = folder / ".orchestration/work/checkouts/04-check/flow-log/FX-9.supervisor.lock"
        vanishing_lock.parent.mkdir(parents=True)
        vanishing_lock.write_text(json.dumps({"pid": 4_000_000}))
        (folder / "old/flow-log").mkdir(parents=True)
        (folder / "old/flow-log/FX-8.supervisor.lock").write_text('{"pid": 12')  # half written
        lock = folder / "flow-log/FX-1.supervisor.lock"
        lock.parent.mkdir(parents=True)
        holder = subprocess.Popen([sys.executable, "-B", "-c", SUPERVISOR_STAND_IN, str(lock), "default"],
                                  stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(lambda: holder.poll() is None and (os.killpg(holder.pid, signal.SIGKILL), holder.wait()))
        self.assertEqual(holder.stdout.readline().strip(), "holding")
        scandir, real_open = os.scandir, open

        def vanishing(path=".", *args):
            if isinstance(path, (str, os.PathLike)) and Path(path) == doomed and doomed.exists():
                with mock.patch("os.scandir", scandir):
                    shutil.rmtree(doomed)  # the queue removes it between the walk finding it and listing it
            return scandir(path, *args)

        def opening(file, *args, **kwargs):
            if isinstance(file, (str, os.PathLike)) and Path(file) == vanishing_lock and vanishing_lock.exists():
                vanishing_lock.unlink()  # listed by the walk, gone by the time it is read
            return real_open(file, *args, **kwargs)
        with mock.patch("os.scandir", vanishing), mock.patch("builtins.open", opening):
            stop_supervisors(folder)
        self.assertFalse(doomed.exists() or vanishing_lock.exists(), "the walk never reached what it was to lose")
        holder.wait(timeout=10)
        holder.stdout.close()
        self.assertFalse(alive(holder.pid), "the supervisor outlived its case's cleanup")

    # -- the supervisor exits once what it serves is gone --------------------------------------------------------------

    def test_starting_the_supervisor_lets_its_handle_go_without_a_resource_warning(self) -> None:
        """lead-init starts the supervisor to outlive it and never waits for it: with every ResourceWarning an error,
        as the suite's own sensor runs, it still ends with no warning that the subprocess is still running."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        fx.env["PYTHONWARNINGS"] = "error::ResourceWarning"
        self.started(fx)  # its command's output carries no traceback, or the fixture fails it
        log = self.supervisor_log(fx)
        self.assertNotIn("ResourceWarning", log)

    def test_a_supervisor_whose_record_is_removed_exits_on_its_own(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx)
        remove_live_record(fx.tmp / "record")
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit once its record is gone", 30)
        self.assertEqual([c["pid"] for c in recorded["children"] if alive(c["pid"])], [], "its children outlived it")
        self.assertIn("supervisor: stopping: its record", self.supervisor_log(fx))

    def test_a_record_folder_left_or_made_again_without_its_state_still_counts_as_gone(self) -> None:
        """A removal that leaves the folder (a file written into it as it went), or a writer that makes it again: the
        record is its state file, not its folder."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx)
        remove_live_record(fx.tmp / "record")
        (fx.tmp / "record/views").mkdir(parents=True)
        (fx.tmp / "record/state.lock").write_text("")
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit once its record's state is gone", 30)
        self.assertIn("supervisor: stopping: its record", self.supervisor_log(fx))

    def test_a_supervisor_whose_install_is_removed_exits_on_its_own_and_writes_nothing_back(self) -> None:
        install = Path(tempfile.mkdtemp(prefix="run-delivery-own-install-"))
        self.addCleanup(shutil.rmtree, install, True)
        generation = install / "generation"
        shutil.copytree(self.generation, generation, symlinks=True)
        fx = Fixture(generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx)
        needs = fx.tmp / "record/needs-you.json"
        wait_for(lambda: needs.exists() and json.loads(needs.read_text()).get("running"), "a pass's needs list")
        shutil.rmtree(generation)
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit once its install is gone", 30)
        self.assertEqual([c["pid"] for c in recorded["children"] if alive(c["pid"])], [], "its children outlived it")
        self.assertTrue((fx.tmp / "record/state.json").is_file(), "the record went too")
        self.assertIn("supervisor: stopping: its install", self.supervisor_log(fx))
        # A supervisor that stops serving writes no record back: not even the word that it isn't running.
        self.assertTrue(json.loads(needs.read_text()).get("running"), "it wrote its record back as it stopped")

    def copied_install(self) -> Path:
        install = Path(tempfile.mkdtemp(prefix="run-delivery-own-install-"))
        self.addCleanup(shutil.rmtree, install, True)
        shutil.copytree(self.generation, install / "generation", symlinks=True)
        return install / "generation"

    def gone_mid_pass(self, generation: Path, what: str) -> subprocess.CompletedProcess:
        """Run a supervisor whose install or repository goes mid-pass, and check that its live view went with it; or,
        for "unreadable", that it stayed, as it does whenever a supervisor ends with everything in place."""
        fx = Fixture(generation, self.receipt)
        self.addCleanup(fx.close)
        setup_delivery(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        done = subprocess.run([sys.executable, "-B", "-c", GONE_MID_PASS, str(fx.tool.parent), what], cwd=fx.main,
                              env=running(fx), capture_output=True, text=True, timeout=120)
        views = [child["pid"] for child in lock_of(fx)["children"] if child["name"] == "live"]
        self.addCleanup(stop_pids, [f"{pid} recorded" for pid in views])
        self.assertEqual(len(views), 1, done.stdout + done.stderr)
        kept = what == "unreadable"
        self.assertIs((generation if what == "install" else fx.main).exists(), kept)
        self.assertIs(alive(views[0]), kept, f"the live view: {done.stdout}{done.stderr}")
        return done

    def test_an_install_removed_before_a_steps_first_import_leaves_no_live_view_running(self) -> None:
        """The step's import fails, and the supervisor still finds the install gone and stops what it serves."""
        done = self.gone_mid_pass(self.copied_install(), "install")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("supervisor: stopping: its install", done.stdout)

    def test_a_repository_removed_outside_any_step_leaves_no_live_view_running(self) -> None:
        """The pass ends in an error no step guards, and the supervisor still looks, as it exits, for what it serves."""
        done = self.gone_mid_pass(self.generation, "repository")
        self.assertIn("FileNotFoundError", done.stderr)
        self.assertIn("supervisor: stopping: its record", done.stdout)
        self.assertNotIn("the final", done.stdout, "it wrote to a record that is gone")

    def test_a_look_that_fails_at_the_exit_hides_no_earlier_error_and_stops_nothing(self) -> None:
        done = self.gone_mid_pass(self.generation, "unreadable")
        self.assertEqual(done.stderr.strip().splitlines()[-1], "RuntimeError: what ended the pass", done.stderr)
        self.assertNotIn("PermissionError", done.stderr)
        self.assertNotIn("supervisor: stopping:", done.stdout)

    def test_a_module_missing_from_an_install_still_there_fails_its_step_and_ends_nothing(self) -> None:
        generation = self.copied_install()
        (generation / "skills/delivery-views/scripts/program_state.py").unlink()
        fx = Fixture(generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx)
        wait_for(lambda: len(passes(fx)) >= 2 or not alive(recorded["pid"]), "a second pass")
        self.assertTrue(alive(recorded["pid"]), self.supervisor_log(fx))
        self.assertEqual([entry["card"] for entry in passes(fx)[:2]], ["failed: No module named 'program_state'"] * 2)
        self.assertEqual([c["name"] for c in recorded["children"] if not alive(c["pid"])], [])

    def test_a_module_missing_as_a_pass_reads_its_close_fails_the_close_and_the_pass_is_logged(self) -> None:
        result = self.one_pass("close")
        self.assertEqual((result["returned"], result["logged"]), (False, 1), result)
        self.assertEqual(result["close"], "failed: No module named 'module_missing_at_close'")

    # Imported once in the supervisor, by a pass's last step (the card), so it raises in the middle of the first
    # pass: having removed what REMOVES names first, the install it runs from or its record's state file. lead-init
    # imports it too, before it starts the supervisor, and is left alone; there it stands in for nothing.
    PASS_RAISES = """\
import os, shutil, sys
from pathlib import Path
if "lead-run" in sys.argv:
    if REMOVES == "install":
        shutil.rmtree(Path(__file__).resolve().parents[3])
    elif REMOVES:
        os.unlink(REMOVES)
    raise RuntimeError("the pass raised mid-way")
"""

    def raising_pass(self, removes: str | None) -> tuple[Fixture, dict, Path, Path, str]:
        """A supervisor of its own install whose first pass raises in its last step, having first removed that
        install ("install"), its record's state file ("record") or nothing (None): the case, its lock as recorded,
        the install, the planted module and what it replaced."""
        install = Path(tempfile.mkdtemp(prefix="run-delivery-own-install-"))
        self.addCleanup(shutil.rmtree, install, True)
        generation = install / "generation"
        shutil.copytree(self.generation, generation, symlinks=True)
        planted = generation / "skills/delivery-views/scripts/program.py"
        original = planted.read_text()
        fx = Fixture(generation, self.receipt)
        self.addCleanup(fx.close)
        target = str(fx.tmp / "record/state.json") if removes == "record" else removes
        planted.write_text(f"REMOVES = {target!r}\n" + self.PASS_RAISES)
        recorded = self.started(fx)
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit once its pass raised", 30)
        self.assertIn("the pass raised mid-way", self.supervisor_log(fx))
        return fx, recorded, generation, planted, original

    def test_a_pass_that_raises_once_its_install_is_removed_still_stops_the_view_and_writes_nothing_back(self) -> None:
        # Guards against a supervisor whose pass raised because its install went under it, before lose() saw the
        # loss: its view, which no supervisor can adopt from a removed install, outlived it.
        fx, recorded, generation, _, _ = self.raising_pass("install")
        self.assertFalse(generation.exists())
        view = [child["pid"] for child in recorded["children"] if child["name"] == "live"]
        self.assertEqual(len(view), 1, recorded)
        # Stopped and reaped before the supervisor exits, so it is gone at once.
        self.assertEqual([pid for pid in view if alive(pid)], [], "the view outlived its supervisor")
        self.assertIn("supervisor: stopping: its install", self.supervisor_log(fx))
        needs = json.loads((fx.tmp / "record/needs-you.json").read_text())
        self.assertTrue(needs.get("running"), "it wrote its record back as it stopped")

    def test_a_pass_that_raises_with_its_install_present_leaves_the_view_for_the_next_supervisor(self) -> None:
        # Guards against stopping a view on any raised pass: with its record and install still there, the next
        # supervisor adopts it, as after any crash.
        fx, recorded, generation, planted, original = self.raising_pass(None)
        view = next(child["pid"] for child in recorded["children"] if child["name"] == "live")
        self.assertTrue(alive(view), "a pass that raised with its install present stopped the view")
        self.assertNotIn("supervisor: stopping:", self.supervisor_log(fx))
        planted.write_text(original)
        code, out = fx.flow("lead-run", "--resume", cwd=fx.main, env=running(fx))
        self.assertEqual(code, 0, out)
        resumed = lock_of(fx)
        self.addCleanup(stop_pids, [f"{resumed['pid']} recorded"])
        self.addCleanup(stop_and_wait, fx)
        self.assertNotEqual(resumed["pid"], recorded["pid"])
        supervisor_log_with(fx, f"adopted the live view (pid {view})")

    def test_a_pass_that_raises_once_its_record_is_removed_still_stops_the_view(self) -> None:
        # Guards against the same orphan when the record goes under a raising pass: no supervisor can adopt a view
        # whose record is gone, so it is stopped too.
        fx, recorded, generation, _, _ = self.raising_pass("record")
        self.assertTrue(generation.exists())
        self.assertFalse((fx.tmp / "record/state.json").exists())
        view = [child["pid"] for child in recorded["children"] if child["name"] == "live"]
        self.assertEqual(len(view), 1, recorded)
        self.assertEqual([pid for pid in view if alive(pid)], [], "the view outlived its supervisor")
        self.assertIn("supervisor: stopping: its record", self.supervisor_log(fx))

    # Read by a pass's card step, which takes a ValueError as no program here, so the pass returns as it should,
    # having asked the supervisor to stop. A release is applied under it once that pass is over, as its stop begins:
    # `.agent-skills/current` moved to another generation and the receipt naming that one, as the lifecycle does.
    STOP_AND_MOVE = """\
import os, sys
from pathlib import Path
if "lead-run" in sys.argv and not Path(STOP).exists():
    Path(STOP).write_text("")
    supervisor = sys.modules["__main__"].Supervisor
    stop_children = supervisor.stop_children
    def applied_as_it_stops(self):
        for path in RECEIPTS:
            Path(path).write_text(MOVED)
        swap = Path(POINTER + ".next")
        swap.symlink_to(APPLIED)
        os.replace(swap, POINTER)
        supervisor.stop_children = stop_children
        return stop_children(self)
    supervisor.stop_children = applied_as_it_stops
raise ValueError("no program here")
"""

    def release_applied_in_a_pass(self, does: str) -> tuple[Fixture, Path]:
        """A case, and the generation a release moves its install to, once a pass's card step runs ``does``, which is
        handed the paths and the receipt that move it."""
        install = Path(tempfile.mkdtemp(prefix="run-delivery-own-install-"))
        self.addCleanup(shutil.rmtree, install, True)
        generation = install / "generation"
        shutil.copytree(self.generation, generation, symlinks=True)
        name = "f" * 64
        applied = install / "generations" / name
        shutil.copytree(self.generation, applied, symlinks=True)
        fx = Fixture(generation, self.receipt)
        self.addCleanup(fx.close)
        receipt = json.loads((fx.main / ".agent-skills/active.json").read_text())
        moved = {**receipt, "generation": name, "previous": {key: receipt[key] for key in ("files", "generation",
                                                                                          "release")}}
        planted = generation / "skills/delivery-views/scripts/program.py"
        planted.write_text(f"STOP = {str(fx.tmp / 'flow-log/FX-1.supervisor.stop')!r}\n"
                           f"RECEIPTS = {[str(fx.main / '.agent-skills/active.json')]!r}\n"
                           f"MOVED = {json.dumps(moved, indent=2) + chr(10)!r}\n"
                           f"POINTER = {str(fx.main / '.agent-skills/current')!r}\n"
                           f"APPLIED = {str(applied)!r}\n"
                           f"RECORD = {str(fx.tmp / 'record/state.json')!r}\n" + does)
        return fx, applied

    def test_a_stop_asked_while_a_release_is_applied_is_not_started_again_on_it(self) -> None:
        # Guards against re-checking what a supervisor lost on every exit: one whose stop was asked would then see
        # a release applied as it stopped and start again on it, undoing the stop.
        fx, applied = self.release_applied_in_a_pass(self.STOP_AND_MOVE)
        recorded = self.started(fx)
        # A supervisor started again on the applied generation keeps its pid: it execs.
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to stop as it was asked", 30)
        self.assertEqual((fx.main / ".agent-skills/current").resolve(), applied.resolve())
        log = self.supervisor_log(fx)
        self.assertNotIn("now resolves to", log)
        self.assertNotIn("supervisor: stopping:", log)
        # Stopped as asked, and no supervisor took the lock after it.
        status = json.loads((fx.tmp / "record/supervisor.json").read_text())
        self.assertEqual((status["pid"], status["state"]), (recorded["pid"], "stopped"), status)
        self.assertEqual(lock_of(fx).get("startedAt"), recorded["startedAt"])

    # As STOP_AND_MOVE, but what goes as its stop begins is the record.
    STOP_AND_LOSE = """\
import os, sys
from pathlib import Path
if "lead-run" in sys.argv and not Path(STOP).exists():
    Path(STOP).write_text("")
    supervisor = sys.modules["__main__"].Supervisor
    stop_children = supervisor.stop_children
    def lost_as_it_stops(self):
        os.unlink(RECORD)
        supervisor.stop_children = stop_children
        return stop_children(self)
    supervisor.stop_children = lost_as_it_stops
raise ValueError("no program here")
"""

    def test_a_stop_asked_whose_record_goes_as_it_begins_still_stops_the_view_and_writes_nothing_back(self) -> None:
        # Guards against looking only after a pass that raised: no supervisor can adopt a view whose record is gone.
        fx, _ = self.release_applied_in_a_pass(self.STOP_AND_LOSE)
        recorded = self.started(fx)
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to stop as it was asked", 30)
        self.assertIn("supervisor: stopping: its record", self.supervisor_log(fx))
        [view] = [child["pid"] for child in recorded["children"] if child["name"] == "live"]
        self.assertFalse(alive(view), "the view outlived its supervisor")
        self.assertFalse((fx.tmp / "record/state.json").exists())
        needs = json.loads((fx.tmp / "record/needs-you.json").read_text())
        self.assertTrue(needs.get("running"), "it wrote its record back as it stopped")

    MOVE_AND_RAISE = """\
import os, sys
from pathlib import Path
if "lead-run" in sys.argv:
    for path in RECEIPTS:
        Path(path).write_text(MOVED)
    swap = Path(POINTER + ".next")
    swap.symlink_to(APPLIED)
    os.replace(swap, POINTER)
    raise RuntimeError("the pass raised mid-way")
"""

    def test_a_pass_that_raises_once_a_release_is_applied_leaves_the_view_running(self) -> None:
        # Guards against stopping the view for a start on the new release that never comes: the error ends the process.
        fx, applied = self.release_applied_in_a_pass(self.MOVE_AND_RAISE)
        recorded = self.started(fx)
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit once its pass raised", 30)
        self.assertEqual((fx.main / ".agent-skills/current").resolve(), applied.resolve())
        log = self.supervisor_log(fx)
        self.assertIn("the pass raised mid-way", log)
        self.assertNotIn("now resolves to", log)
        [view] = [child["pid"] for child in recorded["children"] if child["name"] == "live"]
        self.assertTrue(alive(view), "the view was stopped, and nothing starts another")

    def test_a_supervisor_stops_waiting_for_its_next_pass_once_its_record_is_gone(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx, pass_seconds=60)
        wait_for(lambda: passes(fx), "the first pass")
        removed = time.monotonic()
        remove_live_record(fx.tmp / "record")
        wait_for(lambda: not alive(recorded["pid"]), "the supervisor to exit while it waits for its next pass", 15)
        self.assertLess(time.monotonic() - removed, 15, "it waited out its pass interval")

    def one_pass(self, removed_in: str) -> dict:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        setup_delivery(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        done = sh(sys.executable, "-B", "-c", ONE_PASS, fx.tool.parent, removed_in, cwd=fx.main, env=fx.env)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_a_pass_takes_no_further_step_once_its_record_goes_mid_pass(self) -> None:
        result = self.one_pass("reconcile")
        self.assertEqual(result["ran"], ["reconcile"], "a step ran after the record was gone")
        self.assertEqual((result["returned"], result["logged"]), (False, 0), result)
        self.assertIn("its record", result["lost"])

    def test_a_pass_whose_record_goes_in_its_last_step_logs_no_pass(self) -> None:
        result = self.one_pass("latest")
        self.assertEqual(result["ran"][-1], "latest", result)
        self.assertEqual((result["returned"], result["logged"]), (False, 0), "the pass was logged over a lost record")

    def test_a_pass_with_its_record_kept_runs_every_step_and_is_logged(self) -> None:
        result = self.one_pass("none")
        self.assertEqual(result["ran"], ["reconcile", "cleanup", "fullHealth", "finish", "laneChanges", "starts", "publish", "needs",
                                         "render", "latest"], result)
        self.assertEqual((result["returned"], result["logged"], result["lost"]), (False, 1, None), result)

    def test_a_supervisor_with_its_record_and_install_keeps_running(self) -> None:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        recorded = self.started(fx)
        wait_for(lambda: len(passes(fx)) >= 3, "three passes")
        self.assertTrue(alive(recorded["pid"]), "the supervisor stopped with its record and install in place")
        self.assertEqual(lock_of(fx)["pid"], recorded["pid"])
        self.assertNotIn("supervisor: stopping", self.supervisor_log(fx))


# The lead's suite, as a fixture binding's fullHealth runs it: it logs what it saw, then passes, fails, exits 3 for its
# budget, or waits on a gate file the test controls. FX_SUITE_MODE names a file holding the mode.
SUITE = r'''
import json, os, pathlib, sys, time
mode_file = pathlib.Path(os.environ["FX_SUITE_MODE"])
mode = mode_file.read_text().strip() if mode_file.exists() else "pass"
one = pathlib.Path("src/one.txt")
with open(os.environ["FX_SUITE_LOG"], "a") as log:
    log.write(json.dumps({"cwd": os.getcwd(), "args": sys.argv[1:], "pid": os.getpid(),
                          "prepared": pathlib.Path("prepared.txt").exists(),
                          "progress": os.environ.get("RUN_DELIVERY_SUITE_PROGRESS"),
                          "claim": os.environ.get("AGENT_SKILLS_MACHINE_CLAIM")}) + "\n")
if mode == "wait":
    # A worker of its own, as a real suite starts: only a stop of the run's whole group reaches it.
    import subprocess
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    gate = pathlib.Path(os.environ["FX_SUITE_GATE"])
    pathlib.Path(str(gate) + ".worker").write_text(str(worker.pid))
    pathlib.Path(str(gate) + ".started").write_text(str(os.getpid()))
    while not gate.exists():
        time.sleep(0.05)
    worker.kill()
if mode == "slow":
    # A run that takes measurable time, so its recorded seconds can be told from a constant.
    time.sleep(0.3)
if mode in ("vitest", "bun", "direct", "pattern", "missing"):
    # Three checks, the third failing, writing the reports the mode names into reports/: a recorded Vitest or Bun
    # report for web and a clean one for api, one check-failures/1 file for both, or none; pattern prints failing ids.
    reports, source = pathlib.Path("reports"), pathlib.Path(os.environ.get("FX_REPORTS", "."))
    reports.mkdir(exist_ok=True)
    print("check one: ok")
    print("x" * 3000)
    print("check two: ok")
    print("check three: FAIL")
    if mode in ("vitest", "bun"):
        (reports / "web.xml").write_bytes((source / (mode + ".xml")).read_bytes())
        (reports / "api.xml").write_text('<testsuite name="api"><testcase classname="api" name="test_fine"/></testsuite>')
    if mode == "direct":
        (reports / "all.json").write_text(json.dumps({"version": "check-failures/1", "checks": {
            "web": {"failures": [{"id": "web.sum.test_negative", "message": "expected -2"}],
                    "totals": {"ran": 4, "failed": 1, "skipped": 0}},
            "api": {"failures": []}}}))
    if mode == "pattern":
        print("FAIL: tests.test_web.Sum.test_negative boom")
        print("RERUN tests.test_api.Api.test_slow")
    print("Error: the last error line")
    sys.exit(1)
if mode == "fails":
    # Fails naming each test the ids file beside the mode file lists, as the binding's failure pattern reads them.
    for test in pathlib.Path(str(mode_file) + ".ids").read_text().split():
        print("FAIL: " + test)
    sys.exit(1)
print("x" * 3000)
print("src/one.txt reads:", one.read_text().strip() if one.exists() else "(absent)")
sys.exit({"pass": 0, "fail": 1, "budget": 3, "wait": 0, "slow": 0}[mode])
'''

# The prepare step: it marks the checkout prepared and makes the interpreter the suite's argv starts with, a stub that
# exists only in a checkout this step ran in, and reports the version FX_STUB_VERSION gives, or none.
PREP = r'''
import os, pathlib, sys, time
mode_file = pathlib.Path(os.environ["FX_PREP_MODE"])
mode = mode_file.read_text().strip() if mode_file.exists() else ""
if mode == "fail":
    print("the prepare step fails")
    sys.exit(1)
if mode == "stale":
    # A report left at a declared path before the run, which the run must never read as its own.
    pathlib.Path("reports").mkdir(exist_ok=True)
    pathlib.Path("reports/web.xml").write_text('<testsuite><testcase classname="stale" name="test_old"><failure/></testcase></testsuite>')
if mode == "hang":
    # A prepare step that starts a child of its own and is stopped while it waits.
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    gate = pathlib.Path(os.environ["FX_SUITE_GATE"])
    pathlib.Path(str(gate) + ".prep-child").write_text(str(child.pid))
    while not gate.exists():
        time.sleep(0.05)
pathlib.Path("prepared.txt").write_text("prepared\n")
stub = pathlib.Path("gen/python")
stub.parent.mkdir(exist_ok=True)
version = os.environ.get("FX_STUB_VERSION", "Python 3.99.1")
said = f"echo '{version}'" if version else "true"
stub.write_text(f'#!/bin/sh\nif [ "$1" = "--version" ]; then {said}; exit 0; fi\nexec "{sys.executable}" "$@"\n')
stub.chmod(0o755)
'''


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LeadSuiteTests(unittest.TestCase):
    """Decisions 24 and 25: lead-suite runs the binding's fullHealth, after its prepare steps, in a detached checkout of
    one commit under the binding's work folder, removes it, and appends one line to the flow log's suite.jsonl."""

    run_quietly = True
    setUpClass = classmethod(SupervisorPassTests.setUpClass.__func__)

    def fixture(self, flakes: bool = False) -> Fixture:
        """With ``flakes``, a delivery that rejoins main, whose failure pattern names tests and whose catalogue's
        tests.test_flaky reads src/reads/: its module and that path are on main, where the delivery's range starts."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        m = fx.main
        (m / "tools/suite.py").write_text(SUITE)
        (m / "tools/prep.py").write_text(PREP)
        bound = m / ".agents/orchestration.json"
        binding = json.loads(bound.read_text())
        binding["fullHealth"] = ["gen/python", "-B", "tools/suite.py"]
        if flakes:
            binding["checkOutput"] = {"failurePattern": r"^FAIL: (?P<id>\S+)"}
            binding["selection"] = {"lead": True, "catalogue": [
                {"id": "tests.test_flaky", "argv": [sys.executable, "-c", "pass"], "cwd": ".", "reasons": ["flaky"],
                 "prerequisites": []}], "readers": [{"paths": ["src/reads/**"], "checks": ["tests.test_flaky"]}]}
            for name in ("tests/test_flaky.py", "src/reads/input.txt"):
                (m / name).parent.mkdir(parents=True, exist_ok=True)
                (m / name).write_text("first\n")
            path.write_text(json.dumps({**json.loads(path.read_text()), "integrationTarget": "main"}, indent=2))
        bound.write_text(json.dumps(binding, indent=2))
        conf_path = m / ".agents/run-delivery.json"
        conf = json.loads(conf_path.read_text())
        conf.setdefault("review", {})["prepare"] = [[sys.executable, "-B", "tools/prep.py"]]
        conf_path.write_text(json.dumps(conf, indent=2))
        commit(m, "FX-1: the lead's suite")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        if flakes:
            sh("git", "push", "-q", "origin", "feature/FX-1:main", cwd=m)
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        fx.env.update(FX_SUITE_LOG=str(fx.tmp / "suite-runs.jsonl"), FX_SUITE_MODE=str(fx.tmp / "suite-mode"),
                      FX_SUITE_GATE=str(fx.tmp / "suite-gate"), FX_PREP_MODE=str(fx.tmp / "prep-mode"))
        return fx

    def pid_in(self, path: Path) -> int:
        """A pid a fixture process wrote, which the case stops by that pid if it is still alive when the case ends."""
        pid = int(wait_for(lambda: path.exists() and path.read_text(), f"{path.name} to be written"))
        self.addCleanup(lambda: alive(pid) and os.kill(pid, signal.SIGKILL))
        return pid

    def lines(self, fx: Fixture) -> list[dict]:
        log = fx.tmp / "flow-log/FX-1.suite.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def runs(self, fx: Fixture) -> list[dict]:
        log = fx.tmp / "suite-runs.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def suite_checkouts(self, fx: Fixture) -> list[str]:
        """The repository's worktrees under the work folder's suite folder, and whatever is left in that folder."""
        folder = fx.main / ".orchestration/work/suite"
        listed = sh("git", "worktree", "list", "--porcelain", cwd=fx.main).stdout
        return [line for line in listed.splitlines() if "/suite/" in line] + (
            [str(p) for p in folder.iterdir()] if folder.exists() else [])

    def remote_head(self, fx: Fixture) -> str:
        return sh("git", "ls-remote", "origin", "refs/heads/feature/FX-1", cwd=fx.main).stdout.split()[0]

    def background(self, fx: Fixture, *argv: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-B", str(fx.tool), "lead-suite", *argv], cwd=fx.main, env=fx.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        return proc

    def test_a_run_at_a_commit_is_that_commit_s_whatever_the_lead_s_checkout_does_and_leaves_one_line_a_run(self) -> None:
        fx = self.fixture()
        ledger = case_machine(fx, 4)
        m = fx.main
        at = self.remote_head(fx)
        (fx.tmp / "suite-mode").write_text("wait")
        proc = self.background(fx, "--at", at)
        wait_for(lambda: (fx.tmp / "suite-gate.started").exists(), "the suite to start")
        # Its folder names the run, so a checkout the run leaves can be told from one still in use.
        [owner] = list((m / ".orchestration/work/suite").glob("*/owner.json"))
        written = json.loads(owner.read_text())
        self.assertEqual({k: v for k, v in written.items() if k not in ("startedAt", "pidStarted")},
                         {"pid": proc.pid, "commit": at})
        # And when that pid started, so a pid another process takes later reads as a run that has ended.
        lstart = sh("ps", "-o", "lstart=", "-p", str(proc.pid), env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
        self.assertEqual(written["pidStarted"], lstart.stdout.strip())
        # It names where the suite keeps its progress, beside the record, started for this commit and not final.
        progress = Path(self.runs(fx)[-1]["progress"])
        self.assertEqual(progress.name, "suite-progress.json")
        self.assertTrue((progress.parent / "state.json").exists(), "not beside the record")
        self.assertEqual(json.loads(progress.read_text()), {"version": "suite-progress/1", "commit": at, "final": False})
        # The lead edits and commits in its own checkout while the run goes on: the run is the commit's.
        (m / "src/one.txt").write_text("edited under the run\n")
        commit(m, "FX-1: an edit under the suite")
        (fx.tmp / "suite-gate").write_text("go")
        out, _ = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, 0, out)
        [ran] = self.runs(fx)
        checkout = Path(ran["cwd"])
        self.assertEqual(checkout.parent.parent.resolve(), (m / ".orchestration/work/suite").resolve(), ran)
        self.assertTrue(ran["prepared"], "the prepare steps didn't run in the checkout before the argv")
        # Its end marks the progress final; a suite that wrote none still has the commit's.
        self.assertEqual(json.loads(progress.read_text()), {"version": "suite-progress/1", "commit": at, "final": True})
        self.assertFalse(checkout.exists(), "the run's checkout outlived it")
        self.assertEqual(self.suite_checkouts(fx), [])
        [line] = self.lines(fx)
        self.assertEqual((line["commit"], line["result"], line["exit"]), (at, "passed", 0), line)
        self.assertEqual(line["argv"], ["gen/python", "-B", "tools/suite.py"])
        self.assertNotIn("edited under the run", line["output"])
        self.assertIn("src/one.txt reads:", line["output"])
        self.assertGreater(line["seconds"], 0)
        # The output's tail: its last line, past 3000 characters of other output.
        self.assertTrue(line["output"].rstrip().splitlines()[-1].startswith("src/one.txt reads: "), line["output"][-200:])
        self.assertEqual(line["platform"], platform.platform())
        # The interpreter the argv ran, asked of its first element in the checkout: the stub only that checkout had.
        self.assertEqual(line["interpreter"], "Python 3.99.1")
        # No --at: the remote's base head as it is now, moved from another clone, not the lead checkout's own head,
        # which is a commit ahead, nor its tracking ref; a second line, the first unchanged.
        moved = declare(fx, "landed elsewhere\n", path="src/elsewhere.txt")
        self.assertNotIn(sh("git", "rev-parse", "HEAD", cwd=m).stdout.strip(), (at, moved))
        (fx.tmp / "suite-mode").write_text("pass")
        # The machine full, the run steps off its wait with --now --why, which is recorded and journaled.
        holder = ledger.acquire("run", "holder", label="holder", slots=4)
        code, out = fx.flow("lead-suite", "--now", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("--now needs --why", out)
        try:
            code, out = fx.flow("lead-suite", "--now", "--why", "the lead's own call", cwd=m,
                                env={**fx.env, "FX_STUB_VERSION": ""})
        finally:
            holder.release()
        self.assertEqual(code, 0, out)
        claims = [(e["event"], e["kind"], e["subject"], e.get("admittedBy"), e.get("why")) for e in ledger.read_history()
                  if e.get("subject") == "lead-suite"]
        self.assertEqual(claims, [("admitted", "suite", "lead-suite", "capacity", None),
                                  ("override", "suite", "lead-suite", "now", "the lead's own call")])
        # Each run's argv saw the claim it was admitted under, by its id, so what it starts claims inside it.
        admitted = [e["claim"] for e in ledger.read_history() if e.get("subject") == "lead-suite"]
        self.assertEqual(len(set(admitted)), 2, admitted)
        self.assertEqual([run["claim"] for run in self.runs(fx)], admitted)
        self.assertEqual(kinds(fx, "decision.recorded")[-1]["data"],
                         {"text": f"ran lead-suite at {moved[:10]} at once, stepping off the machine's wait",
                          "why": "the lead's own call"})
        [cost] = [e for e in ledger.costs()["entries"] if (e["kind"], e["subject"]) == ("suite", "lead-suite")]
        self.assertEqual([run["result"] for run in cost["passed"]], ["passed", "passed"])
        first, second = self.lines(fx)
        self.assertEqual(first, line)
        self.assertEqual(second["commit"], moved)
        self.assertIsNone(second["interpreter"], second)
        self.assertIn("gen/python --version printed no version", second["interpreterUnread"])

    def test_extra_arguments_a_budget_exit_and_a_failure_each_exit_non_zero_with_their_line(self) -> None:
        fx = self.fixture()
        ledger = case_machine(fx, 4)
        (fx.tmp / "suite-mode").write_text("budget")
        code, out = fx.flow("lead-suite", "--", "--budget", "tests/suite-budget.json", cwd=fx.main)
        self.assertEqual(code, 3, out)
        [budget] = self.lines(fx)
        self.assertEqual(budget["argv"], ["gen/python", "-B", "tools/suite.py", "--budget", "tests/suite-budget.json"])
        self.assertEqual(self.runs(fx)[-1]["args"], ["--budget", "tests/suite-budget.json"])
        self.assertEqual((budget["result"], budget["exit"]), ("failed", 3), budget)
        (fx.tmp / "suite-mode").write_text("fail")
        code, out = fx.flow("lead-suite", cwd=fx.main)
        self.assertEqual(code, 1, out)
        self.assertEqual([(line["result"], line["exit"]) for line in self.lines(fx)], [("failed", 3), ("failed", 1)])
        # Neither failed run is a pass the machine's estimate would read.
        [cost] = [e for e in ledger.costs()["entries"] if (e["kind"], e["subject"]) == ("suite", "lead-suite")]
        self.assertEqual(([run["result"] for run in cost["failed"]], cost["passed"]), (["failed", "failed"], []))
        self.assertEqual(self.suite_checkouts(fx), [])
        self.assertFalse(Path(self.runs(fx)[-1]["cwd"]).exists())
        # A short --at is recorded as the commit it resolves to.
        at = self.remote_head(fx)
        (fx.tmp / "suite-mode").write_text("pass")
        code, out = fx.flow("lead-suite", "--at", at[:8], cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines(fx)[-1]["commit"], at)
        # A failed prepare step fails the run: it writes its line, with no version asked, and leaves no checkout.
        (fx.tmp / "prep-mode").write_text("fail")
        code, out = fx.flow("lead-suite", cwd=fx.main)
        self.assertEqual(code, 1, out)
        failed = self.lines(fx)[-1]
        self.assertEqual((failed["result"], failed["exit"], failed["interpreter"]), ("unreadable", 1, None), failed)
        self.assertIn("the prepare step", failed["output"])
        self.assertIn("before its interpreter was asked", failed["interpreterUnread"])
        self.assertEqual(self.suite_checkouts(fx), [])
        (fx.tmp / "prep-mode").unlink()
        runs, lines = len(self.runs(fx)), len(self.lines(fx))
        # A commit that does not exist is refused before any checkout is made.
        code, out = fx.flow("lead-suite", "--at", "f" * 40, cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn(f"{'f' * 40} is no commit", out)
        self.assertEqual((len(self.runs(fx)), len(self.lines(fx))), (runs, lines))
        # A suite past the binding's fullHealth timeout fails, and its line keeps the version already read. The bound
        # also holds each prepare step, so it leaves a busy machine room for one before the suite waits past it.
        bound = fx.main / ".agents/orchestration.json"
        bound.write_text(json.dumps({**json.loads(bound.read_text()), "fullHealthTimeoutSeconds": 10}, indent=2))
        commit(fx.main, "FX-1: a short fullHealth timeout")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        (fx.tmp / "suite-mode").write_text("wait")
        for name in ("suite-gate.started", "suite-gate.worker"):
            (fx.tmp / name).unlink(missing_ok=True)
        code, out = fx.flow("lead-suite", cwd=fx.main)
        self.assertEqual(code, 1, out)
        worker = self.pid_in(fx.tmp / "suite-gate.worker")
        wait_for(lambda: not alive(worker), "the timed-out suite's worker to stop with its group")
        timed_out = self.lines(fx)[-1]
        self.assertEqual((timed_out["result"], timed_out["interpreter"]), ("failed", "Python 3.99.1"), timed_out)
        self.assertIn("took longer than 10s and was stopped", timed_out["output"])
        self.assertNotIn("interpreterUnread", timed_out)
        self.assertEqual(self.suite_checkouts(fx), [])

    def test_a_run_whose_only_failures_are_known_flakes_is_flaky_exits_0_and_any_other_failure_holds(self) -> None:
        fx = self.fixture(flakes=True)
        m, flaky = fx.main, "tests.test_flaky.Case.test_a"
        (fx.tmp / "suite-mode").write_text("fails")
        failing = fx.tmp / "suite-mode.ids"
        integration = lambda: [e for e in record(fx)["journal"] if e["kind"] == "integration.suite"]

        def declared(*tests: str) -> None:
            code, out = fx.flow("lead-flake", "--check", "tests.test_flaky", "--ref", "FLAKE-1",
                                *(item for test in tests for item in ("--test", test)), cwd=m)
            self.assertEqual(code, 0, out)

        def held(why: str, *ids: str) -> None:
            failing.write_text("\n".join(ids or [flaky]))
            code, out = fx.flow("lead-suite", cwd=m)
            self.assertEqual(code, 1, out)
            self.assertIn(why, out)
            self.assertEqual((self.lines(fx)[-1]["result"], integration()[-1]["data"]["result"]), ("failed", "failed"))
            self.assertNotIn("flakes", self.lines(fx)[-1])

        declared(r"tests\.test_flaky\.Case\.test_a")
        failing.write_text(flaky)
        code, out = fx.flow("lead-suite", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn(f"lead-suite: only known flakes failed: {flaky} (FLAKE-1); name each and its ticket in the PR's "
                      "Validation", out)
        line, entry = self.lines(fx)[-1], integration()[-1]
        self.assertEqual((line["result"], line["exit"], line["flakes"]), ("flaky", 1, [{"id": flaky, "ref": "FLAKE-1"}]))
        self.assertEqual((entry["data"]["result"], entry["data"]["flakes"]), ("flaky", [{"id": flaky, "ref": "FLAKE-1"}]))
        # A flaky run finished: the next run's start expects its time.
        (fx.tmp / "suite-mode").write_text("pass")
        code, out = fx.flow("lead-suite", cwd=m)
        self.assertEqual(code, 0, out)
        started = [e for e in record(fx)["journal"] if e["kind"] == "integration.suite.started"][-1]
        self.assertEqual(started["data"]["expectedSeconds"], entry["data"]["seconds"])
        (fx.tmp / "suite-mode").write_text("fails")
        with self.subTest("a failure no declaration names, beside a known flake"):
            held("tests.test_flaky.Case.test_b holds: no flake declaration names it", flaky, "tests.test_flaky.Case.test_b")
        with self.subTest("an incomplete list"):
            declared(r"tests\.test_flaky\..*")
            held("its report lists 10 of 11 failures", *(f"tests.test_flaky.Case.test_{n}" for n in range(11)))
        with self.subTest("a complete, empty list from a failed run"):
            (fx.tmp / "suite-mode").write_text("fail")
            held("the run failed naming no test")
            (fx.tmp / "suite-mode").write_text("fails")
        with self.subTest("a whole-check declaration"):
            declared()
            held("only a whole-check declaration names tests.test_flaky, which excuses no test")
        declared(r"tests\.test_flaky\.Case\.test_a")
        with self.subTest("a path its readers name, changed on the delivery"):
            (m / "src/reads/input.txt").write_text("second\n")
            commit(m, "FX-1: a path the flaky test reads")
            sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
            declared(r"tests\.test_flaky\.Case\.test_a")
            held("the change touches src/reads/input.txt, which it reads")
        with self.subTest("its module, changed by the first of two commits"):
            sh("git", "push", "-q", "origin", "feature/FX-1:main", cwd=m)
            (m / "tests/test_flaky.py").write_text("second\n")
            commit(m, "FX-1: the flaky test's module")
            (m / "src/unrelated.txt").write_text("unrelated\n")
            commit(m, "FX-1: something else")
            sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
            declared(r"tests\.test_flaky\.Case\.test_a")
            held("the change touches its module, tests/test_flaky.py")
        with self.subTest("what the commit changes can't be read"):
            # An integration target the remote doesn't have: no merge base, so no failure is a known flake.
            state = json.loads((fx.tmp / "record/state.json").read_text())
            state["meta"]["integration"]["target"] = "no-such-target"
            (fx.tmp / "record/state.json").write_text(json.dumps(state, indent=2) + "\n")
            sh("git", "push", "-q", "origin", "feature/FX-1:main", cwd=m)
            declared(r"tests\.test_flaky\.Case\.test_a")
            held("what the commit changes can't be read, so no failure is a known flake")

    def test_it_runs_under_focused_journals_no_base_entry_and_an_interrupted_run_leaves_nothing(self) -> None:
        fx = self.fixture()
        declare(fx, declaration("focused"))
        before = [e for e in record(fx)["journal"] if e["kind"].startswith("base.")]
        code, out = fx.flow("lead-suite", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.lines(fx)), 1)
        self.assertEqual([e for e in record(fx)["journal"] if e["kind"].startswith("base.")], before)
        # Stopped by its pid while the suite runs: it stops the suite's group and removes its checkout.
        (fx.tmp / "suite-mode").write_text("wait")
        proc = self.background(fx)
        suite_pid = self.pid_in(fx.tmp / "suite-gate.started")
        worker = self.pid_in(fx.tmp / "suite-gate.worker")
        os.kill(proc.pid, signal.SIGTERM)
        proc.communicate(timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        wait_for(lambda: not alive(suite_pid) and not alive(worker), "the suite and its worker to stop")
        # Its progress is left final and stopped, so nothing reads it as a run still going.
        left = json.loads(Path(self.runs(fx)[-1]["progress"]).read_text())
        self.assertEqual((left["final"], left["stopped"]), (True, True))
        self.assertEqual(self.suite_checkouts(fx), [])
        self.assertFalse(Path(self.runs(fx)[-1]["cwd"]).exists())
        # Stopped while a prepare step runs: the step's own child stops with it, and no checkout is left.
        (fx.tmp / "prep-mode").write_text("hang")
        proc = self.background(fx)
        child = self.pid_in(fx.tmp / "suite-gate.prep-child")
        os.kill(proc.pid, signal.SIGTERM)
        proc.communicate(timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        wait_for(lambda: not alive(child), "the prepare step's child to stop")
        self.assertEqual(self.suite_checkouts(fx), [])




class LeadEndsAFailedRunTests(unittest.TestCase):
    """The lead ends a failed candidate's run early: by accepting a new hand-off, or by naming the base broken."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self) -> Fixture:
        """FX-2 handed off, accepted and queued; FX-3 the same, behind it. Built once and put back for each case: see
        `kept_fixture`."""
        fx, checkouts = kept_fixture(self, self.build_fixture)
        self.checkouts = dict(checkouts)
        return fx

    def build_fixture(self) -> tuple[Fixture, dict]:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        supervised(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        checkouts = {}
        for key, lane in (("FX-2", "lane-1"), ("FX-3", "lane-2")):
            checkouts[key] = hand_off(fx, key, lane)
            code, out = fx.flow("lead-accept", key, cwd=fx.main)
            self.assertEqual(code, 0, out)
        return fx, checkouts

    @staticmethod
    def runner(fx: Fixture, element: str | None, values: dict) -> None:
        version = str(record(fx)["state"]["version"])
        state_tool(fx, "patch", "--writer", "runner", "--version", version,
                   *(["--element", element] if element else []), "--set", json.dumps(values))

    def checking(self, fx: Fixture, rerun: bool) -> str:
        """FX-2's run, as the queue writes it, with its first check failed and, with ``rerun``, its base re-run running.
        Returns the base head."""
        base = sh("git", "rev-parse", "origin/feature/FX-1", cwd=fx.main).stdout.strip()
        self.runner(fx, "queue[subject=FX-2]", {"/stage": "checking", "/checks": [{"id": "unit", "state": "failed"},
                                                                                 {"id": "slow", "state": "running"}]})
        now = {"subject": "FX-2", "title": "FX-2", "startedAt": "2026-11-17T10:00:00Z", "steps": [],
               "base": {"ref": "feature/FX-1", "head": base}}
        if rerun:
            now["baseRerun"] = {"startedAt": "2026-11-17T10:05:00Z", "checks": ["unit"]}
        self.runner(fx, None, {"/meta/checking/now": now})
        state_tool(fx, "journal", "--kind", "check.started", "--subject", "FX-2", "--data", "{}")
        started = str(kinds(fx, "check.started")[-1]["id"])
        state_tool(fx, "journal", "--kind", "check.failed", "--subject", "FX-2", "--because", started, "--data",
                   json.dumps({"check": "unit", "timedOut": False, "failing": ["t"], "more": 0, "log": "logs/u.log"}))
        if rerun:
            state_tool(fx, "journal", "--kind", "base.rerun.started", "--subject", "FX-2", "--because", started,
                       "--data", json.dumps({"checks": ["unit"], "base": {"ref": "feature/FX-1", "head": base}}))
        return base

    @staticmethod
    def row(fx: Fixture, key: str = "FX-2") -> dict:
        return next(q for q in record(fx)["state"]["queue"] if q["subject"] == key)

    def hand_off_fix(self, fx: Fixture, wt: Path) -> str:
        """The lane's fix for FX-2: a second commit, reviewed in round 2, gated, pushed and handed off."""
        (wt / "src/one.txt").write_text("one, fixed\n")
        commit(wt, "FX-2: fix")
        for argv in (("gate", "FX-2"), ("review-prepare", "FX-2", "--round", "2")):
            code, out = fx.flow(*argv, cwd=wt)
            self.assertEqual(code, 0, out)
        write_results(wt / ".orchestration/review/FX-2", 2, "FX-2", fx.lenses(wt))
        code, out = fx.flow("review-reduce", "FX-2", "--round", "2", cwd=wt)
        self.assertEqual(code, 0, out)
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-2", cwd=wt)
        url = self.row(fx)["changeRequest"]
        code, out = fx.flow("handoff", "FX-2", "--pr", url, cwd=wt)
        self.assertEqual(code, 0, out)
        return sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()

    def test_accepting_a_new_hand_off_ends_the_failed_run_in_one_write(self) -> None:
        fx = self.fixture()
        old = self.row(fx)["head"]
        self.checking(fx, rerun=False)
        head = self.hand_off_fix(fx, self.checkouts["FX-2"])
        # Until the lead accepts it, the row is the queue's, at the head it checks.
        self.assertEqual((self.row(fx)["stage"], self.row(fx)["head"], self.row(fx)["pending"]), ("checking", old, True))
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        row = self.row(fx)
        self.assertEqual((row["stage"], row["head"], row["reportedRounds"]), ("queued", head, 2))
        self.assertEqual([(c["id"], c["state"]) for c in row["checks"]], [("unit", "failed"), ("slow", "superseded")])
        [superseded] = kinds(fx, "check.superseded")
        accepted = kinds(fx, "handoff.accepted")[-1]
        self.assertEqual((superseded["data"]["head"], superseded["data"]["by"], superseded["data"]["phase"]),
                         (old, accepted["id"], "checks"))

    def test_lead_base_broken_ends_the_re_run_at_its_head_and_a_self_repair_hand_off_becomes_the_repair(self) -> None:
        fx = self.fixture()
        old = self.row(fx)["head"]
        base = self.checking(fx, rerun=True)
        code, out = fx.flow("lead-base-broken", "--head", base[:12], "--check", "unit", "--test", "t",
                            "--why", "it fails on the base in the lead's own run", "--self-repair", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("ended the base re-run of FX-2", out)
        [broken] = kinds(fx, "base.broken")
        self.assertEqual({key: broken["data"].get(key) for key in ("source", "head", "check", "test")},
                         {"source": "lead", "head": base, "check": "unit", "test": "t"})
        [superseded] = kinds(fx, "check.superseded")
        self.assertEqual((superseded["data"]["phase"], superseded["data"]["by"]), ("base-rerun", broken["id"]))
        self.assertEqual((self.row(fx)["stage"], self.row(fx)["supersededAt"]), ("stopped", old))
        # The lane hands off its fix; accepting it names it the repair.
        head = self.hand_off_fix(fx, self.checkouts["FX-2"])
        code, out = fx.flow("lead-accept", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        row = self.row(fx)
        self.assertEqual((row["stage"], row["head"]), ("queued", head))
        self.assertIn("repair", row)
        self.assertNotIn("repair", self.row(fx, "FX-3"))

    def test_lead_base_broken_names_another_repair_or_none_and_leaves_a_re_run_at_another_head(self) -> None:
        fx = self.fixture()
        self.checking(fx, rerun=True)
        other = "0" * 40
        sh("git", "fetch", "-q", "origin", cwd=fx.main)
        first = sh("git", "rev-list", "--max-parents=0", "origin/feature/FX-1", cwd=fx.main).stdout.split()[0]
        code, out = fx.flow("lead-base-broken", "--head", first, "--check", "unit", "--test", "t", "--why", "w",
                            "--repair", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(kinds(fx, "base.broken")), 1)
        self.assertEqual(kinds(fx, "check.superseded"), [])
        self.assertEqual(self.row(fx)["stage"], "checking", "a re-run at another head goes on")
        self.assertIn("repair", self.row(fx, "FX-3"))
        # --self-repair with no re-run at that head is refused, and so is a head that isn't a commit.
        code, out = fx.flow("lead-base-broken", "--head", first, "--check", "unit", "--test", "t", "--why", "w",
                            "--self-repair", cwd=fx.main)
        self.assertNotEqual(code, 0, out)
        self.assertIn("--self-repair names the candidate under it", out)
        code, out = fx.flow("lead-base-broken", "--head", other, "--check", "unit", "--test", "t", "--why", "w",
                            cwd=fx.main)
        self.assertNotEqual(code, 0, out)
        self.assertEqual(len(kinds(fx, "base.broken")), 1)


class LaneChangesBytesTests(unittest.TestCase):
    """The pass's lane-changes step reads git output that isn't UTF-8 without ending: a claimed binary file at the base,
    and a branch's file named with bytes that aren't UTF-8, shown with replacement characters."""

    def delivery(self):
        from tests.test_lane_changes import Delivery
        folder = Path(tempfile.mkdtemp(prefix="lane-changes-bytes-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(folder)])
        here = os.getcwd()
        # Acceptance's whole-file check reads the diff in the working directory, which a pass runs in the lead's.
        os.chdir(folder)
        self.addCleanup(os.chdir, here)
        made = Delivery(folder)
        os.chdir(made.lead)
        return made

    @staticmethod
    def push_named(d, checkout: Path, name: bytes, data: bytes) -> str:
        """Commits and pushes a file whose name is `name`, through the index, since APFS refuses a name that isn't
        UTF-8 on disk."""
        def git_bytes(*argv, stdin: bytes | None = None) -> bytes:
            return subprocess.run([b"git", b"-c", b"core.hooksPath=/dev/null", *argv], cwd=checkout, input=stdin,
                                  capture_output=True, check=True).stdout.strip()
        oid = git_bytes(b"hash-object", b"-w", b"--stdin", stdin=data)
        git_bytes(b"update-index", b"--add", b"--cacheinfo", b"100644," + oid + b"," + name)
        git_bytes(b"-c", b"user.name=t", b"-c", b"user.email=t@t", b"commit", b"-q", b"-m", b"odd name")
        branch = git_bytes(b"rev-parse", b"--abbrev-ref", b"HEAD")
        git_bytes(b"push", b"-q", b"origin", b"HEAD:refs/heads/" + branch)
        return git_bytes(b"rev-parse", b"HEAD").decode()

    def test_a_claimed_binary_file_at_the_base_leaves_the_step_complete(self) -> None:
        d = self.delivery()
        # The bytes that ended the step in a live delivery: a font a lane held whole, read as text for its line count.
        font = b"wOF2\x00\x01\x00\x00\x00\x00\x10\x00\x00\x0a\x00\x00\x00\x00\x20\xcc\x41\n\x00\xff"
        d.land({"docs/note.md": "note\n"})
        landing = d.folder / "landing"
        (landing / "docs/font.woff2").write_bytes(font)
        git_run = lambda *argv: subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *argv], cwd=landing,
                                               check=True, capture_output=True)
        git_run("add", "-A")
        git_run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "font")
        git_run("push", "-q", "origin", "HEAD:refs/heads/main")
        d.state["laneRegions"] = [{"lane": "lane-2", "path": "src/shared.py", "baseHead": d.base, "start": 1, "end": 3}]
        checkout = d.story("S-1", "lane-1")
        d.push(checkout, {"src/one.py": "def one():\n    return 11\n"})
        changes, items = d.one_pass()
        self.assertEqual([(f["path"], f["holds"]) for f in changes["lanes"]["lane-1"]["files"]], [("src/one.py", "file")])
        font_entry = next(f for f in changes["files"] if f["path"] == "docs/font.woff2")
        self.assertEqual(font_entry["lanes"], ["lane-1"])
        self.assertEqual(font_entry["lines"], len(font.decode("utf-8", "replace").splitlines()))
        # A text file's count is the one the step gave before.
        guide = next(f for f in changes["files"] if f["path"] == "docs/guide.md")
        self.assertEqual(guide["lines"], len("# Guide\n\n## Setup\n\nRun it.\n".splitlines()))
        self.assertEqual(items, [])

    def test_a_branch_file_named_with_bytes_that_arent_utf8_is_shown_with_replacement_characters(self) -> None:
        for regions in (False, True):
            with self.subTest(regions=regions):
                d = self.delivery()
                if regions:
                    d.state["laneRegions"] = [{"lane": "lane-2", "path": "src/shared.py", "baseHead": d.base,
                                               "start": 1, "end": 3}]
                checkout = d.story("S-1", "lane-1")
                ordinary = d.story("S-2", "lane-2")
                d.push(ordinary, {"src/two.js": "function two() {\n  return 22;\n}\n"})
                self.push_named(d, checkout, b"docs/caf\xe9.md", b"# Caf\n")
                self.push_named(d, checkout, b"src/caf\xcc.py", b"def cafe():\n    return 1\n")
                changes, items = d.one_pass()
                odd = changes["lanes"]["lane-1"]
                self.assertNotIn("unreadable", odd)
                self.assertEqual([(f["path"], f["holds"], [c["name"] for c in f["changes"]]) for f in odd["files"]],
                                 [("docs/caf\ufffd.md", "file", ["Caf"]), ("src/caf\ufffd.py", "none", ["cafe"])])
                # An ordinary branch reads as it did.
                self.assertEqual(changes["lanes"]["lane-2"]["files"], [{"path": "src/two.js", "holds": "file", "changes": [
                    {"old": 2, "removed": 1, "start": 2, "added": 1, "name": "two", "inside": True}]}])
                self.assertEqual([item["text"] for item in items],
                                 ["Lane 1 changed `src/caf\ufffd.py`, which it doesn't hold."])
                # The next pass keeps the read and judges it the same.
                again, again_items = d.one_pass()
                self.assertEqual(again["lanes"], changes["lanes"])
                self.assertEqual(again_items, items)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class DispatchRecoveryTests(unittest.TestCase):
    run_quietly = True

    def test_absence_permits_one_retry_and_a_lost_reply_can_settle_without_repeating_it(self):
        from tests.test_run_delivery import StrategyDelivery
        for autonomy in ("guided", "autonomous"):
            example = StrategyDelivery(self, autonomy=autonomy)
            example.accept()
            example.go("lead-init")
            example.dispatch("FX-2", lose=True, ok=False)
            first = dict(delivery=example.delivery, operation=example.received()[0]["operation"])
            for bad in ("other", "busy", "applied"):
                example.driver("settle_dispatch", first, reply=bad, ok=False)
                example.dispatch("FX-2", ok=False)
            self.assertEqual(example.driver("settle_dispatch", first)["status"], "absent")
            example.driver("settle_dispatch", first, ok=False)
            if autonomy == "guided":
                self.assertIn("approve one retry", example.dispatch("FX-2", ok=False))
                args = ["lead-assign", "FX-2", "--lane", "lane-1", "--title", "Lane one"]
                for note in (["--note", "replace"], []):
                    example.go(*args, *note, ok=False)
                    self.assertIn("approve one retry", example.dispatch("FX-2", ok=False))
                self.assertEqual(example.paired("retry", "FX-2")["status"], "Confirmed")
            self.assertEqual(len(example.received()), 1)
            example.dispatch("FX-2", lose=True, ok=False)
            second = dict(first, operation=example.received()[1]["operation"])
            self.assertNotEqual(first, second)
            example.driver("settle_dispatch", second, ok=False)
            receipt = example.driver("settle_dispatch", second, reply="received")
            self.assertEqual(example.dispatch("FX-2"), receipt)
            self.assertEqual(len(example.received()), 2)


def program_writer_trial():
    """Run inside the installed fixture's terminal. Only the membership producer is absent."""
    import contextlib
    import sys
    from unittest.mock import patch
    sys.path.insert(0, sys.argv[1])
    import program_controls as pc
    import program_desk as desk
    import program
    mode, key = sys.argv[2], "FX-1"
    writer = pc.writer
    with writer.locked(key) as data:
        source = data["pin"]["source"] if data else {}
    row = dict(key=key if data else None, plan="docs/plan.md", slug=source.get("delivery", "plan"),
               revision=source.get("head", "future"), stage="running" if data else "planning",
               source="record" if data else "plan", marks=[])
    program.current_members = lambda root, plan: dict(complete=True, problems=[], members=[row.copy()])

    if mode == "usage":
        reader = desk.Desk("shop")
        with pc.decisions.QuestionDashboard(reader, 1) as panel:
            code, request = panel.begin()
            assert panel.authorize_answer(code)
            grant = panel.complete(code, request)
            auth = {k: grant[k] for k in ("grant", "scope", "proof")}
            status, result = panel.request("/read", dict(auth, serial=1, edit=None))
            assert status == 200
            print("Paired", pc.launch_text(result["view"]["launches"]))
        sys.argv = ["program_controls.py", "shop", "inspect"]
        assert pc.main() == 0
        return

    if mode == "starting":
        import rehearse
        sys.exit(rehearse.main(sys.argv[3:]))

    if mode == "default":
        sys.argv = ["program_controls.py", "shop", "default", "--intelligence", "quality", "--confirm"]
        assert pc.main() == 0
        return

    if mode == "inspect":
        assert desk.authorized_member("shop", row)[2]["questions"] == []
        with writer.locked(key) as data:
            grant = data["programGrants"]["shop"]
        for replacement in (dict(actions=["pause"]), dict(expires=1), dict(scope="another")):
            with writer.locked(key) as data:
                data["programGrants"]["shop"] = dict(grant, **replacement)
                writer.save(data)
            assert desk.Desk("shop").read()["members"][0]["status"] == "Unavailable"
            with writer.locked(key) as data:
                data["programGrants"]["shop"] = grant
                writer.save(data)
        assert desk.Desk("shop").read()["members"][0]["status"] == "Report"
        return

    if mode == "interrupt":
        change = pc.Change("shop", "pause")
        with patch.object(change, "finish", side_effect=InterruptedError), contextlib.suppress(InterruptedError):
            change.answer(1, change.read()["revision"], "session", "pause")
        assert change.read()["members"][0]["status"] == "Accepted"
        return

    if mode == "withdrawn":
        change = pc.Change("shop", "pause")
        change.recover()
        assert change.read()["members"][0]["status"] == "Held"
        with writer.locked(key) as data:
            assert "shop" not in data["programGrants"]
            assert not data.get("history")
        sys.argv = ["program_controls.py", "shop", "pause", "--retire-held"]
        assert pc.main() == 0
        assert pc.Change("shop", "pause").read()["restricted"]
        return

    if mode == "resume":
        with writer.locked(key) as data:
            context = writer.verified(data)
            # The approval made with an explicit choice is still live. Verify
            # the in-flight session and its receipt while new starts are held.
            assert data["pin"]["edit"]["preferences"]["intelligence"] == "balanced"
            assert writer.executor(data, context, "FX-2")[1]["session"]
            assert data["controls"]["*"]["paused"]
        sys.argv = ["program_controls.py", "shop", "resume", "--confirm"]
        assert pc.main() == 0
        return

    if mode == "terminal":
        sys.argv = ["program_controls.py", "shop", "pause", "--confirm"]
        assert pc.main() == 0
        return

    change = pc.Change("shop", "pause")
    with pc.decisions.QuestionDashboard(change, 1) as panel:
        code, request = panel.begin()
        assert panel.authorize_answer(code)
        grant = panel.complete(code, request)
        auth = {k: grant[k] for k in ("grant", "scope", "proof")}
        status, result = panel.request("/read", dict(auth, serial=1, edit=None))
        assert status == 200
        view = result["view"]
        body = dict(auth, serial=1, question=1, choice="pause", revision=view["revision"],
                    confirmation=view["controls"]["pause"])
        if mode == "stale":
            # Read through the original lock. Withdraw between preflight and
            # the lock-protected second comparison.
            original = writer.locked
            reads = []
            @contextlib.contextmanager
            def interleave(delivery):
                reads.append(delivery)
                if len(reads) == 2:
                    with original(delivery) as data:
                        data["programGrants"].pop("shop")
                        writer.save(data)
                with original(delivery) as data:
                    yield data
            with patch.object(writer, "locked", interleave):
                assert panel.request("/answer", body)[0] == 409
            with original(key) as data:
                assert not data.get("history")
            return
        assert mode == "browser"
        assert panel.request("/answer", body)[0] == 200
        assert panel.question()["receipt"]["status"] == "Confirmed"


def program_home_trial():
    """Run inside the installed fixture's terminal, with the installed membership producer: `read` prints the
    program default's revision and whether it is blocked; `answer REVISION` answers that revision, then prints the
    outcome and the default saved."""
    import sys
    sys.path.insert(0, sys.argv[1])
    import program_controls as pc
    change = pc.Change("shop", "default", "quality")
    view = change.read()
    if sys.argv[2] == "read":
        print("revision", view["revision"], "blocked", view["unavailable"])
        return
    change.original = sys.argv[3]
    try:
        change.answer(1, sys.argv[3], "session", "default")
        print("answered")
    except pc.decisions.Refused as error:
        print("refused", error)
    print("default", pc.Change("shop", "default", "quality").read()["default"])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class ProgramPauseTests(unittest.TestCase):
    run_quietly = True

    def test_installed_budgeted_review_and_two_seat_last_launch(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from tests.test_run_delivery import StrategyDelivery, SelectedRound, commit

        def setup(fx):
            path = setup_delivery(fx)
            spec = json.loads(path.read_text().replace("FX-2", "FY-2").replace("FX-3", "FY-3"))
            del spec["stateDirectory"]
            spec.update(delivery="FY-1", plan="docs/FY.md", laneBrief="docs/FY.brief.md")
            (fx.main / spec["plan"]).write_text((fx.main / "docs/plan.md").read_text().replace("FX-", "FY-"))
            path.with_name("FY-1.json").write_text(json.dumps(spec, indent=2) + "\n")
            host = SimpleNamespace(case=self, fx=fx, root=fx.main, scripts=fx.tool.parent)
            identity = StrategyDelivery.terminal(host, "program_controls.py", "shop", "identify").split("writerId ")[1].strip()
            (fx.main / "docs/program.md").write_text(
                "# Shop\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                "| 1 | [FX-1](plan.md): Test | One | none |\n| 2 | [FY-1](FY.md): Other | Two | none |\n")
            registration = dict(writerId=identity, plan="docs/program.md", members={"FX-1": "docs/plan.md", "FY-1": "docs/FY.md"},
                                actions=["inspect", "budget"], budget=dict(launches=20, concurrent=4))
            (fx.main / ".agents/program-controls.json").write_text(json.dumps({"shop": registration}))
            return path

        shop = StrategyDelivery(self, setup=setup, autonomy="guided")
        peer = shop.member("FY-1", "economy")
        peer.args[-1] = "supervised"
        facts = peer.snapshot["subjects"]["FY-2"]
        facts["task"]["required"] = ["read"]
        facts["live"].append(dict(facts["live"][0], role="specialist", capabilities=["read"]))
        peer.save()
        peer.view = peer.preview()
        shop.terminal("program_controls.py", "shop", "enroll")
        for member in (shop, peer):
            self.assertIn("Shared launch limits", member.accept())
            member.go("lead-init")
            member.terminal("program_controls.py", "shop", "permit", "--member", member.delivery,
                            "--allow", "inspect", "--allow", "budget")
        peer.consent("FY-2")
        peer.go("lead-assign", "FY-2", "--lane", "lane-1", "--title", "Lane 1")
        peer.dispatch("FY-2", reply="budget")
        shop.dispatch("FX-2", reply="budget")
        fx = shop.fx
        lane, owner = fx.lane("FX-2"), fx.lane("FY-2")
        for key, wt in (("FX-2", lane), ("FY-2", owner)):
            (wt / "src/one.txt").write_text("candidate\n")
            commit(wt, key + ": candidate")
        folder = lane / ".orchestration/review/FX-2"
        folder.mkdir(parents=True)
        (folder / "context.md").write_text("- exercise admission\n")
        code, out = fx.flow("review-prepare", "FX-2", "--round", "1", cwd=lane)
        self.assertEqual(0, code, out)
        review = SelectedRound(fx, folder)
        live = shop.snapshot["subjects"]["FX-2"]["live"][1].copy()
        live.pop("role")
        request = dict(meta=str(review.meta), preparation=review.marker["preparation"],
                       lens=review.data["lenses"][0], live=live)

        def fence():
            token = json.loads(Path(str(shop.calls) + ".fenced").read_text())["operation"]
            shop.driver("settle_dispatch", dict(delivery=shop.delivery, operation=token), reply="fenced")
            return token

        def reading():
            return shop.driver("inspect", {}, reply="budget-read")

        shop.driver("dispatch_review", request, reply="budget-fence", ok=False)
        previous = fence()
        self.assertEqual(2, reading()["spent"])
        shop.driver("dispatch_review", request, reply="budget", ok=False)
        replacement = dict(request, replace=previous)
        conflict = folder / f"result-{previous}.json"
        conflict.write_bytes(b"late evidence")
        shop.driver("dispatch_review", replacement, reply="budget", ok=False)
        self.assertEqual(2, reading()["spent"])
        self.assertEqual(1, len(shop.received()))
        conflict.unlink()
        # The unresolved executor now leaves only one slot for a two-lens review.
        shop.dispatch("FX-3", reply="budget-fence", ok=False)
        self.assertIn("slots", shop.driver("dispatch_review", replacement, reply="budget", ok=False))
        saved, = shop.registration.parent.glob("review-*.json")
        staged_review = json.loads(saved.read_text())["active"][request["lens"]]
        self.assertEqual(previous, staged_review["previous"])
        fence()
        fresh = shop.driver("dispatch_review", replacement, reply="budget")
        self.assertEqual(staged_review["attempt"], fresh["attempt"])
        self.assertNotEqual(previous, fresh["attempt"])
        self.assertEqual(1, sum("lens" in call for call in shop.received()))
        partial = reading()
        self.assertEqual((3, 0), (partial["spent"], partial["free"]))
        specialist = facts["live"][-1].copy()
        specialist.pop("role")
        current = dict(facts["live"][0], modelControl=False, inherited=dict(model="sample-small", effort="normal"))
        current.pop("role")
        advice = dict(delivery=peer.delivery, story="FY-2", obligation="consistency",
                      data=dict(caller="owner", event="design", question="Which invariant?", owner=current, live=specialist))
        self.assertIn("slots", peer.driver("dispatch_advice", advice, cwd=owner, reply="budget", ok=False))
        staged, = peer.registration.parent.glob("consult-*.json")
        token = json.loads(staged.read_text())["attempt"]
        self.assertEqual(1, len(peer.received()))
        state = shop.show()
        state["planned"][0].update(stage="settled", noChange=dict(evidence="covered", baseHead=shop.head,
                                   handedAt="2026-12-01T00:00:00Z", settledAt="2026-12-01T00:00:00Z"))
        (shop.record / "state.json").write_text(json.dumps(state, indent=2) + "\n")
        shop.driver("release_idle", dict(delivery=shop.delivery, operation=fresh["operation"]))
        self.assertEqual(2, reading()["free"])
        reply = peer.driver("dispatch_advice", advice, cwd=owner, reply="budget")
        self.assertEqual(token, reply["attempt"])
        result = dict(caller="owner", event="return", attempt=token,
                      response=dict(status="completed", **peer.received()[-1]["arguments"]),
                      advice=dict(decision="Keep", evidence=["Trace"], checks=["Run"]))
        peer.driver("dispatch_advice", dict(advice, data=result), cwd=owner, reply="budget")
        self.assertEqual(2, reading()["free"])
        shop.paired("retry", "FX-3")
        shop.driver("release_idle", dict(delivery=shop.delivery, operation=shop.received()[0]["operation"]))
        before = shop.driver("warm", dict(delivery=shop.delivery, count=15), reply="budget-fill")
        self.assertEqual(19, before["spent"])
        self.assertEqual(19, len(shop.received() + peer.received()))

        def race(member, method, value, cwd):
            try:
                return member.driver(method, value, cwd=cwd, reply="budget-race")
            except AssertionError as error:
                self.assertRegex(str(error), "exhausted|remaining launches reserved")
                return None

        retry = dict(delivery=shop.delivery, lane="lane-2", subjects=["FX-3"], live=shop.snapshot["subjects"]["FX-3"]["live"][0])
        with ThreadPoolExecutor(2) as pool:
            one = pool.submit(race, shop, "dispatch_lane", retry, shop.root)
            two = pool.submit(race, peer, "dispatch_advice", dict(advice, obligation="second"), owner)
            self.assertEqual(1, sum(bool(job.result()) for job in (one, two)))
        self.assertEqual(20, len(shop.received() + peer.received()))
        self.assertEqual(20, reading()["spent"])

    def test_budget_loss_and_recovery_in_the_installed_writer_and_private_views(self):
        from tests.test_run_delivery import StrategyDelivery
        from types import SimpleNamespace

        def setup(fx):
            path = setup_delivery(fx)
            host = SimpleNamespace(case=self, fx=fx, root=fx.main, scripts=fx.tool.parent)
            identity = StrategyDelivery.terminal(host, "program_controls.py", "shop", "identify").split("writerId ")[1].strip()
            (fx.main / "docs/program.md").write_text(
                "# Shop\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                "| 1 | [FX-1](plan.md): Test | One | none |\n")
            registration = dict(writerId=identity, plan="docs/program.md", members={"FX-1": "docs/plan.md"},
                                actions=["inspect", "budget"], budget=dict(launches=1, concurrent=2))
            (fx.main / ".agents/program-controls.json").write_text(json.dumps({"shop": registration}))
            return path

        shop = StrategyDelivery(self, setup=setup, autonomy="guided")
        script = shop.fx.tmp / "usage.py"
        script.write_text(inspect.getsource(program_writer_trial) + "\nprogram_writer_trial()\n")

        def inspect_both(text):
            shown = shop.terminal(str(script), str(shop.scripts), "usage")
            self.assertEqual(2, shown.count(text), shown)

        shop.terminal("program_controls.py", "shop", "enroll")
        self.assertIn("Shared launch limits", shop.accept())
        shop.go("lead-init")
        shop.terminal("program_controls.py", "shop", "permit", "--member", shop.delivery,
                      "--allow", "inspect", "--allow", "budget")
        inspect_both("Shared launches held")
        shop.dispatch("FX-2", reply="bypass", ok=False)
        self.assertEqual([], shop.received())
        self.assertIn("unconfirmed", shop.dispatch("FX-2", reply="budget-loss", ok=False))
        inspect_both("1 unconfirmed")
        self.assertIn("remaining launches reserved", shop.dispatch("FX-3", reply="budget", ok=False))
        self.assertEqual(1, len(shop.received()))
        request = shop.received()[0]
        shop.driver("settle_dispatch", dict(delivery=shop.delivery, operation=request["operation"]), reply="received")
        inspect_both("1 of 1 launches spent")
        inspect_both("100% reached")
        self.assertIn("exhausted", shop.dispatch("FX-3", reply="budget", ok=False))
        self.assertEqual(["start"], [call["action"] for call in shop.received()])

    def test_a_plan_changed_only_on_its_home_makes_an_answer_to_the_old_revision_stale(self):
        """With `plans.home` set, a planning member's revision is its plan's last commit on the home: a content-only
        line appended to docs/plan.md and pushed from another clone, the working tree unchanged, makes the default's
        old revision stale, and nothing is saved; the new revision is then answered."""
        from tests.test_run_delivery import StrategyDelivery
        from types import SimpleNamespace

        def setup(fx):
            path = setup_delivery(fx)
            host = SimpleNamespace(case=self, fx=fx, root=fx.main, scripts=fx.tool.parent)
            writer_id = StrategyDelivery.terminal(host, "program_controls.py", "shop", "identify").split("writerId ")[1].strip()
            (fx.main / "docs/program.md").write_text(
                "# Shop\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                "| 1 | [FX-1](plan.md): Test | One | none |\n")
            registration = dict(writerId=writer_id, plan="docs/program.md", members={"FX-1": "docs/plan.md"},
                                actions=["inspect", "default"])
            (fx.main / ".agents/program-controls.json").write_text(json.dumps({"shop": registration}))
            config = fx.main / ".agents/run-delivery.json"
            config.write_text(json.dumps({**json.loads(config.read_text()), "plans": {"home": "default"}}, indent=2)
                              + "\n")
            return path

        shop = StrategyDelivery(self, setup=setup, autonomy="guided")
        fx = shop.fx
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=shop.root)
        sh("git", "remote", "set-head", "origin", "main", cwd=shop.root)
        script = fx.tmp / "home.py"
        script.write_text(inspect.getsource(program_home_trial) + "\nprogram_home_trial()\n")
        shop.terminal("program_controls.py", "shop", "enroll")
        read = shop.terminal(str(script), str(shop.scripts), "read").split()
        self.assertEqual(read[read.index("blocked") + 1], "None", read)
        old = read[read.index("revision") + 1]
        other = fx.tmp / "home-pusher"
        sh("git", "clone", "-q", "--branch", "main", fx.origin, other)
        quieten(other)
        with (other / "docs/plan.md").open("a") as plan:
            plan.write("One more line.\n")
        commit(other, "Edit docs/plan.md on main")
        sh("git", "push", "-q", "origin", "main", cwd=other)
        answered = shop.terminal(str(script), str(shop.scripts), "answer", old)
        self.assertIn("refused This decision changed.", answered)
        self.assertIn("default None", answered)
        read = shop.terminal(str(script), str(shop.scripts), "read").split()
        new = read[read.index("revision") + 1]
        self.assertNotEqual(new, old)
        answered = shop.terminal(str(script), str(shop.scripts), "answer", new)
        self.assertEqual((answered.count("answered"), answered.count("default quality")), (1, 1), answered)

    def test_only_the_enrolled_member_writer_can_pause_peer_dispatch(self):
        from tests.test_run_delivery import StrategyDelivery
        from types import SimpleNamespace

        def setup(fx):
            path = setup_delivery(fx)
            host = SimpleNamespace(case=self, fx=fx, root=fx.main, scripts=fx.tool.parent)
            writer_id = StrategyDelivery.terminal(host, "program_controls.py", "shop", "identify").split("writerId ")[1].strip()
            (fx.main / "docs/program.md").write_text(
                "# Shop\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                "| 1 | [FX-1](plan.md): Test | One | none |\n")
            registration = dict(writerId=writer_id, plan="docs/program.md", members={"FX-1": "docs/plan.md"},
                                actions=["inspect", "default", "pause", "resume"])
            (fx.main / ".agents/program-controls.json").write_text(json.dumps({"shop": registration}))
            return path

        shop = StrategyDelivery(self, setup=setup, autonomy="guided")
        script = shop.fx.tmp / "proof.py"
        script.write_text(inspect.getsource(program_writer_trial) + "\nprogram_writer_trial()\n")

        def trial(name):
            return shop.terminal(str(script), str(shop.scripts), name)

        def permit():
            shop.terminal("program_controls.py", "shop", "permit", "--member", shop.delivery,
                          "--allow", "inspect", "--allow", "pause", "--allow", "resume")

        shop.terminal("program_controls.py", "shop", "enroll")
        self.assertIn("Confirmed", trial("default"))
        def preview():
            return json.loads(sh(sys.executable, "-I", "-B", script, shop.scripts, "starting", *shop.args,
                                 "--json", cwd=shop.root, env=shop.fx.env).stdout)
        shop.preview = preview
        shop.read_observations()
        self.assertEqual(shop.view["source"]["programIntelligence"], "quality")
        shop.args = [*shop.args[:5], *shop.args[7:]]
        self.assertEqual(shop.preview()["stories"][0]["proposal"]["choices"]["intelligence"]["value"], "quality")
        shop.args += ["--intelligence", "balanced"]
        shop.read_observations()
        self.assertEqual(shop.view["stories"][0]["proposal"]["choices"]["intelligence"]["value"], "balanced")
        shop.terminal(str(script), str(shop.scripts), "starting", *shop.args, "--accept", shop.view["approvalRevision"])
        shop.go("lead-init")
        permit()
        trial("inspect")
        trial("stale")
        permit()
        trial("interrupt")
        shop.terminal("program_controls.py", "shop", "withdraw", "--member", shop.delivery)
        self.assertIn("Retired", trial("withdrawn"))
        permit()
        shop.dispatch("FX-2")
        self.assertEqual(len(shop.received()), 1)
        for mode in ("terminal", "browser"):
            trial(mode)
            if mode == "terminal":
                outside = StrategyDelivery(self, autonomy="guided")
                outside.accept()
                outside.go("lead-init")
                outside.dispatch("FX-3")
                self.assertEqual(len(outside.received()), 1)
            self.assertIn("paused", shop.go("lead-assign", "FX-3", "--lane", "lane-2", "--title",
                                           "Lane two", ok=False))
            self.assertIn("paused", shop.dispatch("FX-3", ok=False))
            self.assertEqual(len(shop.received()), 1)
            self.assertIn("Confirmed", trial("resume"))
        shop.dispatch("FX-3")
        self.assertEqual(len(shop.received()), 2)
