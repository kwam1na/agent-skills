from __future__ import annotations

import concurrent.futures
import contextlib
import copy
import errno
import gc
import hashlib
import io
import importlib.util
import io
import json
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator

import agent_skills
from agent_skills.validate import LEAKAGE_PATTERNS
from quiet_git import quiet_clone, quieten


ROOT = Path(__file__).resolve().parents[1]
# The product under test: this repository, or the extracted release candidate that
# qualification puts first on the path, so its shipped scripts are the ones exercised.
PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
SKILL = PRODUCT_ROOT / "skills/orchestrate-work"
SCRIPTS = SKILL / "scripts"
SCHEMA_FILE = SKILL / "references/schemas.json"


def schema(name: str) -> dict:
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))[f"{name}/1"]
PY = sys.executable


def _load(name: str):
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SCRIPTS))
        sys.dont_write_bytecode = previous


state_tool = _load("delivery_state")
queue = _load("merge_queue")
narrator = _load("narrator")


# The fixture adopter's tools. Each is a small script committed to the base.
TOOLS = {
    "candidate.py": """
import json, os, subprocess, sys
subject = sys.argv[1]
branch = subject
listed = subprocess.run(["git", "ls-remote", "--heads", os.environ["MQ_REMOTE"], "refs/heads/" + branch],
                        capture_output=True, text=True, check=True).stdout.split()
if not listed:
    sys.exit(3)
head = listed[0]
lag = os.environ.get("MQ_LAG")
if lag:
    # A forge that reports a change request's head late: once the branch moves, the head reported before it for
    # MQ_LAG more reads, or for every read when it says never.
    import pathlib
    seen = pathlib.Path(os.environ["MQ_LOG"] + ".reported")
    count = pathlib.Path(os.environ["MQ_LOG"] + ".lagged")
    reported = seen.read_text() if seen.exists() else head
    lagged = int(count.read_text()) if count.exists() else 0
    if head != reported and lag == "elsewhere":
        # A forge that reports a head that is neither the one before the move nor the one after it.
        head = "0" * 40
    elif head != reported and (lag == "never" or lagged < int(lag)):
        count.write_text(str(lagged + 1))
        head = reported
    seen.write_text(head)
print(json.dumps({"branch": branch, "head": head}))
""",
    "regen.py": """
import os, pathlib, time
root = pathlib.Path(".")
# Bytes in, bytes out, so line endings pass through unchanged.
text = b"".join(path.read_bytes() for path in sorted((root / "src").glob("*.txt")))
if os.environ.get("MQ_REGEN") == "unstable":
    text += str(time.time_ns()).encode() + b"\\n"
(root / "gen").mkdir(exist_ok=True)
(root / "gen" / "generated.txt").write_bytes(text)
if os.environ.get("MQ_REGEN") == "twice":
    # Settles only on a third pass.
    count = root / "gen" / "count.txt"
    count.write_text(str(min(int(count.read_text()) + 1 if count.exists() else 1, 2)))
""",
    "fingerprint.py": """
import pathlib, subprocess, sys
base = subprocess.run(["git", "merge-base", "HEAD", sys.argv[1]], capture_output=True, text=True, check=True).stdout
path = pathlib.Path("notes")
path.mkdir(exist_ok=True)
(path / "fingerprint.txt").write_text(base)
if len(sys.argv) > 2:
    pathlib.Path(sys.argv[2]).write_text("undeclared\\n")
""",
    "check.py": """
import os, pathlib, subprocess, sys, time
name = sys.argv[1]
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("check " + name + " " + os.environ.get("MQ_PROFILE_HEAD", "-") + "\\n")
args = sys.argv[2:]
if args[:1] == ["--sleep-child"]:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pathlib.Path(os.environ["MQ_LOG"] + ".child").write_text(str(child.pid))
    time.sleep(60)
if args[:1] == ["--stop-report"]:
    # --stop-report PATH: with the candidate's change, runs past any limit, writing check-failures/1 at PATH as the
    # tree's notes/stop.txt says: write (before it hangs), term (as SIGTERM stops it, then it exits) or none (never).
    import json, signal
    if pathlib.Path("src/app.txt").read_text() == "app one\\n":
        sys.exit(0)
    def write(*_):
        pathlib.Path(args[1]).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args[1]).write_text(json.dumps({"version": "check-failures/1", "failures": [{"id": "suite.test_slow"}],
                                                     "totals": {"ran": 3, "failed": 1, "skipped": 0}}))
    how = pathlib.Path("notes/stop.txt").read_text().strip()
    if how == "write":
        write()
    if how == "term":
        signal.signal(signal.SIGTERM, lambda *_: (write(), os._exit(1)))
    time.sleep(60)
if args[:1] == ["--fail-with"]:
    # Fails with one line per failing test id, as a test runner prints them, but
    # only with the candidate's change: the base itself passes.
    if pathlib.Path("src/app.txt").read_text() == "app one\\n":
        sys.exit(0)
    for test in args[1:]:
        print("FAIL: " + test + " boom")
    print("some other output")
    sys.exit(1)
if args[:1] == ["--junit"]:
    # --junit PATH HOW TEST...: fails with the candidate's change, printing each test as the failure pattern reads it
    # under another name, and writing a JUnit report at PATH as HOW says: xml, none, garbage, pass (writes the
    # report, then passes anyway), or always (xml, failing on the base too). {run} in a test's name is this run's number, and each run notes whether a report
    # was already there as it started.
    report, how = pathlib.Path(args[1]), args[2]
    runs = pathlib.Path(os.environ["MQ_LOG"] + ".junit-runs-" + name)
    count = int(runs.read_text()) + 1 if runs.exists() else 1
    runs.write_text(str(count))
    with open(os.environ["MQ_LOG"] + ".report-seen", "a") as seen:
        seen.write(name + " " + str(count) + " " + str(report.exists()) + "\\n")
    if pathlib.Path("src/app.txt").read_text() == "app one\\n" and how not in ("pass", "always"):
        sys.exit(0)
    tests = [test.replace("{run}", str(count)) for test in args[3:]]
    cases = "".join('<testcase classname="suite" name="' + test + '" file="tests/test_suite.py" line="7">'
                    '<failure message="' + test + ' broke"/></testcase>' for test in tests)
    report.parent.mkdir(parents=True, exist_ok=True)
    if how in ("xml", "pass", "always"):
        report.write_text('<testsuite name="suite"><testcase classname="suite" name="test_fine"/>' + cases + "</testsuite>")
    if how == "garbage":
        report.write_text("not xml at all")
    if how == "pass":
        sys.exit(0)
    for test in tests:
        print("FAIL: pattern-" + test + " boom")
    sys.exit(1)
if args[:1] == ["--named"]:
    # --named PATH FAILING HOW [ID...]: a whole run fails with the candidate's change on each comma-separated test in
    # FAILING, writing check-failures/1 at PATH; the base passes. With ids, the run of only those ids goes as HOW
    # says: pass (each ran and passed), none (writes nothing, exits 0), zero (ran none, exits 0), one (ran only the
    # first, exits 0), exit1 (every id ran and passed, exits 1), fail (each fails again) or hang (runs past any
    # timeout). Each run is noted.
    import json
    report, failing, how, ids = pathlib.Path(args[1]), [t for t in args[2].split(",") if t], args[3], args[4:]
    with open(os.environ["MQ_LOG"] + ".named-runs", "a") as runs:
        runs.write(" ".join(["named", *ids] if ids else ["whole"]) + "\\n")
    report.parent.mkdir(parents=True, exist_ok=True)
    def write(failures, ran):
        report.write_text(json.dumps({"version": "check-failures/1", "failures": [{"id": t} for t in failures],
                                      "totals": {"ran": ran, "failed": len(failures), "skipped": 0}}))
    if not ids:
        if pathlib.Path("src/app.txt").read_text() == "app one\\n":
            sys.exit(0)
        for test in failing:
            print("FAIL: " + test + " boom")
        write(failing, 5)
        sys.exit(1)
    if how == "none":
        sys.exit(0)
    if how == "hang":
        time.sleep(60)
    if how == "fail":
        for test in ids:
            print("FAIL: " + test + " boom")
        write(ids, len(ids))
        sys.exit(1)
    write([], {"pass": len(ids), "zero": 0, "one": 1, "exit1": len(ids)}[how])
    sys.exit(1 if how == "exit1" else 0)
if args[:1] == ["--fails-listed"]:
    # Fails on each test the tree's notes/<name>.txt lists, one per line, as a test runner prints them, on the base and
    # on a candidate alike; passes when it lists none or is absent.
    listing = pathlib.Path("notes/" + name + ".txt")
    listed = listing.read_text().split() if listing.exists() else []
    for test in listed:
        print("FAIL: " + test + " boom")
    sys.exit(1 if listed else 0)
if args[:1] == ["--report-says"]:
    # --report-says PATH REPORT LINE...: fails with the candidate's change, printing each LINE and writing REPORT at
    # PATH as it is given ("-" writes none); the base passes.
    if pathlib.Path("src/app.txt").read_text() == "app one\\n":
        sys.exit(0)
    for line in args[3:]:
        print(line)
    if args[2] != "-":
        pathlib.Path(args[1]).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args[1]).write_text(args[2])
    sys.exit(1)
if args[:1] == ["--says-always"]:
    # --says-always REPORT LINE...: fails on the base and a candidate alike, printing each LINE and writing REPORT at
    # reports/<name>.json, a path no argv element names.
    for line in args[2:]:
        print(line)
    pathlib.Path("reports").mkdir(exist_ok=True)
    pathlib.Path("reports/" + name + ".json").write_text(args[1])
    sys.exit(1)
if args[:1] == ["--hang-always"]:
    # Names a failing test, then runs past any timeout, on the base and a candidate alike.
    print("FAIL: " + args[1] + " boom", flush=True)
    time.sleep(60)
if args[:1] == ["--fail-then-hang"]:
    # With the candidate's change, names a failing test, then runs past any timeout; the base passes.
    if pathlib.Path("src/app.txt").read_text() == "app one\\n":
        sys.exit(0)
    print("FAIL: " + args[1] + " boom", flush=True)
    time.sleep(60)
if args[:1] == ["--base-flake"]:
    # Fails for real on a tree carrying the candidate's file; on the base, fails on a flaky test, once or always.
    if pathlib.Path("src/candidate.txt").exists():
        print("FAIL: test_real boom")
        sys.exit(1)
    flag = pathlib.Path(os.environ["MQ_LOG"] + ".base-flaked")
    if args[1] == "always" or not flag.exists():
        flag.write_text("")
        print("FAIL: test_launcher_cancel flaked on the base")
        sys.exit(1)
    sys.exit(0)
if args[:1] == ["--stoppable"]:
    # Fails for real on a tree carrying the candidate's file. On the base, while armed, a run ends as `how` says:
    # it waits for the test to signal its pid (die, or trap and exit 143 or 130), or exits with a code on its own.
    # With `flake`, the first base run fails on a declared flake first. A run past the arming passes.
    if pathlib.Path("src/candidate.txt").exists():
        print("FAIL: test_real boom")
        sys.exit(1)
    how = args[1]
    runs = pathlib.Path(os.environ["MQ_LOG"] + ".base-runs")
    count = int(runs.read_text()) + 1 if runs.exists() else 1
    runs.write_text(str(count))
    if how == "flake" and count == 1:
        print("FAIL: test_launcher_cancel flaked on the base")
        sys.exit(1)
    armed = pathlib.Path(os.environ["MQ_LOG"] + ".armed")
    left = int(armed.read_text()) if armed.exists() else 0
    if left < 1:
        sys.exit(0)
    armed.write_text(str(left - 1))
    if how.startswith("exit:"):
        sys.exit(int(how[5:]))
    import signal
    if how == "term143":
        signal.signal(signal.SIGTERM, lambda *_: os._exit(143))
    if how == "int130":
        signal.signal(signal.SIGINT, lambda *_: os._exit(130))
    pid = os.environ["MQ_LOG"] + ".pid-" + str(count)
    pathlib.Path(pid + ".tmp").write_text(str(os.getpid()))
    os.replace(pid + ".tmp", pid)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        time.sleep(0.05)
    sys.exit(0)
if args[:1] == ["--flake-then-hang"]:
    # Fails on a declared flake a second after it starts; its retry records its pid and runs past any deadline.
    flag = pathlib.Path(os.environ["MQ_LOG"] + ".flaked-" + name)
    if not flag.exists():
        flag.write_text("")
        time.sleep(1)
        print("FAIL: test_flaky flaked")
        sys.exit(1)
    pathlib.Path(os.environ["MQ_LOG"] + ".retry").write_text(str(os.getpid()))
    time.sleep(30)
    sys.exit(0)
if args[:1] == ["--flaky-once"]:
    # Fails the first time only, naming its tests; a flag file remembers the first run.
    flag = pathlib.Path(os.environ["MQ_LOG"] + ".flaked-" + name)
    if not flag.exists():
        flag.write_text("")
        for test in args[1:]:
            print("FAIL: " + test + " flaked")
        sys.exit(1)
    sys.exit(0)
if args[:1] == ["--fails-with"]:
    # Fails on a tree carrying the named file until the test marks it fixed; the base and other trees pass.
    if pathlib.Path(args[1]).exists() and not pathlib.Path(os.environ["MQ_LOG"] + ".fixed-" + name).exists():
        print("FAIL: test_" + name + " boom")
        sys.exit(1)
    sys.exit(0)
if args[:1] == ["--hang-once"]:
    # Says it started, then hangs while the hang flag exists, so a test can kill the runner mid-check.
    pathlib.Path(os.environ["MQ_LOG"] + ".started").write_text(str(os.getpid()))
    while pathlib.Path(os.environ["MQ_LOG"] + ".hang").exists():
        time.sleep(0.1)
    sys.exit(0)
if args[:1] == ["--lead-writes"]:
    # The lead edits another queue item while this check runs. The state tool is the skill's own, so nothing is
    # compiled beside it: the check's declared environment carries no PYTHONDONTWRITEBYTECODE.
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.environ["MQ_SCRIPTS"])
    import delivery_state
    directory = pathlib.Path(os.environ["MQ_STATE"])
    current = delivery_state.read_state(directory)
    delivery_state.patch(directory, writer="lead", version=current["version"],
                         selector="queue[subject=other]", changes={"title": "Renamed by the lead"})
    sys.exit(0)
if args[:1] == ["--snapshot"]:
    # What the views show while this check runs.
    import json
    state = json.loads((pathlib.Path(os.environ["MQ_STATE"]) / "state.json").read_text(encoding="utf-8"))
    now = state["meta"]["checking"]["now"]
    with open(os.environ["MQ_LOG"] + ".snap", "a") as snap:
        snap.write(json.dumps({"check": name, "steps": now["steps"] if now else None,
                               "queue": state["queue"][0]["checks"]}) + "\\n")
    sys.exit(1 if args[1:2] == ["fail"] else 0)
if args[:1] == ["--no-material"]:
    sys.exit(5 if pathlib.Path(".lease-material").exists() else 0)
if args[:1] == ["--always-fail"]:
    sys.exit(1)
if args[:1] == ["--env"]:
    # Says which of the named variables it got, and fails without the first.
    import json
    with open(os.environ["MQ_LOG"] + ".env", "a") as seen:
        seen.write(json.dumps({variable: variable in os.environ for variable in args[1:]}) + "\\n")
    sys.exit(0 if args[1] in os.environ else 1)
import hashlib
built = pathlib.Path(os.environ["MQ_LOG"] + ".built-" + hashlib.sha256(str(pathlib.Path.cwd()).encode()).hexdigest()[:16])
if args[:1] == ["--build"]:
    built.write_text("built\\n")
    sys.exit(0)
if args[:1] == ["--needs-build"]:
    if not built.exists():
        sys.exit(2)
    sys.exit(1 if "FAIL" in pathlib.Path("src/app.txt").read_text() else 0)
if args[:1] == ["--escape"]:
    # A grandchild that leaves the group but keeps the output pipes open.
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    print("escaped a grandchild", flush=True)
    time.sleep(60)
if args[:1] == ["--dirty"]:
    pathlib.Path("stray-output.txt").write_text("left behind\\n")
    sys.exit(0)
if args[:1] == ["--implicit"]:
    # Fails on a change the check does not name.
    sys.exit(1 if "FAIL" in pathlib.Path("src/app.txt").read_text() else 0)
for path in args:
    if "FAIL" in pathlib.Path(path).read_text():
        sys.exit(1)
""",
    "provider.py": """
import json, os, pathlib, sys, time
request = json.load(sys.stdin)
mode = pathlib.Path("tools/provider-mode.txt").read_text().strip()
py = sys.executable
def check(cid, *args, **more):
    item = {"id": cid, "argv": [py, "tools/check.py", cid, *args], "cwd": ".", "reasons": ["changed"], "prerequisites": []}
    item.update(more)
    return item
if mode == "fail":
    sys.exit(2)
if mode == "refuse":
    if os.environ.get("MQ_STEP_TOKEN"):
        sys.stderr.write("asked with " + os.environ["MQ_STEP_TOKEN"] + "\\n")
    sys.stderr.write("over the budget: unit (400s), e2e (700s)\\n")
    sys.exit(3)
if mode == "malformed":
    print("not json")
    sys.exit(0)
if mode == "timeout":
    time.sleep(30)
checks, uncovered = [], []
for change in request["changes"]:
    path = change["path"]
    if path.startswith("src/"):
        if not any(item["id"] == "unit" for item in checks):
            checks.append(check("unit", "src/app.txt"))
    elif path.startswith("tests/"):
        checks.append(check("test:" + path, path))
    elif not path.startswith(("gen/", "notes/", "tools/", ".agents/")):
        uncovered.append(path)
if mode == "empty":
    checks, uncovered = [], []
if mode == "cycle":
    checks = [check("a", prerequisites=["b"]), check("b", prerequisites=["a"])]
if mode == "outside":
    checks = [check("escape", cwd="..")]
if mode == "profile":
    checks = [check("profiled", environmentProfile="missing")]
if mode == "ordered":
    checks = [check("second", prerequisites=["first"]), check("first")]
if mode == "new-cwd":
    tool = str(pathlib.Path("tools/check.py").resolve())
    checks = [{"id": "in-new-dir", "argv": [py, tool, "in-new-dir", "--always-fail"], "cwd": "newdir",
               "reasons": ["changed"], "prerequisites": []}]
if mode == "trio":
    checks = [check("a", "--snapshot"), check("b", "--snapshot", "fail", "src/app.txt"), check("c", "--snapshot"),
              check("d", "--snapshot", prerequisites=["b"])]
if mode == "implicit":
    checks = [check("implicit", "--implicit")]
if mode == "shadow":
    checks = [{"id": "always", "argv": [py, "-c", "pass"], "cwd": ".", "reasons": ["shadow"], "prerequisites": []}]
if mode == "dummy":
    checks = [check("dummy")]
if mode == "titled":
    checks = [check("unit", "src/app.txt", title="Unit tests (webapp) <b>&"), check("plain")]
if mode == "long-title":
    checks = [check("unit", "src/app.txt", title="Behaviour scenario: " + "x" * 400)]
if mode == "exact-title":
    checks = [check("unit", "src/app.txt", title="T" * 200)]
if mode == "empty-title":
    checks = [check("unit", "src/app.txt", title="")]
if mode == "prereq":
    checks = [check("build", "--build"), check("needs-build", "--needs-build", prerequisites=["build"])]
if mode == "dirty":
    checks = [check("dirty", "--dirty")]
if mode == "escape":
    checks = [check("escape", "--escape", "src/app.txt", timeoutSeconds=2)]
if mode == "ceiling":
    checks = [check("long", timeoutSeconds=999)]
if mode == "slow-child":
    checks = [check("slow", "--sleep-child", "src/app.txt", timeoutSeconds=2)]
print(json.dumps({"checks": checks, "widened": mode == "widened", "uncovered": uncovered}))
""",
    "forge.py": """
import json, os, subprocess, sys
remote = os.environ["MQ_REMOTE"]
def tip(branch):
    listed = subprocess.run(["git", "ls-remote", "--heads", remote, "refs/heads/" + branch],
                            capture_output=True, text=True, check=True).stdout.split()
    return listed[0] if listed else None
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("forge " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "ready":
    sys.exit(1 if os.environ.get("MQ_READY") == "refuse" else 0)
branch, expected = sys.argv[2], sys.argv[3]
if os.environ.get("MQ_MERGE") == "hang":
    import time
    time.sleep(30)
if os.environ.get("MQ_MERGE") == "loud":
    # A refusal that says why, and echoes what a careless helper might: secrets among the reason.
    sys.stderr.write("POST /repos/acme/shop/pulls/7/merge\\n" + "x" * int(os.environ.get("MQ_MERGE_PAD", "0"))
                     + "token=ghx_keyedvalue123 Authorization: Bearer abc.def.ghi\\n"
                     # On a line of their own, so only the environment and token-shape rules can remove them.
                     + os.environ.get("MQ_FORGE_TOKEN", "") + " ghp_" + "A" * 36 + "\\nmerge refused: Head branch was modified. Review and try the merge again.\\n")
    sys.exit(1)
if os.environ.get("MQ_MERGE") == "delete":
    # A forge that deletes the branch and still reports the merge refused.
    git("push", "--quiet", remote, ":refs/heads/" + branch)
    sys.exit(1)
if os.environ.get("MQ_MERGE") in ("refuse", "refuse " + branch) or tip(branch) != expected:
    sys.exit(1)
onto = sys.argv[sys.argv.index("--onto") + 1] if "--onto" in sys.argv else "main"
base = tip(onto)
git("fetch", "--quiet", remote, "+refs/heads/" + onto + ":refs/forge/main", "+refs/heads/" + branch + ":refs/forge/candidate")
tree = git("rev-parse", expected + "^{tree}")
if os.environ.get("MQ_MERGE") == "unverified":
    tree = git("rev-parse", base + "^{tree}")
if os.environ.get("MQ_MERGE") == "merge-tree":
    # A forge that merges onto whatever the base holds now, as a real one does.
    tree = git("merge-tree", "--write-tree", "--no-messages", base, expected).splitlines()[0]
parents = ["-p", expected, "-p", base] if os.environ.get("MQ_MERGE") == "swapped" else ["-p", base, "-p", expected]
if os.environ.get("MQ_MERGE") == "squash":
    # One new commit on the base with the candidate's tree, as a squash merge makes.
    parents = ["-p", base]
commit = git("commit-tree", tree, *parents, "-m", "Merge " + branch)
# The forge is the adopter's own tool: it, not the runner, owns its push settings.
git("-c", "push.gpgSign=false", "push", "--quiet", "--force-with-lease=refs/heads/" + onto + ":" + base, remote,
    commit + ":refs/heads/" + onto)
""",
    "lease.py": """
import os, pathlib, sys
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("lease " + sys.argv[1] + "\\n")
if sys.argv[1] == "on":
    pathlib.Path(".lease-material").write_text("held\\n")
else:
    pathlib.Path(".lease-material").unlink(missing_ok=True)
    if os.environ.get("MQ_WITHDRAW") == "fail":
        sys.stderr.write("withdraw refused for " + os.environ.get("MQ_STEP_TOKEN", "") + "\\n")
        sys.exit(1)
""",
    "leadinput.py": """
import os, pathlib, sys, time
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("input material=" + str(pathlib.Path(".lease-material").exists()) + "\\n")
mode = os.environ.get("MQ_INPUT")
if mode == "fail":
    sys.exit(4)
if mode == "timeout":
    time.sleep(30)
pathlib.Path("gen-api").mkdir(exist_ok=True)
(pathlib.Path("gen-api") / "api.txt").write_text("api for " + "".join(sorted(p.name for p in pathlib.Path("src").glob("*.txt"))) + "\\n")
""",
    "hold.py": """
import os, pathlib, sys, time
# Fails at once on a tree carrying the candidate's file; on the base, runs until the test says how it ended.
if pathlib.Path("src/candidate.txt").exists():
    print("FAIL: test_held boom")
    sys.exit(1)
ended = pathlib.Path(os.environ["MQ_LOG"] + ".ended")
for _ in range(1500):
    if ended.exists():
        sys.exit(int(ended.read_text()))
    time.sleep(0.02)
sys.exit(70)
""",
    "probe.py": """
import os, pathlib, subprocess, sys, time
# probe.py NAME HOW PATH: looks for PATH as HOW says, and fails when it isn't there.
name, how, path = sys.argv[1:4]
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("check " + name + " -\\n")
if how == "open":
    pathlib.Path(path).read_text()
if how == "wants":
    # docs/wants.txt, which its command doesn't name, holds the paths to open, one a line.
    for wanted in pathlib.Path("docs/wants.txt").read_text().split():
        pathlib.Path(wanted).read_text()
if how == "child":
    sys.exit(subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1]).read()", path]).returncode)
if how == "git":
    sys.exit(subprocess.run(["git", "show", "HEAD:" + path]).returncode)
if how == "object":
    # Whatever commit holds it: the file's own object, which docs/needed.txt's text names.
    named = subprocess.run(["git", "hash-object", "--stdin"], input=b"needed\\n", capture_output=True).stdout.decode()
    sys.exit(subprocess.run(["git", "cat-file", "-e", named.strip()]).returncode)
if how == "folder":
    sys.exit(0 if os.path.basename(path) in os.listdir(os.path.dirname(path)) else 1)
if how == "parents":
    child = "import pathlib, sys; sys.exit(not any((up / sys.argv[1]).exists() for up in pathlib.Path.cwd().parents))"
    sys.exit(subprocess.run([sys.executable, "-c", child, path]).returncode)
if how == "write":
    pathlib.Path(path).write_text("written by the check\\n")
if how == "remove":
    pathlib.Path(path).unlink()
if how == "write-and-die":
    pathlib.Path(path).write_text("half done\\n")
    os.kill(os.getpid(), 15)
if how == "modes":
    sys.exit(0 if os.access(path + "/run.sh", os.X_OK) and not os.access(path + "/needed.txt", os.X_OK)
             and os.readlink(path + "/link") == "needed.txt" else 1)
if how == "hold":
    pathlib.Path(os.environ["MQ_LOG"] + ".holding").write_text(str(pathlib.Path.cwd()))
    while pathlib.Path(os.environ["MQ_LOG"] + ".hold").exists():
        time.sleep(0.05)
    pathlib.Path(path).read_text()
""",
    "release.py": """
import os, sys
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("release " + sys.argv[1] + "\\n")
sys.exit(1 if sys.argv[1] in os.environ.get("MQ_RELEASE_FAIL", "").split(",") else 0)
""",
}


def run(*args: str, cwd: Path, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, capture_output=True, text=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@t"},
    )
    if check and completed.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {completed.stderr}")
    return completed.stdout.strip()


def seed_base(remote: Path, files: dict[str, str]) -> None:
    """Commit ``files`` as main's first commit straight into a bare ``remote``, with no checkout to write and remove."""
    stream = io.BytesIO()
    stream.write(f"commit refs/heads/main\ncommitter t <t@t> {int(time.time())} +0000\ndata 4\nbase\n".encode())
    for relative, text in files.items():
        data = text.encode("utf-8")
        stream.write(f"M 100644 inline {relative}\ndata {len(data)}\n".encode() + data + b"\n")
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "fastimport.unpackLimit=1", "fast-import", "--quiet"], cwd=remote,
                   input=stream.getvalue(), capture_output=True, check=True)


def check_entry(cid: str, *args: str, **more: object) -> dict:
    entry = {"id": cid, "argv": [PY, "tools/check.py", cid, *args], "cwd": ".", "reasons": [cid], "prerequisites": []}
    entry.update(more)
    return entry


class Adopter:
    """A remote, the operator's clone, a lane clone and a delivery state."""

    def __init__(self, root: Path, binding_changes: dict | None = None, mode: str = "normal") -> None:
        self.root = root
        self.remote = root / "remote.git"
        self.operator = root / "operator"
        self.state = root / "state"
        self.work = root / "work"
        self.log = root / "log.txt"
        self.log.write_text("")
        run("init", "--quiet", "--bare", "--initial-branch=main", str(self.remote), cwd=root)
        quieten(self.remote)
        files = {f"tools/{name}": text.lstrip() for name, text in TOOLS.items()}
        files |= {"tools/provider-mode.txt": mode + "\n", "src/app.txt": "app one\n", "src/lib.txt": "lib one\n",
                  "gen/generated.txt": "app one\nlib one\n", "tests/test_base.txt": "ok\n"}
        self.binding = self.default_binding()
        for key, value in (binding_changes or {}).items():
            self.binding[key] = value
        files[".agents/orchestration.json"] = json.dumps(self.binding, indent=2) + "\n"
        seed_base(self.remote, files)
        quiet_clone(self.remote, self.operator)
        state_tool.init(self.state, "Fixture delivery")

    @property
    def lane(self) -> Path:
        """The lane's clone, made when a test first reaches for it: many only ever read the binding or the queue."""
        lane = self.root / "lane"
        if not lane.exists():
            # The lane commits the bytes it means: Git for Windows' system setting would convert them, from the clone's own checkout on.
            quiet_clone(self.remote, lane, settings="[core]\n\tautocrlf = false\n")
        return lane

    def default_binding(self) -> dict:
        return {
            "schemaVersion": "orchestration-binding/1",
            "base": {"remote": "origin", "ref": "main"},
            "workRoot": str(self.work),
            "candidate": [PY, "tools/candidate.py", "{candidate}"],
            "prepare": [],
            "hooks": "bypass",
            "regenerable": {"paths": ["gen/**"], "regenerators": [[PY, "tools/regen.py"]]},
            "postSync": [{"argv": [PY, "tools/fingerprint.py", "{baseHead}"], "paths": ["notes/fingerprint.txt"]}],
            "leadInputs": [
                {"id": "api", "argv": [PY, "tools/leadinput.py"], "paths": ["gen-api/**"], "lease": "backend"},
            ],
            "profiles": {"default": {"environment": {"MQ_PROFILE_HEAD": "{head}"}}},
            "provider": {
                "argv": [PY, "tools/provider.py"], "cwd": ".", "timeoutSeconds": 3,
                "providerInputs": ["tools/provider.py", "tools/provider-mode.txt"],
            },
            "alwaysRun": [check_entry("always", environmentProfile="default")],
            "fallback": [check_entry("fallback")],
            "checkTimeoutSeconds": 20,
            "checkTimeoutCeiling": 60,
            "environment": {"MQ_REMOTE": str(self.remote), "MQ_LOG": str(self.log)},
            "ready": [PY, "tools/forge.py", "ready", "{candidate}"],
            "merge": [PY, "tools/forge.py", "merge", "{branch}", "{expectedHead}"],
            "release": [
                {"id": "backend", "argv": [PY, "tools/release.py", "backend"], "stopsOnFailure": True, "requiresApproval": False},
                {"id": "clients", "argv": [PY, "tools/release.py", "clients"], "stopsOnFailure": True, "requiresApproval": True},
                {"id": "docs", "argv": [PY, "tools/release.py", "docs"], "stopsOnFailure": False, "requiresApproval": False},
            ],
            "fullHealth": [PY, "tools/check.py", "full"],
            "leases": [{
                "id": "backend", "description": "The shared development backend.", "defaultHolder": "lead",
                "materialize": [PY, "tools/lease.py", "on"], "withdraw": [PY, "tools/lease.py", "off"],
            }],
            "state": {"directory": str(self.state), "renderers": [], "publishers": []},
        }

    @staticmethod
    def write(checkout: Path, relative: str, text: str) -> None:
        path = checkout / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        # Bytes, not text: Windows would turn this fixture's own \r\n into \r\r\n.
        path.write_bytes(text.encode("utf-8"))

    def tip(self, branch: str) -> str:
        return run("ls-remote", "--heads", str(self.remote), f"refs/heads/{branch}", cwd=self.root).split()[0]

    def queued(self, subject: str) -> str | None:
        """The commit the remote's queue ref for ``subject`` holds, or None when it has none."""
        ref = f"refs/merge-queue/{subject}"
        listed = run("ls-remote", str(self.remote), ref, cwd=self.root).splitlines()
        return next((line.split()[0] for line in listed if line.split()[1:] == [ref]), None)

    def lane_push(self, branch: str, files: dict[str, str]) -> str:
        """Commit ``files`` on top of the branch as the remote has it, and push it without forcing."""
        run("fetch", "--quiet", "origin", cwd=self.lane)
        run("checkout", "--quiet", "-B", branch, f"origin/{branch}", cwd=self.lane)
        for relative, text in files.items():
            self.write(self.lane, relative, text)
        run("add", "--all", cwd=self.lane)
        run("commit", "--quiet", "-m", f"fix {branch}", cwd=self.lane)
        run("push", "--quiet", "origin", f"{branch}:{branch}", cwd=self.lane)
        return run("rev-parse", "HEAD", cwd=self.lane)

    def lane_commit(self, branch: str, files: dict[str, str], *, start: str = "origin/main") -> str:
        run("fetch", "--quiet", "origin", cwd=self.lane)
        if run("rev-parse", "--verify", "-q", f"refs/heads/{branch}", cwd=self.lane, check=False):
            run("checkout", "--quiet", branch, cwd=self.lane)
            run("reset", "--quiet", "--hard", f"origin/{branch}", cwd=self.lane)
        else:
            run("checkout", "--quiet", "-b", branch, start, cwd=self.lane)
        for relative, text in files.items():
            self.write(self.lane, relative, text)
        run("add", "--all", cwd=self.lane)
        run("commit", "--quiet", "-m", f"change {branch}", cwd=self.lane)
        run("push", "--quiet", "--force", "origin", f"{branch}:{branch}", cwd=self.lane)
        return run("rev-parse", "HEAD", cwd=self.lane)

    def advance_base(self, files: dict[str, str]) -> str:
        run("fetch", "--quiet", "origin", cwd=self.lane)
        run("checkout", "--quiet", "-B", "base-work", "origin/main", cwd=self.lane)
        for relative, text in files.items():
            self.write(self.lane, relative, text)
        run("add", "--all", cwd=self.lane)
        run("commit", "--quiet", "-m", "advance base", cwd=self.lane)
        run("push", "--quiet", "origin", "base-work:main", cwd=self.lane)
        return run("rev-parse", "HEAD", cwd=self.lane)

    def lead_write(self, write: Callable[[dict], dict]) -> None:
        """Write as the lead, as a real lead does while a runner may write too: read again and retry a stale version."""
        for _ in range(20):
            try:
                write(state_tool.read_state(self.state))
                return
            except state_tool.StateError as error:
                if error.code != "version_stale":
                    raise
        raise AssertionError("the record kept moving under the lead's write")

    def enqueue(self, subject: str, head: str, lead_inputs: list[str] | None = None) -> None:
        def write(state: dict) -> dict:
            item = {
                "order": len(state["queue"]) + 1, "subject": subject, "title": f"Candidate {subject}",
                "lane": "lane-1", "stage": "queued", "head": head, "syncedHead": None,
                "leadInputs": lead_inputs or [], "reportedRounds": 2, "runId": None, "checks": [],
            }
            return state_tool.patch(self.state, writer="lead", version=state["version"],
                                    changes={"queue": [*state["queue"], item]})

        self.lead_write(write)

    def lead_set(self, subject: str, **fields: object) -> None:
        self.lead_write(lambda state: state_tool.patch(self.state, writer="lead", version=state["version"],
                                                       selector=f"queue[subject={subject}]", changes=fields))

    def grant(self, lease: str, holder: str = "lead") -> None:
        state = state_tool.read_state(self.state)
        leases = [*state["leases"], {"id": lease, "holder": holder, "since": state_tool.now()}]
        state_tool.patch(self.state, writer="lead", version=state["version"], changes={"leases": leases})

    def runner(self, **options: object) -> "queue.Runner":
        return queue.Runner(self.operator, self.state, remote="origin", base="main", **options)

    def item(self, subject: str) -> dict:
        return next(item for item in state_tool.read_state(self.state)["queue"] if item["subject"] == subject)

    def log_lines(self) -> list[str]:
        return self.log.read_text().splitlines()

    def show(self, revision: str, path: str) -> str:
        run("fetch", "--quiet", "origin", cwd=self.lane)
        return run("show", f"{revision}:{path}", cwd=self.lane)


def sentence_entries(*entries: tuple[str, str, str | None]) -> list[dict]:
    """Entries as a writer journaled them before it wrote facts: only a sentence, which the journal now refuses."""
    return [{"at": state_tool.now(), "id": number, "kind": kind, "lane": None, "subject": subject, "summary": words}
            for number, (kind, words, subject) in enumerate(entries, start=1)]


def journaled(adopter: Adopter, kind: str, subject: str | None = None) -> list[dict]:
    """The record's entries of one kind, on one subject when one is named, in order."""
    return [entry for entry in state_tool.read_journal(adopter.state)
            if entry["kind"] == kind and (subject is None or entry.get("subject") == subject)]


def remove_tree(path: Path) -> None:
    # Git writes its objects read-only, and Windows refuses to delete a read-only file.
    if os.name == "nt":
        for folder, _, files in os.walk(path):
            for name in files:
                os.chmod(os.path.join(folder, name), stat.S_IWRITE)
    shutil.rmtree(path)


class MergeQueueTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="merge-queue-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.directory, True)
        # Each test's own empty machine ledger, at the default capacity, which every queue it starts inherits: no
        # test's claims, costs or capacity reach another's.
        self.machine_directory = self.directory / "machine"
        patched = mock.patch.dict(os.environ, {"AGENT_SKILLS_MACHINE_DIR": str(self.machine_directory)})
        patched.start()
        self.addCleanup(patched.stop)
        os.environ.pop("AGENT_SKILLS_MACHINE_CLAIM", None)

    # A class whose cases never read their own folder sets this, and each binding's adopter is built once and kept.
    keep_adopters = False

    def adopter(self, binding_changes: dict | None = None, mode: str = "normal") -> Adopter:
        def built_adopter() -> Adopter:
            return Adopter(self.directory, binding_changes, mode)

        return self.kept(built_adopter, binding_changes, mode) if self.keep_adopters else built_adopter()

    def kept(self, build: Callable[[], Adopter], *key: object) -> Adopter:
        """The adopter `build` makes, built once for the class and kept; each later case asking for the same one gets that
        copy put back in the folder it was built in, so every path its binding, clones and record hold is the one it was
        built with, and its own machine ledger with it. A case may ask more than once, for a fresh copy each time. A
        class whose cases run in one process shares the builds across them; a class split into units shares them within
        each unit."""
        cls = type(self)
        builds = cls.__dict__.get("kept_adopters")
        if builds is None:
            builds = cls.kept_adopters = {}
            cls.addClassCleanup(lambda: [shutil.rmtree(copied.parent, ignore_errors=True) for _, copied in builds.values()])
            cls.addClassCleanup(delattr, cls, "kept_adopters")
        name = repr((build.__name__, key))
        if name not in builds:
            adopter = build()
            copied = Path(tempfile.mkdtemp(prefix="kept-adopter-")) / "built"
            shutil.copytree(adopter.root, copied, symlinks=True)
            builds[name] = (copy.copy(adopter), copied)
            adopter.binding = copy.deepcopy(adopter.binding)
            return adopter
        original, copied = builds[name]
        if original.root.exists():
            remove_tree(original.root)
        shutil.copytree(copied, original.root, symlinks=True)
        self.addCleanup(shutil.rmtree, original.root, True)
        patched = mock.patch.dict(os.environ, {"AGENT_SKILLS_MACHINE_DIR": str(original.root / "machine")})
        patched.start()
        self.addCleanup(patched.stop)
        adopter = copy.copy(original)
        adopter.binding = copy.deepcopy(original.binding)
        return adopter


    def fresh(self) -> None:
        remove_tree(self.directory)
        self.directory.mkdir()

    def environment_adopter(self, extra: dict[str, str], binding_changes: dict | None = None) -> Adopter:
        environment = {
            "MQ_REMOTE": str(self.directory / "remote.git"), "MQ_LOG": str(self.directory / "log.txt"), **extra,
        }
        return self.adopter({"environment": environment, **(binding_changes or {})})

    def candidate(self, adopter: Adopter, files: dict[str, str] | None = None, name: str = "feature") -> str:
        head = adopter.lane_commit(name, files or {"src/app.txt": "app two\n"})
        adopter.enqueue(name, head)
        return head

    def run_queue(self, adopter: Adopter, *subjects: str, **options: object) -> list:
        return adopter.runner(**options).run_command("run", list(subjects))

    def assertStopped(self, results: list, reason: str) -> dict:
        last = results[-1].document()
        self.assertIn(last["outcome"], ("stopped", "refused"), last)
        self.assertEqual(last["stop"]["reason"], reason, last["stop"])
        return last

    def assertFacts(self, entry: dict, kind: str, data: dict, because: Iterable[dict] = (),
                    answers: Iterable[dict] = ()) -> None:
        """An entry's kind, the exact value of every field, and the entries it names as its cause and answers."""
        self.assertEqual(entry["kind"], kind, entry)
        self.assertEqual(entry.get("data"), data, entry)
        self.assertEqual(entry.get("because", []), [named["id"] for named in because], entry)
        self.assertEqual(entry.get("answers", []), [named["id"] for named in answers], entry)


class FixtureMaintenanceTests(MergeQueueTestCase):
    """No git in a fixture starts automatic maintenance, so nothing repacks a repository a test is still reading.

    Git starts a detached `git maintenance run --auto` after a push, a fetch or a
    commit, and from Git 2.52 its default strategy repacks geometrically on nearly
    every push: it writes a temporary `bitmap-ref-tips` file and deletes the packs
    it merged, beside a test's next clone, fetch or push. On a loaded machine the
    detached repack outlives the command that started it, which is how a fixture
    clone failed to copy a vanished `bitmap-ref-tips` file and a batch landing
    stopped on `runner_error` rather than `batch_tree_mismatch`. `quieten` sets
    `maintenance.auto = false` on every repository the fixture makes.
    """

    MAINTENANCE = ("maintenance", "gc", "repack", "multi-pack-index", "pack-refs")

    def started(self, trace: Path) -> list[list[str]]:
        """Every git command the trace saw start, as its argv after the program."""
        commands = []
        for path in trace.iterdir():
            for line in path.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if event.get("event") in ("start", "child_start"):
                    commands.append([str(part) for part in event.get("argv", [])[1:]])
        return commands

    def test_a_batch_whose_base_moves_starts_no_maintenance_in_any_fixture_repository(self) -> None:
        trace = self.directory / "trace"
        trace.mkdir()
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": str(trace)}):
            adopter = self.adopter()
            subjects = ["first", "second", "third"]
            for name, path in zip(subjects, ("src/lib.txt", "src/app.txt", "src/extra.txt")):
                self.candidate(adopter, {path: f"{name}\n"}, name=name)

            def push_base(runner, subject) -> None:
                if subject == "first":
                    adopter.advance_base({"src/other.txt": "other\n"})

            results = adopter.runner(seams={"before_batch_landing": push_base}).run_command("batch", subjects)
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["first"]["stop"]["reason"], "batch_tree_mismatch", documents["first"]["stop"])
        commands = self.started(trace)
        # The trace saw the fixture's pushes and the runner's fetches, so an empty match is not an empty trace.
        self.assertTrue(any("push" in command for command in commands), commands[:20])
        self.assertTrue(any("receive-pack" in " ".join(command) for command in commands), commands[:20])
        maintenance = [command for command in commands if any(word in command for word in self.MAINTENANCE)]
        self.assertEqual(maintenance, [])

    def test_every_repository_the_fixture_makes_turns_automatic_maintenance_off(self) -> None:
        adopter = self.adopter()
        lane = adopter.lane
        for repository in (adopter.remote, adopter.operator, lane):
            for name, value in (("maintenance.auto", "false"), ("receive.autoGc", "false"), ("gc.auto", "0")):
                with self.subTest(repository.name, setting=name):
                    self.assertEqual(run("config", "--get", name, cwd=repository), value)


class LeadWriteTests(MergeQueueTestCase):
    """A lead's write while serve runs reads the record again when the runner wrote first, as a real lead does."""

    def test_the_lead_writes_again_when_the_runner_wrote_between_its_read_and_its_write(self) -> None:
        adopter = self.adopter()
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        real = state_tool.read_state
        raced: list[bool] = []

        def runner_writes_after_the_read(directory: Path, **kwargs) -> dict:
            state = real(directory, **kwargs)
            if not raced and not kwargs.get("for_write"):
                raced.append(True)
                # serve records something between the lead's read and its write.
                state_tool.patch(directory, writer="runner", version=state["version"],
                                 assignments={"/meta/baseHead": "c" * 40})
            return state

        with mock.patch.object(state_tool, "read_state", runner_writes_after_the_read):
            adopter.enqueue("feature", head)
        self.assertEqual(raced, [True])
        self.assertEqual(adopter.item("feature")["head"], head)
        self.assertEqual(state_tool.read_state(adopter.state)["meta"]["baseHead"], "c" * 40, "the runner's write stands")


class CheckModeTests(MergeQueueTestCase):
    def hooks(self) -> dict:
        return {
            "ready": [PY, "tools/forge.py", "ready", "{candidate}", "{checkMode}"],
            "merge": [PY, "tools/forge.py", "merge", "{branch}", "{expectedHead}", "{checkMode}"],
        }

    def test_single_merge_hooks_receive_single(self) -> None:
        adopter = self.adopter(self.hooks())
        self.candidate(adopter)
        with mock.patch.dict(os.environ, {"checkMode": "batch", "CHECK_MODE": "batch"}):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].outcome, "merged")
        synced = adopter.item("feature")["syncedHead"]
        self.assertIn("forge ready feature single", adopter.log_lines())
        self.assertIn(f"forge merge feature {synced} single", adopter.log_lines())

    def test_batch_merge_hooks_receive_batch_for_each_member(self) -> None:
        adopter = self.adopter(self.hooks())
        for subject, changes in [("first", {"src/lib.txt": "changed lib\n"}), ("second", {"src/app.txt": "changed app\n"})]:
            self.candidate(adopter, changes, name=subject)
        results = adopter.runner().run_command("batch", ["first", "second"])
        self.assertEqual([result.outcome for result in results], ["merged", "merged"])
        for subject in ["first", "second"]:
            synced = adopter.item(subject)["syncedHead"]
            self.assertIn(f"forge ready {subject} batch", adopter.log_lines())
            self.assertIn(f"forge merge {subject} {synced} batch", adopter.log_lines())

    def test_check_mode_context_is_an_exact_enum_and_unavailable_before_merge(self) -> None:
        for mode in ["single", "batch"]:
            self.assertEqual(queue.Context({"checkMode": mode}).argv(["{checkMode}", "--mode={checkMode}"]), [mode, "--mode={checkMode}"])
        for values in [{}, *[{"checkMode": invalid} for invalid in ["", "Single", "batch ", "unknown", None, 0, False, [], {}]]]:
            with self.subTest(values=values), self.assertRaises(queue.Stop) as caught:
                queue.Context(values).argv(["{checkMode}"])
            self.assertEqual(caught.exception.reason, "binding_invalid")

    def test_hook_placeholder_preserves_binding_schema_compatibility(self) -> None:
        adopter = self.adopter(self.hooks())
        self.assertEqual(queue.binding_errors(adopter.binding), [])
        self.assertTrue(Draft202012Validator(schema("orchestration-binding")).is_valid(adopter.binding))


# The rule for which bases a binding serves; run-delivery's copy of it is pinned to the same table.
SERVING_BINDING = {"base": {"remote": "origin", "ref": "main"}, "bases": ["integration-*", "hotfix", "release-1.2", "rel?ase"]}
SERVING_RULE = {"main": True, "hotfix": True, "integration-2": True, "integration-": True, "integration-[2]": True,
                "integration-2/x": False, "release/1": False, "hotfix-1": False, "xintegration-2": False,
                "release-1.2": True, "release-1x2": False, "rel?ase": True, "release": False, "relase": False}


class BasesTests(MergeQueueTestCase):
    """A binding that names its bases serves a delivery to any of them; one without serves only base.ref."""

    def cut(self, adopter: Adopter, branch: str) -> None:
        run("push", "--quiet", "origin", f"origin/main:refs/heads/{branch}", cwd=adopter.lane)

    def runner_on(self, adopter: Adopter, base: str) -> "queue.Runner":
        return queue.Runner(adopter.operator, adopter.state, remote="origin", base=base)

    def bases_adopter(self, bases: list[str] | None) -> Adopter:
        merge = [PY, "tools/forge.py", "merge", "{branch}", "{expectedHead}", "--onto", "{base}"]
        return self.adopter({"merge": merge, **({"bases": bases} if bases is not None else {})})

    def test_a_queue_merge_lands_on_a_base_the_binding_serves(self) -> None:
        adopter = self.bases_adopter(["main", "integration-*"])
        self.cut(adopter, "integration-2")
        before_main = adopter.tip("main")
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"}, start="origin/integration-2")
        adopter.enqueue("feature", head)
        results = self.runner_on(adopter, "integration-2").run_command("run", ["feature"])
        self.assertEqual(results[-1].outcome, "merged", results[-1].document())
        self.assertEqual(adopter.show("origin/integration-2", "src/app.txt"), "app two")
        self.assertEqual(adopter.tip("main"), before_main, "the merge landed on another base")

    def test_a_base_outside_the_bases_is_refused_with_the_guide_anchor(self) -> None:
        adopter = self.bases_adopter(["main", "integration-*"])
        for branch in ("release/1", "integration-2/sub"):
            self.cut(adopter, branch)
            with self.subTest(branch=branch):
                head = adopter.lane_commit(f"feature-{len(branch)}", {"src/app.txt": "app two\n"},
                                           start=f"origin/{branch}")
                adopter.enqueue(f"feature-{len(branch)}", head)
                results = self.runner_on(adopter, branch).run_command("run", [f"feature-{len(branch)}"])
                document = self.assertStopped(results, "binding_invalid")
                self.assertIn(f"the binding doesn't serve the base {branch}", document["stop"]["detail"])
                self.assertIn("bases", document["stop"]["detail"])
                self.assertIn("orchestration-guide.md#base-mismatch", document["stop"]["detail"])

    def test_a_binding_without_bases_refuses_another_base_as_before(self) -> None:
        adopter = self.bases_adopter(None)
        self.cut(adopter, "integration-2")
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"}, start="origin/integration-2")
        adopter.enqueue("feature", head)
        results = self.runner_on(adopter, "integration-2").run_command("run", ["feature"])
        document = self.assertStopped(results, "binding_invalid")
        self.assertIn("the binding doesn't serve the base integration-2", document["stop"]["detail"])
        results = self.runner_on(adopter, "main").run_command("run", ["feature"])
        self.assertEqual(results[-1].outcome, "merged", results[-1].document())

    def test_a_binding_naming_another_remote_is_still_refused(self) -> None:
        adopter = self.bases_adopter(["main"])
        binding = {**adopter.binding, "base": {"remote": "upstream", "ref": "main"}}
        adopter.advance_base({".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")
        self.assertIn("remote", document["stop"]["detail"])

    def test_the_serving_rule(self) -> None:
        for name, expected in SERVING_RULE.items():
            with self.subTest(base=name):
                self.assertEqual(queue.serves(SERVING_BINDING, name), expected)
        self.assertFalse(queue.serves({"base": {"remote": "origin", "ref": "main"}}, "integration-2"))


class CandidatePinningTests(MergeQueueTestCase):
    def test_a_clean_candidate_merges_at_its_synced_head(self) -> None:
        adopter = self.adopter()
        base = adopter.tip("main")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        documents = [result.document() for result in results]
        self.assertEqual([document["outcome"] for document in documents], ["synced", "checked", "merged"])
        synced = adopter.item("feature")["syncedHead"]
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertIn(f"forge merge feature {synced}", adopter.log_lines())
        merged = adopter.tip("main")
        self.assertEqual(documents[-1]["mergedHead"], merged)
        # A merge-commit landing records the commit it landed as, in the write that marked it merged.
        self.assertEqual(adopter.item("feature")["landedSha"], merged)
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertEqual(run("rev-parse", f"{merged}^{{tree}}", cwd=adopter.lane), run("rev-parse", f"{synced}^{{tree}}", cwd=adopter.lane))
        self.assertEqual(run("rev-parse", f"{merged}^1", cwd=adopter.lane), base)
        for document in documents:
            self.assertEqual(Draft202012Validator(schema("merge-queue-result")).is_valid(document), True)

    def test_a_push_between_check_and_merge_stops_with_candidate_moved(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        before_main = adopter.tip("main")

        def lane_pushes(runner, subject):
            adopter.lane_commit("feature", {"src/app.txt": "unreviewed\n"})

        results = self.run_queue(adopter, "feature", seams={"before_merge": lane_pushes})
        self.assertStopped(results, "candidate_moved")
        self.assertEqual(adopter.tip("main"), before_main)
        self.assertNotIn("forge merge", " ".join(adopter.log_lines()))


class RegionDiffTests(MergeQueueTestCase):
    def test_an_insertion_at_an_edge_is_the_span_s_unless_another_lane_claims_the_far_side(self) -> None:
        adopter = self.adopter()
        path = "src/shared[1].txt"
        lines = [f"line {number}\n" for number in range(1, 13)]
        anchor = adopter.advance_base({path: "".join(lines)})
        claims = [{"lane": "lane-1", "path": path, "baseHead": anchor, "start": 3, "end": 6},
                  {"lane": "lane-1", "path": path, "baseHead": anchor, "start": 6, "end": 9}]
        above = {"lane": "lane-2", "path": path, "baseHead": anchor, "start": 1, "end": 3}
        below = {"lane": "lane-2", "path": path, "baseHead": anchor, "start": 9, "end": 13}
        heads = {name: adopter.lane_commit(name, {path: "".join(changed)}) for name, changed in {
            "start": lines[:2] + ["inserted\n"] + lines[2:],
            "edge-between-claims": lines[:5] + ["inserted\n"] + lines[5:],
            "end": lines[:8] + ["inserted\n"] + lines[8:],
            "last-line-replaced-with-more": lines[:7] + [lines[7], "more\n"] + lines[8:],
            "spanning": lines[:4] + ["replaced\n"] + lines[7:],
        }.items()}
        for name in ("start", "edge-between-claims", "end", "last-line-replaced-with-more"):
            with self.subTest(allowed=name):
                queue.region_ownership.check_change(adopter.lane, path, anchor, heads[name], claims)
                queue.region_ownership.check_change(adopter.lane, path, anchor, heads[name], claims,
                                                    others=[below] if name == "start" else [above])
        for name, others, lane in (("start", [above], "lane-2"), ("end", [below], "lane-2"),
                                   ("last-line-replaced-with-more", [below], "lane-2"), ("spanning", [], None)):
            with self.subTest(refused=name):
                with self.assertRaisesRegex(queue.region_ownership.RegionError, "outside a single owned span") as caught:
                    queue.region_ownership.check_change(adopter.lane, path, anchor, heads[name], claims, others=others)
                if lane:
                    self.assertIn(f"next to {lane}'s claim", str(caught.exception))
        # The queue's own check reads the other lanes' claims from the record, and judges alike.
        state = {"laneRegions": [*claims, above, below]}
        from types import SimpleNamespace
        runner = SimpleNamespace(state=lambda: state)
        item = {"lane": "lane-1"}
        queue.Runner.check_regions(runner, item, adopter.lane, anchor, heads["edge-between-claims"])
        for name in ("start", "end"):
            with self.subTest(queue=name), self.assertRaises(queue.Stop) as caught:
                queue.Runner.check_regions(runner, item, adopter.lane, anchor, heads[name])
            self.assertEqual(caught.exception.reason, "unreviewed_change")
            self.assertIn("next to lane-2's claim", caught.exception.detail)
        state["laneRegions"] = claims
        queue.Runner.check_regions(runner, item, adopter.lane, anchor, heads["start"])

    def test_base_edits_to_the_region_or_its_boundary_require_a_regrant(self) -> None:
        adopter = self.adopter()
        path = "src/shared.txt"
        lines = [f"line {number}\n" for number in range(1, 13)]
        anchor = adopter.advance_base({path: "".join(lines)})
        claim = {"path": path, "baseHead": anchor, "start": 4, "end": 9}
        shifted = adopter.advance_base({path: "above\n" + "".join(lines)})
        self.assertEqual(queue.region_ownership.mapped(adopter.lane, claim, shifted), (5, 10))
        at_edge = adopter.advance_base({path: "".join(lines[:3] + [lines[3]] + lines[3:])})
        for head in (at_edge, adopter.advance_base({path: "".join(lines[:4] + ["new text\n"] + lines[5:])})):
            with self.assertRaisesRegex(queue.region_ownership.RegionError, "Regrant it against the current base"):
                queue.region_ownership.mapped(adopter.lane, claim, head)

    def test_a_deleted_duplicate_block_makes_mapping_ambiguous(self) -> None:
        adopter = self.adopter()
        path = "src/shared.txt"
        anchor = adopter.advance_base({path: "header\nA\nB\nC\nA\nB\nC\nfooter\n"})
        target = adopter.advance_base({path: "header\nA\nB\nC\nfooter\n"})
        claim = {"path": path, "baseHead": anchor, "start": 3, "end": 4}
        with self.assertRaisesRegex(queue.region_ownership.RegionError, "repeated lines.*ambiguous"):
            queue.region_ownership.mapped(adopter.lane, claim, target)

    def test_committed_attributes_control_binary_classification(self) -> None:
        adopter = self.adopter()
        path = "src/shared.txt"
        content = "first\nsecond\nthird\n"
        anchor = adopter.advance_base({path: content})
        binary = adopter.lane_commit("binary", {path: content.replace("second", "changed"),
                                                ".gitattributes": f"{path} -diff\n"})
        adopter.write(adopter.lane, ".gitattributes", f"{path} diff\n")
        info = Path(run("rev-parse", "--path-format=absolute", "--git-path", "info/attributes", cwd=adopter.lane))
        info.parent.mkdir(exist_ok=True)
        info.write_text(f"{path} diff\n")
        claim = {"path": path, "baseHead": anchor, "start": 1, "end": 4}
        with self.assertRaisesRegex(queue.region_ownership.RegionError, "binary"):
            queue.region_ownership.validate_claim(adopter.lane, {**claim, "baseHead": binary})
        with self.assertRaisesRegex(queue.region_ownership.RegionError, "binary"):
            queue.region_ownership.check_change(adopter.lane, path, anchor, binary, [claim])

    def test_region_ownership_refuses_file_level_changes(self) -> None:
        adopter = self.adopter()
        path = "src/shared.txt"
        anchor = adopter.advance_base({path: "first\nsecond\nthird\n"})
        claim = {"path": path, "baseHead": anchor, "start": 1, "end": 4}
        repo = adopter.lane
        for operation, command in (
            ("deletion", ("rm", path)),
            ("rename", ("mv", path, "src/renamed.txt")),
            ("mode", ("update-index", "--chmod=+x", path)),
        ):
            with self.subTest(operation=operation):
                run("checkout", "--quiet", "--detach", anchor, cwd=repo)
                run(*command, cwd=repo)
                run("commit", "--quiet", "-m", operation, cwd=repo)
                head = run("rev-parse", "HEAD", cwd=repo)
                with self.assertRaisesRegex(queue.region_ownership.RegionError, "whole-file ownership"):
                    queue.region_ownership.check_change(repo, path, anchor, head, [claim])
        run("reset", "--hard", anchor, cwd=repo)
        binary = adopter.lane_commit("binary", {path: "first\nsecond\0third\n"})
        with self.assertRaisesRegex(queue.region_ownership.RegionError, "binary"):
            queue.region_ownership.check_change(repo, path, anchor, binary, [claim])
        with self.assertRaisesRegex(queue.region_ownership.RegionError, "whole-file ownership"):
            queue.region_ownership.validate_claim(repo, {**claim, "path": "src/missing.txt"})


class SyncSafetyTests(MergeQueueTestCase):
    def test_a_stale_generated_file_is_regenerated_and_merged(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        self.assertEqual(adopter.show("origin/main", "gen/generated.txt"), "app two\nlib one")

    def test_a_generated_only_conflict_is_resolved_after_the_merge_is_committed(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n", "gen/generated.txt": "app two\nlib one\n"})
        new_base = adopter.advance_base({"src/lib.txt": "lib two\n", "gen/generated.txt": "app one\nlib two\n"})
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(adopter.show("origin/main", "gen/generated.txt"), "app two\nlib two")
        # The fingerprint step read the merge base after the merge was committed.
        self.assertEqual(adopter.show("origin/main", "notes/fingerprint.txt"), new_base)

    def test_a_source_conflict_stops_and_pushes_nothing(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter, {"src/lib.txt": "lane lib\n"})
        adopter.advance_base({"src/lib.txt": "base lib\n"})
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "source_conflict")
        self.assertEqual(document["stop"]["paths"], ["src/lib.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_an_undeclared_post_sync_change_stops(self) -> None:
        adopter = self.adopter({"postSync": [{"argv": [PY, "tools/fingerprint.py", "{baseHead}", "stray.txt"], "paths": ["notes/fingerprint.txt"]}]})
        head = self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "undeclared_change")
        self.assertEqual(document["stop"]["paths"], ["stray.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_fingerprint_style_post_sync_writing_its_declared_path_passes(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        self.assertTrue(adopter.show("origin/main", "notes/fingerprint.txt"))

    def test_an_unreviewed_change_in_the_synced_tree_stops(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)

        def unreviewed_commit(runner, subject):
            checkout = runner.checkouts[-1]
            Adopter.write(checkout, "src/app.txt", "never reviewed\n")
            runner.git("commit", "--quiet", "--all", "-m", "unreviewed", cwd=checkout)

        document = self.assertStopped(self.run_queue(adopter, "feature", seams={"after_sync": unreviewed_commit}), "unreviewed_change")
        self.assertEqual(document["stop"]["paths"], ["src/app.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_non_converging_regenerator_stops(self) -> None:
        adopter = self.environment_adopter({"MQ_REGEN": "unstable"})
        head = self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "unstable_regeneration")
        self.assertEqual(adopter.tip("feature"), head)

    def test_the_push_uses_a_lease_and_never_targets_the_base(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)
        moved: list[str] = []

        def lane_pushes(runner, subject):
            moved.append(adopter.lane_commit("feature", {"src/app.txt": "pushed during sync\n"}))

        with recorded_pushes() as pushes:
            self.assertStopped(self.run_queue(adopter, "feature", seams={"after_sync": lane_pushes}), "candidate_moved")
        # The sync wrote only its queue ref, so the lane's push stands, and the check stopped on it.
        self.assertEqual(adopter.tip("feature"), moved[0])
        self.assertNotEqual(moved[0], head)
        self.assertEqual(pushes, [["--force-with-lease=refs/merge-queue/feature:",
                                   f"{adopter.item('feature')['syncedHead']}:refs/merge-queue/feature"]])
        self.assertEqual(adopter.queued("feature"), adopter.item("feature")["syncedHead"])
        adopter.enqueue("main", adopter.tip("main"))
        self.assertStopped(self.run_queue(adopter, "main"), "ref_invalid")

    def test_a_re_sync_after_the_base_moves_accepts_the_runners_synced_head(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        advanced: list[str] = []

        def base_moves_once(runner, subject):
            if not advanced:
                advanced.append(adopter.advance_base({"src/other.txt": "other\n"}))

        results = self.run_queue(adopter, "feature", seams={"before_merge": base_moves_once})
        outcomes = [(result.document()["subcommand"], result.document()["outcome"]) for result in results]
        self.assertEqual(outcomes[2], ("merge", "stopped"))
        self.assertEqual(results[2].document()["stop"]["reason"], "base_moved")
        self.assertEqual(outcomes[3], ("sync", "synced"))
        self.assertEqual(outcomes[-1], ("merge", "merged"))
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertEqual(run("rev-parse", "origin/main^1", cwd=adopter.lane), advanced[0])

    def test_a_second_base_move_stops_the_candidate(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        counter = iter(range(10))

        def base_moves(runner, subject):
            adopter.advance_base({"src/other.txt": f"other {next(counter)}\n"})

        results = self.run_queue(adopter, "feature", seams={"before_merge": base_moves})
        self.assertStopped(results, "base_moved")
        self.assertEqual([result.document()["subcommand"] for result in results], ["sync", "check", "merge", "sync", "check", "merge"])

    def test_a_leased_input_without_the_lease_stops(self) -> None:
        adopter = self.adopter()
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        adopter.enqueue("feature", head, lead_inputs=["api"])
        self.assertStopped(self.run_queue(adopter, "feature"), "lease_required")
        # A lease held by someone else is not the lead's.
        adopter.grant("backend", holder="peer-lead")
        self.assertStopped(self.run_queue(adopter, "feature"), "lease_required")
        self.assertNotIn("lease on", adopter.log_lines())

    def test_lease_material_exists_only_during_the_input(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always", "--no-material")]})
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        adopter.enqueue("feature", head, lead_inputs=["api"])
        adopter.grant("backend")
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        lines = adopter.log_lines()
        self.assertIn("input material=True", lines)
        first = lines.index("lease on")
        self.assertEqual(lines[first:first + 3], ["lease on", "input material=True", "lease off"])
        self.assertIn("check always -", lines)
        self.assertFalse(run("ls-tree", "-r", "--name-only", "origin/main", cwd=adopter.lane).count(".lease-material"))

    def test_a_failing_or_timed_out_leased_input_leaves_no_material(self) -> None:
        for mode, timeout in (("fail", None), ("timeout", 1)):
            with self.subTest(mode=mode):
                self.fresh()
                inputs = [{"id": "api", "argv": [PY, "tools/leadinput.py"], "paths": ["gen-api/**"], "lease": "backend"}]
                if timeout:
                    inputs[0]["timeoutSeconds"] = timeout
                adopter = self.environment_adopter({"MQ_INPUT": mode}, {"leadInputs": inputs})
                head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
                adopter.enqueue("feature", head, lead_inputs=["api"])
                adopter.grant("backend")
                self.assertStopped(self.run_queue(adopter, "feature"), "sync_step_failed")
                lines = adopter.log_lines()
                self.assertEqual(lines.count("lease on"), lines.count("lease off"))
                self.assertEqual(adopter.tip("feature"), head)

    def test_a_failing_withdraw_stops_and_pushes_nothing(self) -> None:
        secret = "s3cr3t-withdraw-value-from-the-environment"
        adopter = self.environment_adopter({"MQ_WITHDRAW": "fail", "MQ_STEP_TOKEN": secret})
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        adopter.enqueue("feature", head, lead_inputs=["api"])
        adopter.grant("backend")
        detail = self.assertStopped(self.run_queue(adopter, "feature"), "lease_withdraw_failed")["stop"]["detail"]
        self.assertEqual(adopter.tip("feature"), head)
        # Why, scrubbed, and the log that keeps the whole output, secret and all.
        self.assertIn("withdrawing lease backend failed: withdraw refused for [redacted]; nothing is pushed; ", detail)
        self.assertNotIn(secret, detail)
        log = re.search(r"its whole output is in (logs/\S+\.log) under the state directory", detail).group(1)
        self.assertIn(f"withdraw refused for {secret}", (adopter.state / log).read_text(encoding="utf-8"))

    def test_every_git_command_runs_with_the_empty_hooks_directory(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        hooks = self.directory / "hooks"
        hooks.mkdir()
        marker = self.directory / "hooks-fired.txt"
        for name in ("pre-commit", "commit-msg", "pre-merge-commit", "post-commit", "post-checkout",
                     "post-merge", "pre-push", "reference-transaction", "post-rewrite"):
            script = hooks / name
            script.write_text(f"#!/bin/sh\necho {name} >> '{marker}'\nexit 1\n")
            script.chmod(0o755)
        run("config", "core.hooksPath", str(hooks), cwd=adopter.operator)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertFalse(marker.exists(), marker.read_text() if marker.exists() else "")
        self.assertTrue(all(result.document()["hooksBypassed"] for result in results))

    def test_hooks_run_when_the_binding_says_so(self) -> None:
        adopter = self.adopter({"hooks": "run"})
        self.candidate(adopter)
        hooks = self.directory / "hooks"
        hooks.mkdir()
        marker = self.directory / "hooks-fired.txt"
        for name in ("pre-commit", "pre-push"):
            script = hooks / name
            script.write_text(f"#!/bin/sh\necho {name} >> '{marker}'\nexit 0\n")
            script.chmod(0o755)
        run("config", "core.hooksPath", str(hooks), cwd=adopter.operator)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        fired = marker.read_text().split()
        self.assertIn("pre-commit", fired)
        self.assertIn("pre-push", fired)
        self.assertFalse(any(result.document()["hooksBypassed"] for result in results))



@contextlib.contextmanager
def recorded_pushes() -> Iterator[list[list[str]]]:
    """Every push the runner's own git makes, as its lease and refspec, in order."""
    pushes: list[list[str]] = []
    real = queue.Runner.git

    def git(runner, *args: str, **options: object):
        if args and args[0] == "push":
            pushes.append([arg for arg in args if arg.startswith("--force-with-lease") or ":" in arg])
        return real(runner, *args, **options)

    with mock.patch.object(queue.Runner, "git", git):
        yield pushes


class QueueRefTests(MergeQueueTestCase):
    """The queue keeps its synced head on refs/merge-queue/<subject> and moves the lane's branch only to merge."""

    def stop_entry(self, adopter: Adopter, subject: str = "feature") -> dict:
        return journaled(adopter, "candidate.stopped", subject)[-1]

    def test_a_sync_pushes_the_queue_ref_and_leaves_the_branch_at_the_handed_head(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)
        with recorded_pushes() as pushes:
            document = adopter.runner().run_command("sync", ["feature"])[0].document()
        self.assertEqual(document["outcome"], "synced", document.get("stop"))
        synced = adopter.item("feature")["syncedHead"]
        self.assertNotEqual(synced, head)
        self.assertEqual(adopter.queued("feature"), synced)
        self.assertEqual(adopter.tip("feature"), head)
        # Under a lease on the queue ref, which held nothing yet.
        self.assertEqual(pushes, [["--force-with-lease=refs/merge-queue/feature:", f"{synced}:refs/merge-queue/feature"]])

    def test_a_stopped_candidate_takes_its_lanes_fast_forward_and_its_next_sync_overwrites_the_queue_ref(self) -> None:
        adopter = self.adopter(mode="implicit")
        head = self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        first = adopter.item("feature")["syncedHead"]
        self.assertEqual(adopter.tip("feature"), head)
        self.assertEqual(adopter.queued("feature"), first)
        # The base moves, the lead authorizes the lane's base merge, and the lane merges the base into its handed
        # head and fixes the failure: both push as fast-forwards, with no force.
        base = adopter.advance_base({"src/other.txt": "other\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-B", "feature", "origin/feature", cwd=adopter.lane)
        run("merge", "--quiet", "--no-edit", "origin/main", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        fixed = adopter.lane_push("feature", {"src/app.txt": "fixed\n"})
        run("merge-base", "--is-ancestor", head, fixed, cwd=adopter.lane)
        run("merge-base", "--is-ancestor", base, fixed, cwd=adopter.lane)
        adopter.lead_set("feature", head=fixed)
        with recorded_pushes() as pushes:
            results = self.run_queue(adopter, "feature")
        document = results[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        synced = document["syncedHead"]
        # The next sync overwrote the stopped candidate's queue ref under a lease on what it held, the merge moved the
        # branch under a lease on the handed head, and the merged candidate's queue ref went.
        self.assertEqual(pushes, [
            [f"--force-with-lease=refs/merge-queue/feature:{first}", f"{synced}:refs/merge-queue/feature"],
            [f"--force-with-lease=refs/heads/feature:{fixed}", f"{synced}:refs/heads/feature"],
            [f"--force-with-lease=refs/merge-queue/feature:{synced}", ":refs/merge-queue/feature"],
        ])
        self.assertIsNone(adopter.queued("feature"))

    def test_a_refused_ready_gate_or_merge_moves_the_branch_back_and_names_nothing_left(self) -> None:
        cases = (("ready", {"MQ_READY": "refuse"}, None, "ready_refused"),
                 ("merge", {"MQ_MERGE": "refuse"}, None, "merge_refused"),
                 ("gate", {"MQ_REVIEW": "missing"}, GATE, "review_not_current"))
        for name, environment, gate, reason in cases:
            with self.subTest(step=name):
                self.fresh()
                adopter = self.environment_adopter(environment, {"reviewGate": gate} if gate else None)
                if gate:
                    adopter.advance_base({"tools/review_gate.py": REVIEW_GATE.lstrip()})
                head = self.candidate(adopter)
                self.assertStopped(self.run_queue(adopter, "feature"), reason)
                self.assertEqual(adopter.tip("feature"), head)
                self.assertNotIn("leftOnBranch", self.stop_entry(adopter)["data"])
                # The step saw the branch at the synced head, which the queue ref still holds.
                self.assertEqual(adopter.queued("feature"), adopter.item("feature")["syncedHead"])

    def test_a_branch_pushed_to_after_the_queue_moved_it_is_left_alone_and_the_stop_says_what_is_left(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        pushed: list[str] = []

        def lane_pushes(runner, subject):
            pushed.append(adopter.lane_push("feature", {"src/app.txt": "pushed during merge\n"}))

        self.assertStopped(self.run_queue(adopter, "feature", seams={"after_branch_moved": lane_pushes}),
                           "merge_refused")
        synced = adopter.item("feature")["syncedHead"]
        self.assertEqual(adopter.tip("feature"), pushed[0])
        self.assertEqual(self.stop_entry(adopter)["data"]["leftOnBranch"], synced)
        self.assertIn(f"the queue left {synced[:7]} on its branch",
                      state_tool.journal_words.words(self.stop_entry(adopter))["line"])

    def test_a_refused_move_of_the_branch_stops_as_a_refused_push_and_runs_no_forge_step(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)
        runner = adopter.runner()
        self.assertEqual(runner.run_command("sync", ["feature"])[0].document()["outcome"], "synced")
        self.assertEqual(runner.run_command("check", ["feature"])[0].document()["outcome"], "checked")
        # A held lock on the branch makes the remote refuse the move, while the branch stays at the handed head.
        (adopter.remote / "refs" / "heads" / "feature.lock").write_bytes(b"")
        document = self.assertStopped(runner.run_command("merge", ["feature"]), "push_refused")
        self.assertIn("pushing feature failed: ", document["stop"]["detail"])
        self.assertEqual(adopter.tip("feature"), head)
        self.assertFalse(any(line.startswith("forge ") for line in adopter.log_lines()))

    def test_a_queue_ref_moved_off_the_synced_head_stops_the_check_and_the_merge(self) -> None:
        for step in ("check", "merge"):
            with self.subTest(step=step):
                self.fresh()
                adopter = self.adopter()
                head = self.candidate(adopter)
                runner = adopter.runner()
                self.assertEqual(runner.run_command("sync", ["feature"])[0].document()["outcome"], "synced")
                if step == "merge":
                    self.assertEqual(runner.run_command("check", ["feature"])[0].document()["outcome"], "checked")
                run("push", "--quiet", "--force", str(adopter.remote), f"{head}:refs/merge-queue/feature",
                    cwd=adopter.lane)
                document = self.assertStopped(runner.run_command(step, ["feature"]), "candidate_moved")
                self.assertIn("refs/merge-queue/feature is no longer at", document["stop"]["detail"])
                self.assertEqual(adopter.tip("feature"), head)
                self.assertFalse(any(line.startswith("forge ") for line in adopter.log_lines()))

    def test_a_queue_ref_moved_during_the_sync_push_stops_as_moved(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)
        real = queue.Runner.remote_ref
        reads: list[str] = []

        def remote_ref(runner, ref):
            held = real(runner, ref)
            if ref == "refs/merge-queue/feature" and not reads:
                # Someone writes the queue ref between the lease's read and the push.
                reads.append(ref)
                run("push", "--quiet", str(adopter.remote), f"{head}:{ref}", cwd=adopter.lane)
            return held

        with mock.patch.object(queue.Runner, "remote_ref", remote_ref):
            document = self.assertStopped(self.run_queue(adopter, "feature"), "candidate_moved")
        self.assertEqual(document["stop"]["detail"], "refs/merge-queue/feature moved during sync; nothing was pushed")
        self.assertEqual(adopter.queued("feature"), head)
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_lane_push_just_before_the_branch_moves_stops_as_moved_and_stays(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.move_branch
        pushed: list[str] = []

        def move_branch(runner, branch, held, to):
            if not pushed:
                pushed.append(adopter.lane_push("feature", {"src/app.txt": "pushed before the move\n"}))
            return real(runner, branch, held, to)

        with mock.patch.object(queue.Runner, "move_branch", move_branch):
            document = self.assertStopped(self.run_queue(adopter, "feature"), "candidate_moved")
        self.assertIn("before the queue could move it; nothing was pushed", document["stop"]["detail"])
        self.assertEqual(adopter.tip("feature"), pushed[0])
        self.assertFalse(any(line.startswith("forge ") for line in adopter.log_lines()))

    def test_a_failure_after_the_move_that_is_not_a_stop_moves_the_branch_back(self) -> None:
        adopter = self.adopter()
        head = self.candidate(adopter)

        def breaks(runner, subject):
            raise RuntimeError("the remote went away")

        results = self.run_queue(adopter, "feature", seams={"after_branch_moved": breaks})
        self.assertNotEqual(results[-1].document()["outcome"], "merged")
        self.assertEqual(adopter.tip("feature"), head)
        self.assertFalse(any(line.startswith("forge ") for line in adopter.log_lines()))

    def test_a_move_back_retries_once_and_a_deleted_branch_leaves_nothing_named(self) -> None:
        adopter = self.environment_adopter({"MQ_READY": "refuse"})
        head = self.candidate(adopter)
        real = queue.Runner.move_branch
        backs: list[str] = []

        def move_branch(runner, branch, held, to):
            if to == head and not backs:
                # The first move back fails though nobody pushed: a lease on no commit the branch holds.
                backs.append(held)
                return real(runner, branch, "0" * 40, to)
            return real(runner, branch, held, to)

        with mock.patch.object(queue.Runner, "move_branch", move_branch):
            self.assertStopped(self.run_queue(adopter, "feature"), "ready_refused")
        self.assertEqual(backs, [adopter.item("feature")["syncedHead"]])
        self.assertEqual(adopter.tip("feature"), head)
        self.assertNotIn("leftOnBranch", self.stop_entry(adopter)["data"])
        # Both tries fail with the branch still at the synced head: the stop names what the queue left there.
        self.fresh()
        adopter = self.environment_adopter({"MQ_READY": "refuse"})
        head = self.candidate(adopter)

        def never_back(runner, branch, held, to):
            return real(runner, branch, "0" * 40 if to == head else held, to)

        with mock.patch.object(queue.Runner, "move_branch", never_back):
            self.assertStopped(self.run_queue(adopter, "feature"), "ready_refused")
        synced = adopter.item("feature")["syncedHead"]
        self.assertEqual(adopter.tip("feature"), synced)
        self.assertEqual(self.stop_entry(adopter)["data"]["leftOnBranch"], synced)
        self.fresh()
        adopter = self.environment_adopter({"MQ_MERGE": "delete"})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "merge_refused")
        self.assertEqual(run("ls-remote", "--heads", str(adopter.remote), "refs/heads/feature", cwd=self.directory), "")
        self.assertNotIn("leftOnBranch", self.stop_entry(adopter)["data"])

    def test_a_candidate_step_reporting_a_third_head_stops_at_once_and_a_bad_subject_makes_no_queue_ref(self) -> None:
        adopter = self.environment_adopter({"MQ_LAG": "elsewhere"})
        head = self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "candidate_moved")
        self.assertIn(f"feature moved to {'0' * 40} while the queue moved it to", document["stop"]["detail"])
        self.assertEqual(adopter.tip("feature"), head)
        runner = adopter.runner()
        for subject in ("-feature", "a..b", "bad name"):
            with self.subTest(subject=subject), self.assertRaises(queue.Stop) as raised:
                runner.queue_ref(subject)
            self.assertEqual(raised.exception.reason, "ref_invalid")
        self.assertEqual(runner.queue_ref("V26-3643"), "refs/merge-queue/V26-3643")

    def test_the_merge_waits_for_a_late_candidate_step_and_stops_on_one_that_never_catches_up(self) -> None:
        adopter = self.environment_adopter({"MQ_LAG": "2"})
        self.candidate(adopter)
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        self.assertEqual(int(Path(str(adopter.log) + ".lagged").read_text()), 2)
        self.fresh()
        adopter = self.environment_adopter({"MQ_LAG": "never"}, {"checkTimeoutSeconds": 2})
        head = self.candidate(adopter)
        before = adopter.tip("main")
        document = self.assertStopped(self.run_queue(adopter, "feature"), "candidate_moved")
        self.assertIn("not the synced head", document["stop"]["detail"])
        self.assertEqual(adopter.tip("feature"), head)
        self.assertEqual(adopter.tip("main"), before)
        self.assertNotIn("leftOnBranch", self.stop_entry(adopter)["data"])
        self.assertFalse(any(line.startswith("forge ") for line in adopter.log_lines()))

    def test_the_guide_and_the_skill_say_where_the_queue_keeps_its_synced_head(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        skill = " ".join((SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8").split())
        for phrase in (
            "The queue keeps its synced head on its own ref, `refs/merge-queue/<subject>` on the remote, and the lane's "
            "branch stays exactly where the lane pushed it.",
            "`merge` moves the lane's branch to the synced head only as its last step before `ready`, the review gate "
            "and `merge`, under a lease on the handed head.",
            "`candidate.stopped` names the commit it left there as `leftOnBranch`; every other stop omits the field.",
            "So a stopped candidate's branch is at its handed head: the lane's fix, or its authorized merge of the base, "
            "pushes as a fast-forward, with no forced push.",
        ):
            self.assertIn(phrase, guide)
        self.assertIn("pushes it to the queue's own ref, `refs/merge-queue/<candidate>`, leaving the lane's branch "
                      "where the lane pushed it.", skill)
        self.assertIn("A refusal moves the branch back to the handed head, and a merged candidate's queue ref is "
                      "deleted.", skill)

    def test_a_batch_moves_each_branch_only_at_its_merge_and_back_when_it_fails(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "refuse two"})
        heads = {name: self.candidate(adopter, {f"src/{name}.txt": f"{name}\n"}, name=name) for name in ("one", "two")}
        moves: list[tuple[str, int]] = []
        real = queue.Runner.move_branch

        def move_branch(runner, branch, held, to):
            moves.append((branch, sum(line.startswith("forge merge") for line in adopter.log_lines())))
            return real(runner, branch, held, to)

        with mock.patch.object(queue.Runner, "move_branch", move_branch), recorded_pushes() as pushes:
            documents = {result.document()["candidate"]: result.document()
                         for result in adopter.runner().run_command("batch", ["one", "two"])}
        self.assertEqual(documents["one"]["outcome"], "merged", documents["one"].get("stop"))
        self.assertEqual(documents["two"]["stop"]["reason"], "merge_refused")
        # Each branch moved just before its own merge, after the member before it merged, and two's moved back.
        self.assertEqual(moves, [("one", 0), ("two", 1), ("two", 2)])
        self.assertEqual(adopter.tip("two"), heads["two"])
        self.assertNotIn("leftOnBranch", self.stop_entry(adopter, "two")["data"])
        # Every push to a branch is under a lease, and none targets the base.
        branch_pushes = [push for push in pushes if any("refs/heads/" in arg for arg in push)]
        self.assertEqual(len(branch_pushes), 3)
        for push in branch_pushes:
            self.assertTrue(push[0].startswith("--force-with-lease=refs/heads/"), push)
            self.assertNotIn("refs/heads/main", " ".join(push))


REGEN_LOCK = """
import hashlib, json, pathlib, sys
# Refreshes only the digests, as update-provenance.py does: it never adds or removes an output.
lock_path = pathlib.Path("gen/lock.json")
if lock_path.exists():
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    for entry in lock["entries"]:
        for output in entry["outputs"]:
            path = pathlib.Path(output["path"])
            if not path.is_file():
                sys.exit(f"listed output {output['path']} is missing")
            output["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    lock_path.write_bytes((json.dumps(lock, indent=2, sort_keys=True) + "\\n").encode("utf-8"))
"""

# A listing that fails as the version it reads says to, so each of the three versions can be made the one that fails.
FAILING_LISTING = """
import json, os, sys, time
text = sys.stdin.read()
lock = json.loads(text)
how = lock.get("listingMode")
if how == "fails":
    # A long refusal whose last line carries a secret from the environment, when one is set.
    sys.stderr.write("y" * 500 + "\\n")
    sys.exit(("cannot list " + os.environ.get("MQ_STEP_TOKEN", "")).strip())
if how == "slow":
    time.sleep(30)
if how == "empty":
    sys.exit(0)
if how == "garbage":
    print("not a listing")
    sys.exit(0)
if how == "deep":
    print("[" * 100000 + "]" * 100000)
    sys.exit(0)
if how == "object":
    print(json.dumps({"outputs": []}))
    sys.exit(0)
if how == "numbers":
    print(json.dumps([1, 2]))
    sys.exit(0)
# A listing given an argument checks it is the head the runner placed there, so a missing placeholder value shows.
if len(sys.argv) > 1 and len(sys.argv[1]) != 40:
    sys.exit(f"expected a head, not {sys.argv[1]!r}")
print(json.dumps(sorted(output["path"] for entry in lock["entries"] for output in entry["outputs"])))
"""

REAL_LISTING = [PY, "-B", str(ROOT / "scripts" / "update-provenance.py"), "--list-outputs"]


def fixture_lock(files: dict[str, str], **extra: object) -> str:
    """A lock in provenance.lock.json's real format, listing ``files`` with their digests."""
    outputs = [{"path": path, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()} for path, text in sorted(files.items())]
    lock = {"entries": [{"classification": "fixture", "id": "fixture-entry", "outputs": outputs, "owner": "fixture"}],
            "schemaVersion": "provenance-lock/1", "sourceBaseline": {"commit": "0" * 40}, **extra}
    return json.dumps(lock, indent=2, sort_keys=True) + "\n"


class RegenerableListingTests(MergeQueueTestCase):
    """A conflicted lock takes the side whose listing changed and regenerates; when both sides changed it, the queue stops."""

    keep_adopters = True

    START = {"src/app.txt": "app one\n", "src/lib.txt": "lib one\n", "gen/generated.txt": "app one\nlib one\n"}

    def lock_adopter(self, listing: list[str] | None = None, environment: dict[str, str] | None = None,
                     binding: dict | None = None, **extra: object) -> Adopter:
        regenerable = {"regenerable": {
            "paths": ["gen/**"], "regenerators": [[PY, "tools/regen.py"], [PY, "tools/regen_lock.py"]],
            "listings": [{"path": "gen/lock.json", "argv": listing or REAL_LISTING}]}, **(binding or {})}
        adopter = (self.adopter(regenerable) if environment is None
                   else self.environment_adopter(environment, regenerable))
        adopter.advance_base({"tools/regen_lock.py": REGEN_LOCK.lstrip(), "tools/listing.py": FAILING_LISTING.lstrip(),
                              "gen/lock.json": fixture_lock(self.START, **extra)})
        return adopter

    def side(self, files: dict[str, str], listed: dict[str, str] | None = None, **extra: object) -> dict[str, str]:
        """A side's own change, carrying the generated file and the lock as that side regenerated them."""
        tree = {**self.START, **files}
        generated = "".join(tree[path] for path in sorted(path for path in tree if path.startswith("src/")))
        tree["gen/generated.txt"] = generated
        listed_files = {path: tree[path] for path in (listed if listed is not None else self.START)}
        return {**files, "gen/generated.txt": generated, "gen/lock.json": fixture_lock(listed_files, **extra)}

    def listed(self, adopter: Adopter, revision: str = "origin/main") -> list[str]:
        lock = json.loads(adopter.show(revision, "gen/lock.json"))
        return sorted(output["path"] for entry in lock["entries"] for output in entry["outputs"])

    def stopped_naming_the_lock(self, adopter: Adopter, results: list, base: str, head: str, expect: str) -> None:
        document = self.assertStopped(results, "source_conflict")
        self.assertIn("gen/lock.json", document["stop"]["detail"])
        self.assertIn(expect, document["stop"]["detail"])
        self.assertEqual(document["stop"]["paths"], ["gen/lock.json"])
        # Nothing was regenerated or pushed: the base and the candidate's branch are as they were.
        self.assertEqual(adopter.tip("main"), base)
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_digest_only_conflict_regenerates_and_merges(self) -> None:
        adopter = self.lock_adopter()
        self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document().get("stop"))
        # gen/generated.txt, a regenerable path with no listing, regenerates as before.
        self.assertEqual(adopter.show("origin/main", "gen/generated.txt"), "app two\nlib two")
        lock = json.loads(adopter.show("origin/main", "gen/lock.json"))
        digests = {output["path"]: output["sha256"] for output in lock["entries"][0]["outputs"]}
        self.assertEqual(digests["src/app.txt"], hashlib.sha256(b"app two\n").hexdigest())
        self.assertEqual(digests["src/lib.txt"], hashlib.sha256(b"lib two\n").hexdigest())
        self.assertEqual(sorted(digests), sorted(self.START))

    def digests(self, adopter: Adopter, revision: str = "origin/main") -> dict[str, str]:
        lock = json.loads(adopter.show(revision, "gen/lock.json"))
        return {output["path"]: output["sha256"] for entry in lock["entries"] for output in entry["outputs"]}

    def assertCurrentDigests(self, adopter: Adopter, listed: list[str]) -> None:
        """The merged lock lists exactly ``listed``, each with the digest of the file the base now holds."""
        digests = self.digests(adopter)
        self.assertEqual(sorted(digests), sorted(listed))
        for path in listed:
            self.assertEqual(digests[path], hashlib.sha256(adopter.show("origin/main", path).encode("utf-8")
                                                           + b"\n").hexdigest(), path)

    def test_a_candidate_that_adds_an_output_merges_when_the_base_changed_only_digests(self) -> None:
        adopter = self.lock_adopter()
        self.candidate(adopter, self.side({"src/new.txt": "new\n"}, listed={**self.START, "src/new.txt": "new\n"}))
        adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        results = self.run_queue(adopter, "feature")
        self.assertEqual([result.document()["outcome"] for result in results][-1], "merged", results[-1].document().get("stop"))
        self.assertFalse([result.document().get("stop") for result in results if result.document().get("stop")])
        # The candidate's listing, with the base's new digest for src/lib.txt and the candidate's own for src/new.txt.
        self.assertCurrentDigests(adopter, [*self.START, "src/new.txt"])
        self.assertEqual(self.digests(adopter)["src/lib.txt"], hashlib.sha256(b"lib two\n").hexdigest())
        self.assertEqual(self.digests(adopter)["src/new.txt"], hashlib.sha256(b"new\n").hexdigest())
        self.assertEqual(adopter.show("origin/main", "gen/generated.txt"), "app one\nlib two\nnew")

    def test_a_candidate_that_adds_an_output_stops_when_the_base_changed_more_than_digests(self) -> None:
        # Decision 26: the base also set a field no regenerator writes, so taking the candidate's lock whole would drop it.
        adopter = self.lock_adopter()
        head = self.candidate(adopter, self.side({"src/new.txt": "new\n"}, listed={**self.START, "src/new.txt": "new\n"}))
        base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}, note="set by hand on the base"))
        results = self.run_queue(adopter, "feature")
        self.stopped_naming_the_lock(adopter, results, base, head,
                                     "the base changed gen/lock.json beyond what the regenerators write")
        self.assertFalse([line for line in adopter.log_lines() if line.startswith("check ")], "no check ran")

    def test_a_candidate_that_removes_an_output_merges_when_the_base_changed_only_digests(self) -> None:
        adopter = self.lock_adopter()
        listed = {path: text for path, text in self.START.items() if path != "src/lib.txt"}
        self.candidate(adopter, self.side({"src/app.txt": "app two\n"}, listed=listed))
        adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document().get("stop"))
        self.assertCurrentDigests(adopter, list(listed))
        self.assertEqual(self.digests(adopter)["src/app.txt"], hashlib.sha256(b"app two\n").hexdigest())

    def test_a_lane_without_the_listings_claim_still_stops_when_the_base_changed_only_digests(self) -> None:
        # The shared-output guard runs before the merge and is unchanged: another lane's claim on the lock stops a
        # candidate that changed its listing, whatever the base did.
        adopter = self.lock_adopter()
        head = self.candidate(adopter, self.side({"src/new.txt": "new\n"}, listed={**self.START, "src/new.txt": "new\n"}))
        base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        adopter.lead_write(lambda state: state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={
            "laneOwnership": {"lane-1": ["src/**"], "lane-2": ["gen/lock.json"]}}))
        results = self.run_queue(adopter, "feature")
        self.stopped_naming_the_lock(adopter, results, base, head, "the candidate changed the outputs gen/lock.json lists "
                                                                    "(added src/new.txt)")

    def test_both_sides_changing_the_listing_stops_naming_both(self) -> None:
        cases = {
            "both add": ({"src/b.txt": "b\n"}, {**self.START, "src/b.txt": "b\n"},
                         {"src/c.txt": "c\n"}, {**self.START, "src/c.txt": "c\n"},
                         ("the candidate added src/c.txt", "the base added src/b.txt")),
            "the base removes, the candidate adds": (
                {"src/app.txt": "app two\n"}, {path: text for path, text in self.START.items() if path != "src/lib.txt"},
                {"src/c.txt": "c\n"}, {**self.START, "src/c.txt": "c\n"},
                ("the candidate added src/c.txt", "the base removed src/lib.txt")),
            "both add the same output": ({"src/b.txt": "b\n"}, {**self.START, "src/b.txt": "b\n"},
                                         {"src/b.txt": "b\n", "src/app.txt": "app two\n"}, {**self.START, "src/b.txt": "b\n"},
                                         ("the candidate added src/b.txt", "the base added src/b.txt")),
        }
        for name, (base_files, base_listed, files, listed, expect) in cases.items():
            with self.subTest(name):
                self.fresh()
                adopter = self.lock_adopter(listing=[PY, "tools/listing.py"])
                head = self.candidate(adopter, self.side(files, listed=listed))
                base = adopter.advance_base(self.side(base_files, listed=base_listed))
                results = self.run_queue(adopter, "feature")
                self.stopped_naming_the_lock(adopter, results, base, head, "both the candidate and the base changed")
                for said in expect:
                    self.assertIn(said, results[-1].document()["stop"]["detail"])
                self.assertFalse([line for line in adopter.log_lines() if line.startswith("check ")], "no check ran")

    def test_an_output_only_the_base_added_regenerates_and_merges(self) -> None:
        adopter = self.lock_adopter()
        self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        adopter.advance_base(self.side({"src/b.txt": "b\n"}, listed={**self.START, "src/b.txt": "b\n"}))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document().get("stop"))
        self.assertEqual(self.listed(adopter), sorted([*self.START, "src/b.txt"]))
        lock = json.loads(adopter.show("origin/main", "gen/lock.json"))
        digests = {output["path"]: output["sha256"] for output in lock["entries"][0]["outputs"]}
        self.assertEqual(digests["src/app.txt"], hashlib.sha256(b"app two\n").hexdigest())

    def test_a_listing_that_fails_at_any_version_stops_and_never_regenerates(self) -> None:
        for how, says in (("fails", "exited"), ("empty", "printed nothing"), ("garbage", "printed something other than a JSON array"),
                          ("deep", "printed something other than a JSON array"),
                          ("object", "printed something other than a JSON array of strings"),
                          ("numbers", "printed something other than a JSON array of strings")):
            for version in ("merge base", "base", "candidate"):
                with self.subTest(listing=how, version=version):
                    self.fresh()
                    marked = {"listingMode": how}
                    adopter = self.lock_adopter([PY, "tools/listing.py"], **(marked if version == "merge base" else {}))
                    keep = marked if version == "merge base" else {}
                    head = self.candidate(adopter, self.side({"src/app.txt": "app two\n"},
                                                             **(marked if version == "candidate" else keep)))
                    base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"},
                                                          **(marked if version == "base" else keep)))
                    results = self.run_queue(adopter, "feature")
                    self.stopped_naming_the_lock(adopter, results, base, head, f"at the {version} {says}")

    def test_a_failing_listing_says_why_scrubbed_and_bounded_and_names_its_log(self) -> None:
        secret = "s3cr3t-listing-value-from-the-environment"
        adopter = self.lock_adopter([PY, "tools/listing.py"], {"MQ_STEP_TOKEN": secret})
        head = self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}, listingMode="fails"))
        results = self.run_queue(adopter, "feature")
        self.stopped_naming_the_lock(adopter, results, base, head,
                                     "at the base exited 1: " + "y" * (queue.CANDIDATE_OUT_LIMIT - len("cannot list [redacted]") - 1)
                                     + "\ncannot list [redacted]; its whole output is in logs/")
        document = results[-1].document()
        detail = document["stop"]["detail"]
        # The tail is the listing's bound, not a stop's: no more than CANDIDATE_OUT_LIMIT characters of the stderr.
        self.assertNotIn("y" * queue.CANDIDATE_OUT_LIMIT, detail)
        self.assertNotIn(secret, json.dumps(document))
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            self.assertNotIn(secret, (adopter.state / name).read_text(encoding="utf-8"))
        log = re.search(r"its whole output is in (logs/\S+\.log) under the state directory", detail).group(1)
        self.assertIn("y" * 500 + f"\ncannot list {secret}", (adopter.state / log).read_text(encoding="utf-8"))

    def test_a_listing_that_times_out_says_so_and_names_its_log(self) -> None:
        adopter = self.lock_adopter([PY, "tools/listing.py"], binding={"checkTimeoutSeconds": 2})
        head = self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}, listingMode="slow"))
        results = self.run_queue(adopter, "feature")
        self.stopped_naming_the_lock(adopter, results, base, head, "at the base timed out; its whole output is in logs/")
        log = re.search(r"its whole output is in (logs/\S+\.log)", results[-1].document()["stop"]["detail"]).group(1)
        self.assertTrue((adopter.state / log).is_file())

    def test_a_version_without_the_path_stops(self) -> None:
        adopter = self.adopter({"regenerable": {
            "paths": ["gen/**"], "regenerators": [[PY, "tools/regen.py"], [PY, "tools/regen_lock.py"]],
            "listings": [{"path": "gen/lock.json", "argv": REAL_LISTING}]}})
        adopter.advance_base({"tools/regen_lock.py": REGEN_LOCK.lstrip()})
        # Both sides add the lock: the merge base has none, so there is nothing to compare against.
        head = self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        base = adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        self.stopped_naming_the_lock(adopter, self.run_queue(adopter, "feature"), base, head, "absent at the merge base")

    def test_in_a_batch_a_member_that_adds_an_output_merges_beside_digest_only_ones(self) -> None:
        adopter = self.lock_adopter()
        self.candidate(adopter, self.side({"src/lib.txt": "lib two\n"}), name="first")
        self.candidate(adopter, self.side({"src/new.txt": "new\n"}, listed={**self.START, "src/new.txt": "new\n"}),
                       name="adds")
        self.candidate(adopter, self.side({"src/app.txt": "app two\n"}), name="digests")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["first", "adds", "digests"])}
        self.assertEqual({name: document["outcome"] for name, document in documents.items()},
                         {"first": "merged", "adds": "merged", "digests": "merged"},
                         {name: document.get("stop") for name, document in documents.items()})
        # "adds" took its own listing over the batch's digest-only side; "digests" then took the batch's.
        self.assertCurrentDigests(adopter, [*self.START, "src/new.txt"])
        self.assertEqual(self.digests(adopter)["src/app.txt"], hashlib.sha256(b"app two\n").hexdigest())
        self.assertEqual(adopter.show("origin/main", "gen/generated.txt"), "app two\nlib two\nnew")

    def batched(self, adopter: Adopter, first: dict[str, str], member: dict[str, str]) -> dict:
        """The member's result when a batch merges it into a tree that already holds ``first``: the batch's base side."""
        self.candidate(adopter, first, name="first")
        head = self.candidate(adopter, member, name="member")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["first", "member"])}
        self.assertEqual(documents["first"]["outcome"], "merged", documents["first"].get("stop"))
        return {"document": documents["member"], "head": head}

    def test_in_a_batch_every_row_holds_as_at_sync(self) -> None:
        listed_without_lib = {path: text for path, text in self.START.items() if path != "src/lib.txt"}
        with self.subTest("both add"):
            self.fresh()
            adopter = self.lock_adopter()
            base_listed = {**self.START, "src/b.txt": "b\n"}
            first = self.side({"src/b.txt": "b\n"}, listed=base_listed)
            got = self.batched(adopter, first, self.side({"src/c.txt": "c\n"}, listed={**self.START, "src/c.txt": "c\n"}))
            self.assertEqual(got["document"]["stop"]["reason"], "source_conflict")
            self.assertIn("dropped from the batch", got["document"]["stop"]["detail"])
            for said in ("both the candidate and the batch built so far changed", "the candidate added src/c.txt",
                         "the batch built so far added src/b.txt"):
                self.assertIn(said, got["document"]["stop"]["detail"])
            self.assertEqual(got["document"]["stop"]["paths"], ["gen/lock.json"])
            self.assertEqual(adopter.tip("member"), got["head"])
            # What landed is the first member's lock, untouched by the dropped one.
            self.assertEqual(adopter.show("origin/main", "gen/lock.json").rstrip("\n"), first["gen/lock.json"].rstrip("\n"))
        for name, member, listed in (("adds", {"src/new.txt": "new\n"}, {**self.START, "src/new.txt": "new\n"}),
                                     ("removes", {"src/app.txt": "app two\n"}, listed_without_lib)):
            with self.subTest(f"only the member {name} an output"):
                self.fresh()
                adopter = self.lock_adopter()
                got = self.batched(adopter, self.side({"src/lib.txt": "lib two\n"}), self.side(member, listed=listed))
                self.assertEqual(got["document"]["outcome"], "merged", got["document"].get("stop"))
                self.assertCurrentDigests(adopter, list(listed))
        with self.subTest("only the member adds an output, and the batch's side changed more than digests"):
            self.fresh()
            adopter = self.lock_adopter()
            first = self.side({"src/lib.txt": "lib two\n"}, note="set by hand in the batch")
            got = self.batched(adopter, first, self.side({"src/new.txt": "new\n"}, listed={**self.START, "src/new.txt": "new\n"}))
            self.assertEqual(got["document"]["stop"]["reason"], "source_conflict")
            for said in ("dropped from the batch", "the batch built so far changed gen/lock.json beyond what the regenerators write"):
                self.assertIn(said, got["document"]["stop"]["detail"])
            self.assertEqual(got["document"]["stop"]["paths"], ["gen/lock.json"])
            self.assertEqual(adopter.tip("member"), got["head"])
            # What landed is the first member's lock, its hand-set field kept.
            self.assertEqual(adopter.show("origin/main", "gen/lock.json").rstrip("\n"), first["gen/lock.json"].rstrip("\n"))
        with self.subTest("only the batch's side added an output"):
            self.fresh()
            adopter = self.lock_adopter()
            got = self.batched(adopter, self.side({"src/b.txt": "b\n"}, listed={**self.START, "src/b.txt": "b\n"}),
                               self.side({"src/app.txt": "app two\n"}))
            self.assertEqual(got["document"]["outcome"], "merged", got["document"].get("stop"))
            self.assertEqual(self.listed(adopter), sorted([*self.START, "src/b.txt"]))
            self.assertCurrentDigests(adopter, [*self.START, "src/b.txt"])

    def test_in_a_batch_a_listing_that_fails_at_any_version_stops(self) -> None:
        for how in ("fails", "empty", "garbage", "deep", "object", "numbers"):
            for version in ("merge base", "base", "candidate"):
                with self.subTest(listing=how, version=version):
                    self.fresh()
                    marked = {"listingMode": how}
                    keep = marked if version == "merge base" else {}
                    adopter = self.lock_adopter([PY, "tools/listing.py"], **keep)
                    first = self.side({"src/lib.txt": "lib two\n"}, **(marked if version == "base" else keep))
                    member = self.side({"src/app.txt": "app two\n"}, **(marked if version == "candidate" else keep))
                    got = self.batched(adopter, first, member)
                    self.assertEqual(got["document"]["stop"]["reason"], "source_conflict")
                    self.assertIn(f"listing of gen/lock.json at the {version}", got["document"]["stop"]["detail"])
                    self.assertEqual(adopter.tip("member"), got["head"])

    def test_in_a_batch_a_version_without_the_path_stops(self) -> None:
        with self.subTest("a version without the path"):
            self.fresh()
            adopter = self.adopter({"regenerable": {
                "paths": ["gen/**"], "regenerators": [[PY, "tools/regen.py"], [PY, "tools/regen_lock.py"]],
                "listings": [{"path": "gen/lock.json", "argv": REAL_LISTING}]}})
            adopter.advance_base({"tools/regen_lock.py": REGEN_LOCK.lstrip()})
            got = self.batched(adopter, self.side({"src/lib.txt": "lib two\n"}), self.side({"src/app.txt": "app two\n"}))
            self.assertEqual(got["document"]["stop"]["reason"], "source_conflict")
            self.assertIn("absent at the merge base", got["document"]["stop"]["detail"])

    def test_a_listing_gets_the_placeholder_values_of_its_step(self) -> None:
        argv = [PY, "tools/listing.py", "{head}"]
        adopter = self.lock_adopter(argv)
        self.candidate(adopter, self.side({"src/app.txt": "app two\n"}))
        adopter.advance_base(self.side({"src/lib.txt": "lib two\n"}))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document().get("stop"))
        self.fresh()
        adopter = self.lock_adopter(argv)
        got = self.batched(adopter, self.side({"src/lib.txt": "lib two\n"}), self.side({"src/app.txt": "app two\n"}))
        self.assertEqual(got["document"]["outcome"], "merged", got["document"].get("stop"))

    def test_a_listing_must_name_one_regenerable_file(self) -> None:
        binding = Adopter.default_binding(type("Fixture", (), {"work": Path("/work"), "state": Path("/state"),
                                                                "remote": Path("/r"), "log": Path("/l")})())
        for name, listings, error in (
                ("a pattern", [{"path": "gen/*.json", "argv": REAL_LISTING}], "names one file, not a pattern"),
                ("a source file", [{"path": "src/app.txt", "argv": REAL_LISTING}], "is not a regenerable path"),
                ("twice", [{"path": "gen/lock.json", "argv": REAL_LISTING}] * 2, "is listed twice"),
                ("an empty argv", [{"path": "gen/lock.json", "argv": []}], "an argv must not be empty"),
                ("an unknown placeholder", [{"path": "gen/lock.json", "argv": ["{nope}"]}], "unknown placeholder")):
            with self.subTest(name):
                changed = {**binding, "regenerable": {**binding["regenerable"], "listings": listings}}
                self.assertTrue(any(error in problem for problem in queue.binding_errors(changed)),
                                queue.binding_errors(changed))
        self.assertEqual(queue.binding_errors({**binding, "regenerable": {
            **binding["regenerable"], "listings": [{"path": "gen/lock.json", "argv": REAL_LISTING}]}}), [])

    def test_a_publisher_that_runs_nothing_is_refused_naming_the_fix(self) -> None:
        binding = Adopter.default_binding(type("Fixture", (), {"work": Path("/work"), "state": Path("/state"),
                                                                "remote": Path("/r"), "log": Path("/l")})())
        state = binding.get("state") or {"directory": "state", "renderers": []}
        for publishers in ([{"id": "tracker", "kind": "host"}], [{"id": "ok", "argv": ["true"]}, {"id": "live", "kind": "host"}],
                           [{"id": "nothing", "kind": None}]):
            with self.subTest(publishers=publishers):
                errors = queue.binding_errors({**binding, "state": {**state, "publishers": publishers}})
                index = len(publishers) - 1
                self.assertIn(f"/state/publishers/{index}: a publisher with a kind and no argv runs nothing; fix: name "
                              "the tracker publisher instead (run-delivery's lead-setup adds it)", errors)
        self.assertEqual(queue.binding_errors({**binding, "state": {**state, "publishers": [{"id": "ok", "argv": ["true"]}]}}), [])
        # A binding of the wrong shape gets the schema's verdict, never an error of the check's own.
        for shape in ([], {**binding, "state": ["x"]}, {**binding, "state": {**state, "publishers": 5}},
                      {**binding, "state": {**state, "publishers": [7]}}):
            with self.subTest(shape=type(shape).__name__):
                self.assertTrue(queue.binding_errors(shape))


REVIEW_GATE = """
import os, shutil, subprocess, sys, time
remote = os.environ["MQ_REMOTE"]
branch, head = sys.argv[1], sys.argv[2]
with open(os.environ["MQ_LOG"], "a") as log:
    log.write("review " + branch + " " + head + "\\n")
if os.environ.get("MQ_STATE_FILE"):  # the record as the gate found it, for a case that reads the checking panel
    shutil.copy(os.environ["MQ_STATE_FILE"], os.environ["MQ_LOG"] + ".at-review-" + head)
listed = subprocess.run(["git", "ls-remote", "--heads", remote, "refs/heads/" + branch],
                        capture_output=True, text=True, check=True).stdout.split()
mode = os.environ.get("MQ_REVIEW", "current")
if mode == "slow":
    # Past the gate's own timeout, within checkTimeoutSeconds: only the gate's timeout stops it.
    time.sleep(5)
if mode == "pause":
    time.sleep(2)
if mode == "missing":
    sys.exit("no review by the pipeline yet; token=ghp_SECRETVALUE123")
if mode == "pending":
    sys.stderr.write("no current review yet (waited 1s)\\n")
    sys.exit(4)
if mode == "stale" or not listed or listed[0] != head:
    sys.exit("the latest review is of another head")
"""

GATE = {"argv": [PY, "tools/review_gate.py", "{branch}", "{expectedHead}"], "timeoutSeconds": 10}


# A forge step that answers 75 (try again later) by a plan, then runs the step: "N" times before it answers, "always",
# "after" (the step runs, then answers 75 the first time), or "file", which reads the plan from MQ_LOG.plan-<step>.
TEMPFAIL = """
import os, pathlib, subprocess, sys
step, plan = sys.argv[1], sys.argv[2]
log = os.environ["MQ_LOG"]
if plan == "file":
    plan = pathlib.Path(log + ".plan-" + step).read_text().strip()
counter = pathlib.Path(log + ".tempfail-" + step)
seen = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(seen + 1))
if plan == "after":
    code = subprocess.run(sys.argv[3:]).returncode
    sys.exit(75 if code == 0 and seen == 0 else code)
if plan == "always" or seen < int(plan):
    with open(log, "a") as out:
        out.write("tempfail " + step + "\\n")
    sys.stderr.write("forge: HTTP 429, rate limited; try again later\\n")
    sys.exit(75)
sys.exit(subprocess.run(sys.argv[3:]).returncode)
"""


def tempfailing(argv: list[str], step: str, plan: str) -> list[str]:
    """A binding step that answers 75 by ``plan`` before it runs ``argv`` (see TEMPFAIL)."""
    return [PY, "tools/tempfail.py", step, plan, *argv]


def tempfail_adopter(case: "MergeQueueTestCase", steps: dict[str, str], environment: dict[str, str] | None = None,
                     binding_changes: dict | None = None, files: dict[str, str] | None = None) -> Adopter:
    """An adopter whose named forge steps answer 75 by their plans, with the wrapper and ``files`` on its base."""
    adopter = case.environment_adopter(environment or {}, binding_changes)
    adopter.binding.update({step: tempfailing(adopter.binding[step], step, plan) for step, plan in steps.items()})
    adopter.advance_base({"tools/tempfail.py": TEMPFAIL.lstrip(), **(files or {}),
                          ".agents/orchestration.json": json.dumps(adopter.binding, indent=2) + "\n"})
    return adopter


def patient(runner: "queue.Runner") -> list[float]:
    """Give a runner a clock its own sleeps advance, so a retry waits no real time; returns the waits it took."""
    slept: list[float] = []
    now = [0.0]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    runner.clock, runner.sleep = (lambda: now[0]), sleep
    return slept


class ReviewGateTests(MergeQueueTestCase):
    """The merge step merges only with a review current at the synced head, when the binding declares a gate."""

    def gated(self, review: str = "current", gate: dict | None = None) -> Adopter:
        adopter = self.environment_adopter({"MQ_REVIEW": review}, {"reviewGate": gate or GATE})
        adopter.advance_base({"tools/review_gate.py": REVIEW_GATE.lstrip()})
        return adopter

    def forge_steps(self, adopter: Adopter) -> list[str]:
        return [line.split()[0] + " " + line.split()[1] for line in adopter.log_lines()
                if line.startswith(("forge ready", "forge merge", "review "))]

    def test_a_current_review_at_the_synced_head_merges(self) -> None:
        adopter = self.gated()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        adopter.advance_base({"src/lib.txt": "lib two\n"})
        results = self.run_queue(adopter, "feature")
        document = results[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        # The gate ran after ready and before merge, given the synced head the base now carries as a parent.
        self.assertEqual(self.forge_steps(adopter), ["forge ready", "review feature", "forge merge"])
        reviewed = next(line.split()[2] for line in adopter.log_lines() if line.startswith("review "))
        self.assertEqual(reviewed, document["syncedHead"])
        self.assertNotEqual(reviewed, adopter.item("feature")["head"], "the sync moved the head, and the gate saw the new one")

    def test_a_missing_stale_or_slow_review_stops_and_nothing_merges(self) -> None:
        for review, how in (("missing", "exited 1"), ("stale", "exited 1"), ("slow", "timed out")):
            with self.subTest(review=review):
                self.fresh()
                gate = {**GATE, "timeoutSeconds": 1} if review == "slow" else None
                adopter = self.gated(review, gate)
                self.candidate(adopter, {"src/app.txt": "app two\n"})
                before = adopter.tip("main")
                document = self.assertStopped(self.run_queue(adopter, "feature"), "review_not_current")
                Draft202012Validator(schema("merge-queue-result")).validate(document)
                self.assertIn(f"the review gate {how}", document["stop"]["detail"])
                self.assertIn(document["syncedHead"], document["stop"]["detail"])
                self.assertEqual(adopter.tip("main"), before)
                self.assertNotIn("forge merge", self.forge_steps(adopter))
                self.assertEqual(adopter.item("feature")["stage"], "stopped")

    def test_the_gates_output_stays_in_its_log_and_out_of_the_record(self) -> None:
        adopter = self.gated("missing")
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "review_not_current")
        log = re.search(r"logs/\S+\.log", document["stop"]["detail"]).group(0)
        self.assertIn("ghp_SECRETVALUE123", (adopter.state / log).read_text(encoding="utf-8"))
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            self.assertNotIn("ghp_SECRETVALUE123", (adopter.state / name).read_text(encoding="utf-8"))
        self.assertNotIn("ghp_SECRETVALUE123", json.dumps(document))

    def test_in_a_batch_each_member_lands_only_with_a_current_review(self) -> None:
        adopter = self.gated()
        self.candidate(adopter, {"src/one.txt": "one\n"}, name="one")
        self.candidate(adopter, {"src/two.txt": "two\n"}, name="two")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["one", "two"])}
        self.assertEqual((documents["one"]["outcome"], documents["two"]["outcome"]), ("merged", "merged"))
        reviewed = [line.split()[1:] for line in adopter.log_lines() if line.startswith("review ")]
        self.assertEqual(reviewed, [["one", documents["one"]["syncedHead"]], ["two", documents["two"]["syncedHead"]]])
        self.fresh()
        adopter = self.gated("missing")
        self.candidate(adopter, {"src/one.txt": "one\n"}, name="one")
        self.candidate(adopter, {"src/two.txt": "two\n"}, name="two")
        before = adopter.tip("main")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["one", "two"])}
        self.assertEqual(documents["one"]["stop"]["reason"], "review_not_current")
        self.assertEqual(adopter.tip("main"), before)
        self.assertNotIn("forge merge", self.forge_steps(adopter))

    def test_a_gate_without_its_own_timeout_has_the_checks_timeout(self) -> None:
        # Two seconds is within checkTimeoutSeconds (20), so the gate finishes and the candidate merges.
        adopter = self.gated("pause", {"argv": GATE["argv"]})
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))

    def carrying(self, review: str = "current") -> Adopter:
        """A gate that carries the review across a clean sync, and copies the record as it found it."""
        adopter = self.environment_adopter({"MQ_REVIEW": review}, {"reviewGate": {**GATE, "carry": "clean-sync"}})
        adopter.binding["environment"]["MQ_STATE_FILE"] = str(adopter.state / state_tool.STATE_FILE)
        adopter.advance_base({"tools/review_gate.py": REVIEW_GATE.lstrip(),
                              ".agents/orchestration.json": json.dumps(adopter.binding, indent=2) + "\n"})
        return adopter

    def reviewed(self, adopter: Adopter) -> list[list[str]]:
        return [line.split()[1:] for line in adopter.log_lines() if line.startswith("review ")]

    def test_a_clean_sync_carries_the_review_checked_at_the_handed_head_before_the_branch_moves(self) -> None:
        adopter = self.carrying()
        handed = self.candidate(adopter, {"src/app.txt": "app two\n"})
        base = adopter.advance_base({"src/lib.txt": "lib two\n"})
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        # Once, at the handed head, before ready: the branch hadn't moved, so the gate read it there.
        self.assertEqual(self.forge_steps(adopter), ["review feature", "forge ready", "forge merge"])
        self.assertEqual(self.reviewed(adopter), [["feature", handed]])
        self.assertNotEqual(document["syncedHead"], handed, "the base moved, so the sync made a new head")
        [carried] = journaled(adopter, "review.gate.carried", "feature")
        self.assertFacts(carried, "review.gate.carried",
                         {"from": handed, "to": document["syncedHead"], "base": {"ref": "main", "head": base}})
        # While the gate ran, the checking panel held its step, with its start.
        found = json.loads(Path(str(adopter.root / "log.txt") + ".at-review-" + handed).read_text())
        panel = found["meta"]["checking"]["now"]
        self.assertEqual(panel["subject"], "feature")
        [step] = panel["steps"]
        self.assertEqual((step["label"], step["state"]), (f"review at {handed[:7]}", "running"))
        self.assertIn("startedAt", step)
        self.assertIsNone(json.loads((adopter.state / state_tool.STATE_FILE).read_text())["meta"]["checking"]["now"], "the panel is cleared after the merge")

    def test_a_sync_with_a_conflicted_regenerable_path_runs_the_gate_at_the_synced_head(self) -> None:
        adopter = self.carrying()
        handed = self.candidate(adopter, {"src/app.txt": "app two\n", "gen/generated.txt": "app two\nlib one\n"})
        adopter.advance_base({"src/lib.txt": "lib two\n", "gen/generated.txt": "app one\nlib two\n"})
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        self.assertEqual(self.forge_steps(adopter), ["forge ready", "review feature", "forge merge"])
        self.assertEqual(self.reviewed(adopter), [["feature", document["syncedHead"]]])
        self.assertNotEqual(document["syncedHead"], handed)
        self.assertEqual(journaled(adopter, "review.gate.carried"), [])

    def test_a_carried_review_no_longer_current_stops_before_the_branch_moves(self) -> None:
        adopter = self.carrying("stale")
        handed = self.candidate(adopter, {"src/app.txt": "app two\n"})
        adopter.advance_base({"src/lib.txt": "lib two\n"})
        before = adopter.tip("main")
        document = self.assertStopped(self.run_queue(adopter, "feature"), "review_not_current")
        self.assertIn(f"no current review at {handed}", document["stop"]["detail"])
        self.assertNotIn("leftOnBranch", document["stop"])
        # Neither ready nor merge ran, and the lane's branch never left its handed head.
        self.assertEqual(self.forge_steps(adopter), ["review feature"])
        self.assertEqual(adopter.tip("feature"), handed)
        self.assertEqual(adopter.tip("main"), before)
        self.assertEqual(journaled(adopter, "review.gate.carried"), [])

    def test_a_gate_whose_wait_ended_before_the_review_arrived_says_so(self) -> None:
        adopter = self.gated("pending")
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        before = adopter.tip("main")
        document = self.assertStopped(self.run_queue(adopter, "feature"), "review_not_current")
        self.assertRegex(document["stop"]["detail"],
                         rf"^the review of {document['syncedHead']} didn't arrive within \d+s: feature has no current "
                         rf"review at {document['syncedHead']}; its output is in logs/\S+\.log under the state directory$")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertEqual(adopter.tip("main"), before)
        self.assertNotIn("forge merge", self.forge_steps(adopter))

    def test_a_batch_member_clean_against_the_base_it_lands_on_carries(self) -> None:
        adopter = self.carrying()
        one = self.candidate(adopter, {"src/one.txt": "one\n"}, name="one")
        two = self.candidate(adopter, {"src/two.txt": "two\n"}, name="two")
        base = adopter.tip("main")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["one", "two"])}
        self.assertEqual((documents["one"]["outcome"], documents["two"]["outcome"]), ("merged", "merged"))
        self.assertEqual(self.reviewed(adopter), [["one", one], ["two", two]])
        carried = journaled(adopter, "review.gate.carried")
        self.assertEqual([entry["subject"] for entry in carried], ["one", "two"])
        # Each against the base it landed on: two's is the base one landed as.
        self.assertFacts(carried[0], "review.gate.carried", {
            "from": one, "to": documents["one"]["syncedHead"], "base": {"ref": "main", "head": base}})
        self.assertFacts(carried[1], "review.gate.carried", {
            "from": two, "to": documents["two"]["syncedHead"],
            "base": {"ref": "main", "head": documents["one"]["mergedHead"]}})

    def test_a_batch_member_that_conflicts_with_the_one_before_it_is_reviewed_at_its_synced_head(self) -> None:
        # Each is clean against the starting base, but both change the generated file, so the second conflicts with
        # the first once it has landed; the conflict is in a regenerable path, so the batch still lands it.
        adopter = self.carrying()
        one = self.candidate(adopter, {"src/app.txt": "app two\n", "gen/generated.txt": "app two\nlib one\n"},
                             name="one")
        self.candidate(adopter, {"src/lib.txt": "lib two\n", "gen/generated.txt": "app one\nlib two\n"}, name="two")
        documents = {result.document()["candidate"]: result.document()
                     for result in adopter.runner().run_command("batch", ["one", "two"])}
        self.assertEqual((documents["one"]["outcome"], documents["two"]["outcome"]), ("merged", "merged"),
                         [documents["one"].get("stop"), documents["two"].get("stop")])
        self.assertEqual(self.reviewed(adopter), [["one", one], ["two", documents["two"]["syncedHead"]]])
        self.assertEqual([entry["subject"] for entry in journaled(adopter, "review.gate.carried")], ["one"])

    def test_without_a_gate_merging_is_unchanged(self) -> None:
        adopter = self.environment_adopter({"MQ_REVIEW": "missing"})
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.assertEqual(self.run_queue(adopter, "feature")[-1].document()["outcome"], "merged")
        self.assertNotIn("review feature", self.forge_steps(adopter))

    def test_the_binding_refuses_a_gate_that_names_no_head(self) -> None:
        binding = Adopter.default_binding(type("Fixture", (), {"work": Path("/work"), "state": Path("/state"),
                                                                "remote": Path("/r"), "log": Path("/l")})())
        for name, gate, error in (
                ("no head", {"argv": [PY, "gate.py", "{branch}"]}, "must name the head"),
                ("a head inside an element", {"argv": [PY, "gate.py", "--head={expectedHead}"]}, "must name the head"),
                ("an empty argv", {"argv": []}, "an argv must not be empty"),
                ("an unknown placeholder", {"argv": [PY, "{expectedHead}", "{nope}"]}, "unknown placeholder"),
                ("over the ceiling", {**GATE, "timeoutSeconds": 61}, "above checkTimeoutCeiling"),
                ("no time at all", {**GATE, "timeoutSeconds": 0}, "timeoutSeconds")):
            with self.subTest(name):
                problems = queue.binding_errors({**binding, "reviewGate": gate})
                self.assertTrue(any(error in problem for problem in problems), problems)
        with self.subTest("a carry other than clean-sync"):
            problems = queue.binding_errors({**binding, "reviewGate": {**GATE, "carry": "always"}})
            self.assertTrue(any(problem.startswith("/reviewGate/carry") for problem in problems), problems)
        self.assertEqual(queue.binding_errors({**binding, "reviewGate": {**GATE, "carry": "clean-sync"}}), [])
        for head in ("{expectedHead}", "{head}"):
            with self.subTest(head=head):
                self.assertEqual(queue.binding_errors({**binding, "reviewGate": {"argv": [PY, "gate.py", head]}}), [])
        self.assertEqual(queue.binding_errors({**binding, "reviewGate": {**GATE, "timeoutSeconds": 60}}), [],
                         "a gate may take the whole ceiling")


    def test_a_ready_that_answers_75_twice_is_tried_again_and_merges(self) -> None:
        adopter = tempfail_adopter(self, {"ready": "2"})
        self.candidate(adopter)
        runner = adopter.runner()
        slept = patient(runner)
        document = runner.run_command("run", ["feature"])[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        # Tried again after 5 seconds, then 10: the waits double.
        self.assertEqual(slept, [5.0, 10.0])
        self.assertEqual([line for line in adopter.log_lines() if line.startswith(("tempfail", "forge ready"))],
                         ["tempfail ready", "tempfail ready", "forge ready feature"])
        self.assertEqual((journaled(adopter, "base.broken"), journaled(adopter, "candidate.stopped")), ([], []))

    def test_a_review_gate_that_answers_75_is_tried_again_and_one_that_keeps_answering_it_pauses(self) -> None:
        for plan, outcome in (("1", "merged"), ("always", "stopped")):
            with self.subTest(plan=plan):
                self.fresh()
                gate = {**GATE, "argv": tempfailing(GATE["argv"], "review", plan)}
                adopter = tempfail_adopter(self, {}, {"MQ_REVIEW": "current"},
                                           {"reviewGate": gate, "forgeRetrySeconds": 30},
                                           files={"tools/review_gate.py": REVIEW_GATE.lstrip()})
                self.candidate(adopter)
                before = adopter.tip("main")
                runner = adopter.runner()
                slept = patient(runner)
                document = runner.run_command("run", ["feature"])[-1].document()
                self.assertEqual(document["outcome"], outcome, document.get("stop"))
                self.assertEqual(journaled(adopter, "base.broken"), [])
                if plan == "1":
                    self.assertEqual(slept, [5.0])
                    continue
                # Within forgeRetrySeconds (30): waits of 5 and 10, then the 15 left.
                self.assertEqual(slept, [5.0, 10.0, 15.0])
                self.assertEqual(document["stop"]["reason"], "forge_unavailable")
                self.assertFalse(document["stop"]["queueStopped"])
                self.assertIn("review-gate answered 75, try again later, for 30s: forge: HTTP 429", document["stop"]["detail"])
                self.assertEqual(adopter.tip("main"), before)
                # The lane's branch is back at its handed head, and the candidate is queued again.
                self.assertEqual(adopter.tip("feature"), adopter.item("feature")["head"])
                self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_the_binding_takes_forge_retry_seconds_within_an_hour(self) -> None:
        binding = Adopter.default_binding(type("Fixture", (), {"work": Path("/work"), "state": Path("/state"),
                                                                "remote": Path("/r"), "log": Path("/l")})())
        for seconds in (1, 300, 3600):
            with self.subTest(seconds=seconds):
                self.assertEqual(queue.binding_errors({**binding, "forgeRetrySeconds": seconds}), [])
        for seconds in (0, 3601, 2.5, "300"):
            with self.subTest(seconds=seconds):
                problems = queue.binding_errors({**binding, "forgeRetrySeconds": seconds})
                self.assertTrue(any(problem.startswith("/forgeRetrySeconds") for problem in problems), problems)


class MergeRefusalDetailTests(MergeQueueTestCase):
    """A refused merge says why in the stop detail, bounded and scrubbed, and keeps its whole output in a log."""

    SECRET = "s3cr3t-forge-value-from-the-environment"

    def refused(self, pad: int = 0) -> tuple[Adopter, dict]:
        adopter = self.environment_adopter({"MQ_MERGE": "loud", "MQ_MERGE_PAD": str(pad), "MQ_FORGE_TOKEN": self.SECRET})
        self.candidate(adopter)
        before = adopter.tip("main")
        document = self.assertStopped(self.run_queue(adopter, "feature"), "merge_refused")
        Draft202012Validator(schema("merge-queue-result")).validate(document)
        self.assertEqual(adopter.tip("main"), before)
        return adopter, document

    def test_the_merge_commands_reason_reaches_the_stop_detail_and_its_secrets_do_not(self) -> None:
        adopter, document = self.refused()
        detail = document["stop"]["detail"]
        self.assertIn("merge refused: Head branch was modified. Review and try the merge again.", detail)
        self.assertIn(document["syncedHead"], detail)
        for secret in (self.SECRET, "ghx_keyedvalue123", "abc.def.ghi", "ghp_" + "A" * 36):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, detail)
                for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
                    self.assertNotIn(secret, (adopter.state / name).read_text(encoding="utf-8"))
                self.assertNotIn(secret, json.dumps(document))
        self.assertIn("[redacted]", detail)
        # The whole output, secrets and all, stays in the log the detail names, under the state directory.
        log = re.search(r"logs/\S+\.log", detail).group(0)
        kept = (adopter.state / log).read_text(encoding="utf-8")
        self.assertIn(self.SECRET, kept)
        self.assertIn("Head branch was modified", kept)

    def test_a_long_refusal_keeps_only_its_bounded_tail(self) -> None:
        _, document = self.refused(pad=5000)
        detail = document["stop"]["detail"]
        self.assertIn("Head branch was modified", detail, "the end of the output is what's kept")
        self.assertNotIn("x" * (queue.TAIL_LIMIT + 1), detail)
        self.assertLess(len(detail), queue.TAIL_LIMIT + 400)

    def test_a_silent_refusal_says_so_and_still_names_its_log(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "refuse"})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "merge_refused")
        self.assertIn("printed nothing", document["stop"]["detail"])
        self.assertTrue((adopter.state / re.search(r"logs/\S+\.log", document["stop"]["detail"]).group(0)).is_file())

    def test_a_merge_that_times_out_says_so_and_names_its_log(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "hang"}, {"checkTimeoutSeconds": 4})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "merge_refused")
        self.assertIn(": timed out;", document["stop"]["detail"])
        self.assertTrue((adopter.state / re.search(r"logs/\S+\.log", document["stop"]["detail"]).group(0)).is_file())

    def test_the_scrub_covers_each_kind_of_name_shape_and_length(self) -> None:
        names = {"API_KEY": "key-value-1", "DB_PASSWORD": "pass-value-2", "APP_SECRET": "secret-value-3",
                 "CLOUD_CREDENTIALS": "cred-value-4", "SSH_PRIVATE_KEY": "private-value-5", "FORGE_TOKEN": "token-value-6"}
        for name, value in names.items():
            with self.subTest(name=name):
                self.assertEqual(queue.scrubbed_tail(f"saw {value} here", {name: value}), "saw [redacted] here")
        # The length boundary: four characters are redacted, three are left, as too likely to be ordinary text.
        self.assertEqual(queue.scrubbed_tail("x abcd y", {"A_TOKEN": "abcd"}), "x [redacted] y")
        self.assertEqual(queue.scrubbed_tail("x abc y", {"A_TOKEN": "abc"}), "x abc y")
        shapes = ("ghp_" + "a" * 36, "gho_" + "b" * 36, "github_pat_" + "c" * 30, "glpat-" + "d" * 20,
                  "xoxb-" + "1" * 12, "AKIA" + "E" * 16, "sk-" + "f" * 24)
        for shape in shapes:
            with self.subTest(shape=shape[:6]):
                self.assertEqual(queue.scrubbed_tail(f"leaked {shape} there", {}), "leaked [redacted] there")
        self.assertEqual(queue.scrubbed_tail("Proxy-Authorization: Basic Zm9vOmJhcg==\nnext", {}),
                         "Proxy-Authorization: [redacted]\nnext")

    def test_the_scrub_redacts_before_it_cuts(self) -> None:
        environment = {"FORGE_TOKEN": "value-of-the-token", "API_KEY": "abcd1234", "PATH": "/usr/bin", "SHORT_SECRET": "ab"}
        cases = {
            "an environment secret": ("failed with value-of-the-token", "failed with [redacted]"),
            "a keyed value": ("password: hunter22 then", "password: [redacted] then"),
            "an authorization header, to the end of its line": ("Authorization: Bearer xyz.abc\nnext", "Authorization: [redacted]\nnext"),
            "a bearer value": ("sent Bearer xyz.abc", "sent Bearer [redacted]"),
            "a token shape": ("saw github_pat_" + "B" * 30 + " there", "saw [redacted] there"),
            "a variable not named secret": ("in /usr/bin", "in /usr/bin"),
            "a secret too short to match safely": ("ab cd", "ab cd"),
            "JSON-quoted keys": ('{"token": "plainvalue1", "password":"hunter22"}', '{"token": "[redacted]", "password":"[redacted]"}'),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(queue.scrubbed_tail(text, environment), expected)
        # A value containing a shorter one is redacted whole.
        self.assertEqual(queue.scrubbed_tail("leak abcdSECRETTAIL99 end", {"A_TOKEN": "abcd", "B_TOKEN": "abcdSECRETTAIL99"}),
                         "leak [redacted] end")
        # The runner's own identity is not a secret, though its variable names hold "AUTH"; an auth segment is.
        self.assertEqual(queue.scrubbed_tail("refused by merge-queue rule", {"GIT_AUTHOR_NAME": "merge-queue"}),
                         "refused by merge-queue rule")
        for name in ("HTTP_AUTH", "AUTH_HEADER", "FORGE_OAUTH_KEY", "FORGE_AUTHORIZATION", "AUTHKEY", "NPM_AUTHKEY"):
            with self.subTest(name=name):
                self.assertEqual(queue.scrubbed_tail("sent hidden-value-1", {name: "hidden-value-1"}), "sent [redacted]")
        # A secret straddling the cut is redacted whole before the tail is taken, so no part of it survives.
        straddling = "value-of-the-token" + "y" * 20
        tail = queue.scrubbed_tail(straddling, environment, limit=25)
        self.assertEqual(tail, ("[redacted]" + "y" * 20)[-25:])
        self.assertFalse(any(part in tail for part in ("value", "the-token", "of-the")))


    def test_a_refusing_forge_step_stops_only_the_candidate_and_a_wrong_merged_tree_stops_the_queue(self) -> None:
        for environment, reason in (({"MQ_READY": "refuse"}, "ready_refused"), ({"MQ_MERGE": "refuse"}, "merge_refused"),
                                    ({"MQ_MERGE": "unverified"}, "merged_unverified")):
            with self.subTest(reason=reason):
                self.fresh()
                adopter = self.environment_adopter(environment)
                self.candidate(adopter)
                document = self.assertStopped(self.run_queue(adopter, "feature"), reason)
                stops_queue = reason == "merged_unverified"
                self.assertEqual(document["stop"]["queueStopped"], stops_queue)
                self.assertEqual([entry["data"]["reason"] for entry in journaled(adopter, "base.broken")],
                                 [reason] if stops_queue else [])
                self.assertEqual(adopter.item("feature")["stage"], "stopped")
                [stopped] = journaled(adopter, "candidate.stopped", "feature")
                self.assertNotIn("requeued", stopped["data"])

    def test_a_merge_that_keeps_answering_75_pauses_the_candidate_and_a_later_turn_merges_it(self) -> None:
        adopter = tempfail_adopter(self, {"merge": "file"})
        (Path(str(adopter.log) + ".plan-merge")).write_text("always\n")
        self.candidate(adopter)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="other")
        before = adopter.tip("main")
        runner = adopter.runner()
        slept = patient(runner)
        document = runner.run_command("run", ["feature"])[-1].document()
        Draft202012Validator(schema("merge-queue-result")).validate(document)
        self.assertEqual(document["stop"]["reason"], "forge_unavailable")
        self.assertFalse(document["stop"]["queueStopped"])
        # The default forgeRetrySeconds, 300: waits doubling from 5 to at most 60, the last cut to what is left.
        self.assertEqual(slept, [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 45.0])
        self.assertEqual(adopter.log_lines().count("tempfail merge"), 9)
        self.assertEqual(adopter.tip("main"), before)
        self.assertEqual(adopter.tip("feature"), adopter.item("feature")["head"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        # The pause is journaled with its cause, and nothing is broken.
        [paused] = journaled(adopter, "candidate.stopped", "feature")
        self.assertEqual((paused["data"]["reason"], paused["data"]["requeued"]), ("forge_unavailable", True))
        self.assertIn("merge answered 75, try again later, for 300s: forge: HTTP 429", paused["data"]["detail"])
        self.assertEqual(journaled(adopter, "base.broken"), [])
        # The queue goes on serving: another candidate merges once the forge answers.
        (Path(str(adopter.log) + ".plan-merge")).write_text("0\n")
        self.assertEqual(self.run_queue(adopter, "other")[-1].document()["outcome"], "merged")
        # And a later turn takes the paused candidate again and merges it.
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))

    def test_a_merge_that_lands_and_answers_75_is_merged_and_not_tried_again(self) -> None:
        adopter = tempfail_adopter(self, {"merge": "after"})
        self.candidate(adopter)
        runner = adopter.runner()
        slept = patient(runner)
        document = runner.run_command("run", ["feature"])[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        self.assertEqual(slept, [])
        self.assertEqual([line for line in adopter.log_lines() if line.startswith("forge merge")],
                         [f"forge merge feature {document['syncedHead']}"])
        self.assertEqual(adopter.item("feature")["landedSha"], adopter.tip("main"))
        self.assertEqual(journaled(adopter, "candidate.stopped"), [])

    def test_a_candidate_step_that_keeps_answering_75_pauses_rather_than_stopping_unresolved(self) -> None:
        adopter = tempfail_adopter(self, {"candidate": "always"}, binding_changes={"forgeRetrySeconds": 10})
        self.candidate(adopter)
        runner = adopter.runner()
        slept = patient(runner)
        document = runner.run_command("run", ["feature"])[-1].document()
        self.assertEqual(document["stop"]["reason"], "forge_unavailable")
        self.assertIn("candidate answered 75", document["stop"]["detail"])
        self.assertEqual(slept, [5.0, 5.0])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(journaled(adopter, "base.broken"), [])


    def test_a_merge_answering_75_while_another_commit_lands_is_tried_again_not_read_as_landed(self) -> None:
        # The base moves under the merge, but the forge merged nothing: the move alone is no landing.
        adopter = tempfail_adopter(self, {"merge": "1"}, {"MQ_MERGE": "merge-tree"})
        self.candidate(adopter)
        made: list[str] = []
        runner = adopter.runner(seams={"after_branch_moved": lambda runner, subject: made or made.append(
            adopter.advance_base({"docs/other.txt": "other\n"}))})
        slept = patient(runner)
        document = runner.run_command("run", ["feature"])[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        self.assertEqual(slept, [5.0])
        self.assertEqual((adopter.log_lines().count("tempfail merge"),
                          len([line for line in adopter.log_lines() if line.startswith("forge merge")])), (1, 1))
        [merged] = journaled(adopter, "candidate.merged", "feature")
        self.assertEqual(merged["data"]["beside"], made)
        self.assertEqual(journaled(adopter, "base.broken"), [])

    def test_a_pause_names_the_commit_it_left_on_a_branch_the_lane_pushed_to(self) -> None:
        adopter = tempfail_adopter(self, {"merge": "always"}, binding_changes={"forgeRetrySeconds": 10})
        self.candidate(adopter)
        runner = adopter.runner()
        slept = patient(runner)
        waited = runner.sleep
        pushed: list[str] = []

        def push_while_waiting(seconds: float) -> None:
            # The lane pushes a fix while the queue waits to try the merge again.
            if not pushed:
                pushed.append(adopter.lane_push("feature", {"src/fix.txt": "fix\n"}))
            waited(seconds)

        runner.sleep = push_while_waiting
        document = runner.run_command("run", ["feature"])[-1].document()
        self.assertEqual(document["stop"]["reason"], "forge_unavailable")
        self.assertEqual(slept, [5.0, 5.0])
        # The queue left the lane's push alone, its own synced commit beneath it, and the pause says so.
        self.assertEqual(adopter.tip("feature"), pushed[0])
        [paused] = journaled(adopter, "candidate.stopped", "feature")
        self.assertEqual(paused["data"]["leftOnBranch"], document["syncedHead"])
        self.assertTrue(paused["data"]["requeued"])


class StepStderrTests(MergeQueueTestCase):
    """Every runner step that refuses keeps its whole output in a log and says why in the stop, bounded and scrubbed."""

    SECRET = "s3cr3t-step-value-from-the-environment"

    def loud(self, step: str, *extra: str) -> list[str]:
        """A step that writes a secret and a marker to its stderr, then fails."""
        code = ("import os, sys; sys.stderr.write('using ' + os.environ['MQ_STEP_TOKEN'] + '\\n'"
                f" + 'x' * 2000 + '\\nMARKER-{step}: the step refused for ' + os.environ['MQ_STEP_TOKEN'] + '\\n'); sys.exit(1)")
        return [PY, "-c", code, *extra]

    def rows(self) -> dict[str, tuple[dict, str, str]]:
        """Per step: the binding change that makes it the loud one, the stop it gives, and what the detail starts with."""
        return {
            "ready": ({"ready": self.loud("ready", "{candidate}")}, "ready_refused", "ready refused feature: "),
            "prepare": ({"prepare": [self.loud("prepare")]}, "prepare_failed", f"prepare {PY} failed: "),
            "candidate": ({"candidate": self.loud("candidate", "{candidate}")}, "candidate_unresolved",
                          "feature did not resolve to a branch and head: the candidate command exited 1; stderr: "),
            "regenerator": ({"regenerable": {"paths": ["gen/**"], "regenerators": [self.loud("regenerator")]}},
                            "sync_step_failed", f"regenerator {PY} failed: "),
            "postSync": ({"postSync": [{"argv": self.loud("postSync"), "paths": ["notes/fingerprint.txt"]}]},
                         "sync_step_failed", f"postSync step {PY} failed: "),
        }

    def test_each_step_keeps_its_stderr_in_a_log_and_a_scrubbed_tail_in_the_stop(self) -> None:
        for step, (changes, reason, opening) in self.rows().items():
            with self.subTest(step=step):
                self.fresh()
                adopter = self.environment_adopter({"MQ_STEP_TOKEN": self.SECRET}, changes)
                self.candidate(adopter)
                before = adopter.tip("main")
                document = self.assertStopped(self.run_queue(adopter, "feature"), reason)
                Draft202012Validator(schema("merge-queue-result")).validate(document)
                self.assertEqual(adopter.tip("main"), before)
                detail = document["stop"]["detail"]
                self.assertTrue(detail.startswith(opening), detail)
                # The secret on the marker's own line is in the tail, so only the scrub keeps it out.
                self.assertIn(f"MARKER-{step}: the step refused for [redacted]", detail)
                self.assertNotIn("x" * (queue.TAIL_LIMIT + 1), detail, "only a bounded tail is kept")
                # The whole stderr, secret and all, is in the log the detail names, under the state directory.
                log = re.search(r"its whole output is in (logs/\S+\.log) under the state directory", detail).group(1)
                kept = (adopter.state / log).read_text(encoding="utf-8")
                self.assertIn(f"using {self.SECRET}\n" + "x" * 2000 + f"\nMARKER-{step}: the step refused for {self.SECRET}\n", kept)
                self.assertNotIn(self.SECRET, json.dumps(document))
                for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
                    self.assertNotIn(self.SECRET, (adopter.state / name).read_text(encoding="utf-8"))

    def test_a_refused_push_says_why_scrubbed_and_names_its_log(self) -> None:
        # Git names the remote it failed to push to; declared as a secret, that path must not reach the stop.
        remote = str(self.directory / "remote.git")
        adopter = self.environment_adopter({"MQ_PUSH_TOKEN": remote})
        head = self.candidate(adopter)
        adopter.advance_base({"src/lib.txt": "lib two\n"})
        # A held lock on the candidate's queue ref makes the remote refuse the synced head's push.
        lock = adopter.remote / "refs" / "merge-queue" / "feature.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_bytes(b"")
        detail = self.assertStopped(self.run_queue(adopter, "feature"), "push_refused")["stop"]["detail"]
        self.assertEqual(adopter.tip("feature"), head)
        self.assertIsNone(adopter.queued("feature"))
        self.assertIn("pushing refs/merge-queue/feature failed: ", detail)
        said = detail.split("failed: ", 1)[1].split("; its whole output", 1)[0]
        self.assertIn("feature", said, "the tail carries git's words")
        self.assertIn("[redacted]", said)
        self.assertNotIn(remote, detail)
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            self.assertNotIn(remote, (adopter.state / name).read_text(encoding="utf-8"))
        log = re.search(r"its whole output is in (logs/\S+\.log) under the state directory", detail).group(1)
        kept = (adopter.state / log).read_text(encoding="utf-8")
        self.assertIn("lock", kept)
        self.assertIn(remote, kept)

    def test_the_guide_states_what_the_scrub_removes_and_that_it_removes_nothing_else(self) -> None:
        guide = " ".join((ROOT / "skills/orchestrate-work/references/orchestration-guide.md").read_text(encoding="utf-8").split())
        for phrase in (
                "Every step the runner runs for a candidate keeps its whole output when it refuses",
                "The scrub has a limit.",
                "It removes nothing else: a secret outside the environment that matches none of these reaches the stop, "
                "the record and the journal.",
                "The log is never scrubbed"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, guide)

    def test_a_secret_inside_the_tail_is_redacted_there(self) -> None:
        # The secret on the marker's own line, so the tail would carry it if the scrub did not run.
        code = ("import os, sys; sys.stderr.write('refused for ' + os.environ['MQ_STEP_TOKEN'] + ' and ghp_' + 'A' * 36"
                " + '\\n'); sys.exit(1)")
        adopter = self.environment_adopter({"MQ_STEP_TOKEN": self.SECRET}, {"ready": [PY, "-c", code, "{candidate}"]})
        self.candidate(adopter)
        detail = self.assertStopped(self.run_queue(adopter, "feature"), "ready_refused")["stop"]["detail"]
        self.assertIn("ready refused feature: refused for [redacted] and [redacted]; its whole output is in logs/", detail)

    def test_a_step_that_prints_nothing_or_times_out_says_so_and_names_its_log(self) -> None:
        silent = [PY, "-c", "import sys; sys.exit(1)"]
        slow = [PY, "-c", "import time; time.sleep(30)"]
        for how, argv, says in (("silent", silent, "printed nothing"), ("slow", slow, "timed out")):
            for step, changes, reason in (
                    ("ready", {"ready": [*argv, "{candidate}"]}, "ready_refused"),
                    ("prepare", {"prepare": [argv]}, "prepare_failed"),
                    ("postSync", {"postSync": [{"argv": argv, "paths": ["notes/fingerprint.txt"]}]}, "sync_step_failed")):
                with self.subTest(step=step, how=how):
                    self.fresh()
                    adopter = self.environment_adopter({}, {**changes, "checkTimeoutSeconds": 2})
                    self.candidate(adopter)
                    detail = self.assertStopped(self.run_queue(adopter, "feature"), reason)["stop"]["detail"]
                    self.assertIn(says, detail)
                    log = re.search(r"its whole output is in (logs/\S+\.log) under the state directory", detail).group(1)
                    self.assertTrue((adopter.state / log).is_file())


class SelectionTests(MergeQueueTestCase):
    def check_ids(self, results: list) -> list[str]:
        check = next(result.document() for result in results if result.document()["subcommand"] == "check")
        return check["selection"]["checks"]

    def test_a_candidate_cannot_shrink_its_own_selection(self) -> None:
        adopter = self.adopter()
        always_removed = copy.deepcopy(adopter.binding)
        always_removed["alwaysRun"] = []
        self.candidate(adopter, {
            "src/app.txt": "app two\n",
            "tools/provider-mode.txt": "empty\n",
            ".agents/orchestration.json": json.dumps(always_removed, indent=2) + "\n",
        })
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        check = results[1].document()
        self.assertEqual([provider["source"] for provider in check["selection"]["providers"]], ["base", "candidate"])
        self.assertIn("unit", check["selection"]["checks"])
        self.assertIn("always", check["selection"]["checks"])

    def test_a_missing_failing_malformed_or_timed_out_provider_falls_back(self) -> None:
        for mode, reason in (("fail", "provider_failed"), ("malformed", "provider_malformed"), ("timeout", "provider_timed_out")):
            with self.subTest(mode=mode):
                remove_tree(self.directory)
                self.directory.mkdir()
                # The timeout case waits out the provider's whole timeout: keep it short.
                provider = {"argv": [PY, "tools/provider.py"], "cwd": ".", "timeoutSeconds": 1,
                            "providerInputs": ["tools/provider.py", "tools/provider-mode.txt"]}
                adopter = self.adopter({"provider": provider} if mode == "timeout" else None, mode=mode)
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                check = results[1].document()
                self.assertEqual(check["selection"]["fallbackReasons"], [reason])
                self.assertIn("fallback", check["selection"]["checks"])
                self.assertTrue(check["selection"]["widened"])
                self.assertEqual(results[-1].document()["outcome"], "merged")
        remove_tree(self.directory)
        self.directory.mkdir()
        adopter = self.adopter({"provider": None})
        self.candidate(adopter)
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual(check["selection"]["fallbackReasons"], ["provider_missing"])

    def test_an_empty_selection_falls_back_and_stops_when_still_empty(self) -> None:
        adopter = self.adopter(mode="empty")
        self.candidate(adopter)
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual(check["selection"]["fallbackReasons"], ["empty_selection"])
        self.assertIn("fallback", check["selection"]["checks"])
        remove_tree(self.directory)
        self.directory.mkdir()
        adopter = self.adopter({"alwaysRun": [], "fallback": []}, mode="empty")
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "no_checks")

    def test_uncovered_paths_add_the_fallback(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n", "docs/readme.txt": "new\n"})
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual(check["selection"]["uncovered"], ["docs/readme.txt"])
        self.assertEqual(check["selection"]["fallbackReasons"], ["uncovered"])
        self.assertIn("fallback", check["selection"]["checks"])

    def test_prerequisites_run_first(self) -> None:
        adopter = self.adopter(mode="ordered")
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        checks = [line.split()[1] for line in adopter.log_lines() if line.startswith("check ")]
        self.assertLess(checks.index("first"), checks.index("second"))

    def test_a_cycle_or_an_escaping_cwd_is_refused(self) -> None:
        for mode in ("cycle", "outside"):
            with self.subTest(mode=mode):
                remove_tree(self.directory)
                self.directory.mkdir()
                adopter = self.adopter(mode=mode)
                self.candidate(adopter)
                check = self.run_queue(adopter, "feature")[1].document()
                self.assertEqual(check["selection"]["providers"][0]["outcome"], "malformed")
                self.assertEqual(check["selection"]["fallbackReasons"], ["provider_malformed"])

    @unittest.skipIf(os.name == "nt", "process groups and ps are POSIX")
    def test_a_timed_out_check_is_killed_with_its_children(self) -> None:
        adopter = self.adopter(mode="slow-child")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        checks = {check["id"]: check for check in results[1].document()["checks"]}
        self.assertEqual(checks["slow"]["state"], "timed_out")
        # Killing only the check would leave its child holding the output pipes
        # open, and the runner would wait out the child's whole sleep.
        self.assertLess(checks["slow"]["seconds"], 15)
        child = int(Path(str(adopter.log) + ".child").read_text())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.alive(child):
            time.sleep(0.05)
        self.assertFalse(self.alive(child), "the check's child outlived its timeout")

    @staticmethod
    def alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(state) and not state.startswith("Z")

    def test_an_unknown_environment_profile_is_refused(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always", environmentProfile="missing")]})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")
        remove_tree(self.directory)
        self.directory.mkdir()
        adopter = self.adopter(mode="profile")
        self.candidate(adopter)
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual(check["selection"]["providers"][0]["outcome"], "malformed")


class FailureTests(MergeQueueTestCase):
    def test_a_check_already_failing_on_the_base_stops_the_queue(self) -> None:
        adopter = self.adopter()
        adopter.advance_base({"src/app.txt": "FAIL on base\n", "gen/generated.txt": "FAIL on base\nlib one\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.candidate(adopter, {"src/lib.txt": "lib three\n"}, name="second")
        results = self.run_queue(adopter, "feature", "second")
        document = self.assertStopped(results, "base_broken")
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertEqual(adopter.item("second")["stage"], "queued")
        kinds = [entry["kind"] for entry in state_tool.read_journal(adopter.state)]
        self.assertIn("base.broken", kinds)

    def test_a_failing_test_the_candidate_adds_stops_only_the_candidate(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"tests/test_new.txt": "FAIL\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])

    def test_a_check_failing_only_on_the_candidate_stops_with_check_failed(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")

    def test_a_refusing_ready_or_merge_stops(self) -> None:
        for variable, reason in (("MQ_READY", "ready_refused"), ("MQ_MERGE", "merge_refused")):
            with self.subTest(reason=reason):
                self.fresh()
                adopter = self.environment_adopter({variable: "refuse"})
                before = adopter.tip("main")
                self.candidate(adopter)
                self.assertStopped(self.run_queue(adopter, "feature"), reason)
                self.assertEqual(adopter.tip("main"), before)

    def test_a_failure_the_base_does_not_share_stops_only_the_candidate(self) -> None:
        adopter = self.adopter(mode="implicit")
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        # The check names no changed path, so it was re-run on the base, where it passed.
        self.assertEqual(adopter.log_lines().count("check implicit -"), 2)

    def test_a_check_in_a_directory_the_candidate_adds_is_never_the_bases_failure(self) -> None:
        adopter = self.adopter(mode="new-cwd")
        self.candidate(adopter, {"src/app.txt": "app two\n", "newdir/readme.txt": "new\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])

    def test_a_failing_prepare_stops_the_candidate(self) -> None:
        adopter = self.adopter({"prepare": [[PY, "-c", "import sys; sys.exit(3)"]]})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "prepare_failed")
        self.assertEqual(document["outcome"], "stopped")
        self.assertEqual(adopter.item("feature")["stage"], "stopped")

    def test_merge_refuses_a_base_its_checked_head_does_not_contain(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")
        runner = adopter.runner()
        self.assertEqual(runner.run_command("sync", ["feature"])[0].document()["outcome"], "synced")
        self.assertEqual(runner.run_command("check", ["feature"])[0].document()["outcome"], "checked")
        adopter.advance_base({"src/other.txt": "other\n"})
        # Another candidate's sync records the new base in the shared state.
        self.assertEqual(runner.run_command("sync", ["second"])[0].document()["outcome"], "synced")
        merged = runner.run_command("merge", ["feature"])[0].document()
        self.assertEqual(merged["stop"]["reason"], "base_moved", merged)
        self.assertNotIn("forge merge", " ".join(adopter.log_lines()))

    def test_a_merge_with_a_different_tree_is_unverified(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "unverified"})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "merged_unverified")
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertNotIn("landedSha", adopter.item("feature"))


class ReleaseTests(MergeQueueTestCase):
    def release(self, adopter: Adopter, ref: str, approved_by: str | None = None) -> dict:
        return adopter.runner().run_command("release", [ref], approved_by)[0].document()

    def test_a_ref_not_on_the_base_is_refused(self) -> None:
        adopter = self.adopter()
        head = adopter.lane_commit("feature", {"src/app.txt": "elsewhere\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        document = self.release(adopter, head, "operator")
        self.assertEqual(document["stop"]["reason"], "ref_not_on_base")
        self.assertEqual(adopter.log_lines(), [])

    def test_an_approval_target_needs_approved_by(self) -> None:
        adopter = self.adopter()
        document = self.release(adopter, adopter.tip("main"))
        self.assertEqual(document["stop"]["reason"], "approval_required")
        self.assertEqual(adopter.log_lines(), [])

    def test_targets_run_in_order_and_stop_at_the_first_stopping_failure(self) -> None:
        adopter = self.environment_adopter({"MQ_RELEASE_FAIL": "clients"})
        document = self.release(adopter, adopter.tip("main"), "operator in chat")
        self.assertEqual(document["stop"]["reason"], "release_failed")
        self.assertEqual(adopter.log_lines(), ["release backend", "release clients"])
        self.assertEqual([target["state"] for target in document["release"]["targets"]], ["passed", "failed", "skipped"])
        self.assertEqual(document["release"]["targets"][1]["approvedBy"], "operator in chat")
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["releasedHead"])
        [started] = journaled(adopter, "release.started")
        [finished] = journaled(adopter, "release.finished")
        self.assertFacts(started, "release.started", {"head": adopter.tip("main")})
        self.assertFacts(finished, "release.finished", {"head": adopter.tip("main"), "failedAt": "clients"},
                         because=[started])

    def test_a_release_records_the_released_head(self) -> None:
        adopter = self.adopter()
        tip = adopter.tip("main")
        document = self.release(adopter, tip, "operator in chat")
        self.assertEqual(document["outcome"], "released")
        self.assertEqual(adopter.log_lines(), ["release backend", "release clients", "release docs"])
        self.assertEqual(state_tool.read_state(adopter.state)["meta"]["releasedHead"], tip)
        [started] = journaled(adopter, "release.started")
        [finished] = journaled(adopter, "release.finished")
        self.assertFacts(started, "release.started", {"head": tip})
        self.assertFacts(finished, "release.finished", {"head": tip}, because=[started])


class IsolationTests(MergeQueueTestCase):
    def test_a_fetch_changes_only_the_runners_own_refs(self) -> None:
        adopter = self.adopter()
        tracking = run("rev-parse", "refs/remotes/origin/main", cwd=adopter.operator)
        adopter.advance_base({"src/other.txt": "other\n"})
        tip = adopter.runner().fetch("main", "base")
        self.assertNotEqual(tip, tracking)
        self.assertEqual(run("rev-parse", f"{queue.PRIVATE_REF}/base", cwd=adopter.operator), tip)
        self.assertEqual(run("rev-parse", "refs/remotes/origin/main", cwd=adopter.operator), tracking,
                         "git moves a tracking ref beside an explicit refspec unless told not to")

    def test_a_fetch_is_not_stopped_by_another_process_holding_the_tracking_ref(self) -> None:
        # Worktrees share remote-tracking refs, so another checkout's fetch can hold this lock at any moment.
        adopter = self.adopter()
        adopter.advance_base({"src/other.txt": "other\n"})
        lock = Path(run("rev-parse", "--absolute-git-dir", cwd=adopter.operator)) / "refs/remotes/origin/main.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_bytes(b"")
        self.addCleanup(lock.unlink, True)
        tip = run("ls-remote", "origin", "refs/heads/main", cwd=adopter.operator).split()[0]
        self.assertEqual(adopter.runner().fetch("main", "base"), tip)

    def test_the_private_hooks_folder_goes_with_its_runner(self) -> None:
        runner = self.adopter().runner()
        folder = runner._bootstrap_hooks
        self.assertTrue(folder.is_dir())
        del runner
        gc.collect()
        self.assertFalse(folder.exists())

    def test_the_private_hooks_folder_goes_when_a_command_never_runs_a_subcommand(self) -> None:
        adopter = self.adopter()
        temporary = self.directory / "temporary"
        temporary.mkdir()
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import merge_queue; from pathlib import Path; "
                  "runner = merge_queue.Runner(Path(sys.argv[2]), Path(sys.argv[3]), remote='origin', base='main')")
        subprocess.run([PY, "-B", "-c", script, str(SCRIPTS), str(adopter.operator), str(adopter.state)], check=True,
                       env={**os.environ, "TMPDIR": str(temporary), "TEMP": str(temporary), "TMP": str(temporary)})
        self.assertEqual([path.name for path in temporary.iterdir()], [])

    def test_a_second_runner_is_refused_by_the_lock(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        with state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK):
            results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "queue_locked")
        self.assertEqual(document["outcome"], "refused")
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_runner_waits_for_the_lock_when_asked(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        holder = subprocess.Popen([PY, "-B", "-c", (
            "import sys, time; sys.path.insert(0, sys.argv[1]); import delivery_state as d; "
            "from pathlib import Path\nwith d.file_lock(Path(sys.argv[2]) / d.QUEUE_LOCK):\n    print('held', flush=True); time.sleep(1.5)"
        ), str(SCRIPTS), str(adopter.state)], stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        results = self.run_queue(adopter, "feature", lock_wait=20)
        holder.wait()
        self.assertEqual(results[-1].document()["outcome"], "merged")

    def test_stale_checkouts_are_pruned_at_the_next_start(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        stale = adopter.work / "checkouts" / "99-stale"
        run("worktree", "add", "--detach", "--quiet", str(stale), "origin/main", cwd=adopter.operator)
        # Marked as the runner marks its own checkouts; an unmarked worktree there is refused.
        (Path(run("rev-parse", "--absolute-git-dir", cwd=stale)) / queue.CHECKOUT_MARKER).write_bytes(b"")
        self.assertIn(stale.as_posix(), run("worktree", "list", cwd=adopter.operator))
        self.run_queue(adopter, "feature")
        self.assertFalse(stale.exists())
        self.assertNotIn(stale.as_posix(), run("worktree", "list", cwd=adopter.operator))
        self.assertEqual(list((adopter.work / "checkouts").iterdir()), [])

    def test_the_operators_checkout_and_the_base_branch_are_never_written(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        (adopter.operator / "local.txt").write_text("operator's own work\n")
        branch = run("symbolic-ref", "HEAD", cwd=adopter.operator)
        head = run("rev-parse", "HEAD", cwd=adopter.operator)
        status = run("status", "--porcelain", cwd=adopter.operator)
        base = adopter.tip("main")
        results = adopter.runner().run_command("sync", ["feature"])
        self.assertEqual(results[0].document()["outcome"], "synced")
        self.assertEqual(adopter.tip("main"), base)
        self.assertEqual(run("symbolic-ref", "HEAD", cwd=adopter.operator), branch)
        self.assertEqual(run("rev-parse", "HEAD", cwd=adopter.operator), head)
        self.assertEqual(run("status", "--porcelain", cwd=adopter.operator), status)
        self.assertEqual(run("rev-parse", "refs/heads/main", cwd=adopter.operator), head)


class HardeningTests(MergeQueueTestCase):
    """Holes found in review, each pinned by the race or input that opened it."""

    def test_a_candidate_merged_after_another_still_needs_the_new_base(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.candidate(adopter, {"src/other.txt": "other\n"}, name="second")
        runner = adopter.runner()
        for subcommand, subject in (("sync", "feature"), ("check", "feature"), ("sync", "second"), ("check", "second"), ("merge", "second")):
            document = runner.run_command(subcommand, [subject])[0].document()
            self.assertNotIn(document["outcome"], ("stopped", "refused"), document)
        merged = runner.run_command("merge", ["feature"])[0].document()
        self.assertEqual(merged["stop"]["reason"], "base_moved")
        self.assertEqual(adopter.show("origin/main", "src/other.txt"), "other")

    def test_a_candidate_provider_cannot_replace_a_binding_check(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always", "src/app.txt")]})
        self.candidate(adopter, {"src/app.txt": "FAIL here\n", "tools/provider-mode.txt": "shadow\n"})
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        providers = results[1].document()["selection"]["providers"]
        self.assertEqual([provider["outcome"] for provider in providers], ["selected", "malformed"])

    def test_a_candidate_provider_cannot_cancel_the_empty_selection_fallback(self) -> None:
        adopter = self.adopter(mode="empty")
        self.candidate(adopter, {"src/app.txt": "app two\n", "tools/provider-mode.txt": "dummy\n"})
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertIn("empty_selection", check["selection"]["fallbackReasons"])
        self.assertIn("fallback", check["selection"]["checks"])

    def test_an_unexpected_error_still_writes_a_result_and_stops_the_candidate(self) -> None:
        adopter = self.adopter()
        run("checkout", "--quiet", "--orphan", "orphan", cwd=adopter.lane)
        Adopter.write(adopter.lane, "src/app.txt", "unrelated\n")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "unrelated history", cwd=adopter.lane)
        run("push", "--quiet", "origin", "orphan:orphan", cwd=adopter.lane)
        adopter.enqueue("orphan", run("rev-parse", "HEAD", cwd=adopter.lane))
        results = self.run_queue(adopter, "orphan")
        document = self.assertStopped(results, "runner_error")
        Draft202012Validator(schema("merge-queue-result")).validate(document)
        self.assertEqual(adopter.item("orphan")["stage"], "stopped")

    def test_a_base_re_run_runs_the_checks_prerequisites_first(self) -> None:
        adopter = self.adopter(mode="prereq")
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])

    def test_regeneration_that_settles_only_on_a_third_pass_is_unstable(self) -> None:
        adopter = self.environment_adopter({"MQ_REGEN": "twice"})
        head = self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "unstable_regeneration")
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_merge_on_the_wrong_first_parent_is_unverified(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "swapped"})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "merged_unverified")

    def test_check_refuses_a_head_synced_with_an_older_base(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        runner = adopter.runner()
        self.assertEqual(runner.run_command("sync", ["feature"])[0].document()["outcome"], "synced")
        adopter.advance_base({"src/other.txt": "other\n"})
        self.assertEqual(runner.run_command("check", ["feature"])[0].document()["stop"]["reason"], "base_moved")

    def test_a_check_that_dirties_the_checkout_stops(self) -> None:
        adopter = self.adopter(mode="dirty")
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "dirty_checkout")
        self.assertEqual(document["stop"]["paths"], ["stray-output.txt"])

    def test_profiles_substitute_placeholders_and_timeouts_respect_the_ceiling(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        synced = adopter.item("feature")["syncedHead"]
        self.assertIn(f"check always {synced}", adopter.log_lines())
        self.fresh()
        adopter = self.adopter(mode="ceiling")
        self.candidate(adopter)
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual(check["selection"]["providers"][0]["outcome"], "malformed")

    def test_bindings_that_misplace_work_root_or_name_another_base_are_refused(self) -> None:
        cases = {
            "contains the repository": {"workRoot": str(self.directory)},
            "inside the working tree": {"workRoot": "scratch"},
            "another base": {"base": {"remote": "origin", "ref": "develop"}},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter(changes)
                self.candidate(adopter)
                document = self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")
                self.assertEqual(document["outcome"], "refused")
                self.assertEqual(adopter.item("feature")["stage"], "queued")

    @unittest.skipIf(os.name == "nt", "sessions are POSIX")
    def test_a_grandchild_holding_the_pipes_does_not_hang_the_runner(self) -> None:
        adopter = self.adopter(mode="escape")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        check = {item["id"]: item for item in results[1].document()["checks"]}["escape"]
        self.assertEqual(check["state"], "timed_out")
        # Without the bounded drain the runner waits out the grandchild's 30 seconds.
        self.assertLess(check["seconds"], 15)
        # What it printed before the stop is kept, though the grandchild still held the pipes.
        self.assertIn("escaped a grandchild", (adopter.state / check["log"]).read_text())

    def test_a_refusal_raised_mid_step_leaves_no_stage_in_progress(self) -> None:
        # {ref} has no value while syncing, so the lead input is refused after the stage moved.
        inputs = [{"id": "api", "argv": [PY, "tools/leadinput.py", "{ref}"], "paths": ["gen-api/**"]}]
        adopter = self.adopter({"leadInputs": inputs})
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        adopter.enqueue("feature", head, lead_inputs=["api"])
        document = self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")
        self.assertEqual(document["outcome"], "refused")
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        # The refusal left the piece stopped, so its stop does not say it is still in the queue.
        self.assertFacts(journaled(adopter, "candidate.stopped", "feature")[-1], "candidate.stopped",
                         {"reason": "binding_invalid", "detail": document["stop"]["detail"]})

    def test_a_tracked_or_git_owned_work_root_is_refused(self) -> None:
        for name, work_root, ignore in (
            ("a tracked directory, even when ignored", "tools", "tools/\n"),
            ("the git directory itself", ".git", None),
            ("git's own folder", ".git/worktrees/queue", None),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter({"workRoot": work_root})
                if ignore:
                    (adopter.operator / ".gitignore").write_text(ignore)
                precious = adopter.operator / "tools" / "checkouts" / "precious.txt"
                precious.parent.mkdir(parents=True, exist_ok=True)
                precious.write_text("operator's own file\n")
                self.candidate(adopter)
                document = self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")
                self.assertEqual(document["outcome"], "refused")
                self.assertTrue(precious.exists())

    def test_invalid_utf8_from_a_tool_is_replaced_not_fatal(self) -> None:
        failing = [PY, "-c", "import sys; sys.stderr.buffer.write(b'bad \\xff\\xfe bytes'); sys.exit(1)"]
        adopter = self.adopter({"regenerable": {"paths": ["gen/**"], "regenerators": [failing]}})
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "sync_step_failed")
        self.assertIn("bad �� bytes", document["stop"]["detail"])

    def test_renaming_a_provider_input_runs_the_candidates_provider(self) -> None:
        adopter = self.adopter()
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-b", "feature", "origin/main", cwd=adopter.lane)
        # Only the old path is a provider input, so only rename detection sees it.
        run("mv", "tools/provider-mode.txt", "tools/renamed-mode.txt", cwd=adopter.lane)
        Adopter.write(adopter.lane, "src/app.txt", "app two\n")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "rename", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        adopter.enqueue("feature", run("rev-parse", "HEAD", cwd=adopter.lane))
        check = self.run_queue(adopter, "feature")[1].document()
        self.assertEqual([provider["source"] for provider in check["selection"]["providers"]], ["base", "candidate"])
        # The provider is told about the rename itself, with its old path.
        runner = adopter.runner()
        changes = runner.changes(check["baseHead"], check["syncedHead"])
        self.assertIn(
            {"path": "tools/renamed-mode.txt", "status": "R", "oldPath": "tools/provider-mode.txt"}, changes,
        )

    def test_a_work_root_inside_the_git_directory_is_accepted(self) -> None:
        adopter = self.adopter({"workRoot": ".git/merge-queue"})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_an_ignored_work_root_inside_the_repository_is_accepted_before_it_exists(self) -> None:
        adopter = self.adopter({"workRoot": ".merge-queue"})
        (adopter.operator / ".gitignore").write_text(".merge-queue/\n")
        self.assertFalse((adopter.operator / ".merge-queue").exists())
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_the_command_line_prints_ascii_json_under_a_legacy_code_page(self) -> None:
        # The regenerator fails with UTF-8 bytes no Windows code page holds, so
        # the result's stop detail carries them to stdout.
        failing = [PY, "-c", "import sys; sys.stderr.buffer.write('stuck \\u2028 \\u2603'.encode('utf-8')); sys.exit(1)"]
        adopter = self.adopter({"regenerable": {"paths": ["gen/**"], "regenerators": [failing]}})
        self.candidate(adopter)
        adopter.lead_set("feature", title="Café   line ☃")
        completed = subprocess.run(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "sync", "feature"],
            capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        )
        self.assertTrue(completed.stdout, completed.stderr.decode("utf-8", "replace"))
        completed.stdout.decode("ascii")
        document = json.loads(completed.stdout)
        self.assertEqual(document["stop"]["reason"], "sync_step_failed", document)
        self.assertIn("stuck   ☃", document["stop"]["detail"])
        state = json.loads((adopter.state / "state.json").read_bytes().decode("utf-8"))
        self.assertEqual(state["queue"][0]["title"], "Café   line ☃")
        self.assertEqual(state["queue"][0]["stage"], "stopped")
        written = list((adopter.state / "results").glob("*.json"))
        self.assertEqual(len(written), 1)
        raw = written[0].read_bytes()
        self.assertNotIn(b"\r\n", raw)
        self.assertEqual(json.loads(raw.decode("utf-8")), document)

    def test_inherited_git_location_variables_do_not_redirect_the_runner(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        elsewhere = self.directory / "elsewhere"
        run("init", "--quiet", str(elsewhere), cwd=self.directory)
        previous = {key: os.environ.get(key) for key in ("GIT_DIR", "GIT_WORK_TREE")}
        os.environ["GIT_DIR"] = str(elsewhere / ".git")
        os.environ["GIT_WORK_TREE"] = str(elsewhere)
        try:
            results = self.run_queue(adopter, "feature")
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])


def case_insensitive_filesystem(directory: Path) -> bool:
    probe = directory / "case-probe"
    probe.write_text("")
    try:
        return (directory / "CASE-PROBE").exists()
    finally:
        probe.unlink()


class WorkRootSafetyTests(MergeQueueTestCase):
    """workRoot is checked against git's own view of the repository, never against where the runner started."""

    def precious(self, checkout: Path) -> Path:
        path = checkout / "tools" / "checkouts" / "precious.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("operator's own file\n")
        return path

    def exclude(self, adopter: Adopter, *patterns: str) -> None:
        exclude = adopter.operator / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("".join(f"{pattern}\n" for pattern in patterns))

    def linked(self, adopter: Adopter, path: Path) -> Path:
        run("worktree", "add", "--quiet", "--detach", str(path), cwd=adopter.operator)
        return path

    def run_from(self, adopter: Adopter, repository: Path, *subjects: str) -> list:
        runner = queue.Runner(repository, adopter.state, remote="origin", base="main")
        return runner.run_command("run", list(subjects))

    def assertRefused(self, results: list, rule: str) -> None:
        document = self.assertStopped(results, "binding_invalid")
        self.assertEqual(document["outcome"], "refused")
        self.assertIn(rule, document["stop"]["detail"])

    def test_a_start_below_the_top_level_is_refused_so_a_relative_work_root_cannot_escape_the_checks(self) -> None:
        # Started in src/, ../tools named the tracked tools/ folder and skipped the tracked-file check.
        adopter = self.adopter({"workRoot": "../tools"})
        precious = self.precious(adopter.operator)
        self.candidate(adopter)
        self.assertRefused(self.run_from(adopter, adopter.operator / "src", "feature"), "top level")
        self.assertTrue(precious.exists())
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_from_a_linked_worktree_the_main_checkout_and_the_common_git_directory_are_protected(self) -> None:
        for name, work_root, rule in (
            ("a tracked folder of the main checkout", "operator/tools", "tracked"),
            ("the main checkout itself", "operator", "contain a checkout"),
            ("git's own folder in the common directory", "operator/.git/objects/q", "git's own folders"),
            # It also holds the linked worktree's private git directory, whichever rule speaks first.
            ("the common git directory itself", "operator/.git", "the git directory"),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter({"workRoot": str(self.directory / work_root)})
                linked = self.linked(adopter, self.directory / "linked")
                precious = self.precious(adopter.operator)
                self.candidate(adopter)
                self.assertRefused(self.run_from(adopter, linked, "feature"), rule)
                self.assertTrue(precious.exists())

    def test_a_work_root_holding_another_worktree_is_refused(self) -> None:
        # The runner clears workRoot/checkouts, which here holds a lane's own worktree.
        adopter = self.adopter({"workRoot": ".worktrees"})
        self.exclude(adopter, ".worktrees/")
        lane = self.linked(adopter, adopter.operator / ".worktrees" / "checkouts" / "lane")
        self.candidate(adopter)
        results = self.run_from(adopter, adopter.operator, "feature")
        self.assertRefused(results, "contain a checkout")
        # Only a lead-suite checkout's refusal says it is one.
        self.assertNotIn("lead-suite", self.assertStopped(results, "binding_invalid")["stop"]["detail"])
        self.assertTrue((lane / "src" / "app.txt").exists())

    def test_a_lead_suite_checkout_left_in_work_root_is_refused_naming_its_origin_and_fix(self) -> None:
        # An interrupted lead-suite run leaves its detached checkout at workRoot/suite/<commit>-<random>/checkout.
        adopter = self.adopter({"workRoot": ".worktrees"})
        self.exclude(adopter, ".worktrees/")
        left = self.linked(adopter, adopter.operator / ".worktrees" / "suite" / "e2974aa81ef1-8ru58fsb" / "checkout")
        self.candidate(adopter)
        results = self.run_from(adopter, adopter.operator, "feature")
        self.assertRefused(results, f"workRoot must not contain a checkout of the repository: {left}; it is a lead-suite "
                           "checkout of e2974aa81ef1 that its run didn't remove")
        self.assertRefused(results, f"remove it: git worktree remove --force {left}")
        self.assertTrue((left / "src" / "app.txt").exists())

    def test_the_queue_runs_beside_a_live_lead_suite_checkout_and_refuses_one_its_run_left(self) -> None:
        # Each owner file the vector holds, on one folder: every one but a live run's is refused before the candidate
        # is touched, and the live one's candidate merges with the run's checkout still there.
        live = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (live.kill(), live.wait()))
        ended = subprocess.Popen(["true"])
        ended.wait()
        # Read as lead-suite writes it, not through the queue's own reader, so the two can't drift apart unseen.
        started = subprocess.run(["ps", "-o", "lstart=", "-p", str(live.pid)], capture_output=True, text=True,
                                 check=True, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"}).stdout.strip()
        self.assertTrue(started)
        self.assertEqual(queue.process_started(live.pid), started)
        values = {"live": live.pid, "ended": ended.pid, "started": started}
        cases = json.loads((ROOT / "tests/fixtures/suite-owner/owners.json").read_text())["cases"]
        adopter = self.adopter({"workRoot": ".worktrees"})
        self.exclude(adopter, ".worktrees/")
        checkout = self.linked(adopter, adopter.operator / ".worktrees" / "suite" / "e2974aa81ef1-8ru58fsb" / "checkout")
        owner = checkout.parent / "owner.json"
        self.candidate(adopter)
        for case in sorted(cases, key=lambda case: case["serve"] == "runs"):
            with self.subTest(case["name"]):
                owner.unlink(missing_ok=True)
                if case["owner"] is not None:
                    owner.write_text(json.dumps({key: values.get(value, value) for key, value in case["owner"].items()}))
                self.assertEqual(queue.suite_run_alive(checkout), case["alive"])
                results = self.run_from(adopter, adopter.operator, "feature")
                if case["serve"] == "refuses":
                    self.assertRefused(results, f"workRoot must not contain a checkout of the repository: {checkout}; it "
                                       "is a lead-suite checkout of e2974aa81ef1 that its run didn't remove")
                    self.assertEqual(adopter.item("feature")["stage"], "queued")
                else:
                    self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document().get("stop"))
                self.assertTrue((checkout / "src" / "app.txt").exists())
        # A live owner file passes only a checkout where lead-suite makes one: elsewhere under workRoot it is refused.
        other = self.linked(adopter, adopter.operator / ".worktrees" / "other" / "e2974aa81ef1-8ru58fsb" / "checkout")
        (other.parent / "owner.json").write_text(owner.read_text())
        self.assertTrue(queue.suite_run_alive(other))
        results = self.run_from(adopter, adopter.operator, "feature")
        self.assertRefused(results, f"workRoot must not contain a checkout of the repository: {other}")
        self.assertNotIn("lead-suite", self.assertStopped(results, "binding_invalid")["stop"]["detail"])

    def test_from_a_linked_worktree_an_ignored_work_root_is_accepted(self) -> None:
        adopter = self.adopter({"workRoot": ".merge-queue"})
        self.exclude(adopter, ".worktrees/", ".merge-queue/")
        linked = self.linked(adopter, adopter.operator / ".worktrees" / "lane")
        self.candidate(adopter)
        results = self.run_from(adopter, linked, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertTrue((linked / ".merge-queue" / "checkouts").is_dir())

    def linked_on_branch(self, adopter: Adopter, path: Path) -> Path:
        """A linked worktree on a commit that tracks only-linked/keep.txt, which the main checkout does not."""
        head = adopter.lane_commit("linked-only", {"only-linked/keep.txt": "the linked worktree's own file\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        run("worktree", "add", "--quiet", "--detach", str(path), head, cwd=adopter.operator)
        return path

    def test_a_work_root_inside_another_worktree_must_hold_none_of_its_tracked_files(self) -> None:
        # From the main checkout, a folder only the linked worktree tracks is checked against that worktree.
        adopter = self.adopter({"workRoot": str(self.directory / "linked" / "only-linked")})
        linked = self.linked_on_branch(adopter, self.directory / "linked")
        keep = linked / "only-linked" / "keep.txt"
        self.candidate(adopter)
        self.assertRefused(self.run_from(adopter, adopter.operator, "feature"), "tracked")
        self.assertTrue(keep.exists())

    def test_a_work_root_inside_another_worktree_is_accepted_when_that_worktree_ignores_it(self) -> None:
        # Only the linked worktree's own ignore rules name the folder.
        adopter = self.adopter({"workRoot": str(self.directory / "linked" / "queue-work")})
        linked = self.linked(adopter, self.directory / "linked")
        (linked / ".gitignore").write_text("queue-work/\n")
        self.candidate(adopter)
        results = self.run_from(adopter, adopter.operator, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_a_work_root_holding_a_separate_git_directory_is_refused(self) -> None:
        adopter = self.adopter({"workRoot": str(self.directory / "gitdirs")})
        separate = self.directory / "separate"
        (self.directory / "gitdirs").mkdir()
        run("clone", "--quiet", "--separate-git-dir", str(self.directory / "gitdirs" / "separate"),
            str(adopter.remote), str(separate), cwd=self.directory)
        self.candidate(adopter)
        # git lists the main worktree of a separate git directory at that directory, so either rule may speak.
        self.assertRefused(self.run_from(adopter, separate, "feature"), "must not contain")
        self.assertTrue((self.directory / "gitdirs" / "separate" / "HEAD").exists())

    def test_a_work_root_spelled_in_another_unicode_normal_form_is_refused(self) -> None:
        composed, decomposed = "café", "café"
        adopter = self.adopter({"workRoot": str(self.directory / decomposed)})
        lane = self.linked(adopter, self.directory / composed / "checkouts" / "lane")
        self.candidate(adopter)
        self.assertRefused(self.run_from(adopter, adopter.operator, "feature"), "contain a checkout")
        self.assertTrue((lane / "src" / "app.txt").exists())

    @unittest.skipIf(os.name == "nt", "a newline cannot be part of a Windows path")
    def test_a_worktree_path_holding_a_newline_is_read_whole(self) -> None:
        adopter = self.adopter()
        lane = self.linked(adopter, adopter.work / "checkouts" / "lane\nname")
        self.candidate(adopter)
        self.assertRefused(self.run_queue(adopter, "feature"), "contain a checkout")
        self.assertTrue((lane / "src" / "app.txt").exists())

    def test_a_work_root_inside_a_submodule_is_refused(self) -> None:
        adopter = self.adopter({"workRoot": "vendor/library/build"})
        library = self.directory / "library"
        Adopter.write(library, "build/checkouts/keep.txt", "the submodule's own file\n")
        run("init", "--quiet", str(library), cwd=self.directory)
        run("add", "--all", cwd=library)
        run("commit", "--quiet", "-m", "library", cwd=library)
        run("-c", "protocol.file.allow=always", "submodule", "add", "--quiet", str(library), "vendor/library",
            cwd=adopter.operator)
        # An unanchored superproject rule also matches the folder inside the submodule.
        (adopter.operator / ".gitignore").write_text("build/\n")
        self.candidate(adopter)
        self.assertRefused(self.run_queue(adopter, "feature"), "submodule")
        self.assertTrue((adopter.operator / "vendor" / "library" / "build" / "checkouts" / "keep.txt").exists())

    def test_the_bindings_environment_cannot_move_the_runners_own_git(self) -> None:
        # An empty index would hide the tracked tools/ folder from the tracked-file check.
        empty_index = self.directory / "empty-index"
        adopter = self.environment_adopter({"GIT_INDEX_FILE": str(empty_index)}, {"workRoot": "tools"})
        subprocess.run(["git", "read-tree", "--empty"], cwd=adopter.operator, check=True,
                       env={**os.environ, "GIT_INDEX_FILE": str(empty_index)})
        self.assertTrue(empty_index.exists())
        (adopter.operator / ".gitignore").write_text("tools/\n")
        # Loading alone decides; a full run would also stop later, in a checkout that index does not describe.
        with self.assertRaises(queue.Stop) as stopped:
            adopter.runner().load()
        self.assertEqual(stopped.exception.reason, "binding_invalid")
        self.assertIn("tracked", stopped.exception.detail)
        self.assertTrue((adopter.operator / "tools" / "check.py").exists())

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_symlinked_runner_folder_under_work_root_is_refused(self) -> None:
        for name in ("empty-hooks", "checkouts"):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter({"workRoot": ".merge-queue"})
                (adopter.operator / ".gitignore").write_text(".merge-queue/\n")
                (adopter.operator / ".merge-queue").mkdir()
                (adopter.operator / ".merge-queue" / name).symlink_to(adopter.operator / "tools")
                self.candidate(adopter)
                self.assertRefused(self.run_queue(adopter, "feature"), "symlink")
                self.assertTrue((adopter.operator / "tools" / "check.py").exists())

    def test_a_worktree_inside_the_git_directory_keeps_its_tracked_files(self) -> None:
        adopter = self.adopter({"workRoot": ".git/lanes/lane/tools"})
        lane = self.linked(adopter, adopter.operator / ".git" / "lanes" / "lane")
        precious = self.precious(lane)
        self.candidate(adopter)
        self.assertRefused(self.run_queue(adopter, "feature"), "tracked")
        self.assertTrue(precious.exists())

    def test_the_runners_own_leftover_checkouts_do_not_block_the_next_run(self) -> None:
        adopter = self.adopter({"workRoot": ".merge-queue"})
        self.exclude(adopter, ".merge-queue/")
        self.candidate(adopter)
        # A killed run leaves its registered checkout behind under workRoot/checkouts.
        runner = adopter.runner()
        base_head = runner.load()
        runner.start()
        leftover = runner.checkout(base_head, "base", prepare=False)
        self.assertTrue(leftover.exists())
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertFalse(leftover.exists())

    def test_git_own_folders_are_protected_without_case_and_include_reftable_and_in_progress_state(self) -> None:
        for work_root in (
            ".git/Objects/q", ".git/REFS/q", ".git/reftable/q", ".git/branches/q", ".git/remotes/q",
            ".git/rebase-merge/q", ".git/rebase-apply/q", ".git/sequencer/q",
        ):
            with self.subTest(work_root):
                self.fresh()
                adopter = self.adopter({"workRoot": work_root})
                self.candidate(adopter)
                self.assertRefused(self.run_queue(adopter, "feature"), "git's own folders")

    def test_a_case_variant_of_a_tracked_folder_is_refused(self) -> None:
        if not case_insensitive_filesystem(self.directory):
            self.skipTest("the filesystem distinguishes case")
        adopter = self.adopter({"workRoot": "TOOLS"})
        (adopter.operator / ".gitignore").write_text("TOOLS/\ntools/\n")
        precious = self.precious(adopter.operator)
        self.candidate(adopter)
        self.assertRefused(self.run_queue(adopter, "feature"), "tracked")
        self.assertTrue(precious.exists())

    def test_pathspec_settings_in_the_bindings_environment_are_refused(self) -> None:
        # They change how git reads every path the workRoot checks name.
        # Windows reads environment names without case, so a case variant is refused too.
        for variable in ("GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
                         "Git_Literal_Pathspecs"):
            with self.subTest(variable):
                self.fresh()
                adopter = self.environment_adopter({variable: "1"}, {"workRoot": ".merge-queue"})
                self.exclude(adopter, ".merge-queue/")
                with self.assertRaises(queue.Stop) as stopped:
                    adopter.runner().load()
                self.assertEqual(stopped.exception.reason, "binding_invalid")
                self.assertIn(variable, stopped.exception.detail)
                self.assertIn("pathspec", stopped.exception.detail)

    def test_the_operators_pathspec_settings_never_reach_the_runners_own_git(self) -> None:
        # Literal pathspecs would turn the ":(icase)" tracked-file check into a
        # search for a file literally named so, and let a tracked folder through.
        adopter = self.adopter({"workRoot": "tools"})
        (adopter.operator / ".gitignore").write_text("tools/\n")
        with mock.patch.dict(os.environ, {"GIT_LITERAL_PATHSPECS": "1", "GIT_ICASE_PATHSPECS": "0"}):
            with self.assertRaises(queue.Stop) as stopped:
                adopter.runner().load()
        self.assertEqual(stopped.exception.reason, "binding_invalid")
        self.assertIn("tracked", stopped.exception.detail)
        self.assertTrue((adopter.operator / "tools" / "check.py").exists())

    def test_the_runners_own_git_keeps_the_operators_home_and_global_config(self) -> None:
        adopter = self.adopter()
        runner = adopter.runner()
        runner.binding = {"environment": {
            "HOME": str(self.directory / "binding-home"), "XDG_CONFIG_HOME": str(self.directory / "binding-xdg"),
            "GIT_CONFIG_GLOBAL": str(self.directory / "binding-global"), "GIT_CONFIG_SYSTEM": str(self.directory / "binding-system"),
            "GIT_CONFIG_NOSYSTEM": "1", "USERPROFILE": str(self.directory / "binding-profile"),
        }}
        seen: dict[str, dict] = {}
        original = queue.run_process

        def capture(argv, cwd, env, **options):
            seen["env"] = env
            return original(["git", "--version"], cwd=cwd, env=env)

        operator = {"HOME": str(self.directory / "operator-home"), "GIT_CONFIG_GLOBAL": str(self.directory / "operator-global")}
        with mock.patch.dict(os.environ, operator), mock.patch.object(queue, "run_process", side_effect=capture):
            runner.git("status")
        for name in ("HOME", "GIT_CONFIG_GLOBAL"):
            self.assertEqual(seen["env"].get(name), operator[name], name)
        for name in ("XDG_CONFIG_HOME", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "USERPROFILE"):
            self.assertEqual(seen["env"].get(name), os.environ.get(name), name)
        # On Windows a case variant names the same variable, and is dropped as well.
        runner.binding = {"environment": {
            "Home": str(self.directory / "binding-home"), "UserProfile": str(self.directory / "binding-profile"),
            "Git_Dir": str(self.directory / "elsewhere"),
        }}
        with mock.patch.object(queue, "WINDOWS", True), mock.patch.dict(os.environ, operator), \
                mock.patch.object(queue, "run_process", side_effect=capture):
            runner.git("status")
        self.assertFalse({"Home", "UserProfile", "Git_Dir"} & set(seen["env"]))
        self.assertEqual(seen["env"]["HOME"], operator["HOME"])
        runner.binding = {"environment": {
            "HOME": str(self.directory / "binding-home"), "GIT_CONFIG_GLOBAL": str(self.directory / "binding-global"),
        }}
        # A declared argv still runs with the binding's own values.
        declared = runner.environment()
        self.assertEqual(declared["HOME"], str(self.directory / "binding-home"))
        self.assertEqual(declared["GIT_CONFIG_GLOBAL"], str(self.directory / "binding-global"))

    def test_a_check_gets_only_its_declared_environment_and_the_runners_own_steps_keep_theirs(self) -> None:
        # The prepare step's program is the same interpreter named another way, so the host facts name both.
        preparing = [os.path.realpath(PY), "tools/check.py", "prep", "--env", "MQ_DROPPED"]
        adopter = self.adopter({"postSync": [], "alwaysRun": [check_entry("envcheck", "--env", "MQ_DROPPED", "LC_ALL")],
                                "prepare": [preparing]})
        trace = self.directory / "trace.json"
        planted = {"MQ_DROPPED": "dropped-value-5e1d", "LC_ALL": "C", "GIT_TRACE2_EVENT": str(trace)}
        seen = Path(f"{adopter.log}.env")
        with mock.patch.dict(os.environ, planted):
            runner = adopter.runner()
            base = runner.load()
            runner.start()
            try:
                context = runner.context(None, base).with_values(treeSha=runner.tree(base))
                # A prepare step gets the declared environment too: it fails without the name, and its output says so.
                with self.assertRaises(queue.Stop) as stopped:
                    runner.checkout(base, "unprepared", context=context)
                self.assertEqual(stopped.exception.reason, "prepare_failed")
                kept = adopter.state / re.search(r"(logs/\S+\.log)", stopped.exception.detail)[1]
                self.assertIn("MQ_DROPPED", kept.read_text())
                self.assertNotIn(planted["MQ_DROPPED"], kept.read_text() + stopped.exception.detail)
                self.assertEqual(json.loads(seen.read_text().splitlines()[-1]), {"MQ_DROPPED": False})
                prepared = runner.binding
                runner.binding = {**prepared, "inherit": ["MQ_DROPPED"]}
                checkout = runner.checkout(base, "prepared", context=context)
                self.assertEqual(json.loads(seen.read_text().splitlines()[-1]), {"MQ_DROPPED": True})
                runner.binding = prepared
                [check] = runner.binding["alwaysRun"]
                # Its host facts name the check's program and the prepare step's; a relative one is found where it runs.
                tools = runner.host_facts(check, checkout, context)["tools"]
                self.assertEqual(set(tools), {PY, os.path.realpath(PY)})
                self.assertEqual(tools[PY], tools[os.path.realpath(PY)])
                self.assertEqual(runner.tool_digest("tools/check.py", None, checkout),
                                 "sha256:" + hashlib.sha256((checkout / "tools/check.py").read_bytes()).hexdigest())
                self.assertIsNone(runner.tool_digest("tools/missing.py", None, checkout))
                self.assertIsNone(runner.tool_digest("no-such-program-mq", os.environ.get("PATH"), checkout))
                completed = runner.run_one(check, checkout, context)
                # Outside the baseline it never reaches the check, whose failure names it; a baseline name does.
                self.assertEqual(completed.returncode, 1)
                self.assertEqual(json.loads(seen.read_text().splitlines()[-1]), {"MQ_DROPPED": False, "LC_ALL": True})
                self.assertIn("MQ_DROPPED", completed.stdout)
                self.assertIn("inherit", completed.stdout)
                self.assertNotIn(planted["MQ_DROPPED"], completed.stdout + completed.stderr)
                # The runner's own fetch got it all, and its own steps still do.
                self.assertIn('"event":"start"', trace.read_text())
                self.assertEqual(runner.environment()["MQ_DROPPED"], planted["MQ_DROPPED"])
                env, facts, dropped = runner.check_environment()
                self.assertNotIn("MQ_DROPPED", env)
                self.assertIn("MQ_DROPPED", dropped)
                # The runner sets its machine names itself, so a failure never asks for them in inherit.
                self.assertEqual(set(dropped) & set(queue.MACHINE_NAMES), set())
                # The record names all the check received, but for the runner-owned machine names it leaves out.
                self.assertEqual(facts["names"], sorted(name for name in env if name not in queue.MACHINE_NAMES))
                # Listed in inherit, it reaches the check, which passes.
                runner.binding = {**runner.binding, "inherit": ["MQ_DROPPED"]}
                self.assertEqual(runner.run_one(check, checkout, context).returncode, 0)
                self.assertEqual(json.loads(seen.read_text().splitlines()[-1]), {"MQ_DROPPED": True, "LC_ALL": True})
                listed = runner.check_environment()[1]["digest"]
                # The digest follows what decides the run, and not where or by whom it happens.
                digests = {"listed": listed}
                for name, changes in (("another inherited value", {"MQ_DROPPED": "other"}),
                                      ("another locale", {"LC_ALL": "en_US.UTF-8"}),
                                      ("a new locale name", {"LC_TIME": "C"}),
                                      ("another LANG", {"LANG": "fr_FR.UTF-8"})):
                    with self.subTest(name), mock.patch.dict(os.environ, changes):
                        found = runner.check_environment()[1]["digest"]
                        self.assertNotIn(found, digests.values())
                        digests[name] = found
                for name in ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR"):
                    with self.subTest(name), mock.patch.dict(os.environ, {name: str(self.directory / "elsewhere")}):
                        self.assertEqual(runner.check_environment()[1]["digest"], listed)
                with mock.patch.dict(os.environ, {"MQ_UNLISTED": "1"}):
                    self.assertEqual(runner.check_environment()[1]["digest"], listed)
                # Two names swapping their values is another environment; a workRoot or tree value is the same one
                # anywhere and at any tree, which the record names already.
                runner.binding = {**runner.binding, "environment": {**runner.binding["environment"], "MQ_A": "1", "MQ_B": "2"}}
                before = runner.check_environment()[1]["digest"]
                runner.binding = {**runner.binding, "environment": {**runner.binding["environment"], "MQ_A": "2", "MQ_B": "1"}}
                self.assertNotEqual(runner.check_environment()[1]["digest"], before)
                where = {"MQ_WHERE": "{workRoot}", "MQ_TREE": "{treeSha}"}
                here = runner.check_environment(where, context)
                there = runner.check_environment(where, context.with_values(workRoot=str(self.directory / "other")))
                self.assertEqual(here[1]["digest"], there[1]["digest"])
                self.assertEqual(here[0]["MQ_WHERE"], str(runner.work_root))
                elsewhere = runner.check_environment(where, context.with_values(treeSha="0" * 40))
                self.assertEqual(elsewhere[1]["digest"], here[1]["digest"])
                self.assertEqual(elsewhere[0]["MQ_TREE"], "0" * 40)
                self.assertNotEqual(runner.check_environment({**where, "MQ_FIXED": "1"}, context)[1]["digest"],
                                    here[1]["digest"])
            finally:
                runner.remove_checkouts()
        # A binding can't inherit what would move the git a check runs, nor list a name twice.
        binding = copy.deepcopy(adopter.binding)
        for listed, problem in ((["GIT_DIR"], "must not be inherited"), (["MQ_X", "MQ_X"], "unique"),
                                (["GIT_CONFIG_KEY_0"], "must not be inherited")):
            with self.subTest(inherit=listed):
                self.assertTrue([error for error in queue.binding_errors({**binding, "inherit": listed})
                                 if error.startswith("/inherit") and problem in error])
        self.assertTrue([error for error in queue.binding_errors({**binding, "reuse": {"tools": ["git", "git"]}})
                         if error.startswith("/reuse/tools")])
        self.assertEqual(queue.binding_errors({**binding, "inherit": ["MQ_X"], "reuse": {"tools": ["git", "npm"]}}), [])

    def test_a_windows_junction_counts_as_a_link(self) -> None:
        folder = self.directory / "plain"
        folder.mkdir()
        self.assertFalse(queue.is_link(folder))
        # A junction is a mount-point reparse point that is not a symlink.
        def reparse(tag: int) -> object:
            return type("Info", (), {"st_file_attributes": 0x410, "st_mode": 0o040755, "st_reparse_tag": tag})()

        with mock.patch.object(queue.os, "lstat", return_value=reparse(0xA0000003)):
            self.assertTrue(queue.is_link(folder))
        # A cloud placeholder or deduplicated folder is a reparse point that leads nowhere else.
        for tag in (0x9000001A, 0x80000013):
            with mock.patch.object(queue.os, "lstat", return_value=reparse(tag)):
                self.assertFalse(queue.is_link(folder), hex(tag))
        self.assertFalse(queue.is_link(self.directory / "missing"))

    def test_a_junction_at_a_runner_folder_under_work_root_is_refused(self) -> None:
        adopter = self.adopter({"workRoot": ".merge-queue"})
        (adopter.operator / ".gitignore").write_text(".merge-queue/\n")
        (adopter.operator / ".merge-queue" / "empty-hooks").mkdir(parents=True)
        real = queue.is_link
        with mock.patch.object(queue, "is_link", side_effect=lambda path: path.name == "empty-hooks" or real(path)):
            with self.assertRaises(queue.Stop) as stopped:
                adopter.runner().load()
        self.assertEqual(stopped.exception.reason, "binding_invalid")
        self.assertIn("empty-hooks", stopped.exception.detail)
        self.assertIn("junction", stopped.exception.detail)

    def test_a_case_variant_of_a_submodule_path_is_refused(self) -> None:
        if not case_insensitive_filesystem(self.directory):
            self.skipTest("the filesystem distinguishes case")
        adopter = self.adopter({"workRoot": "VENDOR/Library/build"})
        library = self.directory / "library"
        Adopter.write(library, "build/checkouts/keep.txt", "the submodule's own file\n")
        run("init", "--quiet", str(library), cwd=self.directory)
        run("add", "--all", cwd=library)
        run("commit", "--quiet", "-m", "library", cwd=library)
        run("-c", "protocol.file.allow=always", "submodule", "add", "--quiet", str(library), "vendor/library",
            cwd=adopter.operator)
        (adopter.operator / ".gitignore").write_text("build/\n")
        self.candidate(adopter)
        self.assertRefused(self.run_queue(adopter, "feature"), "submodule")
        self.assertTrue((adopter.operator / "vendor" / "library" / "build" / "checkouts" / "keep.txt").exists())

    def test_the_submodule_lookup_matches_a_listed_gitlink_without_case(self) -> None:
        runner = self.adopter().runner()
        listed = "160000 0123456789abcdef0123456789abcdef01234567 0\tVendor/Library\0"
        found = queue.Completed(0, listed, "", False, 0.0)
        with mock.patch.object(runner, "git", return_value=found):
            self.assertEqual(runner.submodule_at(runner.repository, ["vendor", "library", "build"]), "Vendor/Library")
            # A listed gitlink that is not one of the asked paths is not reported.
            self.assertIsNone(runner.submodule_at(runner.repository, ["vendor", "other"]))

    def test_a_leftover_checkout_removed_between_runs_does_not_block_the_next(self) -> None:
        adopter = self.adopter({"workRoot": ".merge-queue"})
        self.exclude(adopter, ".merge-queue/")
        self.candidate(adopter)
        runner = adopter.runner()
        base_head = runner.load()
        runner.start()
        leftover = runner.checkout(base_head, "base", prepare=False)
        # Someone removed the folder by hand; git still lists it, now prunable.
        shutil.rmtree(leftover)
        self.assertTrue(any(leftover.as_posix() in line for line in
                            run("worktree", "list", "--porcelain", cwd=adopter.operator).splitlines()))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertFalse(any(leftover.as_posix() in line for line in
                             run("worktree", "list", "--porcelain", cwd=adopter.operator).splitlines()))

    def test_the_schema_states_every_work_root_rule(self) -> None:
        description = schema("orchestration-binding")["properties"]["workRoot"]["description"]
        for phrase in (
            "top level", "any checkout of the repository", "git's own folders", "tracked", "ignored", "submodule", "junction",
            "marks", "symlink",
        ):
            self.assertIn(phrase, description)


class HostileConfigTests(MergeQueueTestCase):
    """The runner's own git commands keep working under a user's global config."""

    def hostile(self) -> contextlib.AbstractContextManager:
        """A system config that rewrites line endings, and a global one that signs and ignores files."""
        signer = self.directory / "refuse-to-sign.py"
        signer.write_text("import sys\nsys.exit(1)\n")
        excludes = self.directory / "global-excludes"
        excludes.write_text("stray.txt\nnotes/\n")
        # Git for Windows sets autocrlf in its system config by default.
        system = self.directory / "system.gitconfig"
        system.write_text("[core]\n\tautocrlf = true\n")
        attributes = self.directory / "global-attributes"
        attributes.write_text("* text eol=crlf\n")
        config = self.directory / "hostile.gitconfig"
        lines = [
            "[core]", "\tsafecrlf = true", f"\texcludesFile = {excludes.as_posix()}",
            f"\tattributesFile = {attributes.as_posix()}",
            "[diff]", "\trenames = false",
            "[commit]", "\tgpgsign = true",
            "[tag]", "\tgpgsign = true",
            "[push]", "\tgpgSign = true",
            "[merge]", "\tverifySignatures = true", "\trenames = false", "\tdirectoryRenames = true",
            "[gpg]", f"\tprogram = {Path(PY).as_posix()} {signer.as_posix()}",
            "[rerere]", "\tenabled = true", "\tautoUpdate = true",
        ]
        config.write_text("\n".join(lines) + "\n")
        return mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_SYSTEM": str(system)})

    def test_a_run_with_a_regenerate_and_a_merge_commit_completes(self) -> None:
        adopter = self.adopter()
        # A stale generated file forces a regenerate commit; a moved base forces a merge commit.
        self.candidate(adopter, {"src/app.txt": "app two\r\nwith a windows line\r\n"})
        adopter.advance_base({"src/other.txt": "other\n"})
        with self.hostile():
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        adopter.show("origin/main", "src/other.txt")
        generated = subprocess.run(
            ["git", "show", "origin/main:gen/generated.txt"], cwd=adopter.lane, capture_output=True, check=True,
        ).stdout
        # The windows line endings the lane committed reach the generated file untouched.
        self.assertEqual(generated, b"app two\r\nwith a windows line\r\nlib one\nother\n")

    def test_the_excludes_file_is_pinned_to_a_value_git_accepts_on_every_system(self) -> None:
        # Windows' null device makes `git status` die with "cannot use nul as an exclude file".
        self.assertIn("core.excludesFile=", queue.PINNED_GIT_CONFIG)
        self.assertNotIn(f"core.excludesFile={os.devnull}", queue.PINNED_GIT_CONFIG)

    def test_a_globally_ignored_file_is_still_an_undeclared_change(self) -> None:
        adopter = self.adopter({"postSync": [{"argv": [PY, "tools/fingerprint.py", "{baseHead}", "stray.txt"], "paths": ["notes/fingerprint.txt"]}]})
        head = self.candidate(adopter)
        with self.hostile():
            document = self.assertStopped(self.run_queue(adopter, "feature"), "undeclared_change")
        self.assertEqual(document["stop"]["paths"], ["stray.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_the_repositorys_own_attributes_still_apply(self) -> None:
        adopter = self.adopter()
        # The repository marks the generated file as text, so the runner's
        # regenerate commit normalises its CRLF lines to LF. Without the
        # attribute the same bytes are committed as written (the first test).
        self.candidate(adopter, {".gitattributes": "gen/generated.txt text\n", "src/app.txt": "app two\r\n"})
        with self.hostile():
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        adopter.show("origin/main", ".gitattributes")
        generated = subprocess.run(
            ["git", "show", "origin/main:gen/generated.txt"], cwd=adopter.lane, capture_output=True, check=True,
        ).stdout
        self.assertEqual(generated, b"app two\nlib one\n")

    def test_a_rename_against_a_base_edit_still_merges(self) -> None:
        adopter = self.adopter()
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-b", "feature", "origin/main", cwd=adopter.lane)
        run("mv", "src/lib.txt", "src/library.txt", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "rename", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        adopter.enqueue("feature", run("rev-parse", "HEAD", cwd=adopter.lane))
        adopter.advance_base({"src/lib.txt": "lib edited on the base\n"})
        with self.hostile():
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(adopter.show("origin/main", "src/library.txt"), "lib edited on the base")

    def test_a_renamed_directory_never_silently_moves_a_reviewed_file(self) -> None:
        adopter = self.adopter()
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-B", "base-work", "origin/main", cwd=adopter.lane)
        Adopter.write(adopter.lane, "lib/a.txt", "".join(f"a line {i}\n" for i in range(30)))
        Adopter.write(adopter.lane, "lib/b.txt", "".join(f"b line {i}\n" for i in range(30)))
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "lib", cwd=adopter.lane)
        run("push", "--quiet", "origin", "base-work:main", cwd=adopter.lane)
        # The candidate adds a file in lib/; the base then renames lib/ to library/.
        run("checkout", "--quiet", "-b", "feature", "base-work", cwd=adopter.lane)
        Adopter.write(adopter.lane, "lib/extra.txt", "extra\n")
        Adopter.write(adopter.lane, "src/app.txt", "app two\n")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "lane", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        head = run("rev-parse", "HEAD", cwd=adopter.lane)
        adopter.enqueue("feature", head)
        run("checkout", "--quiet", "base-work", cwd=adopter.lane)
        run("mv", "lib", "library", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "rename dir", cwd=adopter.lane)
        run("push", "--quiet", "origin", "base-work:main", cwd=adopter.lane)
        with self.hostile():
            document = self.assertStopped(self.run_queue(adopter, "feature"), "source_conflict")
        # Git names the conflict where the rename would have put the file.
        self.assertEqual(document["stop"]["paths"], ["library/extra.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_recorded_resolution_never_resolves_a_conflict_for_the_runner(self) -> None:
        adopter = self.adopter()
        head = adopter.lane_commit("feature", {"src/lib.txt": "lane lib\n"})
        adopter.enqueue("feature", head)
        adopter.advance_base({"src/lib.txt": "base lib\n"})
        # The operator's repository holds a resolution recorded for exactly this conflict.
        operator = adopter.operator
        run("config", "rerere.enabled", "true", cwd=operator)
        run("fetch", "--quiet", "origin", cwd=operator)
        run("checkout", "--quiet", "-B", "record", "origin/feature", cwd=operator)
        run("merge", "--no-edit", "origin/main", cwd=operator, check=False)
        Adopter.write(operator, "src/lib.txt", "resolved by an old recording\n")
        run("add", "src/lib.txt", cwd=operator)
        run("commit", "--quiet", "--no-edit", cwd=operator)
        run("checkout", "--quiet", "main", cwd=operator)
        run("config", "--unset", "rerere.enabled", cwd=operator)
        with self.hostile():
            document = self.assertStopped(self.run_queue(adopter, "feature"), "source_conflict")
        self.assertEqual(document["stop"]["paths"], ["src/lib.txt"])
        self.assertEqual(adopter.tip("feature"), head)

    def test_a_push_and_merge_survive_signature_requirements(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        # A base merge is needed, so the runner merges unsigned base commits under verifySignatures.
        adopter.advance_base({"src/other.txt": "other\n"})
        with self.hostile():
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])


@unittest.skipIf(os.name == "nt", "the stub nodes are shell scripts")
class CheckNodeTests(MergeQueueTestCase):
    """Each check the runner runs records the Node first on the PATH it ran with, after its profile's environment, and
    marks one below the runtime's nodeMinimum without changing the check's own verdict."""

    def stub_node(self, version: str) -> str:
        folder = self.directory / f"node-{version}"
        folder.mkdir()
        (folder / "node").write_text(f"#!/bin/sh\necho v{version}\n")
        (folder / "node").chmod(0o755)
        return str(folder)

    def runtime(self, minimum: str | None) -> Path:
        """A runtime descriptor declaring this nodeMinimum, or none at all."""
        path = self.directory / "runtime" / "runtime.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"nodeMinimum": minimum} if minimum else {"runtimeVersion": "1"}))
        return path

    def run_checks(self, minimum: str | None) -> tuple[dict, dict]:
        """The result's and the queue row's check entries, by id, from one run whose checks put an old Node, a new
        Node or none first on their PATH; one of the old Node's checks fails on its own."""
        old, new = self.stub_node("20.0.0"), self.stub_node("22.6.0")
        empty = self.directory / "no-node"
        empty.mkdir()
        inherited = os.environ.get("PATH", "")
        profiles = {"default": {"environment": {"MQ_PROFILE_HEAD": "{head}"}},
                    "old": {"environment": {"PATH": f"{old}{os.pathsep}{inherited}"}},
                    "new": {"environment": {"PATH": f"{new}{os.pathsep}{inherited}"}},
                    "none": {"environment": {"PATH": str(empty)}}}
        always = [check_entry("old", environmentProfile="old"), check_entry("new", environmentProfile="new"),
                  check_entry("none", environmentProfile="none"),
                  check_entry("old-fails", "--always-fail", environmentProfile="old", prerequisites=["old", "new", "none"])]
        adopter = self.adopter({"profiles": profiles, "alwaysRun": always})
        self.candidate(adopter)
        with mock.patch.object(queue, "RUNTIME_DESCRIPTOR", self.runtime(minimum)):
            results = self.run_queue(adopter, "feature")
        checked = next(result.document() for result in results if result.document()["checks"])
        for document in (result.document() for result in results):
            self.assertEqual(list(Draft202012Validator(schema("merge-queue-result")).iter_errors(document)), [])
        rows = {row["id"]: row for row in adopter.item("feature")["checks"]}
        return {entry["id"]: entry for entry in checked["checks"]}, rows

    def test_each_check_records_the_node_its_profile_puts_first_and_marks_one_below_the_minimum(self) -> None:
        entries, rows = self.run_checks("22.6.0")
        own = shutil.which("node")
        for found in (entries, rows):
            self.assertEqual(found["old"]["node"], "20.0.0", found["old"])
            self.assertIs(found["old"]["nodeBelowMinimum"], True)
            self.assertEqual(found["new"]["node"], "22.6.0")
            self.assertNotIn("nodeBelowMinimum", found["new"])
            self.assertIsNone(found["none"]["node"], found["none"])
            self.assertNotIn("nodeBelowMinimum", found["none"])
            # The mark explains; the verdict is the check's own.
            self.assertEqual(found["old"]["state"], "passed")
            self.assertEqual(found["old-fails"]["state"], "failed")
            self.assertIs(found["old-fails"]["nodeBelowMinimum"], True)
        # The queue's own Node is not what the profile's check recorded.
        if own:
            self.assertNotEqual(subprocess.run([own, "--version"], capture_output=True, text=True).stdout.strip(), "v20.0.0")

    def test_without_a_minimum_no_check_is_marked(self) -> None:
        entries, rows = self.run_checks(None)
        for found in (entries, rows):
            self.assertEqual((found["old"]["node"], found["new"]["node"], found["none"]["node"]), ("20.0.0", "22.6.0", None))
            self.assertEqual([check for check, entry in found.items() if "nodeBelowMinimum" in entry], [])
            self.assertEqual(found["old-fails"]["state"], "failed")

    def test_a_node_is_asked_its_version_in_the_folder_the_check_ran_in(self) -> None:
        """A version manager's shim picks its Node by the folder it runs in: here a pin the candidate adds."""
        shim = self.directory / "shim"
        shim.mkdir()
        (shim / "node").write_text("#!/bin/sh\nif [ -f .node-pin ]; then echo v$(cat .node-pin); else echo v22.6.0; fi\n")
        (shim / "node").chmod(0o755)
        profiles = {"default": {"environment": {"MQ_PROFILE_HEAD": "{head}"}},
                    "shim": {"environment": {"PATH": f"{shim}{os.pathsep}{os.environ.get('PATH', '')}"}}}
        # The check runs in src/, the pin's folder; the checkout's root has none, so asking there would read 22.6.0.
        pinned = check_entry("pinned", environmentProfile="shim", cwd="src")
        pinned["argv"] = [PY, "-c", "pass"]
        adopter = self.adopter({"profiles": profiles, "alwaysRun": [pinned]})
        self.candidate(adopter, {"src/app.txt": "app two\n", "src/.node-pin": "20.1.0\n"})
        with mock.patch.object(queue, "RUNTIME_DESCRIPTOR", self.runtime("22.6.0")):
            self.run_queue(adopter, "feature")
        row = {row["id"]: row for row in adopter.item("feature")["checks"]}["pinned"]
        self.assertEqual((row["node"], row.get("nodeBelowMinimum")), ("20.1.0", True), row)

    def test_a_number_compares_number_by_number(self) -> None:
        self.assertEqual(queue.node_fields("100.0.0", (9, 0, 0)), {"node": "100.0.0"})
        self.assertEqual(queue.node_fields("9.0.0", (9, 0, 0)), {"node": "9.0.0"})
        self.assertEqual(queue.node_fields("8.99.1", (9, 0, 0)), {"node": "8.99.1", "nodeBelowMinimum": True})
        self.assertEqual(queue.node_fields(None, (9, 0, 0)), {"node": None})


class LiveCheckStateTests(MergeQueueTestCase):
    """While checks run, the checking panel and the queue row name them, live, and agree."""

    def snapshot_adopter(self, mode: str, binding_changes: dict) -> Adopter:
        environment = {
            "MQ_REMOTE": str(self.directory / "remote.git"), "MQ_LOG": str(self.directory / "log.txt"),
            "MQ_STATE": str(self.directory / "state"),
        }
        return Adopter(self.directory, {"environment": environment, **binding_changes}, mode)

    def snapshots(self, adopter: Adopter) -> list[dict]:
        path = Path(str(adopter.log) + ".snap")
        return [json.loads(line) for line in path.read_text().splitlines()]

    @staticmethod
    def shape(entries: list[dict]) -> list[dict]:
        """Steps or checks without their times, failures or logs: the states these tests pin."""
        return [{key: entry[key] for key in ("label", "id", "state") if key in entry} for entry in entries]

    @staticmethod
    def as_steps(states: dict[str, str]) -> list[dict]:
        return [{"label": name, "state": state} for name, state in states.items()]

    @staticmethod
    def as_checks(states: dict[str, str]) -> list[dict]:
        return [{"id": name, "state": state} for name, state in states.items()]

    def test_a_fallback_check_reads_running_in_both_views_while_it_runs(self) -> None:
        snapshot_fallback = check_entry("full", "--snapshot")
        adopter = self.snapshot_adopter("fail", {"fallback": [snapshot_fallback], "alwaysRun": []})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(results[1].document()["selection"]["fallbackReasons"], ["provider_failed"])
        [seen] = self.snapshots(adopter)
        self.assertEqual(self.shape(seen["steps"]), self.as_steps({"full": "running"}))
        self.assertEqual(self.shape(seen["queue"]), self.as_checks({"full": "running"}))

    def test_a_lead_write_to_another_item_during_a_check_is_kept(self) -> None:
        lead_writes = check_entry("lead-writes", "--lead-writes")
        # The check reads the state tool's folder from the queue's own environment, which reaches it once listed.
        adopter = self.snapshot_adopter("fail", {"fallback": [lead_writes], "alwaysRun": [check_entry("after")],
                                                 "inherit": ["MQ_SCRIPTS"]})
        self.candidate(adopter)
        adopter.enqueue("other", adopter.tip("main"))
        with mock.patch.dict(os.environ, {"MQ_SCRIPTS": str(SCRIPTS)}):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(adopter.item("other")["title"], "Renamed by the lead")
        self.assertEqual(self.shape(adopter.item("feature")["checks"]), self.as_checks({"after": "passed", "lead-writes": "passed"}))

    def recording(self, subject: str = "feature"):
        """Wrap the state tool: after every runner write, record the panel's steps and the queue row."""
        real = state_tool.patch
        seen: list[tuple] = []

        def wrapper(directory, **kwargs):
            written = real(directory, **kwargs)
            if kwargs.get("writer") == "runner":
                now = written["meta"]["checking"]["now"]
                item = next(element for element in written["queue"] if element["subject"] == subject)
                steps = None if now is None else [(step["label"], step["state"]) for step in now["steps"]]
                seen.append((steps, [(check["id"], check["state"]) for check in item["checks"]], item["stage"]))
            return written

        return mock.patch.object(queue.delivery_state, "patch", wrapper), seen

    def live(self, seen: list[tuple]) -> list[tuple]:
        """The writes made while checks were running, each asserted to show the same states in both views."""
        writes = [
            (steps, checks) for steps, checks, stage in seen
            if stage == "checking" and steps is not None and steps != [("selecting checks", "running")]
        ]
        self.assertTrue(writes, seen)
        for steps, checks in writes:
            self.assertEqual(steps, checks, seen)
        return writes

    def test_both_views_agree_after_every_runner_write(self) -> None:
        adopter = self.snapshot_adopter("trio", {"alwaysRun": []})
        self.candidate(adopter)
        patched, seen = self.recording()
        with patched:
            self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        writes = self.live(seen)
        # Pending, then each check running and then finished, with d skipped, then the history.
        self.assertEqual(len(writes), 9)

    @unittest.skipIf(os.name == "nt", "process groups and ps are POSIX")
    def test_a_timed_out_check_reads_timed_out_in_both_views(self) -> None:
        adopter = self.adopter(mode="slow-child")
        self.candidate(adopter)
        patched, seen = self.recording()
        with patched:
            self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        states = [steps[0] for steps, _ in self.live(seen)]
        self.assertIn(("slow", "running"), states)
        self.assertIn(("slow", "timed_out"), states)
        self.assertEqual(self.shape(adopter.item("feature")["checks"])[0], {"id": "slow", "state": "timed_out"})

    def test_a_retry_rebuilds_from_fresh_state_and_keeps_the_leads_write(self) -> None:
        adopter = self.snapshot_adopter("trio", {"alwaysRun": []})
        self.candidate(adopter)
        adopter.enqueue("other", adopter.tip("main"))
        real = state_tool.patch
        fired: list[int] = []

        def lead_writes_first(directory, **kwargs):
            # The lead writes between the runner's read and its write, so the runner must retry.
            steps = (kwargs.get("assignments") or {}).get("/meta/checking/now/steps")
            if kwargs.get("writer") == "runner" and steps and any(step["state"] == "running" for step in steps) and not fired:
                fired.append(1)
                return real(directory, between_read_and_write=lambda: adopter.lead_set("other", title="Renamed mid-write"), **kwargs)
            return real(directory, **kwargs)

        with mock.patch.object(queue.delivery_state, "patch", lead_writes_first):
            self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertTrue(fired)
        self.assertEqual(adopter.item("other")["title"], "Renamed mid-write")
        self.assertEqual([check["state"] for check in adopter.item("feature")["checks"]], ["passed", "failed", "passed", "skipped"])

    def test_a_stop_mid_check_leaves_no_check_reading_running(self) -> None:
        adopter = self.snapshot_adopter("trio", {"alwaysRun": []})
        self.candidate(adopter)
        real = queue.Runner.run_one

        def crash_on_b(runner, check, checkout, context):
            if check["id"] == "b":
                raise RuntimeError("simulated crash mid-check")
            return real(runner, check, checkout, context)

        with mock.patch.object(queue.Runner, "run_one", crash_on_b):
            self.assertStopped(self.run_queue(adopter, "feature"), "runner_error")
        state = state_tool.read_state(adopter.state)
        self.assertIsNone(state["meta"]["checking"]["now"])
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        self.assertEqual(
            self.shape(adopter.item("feature")["checks"]), self.as_checks({"a": "passed", "b": "pending", "c": "pending", "d": "pending"}),
        )

    def test_steps_advance_in_order_and_a_failure_is_recorded_in_both_views(self) -> None:
        adopter = self.snapshot_adopter("trio", {"alwaysRun": []})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        seen = {snapshot["check"]: snapshot for snapshot in self.snapshots(adopter)}
        expected = {
            "a": {"a": "running", "b": "pending", "c": "pending", "d": "pending"},
            "b": {"a": "passed", "b": "running", "c": "pending", "d": "pending"},
            "c": {"a": "passed", "b": "failed", "c": "running", "d": "pending"},
        }
        self.assertEqual(sorted(seen), ["a", "b", "c"])
        for name, states in expected.items():
            with self.subTest(check=name):
                self.assertEqual(self.shape(seen[name]["steps"]), self.as_steps(states))
                self.assertEqual(self.shape(seen[name]["queue"]), self.as_checks(states))
        # After the run the queue keeps every check's final state; d never ran because b failed.
        final = {"a": "passed", "b": "failed", "c": "passed", "d": "skipped"}
        self.assertEqual(self.shape(adopter.item("feature")["checks"]), self.as_checks(final))

    def test_a_finished_check_never_reads_running_again_and_one_check_runs_at_a_time(self) -> None:
        adopter = self.snapshot_adopter("trio", {"alwaysRun": []})
        self.candidate(adopter)
        patched, seen = self.recording()
        with patched:
            self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        finished: set[str] = set()
        for steps, checks, _ in seen:
            running = [name for name, state in checks if state == "running"]
            self.assertLessEqual(len(running), 1, seen)
            self.assertFalse(finished & set(running), seen)
            finished |= {name for name, state in checks if state not in ("pending", "running")}
        self.assertEqual(finished, {"a", "b", "c", "d"})


class BatchTests(MergeQueueTestCase):
    """Several candidates are checked once as one combined tree, then land in order, each tree-verified."""

    keep_adopters = True

    def trio(self, adopter: Adopter, failing: str | None = None) -> list[str]:
        """Three candidates touching different files; the provider's unit check scans src/app.txt."""
        files = {
            "first": {"src/lib.txt": "lib two\n"},
            "second": {"src/app.txt": "FAIL\n" if failing == "second" else "app two\n"},
            "third": {"src/extra.txt": "FAIL\n" if failing == "third" else "extra\n"},
        }
        if failing == "third":
            # The unit check scans src/app.txt, so the third candidate fails a check of its own.
            files["third"]["tests/test_third.txt"] = "FAIL\n"
        for name, changes in files.items():
            self.candidate(adopter, changes, name=name)
        return list(files)

    def batch(self, adopter: Adopter, *subjects: str, **options: object) -> list:
        return adopter.runner(**options).run_command("batch", list(subjects))

    def landed_trees(self, adopter: Adopter) -> list[str]:
        """The tree of each first-parent commit the base gained, oldest first."""
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        commits = run("rev-list", "--first-parent", "--reverse", "origin/main", cwd=adopter.lane).split()
        return [run("rev-parse", f"{commit}^{{tree}}", cwd=adopter.lane) for commit in commits]

    def check_runs(self, adopter: Adopter, name: str) -> int:
        return sum(1 for line in adopter.log_lines() if line.split()[:2] == ["check", name])

    def outcomes(self, results: list) -> dict[str, str]:
        return {result.document()["candidate"]: result.document()["outcome"] for result in results}

    def test_a_green_batch_runs_its_checks_once_and_lands_every_member_tree_verified(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        before = len(self.landed_trees(adopter))
        results = self.batch(adopter, *subjects)
        self.assertEqual(self.outcomes(results), {name: "merged" for name in subjects})
        self.assertEqual(self.check_runs(adopter, "always"), 1)
        self.assertEqual(self.check_runs(adopter, "unit"), 1)
        for name in subjects:
            self.assertEqual(adopter.item(name)["stage"], "merged")
        # Each landing is a merge whose tree is the tree recorded for that step of the build.
        landed = self.landed_trees(adopter)[before:]
        self.assertEqual(len(landed), 3)
        recorded = [result.document()["syncedHead"] for result in results]
        self.assertEqual(landed, [run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane) for head in recorded])
        final = adopter.tip("main")
        self.assertEqual(adopter.show(final, "src/lib.txt"), "lib two")
        self.assertEqual(adopter.show(final, "src/app.txt"), "app two")
        self.assertEqual(adopter.show(final, "src/extra.txt"), "extra")
        # The regenerated file covers all three members, as the combined tree was checked.
        self.assertEqual(adopter.show(final, "gen/generated.txt"), "app two\nextra\nlib two")
        kinds = [(entry["kind"], entry.get("subject")) for entry in state_tool.read_journal(adopter.state)]
        self.assertEqual([subject for kind, subject in kinds if kind == "candidate.merged"], subjects)

    def test_a_failing_member_is_found_stopped_and_the_others_still_land(self) -> None:
        for search in ("bisect", "serial"):
            with self.subTest(search):
                self.fresh()
                adopter = self.adopter({"batch": {"culpritSearch": search}})
                subjects = self.trio(adopter, failing="second")
                results = self.batch(adopter, *subjects)
                documents = [result.document() for result in results]
                final = {document["candidate"]: document for document in documents}
                self.assertEqual(final["second"]["outcome"], "stopped")
                self.assertEqual(final["second"]["stop"]["reason"], "check_failed")
                self.assertEqual(adopter.item("first")["stage"], "merged")
                self.assertEqual(adopter.item("second")["stage"], "stopped")
                self.assertEqual(adopter.item("third")["stage"], "merged")
                main = adopter.tip("main")
                self.assertEqual(adopter.show(main, "src/app.txt"), "app one")
                self.assertEqual(adopter.show(main, "src/extra.txt"), "extra")
                [culprit] = journaled(adopter, "candidate.stopped", "second")
                # The culprit's stop names the failure its whole batch's run journaled on it.
                self.assertFacts(culprit, "candidate.stopped", {"reason": "check_failed",
                                                                "detail": final["second"]["stop"]["detail"]},
                                 because=journaled(adopter, "check.failed", "second"))

    def test_bisection_checks_fewer_prefixes_than_the_serial_search(self) -> None:
        runs = {}
        for search in ("bisect", "serial"):
            self.fresh()
            adopter = self.adopter({"batch": {"culpritSearch": search}})
            for name, changes in (
                ("one", {"src/one.txt": "one\n"}), ("two", {"src/two.txt": "two\n"}),
                ("three", {"src/three.txt": "three\n"}), ("four", {"src/app.txt": "FAIL\n"}),
            ):
                self.candidate(adopter, changes, name=name)
            self.batch(adopter, "one", "two", "three", "four")
            self.assertEqual(adopter.item("four")["stage"], "stopped")
            runs[search] = self.check_runs(adopter, "unit")
        # The batch, then prefixes: serial checks 1, 2, 3; bisection checks 2, 3.
        self.assertEqual(runs, {"serial": 4, "bisect": 3})

    def test_a_base_push_between_build_and_landing_stops_the_batch(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)

        def push_base(runner, subject) -> None:
            if subject == "second":
                adopter.advance_base({"src/other.txt": "other\n"})

        results = self.batch(adopter, *subjects, seams={"before_batch_landing": push_base})
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["first"]["outcome"], "merged")
        self.assertEqual(documents["second"]["stop"]["reason"], "batch_tree_mismatch")
        self.assertTrue(documents["second"]["stop"]["queueStopped"])
        # The second candidate did not land: the base holds the push on top of the first.
        self.assertEqual(adopter.show(adopter.tip("main"), "src/app.txt"), "app one")
        self.assertIn("may not have been checked on its own", " ".join(documents["second"]["notes"]))
        self.assertEqual(adopter.item("second")["stage"], "queued")
        self.assertEqual(adopter.item("third")["stage"], "queued")

    def test_a_base_push_before_the_first_landing_stops_the_queue_with_nothing_landed(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)

        def push_base(runner, subject) -> None:
            if subject == "first":
                adopter.advance_base({"src/other.txt": "other\n"})

        documents = {result.document()["candidate"]: result.document()
                     for result in self.batch(adopter, *subjects, seams={"before_batch_landing": push_base})}
        self.assertEqual(documents["first"]["stop"]["reason"], "batch_tree_mismatch")
        self.assertTrue(documents["first"]["stop"]["queueStopped"])
        for name in subjects:
            self.assertEqual(adopter.item(name)["stage"], "queued")
            # Nothing landed, so every member's stop leaves it in the queue.
            [stopped] = journaled(adopter, "candidate.stopped", name)
            self.assertIs(stopped["data"]["requeued"], True)
        # A tree that no longer fits names no cause.
        [broken] = journaled(adopter, "base.broken")
        self.assertFacts(broken, "base.broken", {"source": "queue", "reason": "batch_tree_mismatch",
                                                 "detail": documents["first"]["stop"]["detail"]})

    def test_a_conflict_in_derived_paths_is_regenerated_and_one_in_source_drops_the_member(self) -> None:
        adopter = self.adopter()
        # Both carry their own stale gen/generated.txt, so their trees conflict there only.
        self.candidate(adopter, {"src/app.txt": "app two\n", "gen/generated.txt": "app two\nlib one\n"}, name="first")
        self.candidate(adopter, {"src/lib.txt": "lib two\n", "gen/generated.txt": "app one\nlib two\n"}, name="second")
        # This one conflicts with the first in a source file.
        self.candidate(adopter, {"src/app.txt": "app three\n"}, name="third")
        # The conflicting member sits in the middle: the one after it still joins the batch.
        results = self.batch(adopter, "first", "third", "second")
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["third"]["stop"]["reason"], "source_conflict")
        self.assertIn("dropped from the batch", documents["third"]["stop"]["detail"])
        self.assertEqual(adopter.item("third")["stage"], "stopped")
        self.assertEqual(documents["first"]["outcome"], "merged")
        self.assertEqual(documents["second"]["outcome"], "merged")
        self.assertEqual(adopter.show(adopter.tip("main"), "gen/generated.txt"), "app two\nlib two")

    def test_a_derived_conflict_without_a_declared_regenerator_drops_the_member(self) -> None:
        adopter = self.adopter({"regenerable": {"paths": [], "regenerators": []}})
        self.candidate(adopter, {"src/app.txt": "app two\n", "gen/generated.txt": "app two\nlib one\n"}, name="first")
        self.candidate(adopter, {"src/lib.txt": "lib two\n", "gen/generated.txt": "app one\nlib two\n"}, name="second")
        results = self.batch(adopter, "first", "second")
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["second"]["stop"]["reason"], "source_conflict")
        self.assertEqual(documents["first"]["outcome"], "merged")

    def test_the_views_name_the_batch_and_every_member_mirrors_its_checks(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        real = state_tool.patch
        seen: list[dict] = []

        def recording(directory, **kwargs):
            written = real(directory, **kwargs)
            now = written["meta"]["checking"]["now"]
            if now is not None and any(step["state"] == "running" for step in now["steps"]):
                seen.append(copy.deepcopy(written))
            return written

        with mock.patch.object(queue.delivery_state, "patch", recording):
            self.batch(adopter, *subjects)
        live = [state for state in seen if any(step["label"] == "unit" for step in state["meta"]["checking"]["now"]["steps"])]
        self.assertTrue(live)
        for state in live:
            now = state["meta"]["checking"]["now"]
            self.assertIn("first, second, third", now["title"])
            steps = [(step["label"], step["state"]) for step in now["steps"]]
            for item in state["queue"]:
                if item["subject"] in subjects:
                    self.assertEqual(item["stage"], "checking")
                    self.assertEqual([(check["id"], check["state"]) for check in item["checks"]], steps)

    def test_members_landing_after_a_culprit_search_report_the_passing_prefixs_checks(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter, failing="second")
        results = self.batch(adopter, *subjects)
        first = next(result.document() for result in results if result.document()["candidate"] == "first")
        self.assertEqual(first["outcome"], "merged")
        self.assertTrue(first["checks"])
        self.assertEqual({check["state"] for check in first["checks"]}, {"passed"})

    def test_a_broken_base_found_on_the_first_member_reports_every_member(self) -> None:
        adopter = self.adopter()
        # The unit check fails on the base itself, before any member joins.
        adopter.advance_base({"src/app.txt": "FAIL\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="third")
        results = self.batch(adopter, "first", "third")
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(set(documents), {"first", "third"})
        self.assertEqual(documents["first"]["stop"]["reason"], "base_broken")
        self.assertTrue(documents["first"]["stop"]["queueStopped"])
        self.assertEqual(documents["third"]["outcome"], "stopped")
        self.assertIn("base_broken", documents["third"]["stop"]["detail"])
        self.assertEqual(adopter.item("third")["stage"], "queued")
        self.assertEqual(adopter.item("first")["stage"], "stopped")
        # The culprit's re-run on the base is journaled on the culprit, between its failure and the stop.
        rerun = [(entry["kind"], entry["subject"]) for entry in state_tool.read_journal(adopter.state)
                 if entry["kind"] in ("base.rerun.started", "base.rerun.finished", "base.broken")]
        self.assertEqual(rerun, [("base.rerun.started", "first"), ("base.rerun.finished", "first"),
                                 ("base.broken", "first")])
        [finished] = [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "base.rerun.finished"]
        self.assertEqual(finished["data"]["verdict"], "base_broken")
        # The member sent back names the break the first member's stop found.
        [broken] = journaled(adopter, "base.broken")
        [third] = journaled(adopter, "candidate.stopped", "third")
        self.assertFacts(third, "candidate.stopped", {"reason": "base_broken", "detail": documents["third"]["stop"]["detail"],
                                                      "requeued": True}, because=[broken])
        self.assertEqual(broken["because"], [finished["id"]])

    def test_members_a_failed_batch_requeues_are_journalled_so_the_stats_end_their_check(self) -> None:
        adopter = self.adopter()
        # A broken base stops the first member and sends the other two back to queued.
        adopter.advance_base({"src/app.txt": "FAIL\n"})
        for name, changes in (("first", {"src/lib.txt": "lib two\n"}), ("third", {"src/extra.txt": "extra\n"}),
                              ("fourth", {"src/more.txt": "more\n"})):
            self.candidate(adopter, changes, name=name)
            state_tool.append_journal(adopter.state, kind="candidate.handed", subject=name, data={
                "head": adopter.item(name)["head"], "changeRequest": f"https://forge.test/{name}", "rounds": 2, "checks": []})
        self.batch(adopter, "first", "third", "fourth")
        stats = state_tool.delivery_stats(state_tool.read_state(adopter.state), state_tool.read_journal(adopter.state))
        for name in ("third", "fourth"):
            with self.subTest(name):
                self.assertEqual(adopter.item(name)["stage"], "queued")
                self.assertEqual(stats[name]["outcome"], "stopped", stats[name])
                self.assertIsNotNone(stats[name]["endedAt"])
                requeued = journaled(adopter, "candidate.stopped", name)
                self.assertEqual(requeued[-1]["data"]["reason"], "base_broken")
                self.assertIs(requeued[-1]["data"]["requeued"], True)

    def test_a_stacked_pair_lands_through_a_squash_merging_forge(self) -> None:
        adopter = self.environment_adopter({"MQ_MERGE": "squash"})
        lower = adopter.lane_commit("lower", {"src/lib.txt": "lib two\n"})
        adopter.enqueue("lower", lower)
        # The upper candidate is built on the lower one's branch, so it carries the lower one's commit.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        upper = adopter.lane_commit("upper", {"src/extra.txt": "extra\n"}, start="origin/lower")
        adopter.enqueue("upper", upper)
        results = self.batch(adopter, "lower", "upper")
        self.assertEqual(self.outcomes(results), {"lower": "merged", "upper": "merged"})
        main = adopter.tip("main")
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        # Squash merges: each landing is one commit on the base, with exactly the recorded tree.
        self.assertEqual(run("rev-list", "--count", f"{results[0].document()['mergedHead']}..{main}", cwd=adopter.lane), "1")
        self.assertEqual(adopter.show(main, "src/lib.txt"), "lib two")
        self.assertEqual(adopter.show(main, "src/extra.txt"), "extra")
        # Each member records the commit it landed as; neither synced head is on the base, so only that places them.
        landed = {name: adopter.item(name)["landedSha"] for name in ("lower", "upper")}
        lower_merged = next(r.document()["mergedHead"] for r in results if r.document()["candidate"] == "lower")
        self.assertEqual(landed, {"lower": lower_merged, "upper": main})
        self.assertNotEqual(landed["lower"], landed["upper"])
        for name in ("lower", "upper"):
            synced = adopter.item(name)["syncedHead"]
            self.assertNotEqual(run("merge-base", synced, main, cwd=adopter.lane), synced)

    def test_placeholders_a_sync_or_check_provides_have_values_in_a_batch(self) -> None:
        # The same binding works under run: prepare names the branch, a check names the head it checks.
        prepare = [[PY, "-c", "import sys; sys.exit(0 if sys.argv[1] and sys.argv[2] else 1)", "{branch}", "{head}"]]
        named = check_entry("named", "--named", "{branch}", "{head}", "{expectedHead}")
        named["argv"] = [PY, "-c", "import sys; sys.exit(0 if all(sys.argv[1:]) else 1)", "{branch}", "{head}", "{expectedHead}"]
        adopter = self.adopter({"prepare": prepare, "alwaysRun": [named]})
        subjects = self.trio(adopter)
        results = self.batch(adopter, *subjects)
        self.assertEqual(self.outcomes(results), {name: "merged" for name in subjects},
                         [result.document()["stop"] for result in results])

    def test_a_partial_landing_stops_the_queue(self) -> None:
        # The forge refuses the second merge, after the first landed an intermediate tree.
        adopter = self.adopter()
        subjects = self.trio(adopter)

        def refuse_second(runner, subject) -> None:
            if subject == "second":
                os.environ["MQ_MERGE"] = "refuse"

        self.addCleanup(os.environ.pop, "MQ_MERGE", None)
        results = self.batch(adopter, *subjects, seams={"before_batch_landing": refuse_second})
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["first"]["outcome"], "merged")
        self.assertEqual(documents["second"]["stop"]["reason"], "merge_refused")
        self.assertTrue(documents["second"]["stop"]["queueStopped"])
        self.assertTrue(documents["third"]["stop"]["queueStopped"])
        self.assertEqual(adopter.item("third")["stage"], "queued")
        # Each member's start and finish list the whole batch; the second stays stopped, the third goes back in the
        # queue, and the break says how far the batch landed.
        for name in subjects:
            [started] = journaled(adopter, "check.started", name)
            [finished] = journaled(adopter, "check.finished", name)
            self.assertFacts(started, "check.started", {"batch": subjects})
            self.assertFacts(finished, "check.finished", {"batch": subjects}, because=[started])
        [second] = journaled(adopter, "candidate.stopped", "second")
        [third] = journaled(adopter, "candidate.stopped", "third")
        [broken] = journaled(adopter, "base.broken")
        self.assertFacts(second, "candidate.stopped", {"reason": "merge_refused", "detail": documents["second"]["stop"]["detail"]})
        self.assertFacts(third, "candidate.stopped", {"reason": "merge_refused", "detail": documents["third"]["stop"]["detail"],
                                                      "requeued": True})
        self.assertFacts(broken, "base.broken", {"source": "queue", "reason": "merge_refused",
                                                 "detail": "main holds the batch's tree up to first", "after": "first"})

    def test_a_runner_error_after_a_partial_landing_stops_the_queue(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        real = queue.Runner.merge

        def failing_second(runner, subject, result, **options):
            if subject == "second":
                raise RuntimeError("the state write kept failing")
            return real(runner, subject, result, **options)

        with mock.patch.object(queue.Runner, "merge", failing_second):
            documents = self.batch_documents(adopter, *subjects)
        self.assertEqual(documents["first"]["outcome"], "merged")
        for name in ("second", "third"):
            self.assertEqual(documents[name]["stop"]["reason"], "runner_error")
            self.assertTrue(documents[name]["stop"]["queueStopped"], documents[name]["stop"])
        self.assertIn("holds the tree the batch built up to first", " ".join(documents["second"]["notes"]))

    def test_members_resolve_from_the_base_not_the_tree_built_so_far(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        real = queue.Runner.resolve
        seen: list[tuple[str, str]] = []

        def recording(runner, subject, context, cwd):
            seen.append((runner.tree("HEAD", cwd=cwd), context.element("{baseHead}")))
            return real(runner, subject, context, cwd)

        base_head = adopter.tip("main")
        with mock.patch.object(queue.Runner, "resolve", recording):
            self.batch(adopter, *subjects)
        base_tree = run("rev-parse", f"{base_head}^{{tree}}", cwd=adopter.operator)
        build = seen[:3]
        self.assertEqual(build, [(base_tree, base_head)] * 3)

    @staticmethod
    def runner_set(adopter: Adopter, subject: str, **fields: object) -> None:
        """Write fields only the runner owns, as an earlier run would have."""
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"],
                         selector=f"queue[subject={subject}]", assignments={f"/{key}": value for key, value in fields.items()})

    def batch_documents(self, adopter: Adopter, *subjects: str, **options: object) -> dict[str, dict]:
        return {result.document()["candidate"]: result.document() for result in self.batch(adopter, *subjects, **options)}

    def test_a_member_that_moved_after_review_drops_out(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        # The second lane pushes again after its head was recorded.
        adopter.lane_commit("second", {"src/app.txt": "app unreviewed\n"})
        documents = self.batch_documents(adopter, *subjects)
        self.assertEqual(documents["second"]["stop"]["reason"], "candidate_moved")
        self.assertEqual(documents["first"]["outcome"], "merged")
        self.assertEqual(documents["third"]["outcome"], "merged")
        self.assertEqual(adopter.show(adopter.tip("main"), "src/app.txt"), "app one")

    def test_a_branch_that_moves_after_resolving_drops_out(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        real = queue.Runner.fetch

        def moved(runner, branch, private):
            fetched = real(runner, branch, private)
            return "f" * 40 if branch == "second" and private == "candidate" else fetched

        with mock.patch.object(queue.Runner, "fetch", moved):
            documents = self.batch_documents(adopter, *subjects)
        self.assertEqual(documents["second"]["stop"]["reason"], "candidate_moved")
        self.assertEqual(documents["third"]["outcome"], "merged")

    def test_an_unreviewed_change_drops_the_member_and_leaves_nothing_of_it_behind(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        # The second's recorded synced head carries a change its reviewed head does not.
        sneaked = adopter.lane_commit("second", {"src/sneaked.txt": "not reviewed\n"})
        self.runner_set(adopter, "second", syncedHead=sneaked)
        documents = self.batch_documents(adopter, *subjects)
        self.assertEqual(documents["second"]["stop"]["reason"], "unreviewed_change")
        self.assertEqual(documents["third"]["outcome"], "merged")
        # The dropped member's merge was undone before the next member joined.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertFalse(run("ls-tree", "--name-only", "origin/main", "src/sneaked.txt", cwd=adopter.lane))
        self.assertEqual(adopter.show(adopter.tip("main"), "src/app.txt"), "app one")

    def test_an_already_merged_member_drops_out(self) -> None:
        adopter = self.adopter()
        subjects = self.trio(adopter)
        self.runner_set(adopter, "second", stage="merged")
        documents = self.batch_documents(adopter, *subjects)
        self.assertEqual(documents["second"]["stop"]["reason"], "already_merged")
        self.assertEqual(documents["first"]["outcome"], "merged")
        self.assertEqual(documents["third"]["outcome"], "merged")

    def test_a_member_is_never_left_mergeable_on_its_own_tree(self) -> None:
        # A run killed after a member's synced head is pushed must not leave it checked: that tree was never checked alone.
        adopter = self.adopter()
        subjects = self.trio(adopter)
        seen: list[str] = []
        real = queue.Runner.merge

        def stage_at_merge(runner, subject, result, **options):
            seen.append(runner.item(subject)["stage"])
            return real(runner, subject, result, **options)

        with mock.patch.object(queue.Runner, "merge", stage_at_merge):
            self.batch(adopter, *subjects)
        self.assertEqual(seen, ["checking"] * 3)

    def test_a_failing_batch_names_the_culprits_tests_and_log_and_its_probes_stay_out_of_the_history(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("suite", "--fail-with", "test_app")],
                                "checkOutput": FAILURE_OUTPUT})
        subjects = self.trio(adopter)
        documents = self.batch_documents(adopter, *subjects)
        detail = documents["second"]["stop"]["detail"]
        self.assertEqual(documents["second"]["stop"]["reason"], "check_failed")
        self.assertIn("culprit", detail)
        self.assertIn("failing test_app", detail)
        self.assertIn("log logs/", detail)
        stopped = journaled(adopter, "candidate.stopped", "second")
        failed = journaled(adopter, "check.failed", "second")
        self.assertEqual([entry["data"]["failing"] for entry in failed], [["test_app"]])
        self.assertEqual(stopped[-1]["because"], [entry["id"] for entry in failed])
        # The batch's run and the third's own run count; the prefixes checked to find the culprit do not.
        self.assertEqual(len(state_tool.read_state(adopter.state)["meta"]["checkHistory"]["runs"]), 2)

    def test_a_batch_needs_two_candidates(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, name="only")
        results = self.batch(adopter, "only")
        self.assertEqual(results[-1].document()["stop"]["reason"], "binding_invalid")
        self.assertEqual(results[-1].document()["outcome"], "refused")


class ParallelCheckTests(MergeQueueTestCase):
    """Checks marked parallelSafe run together, up to the binding's limit; the others run alone."""

    def timed(self, cid: str, parallel: bool) -> dict:
        argv = [PY, "-c", (
            "import json, os, sys, time; start = time.time(); time.sleep(1.5); "
            "open(os.environ['MQ_LOG'] + '.times', 'a').write(json.dumps([sys.argv[1], start, time.time()]) + '\\n')"
        ), cid]
        entry = {"id": cid, "argv": argv, "cwd": ".", "reasons": [cid], "prerequisites": []}
        if parallel:
            entry["parallelSafe"] = True
        return entry

    def spans(self, adopter: Adopter) -> dict[str, tuple[float, float]]:
        lines = Path(str(adopter.log) + ".times").read_text().splitlines()
        return {name: (start, end) for name, start, end in map(json.loads, lines)}

    @staticmethod
    def overlap(first: tuple[float, float], second: tuple[float, float]) -> bool:
        return first[0] < second[1] and second[0] < first[1]

    def test_parallel_safe_checks_overlap_and_the_others_run_alone(self) -> None:
        checks = [self.timed("p1", True), self.timed("p2", True), self.timed("solo", False)]
        adopter = self.adopter({"alwaysRun": checks, "parallelChecks": 2})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        spans = self.spans(adopter)
        self.assertTrue(self.overlap(spans["p1"], spans["p2"]), spans)
        self.assertFalse(self.overlap(spans["solo"], spans["p1"]), spans)
        self.assertFalse(self.overlap(spans["solo"], spans["p2"]), spans)

    def test_a_check_not_marked_parallel_safe_waits_even_with_room_under_the_limit(self) -> None:
        checks = [self.timed("p1", True), self.timed("solo", False)]
        adopter = self.adopter({"alwaysRun": checks, "parallelChecks": 3})
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        spans = self.spans(adopter)
        self.assertFalse(self.overlap(spans["solo"], spans["p1"]), spans)

    def test_at_the_default_limit_checks_run_on_the_runners_own_thread(self) -> None:
        # So an interrupt reaches the check at once, as before parallel checks existed.
        import threading
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.run_one
        threads: list[bool] = []

        def recording(runner, check, checkout, context):
            threads.append(threading.current_thread() is threading.main_thread())
            return real(runner, check, checkout, context)

        with mock.patch.object(queue.Runner, "run_one", recording):
            self.run_queue(adopter, "feature")
        self.assertTrue(threads)
        self.assertTrue(all(threads), threads)

    def test_no_more_than_the_limit_run_at_once(self) -> None:
        checks = [self.timed(name, True) for name in ("p1", "p2", "p3")]
        adopter = self.adopter({"alwaysRun": checks, "parallelChecks": 2})
        self.candidate(adopter)
        real = queue.Runner.write_progress
        running: list[int] = []

        def counting(runner, subjects, states):
            running.append(sum(1 for record in states if record["state"] == "running"))
            return real(runner, subjects, states)

        with mock.patch.object(queue.Runner, "write_progress", counting):
            self.run_queue(adopter, "feature")
        spans = self.spans(adopter)
        self.assertFalse(self.overlap(spans["p1"], spans["p3"]) and self.overlap(spans["p2"], spans["p3"])
                         and self.overlap(spans["p1"], spans["p2"]), spans)
        # The live view never shows more checks running than may run.
        self.assertEqual(max(running), 2, running)

    def test_the_limit_defaults_to_one(self) -> None:
        checks = [self.timed("p1", True), self.timed("p2", True)]
        adopter = self.adopter({"alwaysRun": checks})
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        spans = self.spans(adopter)
        self.assertFalse(self.overlap(spans["p1"], spans["p2"]), spans)

    def test_prerequisites_still_order_parallel_checks(self) -> None:
        later = {**self.timed("later", True), "prerequisites": ["first"]}
        adopter = self.adopter({"alwaysRun": [self.timed("first", True), later], "parallelChecks": 2})
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        spans = self.spans(adopter)
        self.assertLessEqual(spans["first"][1], spans["later"][0])


FAILURE_OUTPUT = {"failurePattern": r"^FAIL: (?P<id>\S+)(?: (?P<message>.*))?$"}


class CheckVisibilityTests(MergeQueueTestCase):
    """Timing against history, failure detail with a log, and retries of declared flakes."""

    keep_adopters = True

    def visible_adopter(self, checks: list[dict], **more: object) -> Adopter:
        return self.adopter({"alwaysRun": checks, "checkOutput": FAILURE_OUTPUT, **more})

    def seed_history(self, adopter: Adopter, history: dict) -> None:
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"],
                         assignments={"/meta/checkHistory": history})

    def recorded_steps(self) -> tuple:
        real = state_tool.patch
        seen: list[list[dict]] = []

        def recording(directory, **kwargs):
            written = real(directory, **kwargs)
            now = written["meta"]["checking"]["now"]
            if kwargs.get("writer") == "runner" and now is not None:
                seen.append(copy.deepcopy(now["steps"]))
            return written

        return mock.patch.object(queue.delivery_state, "patch", recording), seen

    def check_entry_of(self, results: list, name: str) -> dict:
        for result in results:
            for entry in result.document()["checks"]:
                if entry["id"] == name:
                    found = entry
        return found

    def journal(self, adopter: Adopter, kind: str) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == kind]

    def causes(self, adopter: Adopter, entry: dict) -> list[str]:
        """The kinds reached by following each entry's first cause back from this one."""
        by_id = {item["id"]: item for item in state_tool.read_journal(adopter.state)}
        kinds = [entry["kind"]]
        while entry.get("because"):
            entry = by_id[entry["because"][0]]
            kinds.append(entry["kind"])
        return kinds

    def test_steps_carry_their_times_and_the_history_median_as_expected(self) -> None:
        adopter = self.visible_adopter([check_entry("always")])
        # Only the last five passing runs count: their median is 40 seconds.
        self.seed_history(adopter, {"checks": {"always": {"seconds": [10, 20, 30, 40, 50, 60], "flakes": 0}}, "runs": []})
        self.candidate(adopter)
        patched, seen = self.recorded_steps()
        with patched:
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        running = [step for steps in seen for step in steps if step["label"] == "always" and step["state"] == "running"]
        finished = [step for steps in seen for step in steps if step["label"] == "always" and step["state"] == "passed"]
        self.assertTrue(running and finished)
        self.assertEqual(running[0]["expectedSeconds"], 40)
        self.assertIn("startedAt", running[0])
        self.assertNotIn("finishedAt", running[0])
        self.assertEqual(finished[-1]["startedAt"], running[0]["startedAt"])
        self.assertIn("finishedAt", finished[-1])
        # A check with no history has no estimate rather than a guess.
        unit = [step for steps in seen for step in steps if step["label"] == "unit"]
        self.assertTrue(unit)
        self.assertNotIn("expectedSeconds", unit[0])

    def test_a_providers_titles_reach_the_record_and_untitled_checks_keep_their_ids(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always", title="Always-on smoke")]}, mode="titled")
        self.candidate(adopter)
        patched, seen = self.recorded_steps()
        with patched:
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        rows = {check["id"]: check for check in adopter.item("feature")["checks"]}
        self.assertEqual(rows["unit"]["title"], "Unit tests (webapp) <b>&")
        self.assertEqual(rows["always"]["title"], "Always-on smoke")
        self.assertNotIn("title", rows["plain"])
        # The checking panel carries the same titles from the first write that names the checks.
        self.assertTrue(seen)
        named = next(steps for steps in seen if any(step["label"] == "unit" for step in steps))
        first = {step["label"]: step for step in named}
        self.assertEqual(first["unit"]["title"], "Unit tests (webapp) <b>&")
        self.assertEqual(first["always"]["title"], "Always-on smoke")
        self.assertNotIn("title", first["plain"])
        every = [step for steps in seen for step in steps if step["label"] == "unit"]
        self.assertTrue(all(step["title"] == "Unit tests (webapp) <b>&" for step in every))
        # The id stays the check's name everywhere else.
        [selection] = [result.document()["selection"] for result in results if result.document().get("selection")]
        self.assertIn("unit", selection["checks"])

    def test_a_long_title_is_cut_to_the_records_limit(self) -> None:
        adopter = self.adopter(mode="long-title")
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        title = next(check for check in adopter.item("feature")["checks"] if check["id"] == "unit")["title"]
        self.assertEqual(len(title), 200)
        self.assertTrue(title.startswith("Behaviour scenario: xxx"))
        self.assertTrue(title.endswith("…"))

    def test_a_title_of_exactly_the_records_limit_is_kept_whole(self) -> None:
        adopter = self.adopter(mode="exact-title")
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        title = next(check for check in adopter.item("feature")["checks"] if check["id"] == "unit")["title"]
        self.assertEqual(title, "T" * 200)

    def test_a_titles_change_leaves_a_checks_definition_as_it_was(self) -> None:
        binding = {"checkTimeoutSeconds": 20, "profiles": {}, "environment": {}, "prepare": [], "hooks": "bypass"}
        plain = check_entry("unit", "src/app.txt")
        definitions = {queue.check_definition({**plain, **more}, binding)
                       for more in ({}, {"title": "Unit tests"}, {"title": "Unit tests, renamed"})}
        self.assertEqual(len(definitions), 1)
        self.assertNotEqual(queue.check_definition({**plain, "argv": [PY, "tools/check.py", "other"]}, binding),
                            definitions.pop())

    def test_a_batchs_first_write_names_its_checks_by_title(self) -> None:
        adopter = self.adopter(mode="titled")
        for name, changes in (("first", {"src/lib.txt": "lib two\n"}), ("second", {"src/extra.txt": "extra\n"})):
            self.candidate(adopter, changes, name=name)
        patched, seen = self.recorded_steps()
        with patched:
            adopter.runner().run_command("batch", ["first", "second"])
        named = next(steps for steps in seen if any(step["label"] == "unit" for step in steps))
        self.assertEqual({step["label"]: step.get("title") for step in named}["unit"], "Unit tests (webapp) <b>&")
        self.assertTrue(all(step["state"] == "pending" for step in named))

    def test_a_binding_check_with_an_empty_title_is_refused(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always", title="")]})
        self.candidate(adopter)
        last = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(last["outcome"], "refused", last)
        self.assertIn("title", last["stop"]["detail"])

    def test_an_empty_title_makes_the_providers_answer_malformed(self) -> None:
        adopter = self.adopter(mode="empty-title")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        [selection] = [result.document()["selection"] for result in results if result.document().get("selection")]
        [provider] = [record for record in selection["providers"] if record["source"] == "base"]
        self.assertEqual(provider["outcome"], "malformed")
        self.assertIn("title", provider["detail"])

    def test_a_passing_run_adds_to_the_history_and_keeps_the_last_five(self) -> None:
        adopter = self.visible_adopter([check_entry("always")])
        self.seed_history(adopter, {"checks": {"always": {"seconds": [1, 2, 3, 4, 5], "flakes": 2}},
                                    "runs": [900, 800, 700, 600, 500]})
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]
        self.assertEqual(history["checks"]["always"]["seconds"][:4], [2, 3, 4, 5])
        self.assertEqual(len(history["checks"]["always"]["seconds"]), 5)
        self.assertEqual(history["checks"]["always"]["flakes"], 2)
        self.assertIn("unit", history["checks"])
        # The oldest run drops out and this one, a few seconds long, joins.
        self.assertEqual(history["runs"][:4], [800, 700, 600, 500])
        self.assertLess(history["runs"][4], 500)

    def test_a_failed_check_records_its_failing_tests_and_log_everywhere(self) -> None:
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", "test_alpha", "test_beta"),
                                        check_entry("other", "--fail-with", "test_gamma")])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "check_failed")
        entry = self.check_entry_of(results, "suite")
        self.assertEqual(entry["exitCode"], 1)
        self.assertEqual(entry["failures"], [{"id": "test_alpha", "message": "boom"}, {"id": "test_beta", "message": "boom"}])
        log = adopter.state / entry["log"]
        self.assertIn("some other output", log.read_text(encoding="utf-8"))
        self.assertIn("test_alpha", document["stop"]["detail"])
        self.assertIn(entry["log"], document["stop"]["detail"])
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual(row["failures"], ["test_alpha", "test_beta"])
        self.assertEqual(row["log"], entry["log"])
        [started] = self.journal(adopter, "check.started")
        failed = self.journal(adopter, "check.failed")
        [stopped] = self.journal(adopter, "candidate.stopped")
        self.assertFacts(started, "check.started", {})
        # The stop names every failure, in order, and each failure the run it belongs to.
        self.assertEqual([entry["data"]["check"] for entry in failed], ["suite", "other"])
        self.assertTrue(all(entry["because"] == [started["id"]] for entry in failed), failed)
        self.assertFacts(stopped, "candidate.stopped", {"reason": "check_failed", "detail": document["stop"]["detail"]},
                         because=failed)
        self.assertEqual(self.causes(adopter, stopped)[-1], "check.started")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def test_a_failing_check_journals_its_failing_tests_and_log_before_the_stop(self) -> None:
        # One more failing test than a stop names: the rest is counted.
        names = [f"test_{number:02d}" for number in range(queue.STOP_FAILURES + 1)]
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", *names)])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        entry = self.check_entry_of(results, "suite")
        [failed] = self.journal(adopter, "check.failed")
        [started] = self.journal(adopter, "check.started")
        self.assertEqual(failed["subject"], "feature")
        self.assertFacts(failed, "check.failed", {"check": "suite", "timedOut": False, "failing": names[:-1],
                                                  "more": 1, "log": entry["log"]}, because=[started])
        [stopped] = self.journal(adopter, "candidate.stopped")
        self.assertLess(failed["id"], stopped["id"])

    def test_a_timed_out_check_says_so_in_its_entry(self) -> None:
        adopter = self.adopter(mode="slow-child")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        [failed] = self.journal(adopter, "check.failed")
        [started] = self.journal(adopter, "check.started")
        entry = self.check_entry_of(results, "slow")
        # The limit that stopped it, and how long it ran to its stop, on its entry, its row and its words.
        self.assertFacts(failed, "check.failed", {"check": "slow", "timedOut": True, "failing": [], "more": 0,
                                                  "log": entry["log"], "limitSeconds": 2, "seconds": entry["seconds"]},
                         because=[started])
        self.assertGreaterEqual(entry["seconds"], 2)
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "slow")
        self.assertEqual((row["state"], row["limitSeconds"]), ("timed_out", 2))
        self.assertNotIn("slowestSeconds", row)
        self.assertEqual(state_tool.journal_words.words(failed)["head"], "slow ran out of time at its 2s limit")
        self.assertEqual(state_tool.state_errors(state_tool.read_state(adopter.state)), [])

    STOP_REPORT = {"path": "reports/suite.json", "format": "check-failures/1"}

    def test_a_timed_out_check_keeps_the_report_it_wrote_before_or_as_it_stopped(self) -> None:
        check = check_entry("suite", "--stop-report", "reports/suite.json", "src/app.txt", report=self.STOP_REPORT,
                            timeoutSeconds=1)
        for how, read in (("write", True), ("term", True), ("none", False)):
            with self.subTest(how=how):
                adopter = self.visible_adopter([check])
                adopter.advance_base({".gitignore": "reports/\n"})
                self.candidate(adopter, {"src/app.txt": "app two\n", "notes/stop.txt": how + "\n"})
                results = self.run_queue(adopter, "feature")
                self.assertStopped(results, "check_failed")
                row = next(row for row in adopter.item("feature")["checks"] if row["id"] == "suite")
                [failed] = self.journal(adopter, "check.failed")
                self.assertEqual((row["state"], row["limitSeconds"]), ("timed_out", 1))
                self.assertEqual((failed["data"]["timedOut"], failed["data"]["limitSeconds"]), (True, 1))
                if read:
                    # Written before the limit, or in the grace SIGTERM gave it: read, on the row and the failure.
                    self.assertEqual([failure["id"] for failure in row["found"]["failures"]], ["suite.test_slow"])
                    self.assertEqual(failed["data"]["found"], row["found"])
                    self.assertNotIn("unread", row["found"])
                else:
                    self.assertIn("unread", row["found"])
                    self.assertEqual(failed["data"]["found"], row["found"])
                    self.assertTrue(state_tool.journal_words.words(failed)["head"].startswith(
                        "suite ran out of time at its 1s limit; its report could not be read: "))

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_check_past_its_limit_is_asked_to_stop_then_killed_and_nothing_in_its_group_outlives_it(self) -> None:
        folder = self.directory
        orphan, report = folder / "orphan.pid", folder / "report.json"
        ignoring = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        # A child that ignores SIGTERM, out of the pipes, under a leader that obeys it.
        child = (f"import os, pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                 f"pathlib.Path({str(orphan)!r}).write_text(str(os.getpid())); time.sleep(60)")
        # A child holding the pipes that writes its report a second after SIGTERM, under a leader that obeys it.
        reporting = (f"import os, pathlib, signal, time\n"
                     f"def stop(*_):\n    time.sleep(1)\n    pathlib.Path({str(report)!r}).write_text('{{}}')\n    os._exit(1)\n"
                     f"signal.signal(signal.SIGTERM, stop)\ntime.sleep(60)")
        loud = ("import os, signal, sys, time\n"
                "def stop(*_):\n    sys.stdout.write('x' * 1000000)\n    sys.stdout.flush()\n    os._exit(1)\n"
                "signal.signal(signal.SIGTERM, stop)\ntime.sleep(60)")
        argvs = {"ignoring": [PY, "-c", ignoring],
                 "orphan": ["sh", "-c", f"{shlex.quote(PY)} -c {shlex.quote(child)} >/dev/null 2>&1 & wait"],
                 "reporting": ["sh", "-c", f"{shlex.quote(PY)} -c {shlex.quote(reporting)} & wait"],
                 "loud": [PY, "-c", loud]}
        grace, limit = 2, 1
        with mock.patch.object(queue, "STOP_GRACE_SECONDS", grace), \
                concurrent.futures.ThreadPoolExecutor(max_workers=len(argvs)) as pool:
            running = {name: pool.submit(queue.run_process, argv, cwd=folder, env=dict(os.environ), timeout=limit,
                                         measure=name == "loud") for name, argv in argvs.items()}
            done = {name: future.result(timeout=60) for name, future in running.items()}
        self.assertTrue(all(completed.timed_out and completed.returncode is None for completed in done.values()), done)
        # One that ignores SIGTERM is killed once the grace is spent, and not before.
        self.assertGreaterEqual(done["ignoring"].seconds, limit + grace - 0.2)
        self.assertLess(done["ignoring"].seconds, limit + grace + queue.DRAIN_SECONDS)
        # Its leader gone, the child that ignored SIGTERM is killed with the group.
        pid = int(orphan.read_text())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertLess(done["orphan"].seconds, limit + grace)
        # A runner its wrapper started still holds the pipes, so it has the grace to write its report.
        self.assertTrue(report.exists())
        self.assertLess(done["reporting"].seconds, limit + grace)
        # One that prints as it stops never blocks on a full pipe.
        self.assertEqual(len(done["loud"].stdout), 1000000)
        self.assertLess(done["loud"].seconds, limit + grace)

    # A diff check that fails at once on a tree carrying notes/added.txt, and elsewhere takes four seconds and passes.
    SLOW_SCOPED = """
import pathlib, sys, time
if pathlib.Path("notes/added.txt").exists():
    print("FAIL: test_added boom")
    sys.exit(1)
time.sleep(4)
"""

    def test_a_diff_checks_limit_follows_its_scope_on_the_candidate_and_on_the_base(self) -> None:
        # A 1s limit and 2s more for each path in its scope. Notes are read by no regenerator, so a scope holds only
        # what the candidate changes.
        check = {"id": "slow", "argv": [PY, "tools/slow_scoped.py", "{scopeFile}"], "cwd": ".", "reasons": ["slow"],
                 "prerequisites": [], "scope": "diff", "timeoutSeconds": 1, "timeoutPerPath": 2}
        adopter = self.visible_adopter([check], postSync=[])
        adopter.advance_base({"tools/slow_scoped.py": self.SLOW_SCOPED.lstrip(), "notes/one.txt": "one\n",
                              "notes/two.txt": "two\n"})
        rows: list[tuple] = []
        real = queue.Runner.record_rerun

        def recording(runner, subject, *args, **kwargs):
            real(runner, subject, *args, **kwargs)
            # The row as the base re-run left it, before the stop queues the candidate again.
            row = next(row for row in adopter.item(subject)["checks"] if row["id"] == "slow")
            rows.append((subject, row["state"], row["limitSeconds"], row["baseRerun"]["limitSeconds"]))
            self.assertEqual(state_tool.state_errors(state_tool.read_state(adopter.state)), [])

        # On the candidate its two paths give it 5 seconds, and it fails at once; on the base its one path gives it 3,
        # which its four seconds there don't fit: the base re-run counts the base's own scope.
        self.candidate(adopter, {"notes/one.txt": "one two\n", "notes/added.txt": "added\n"})
        with mock.patch.object(queue.Runner, "record_rerun", recording):
            self.assertStopped(self.run_queue(adopter, "feature"), "base_rerun_stopped")
        self.assertEqual(rows, [("feature", "failed", 5, 3)])
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        self.assertIn("timed out", stopped["data"]["why"])
        # run-checks takes its limit from the scope it writes, what the head changes since it forked: one path gives
        # 3 seconds, which the four don't fit, and two give 5, which they do.
        narrow = adopter.lane_commit("narrow-lane", {"notes/one.txt": "one three\n"})
        wide = adopter.lane_commit("wide-lane", {"notes/one.txt": "one three\n", "notes/two.txt": "two three\n"})
        ledger = queue.machine.Ledger()
        identity = queue.machine.repository_identity(adopter.lane)
        for seconds in (1.5, 4.6):
            ledger.record_cost(identity, "check", "slow", queue.machine.Measured(0, seconds, None, "passed"))
        said = {}
        for name, head in (("narrow", narrow), ("wide", wide)):
            done = subprocess.run([PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.lane), "--remote",
                                   "origin", "--base", "main", "run-checks", "--head", head, "--checks", "slow"],
                                  capture_output=True, text=True, check=False)
            [said[name]] = json.loads(done.stdout)
            said[name]["stderr"] = done.stderr
        self.assertEqual({key: said["narrow"][key] for key in ("result", "timedOut", "limitSeconds")},
                         {"result": "failed", "timedOut": True, "limitSeconds": 3})
        self.assertIn("merge-queue: stopped at its 3s limit", Path(said["narrow"]["log"]).read_text())
        self.assertEqual(said["wide"]["result"], "passed")
        self.assertNotIn("timedOut", said["wide"])
        # Its slowest passed run, 4.6s, is 92% of the wide head's 5s limit: said before the run, with the scope.
        self.assertIn("slow: its slowest passed run took 4.6s, 92% of its 5s limit; its scope holds 2 paths; past the "
                      "limit it is stopped and recorded as timed out", said["wide"]["stderr"])

    def test_a_check_whose_slowest_passed_run_nears_its_limit_says_so_before_it_runs(self) -> None:
        # The binding's own 20s limit, on an adopter other cases build too.
        adopter = self.visible_adopter([check_entry("always")])
        ledger = queue.machine.Ledger()
        identity = queue.machine.repository_identity(adopter.operator)
        for seconds in (1.5, 18):
            ledger.record_cost(identity, "check", "always", queue.machine.Measured(0, seconds, None, "passed"))
        self.candidate(adopter)
        rows: list[dict] = []
        real = queue.Runner.write_progress

        def recording(runner, subjects, states):
            rows.extend(copy.deepcopy([state for state in states if state["state"] == "running"
                                       and state["id"] == "always"]))
            return real(runner, subjects, states)

        with mock.patch.object(queue.Runner, "write_progress", recording):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        # The slowest at 90% of the limit, though the median, 9.75s, is far below it: said while it runs.
        self.assertEqual([(row["limitSeconds"], row["slowestSeconds"]) for row in rows], [(20, 18)])
        # At 89%, nothing is said: 1.5s and 2.7s are 90% of 3s, 1.5s and 2.67s aren't.
        runner = adopter.runner()
        for name, slowest in (("near", 2.7), ("under", 2.67)):
            ledger.record_cost(identity, "check", name, queue.machine.Measured(0, 1.5, None, "passed"))
            ledger.record_cost(identity, "check", name, queue.machine.Measured(0, slowest, None, "passed"))
        self.assertEqual(runner.near_limit({"id": "near"}, 3), 2.7)
        self.assertIsNone(runner.near_limit({"id": "under"}, 3))

    def test_a_passing_check_journals_no_failure(self) -> None:
        adopter = self.visible_adopter([check_entry("always")])
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        self.assertEqual(self.journal(adopter, "check.failed"), [])

    def test_a_flake_a_retry_clears_never_wakes_the_lead(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_launcher_cancel")], flakes=flakes)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(self.journal(adopter, "check.failed"), [])

    def test_a_declared_flake_failing_again_journals_one_failure_after_its_retry(self) -> None:
        flakes = [{"check": "suite", "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", "test_alpha")], flakes=flakes)
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        [failed] = self.journal(adopter, "check.failed")
        [retried] = self.journal(adopter, "check.retried")
        self.assertLess(retried["id"], failed["id"])

    def test_a_batch_journals_a_failure_once_for_each_member_and_not_again_while_it_finds_the_culprit(self) -> None:
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", "test_alpha")])
        for name, changes in (("first", {"src/lib.txt": "lib two\n"}), ("second", {"src/app.txt": "app two\n"}),
                              ("third", {"src/extra.txt": "extra\n"})):
            self.candidate(adopter, changes, name=name)
        adopter.runner().run_command("batch", ["first", "second", "third"])
        self.assertEqual([entry["subject"] for entry in self.journal(adopter, "check.failed")],
                         ["first", "second", "third"])

    def wait_through_a_held_base_rerun(self, ended: int) -> tuple[list, Adopter]:
        """Hold a queue turn on the base re-run, wait as the lead does, and only then let the re-run end."""
        adopter = self.visible_adopter([{"id": "held", "argv": [PY, "tools/hold.py"], "cwd": ".", "reasons": ["held"],
                                         "prerequisites": []}])
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        through = max((entry["id"] for entry in state_tool.read_journal(adopter.state)), default=0)
        marker = Path(str(adopter.log) + ".ended")
        results: list = []
        turn = threading.Thread(target=lambda: results.extend(self.run_queue(adopter, "feature")))
        turn.start()
        try:
            waited = subprocess.run(
                [PY, "-B", str(SCRIPTS / "delivery_state.py"), "--dir", str(adopter.state), "wait", "--after", str(through),
                 "--timeout", "60", "--poll", "0.05", "--load-multiple", "1000000", "--min-free-bytes", "0",
                 "--swap-growth-bytes", str(2**60)],
                capture_output=True, text=True, check=False)
            row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "held")
            kinds = [entry["kind"] for entry in state_tool.read_journal(adopter.state)]
            self.assertEqual(waited.returncode, 0, waited.stdout + waited.stderr)
            woke = json.loads(waited.stdout)
            self.assertEqual([event["kind"] for event in woke["events"]], ["check.failed"])
            self.assertEqual(woke["events"][0]["subject"], "feature")
            self.assertEqual(woke["events"][0]["data"], {"check": "held", "timedOut": False, "failing": ["test_held"],
                                                         "more": 0, "log": row["log"]})
            self.assertNotIn("summary", woke["events"][0])
            self.assertEqual(row["failures"], ["test_held"])
            self.assertNotIn("candidate.stopped", kinds)
            self.assertNotIn("base.broken", kinds)
            self.assertEqual(adopter.item("feature")["stage"], "checking")
            # Before the re-run starts, the record says the candidate failed and waits on it.
            deadline = time.monotonic() + 30
            while not self.journal(adopter, "base.rerun.started") and time.monotonic() < deadline:
                time.sleep(0.02)
            [started] = self.journal(adopter, "base.rerun.started")
            [failed] = self.journal(adopter, "check.failed")
            self.assertEqual(started["subject"], "feature")
            self.assertFacts(started, "base.rerun.started",
                             {"checks": ["held"], "base": {"ref": "main", "head": adopter.tip("main")}}, because=[failed])
            self.assertEqual(self.journal(adopter, "base.rerun.finished"), [])
            now = state_tool.read_state(adopter.state)["meta"]["checking"]["now"]
            self.assertEqual(now["subject"], "feature")
            self.assertEqual(now["baseRerun"]["checks"], ["held"])
            self.assertLessEqual(now["baseRerun"]["startedAt"], started["at"])
            self.assertEqual(adopter.item("feature")["stage"], "checking")
        finally:
            marker.write_text(str(ended))
            turn.join(60)
        self.assertFalse(turn.is_alive())
        return results, adopter

    def rerun_order(self, adopter: Adopter, stop: str) -> dict:
        """The re-run's entries fall between the failure and the stop; returns its verdict entry."""
        order = [entry["kind"] for entry in state_tool.read_journal(adopter.state)
                 if entry["kind"] in ("check.failed", "base.rerun.started", "base.rerun.finished", stop)]
        self.assertEqual(order, ["check.failed", "base.rerun.started", "base.rerun.finished", stop])
        [started] = self.journal(adopter, "base.rerun.started")
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["subject"], "feature")
        self.assertLessEqual(started["at"], finished["at"])
        self.assertEqual(finished["because"], [started["id"]])
        self.assertIsInstance(finished["data"]["seconds"], int)
        # The waiting state ends with the turn.
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        return finished

    def test_the_wait_returns_on_the_failure_while_the_base_rerun_holds_and_the_base_passes(self) -> None:
        results, adopter = self.wait_through_a_held_base_rerun(0)
        document = self.assertStopped(results, "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("test_held", document["stop"]["detail"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(len(self.journal(adopter, "check.failed")), 1)
        finished = self.rerun_order(adopter, "candidate.stopped")
        log = next(check for check in adopter.item("feature")["checks"] if check["id"] == "held")["baseRerun"]["log"]
        self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                         {"verdict": "candidate_failed", "results": [{"check": "held", "result": "passed", "log": log}]})

    def test_the_wait_returns_on_the_failure_while_the_base_rerun_holds_and_the_base_fails(self) -> None:
        results, adopter = self.wait_through_a_held_base_rerun(1)
        document = self.assertStopped(results, "base_broken")
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertEqual(len(self.journal(adopter, "base.broken")), 1)
        self.assertEqual(len(self.journal(adopter, "check.failed")), 1)
        finished = self.rerun_order(adopter, "base.broken")
        log = next(check for check in adopter.item("feature")["checks"] if check["id"] == "held")["baseRerun"]["log"]
        self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                         {"verdict": "base_broken", "results": [{"check": "held", "result": "failed", "log": log}]})
        # The break names the verdict, and the stop the break; back from the stop, the chain reaches the check's start.
        [broken] = self.journal(adopter, "base.broken")
        [stopped] = self.journal(adopter, "candidate.stopped")
        self.assertFacts(broken, "base.broken", {"source": "queue", "reason": "base_broken",
                                                 "detail": results[-1].document()["stop"]["detail"],
                                                 "head": finished["data"]["base"]["head"]}, because=[finished])
        self.assertEqual(stopped["because"], [broken["id"]])
        self.assertEqual(self.causes(adopter, stopped), ["candidate.stopped", "base.broken", "base.rerun.finished",
                                                         "base.rerun.started", "check.failed", "check.started"])

    def rerun_with(self, adopter: Adopter, *, judged: bool = True, starts: bool = True,
                   raises_second: bool = False) -> tuple[list, list]:
        """Run the queue with the base re-run bent as asked; returns the results and the panel at each re-run entry."""
        real_journal, real_run_one = queue.Runner.journal, queue.Runner.run_one
        real_prerequisites = queue.Runner.base_prerequisites_pass
        seen: list = []
        rerunning = []

        def journal(runner, kind, subject=None, **facts):
            if kind in ("base.rerun.started", "base.rerun.finished"):
                seen.append((kind, copy.deepcopy(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])))
            if kind == "base.rerun.started":
                rerunning.append(True)
            return real_journal(runner, kind, subject, **facts)

        def run_one(runner, check, checkout, context):
            return None if rerunning and not starts else real_run_one(runner, check, checkout, context)

        asked: list[bool] = []

        def prerequisites(runner, *args):
            # Bent to raise partway: the first check cannot be judged, and asking about the second raises.
            asked.append(True)
            if raises_second:
                if len(asked) == 2:
                    raise OSError("no room for the second check")
                return False
            return real_prerequisites(runner, *args) if judged else False

        with mock.patch.object(queue.Runner, "journal", journal), mock.patch.object(queue.Runner, "run_one", run_one), \
                mock.patch.object(queue.Runner, "base_prerequisites_pass", prerequisites):
            results = self.run_queue(adopter, "feature")
        return results, seen

    def test_the_panel_says_the_candidate_waits_on_the_rerun_until_its_verdict_and_no_longer(self) -> None:
        adopter = self.adopter(mode="implicit")
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
        results, seen = self.rerun_with(adopter)
        self.assertStopped(results, "check_failed")
        (started, at_start), (finished, at_verdict) = seen
        self.assertEqual((started, finished), ("base.rerun.started", "base.rerun.finished"))
        self.assertEqual(at_start["baseRerun"]["checks"], ["implicit"])
        # The verdict is in: the panel still names the candidate until the stop, but no longer says it waits.
        self.assertEqual(at_verdict["subject"], "feature")
        self.assertNotIn("baseRerun", at_verdict)

    def test_a_base_rerun_that_cannot_judge_or_start_the_check_says_so_and_leaves_the_failure_the_candidates(self) -> None:
        for name, bent, result in (("unjudged", {"judged": False}, "not_judged"),
                                   ("unstarted", {"starts": False}, "not_started")):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter(mode="implicit")
                self.candidate(adopter, {"src/app.txt": "FAIL here\n"})
                results, _ = self.rerun_with(adopter, **bent)
                self.assertStopped(results, "check_failed")
                [finished] = self.journal(adopter, "base.rerun.finished")
                self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                                 {"verdict": "candidate_failed", "results": [{"check": "implicit", "result": result}]})

    def test_a_base_rerun_that_raises_partway_still_journals_its_end_and_the_error(self) -> None:
        adopter = self.visible_adopter([check_entry("one", "--fail-with", "test_one"),
                                        check_entry("two", "--fail-with", "test_two")])
        self.candidate(adopter)
        results, seen = self.rerun_with(adopter, raises_second=True)
        last = results[-1].document()
        self.assertEqual(last["outcome"], "stopped", last)
        self.assertIn("no room for the second check", last["stop"]["detail"])
        self.assertEqual([kind for kind, _ in seen], ["base.rerun.started", "base.rerun.finished"])
        # The verdict keeps what the re-run found before it raised.
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                         {"verdict": "no_verdict", "results": [{"check": "one", "result": "not_judged"}]})
        self.assertNotIn("baseRerun", seen[1][1])

    def test_a_failure_with_no_check_to_rerun_on_the_base_journals_no_rerun(self) -> None:
        adopter = self.adopter(mode="new-cwd")
        self.candidate(adopter, {"src/app.txt": "app two\n", "newdir/readme.txt": "new\n"})
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(len(self.journal(adopter, "check.failed")), 1)
        self.assertEqual(self.journal(adopter, "base.rerun.started"), [])
        self.assertEqual(self.journal(adopter, "base.rerun.finished"), [])

    BASE_FLAKES = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-9"}]

    def base_flake_adopter(self, how: str) -> Adopter:
        adopter = self.visible_adopter([check_entry("suite", "--base-flake", how)], flakes=self.BASE_FLAKES)
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        return adopter

    def test_a_declared_flake_failing_on_the_base_rerun_is_retried_once_there(self) -> None:
        adopter = self.base_flake_adopter("once")
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        [retried] = self.journal(adopter, "check.retried")
        [failed] = self.journal(adopter, "check.failed")
        self.assertEqual(retried["subject"], "feature")
        # A retry on the base names the candidate's failure it follows from.
        self.assertFacts(retried, "check.retried", {"check": "suite", "failing": ["test_launcher_cancel"],
                                                    "flake": ["FLAKE-9"], "onBase": True}, because=[failed])
        [started] = self.journal(adopter, "base.rerun.started")
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertLess(started["id"], retried["id"])
        self.assertLess(retried["id"], finished["id"])
        self.assertEqual(state_tool.read_state(adopter.state)["meta"]["checkHistory"]["checks"]["suite"]["flakes"], 1)
        # The record keeps the retry's run, the one the verdict stands on, not the flaky first one.
        rerun = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")["baseRerun"]
        self.assertNotIn("failures", rerun)
        self.assertFacts(finished, "base.rerun.finished", {
            "base": {"ref": "main", "head": document["baseHead"]}, "seconds": finished["data"]["seconds"],
            "verdict": "candidate_failed", "results": [{"check": "suite", "result": "passed", "retried": True,
                                                         "log": rerun["log"]}]}, because=[started])
        self.assertNotIn("flaked on the base", (adopter.state / rerun["log"]).read_text(encoding="utf-8"))

    def test_a_declared_flake_failing_its_base_retry_too_is_the_base_s_own_and_breaks_nothing(self) -> None:
        adopter = self.base_flake_adopter("always")
        results = self.run_queue(adopter, "feature")
        # The base's retry fails only test_launcher_cancel and the candidate only test_real: unrelated, the failure
        # stays the candidate's, and the base's tests and log stay on the row.
        document = self.assertStopped(results, "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertEqual(len(self.journal(adopter, "check.retried")), 1)
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        rerun = row["baseRerun"]
        self.assertEqual(rerun["failures"], ["test_launcher_cancel"])
        self.assertIn("flaked on the base", (adopter.state / rerun["log"]).read_text(encoding="utf-8"))
        # The candidate's own run keeps its tests and log beside the re-run's.
        self.assertEqual(row["failures"], ["test_real"])
        self.assertNotEqual(row["log"], rerun["log"])
        self.assertIn(f"suite (failing test_real; log {row['log']})", document["stop"]["detail"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual(finished["data"]["results"],
                         [{"check": "suite", "result": "unrelated", "retried": True, "log": rerun["log"]}])

    def test_a_base_rerun_failure_keeps_its_log_and_names_its_tests_like_a_check_failure(self) -> None:
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", "test_alpha", "test_beta")])
        adopter.advance_base({"src/app.txt": "app broken\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "base_broken")
        self.assertTrue(document["stop"]["queueStopped"])
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        rerun = row["baseRerun"]
        self.assertEqual(rerun["failures"], ["test_alpha", "test_beta"])
        self.assertTrue(rerun["log"].startswith("logs/"))
        self.assertIn("some other output", (adopter.state / rerun["log"]).read_text(encoding="utf-8"))
        [failed] = self.journal(adopter, "check.failed")
        [broken] = self.journal(adopter, "base.broken")
        # The failure names the candidate's run, and the verdict the re-run's, each by its own log.
        self.assertEqual((failed["data"]["failing"], failed["data"]["log"]), (["test_alpha", "test_beta"], row["log"]))
        self.assertEqual(broken["data"], {"source": "queue", "reason": "base_broken", "detail": document["stop"]["detail"],
                                          "head": document["baseHead"]})
        self.assertIn(rerun["log"], document["stop"]["detail"])
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["results"], [{"check": "suite", "result": "failed", "log": rerun["log"]}])
        # No flake is declared, so nothing is retried.
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def test_a_base_rerun_that_times_out_is_never_retried_even_under_a_whole_check_flake_and_gives_no_verdict(self) -> None:
        adopter = self.visible_adopter([check_entry("hang", "--sleep-child", timeoutSeconds=2)],
                                       flakes=[{"check": "hang", "ref": "FLAKE-3"}])
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "base_rerun_stopped")
        self.assertIn("hang timed out on the main line, which says nothing of it", document["stop"]["detail"])
        self.assertIn("queued again", document["stop"]["detail"])
        # A timeout on the main line may be the machine's load as much as the base: no verdict, and nothing broken.
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 1)
        self.assertEqual(self.journal(adopter, "check.retried"), [])
        history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]["checks"]
        self.assertEqual(history.get("hang", {}).get("flakes", 0), 0)

    def test_a_base_flake_retry_that_cannot_start_leaves_the_failure_the_candidates(self) -> None:
        adopter = self.base_flake_adopter("always")
        real = queue.Runner.run_one
        base_runs = []

        def run_one(runner, check, checkout, context):
            if "base-rerun" in checkout.name:
                base_runs.append(check["id"])
                if len(base_runs) == 2:
                    return None
            return real(runner, check, checkout, context)

        with mock.patch.object(queue.Runner, "run_one", run_one):
            document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(len(self.journal(adopter, "check.retried")), 1)
        [finished] = self.journal(adopter, "base.rerun.finished")
        # The first run, the only one there is, stays on the record.
        rerun = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")["baseRerun"]
        self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                         {"verdict": "candidate_failed",
                          "results": [{"check": "suite", "result": "not_started", "retried": True, "log": rerun["log"]}]})
        self.assertEqual(rerun["failures"], ["test_launcher_cancel"])
        self.assertIn("flaked on the base", (adopter.state / rerun["log"]).read_text(encoding="utf-8"))

    def test_a_base_rerun_that_passes_keeps_its_log_on_the_record(self) -> None:
        adopter = self.base_flake_adopter("once")
        (Path(str(adopter.log) + ".base-flaked")).write_text("")
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertNotIn("failures", row["baseRerun"])
        self.assertTrue((adopter.state / row["baseRerun"]["log"]).is_file())
        self.assertEqual(self.journal(adopter, "check.retried"), [])
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["results"], [{"check": "suite", "result": "passed", "log": row["baseRerun"]["log"]}])

    def test_a_temporary_flake_from_an_old_base_expires_when_the_binding_moves(self) -> None:
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_flaky")])
        old = adopter.tip("main")
        adopter.lead_write(lambda state: state_tool.patch(
            adopter.state, writer="lead", version=state["version"],
            changes={"liveFlakes": [{"baseHead": old, "check": "suite", "tests": ["test_flaky"], "ref": "TEMP"}]}))
        adopter.advance_base({"docs/base.txt": "next base\n"})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

        # The durable declaration now applies to the new base. It supplies the reference in the retry.
        Path(str(adopter.log) + ".flaked-suite").unlink()
        binding = {**adopter.binding, "flakes": [{"check": "suite", "tests": ["test_flaky"], "ref": "DURABLE"}]}
        current = adopter.advance_base({".agents/orchestration.json": json.dumps(binding) + "\n"})
        adopter.lead_write(lambda state: state_tool.patch(
            adopter.state, writer="lead", version=state["version"],
            changes={"liveFlakes": [{"baseHead": current, "check": "suite", "ref": "TEMP"}]}))
        self.candidate(adopter, name="next-feature")
        results = self.run_queue(adopter, "next-feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        [retried] = self.journal(adopter, "check.retried")
        self.assertEqual(retried["data"]["flake"], ["DURABLE"])

    def test_a_failure_matching_only_a_declared_flake_is_retried_once_and_journaled(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_launcher_cancel")], flakes=flakes)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        [retried] = self.journal(adopter, "check.retried")
        [started] = self.journal(adopter, "check.started")
        [finished] = self.journal(adopter, "check.finished")
        [merged] = self.journal(adopter, "candidate.merged")
        # The failure retried is never journaled, so the retry names the run it belongs to.
        self.assertFacts(retried, "check.retried", {"check": "suite", "failing": ["test_launcher_cancel"],
                                                    "flake": ["FLAKE-7"], "onBase": False}, because=[started])
        self.assertFacts(finished, "check.finished", {}, because=[started])
        self.assertFacts(merged, "candidate.merged", {"head": adopter.item("feature")["syncedHead"]})
        entry = self.check_entry_of(results, "suite")
        self.assertEqual(entry["state"], "passed")
        self.assertEqual(entry["retried"]["flake"], "FLAKE-7")
        self.assertEqual(entry["retried"]["failures"], [{"id": "test_launcher_cancel", "message": "flaked"}])
        history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]
        self.assertEqual(history["checks"]["suite"]["flakes"], 1)

    def test_a_declared_flake_that_fails_again_stops_with_both_failures(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", "test_launcher_cancel")], flakes=flakes)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        self.assertEqual(len(self.journal(adopter, "check.retried")), 1)
        entry = self.check_entry_of(results, "suite")
        self.assertEqual(entry["state"], "failed")
        self.assertEqual(entry["failures"], [{"id": "test_launcher_cancel", "message": "boom"}])
        self.assertEqual(entry["retried"]["failures"], [{"id": "test_launcher_cancel", "message": "boom"}])
        self.assertNotEqual(entry["retried"]["log"], entry["log"])

    def test_a_mixed_or_unknown_failure_is_never_retried(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        for name, tests in (("mixed", ["test_launcher_cancel", "test_real_bug"]), ("unknown", ["test_real_bug"])):
            with self.subTest(name):
                self.fresh()
                adopter = self.visible_adopter([check_entry("suite", "--fail-with", *tests)], flakes=flakes)
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                document = self.assertStopped(results, "check_failed")
                self.assertEqual(self.journal(adopter, "check.retried"), [])
                for test in tests:
                    self.assertIn(test, document["stop"]["detail"])

    def test_a_whole_check_flake_is_retried_even_without_parsed_failures(self) -> None:
        flakes = [{"check": "plain", "ref": "FLAKE-1"}]
        adopter = self.adopter({"alwaysRun": [check_entry("plain", "--flaky-once")], "flakes": flakes})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(len(self.journal(adopter, "check.retried")), 1)

    def test_output_the_pattern_cannot_read_never_matches_a_test_pattern_flake(self) -> None:
        # No failure pattern, so no failing ids: a flake that names tests cannot vouch for this failure.
        flakes = [{"check": "suite", "tests": [".*"], "ref": "FLAKE-1"}]
        adopter = self.adopter({"alwaysRun": [check_entry("suite", "--flaky-once", "test_x")], "flakes": flakes})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def test_a_flake_declaration_for_another_check_does_not_retry_this_one(self) -> None:
        flakes = [{"check": "other", "ref": "FLAKE-1"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_x")], flakes=flakes)
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    @unittest.skipIf(os.name == "nt", "process groups and ps are POSIX")
    def test_a_timed_out_check_is_never_retried(self) -> None:
        adopter = self.adopter({"flakes": [{"check": "slow", "ref": "FLAKE-1"}]}, mode="slow-child")
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def failing_output(self, adopter_changes: dict, script: str) -> list:
        """Run a check whose failing output a short script prints, and return the run's results."""
        argv = [PY, "-c", "import pathlib, sys\n"
                "if pathlib.Path('src/app.txt').read_text() == 'app one\\n': sys.exit(0)\n" + script]
        adopter = self.adopter({"alwaysRun": [{"id": "suite", "argv": argv, "cwd": ".", "reasons": ["r"],
                                               "prerequisites": []}], **adopter_changes})
        self.candidate(adopter)
        self.adopter_in_use = adopter
        return self.run_queue(adopter, "feature")

    def test_matches_with_no_id_or_an_empty_id_are_skipped_not_fatal(self) -> None:
        for pattern in (r"^FAIL:(?: (?P<id>[a-z_]+))?", r"^FAIL: ?(?P<id>\S*)"):
            with self.subTest(pattern=pattern):
                self.fresh()
                results = self.failing_output({"checkOutput": {"failurePattern": pattern}},
                                              "print('FAIL:')\nprint('FAIL: test_named')\nsys.exit(1)\n")
                self.assertStopped(results, "check_failed")
                entry = self.check_entry_of(results, "suite")
                self.assertEqual([failure["id"] for failure in entry["failures"]], ["test_named"])
                self.assertTrue(entry["log"])

    def test_the_pattern_is_matched_one_line_at_a_time_in_each_stream(self) -> None:
        # A negated class cannot run past a line's end, and stdout's last line never joins stderr's first.
        script = ("sys.stdout.write('FAIL: t_a boom\\nsome other output\\nFAIL: t_flaky')\n"
                  "sys.stderr.write('FAIL: t_real\\n')\nsys.exit(1)\n")
        results = self.failing_output({"checkOutput": {"failurePattern": r"^FAIL: (?P<id>[^ ]+)"}}, script)
        entry = self.check_entry_of(results, "suite")
        self.assertEqual([failure["id"] for failure in entry["failures"]], ["t_a", "t_flaky", "t_real"])

    def test_a_repeated_id_keeps_its_first_message(self) -> None:
        results = self.failing_output({"checkOutput": FAILURE_OUTPUT},
                                      "print('FAIL: t_a first')\nprint('FAIL: t_a second')\nsys.exit(1)\n")
        self.assertEqual(self.check_entry_of(results, "suite")["failures"], [{"id": "t_a", "message": "first"}])

    def test_a_flake_pattern_must_match_the_whole_failure_id(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_launcher_cancel_real_bug")],
                                       flakes=flakes)
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def test_a_long_list_of_failures_is_kept_whole_in_the_result_and_shortened_in_the_stop(self) -> None:
        ids = [f"test_{number:02d}" for number in range(30)]
        adopter = self.visible_adopter([check_entry("suite", "--fail-with", *ids)])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "check_failed")
        self.assertEqual(len(self.check_entry_of(results, "suite")["failures"]), 30)
        self.assertIn("test_09 and 20 more", document["stop"]["detail"])
        self.assertNotIn("test_10", document["stop"]["detail"])

    def test_a_run_that_retried_a_flake_still_joins_the_history(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_launcher_cancel")], flakes=flakes)
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]
        self.assertEqual(len(history["runs"]), 1)
        self.assertEqual(len(history["checks"]["suite"]["seconds"]), 1)

    def test_a_retried_check_shows_no_stale_failure_while_it_runs_again(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.visible_adopter([check_entry("suite", "--flaky-once", "test_launcher_cancel")], flakes=flakes)
        self.candidate(adopter)
        real = state_tool.patch
        rows: list[dict] = []

        def recording(directory, **kwargs):
            written = real(directory, **kwargs)
            item = next(element for element in written["queue"] if element["subject"] == "feature")
            rows.extend(check for check in item["checks"] if check["id"] == "suite" and check["state"] == "running")
            return written

        with mock.patch.object(queue.delivery_state, "patch", recording):
            self.run_queue(adopter, "feature")
        self.assertEqual(len(rows), 2)
        self.assertFalse(any("failures" in row or "log" in row for row in rows), rows)

    def test_log_names_never_collide(self) -> None:
        adopter = self.adopter()
        runner = adopter.runner()
        completed = queue.Completed(1, "out\n", "", False, 0.1)
        names = {runner.save_log("same", completed) for _ in range(20)}
        names |= {self.adopter_runner_again(adopter).save_log("same", completed) for _ in range(5)}
        self.assertEqual(len(names), 25)

    def adopter_runner_again(self, adopter: Adopter) -> "queue.Runner":
        return queue.Runner(adopter.operator, adopter.state, remote="origin", base="main")

    REPORT = {"path": "reports/suite.xml", "format": "junit", "rerun": ["pytest", "{file}", "-k", "{name}"]}

    def reporting_adopter(self, how: str, *tests: str, ignored: bool = True, **more: object) -> Adopter:
        """A check that declares a JUnit report and writes it as ``how`` says, with the report folder ignored."""
        adopter = self.visible_adopter(
            [check_entry("suite", "--junit", "reports/suite.xml", how, *tests, report=self.REPORT)], **more)
        if ignored:
            adopter.advance_base({".gitignore": "reports/\n"})
        return adopter

    def seen(self, adopter: Adopter) -> list[str]:
        """Whether each run of the check found a report already at its path as it started."""
        path = Path(str(adopter.log) + ".report-seen")
        return path.read_text().splitlines() if path.exists() else []

    def test_a_failing_check_with_a_report_records_what_it_found_on_its_row_and_its_failure(self) -> None:
        # A flake declared by the failure pattern's ids doesn't cover a check whose report was read.
        adopter = self.reporting_adopter("xml", "test_alpha", "test_beta",
                                         flakes=[{"check": "suite", "tests": ["pattern-test_.*"], "ref": "FLAKE-9"}])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "check_failed")
        entry = self.check_entry_of(results, "suite")
        alpha = {"id": "suite.test_alpha", "title": "Alpha", "where": {"file": "tests/test_suite.py", "line": 7},
                 "message": "test_alpha broke", "rerun": "pytest tests/test_suite.py -k test_alpha"}
        found = {"failures": [alpha, {**alpha, "id": "suite.test_beta", "title": "Beta", "message": "test_beta broke",
                                      "rerun": "pytest tests/test_suite.py -k test_beta"}],
                 "totals": {"ran": 3, "failed": 2, "skipped": 0}}
        self.assertEqual(entry["found"], found)
        # One source of ids for the run: the report's, never the failure pattern's.
        self.assertEqual(entry["failures"], [{"id": "suite.test_alpha", "message": "test_alpha broke"},
                                             {"id": "suite.test_beta", "message": "test_beta broke"}])
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual((row["found"], row["failures"]), (found, ["suite.test_alpha", "suite.test_beta"]))
        self.assertIn("suite.test_alpha", document["stop"]["detail"])
        [failed] = self.journal(adopter, "check.failed")
        [started] = self.journal(adopter, "check.started")
        # The failures are said once, by found: failing is left empty.
        self.assertFacts(failed, "check.failed", {"check": "suite", "timedOut": False, "failing": [], "more": 0,
                                                  "log": entry["log"], "found": found}, because=[started])
        self.assertEqual(state_tool.journal_words.words(failed)["line"],
                         "2 of 3 failed: Alpha (tests/test_suite.py:7), Beta (tests/test_suite.py:7)")
        self.assertEqual(self.journal(adopter, "check.retried"), [])
        # Read once, then removed; and the base re-run, which passes, read no report of its own.
        self.assertEqual(self.seen(adopter), ["suite 1 False", "suite 2 False"])
        Draft202012Validator(schema("merge-queue-result")).validate(document)

    def test_a_run_checks_record_names_its_failing_tests_from_its_report_else_the_pattern_else_says_why(self) -> None:
        many = [f"test_{n:02d}" for n in range(12)]
        adopter = self.visible_adopter([
            check_entry("suite", "--junit", "reports/suite.xml", "xml", "test_alpha", "test_beta", report=self.REPORT),
            check_entry("named", "--fail-with", *many), check_entry("silent", "--always-fail"), check_entry("fine"),
            check_entry("unwritten", "--junit", "reports/unwritten.xml", "none",
                        report={"path": "reports/unwritten.xml", "format": "junit"})])
        # The head carries a report from some earlier run: run-checks clears it before the check runs.
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n", "reports/suite.xml": "<testsuite/>\n"})
        done = subprocess.run([PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.lane), "--remote",
                               "origin", "--base", "main", "run-checks", "--head", head, "--checks",
                               "suite,named,silent,fine,unwritten"], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        records = json.loads(done.stdout)
        suite, named, silent, fine, unwritten = records
        self.assertEqual(self.seen(adopter), ["suite 1 False", "unwritten 1 False"])
        # The report's ids, never the pattern's, with what it found.
        self.assertEqual((suite["result"], suite["failures"], suite["found"]["totals"]),
                         ("failed", ["suite.test_alpha", "suite.test_beta"], {"ran": 3, "failed": 2, "skipped": 0}))
        self.assertNotIn("more", suite)
        self.assertNotIn("hint", suite)
        # No report: the pattern's, the first ten, and how many more.
        self.assertEqual((named["failures"], named["more"]), (many[:10], 2))
        self.assertNotIn("found", named)
        self.assertNotIn("hint", named)
        # Neither: nothing to name, and the record says why.
        self.assertEqual((silent["result"], silent["hint"]), ("failed", "no-report"))
        self.assertNotIn("failures", silent)
        # A passing check reads no report and names nothing.
        self.assertEqual(fine["result"], "passed")
        self.assertFalse({"failures", "found", "more", "hint"} & set(fine))
        # A declared report it never wrote names nothing, yet it declares one: unread, and no hint.
        self.assertEqual((unwritten["result"], set(unwritten["found"])), ("failed", {"failures", "unread"}))
        self.assertFalse({"failures", "hint"} & set(unwritten))

    def test_a_run_checks_record_counts_a_reports_own_more(self) -> None:
        # A report that bounds its own list: three listed and five more, which the record counts though it lists
        # fewer than ten.
        checkout = Path(tempfile.mkdtemp(prefix="mq-named-failures-"))
        self.addCleanup(shutil.rmtree, checkout, True)
        report = {"path": "reports/failures.json", "format": "check-failures/1"}
        (checkout / "reports").mkdir()
        (checkout / "reports/failures.json").write_text(json.dumps(
            {"version": "check-failures/1", "failures": [{"id": name} for name in ("a", "b", "c")], "more": 5}))
        runner = mock.Mock(failures=lambda completed: [], reported=queue.Runner.reported)
        completed = queue.Completed(1, "", "", False, 1.0)
        said = queue.Runner.named_failures(runner, {"cwd": ".", "report": report}, checkout, completed)
        self.assertEqual((said["failures"], said["more"]), (["a", "b", "c"], 5))
        self.assertFalse((checkout / "reports/failures.json").exists())

    def test_a_declared_report_that_is_unread_keeps_the_pattern_s_ids_and_the_verdict(self) -> None:
        # A report left at the path before the run, here by a prepare step, is removed and never read.
        stale = ("import pathlib; pathlib.Path('reports').mkdir(exist_ok=True); pathlib.Path('reports/suite.xml')"
                 ".write_text('<testsuite><testcase classname=\"stale\" name=\"test_old\"><failure/></testcase></testsuite>')")
        adopter = self.reporting_adopter("none", "test_alpha", prepare=[[PY, "-c", stale]])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        unread = "the check wrote no reports/suite.xml"
        entry = self.check_entry_of(results, "suite")
        self.assertEqual(entry["found"], {"failures": [], "unread": unread})
        self.assertEqual(self.seen(adopter)[0], "suite 1 False")
        self.assertEqual(entry["failures"], [{"id": "pattern-test_alpha", "message": "boom"}])
        [failed] = self.journal(adopter, "check.failed")
        self.assertEqual((failed["data"]["failing"], failed["data"]["found"]),
                         (["pattern-test_alpha"], {"failures": [], "unread": unread}))
        self.assertEqual(state_tool.journal_words.words(failed),
                         {"head": f"suite failed; its report could not be read: {unread}",
                          "line": "Failing: pattern-test_alpha"})

    def test_a_flake_pattern_matches_the_report_s_ids_and_a_retry_reads_only_its_own_report(self) -> None:
        flakes = [{"check": "suite", "tests": [r"suite\.test_run1"], "ref": "FLAKE-9"}]
        adopter = self.reporting_adopter("xml", "test_run{run}", flakes=flakes)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        [retried] = self.journal(adopter, "check.retried")
        self.assertEqual(retried["data"]["failing"], ["suite.test_run1"])
        entry = self.check_entry_of(results, "suite")
        self.assertEqual([failure["id"] for failure in entry["found"]["failures"]], ["suite.test_run2"])
        self.assertEqual(entry["retried"]["failures"], [{"id": "suite.test_run1", "message": "test_run1 broke"}])
        # The first run's report was gone before the retry started.
        self.assertEqual(self.seen(adopter)[:2], ["suite 1 False", "suite 2 False"])

    def test_a_base_rerun_takes_its_failing_tests_from_the_report_too(self) -> None:
        adopter = self.reporting_adopter("always", "test_alpha")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "base_broken")
        # The same source of ids on the base as on the candidate: the report's, which the row's re-run facts carry.
        self.assertIn("suite (failing suite.test_alpha; log ", document["stop"]["detail"])
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual(row["baseRerun"]["failures"], ["suite.test_alpha"])
        self.assertNotIn("found", row["baseRerun"])
        # The base re-run's checkout started without the candidate run's report, and its own was read and removed.
        self.assertEqual(self.seen(adopter), ["suite 1 False", "suite 2 False"])

    def test_a_base_rerun_reads_no_report_its_prepare_step_left(self) -> None:
        # Each fresh checkout's prepare step leaves a report at the check's path; the check itself never writes one.
        left = json.dumps({"version": "check-failures/1", "failures": [{"id": "prepared.test_left"}],
                           "totals": {"ran": 1, "failed": 1, "skipped": 0}})
        prepare = [PY, "-c", "import pathlib, sys; path = pathlib.Path('reports/suite.json'); "
                             "path.parent.mkdir(exist_ok=True); path.write_text(sys.argv[1])", left]
        adopter = self.visible_adopter([check_entry("suite", "--fails-listed", report={
            "path": "reports/suite.json", "format": "check-failures/1"})], prepare=[prepare])
        adopter.advance_base({".gitignore": "reports/\n", "notes/suite.txt": "test_alpha\n"})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        # The run's own failures, by the failure pattern, on the candidate and the base: never the prepare step's.
        self.assertEqual((row["failures"], row["baseRerun"]["failures"]), (["test_alpha"], ["test_alpha"]))
        self.assertIn("unread", row["found"])

    DIRECT = {"path": "reports/suite.json", "format": "check-failures/1"}
    NAMED_FLAKE = [{"check": "suite", "tests": ["test_.*"], "ref": "FLAKE-4"}]

    def named_adopter(self, failing: str, how: str, *, report: bool = True, template: bool = True) -> Adopter:
        """A check that runs named tests through its template, failing on FAILING, each a declared flake."""
        argv = ["--named", "reports/suite.json", failing, how]
        more: dict = {"report": self.DIRECT} if report else {}
        if how == "hang":
            more["timeoutSeconds"] = 5
        if template:
            more["namedTests"] = [PY, "tools/check.py", "suite", *argv, "{ids}"]
        adopter = self.visible_adopter([check_entry("suite", *argv, **more)], flakes=self.NAMED_FLAKE)
        adopter.advance_base({".gitignore": "reports/\n"})
        return adopter

    def named_runs(self, adopter: Adopter) -> list[str]:
        path = Path(str(adopter.log) + ".named-runs")
        return path.read_text().splitlines() if path.exists() else []

    def test_a_declared_flake_with_named_tests_retries_only_its_failing_tests_and_says_so(self) -> None:
        for failing in ("test_one", "test_one,test_two"):
            with self.subTest(failing=failing):
                self.fresh()
                ids = failing.split(",")
                adopter = self.named_adopter(failing, "pass")
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
                # Each id is an argument of its own.
                self.assertEqual(self.named_runs(adopter), ["whole", "named " + " ".join(ids)])
                [retried] = self.journal(adopter, "check.retried")
                self.assertEqual(retried["data"], {"check": "suite", "failing": ids, "flake": ["FLAKE-4"],
                                                   "onBase": False, "only": ids})
                self.assertEqual(state_tool.journal_words.words(retried)["line"],
                                 f"Known as flaky: FLAKE-4; only {' and '.join(ids)} ran again")
                entry = self.check_entry_of(results, "suite")
                self.assertEqual((entry["state"], entry["retried"]["only"]), ("passed", ids))
                # A run of some tests says nothing of how long the whole check takes.
                history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]["checks"]
                self.assertEqual(history.get("suite", {}).get("seconds", []), [])
                Draft202012Validator(schema("merge-queue-result")).validate(results[-1].document())

    def test_a_narrowed_retry_that_does_not_show_each_id_ran_and_passed_fails_and_the_base_runs_whole(self) -> None:
        for how, failing in (("none", "test_one"), ("zero", "test_one"), ("one", "test_one,test_two"),
                             ("exit1", "test_one"), ("fail", "test_one"), ("hang", "test_one")):
            with self.subTest(how=how):
                self.fresh()
                adopter = self.named_adopter(failing, how)
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                document = self.assertStopped(results, "check_failed")
                ids = failing.split(",")
                # The base re-run runs the check whole, and the base, which passes it, isn't called broken.
                self.assertEqual(self.named_runs(adopter), ["whole", "named " + " ".join(ids), "whole"])
                [finished] = self.journal(adopter, "base.rerun.finished")
                self.assertEqual(finished["data"]["verdict"], "candidate_failed")
                self.assertEqual(self.journal(adopter, "base.broken"), [])
                [failed] = self.journal(adopter, "check.failed")
                row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
                self.assertEqual((row["failures"], failed["data"]["timedOut"]), (ids, how == "hang"))
                self.assertIn(ids[0], document["stop"]["detail"])
                if how == "fail":
                    # A retry that names its failures says them, never that it didn't show them passing.
                    self.assertNotIn("unshown", failed["data"])
                    self.assertEqual([failure["id"] for failure in failed["data"]["found"]["failures"]], ids)
                    continue
                self.assertEqual(failed["data"]["unshown"], ids)
                self.assertTrue(state_tool.journal_words.words(failed)["head"].startswith(
                    f"suite {'ran out of time at its 5s limit' if how == 'hang' else 'failed'}; its retry didn't show "
                    f"{' and '.join(ids)} ran and passed"))
                Draft202012Validator(schema("merge-queue-result")).validate(document)

    def test_run_checks_with_tests_runs_only_those_and_passes_only_when_its_report_shows_each(self) -> None:
        ids = ["test_one", "test_two"]
        argv = ["--named", "reports/suite.json", "test_one"]

        def adopter_with_prep(how: str) -> Adopter:
            """The named check, with a prerequisite that fails on what notes/prep.txt lists."""
            suite = check_entry("suite", *argv, how, report=self.DIRECT, prerequisites=["prep"],
                                namedTests=[PY, "tools/check.py", "suite", *argv, how, "{ids}"])
            adopter = self.visible_adopter([check_entry("prep", "--fails-listed"), suite])
            adopter.advance_base({".gitignore": "reports/\n"})
            return adopter

        def costs(name: str) -> list:
            return [entry for entry in queue.machine.Ledger().costs()["entries"] if entry["subject"] == name]

        for how, result in (("pass", "passed"), ("one", "failed")):
            with self.subTest(how=how):
                self.fresh()
                adopter = adopter_with_prep(how)
                head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
                run("fetch", "--quiet", "origin", cwd=adopter.operator)
                prep, record = queue.run_checks(adopter.operator, remote="origin", base="main", head=head,
                                                checks=["suite"], tests=ids)
                # Only the named tests ran, and the record says which; a report that leaves one out fails the run.
                self.assertEqual(self.named_runs(adopter), ["named " + " ".join(ids)])
                self.assertEqual((record["check"], record["result"], record["only"]), ("suite", result, ids))
                # The prerequisite ran whole, and only its run is a cost of the machine's: a run of some tests says
                # nothing of what the whole check costs.
                self.assertEqual((prep["check"], prep["result"], "only" in prep), ("prep", "passed", False))
                self.assertTrue(costs("prep"))
                self.assertEqual(costs("suite"), [])
        # A prerequisite that fails skips the named check, and its skip is still a run of only those tests.
        self.fresh()
        adopter = adopter_with_prep("pass")
        head = adopter.lane_commit("feature", {"notes/prep.txt": "test_prep\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        prep, record = queue.run_checks(adopter.operator, remote="origin", base="main", head=head, checks=["suite"],
                                        tests=ids)
        self.assertEqual((prep["result"], record["result"], record["only"]), ("failed", "skipped", ids))
        self.assertEqual(self.named_runs(adopter), [])
        self.fresh()
        adopter = self.named_adopter("test_one", "pass", template=False)
        head = adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        for checks, tests, said in ((["suite"], ids, "suite declares no namedTests and report"),
                                    (["suite", "other"], ids, "--tests runs one check"),
                                    (["suite"], [], "--tests names no test")):
            with self.subTest(said=said):
                with self.assertRaises(queue.Stop) as stopped:
                    queue.run_checks(adopter.operator, remote="origin", base="main", head=head, checks=checks,
                                     tests=tests)
                self.assertEqual(stopped.exception.reason, "tests_refused")
                self.assertIn(said, stopped.exception.detail)
        self.assertEqual(self.named_runs(adopter), [])

    def test_a_retry_runs_whole_without_both_declarations_or_a_complete_list(self) -> None:
        decide = queue.Runner.narrowed_ids
        check = {"id": "suite", "report": self.DIRECT, "namedTests": ["run", "{ids}"]}
        found = {"failures": [{"id": "test_one"}], "totals": {"ran": 5, "failed": 1, "skipped": 0}}
        self.assertEqual(decide(check, {"state": "failed", "found": found}), ["test_one"])
        for name, check_change, entry_change in (
            ("no template", {"namedTests": None}, {}),
            # Past binding_errors, a template without a report still retries whole.
            ("no report", {"report": None}, {}),
            ("an unread report", {}, {"found": {"failures": [], "unread": "the check wrote no reports/suite.json"}}),
            ("no failure ids", {}, {"found": {"failures": [], "totals": {"ran": 5, "failed": 0, "skipped": 0}}}),
            ("more failures than listed", {}, {"found": {**found, "more": 1}}),
            ("a total above the listed", {}, {"found": {**found, "totals": {"ran": 5, "failed": 2, "skipped": 0}}}),
            ("a time-out", {}, {"state": "timed_out"}),
        ):
            with self.subTest(name=name):
                changed = {key: value for key, value in {**check, **check_change}.items() if value is not None}
                self.assertIsNone(decide(changed, {"state": "failed", "found": found, **entry_change}))
        # Through the queue, a check without the template retries whole, as before.
        adopter = self.named_adopter("test_one", "pass", template=False)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(self.named_runs(adopter), ["whole", "whole", "whole"])
        self.assertNotIn("only", self.journal(adopter, "check.retried")[0]["data"])
        self.assertStopped(results, "check_failed")

    def test_named_tests_are_checked_by_name_and_are_not_how_the_check_runs(self) -> None:
        adopter = self.visible_adopter([check_entry("suite", report=self.DIRECT)])
        binding = copy.deepcopy(adopter.binding)
        suite = binding["alwaysRun"][0]
        before = queue.check_definition(suite, binding)
        suite["namedTests"] = [PY, "tools/check.py", "{ids}"]
        self.assertEqual(queue.binding_errors(binding), [])
        self.assertEqual(queue.check_definition(suite, binding), before)
        for template, problem in (([PY, "tools/check.py"], "/alwaysRun: suite: namedTests must hold {ids} once"),
                                  ([PY, "{ids}", "{ids}"], "/alwaysRun: suite: namedTests must hold {ids} once"),
                                  ([], "/alwaysRun: suite: namedTests must hold {ids} once"),
                                  ([PY, ""], "/alwaysRun/0/namedTests/1")):
            with self.subTest(template=template):
                suite["namedTests"] = template
                self.assertTrue(any(error.startswith(problem) for error in queue.binding_errors(binding)),
                                queue.binding_errors(binding))
        suite["namedTests"] = [PY, "tools/check.py", "{ids}"]
        del suite["report"]
        self.assertIn("/alwaysRun: suite: namedTests needs a report, which shows the named tests ran; declare one or "
                      "drop namedTests", queue.binding_errors(binding))

    def test_a_passing_check_reads_no_report_and_one_not_ignored_leaves_the_checkout_dirty(self) -> None:
        adopter = self.reporting_adopter("pass", "test_alpha")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertNotIn("found", self.check_entry_of(results, "suite"))
        self.fresh()
        adopter = self.reporting_adopter("pass", "test_alpha", ignored=False)
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "dirty_checkout")

    def test_a_run_stopped_between_its_end_and_reading_its_report_reads_nothing_and_journals_nothing_more(self) -> None:
        def interrupt(runner: "queue.Runner", subject: str) -> None:
            seen.append(next(check["state"] for check in state_tool.read_state(runner.state_directory)["queue"][0]["checks"]
                             if check["id"] == "suite"))
            raise KeyboardInterrupt

        seen: list = []
        adopter = self.reporting_adopter("xml", "test_alpha")
        self.candidate(adopter)
        with self.assertRaises(KeyboardInterrupt):
            self.run_queue(adopter, "feature", seams={"before_report_read": interrupt})
        # The row still showed the check running when the seam ran: the stop landed between its end and the read.
        self.assertEqual(seen, ["running"])
        self.assertEqual(self.journal(adopter, "check.failed"), [])
        self.assertFalse(any("found" in check for check in adopter.item("feature")["checks"]))

        def supersede(runner: "queue.Runner", subject: str) -> None:
            state_tool.append_journal(runner.state_directory, kind="check.superseded", subject=subject, writer="runner",
                                      data={"base": {"ref": "main", "head": adopter.tip("main")},
                                            "head": runner.checked[subject], "by": 1, "phase": "checks"}, because=[1])

        self.fresh()
        adopter = self.reporting_adopter("xml", "test_alpha")
        self.candidate(adopter)
        document = self.run_queue(adopter, "feature", seams={"before_report_read": supersede})[-1].document()
        self.assertEqual(document["stop"]["reason"], "superseded", document["stop"])
        for kind in ("check.failed", "base.rerun.started", "candidate.stopped"):
            self.assertEqual(self.journal(adopter, kind), [], kind)

    def test_full_health_reports_are_checked_as_a_check_s_report_is_and_share_a_file_only_as_check_failures(self) -> None:
        binding = copy.deepcopy(self.visible_adopter([check_entry("suite")]).binding)
        direct = [{"check": "web", "path": "reports/all.json", "format": "check-failures/1"},
                  {"check": "api", "path": "reports/all.json", "format": "check-failures/1"}]
        binding["fullHealthReports"] = direct
        self.assertEqual(queue.binding_errors(binding), [])
        for reports, problem in (
            ([{"check": "web", "path": "../web.xml", "format": "junit"}],
             "/fullHealthReports: web: report path ../web.xml leaves the checkout"),
            ([{"check": "web", "path": "web.json", "format": "check-failures/1", "rerun": ["x", "{id}"]}],
             "/fullHealthReports: web: report rerun is for a junit report"),
            ([{"check": "web", "path": "web.xml", "format": "junit"}, {"check": "api", "path": "web.xml", "format": "junit"}],
             "/fullHealthReports: web and api: their reports are one file, web.xml; only a check-failures/1 file may "
             "hold several checks"),
            # Shared once its path is normalised.
            ([{"check": "web", "path": "web.xml", "format": "junit"}, {"check": "api", "path": "./web.xml", "format": "junit"}],
             "/fullHealthReports: web and api: their reports are one file, web.xml"),
            ([*direct, {"check": "lint", "path": "reports/all.json", "format": "junit"}],
             "/fullHealthReports: web, api and lint: their reports are one file, reports/all.json; only a "
             "check-failures/1 file may hold several checks"),
            ([{"check": "web", "path": "a.json", "format": "check-failures/1"},
              {"check": "web", "path": "b.json", "format": "check-failures/1"}],
             "/fullHealthReports: web is named twice; give each check one report"),
            ([{"check": "web", "path": "web.xml", "format": "tap"}], "/fullHealthReports/0/format"),
        ):
            with self.subTest(problem=problem):
                binding["fullHealthReports"] = reports
                self.assertTrue(any(error.startswith(problem) for error in queue.binding_errors(binding)),
                                queue.binding_errors(binding))
        # A check's own report keeps a file of its own, whatever its format.
        del binding["fullHealthReports"]
        binding["alwaysRun"] = [check_entry("one", report={"path": "out.json", "format": "check-failures/1"}),
                                check_entry("two", report={"path": "out.json", "format": "check-failures/1"})]
        self.assertIn("/alwaysRun: one and two: their reports are one file, out.json; give each check a report of its "
                      "own", queue.binding_errors(binding))

    def test_a_report_declaration_is_checked_by_name_and_is_not_how_the_check_runs(self) -> None:
        adopter = self.visible_adopter([check_entry("suite")])
        binding = copy.deepcopy(adopter.binding)
        suite = binding["alwaysRun"][0]
        self.assertEqual(queue.binding_errors(binding), [])
        before = queue.check_definition(suite, binding)
        suite["report"] = {"path": "reports/suite.xml", "format": "junit"}
        self.assertEqual(queue.binding_errors(binding), [])
        self.assertEqual(queue.check_definition(suite, binding), before)
        for report, problem in (({"path": "../suite.xml", "format": "junit"},
                                 "/alwaysRun: suite: report path ../suite.xml leaves the checkout"),
                                ({"path": "/tmp/suite.xml", "format": "junit"},
                                 "/alwaysRun: suite: report path /tmp/suite.xml leaves the checkout"),
                                ({"path": "suite.xml", "format": "tap"}, "/alwaysRun/0/report/format")):
            with self.subTest(report=report):
                suite["report"] = report
                self.assertTrue(any(error.startswith(problem) for error in queue.binding_errors(binding)),
                                queue.binding_errors(binding))
        # Two checks whose reports are one file, in one list or across the binding's lists, are named.
        suite["report"] = {"path": "out/suite.xml", "format": "junit"}
        binding["alwaysRun"].append(check_entry("other", cwd="out", report={"path": "suite.xml", "format": "junit"}))
        self.assertIn("/alwaysRun: suite and other: their reports are one file, out/suite.xml; give each check a report "
                      "of its own", queue.binding_errors(binding))
        binding["fallback"] = [binding["alwaysRun"].pop()]
        self.assertIn("/checks: suite and other: their reports are one file, out/suite.xml; give each check a report "
                      "of its own", queue.binding_errors(binding))
        # In one folder, each with a report of its own, they are valid.
        binding["fallback"][0].update(cwd=".", report={"path": "out/other.xml", "format": "junit"})
        self.assertEqual(queue.binding_errors(binding), [])

    def test_a_binding_with_a_bad_failure_pattern_or_flake_is_refused(self) -> None:
        for name, changes in (
            ("a pattern with no id group", {"checkOutput": {"failurePattern": "^FAIL: (\\S+)$"}}),
            ("a pattern that does not compile", {"checkOutput": {"failurePattern": "^FAIL: (?P<id>"}}),
            ("a flake test pattern that does not compile", {"flakes": [{"check": "a", "tests": ["("], "ref": "X"}]}),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter(changes)
                self.candidate(adopter)
                self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")

    def test_a_diff_check_reads_the_candidate_s_paths_and_its_base_re_run_only_those_the_base_has(self) -> None:
        area = KnownFailureTests.AREA
        adopter = KnownFailureTests.scoped_adopter(self, {area: "bad1\n"})
        # The candidate adds a path: its own run reads it, the base's re-run doesn't, and the failure there is new.
        self.candidate(adopter, {area: "bad1\nmore\n", "notes/added.txt": "bad9\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertIn("scoped (1 new, 1 already failing on the main line; failing notes/added.txt:bad9, "
                      "notes/area.txt:bad1; log ", document["stop"]["detail"])
        self.assertEqual([scope["paths"] for scope in KnownFailureTests.scopes(adopter)],
                         [["notes/added.txt", area], [area]])
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "scoped")
        self.assertEqual(row["preExisting"], {"count": 1, "ids": ["notes/area.txt:bad1"]})

    # A fixed check failing on each test its tree's notes/<id>.txt lists, on the base and the candidate alike, and
    # writing check-failures/1 at its second argument, which bounds its list at ten. "silent" fails naming nothing.
    LISTED = """
import json, pathlib, sys
name, report = sys.argv[1], pathlib.Path(sys.argv[2])
listing = pathlib.Path("notes/" + name + ".txt")
words = listing.read_text().split() if listing.exists() else []
failing = [word for word in words if word != "silent"]
for test in failing:
    print("FAIL: " + test + " boom")
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text(json.dumps({"version": "check-failures/1", "failures": [{"id": test} for test in failing],
                              "totals": {"ran": len(failing) + 1, "failed": len(failing), "skipped": 0}}))
sys.exit(1 if words else 0)
"""

    def test_a_base_re_run_failing_only_tests_the_candidate_didn_t_is_unrelated_and_breaks_nothing(self) -> None:
        listed = {"id": "suite", "argv": [PY, "tools/listed.py", "suite", "reports/suite.json"], "cwd": ".",
                  "reasons": ["suite"], "prerequisites": [],
                  "report": {"path": "reports/suite.json", "format": "check-failures/1"}}
        adopter = self.adopter({"alwaysRun": [listed], "checkOutput": FAILURE_OUTPUT})
        adopter.advance_base({"tools/listed.py": self.LISTED.lstrip(), ".gitignore": "reports/\n",
                              "notes/suite.txt": "test_b\n"})
        self.candidate(adopter, {"notes/suite.txt": "test_a\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        [finished] = journaled(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual([(result["check"], result["result"]) for result in finished["data"]["results"]],
                         [("suite", "unrelated")])
        self.assertEqual(journaled(adopter, "base.broken"), [])
        # The base's own failing tests stay on the row for the lead to read.
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual(row["baseRerun"]["failures"], ["test_b"])
        # Whatever the base fails beside the candidate's own test, or can't name completely, breaks it as before.
        eleven = lambda prefix: " ".join(f"{prefix}{number:02d}" for number in range(11)) + "\n"
        for name, base, candidate in (("shares a test", "test_a test_b\n", "test_a\n"),
                                      ("the base lists ten of eleven", eleven("test_b"), "test_a\n"),
                                      ("the candidate lists ten of eleven", "test_b\n", eleven("test_a")),
                                      ("the base names nothing", "silent\n", "test_a\n")):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter({"alwaysRun": [listed], "checkOutput": FAILURE_OUTPUT})
                adopter.advance_base({"tools/listed.py": self.LISTED.lstrip(), ".gitignore": "reports/\n",
                                      "notes/suite.txt": base})
                self.candidate(adopter, {"notes/suite.txt": candidate})
                document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
                self.assertNotIn("unrelated", [result["result"] for entry in journaled(adopter, "base.rerun.finished")
                                               for result in entry["data"]["results"]])
                [broken] = journaled(adopter, "base.broken")
                self.assertEqual(broken["data"]["detail"], document["stop"]["detail"])
                if name == "shares a test":
                    # The break names the base's failing tests and its log, as check.failed names the candidate's.
                    self.assertIn("suite (failing test_a, test_b; log logs/", document["stop"]["detail"])


class KnownFailureTests(MergeQueueTestCase):
    """A check the base itself fails, declared by the lead at a base head: a candidate whose only failures of it are the
    declared tests passes as a known failure on the main line, never as a flake, until the base moves other than by a
    landing that didn't pass the check."""

    # Each fails on the tests its tree's notes/<id>.txt lists, which no argv element names, so a base re-run judges it.
    SUITE = check_entry("suite", "--fails-listed")
    LINT = check_entry("lint", "--fails-listed")

    def known_adopter(self, checks: list[dict], **more: object) -> Adopter:
        return self.adopter({"alwaysRun": checks, "checkOutput": FAILURE_OUTPUT, **more})

    def journal(self, adopter: Adopter, kind: str) -> list[dict]:
        return journaled(adopter, kind)

    def declare(self, adopter: Adopter, check: str, tests: list[str], repair: str = "FIX-1") -> dict:
        """Declare a known failure at the base head as lead-known-failure does: the lead's decision, then the
        declaration naming it, replacing one for the same check at that head."""
        head = adopter.tip("main")
        decision = state_tool.append_journal(adopter.state, kind="decision.recorded",
                                             data={"text": f"{check} is known to fail on main", "why": "the base fails it"})
        known = {"baseHead": head, "check": check, "tests": tests, "repair": repair, "reason": "the base fails it",
                 "decision": decision["id"]}
        adopter.lead_write(lambda state: state_tool.patch(
            adopter.state, writer="lead", version=state["version"],
            changes={"knownFailures": [*[entry for entry in state.get("knownFailures", [])
                                         if entry["baseHead"] == head and entry["check"] != check], known]}))
        return decision

    def known(self, adopter: Adopter) -> list[dict]:
        return state_tool.read_state(adopter.state).get("knownFailures", [])

    def assertMerged(self, results: list) -> dict:
        document = results[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        return document

    def checked(self, results: list) -> dict:
        """The check run's own result document, whose checks say how each one ended."""
        return {entry["id"]: entry for entry in
                next(result.document() for result in results if result.document()["subcommand"] == "check")["checks"]}

    def test_a_candidate_failing_only_the_declared_tests_merges_and_the_declaration_follows_its_landing(self) -> None:
        adopter = self.known_adopter([self.SUITE])
        adopter.advance_base({"notes/suite.txt": "test_known_one\ntest_known_two\n"})
        decision = self.declare(adopter, "suite", ["test_known_.*"])
        # A declaration for a check no run selects moves with every landing too.
        unrun = self.declare(adopter, "e2e", ["test_e2e"], repair="FIX-3")
        self.candidate(adopter, {"notes/feature.txt": "feature\n"})
        results = self.run_queue(adopter, "feature")
        self.assertMerged(results)
        [excused] = self.journal(adopter, "check.excused")
        self.assertFacts(excused, "check.excused", {"check": "suite", "tests": ["test_known_one", "test_known_two"],
                                                    "repair": "FIX-1", "onBase": False}, because=[decision])
        self.assertEqual(excused["subject"], "feature")
        # Not a failure, not a retry, and nothing re-run on the base: no wait wakes on it.
        for kind in ("check.failed", "check.retried", "base.rerun.started"):
            self.assertEqual(self.journal(adopter, kind), [], kind)
        entry = self.checked(results)["suite"]
        self.assertEqual((entry["state"], entry["known"]), ("failed", "FIX-1"))
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual((row["state"], row["known"], row["failures"]), ("failed", "FIX-1", ["test_known_one", "test_known_two"]))
        words = state_tool.journal_words.words(excused)
        self.assertEqual(words, {"head": "suite failed only where it is known to fail",
                                 "line": "Known on the main line: test_known_one and test_known_two; tracked at FIX-1"})
        self.assertNotIn("flak", json.dumps(words).lower())
        # The landing excused the check, so its declaration stands at the merged head, as does the one no run read.
        merged = adopter.tip("main")
        self.assertEqual(self.known(adopter), [
            {"baseHead": merged, "check": "suite", "tests": ["test_known_.*"], "repair": "FIX-1",
             "reason": "the base fails it", "decision": decision["id"]},
            {"baseHead": merged, "check": "e2e", "tests": ["test_e2e"], "repair": "FIX-3", "reason": "the base fails it",
             "decision": unrun["id"]}])
        self.assertEqual(state_tool.state_errors(state_tool.read_state(adopter.state)), [])
        # So the next candidate failing only the same tests merges too, with its own check.excused.
        self.candidate(adopter, {"notes/next.txt": "next\n"}, name="next-feature")
        self.assertMerged(self.run_queue(adopter, "next-feature"))
        self.assertEqual([entry["subject"] for entry in self.journal(adopter, "check.excused")], ["feature", "next-feature"])
        # The base moves any other way: the declarations stand at a head that is no longer the base, and nothing reads
        # them, so a candidate failing the same tests stops, and the base, failing them too, is broken.
        adopter.advance_base({"docs/moved.txt": "moved\n"})
        self.candidate(adopter, {"notes/after.txt": "after\n"}, name="after-move")
        self.assertStopped(self.run_queue(adopter, "after-move"), "base_broken")
        self.assertEqual(len(self.journal(adopter, "check.excused")), 2)

    def test_a_landing_that_passes_a_declared_check_lapses_its_declaration_and_keeps_the_others(self) -> None:
        adopter = self.known_adopter([self.SUITE, self.LINT])
        adopter.advance_base({"notes/suite.txt": "test_known\n", "notes/lint.txt": "lint_known\n"})
        suite = self.declare(adopter, "suite", ["test_known"])
        self.declare(adopter, "lint", ["lint_known"], repair="FIX-2")
        # lint's repair lands, excused on suite: the repair arriving lapses lint's declaration alone.
        self.candidate(adopter, {"notes/lint.txt": ""}, name="lint-repair")
        self.assertMerged(self.run_queue(adopter, "lint-repair"))
        self.assertEqual(self.known(adopter), [{"baseHead": adopter.tip("main"), "check": "suite", "tests": ["test_known"],
                                                "repair": "FIX-1", "reason": "the base fails it", "decision": suite["id"]}])
        # A candidate failing lint_known again finds no declaration: it is re-run on a base that passes it, and stops.
        self.candidate(adopter, {"notes/lint.txt": "lint_known\n"}, name="lint-again")
        document = self.assertStopped(self.run_queue(adopter, "lint-again"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual([entry["data"]["check"] for entry in self.journal(adopter, "check.excused")], ["suite", "suite"])

    def test_a_new_failure_beside_a_declared_one_stops_the_candidate_and_the_base_rerun_reads_it_known(self) -> None:
        adopter = self.known_adopter([self.SUITE])
        adopter.advance_base({"notes/suite.txt": "test_known\n"})
        decision = self.declare(adopter, "suite", ["test_known"])
        # The new failure's id holds the declared one: a declared pattern matches an id in full, never a part of it.
        self.candidate(adopter, {"notes/suite.txt": "test_known\ntest_known_extra\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        [failed] = self.journal(adopter, "check.failed")
        self.assertEqual(failed["data"]["failing"], ["test_known", "test_known_extra"])
        # The base fails only what is declared: a known failure there too, so the base reads as passing.
        [excused] = self.journal(adopter, "check.excused")
        self.assertFacts(excused, "check.excused", {"check": "suite", "tests": ["test_known"], "repair": "FIX-1",
                                                    "onBase": True}, because=[decision])
        self.assertEqual(state_tool.journal_words.words(excused)["head"], "suite fails on the main line as it is known to")
        rerun = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")["baseRerun"]
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual({key: finished["data"][key] for key in ("verdict", "results")},
                         {"verdict": "candidate_failed", "results": [{"check": "suite", "result": "known", "log": rerun["log"]}]})
        self.assertEqual(rerun["failures"], ["test_known"])

    def test_a_failure_the_base_has_beyond_its_declared_ones_stops_the_queue_as_base_broken(self) -> None:
        adopter = self.known_adopter([self.SUITE])
        adopter.advance_base({"notes/suite.txt": "test_known\ntest_other\n"})
        self.declare(adopter, "suite", ["test_known"])
        self.candidate(adopter, {"notes/feature.txt": "feature\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertEqual(self.journal(adopter, "check.excused"), [])

    def test_a_base_rerun_that_timed_out_or_lists_too_few_is_never_excused(self) -> None:
        more = json.dumps({"version": "check-failures/1", "failures": [{"id": "test_known"}], "more": 1,
                           "totals": {"ran": 20, "failed": 2, "skipped": 0}})
        for name, check in (
                ("a timed-out run", check_entry("suite", "--hang-always", "test_known", timeoutSeconds=2)),
                ("a report with more than it lists", check_entry("suite", "--says-always", more, "FAIL: test_known boom",
                                                                 report={"path": "reports/suite.json",
                                                                         "format": "check-failures/1"}))):
            with self.subTest(name):
                self.fresh()
                adopter = self.known_adopter([check])
                adopter.advance_base({".gitignore": "reports/\n"})
                self.declare(adopter, "suite", ["test_known"])
                self.candidate(adopter, {"notes/feature.txt": "feature\n"})
                # The base re-run names only the declared test, yet can't be excused. A timed-out one reached no
                # verdict, so the candidate goes back; the other is broken.
                reason = "base_rerun_stopped" if name == "a timed-out run" else "base_broken"
                document = self.assertStopped(self.run_queue(adopter, "feature"), reason)
                self.assertEqual(document["stop"]["queueStopped"], reason == "base_broken")
                self.assertEqual(self.journal(adopter, "check.excused"), [])

    def test_only_a_complete_list_of_declared_failures_is_excused_and_its_dependants_run(self) -> None:
        def report(failures: list[str], more: int, failed: int) -> str:
            return json.dumps({"version": "check-failures/1", "failures": [{"id": name} for name in failures],
                               "more": more, "totals": {"ran": 20, "failed": failed, "skipped": 0}})

        def says(cid: str, written: str, *lines: str, declared: bool = True) -> dict:
            more = {"report": {"path": f"reports/{cid}.json", "format": "check-failures/1"}} if declared else {}
            return check_entry(cid, "--report-says", f"reports/{cid}.json", written, *lines, **more)

        def junit(cid: str) -> dict:
            return check_entry(cid, "--junit", f"reports/{cid}.xml", "xml", "test_known",
                               report={"path": f"reports/{cid}.xml", "format": "junit"})

        ten = [f"test_known_{number}" for number in range(10)]
        checks = [
            # 11 failures: the 10 listed are all declared, and 1 is counted in more.
            says("listed-ten", report(ten, 1, 11)),
            # One failure listed, declared, with more 0 and totals.failed 2.
            says("short-total", report(["test_known"], 0, 2)),
            # A declared failure beside a crashed unit, named on its ERROR line.
            says("crashed", "-", "FAIL: test_known boom", "ERROR: tests.test_crashed", declared=False),
            # A failing check whose declared report reads with no failure, or can't be read: the pattern's ids don't count.
            says("empty", report([], 0, 0), "FAIL: test_known boom"),
            says("unread", "not a report", "FAIL: test_known boom"),
            # A failing check whose output names no test at all.
            says("silent", "-", declared=False),
            # A timed-out run, though the test it named is declared.
            check_entry("timed", "--fail-then-hang", "test_known", timeoutSeconds=2),
            # A known failure beside a flaky one.
            says("flaky", "-", "FAIL: test_known boom", "FAIL: test_flaky boom", declared=False),
            # One source of ids: a JUnit report's ids, never the failure pattern's.
            junit("pattern-ids"),
            junit("report-ids"),
            # A check that needs the excused one runs.
            check_entry("after", prerequisites=["report-ids"]),
        ]
        adopter = self.adopter({"alwaysRun": checks, "flakes": [{"check": "flaky", "tests": ["test_flaky"], "ref": "FL-1"}],
                                "checkOutput": {"failurePattern": r"^(?:FAIL|ERROR): (?P<id>\S+)(?: (?P<message>.*))?$"}})
        adopter.advance_base({".gitignore": "reports/\n"})
        for cid in ("listed-ten", "short-total", "empty", "unread", "timed"):
            self.declare(adopter, cid, ["test_known.*"])
        self.declare(adopter, "crashed", ["test_known"])
        self.declare(adopter, "silent", [".*"])
        self.declare(adopter, "flaky", ["test_known"])
        self.declare(adopter, "pattern-ids", ["pattern-test_known"])
        excusing = self.declare(adopter, "report-ids", [r"suite\.test_known"])
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        document = self.assertStopped(results, "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        [excused] = self.journal(adopter, "check.excused")
        self.assertFacts(excused, "check.excused", {"check": "report-ids", "tests": ["suite.test_known"], "repair": "FIX-1",
                                                    "onBase": False}, because=[excusing])
        ended = {cid: (entry["state"], entry.get("known")) for cid, entry in self.checked(results).items()}
        # A check that needs the excused one isn't skipped behind it.
        self.assertEqual(ended, {"listed-ten": ("failed", None), "short-total": ("failed", None), "crashed": ("failed", None),
                                 "empty": ("failed", None), "unread": ("failed", None), "silent": ("failed", None),
                                 "timed": ("timed_out", None), "flaky": ("failed", None), "pattern-ids": ("failed", None),
                                 "report-ids": ("failed", "FIX-1"), "after": ("passed", None), "unit": ("passed", None)})
        self.assertEqual(self.journal(adopter, "check.retried"), [])
        self.assertEqual(sorted(entry["data"]["check"] for entry in self.journal(adopter, "check.failed")),
                         sorted(set(ended) - {"report-ids", "after", "unit"}))
        Draft202012Validator(schema("merge-queue-result")).validate(document)

    def test_a_landing_keeps_a_declaration_the_lead_made_at_the_merged_head(self) -> None:
        # The lead read the remote base after the forge merged and before the runner's write: its declaration stands,
        # and the one moved from the old head for the same check doesn't replace it.
        old, merged = "a" * 40, "b" * 40

        def known(head: str, check: str, repair: str) -> dict:
            return {"baseHead": head, "check": check, "tests": ["test_known"], "repair": repair, "reason": "r"}

        current = {"knownFailures": [known(old, "suite", "OLD"), known(merged, "suite", "NEW"), known(old, "lint", "L")]}
        landed = queue.Runner.known_after_landing(current, old, merged, {})
        self.assertEqual(landed, {"knownFailures": [known(merged, "suite", "NEW"), known(merged, "lint", "L")]})
        self.assertTrue(state_tool.landed_known(current["knownFailures"], landed["knownFailures"]))
        # One at a head the base has left lapses, whatever the landing ran; one whose check the landed row reused from
        # a passing run lapses, as a run that passed it does; one it excused, skipped or never ran moves on.
        current = {"knownFailures": [known("c" * 40, "stale", "S"), known(old, "reused", "R"), known(old, "excused", "E"),
                                     known(old, "skipped", "K"), known(old, "unrun", "U")]}
        rows = {"stale": {"state": "failed"}, "reused": {"state": "reused"}, "excused": {"state": "failed", "known": "E"},
                "skipped": {"state": "skipped"}}
        self.assertEqual(queue.Runner.known_after_landing(current, old, merged, rows), {"knownFailures": [
            known(merged, "excused", "E"), known(merged, "skipped", "K"), known(merged, "unrun", "U")]})

    def test_an_excused_guard_lets_the_run_go_on(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("always")], "checkOutput": FAILURE_OUTPUT, "selection": {
            "lead": True, "catalogue": [check_entry("guard", "--fails-listed"), check_entry("focused", "src/app.txt")],
            "guards": ["guard"]}})
        adopter.advance_base({"notes/guard.txt": "test_known\n"})
        self.declare(adopter, "guard", ["test_known"])
        self.candidate(adopter)
        # The lead's selection, as its select command writes it; the binding's guard joins it.
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        binding = adopter.root / "binding.json"
        binding.write_text(json.dumps(adopter.binding), encoding="utf-8")
        selected = subprocess.run(
            [PY, "-B", str(SCRIPTS / "delivery_state.py"), "--dir", str(adopter.state), "select", "--subject", "feature",
             "--binding", str(binding), "--head", adopter.item("feature")["head"], "--checks", "focused",
             "--reason", "the lead's reason", "--repo", str(adopter.operator)], capture_output=True, text=True, check=False)
        self.assertEqual(selected.returncode, 0, selected.stdout + selected.stderr)
        results = self.run_queue(adopter, "feature")
        self.assertMerged(results)
        self.assertEqual({cid: (entry["state"], entry.get("known")) for cid, entry in self.checked(results).items()},
                         {"guard": ("failed", "FIX-1"), "focused": ("passed", None), "always": ("passed", None)})

    # A diff-scoped check: it reads the paths its {scopeFile} lists, NUL-terminated, and fails once for each word
    # starting "bad" in each listed file the tree has, as <path>:<word>. It notes each run's scope, and with a second
    # argument writes check-failures/1 there, which bounds its list at ten.
    SCOPED = """
import json, os, pathlib, sys
args = sys.argv[1:]
paths = [path for path in pathlib.Path(args[0]).read_bytes().decode().split("\\0") if path]
with open(os.environ["MQ_LOG"] + ".scopes", "a") as log:
    log.write(json.dumps({"file": args[0], "cwd": os.getcwd(), "paths": paths}) + "\\n")
failing = [path + ":" + word for path in paths if pathlib.Path(path).is_file()
           for word in pathlib.Path(path).read_text().split() if word.startswith("bad")]
for name in failing:
    print("FAIL: " + name + " boom")
if len(args) > 1:
    report = pathlib.Path(args[1])
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({"version": "check-failures/1", "failures": [{"id": name} for name in failing],
                                  "totals": {"ran": len(failing) + 1, "failed": len(failing), "skipped": 0}}))
sys.exit(1 if failing else 0)
"""
    AREA = "notes/area.txt"

    @classmethod
    def scoped_adopter(cls, case: MergeQueueTestCase, base: dict[str, str], *, report: bool = False,
                       more: tuple[dict, ...] = (), **declared: object) -> Adopter:
        """An adopter whose one alwaysRun check, scoped, is diff-scoped, with ``base`` committed on main."""
        argv = [PY, "tools/scoped.py", "{scopeFile}", *(["reports/scoped.json"] if report else [])]
        scoped = {"id": "scoped", "argv": argv, "cwd": ".", "reasons": ["scoped"], "prerequisites": [], "scope": "diff",
                  **({"report": {"path": "reports/scoped.json", "format": "check-failures/1"}} if report else {}),
                  **declared}
        adopter = case.adopter({"alwaysRun": [scoped, *more], "checkOutput": FAILURE_OUTPUT})
        adopter.advance_base({"tools/scoped.py": cls.SCOPED.lstrip(), ".gitignore": "reports/\n", **base})
        return adopter

    @staticmethod
    def scopes(adopter: Adopter) -> list[dict]:
        """Each run of the scoped check, in order: its scope file, its folder and the paths it read, less the
        fixture's postSync output, which every synced head changes and the base has once one lands."""
        noted = Path(str(adopter.log) + ".scopes")
        runs = [json.loads(line) for line in noted.read_text().splitlines()] if noted.exists() else []
        return [{**run, "paths": [path for path in run["paths"] if path != "notes/fingerprint.txt"]} for run in runs]

    @staticmethod
    def rerun_result(entry: dict) -> dict:
        [result] = entry["data"]["results"]
        return {key: value for key, value in result.items() if key != "log"}

    def test_a_diff_check_failing_only_where_the_main_line_does_merges_a_new_failure_stops_and_strict_stops(self) -> None:
        adopter = self.scoped_adopter(self, {self.AREA: "bad1 bad2\n", "notes/clean.txt": "fine\n"})
        self.candidate(adopter, {self.AREA: "bad1 bad2\nfine\n"})
        self.assertMerged(self.run_queue(adopter, "feature"))
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["verdict"], "pre_existing")
        self.assertEqual(self.rerun_result(finished),
                         {"check": "scoped", "result": "pre_existing", "new": 0, "preExisting": 2})
        for kind in ("base.broken", "candidate.stopped"):
            self.assertEqual(self.journal(adopter, kind), [], kind)
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "scoped")
        self.assertEqual((row["state"], row["preExisting"]),
                         ("failed", {"count": 2, "ids": ["notes/area.txt:bad1", "notes/area.txt:bad2"]}))
        self.assertEqual(state_tool.state_errors(state_tool.read_state(adopter.state)), [])
        # Its base failure is over the candidate's paths, so it says nothing of the base at large: no baseReruns.
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])
        # The candidate's run and the base's re-run each read the candidate's one path, from a file outside the
        # checkout they ran in.
        scopes = self.scopes(adopter)
        self.assertEqual([scope["paths"] for scope in scopes], [[self.AREA], [self.AREA]])
        for scope in scopes:
            self.assertFalse(Path(scope["file"]).resolve().is_relative_to(Path(scope["cwd"]).resolve()), scope)
        # A new failure beside them stops the candidate, naming it first and counting the rest.
        self.candidate(adopter, {self.AREA: "bad1 bad3 bad2\n"}, name="new-failure")
        document = self.assertStopped(self.run_queue(adopter, "new-failure"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("scoped (1 new, 2 already failing on the main line; failing notes/area.txt:bad3, "
                      "notes/area.txt:bad1, notes/area.txt:bad2; log ", document["stop"]["detail"])
        new = self.journal(adopter, "base.rerun.finished")[-1]
        self.assertEqual(new["data"]["verdict"], "candidate_failed")
        self.assertEqual(self.rerun_result(new), {"check": "scoped", "result": "pre_existing", "new": 1, "preExisting": 2})
        # strict stops a candidate that fails only where the main line does. Twelve failures, all already on the
        # main line: the row counts them all and names the first ten.
        twelve = " ".join(f"bad{number:02d}" for number in range(12))
        binding = json.loads(json.dumps(adopter.binding))
        binding["alwaysRun"][0]["preExisting"] = "strict"
        adopter.advance_base({".agents/orchestration.json": json.dumps(binding, indent=2) + "\n", self.AREA: twelve + "\n"})
        self.candidate(adopter, {self.AREA: twelve + "\nstrict\n"}, name="strict")
        document = self.assertStopped(self.run_queue(adopter, "strict"), "check_failed")
        self.assertIn("scoped (0 new, 12 already failing on the main line; failing notes/area.txt:bad00, ",
                      document["stop"]["detail"])
        row = next(check for check in adopter.item("strict")["checks"] if check["id"] == "scoped")
        self.assertEqual(row["preExisting"], {"count": 12, "ids": [f"notes/area.txt:bad{number:02d}" for number in range(10)]})
        self.assertEqual(self.journal(adopter, "base.rerun.finished")[-1]["data"]["verdict"], "pre_existing")
        self.assertEqual(self.journal(adopter, "base.broken"), [])

    def test_a_diff_check_compares_only_complete_lists_and_never_breaks_the_base(self) -> None:
        eleven = " ".join(f"bad{number:02d}" for number in range(11))
        other = "notes/other.txt"
        adopter = self.scoped_adopter(self, {self.AREA: eleven + "\n", other: "bad01 bad02\n",
                                             "notes/clean.txt": "fine\n"}, report=True)

        def judged(name: str) -> dict:
            """The candidate stopped, its base re-run's one result, and no pre-existing count on its row."""
            document = self.assertStopped(self.run_queue(adopter, name), "check_failed")
            self.assertFalse(document["stop"]["queueStopped"])
            finished = self.journal(adopter, "base.rerun.finished")[-1]
            self.assertEqual(finished["data"]["verdict"], "candidate_failed")
            self.assertNotIn("preExisting", next(check for check in adopter.item(name)["checks"]
                                                 if check["id"] == "scoped"))
            return self.rerun_result(finished)

        # The candidate's list is complete and the base's report lists ten of eleven: nothing is pre-existing, and the
        # base failing too breaks nothing.
        self.candidate(adopter, {self.AREA: "bad00\n"})
        self.assertEqual(judged("feature"), {"check": "scoped", "result": "failed"})
        # The other way about: the base's list is complete, and the candidate's report lists ten of eleven.
        self.candidate(adopter, {other: eleven + "\n"}, name="incomplete")
        self.assertEqual(judged("incomplete"), {"check": "scoped", "result": "failed"})
        # Both complete, sharing no failure: the base's failures are its own, not the candidate's.
        self.candidate(adopter, {other: "bad99\n"}, name="disjoint")
        self.assertEqual(judged("disjoint"), {"check": "scoped", "result": "failed"})
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        # The base passes the candidate's path: the failure is the candidate's.
        self.candidate(adopter, {"notes/clean.txt": "bad1\n"}, name="clean")
        self.assertStopped(self.run_queue(adopter, "clean"), "check_failed")
        passed = self.journal(adopter, "base.rerun.finished")[-1]
        self.assertEqual((passed["data"]["verdict"], self.rerun_result(passed)),
                         ("candidate_failed", {"check": "scoped", "result": "passed"}))

    def test_a_fixed_check_failing_for_real_beside_a_pre_existing_diff_check_stops_the_candidate(self) -> None:
        adopter = self.scoped_adopter(self, {self.AREA: "bad1\n"}, more=(check_entry("fixed", "--fail-with", "test_real"),))
        self.candidate(adopter, {self.AREA: "bad1\nfine\n", "src/app.txt": "app two\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertIn("fixed (failing test_real; log ", document["stop"]["detail"])
        finished = self.journal(adopter, "base.rerun.finished")[-1]
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual({result["check"]: result["result"] for result in finished["data"]["results"]},
                         {"fixed": "passed", "scoped": "pre_existing"})
        self.assertEqual(self.journal(adopter, "candidate.merged"), [])
        self.assertEqual(self.journal(adopter, "base.broken"), [])

    def test_a_pre_existing_diff_check_another_check_needs_stops_since_its_dependants_were_skipped(self) -> None:
        adopter = self.scoped_adopter(self, {self.AREA: "bad1\n"}, more=(check_entry("needs", prerequisites=["scoped"]),))
        self.candidate(adopter, {self.AREA: "bad1\nfine\n"})
        results = self.run_queue(adopter, "feature")
        self.assertStopped(results, "check_failed")
        self.assertEqual(self.checked(results)["needs"]["state"], "skipped")
        self.assertEqual(self.journal(adopter, "base.rerun.finished")[-1]["data"]["verdict"], "pre_existing")
        self.assertEqual(self.journal(adopter, "base.broken"), [])


    # A test of a real module the candidate's tree has, failing only with the candidate's change; the base passes.
    FLAKY = "tests.test_flaky.Case.test_a"
    FLAKY_BASE = {"tests/test_flaky.py": "# the flaky test's module\n", "src/reads/input.txt": "read\n"}
    READERS = {"lead": True, "catalogue": [check_entry("tests.test_flaky")],
               "readers": [{"paths": ["src/reads/**"], "checks": ["tests.test_flaky"]}]}

    def flaky_adopter(self, check: dict | None = None) -> Adopter:
        adopter = self.known_adopter([check or check_entry("suite", "--fail-with", self.FLAKY)], selection=self.READERS)
        adopter.advance_base(self.FLAKY_BASE)
        return adopter

    def declare_flake(self, adopter: Adopter, *tests: str, ref: str = "FLAKE-1") -> None:
        """Declare a live flake at the base head as lead-flake does, with --test for each pattern given."""
        flake = {"baseHead": adopter.tip("main"), "check": "suite", "ref": ref, **({"tests": list(tests)} if tests else {})}
        adopter.lead_write(lambda state: state_tool.patch(adopter.state, writer="lead", version=state["version"],
                                                          changes={"liveFlakes": [flake]}))

    def test_a_candidate_failing_only_a_known_flake_it_doesnt_touch_merges_with_no_retry(self) -> None:
        adopter = self.flaky_adopter()
        self.declare_flake(adopter, r"tests\.test_flaky\.Case\.test_a")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertMerged(results)
        [excused] = self.journal(adopter, "check.excused")
        [started] = self.journal(adopter, "check.started")
        # The run it belongs to is its cause: no lead decision declared a flake.
        self.assertFacts(excused, "check.excused", {"check": "suite", "tests": [self.FLAKY], "flake": ["FLAKE-1"],
                                                    "onBase": False}, because=[started])
        self.assertEqual(state_tool.journal_words.words(excused), {
            "head": "suite failed only where it is known to fail",
            "line": f"Known flakes: {self.FLAKY}; tracked at FLAKE-1"})
        self.assertEqual(self.journal(adopter, "check.retried"), [])
        self.assertEqual(self.journal(adopter, "base.rerun.started"), [])
        self.assertEqual(self.journal(adopter, "check.failed"), [])
        row = self.checked(results)["suite"]
        self.assertEqual((row["state"], row["flake"]), ("failed", ["FLAKE-1"]))
        row = next(check for check in adopter.item("feature")["checks"] if check["id"] == "suite")
        self.assertEqual((row["state"], row["flake"], row["failures"]), ("failed", ["FLAKE-1"], [self.FLAKY]))

    def test_a_known_flake_s_deny_side_retries_as_today_and_stops_when_the_retry_fails(self) -> None:
        exact = r"tests\.test_flaky\.Case\.test_a"
        for name, tests, files, retried in (
                ("a whole-check declaration", (), {}, True),
                ("the candidate changes the test's module", (exact,), {"tests/test_flaky.py": "# changed\n"}, True),
                ("the candidate changes a path its readers name", (exact,), {"src/reads/input.txt": "changed\n"}, True),
                ("no declaration matches the failure", (r"tests\.test_flaky\.Case\.test_b",), {}, False)):
            with self.subTest(name):
                self.fresh()
                adopter = self.flaky_adopter()
                self.declare_flake(adopter, *tests)
                self.candidate(adopter, {"src/app.txt": "app two\n", **files})
                self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
                self.assertEqual(self.journal(adopter, "check.excused"), [])
                self.assertEqual(len(self.journal(adopter, "check.retried")), 1 if retried else 0)
                self.assertEqual(self.journal(adopter, "candidate.merged"), [])

    def test_a_flake_declared_at_a_base_head_the_base_has_left_excuses_nothing(self) -> None:
        adopter = self.flaky_adopter()
        self.declare_flake(adopter, r"tests\.test_flaky\.Case\.test_a")
        adopter.advance_base({"docs/base.txt": "the base moved on\n"})
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.excused"), [])
        self.assertEqual(self.journal(adopter, "check.retried"), [])

    def test_a_declared_flake_in_an_incomplete_list_is_not_excused(self) -> None:
        listed = [f"tests.test_flaky.Case.test_{n}" for n in range(10)]
        report = json.dumps({"version": "check-failures/1", "failures": [{"id": name} for name in listed],
                             "totals": {"ran": 40, "failed": 11, "skipped": 0}})
        adopter = self.flaky_adopter(check_entry("suite", "--report-says", "reports/suite.json", report,
                                                 *(f"FAIL: {name} boom" for name in listed),
                                                 report={"path": "reports/suite.json", "format": "check-failures/1"}))
        self.declare_flake(adopter, r"tests\.test_flaky\..*")
        self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertEqual(self.journal(adopter, "check.excused"), [])

    def test_a_base_rerun_failing_only_known_flakes_reads_as_the_base_passing(self) -> None:
        # The candidate fails for real on a test it changes, so its failure holds; the base fails only the flake.
        both = r"tests\.test_flaky\.Case\.test_a"
        adopter = self.flaky_adopter(check_entry("suite", "--fails-listed"))
        adopter.advance_base({"notes/suite.txt": f"{self.FLAKY}\n"})
        self.declare_flake(adopter, both)
        self.candidate(adopter, {"tests/test_flaky.py": "# changed\n"})
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        finished = self.journal(adopter, "base.rerun.finished")[-1]
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual([result["result"] for result in finished["data"]["results"]], ["known"])
        [excused] = self.journal(adopter, "check.excused")
        self.assertEqual(excused["data"], {"check": "suite", "tests": [self.FLAKY], "flake": ["FLAKE-1"], "onBase": True})
        # The candidate touches the test, so its own failure is retried as today; the base's is excused unretried.
        self.assertEqual([entry["data"]["onBase"] for entry in self.journal(adopter, "check.retried")], [False])
        self.assertEqual(self.journal(adopter, "base.broken"), [])

class StoppedBaseRerunTests(MergeQueueTestCase):
    """A base re-run that was stopped says nothing of the base: the candidate is checked again, once a pair of heads."""

    # Its checks wait on real processes and signals within bounds a busy machine can make miss.
    run_quietly = True

    FLAKES = [{"check": "stop", "tests": ["test_launcher_.*"], "ref": "FLAKE-9"}]

    def stoppable(self, how: str, armed: int = 1) -> Adopter:
        adopter = self.adopter({"alwaysRun": [check_entry("stop", "--stoppable", how)], "checkOutput": FAILURE_OUTPUT,
                                **({"flakes": self.FLAKES} if how == "flake" else {})})
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        self.arm(adopter, armed)
        return adopter

    @staticmethod
    def arm(adopter: Adopter, stops: int) -> None:
        Path(str(adopter.log) + ".armed").write_text(str(stops))

    @contextlib.contextmanager
    def stopping(self, adopter: Adopter, signum: int = signal.SIGTERM, stops: int = 1) -> Iterator[list[int]]:
        """Signal each armed base run by the pid it wrote, from beside the queue, as a lead stopping a check does."""
        done = threading.Event()
        signalled: list[int] = []

        # A run stopped before this one wrote its file already: only the runs from here on are signalled.
        seen = {path.name for path in adopter.log.parent.glob(adopter.log.name + ".pid-*")}

        def watch() -> None:
            while not done.is_set() and len(signalled) < stops:
                for path in sorted(adopter.log.parent.glob(adopter.log.name + ".pid-*")):
                    if path.name.endswith(".tmp") or path.name in seen:
                        continue
                    seen.add(path.name)
                    pid = int(path.read_text())
                    os.kill(pid, signum)
                    signalled.append(pid)
                time.sleep(0.02)

        watcher = threading.Thread(target=watch)
        watcher.start()
        try:
            yield signalled
        finally:
            done.set()
            watcher.join(30)

    def serve(self, adopter: Adopter) -> list:
        return queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)

    @staticmethod
    def hand_off_again(adopter: Adopter, head: str) -> None:
        """The lane hands the candidate off again through the tool, which puts it back at queued."""
        state = state_tool.read_state(adopter.state)
        if not state["lanes"]:
            lanes = [{"id": "lane-1", "title": "Lane 1", "focus": "", "state": "working", "waitingOn": None,
                      "since": state_tool.now()}]
            state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={"lanes": lanes})
        state_tool.handoff(adopter.state, lane="lane-1", subject="feature", head=head, change_request="cr")

    def journal(self, adopter: Adopter, kind: str) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == kind]

    def assert_put_back(self, adopter: Adopter, document: dict, why: str) -> None:
        """The stop said nothing of the base: no verdict on the record, no broken base, the candidate queued again."""
        self.assertEqual(document["stop"]["reason"], "base_rerun_stopped", document["stop"])
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("queued again", document["stop"]["detail"])
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        [started] = self.journal(adopter, "base.rerun.started")
        self.assertEqual(stopped["subject"], "feature")
        self.assertFacts(stopped, "base.rerun.stopped", {
            "base": {"ref": "main", "head": adopter.tip("main")}, "seconds": stopped["data"]["seconds"], "why": why,
            "head": adopter.item("feature")["head"]}, because=[started])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(self.journal(adopter, "candidate.stopped"), [])
        self.assertEqual(self.journal(adopter, "base.rerun.finished"), [])
        state = state_tool.read_state(adopter.state)
        self.assertEqual(state["meta"].get("baseReruns") or [], [])
        self.assertEqual(state_tool.base_rerun_notices(state, ["stop"], adopter.tip("main"))[0], [])
        self.assertIsNone(state["meta"]["checking"]["now"])
        self.assertFalse(state_tool.base_awaits_repair(state_tool.read_journal(adopter.state)))

    def assert_checked_again(self, adopter: Adopter, served: list) -> None:
        """Serve takes the candidate again, without the lead, and this time the base's verdict is the candidate's."""
        last = served[-1].document()
        self.assertEqual((last["candidate"], last["stop"]["reason"]), ("feature", "check_failed"), last["stop"])
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 1)
        [finished] = self.journal(adopter, "base.rerun.finished")
        self.assertEqual(finished["data"]["verdict"], "candidate_failed")
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        [entry] = state_tool.read_state(adopter.state)["meta"]["baseReruns"]
        self.assertEqual(entry["result"], "passed")

    def put_back_then_checked_again(self, adopter: Adopter, **stopping: object) -> None:
        """One serve: its first turn's re-run is stopped and puts the candidate back, its next checks it again."""
        with self.stopping(adopter, **stopping) as signalled:
            served = self.serve(adopter)
        if stopping.get("stops", 1):
            self.assertEqual(len(signalled), 1)
        first = next(result.document() for result in served if result.document()["stop"] is not None)
        self.assertEqual(first["stop"]["reason"], "base_rerun_stopped", first["stop"])
        self.assertFalse(first["stop"]["queueStopped"])
        self.assertIn("queued again", first["stop"]["detail"])
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        self.assertLess(self.journal(adopter, "base.rerun.started")[0]["id"], stopped["id"])
        # Serve took the candidate again after the stop, and the only stop it journaled is the later check's.
        self.assertEqual(len([entry for entry in self.journal(adopter, "check.started") if entry["id"] > stopped["id"]]), 1)
        self.assertGreater(self.journal(adopter, "candidate.stopped")[0]["id"], stopped["id"])
        self.assert_checked_again(adopter, served)

    def test_a_rerun_whose_check_dies_from_the_signal_puts_the_candidate_back(self) -> None:
        adopter = self.stoppable("die")
        with self.stopping(adopter) as signalled:
            results = self.run_queue(adopter, "feature")
        self.assertEqual(len(signalled), 1)
        [log] = [f"logs/{path.name}" for path in (adopter.state / "logs").glob("*-stop.base-rerun.log")]
        self.assert_put_back(adopter, results[-1].document(), f"stop ended by signal {int(signal.SIGTERM)} (log {log})")
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assert_same_heads_read_from_fields(adopter)
        self.assert_checked_again(adopter, self.serve(adopter))

    def assert_same_heads_read_from_fields(self, adopter: Adopter) -> None:
        """Whether a stop is the second at the same heads is read from the entry's heads, never from its words.

        The journal is rewritten without its sentences and with other text in every prose field, then put back.
        """
        path = adopter.state / state_tool.JOURNAL_FILE
        original = path.read_bytes()
        [started] = self.journal(adopter, "base.rerun.started")
        base_head = adopter.tip("main")

        def again(change: Callable[[dict], None]) -> bool:
            lines = []
            for entry in state_tool.read_journal(adopter.state):
                if entry["kind"] == "base.rerun.stopped":
                    change(entry)
                lines.append(json.dumps(entry, sort_keys=True) + "\n")
            path.write_text("".join(lines), encoding="utf-8")
            runner = adopter.runner()
            runner.rerun_started["feature"] = started["id"]
            try:
                return not runner.rerun_stopped("feature", base_head, time.monotonic(), "stopped once more").requeued
            finally:
                path.write_bytes(original)

        def facts_only(entry: dict) -> None:
            entry["data"]["why"] = "other text"

        def other_head(entry: dict) -> None:
            facts_only(entry)
            entry["data"]["head"] = "0" * 40

        def other_base(entry: dict) -> None:
            facts_only(entry)
            entry["data"]["base"]["head"] = "0" * 40

        self.assertTrue(again(facts_only))
        # A stop with no facts, a sentence's shape, is refused at the journal rather than read.
        sentence = {key: value for key, value in self.journal(adopter, "base.rerun.stopped")[0].items() if key != "data"}
        errors = state_tool.journal_errors([sentence])
        self.assertTrue(errors and "in the older journal shape" in errors[0], errors)
        self.assertFalse(again(other_head))
        self.assertFalse(again(other_base))

    def test_a_rerun_whose_check_traps_the_signal_and_exits_as_stopped_puts_the_candidate_back(self) -> None:
        for how, signum in (("term143", signal.SIGTERM), ("int130", signal.SIGINT)):
            with self.subTest(how):
                self.fresh()
                self.put_back_then_checked_again(self.stoppable(how), signum=signum)

    def test_a_rerun_stopped_during_its_flake_retry_puts_the_candidate_back(self) -> None:
        adopter = self.stoppable("flake")
        self.put_back_then_checked_again(adopter)
        [retried] = self.journal(adopter, "check.retried")
        self.assertLess(retried["id"], self.journal(adopter, "base.rerun.stopped")[0]["id"])

    def test_a_rerun_whose_check_exits_137_with_no_signal_sent_reads_as_stopped(self) -> None:
        self.put_back_then_checked_again(self.stoppable("exit:137"), stops=0)

    def test_a_rerun_that_ends_without_a_verdict_because_the_runner_is_interrupted_puts_the_candidate_back(self) -> None:
        adopter = self.stoppable("die", armed=0)
        real = queue.Runner.run_one

        def run_one(runner, check, checkout, context):
            if "base-rerun" in checkout.name:
                # As serve's own handler does when the lead stops the runner.
                raise KeyboardInterrupt
            return real(runner, check, checkout, context)

        with mock.patch.object(queue.Runner, "run_one", run_one), self.assertRaises(KeyboardInterrupt):
            self.serve(adopter)
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        self.assertEqual(stopped["data"]["why"], "the runner was interrupted")
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(self.journal(adopter, "candidate.stopped"), [])
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        # The next serve clears nothing as interrupted, and takes the candidate again.
        self.assert_checked_again(adopter, self.serve(adopter))

    def test_a_rerun_that_fails_by_itself_still_breaks_the_base(self) -> None:
        # 128 plus signal.NSIG is the first status past the platform's highest signal, so the range's edge is pinned.
        for code in (1, 128, 128 + signal.NSIG, 255):
            with self.subTest(code=code):
                self.fresh()
                adopter = self.stoppable(f"exit:{code}")
                document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
                self.assertTrue(document["stop"]["queueStopped"])
                self.assertEqual(len(self.journal(adopter, "base.broken")), 1)
                self.assertEqual(self.journal(adopter, "base.rerun.stopped"), [])
                self.assertEqual(adopter.item("feature")["stage"], "stopped")
                [entry] = state_tool.read_state(adopter.state)["meta"]["baseReruns"]
                self.assertEqual(entry["result"], "failed")

    def test_a_rerun_that_exits_75_is_deferred_and_puts_the_candidate_back(self) -> None:
        adopter = self.stoppable("exit:75")
        results = self.run_queue(adopter, "feature")
        [log] = [f"logs/{path.name}" for path in (adopter.state / "logs").glob("*-stop.base-rerun.log")]
        self.assert_put_back(adopter, results[-1].document(),
                             f"stop deferred (exit 75) on the main line, which says nothing of it (log {log})")
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assert_checked_again(adopter, self.serve(adopter))

    def test_a_rerun_that_times_out_puts_the_candidate_back_once_and_twice_stops_it_without_breaking_the_base(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("stop", "--stoppable", "die", timeoutSeconds=2)],
                                "checkOutput": FAILURE_OUTPUT})
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        self.arm(adopter, 2)
        served = self.serve(adopter)
        last = served[-1].document()
        self.assertEqual(last["stop"]["reason"], "base_rerun_stopped", last["stop"])
        self.assertIn("again at the same heads", last["stop"]["detail"])
        self.assertFalse(last["stop"]["queueStopped"])
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        stopped = self.journal(adopter, "base.rerun.stopped")
        self.assertEqual(len(stopped), 2)
        for entry in stopped:
            self.assertIn("stop timed out on the main line, which says nothing of it (log ", entry["data"]["why"])
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(self.journal(adopter, "base.rerun.finished"), [])
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])

    def assert_flake_retry_put_back(self, adopter: Adopter, document: dict, ended: str) -> None:
        """The base's first run failed only a declared flake, and its retry reached no verdict: put back, not broken."""
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        why = stopped["data"]["why"]
        self.assertRegex(why, rf"^stop {re.escape(ended)} on the main line, which says nothing of it on its flake "
                              r"retry \(log logs/\S+\.base-rerun\.log\)$")
        self.assert_put_back(adopter, document, why)
        [retried] = self.journal(adopter, "check.retried")
        self.assertTrue(retried["data"]["onBase"])
        self.assertLess(retried["id"], stopped["id"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_base_flake_retry_that_times_out_gives_no_verdict(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("stop", "--stoppable", "flake", timeoutSeconds=2)],
                                "checkOutput": FAILURE_OUTPUT, "flakes": self.FLAKES})
        self.candidate(adopter, {"src/candidate.txt": "candidate\n"})
        # The first base run fails the declared flake; its retry, armed, hangs past the deadline.
        self.arm(adopter, 1)
        results = self.run_queue(adopter, "feature")
        self.assert_flake_retry_put_back(adopter, results[-1].document(), "timed out")

    def test_a_base_flake_retry_that_exits_75_gives_no_verdict(self) -> None:
        adopter = self.stoppable("flake", armed=0)
        real = queue.Runner.run_one
        base_runs: list[str] = []

        def run_one(runner, check, checkout, context, ids=None):
            completed = real(runner, check, checkout, context, ids)
            if "base-rerun" in checkout.name:
                base_runs.append(checkout.name)
                if len(base_runs) == 2:
                    # The retry, which would pass, defers instead.
                    return queue.Completed(queue.TRANSIENT_EXIT, completed.stdout, completed.stderr, False, completed.seconds)
            return completed

        with mock.patch.object(queue.Runner, "run_one", run_one):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(len(base_runs), 2)
        self.assert_flake_retry_put_back(adopter, results[-1].document(), f"deferred (exit {queue.TRANSIENT_EXIT})")

    def test_a_batch_culprit_whose_rerun_is_stopped_goes_back_to_queued_and_the_rest_goes_on(self) -> None:
        adopter = self.stoppable("die")
        self.candidate(adopter, {"src/other.txt": "other\n"}, name="other")
        with self.stopping(adopter) as signalled:
            results = adopter.runner().run_command("batch", ["feature", "other"])
        self.assertEqual(len(signalled), 1)
        culprit = next(result.document() for result in results if result.document()["candidate"] == "feature")
        self.assertEqual(culprit["stop"]["reason"], "base_rerun_stopped", culprit["stop"])
        self.assertIn("queued again", culprit["stop"]["detail"])
        self.assertFalse(culprit["stop"]["queueStopped"])
        # The queue is not held: the member after the culprit is carried on, alone, and lands.
        self.assertEqual((adopter.item("feature")["stage"], adopter.item("other")["stage"]), ("queued", "merged"))
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 1)
        self.assertEqual([entry for entry in self.journal(adopter, "candidate.stopped") if entry["subject"] == "feature"], [])
        self.assertEqual(self.journal(adopter, "base.broken"), [])

    def test_a_second_stop_at_the_same_heads_stops_the_candidate_and_new_heads_put_it_back_once_more(self) -> None:
        adopter = self.stoppable("die", armed=2)
        first_head = adopter.item("feature")["head"]
        with self.stopping(adopter, stops=2) as signalled:
            served = self.serve(adopter)
        self.assertEqual(len(signalled), 2)
        last = served[-1].document()
        self.assertEqual(last["stop"]["reason"], "base_rerun_stopped", last["stop"])
        self.assertFalse(last["stop"]["queueStopped"])
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 2)
        [stopped] = self.journal(adopter, "candidate.stopped")
        self.assertFacts(stopped, "candidate.stopped", {"reason": "base_rerun_stopped", "detail": last["stop"]["detail"]})
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertFalse(state_tool.base_awaits_repair(state_tool.read_journal(adopter.state)))
        # The queue is free: serve takes the next candidate and lands it.
        self.candidate(adopter, {"src/other.txt": "other\n"}, name="other")
        self.assertEqual(self.serve(adopter)[-1].document()["outcome"], "merged")
        # A new base head lets the same candidate head be put back once more. Queued again as the runner puts a
        # candidate back, its reviewed head stays the one the two stops were at.
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"],
                         selector="queue[subject=feature]", changes={"stage": "queued"})
        self.arm(adopter, 1)
        with self.stopping(adopter):
            put_back = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(put_back["stop"]["reason"], "base_rerun_stopped", put_back["stop"])
        self.assertIn("queued again", put_back["stop"]["detail"])
        self.assertEqual((adopter.item("feature")["stage"], adopter.item("feature")["head"]), ("queued", first_head))
        # So does a new candidate head on that same base head.
        new_head = adopter.lane_commit("feature", {"src/candidate.txt": "candidate two\n"})
        self.hand_off_again(adopter, new_head)
        self.arm(adopter, 1)
        with self.stopping(adopter):
            put_back = self.run_queue(adopter, "feature")[-1].document()
        self.assertIn("queued again", put_back["stop"]["detail"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(len(self.journal(adopter, "candidate.stopped")), 1)
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 4)
        self.assertEqual(self.journal(adopter, "base.broken"), [])

    # Once a check of a lone candidate's run has failed, a new hand-off the lead accepts, or the lead's broken base,
    # ends the rest of the run: the queue stops what it started, by the pid it recorded, and writes nothing more for it.
    # Far past every deadline below: only the queue's stop ends these checks.
    DEADLINE = 15.0

    def setUp(self) -> None:
        super().setUp()
        poll = mock.patch.object(queue, "SUPERSEDE_POLL_SECONDS", 0.2)
        poll.start()
        self.addCleanup(poll.stop)

    def lanes(self, adopter: Adopter) -> None:
        state = state_tool.read_state(adopter.state)
        lanes = [{"id": "lane-1", "title": "Lane 1", "focus": "", "state": "working", "waitingOn": None,
                  "since": state_tool.now()}]
        state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={"lanes": lanes},
                         assignments={"/meta/handoffsNeedAcceptance": True})

    def supersede(self, adopter: Adopter) -> str:
        """The lane hands off a fixed head and the lead accepts it; returns the new head."""
        head = adopter.lane_commit("feature", {"src/candidate.txt": "fixed\n"})
        state_tool.handoff(adopter.state, lane="lane-1", subject="feature", head=head, change_request="cr")
        state_tool.accept_handoff(adopter.state, "feature")
        return head

    def when(self, ready: Callable[[], bool], act: Callable[[], None], what: str) -> threading.Thread:
        """Run ``act`` beside the queue once ``ready`` holds. If it never holds within the deadline, ``act`` never
        runs and the test fails, naming ``what`` it waited for: acting anyway would be acting before its condition."""
        missed: list[str] = []

        def wait() -> None:
            deadline = time.monotonic() + self.DEADLINE
            while not ready():
                if time.monotonic() >= deadline:
                    missed.append(f"waited {self.DEADLINE}s for {what}, which never held: it did not act")
                    return
                time.sleep(0.05)
            act()

        def held() -> None:
            if missed:
                self.fail(missed[0])
        thread = threading.Thread(target=wait)
        thread.start()
        # Cleanups run last first: the thread is joined, then what it missed fails the test.
        self.addCleanup(held)
        self.addCleanup(thread.join, self.DEADLINE + 5)
        return thread

    def test_a_wait_whose_condition_never_holds_fails_its_test_by_name_and_never_acts(self) -> None:
        acted: list[str] = []
        held = threading.Event()

        class Row(type(self)):
            DEADLINE = 0.3

            def setUp(self) -> None:
                pass

            def test_never(self) -> None:
                self.when(lambda: False, lambda: acted.append("never"), "a file that never comes")

            def test_holds(self) -> None:
                self.when(held.is_set, lambda: acted.append("held"), "the event")
                held.set()

        results = {}
        for name in ("test_never", "test_holds"):
            results[name] = unittest.TestResult()
            Row(name).run(results[name])
        # The wait ran in a thread, yet its test is red, naming what it waited for; its action never ran.
        [(_, failure)] = results["test_never"].failures
        self.assertIn("waited 0.3s for a file that never comes, which never held: it did not act", failure)
        self.assertEqual(results["test_never"].errors, [])
        # A condition that holds acts once and leaves its test green.
        self.assertTrue(results["test_holds"].wasSuccessful(), results["test_holds"].failures)
        self.assertEqual(acted, ["held"])

    def assertGone(self, pid: int) -> None:
        with self.assertRaises(ProcessLookupError):
            os.killpg(pid, 0)

    def assertSuperseded(self, adopter: Adopter, document: dict, head: str, phase: str) -> dict:
        self.assertEqual(document["stop"]["reason"], "superseded", document["stop"])
        self.assertFalse(document["stop"]["queueStopped"])
        row = adopter.item("feature")
        self.assertEqual((row["stage"], row["head"]), ("queued", head))
        [superseded] = self.journal(adopter, "check.superseded")
        self.assertEqual(superseded["data"]["phase"], phase)
        for kind in ("check.finished", "candidate.stopped", "base.rerun.finished", "base.broken"):
            self.assertEqual(self.journal(adopter, kind), [], kind)
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        return superseded

    def test_a_new_hand_off_ends_the_rest_of_the_checks_once_one_failed(self) -> None:
        unit = check_entry("unit", "--fail-with", "test_real", parallelSafe=True)
        slow = check_entry("slow", "--hang-once", parallelSafe=True)
        late = check_entry("late")
        adopter = self.adopter({"alwaysRun": [unit, slow, late], "parallelChecks": 2, "checkOutput": FAILURE_OUTPUT})
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.lanes(adopter)
        Path(str(adopter.log) + ".hang").write_text("")
        started = Path(str(adopter.log) + ".started")
        heads: list[str] = []
        self.when(lambda: started.exists() and self.journal(adopter, "check.failed"),
                  lambda: heads.append(self.supersede(adopter)), "the slow check to start and unit's failure")
        began = time.monotonic()
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertLess(time.monotonic() - began, self.DEADLINE)
        self.assertGone(int(started.read_text()))
        superseded = self.assertSuperseded(adopter, document, heads[0], "checks")
        self.assertEqual(superseded["because"], [self.journal(adopter, "handoff.accepted")[0]["id"]])
        # The checks still running or yet to start read superseded; the third never started; no re-run began.
        self.assertEqual([(check["id"], check["state"]) for check in adopter.item("feature")["checks"]],
                         [("unit", "failed"), ("slow", "superseded"), ("late", "superseded"), ("fallback", "superseded")])
        self.assertNotIn("check late", adopter.log.read_text())
        self.assertEqual(self.journal(adopter, "base.rerun.started"), [])
        self.assertEqual(len(self.journal(adopter, "check.failed")), 1)

    def test_a_flake_retry_the_hand_off_ends_is_not_journaled_as_a_failure(self) -> None:
        unit = check_entry("unit", "--fail-with", "test_real", parallelSafe=True)
        flaky = check_entry("flaky", "--flake-then-hang", parallelSafe=True)
        adopter = self.adopter({"alwaysRun": [unit, flaky], "parallelChecks": 2, "checkOutput": FAILURE_OUTPUT,
                                "flakes": [{"check": "flaky", "tests": ["test_flaky"], "ref": "FLAKE-1"}]})
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.lanes(adopter)
        retry = Path(str(adopter.log) + ".retry")
        heads: list[str] = []
        self.when(retry.exists, lambda: heads.append(self.supersede(adopter)), "the flaky check's retry to record its pid")
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertGone(int(retry.read_text()))
        self.assertSuperseded(adopter, document, heads[0], "checks")
        self.assertEqual([entry["data"]["check"] for entry in self.journal(adopter, "check.failed")], ["unit"])
        self.assertEqual(len(self.journal(adopter, "check.retried")), 1)

    def moved_on(self) -> tuple[Adopter, "queue.Runner", str, str]:
        """A run that checked `feature` at its first head, whose row a new head has since replaced, with the entry that
        ended it. Returns the adopter, a runner that still checks the old head, and the two heads."""
        adopter = self.adopter()
        old = self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.lanes(adopter)
        new = adopter.lane_commit("feature", {"src/candidate.txt": "fixed\n"})
        state_tool.handoff(adopter.state, lane="lane-1", subject="feature", head=new, change_request="cr")
        state_tool.append_journal(adopter.state, kind="check.superseded", subject="feature", writer="runner",
                                  data={"base": {"ref": "main", "head": adopter.tip("main")}, "head": old, "by": 1,
                                        "phase": "checks"}, because=[1])
        runner = adopter.runner()
        runner.checked["feature"] = old
        return adopter, runner, old, new

    def test_a_check_superseded_ends_only_the_run_at_the_head_it_names(self) -> None:
        adopter, runner, old, new = self.moved_on()
        self.assertEqual(runner.ending("feature")["data"]["head"], old)
        self.assertTrue(runner.overtaken(state_tool.read_state(adopter.state), "feature"))
        # The accepted head's own run is not the one the entry ended.
        later = adopter.runner()
        later.checked["feature"] = new
        self.assertIsNone(later.ending("feature"))
        self.assertFalse(later.overtaken(state_tool.read_state(adopter.state), "feature"))

    def test_an_overtaken_run_writes_no_progress_and_journals_no_refused_stop(self) -> None:
        adopter, runner, old, new = self.moved_on()
        before = adopter.item("feature")
        runner.write_progress(["feature"], [{"id": "unit", "state": "running"}])
        self.assertEqual(adopter.item("feature"), before)
        stopped = len(self.journal(adopter, "candidate.stopped"))
        result = queue.Result("check", "feature")
        # A refusal, which leaves a queued row where it stands: the run's read of the row decides what it journals.
        runner.stopped(result, queue.Stop("not_synced", "no synced head"), "feature")
        self.assertEqual((result.outcome, result.stop["reason"]), ("refused", "not_synced"))
        self.assertEqual(len(self.journal(adopter, "candidate.stopped")), stopped)
        self.assertEqual((adopter.item("feature")["stage"], adopter.item("feature")["head"]), ("queued", new))

    def test_a_process_started_once_the_run_was_stopped_is_stopped_at_once(self) -> None:
        adopter = self.adopter()
        runner = adopter.runner()
        runner.stop_live()
        began = time.monotonic()
        completed = runner.run_argv([PY, "-c", "import time; time.sleep(30)"], adopter.operator, queue.Context(), 60)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(completed.returncode, -signal.SIGKILL)

    def test_a_base_flake_retry_the_hand_off_ends_gives_no_verdict(self) -> None:
        adopter = self.stoppable("flake")
        self.lanes(adopter)
        heads: list[str] = []
        self.when(lambda: bool(list(adopter.log.parent.glob(adopter.log.name + ".pid-2"))),
                  lambda: heads.append(self.supersede(adopter)), "the base retry's pid file")
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertSuperseded(adopter, document, heads[0], "base-rerun")
        [retried] = self.journal(adopter, "check.retried")
        self.assertTrue(retried["data"]["onBase"])
        self.assertEqual(len(self.journal(adopter, "base.rerun.stopped")), 1)
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])

    def test_a_new_hand_off_ends_the_base_re_run(self) -> None:
        adopter = self.stoppable("die")
        self.lanes(adopter)
        pids = lambda: [path for path in adopter.log.parent.glob(adopter.log.name + ".pid-*")
                        if not path.name.endswith(".tmp")]
        heads: list[str] = []
        self.when(lambda: bool(pids()), lambda: heads.append(self.supersede(adopter)), "the base re-run's pid file")
        began = time.monotonic()
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertLess(time.monotonic() - began, self.DEADLINE)
        self.assertGone(int(pids()[0].read_text()))
        superseded = self.assertSuperseded(adopter, document, heads[0], "base-rerun")
        [stopped] = self.journal(adopter, "base.rerun.stopped")
        self.assertIn(f"entry {superseded['id']}", stopped["data"]["why"])
        self.assertEqual(stopped["data"]["head"], superseded["data"]["head"])
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])

    def two_check_rerun(self, armed: int = 1) -> Adopter:
        """A lone candidate failing two checks; on the base, `first` passes at once and `stop` blocks while armed."""
        first = check_entry("first", "--fail-with", "test_first")
        stop = check_entry("stop", "--stoppable", "die")
        adopter = self.adopter({"alwaysRun": [first, stop], "checkOutput": FAILURE_OUTPUT})
        self.candidate(adopter, {"src/app.txt": "app two\n", "src/candidate.txt": "candidate\n"})
        self.arm(adopter, armed)
        return adopter

    def test_a_re_run_stopped_after_judging_a_check_still_records_that_check(self) -> None:
        adopter = self.two_check_rerun()
        with self.stopping(adopter):
            document = self.run_queue(adopter, "feature")[-1].document()
        self.assertEqual(document["stop"]["reason"], "base_rerun_stopped", document["stop"])
        judged = state_tool.read_state(adopter.state)["meta"].get("baseReruns") or []
        self.assertEqual([(entry["check"], entry["result"], entry["baseHead"]) for entry in judged],
                         [("first", "passed", adopter.tip("main"))])

    def test_a_superseded_re_run_starts_no_further_base_check(self) -> None:
        # `stop` reruns first, as its candidate run ended first; `first` waits behind it and never starts on the base.
        first = check_entry("first", "--fail-with", "test_first")
        stop = check_entry("stop", "--stoppable", "die")
        adopter = self.adopter({"alwaysRun": [stop, first], "checkOutput": FAILURE_OUTPUT})
        self.candidate(adopter, {"src/app.txt": "app two\n", "src/candidate.txt": "candidate\n"})
        self.arm(adopter, 1)
        self.lanes(adopter)
        heads: list[str] = []
        self.when(lambda: bool(list(adopter.log.parent.glob(adopter.log.name + ".pid-1"))),
                  lambda: heads.append(self.supersede(adopter)), "the base re-run's pid file")
        document = self.run_queue(adopter, "feature")[-1].document()
        self.assertSuperseded(adopter, document, heads[0], "base-rerun")
        # Each check ran once on the candidate; only `stop` ran on the base.
        lines = adopter.log.read_text().splitlines()
        self.assertEqual(len([line for line in lines if line.startswith("check first ")]), 1, lines)
        self.assertEqual(len([line for line in lines if line.startswith("check stop ")]), 2, lines)

    def test_an_acceptance_between_the_verdicts_read_and_its_stop_write_leaves_the_row_queued(self) -> None:
        adopter = self.stoppable("die", armed=0)
        self.lanes(adopter)
        heads: list[str] = []
        results = self.run_queue(adopter, "feature",
                                 seams={"before_stop_write": lambda runner, subject: heads.append(self.supersede(adopter))})
        superseded = self.assertSuperseded(adopter, results[-1].document() | {"stop": {"reason": "superseded",
                                                                                         "queueStopped": False}},
                                           heads[0], "base-rerun")
        # The verdict reached candidate_failed, but it and its stop wrote nothing once the row moved.
        self.assertEqual(results[-1].document()["stop"]["reason"], "check_failed")
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("baseReruns") or [], [])
        self.assertEqual(superseded["data"]["by"], self.journal(adopter, "handoff.accepted")[0]["id"])

    def test_the_lead_naming_the_base_broken_ends_the_re_run_and_the_queue_journals_no_second_break(self) -> None:
        for name in ("while it runs", "before its verdict is written"):
            with self.subTest(name):
                self.fresh()
                adopter = self.stoppable("die" if name == "while it runs" else "exit:1")
                base = adopter.tip("main")

                def broken() -> None:
                    state_tool.lead_base_broken(adopter.state, head=base, check="stop", test="test_real",
                                                why="it fails on main for the lead too", self_repair=True)

                if name == "while it runs":
                    self.when(lambda: bool(list(adopter.log.parent.glob(adopter.log.name + ".pid-1"))), broken,
                              "the base re-run's pid file")
                    results = self.run_queue(adopter, "feature")
                else:
                    results = self.run_queue(adopter, "feature", seams={"before_stop_write": lambda *_: broken()})
                [lead] = self.journal(adopter, "base.broken")
                self.assertEqual((lead["data"]["source"], lead["data"]["check"]), ("lead", "stop"))
                [stopped] = self.journal(adopter, "candidate.stopped")
                self.assertEqual(stopped["because"], [lead["id"]])
                self.assertEqual(self.journal(adopter, "base.rerun.finished"), [])
                row = adopter.item("feature")
                self.assertEqual((row["stage"], row["supersededAt"]), ("stopped", row["head"]))
                if name == "while it runs":
                    self.assertEqual(results[-1].document()["stop"]["reason"], "superseded")
                    [rerun] = self.journal(adopter, "base.rerun.stopped")
                    self.assertIn(f"for entry {lead['id']}", rerun["data"]["why"])

    def test_a_batch_s_first_culprit_failing_only_where_the_main_line_does_lands_alone_from_its_prefix_run(self) -> None:
        area = KnownFailureTests.AREA
        adopter = KnownFailureTests.scoped_adopter(self, {area: "bad1\n"})
        self.candidate(adopter, {area: "bad1\nfirst\n"}, name="first")
        self.candidate(adopter, {"notes/second.txt": "second\n"}, name="second")
        results = adopter.runner().run_command("batch", ["first", "second"])
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["first"]["outcome"], "merged", documents["first"].get("stop"))
        # The culprit landed alone, from its prefix run, whose re-run found its one failure already on the main line.
        self.assertEqual(self.journal(adopter, "base.rerun.finished")[-1]["data"]["verdict"], "pre_existing")
        self.assertEqual([entry["subject"] for entry in self.journal(adopter, "base.rerun.finished")], ["first"])
        landed = [entry for entry in self.journal(adopter, "candidate.merged")]
        self.assertEqual(landed[0]["subject"], "first")
        self.assertEqual(adopter.show("origin/main", area), "bad1\nfirst")
        # The rest went back to queued, then on, alone, at the new base: second merges on its own run.
        self.assertEqual(documents["second"]["outcome"], "merged", documents["second"].get("stop"))
        self.assertEqual(self.journal(adopter, "base.broken"), [])
        self.assertEqual(KnownFailureTests.scopes(adopter)[-1]["paths"], ["notes/second.txt"])

    def test_a_later_culprit_failing_only_where_the_main_line_does_stops_and_doesn_t_land_from_its_prefix(self) -> None:
        area = KnownFailureTests.AREA
        adopter = KnownFailureTests.scoped_adopter(self, {area: "bad1\n"})
        self.candidate(adopter, {"notes/one.txt": "one\n"}, name="one")
        self.candidate(adopter, {area: "bad1\ntwo\n"}, name="two")
        self.candidate(adopter, {"notes/three.txt": "three\n"}, name="three")
        results = adopter.runner().run_command("batch", ["one", "two", "three"])
        documents = {result.document()["candidate"]: result.document() for result in results}
        self.assertEqual(documents["two"]["stop"]["reason"], "check_failed", documents["two"])
        self.assertEqual(adopter.item("two")["stage"], "stopped")
        self.assertEqual(self.journal(adopter, "base.rerun.started"), [])
        self.assertNotIn("two", [entry["subject"] for entry in self.journal(adopter, "candidate.merged")])
        self.assertEqual(self.journal(adopter, "base.broken"), [])


class BaseRepairTests(MergeQueueTestCase):
    """While the base awaits repair, serve takes the lead's named repair alone, and base.repaired puts back what broke."""

    BROKEN = {"src/app.txt": "FAIL on base\n", "gen/generated.txt": "FAIL on base\nlib one\n"}

    def adopter(self, binding_changes: dict | None = None, mode: str = "normal") -> Adopter:
        # No post-sync output: candidates the break stopped were synced already, and would conflict on it in a batch.
        return super().adopter({"postSync": [], **(binding_changes or {})}, mode)

    def serve(self, adopter: Adopter) -> list:
        return queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)

    def journal(self, adopter: Adopter, kind: str, subject: str | None = None) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state)
                if entry["kind"] == kind and (subject is None or entry["subject"] == subject)]

    def awaits_repair(self, adopter: Adopter) -> bool:
        return state_tool.base_awaits_repair(state_tool.read_journal(adopter.state))

    def stopped_as(self, adopter: Adopter, subject: str) -> str:
        """The reason the candidate's latest stop names."""
        return self.journal(adopter, "candidate.stopped", subject)[-1]["data"]["reason"]

    def break_with(self, adopter: Adopter, *subjects: str) -> dict[str, dict]:
        """Each candidate, run on the broken base, stops as base_broken; returns each one's result."""
        documents = {}
        for subject in subjects:
            self.candidate(adopter, {f"src/{subject}.txt": f"{subject}\n"}, name=subject)
            documents[subject] = self.assertStopped(self.run_queue(adopter, subject), "base_broken")
        return documents

    def test_serve_takes_the_named_repair_alone_and_its_merge_puts_back_what_the_break_stopped(self) -> None:
        adopter = self.adopter()
        # Stopped for its own failing check while the base was healthy.
        self.candidate(adopter, {"tests/test_own.txt": "FAIL\n"}, name="own")
        self.assertStopped(self.run_queue(adopter, "own"), "check_failed")
        # Stopped by a break at an earlier base head.
        adopter.advance_base(self.BROKEN)
        self.break_with(adopter, "earlier")
        # Two stopped by the break at the base head the repair answers.
        broken_head = adopter.advance_base({"notes/more.txt": "more\n"})
        broke = self.break_with(adopter, "first", "second")
        # A queued candidate ahead of the repair, which would batch with it.
        self.candidate(adopter, {"src/ahead.txt": "ahead\n"}, name="ahead")
        self.candidate(adopter, {"src/app.txt": "app fixed\n"}, name="repair")
        state_tool.name_repair(adopter.state, "repair")
        self.assertIn("repair", adopter.item("repair"))
        through = max(entry["id"] for entry in state_tool.read_journal(adopter.state))
        served = self.serve(adopter)
        later = [entry for entry in state_tool.read_journal(adopter.state) if entry["id"] > through]
        started = [(entry["subject"], entry["id"]) for entry in later if entry["kind"] == "check.started"]
        [repaired] = self.journal(adopter, "base.repaired")
        self.assertEqual(repaired["subject"], "repair")
        # The repair's merge answers every break standing when it landed, oldest first: one setback, closed there.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        tree = run("rev-parse", f"{adopter.item('repair')['syncedHead']}^{{tree}}", cwd=adopter.lane)
        merged = next(commit for commit in run("rev-list", "--first-parent", "origin/main", cwd=adopter.lane).split()
                      if run("rev-parse", f"{commit}^{{tree}}", cwd=adopter.lane) == tree)
        standing = [entry for entry in self.journal(adopter, "base.broken") if entry["id"] < repaired["id"]]
        self.assertEqual([entry["subject"] for entry in standing], ["earlier", "first", "second"])
        self.assertFacts(repaired, "base.repaired", {"source": "queue", "head": merged, "repair": "repair"},
                         answers=standing)
        threads = narrator.narrate(state_tool.read_journal(adopter.state))["threads"]
        broken = {entry["id"] for entry in standing}
        self.assertEqual([(thread["state"], thread["closing"]) for thread in threads if thread["opening"] in broken],
                         [("closed", repaired["id"])])
        # The repair ran first and alone: nothing else started before its merge repaired the base.
        self.assertEqual(started[0][0], "repair")
        self.assertTrue(all(at > repaired["id"] for subject, at in started if subject != "repair"), started)
        self.assertEqual([subject for subject, _ in started].count("repair"), 1)
        self.assertNotIn("repair", adopter.item("repair"))
        self.assertEqual(adopter.item("repair")["stage"], "merged")
        # The other three were taken once the base was repaired; the earlier break's and the own failure's are not.
        for subject in ("ahead", "first", "second"):
            self.assertEqual(adopter.item(subject)["stage"], "merged", subject)
        self.assertEqual((adopter.item("own")["stage"], self.stopped_as(adopter, "own")), ("stopped", "check_failed"))
        self.assertEqual((adopter.item("earlier")["stage"], self.stopped_as(adopter, "earlier")), ("stopped", "base_broken"))
        self.assertEqual(len(self.journal(adopter, "candidate.stopped", "earlier")), 1)
        self.assertFalse(self.awaits_repair(adopter))
        self.assertNotIn("refused", [result.document()["outcome"] for result in served])
        # The break's stop said it may be cross-talk rather than the base itself.
        [stop] = self.journal(adopter, "candidate.stopped", "first")
        [broken] = self.journal(adopter, "base.broken", "first")
        [finished] = self.journal(adopter, "base.rerun.finished", "first")
        detail = broke["first"]["stop"]["detail"]
        self.assertIn(broken_head, detail)
        self.assertIn("could also be cross-talk with another run on the same machine", detail)
        self.assertFacts(stop, "candidate.stopped", {"reason": "base_broken", "detail": detail}, because=[broken])
        self.assertFacts(broken, "base.broken", {"source": "queue", "reason": "base_broken", "detail": detail,
                                                 "head": broken_head}, because=[finished])
        # The second break found the first standing at the same head and names it beside its own verdict, so both
        # stops are one setback; the earlier break, at another head, is named by neither.
        [second_stop] = self.journal(adopter, "candidate.stopped", "second")
        [second] = self.journal(adopter, "base.broken", "second")
        [second_finished] = self.journal(adopter, "base.rerun.finished", "second")
        second_detail = broke["second"]["stop"]["detail"]
        self.assertFacts(second_stop, "candidate.stopped", {"reason": "base_broken", "detail": second_detail},
                         because=[second])
        self.assertFacts(second, "base.broken", {"source": "queue", "reason": "base_broken", "detail": second_detail,
                                                 "head": broken_head}, because=[second_finished, broken])

    def test_naming_a_repair_is_refused_on_a_healthy_base_for_a_second_repair_and_for_a_row_not_queued(self) -> None:
        adopter = self.adopter()
        for subject in ("a", "b", "c"):
            adopter.enqueue(subject, subject[0] * 40)
        with self.assertRaises(state_tool.StateError) as healthy:
            state_tool.name_repair(adopter.state, "a")
        self.assertEqual(healthy.exception.code, "repair_invalid")
        self.assertIn("not broken", str(healthy.exception))
        state_tool.append_journal(adopter.state, kind="base.broken",
                                  data={"source": "lead", "detail": "lint also fails on main"})
        state_tool.name_repair(adopter.state, "a")
        with self.assertRaises(state_tool.StateError) as second:
            state_tool.name_repair(adopter.state, "b")
        self.assertIn("a is already", str(second.exception))
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], selector="queue[subject=c]",
                         changes={"stage": "stopped"})
        with self.assertRaises(state_tool.StateError) as stopped:
            state_tool.name_repair(adopter.state, "c")
        self.assertIn("only a queued", str(stopped.exception))
        # A withdrawn mark lets another row be named.
        state_tool.name_repair(adopter.state, "a", withdraw=True)
        self.assertNotIn("repair", adopter.item("a"))
        state_tool.name_repair(adopter.state, "b")
        self.assertIn("repair", adopter.item("b"))
        with self.assertRaises(state_tool.StateError):
            state_tool.name_repair(adopter.state, "a", withdraw=True)
        # A refusal of the named repair attempted nothing, so it says nothing of the base still waiting on it.
        [refused] = adopter.runner().run_command("merge", ["b"])
        self.assertEqual((refused.document()["outcome"], refused.document()["stop"]["reason"]), ("refused", "not_synced"))
        self.assertNotIn("named repair", refused.document()["stop"]["detail"])
        # It left the row queued, so its stop says the piece is still in the queue.
        self.assertEqual(adopter.item("b")["stage"], "queued")
        self.assertFacts(journaled(adopter, "candidate.stopped", "b")[-1], "candidate.stopped",
                         {"reason": "not_synced", "detail": refused.document()["stop"]["detail"], "requeued": True})
        # The mark is the repair command's alone: no patch sets it.
        current = state_tool.read_state(adopter.state)
        with self.assertRaises(state_tool.StateError):
            state_tool.patch(adopter.state, writer="lead", version=current["version"], selector="queue[subject=a]",
                             changes={"repair": {"namedAt": state_tool.now()}})
        # A base.repaired journalled by hand clears it.
        state_tool.append_journal(adopter.state, kind="base.repaired",
                                  data={"source": "lead", "head": adopter.tip("main"), "why": "fixed by hand"})
        self.assertEqual([item["subject"] for item in state_tool.read_state(adopter.state)["queue"] if "repair" in item], [])

    def test_only_a_base_broken_break_names_the_head_a_repair_puts_back_at(self) -> None:
        self.only_a_base_broken_break_names_the_head()
        # The break and the stop as sentences alone are refused at the journal, so no repair reads them.
        broke, other = "a" * 40, "e" * 40
        stopped = f"base_broken: lint also fails on main at {broke}"
        errors = state_tool.journal_errors(sentence_entries(
            ("base.broken", stopped, "c"), ("candidate.stopped", stopped, "c"),
            ("base.broken", f"merged_unverified: main at {other} is not the checked tree on top of {broke}", None)))
        self.assertEqual(len(errors), 3, errors)
        self.assertTrue(all("in the older journal shape" in error for error in errors), errors)

    def only_a_base_broken_break_names_the_head(self) -> None:
        """The break and the stop as facts: only the base_broken break names the head the repair puts back at."""
        adopter = self.adopter()
        adopter.enqueue("c", "c" * 40)
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], selector="queue[subject=c]",
                         changes={"stage": "stopped"})
        broke, other = "a" * 40, "e" * 40
        detail = f"lint also fails on main at {broke}"
        break_id = state_tool.append_journal(adopter.state, kind="base.broken", subject="c", data={
            "source": "queue", "reason": "base_broken", "detail": detail, "head": broke})["id"]
        state_tool.append_journal(adopter.state, kind="candidate.stopped", subject="c", because=[break_id],
                                  data={"reason": "base_broken", "detail": detail})
        # A later break of another kind names another commit; it does not move the head the repair answers.
        state_tool.append_journal(adopter.state, kind="base.broken", data={
            "source": "queue", "reason": "merged_unverified", "detail": f"main at {other}"})
        state_tool.append_journal(adopter.state, kind="base.repaired", data={"source": "lead", "head": other})
        self.assertEqual(adopter.item("c")["stage"], "queued")
        # A break at the same head after the repair finds none standing: the repaired one closed with it.
        runner = adopter.runner()
        self.assertEqual(runner.standing_breaks(broke), [])
        again = state_tool.append_journal(adopter.state, kind="base.broken", subject="c", data={
            "source": "queue", "reason": "base_broken", "detail": detail, "head": broke})["id"]
        self.assertEqual(runner.standing_breaks(broke), [again])

    def test_the_repair_command_names_and_withdraws_on_the_command_line(self) -> None:
        adopter = self.adopter()
        adopter.enqueue("a", "a" * 40)
        state_tool.append_journal(adopter.state, kind="base.broken",
                                  data={"source": "lead", "detail": "lint also fails on main"})
        tool = [PY, "-B", str(SCRIPTS / "delivery_state.py"), "--dir", str(adopter.state), "repair", "--subject", "a"]
        named = subprocess.run(tool, capture_output=True, text=True, check=False)
        self.assertEqual(named.returncode, 0, named.stdout + named.stderr)
        self.assertIn("namedAt", json.loads(named.stdout)["item"]["repair"])
        withdrawn = subprocess.run([*tool, "--withdraw"], capture_output=True, text=True, check=False)
        self.assertEqual(withdrawn.returncode, 0, withdrawn.stdout + withdrawn.stderr)
        self.assertNotIn("repair", adopter.item("a"))

    def test_a_repair_that_fails_its_own_checks_leaves_the_base_awaiting_repair_and_names_itself(self) -> None:
        adopter = self.adopter()
        adopter.advance_base(self.BROKEN)
        self.break_with(adopter, "first")
        self.candidate(adopter, {"src/app.txt": "FAIL still\n"}, name="repair")
        state_tool.name_repair(adopter.state, "repair")
        served = self.serve(adopter)
        last = served[-1].document()
        self.assertEqual((last["candidate"], last["stop"]["reason"]), ("repair", "check_failed"), last["stop"])
        self.assertIn("repair is the base's named repair, so the base still awaits repair", last["stop"]["detail"])
        self.assertEqual(self.journal(adopter, "candidate.stopped", "repair")[-1]["data"]["detail"], last["stop"]["detail"])
        self.assertTrue(self.awaits_repair(adopter))
        self.assertEqual(self.journal(adopter, "base.repaired"), [])
        self.assertEqual(adopter.item("first")["stage"], "stopped")

    def test_a_base_repaired_by_hand_puts_back_what_the_break_stopped_and_serve_takes_them(self) -> None:
        adopter = self.adopter()
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"], changes={"lanes": [
            {"id": lane, "title": lane, "focus": "", "state": "working", "waitingOn": None, "since": state_tool.now()}
            for lane in ("lane-1", "lane-2")]})
        # lane-1 holds only the two the break stops, so its row reads what the requeue does to them.
        self.candidate(adopter, {"tests/test_own.txt": "FAIL\n"}, name="own")
        adopter.lead_set("own", lane="lane-2")
        self.assertStopped(self.run_queue(adopter, "own"), "check_failed")
        adopter.advance_base(self.BROKEN)
        self.break_with(adopter, "first", "second")
        self.assertTrue(adopter.item("second")["checks"])
        # The fix lands through the queue, from another lane, without being named: its merge says nothing of the base.
        self.candidate(adopter, {"src/app.txt": "app fixed\n"}, name="fix")
        adopter.lead_set("fix", lane="lane-2")
        self.assertEqual(self.run_queue(adopter, "fix")[-1].document()["outcome"], "merged")
        self.assertEqual(self.journal(adopter, "base.repaired"), [])
        self.assertTrue(self.awaits_repair(adopter))
        self.assertEqual((adopter.item("first")["stage"], adopter.item("second")["stage"]), ("stopped", "stopped"))
        lane = next(row for row in state_tool.read_state(adopter.state)["lanes"] if row["id"] == "lane-1")
        self.assertTrue(lane["focus"].startswith(("first stopped:", "second stopped:")), lane)
        # The lead says so.
        state_tool.append_journal(adopter.state, kind="base.repaired",
                                  data={"source": "lead", "head": adopter.tip("main"), "why": "app fixed by hand"})
        for subject in ("first", "second"):
            self.assertEqual((adopter.item(subject)["stage"], adopter.item(subject)["checks"]), ("queued", []), subject)
        lane = next(row for row in state_tool.read_state(adopter.state)["lanes"] if row["id"] == "lane-1")
        self.assertFalse(lane["focus"].startswith(("first stopped:", "second stopped:")), lane)
        self.assertEqual(adopter.item("own")["stage"], "stopped")
        self.serve(adopter)
        self.assertEqual((adopter.item("first")["stage"], adopter.item("second")["stage"]), ("merged", "merged"))
        self.assertEqual((adopter.item("own")["stage"], self.stopped_as(adopter, "own")), ("stopped", "check_failed"))
        self.assertEqual(len(self.journal(adopter, "candidate.stopped", "own")), 1)


class NamedWaitQueueTests(MergeQueueTestCase):
    """A standing merge wait leaves the subjects it holds queued, and serve takes the rest; its clear lets the next
    turn take them. A release wait holds no merge."""

    def serve(self, adopter: Adopter) -> list:
        return queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)

    def wait(self, adopter: Adopter, subject: str | None, **data: object) -> dict:
        return state_tool.append_journal(adopter.state, kind="wait.named", subject=subject,
                                         data={"on": "Finance", "text": "the budget", **data})

    def clear(self, adopter: Adopter, wait: dict) -> None:
        state_tool.append_journal(adopter.state, kind="wait.cleared", subject=wait["subject"],
                                  data={"on": wait["data"]["on"]}, answers=[wait["id"]])

    def test_a_story_wait_holds_its_merge_while_the_other_lands_and_a_release_wait_holds_none(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/held.txt": "held\n"}, name="held")
        self.candidate(adopter, {"src/other.txt": "other\n"}, name="other")
        story = self.wait(adopter, "held", holds="merge")
        self.wait(adopter, None, on="Legal", holds="release")
        served = self.serve(adopter)
        self.assertEqual([result.candidate for result in served if result.outcome == "merged"], ["other"])
        self.assertEqual((adopter.item("held")["stage"], adopter.item("other")["stage"]), ("queued", "merged"))
        self.assertEqual(journaled(adopter, "check.started", "held"), [])
        # Nothing is left to take while the wait stands: serve takes nothing and changes nothing.
        through = len(state_tool.read_journal(adopter.state))
        self.assertEqual(self.serve(adopter), [])
        self.assertEqual(len(state_tool.read_journal(adopter.state)), through)
        # Its clear lets the next turn take it, though the release wait still stands.
        self.clear(adopter, story)
        self.serve(adopter)
        self.assertEqual(adopter.item("held")["stage"], "merged")

    def test_an_approval_wait_naming_no_story_holds_every_merge_until_its_clear(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/one.txt": "one\n"}, name="one")
        self.candidate(adopter, {"src/two.txt": "two\n"}, name="two")
        approval = self.wait(adopter, None, on="Legal", holds="merge", approval="a1")
        self.assertEqual(self.serve(adopter), [])
        self.assertEqual([adopter.item(name)["stage"] for name in ("one", "two")], ["queued", "queued"])
        self.clear(adopter, approval)
        self.serve(adopter)
        self.assertEqual([adopter.item(name)["stage"] for name in ("one", "two")], ["merged", "merged"])

    def test_an_approval_wait_naming_a_story_holds_only_its_merge_until_the_approval_is_done(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/gated.txt": "gated\n"}, name="gated")
        self.candidate(adopter, {"src/free.txt": "free\n"}, name="free")
        approval = self.wait(adopter, None, on="approval a1", holds="merge", approval="a1", stories=["gated"])
        self.serve(adopter)
        self.assertEqual((adopter.item("gated")["stage"], adopter.item("free")["stage"]), ("queued", "merged"))
        self.clear(adopter, approval)
        self.serve(adopter)
        self.assertEqual(adopter.item("gated")["stage"], "merged")


class CarriedBaseMoveTests(MergeQueueTestCase):
    """A base that moved only in files a selected check doesn't read carries that check's run to the new base."""

    keep_adopters = True

    CATALOGUE = [check_entry("lib", "src/lib.txt"), check_entry("app", "src/app.txt"), check_entry("loose")]
    LIB = {"paths": ["src/lib.txt"], "checks": ["lib"], "complete": True}
    APP = {"paths": ["src/app.txt"], "checks": ["app"], "complete": True}

    def carrying(self, readers: list[dict] | None, *, unread: list[str] | None = None, always: bool = False,
                 base: dict[str, str] | None = None, catalogue: list[dict] | None = None) -> Adopter:
        selection = {"lead": True, "catalogue": catalogue or self.CATALOGUE,
                     **({"readers": readers} if readers is not None else {}),
                     **({"unread": unread} if unread is not None else {})}
        adopter = self.adopter({"selection": selection, "alwaysRun": [check_entry("always")] if always else []})
        if base:
            adopter.advance_base(base)
        return adopter

    def candidate_with(self, adopter: Adopter, checks: list[str], files: dict[str, str] | None = None,
                       name: str = "feature") -> None:
        self.candidate(adopter, files or {"src/feature.txt": "feature\n"}, name=name)
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        state_tool.select_checks(adopter.state, name, binding=adopter.binding, head=adopter.item(name)["head"],
                                 checks=checks, reason="the lead's reason", repo=adopter.operator,
                                 base_head=adopter.tip("main"))

    def moved(self, adopter: Adopter, *moves: Callable[[], str], subject: str = "feature") -> tuple[list, list[str]]:
        """Run the candidate with the base moved before each of its first merges, one move a merge."""
        pending, made = list(moves), []

        def base_moves(runner, moving):
            if pending:
                made.append(pending.pop(0)())

        return self.run_queue(adopter, subject, seams={"before_merge": base_moves}), made

    def base_files(self, adopter: Adopter, files: dict[str, str]) -> Callable[[], str]:
        return lambda: adopter.advance_base(files)

    def base_git(self, adopter: Adopter, *commands: list[str]) -> Callable[[], str]:
        """A base commit made by git commands in the lane clone, for a rename or a deletion."""
        def move() -> str:
            run("fetch", "--quiet", "origin", cwd=adopter.lane)
            run("checkout", "--quiet", "-B", "base-work", "origin/main", cwd=adopter.lane)
            for command in commands:
                run(*command, cwd=adopter.lane)
            run("commit", "--quiet", "-m", "move the base", cwd=adopter.lane)
            run("push", "--quiet", "origin", "base-work:main", cwd=adopter.lane)
            return run("rev-parse", "HEAD", cwd=adopter.lane)
        return move

    def runs(self, adopter: Adopter) -> dict[str, int]:
        counted: dict[str, int] = {}
        for line in adopter.log_lines():
            if line.startswith("check "):
                counted[line.split()[1]] = counted.get(line.split()[1], 0) + 1
        return counted

    def carried(self, adopter: Adopter) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "check.carried"]

    def merged(self, results: list) -> None:
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_a_move_outside_the_diff_and_every_checks_complete_read_set_merges_with_no_check_run_again(self) -> None:
        adopter = self.carrying([self.LIB, self.APP])
        self.candidate_with(adopter, ["lib", "app"])
        results, [moved] = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 1, "app": 1})
        [carried] = self.carried(adopter)
        self.assertEqual(carried["subject"], "feature")
        # A whole pass carries only when the commits touched nothing the candidate changes either, and the note says so.
        [note] = [note for result in results for note in result.document()["notes"] if note.startswith("Carried ")]
        self.assertIn("changed nothing they read or feature changes; nothing ran again", note)
        self.assertFacts(carried, "check.carried", {"checks": ["lib", "app"], "ranAgain": [],
                                                    "base": {"ref": "main", "head": moved}, "commits": [moved]})
        # The merged head holds the new base, as its first parent.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertEqual(run("rev-parse", "origin/main^1", cwd=adopter.lane), moved)
        self.assertEqual(adopter.show("origin/main", "docs/other.txt"), "other")
        # A run that carried checks is no whole run, so it doesn't shorten the run estimates.
        self.assertEqual(len(state_tool.read_state(adopter.state)["meta"]["checkHistory"]["runs"]), 1)

    def test_a_row_written_before_runs_recorded_facts_still_carries_and_one_with_other_facts_runs_again(self) -> None:
        for name, rewrite, runs in (
            ("no facts", lambda row: {key: value for key, value in row.items() if key not in ("environment", "host")},
             {"lib": 1, "app": 1}),
            ("another platform", lambda row: {**row, "host": {**row["host"], "platform": "Plan9 4 mips"}},
             {"lib": 2, "app": 2}),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.carrying([self.LIB, self.APP])
                self.candidate_with(adopter, ["lib", "app"])

                def older() -> str:
                    # The rows the first check wrote, as an earlier runner wrote them, or as another host did.
                    state = state_tool.read_state(adopter.state)
                    rows = [rewrite(row) for row in adopter.item("feature")["checks"]]
                    state_tool.patch(adopter.state, writer="runner", version=state["version"],
                                     selector="queue[subject=feature]", changes={"checks": rows})
                    return adopter.advance_base({"docs/other.txt": "other\n"})

                results, _ = self.moved(adopter, older)
                self.merged(results)
                self.assertEqual(self.runs(adopter), runs)
                if runs["lib"] == 2:
                    notes = [note for result in results for note in result.document()["notes"]]
                    self.assertTrue([note for note in notes if note.startswith("lib was run again, not carried")
                                     and "it ran on Plan9 4 mips" in note], notes)

    def test_an_excluded_check_is_never_carried(self) -> None:
        adopter = self.carrying([self.LIB], unread=["docs/**"])
        binding = {**adopter.binding, "reuse": {"exclude": [{"check": "lib", "why": "it reads the clock"}]}}
        adopter.advance_base({".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"})
        adopter.binding = binding
        self.candidate_with(adopter, ["lib", "loose"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/a.txt": "a\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 2, "loose": 1})
        notes = [note for result in results for note in result.document()["notes"]]
        self.assertTrue([note for note in notes if note.startswith("lib was run again, not carried")
                         and "the binding excludes it from reuse: it reads the clock" in note], notes)

    def test_a_move_in_a_file_one_complete_entry_lists_runs_that_check_and_the_always_run_ones_again(self) -> None:
        adopter = self.carrying([self.LIB, self.APP], always=True)
        self.candidate_with(adopter, ["lib", "app"])
        results, [moved] = self.moved(adopter, self.base_files(adopter, {"src/lib.txt": "lib two\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 2, "app": 1, "always": 2})
        [carried] = self.carried(adopter)
        self.assertFacts(carried, "check.carried", {"checks": ["app"], "ranAgain": carried["data"]["ranAgain"],
                                                    "base": {"ref": "main", "head": moved}, "commits": [moved]})
        self.assertEqual(sorted(carried["data"]["ranAgain"]), ["always", "lib"])

    def test_a_check_named_only_by_a_plain_entry_runs_again_on_any_move(self) -> None:
        plain = {"paths": ["tests/test_loose.txt"], "checks": ["loose"]}
        for name, entry, files in (("its own test module", plain, {"tests/test_loose.txt": "changed\n"}),
                                   ("any other file", plain, {"docs/other.txt": "other\n"}),
                                   ("complete said false", {**plain, "complete": False}, {"docs/other.txt": "other\n"})):
            with self.subTest(name):
                self.fresh()
                adopter = self.carrying([entry])
                self.candidate_with(adopter, ["loose"])
                results, _ = self.moved(adopter, self.base_files(adopter, files))
                self.merged(results)
                self.assertEqual(self.runs(adopter)["loose"], 2)
                self.assertEqual(self.carried(adopter), [])

    def test_a_check_named_by_a_complete_and_a_plain_entry_runs_again_on_a_move_outside_both(self) -> None:
        adopter = self.carrying([self.LIB, {"paths": ["tests/test_lib.txt"], "checks": ["lib"]}])
        self.candidate_with(adopter, ["lib"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter)["lib"], 2)
        self.assertEqual(self.carried(adopter), [])

    def test_a_check_named_by_two_complete_entries_reads_the_paths_of_both(self) -> None:
        both = [self.LIB, {"paths": ["tests/test_lib.txt"], "checks": ["lib"], "complete": True}]
        for name, files, runs in (("in the second's paths", {"tests/test_lib.txt": "changed\n"}, 2),
                                  ("in neither's", {"docs/other.txt": "other\n"}, 1)):
            with self.subTest(name):
                self.fresh()
                adopter = self.carrying(both)
                self.candidate_with(adopter, ["lib"])
                results, _ = self.moved(adopter, self.base_files(adopter, files))
                self.merged(results)
                self.assertEqual(self.runs(adopter)["lib"], runs)
                self.assertEqual(len(self.carried(adopter)), 2 - runs)

    def test_a_check_no_readers_entry_names_runs_again_beside_a_carried_one(self) -> None:
        adopter = self.carrying([self.LIB], always=True)
        self.candidate_with(adopter, ["lib", "loose"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 1, "loose": 2, "always": 2})
        [carried] = self.carried(adopter)
        self.assertEqual((carried["data"]["checks"], sorted(carried["data"]["ranAgain"])), (["lib"], ["always", "loose"]))

    def test_a_move_wholly_inside_unread_carries_every_check_and_one_file_outside_it_does_not(self) -> None:
        adopter = self.carrying([self.LIB], unread=["docs/**"], always=True)
        self.candidate_with(adopter, ["lib", "loose"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/a.txt": "a\n", "docs/deep/b.txt": "b\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 1, "loose": 1, "always": 1})
        [carried] = self.carried(adopter)
        self.assertEqual((sorted(carried["data"]["checks"]), carried["data"]["ranAgain"]), (["always", "lib", "loose"], []))
        self.fresh()
        adopter = self.carrying([self.LIB], unread=["docs/**"], always=True)
        self.candidate_with(adopter, ["lib", "loose"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/a.txt": "a\n", "src/other.txt": "other\n"}))
        self.merged(results)
        # lib's read set is known and untouched; the others' are not.
        self.assertEqual(self.runs(adopter), {"lib": 1, "loose": 2, "always": 2})

    def test_a_move_of_the_binding_file_runs_every_check_again_even_when_unread_matches_it(self) -> None:
        for name, unread in (("no unread", None), ("unread matching the binding", [".agents/**"])):
            with self.subTest(name):
                self.fresh()
                adopter = self.carrying([self.LIB], unread=unread)
                self.candidate_with(adopter, ["lib"])
                rewritten = json.dumps(adopter.binding, indent=4) + "\n"
                results, _ = self.moved(adopter, self.base_files(adopter, {".agents/orchestration.json": rewritten}))
                self.merged(results)
                self.assertEqual(self.runs(adopter)["lib"], 2)
                self.assertEqual(self.carried(adopter), [])

    def test_a_complete_entry_with_a_double_star_runs_its_check_again_for_a_nested_file(self) -> None:
        adopter = self.carrying([{"paths": ["src/**"], "checks": ["lib"], "complete": True}])
        self.candidate_with(adopter, ["lib"], {"docs/feature.txt": "feature\n"})
        results, _ = self.moved(adopter, self.base_files(adopter, {"src/deep/nested.txt": "nested\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter)["lib"], 2)

    def test_a_rename_out_of_a_complete_entry_and_a_deletion_under_it_each_run_its_check_again(self) -> None:
        data = {"data/a.txt": "a\n" * 20, "data/b.txt": "b\n"}
        entry = {"paths": ["data/**"], "checks": ["lib"], "complete": True}
        for name, commands in (("rename out", [["mv", "data/a.txt", "elsewhere.txt"]]),
                               ("deletion", [["rm", "--quiet", "data/b.txt"]])):
            with self.subTest(name):
                self.fresh()
                adopter = self.carrying([entry], base=data)
                self.candidate_with(adopter, ["lib"])
                results, _ = self.moved(adopter, self.base_git(adopter, *commands))
                self.merged(results)
                self.assertEqual(self.runs(adopter)["lib"], 2)
                self.assertEqual(self.carried(adopter), [])

    def test_a_move_in_a_file_the_candidate_changes_runs_every_check_again(self) -> None:
        shared = "".join(f"line {number}\n" for number in range(1, 9))
        adopter = self.carrying([self.LIB], base={"docs/shared.txt": shared})
        self.candidate_with(adopter, ["lib"], {"docs/shared.txt": shared.replace("line 1\n", "candidate\n")})
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/shared.txt": shared.replace("line 8\n", "base\n")}))
        self.merged(results)
        self.assertEqual(self.runs(adopter)["lib"], 2)
        self.assertEqual(self.carried(adopter), [])
        self.assertEqual(adopter.show("origin/main", "docs/shared.txt").splitlines()[::7], ["candidate", "base"])

    def test_a_move_that_conflicts_stops_the_candidate_as_today(self) -> None:
        adopter = self.carrying([self.LIB], base={"docs/shared.txt": "one\n"})
        self.candidate_with(adopter, ["lib"], {"docs/shared.txt": "candidate\n"})
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/shared.txt": "base\n"}))
        self.assertStopped(results, "source_conflict")
        self.assertEqual(self.carried(adopter), [])

    def test_a_binding_with_no_readers_and_no_unread_runs_every_check_again(self) -> None:
        adopter = self.carrying(None, always=True)
        self.candidate_with(adopter, ["lib", "app"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 2, "app": 2, "always": 2})
        self.assertEqual(self.carried(adopter), [])
        self.assertEqual([result.document()["subcommand"] for result in results],
                         ["sync", "check", "merge", "sync", "check", "merge"])

    def test_a_batch_is_never_carried(self) -> None:
        adopter = self.carrying([self.LIB], unread=["docs/**"])
        self.candidate_with(adopter, ["lib"], {"src/first.txt": "first\n"}, name="first")
        self.candidate_with(adopter, ["lib"], {"src/second.txt": "second\n"}, name="second")
        moves = [self.base_files(adopter, {"docs/other.txt": "other\n"})]

        def push_base(runner, subject):
            if moves:
                moves.pop()()

        results = adopter.runner(seams={"before_batch_landing": push_base}).run_command("batch", ["first", "second"])
        self.assertIn("batch_tree_mismatch", {result.document()["stop"]["reason"] for result in results
                                              if result.document()["stop"]})
        self.assertEqual(self.carried(adopter), [])

    def test_a_carried_re_sync_does_not_spend_runs_one_retry(self) -> None:
        adopter = self.carrying([self.LIB])
        self.candidate_with(adopter, ["lib"])
        results, made = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}),
                                   self.base_files(adopter, {"src/lib.txt": "lib two\n"}))
        self.merged(results)
        self.assertEqual(len(made), 2)
        self.assertEqual(self.runs(adopter)["lib"], 2)
        self.assertEqual(len(self.carried(adopter)), 1)
        # A third move would stop it: the retry the second move used was the only one.
        self.fresh()
        adopter = self.carrying([self.LIB])
        self.candidate_with(adopter, ["lib"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}),
                                self.base_files(adopter, {"src/lib.txt": "lib two\n"}),
                                self.base_files(adopter, {"src/lib.txt": "lib three\n"}))
        self.assertStopped(results, "base_moved")

    def test_a_base_commit_landing_after_the_plan_carries_nothing(self) -> None:
        adopter = self.carrying([self.LIB, self.APP])
        self.candidate_with(adopter, ["lib", "app"])
        real = queue.Runner.carry_plan
        late: list[str] = []

        def plan_then_move(runner, subject):
            planned = real(runner, subject)
            if not late:
                # Another delivery lands a change lib reads between the plan and the re-sync.
                late.append(adopter.advance_base({"src/lib.txt": "lib late\n"}))
            return planned

        with mock.patch.object(queue.Runner, "carry_plan", plan_then_move):
            results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"lib": 2, "app": 2})
        self.assertEqual(self.carried(adopter), [])
        self.assertEqual(adopter.show("origin/main", "src/lib.txt"), "lib late")

    def test_a_plan_that_cannot_be_made_carries_nothing_and_spends_the_retry(self) -> None:
        adopter = self.carrying([self.LIB])
        self.candidate_with(adopter, ["lib"])
        real = queue.Runner.carry_plan
        calls: list[int] = []

        def second_fails(runner, subject):
            # Every plan after the first fails, as a fetch that keeps failing would.
            calls.append(1)
            if len(calls) >= 2:
                raise RuntimeError("git fetch failed")
            return real(runner, subject)

        with mock.patch.object(queue.Runner, "carry_plan", second_fails):
            results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}),
                                    self.base_files(adopter, {"src/lib.txt": "lib two\n"}))
        self.merged(results)
        # The first move's plan is never reused for the second: lib runs again over src/lib.txt.
        self.assertEqual(self.runs(adopter)["lib"], 2)
        self.assertEqual(len(self.carried(adopter)), 1)
        # The failed plan spent the one retry at once, so a third move stops the candidate.
        self.fresh()
        adopter = self.carrying([self.LIB])
        self.candidate_with(adopter, ["lib"])
        calls.clear()
        with mock.patch.object(queue.Runner, "carry_plan", second_fails):
            results, _ = self.moved(adopter, self.base_files(adopter, {"docs/other.txt": "other\n"}),
                                    self.base_files(adopter, {"src/lib.txt": "lib two\n"}),
                                    self.base_files(adopter, {"src/lib.txt": "lib three\n"}))
        self.assertStopped(results, "base_moved")

    def test_a_re_sync_whose_carry_the_check_empties_spends_the_retry(self) -> None:
        # app builds on lib, so a move in app's read set runs both again, and lib's carry comes to nothing.
        catalogue = [check_entry("lib", "src/lib.txt"), check_entry("app", "src/app.txt", prerequisites=["lib"]),
                     check_entry("loose")]
        adopter = self.carrying([self.LIB, self.APP], catalogue=catalogue)
        self.candidate_with(adopter, ["lib", "app"])
        moves = [self.base_files(adopter, {"src/app.txt": f"app {number}\n"}) for number in range(3)]
        results, made = self.moved(adopter, *moves)
        self.assertStopped(results, "base_moved")
        self.assertEqual(self.carried(adopter), [])
        self.assertEqual(len(made), 3)
        # lib ran again beside app each time: a check that runs again needs its prerequisites' output.
        self.assertEqual(self.runs(adopter), {"lib": 3, "app": 3})

    def test_a_move_in_the_old_path_of_a_file_the_candidate_renamed_carries_nothing(self) -> None:
        adopter = self.carrying([self.LIB], base={"docs/a.txt": "".join(f"line {n}\n" for n in range(1, 9))})
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-b", "feature", "origin/main", cwd=adopter.lane)
        run("mv", "docs/a.txt", "docs/b.txt", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "rename", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        adopter.enqueue("feature", run("rev-parse", "HEAD", cwd=adopter.lane))
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=adopter.item("feature")["head"],
                                 checks=["lib"], reason="the lead's reason", repo=adopter.operator,
                                 base_head=adopter.tip("main"))
        edited = "".join(f"line {n}\n" for n in range(1, 8)) + "base\n"
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/a.txt": edited}))
        self.merged(results)
        self.assertEqual(self.runs(adopter)["lib"], 2)
        self.assertEqual(self.carried(adopter), [])

    def test_a_move_found_at_the_check_step_spends_the_retry(self) -> None:
        adopter = self.carrying([self.LIB])
        self.candidate_with(adopter, ["lib"])
        syncs: list[str] = []
        merges: list[str] = []

        def merge_moves(runner, subject):
            if not merges:
                merges.append(adopter.advance_base({"docs/first.txt": "first\n"}))

        def sync_moves(runner, subject):
            # The re-syncs after the carried move: the base moves before each check starts.
            syncs.append(subject)
            if len(syncs) in (2, 3):
                adopter.advance_base({f"docs/sync-{len(syncs)}.txt": "moved\n"})

        results = self.run_queue(adopter, "feature", seams={"before_merge": merge_moves, "after_sync": sync_moves})
        # The carried move spent nothing, the first check-stage move spent the retry, and the second stopped it.
        self.assertStopped(results, "base_moved")
        self.assertEqual(results[-1].document()["subcommand"], "check")
        self.assertEqual(len(syncs), 3)


    def beside_merge(self, environment: dict[str, str], move: Callable[[Adopter], str]) -> tuple[Adopter, dict, str]:
        """A candidate merged while ``move`` lands on the base between the merge's fetch of it and the forge's merge."""
        adopter = self.environment_adopter(environment)
        self.candidate(adopter)
        made: list[str] = []

        def lands(runner, subject):
            if not made:
                made.append(move(adopter))

        document = self.run_queue(adopter, "feature", seams={"after_branch_moved": lands})[-1].document()
        return adopter, document, made[0]

    def test_a_commit_landing_beside_the_merge_is_recorded_beside_it_and_breaks_nothing(self) -> None:
        adopter, document, beside = self.beside_merge(
            {"MQ_MERGE": "merge-tree"}, lambda adopter: adopter.advance_base({"docs/other.txt": "other\n"}))
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        [merged] = journaled(adopter, "candidate.merged", "feature")
        self.assertEqual(merged["data"], {"head": document["syncedHead"], "beside": [beside]})
        self.assertEqual(journaled(adopter, "base.broken"), [])
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertEqual(run("rev-parse", "origin/main^1", cwd=adopter.lane), beside)
        self.assertEqual(adopter.show("origin/main", "docs/other.txt"), "other")
        self.assertEqual(adopter.show("origin/main", "src/app.txt"), "app two")
        # The queue goes on serving.
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")
        self.merged(self.run_queue(adopter, "second"))

    def test_a_forge_that_drops_the_commit_landing_beside_the_merge_is_unverified(self) -> None:
        adopter, document, _ = self.beside_merge(
            {}, lambda adopter: adopter.advance_base({"docs/other.txt": "other\n"}))
        self.assertEqual(document["stop"]["reason"], "merged_unverified", document)
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertEqual([entry["data"]["reason"] for entry in journaled(adopter, "base.broken")], ["merged_unverified"])
        self.assertEqual(journaled(adopter, "candidate.merged"), [])

    def test_a_base_rewritten_under_the_merge_is_unverified_though_the_tree_is_its_merge(self) -> None:
        def rewrite(adopter: Adopter) -> str:
            # Force-push the base to drop the commit the candidate was synced and checked on, with another on top.
            run("fetch", "--quiet", "origin", cwd=adopter.lane)
            run("checkout", "--quiet", "-B", "base-work", "origin/main~1", cwd=adopter.lane)
            adopter.write(adopter.lane, "docs/other.txt", "other\n")
            run("add", "--all", cwd=adopter.lane)
            run("commit", "--quiet", "-m", "rewrite the base", cwd=adopter.lane)
            run("push", "--quiet", "--force", "origin", "base-work:main", cwd=adopter.lane)
            return run("rev-parse", "HEAD", cwd=adopter.lane)

        adopter = self.environment_adopter({"MQ_MERGE": "merge-tree"})
        dropped = adopter.advance_base({"docs/dropped.txt": "dropped\n"})
        self.candidate(adopter)
        made: list[str] = []
        results = self.run_queue(adopter, "feature",
                                 seams={"after_branch_moved": lambda runner, subject: made or made.append(rewrite(adopter))})
        document = self.assertStopped(results, "merged_unverified")
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        parent = run("rev-parse", "origin/main^1", cwd=adopter.lane)
        self.assertEqual(parent, made[0])
        self.assertNotEqual(run("merge-base", parent, dropped, cwd=adopter.lane), dropped, "the first parent kept the dropped commit")
        # The tree is the merge of its first parent and the synced head, yet the base it was checked on is gone.
        written = run("merge-tree", "--write-tree", "--no-messages", parent, document["syncedHead"], cwd=adopter.lane)
        self.assertEqual(written.splitlines()[0], run("rev-parse", "origin/main^{tree}", cwd=adopter.lane))
        self.assertEqual(journaled(adopter, "candidate.merged"), [])

    def test_a_base_moved_twice_puts_the_candidate_back_and_the_next_turn_merges_it(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        results, made = self.moved(adopter, self.base_files(adopter, {"docs/one.txt": "one\n"}),
                                   self.base_files(adopter, {"docs/two.txt": "two\n"}))
        self.assertEqual(len(made), 2)
        document = self.assertStopped(results, "base_moved")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("so the candidate is queued again", document["stop"]["detail"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        # The first move's stop, which the re-sync answered, then the pause.
        first, paused = journaled(adopter, "candidate.stopped", "feature")
        self.assertEqual(first["data"]["reason"], "base_moved")
        self.assertEqual((paused["data"]["reason"], paused["data"]["requeued"]), ("base_moved", True))
        self.assertEqual(journaled(adopter, "base.broken"), [])
        self.merged(self.run_queue(adopter, "feature"))

    def test_a_known_failure_moves_with_a_merge_beside_a_move_only_from_the_moved_head(self) -> None:
        def declare(adopter: Adopter, head: str, repair: str) -> None:
            decision = state_tool.append_journal(adopter.state, kind="decision.recorded",
                                                 data={"text": "suite is known to fail on main", "why": "the base fails it"})
            known = {"baseHead": head, "check": "suite", "tests": ["test_known"], "repair": repair,
                     "reason": "the base fails it", "decision": decision["id"]}
            adopter.lead_write(lambda state: state_tool.patch(
                adopter.state, writer="lead", version=state["version"],
                changes={"knownFailures": [*state.get("knownFailures", []), known]}))

        def move(adopter: Adopter) -> str:
            moved = adopter.advance_base({"docs/other.txt": "other\n"})
            declare(adopter, moved, "MOVED")
            return moved

        adopter = self.environment_adopter({"MQ_MERGE": "merge-tree"})
        declare(adopter, adopter.tip("main"), "CHECKED")
        self.candidate(adopter)
        made: list[str] = []
        document = self.run_queue(adopter, "feature", seams={"after_branch_moved": lambda runner, subject: made or made.append(
            move(adopter))})[-1].document()
        self.assertEqual(document["outcome"], "merged", document.get("stop"))
        merged = adopter.tip("main")
        # The one declared at the moved base's head moves to the merged head; the one at the checked head lapses.
        self.assertEqual([(entry["baseHead"], entry["repair"])
                          for entry in state_tool.read_state(adopter.state).get("knownFailures", [])],
                         [(merged, "MOVED")])

# Another delivery's command holding a base's merge slot until the test lets it go, by its pid or its release file.
HOLD_SLOT = """
import pathlib, sys, time
sys.path.insert(0, sys.argv[1])
import delivery_state
repository, base, delivery, ready, release = sys.argv[2:7]
with delivery_state.merge_slot(pathlib.Path(repository), base, delivery=delivery, timeout=30):
    pathlib.Path(ready).write_text("held")
    while not pathlib.Path(release).exists():
        time.sleep(0.02)
"""


class StoppedRunReuseTests(MergeQueueTestCase):
    """A candidate the lead re-queues at the same head, base and tree runs again only what didn't pass when it
    stopped."""

    CATALOGUE = [check_entry("a"), check_entry("b", "--flaky-once", "test_b"), check_entry("c"), check_entry("d")]
    # d passes, but reads what no record can stand for: the binding excludes it from reuse.
    BINDING = {"selection": {"lead": True, "catalogue": CATALOGUE},
               "reuse": {"exclude": [{"check": "d", "why": "it reads the clock"}]}}

    @classmethod
    def setUpClass(cls) -> None:
        # A class fixture of its own makes the class one unit, so its cases share the adopters `kept` builds.
        super().setUpClass()

    def selected(self) -> Adopter:
        """The candidate queued with a, b, c and d selected, before any run: kept, as `stopping` builds on it."""
        def build_selected() -> Adopter:
            adopter = self.adopter(copy.deepcopy(self.BINDING))
            self.candidate(adopter, {"src/feature.txt": "feature\n"})
            run("fetch", "--quiet", "origin", cwd=adopter.operator)
            state_tool.select_checks(adopter.state, "feature", binding=adopter.binding,
                                     head=adopter.item("feature")["head"], checks=["a", "b", "c", "d"],
                                     reason="the lead's reason", repo=adopter.operator, base_head=adopter.tip("main"))
            return adopter

        return self.kept(build_selected)

    def stopping(self) -> Adopter:
        """b fails the first time only, so the first run stops on it, a, c and d passed. The stop is the queue's own, run
        once for the class, and kept."""
        def build_stopped() -> Adopter:
            adopter = self.selected()
            self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
            # The stopped run ran each check once, and b once more on the base, which told its failure from the base's.
            self.assertEqual(self.runs(adopter), {"always": 1, "a": 1, "b": 2, "c": 1, "d": 1})
            adopter.log.write_text("")
            return adopter

        return self.kept(build_stopped)

    @staticmethod
    def requeue(adopter: Adopter, subject: str = "feature") -> None:
        """What lead-accept --requeue writes: the stopped item back at queued, its rows cleared, as the runner."""
        state = state_tool.read_state(adopter.state)
        queue_rows = [{**item, "stage": "queued", "checks": []} if item["subject"] == subject else item
                      for item in state["queue"]]
        state_tool.patch(adopter.state, writer="runner", version=state["version"], changes={"queue": queue_rows})

    @staticmethod
    def runs(adopter: Adopter) -> dict[str, int]:
        counted: dict[str, int] = {}
        for line in adopter.log_lines():
            if line.startswith("check "):
                counted[line.split()[1]] = counted.get(line.split()[1], 0) + 1
        return counted

    @staticmethod
    def journal(adopter: Adopter, kind: str) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == kind]

    def read(self, adopter: Adopter, kept: dict, item: dict, checks: list[dict] | None = None) -> tuple[list[str], list[str]]:
        """What the queue's own reader, `stopped_reuse`, makes of `item` on a run at the stopped run's head, base and
        tree: the checks it reuses and the notes it leaves. The facts the queue's run would have are the ones the real
        stop recorded in `kept`, so the only difference the reader sees is the one a case wrote, and a drift between
        what the stop records and what the reader reads still shows."""
        runner = adopter.runner()
        runner.binding = adopter.binding
        facts = {row["id"]: {"environment": row["environment"], "host": row["host"]} for row in kept["checks"]}
        # A check with no kept row has no recorded facts: the reader then judges it on what it holds.
        runner.run_facts = lambda check, checkout, context: facts.get(check["id"])
        checks = checks or adopter.binding["selection"]["catalogue"]
        found = runner.stopped_reuse([("feature", item)], checks, checks, kept["tree"], kept["baseHead"],
                                     adopter.operator, None)
        return sorted(found), runner.notes

    def test_a_re_queue_at_the_same_head_runs_only_the_failed_check_and_journals_each_reuse(self) -> None:
        adopter = self.stopping()
        stopped = adopter.item("feature")
        [started] = self.journal(adopter, "check.started")
        kept = stopped["stoppedRun"]
        self.assertEqual((kept["head"], kept["syncedHead"], kept["baseHead"], kept["started"]),
                         (stopped["head"], stopped["syncedHead"], adopter.tip("main"), started["id"]))
        # The binding's alwaysRun check passed too, but it uses {head}, which the tree does not determine, and d is
        # excluded from reuse: neither is kept.
        self.assertEqual([row["id"] for row in kept["checks"]], ["a", "c"])
        self.assertTrue(all(row["head"] == stopped["syncedHead"] and row["started"] == started["id"]
                            for row in kept["checks"]), kept)
        self.requeue(adopter)
        self.assertIn("stoppedRun", adopter.item("feature"))
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(self.runs(adopter), {"always": 1, "b": 1, "d": 1})
        reused = self.journal(adopter, "check.reused")
        self.assertEqual([entry["data"]["check"] for entry in reused], ["a", "c"])
        for entry in reused:
            self.assertFacts(entry, "check.reused",
                             {"check": entry["data"]["check"], "head": stopped["syncedHead"], "from": "feature"},
                             because=[started])
        # The rows say each stands on the stopped run, and the record is spent once a run begins.
        rows = {row["id"]: row for row in adopter.item("feature")["checks"]}
        self.assertEqual({name: row["state"] for name, row in rows.items()},
                         {"a": "reused", "b": "passed", "c": "reused", "d": "passed", "always": "passed"})
        self.assertEqual(rows["a"]["reusedFrom"], stopped["syncedHead"])
        self.assertNotIn("stoppedRun", adopter.item("feature"))

    def test_a_base_moved_before_the_re_queue_runs_every_check_and_says_why(self) -> None:
        # Refused end to end: the queue's own run reads the record, reuses nothing and runs every check again.
        adopter = self.stopping()
        kept = adopter.item("feature")["stoppedRun"]
        adopter.advance_base({"docs/other.txt": "other\n"})
        self.requeue(adopter)
        # The queue hands its reader the tree it synced now, not the one the record names: the in-process cases read
        # with the tree the run would have.
        read_at: list[str] = []
        reader = queue.Runner.stopped_reuse

        def reading(runner, members, candidates, checks, tree, *rest):
            read_at.append(tree)
            return reader(runner, members, candidates, checks, tree, *rest)

        with mock.patch.object(queue.Runner, "stopped_reuse", reading):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(self.runs(adopter), {"always": 1, "a": 1, "b": 1, "c": 1, "d": 1})
        self.assertEqual(self.journal(adopter, "check.reused"), [])
        notes = [note for result in results for note in result.document()["notes"]]
        self.assertTrue([note for note in notes if note.startswith("nothing was reused from the stopped run")
                         and "the base moved" in note], notes)
        synced = adopter.item("feature")["syncedHead"]
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        self.assertEqual(read_at, [run("rev-parse", f"{synced}^{{tree}}", cwd=adopter.operator)])
        self.assertNotEqual(read_at, [kept["tree"]])

    def test_a_check_whose_definition_or_facts_differ_from_its_stopped_record_runs_with_the_reason_noted(self) -> None:
        adopter = self.stopping()
        item = adopter.item("feature")
        kept = item["stoppedRun"]
        # Read as it was kept, the record stands for both its checks: the same-head re-queue runs it end to end.
        self.assertEqual(self.read(adopter, kept, item), (["a", "c"], []))
        for name, rewrite, reason in (
            ("definition", lambda row: {**row, "definition": "sha256:" + "0" * 64}, "its definition changed since the stopped run"),
            ("host", lambda row: {**row, "host": {**row["host"], "platform": "Plan9 4 mips"}}, "it ran on Plan9 4 mips"),
            ("environment", lambda row: {**row, "environment": {**row["environment"], "digest": "sha256:" + "1" * 64}},
             "its environment differs in the value of one of"),
        ):
            with self.subTest(name):
                rows = [rewrite(row) if row["id"] == "c" else row for row in kept["checks"]]
                found, notes = self.read(adopter, kept, {**item, "stoppedRun": {**kept, "checks": rows}})
                self.assertEqual(found, ["a"])
                self.assertEqual(len(notes), 1, notes)
                self.assertTrue(notes[0].startswith("c was run, not reused from the stopped run") and reason in notes[0],
                                notes)

    def test_a_check_the_binding_excludes_from_reuse_is_never_kept_and_runs_again(self) -> None:
        # The stop is the queue's own, under the class's binding, which excludes d: d passed but isn't kept, so a
        # re-queue runs d again, as the same-head re-queue's own run shows.
        adopter = self.stopping()
        item = adopter.item("feature")
        self.assertEqual(adopter.binding["reuse"]["exclude"], [{"check": "d", "why": "it reads the clock"}])
        self.assertIn("d", [row["id"] for row in item["checks"] if row["state"] == "passed"])
        self.assertEqual([row["id"] for row in item["stoppedRun"]["checks"]], ["a", "c"])
        self.assertEqual(self.read(adopter, item["stoppedRun"], item), (["a", "c"], []))

    def test_a_check_another_selected_check_needs_runs_again_so_its_output_is_there(self) -> None:
        # The stopped run kept a and c, and c builds on a: its row holds the definition a stop under this catalogue
        # records, as the queue's own check_definition gives it.
        adopter = self.stopping()
        item = adopter.item("feature")
        kept = item["stoppedRun"]
        checks = [check_entry("a"), check_entry("b", "--flaky-once", "test_b"), check_entry("c", prerequisites=["a"])]
        rows = [{**row, "definition": queue.check_definition(checks[2], adopter.binding)} if row["id"] == "c" else row
                for row in kept["checks"]]
        self.assertEqual(self.read(adopter, kept, {**item, "stoppedRun": {**kept, "checks": rows}}, checks),
                         (["c"], ["a was run, not reused from the stopped run: another check needs its output"]))

    def test_a_batch_run_drops_a_member_s_record_at_its_start(self) -> None:
        adopter = self.stopping()
        self.requeue(adopter)
        self.candidate(adopter, {"src/second.txt": "second\n"}, name="second")
        seen: list[bool] = []

        def at_merge(runner, subject):
            seen.append("stoppedRun" in adopter.item("feature"))

        results = adopter.runner(seams={"before_merge": at_merge}).run_command("batch", ["feature", "second"])
        self.assertEqual([result.document()["outcome"] for result in results][-1], "merged",
                         [result.document() for result in results])
        self.assertTrue(seen)
        self.assertFalse(any(seen), seen)
        self.assertNotIn("stoppedRun", adopter.item("feature"))

    # A batch of feature and second, b failing on a tree with feature's file and d on one with second's: the round stops
    # feature as its culprit and puts second back, and each keeps the passes of the run it was in. d passes on the
    # culprit's prefix and fails on the whole batch, so the two records differ.
    BATCH = [check_entry("a"), check_entry("b", "--fails-with", "src/feature.txt"), check_entry("c"),
             check_entry("d", "--fails-with", "src/second.txt")]

    def stopped_batch(self, names: tuple[str, ...] = ("feature", "second"), fixed: tuple[str, ...] = ("b", "d")
                      ) -> Adopter:
        # No postSync: the fixture's fingerprint names the batch's commit so far, which no later batch rebuilds.
        adopter = self.adopter({"selection": {"lead": True, "catalogue": self.BATCH}, "postSync": []})
        for name in names:
            self.candidate(adopter, {f"src/{name}.txt": f"{name}\n"}, name=name)
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        for subject in names:
            state_tool.select_checks(adopter.state, subject, binding=adopter.binding,
                                     head=adopter.item(subject)["head"], checks=["a", "b", "c", "d"],
                                     reason="the lead's reason", repo=adopter.operator, base_head=adopter.tip("main"))
        self.batch_round(adopter, list(names))
        self.assertEqual([adopter.item(name)["stage"] for name in names], ["stopped"] + ["queued"] * (len(names) - 1))
        for name in fixed:
            Path(f"{adopter.log}.fixed-{name}").write_text("")
        adopter.log.write_text("")
        return adopter

    def batch_round(self, adopter: Adopter, names: list[str]) -> None:
        """One round, so the members put back are not run alone at once."""
        runner = adopter.runner()
        with runner.locked():
            self.assertEqual(runner.batch_round(names, []), names[1:])

    def test_a_stopped_batch_keeps_each_member_s_passes_at_the_tree_its_run_checked(self) -> None:
        adopter = self.stopped_batch()
        culprit, put_back = adopter.item("feature"), adopter.item("second")
        [started] = [entry["id"] for entry in self.journal(adopter, "check.started") if entry["subject"] == "second"]
        # The member put back keeps the whole batch run's passes, at the whole batch's tree: d failed there.
        whole = put_back["stoppedRun"]
        self.assertEqual((whole["head"], whole["baseHead"], whole["started"]),
                         (put_back["head"], adopter.tip("main"), started))
        self.assertEqual([row["id"] for row in whole["checks"]], ["a", "c"])
        # The culprit's record is its failing prefix run's, at the tree that run checked: the base with feature alone,
        # where d passed.
        prefix = culprit["stoppedRun"]
        self.assertEqual((prefix["head"], prefix["baseHead"]), (culprit["head"], adopter.tip("main")))
        self.assertEqual([row["id"] for row in prefix["checks"]], ["a", "c", "d"])
        self.assertNotEqual(prefix["tree"], whole["tree"])
        self.assertEqual(run("rev-parse", f"{prefix['syncedHead']}^{{tree}}", cwd=adopter.operator), prefix["tree"])

    def test_each_member_a_batch_of_three_puts_back_keeps_the_whole_batch_s_tree(self) -> None:
        adopter = self.stopped_batch(("feature", "second", "third"))
        second, third = adopter.item("second")["stoppedRun"], adopter.item("third")["stoppedRun"]
        # The middle member's record is the whole batch's, not its own prefix's, which a pair of them would rebuild.
        self.assertEqual((second["tree"], second["syncedHead"]), (third["tree"], third["syncedHead"]))
        self.assertEqual([row["id"] for row in second["checks"]], ["a", "c"])

    def test_a_stopped_batch_re_queued_at_the_same_heads_and_base_runs_only_the_failed_checks(self) -> None:
        adopter = self.stopped_batch()
        whole = adopter.item("second")["stoppedRun"]
        self.requeue(adopter)
        results = adopter.runner().run_command("batch", ["feature", "second"])
        self.assertEqual({result.document()["candidate"]: result.document()["outcome"] for result in results},
                         {"feature": "merged", "second": "merged"}, [result.document() for result in results])
        self.assertEqual(self.runs(adopter), {"always": 1, "b": 1, "d": 1})
        reused = self.journal(adopter, "check.reused")
        # Each member's record of the batch journals the reuse, from the record that stood: second's.
        self.assertEqual([(entry["subject"], entry["data"]["check"], entry["data"]["from"]) for entry in reused],
                         [(subject, name, "second") for name in ("a", "c") for subject in ("feature", "second")])
        self.assertTrue(all(entry["data"]["head"] == whole["checks"][0]["head"] for entry in reused), reused)
        notes = " ".join(note for result in results for note in result.document()["notes"])
        self.assertIn("nothing was reused from feature's stopped run: the synced tree is not the one it checked", notes)

    def test_a_batch_that_stops_again_keeps_the_passes_it_reused(self) -> None:
        adopter = self.stopped_batch(fixed=("d",))
        first = adopter.item("second")["stoppedRun"]["started"]
        self.requeue(adopter)
        # b still fails: the batch stops on feature again, having reused a and c from second's record.
        self.batch_round(adopter, ["feature", "second"])
        again = adopter.item("second")["stoppedRun"]
        self.assertNotEqual(again["started"], first)
        self.assertEqual({row["id"]: row["started"] for row in again["checks"]},
                         {"a": first, "c": first, "d": again["started"]})

    def test_a_stopped_batch_re_queued_after_the_base_moved_runs_every_check_and_says_why(self) -> None:
        adopter = self.stopped_batch()
        before = adopter.tip("main")
        after = adopter.advance_base({"docs/other.txt": "other\n"})
        self.requeue(adopter)
        results = adopter.runner().run_command("batch", ["feature", "second"])
        self.assertEqual(self.runs(adopter), {"always": 1, "a": 1, "b": 1, "c": 1, "d": 1})
        self.assertEqual(self.journal(adopter, "check.reused"), [])
        notes = " ".join(note for result in results for note in result.document()["notes"])
        for subject in ("feature", "second"):
            self.assertIn(f"nothing was reused from {subject}'s stopped run: the base moved from {before[:10]} to "
                          f"{after[:10]}", notes)

    def test_a_stopped_batch_re_queued_under_changed_check_definitions_runs_every_check(self) -> None:
        adopter = self.stopped_batch()
        # The selected checks' definitions changed since the run: each kept pass stands for another check, so none does.
        kept = adopter.item("second")["stoppedRun"]
        rows = [{**row, "definition": "sha256:" + "0" * 64} for row in kept["checks"]]
        state = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=state["version"],
                         selector="queue[subject=second]", changes={"stoppedRun": {**kept, "checks": rows}})
        self.requeue(adopter)
        results = adopter.runner().run_command("batch", ["feature", "second"])
        self.assertEqual(self.runs(adopter), {"always": 1, "a": 1, "b": 1, "c": 1, "d": 1})
        self.assertEqual(self.journal(adopter, "check.reused"), [])
        notes = " ".join(note for result in results for note in result.document()["notes"])
        for name in ("a", "c"):
            self.assertIn(f"{name} was run, not reused from second's stopped run: its definition changed since the "
                          "stopped run", notes)

    def test_a_batch_culprit_re_queued_alone_reuses_its_prefix_run_s_passes(self) -> None:
        adopter = self.stopped_batch()
        prefix = adopter.item("feature")["stoppedRun"]
        self.requeue(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        # Alone on the same base, its sync reproduces the prefix's tree.
        self.assertEqual(run("rev-parse", f"{adopter.item('feature')['syncedHead']}^{{tree}}", cwd=adopter.operator),
                         prefix["tree"])
        self.assertEqual([entry["data"]["check"] for entry in self.journal(adopter, "check.reused")], ["a", "c", "d"])
        self.assertEqual(self.runs(adopter), {"always": 1, "b": 1})

    def test_a_new_hand_off_at_another_head_reuses_nothing_from_the_stopped_run(self) -> None:
        adopter = self.stopping()
        state = state_tool.read_state(adopter.state)
        lanes = [{"id": "lane-1", "title": "Lane 1", "focus": "", "state": "working", "waitingOn": None,
                  "since": state_tool.now()}]
        state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={"lanes": lanes})
        head = adopter.lane_commit("feature", {"src/feature.txt": "feature two\n"})
        state_tool.handoff(adopter.state, lane="lane-1", subject="feature", head=head, change_request="cr")
        # The hand-off drops the record, as it drops the run's selection: it was for other code.
        self.assertNotIn("stoppedRun", adopter.item("feature"))

    def test_a_record_naming_another_head_or_tree_reuses_nothing(self) -> None:
        # However a record outlived its head, or a sync made another tree of it, a run there never stands on it. The
        # record is the real stop's, with only the field each case is about changed.
        adopter = self.stopping()
        item = adopter.item("feature")
        kept = item["stoppedRun"]
        for field, why in (("head", "it was for another head"), ("tree", "the synced tree is not the one it checked")):
            with self.subTest(field):
                other = adopter.tip("main") if field == "head" else run("rev-parse", "main^{tree}", cwd=adopter.operator)
                found, notes = self.read(adopter, kept, {**item, "stoppedRun": {**kept, field: other}})
                self.assertEqual(found, [])
                self.assertEqual([note.split(",")[0] if field == "head" else note for note in notes],
                                 [f"nothing was reused from the stopped run: {why}"])

    def test_a_stop_from_a_broken_base_keeps_nothing(self) -> None:
        adopter = self.adopter()
        adopter.advance_base({"src/app.txt": "FAIL on base\n", "gen/generated.txt": "FAIL on base\nlib one\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertNotIn("stoppedRun", adopter.item("feature"))

    def test_a_stop_from_a_supersede_keeps_nothing(self) -> None:
        adopter = self.selected()
        state = state_tool.read_state(adopter.state)
        lanes = [{"id": "lane-1", "title": "Lane 1", "focus": "", "state": "working", "waitingOn": None,
                  "since": state_tool.now()}]
        state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={"lanes": lanes},
                         assignments={"/meta/handoffsNeedAcceptance": True})
        heads: list[str] = []

        def accepted_as_it_stops(runner, subject):
            # The lead accepts a new hand-off between the failure and the stop's write: the row is the new head's.
            heads.append(new := adopter.lane_commit("feature", {"src/feature.txt": "feature two\n"}))
            state_tool.handoff(adopter.state, lane="lane-1", subject="feature", head=new, change_request="cr")
            state_tool.accept_handoff(adopter.state, "feature")

        results = self.run_queue(adopter, "feature", seams={"before_stop_write": accepted_as_it_stops})
        self.assertEqual(results[-1].document()["stop"]["reason"], "check_failed", results[-1].document()["stop"])
        row = adopter.item("feature")
        self.assertEqual((row["stage"], row["head"]), ("queued", heads[0]))
        self.assertNotIn("stoppedRun", row)


class MergeSlotQueueTests(MergeQueueTestCase):
    """Two deliveries' queues on one base share its merge slot, so neither moves the base under the other's check."""

    run_quietly = True

    def second_delivery(self, adopter: Adopter) -> tuple[Path, Path]:
        """Delivery B: a linked worktree of the operator's repository, with a state folder of its own."""
        checkout = self.directory / "operator-b"
        run("worktree", "add", "-q", "--detach", str(checkout), "origin/main", cwd=adopter.operator)
        state = self.directory / "state-b"
        state_tool.init(state, "Delivery B")
        return checkout, state

    @staticmethod
    def enqueue_in(state: Path, subject: str, head: str) -> None:
        current = state_tool.read_state(state)
        item = {"order": len(current["queue"]) + 1, "subject": subject, "title": f"Candidate {subject}",
                "lane": "lane-1", "stage": "queued", "head": head, "syncedHead": None, "leadInputs": [],
                "reportedRounds": 2, "runId": None, "checks": []}
        state_tool.patch(state, writer="lead", version=current["version"], changes={"queue": [*current["queue"], item]})

    def journal_kinds(self, state: Path) -> list[str]:
        return [entry["kind"] for entry in state_tool.read_journal(state)]

    def waiters(self, adopter: Adopter) -> list[str]:
        waiting = state_tool.merge_slot_path(adopter.operator, "main").parent / "waiting" / "main"
        return sorted(entry.name for entry in waiting.iterdir()) if waiting.is_dir() else []

    def holder(self, adopter: Adopter) -> dict | None:
        return state_tool.slot_holder(state_tool.merge_slot_path(adopter.operator, "main"))

    def hold(self, adopter: Adopter, delivery: str = "Delivery C") -> subprocess.Popen:
        """Another delivery's command holding the slot, stopped by its pid when the test lets it go."""
        ready = self.directory / "held"
        holder = subprocess.Popen([PY, "-B", "-c", HOLD_SLOT, str(SCRIPTS), str(adopter.operator), "main", delivery,
                                   str(ready), str(self.directory / "never")])
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait(30)))
        deadline = time.monotonic() + 30
        while not ready.exists():
            self.assertIsNone(holder.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        return holder

    def test_one_deliverys_check_holds_the_slot_and_the_other_merges_after_it_on_its_merged_head(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("hang", "--hang-once")]})
        checkout_b, state_b = self.second_delivery(adopter)
        self.candidate(adopter, {"src/a.txt": "a\n"}, name="a")
        b_head = adopter.lane_commit("b", {"src/b.txt": "b\n"})
        self.enqueue_in(state_b, "b", b_head)
        hang, started = Path(str(adopter.log) + ".hang"), Path(str(adopter.log) + ".started")
        hang.write_text("")
        self.addCleanup(hang.unlink, True)
        a_results: list = []
        b_results: list = []
        a_turn = threading.Thread(target=lambda: a_results.extend(self.run_queue(adopter, "a")))
        a_turn.start()
        deadline = time.monotonic() + 60
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        b_runner = queue.Runner(checkout_b, state_b, remote="origin", base="main", slot_wait=60)
        b_turn = threading.Thread(target=lambda: b_results.extend(b_runner.run_command("run", ["b"])))
        b_turn.start()
        try:
            # While A's check waits, B waits for the slot: the holder file names A, and B has checked nothing.
            while not self.waiters(adopter) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(self.waiters(adopter), "delivery B never waited for the slot")
            self.assertEqual(self.holder(adopter)["delivery"], "Fixture delivery")
            self.assertNotIn("check.started", self.journal_kinds(state_b))
        finally:
            hang.unlink()
            a_turn.join(120)
            b_turn.join(120)
        self.assertEqual(a_results[-1].document()["outcome"], "merged", a_results[-1].document()["stop"])
        self.assertEqual(b_results[-1].document()["outcome"], "merged", b_results[-1].document()["stop"])
        merged_a = a_results[-1].document()["mergedHead"]
        [b_sync] = [result.document() for result in b_results if result.document()["subcommand"] == "sync"]
        self.assertEqual(b_sync["baseHead"], merged_a)
        self.assertEqual([result.document()["stop"] for result in b_results if result.document()["stop"]], [])
        for kind in ("check.retried", "check.carried", "candidate.stopped"):
            self.assertNotIn(kind, self.journal_kinds(state_b))
        self.assertEqual(self.waiters(adopter), [])

    def test_a_failed_and_a_timed_out_check_let_the_slot_go_to_the_other_deliverys_next_turn(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("hang", "--hang-once", timeoutSeconds=2)]})
        checkout_b, state_b = self.second_delivery(adopter)
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"}, name="failing")
        self.assertStopped(self.run_queue(adopter, "failing"), "check_failed")
        hang = Path(str(adopter.log) + ".hang")
        hang.write_text("")
        self.candidate(adopter, {"src/slow.txt": "slow\n"}, name="slow")
        stopped = self.run_queue(adopter, "slow")[-1].document()
        self.assertIn(stopped["outcome"], ("stopped", "refused"))
        hang.unlink()
        b_head = adopter.lane_commit("b", {"src/b.txt": "b\n"})
        self.enqueue_in(state_b, "b", b_head)
        held_by: list = []
        b_runner = queue.Runner(checkout_b, state_b, remote="origin", base="main", slot_wait=0,
                                seams={"before_merge": lambda runner, subject: held_by.append(self.holder(adopter))})
        results = b_runner.run_command("run", ["b"])
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(held_by[0]["delivery"], "Delivery B")

    def test_a_slot_held_past_the_wait_leaves_the_candidate_queued_and_a_later_turn_takes_it(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        holder = self.hold(adopter)
        through = len(state_tool.read_journal(adopter.state))
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0,
                              slot_wait=0.3)
        self.assertEqual(results, [])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(state_tool.read_journal(adopter.state)[through:], [])
        self.assertEqual(self.waiters(adopter), [])
        # The holder is stopped by its pid; the operating system lets its lock go, and the next turn takes it.
        holder.kill()
        holder.wait(30)
        self.assertEqual(self.holder(adopter)["delivery"], "Delivery C")
        seen: list = []
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0,
                              slot_wait=0, seams={"before_merge": lambda runner, subject: seen.append(self.holder(adopter))})
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(seen[0]["delivery"], "Fixture delivery")
        kinds = self.journal_kinds(adopter.state)
        self.assertNotIn("candidate.stopped", kinds)
        self.assertNotIn("base.broken", kinds)

    def test_a_free_slot_whose_holder_file_names_a_live_process_is_taken_at_once_and_rewritten(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        sleeper = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait(30)))
        lock = state_tool.merge_slot_path(adopter.operator, "main")
        lock.parent.mkdir(parents=True, exist_ok=True)
        (lock.parent / "main.holder").write_text(json.dumps({"delivery": "Delivery C", "pid": sleeper.pid,
                                                             "since": "2026-11-15T00:00:00Z"}))
        seen: list = []
        results = self.run_queue(adopter, "feature", slot_wait=0,
                                 seams={"before_merge": lambda runner, subject: seen.append(self.holder(adopter))})
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual((seen[0]["delivery"], seen[0]["pid"]), ("Fixture delivery", os.getpid()))

    def test_with_one_delivery_the_queue_still_takes_its_own_lock_and_journals_as_before(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        held: list = []

        def probe(runner, subject):
            for lock in (adopter.state / state_tool.QUEUE_LOCK, state_tool.merge_slot_path(adopter.operator, "main")):
                with self.assertRaises(state_tool.StateError) as taken:
                    with state_tool.file_lock(lock, timeout=0):
                        pass
                held.append(taken.exception.code)

        results = self.run_queue(adopter, "feature", seams={"before_merge": probe})
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(held, ["lock_timeout", "lock_timeout"])
        # The command let the slot go as it ended: a post-merge fullHealth, which runs after it, holds nothing.
        self.assertIsNone(self.holder(adopter))
        with state_tool.merge_slot(adopter.operator, "main", delivery="Delivery C", timeout=0):
            pass
        self.assertEqual([kind for kind in self.journal_kinds(adopter.state) if kind not in ("decision.recorded",)],
                         ["check.started", "check.finished", "candidate.merged"])

    def test_a_queue_waits_for_a_held_slot_within_the_bindings_check_timeout_by_default(self) -> None:
        adopter = self.adopter({"checkTimeoutSeconds": 2})
        self.candidate(adopter)
        self.hold(adopter)
        seen: list[list[str]] = []
        results: list = []
        began = time.monotonic()
        # No slot_wait: the wait is checkTimeoutSeconds in the binding as this checkout last fetched it.
        command = threading.Thread(target=lambda: results.extend(adopter.runner().run_command("run", ["feature"])))
        command.start()
        while command.is_alive():
            seen.append(self.waiters(adopter))
            time.sleep(0.02)
        command.join()
        waited = time.monotonic() - began
        self.assertEqual(results[-1].document()["stop"]["reason"], "queue_locked", results[-1].document()["stop"])
        self.assertIn("Delivery C", results[-1].document()["stop"]["detail"])
        self.assertIn([str(os.getpid())], seen)
        # Within the binding's 2s, and no longer: a wait from anywhere else would overrun it.
        self.assertGreaterEqual(waited, 1.5)
        self.assertLess(waited, 4.5)
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_queue_command_takes_the_slot_before_its_own_queue_lock(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        seen: list = []
        results: list = []
        with state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK):
            command = threading.Thread(
                target=lambda: results.extend(adopter.runner(lock_wait=1).run_command("run", ["feature"])))
            command.start()
            while command.is_alive():
                seen.append(self.holder(adopter))
                time.sleep(0.02)
            command.join()
        # While it waited for the queue lock it already held the slot, under this delivery's name.
        self.assertIn("Fixture delivery", [holder["delivery"] for holder in seen if holder])
        self.assertEqual(results[-1].document()["stop"]["reason"], "queue_locked")
        self.assertIn("another runner holds the queue", results[-1].document()["stop"]["detail"])
        self.assertIsNone(self.holder(adopter))

    def test_a_turn_that_merged_lets_a_waiter_go_first_on_the_next(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, name="first")
        asked: list[bool] = []
        real = state_tool.merge_slot

        def recording(*args, **kwargs):
            asked.append(kwargs.get("after_merge", False))
            return real(*args, **kwargs)

        def hand_in_another(runner, subject):
            if subject == "first":
                self.candidate(adopter, {"src/second.txt": "second\n"}, name="second")

        with mock.patch.object(queue.delivery_state, "merge_slot", recording):
            results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True,
                                  poll=0, seams={"before_merge": hand_in_another})
        self.assertEqual([result.document()["outcome"] for result in results if result.document()["subcommand"] == "merge"],
                         ["merged", "merged"])
        self.assertEqual(asked, [False, True])


class ServeTests(MergeQueueTestCase):
    """serve takes what is queued, in order, as a batch or alone, until the queue is idle or the lead holds it."""

    def serve(self, adopter: Adopter, **options: object) -> list:
        return queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, **options)

    def outcomes(self, results: list) -> list[tuple]:
        return [(result.document()["subcommand"], result.document()["candidate"], result.document()["outcome"])
                for result in results]

    def test_an_empty_queue_does_nothing(self) -> None:
        adopter = self.adopter()
        self.assertEqual(self.serve(adopter), [])

    def test_one_queued_candidate_merges_alone(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        results = self.serve(adopter)
        self.assertEqual(self.outcomes(results)[-1], ("merge", "feature", "merged"))
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        # Every result is written down, as the command line's are.
        self.assertEqual(len(list((adopter.state / "results").glob("*.json"))), len(results))

    def test_two_queued_candidates_run_as_one_batch(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        results = self.serve(adopter)
        self.assertEqual(self.outcomes(results), [("batch", "first", "merged"), ("batch", "second", "merged")])

    def test_a_known_flake_is_retried_once_under_serve(self) -> None:
        flakes = [{"check": "suite", "tests": ["test_launcher_.*"], "ref": "FLAKE-7"}]
        adopter = self.adopter({"alwaysRun": [check_entry("suite", "--flaky-once", "test_launcher_cancel")],
                                "checkOutput": {"failurePattern": r"^FAIL: (?P<id>\S+)"}, "flakes": flakes})
        self.candidate(adopter)
        self.serve(adopter)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        retried = [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "check.retried"]
        self.assertEqual(len(retried), 1)

    def test_a_hold_pauses_serve(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"],
                         changes={"meta": {"hold": {"reason": "release in progress", "since": "2026-10-21T10:00:00Z"}}})
        self.assertEqual(self.serve(adopter), [])
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_hand_off_waiting_for_the_lead_is_not_taken(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"], selector="queue[subject=feature]",
                         changes={"pending": True})
        self.assertEqual(self.serve(adopter), [])

    def test_a_merge_the_queue_records_ends_a_wait_set_while_it_ran(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)

        def lead_sets_the_wait(runner, subject) -> None:
            current = state_tool.read_state(adopter.state)
            state_tool.patch(adopter.state, writer="lead", version=current["version"],
                             selector=f"queue[subject={subject}]", changes={"pending": True})

        results = self.serve(adopter, seams={"before_merge": lead_sets_the_wait})
        self.assertEqual([entry for entry in self.outcomes(results) if entry[2] == "merged"],
                         [("merge", "feature", "merged")])
        item = adopter.item("feature")
        self.assertEqual(item["stage"], "merged")
        self.assertNotIn("pending", item)

    def test_serve_takes_work_queued_while_it_runs(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")

        def queue_another(runner, subject) -> None:
            if subject == "first" and not any(item["subject"] == "second" for item in runner.state()["queue"]):
                self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")

        results = self.serve(adopter, seams={"before_merge": queue_another})
        self.assertEqual([entry for entry in self.outcomes(results) if entry[2] == "merged"],
                         [("merge", "first", "merged"), ("merge", "second", "merged")])

    def test_a_queue_stopping_result_ends_serve(self) -> None:
        adopter = self.adopter()
        # The unit check fails on the base itself: the first candidate stops the queue.
        adopter.advance_base({"src/app.txt": "FAIL\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        results = self.serve(adopter)
        self.assertTrue(results[-1].document()["stop"]["queueStopped"])
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="later")
        results = self.serve(adopter)
        # Until the lead confirms the base, serve takes nothing more.
        self.assertEqual(results, [])
        self.assertEqual(adopter.item("later")["stage"], "queued")
        adopter.advance_base({"src/app.txt": "app one\n"})
        state_tool.append_journal(adopter.state, kind="base.repaired",
                                  data={"source": "lead", "head": adopter.tip("main"), "why": "The base passes again"})
        self.serve(adopter)
        self.assertEqual(adopter.item("later")["stage"], "merged")

    def test_a_partial_landing_pauses_serve_until_the_base_is_confirmed(self) -> None:
        adopter = self.adopter()
        for name, changes in (("first", {"src/lib.txt": "lib two\n"}), ("second", {"src/app.txt": "app two\n"}),
                              ("third", {"src/extra.txt": "extra\n"})):
            self.candidate(adopter, changes, name=name)

        def refuse_second(runner, subject) -> None:
            if subject == "second":
                os.environ["MQ_MERGE"] = "refuse"

        self.addCleanup(os.environ.pop, "MQ_MERGE", None)
        self.serve(adopter, seams={"before_batch_landing": refuse_second})
        os.environ.pop("MQ_MERGE", None)
        self.assertEqual(adopter.item("first")["stage"], "merged")
        self.assertEqual(adopter.item("third")["stage"], "queued")
        self.assertIn("base.broken", [entry["kind"] for entry in state_tool.read_journal(adopter.state)])
        # The base holds a prefix checked only as part of the batch: nothing more is taken until it is confirmed.
        self.assertEqual(self.serve(adopter), [])
        self.assertEqual(adopter.item("third")["stage"], "queued")

    def test_serve_records_nothing_while_another_runner_holds_the_queue(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        with state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK):
            self.assertEqual(self.serve(adopter), [])
        self.assertEqual(list((adopter.state / "results").glob("*.json")), [])
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def break_checkout(self, adopter: Adopter) -> Callable[[], None]:
        """Take the operator's checkout away, as a removed clone would; the returned call puts it back."""
        git, away = adopter.operator / ".git", adopter.operator / ".git-away"
        git.rename(away)
        return lambda: away.rename(git)

    def blockers(self, adopter: Adopter) -> list[dict]:
        return [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "serving.held"]

    def test_a_checkout_removed_between_turns_holds_serve_and_stops_nothing(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        real = queue.Runner.recover
        restore: list[Callable[[], None]] = []

        def break_after_startup(runner) -> None:
            # The startup check has passed; the checkout goes before the first turn takes anything.
            if not restore:
                restore.append(self.break_checkout(adopter))
            real(runner)

        with mock.patch.object(queue.Runner, "recover", break_after_startup):
            results = self.serve(adopter)
        self.assertEqual(results, [])
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        self.assertIn("top level of a checkout", hold["reason"])
        [blocker] = self.blockers(adopter)
        self.assertFacts(blocker, "serving.held",
                         {"why": f"Serving is held: {hold['reason']}. Repair it, then clear meta.hold."})
        self.assertIsNone(blocker["subject"])
        # The lead's wait wakes on the hold, as it did when the hold was journaled as a blocker.
        self.assertIn("serving.held", state_tool.WAIT_KINDS)
        self.assertEqual([adopter.item(name)["stage"] for name in ("first", "second")], ["queued", "queued"])
        self.assertNotIn("candidate.stopped", [entry["kind"] for entry in state_tool.read_journal(adopter.state)])
        self.assertTrue(state_tool.show(adopter.state)["status"]["text"].startswith("Serving is paused: "))
        # Repaired and released by the lead: the queue lands in order, with no lane handing anything off again.
        restore[0]()
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"], assignments={"/meta/hold": None})
        self.assertEqual(self.outcomes(self.serve(adopter)), [("batch", "first", "merged"), ("batch", "second", "merged")])

    def test_a_binding_made_invalid_mid_run_holds_serve_with_its_reason(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.recover
        broken: list[bool] = []

        def break_after_startup(runner) -> None:
            if not broken:
                broken.append(True)
                adopter.advance_base({".agents/orchestration.json": "{ not json\n"})
            real(runner)

        with mock.patch.object(queue.Runner, "recover", break_after_startup):
            self.serve(adopter)
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        self.assertIn(".agents/orchestration.json", hold["reason"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(len(self.blockers(adopter)), 1)

    def test_a_setup_that_breaks_during_a_turn_holds_serve_without_stopping_its_candidates(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.run_command
        restore: list[Callable[[], None]] = []

        def break_then_run(runner, *args, **kwargs):
            if not restore:
                restore.append(self.break_checkout(adopter))
            return real(runner, *args, **kwargs)

        with mock.patch.object(queue.Runner, "run_command", break_then_run):
            results = self.serve(adopter)
        self.assertEqual(results[-1].document()["stop"]["reason"], "binding_invalid")
        # The refusal was the setup's, not the candidate's: the candidate waits, and serving is held.
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertIn("top level of a checkout", state_tool.read_state(adopter.state)["meta"]["hold"]["reason"])
        self.assertEqual(len(self.blockers(adopter)), 1)
        restore[0]()

    def release_hold(self, adopter: Adopter) -> None:
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"], assignments={"/meta/hold": None})

    def test_a_setup_that_breaks_between_sync_and_check_puts_the_candidate_back(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        restore: list[Callable[[], None]] = []

        def break_once(runner, subject) -> None:
            if not restore:
                restore.append(self.break_checkout(adopter))

        self.serve(adopter, seams={"after_sync": break_once})
        item = adopter.item("feature")
        # Synced, then the setup went: the candidate is queued again, not left synced or stopped.
        self.assertEqual((item["stage"], item["checks"]), ("queued", []))
        self.assertIn("top level of a checkout", state_tool.read_state(adopter.state)["meta"]["hold"]["reason"])
        self.assertEqual(len(self.blockers(adopter)), 1)
        restore[0]()
        self.release_hold(adopter)
        self.serve(adopter)
        self.assertEqual(adopter.item("feature")["stage"], "merged")

    def test_a_candidate_put_back_after_its_sync_was_pushed_merges_once_the_hold_is_cleared(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.check
        restore: list[Callable[[], None]] = []

        def break_then_check(runner, subject, result):
            # Sync has pushed its synced head to the candidate's branch; the setup goes before the check.
            if not restore:
                restore.append(self.break_checkout(adopter))
            return real(runner, subject, result)

        with mock.patch.object(queue.Runner, "check", break_then_check):
            self.serve(adopter)
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        restore[0]()
        self.release_hold(adopter)
        self.serve(adopter)
        self.assertEqual(adopter.item("feature")["stage"], "merged")

    def test_a_batch_put_back_after_a_member_was_pushed_merges_once_the_hold_is_cleared(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        real = queue.Runner.merge
        restore: list[Callable[[], None]] = []

        def break_then_merge(runner, subject, result, **kwargs):
            # The batch has pushed its first member's synced head; the setup goes before that member's merge begins.
            if not restore:
                restore.append(self.break_checkout(adopter))
            return real(runner, subject, result, **kwargs)

        with mock.patch.object(queue.Runner, "merge", break_then_merge):
            self.serve(adopter)
        self.assertEqual([adopter.item(name)["stage"] for name in ("first", "second")], ["queued", "queued"])
        restore[0]()
        self.release_hold(adopter)
        self.serve(adopter)
        self.assertEqual([adopter.item(name)["stage"] for name in ("first", "second")], ["merged", "merged"])

    def test_a_candidate_put_back_after_its_checks_ran_has_them_cleared(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        restore: list[Callable[[], None]] = []

        def break_once(runner, subject) -> None:
            if not restore:
                restore.append(self.break_checkout(adopter))

        self.serve(adopter, seams={"before_merge": break_once})
        restore[0]()
        item = adopter.item("feature")
        # Checked, then the setup went before the merge began: back to queued, its checks to run again.
        self.assertEqual((item["stage"], item["checks"]), ("queued", []))

    def test_a_candidate_whose_check_failed_as_the_setup_broke_is_checked_again_and_named(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "FAIL\n"})
        real = queue.Runner.check
        restore: list[Callable[[], None]] = []

        def check_then_break(runner, subject, result):
            try:
                return real(runner, subject, result)
            finally:
                if not restore:
                    restore.append(self.break_checkout(adopter))

        with mock.patch.object(queue.Runner, "check", check_then_break):
            self.serve(adopter)
        restore[0]()
        # The failure may have been the setup's: it is put back, to be checked again, and the blocker says so.
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertIsNotNone(state_tool.read_state(adopter.state)["meta"]["hold"])
        [blocker] = self.blockers(adopter)
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        self.assertFacts(blocker, "serving.held", {"why": f"Serving is held: {hold['reason']}. Repair it, then clear "
                                                               "meta.hold. Put back to queued, to be taken again: feature."})

    def test_a_candidate_the_lead_moved_during_the_turn_is_not_put_back(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.check
        restore: list[Callable[[], None]] = []
        newer: list[str] = []

        def move_then_break(runner, subject, result):
            if not restore:
                newer.append(adopter.lane_commit("feature", {"src/app.txt": "app three\n"}))
                adopter.lead_set("feature", head=newer[0])
                restore.append(self.break_checkout(adopter))
            return real(runner, subject, result)

        with mock.patch.object(queue.Runner, "check", move_then_break):
            self.serve(adopter)
        restore[0]()
        item = adopter.item("feature")
        self.assertEqual(item["head"], newer[0])
        self.assertNotEqual(item["stage"], "queued", "only the head serve took is put back")

    def test_a_setup_that_breaks_during_a_batch_puts_its_members_back(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        restore: list[Callable[[], None]] = []

        def break_once(runner, subject) -> None:
            if not restore:
                restore.append(self.break_checkout(adopter))

        # Checked as a batch, then the setup goes before the first member lands.
        self.serve(adopter, seams={"before_batch_landing": break_once})
        self.assertEqual([adopter.item(name)["stage"] for name in ("first", "second")], ["queued", "queued"])
        self.assertIsNotNone(state_tool.read_state(adopter.state)["meta"]["hold"])
        restore[0]()
        self.release_hold(adopter)
        self.assertEqual(self.outcomes(self.serve(adopter)), [("batch", "first", "merged"), ("batch", "second", "merged")])

    def test_a_candidate_whose_merge_had_begun_is_never_put_back(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.set_item
        restore: list[Callable[[], None]] = []

        def break_once_merging(runner, subject, **fields) -> None:
            real(runner, subject, **fields)
            if fields.get("stage") == "merging" and not restore:
                # The forge may already have the merge: putting it back could merge it twice.
                restore.append(self.break_checkout(adopter))

        with mock.patch.object(queue.Runner, "set_item", break_once_merging):
            self.serve(adopter)
        restore[0]()
        self.assertEqual(adopter.item("feature")["stage"], "stopped")
        self.assertIsNotNone(state_tool.read_state(adopter.state)["meta"]["hold"])
        [blocker] = self.blockers(adopter)
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        self.assertFacts(blocker, "serving.held", {"why": f"Serving is held: {hold['reason']}. Repair it, then clear "
                                                               "meta.hold. Stopped while it broke, after their merge began, so "
                                                               "check the forge before handing them off again: feature."})

    def test_a_check_that_meets_another_runner_holds_nothing_and_stops_nothing(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        held = contextlib.ExitStack()
        self.addCleanup(held.close)
        real = queue.Runner.recover

        def lock_after_startup(runner) -> None:
            real(runner)
            if not held._exit_callbacks:
                held.enter_context(state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK))

        with mock.patch.object(queue.Runner, "recover", lock_after_startup):
            self.assertEqual(self.serve(adopter), [])
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"].get("hold"))
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_refusal_whose_cause_cannot_be_checked_stops_nothing(self) -> None:
        adopter = self.adopter()
        adopter.enqueue("first", adopter.lane_commit("first", {"src/lib.txt": "lib two\n"}), lead_inputs=["nope"])
        real = queue._setup_stop

        def unknown_after_the_turn(*args, held: bool = False, **kwargs):
            # The turn's own check of its setup, under its lock, finding the queue held: the cause can't be checked.
            result, binding, candidate = real(*args, held=held, **kwargs)
            if held:
                result.stop = {"reason": "queue_locked", "detail": "another runner holds the queue", "paths": [],
                               "queueStopped": False}
            return result, binding, candidate

        with mock.patch.object(queue, "_setup_stop", unknown_after_the_turn):
            self.serve(adopter)
        # The cause is unknown: the candidate waits for the next turn.
        self.assertEqual(adopter.item("first")["stage"], "queued")
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"].get("hold"))

    def test_the_hold_s_reason_is_one_short_line(self) -> None:
        adopter = self.adopter()
        detail = "\n  fatal: unable to access 'remote': " + "word " * 100 + "\n  Could not resolve host\n"
        queue.hold_for_setup(adopter.state, detail)
        reason = state_tool.read_state(adopter.state)["meta"]["hold"]["reason"]
        self.assertNotIn("\n", reason)
        self.assertNotIn("resolve host", reason, "only the first line")
        self.assertLessEqual(len(reason), 240)
        self.assertTrue(reason.endswith("word..."), reason[-20:])
        self.assertTrue(reason.startswith("serve cannot use its setup: fatal: unable to access 'remote':"))

    def test_a_candidate_whose_check_fails_stops_alone_and_holds_nothing(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "FAIL\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        self.serve(adopter)
        self.assertEqual((adopter.item("first")["stage"], adopter.item("second")["stage"]), ("stopped", "merged"))
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"].get("hold"))
        self.assertEqual(self.blockers(adopter), [])

    def test_a_hold_already_set_is_never_replaced_by_serve(self) -> None:
        adopter = self.adopter()
        lead_hold = {"reason": "release in progress", "since": "2026-10-21T10:00:00Z"}
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"], changes={"meta": {"hold": lead_hold}})
        # The lead held serving while a turn ran; that turn's setup refusal leaves the lead's hold as it is.
        queue.hold_for_setup(adopter.state, "--repo must be the top level of a checkout")
        self.assertEqual(state_tool.read_state(adopter.state)["meta"]["hold"], lead_hold)
        self.assertEqual(self.blockers(adopter), [])

    def test_a_refused_candidate_stops_once_and_is_not_taken_again(self) -> None:
        adopter = self.adopter()
        # A lead input the binding does not declare: the runner refuses the candidate before doing anything.
        adopter.enqueue("first", adopter.lane_commit("first", {"src/lib.txt": "lib two\n"}), lead_inputs=["nope"])
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        polls: list[float] = []

        def sleep(seconds: float) -> None:
            polls.append(seconds)
            if len(polls) == 3:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", poll=0, sleep=sleep)
        self.assertEqual(adopter.item("second")["stage"], "merged")
        # It stops, as any stop does, and waits for its lane to hand it off again: idle polls retake nothing.
        self.assertEqual(adopter.item("first")["stage"], "stopped")
        documents = [json.loads(path.read_text()) for path in (adopter.state / "results").glob("*.json")]
        self.assertEqual([document["stop"]["reason"] for document in documents if document["candidate"] == "first"],
                         ["binding_invalid"])
        stops = [entry for entry in state_tool.read_journal(adopter.state)
                 if entry["kind"] == "candidate.stopped" and entry["subject"] == "first"]
        self.assertEqual(len(stops), 1)

    def test_a_candidate_handed_off_again_after_its_refusal_keeps_its_new_head(self) -> None:
        adopter = self.adopter()
        adopter.enqueue("first", adopter.lane_commit("first", {"src/lib.txt": "lib two\n"}), lead_inputs=["nope"])
        real = queue.Runner._run_locked
        newer: list[str] = []

        def refused_then_handed_again(runner, *args, **kwargs):
            taken = real(runner, *args, **kwargs)
            if not newer:
                # The lane hands it off again, at a new head, between the refusal and serve's stop: a lane's write
                # takes no queue lock.
                newer.append(adopter.lane_commit("first", {"src/lib.txt": "lib three\n"}))
                adopter.lead_set("first", head=newer[0], leadInputs=[])
            return taken

        with mock.patch.object(queue.Runner, "_run_locked", refused_then_handed_again):
            results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True,
                                  sleep=lambda seconds: None)
        self.assertEqual(results[0].document()["stop"]["reason"], "binding_invalid")
        item = adopter.item("first")
        # The new head waits to be taken on its own merits; serve's stop was for the head it refused.
        self.assertEqual((item["head"], item["stage"]), (newer[0], "queued"))

    def test_a_closed_output_on_any_system_leaves_serve_serving(self) -> None:
        # POSIX says broken pipe; Windows reports the same closed pipe as a plain invalid argument.
        for error in (BrokenPipeError(), OSError(errno.EINVAL, "Invalid argument")):
            with self.subTest(error=type(error).__name__):
                output = mock.Mock()
                output.buffer.write.side_effect = error
                with mock.patch.object(queue.sys, "stdout", output), mock.patch.object(queue.os, "open", return_value=99), \
                        mock.patch.object(queue.os, "dup2") as replaced:
                    queue.write_document_line({"outcome": "merged"})
                replaced.assert_called_once_with(99, output.fileno.return_value)

    def test_a_reader_that_goes_away_leaves_serve_serving(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        serving = subprocess.Popen(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "serve", "--poll", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: serving.poll() is None and serving.kill())
        serving.stdout.close()  # type: ignore[union-attr]
        deadline = time.monotonic() + 120
        while adopter.item("first")["stage"] != "merged" and serving.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(adopter.item("first")["stage"], "merged")
        # Serving goes on with nobody reading: it takes work queued after the reader left.
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        while adopter.item("second")["stage"] != "merged" and serving.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(adopter.item("second")["stage"], "merged")
        serving.terminate()
        _, errors = serving.communicate(timeout=60)
        # Windows' terminate gives the process no chance to exit cleanly, so its code says nothing there.
        if os.name != "nt":
            self.assertEqual(serving.returncode, 0, errors.decode("utf-8", "replace"))

    def test_serve_refuses_to_start_on_a_wrong_checkout_and_stops_nothing(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        made: list = []
        real = queue.Runner.__init__

        def recorded(runner, *args, **kwargs) -> None:
            real(runner, *args, **kwargs)
            made.append(runner)

        with mock.patch.object(queue.Runner, "__init__", recorded):
            results = queue.serve(adopter.operator / "src", adopter.state, remote="origin", base="main",
                                  until_idle=True)
        # The check leaves no hooks folder behind: serve starts often, and every start makes one.
        self.assertTrue(made)
        self.assertEqual([runner._bootstrap_hooks for runner in made if runner._bootstrap_hooks.exists()], [])
        self.assertEqual([(document["subcommand"], document["candidate"], document["outcome"], document["stop"]["reason"])
                          for document in (result.document() for result in results)],
                         [("serve", None, "refused", "binding_invalid")])
        self.assertIn("top level of a checkout", results[0].document()["stop"]["detail"])
        [written] = list((adopter.state / "results").glob("*.json"))
        self.assertTrue(written.name.endswith("-serve-setup.json"), written.name)
        # Nothing was taken: the queued candidate stays queued, with nothing journaled against it.
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertNotIn("candidate.stopped", [entry["kind"] for entry in state_tool.read_journal(adopter.state)])

    def test_the_startup_check_waits_for_the_queue_lock(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        # Under the lock another runner holds, the check does not run: nothing is refused or written.
        with state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK):
            self.assertEqual(queue.serve(adopter.operator / "src", adopter.state, remote="origin", base="main",
                                         until_idle=True), [])
        self.assertFalse((adopter.state / "results").exists() and any((adopter.state / "results").iterdir()))

    def test_the_serve_command_ends_at_startup_when_its_base_cannot_be_read(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        # A base the remote does not have: serving would fail every turn, so it never starts.
        completed = subprocess.run(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "elsewhere", "serve", "--poll", "0.2"],
            capture_output=True, timeout=120, check=False,
        )
        self.assertEqual(completed.returncode, 1, completed.stderr.decode("utf-8", "replace"))
        [document] = [json.loads(line) for line in completed.stdout.decode("ascii").splitlines()]
        self.assertEqual((document["subcommand"], document["candidate"]), ("serve", None))
        self.assertIn(document["outcome"], ("refused", "stopped"))
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_long_serve_reports_each_result_as_it_is_written(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        reported: list = []

        def sleep(seconds: float) -> None:
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", poll=0, sleep=sleep,
                        on_result=reported.append)
        self.assertEqual(self.outcomes(reported)[-1], ("merge", "feature", "merged"))

    def test_the_serve_command_prints_each_result_and_exits_cleanly_when_stopped(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        serving = subprocess.Popen(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "serve", "--poll", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: serving.poll() is None and serving.kill())
        # A serve that never prints would hold the read open forever: kill it, so the test fails instead.
        deadline = threading.Timer(120, serving.kill)
        deadline.start()
        self.addCleanup(deadline.cancel)
        printed = []
        # One document a line, as each is written; a serve that ends early ends the read.
        for line in serving.stdout:  # type: ignore[union-attr]
            printed.append(json.loads(line))
            if printed[-1]["outcome"] == "merged":
                break
        serving.terminate()
        _, errors = serving.communicate(timeout=60)
        # Windows' terminate gives the process no chance to exit cleanly, so its code says nothing there.
        if os.name != "nt":
            self.assertEqual(serving.returncode, 0, errors.decode("utf-8", "replace"))
        self.assertEqual(printed[-1]["candidate"], "feature")
        self.assertEqual(printed[-1]["outcome"], "merged")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_stop_that_lands_in_a_finalizer_still_stops_serve(self) -> None:
        # Python only prints what a finalizer raises, and serve builds a runner each turn, whose hooks folder goes in one.
        code = textwrap.dedent("""
            import os, shutil, signal, sys
            sys.path.insert(0, sys.argv[1])
            import merge_queue
            real, sent, stop = shutil.rmtree, [], getattr(signal, sys.argv[2])
            # However the suite was started: serve keeps a SIGINT it inherits as ignored.
            signal.signal(signal.SIGINT, signal.default_int_handler)
            def rmtree(path, *args, **kwargs):
                # Only from the finalizer: the same folder also goes by a plain call, where a stop arrives as usual.
                if "weakref" in sys._getframe(1).f_code.co_filename and not sent:
                    sent.append(True)
                    os.kill(os.getpid(), stop)
                return real(path, *args, **kwargs)
            shutil.rmtree = rmtree
            sys.argv = ["merge_queue.py", *sys.argv[3:]]
            sys.exit(merge_queue.main())
        """)
        adopter = self.adopter()
        for name in ("SIGTERM", "SIGINT"):
            with self.subTest(signal=name):
                done = subprocess.run(
                    [PY, "-B", "-c", code, str(SCRIPTS), name, "--repo", str(adopter.operator), "--state", str(adopter.state),
                     "--remote", "origin", "--base", "main", "serve", "--poll", "0.2"],
                    capture_output=True, timeout=60,
                )
                self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_stop_that_lands_in_a_finalizer_takes_no_queued_candidate(self) -> None:
        code = textwrap.dedent("""
            import os, shutil, signal, sys
            sys.path.insert(0, sys.argv[1])
            import merge_queue
            real, sent = shutil.rmtree, []
            def rmtree(path, *args, **kwargs):
                if "weakref" in sys._getframe(1).f_code.co_filename and not sent:
                    sent.append(True)
                    os.kill(os.getpid(), signal.SIGTERM)
                return real(path, *args, **kwargs)
            shutil.rmtree = rmtree
            sys.argv = ["merge_queue.py", *sys.argv[2:]]
            sys.exit(merge_queue.main())
        """)
        adopter = self.adopter()
        self.candidate(adopter)
        done = subprocess.run(
            [PY, "-B", "-c", code, str(SCRIPTS), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "serve", "--poll", "0.2"],
            capture_output=True, timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(done.stdout, b"")
        self.assertEqual([item["stage"] for item in state_tool.read_state(adopter.state)["queue"]], ["queued"])

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_serve_started_with_sigint_ignored_keeps_ignoring_it_and_stops_on_sigterm(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        # As a shell starts a background job: the ignore is inherited through exec.
        serving = subprocess.Popen(
            ["sh", "-c", 'trap "" INT; exec "$@"', "sh", PY, "-B", str(SCRIPTS / "merge_queue.py"),
             "--repo", str(adopter.operator), "--state", str(adopter.state), "--remote", "origin", "--base", "main",
             "serve", "--poll", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: serving.poll() is None and serving.kill())
        deadline = threading.Timer(120, serving.kill)
        deadline.start()
        self.addCleanup(deadline.cancel)
        # A document means its handlers are set, and the merge means serve is about to wait.
        for line in serving.stdout:  # type: ignore[union-attr]
            if json.loads(line)["outcome"] == "merged":
                break
        serving.send_signal(signal.SIGINT)
        time.sleep(1.5)
        self.assertIsNone(serving.poll(), "serve stopped on a SIGINT it inherited as ignored")
        serving.terminate()
        _, errors = serving.communicate(timeout=60)
        self.assertEqual(serving.returncode, 0, errors.decode("utf-8", "replace"))

    def test_every_queue_stopping_stop_is_journaled_as_a_broken_base(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        os.environ["MQ_MERGE"] = "unverified"
        self.addCleanup(os.environ.pop, "MQ_MERGE", None)
        results = self.serve(adopter)
        self.assertEqual(results[-1].document()["stop"]["reason"], "merged_unverified")
        kinds = [entry["kind"] for entry in state_tool.read_journal(adopter.state)]
        self.assertIn("base.broken", kinds)

    def test_a_killed_serve_restarts_clean_and_merges_nothing_twice(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("hang", "--hang-once")]})
        self.candidate(adopter)
        hang = Path(str(adopter.log) + ".hang")
        started = Path(str(adopter.log) + ".started")
        hang.write_text("")
        self.addCleanup(hang.unlink, True)
        serving = subprocess.Popen(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "serve", "--poll", "0.2"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            # Killed below, so it cannot remove its temp folder: this test's own folder takes that with it.
            env={**os.environ, "TMPDIR": str(self.directory)},
        )
        deadline = time.monotonic() + 120
        while not started.exists() and serving.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(started.exists(), "the check never started")
        serving.kill()
        serving.wait()
        hang.unlink()
        results = self.serve(adopter)
        item = adopter.item("feature")
        self.assertNotIn("running", [check["state"] for check in item["checks"]])
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        # The interrupted candidate stops; it waits for its lane to hand it off again, never merging twice.
        self.assertEqual(item["stage"], "stopped")
        self.assertEqual(results, [])
        merges = [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "candidate.merged"]
        self.assertEqual(merges, [])


SOURCE_TOOL = """
import datetime, json, sys
source, world = sys.argv[1], sys.argv[2]
with open(world + ".runs", "a") as runs:
    runs.write("run\\n")
seen = json.load(open(world))
if seen["mode"] == "fail":
    print("refused", file=sys.stderr); sys.exit(3)
taken = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
print(json.dumps({"takenAt": taken, "source": source, "items": seen["items"]}))
"""


class ServeRefreshTests(MergeQueueTestCase):
    """serve reads the binding's declared forge and tracker snapshots on its interval and reconciles them."""

    def setUp(self) -> None:
        super().setUp()
        self.tools = Path(tempfile.mkdtemp(prefix="merge-queue-sources-")).resolve()
        self.addCleanup(shutil.rmtree, self.tools, True)
        (self.tools / "source.py").write_text(SOURCE_TOOL)
        self.worlds = {source: self.tools / f"{source}.json" for source in ("tracker", "forge")}
        for source in self.worlds:
            self.world(source, [])

    def world(self, source: str, items: list[dict], mode: str = "ok") -> None:
        self.worlds[source].write_text(json.dumps({"mode": mode, "items": items}))

    def runs(self, source: str) -> int:
        path = Path(str(self.worlds[source]) + ".runs")
        return len(path.read_text().splitlines()) if path.exists() else 0

    def refreshing(self, *sources: str, **extra: object) -> Adopter:
        member = {"directory": str(self.directory / "state"), "renderers": [], "publishers": [], **extra}
        for source in sources:
            member[f"{source}Snapshot"] = {"argv": [PY, "-B", str(self.tools / "source.py"), source,
                                                    str(self.worlds[source])], "timeoutSeconds": 10}
        return self.adopter({"state": member})

    def serve_for(self, adopter: Adopter, ticks: int, *, poll: float = 30.0,
                  between: Callable[[int, float], None] | None = None) -> list[float]:
        """Serve on a fake clock until the ``ticks``-th sleep; ``between`` runs at each sleep, with its count and time."""
        moment = [0.0]
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            moment[0] += seconds
            slept.append(seconds)
            if between is not None:
                between(len(slept), moment[0])
            if len(slept) >= ticks:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", poll=poll, sleep=sleep,
                        clock=lambda: moment[0])
        return slept

    def hold(self, adopter: Adopter) -> None:
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="lead", version=current["version"],
                         changes={"meta": {"hold": {"reason": "watching", "since": "2026-10-21T10:00:00Z"}}})

    def sources(self, adopter: Adopter) -> dict | None:
        return state_tool.read_state(adopter.state)["meta"].get("sources")

    def footprint(self, adopter: Adopter) -> tuple:
        return state_tool.read_state(adopter.state)["version"], len(state_tool.read_journal(adopter.state))

    def test_a_forge_merge_and_a_tracker_change_reach_the_record_within_one_interval(self) -> None:
        adopter = self.refreshing("tracker", "forge", refreshSeconds=100)
        head = self.candidate(adopter)
        # Held, so the only way the record learns of the merge is the forge.
        self.hold(adopter)
        refreshed_at: list[float] = []

        def change(count: int, moment: float) -> None:
            if count == 1:
                self.world("forge", [{"subject": "feature", "state": "merged", "head": head}])
                self.world("tracker", [{"subject": "work-t", "title": "Ticket", "state": "started"}])
            if self.runs("forge") > len(refreshed_at):
                refreshed_at.append(moment)

        slept = self.serve_for(adopter, 6, between=change)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertEqual([entry["subject"] for entry in state_tool.read_state(adopter.state)["planned"]], ["work-t"])
        # Idle polls stop short of the interval, so the next read is on time.
        self.assertEqual(slept[:4], [30.0, 30.0, 30.0, 10.0])
        self.assertEqual((self.runs("tracker"), self.runs("forge")), (2, 2))
        self.assertEqual({source: entry["status"] for source, entry in self.sources(adopter).items()},
                         {"tracker": "observed", "forge": "observed"})

    def test_an_unchanged_refresh_writes_nothing(self) -> None:
        adopter = self.refreshing("tracker", "forge", refreshSeconds=30)
        self.world("tracker", [{"subject": "work-t", "title": "Ticket", "state": "started"}])
        after_first: list[tuple] = []
        self.serve_for(adopter, 5, between=lambda count, moment: after_first.append(self.footprint(adopter))
                       if count == 1 else None)
        self.assertEqual(self.runs("tracker"), 5)
        self.assertEqual(self.footprint(adopter), after_first[0])

    def test_the_default_interval_is_three_minutes(self) -> None:
        adopter = self.refreshing("tracker")
        self.serve_for(adopter, 8)
        self.assertEqual(self.runs("tracker"), 2, "read at the start and again at 180s, not at 240s")

    def test_an_interval_of_zero_turns_the_refresh_off(self) -> None:
        adopter = self.refreshing("tracker", "forge", refreshSeconds=0)
        self.candidate(adopter)
        queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertEqual((self.runs("tracker"), self.runs("forge")), (0, 0))
        self.assertIsNone(self.sources(adopter))

    def park(self, adopter: Adopter) -> None:
        """Write the supervisor's parked file, through the journal's last entry."""
        through = max((entry["id"] for entry in state_tool.read_journal(adopter.state)), default=0)
        (adopter.state / state_tool.PARKED_FILE).write_text(json.dumps(
            {"schemaVersion": "parked/1", "since": "2026-10-21T10:00:00Z", "through": through, "why": ["a question"]}))

    def reads(self, adopter: Adopter, ticks: int, at: float | None = None, repark: bool = False,
              **entry: object) -> list[float]:
        """Serve on a 30-second poll for ``ticks`` sleeps, journalling ``entry`` once the clock reaches ``at``, and with
        ``repark`` parking the delivery again past it before serve's next loop, as a supervisor pass can: the moments
        of the loops that read the tracker."""
        read: list[float] = []
        loop = [0.0, 0]  # the moment the last loop began, and the reads counted so far

        def between(count: int, moment: float) -> None:
            if self.runs("tracker") > loop[1]:
                read.append(loop[0])
                loop[1] = self.runs("tracker")
            loop[0] = moment
            if entry and moment == at:
                state_tool.append_journal(adopter.state, **entry)
                if repark:
                    self.park(adopter)

        self.serve_for(adopter, ticks, between=between)
        return read

    def test_a_parked_delivery_reads_the_sources_on_the_parked_interval(self) -> None:
        adopter = self.refreshing("tracker", parkedRefreshSeconds=1800)
        self.park(adopter)
        self.assertEqual(self.reads(adopter, 120), [0.0, 1800.0], "an hour parked reads twice: at the start, and at 1800s")

    def test_a_journal_entry_unparks_at_once_and_a_snapshot_note_does_not(self) -> None:
        adopter = self.refreshing("tracker", parkedRefreshSeconds=1800)
        self.park(adopter)
        read = self.reads(adopter, 40, at=600.0, kind="decision.recorded", data={"text": "go on", "why": "asked"})
        self.assertEqual(read, [0.0, 600.0, 780.0, 960.0, 1140.0], "the loop after the entry reads, then every 180s")
        self.fresh()
        adopter = self.refreshing("tracker", parkedRefreshSeconds=1800)
        self.park(adopter)
        read = self.reads(adopter, 40, at=600.0, kind="snapshot.stale", data={"source": "tracker", "cause": "timed_out"},
                          writer="runner")
        self.assertEqual(read, [0.0], "a snapshot note leaves the delivery parked")
        # Parked again past the entry before serve's next loop: that loop still reads, then the parked interval runs on.
        self.fresh()
        adopter = self.refreshing("tracker", parkedRefreshSeconds=1800)
        self.park(adopter)
        read = self.reads(adopter, 40, at=600.0, repark=True, kind="decision.recorded",
                          data={"text": "go on", "why": "asked"})
        self.assertEqual(read, [0.0, 600.0])

    def test_a_parked_interval_of_zero_never_parks(self) -> None:
        adopter = self.refreshing("tracker", refreshSeconds=600, parkedRefreshSeconds=0)
        self.park(adopter)
        self.assertEqual(self.reads(adopter, 60), [0.0, 600.0, 1200.0])
        self.assertIsNone(state_tool.parked_interval(adopter.state, {"parkedRefreshSeconds": 0}))

    def test_a_failing_source_never_stops_the_queue(self) -> None:
        adopter = self.refreshing("tracker", refreshSeconds=100)
        self.world("tracker", [], mode="fail")
        self.candidate(adopter)
        queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        tracker = self.sources(adopter)["tracker"]
        self.assertEqual((tracker["status"], tracker["lastReadAt"]), ("stale", None))
        self.assertEqual(self.sources(adopter)["forge"]["status"], "not_observed")

    def test_a_refresh_that_raises_is_reported_and_serving_goes_on(self) -> None:
        adopter = self.refreshing("tracker", refreshSeconds=100)
        self.candidate(adopter)
        broken = state_tool.StateError("state_invalid", "the record cannot be read")
        with mock.patch.object(queue.delivery_state, "refresh_sources", side_effect=broken), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as errors:
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertIn("the record cannot be read", errors.getvalue())

    def test_a_merge_the_forge_reports_is_recorded_before_the_queue_is_read(self) -> None:
        adopter = self.refreshing("forge", refreshSeconds=100)
        head = self.candidate(adopter)
        self.world("forge", [{"subject": "feature", "state": "merged", "head": head}])
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        # Recorded from the forge first, so serve never takes work that already landed.
        self.assertEqual(results, [])
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertNotIn("forge merge", " ".join(adopter.log_lines()))

    def test_serve_does_not_start_on_a_snapshot_block_or_interval_it_cannot_use(self) -> None:
        for name, extra, word in (("timeout", {"forgeSnapshot": {"argv": ["tool"], "timeoutSeconds": 900}}, "forgeSnapshot"),
                                  ("interval", {"refreshSeconds": 86401}, "refreshSeconds"),
                                  ("parked", {"parkedRefreshSeconds": 86401}, "parkedRefreshSeconds"),
                                  ("parked whole", {"parkedRefreshSeconds": 1.5}, "parkedRefreshSeconds")):
            with self.subTest(name):
                self.fresh()
                adopter = self.refreshing("tracker", **extra)
                self.candidate(adopter)
                [refused] = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
                document = refused.document()
                self.assertEqual((document["subcommand"], document["stop"]["reason"]), ("serve", "binding_invalid"))
                self.assertIn(word, document["stop"]["detail"])
                self.assertEqual(adopter.item("feature")["stage"], "queued")

    def test_a_binding_without_sources_reports_both_as_not_observed(self) -> None:
        adopter = self.refreshing()
        queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual({source: entry["status"] for source, entry in self.sources(adopter).items()},
                         {"tracker": "not_observed", "forge": "not_observed"})


class InterruptedRunTests(MergeQueueTestCase):
    """A run killed outright leaves live state behind; the next run to take the queue lock clears it first."""

    def seed_running(self, adopter: Adopter, subject: str = "feature") -> None:
        """What a run killed mid-check leaves: the panel and the row reading running, the stage checking."""
        current = state_tool.read_state(adopter.state)
        state_tool.patch(
            adopter.state, writer="runner", version=current["version"], selector=f"queue[subject={subject}]",
            assignments={"/stage": "checking", "/checks": [{"id": "a", "state": "passed"}, {"id": "b", "state": "running"}]},
        )
        current = state_tool.read_state(adopter.state)
        state_tool.patch(
            adopter.state, writer="runner", version=current["version"],
            assignments={"/meta/checking/now": {
                "subject": subject, "title": subject, "startedAt": "2026-10-20T00:00:00Z",
                "steps": [{"label": "a", "state": "passed"}, {"label": "b", "state": "running"}],
            }},
        )

    def interruptions(self, adopter: Adopter) -> list[dict]:
        return [
            entry for entry in state_tool.read_journal(adopter.state)
            if entry["kind"] == "candidate.stopped" and entry["data"]["reason"] == "interrupted"
        ]

    def test_the_next_run_clears_what_a_killed_run_left_before_anything_else(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.seed_running(adopter)
        patched_writes: list[dict] = []
        real = state_tool.patch

        def first_write(directory, **kwargs):
            written = real(directory, **kwargs)
            patched_writes.append(written)
            return written

        with mock.patch.object(queue.delivery_state, "patch", first_write):
            # The release subcommand never touches the candidate; the reset happens anyway.
            adopter.runner().run_command("release", ["v1"])
        cleared = patched_writes[0]
        self.assertIsNone(cleared["meta"]["checking"]["now"])
        item = next(element for element in cleared["queue"] if element["subject"] == "feature")
        self.assertEqual(item["checks"], [{"id": "a", "state": "passed"}, {"id": "b", "state": "pending"}])
        self.assertEqual(item["stage"], "stopped")
        [entry] = self.interruptions(adopter)
        self.assertEqual(entry["subject"], "feature")
        # An interrupted stop has its own code and the stage it was at, and names no cause.
        self.assertFacts(entry, "candidate.stopped", {
            "reason": "interrupted", "stage": "checking",
            "detail": "interrupted: a run ended while feature was checking; its running checks read pending again"})

    def seed(self, adopter: Adopter, stage: str, checks: list[dict], panel: str | None) -> None:
        current = state_tool.read_state(adopter.state)
        state_tool.patch(
            adopter.state, writer="runner", version=current["version"], selector="queue[subject=feature]",
            assignments={"/stage": stage, "/checks": checks},
        )
        if panel is not None:
            current = state_tool.read_state(adopter.state)
            state_tool.patch(
                adopter.state, writer="runner", version=current["version"],
                assignments={"/meta/checking/now": {
                    "subject": panel, "title": panel, "startedAt": "2026-10-20T00:00:00Z", "steps": [],
                }},
            )

    def test_an_item_killed_mid_step_stops_whatever_the_step(self) -> None:
        passed = [{"id": "a", "state": "passed"}]
        running = "interrupted: a run ended while feature was {}; its running checks read pending again"
        for name, stage, panel, detail in (
            # merge writes no running check and no panel; only the stage shows it.
            ("killed while merging", "merging", None,
             running.format("merging") + "; check the forge, since the merge may have landed"),
            ("killed while syncing", "syncing", None, running.format("syncing")),
            # The panel alone names it: the run died between steps while working on it.
            ("named only by the panel", "checked", "feature", running.format("checked")),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter()
                self.candidate(adopter)
                self.seed(adopter, stage, passed, panel)
                adopter.runner().run_command("release", ["v1"])
                self.assertEqual(adopter.item("feature")["stage"], "stopped")
                self.assertEqual(adopter.item("feature")["checks"], passed)
                self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
                [entry] = self.interruptions(adopter)
                self.assertFacts(entry, "candidate.stopped", {"reason": "interrupted", "detail": detail, "stage": stage})

    def test_the_interruption_is_journalled_before_the_state_is_cleared(self) -> None:
        # A second failure between the two repeats the entry at the next run; it never loses it.
        adopter = self.adopter()
        self.candidate(adopter)
        self.seed_running(adopter)
        real = queue.Runner.write
        failed: list[int] = []

        def write_fails_once(runner, **kwargs):
            if not failed:
                failed.append(1)
                raise OSError("disk went away")
            return real(runner, **kwargs)

        with mock.patch.object(queue.Runner, "write", write_fails_once):
            adopter.runner().run_command("release", ["v1"])
        self.assertEqual(len(self.interruptions(adopter)), 1)
        self.assertEqual(adopter.item("feature")["stage"], "checking")
        adopter.runner().run_command("release", ["v1"])
        self.assertEqual(len(self.interruptions(adopter)), 2)
        self.assertEqual(adopter.item("feature")["stage"], "stopped")

    def test_a_panel_naming_no_queued_item_is_cleared_without_a_journal_entry(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.seed(adopter, "queued", [], "gone")
        adopter.runner().run_command("release", ["v1"])
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertEqual(self.interruptions(adopter), [])

    def test_a_row_left_running_on_its_own_is_cleared(self) -> None:
        # The stage already reads stopped and the panel is clear; only the row still says running.
        adopter = self.adopter()
        self.candidate(adopter)
        current = state_tool.read_state(adopter.state)
        state_tool.patch(
            adopter.state, writer="runner", version=current["version"], selector="queue[subject=feature]",
            assignments={"/stage": "stopped", "/checks": [{"id": "b", "state": "running"}]},
        )
        adopter.runner().run_command("release", ["v1"])
        self.assertEqual(adopter.item("feature")["checks"], [{"id": "b", "state": "pending"}])
        self.assertEqual(len(self.interruptions(adopter)), 1)

    def test_a_clean_state_is_left_alone(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        before = state_tool.read_state(adopter.state)
        adopter.runner().run_command("release", ["v1"])
        self.assertEqual(self.interruptions(adopter), [])
        self.assertEqual(adopter.item("feature"), next(item for item in before["queue"] if item["subject"] == "feature"))

    def test_a_run_that_still_holds_the_lock_is_never_reset(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.seed_running(adopter)
        before = state_tool.read_state(adopter.state)
        with state_tool.file_lock(adopter.state / state_tool.QUEUE_LOCK):
            results = adopter.runner().run_command("run", ["feature"])
        self.assertEqual(results[-1].document()["stop"]["reason"], "queue_locked")
        self.assertEqual(state_tool.read_state(adopter.state), before)
        self.assertEqual(self.interruptions(adopter), [])

    def test_a_runner_killed_mid_check_is_cleared_by_the_next_run(self) -> None:
        adopter = self.adopter({"alwaysRun": [check_entry("hang", "--hang-once")]})
        self.candidate(adopter)
        hang = Path(str(adopter.log) + ".hang")
        started = Path(str(adopter.log) + ".started")
        hang.write_text("")
        self.addCleanup(hang.unlink, True)
        runner = subprocess.Popen(
            [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--state", str(adopter.state),
             "--remote", "origin", "--base", "main", "run", "feature"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            # Killed below, so it cannot remove its temp folder: this test's own folder takes that with it.
            env={**os.environ, "TMPDIR": str(self.directory)},
        )
        deadline = time.monotonic() + 120
        while not started.exists() and runner.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(started.exists(), "the check never started")
        runner.kill()  # SIGKILL on POSIX, TerminateProcess on Windows: no cleanup runs.
        runner.wait()
        item = adopter.item("feature")
        self.assertIn({"id": "hang", "state": "running", "limitSeconds": 20}, item["checks"])
        self.assertEqual(item["stage"], "checking")
        self.assertIsNotNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        # The orphaned check finishes once the flag is gone.
        hang.unlink()
        results = self.run_queue(adopter, "feature")
        [entry] = self.interruptions(adopter)
        starts = [item["id"] for item in state_tool.read_journal(adopter.state) if item["kind"] == "check.started"]
        self.assertLess(entry["id"], max(starts))
        final = adopter.item("feature")
        self.assertNotIn("running", [check["state"] for check in final["checks"]])
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"]["checking"]["now"])
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])


class RenderingTests(MergeQueueTestCase):
    def wrapper(self, exit_code: int) -> Path:
        script = self.directory.parent / f"{self.directory.name}-render_state.py"
        calls = self.directory.parent / f"{self.directory.name}-render-calls.jsonl"
        script.write_text(
            "import json, sys\n"
            f"with open({str(calls)!r}, 'a') as log:\n"
            "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            f"sys.exit({exit_code})\n"
        )
        self.addCleanup(script.unlink, missing_ok=True)
        self.addCleanup(calls.unlink, missing_ok=True)
        original = queue.RENDER_WRAPPER
        queue.RENDER_WRAPPER = script
        self.addCleanup(setattr, queue, "RENDER_WRAPPER", original)
        return calls

    def test_the_wrapper_runs_after_state_writes_with_the_bindings_state(self) -> None:
        adopter = self.adopter({"state": {
            "directory": "state", "renderers": [{"id": "page", "builtin": "static-page", "output": "view/index.html"}],
            "publishers": [],
        }})
        calls = self.wrapper(0)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        recorded = [json.loads(line) for line in calls.read_text().splitlines()]
        self.assertGreater(len(recorded), 3)
        for argv in recorded:
            self.assertEqual(argv[:2], ["--dir", str(adopter.state)])
            self.assertEqual(argv[2], "--state-config")
            self.assertEqual(json.loads(argv[3]), adopter.binding["state"])
        self.assertEqual(results[-1].document()["notes"], [])

    def test_the_skills_own_wrapper_renders_the_bindings_views(self) -> None:
        state = {
            "directory": "state", "renderers": [{"id": "summary", "builtin": "markdown", "output": "views/summary.md"}],
            "publishers": [],
        }
        adopter = self.adopter({"state": state})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        self.assertEqual(results[-1].document()["notes"], [])
        self.assertIn("Candidate feature", (adopter.state / "views" / "summary.md").read_text(encoding="utf-8"))

    def test_a_failing_wrapper_is_noted_and_never_fails_the_runner(self) -> None:
        adopter = self.adopter({"state": {
            "directory": "state", "renderers": [{"id": "page", "builtin": "static-page", "output": "view/index.html"}],
            "publishers": [],
        }})
        self.wrapper(1)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        # Noted once, however many writes it failed after.
        self.assertEqual(results[-1].document()["notes"].count("rendering the state exited 1"), 1)

    def test_a_missing_wrapper_renders_nothing_and_notes_nothing(self) -> None:
        adopter = self.adopter({"state": {
            "directory": "state", "renderers": [{"id": "page", "builtin": "static-page", "output": "view/index.html"}],
            "publishers": [],
        }})
        original = queue.RENDER_WRAPPER
        queue.RENDER_WRAPPER = self.directory.parent / f"{self.directory.name}-no-render_state.py"
        self.addCleanup(setattr, queue, "RENDER_WRAPPER", original)
        self.candidate(adopter)
        counting, started = self.wrapper_runs()
        with counting:
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged")
        self.assertEqual((started, results[-1].document()["notes"]), ([], []))

    def wrapper_runs(self) -> tuple[object, list[list[str]]]:
        """Count the render wrapper processes the runner starts, and still start them."""
        original = queue.run_process
        started: list[list[str]] = []

        def counting(argv, **options):
            if str(queue.RENDER_WRAPPER) in argv:
                started.append(list(argv))
            return original(argv, **options)

        return mock.patch.object(queue, "run_process", side_effect=counting), started

    def record_bytes(self, adopter: Adopter) -> dict[str, bytes]:
        return {name: (adopter.state / name).read_bytes()
                for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE, state_tool.CHANGES_FILE)
                if (adopter.state / name).exists()}

    def test_with_no_views_a_whole_run_starts_no_wrapper_and_leaves_the_same_record(self) -> None:
        adopter = self.adopter()
        self.assertEqual((adopter.binding["state"]["renderers"], adopter.binding["state"]["publishers"]), ([], []))
        self.candidate(adopter)
        counting, started = self.wrapper_runs()
        with counting:
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        self.assertEqual(started, [])
        self.assertEqual(results[-1].document()["notes"], [])
        # The wrapper itself, given the same configuration, writes nothing: no view,
        # no outbox, and not a byte of the record, the journal or the change log.
        self.assertTrue(self.record_bytes(adopter))
        before = self.record_bytes(adopter)
        listed = sorted(path.name for path in adopter.state.iterdir())
        done = subprocess.run([PY, "-B", str(queue.RENDER_WRAPPER), "--dir", str(adopter.state),
                               "--state-config", json.dumps(adopter.binding["state"])],
                              capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(json.loads(done.stdout), {"ok": True, "publishers": [], "renderers": []})
        self.assertEqual(self.record_bytes(adopter), before)
        self.assertEqual(sorted(path.name for path in adopter.state.iterdir()), listed)

    def test_a_declared_renderer_or_publisher_still_starts_the_wrapper(self) -> None:
        for name, state in (
            ("a renderer", {"directory": "state", "publishers": [],
                            "renderers": [{"id": "summary", "builtin": "markdown", "output": "views/summary.md"}]}),
            ("a publisher only", {"directory": "state", "renderers": [],
                                  "publishers": [{"id": "store", "argv": [PY, "-c", "pass"]}]}),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter({"state": state})
                self.candidate(adopter)
                counting, started = self.wrapper_runs()
                with counting:
                    results = self.run_queue(adopter, "feature")
                self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
                self.assertGreater(len(started), 3)
                self.assertTrue(all(json.loads(argv[argv.index("--state-config") + 1]) == state for argv in started))
                self.assertEqual(results[-1].document()["notes"], [])

    def test_with_no_views_what_the_wrapper_checks_is_still_checked_in_process(self) -> None:
        adopter = self.adopter()
        runner = adopter.runner()
        runner.binding = copy.deepcopy(adopter.binding)
        counting, started = self.wrapper_runs()
        with counting:
            # A record that cannot be read is noted as the wrapper's refusal was.
            with mock.patch.object(queue.delivery_state, "show",
                                   side_effect=state_tool.StateError("state_invalid", "unreadable")):
                runner.render()
                runner.render()
            self.assertEqual(runner.notes, ["rendering the state exited 2"])
            # A record the wrapper could not serialize is noted as its crash was.
            runner.notes = []
            with mock.patch.object(queue.delivery_state, "dumps", side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "x")):
                runner.render()
            self.assertEqual(runner.notes, ["rendering the state exited 1"])
            # A readable record and a sound configuration leave nothing to note.
            runner.notes = []
            runner.render()
            self.assertEqual(runner.notes, [])
        self.assertEqual(started, [])
        # A configuration the wrapper would refuse, or one that cannot be read, still goes to the wrapper.
        for name, change in (("an unknown field", lambda state: state.update(colour="blue")),
                             ("an unreadable schema", None)):
            with self.subTest(name):
                runner.notes = []
                runner.binding = copy.deepcopy(adopter.binding)
                counting, started = self.wrapper_runs()
                if change is not None:
                    change(runner.binding["state"])
                    with counting:
                        runner.render()
                    self.assertEqual(runner.notes, ["rendering the state exited 2"])
                else:
                    with counting, mock.patch.object(queue.render_state, "parse_config", side_effect=OSError("gone")):
                        runner.render()
                    self.assertEqual(runner.notes, [])
                self.assertEqual(len(started), 1)

    def test_the_state_member_takes_the_wrappers_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        binding_schema = schema("orchestration-binding")
        schema_module = state_tool
        reference = Draft202012Validator(binding_schema)
        cases = {
            "builtin": ({"id": "md", "builtin": "markdown", "output": "view.md"}, True),
            "argv": ({"id": "own", "argv": [PY, "render.py"], "output": "views/own.txt", "timeoutSeconds": 5}, True),
            "both": ({"id": "x", "builtin": "markdown", "argv": [PY], "output": "x.md"}, False),
            "neither": ({"id": "x", "output": "x.md"}, False),
            "parent": ({"id": "x", "builtin": "markdown", "output": "../x.md"}, False),
            "nested parent": ({"id": "x", "builtin": "markdown", "output": "a/../../x.md"}, False),
            "absolute": ({"id": "x", "builtin": "markdown", "output": "/tmp/x.md"}, False),
            "unknown builtin": ({"id": "x", "builtin": "pdf", "output": "x.pdf"}, False),
        }
        for name, (renderer, valid) in cases.items():
            with self.subTest(name):
                document = {**binding, "state": {"directory": "state", "renderers": [renderer], "publishers": []}}
                self.assertEqual(reference.is_valid(document), valid)
                self.assertEqual(not schema_module.validate(document, binding_schema), valid)
        publisher = {**binding, "state": {"directory": "state", "renderers": [], "publishers": [{"id": "store", "argv": [PY, "p.py"]}]}}
        self.assertTrue(reference.is_valid(publisher))


class ContractTests(unittest.TestCase):
    def test_schemas_are_valid_and_pass_the_leakage_scan(self) -> None:
        for name in ("orchestration-binding", "affected-checks", "merge-queue-result"):
            document = schema(name)
            Draft202012Validator.check_schema(document)
            self.assertNotIn("$schema", document)
            self.assertTrue(document["$id"].startswith("urn:"))
            self.assertEqual(document["title"], f"{name}/1")
        for path in (SCHEMA_FILE, SCRIPTS / "merge_queue.py"):
            text = path.read_text(encoding="utf-8")
            for class_id, pattern in LEAKAGE_PATTERNS:
                self.assertIsNone(pattern.search(text), f"{path.name}: {class_id}")

    def test_the_bundled_validator_agrees_with_the_reference_on_bindings_and_answers(self) -> None:
        schema_module = state_tool
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        samples = {
            "orchestration-binding": [binding, {**binding, "hooks": "maybe"}, {**binding, "merge": "not argv"}],
            "affected-checks": [
                {"checks": [check_entry("a")], "widened": False, "uncovered": []},
                {"checks": [{"id": "a"}], "widened": False, "uncovered": []},
                {"checks": [], "widened": "no", "uncovered": []},
            ],
        }
        for name, documents in samples.items():
            named = schema(name)
            reference = Draft202012Validator(named)
            for document in documents:
                self.assertEqual(not schema_module.validate(document, named), reference.is_valid(document), (name, document))

    def test_a_merge_argv_without_expected_head_is_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        binding["merge"] = [PY, "tools/forge.py", "merge", "{branch}", "{head}"]
        self.assertTrue(any("{expectedHead}" in error for error in queue.binding_errors(binding)))
        binding["merge"] = [PY, "tools/forge.py", "merge", "--expected={expectedHead}"]
        self.assertTrue(any("{expectedHead}" in error for error in queue.binding_errors(binding)))

    def test_an_unknown_placeholder_is_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        binding["ready"] = [PY, "tools/forge.py", "ready", "{nope}"]
        self.assertTrue(any("{nope}" in error for error in queue.binding_errors(binding)))

    def test_a_diff_check_takes_its_scope_through_scope_file_and_only_a_diff_check_takes_either_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        self.assertIn("scopeFile", queue.PLACEHOLDERS)
        diff = {"id": "scoped", "argv": [PY, "tools/scoped.py", "{scopeFile}"], "cwd": ".", "reasons": ["scoped"],
                "prerequisites": [], "scope": "diff", "preExisting": "strict"}
        binding["alwaysRun"] = [diff]
        self.assertEqual(queue.binding_errors(binding), [])
        self.assertEqual(queue.scopeless(binding), [])
        # A diff check that can't take a scope is valid, and runs as a fixed one: doctor names it.
        scopeless = {**diff, "id": "unscoped", "argv": [PY, "tools/scoped.py"]}
        binding["fallback"] = [scopeless]
        self.assertEqual(queue.binding_errors(binding), [])
        self.assertEqual(queue.scopeless(binding), ["unscoped"])
        for changed, words in (({"scope": "fixed"}, "{scopeFile} is given only to a diff-scoped check"),
                               ({"argv": [PY, "x"], "scope": "fixed"}, "preExisting applies only to a diff-scoped check")):
            with self.subTest(words):
                wrong = json.loads(json.dumps(binding))
                wrong["alwaysRun"] = [{**diff, **changed}]
                self.assertIn(f"/alwaysRun: scoped: {words}; fix: set scope to diff, or remove it",
                              queue.binding_errors(wrong))
        # Its result depends on the base, so no recorded run stands for it, and its keys are part of its definition.
        for check in (diff, scopeless):
            self.assertTrue(queue.undetermined(check, binding), check)
        plain = {key: value for key, value in diff.items() if key not in ("scope", "preExisting")}
        definitions = {queue.check_definition(check, binding) for check in
                       (plain, {**plain, "scope": "diff"}, {**plain, "scope": "diff", "preExisting": "strict"})}
        self.assertEqual(len(definitions), 3)

    def test_a_checks_limit_is_its_own_or_the_bindings_and_a_diff_checks_grows_with_its_scope_to_the_ceiling(self) -> None:
        binding = {"checkTimeoutSeconds": 1200, "checkTimeoutCeiling": 1800}
        diff = {"id": "scoped", "argv": [PY, "tools/scoped.py", "{scopeFile}"], "cwd": ".", "reasons": ["scoped"],
                "prerequisites": [], "scope": "diff", "timeoutSeconds": 1, "timeoutPerPath": 2}
        self.assertEqual(queue.check_limit({}, binding), 1200)
        self.assertEqual(queue.check_limit({"timeoutSeconds": 7}, binding, 3), 7)
        # Only a diff check counts its scope.
        self.assertEqual(queue.check_limit({**diff, "scope": "fixed"}, binding, 3), 1)
        self.assertEqual([queue.check_limit(diff, binding, paths) for paths in (0, 2, 10000)], [1, 5, 1800])
        # 1 + 1.1 * 3 is 4.3: rounded up, never truncated or rounded to the nearest.
        self.assertEqual(queue.check_limit({**diff, "timeoutPerPath": 1.1}, binding, 3), 5)
        # The scope a run counts is its scope file's, NUL-ended paths.
        with tempfile.TemporaryDirectory() as temporary:
            listed = Path(temporary) / "paths"
            listed.write_bytes(b"a\0b c\0")
            self.assertEqual(queue.scope_paths(queue.Context({"scopeFile": str(listed)})), 2)
            self.assertEqual(queue.scope_paths(queue.Context({})), 0)
            whole = Adopter(Path(temporary)).binding
        whole["alwaysRun"] = [diff]
        self.assertEqual(queue.binding_errors(whole), [])
        # Its allowance is part of how it runs.
        self.assertNotEqual(queue.check_definition(diff, whole),
                            queue.check_definition({**diff, "timeoutPerPath": 3}, whole))
        fixed = {**diff, "argv": [PY, "x"], "scope": "fixed"}
        words = ("scoped: timeoutPerPath applies only to a diff-scoped check, whose scope it counts; fix: set scope to "
                 "diff, or remove it")
        whole["alwaysRun"] = [fixed]
        self.assertIn(f"/alwaysRun: {words}", queue.binding_errors(whole))
        self.assertIn(words, queue.selection_errors([fixed], whole, None))
        whole["alwaysRun"] = [{**diff, "timeoutPerPath": 0}]
        self.assertIn("/alwaysRun: scoped: timeoutPerPath must be a positive number of seconds; fix: remove it",
                      queue.binding_errors(whole))
        whole["alwaysRun"] = [{**diff, "timeoutPerPath": -1}]
        self.assertTrue(any("timeoutPerPath" in error for error in queue.binding_errors(whole)))

    def test_placeholders_replace_whole_elements_only(self) -> None:
        context = queue.Context({"head": "h" * 40})
        self.assertEqual(context.argv(["x", "{head}", "--at={head}", "{head}x"]), ["x", "h" * 40, "--at={head}", "{head}x"])
        with self.assertRaises(queue.Stop):
            context.argv(["{baseHead}"])

    def test_the_guide_says_what_the_lead_does_when_a_base_rerun_is_stopped_twice(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        self.assertIn("| `base_rerun_stopped` | The base re-run of the candidate's failing check was stopped twice at the "
                      "same candidate and base heads, so its failure is neither the base's nor known to be its own. "
                      "Find what stopped the re-run, then re-queue. |", guide)
        reasons = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))["merge-queue-result/1"]["$defs"]["reason"]["enum"]
        self.assertIn("base_rerun_stopped", reasons)
        self.assertNotIn("base_rerun_stopped", queue.QUEUE_STOPPING)

    def test_the_guide_says_how_a_repair_goes_first_and_that_a_base_failure_may_be_cross_talk(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        for phrase in (
            "Name the fix as the base's repair: `delivery_state.py repair --subject <key>` marks a queued candidate, "
            "and while the base awaits repair `serve` takes only that candidate, alone.",
            "Every candidate the break stopped, with `base_broken` at the base head that broke, goes back to `queued` "
            "on `base.repaired`, with no `--requeue`.",
            "A check that fails on the base re-run could also be cross-talk with another run on the same machine",
            "Keep the queue's checks apart from lanes' own runs:",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, guide)

    def test_the_guide_says_what_a_plain_and_a_complete_readers_entry_mean_and_when_a_base_move_is_carried(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        for phrase in (
            "A plain readers entry says only which checks a change to its paths adds; it says nothing of what else "
            "those checks read.",
            "An entry with `\"complete\": true` says its paths are everything its checks read, their own test modules "
            "among them.",
            "`selection.unread` names paths no check reads.",
            "When the base moves after a candidate's checks passed, a selected check is carried to the new base, with "
            "no run again, when no file the move changed is in the candidate's diff and its passed run applies across "
            "the move, as \"Reused checks\" says: every such file matches `selection.unread`, or the check's read set is "
            "known and no such file is in it, and its definition and its run's facts are the queue's now.",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, guide)

    def test_the_guide_says_deliveries_on_one_base_share_its_merge_slot(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        for phrase in (
            "Every delivery on a machine whose queue or lead merges into one base takes one lock for that base, at "
            "`<git-common-dir>/agent-skills/merge-slot/<base>.lock`",
            "Each queue command takes the slot before the delivery's own `queue.lock` and holds it until the command "
            "ends, however it ends;",
            "A post-merge `fullHealth` run holds no slot.",
            "Only the lock says whether the slot is held, and the operating system lets a dead holder's go;",
            "For the queue lock, wait for it or raise `--wait`, which bounds only that lock. A held slot is waited for "
            "within the binding's `checkTimeoutSeconds`, not `--wait`, and `serve` tries again on its own.",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, guide)

    def test_no_bytecode_is_written_beside_the_scripts(self) -> None:
        self.assertEqual(list(SCRIPTS.rglob("__pycache__")), [])
        self.assertEqual(list(SCRIPTS.rglob("*.pyc")), [])



class ReusedCheckTests(MergeQueueTestCase):
    """A lane's recorded pass of a check is not run again when applies says it stands for the queue's own run."""

    keep_adopters = True

    REUSING = {"postSync": [], "alwaysRun": [check_entry("always"), check_entry("full")]}

    def reusing(self, **changes: object) -> Adopter:
        return self.adopter({**self.REUSING, **changes})

    def hand_off(self, adopter: Adopter, subject: str, head: str, *, evidence: list[dict] | None = None,
                 checked: str | None = None) -> None:
        """The lane hands its candidate off through the tool, with the evidence of its own full run."""
        state = state_tool.read_state(adopter.state)
        lanes = state["lanes"] or [{"id": "lane-1", "title": "Lane 1", "focus": "", "state": "working",
                                    "waitingOn": None, "since": state_tool.now()}]
        known = [entry["subject"] for entry in [*state.get("planned", []), *state["queue"]]]
        planned = [*state.get("planned", []), *([] if subject in known else [
            {"subject": subject, "title": f"Candidate {subject}", "lane": "lane-1", "stage": "review"}])]
        state_tool.patch(adopter.state, writer="lead", version=state["version"],
                         changes={"lanes": lanes, "planned": planned})
        if evidence is None:
            evidence = [self.recorded(adopter, "full", checked or head)]
        state_tool.handoff(adopter.state, lane="lane-1", subject=subject, head=head, change_request="cr",
                           evidence=evidence)

    @staticmethod
    def pool(binding: dict) -> list[dict]:
        return [*((binding.get("selection") or {}).get("catalogue") or []), *binding["alwaysRun"], *binding["fallback"]]

    def queue_facts(self, adopter: Adopter, check: str) -> dict:
        """The environment and host facts the queue's own run of ``check`` would have, as this process runs it."""
        runner = adopter.runner()
        runner.load()
        [found] = [entry for entry in self.pool(runner.binding) if entry["id"] == check]
        # A profile may name any placeholder; what it fills in is the queue's business, so any value does here.
        context = queue.Context({name: "0" * 40 for name in queue.PLACEHOLDERS if name != "checkMode"})
        return runner.run_facts(found, adopter.operator, context)

    def recorded(self, adopter: Adopter, check: str, head: str, **changes: object) -> dict:
        """A lane's run-checks record of ``check`` at ``head``, with the queue's own facts, without running it."""
        binding = json.loads(adopter.show(head, ".agents/orchestration.json"))
        [found] = [entry for entry in self.pool(binding) if entry["id"] == check]
        return {"check": check, "definition": queue.check_definition(found, binding), "head": head,
                "tree": run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane), "result": "passed", "where": "runner",
                "seconds": 1.5, "at": state_tool.now(), **self.queue_facts(adopter, check), **changes}

    def runs(self, adopter: Adopter, name: str) -> int:
        return sum(1 for line in adopter.log_lines() if line.split()[:2] == ["check", name])

    def check_document(self, results: list) -> dict:
        return next(result.document() for result in results if result.document()["subcommand"] == "check")

    def test_a_lane_head_that_already_contains_the_tip_reuses_the_lanes_full_run(self) -> None:
        adopter = self.reusing()
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", head)
        # The in-process reading reuses what the run below reuses, so its rows that find nothing can't pass on a
        # reading that never reuses.
        found, noted = self.reuse_read(adopter, head)
        self.assertEqual((set(found), noted), ({"full"}, []))
        # The full check's usual duration is known, but a reused run has none to show.
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], assignments={
            "/meta/checkHistory": {"checks": {"full": {"seconds": [50, 60], "flakes": 0}}, "runs": []}})
        real = state_tool.patch
        panels: list[list[dict]] = []

        def recording(directory, **kwargs):
            written = real(directory, **kwargs)
            now = written["meta"]["checking"]["now"]
            if kwargs.get("writer") == "runner" and now is not None:
                panels.append(copy.deepcopy(now["steps"]))
            return written

        with mock.patch.object(queue.delivery_state, "patch", recording):
            results = self.run_queue(adopter, "feature")
        for document in (result.document() for result in results):
            Draft202012Validator(schema("merge-queue-result")).validate(document)
        shown = [step for steps in panels for step in steps if step["label"] == "full" and step["state"] == "reused"]
        self.assertTrue(shown)
        self.assertTrue(all(step["reusedFrom"] == head and "expectedSeconds" not in step for step in shown), shown)
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        # The quick checks still run; the full one does not.
        self.assertEqual((self.runs(adopter, "full"), self.runs(adopter, "always")), (0, 1))
        self.assertEqual(self.runs(adopter, "test:tests/test_new.txt"), 1)
        [reused] = [check for check in self.check_document(results)["checks"] if check["id"] == "full"]
        self.assertEqual(reused["state"], "reused")
        self.assertEqual(reused["reusedFrom"], {"subject": "feature", "head": head,
                                                "tree": run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane)})
        [row] = [check for check in adopter.item("feature")["checks"] if check["id"] == "full"]
        # The row keeps the facts of the lane's run it stands on, so a later carry compares them.
        record = adopter.item("feature")["evidence"][0]
        self.assertEqual(row, {"id": "full", "state": "reused", "reusedFrom": head, "environment": record["environment"],
                               "host": record["host"]})
        [journaled] = [entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "check.reused"]
        self.assertFacts(journaled, "check.reused", {"check": "full", "head": head, "from": "feature"})
        # The merge is still pinned to the synced head, whose tree is the one the lane checked.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.assertEqual(run("rev-parse", f"{adopter.tip('main')}^{{tree}}", cwd=adopter.lane),
                         reused["reusedFrom"]["tree"])
        # A reused check adds nothing to the check history, and a run that reused one is not a whole run.
        history = state_tool.read_state(adopter.state)["meta"]["checkHistory"]
        self.assertEqual(history["checks"]["full"]["seconds"], [50, 60])
        self.assertEqual(history["runs"], [])

    def differences(self) -> dict[str, tuple[Callable[[Adopter, str], None], str | None]]:
        """Each way the lane's evidence differs from what the queue would run, by name: the setup that makes it, given
        the adopter and the candidate's head, and what the queue's note says, or None when it says nothing."""
        def tip_moved(adopter: Adopter, head: str) -> None:
            self.hand_off(adopter, "feature", head)
            adopter.advance_base({"notes/base.txt": "moved\n"})

        def pushed_after(adopter: Adopter, head: str) -> None:
            later = adopter.lane_commit("feature", {"tests/test_more.txt": "ok\n"})
            self.hand_off(adopter, "feature", later, checked=head)

        def other_definition(adopter: Adopter, head: str) -> None:
            found = self.recorded(adopter, "full", head)
            self.hand_off(adopter, "feature", head, evidence=[{**found, "definition": "sha256:" + "0" * 64}])

        def failing(adopter: Adopter, head: str) -> None:
            found = self.recorded(adopter, "full", head)
            self.hand_off(adopter, "feature", head, evidence=[{**found, "result": "failed"}])

        def missing(adopter: Adopter, head: str) -> None:
            self.hand_off(adopter, "feature", head, evidence=[])

        def another_check(adopter: Adopter, head: str) -> None:
            found = self.recorded(adopter, "full", head)
            self.hand_off(adopter, "feature", head, evidence=[{**found, "check": "always"}])

        def forged_tree(adopter: Adopter, head: str) -> None:
            # The recorded tree is the synced one, but the head it names has another tree.
            base = run("rev-parse", "origin/main", cwd=adopter.lane)
            found = self.recorded(adopter, "full", head)
            self.hand_off(adopter, "feature", head, evidence=[{**found, "head": base}])

        def changed_in_head(adopter: Adopter, head: str) -> None:
            # The lane ran the check under its own head's binding, which runs it differently from the base's.
            binding = json.loads(adopter.show(head, ".agents/orchestration.json"))
            [full] = [check for check in binding["alwaysRun"] if check["id"] == "full"]
            full["argv"].append("--changed")
            changed = adopter.lane_commit("feature", {".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"})
            self.hand_off(adopter, "feature", changed)

        def without(*names: str) -> Callable[[Adopter, str], None]:
            def setup(adopter: Adopter, head: str) -> None:
                found = self.recorded(adopter, "full", head)
                self.hand_off(adopter, "feature", head, evidence=[{key: value for key, value in found.items()
                                                                   if key not in names}])
            return setup

        def facts(change: Callable[[dict], None]) -> Callable[[Adopter, str], None]:
            def setup(adopter: Adopter, head: str) -> None:
                found = self.recorded(adopter, "full", head)
                change(found)
                self.hand_off(adopter, "feature", head, evidence=[found])
            return setup

        def swapped(adopter: Adopter, head: str) -> None:
            # The same names, with two of the binding's values swapped between them: another environment.
            runner = adopter.runner()
            runner.load()
            runner.binding = {**runner.binding, "environment": {"MQ_REMOTE": runner.binding["environment"]["MQ_LOG"],
                                                                "MQ_LOG": runner.binding["environment"]["MQ_REMOTE"]}}
            found = self.recorded(adopter, "full", head)
            found["environment"] = runner.check_environment()[1]
            self.assertEqual(found["environment"]["names"], self.queue_facts(adopter, "full")["environment"]["names"])
            self.hand_off(adopter, "feature", head, evidence=[found])

        def base_binding_moved(adopter: Adopter, head: str) -> None:
            # The base's binding changes something no check's definition holds, after the lane's run.
            self.hand_off(adopter, "feature", head)
            binding = json.loads(adopter.show("origin/main", ".agents/orchestration.json"))
            binding["checkTimeoutCeiling"] += 1
            adopter.advance_base({".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"})

        return {name: (setup, why) for name, setup, why in (
            ("the tip moved after the hand-off", tip_moved, "the tree is not the one"),
            ("no environment facts", without("environment"), "missing its environment facts"),
            ("no host facts", without("host"), "missing its host facts"),
            ("the five fields alone", without("where", "environment", "host", "seconds", "at"),
             "missing its where, environment, host facts"),
            ("an environment value", facts(lambda found: found["environment"].update(
                digest="sha256:" + "1" * 64)), "differs in the value of one of"),
            ("two values swapped", swapped, "differs in the value of one of"),
            ("another name", facts(lambda found: found["environment"]["names"].append("MQ_EXTRA")),
             "MQ_EXTRA the queue's run doesn't get"),
            ("a tool", facts(lambda found: found["host"]["tools"].update({PY: "sha256:" + "2" * 64})),
             f"its tools differ: {PY}"),
            ("the platform", facts(lambda found: found["host"].update(platform="Plan9 4 mips")),
             "it ran on Plan9 4 mips"),
            ("the lane's own checkout", facts(lambda found: found.update(where="checkout")),
             "the lane's own checkout"),
            ("the base's binding changed", base_binding_moved, "the binding file changed"),
            ("a push after the hand-off changed the tree", pushed_after, "the tree is not the one"),
            ("evidence for another check definition", other_definition, "its definition changed"),
            ("the lane's own binding runs it differently", changed_in_head, "its definition changed"),
            ("a failing result", failing, "the lane's run failed"), ("no evidence", missing, None),
            ("evidence for another check", another_check, None),
            ("a head whose tree is not the recorded one", forged_tree, "has another tree"))}

    def runs_the_check(self, *names: str) -> None:
        """For each named difference, the queue runs the full check once, merges, and says why it didn't reuse it.
        A difference outside END_TO_END reads the queue's own decision in this process instead: what
        `Runner.reusable` finds and notes for the real hand-off record, against the facts the queue's run would have."""
        for name in names:
            setup, why = self.differences()[name]
            with self.subTest(name):
                self.fresh()
                adopter = self.reusing()
                head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
                setup(adopter, head)
                if name in self.END_TO_END:
                    results = self.run_queue(adopter, "feature")
                    self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
                    self.assertEqual(self.runs(adopter, "full"), 1)
                    document = self.check_document(results)
                    states = {check["id"]: check["state"] for check in document["checks"]}
                    self.assertEqual(states["full"], "passed")
                    noted = document["notes"]
                else:
                    found, noted = self.reuse_read(adopter, head)
                    self.assertEqual(found, {})
                # Evidence that was there but not reused says why; none, nothing.
                notes = [note for note in noted if note.startswith("full was run, not reused")]
                if why is None:
                    self.assertEqual(notes, [])
                else:
                    self.assertEqual(len(notes), 1, noted)
                    self.assertIn(why, notes[0])
                    # A note names variables and tools, never a value.
                    for value in adopter.binding["environment"].values():
                        self.assertNotIn(value, notes[0])

    def reuse_read(self, adopter: Adopter, head: str) -> tuple[dict, list[str]]:
        """What the queue's reuse reading finds and notes for the handed candidate at ``head``, read in this process
        as the queue's check step reads it: the base's binding, the hand-off's own record, the full check, and the
        facts the queue's run would have. The base hasn't moved, so the queue would check the head's own tree."""
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        runner = adopter.runner()
        runner.load()
        [item] = [item for item in state_tool.read_state(adopter.state)["queue"] if item["subject"] == "feature"]
        [full] = [entry for entry in self.pool(runner.binding) if entry["id"] == "full"]
        context = queue.Context({name: "0" * 40 for name in queue.PLACEHOLDERS if name != "checkMode"})
        tree = run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane)
        found = runner.reusable([("feature", item)], [full], tree, adopter.operator, context)
        return found, list(runner.notes)

    # Each family keeps a real run of the queue: the tree's rows, which move the base or the head; one row of each other
    # family; and the definition's rows that change a binding file. The rest read the reuse decision in-process.
    END_TO_END = ("the tip moved after the hand-off", "a push after the hand-off changed the tree",
                  "a head whose tree is not the recorded one", "an environment value", "the platform",
                  "the base's binding changed", "the lane's own binding runs it differently", "a failing result")

    # The differences, by what differs: each group is one case, and every difference is in one group.
    DIFFERING = {
        "tree": ("the tip moved after the hand-off", "a push after the hand-off changed the tree",
                 "a head whose tree is not the recorded one"),
        "environment": ("no environment facts", "an environment value", "two values swapped", "another name"),
        "host": ("no host facts", "the five fields alone", "a tool", "the platform", "the lane's own checkout"),
        "definition": ("the base's binding changed", "evidence for another check definition",
                       "the lane's own binding runs it differently"),
        "evidence": ("a failing result", "no evidence", "evidence for another check"),
    }

    def test_a_tree_other_than_the_one_recorded_runs_the_check(self) -> None:
        self.runs_the_check(*self.DIFFERING["tree"])

    def test_an_environment_other_than_the_queue_s_runs_the_check(self) -> None:
        self.runs_the_check(*self.DIFFERING["environment"])

    def test_a_host_or_place_other_than_the_queue_s_runs_the_check(self) -> None:
        self.runs_the_check(*self.DIFFERING["host"])

    def test_a_definition_other_than_the_queue_s_runs_the_check(self) -> None:
        self.runs_the_check(*self.DIFFERING["definition"])

    def test_a_failed_absent_or_other_check_s_evidence_runs_the_check(self) -> None:
        self.runs_the_check(*self.DIFFERING["evidence"])

    def test_every_difference_is_one_case_s(self) -> None:
        grouped = [name for names in self.DIFFERING.values() for name in names]
        self.assertEqual(sorted(grouped), sorted(self.differences()))
        # Every family runs the queue for real at least once.
        for family, names in self.DIFFERING.items():
            self.assertTrue(set(names) & set(self.END_TO_END), family)
        self.assertLessEqual(set(self.END_TO_END), set(grouped))

    READING = {"lead": True, "catalogue": [check_entry("lib", "src/lib.txt"), check_entry("loose")],
               "readers": [{"paths": ["src/lib.txt"], "checks": ["lib"], "complete": True}], "unread": ["docs/**"]}

    def selected(self, adopter: Adopter, subject: str, head: str, checks: list[str], **grant: object) -> dict:
        """The lead's selection for the candidate at ``head``, with a reuse grant when ``grant`` names one."""
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        return state_tool.select_checks(adopter.state, subject, binding=adopter.binding, head=head, checks=checks,
                                        reason="the lead's reason", repo=adopter.operator,
                                        base_head=adopter.tip("main"), **grant)

    def test_a_lane_record_stands_across_a_base_move_it_does_not_read(self) -> None:
        for name, files, runs, why in (
            ("a move wholly unread", {"docs/a.txt": "a\n"}, {"lib": 0, "loose": 0}, {}),
            # The fixture regenerates gen/ from src/, so a move in src/ changes gen/generated.txt as well.
            ("a move outside lib's complete read set", {"src/other.txt": "x\n"}, {"lib": 0, "loose": 1},
             {"loose": ("its read set is unknown", "src/other.txt differ")}),
            ("a move inside lib's read set", {"src/lib.txt": "lib two\n"}, {"lib": 1, "loose": 1},
             {"lib": ("it reads src/lib.txt, which changed",), "loose": ("its read set is unknown", "src/lib.txt differ")}),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.reusing(selection=self.READING)
                head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
                records = [self.recorded(adopter, "lib", head), self.recorded(adopter, "loose", head)]
                adopter.advance_base(files)
                self.hand_off(adopter, "feature", head, evidence=records)
                self.selected(adopter, "feature", head, ["lib", "loose"])
                results = self.run_queue(adopter, "feature")
                self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
                self.assertEqual({check: self.runs(adopter, check) for check in runs}, runs)
                notes = self.check_document(results)["notes"]
                for check, words in why.items():
                    [note] = [note for note in notes if note.startswith(f"{check} was run, not reused")]
                    for fragment in words:
                        self.assertIn(fragment, note)
                reused = sorted(entry["data"]["check"] for entry in journaled(adopter, "check.reused"))
                self.assertEqual(reused, sorted(check for check, count in runs.items() if count == 0))

    def granted_shape(self, adopter: Adopter, files: dict[str, str], later: dict[str, str] | None = None,
                      base: dict[str, str] | None = None) -> tuple[dict, str]:
        """A record at the lane's head, then the lane's own merge of a moved base: the shape a base merge alone makes,
        with a later lane commit before the merge when ``later`` names one. Returns the record and the handed head."""
        first = adopter.lane_commit("feature", files)
        record = self.recorded(adopter, "full", first)
        if later:
            adopter.lane_commit("feature", later)
        adopter.advance_base(base or {"docs/base.txt": "the base moved\n"})
        run("checkout", "--quiet", "feature", cwd=adopter.lane)
        run("merge", "--quiet", "--no-edit", "origin/main", cwd=adopter.lane)
        run("push", "--quiet", "origin", "feature:feature", cwd=adopter.lane)
        return record, run("rev-parse", "HEAD", cwd=adopter.lane)

    def test_a_lead_grant_reuses_a_record_across_the_lanes_own_base_merge_and_names_its_decision(self) -> None:
        grant = {"reuse": ["full"], "why": "the base merge brought in only docs/base.txt"}
        adopter = self.reusing(selection={"lead": True, "catalogue": [check_entry("loose")]})
        record, handed = self.granted_shape(adopter, {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", handed, evidence=[record])
        item = self.selected(adopter, "feature", handed, ["loose"], **grant)
        decision = item["leadSelection"]["reuse"]["decision"]
        [entry] = [entry for entry in state_tool.read_journal(adopter.state) if entry["id"] == decision]
        self.assertEqual((entry["kind"], entry["subject"], entry["data"]["why"]),
                         ("decision.recorded", "feature", grant["why"]))
        # A granted record still has to stand on everything but the base's paths.
        runner = adopter.runner()
        base = runner.load()
        [full] = [check for check in runner.binding["alwaysRun"] if check["id"] == "full"]
        tree, context = runner.tree(handed), queue.Context({"baseHead": base})
        own = adopter.item("feature")
        self.assertEqual(runner.reusable([("feature", own)], [full], tree, adopter.operator, context)["full"]["decision"],
                         decision)
        for name, change, why in (("the lane's own checkout", {"where": "checkout"}, "the lane's own checkout"),
                                  ("other facts", {"host": {**record["host"], "platform": "Plan9 4 mips"}}, "Plan9"),
                                  ("another definition", {"definition": "sha256:" + "0" * 64}, "its definition changed"),
                                  ("a failed run", {"result": "failed"}, "the lane's run failed")):
            with self.subTest(name):
                runner.notes = []
                variant = {**own, "evidence": [{**own["evidence"][0], **change}]}
                self.assertEqual(runner.reusable([("feature", variant)], [full], tree, adopter.operator, context), {})
                self.assertIn(why, runner.notes[0])
                self.assertIn("(granted)", runner.notes[0])
        # Without the grant the base's path keeps it running, and a selection for another head grants nothing.
        ungranted = {**own, "leadSelection": {key: value for key, value in own["leadSelection"].items() if key != "reuse"}}
        self.assertEqual(runner.reusable([("feature", ungranted)], [full], tree, adopter.operator, context), {})
        runner.notes = []
        elsewhere = {**own, "leadSelection": {**own["leadSelection"], "head": "0" * 40}}
        self.assertEqual(runner.reusable([("feature", elsewhere)], [full], tree, adopter.operator, context), {})
        self.assertNotIn("(granted)", runner.notes[0])
        # A path the candidate touched is judged against a known read set as usual: unread by the check, it stands.
        reading = {**runner.binding, "selection": {**runner.binding["selection"], "readers": [
            {"paths": ["src/**"], "checks": ["full"], "complete": True}]}}
        self.assertEqual(queue.path_reasons(full, ["docs/a.md"], reading, {"docs/a.md"}), [])
        self.assertEqual(queue.path_reasons(full, ["src/a.txt"], reading, {"src/a.txt"}),
                         ["it reads src/a.txt, which changed since the lane's run"])
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        self.assertEqual(self.runs(adopter, "full"), 0)
        [reused] = journaled(adopter, "check.reused", "feature")
        self.assertFacts(reused, "check.reused", {"check": "full", "head": record["head"], "from": "feature"},
                         because=[entry])

    def test_a_grant_never_covers_a_path_the_candidate_touched_or_another_hand_off(self) -> None:
        grant = {"reuse": ["full"], "why": "the base merge brought in only docs/base.txt"}
        for name, files, later, path in (
            ("a lane change after the record", {"tests/test_new.txt": "ok\n"}, {"tests/test_new.txt": "changed\n"},
             "tests/test_new.txt"),
            ("a revert to the base's content", {"tests/test_new.txt": "ok\n", "src/app.txt": "app two\n"},
             {"src/app.txt": "app one\n"}, "src/app.txt"),
            # Only the handed head's own diff holds a path the record's head never touched.
            ("a new path after the record", {"tests/test_new.txt": "ok\n"}, {"src/new.txt": "new\n"}, "src/new.txt"),
            ("the base's binding", {"tests/test_new.txt": "ok\n"}, None, None),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.reusing(selection={"lead": True, "catalogue": [check_entry("loose")]})
                base = None
                if path is None:
                    # The binding file always counts as read, a grant or not.
                    binding = json.loads(adopter.show("origin/main", ".agents/orchestration.json"))
                    binding["checkTimeoutCeiling"] += 1
                    base = {".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"}
                record, handed = self.granted_shape(adopter, files, later, base)
                self.hand_off(adopter, "feature", handed, evidence=[record])
                self.selected(adopter, "feature", handed, ["loose"], **grant)
                results = self.run_queue(adopter, "feature")
                self.assertEqual(self.runs(adopter, "full"), 1)
                [note] = [note for note in self.check_document(results)["notes"] if note.startswith("full was run, not reused")]
                self.assertIn("the binding file changed" if path is None
                              else f"the candidate changes {path} since the lane's run", note)
        # A grant is for one handed head: a new hand-off drops it with the selection.
        self.fresh()
        adopter = self.reusing(selection={"lead": True, "catalogue": [check_entry("loose")]})
        record, handed = self.granted_shape(adopter, {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", handed, evidence=[record])
        self.selected(adopter, "feature", handed, ["loose"], **grant)
        state = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=state["version"], selector="queue[subject=feature]",
                         assignments={"/stage": "stopped"})
        again = adopter.lane_commit("feature", {"notes/again.txt": "again\n"})
        self.hand_off(adopter, "feature", again, evidence=[record])
        self.assertNotIn("leadSelection", adopter.item("feature"))
        self.selected(adopter, "feature", again, ["loose"])
        self.run_queue(adopter, "feature")
        self.assertEqual((self.runs(adopter, "full"), journaled(adopter, "check.reused")), (1, []))

    def test_a_lane_record_is_reused_by_default_and_runs_with_its_own_reason_otherwise(self) -> None:
        # Nothing opts in: a record the binding never named is reused, as long as applies says it stands.
        adopter = self.reusing()
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", head, evidence=[self.recorded(adopter, "full", head),
                                                         self.recorded(adopter, "always", head)])
        self.run_queue(adopter, "feature")
        self.assertEqual((self.runs(adopter, "full"), self.runs(adopter, "always")), (0, 0))
        # A check the tree doesn't determine, or one the binding excludes, runs, and its note says which.
        for name, changes, why in (
            ("a {baseHead} placeholder", {"profiles": {"based": {"environment": {"MQ_BASE": "{baseHead}"}}},
                                          "alwaysRun": [check_entry("always"), check_entry("full", environmentProfile="based")]},
             "it uses {baseHead}, which the tree does not determine"),
            ("a profile's {head}", {"alwaysRun": [check_entry("always"), check_entry("full", environmentProfile="default")]},
             "it uses {head}, which the tree does not determine"),
            ("an argv {baseHead}", {"alwaysRun": [check_entry("always"), check_entry("full", "--implicit", "{baseHead}")]},
             "it uses {baseHead}, which the tree does not determine"),
            ("a prepare step's {baseHead}", {"prepare": [[PY, "-c", "pass", "{baseHead}"]]},
             "it uses {baseHead}, which the tree does not determine"),
            ("an exclusion", {"reuse": {"exclude": [{"check": "full", "why": "it times the build, which varies"}]}},
             "the binding excludes it from reuse: it times the build, which varies"),
            ("an argv {treeSha}, which the tree determines", {"alwaysRun": [check_entry("always"),
                                                                          check_entry("full", "--implicit", "{treeSha}")]},
             None),
        ):
            with self.subTest(name):
                self.fresh()
                adopter = self.reusing(**changes)
                head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
                self.hand_off(adopter, "feature", head)
                results = self.run_queue(adopter, "feature")
                notes = [note for note in self.check_document(results)["notes"] if note.startswith("full was run, not reused")]
                if why is None:
                    self.assertEqual((self.runs(adopter, "full"), notes), (0, []))
                    continue
                self.assertEqual(self.runs(adopter, "full"), 1)
                [note] = notes
                self.assertIn(why, note)
    def test_evidence_is_never_reused_across_candidates(self) -> None:
        adopter = self.reusing()
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", head)
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        runner = adopter.runner()
        runner.load()
        [full] = [check for check in runner.binding["alwaysRun"] if check["id"] == "full"]
        tree = run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane)
        own = adopter.item("feature")
        checkout, context = adopter.operator, queue.Context({"baseHead": adopter.tip("main")})
        reusable = lambda members, checks: runner.reusable(members, checks, tree, checkout, context)
        self.assertEqual(set(reusable([("feature", own)], [full])), {"full"})
        # Another candidate at the very same tree has no evidence of its own.
        other = {**own, "subject": "other"}
        other.pop("evidence")
        self.assertEqual(reusable([("other", other)], [full]), {})
        # Evidence for a head the runner's repository does not have is never taken on trust.
        unknown = {**own, "evidence": [{**own["evidence"][0], "head": "0" * 40}]}
        self.assertEqual(reusable([("feature", unknown)], [full]), {})
        # A selected check, a provider's say, that builds on it makes it run.
        report = {"id": "report", "argv": [PY, "tools/check.py", "report"], "cwd": ".", "reasons": ["x"],
                  "prerequisites": ["full"]}
        runner.notes = []
        self.assertEqual(reusable([("feature", own)], [full, report]), {})
        self.assertIn("another check needs its output", runner.notes[0])
        # Asked again, as a batch's culprit search does, it says so once.
        reusable([("feature", own)], [full, report])
        self.assertEqual(len(runner.notes), 1)
        # A changed definition is named before a changed tree.
        runner.notes = []
        both = {**own, "evidence": [{**own["evidence"][0], "tree": "0" * 40, "definition": "sha256:" + "0" * 64}]}
        self.assertEqual(reusable([("feature", both)], [full]), {})
        self.assertIn("its definition changed", runner.notes[0])

    def test_a_batch_whose_combined_tree_is_the_last_members_checked_tree_reuses_its_run(self) -> None:
        adopter = self.reusing()
        first = adopter.lane_commit("first", {"tests/test_first.txt": "ok\n"})
        # The second member is built on the first, so the batch's combined tree is the second's own.
        second = adopter.lane_commit("second", {"tests/test_second.txt": "ok\n"}, start="origin/first")
        self.hand_off(adopter, "first", first)
        self.hand_off(adopter, "second", second)
        results = adopter.runner().run_command("batch", ["first", "second"])
        self.assertEqual({result.document()["outcome"] for result in results}, {"merged"},
                         [result.document() for result in results])
        self.assertEqual(self.runs(adopter, "full"), 0)
        entries = [check for result in results for check in result.document()["checks"] if check["id"] == "full"]
        self.assertTrue(entries)
        self.assertTrue(all(entry["state"] == "reused" and entry["reusedFrom"]["subject"] == "second" for entry in entries))
        journaled = [entry["subject"] for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "check.reused"]
        self.assertEqual(sorted(journaled), ["first", "second"])

    def test_a_reusable_check_whose_own_prerequisite_fails_is_skipped_not_reused(self) -> None:
        adopter = self.reusing(alwaysRun=[check_entry("always", "--always-fail"),
                                          check_entry("full", prerequisites=["always"])])
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        self.hand_off(adopter, "feature", head)
        results = self.run_queue(adopter, "feature")
        # The prerequisite fails on the base too, so the queue stops as broken; the reusable check never stood in.
        self.assertStopped(results, "base_broken")
        states = {check["id"]: check["state"] for check in self.check_document(results)["checks"]}
        self.assertEqual((states["always"], states["full"]), ("failed", "skipped"))
        self.assertEqual([entry for entry in state_tool.read_journal(adopter.state) if entry["kind"] == "check.reused"], [])

    def test_a_batch_reuses_only_when_the_combined_tree_is_a_members_checked_tree(self) -> None:
        # Every path the members change is unread, so only the batch's exact-tree rule keeps a record from standing.
        adopter = self.reusing(selection={"lead": False, "unread": ["tests/**"]})
        first = adopter.lane_commit("first", {"tests/test_first.txt": "ok\n"})
        second = adopter.lane_commit("second", {"tests/test_second.txt": "ok\n"})
        self.hand_off(adopter, "first", first)
        self.hand_off(adopter, "second", second)
        results = adopter.runner().run_command("batch", ["first", "second"])
        self.assertEqual({result.document()["outcome"] for result in results}, {"merged"},
                         [result.document() for result in results])
        # The combined tree is neither member's checked tree, so the full check runs, once.
        self.assertEqual(self.runs(adopter, "full"), 1)
        runner = adopter.runner()
        runner.load()
        [full] = [check for check in runner.binding["alwaysRun"] if check["id"] == "full"]
        members = [("first", adopter.item("first")), ("second", adopter.item("second"))]
        second_tree = adopter.item("second")["evidence"][0]["tree"]
        found = runner.reusable(members, [full], second_tree, adopter.operator, queue.Context(), exact=True)
        self.assertEqual(found["full"]["subject"], "second")

    def run_checks_command(self, repository: Path, *args: str, env: dict | None = None) -> tuple[int, object, bytes]:
        """run-checks as a lane runs it: its exit, what it printed, and every byte it said."""
        done = subprocess.run([PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(repository), "--remote",
                               "origin", "--base", "main", "run-checks", *args], capture_output=True, check=False, env=env)
        return done.returncode, json.loads(done.stdout), done.stdout + done.stderr

    @staticmethod
    def digest_of(program: str) -> str:
        return "sha256:" + hashlib.sha256(Path(os.path.realpath(program)).read_bytes()).hexdigest()

    def test_run_checks_records_each_run_as_the_queue_runs_it_and_never_a_value(self) -> None:
        sentinel = "mq-sentinel-7f3a9c"
        # always's profile gives it the head, which a run at a commit has no value for.
        adopter = self.reusing(alwaysRun=[check_entry("always", environmentProfile="default"), check_entry("full")],
                               fallback=[check_entry("fallback", "--env", "MQ_PLANTED")], reuse={"tools": ["git"]},
                               selection={"lead": False, "catalogue": [
                                   check_entry("broken", "--always-fail"), check_entry("after-broken", prerequisites=["broken"])]})
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        journal = state_tool.read_journal(adopter.state)
        code, records, said = self.run_checks_command(adopter.lane, "--head", head, "--checks", "full,fallback",
                                                      env={**os.environ, "MQ_PLANTED": sentinel})
        self.assertEqual(code, 1, records)
        binding = json.loads(adopter.show(head, ".agents/orchestration.json"))
        checks = {check["id"]: check for check in [*binding["alwaysRun"], *binding["fallback"]]}
        tree = run("rev-parse", f"{head}^{{tree}}", cwd=adopter.lane)
        uname = platform.uname()
        self.assertEqual([record["check"] for record in records], ["full", "fallback"])
        for record, result in zip(records, ("passed", "failed")):
            with self.subTest(record["check"]):
                self.assertEqual({key: record[key] for key in ("definition", "head", "tree", "result", "where")},
                                 {"definition": queue.check_definition(checks[record["check"]], binding), "head": head,
                                  "tree": tree, "result": result, "where": "runner"})
                self.assertGreaterEqual(record["seconds"], 0)
                # What a failed run adds of its output and failing tests stays out of a hand-off's evidence.
                self.assertEqual(state_tool.evidence_errors([{key: value for key, value in record.items()
                                                              if key not in ("log", "hint", "failures", "more", "found")}]), [])
                names = record["environment"]["names"]
                self.assertTrue({"PATH", "HOME", "MQ_LOG", "MQ_REMOTE", "GIT_AUTHOR_NAME"} <= set(names), names)
                self.assertNotIn("MQ_PLANTED", names)
                self.assertRegex(record["environment"]["digest"], r"^sha256:[0-9a-f]{64}$")
                self.assertEqual(record["host"], {"platform": f"{uname.system} {uname.release} {uname.machine}",
                                                  "tools": {PY: self.digest_of(PY), "git": self.digest_of(shutil.which("git"))}})
        full, fallback = records
        self.assertEqual(full["environment"], fallback["environment"])
        # The failure keeps its output, which names the inherited variable it was not given, never its value.
        self.assertNotIn("log", full)
        log = Path(fallback["log"])
        self.assertTrue(queue.within(log, adopter.work / "runs" / "logs"), log)
        self.assertIn("MQ_PLANTED", log.read_text())
        self.assertEqual(json.loads(Path(str(adopter.log) + ".env").read_text().splitlines()[-1]), {"MQ_PLANTED": False})
        for words in (said, log.read_bytes()):
            self.assertNotIn(sentinel.encode(), words)
        # A dependant whose prerequisite didn't pass is recorded as skipped, and never runs.
        code, records, _ = self.run_checks_command(adopter.lane, "--head", head, "--checks", "after-broken")
        self.assertEqual((code, [(record["check"], record["result"]) for record in records]),
                         (1, [("broken", "failed"), ("after-broken", "skipped")]))
        self.assertEqual(self.runs(adopter, "after-broken"), 0)
        # A prepare step gets the declared environment too, and its refusal names what was dropped, never a value.
        step = [PY, "tools/check.py", "prep", "--env", "MQ_PLANTED"]
        prepping = adopter.lane_commit("prepping", {".agents/orchestration.json": json.dumps(
            {**binding, "prepare": [step]}, indent=2) + "\n"}, start=head)
        code, refused, said = self.run_checks_command(adopter.lane, "--head", prepping, "--checks", "full",
                                                      env={**os.environ, "MQ_PLANTED": sentinel})
        self.assertEqual((code, refused["reason"]), (1, "prepare_failed"), refused)
        kept = re.search(r"logs/\S+\.log", refused["detail"])[0]
        self.assertIn("MQ_PLANTED", (adopter.work / "runs" / kept).read_text())
        self.assertNotIn(sentinel.encode(), said)
        # Listed in inherit, it reaches the prepare step and the check, which pass: its value is digested, never recorded.
        listing = {**binding, "inherit": ["MQ_PLANTED"], "prepare": [step]}
        listed = adopter.lane_commit("listing", {".agents/orchestration.json": json.dumps(listing, indent=2) + "\n"},
                                     start=head)
        code, [passing], said = self.run_checks_command(adopter.lane, "--head", listed, "--checks", "fallback",
                                                        env={**os.environ, "MQ_PLANTED": sentinel})
        self.assertEqual((code, passing["result"]), (0, "passed"), passing)
        self.assertIn("MQ_PLANTED", passing["environment"]["names"])
        self.assertNotEqual(passing["environment"]["digest"], fallback["environment"]["digest"])
        self.assertNotIn(sentinel.encode(), said)
        # It removed what it made, and wrote no delivery state: only the failures' logs are left.
        self.assertEqual([path.name for path in (adopter.work / "runs").iterdir()], ["logs"])
        self.assertEqual(run("worktree", "list", "--porcelain", cwd=adopter.lane).count("worktree "), 1)
        self.assertEqual(state_tool.read_journal(adopter.state), journal)
        # A passing record goes into a hand-off as it is printed, facts and all, and the queue reuses it.
        self.hand_off(adopter, "feature", head, evidence=[full])
        self.assertEqual({key: value for key, value in adopter.item("feature")["evidence"][0].items() if key != "recordedAt"},
                         full)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        self.assertEqual(self.runs(adopter, "full"), 1)
        for args, reason, words in ((("--head", head, "--checks", "always"), "binding_invalid", "{head}"),
                                    (("--head", head, "--checks", "full,nothing"), "check_unknown", "nothing"),
                                    (("--head", "0" * 40, "--checks", "full"), "ref_invalid", "0" * 40)):
            with self.subTest(args):
                code, refused, _ = self.run_checks_command(adopter.lane, *args)
                self.assertEqual((code, refused["reason"]), (1, reason), refused)
                self.assertIn(words, refused["detail"])
                # Pasted into a hand-off, the refusal is reported as run-checks'.
                with self.assertRaises(state_tool.StateError) as caught:
                    self.hand_off(adopter, "other", head, evidence=[refused])
                self.assertIn("run-checks refused", str(caught.exception))
        # It runs only from a checkout's top level, and never through a linked workRoot/runs.
        code, refused, _ = self.run_checks_command(adopter.lane / "tools", "--head", head, "--checks", "full")
        self.assertEqual((code, refused["reason"]), (1, "binding_invalid"), refused)
        self.assertIn("top level", refused["detail"])
        target = self.directory / "elsewhere-runs"
        target.mkdir()
        (target / "kept.txt").write_text("kept\n")
        shutil.rmtree(adopter.work / "runs")
        (adopter.work / "runs").symlink_to(target, target_is_directory=True)
        code, refused, _ = self.run_checks_command(adopter.lane, "--head", head, "--checks", "full")
        self.assertEqual((code, refused["reason"]), (1, "binding_invalid"), refused)
        self.assertIn("workRoot/runs", refused["detail"])
        self.assertEqual([path.name for path in target.iterdir()], ["kept.txt"])
        (adopter.work / "runs").unlink()
        # A git failure is reported, not raised.
        with mock.patch.object(queue.Runner, "run_records", side_effect=RuntimeError("boom")), \
             mock.patch.object(sys, "stdout", new=io.TextIOWrapper(io.BytesIO())) as captured:
            code = queue.main(["--repo", str(adopter.lane), "--remote", "origin", "--base", "main",
                               "run-checks", "--checks", "full", "--head", head])
            captured.flush()
            printed = json.loads(captured.buffer.getvalue())
        self.assertEqual((code, printed), (1, {"reason": "git_failed", "detail": "boom"}))
        # Every other command still needs --state.
        with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(io.StringIO()):
            queue.main(["--remote", "origin", "--base", "main", "run", "x"])
        self.assertEqual(stopped.exception.code, 2)

    def test_run_checks_from_another_checkout_has_the_queues_facts(self) -> None:
        profiles = {"default": {"environment": {"MQ_PROFILE_HEAD": "{head}"}}, "fixed": {"environment": {"MQ_FIXED": "1"}}}
        adopter = self.reusing(reuse={"tools": ["git"]}, profiles=profiles, alwaysRun=[
            check_entry("always"), check_entry("full"), check_entry("profiled", environmentProfile="fixed")])
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        adopter.enqueue("feature", head)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        # Each check the queue ran carries its run's facts, on the row and in the result alike.
        rows = {row["id"]: row for row in adopter.item("feature")["checks"]}
        entries = {entry["id"]: entry for entry in self.check_document(results)["checks"]}
        for name in ("full", "always", "profiled"):
            self.assertEqual({key: rows[name][key] for key in ("environment", "host")},
                             {key: entries[name][key] for key in ("environment", "host")})
        # A profile's values decide the run, so they are in its digest.
        self.assertIn("MQ_FIXED", rows["profiled"]["environment"]["names"])
        self.assertNotEqual(rows["profiled"]["environment"]["digest"], rows["full"]["environment"]["digest"])
        second = self.directory / "second"
        run("worktree", "add", "--detach", "--quiet", str(second), head, cwd=adopter.operator)
        elsewhere, empty = self.directory / "elsewhere-tmp", self.directory / "empty-bin"
        elsewhere.mkdir()
        empty.mkdir()
        moved = {**os.environ, "TMPDIR": str(elsewhere), "PATH": f"{empty}{os.pathsep}{os.environ['PATH']}"}
        code, records, _ = self.run_checks_command(second, "--head", head, "--checks", "full,profiled", env=moved)
        self.assertEqual(code, 0, records)
        for record in records:
            self.assertEqual((record["environment"]["digest"], record["host"]),
                             (rows[record["check"]]["environment"]["digest"], rows[record["check"]]["host"]))
            self.assertIn("TMPDIR", record["environment"]["names"])

    def test_run_checks_runs_beside_a_queue_serving_the_same_repository(self) -> None:
        adopter = self.reusing(fallback=[check_entry("fallback", "--hang-once")])
        head = adopter.lane_commit("feature", {"tests/test_new.txt": "ok\n"})
        adopter.enqueue("feature", head)
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        hang, started = Path(f"{adopter.log}.hang"), Path(f"{adopter.log}.started")
        hang.write_text("")
        ran: list = []

        def lane() -> None:
            try:
                ran.append(queue.run_checks(adopter.operator, remote="origin", base="main", head=head, checks=["fallback"]))
            except Exception as error:  # noqa: BLE001 - the test reads it
                ran.append(error)

        thread = threading.Thread(target=lane)
        thread.start()
        self.addCleanup(thread.join, 60)
        self.addCleanup(hang.unlink, missing_ok=True)
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists(), ran)
        seen: list = []

        def held(runner: "queue.Runner", subject: str) -> None:
            # The queue has just cleared workRoot/checkouts, and run-checks' check is still running in its own.
            if not seen:
                live = [path for path in (adopter.work / "runs").iterdir() if (path / "checkout").is_dir()]
                seen.append((len(live), thread.is_alive(), list((adopter.work / "checkouts").iterdir())))
                hang.unlink()

        results = self.run_queue(adopter, "feature", seams={"after_start": held})
        thread.join(60)
        self.assertEqual(seen, [(1, True, [])])
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document())
        [records] = ran
        self.assertEqual([(record["check"], record["result"]) for record in records], [("fallback", "passed")])
        self.assertEqual(list((adopter.work / "runs").iterdir()), [])

    def test_a_binding_names_only_what_is_not_reused(self) -> None:
        adopter = self.reusing()
        binding = copy.deepcopy(adopter.binding)
        self.assertEqual(queue.binding_errors(binding), [])
        # The opt-in list is gone: a binding that still sets it is refused, and the refusal says what replaces it.
        for listed in (["full"], []):
            with self.subTest(reusableChecks=listed):
                errors = queue.binding_errors({**binding, "reusableChecks": listed})
                self.assertTrue(errors[0].startswith("/reusableChecks") and "reuse.exclude" in errors[0], errors)
        excluding = lambda *names: {**binding, "reuse": {"exclude": [{"check": name, "why": "why"} for name in names]}}
        self.assertEqual(queue.binding_errors(excluding("full")), [])
        self.assertTrue([error for error in queue.binding_errors(excluding("full", "full")) if "excluded once" in error])
        # With a provider, an id it alone may answer with is taken as given; without one, an unknown id is refused.
        self.assertEqual(queue.binding_errors(excluding("unit")), [])
        unprovided = {**excluding("unit", "full"), "provider": None}
        self.assertEqual([error for error in queue.binding_errors(unprovided) if error.startswith("/reuse/exclude")],
                         ["/reuse/exclude: unit is not one of the binding's checks"])

    def test_a_check_definition_changes_with_anything_that_changes_the_run(self) -> None:
        adopter = self.reusing()
        binding = copy.deepcopy(adopter.binding)
        [full] = [check for check in binding["alwaysRun"] if check["id"] == "full"]
        digest = queue.check_definition(full, binding)
        self.assertRegex(digest, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(queue.check_definition(copy.deepcopy(full), copy.deepcopy(binding)), digest)
        changes = {
            "argv": lambda check, b: check["argv"].append("--more"),
            "cwd": lambda check, b: check.update(cwd="src"),
            "timeout": lambda check, b: check.update(timeoutSeconds=7),
            "the default timeout": lambda check, b: b.update(checkTimeoutSeconds=19),
            "prerequisites": lambda check, b: check.update(prerequisites=["always"]),
            "the profile": lambda check, b: check.update(environmentProfile="default"),
            "the profile's environment": lambda check, b: (check.update(environmentProfile="default"),
                                                           b["profiles"]["default"]["environment"].update(X="1")),
            "the binding's environment": lambda check, b: b["environment"].update(MQ_EXTRA="1"),
            "the prepare steps": lambda check, b: b["prepare"].append([PY, "-c", "pass"]),
            "the hooks": lambda check, b: b.update(hooks="run"),
        }
        seen = {digest}
        for name, change in changes.items():
            with self.subTest(name):
                check, changed = copy.deepcopy(full), copy.deepcopy(binding)
                change(check, changed)
                found = queue.check_definition(check, changed)
                self.assertNotIn(found, seen)
                seen.add(found)
        # Its reasons say why it was selected, not how it runs.
        self.assertEqual(queue.check_definition({**full, "reasons": ["other"]}, binding), digest)

def listed_entry(cid: str, how: str, path: str, *files: str, **more: object) -> dict:
    """A catalogue check that lists its files: the probe, and ``files``."""
    return {"id": cid, "argv": [PY, "tools/probe.py", cid, how, path], "cwd": ".", "reasons": [cid], "prerequisites": [],
            "files": ["tools/probe.py", *files], **more}


class SealedRunTests(MergeQueueTestCase):
    """A check that lists its files runs in a repository holding only those, and its pass stands until one changes."""

    keep_adopters = True

    DOCS = {"docs/needed.txt": "needed\n", "docs/other.txt": "other\n"}

    candidate_with = CarriedBaseMoveTests.candidate_with
    moved = CarriedBaseMoveTests.moved
    base_files = CarriedBaseMoveTests.base_files
    base_git = CarriedBaseMoveTests.base_git
    runs = CarriedBaseMoveTests.runs
    carried = CarriedBaseMoveTests.carried
    merged = CarriedBaseMoveTests.merged
    hand_off = ReusedCheckTests.hand_off
    recorded = ReusedCheckTests.recorded
    named_runs = CheckVisibilityTests.named_runs
    queue_facts = ReusedCheckTests.queue_facts
    pool = staticmethod(ReusedCheckTests.pool)
    run_checks_command = ReusedCheckTests.run_checks_command

    def setUp(self) -> None:
        super().setUp()
        # Sealed folders of this case's own, so it sees no other's.
        self.sealed = Path(tempfile.mkdtemp(prefix="sealed-parent-")).resolve()
        self.addCleanup(shutil.rmtree, self.sealed, True)
        self.patched = None

    def folders(self) -> list[str]:
        return sorted(folder.name.removeprefix(queue.SEALED_PREFIX) for folder in self.sealed.glob(f"{queue.SEALED_PREFIX}*"))

    def listing(self, catalogue: list[dict], *, integration: bool = True, files: dict[str, str] | None = None,
                selection: dict | None = None, **changes: object) -> Adopter:
        """An adopter whose base holds ``files`` and whose catalogue is ``catalogue``, in a delivery with an integration
        step unless told otherwise."""
        if self.patched is not None:
            # A kept adopter outlives this case, so it is never built in the folder this case removes.
            self.patched.stop()
        adopter = self.adopter({"selection": {"lead": True, "catalogue": catalogue, **(selection or {})}, "alwaysRun": [],
                                "postSync": [], **changes})
        adopter.advance_base({**self.DOCS, **(files or {})})
        if integration:
            state = state_tool.read_state(adopter.state)
            state_tool.patch(adopter.state, writer="lead", version=state["version"], assignments={
                "/meta/integration": {"base": "main", "target": "trunk", "remote": "origin"}})
        # Only from here on: the class keeps the adopters it builds past this case.
        self.patched = mock.patch.object(queue.tempfile, "gettempdir", lambda: str(self.sealed))
        self.patched.start()
        self.addCleanup(self.patched.stop)
        return adopter

    def run_here(self, adopter: Adopter, head: str, *checks: str, sealed: bool = True) -> dict[str, dict]:
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            records = queue.run_checks(adopter.lane, remote="origin", base="main", head=head, checks=list(checks), sealed=sealed)
        self.said = said.getvalue()
        return {record["check"]: record for record in records}

    def rebind(self, adopter: Adopter, change: Callable[[dict], None]) -> Callable[[], str]:
        """A base commit that changes the binding."""
        def move() -> str:
            binding = copy.deepcopy(adopter.binding)
            change(binding)
            return adopter.advance_base({".agents/orchestration.json": json.dumps(binding, indent=2) + "\n"})
        return move

    def rows(self, adopter: Adopter, name: str = "feature") -> dict[str, dict]:
        return {row["id"]: row for row in adopter.item(name)["checks"]}

    def assertSealedRows(self, adopter: Adopter, rows: dict[str, dict], binding: dict | None = None) -> None:
        binding = binding or adopter.binding
        for check in binding["selection"]["catalogue"]:
            if check["id"] in rows:
                self.assertEqual((rows[check["id"]].get("sealed"), rows[check["id"]].get("definition")),
                                 (True, queue.check_definition(check, binding)), rows[check["id"]])

    # -- what a sealed run holds ---------------------------------------------

    def test_a_listed_check_finds_only_its_files_however_it_looks_and_an_ordinary_one_finds_them_all(self) -> None:
        needed = "docs/needed.txt"
        ways = ("open", "child", "git", "object", "folder")
        catalogue = [
            *(listed_entry(f"without-{how}", how, needed, "docs/other.txt") for how in ways),
            *(listed_entry(f"with-{how}", how, needed, needed) for how in ways),
            # The main checkout, which holds workRoot, holds the file too: a search of the parent folders finds nothing.
            listed_entry("parents", "parents", needed, "docs/other.txt"),
            # Two listed checks in one run: each finds the file only the other's list has absent.
            listed_entry("others-file", "open", "docs/other.txt", needed),
            listed_entry("own-file", "open", "docs/other.txt", "docs/other.txt"),
            listed_entry("modes", "modes", "docs", "docs/**"),
            {key: value for key, value in listed_entry("ordinary", "git", needed).items() if key != "files"}]
        adopter = self.listing(catalogue, workRoot=".work", files={".gitignore": ".work/\n"})
        (adopter.lane / "docs").mkdir(exist_ok=True)
        run("checkout", "--quiet", "-b", "feature", "origin/main", cwd=adopter.lane)
        (adopter.lane / "docs/run.sh").write_text("#!/bin/sh\n")
        (adopter.lane / "docs/run.sh").chmod(0o755)
        (adopter.lane / "docs/link").symlink_to("needed.txt")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "modes", cwd=adopter.lane)
        head = run("rev-parse", "HEAD", cwd=adopter.lane)
        records = self.run_here(adopter, head, *(check["id"] for check in catalogue))
        self.assertTrue((adopter.lane / needed).is_file())
        self.assertEqual({name for name, record in records.items() if record["result"] == "passed"},
                         {*(f"with-{how}" for how in ways), "own-file", "modes", "ordinary"})
        self.assertEqual({name for name, record in records.items() if "sealed" not in record}, {"ordinary"})
        self.assertTrue(all(record["sealed"] is True for name, record in records.items() if name != "ordinary"))
        # Each finds the file itself missing, and its log says how it ran and names it.
        for how in ("open", "child", "git"):
            words = Path(records[f"without-{how}"]["log"]).read_text()
            self.assertIn(f"without-{how} ran with only the files it lists, 2 of ", words)
            self.assertIn(f"Its output names {needed}, which its list leaves out.", words)
            self.assertIn(f"without-{how} ran with only the files it lists", self.said)
        # It leaves nothing behind.
        self.assertEqual(self.folders(), [])
        # Without --sealed the same check runs whole, and its record says nothing of its list.
        whole = self.run_here(adopter, head, "without-open", sealed=False)["without-open"]
        self.assertEqual((whole["result"], "sealed" in whole), ("passed", False))
        self.assertEqual(whole["definition"], records["without-open"]["definition"])

    def test_run_checks_takes_sealed_on_its_command_line(self) -> None:
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/other.txt")])
        head = adopter.tip("main")
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        environment = {**os.environ, "TMPDIR": str(self.sealed)}
        code, [record], said = self.run_checks_command(adopter.lane, "--head", head, "--checks", "a", "--sealed",
                                                       env=environment)
        self.assertEqual((code, record["result"], record["sealed"]), (1, "failed", True))
        self.assertIn(b"a ran with only the files it lists", said)
        code, [record], _ = self.run_checks_command(adopter.lane, "--head", head, "--checks", "a", env=environment)
        self.assertEqual((code, record["result"], "sealed" in record), (0, "passed", False))

    def test_a_run_whose_folder_would_sit_in_a_checkout_is_refused(self) -> None:
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt")])
        head = adopter.tip("main")
        linked = self.directory / "linked"
        run("worktree", "add", "--detach", "--quiet", str(linked), "origin/main", cwd=adopter.lane)
        for checkout, inside in ((adopter.lane, adopter.lane / "deep" / "tmp"), (linked, linked / "deep" / "tmp"),
                                 (linked, linked)):
            with self.subTest(inside=inside):
                inside.mkdir(parents=True, exist_ok=True)
                before = sorted(inside.iterdir())
                with mock.patch.object(queue.tempfile, "gettempdir", lambda: str(inside)), self.assertRaises(queue.Stop) as stopped:
                    self.run_here(adopter, head, "a")
                self.assertEqual(stopped.exception.reason, "binding_invalid")
                self.assertIn(f"inside the checkout {checkout}", stopped.exception.detail)
                self.assertEqual(sorted(inside.iterdir()), before)
        self.assertEqual(self.runs(adopter), {})

    def test_a_prepare_step_runs_with_only_the_listed_files_too(self) -> None:
        setup = [PY, "tools/probe.py", "prep", "open", "docs/setup.txt"]
        adopter = self.listing([listed_entry("short", "open", "docs/needed.txt", "docs/needed.txt"),
                                listed_entry("enough", "open", "docs/needed.txt", "docs/needed.txt", "docs/setup.txt")],
                               files={"docs/setup.txt": "setup\n"}, prepare=[setup])
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        records = self.run_here(adopter, adopter.tip("main"), "short", "enough")
        self.assertEqual({name: record["result"] for name, record in records.items()},
                         {"short": "failed", "enough": "passed"})
        words = Path(records["short"]["log"]).read_text()
        self.assertIn(f"prepare {PY} failed, so short didn't start", words)
        self.assertIn("Its output names docs/setup.txt, which its list leaves out.", words)
        # The whole checkout and each sealed one were prepared apart, and only one check started.
        self.assertEqual(self.runs(adopter), {"prep": 3, "enough": 1})

    def test_a_run_refuses_a_list_it_cannot_hold_and_a_check_that_changes_a_tracked_file(self) -> None:
        adopter = self.listing([listed_entry("nothing", "open", "x", **{"files": ["no/such/**", "nor.txt"]}),
                                listed_entry("sub", "open", "docs/needed.txt", "docs/needed.txt", "vendor/**"),
                                listed_entry("writes", "write", "docs/needed.txt", "docs/needed.txt"),
                                listed_entry("makes", "write", "docs/made.txt", "docs/needed.txt"),
                                listed_entry("breaks-git", "remove", ".git/HEAD", "docs/needed.txt"),
                                listed_entry("dies", "write-and-die", "docs/needed.txt", "docs/needed.txt"),
                                listed_entry("elsewhere", "open", "x", "docs/needed.txt", cwd="src")])
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "--detach", "origin/main", cwd=adopter.lane)
        run("update-index", "--add", "--cacheinfo", f"160000,{adopter.tip('main')},vendor/lib", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "a submodule", cwd=adopter.lane)
        head = run("rev-parse", "HEAD", cwd=adopter.lane)
        for name, reason, words, paths in (
            ("nothing", "selection_invalid", f"{head} holds none of them: no/such/**, nor.txt", []),
            ("sub", "selection_invalid", "sub lists vendor/lib, a submodule", ["vendor/lib"]),
            ("writes", "dirty_checkout", "writes changed tracked files in the repository it ran in", ["docs/needed.txt"]),
            ("breaks-git", "dirty_checkout", "breaks-git changed git's own files in the repository it ran in", []),
        ):
            with self.subTest(name), self.assertRaises(queue.Stop) as stopped:
                self.run_here(adopter, head, name)
            self.assertEqual((stopped.exception.reason, stopped.exception.paths), (reason, paths))
            self.assertIn(words, stopped.exception.detail)
        # A new file is no tracked one; a run a signal ended says nothing by what it left; and a check whose folder holds no listed file fails, saying so.
        records = self.run_here(adopter, head, "makes", "dies", "elsewhere")
        self.assertEqual({name: record["result"] for name, record in records.items()},
                         {"makes": "passed", "dies": "failed", "elsewhere": "failed"})
        self.assertIn("elsewhere runs in src, where it lists no file", Path(records["elsewhere"]["log"]).read_text())

    def test_a_sealed_runs_report_is_read_as_a_whole_runs_is(self) -> None:
        report = json.dumps({"version": "check-failures/1", "failures": [{"id": "suite.test_a"}],
                             "totals": {"ran": 2, "failed": 1, "skipped": 0}})
        check = {"id": "reports", "argv": [PY, "tools/check.py", "reports", "--says-always", report, "FAIL: other"],
                 "cwd": ".", "reasons": ["r"], "prerequisites": [], "files": ["tools/check.py"],
                 "report": {"path": "reports/reports.json", "format": "check-failures/1"}}
        adopter = self.listing([check], files={".gitignore": "reports/\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        record = self.run_here(adopter, adopter.tip("main"), "reports")["reports"]
        self.assertEqual((record["result"], record["failures"]), ("failed", ["suite.test_a"]))

    def test_a_sealed_run_never_reads_a_report_its_list_holds_as_its_own(self) -> None:
        stale = json.dumps({"version": "check-failures/1", "failures": [{"id": "suite.stale"}],
                            "totals": {"ran": 1, "failed": 1, "skipped": 0}})
        check = listed_entry("a", "open", "absent.txt", "reports/**",
                             report={"path": "reports/a.json", "format": "check-failures/1"})
        adopter = self.listing([check], files={"reports/a.json": stale})
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        with self.assertRaises(queue.Stop) as stopped:
            self.run_here(adopter, adopter.tip("main"), "a")
        self.assertEqual((stopped.exception.reason, stopped.exception.paths), ("dirty_checkout", ["reports/a.json"]))
        # Nor when a prepare step fails, so the check never starts.
        self.fresh()
        adopter = self.listing([check], files={"reports/a.json": stale, "docs/setup.txt": "setup\n"},
                               prepare=[[PY, "tools/probe.py", "prep", "open", "docs/setup.txt"]])
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        record = self.run_here(adopter, adopter.tip("main"), "a")["a"]
        self.assertEqual(record["result"], "failed")
        self.assertNotIn("suite.stale", json.dumps(record))

    def test_a_sealed_run_of_named_tests_runs_only_those(self) -> None:
        argv = [PY, "tools/check.py", "suite", "--named", "reports/suite.json", "test_one", "pass"]
        check = {"id": "suite", "argv": argv, "cwd": ".", "reasons": ["r"], "prerequisites": [], "files": ["tools/check.py"],
                 "namedTests": [*argv, "{ids}"], "report": {"path": "reports/suite.json", "format": "check-failures/1"}}
        adopter = self.listing([check], files={".gitignore": "reports/\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        [record] = queue.run_checks(adopter.lane, remote="origin", base="main", head=adopter.tip("main"), checks=["suite"],
                                    tests=["test_one", "test_two"], sealed=True)
        self.assertEqual((record["result"], record["only"], record["sealed"]), ("passed", ["test_one", "test_two"], True))
        self.assertEqual(self.named_runs(adopter), ["named test_one test_two"])

    def test_a_run_clears_the_folders_ended_runs_left_and_leaves_a_running_ones(self) -> None:
        adopter = self.listing([listed_entry("held", "hold", "docs/needed.txt", "docs/needed.txt"),
                                listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt")])
        head = adopter.tip("main")
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        ended = subprocess.Popen([PY, "-c", "pass"])
        ended.wait()
        ours = queue.process_started(os.getpid())
        for name, owner in (("dead", {"pid": ended.pid, "pidStarted": ours}),
                            ("reused-pid", {"pid": os.getpid(), "pidStarted": "Thu Jan  1 00:00:00 1970"}),
                            ("live", {"pid": os.getpid(), "pidStarted": ours}),
                            ("live-unread-start", {"pid": os.getpid(), "pidStarted": None}), ("no-owner", None)):
            folder = self.sealed / f"{queue.SEALED_PREFIX}{name}"
            folder.mkdir()
            if owner is not None:
                (folder / queue.SUITE_OWNER).write_text(json.dumps(owner))
        hold, holding = Path(f"{adopter.log}.hold"), Path(f"{adopter.log}.holding")
        hold.write_text("")
        self.addCleanup(hold.unlink, missing_ok=True)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            first = pool.submit(queue.run_checks, adopter.lane, remote="origin", base="main", head=head, checks=["held"],
                                sealed=True, now_why="the test runs two at once")
            deadline = time.monotonic() + 60
            while not (holding.exists() and holding.read_text()) and time.monotonic() < deadline and not first.done():
                time.sleep(0.05)
            try:
                running = Path(holding.read_text())
                self.assertEqual(self.run_here(adopter, head, "a")["a"]["result"], "passed")
                self.assertTrue((running / "docs/needed.txt").is_file())
                self.assertEqual(json.loads((running.parent / queue.SUITE_OWNER).read_text()),
                                 {"pid": os.getpid(), "pidStarted": ours})
            finally:
                hold.unlink()
            [record] = first.result(60)
        self.assertEqual(record["result"], "passed")
        self.assertEqual(self.folders(), ["live", "live-unread-start", "no-owner"])

    # -- in the queue --------------------------------------------------------

    def test_a_failure_names_the_file_the_candidate_added_and_the_queue_passes_it_once_listed(self) -> None:
        # The check opens what docs/wants.txt names; later.txt is listed before any commit holds it.
        catalogue = [listed_entry("wants", "wants", "-", "docs/wants.txt", "docs/needed.txt", "docs/later.txt")]
        files = {"docs/wants.txt": "docs/needed.txt\n"}
        readers = [{"paths": ["src/**"], "checks": ["wants"]}, {"paths": ["notes/**"], "checks": ["another"]}]
        catalogue.append(check_entry("another"))
        adopter = self.listing(catalogue, files=files, selection={"readers": readers})
        self.candidate_with(adopter, ["wants"], {"docs/wants.txt": "docs/needed.txt\nsrc/new.txt\n", "src/new.txt": "new\n",
                                                 "notes/unread.txt": "x\n"})
        stopped = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertIn("wants ran with only the files it lists, 3 of ", stopped["stop"]["detail"])
        self.assertIn("Its output names src/new.txt, which its list leaves out.", stopped["stop"]["detail"])
        self.assertIn("The candidate adds or changes src/new.txt, which its readers name and its list leaves out.",
                      stopped["stop"]["detail"])
        # A lane's own run says the same.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        self.run_here(adopter, adopter.item("feature")["head"], "wants")
        self.assertIn("The candidate adds or changes src/new.txt, which its readers name", self.said)
        row = self.rows(adopter)["wants"]
        self.assertEqual((row["state"], row["sealed"]), ("failed", True))
        self.assertIn("src/new.txt", (adopter.state / row["log"]).read_text())
        [finished] = journaled(adopter, "base.rerun.finished")
        self.assertEqual((finished["data"]["verdict"], [entry["result"] for entry in finished["data"]["results"]]),
                         ("candidate_failed", ["passed"]))
        self.assertEqual({check["id"]: check.get("sealed") for check in stopped["checks"]}, {"wants": True, "another": None})
        # The file its list already names, added by the candidate, is there.
        self.candidate_with(adopter, ["wants"], {"docs/wants.txt": "docs/later.txt\n", "docs/later.txt": "later\n"}, name="next")
        self.merged(self.run_queue(adopter, "next"))

    def test_a_batch_seals_its_listed_checks_and_stops_only_the_member_whose_file_the_list_leaves_out(self) -> None:
        adopter = self.listing([listed_entry("wants", "wants", "-", "docs/wants.txt", "docs/needed.txt"), check_entry("ordinary")],
                               files={"docs/wants.txt": "docs/needed.txt\n"})
        self.candidate_with(adopter, ["wants", "ordinary"], {"src/first.txt": "first\n"}, name="first")
        self.candidate_with(adopter, ["wants", "ordinary"], {"docs/wants.txt": "src/new.txt\n", "src/new.txt": "new\n"},
                            name="second")
        results = {result.document()["candidate"]: result.document()
                   for result in adopter.runner().run_command("batch", ["first", "second"])}
        self.assertEqual({name: result["outcome"] for name, result in results.items()},
                         {"first": "merged", "second": "stopped"})
        self.assertIn("Its output names src/new.txt, which its list leaves out.", results["second"]["stop"]["detail"])
        rows = self.rows(adopter, "first")
        self.assertSealedRows(adopter, {"wants": rows["wants"]})
        self.assertNotIn("sealed", rows["ordinary"])

    def test_extending_a_list_on_the_base_reaches_a_candidate_already_selected(self) -> None:
        catalogue = [listed_entry("a", "open", "docs/needed.txt", "docs/other.txt")]
        gains = {key: value for key, value in listed_entry("gains", "open", "docs/needed.txt").items() if key != "files"}
        adopter = self.listing([*catalogue, gains])
        self.candidate_with(adopter, ["a", "gains"])

        def listing_more(binding: dict) -> None:
            first, second = binding["selection"]["catalogue"]
            first["files"].append("docs/needed.txt")
            second["files"] = ["tools/probe.py", "docs/needed.txt"]

        self.rebind(adopter, listing_more)()
        self.merged(self.run_queue(adopter, "feature"))
        self.assertEqual(self.runs(adopter), {"a": 1, "gains": 1})
        now_binding = copy.deepcopy(adopter.binding)
        listing_more(now_binding)
        self.assertEqual({row.get("definition") for row in self.rows(adopter).values()},
                         {queue.check_definition(check, now_binding) for check in now_binding["selection"]["catalogue"]})
        # One the catalogue no longer has keeps no list: it runs whole.
        self.candidate_with(adopter, ["a"], {"src/next.txt": "next\n"}, name="next")
        self.rebind(adopter, lambda binding: binding["selection"].update(catalogue=[check_entry("b")]))()
        self.merged(self.run_queue(adopter, "next"))
        self.assertNotIn("sealed", self.rows(adopter, "next")["a"])

    def test_a_base_that_fails_a_listed_check_the_same_way_reads_as_broken(self) -> None:
        # The whole base would pass it: only a sealed re-run finds the file missing there too.
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/other.txt")])
        self.candidate_with(adopter, ["a"])
        stopped = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertIn("Its output names docs/needed.txt, which its list leaves out.", stopped["stop"]["detail"])
        self.assertEqual(self.runs(adopter), {"a": 2})
        # So does a program the base holds and the list leaves out.
        self.fresh()
        adopter = self.listing([{**listed_entry("a", "open", "x"), "argv": ["./tools/probe.py"], "files": ["docs/**"]}])
        self.candidate_with(adopter, ["a"])
        stopped = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertIn("Its output names tools/probe.py, which its list leaves out.", stopped["stop"]["detail"])

    def test_a_listed_check_whose_program_its_list_leaves_out_fails_and_names_it(self) -> None:
        program = {**listed_entry("a", "open", "x", "docs/needed.txt"), "argv": ["./tools/probe.py"], "files": ["docs/**"]}
        adopter = self.listing([program])
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        runner = adopter.runner()
        runner.load()
        checkout = runner.checkout(adopter.tip("main"), "base")
        self.addCleanup(runner.remove_checkouts)
        completed = runner.run_one(runner.catalogue()["a"], checkout, queue.Context({}))
        self.assertEqual((completed.returncode, completed.timed_out), (127, False))
        self.assertIn("Its output names tools/probe.py, which its list leaves out.", completed.stderr)
        # Found from the check's own folder, and for a prepare step too. A bare name is looked for on PATH alone, so one a
        # file at the root shares could not start.
        for name, argv, cwd, prepare, code in (("cwd", ["../tools/probe.py"], "docs", [], 127),
                                               ("prepare", [PY, "-c", "pass"], ".", [["./tools/probe.py"]], 127),
                                               ("bare", ["no-such-tool-xyz"], ".", [], None)):
            with self.subTest(name):
                runner._held[runner.commits[checkout]] = [*runner.held(runner.commits[checkout]),
                                                          ("100755", "0" * 40, "no-such-tool-xyz")]
                runner.binding = {**runner.binding, "prepare": prepare}
                ran = runner.run_one({**program, "argv": argv, "cwd": cwd}, checkout, queue.Context({}))
                self.assertEqual((ran.returncode, ran.timed_out), (code, False))

    def test_a_listed_check_whose_program_the_machine_lacks_says_nothing_of_the_base(self) -> None:
        for name, argv, prepare in (("the check", ["no-such-tool-xyz"], []), ("prepare", [PY, "-c", "pass"], [["tools/absent"]])):
            with self.subTest(name):
                self.fresh()
                adopter = self.listing([{**listed_entry("a", "open", "x"), "argv": argv}])
                self.candidate_with(adopter, ["a"])
                runner = adopter.runner()
                runner.load()
                # The step is missing in the sealed run alone, so the whole checkout is prepared as before.
                real = queue.Runner.run_prepared

                def preparing(runner, *more):
                    runner.binding = {**runner.binding, "prepare": prepare}
                    try:
                        return real(runner, *more)
                    finally:
                        runner.binding = {**runner.binding, "prepare": []}

                with mock.patch.object(queue.Runner, "run_prepared", preparing):
                    stopped = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
                self.assertFalse(stopped["stop"]["queueStopped"])
                [finished] = journaled(adopter, "base.rerun.finished")
                self.assertEqual([entry["result"] for entry in finished["data"]["results"]], ["not_started"])

    def test_the_queue_clears_what_ended_runs_left_and_refuses_a_list_before_any_check_starts(self) -> None:
        adopter = self.listing([check_entry("first"), listed_entry("nothing", "open", "x", **{"files": ["no/such/**"]})])
        ended = subprocess.Popen([PY, "-c", "pass"])
        ended.wait()
        left = self.sealed / f"{queue.SEALED_PREFIX}dead"
        left.mkdir()
        (left / queue.SUITE_OWNER).write_text(json.dumps({"pid": ended.pid, "pidStarted": None}))
        self.candidate_with(adopter, ["first", "nothing"])
        self.assertStopped(self.run_queue(adopter, "feature"), "selection_invalid")
        self.assertEqual((self.folders(), self.runs(adopter)), ([], {}))

    def test_a_base_that_holds_none_of_a_checks_files_is_not_judged_by_it(self) -> None:
        adopter = self.listing([listed_entry("a", "open", "gone.txt", **{"files": ["new/**"], "argv": [PY, "new/check.py"]})])
        self.candidate_with(adopter, ["a"], {"new/check.py": "raise SystemExit(1)\n"})
        # The check's own file is the candidate's, so nothing is re-run unless the argv names a file the base has.
        runner = adopter.runner()
        runner.load()
        checkout = runner.checkout(adopter.tip("main"), "base")
        self.addCleanup(runner.remove_checkouts)
        check = runner.catalogue()["a"]
        self.assertTrue(runner.seals(check))
        self.assertFalse(runner.base_prerequisites_pass(check, {"a": check}, checkout, queue.Context({})))
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")

    # What one base move does to each check that lists what it touches; `outside` lists none of it.
    PATHS = {"added": ("docs/added.txt",), "changed": ("docs/changed.txt",), "removed": ("docs/removed.txt",),
             "from": ("docs/from.txt",), "to": ("docs/to.txt",), "folder": ("docs/deep/**",), "outside": ()}

    def path_catalogue(self, **more: object) -> list[dict]:
        return [listed_entry(name, "open", "src/lib.txt", "src/lib.txt", *files, parallelSafe=True, **more)
                for name, files in self.PATHS.items()]

    def path_adopter(self, catalogue: list[dict], **options: object) -> Adopter:
        # Every path that moves is one nothing reads, as the binding says: a listed path that moves still counts.
        return self.listing(catalogue, selection={"unread": ["docs/**"]}, parallelChecks=4, files={
            "docs/changed.txt": "one\n", "docs/removed.txt": "removed\n", "docs/from.txt": "moved\n" * 20,
            "docs/deep/a.txt": "a\n"}, **options)

    def path_move(self, adopter: Adopter) -> Callable[[], str]:
        def write() -> str:
            for relative, text in (("docs/added.txt", "added\n"), ("docs/changed.txt", "two\n"), ("docs/deep/er/b.txt", "b\n")):
                adopter.write(adopter.lane, relative, text)
            return "."

        move = self.base_git(adopter, ["rm", "--quiet", "docs/removed.txt"], ["mv", "docs/from.txt", "docs/to.txt"],
                             ["add", "--all"])

        def moving() -> str:
            run("fetch", "--quiet", "origin", cwd=adopter.lane)
            run("checkout", "--quiet", "-B", "base-work", "origin/main", cwd=adopter.lane)
            write()
            run("add", "--all", cwd=adopter.lane)
            run("commit", "--quiet", "-m", "write", cwd=adopter.lane)
            run("push", "--quiet", "origin", "base-work:main", cwd=adopter.lane)
            return move()
        return moving

    def test_a_base_move_runs_again_each_check_that_lists_a_path_it_touched_and_carries_the_rest(self) -> None:
        # Its list holds what every sync writes again, which no base commit shows.
        catalogue = [*self.path_catalogue(), listed_entry("synced", "open", "src/lib.txt", "src/lib.txt", "notes/**")]
        adopter = self.path_adopter(catalogue, postSync=[{"argv": [PY, "tools/fingerprint.py", "{baseHead}"],
                                                          "paths": ["notes/fingerprint.txt"]}])
        self.candidate_with(adopter, [check["id"] for check in catalogue])
        real, planned = queue.Runner.carry_plan, []

        def planning(runner, subject):
            plan = real(runner, subject)
            planned.append(sorted(plan["checks"]) if plan else None)
            return plan

        with mock.patch.object(queue.Runner, "carry_plan", planning):
            results, _ = self.moved(adopter, self.path_move(adopter))
        self.merged(results)
        # The plan sees only the base's own paths, so the check step is what runs `synced` again.
        self.assertEqual([plan for plan in planned if plan], [["outside", "synced"]])
        self.assertEqual(self.runs(adopter), {**{name: 2 for name in (*self.PATHS, "synced")}, "outside": 1})
        [carried] = self.carried(adopter)
        self.assertEqual(carried["data"]["checks"], ["outside"])
        # The carried row keeps what its run was, beside those that ran.
        self.assertSealedRows(adopter, self.rows(adopter))

    def test_a_lanes_sealed_record_is_reused_until_a_path_it_lists_changes_whatever_a_grant_or_unread_says(self) -> None:
        adopter = self.path_adopter(self.path_catalogue())
        head = adopter.lane_commit("feature", {"src/feature.txt": "feature\n"})
        self.hand_off(adopter, "feature", head, evidence=[self.recorded(adopter, name, head, sealed=True) for name in self.PATHS])
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=head, checks=list(self.PATHS),
                                 reason="the lead's reason", repo=adopter.operator, base_head=adopter.tip("main"),
                                 reuse=list(self.PATHS), why="the lane ran them")
        self.path_move(adopter)()
        results = self.run_queue(adopter, "feature")
        self.merged(results)
        self.assertEqual(self.runs(adopter), {name: 1 for name in self.PATHS if name != "outside"})
        rows = self.rows(adopter)
        self.assertEqual({name for name, row in rows.items() if row["state"] == "reused"}, {"outside"})
        self.assertSealedRows(adopter, rows)
        [entry] = [entry for result in results for entry in result.document()["checks"] if entry["state"] == "reused"]
        self.assertEqual((entry["id"], entry["sealed"]), ("outside", True))
        for result in results:
            Draft202012Validator(schema("merge-queue-result")).validate(result.document())
        notes = [note for result in results for note in result.document()["notes"]]
        self.assertTrue([note for note in notes if note.startswith("changed was run, not reused")
                         and "it lists docs/changed.txt, which changed since the lane's run" in note], notes)

    @staticmethod
    def rebound(binding: dict) -> None:
        """What a base move changes in the binding: one check's command, another's timeout and another's list, and a new
        check beside them."""
        checks = {check["id"]: check for check in binding["selection"]["catalogue"]}
        checks["command"]["argv"].append("--more")
        checks["timeout"]["timeoutSeconds"] = 19
        checks["list"]["files"].append("docs/other.txt")
        binding["selection"]["catalogue"].append(check_entry("another"))

    BOUND = ("command", "timeout", "list", "binding", "untouched")

    def bound_adopter(self) -> Adopter:
        return self.listing([listed_entry(name, "open", "docs/needed.txt", "docs/needed.txt",
                                          *([".agents/*"] if name == "binding" else []), parallelSafe=True)
                             for name in self.BOUND], parallelChecks=4)

    def test_a_binding_change_runs_again_only_the_checks_it_changes_or_that_list_the_binding(self) -> None:
        again = {"command", "timeout", "list", "binding"}
        with self.subTest("carried"):
            adopter = self.bound_adopter()
            self.candidate_with(adopter, list(self.BOUND))
            results, _ = self.moved(adopter, self.rebind(adopter, self.rebound))
            self.merged(results)
            self.assertEqual(self.runs(adopter), {name: 2 if name in again else 1 for name in self.BOUND})
        with self.subTest("a lane's record"):
            adopter = self.bound_adopter()
            head = adopter.lane_commit("feature", {"src/feature.txt": "feature\n"})
            self.hand_off(adopter, "feature", head, evidence=[self.recorded(adopter, name, head, sealed=True)
                                                              for name in self.BOUND])
            run("fetch", "--quiet", "origin", cwd=adopter.operator)
            state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=head, checks=list(self.BOUND),
                                     reason="r", repo=adopter.operator, base_head=adopter.tip("main"))
            self.rebind(adopter, self.rebound)()
            self.merged(self.run_queue(adopter, "feature"))
            self.assertEqual(self.runs(adopter), {name: 1 for name in again})

    def test_a_change_to_prepare_runs_every_listed_check_again(self) -> None:
        def preparing(binding: dict) -> None:
            binding["prepare"] = [[PY, "-c", "pass"]]

        catalogue = [listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt")]
        with self.subTest("carried"):
            adopter = self.listing(catalogue)
            self.candidate_with(adopter, ["a"])
            results, _ = self.moved(adopter, self.rebind(adopter, preparing))
            self.merged(results)
            self.assertEqual((self.runs(adopter), self.carried(adopter)), ({"a": 2}, []))
        with self.subTest("a lane's record"):
            adopter = self.listing(catalogue)
            head = adopter.lane_commit("feature", {"src/feature.txt": "feature\n"})
            record = self.recorded(adopter, "a", head, sealed=True)
            self.rebind(adopter, preparing)()
            run("fetch", "--quiet", "origin", cwd=adopter.operator)
            runner = adopter.runner()
            runner.load()
            [reason] = runner.applies(record, runner.catalogue()["a"], runner.tree("refs/merge-queue/base"), runner.binding, None)
            self.assertEqual(reason, "its definition changed since the lane's run")

    def test_a_sealed_pass_carries_over_a_move_that_shares_a_changed_file_its_list_leaves_out(self) -> None:
        lines = [f"line {number}\n" for number in range(12)]
        catalogue = [listed_entry("sealed", "open", "docs/needed.txt", "docs/needed.txt"),
                     listed_entry("reads", "open", "docs/shared.txt", "docs/shared.txt"), check_entry("whole")]
        # Nothing reads the shared file, so only the overlap itself keeps the whole pass from carrying.
        adopter = self.listing(catalogue, files={"docs/shared.txt": "".join(lines)}, selection={"unread": ["docs/**"]})
        self.candidate_with(adopter, ["sealed", "reads", "whole"], {"docs/shared.txt": "".join(["top\n", *lines])})
        results, _ = self.moved(adopter, self.base_files(adopter, {"docs/shared.txt": "".join([*lines, "end\n"])}))
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"sealed": 1, "reads": 2, "whole": 2})
        [carried] = self.carried(adopter)
        self.assertEqual(carried["data"]["checks"], ["sealed"])
        [note] = [note for result in results for note in result.document()["notes"] if note.startswith("Carried sealed")]
        self.assertIn("changed nothing it reads; ran again: ", note)

    def test_a_row_is_carried_by_its_list_only_when_it_says_it_ran_sealed_and_under_which_definition(self) -> None:
        catalogue = [listed_entry(name, "open", "docs/needed.txt", "docs/needed.txt") for name in ("sealed", "undefined", "whole")]
        adopter = self.listing(catalogue)
        self.candidate_with(adopter, ["sealed", "undefined", "whole"])

        def rewriting() -> str:
            drop = {"sealed": (), "undefined": ("definition",), "whole": ("definition", "sealed")}
            state = state_tool.read_state(adopter.state)
            rows = [{key: value for key, value in row.items() if key not in drop[row["id"]]}
                    for row in adopter.item("feature")["checks"]]
            state_tool.patch(adopter.state, writer="runner", version=state["version"],
                             selector="queue[subject=feature]", changes={"checks": rows})
            return adopter.advance_base({"src/elsewhere.txt": "x\n"})

        results, _ = self.moved(adopter, rewriting)
        self.merged(results)
        self.assertEqual(self.runs(adopter), {"sealed": 1, "undefined": 2, "whole": 2})

    def test_a_sealed_record_stands_only_for_a_sealed_run_and_a_whole_one_for_a_whole_run(self) -> None:
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt")])
        head = adopter.tip("main")
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        runner = adopter.runner()
        runner.load()
        self.assertTrue(runner.sealing)
        check, tree = runner.catalogue()["a"], runner.tree(head)
        whole = self.recorded(adopter, "a", head)
        for sealing, record, words in ((True, whole, "it ran in a whole checkout"), (True, {**whole, "sealed": True}, None),
                                       (False, whole, None), (False, {**whole, "sealed": True}, "it ran with only the files it lists")):
            with self.subTest(sealing=sealing, sealed="sealed" in record):
                runner.sealing = sealing
                reasons = runner.applies(record, check, tree, runner.binding, runner.run_facts(check, adopter.operator, queue.Context({})))
                self.assertEqual(len(reasons), 0 if words is None else 1, reasons)
                self.assertTrue(all(reason.startswith(words or "") for reason in reasons), reasons)

    def test_a_base_move_that_changes_a_sealed_checks_definition_plans_no_carry_of_it(self) -> None:
        # The check step refuses it too; a plan that carried it would spare the candidate a retry it owes.
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt")])
        runner = adopter.runner()
        runner.load()
        row = {"id": "a", "sealed": True, "definition": queue.check_definition(runner.catalogue()["a"], runner.binding)}
        for changed, moved, stands in (({}, ["src/x.txt"], True), ({}, ["docs/needed.txt"], False), ({"id": "gone"}, [], False),
                                       ({"definition": "sha256:" + "0" * 64}, [], False), ({"definition": None}, [], False)):
            with self.subTest(changed=changed, moved=moved):
                self.assertIs(runner.sealed_stands({**row, **changed}, moved), stands)

    def test_a_stopped_runs_sealed_pass_is_kept_and_reused_as_one(self) -> None:
        catalogue = [listed_entry("a", "open", "docs/needed.txt", "docs/needed.txt"), check_entry("b", "--flaky-once", "test_b")]
        adopter = self.listing(catalogue)
        self.candidate_with(adopter, ["a", "b"])
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        [kept] = adopter.item("feature")["stoppedRun"]["checks"]
        self.assertSealedRows(adopter, {"a": kept})
        StoppedRunReuseTests.requeue(adopter)
        results = self.run_queue(adopter, "feature")
        self.merged(results)
        self.assertEqual(self.runs(adopter)["a"], 1)
        rows = self.rows(adopter)
        self.assertEqual((rows["a"]["state"], "sealed" in rows["b"], "definition" in rows["b"]), ("reused", False, False))
        self.assertSealedRows(adopter, {"a": rows["a"]})
        entries = {entry["id"]: entry.get("sealed") for result in results for entry in result.document()["checks"]}
        self.assertEqual(entries, {"a": True, "b": None})

    def test_a_record_with_no_integration_step_runs_a_listed_check_whole_and_reuses_nothing_by_its_list(self) -> None:
        adopter = self.listing([listed_entry("a", "open", "docs/needed.txt", "docs/other.txt")], integration=False)
        self.candidate_with(adopter, ["a"])
        results, _ = self.moved(adopter, self.base_files(adopter, {"src/elsewhere.txt": "x\n"}))
        self.merged(results)
        # It opened a file its list leaves out, and ran again though the move touched none it lists.
        self.assertEqual((self.runs(adopter), self.carried(adopter)), ({"a": 2}, []))
        self.assertTrue({"sealed", "definition"}.isdisjoint(self.rows(adopter)["a"]))
        runner = adopter.runner()
        before = adopter.tip("main")
        record = self.recorded(adopter, "a", before)
        adopter.advance_base({"src/more.txt": "x\n"})
        runner.load()
        [reason] = runner.applies(record, runner.catalogue()["a"], runner.tree("refs/merge-queue/base"), runner.binding, None)
        self.assertIn("its read set is unknown", reason)

    # -- the binding ---------------------------------------------------------

    def test_a_list_is_refused_where_a_run_could_not_hold_to_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        listed = listed_entry("a", "open", "x", "docs/**", inFullHealth=True)
        binding["selection"] = {"lead": True, "catalogue": [listed, check_entry("b")]}
        self.assertEqual(queue.binding_errors(binding), [])

        def entry(**changes: object) -> Callable[[dict], None]:
            return lambda changed: changed["selection"]["catalogue"][0].update(changes)

        def later(changed: dict) -> None:
            changed["selection"]["catalogue"][1]["prerequisites"] = ["a"]

        def profiled(changed: dict) -> None:
            changed["profiles"]["tree"] = {"environment": {"TREE": "{treeSha}"}}
            changed["selection"]["catalogue"][0]["environmentProfile"] = "tree"

        for name, change, words in (
            ("prerequisites", entry(prerequisites=["b"]), "a: a check that lists its files takes no prerequisites"),
            ("diff scope", entry(scope="diff"), "a: a check that lists its files can't have a diff scope"),
            ("tree", entry(argv=[PY, "{treeSha}"]), "can't use {treeSha}"),
            ("tree in namedTests", entry(namedTests=[PY, "{treeSha}", "{ids}"],
                                         report={"path": "r.json", "format": "check-failures/1"}), "can't use {treeSha}"),
            ("scope file", entry(argv=[PY, "{scopeFile}"], scope="diff"), "can't use {scopeFile}"),
            ("tree in its profile", profiled, "can't use {treeSha}"),
            ("tree in prepare", lambda changed: changed.update(prepare=[["x", "{treeSha}"]]), "can't use {treeSha}"),
            ("a dependant", later, "b: names a as a prerequisite, and a lists its files"),
            ("empty", entry(files=[]), "a: files lists nothing"),
            ("alwaysRun", lambda changed: changed["alwaysRun"].append({**check_entry("c"), "files": ["x"]}),
             "/alwaysRun: c: files belongs to a catalogue check"),
            ("fallback", lambda changed: changed["fallback"].append({**check_entry("c"), "inFullHealth": True}),
             "/fallback: c: inFullHealth belongs to a catalogue check"),
        ):
            with self.subTest(name):
                changed = copy.deepcopy(binding)
                change(changed)
                errors = queue.binding_errors(changed)
                self.assertTrue([error for error in errors if words in error], errors)
        # A run's own selection is held to it too, and select takes a listed check from the catalogue alone.
        self.assertTrue([problem for problem in queue.selection_errors([listed, check_entry("c", prerequisites=["a"])], binding, None)
                         if "names a as a prerequisite" in problem])
        self.assertTrue([problem for problem in state_tool.lead_selection_errors(
            [listed, check_entry("c", prerequisites=["a"])], binding) if "names a as a prerequisite" in problem])
        for check in ({**listed, "files": ["other/**"]}, {**listed, "id": "own"}, {**check_entry("a")}):
            problems = state_tool.lead_selection_errors([check], binding)
            self.assertTrue([problem for problem in problems if "files are listed in the catalogue" in problem], problems)
        self.assertEqual(state_tool.lead_selection_errors([listed], binding), [])

    def test_a_list_is_part_of_the_definition_and_a_check_without_one_digests_as_before(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            binding = Adopter(Path(temporary)).binding
        plain = check_entry("a")
        described = {"id": "a", "argv": plain["argv"], "cwd": ".", "prerequisites": [], "timeoutSeconds": 20,
                     "environmentProfile": None, "profileEnvironment": {}, "environment": binding["environment"],
                     "prepare": [], "hooks": "bypass"}
        text = json.dumps(described, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        self.assertEqual(queue.check_definition({**plain, "inFullHealth": True}, binding),
                         "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest())
        self.assertEqual(len({queue.check_definition(check, binding) for check in
                              (plain, {**plain, "files": ["a"]}, {**plain, "files": ["a", "b"]})}), 3)

    def test_an_evidence_entry_says_sealed_only_as_true(self) -> None:
        entry = {"check": "a", "definition": "sha256:" + "0" * 64, "head": "0" * 40, "tree": "0" * 40, "result": "passed"}
        self.assertEqual(state_tool.evidence_errors([{**entry, "sealed": True}]), [])
        for value in (False, "yes", 1):
            self.assertEqual(state_tool.evidence_errors([{**entry, "sealed": value}]), ["a: sealed is true, or left out"])

    def test_the_paths_an_output_names_are_found_as_written_from_the_cwd_and_in_full(self) -> None:
        held = {"docs/a.txt", "web/lib/b.ts", "web/c.ts", "with space/d e.txt", "docs/deep/f.txt", "Makefile"}
        root = Path("/private/tmp/sealed/checkout")
        for output, found in (
            ("open 'docs/a.txt': no such file", ["docs/a.txt"]), ("see ./docs/a.txt.", ["docs/a.txt"]),
            ("HEAD:docs/a.txt", ["docs/a.txt"]), ("lib/b.ts:12:4 error", ["web/lib/b.ts"]), ("../docs/a.txt", ["docs/a.txt"]),
            (f"{root}/docs/a.txt and /tmp/sealed/checkout/web/c.ts", ["docs/a.txt", "web/c.ts"]),
            (f"file://{root}/docs/a.txt", ["docs/a.txt"]), ("no with space/d e.txt", ["with space/d e.txt"]),
            (f"no folder {root}/docs", ["docs/"]), ("no docs/deep here", ["docs/deep/"]), ("the docs say", []),
            ("/elsewhere/docs/a.txt", []), ("mydocs/a.txt", []), ("make: Makefile", ["Makefile"]),
        ):
            with self.subTest(output):
                self.assertEqual(queue.named_paths(output, held, "web", root), found)

    def test_the_guide_says_what_a_sealed_run_holds_and_what_it_cannot_show(self) -> None:
        guide = " ".join((SCRIPTS.parent / "references" / "orchestration-guide.md").read_text(encoding="utf-8").split())
        for phrase in (
            "A check may list the files it needs in its catalogue entry's `files`",
            "A pass in a whole checkout never stands for a sealed run, nor a sealed pass for a whole one.",
            "Neither `selection.unread`, a `readers` entry nor a lead's grant excuses a path the list matches.",
            "A check that polices a folder passes on the files its list names there",
            "Extend the list in the base's binding, with the file's exact path when the file is new",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, guide)


class SlotDoingTests(MergeQueueTestCase):
    """A queue command's merge slot files say what it holds or waits for the slot to do: a candidate's check, then its
    merge, or a release."""

    run_quietly = True

    def holder(self, adopter: Adopter) -> dict | None:
        return state_tool.slot_holder(state_tool.merge_slot_path(adopter.operator, "main"))

    def test_a_run_holds_the_slot_for_its_candidates_check_then_says_it_is_merging_it(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        at_merge: list = []
        merging: list = []
        original = queue.delivery_state.slot_doing

        def noted(lock: Path, doing: dict) -> None:
            original(lock, doing)
            merging.append(self.holder(adopter))

        with mock.patch.object(queue.delivery_state, "slot_doing", noted):
            results = self.run_queue(adopter, "feature", seams={"before_merge": lambda runner, subject:
                                                                 at_merge.append(self.holder(adopter))})
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(at_merge[0]["doing"], {"what": "check", "subject": "feature"})
        self.assertEqual([said["doing"] for said in merging], [{"what": "merge", "subject": "feature"}])
        self.assertEqual(merging[0]["pid"], os.getpid())
        self.assertIsNone(self.holder(adopter))

    def test_a_release_holds_the_slot_for_a_release(self) -> None:
        adopter = self.adopter()
        head = adopter.lane_commit("feature", {"src/app.txt": "elsewhere\n"})
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        held: list = []
        original = queue.delivery_state.merge_slot

        def noted(*args, **kwargs):
            held.append(kwargs.get("doing"))
            return original(*args, **kwargs)

        with mock.patch.object(queue.delivery_state, "merge_slot", noted):
            document = adopter.runner().run_command("release", [head], "operator")[0].document()
        self.assertEqual(document["stop"]["reason"], "ref_not_on_base")
        self.assertEqual(held, [{"what": "release"}])

    def test_a_queue_waiting_for_a_held_slot_says_in_its_waiter_file_which_check_it_waits_to_run(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        ready, release = self.directory / "held", self.directory / "release"
        holder = subprocess.Popen([PY, "-B", "-c", HOLD_SLOT, str(SCRIPTS), str(adopter.operator), "main", "Delivery C",
                                   str(ready), str(release)])
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait(30)))
        deadline = time.monotonic() + 30
        while not ready.exists():
            self.assertIsNone(holder.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        lock = state_tool.merge_slot_path(adopter.operator, "main")
        results: list = []
        turn = threading.Thread(target=lambda: results.extend(self.run_queue(adopter, "feature", slot_wait=30)))
        turn.start()
        try:
            while not state_tool.slot_parties(lock)["waiters"] and time.monotonic() < deadline:
                time.sleep(0.02)
            parties = state_tool.slot_parties(lock)
            self.assertEqual(parties["holder"]["delivery"], "Delivery C")
            self.assertNotIn("doing", parties["holder"])
            [waiter] = parties["waiters"]
            self.assertEqual((waiter["pid"], waiter["doing"]), (os.getpid(), {"what": "check", "subject": "feature"}))
        finally:
            release.write_text("")
            turn.join(120)
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(state_tool.slot_parties(lock), {"holder": None, "waiters": []})

    def test_each_queue_command_says_what_it_holds_the_slot_for(self) -> None:
        self.assertEqual({command: queue.slot_doing(command, ["a", "b"]) for command in ("run", "batch", "check", "merge",
                                                                                         "release", "run-checks")},
                         {"run": {"what": "check", "subject": "a"}, "batch": {"what": "check", "subject": "a"},
                          "check": {"what": "check", "subject": "a"}, "merge": {"what": "merge", "subject": "a"},
                          "release": {"what": "release"}, "run-checks": None})
        self.assertIsNone(queue.slot_doing("run", []))

    def test_a_holder_file_whose_process_is_gone_holds_nothing_and_a_waiter_is_told_once(self) -> None:
        adopter = self.adopter()
        lock = state_tool.merge_slot_path(adopter.operator, "main")
        gone = subprocess.Popen([PY, "-c", "pass"])
        gone.wait()
        lock.parent.mkdir(parents=True, exist_ok=True)
        (lock.parent / "main.holder").write_text(json.dumps({"delivery": "Delivery C", "pid": gone.pid, "since": "x"}))
        self.assertEqual(state_tool.slot_parties(lock), {"holder": None, "waiters": []})
        ready, release = self.directory / "held", self.directory / "release"
        holder = subprocess.Popen([PY, "-B", "-c", HOLD_SLOT, str(SCRIPTS), str(adopter.operator), "main", "Delivery C",
                                   str(ready), str(release)])
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait(30)))
        deadline = time.monotonic() + 30
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        told: list = []
        # Three tries within the wait, then past it: the command is told once, its waiter file already written.
        ticks = iter([0, 0, 0, 0])
        with self.assertRaises(state_tool.StateError) as raised:
            with state_tool.merge_slot(adopter.operator, "main", delivery="Fixture delivery", timeout=1,
                                       on_wait=lambda taken: told.append(state_tool.slot_parties(lock)["waiters"]),
                                       sleep=lambda seconds: None, clock=lambda: next(ticks, 5)):
                pass
        self.assertEqual(raised.exception.code, "slot_held")
        self.assertEqual(len(told), 1)
        self.assertEqual([waiter["pid"] for waiter in told[0]], [os.getpid()])
        # Taking the slot once the holder lets go tells it once more, holding now and no longer waiting.
        told.clear()
        ticks = iter([0, 0])

        def let_go(seconds: float) -> None:
            release.write_text("")
            holder.wait(30)

        with state_tool.merge_slot(adopter.operator, "main", delivery="Fixture delivery", timeout=1, sleep=let_go,
                                   clock=lambda: next(ticks, 0), on_wait=lambda taken: told.append((taken, state_tool.slot_parties(lock)))):
            pass
        self.assertEqual([(taken, (said["holder"] or {}).get("pid")) for taken, said in told],
                         [(False, holder.pid), (True, os.getpid())])
        self.assertEqual(told[1][1]["waiters"], [])

    def test_a_doing_outside_the_six_is_refused_before_the_slot_is_taken(self) -> None:
        adopter = self.adopter()
        lock = state_tool.merge_slot_path(adopter.operator, "main")
        for doing in ({"what": "deploy"}, {"what": "check", "subject": 7}):
            with self.subTest(doing=doing):
                with self.assertRaises(state_tool.StateError) as raised:
                    with state_tool.merge_slot(adopter.operator, "main", delivery="Delivery C", timeout=0, doing=doing):
                        pass
                self.assertEqual(raised.exception.code, "slot_doing_invalid")
                self.assertIsNone(state_tool.slot_holder(lock))


if __name__ == "__main__":
    unittest.main()


class LeadSelectionTests(MergeQueueTestCase):
    """Under a binding that enables it, the lead's checks for a candidate's reviewed head replace the provider's answer."""

    keep_adopters = True

    LEAD = {"selection": {"lead": True}}

    def select(self, adopter: Adopter, subject: str, checks: list[dict], reason: str = "only the parser changed",
               *, head: str | None = None, binding: dict | None = None) -> dict:
        return state_tool.select_checks(adopter.state, subject, binding=binding or adopter.binding,
                                        head=head or adopter.item(subject)["head"], checks=checks, reason=reason)

    def checked(self, results: list) -> dict:
        return next(result.document() for result in results if result.document()["subcommand"] in ("check", "batch")
                    and result.document()["selection"] is not None)

    def ran(self, adopter: Adopter) -> list[str]:
        return [line.split()[1] for line in adopter.log_lines() if line.startswith("check ")]

    def test_the_lead_selection_and_always_run_are_the_checks_and_no_provider_runs(self) -> None:
        adopter = self.adopter(self.LEAD)
        head = self.candidate(adopter)
        self.select(adopter, "feature", [check_entry("focused")])
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        selection = self.checked(results)["selection"]
        self.assertEqual(selection["checks"], ["focused", "always"])
        self.assertEqual((selection["providers"], selection["fallbackReasons"], selection["widened"]), ([], [], False))
        self.assertEqual(selection["lead"]["members"][0]["subject"], "feature")
        self.assertEqual(selection["lead"]["members"][0]["head"], head)
        self.assertEqual(selection["lead"]["members"][0]["reason"], "only the parser changed")
        self.assertEqual(selection["lead"]["members"][0]["checks"], ["focused"])
        self.assertTrue(any("selected by the lead" in note for note in self.checked(results)["notes"]))
        self.assertEqual(sorted(self.ran(adopter)), ["always", "focused"])
        self.assertEqual(adopter.item("feature")["checkSelection"],
                         {"by": "lead", "head": head, "reason": "only the parser changed"})
        stats = state_tool.delivery_stats(state_tool.read_state(adopter.state), state_tool.read_journal(adopter.state))
        self.assertEqual(stats["feature"]["checksSelectedBy"], "lead")
        kinds = [entry["kind"] for entry in state_tool.read_journal(adopter.state)]
        self.assertIn("check.selected", kinds)

    def test_without_a_selection_the_provider_selects_and_the_row_says_so(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        selection = self.checked(results)["selection"]
        self.assertNotIn("lead", selection)
        self.assertIn("unit", selection["checks"])
        self.assertEqual(selection["providers"][0]["outcome"], "selected")
        self.assertEqual(adopter.item("feature")["checkSelection"], {"by": "provider"})

    def test_without_a_selection_a_candidate_widened_to_the_fallback_names_it_on_its_row(self) -> None:
        adopter = self.adopter({**self.LEAD, "provider": None})
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        selection = self.checked(results)["selection"]
        fallback = [check["id"] for check in adopter.binding["fallback"]]
        self.assertTrue(selection["widened"])
        self.assertEqual(adopter.item("feature")["checkSelection"], {"by": "provider", "fallback": fallback})
        # A provider that widened its own answer added no fallback, so the row doesn't say it runs one.
        self.fresh()
        adopter = self.adopter(self.LEAD, mode="widened")
        self.candidate(adopter)
        selection = self.checked(self.run_queue(adopter, "feature"))["selection"]
        self.assertEqual((selection["widened"], selection["fallbackReasons"]), (True, []))
        self.assertNotIn("fallback", selection["checks"])
        self.assertEqual(adopter.item("feature")["checkSelection"], {"by": "provider"})
        # Without lead selection the row says nothing, as before.
        self.fresh()
        adopter = self.adopter({"provider": None})
        self.candidate(adopter)
        self.run_queue(adopter, "feature")
        self.assertNotIn("checkSelection", adopter.item("feature"))

    def test_a_selection_made_at_another_head_is_void(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter)
        self.select(adopter, "feature", [check_entry("focused")])
        newer = adopter.lane_commit("feature", {"src/app.txt": "app three\n"})
        adopter.lead_set("feature", head=newer)
        results = self.run_queue(adopter, "feature")
        document = self.checked(results)
        self.assertNotIn("lead", document["selection"])
        self.assertIn("unit", document["selection"]["checks"])
        self.assertNotIn("focused", self.ran(adopter))
        self.assertTrue(any("is void" in note for note in document["notes"]), document["notes"])
        self.assertEqual(adopter.item("feature")["checkSelection"], {"by": "provider"})

    def test_a_binding_that_does_not_enable_it_ignores_the_selection(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        self.select(adopter, "feature", [check_entry("focused")], binding={**adopter.binding, **self.LEAD})
        results = self.run_queue(adopter, "feature")
        document = self.checked(results)
        self.assertNotIn("lead", document["selection"])
        self.assertNotIn("focused", self.ran(adopter))
        self.assertTrue(any("does not set selection.lead" in note for note in document["notes"]), document["notes"])
        # An adopter without the option gains nothing new on its rows.
        self.assertNotIn("checkSelection", adopter.item("feature"))

    def test_a_lead_s_checks_and_always_run_never_share_a_report_file(self) -> None:
        adopter = self.adopter(self.LEAD)
        checkout = adopter.operator
        always = check_entry("always", report={"path": "reports/always.xml", "format": "junit"})
        mine = check_entry("focused", report={"path": "reports/focused.xml", "format": "junit"})
        self.assertEqual(queue.selection_errors([mine, always], adopter.binding, check_cwd=checkout), [])
        clash = check_entry("focused", cwd="reports", report={"path": "always.xml", "format": "junit"})
        self.assertEqual(queue.selection_errors([clash, always], adopter.binding, check_cwd=checkout),
                         ["focused and always: their reports are one file, reports/always.xml; give each check a "
                          "report of its own"])
        # The state tool takes a lead's check that declares a report, and the queue runs it as selected.
        self.candidate(adopter)
        self.select(adopter, "feature", [mine])
        self.assertEqual(adopter.item("feature")["leadSelection"]["checks"][0]["report"], mine["report"])

    def test_a_lead_selected_check_failing_on_the_base_too_stops_the_queue_as_base_broken(self) -> None:
        adopter = self.adopter(self.LEAD)
        adopter.advance_base({"src/app.txt": "FAIL on base\n", "gen/generated.txt": "FAIL on base\nlib one\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.select(adopter, "feature", [check_entry("focused", "src/app.txt")])
        document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertTrue(document["stop"]["queueStopped"])
        self.assertIn("focused", document["stop"]["detail"])

    # A base whose binding keeps a catalogue, so it says which lead checks it has; "fresh" is only the candidate's.
    KNOWN = {"selection": {"lead": True, "catalogue": [check_entry("known", "--implicit")]}}
    FRESH = check_entry("fresh", "--always-fail")

    def known_binding(self, adopter: Adopter, *also: dict) -> dict:
        """The candidate's binding: the base's, its catalogue grown by the checks the candidate adds."""
        selection = adopter.binding["selection"]
        return {**adopter.binding, "selection": {**selection, "catalogue": [*selection["catalogue"], *also]}}

    def reruns(self, adopter: Adopter, subject: str = "feature") -> list[tuple[str, list[dict]]]:
        return [(entry["data"]["verdict"], entry["data"]["results"])
                for entry in journaled(adopter, "base.rerun.finished", subject)]

    def test_a_failing_check_the_base_s_binding_lacks_is_not_run_on_the_base_and_the_queue_goes_on(self) -> None:
        adopter = self.adopter(self.KNOWN)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.select(adopter, "feature", [self.FRESH], binding=self.known_binding(adopter, self.FRESH))
        made = []
        checkout = queue.Runner.checkout

        def recorded(runner, head, name, *args, **kwargs):
            made.append(name)
            return checkout(runner, head, name, *args, **kwargs)

        with mock.patch.object(queue.Runner, "checkout", recorded):
            document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("fresh", document["stop"]["detail"])
        # With nothing left to run there, no base checkout is made, so no prepare step runs on the base.
        self.assertTrue(made, made)
        self.assertNotIn("base-rerun", made)
        # Recorded as not on the base, and run nothing there: the candidate's own run is its only one.
        self.assertEqual(self.reruns(adopter), [("not_on_base", [{"check": "fresh", "result": "not_on_base"}])])
        self.assertEqual(self.ran(adopter).count("fresh"), 1)
        self.assertEqual(journaled(adopter, "base.broken"), [])
        [started] = journaled(adopter, "base.rerun.started", "feature")
        self.assertEqual(started["data"]["checks"], ["fresh"])
        # The queue is free: the next candidate merges.
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="next")
        self.assertEqual(self.run_queue(adopter, "next")[-1].document()["outcome"], "merged")

    def test_a_failing_always_run_or_fallback_check_the_base_fails_too_is_a_broken_base(self) -> None:
        # Each is the base's own binding's and never one of the lead's checks, so a catalogue that doesn't list it
        # never makes it "not on the base".
        failing = check_entry("always", "--always-fail", environmentProfile="default")
        for name, changes, select in (("alwaysRun", {**self.KNOWN, "alwaysRun": [failing]}, True),
                                      ("fallback", {**self.KNOWN, "provider": None,
                                                    "fallback": [check_entry("fallback", "--always-fail")]}, False)):
            with self.subTest(name):
                self.fresh()
                adopter = self.adopter(changes)
                self.candidate(adopter, {"src/lib.txt": "lib two\n"})
                if select:
                    self.select(adopter, "feature", [check_entry("known", "--implicit")])
                document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
                self.assertTrue(document["stop"]["queueStopped"])
                [(verdict, results)] = self.reruns(adopter)
                self.assertEqual(verdict, "base_broken")
                self.assertNotIn("not_on_base", [result["result"] for result in results])
                self.assertEqual(len(journaled(adopter, "base.broken")), 1)
        # Nor can the lead's selection carry one of those ids from a candidate's catalogue past the re-run: the
        # queue refuses it before any check runs.
        for name, check in (("alwaysRun", failing), ("fallback", check_entry("fallback", "--always-fail"))):
            with self.subTest(f"a lead's {name} id"):
                self.fresh()
                adopter = self.adopter({**self.KNOWN, name: [check]})
                self.candidate(adopter, {"src/lib.txt": "lib two\n"})
                self.select(adopter, "feature", [check], binding={**self.known_binding(adopter, check), name: []})
                document = self.assertStopped(self.run_queue(adopter, "feature"), "selection_invalid")
                self.assertIn(f"{check['id']}: reuses the id of a binding check", document["stop"]["detail"])
                self.assertEqual((journaled(adopter, "base.rerun.started"), self.ran(adopter)), ([], []))

    def test_a_check_not_on_the_base_beside_one_the_base_fails_is_a_broken_base(self) -> None:
        adopter = self.adopter({"selection": {"lead": True, "catalogue": [check_entry("known", "--always-fail")]}})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.select(adopter, "feature", [self.FRESH, check_entry("known", "--always-fail")],
                    binding=self.known_binding(adopter, self.FRESH))
        self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        [(verdict, results)] = self.reruns(adopter)
        self.assertEqual(verdict, "base_broken")
        self.assertEqual([(result["check"], result["result"]) for result in results],
                         [("fresh", "not_on_base"), ("known", "failed")])
        self.assertEqual(self.ran(adopter).count("fresh"), 1)

    def test_a_check_not_on_the_base_beside_one_the_base_passes_is_the_candidate_s_failure(self) -> None:
        adopter = self.adopter(self.KNOWN)
        self.candidate(adopter, {"src/app.txt": "FAIL in the candidate\n"})
        self.select(adopter, "feature", [self.FRESH, check_entry("known", "--implicit")],
                    binding=self.known_binding(adopter, self.FRESH))
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        [(verdict, results)] = self.reruns(adopter)
        self.assertEqual(verdict, "candidate_failed")
        self.assertEqual([(result["check"], result["result"]) for result in results],
                         [("fresh", "not_on_base"), ("known", "passed")])
        self.assertEqual(journaled(adopter, "base.broken"), [])

    def test_a_check_not_on_the_base_beside_one_the_base_fails_only_as_known_is_the_candidate_s_failure(self) -> None:
        # A known failure on the base is a judgement, as a pass is: the verdict is the candidate's, not not_on_base.
        known = check_entry("known", "--fails-listed")
        adopter = self.adopter({"selection": {"lead": True, "catalogue": [known]}, "checkOutput": FAILURE_OUTPUT})
        base = adopter.advance_base({"notes/known.txt": "test_known\n"})
        adopter.lead_write(lambda state: state_tool.patch(adopter.state, writer="lead", version=state["version"], changes={
            "knownFailures": [{"baseHead": base, "check": "known", "tests": ["test_known"], "repair": "FIX-1",
                               "reason": "the base fails it"}]}))
        self.candidate(adopter, {"notes/known.txt": "test_known\ntest_new\n"})
        self.select(adopter, "feature", [self.FRESH, known], binding=self.known_binding(adopter, self.FRESH))
        document = self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        self.assertFalse(document["stop"]["queueStopped"])
        [(verdict, results)] = self.reruns(adopter)
        self.assertEqual(verdict, "candidate_failed")
        self.assertEqual([(result["check"], result["result"]) for result in results],
                         [("fresh", "not_on_base"), ("known", "known")])

    def test_a_batch_member_failing_a_check_the_base_lacks_stops_alone_and_the_rest_go_on(self) -> None:
        adopter = self.adopter(self.KNOWN)
        fresh = check_entry("fresh", "--implicit")
        self.candidate(adopter, {"src/app.txt": "FAIL in the first\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        self.select(adopter, "first", [fresh], binding=self.known_binding(adopter, fresh))
        self.select(adopter, "second", [check_entry("known", "--implicit")])
        self.batch(adopter, "first", "second")
        self.assertEqual([entry["data"]["reason"] for entry in journaled(adopter, "candidate.stopped", "first")],
                         ["check_failed"])
        self.assertEqual(adopter.item("second")["stage"], "merged")
        self.assertEqual(self.reruns(adopter, "first"), [("not_on_base", [{"check": "fresh", "result": "not_on_base"}])])
        self.assertEqual(journaled(adopter, "base.broken"), [])

    def test_a_selection_the_binding_no_longer_admits_stops_the_candidate(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter)
        # Recorded under a binding without that alwaysRun check; the repository's binding has one of that id.
        self.select(adopter, "feature", [check_entry("always")], binding={**adopter.binding, "alwaysRun": []})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "selection_invalid")
        self.assertIn("always", document["stop"]["detail"])
        self.assertFalse(document["stop"]["queueStopped"])

    def batch(self, adopter: Adopter, *subjects: str) -> list:
        return adopter.runner().run_command("batch", list(subjects))

    def test_a_batch_runs_the_union_of_its_members_selections(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        self.select(adopter, "first", [check_entry("shared"), check_entry("lib")], "lib only")
        self.select(adopter, "second", [check_entry("shared"), check_entry("extra")], "extra only")
        results = self.batch(adopter, "first", "second")
        self.assertEqual({result.document()["outcome"] for result in results}, {"merged"})
        selection = self.checked(results)["selection"]
        self.assertEqual(selection["checks"], ["shared", "lib", "extra", "always"])
        self.assertEqual([member["subject"] for member in selection["lead"]["members"]], ["first", "second"])
        self.assertEqual(self.ran(adopter).count("shared"), 1)
        self.assertNotIn("unit", self.ran(adopter))
        self.assertEqual(adopter.item("second")["checkSelection"]["reason"], "extra only")

    def test_a_batch_member_without_a_selection_sends_the_whole_batch_to_the_provider(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/app.txt": "app two\n"}, name="second")
        self.select(adopter, "first", [check_entry("lib")], "lib only")
        results = self.batch(adopter, "first", "second")
        self.assertEqual({result.document()["outcome"] for result in results}, {"merged"})
        document = self.checked(results)
        self.assertNotIn("lead", document["selection"])
        self.assertIn("unit", document["selection"]["checks"])
        self.assertNotIn("lib", self.ran(adopter))
        self.assertTrue(any("second has no lead selection" in note for note in document["notes"]), document["notes"])
        self.assertEqual(adopter.item("first")["checkSelection"], {"by": "provider"})

    def test_batch_members_that_define_one_check_differently_are_refused(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        self.select(adopter, "first", [check_entry("shared")])
        self.select(adopter, "second", [check_entry("shared", "src/extra.txt")])
        results = self.batch(adopter, "first", "second")
        reasons = {result.document()["stop"]["reason"] for result in results if result.document()["stop"]}
        self.assertIn("selection_invalid", reasons)
        self.assertNotEqual(adopter.item("first")["stage"], "merged")

    def test_batch_members_whose_check_differs_only_in_reasons_or_title_batch_together(self) -> None:
        adopter = self.adopter(self.LEAD)
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="second")
        self.select(adopter, "first", [check_entry("shared", title="The first's title")])
        self.select(adopter, "second", [{**check_entry("shared", title="The second's title"), "reasons": ["its own words"]}])
        results = self.batch(adopter, "first", "second")
        self.assertEqual({result.document()["outcome"] for result in results}, {"merged"})
        self.assertEqual(self.ran(adopter).count("shared"), 1)
        for subject in ("first", "second"):
            row = next(check for check in adopter.item(subject)["checks"] if check["id"] == "shared")
            self.assertEqual(row["title"], "The first's title", subject)

    def lead_checks(self, adopter: Adopter, first: dict, second: dict) -> list[dict]:
        """The batch's checks for two members' selections, as the runner settles them."""
        runner = adopter.runner()
        self.addCleanup(shutil.rmtree, runner._bootstrap_hooks, True)
        runner.binding = adopter.binding
        return runner.lead_checks([{"subject": "first", "checks": [first]}, {"subject": "second", "checks": [second]}],
                                  adopter.operator)

    def test_a_batched_check_is_one_by_what_it_runs_and_keeps_the_first_members_reasons_and_title(self) -> None:
        adopter = self.adopter(self.LEAD)
        first = check_entry("shared", title="The first's title")
        for name, second in (("reasons", {**first, "reasons": ["its own words"]}),
                             ("title", {**first, "title": "The second's title"}),
                             ("both", {**first, "reasons": ["its own words"], "title": "Another"})):
            with self.subTest(name):
                [chosen] = self.lead_checks(adopter, first, second)
                self.assertEqual((chosen["reasons"], chosen["title"]), (first["reasons"], first["title"]))
        for name, second in (("argv", {**first, "argv": [*first["argv"], "src/extra.txt"]}),
                             ("timeout", {**first, "timeoutSeconds": 5})):
            with self.subTest(name):
                with self.assertRaises(queue.Stop) as refused:
                    self.lead_checks(adopter, first, second)
                self.assertEqual(refused.exception.reason, "selection_invalid")
                self.assertIn("define shared differently", refused.exception.detail)

    def select_on_the_command_line(self, adopter: Adopter, subject: str, checks: list[dict]) -> dict:
        binding = adopter.root / "binding.json"
        binding.write_text(json.dumps(adopter.binding), encoding="utf-8")
        completed = subprocess.run(
            [PY, "-B", str(SCRIPTS / "delivery_state.py"), "--dir", str(adopter.state), "select", "--subject", subject,
             "--binding", str(binding), "--head", adopter.item(subject)["head"], "--checks", json.dumps(checks),
             "--reason", "the lead's reason", "--repo", str(adopter.operator), "--base-head", "b" * 40],
            capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    def test_select_warns_when_another_queued_selection_runs_the_same_check_id_differently(self) -> None:
        adopter = self.adopter(self.LEAD)
        adopter.enqueue("first", "1" * 40)
        adopter.enqueue("second", "2" * 40)
        first = check_entry("shared", title="The first's title")
        self.select_on_the_command_line(adopter, "first", [first])
        # Reasons and title alone do not change what runs: no warning.
        quiet = self.select_on_the_command_line(adopter, "second", [{**first, "reasons": ["its own"], "title": "Other"}])
        self.assertEqual(quiet["warnings"], [])
        warned = self.select_on_the_command_line(adopter, "second", [{**first, "timeoutSeconds": 5}])
        [warning] = warned["warnings"]
        self.assertIn("first's queued selection runs shared differently", warning)
        self.assertIn("selection_invalid", warning)
        # The selection is still recorded.
        self.assertEqual(adopter.item("second")["leadSelection"]["checks"][0]["timeoutSeconds"], 5)
        # A selection on a row that is not queued can't batch with it, so it says nothing.
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], selector="queue[subject=first]",
                         changes={"stage": "stopped"})
        self.assertEqual(self.select_on_the_command_line(adopter, "second", [{**first, "timeoutSeconds": 7}])["warnings"], [])


class CheckCatalogueQueueTests(MergeQueueTestCase):
    """A selection by catalogue id runs as one by full entries, and a base re-run is recorded with the head it checked."""

    def catalogue_adopter(self) -> Adopter:
        return self.adopter({"selection": {
            "lead": True,
            "catalogue": [check_entry("focused", "src/app.txt"), check_entry("guard", prerequisites=["guard-setup"]),
                          check_entry("guard-setup"), check_entry("lib", "src/lib.txt"),
                          check_entry("suite", "--fail-with", "test_app")],
            "guards": ["guard"],
        }})

    def ran(self, adopter: Adopter) -> list[str]:
        return [line.split()[1] for line in adopter.log_lines() if line.startswith("check ")]

    def select_tool(self, adopter: Adopter, subject: str, checks: str) -> dict:
        """select on the command line, from the operator's checkout, after it fetched the base."""
        run("fetch", "--quiet", "origin", cwd=adopter.operator)
        binding = adopter.root / "binding.json"
        binding.write_text(json.dumps(adopter.binding), encoding="utf-8")
        completed = subprocess.run(
            [PY, "-B", str(SCRIPTS / "delivery_state.py"), "--dir", str(adopter.state), "select", "--subject", subject,
             "--binding", str(binding), "--head", adopter.item(subject)["head"], "--checks", checks,
             "--reason", "the lead's reason", "--repo", str(adopter.operator)],
            capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    def test_the_queue_runs_a_selection_by_ids_the_same_as_one_by_full_entries(self) -> None:
        adopter = self.catalogue_adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        result = self.select_tool(adopter, "feature", "focused")
        self.assertEqual(result["item"]["leadSelection"]["checks"],
                         [check_entry("focused", "src/app.txt"), check_entry("guard-setup"),
                          check_entry("guard", prerequisites=["guard-setup"])])
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        selection = next(r.document() for r in results if r.document()["selection"] is not None)["selection"]
        self.assertEqual(selection["checks"], ["focused", "guard-setup", "guard", "always"])
        self.assertEqual(selection["lead"]["members"][0]["checks"], ["focused", "guard-setup", "guard"])
        self.assertEqual(sorted(self.ran(adopter)), ["always", "focused", "guard", "guard-setup"])

    def history(self, adopter: Adopter, seconds: dict[str, list[int]]) -> None:
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], assignments={
            "/meta/checkHistory": {"checks": {name: {"seconds": runs, "flakes": 0} for name, runs in seconds.items()},
                                   "runs": []}})

    def test_guards_start_first_then_the_longest_checks_and_a_failing_guard_ends_the_run(self) -> None:
        # The guard comes with its prerequisite; then lib, the longest by median, then focused, then always, which has
        # no history. A passing run records what it always did: every check, passed.
        adopter = self.catalogue_adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.select_tool(adopter, "feature", "focused,lib")
        # focused's latest run, its longest and its mean are all above lib's; only its median, 5, is below lib's 50.
        self.history(adopter, {"focused": [4, 5, 200], "lib": [40, 50, 60], "guard": [1]})
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(self.ran(adopter), ["guard-setup", "guard", "lib", "focused", "always"])
        checked = next(r.document() for r in results if r.document()["subcommand"] == "check")
        self.assertEqual({entry["id"]: entry["state"] for entry in checked["checks"]},
                         dict.fromkeys(["guard-setup", "guard", "lib", "focused", "always"], "passed"))
        # The selection's own order is the lead's, as before; only the start order follows role and cost.
        self.assertEqual(checked["selection"]["checks"], ["focused", "lib", "guard-setup", "guard", "always"])
        for name, parallel in (("one at a time", {}), ("in parallel", {"parallelChecks": 4})):
            with self.subTest(name):
                self.fresh()
                # A second guard, as this repository's own binding names two: the first one's failure ends the run
                # before it starts, when they run one at a time.
                catalogue = [check_entry("focused", "src/app.txt", parallelSafe=True),
                             check_entry("guard", "--always-fail", prerequisites=["guard-setup"], parallelSafe=True),
                             check_entry("guard-setup", parallelSafe=True), check_entry("lib", "src/lib.txt", parallelSafe=True),
                             check_entry("guard2")]
                adopter = self.adopter({**parallel, "alwaysRun": [check_entry("always", parallelSafe=True)],
                                        "selection": {"lead": True, "catalogue": catalogue, "guards": ["guard", "guard2"]}})
                self.candidate(adopter, {"src/app.txt": "app two\n"})
                self.select_tool(adopter, "feature", "focused,lib")
                results = self.run_queue(adopter, "feature")
                self.assertStopped(results, "base_broken")
                # Nothing but the guard and its prerequisite ran, on the candidate or on the base.
                self.assertEqual(set(self.ran(adopter)), {"guard-setup", "guard"})
                checked = next(r.document() for r in results if r.document()["subcommand"] == "check")
                states = {entry["id"]: entry["state"] for entry in checked["checks"]}
                self.assertEqual(states, {"guard-setup": "passed", "guard": "failed", "guard2": "skipped", "lib": "skipped",
                                          "focused": "skipped", "always": "skipped"})

    def test_a_selection_recorded_before_the_binding_named_a_guard_still_runs_the_guard(self) -> None:
        adopter = self.catalogue_adopter()
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        unguarded = {**adopter.binding, "selection": {**adopter.binding["selection"], "guards": []}}
        state_tool.select_checks(adopter.state, "feature", binding=unguarded, head=adopter.item("feature")["head"],
                                 checks=["focused"], reason="before the guard", repo=adopter.operator)
        self.assertEqual([check["id"] for check in adopter.item("feature")["leadSelection"]["checks"]], ["focused"])
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        document = next(r.document() for r in results if r.document()["selection"] is not None)
        # The guard brings its catalogue prerequisite with it.
        self.assertEqual(document["selection"]["checks"], ["focused", "guard-setup", "guard", "always"])
        self.assertTrue(any("added the binding's guards guard" in note for note in document["notes"]), document["notes"])
        self.assertEqual(sorted(self.ran(adopter)), ["always", "focused", "guard", "guard-setup"])

    def test_a_failing_base_rerun_is_recorded_with_its_head_and_select_warns_at_that_head(self) -> None:
        adopter = self.catalogue_adopter()
        base = adopter.advance_base({"src/app.txt": "FAIL on base\n", "gen/generated.txt": "FAIL on base\nlib one\n"})
        self.candidate(adopter, {"src/lib.txt": "lib two\n"})
        self.select_tool(adopter, "feature", "focused")
        document = self.assertStopped(self.run_queue(adopter, "feature"), "base_broken")
        self.assertIn("focused", document["stop"]["detail"])
        [entry] = state_tool.read_state(adopter.state)["meta"]["baseReruns"]
        self.assertEqual((entry["check"], entry["result"], entry["subject"]), ("focused", "failed", "feature"))
        self.assertEqual(entry["baseHead"], base)
        self.assertEqual(entry["baseHead"], adopter.tip("main"))
        self.assertNotEqual(entry["baseHead"], adopter.item("feature")["syncedHead"])
        warned = self.select_tool(adopter, "feature", "focused")
        self.assertEqual(warned["baseHead"], base)
        [warning] = warned["warnings"]
        self.assertIn("focused", warning)
        self.assertIn(base, warning)
        # A check not re-run there gives no warning, and the head is known.
        quiet = self.select_tool(adopter, "feature", "lib")
        self.assertEqual((quiet["warnings"], quiet["notes"]), ([], []))

    def test_a_passing_base_rerun_is_recorded_as_passed_and_the_list_keeps_its_bound(self) -> None:
        adopter = self.catalogue_adopter()
        filler = [{"check": "old", "baseHead": "c" * 40, "result": "failed", "subject": "old",
                   "recordedAt": "2026-11-01T00:00:00Z"}] * state_tool.BASE_RERUNS_KEPT
        current = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=current["version"], assignments={"/meta/baseReruns": filler})
        # The suite fails with the candidate's change and passes on the base, whose re-run clears it.
        self.candidate(adopter, {"src/app.txt": "app two\n"})
        self.select_tool(adopter, "feature", "suite")
        self.assertStopped(self.run_queue(adopter, "feature"), "check_failed")
        reruns = state_tool.read_state(adopter.state)["meta"]["baseReruns"]
        self.assertEqual(len(reruns), state_tool.BASE_RERUNS_KEPT)
        self.assertEqual((reruns[-1]["check"], reruns[-1]["result"], reruns[-1]["baseHead"]),
                         ("suite", "passed", adopter.tip("main")))
        self.assertEqual(reruns[-2]["check"], "old")
        quiet = self.select_tool(adopter, "feature", "suite")
        self.assertEqual((quiet["warnings"], quiet["notes"]), ([], []))

    def test_the_binding_checks_its_catalogue_guards_and_readers(self) -> None:
        binding = self.catalogue_adopter().binding
        self.assertEqual(queue.binding_errors(binding), [])
        selection = binding["selection"]
        reading = {**binding, "selection": {**selection, "readers": [{"paths": ["src/**"], "checks": ["lib"]}]}}
        self.assertEqual(queue.binding_errors(reading), [])
        self.assertTrue(Draft202012Validator(schema("orchestration-binding")).is_valid(reading))
        cases = {
            "unknown guard": ({"guards": ["missing"]}, "/selection/guards"),
            "unknown reader": ({"readers": [{"paths": ["src/**"], "checks": ["missing"]}]}, "/selection/readers/0"),
            "binding id": ({"catalogue": [*selection["catalogue"], check_entry("always")]}, "/selection/catalogue"),
            "unknown profile": ({"catalogue": [check_entry("p", environmentProfile="missing")], "guards": []},
                                "/selection/catalogue"),
            "over the ceiling": ({"catalogue": [check_entry("p", timeoutSeconds=61)], "guards": []}, "/selection/catalogue"),
            "cycle": ({"catalogue": [check_entry("a", prerequisites=["b"]), check_entry("b", prerequisites=["a"])],
                       "guards": []}, "/selection/catalogue"),
            "outside prerequisite": ({"catalogue": [check_entry("a", prerequisites=["always"])], "guards": []},
                                     "/selection/catalogue"),
        }
        # A check exactly at the ceiling is within it.
        at_ceiling = {**binding, "selection": {**selection, "catalogue": [*selection["catalogue"],
                                                                         check_entry("p", timeoutSeconds=60)]}}
        self.assertEqual(queue.binding_errors(at_ceiling), [])
        for name, (changes, where) in cases.items():
            with self.subTest(name):
                errors = queue.binding_errors({**binding, "selection": {**selection, **changes}})
                self.assertTrue(errors)
                self.assertTrue(all(error.startswith(where) for error in errors), errors)

    def test_the_binding_checks_each_declared_mapping_and_takes_one_without(self) -> None:
        binding = self.catalogue_adopter().binding
        entry = {"sources": ["web/**/*.ts"], "tests": ["web/**/*.spec.ts"], "reference": r"from '[^']*/{stem}'",
                 "definition": r"function (\w+)", "check": "web.{testStem}"}

        def errors(*entries: dict) -> list[str]:
            return queue.binding_errors({**binding, "selection": {**binding["selection"], "callers": list(entries)}})
        good = {"every placeholder": {"reference": "{stem}|{path}", "check": "{testStem}:{testPath}"},
                "a named group": {"definition": r"function (?P<name>\w+)"},
                "braces that are no placeholder": {"reference": r"x{2}y{1,3}\{stem\}\{other}\N{BULLET}",
                                                   "definition": r"(\w{2,})\{name\}"},
                "a check the catalogue lacks, which the proposal reports": {"check": "nowhere"}}
        self.assertEqual(errors(), [])
        for name, changes in good.items():
            with self.subTest(name):
                self.assertEqual(errors({**entry, **changes}), [])
        bad = {"reference doesn't compile": ({"reference": "({stem}"}, "/reference: doesn't compile"),
               "definition doesn't compile": ({"definition": "(\\w+"}, "/definition: doesn't compile"),
               "a repeat too large to compile": ({"reference": "a{99999999999999999999}"}, "/reference: doesn't compile"),
               "no group": ({"definition": r"function \w+"}, "/definition: needs exactly one group"),
               "two groups": ({"definition": r"(function) (\w+)"}, "/definition: needs exactly one group"),
               "a test's placeholder in reference": ({"reference": "{testStem}"}, "/reference: unknown placeholder {testStem}"),
               "a placeholder in definition": ({"definition": r"{stem} (\w+)"}, "/definition: unknown placeholder {stem}"),
               "a source's placeholder in check": ({"check": "web.{stem}"}, "/check: unknown placeholder {stem}"),
               "no source": ({"sources": []}, "/sources: name at least one pattern"),
               "no test": ({"tests": []}, "/tests: name at least one pattern")}
        for name, (changes, where) in bad.items():
            with self.subTest(name):
                found = errors(entry, {**entry, **changes})
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith(f"/selection/callers/1{where}"), found)
        for name, wrong in {"a missing member": {key: entry[key] for key in entry if key != "check"},
                            "an unknown member": {**entry, "language": "ts"}, "a list": {**entry, "check": ["a"]}}.items():
            with self.subTest(name):
                self.assertTrue(errors(wrong), "the schema refuses it")
        # select reads a binding with no schema check, so the state tool's own check refuses a wrong shape too.
        for wrong in ({"callers": {"sources": ["web/**"]}}, {"callers": ["x"]}, {"callers": 3}, {"callers": [{**entry, "reference": 3}]},
                      {"callers": [{**entry, "tests": "web"}]}):
            with self.subTest(wrong=wrong):
                self.assertTrue(state_tool.catalogue_problems({"selection": wrong}))

    def test_the_guide_says_what_a_declared_mapping_matches(self) -> None:
        guide = " ".join((SKILL / "references/orchestration-guide.md").read_text(encoding="utf-8").split())
        described = schema("orchestration-binding")["properties"]["selection"]["properties"]["callers"]["description"]
        self.assertIn("A mapping matches text, so a name in a matched file's prose or comments counts as a reference.", guide)
        self.assertIn("so a name in a matched file's prose or comments counts as a reference", described)
        tool = (PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py").read_text(encoding="utf-8")
        for constant, said in (("CALLERS_SECONDS", "didn't finish within {} seconds"), ("CALLERS_AT_MOST", "more than {} checks")):
            value = re.search(rf"^{constant} = (\d+)", tool, re.MULTILINE)[1]
            self.assertIn(said.format(value), guide)



# What a refused step's stop ends with: its reason, then the log that keeps its whole output.
KEPT_AFTER = r"{}; its whole output is in logs/\S+\.log under the state directory\Z"


class CandidateStepTests(MergeQueueTestCase):
    """The candidate step says why it gave no branch and head, a binding must pass {candidate}, and serve holds,
    taking nothing, when the step's program or script is missing."""

    SECRET = "s3cr3t-candidate-value-from-the-environment"

    def script(self, code: str) -> list[str]:
        return [PY, "-c", code, "{candidate}"]

    def stop(self, adopter: Adopter, reason: str = "candidate_unresolved") -> tuple[str, dict]:
        """The stop's detail and the journal's candidate.stopped entry, which carries the same code and detail."""
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), reason)
        Draft202012Validator(schema("merge-queue-result")).validate(document)
        entry = next(entry for entry in reversed(state_tool.read_journal(adopter.state))
                     if entry["kind"] == "candidate.stopped")
        # A refusal leaves the row where it stood, in the queue, and its stop says so.
        self.assertFacts(entry, "candidate.stopped", {"reason": reason, "detail": document["stop"]["detail"],
                                                      **({"requeued": True} if reason in queue.REFUSALS else {})})
        self.assertEqual(adopter.item("feature")["stage"], "queued" if reason in queue.REFUSALS else "stopped")
        return document["stop"]["detail"], entry

    def test_a_missing_script_stops_with_the_interpreters_own_words(self) -> None:
        detail, _ = self.stop(self.adopter({"candidate": [PY, "tools/missing.py", "{candidate}"]}))
        self.assertTrue(detail.startswith("feature did not resolve to a branch and head: the candidate command exited 2; "
                                          "stderr: "), detail)
        self.assertIn("can't open file", detail)
        self.assertIn("missing.py", detail)

    def test_a_secret_in_stderr_never_reaches_the_record(self) -> None:
        code = ("import os, sys; sys.stderr.write('auth failed with ' + os.environ['MQ_API_TOKEN'] + ' and ghp_' + 'A' * 36)"
                "; sys.exit(1)")
        adopter = self.environment_adopter({"MQ_API_TOKEN": self.SECRET}, {"candidate": self.script(code)})
        detail, _ = self.stop(adopter)
        self.assertIn("the candidate command exited 1; stderr: auth failed with [redacted] and [redacted]", detail)
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            text = (adopter.state / name).read_text(encoding="utf-8")
            self.assertNotIn(self.SECRET, text)
            self.assertNotIn("ghp_" + "A" * 36, text)

    def test_text_where_json_belongs_is_shown_bounded(self) -> None:
        detail, _ = self.stop(self.adopter({"candidate": self.script("print('x' * 1000 + ' END')")}))
        self.assertIn("the candidate command printed no JSON; stdout: ", detail)
        self.assertRegex(detail, KEPT_AFTER.format("x END"))
        self.assertNotIn("x" * queue.CANDIDATE_OUT_LIMIT, detail)

    def test_json_without_a_head_shows_the_answer(self) -> None:
        detail, _ = self.stop(self.adopter({"candidate": self.script("import json; print(json.dumps({'branch': 'feature'}))")}))
        self.assertIn('its JSON has no branch and full head; stdout: {"branch": "feature"}', detail)

    def test_a_silent_failure_says_so(self) -> None:
        detail, _ = self.stop(self.adopter({"candidate": self.script("import sys; sys.exit(4)")}))
        self.assertRegex(detail, KEPT_AFTER.format(re.escape("the candidate command exited 4; it printed nothing")))

    def test_a_candidate_command_that_runs_too_long_says_it_timed_out(self) -> None:
        adopter = self.adopter({"candidate": self.script("import time; time.sleep(30)"), "checkTimeoutSeconds": 1})
        detail, _ = self.stop(adopter)
        self.assertRegex(detail, KEPT_AFTER.format(re.escape("the candidate command timed out after 1s")))

    def test_a_failing_command_is_never_resolved_even_with_a_valid_answer(self) -> None:
        code = ("import subprocess, sys; subprocess.run([sys.executable, 'tools/candidate.py', sys.argv[1]], check=True)"
                "; sys.exit(3)")
        detail, _ = self.stop(self.adopter({"candidate": self.script(code)}))
        self.assertIn("the candidate command exited 3; stdout: {", detail)

    def test_a_failing_command_that_explains_on_stdout_shows_it(self) -> None:
        detail, _ = self.stop(self.adopter({"candidate": self.script("print('no such PR'); import sys; sys.exit(1)")}))
        self.assertRegex(detail, KEPT_AFTER.format(re.escape("the candidate command exited 1; stdout: no such PR")))

    def test_an_invalid_branch_is_named(self) -> None:
        code = "import json; print(json.dumps({'branch': 'bad..name', 'head': '0' * 40}))"
        detail, _ = self.stop(self.adopter({"candidate": self.script(code)}), "ref_invalid")
        self.assertEqual(detail, 'feature resolved to an invalid branch name: "bad..name"')

    def test_a_candidate_argv_without_the_placeholder_is_invalid(self) -> None:
        adopter = self.adopter()
        rule = "/candidate: the candidate argv must use {candidate} as a whole element"
        self.assertEqual(queue.binding_errors({**adopter.binding, "candidate": [PY, "tools/candidate.py", "feature"]}), [rule])
        self.assertEqual(queue.binding_errors(adopter.binding), [])
        self.fresh()
        adopter = self.adopter({"candidate": [PY, "tools/candidate.py", "feature"]})
        self.candidate(adopter)
        self.assertIn(rule, self.assertStopped(self.run_queue(adopter, "feature"), "binding_invalid")["stop"]["detail"])
        served = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertIn(rule, self.assertStopped(served, "binding_invalid")["stop"]["detail"])
        self.assertEqual(adopter.item("feature")["stage"], "queued")

    def held(self, adopter: Adopter) -> str:
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        [held] = journaled(adopter, "serving.held")
        self.assertEqual(held["data"], {"why": f"Serving is held: {hold['reason']}. Repair it, then clear meta.hold."})
        self.assertNotIn("candidate.stopped", [entry["kind"] for entry in state_tool.read_journal(adopter.state)])
        return hold["reason"]

    def test_serve_started_with_a_missing_script_holds_and_takes_nothing(self) -> None:
        adopter = self.adopter({"candidate": [PY, "tools/missing.py", "{candidate}"]})
        self.candidate(adopter)
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(results, [])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertIn("serve cannot use its setup: the binding's candidate step can't run: its script tools/missing.py "
                      "doesn't exist in the repository.", self.held(adopter))

    def test_a_script_reached_through_a_committed_symlink_holds_nothing(self) -> None:
        # As an installed release's .agent-skills/current is: the candidate step runs in a checkout, where it resolves.
        adopter = self.adopter()
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-B", "base-work", "origin/main", cwd=adopter.lane)
        os.symlink("tools", adopter.lane / "current-tools")
        adopter.write(adopter.lane, ".agents/orchestration.json", json.dumps(
            {**adopter.binding, "candidate": [PY, "-B", "current-tools/candidate.py", "{candidate}"]}, indent=2) + "\n")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "a linked tools folder", cwd=adopter.lane)
        run("push", "--quiet", "origin", "base-work:main", cwd=adopter.lane)
        self.candidate(adopter)
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"].get("hold"), [r.document()["stop"] for r in results])
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        runner = adopter.runner()
        base_head = runner.load()
        self.assertEqual(runner.candidate_step_problems(base_head), [])
        runner.binding = {**runner.binding, "candidate": [PY, "current-tools/missing.py", "{candidate}"]}
        self.assertEqual(runner.candidate_step_problems(base_head),
                         ["its script current-tools/missing.py doesn't exist in the repository"])
        runner.binding = {**runner.binding, "candidate": [PY, "./current-tools", "{candidate}"]}
        self.assertEqual(runner.candidate_step_problems(base_head),
                         ["its script ./current-tools doesn't exist in the repository"], "a folder isn't a script")

    def test_serve_started_on_an_empty_queue_with_a_missing_script_holds_at_once(self) -> None:
        adopter = self.adopter({"candidate": [PY, "./tools/missing.py", "{candidate}"]})
        self.assertEqual(queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True), [])
        self.assertIn("its script ./tools/missing.py doesn't exist in the repository", self.held(adopter))

    def test_a_present_script_named_from_the_top_level_holds_nothing(self) -> None:
        adopter = self.adopter({"candidate": [PY, "./tools/candidate.py", "{candidate}"]})
        self.candidate(adopter)
        results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertIsNone(state_tool.read_state(adopter.state)["meta"].get("hold"))
        self.assertEqual(adopter.item("feature")["stage"], "merged", [r.document()["stop"] for r in results])

    def test_a_candidate_step_broken_after_serve_starts_holds_before_its_first_turn(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.recover
        broken: list[bool] = []

        def break_after_startup(runner) -> None:
            # The startup check has passed; the candidate step breaks before the first turn takes anything.
            if not broken:
                broken.append(True)
                adopter.advance_base({".agents/orchestration.json": json.dumps(
                    {**adopter.binding, "candidate": [PY, "tools/missing.py", "{candidate}"]}, indent=2) + "\n"})
            real(runner)

        with mock.patch.object(queue.Runner, "recover", break_after_startup):
            results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(results, [])
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        self.assertIn("its script tools/missing.py doesn't exist in the repository", self.held(adopter))

    def test_a_candidate_step_broken_during_a_turn_puts_its_candidate_back_and_holds(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real = queue.Runner.run_command
        broken: list[bool] = []

        def break_then_run(runner, *args, **kwargs):
            if not broken:
                broken.append(True)
                adopter.advance_base({".agents/orchestration.json": json.dumps(
                    {**adopter.binding, "candidate": [PY, "tools/missing.py", "{candidate}"]}, indent=2) + "\n"})
            return real(runner, *args, **kwargs)

        with mock.patch.object(queue.Runner, "run_command", break_then_run):
            results = queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True)
        self.assertEqual(results[-1].document()["stop"]["reason"], "candidate_unresolved")
        self.assertEqual(adopter.item("feature")["stage"], "queued")
        hold = state_tool.read_state(adopter.state)["meta"]["hold"]
        self.assertIn("its script tools/missing.py doesn't exist in the repository", hold["reason"])

    def test_the_program_check_finds_each_missing_part(self) -> None:
        present = {"tools/c.py", "run.py", "tools/c.ts", "tools/c.sh", "tools/c.pl", "tools/c.js", "tools/c.rb"}.__contains__
        cases = [
            ([PY, "tools/c.py", "{candidate}"], []),
            ([PY, "-B", "./tools/c.py", "{candidate}"], []),
            ([PY, "tools/missing.py", "{candidate}"], ["its script tools/missing.py doesn't exist in the repository"]),
            ([PY, "/no/such/script.py", "{candidate}"], ["its script /no/such/script.py doesn't exist"]),
            (["no-such-program-anywhere", "{candidate}"], ["its program no-such-program-anywhere isn't on PATH"]),
            (["/no/such/program", "{candidate}"], ["its program /no/such/program doesn't exist"]),
            (["tools/run.sh", "{candidate}"], ["its program tools/run.sh isn't in the repository"]),
            ([PY, "-c", "print(1)", "--out=x/y.py", "https://example.test/a.py", "run.py", "{candidate}"], []),
            ([PY, "lost.py", "{candidate}"], ["its script lost.py doesn't exist in the repository"]),
            # Values with a slash that aren't the script, inline code and expressions aren't paths.
            ([PY, "tools/c.py", "candidate", "--key", "{candidate}", "--prefix", "story/", "--repo", "owner/repo"], []),
            (["sh", "-c", 'git rev-parse refs/heads/"$1"', "sh", "{candidate}"], []),
            ([PY, "-c", 'import sys; print("a/b")', "{candidate}"], []),
            ([PY, "-m", "tools.candidate", "data/in", "{candidate}"], []),
            # A code flag the check doesn't know: its value reads as the operand, but it's an expression, not a path.
            (["perl", "-E", 'say "a/b.pl"', "{candidate}"], []),
            # Subcommands and flag values never take the script's place.
            (["deno", "run", "-A", "tools/c.ts", "{candidate}"], []),
            (["bun", "run", "tools/c.ts", "{candidate}"], []),
            (["bash", "-o", "pipefail", "tools/c.sh", "{candidate}"], []),
            (["perl", "-I", "lib/perl5", "tools/c.pl", "{candidate}"], []),
            # Python's -I is isolated mode and takes no value, so the script after it is still checked.
            ([PY, "-I", "tools/gone.py", "{candidate}"], ["its script tools/gone.py doesn't exist in the repository"]),
            ([PY, "-I", "tools/c.py", "{candidate}"], []),
            (["pypy3", "-I", "tools/gone.py", "{candidate}"], ["its script tools/gone.py doesn't exist in the repository"]),
            (["py", "-I", "tools/gone.py", "{candidate}"], ["its script tools/gone.py doesn't exist in the repository"]),
            (["PYTHON.EXE", "-I", "tools/gone.py", "{candidate}"], ["its script tools/gone.py doesn't exist in the repository"]),
            # Ruby's -I, like perl's, names a folder to load from: its value isn't the script.
            (["ruby", "-I", "lib/ruby", "tools/c.rb", "{candidate}"], []),
            (["node", "--import", "tsx/esm", "tools/c.js", "{candidate}"], []),
            (["node", "--require", "ts-node/register", "tools/c.js", "{candidate}"], []),
            (["node", "--loader", "ts-node/esm", "tools/c.js", "{candidate}"], []),
            (["node", "--print", "process.argv/2", "{candidate}"], []),
            (["node", "-r", "ts-node/register", "tools/c.js", "{candidate}"], []),
            (["node", "-p", "process.argv/2", "{candidate}"], []),
            (["deno", "run", "-A", "tools/gone.ts", "{candidate}"], ["its script tools/gone.ts doesn't exist in the repository"]),
            (["bash", "-o", "pipefail", "tools/gone/run", "{candidate}"], ["its script tools/gone/run doesn't exist in the repository"]),
            (["git", "log", "--format=%H", "--jq", '.a + "/" + .b', "{candidate}"], []),
            ([PY, "-X", "importtime", "-X/importtime", "-Wignore", "tools/c.py", "{candidate}"], []),
            ([PY, "-X", "importtime", "tools/gone.py", "{candidate}"], ["its script tools/gone.py doesn't exist in the repository"]),
            (["git", "x/y", "lib/helper.rb", "{candidate}"], ["its script lib/helper.rb doesn't exist in the repository"]),
            ([PY, "tools/c.py", "other/thing.py", "{candidate}"], ["its script other/thing.py doesn't exist in the repository"]),
        ]
        # Stand-ins for interpreters this machine may not have, first on the PATH the check reads.
        stand_ins = self.directory / "bin"
        stand_ins.mkdir()
        for name in ("deno", "bun", "node", "perl", "ruby", "pypy3", "py", "PYTHON.EXE"):
            (stand_ins / name).write_text("#!/bin/sh\n")
            (stand_ins / name).chmod(0o755)
        search = os.pathsep.join([str(stand_ins), os.environ.get("PATH", "")])
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(queue.candidate_problems(argv, lambda path: present(path.removeprefix("./")), search),
                                 expected)

class ProviderRefusalTests(MergeQueueTestCase):
    """A provider that exits non-zero widens to fallback, unless the binding's selection.refusalStops makes it a stop."""

    STOPS = {"selection": {"lead": True, "refusalStops": True}}

    def kinds(self, adopter: Adopter) -> list[dict]:
        return state_tool.read_journal(adopter.state)

    def test_without_the_flag_a_refusing_provider_widens_to_fallback_as_before(self) -> None:
        for name, changes in (("unset", None), ("lead only", {"selection": {"lead": True}}),
                              ("false", {"selection": {"lead": True, "refusalStops": False}})):
            with self.subTest(binding=name):
                self.fresh()
                adopter = self.adopter(changes, mode="refuse")
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                check = results[1].document()
                self.assertEqual(check["selection"]["fallbackReasons"], ["provider_failed"])
                self.assertEqual(check["selection"]["providers"][0]["outcome"], "failed")
                self.assertIn("over the budget: unit (400s)", check["selection"]["providers"][0]["detail"])
                self.assertIn("fallback", check["selection"]["checks"])
                self.assertTrue(check["selection"]["widened"])
                self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
                self.assertNotIn("selection.refused", [entry["kind"] for entry in self.kinds(adopter)])

    def ran(self, adopter: Adopter) -> list[str]:
        return [line.split()[1] for line in adopter.log_lines() if line.startswith("check ")]

    @staticmethod
    def requeue(adopter: Adopter, subject: str) -> None:
        """What run-delivery's lead-accept --requeue writes: the stage is the runner's."""
        state = state_tool.read_state(adopter.state)
        state_tool.patch(adopter.state, writer="runner", version=state["version"], selector=f"queue[subject={subject}]",
                         assignments={"/stage": "queued", "/checks": []})

    def refused(self, adopter: Adopter, subject: str = "feature") -> None:
        """What a refusal leaves: no check ran, the candidate stopped and unmerged, and the row and journal say why."""
        self.assertEqual(self.ran(adopter), [], "a check ran for a refused candidate")
        item = adopter.item(subject)
        self.assertEqual(item["stage"], "stopped", item)
        selection = item["checkSelection"]
        self.assertEqual((selection["by"], selection["outcome"]), ("provider", "provider_refused"), selection)
        self.assertIn("over the budget: unit (400s), e2e (700s)", selection["detail"])
        mine = [entry for entry in self.kinds(adopter) if entry.get("subject") == subject]
        refusals = [entry for entry in mine if entry["kind"] == "selection.refused"]
        self.assertEqual(len(refusals), 1, mine)
        self.assertNotIn("candidate.merged", [entry["kind"] for entry in mine])
        stops = [entry for entry in mine if entry["kind"] == "candidate.stopped"]
        detail = stops[-1]["data"]["detail"]
        self.assertIn("over the budget: unit (400s)", detail)
        self.assertFacts(refusals[0], "selection.refused", {"detail": detail})
        self.assertFacts(stops[-1], "candidate.stopped", {"reason": "provider_refused", "detail": detail})
        self.assertLess(refusals[0]["id"], stops[-1]["id"])

    def test_with_the_flag_a_refusing_provider_stops_the_candidate_and_runs_no_check(self) -> None:
        adopter = self.adopter(self.STOPS, mode="refuse")
        base = adopter.tip("main")
        self.candidate(adopter)
        document = self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        self.assertFalse(document["stop"]["queueStopped"])
        self.assertIn("over the budget: unit (400s), e2e (700s)", document["stop"]["detail"])
        self.refused(adopter)
        self.assertEqual(adopter.tip("main"), base, "a refused candidate landed")
        self.assertEqual(state_tool.read_state(adopter.state)["meta"].get("hold"), None)
        # Put back without a selection, it is refused again, never widened.
        self.requeue(adopter, "feature")
        self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        self.assertEqual(self.ran(adopter), [])
        self.assertEqual(adopter.tip("main"), base)

    def test_a_refusing_providers_words_are_scrubbed_before_they_reach_the_record(self) -> None:
        secret = "s3cr3t-provider-value-from-the-environment"
        adopter = self.environment_adopter({"MQ_STEP_TOKEN": secret}, self.STOPS)
        self.candidate(adopter, {"src/app.txt": "app two\n", "tools/provider-mode.txt": "refuse\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        self.assertIn("asked with [redacted]", document["stop"]["detail"])
        self.assertNotIn(secret, json.dumps(document))
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            self.assertNotIn(secret, (adopter.state / name).read_text(encoding="utf-8"))

    def test_a_provider_that_cannot_start_has_its_words_scrubbed_in_the_record(self) -> None:
        # The runner's own words for a program it can't start name the program's path; declared secret, it is redacted.
        secret = "s3cr3t-provider-path-from-the-environment"
        provider = {"argv": [str(self.directory / secret / "provider")], "cwd": ".", "timeoutSeconds": 3,
                    "providerInputs": ["tools/provider.py", "tools/provider-mode.txt"]}
        adopter = self.environment_adopter({"MQ_STEP_TOKEN": secret}, {"provider": provider})
        self.candidate(adopter)
        documents = [result.document() for result in self.run_queue(adopter, "feature")]
        missing = [record for document in documents if document.get("selection")
                   for record in document["selection"]["providers"] if record["outcome"] == "missing"]
        self.assertTrue(missing, documents)
        self.assertTrue(all("[redacted]" in record["detail"] for record in missing), missing)
        self.assertNotIn(secret, json.dumps(documents))
        for name in (state_tool.STATE_FILE, state_tool.JOURNAL_FILE):
            self.assertNotIn(secret, (adopter.state / name).read_text(encoding="utf-8"))

    def test_a_refusal_from_the_candidate_s_own_provider_stops_it_too(self) -> None:
        adopter = self.adopter(self.STOPS)
        base = adopter.tip("main")
        # The base's provider selects; the candidate changes a provider input, so its own provider runs, and refuses.
        self.candidate(adopter, {"src/app.txt": "app two\n", "tools/provider-mode.txt": "refuse\n"})
        document = self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        self.assertIn("the candidate provider exited 3", document["stop"]["detail"])
        self.assertNotIn("the base provider", document["stop"]["detail"])
        self.refused(adopter)
        self.assertEqual(adopter.tip("main"), base)

    def test_only_a_non_zero_exit_is_a_refusal(self) -> None:
        for mode, reason in (("malformed", "provider_malformed"), ("timeout", "provider_timed_out")):
            with self.subTest(mode=mode):
                self.fresh()
                provider = {"argv": [PY, "tools/provider.py"], "cwd": ".", "timeoutSeconds": 1,
                            "providerInputs": ["tools/provider.py", "tools/provider-mode.txt"]}
                adopter = self.adopter({**self.STOPS, **({"provider": provider} if mode == "timeout" else {})}, mode=mode)
                self.candidate(adopter)
                results = self.run_queue(adopter, "feature")
                self.assertEqual(results[1].document()["selection"]["fallbackReasons"], [reason])
                self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_the_lead_s_selection_releases_a_refused_candidate_and_is_what_runs(self) -> None:
        adopter = self.adopter(self.STOPS, mode="refuse")
        head = self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        # Wider than any budget the provider keeps: the lead's selection is bounded by checkTimeoutCeiling alone.
        ceiling = adopter.binding["checkTimeoutCeiling"]
        wide = [check_entry("focused", timeoutSeconds=ceiling), check_entry("wide", timeoutSeconds=ceiling)]
        with self.assertRaises(state_tool.StateError):
            state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=head,
                                     checks=[check_entry("focused", timeoutSeconds=ceiling + 1)], reason="too long")
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=head, checks=wide,
                                 reason="the lead judged it worth the wide run")
        self.requeue(adopter, "feature")
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual(sorted(self.ran(adopter)), ["always", "focused", "wide"])
        self.assertEqual(adopter.item("feature")["checkSelection"],
                         {"by": "lead", "head": head, "reason": "the lead judged it worth the wide run"})

    def test_under_refusal_stops_a_providers_titles_and_the_lead_s_titled_selection_reach_the_record(self) -> None:
        # A provider that answers keeps its titles under refusalStops, as it does without the flag.
        adopter = self.adopter({**self.STOPS, "alwaysRun": [check_entry("always", title="Always-on smoke")]}, mode="titled")
        self.candidate(adopter)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        rows = {check["id"]: check for check in adopter.item("feature")["checks"]}
        self.assertEqual(rows["unit"]["title"], "Unit tests (webapp) <b>&")
        self.assertEqual(rows["always"]["title"], "Always-on smoke")
        self.assertNotIn("title", rows["plain"])
        # A refused candidate the lead releases with titled checks shows the lead's titles, and an untitled one its id.
        self.fresh()
        adopter = self.adopter(self.STOPS, mode="refuse")
        head = self.candidate(adopter)
        self.assertStopped(self.run_queue(adopter, "feature"), "provider_refused")
        chosen = [check_entry("focused", title="Focused unit tests"), check_entry("wide")]
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=head, checks=chosen,
                                 reason="the lead chose titled checks")
        self.requeue(adopter, "feature")
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        rows = {check["id"]: check for check in adopter.item("feature")["checks"]}
        self.assertEqual(rows["focused"]["title"], "Focused unit tests")
        self.assertNotIn("title", rows["wide"])

    def test_a_refused_batch_stops_every_member_and_names_each(self) -> None:
        adopter = self.adopter(self.STOPS, mode="refuse")
        base = adopter.tip("main")
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="first")
        self.candidate(adopter, {"src/app.txt": "app two\n"}, name="second")
        results = adopter.runner().run_command("batch", ["first", "second"])
        self.assertEqual({result.document()["stop"]["reason"] for result in results}, {"provider_refused"})
        for subject in ("first", "second"):
            self.refused(adopter, subject)
        self.assertEqual(adopter.tip("main"), base)

    def test_the_binding_rows(self) -> None:
        adopter = self.adopter()
        binding = adopter.binding
        # A binding without either key loads, as every binding before them did.
        self.assertNotIn("fullHealthTimeoutSeconds", binding)
        self.assertEqual(queue.binding_errors(binding), [])
        carrying = {**binding, "fullHealthTimeoutSeconds": binding["checkTimeoutCeiling"] * 100,
                    "selection": {"lead": True, "refusalStops": True}}
        self.assertEqual(queue.binding_errors(carrying), [])
        self.assertTrue(Draft202012Validator(schema("orchestration-binding")).is_valid(carrying))
        # The most a process wait takes is accepted; one more would overflow it, so the binding refuses it.
        self.assertEqual(queue.binding_errors({**binding, "fullHealthTimeoutSeconds": 2147483}), [])
        for value in (0, -1, 1.5, "600", True, None, 2147484, 1e300):
            with self.subTest(fullHealthTimeoutSeconds=value):
                errors = queue.binding_errors({**binding, "fullHealthTimeoutSeconds": value})
                self.assertTrue(errors)
                self.assertTrue(all("/fullHealthTimeoutSeconds" in error for error in errors), errors)
                if value not in (2147484, 1e300):  # the schema says integer; the runner checks the bound
                    self.assertFalse(Draft202012Validator(schema("orchestration-binding")).is_valid(
                        {**binding, "fullHealthTimeoutSeconds": value}))
        for value in (1, "true", None):
            with self.subTest(refusalStops=value):
                errors = queue.binding_errors({**binding, "selection": {"lead": True, "refusalStops": value}})
                self.assertTrue(errors)
                self.assertTrue(all(error.startswith("/selection/refusalStops") for error in errors), errors)
        self.assertEqual(queue.binding_errors({**binding, "selection": {"lead": False, "refusalStops": True}}),
                         ["/selection/refusalStops: needs selection.lead, since only the lead's selection releases a "
                          "candidate the provider refused"])


# A check that writes what the machine ledger holds while it runs, and the claim it runs under.
LEDGER_PROBE = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
import machine
with open(sys.argv[2], "w") as out:
    json.dump(dict(reading=machine.Ledger().reading(), claim=os.environ.get("AGENT_SKILLS_MACHINE_CLAIM")), out)
"""

# Another process's claim, made once and left: it says what it was given, and its exit releases it.
OTHER_CLAIM = """
import json, sys
sys.path.insert(0, sys.argv[1])
import machine
claim = machine.Ledger().request("run", "other", label="other", slots=int(sys.argv[2]))
print(json.dumps(claim.record))
"""


class StopServing(Exception):
    """Ends a serve that would otherwise never return."""


class MachineClaimQueueTests(MergeQueueTestCase):
    """A queue turn claims machine slots before the merge slot, never waits for them while holding it, and releases
    its claim however the turn ends. Each test has its own machine ledger with its capacity written explicitly."""

    run_quietly = True

    def capacity(self, slots: int) -> None:
        self.machine_directory.mkdir(parents=True, exist_ok=True)
        (self.machine_directory / "capacity.json").write_text(json.dumps(
            {"schemaVersion": "machine-capacity/1", "slots": slots, "setAt": "2026-11-20T00:00:00Z",
             "why": "the test's own capacity"}, indent=2) + "\n", encoding="utf-8")

    def ledger(self) -> "queue.machine.Ledger":
        return queue.machine.Ledger(self.machine_directory, stderr=io.StringIO())

    def measured(self, adopter: Adopter, check_id: str, slots: int) -> None:
        """Five passed runs of a check, each of 100 s wall and ``slots`` times that in CPU."""
        identity = queue.machine.repository_identity(adopter.operator)
        for _ in range(5):
            self.ledger().record_cost(identity, "check", check_id, queue.machine.Measured(0, 100, 100 * slots, "passed"))

    def turns(self) -> list[dict]:
        reading = self.ledger().reading()  # once: a claim admitted between two readings would be in neither list
        return [claim for claim in [*reading["running"], *reading["waiting"]]
                if claim["subject"] == "turn"]

    def admissions(self, subject: str = "turn") -> list[dict]:
        return [entry for entry in self.ledger().read_history()
                if entry["event"] in ("admitted", "override") and entry["subject"] == subject]

    def claim_files(self) -> list[str]:
        return sorted(path.stem for path in (self.machine_directory / "claims").glob("*.json"))

    @staticmethod
    def until(condition: Callable[[], object], seconds: float = 60) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError("the condition never held")
            time.sleep(0.02)

    def probe_adopter(self, mode: str = "normal", **binding: object) -> tuple[Adopter, Path]:
        """An adopter whose always-run check is the ledger probe, with the probe's output file."""
        out = self.directory / "probe.json"
        # -B: a check's declared environment doesn't carry PYTHONDONTWRITEBYTECODE, and the probe imports a script.
        probe = {"id": "probe", "argv": [PY, "-B", "-c", LEDGER_PROBE, str(SCRIPTS), str(out)], "cwd": ".",
                 "reasons": ["probe"], "prerequisites": []}
        return self.adopter({"alwaysRun": [probe], "fallback": [check_entry("fallback")], **binding}, mode), out

    def hold_slot(self, adopter: Adopter) -> tuple[subprocess.Popen, Path]:
        """Another delivery's command holding the base's merge slot until the returned file exists."""
        ready, release = self.directory / "slot-held", self.directory / "slot-release"
        for path in (ready, release):
            path.unlink(missing_ok=True)
        holder = subprocess.Popen([PY, "-B", "-c", HOLD_SLOT, str(SCRIPTS), str(adopter.operator), "main",
                                   "Delivery C", str(ready), str(release)])
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait(30)))
        self.until(lambda: ready.exists() or holder.poll() is not None)
        self.assertIsNone(holder.poll())
        return holder, release

    def test_a_turn_waits_for_capacity_before_the_slot_and_names_what_holds_it(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        ledger = self.ledger()
        # Measured at 4 slots, so the holder takes the whole machine whatever it asks for.
        ledger.record_cost(None, "run", "lane suite", queue.machine.Measured(0, 600, 2400, "passed"))
        holder = ledger.acquire("run", "lane suite", slots=4, delivery="V26-9")
        before = state_tool.read_state(adopter.state)["meta"]["checking"]["now"]
        said = io.StringIO()
        results: list = []
        turn = threading.Thread(target=lambda: results.extend(self.run_queue(adopter, "feature")))
        with contextlib.redirect_stderr(said):
            turn.start()
            try:
                self.until(lambda: [claim["state"] for claim in self.turns()] == ["waiting"])
                [waiting] = self.turns()
                self.assertIsNone(waiting["admittedBy"])
                # The claim names its delivery, so the lead's wait can tell its own queue's long wait.
                self.assertEqual(waiting["delivery"], state_tool.read_state(adopter.state)["meta"]["headline"])
                slot = state_tool.merge_slot_path(adopter.operator, "main")
                self.assertIsNone(state_tool.slot_holder(slot))
                if slot.exists():
                    # Nothing holds the slot's lock: it is taken at once.
                    with state_tool.file_lock(slot, 0):
                        pass
                self.assertEqual(state_tool.read_state(adopter.state)["meta"]["checking"]["now"], before)
                self.until(lambda: "waits for" in said.getvalue())
                self.assertIn(f"lane suite (delivery V26-9, 4 slots, expected end {holder.record['expectedEnd']})",
                              said.getvalue())
            finally:
                holder.release()
                turn.join(120)
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        [admitted] = self.admissions()
        self.assertEqual((admitted["claim"], admitted["admittedBy"]), (waiting["id"], "capacity"))
        self.assertEqual(self.claim_files(), [])
        # Each check's cost is kept under its own id, measured with its CPU, and nothing under the turn.
        identity = queue.machine.repository_identity(adopter.operator)
        costs = {entry["subject"]: entry for entry in self.ledger().costs()["entries"]
                 if (entry["repository"], entry["kind"]) == (identity, "check")}
        self.assertEqual(sorted(costs), ["always", "unit"])
        for entry in costs.values():
            [passed] = entry["passed"]
            self.assertIsNotNone(passed["cpuSeconds"])
            self.assertGreater(passed["cpuSeconds"], 0)

    def test_the_turns_claim_before_the_slot_is_the_lead_selections_largest_times_the_parallel_checks(self) -> None:
        self.capacity(8)
        adopter = self.adopter({"selection": {"lead": True}, "parallelChecks": 2})
        self.candidate(adopter)
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=adopter.item("feature")["head"],
                                 checks=[check_entry("x"), check_entry("y"), check_entry("z")], reason="three")
        for name, slots in (("x", 3), ("y", 1), ("z", 2), ("always", 8), ("fallback", 8)):
            self.measured(adopter, name, slots)
        claim = adopter.runner().claim_turn(["feature"])
        self.assertEqual(claim.record["slots"], 6)
        self.assertEqual(claim.record["admittedBy"], "capacity")
        claim.release()
        # A selection recorded for another head no longer counts: the pre-claim is alwaysRun's and fallback's.
        adopter.lead_set("feature", head=adopter.lane_commit("feature", {"src/app.txt": "app three\n"}))
        stale = adopter.runner().claim_turn(["feature"])
        self.addCleanup(stale.release)
        self.assertEqual(stale.record["slots"], 16)

    def test_a_direct_check_takes_and_releases_a_turn_claim(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        adopter.runner().run_command("check", ["feature"])
        self.assertEqual([entry["subject"] for entry in self.admissions()], ["turn"])
        self.assertEqual(self.claim_files(), [])

    def test_an_exception_escaping_a_turn_releases_its_claim_in_serve(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        with mock.patch.object(queue.Runner, "_run_command", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)
        self.assertEqual(len(self.admissions()), 1)
        self.assertEqual(self.claim_files(), [])

    def test_without_a_lead_selection_the_turns_claim_counts_always_run_and_fallback(self) -> None:
        self.capacity(8)
        adopter = self.adopter({"parallelChecks": 1})
        self.candidate(adopter)
        self.measured(adopter, "always", 2)
        self.measured(adopter, "fallback", 3)
        claim = adopter.runner().claim_turn(["feature"])
        self.assertEqual(claim.record["slots"], 3)
        claim.release()
        # A selection recorded at the current head counts only where the binding lets the lead select: this one doesn't.
        state_tool.select_checks(adopter.state, "feature", binding={**adopter.binding, "selection": {"lead": True}},
                                 head=adopter.item("feature")["head"], checks=[check_entry("x")], reason="one")
        self.measured(adopter, "x", 7)
        ignored = adopter.runner().claim_turn(["feature"])
        self.addCleanup(ignored.release)
        self.assertEqual(ignored.record["slots"], 3)

    def test_under_the_slot_the_turns_claim_grows_to_what_the_queue_selected(self) -> None:
        self.capacity(6)
        adopter, out = self.probe_adopter(parallelChecks=2)
        self.candidate(adopter)
        for name, slots in (("probe", 3), ("fallback", 3), ("unit", 4)):
            self.measured(adopter, name, slots)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        [admitted] = self.admissions()
        self.assertEqual((admitted["slots"], admitted["admittedBy"]), (6, "capacity"))
        seen = json.loads(out.read_text())
        [turn] = seen["reading"]["running"]
        self.assertEqual((turn["slots"], turn["admittedBy"], seen["reading"]["used"]), (8, "slot", 8))
        self.assertEqual(seen["claim"], admitted["claim"])
        self.assertEqual(self.claim_files(), [])

    def test_under_the_slot_the_turns_claim_shrinks_to_one_check(self) -> None:
        self.capacity(8)
        # The provider selects one check, dummy, beside the always-run probe: the fallback is counted only before.
        adopter, out = self.probe_adopter("dummy", parallelChecks=1)
        self.candidate(adopter)
        for name, slots in (("probe", 1), ("dummy", 1), ("fallback", 5)):
            self.measured(adopter, name, slots)
        results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        [admitted] = self.admissions()
        self.assertEqual(admitted["slots"], 5)
        seen = json.loads(out.read_text())
        self.assertEqual(([claim["slots"] for claim in seen["reading"]["running"]], seen["reading"]["used"]), ([1], 1))

    def test_only_the_slots_own_process_is_admitted_by_the_slot(self) -> None:
        self.capacity(1)
        adopter = self.adopter()
        self.candidate(adopter)
        seen: dict = {}

        def in_the_slot(runner, subject) -> None:
            other = subprocess.run([PY, "-B", "-c", OTHER_CLAIM, str(SCRIPTS), "1"], capture_output=True, text=True,
                                   timeout=60)
            seen["other"] = json.loads(other.stdout)
            own = runner.ledger().request("run", "in-slot", slots=1)
            seen["own"] = dict(own.record)
            own.release()

        results = self.run_queue(adopter, "feature", seams={"after_sync": in_the_slot})
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        self.assertEqual((seen["other"]["state"], seen["other"]["admittedBy"]), ("waiting", None))
        self.assertEqual((seen["own"]["state"], seen["own"]["admittedBy"]), ("running", "slot"))
        self.assertFalse(queue.machine.slot_held())

    def test_a_check_that_claims_runs_under_the_turns_claim_in_the_runners_ledger(self) -> None:
        self.capacity(4)
        marker, said = self.directory / "inner-claim", self.directory / "inner-said"
        inner = [PY, "-B", str(SCRIPTS / "machine.py"), "run", "--slots", "4", "--label", "inner", "--wait-seconds",
                 "20", "--", PY, "-c",
                 f"import os; open({str(marker)!r}, 'w').write(os.environ['AGENT_SKILLS_MACHINE_CLAIM'])"]
        wrapper = (f"import subprocess, sys; done = subprocess.run({inner!r}, capture_output=True, text=True); "
                   f"open({str(said)!r}, 'w').write(done.stderr); sys.exit(done.returncode)")
        adopter = self.adopter({"alwaysRun": [{"id": "claims", "argv": [PY, "-c", wrapper], "cwd": ".",
                                               "reasons": ["claims"], "prerequisites": []}], "fallback": []})
        self.candidate(adopter, {"notes/only.txt": "a note\n"})
        self.measured(adopter, "claims", 4)
        home = self.directory / "home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            results = self.run_queue(adopter, "feature")
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])
        [admitted] = self.admissions()
        self.assertEqual(admitted["slots"], 4)
        self.assertEqual(marker.read_text(), admitted["claim"])
        self.assertIn(f"running under claim {admitted['claim']} (queue turn: feature)", said.read_text())
        self.assertEqual(self.admissions("inner"), [], "the inner run took no claim of its own")
        inner_costs = [entry for entry in self.ledger().costs()["entries"] if entry["subject"] == "inner"]
        self.assertEqual([(entry["kind"], len(entry["passed"])) for entry in inner_costs], [("run", 1)])
        self.assertFalse((home / ".local/state/agent-skills/machine").exists())
        # The record's names and digest are those taken without the runner-owned machine names.
        [check] = [item for item in results[1].document()["checks"] if item["id"] == "claims"]
        runner = adopter.runner()
        runner.binding = adopter.binding
        # Resolved once, as a turn's claim resolves it, before the environment is stripped below.
        self.assertEqual(runner.ledger().directory, self.machine_directory)
        plain = {key: value for key, value in os.environ.items() if key not in queue.MACHINE_NAMES}
        with mock.patch.dict(os.environ, plain, clear=True):
            bare = runner.check_environment()[1]
        runner.turn_claim = mock.Mock(id="0" * 32)
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.directory / "xdg")}):
            env, claimed, _ = runner.check_environment()
        self.assertEqual(claimed, bare)
        self.assertEqual(check["environment"], bare)
        # A binding that declares a machine name in its own environment records the same names and digest.
        declaring = {**adopter.binding, "environment": {**adopter.binding["environment"],
                                                        "AGENT_SKILLS_MACHINE_DIR": "/declared"}}
        runner.binding = declaring
        self.assertEqual(runner.check_environment()[1], bare)
        runner.binding = adopter.binding
        self.assertEqual({name: env[name] for name in queue.MACHINE_NAMES},
                         {"AGENT_SKILLS_MACHINE_CLAIM": "0" * 32, "AGENT_SKILLS_MACHINE_DIR": str(self.machine_directory),
                          "XDG_STATE_HOME": str(self.directory / "xdg")})
        # The runner's own steps get the claim and the ledger too.
        own = runner.environment()
        self.assertEqual((own["AGENT_SKILLS_MACHINE_CLAIM"], own["AGENT_SKILLS_MACHINE_DIR"]),
                         ("0" * 32, str(self.machine_directory)))
        # A profile that moves XDG_STATE_HOME or HOME leaves the check in the runner's ledger all the same, even when
        # the runner found its ledger without AGENT_SKILLS_MACHINE_DIR in its own environment.
        unset = {key: value for key, value in os.environ.items() if key not in queue.MACHINE_NAMES}
        with mock.patch.dict(os.environ, unset, clear=True):
            env, _, _ = runner.check_environment({"XDG_STATE_HOME": "/elsewhere", "HOME": "/elsewhere"})
        self.assertEqual(Path(subprocess.run([PY, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import "
                                                               "machine; print(machine.machine_directory())",
                                              str(SCRIPTS)], env=env, capture_output=True, text=True,
                                             timeout=60).stdout.strip()), self.machine_directory)

    def test_every_turn_releases_its_claim_however_it_ends(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter, {"src/app.txt": "FAIL here\n"}, name="failing")
        queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)
        self.assertEqual(adopter.item("failing")["stage"], "stopped")
        self.assertEqual((self.claim_files(), queue.machine.slot_held()), ([], False))
        # The failed check's run is kept apart from passed runs, so it never feeds the estimate.
        [unit] = [entry for entry in self.ledger().costs()["entries"] if entry["subject"] == "unit"]
        self.assertEqual(([item["result"] for item in unit["failed"]], unit["passed"]), (["failed"], []))
        self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="raising")

        def stop(runner, subject) -> None:
            raise RuntimeError("a stop while the slot is held")

        queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0,
                    seams={"after_sync": stop})
        self.assertEqual(adopter.item("raising")["stage"], "stopped")
        self.assertEqual((self.claim_files(), queue.machine.slot_held()), ([], False))
        # With the machine full, the next turn's claim waits behind the holder and is admitted once it lets go.
        self.candidate(adopter, {"src/extra.txt": "extra\n"}, name="next")
        holder = self.ledger().acquire("run", "full", slots=4)
        served = threading.Thread(target=lambda: queue.serve(adopter.operator, adopter.state, remote="origin",
                                                             base="main", until_idle=True, poll=0))
        with contextlib.redirect_stderr(io.StringIO()):
            served.start()
            try:
                self.until(lambda: [claim["state"] for claim in self.turns()] == ["waiting"])
                self.assertIsNone(self.turns()[0]["admittedBy"])
            finally:
                holder.release()
                served.join(120)
        self.assertEqual(adopter.item("next")["stage"], "merged")
        self.assertEqual(self.admissions()[-1]["admittedBy"], "capacity")
        self.assertEqual(self.claim_files(), [])

    def served_behind_a_full_machine(self, adopter: Adopter, during: Callable[[], None]) -> tuple[list, str, list]:
        """Serve until idle while another run holds the whole machine of 4. Once the turn's claim waits, ``during``
        runs; then the holder lets go. Returns serve's results, what it said and each turn's command and members."""
        holder = self.ledger().acquire("run", "full", slots=4)
        results: list = []
        said = io.StringIO()
        commands = mock.patch.object(queue.Runner, "run_command", autospec=True, side_effect=queue.Runner.run_command)
        with commands as ran, contextlib.redirect_stderr(said):
            served = threading.Thread(target=lambda: results.extend(queue.serve(
                adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0)))
            served.start()
            try:
                self.until(lambda: [claim["state"] for claim in self.turns()] == ["waiting"])
                during()
            finally:
                holder.release()
                served.join(120)
        self.assertFalse(served.is_alive())
        return results, said.getvalue(), [(call.args[1], call.args[2]) for call in ran.call_args_list]

    def test_a_candidate_accepted_while_a_turn_waits_for_slots_joins_it_and_both_land_as_one_batch(self) -> None:
        self.capacity(4)
        adopter = self.adopter({"selection": {"lead": True}})
        self.candidate(adopter)
        # The first candidate's selection takes 1 slot; the second, unselected, counts always-run's 3.
        state_tool.select_checks(adopter.state, "feature", binding=adopter.binding, head=adopter.item("feature")["head"],
                                 checks=[check_entry("x")], reason="one")
        self.measured(adopter, "x", 1)
        self.measured(adopter, "always", 3)
        waited: list[dict] = []

        def accepted() -> None:
            waited.extend(self.turns())
            self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")
            self.until(lambda: self.turns()[0]["label"] == "queue turn: feature, second")
            self.assertEqual(self.turns()[0]["stories"], ["feature", "second"])

        results, said, turns = self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual([adopter.item(name)["stage"] for name in ("feature", "second")], ["merged", "merged"],
                         [result.document()["stop"] for result in results])
        self.assertEqual(turns, [("batch", ["feature", "second"])])
        [first] = waited
        self.assertEqual((first["slots"], first["label"], first["story"], first["stories"]),
                         (1, "queue turn: feature", "feature", ["feature"]))
        # The claim that waited is the one admitted, keeping its place, resized and relabelled for the batch.
        [admitted] = self.admissions()
        self.assertEqual((admitted["claim"], admitted["slots"], admitted["label"], admitted["story"]),
                         (first["id"], 3, "queue turn: feature, second", None))
        [joined] = journaled(adopter, "turn.joined")
        self.assertEqual(joined["data"], {"joined": ["second"], "members": ["feature", "second"]})
        self.assertIn("serve: second joined the waiting queue turn, which now takes feature, second\n", said)
        self.assertEqual(self.claim_files(), [])

    def test_a_candidate_accepted_once_the_turns_claim_is_admitted_waits_for_the_next_turn(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)

        def accepted(runner, subject) -> None:
            if subject == "feature":
                self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")

        with mock.patch.object(queue.Runner, "run_command", autospec=True,
                               side_effect=queue.Runner.run_command) as ran:
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", until_idle=True, poll=0,
                        seams={"after_sync": accepted})
        self.assertEqual([adopter.item(name)["stage"] for name in ("feature", "second")], ["merged", "merged"])
        self.assertEqual([(call.args[1], call.args[2]) for call in ran.call_args_list],
                         [("run", ["feature"]), ("run", ["second"])])
        self.assertEqual(journaled(adopter, "turn.joined"), [])
        self.assertEqual([entry["label"] for entry in self.admissions()], ["queue turn: feature", "queue turn: second"])

    def test_a_candidate_accepted_while_the_base_awaits_repair_does_not_join_the_repairs_turn(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter, {"src/fix.txt": "fixed\n"}, name="fix")
        state_tool.append_journal(adopter.state, kind="base.broken", data={"source": "lead", "detail": "broken"})
        state_tool.name_repair(adopter.state, "fix")
        looked: list[int] = []
        takeable = queue.takeable

        def counted(*args, **options):
            looked.append(1)
            return takeable(*args, **options)

        def accepted() -> None:
            self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="other")
            seen = len(looked)
            # Serve reads the queue twice more while the repair's turn waits, and takes nothing into it.
            self.until(lambda: len(looked) >= seen + 2)
            self.assertEqual([claim["label"] for claim in self.turns()], ["queue turn: fix"])

        with mock.patch.object(queue, "takeable", side_effect=counted):
            results, said, turns = self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual(turns[0], ("run", ["fix"]))
        self.assertEqual(adopter.item("fix")["stage"], "merged", [result.document()["stop"] for result in results])
        self.assertEqual(journaled(adopter, "turn.joined"), [])
        self.assertNotIn("joined", said)

    def test_a_candidate_a_merge_wait_holds_does_not_join_the_waiting_turn(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        looked: list[int] = []
        takeable = queue.takeable

        def counted(*args, **options):
            looked.append(1)
            return takeable(*args, **options)

        def accepted() -> None:
            state_tool.append_journal(adopter.state, kind="wait.named", subject="held",
                                      data={"on": "Finance", "text": "the budget", "holds": "merge"})
            self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="held")
            seen = len(looked)
            # Serve reads the queue twice more while the turn waits, and takes nothing into it.
            self.until(lambda: len(looked) >= seen + 2)
            self.assertEqual([claim["label"] for claim in self.turns()], ["queue turn: feature"])

        with mock.patch.object(queue, "takeable", side_effect=counted):
            results, said, turns = self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual(turns, [("run", ["feature"])])
        self.assertEqual((adopter.item("feature")["stage"], adopter.item("held")["stage"]), ("merged", "queued"),
                         [result.document()["stop"] for result in results])
        self.assertEqual(journaled(adopter, "turn.joined"), [])

    def test_a_candidate_accepted_as_the_waiting_turn_is_admitted_waits_for_the_next_turn(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        takeable = queue.takeable

        def admitted_first(state, journal):
            found = takeable(state, journal)
            for turn in self.turns():
                if "second" in found and turn["state"] == "waiting" and turn["label"] == "queue turn: feature":
                    # The operator admits the turn between serve's poll and its join.
                    self.ledger().admit(turn["id"], "the operator let it in")
            return found

        def accepted() -> None:
            self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")
            self.until(lambda: self.turns()[0]["state"] == "running")

        with mock.patch.object(queue, "takeable", side_effect=admitted_first):
            results, said, turns = self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual([adopter.item(name)["stage"] for name in ("feature", "second")], ["merged", "merged"],
                         [result.document()["stop"] for result in results])
        self.assertEqual(turns, [("run", ["feature"]), ("run", ["second"])])
        self.assertEqual(journaled(adopter, "turn.joined"), [])
        self.assertEqual([(entry["label"], entry["admittedBy"]) for entry in self.admissions()][0],
                         ("queue turn: feature", "admit"))

    def test_a_candidate_accepted_while_the_queue_is_held_does_not_join_the_waiting_turn(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        looked: list[int] = []
        takeable = queue.takeable

        def counted(*args, **options):
            looked.append(1)
            return takeable(*args, **options)

        def accepted() -> None:
            current = state_tool.read_state(adopter.state)
            state_tool.patch(adopter.state, writer="lead", version=current["version"],
                             changes={"meta": {"hold": {"reason": "release in progress", "since": "2026-10-21T10:00:00Z"}}})
            self.candidate(adopter, {"src/lib.txt": "lib two\n"}, name="second")
            seen = len(looked)
            self.until(lambda: len(looked) >= seen + 2)
            self.assertEqual([claim["label"] for claim in self.turns()], ["queue turn: feature"])

        with mock.patch.object(queue, "takeable", side_effect=counted):
            self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual(journaled(adopter, "turn.joined"), [])
        self.assertEqual(adopter.item("second")["stage"], "queued")

    def test_a_repair_named_while_a_turn_waits_does_not_join_it(self) -> None:
        self.capacity(4)
        adopter = self.adopter()
        self.candidate(adopter)
        looked: list[int] = []
        hidden: set[str] = set()
        takeable = queue.takeable

        def counted(*args, **options):
            looked.append(1)
            return [subject for subject in takeable(*args, **options) if subject not in hidden]

        def accepted() -> None:
            # The repair shows to serve only once the base is broken and the repair named.
            hidden.add("fix")
            self.candidate(adopter, {"src/fix.txt": "fixed\n"}, name="fix")
            state_tool.append_journal(adopter.state, kind="base.broken", data={"source": "lead", "detail": "broken"})
            state_tool.name_repair(adopter.state, "fix")
            hidden.clear()
            seen = len(looked)
            self.until(lambda: len(looked) >= seen + 2)
            self.assertEqual([claim["label"] for claim in self.turns()], ["queue turn: feature"])

        with mock.patch.object(queue, "takeable", side_effect=counted):
            self.served_behind_a_full_machine(adopter, accepted)
        self.assertEqual(journaled(adopter, "turn.joined"), [])

    def kept_through_a_retry(self, adopter: Adopter, between: Callable[[], None]) -> tuple[dict, list[dict]]:
        """Serve a queued candidate while another command holds the slot. At the retry, ``between`` runs and the slot
        is let go; the next pause ends serve. Returns the kept claim and what a later arrival was given."""
        holder, release = self.hold_slot(adopter)
        ledger = self.ledger()
        kept: dict = {}
        later: list = []
        pauses = []

        def sleep(_: float) -> None:
            pauses.append(1)
            if len(pauses) == 1:
                [turn] = self.turns()
                kept.update(turn)
                arrival = ledger.request("run", "later", slots=1)
                self.addCleanup(arrival.release)
                self.assertFalse(arrival.poll(), "a later arrival went ahead of the kept claim")
                later.append(arrival)
                between()
                release.write_text("go")
                holder.wait(30)
                return
            self.assertTrue(later[0].poll())
            raise StopServing

        with self.assertRaises(StopServing):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", poll=0, slot_wait=0.2,
                        sleep=sleep)
        self.assertEqual(kept["state"], "running")
        return kept, [dict(later[0].record)]

    def test_a_turn_keeps_its_claim_across_a_slot_retry_and_releases_it_when_the_turn_ends(self) -> None:
        self.capacity(1)
        adopter = self.adopter()
        self.candidate(adopter)
        kept, [later] = self.kept_through_a_retry(adopter, lambda: None)
        self.assertEqual(adopter.item("feature")["stage"], "merged")
        self.assertEqual([entry["claim"] for entry in self.admissions()], [kept["id"]], "the turn claimed once")
        self.assertEqual(later["admittedBy"], "capacity")
        self.assertEqual(self.claim_files(), [later["id"]])

    def test_a_pass_that_takes_no_turn_releases_a_kept_claim(self) -> None:
        self.capacity(1)
        adopter = self.adopter()
        head = self.candidate(adopter)

        def held() -> None:
            current = state_tool.read_state(adopter.state)
            state_tool.patch(adopter.state, writer="lead", version=current["version"],
                             assignments={"/meta/hold": {"reason": "the lead holds it", "since": state_tool.now()}})

        def awaiting_repair() -> None:
            state_tool.append_journal(adopter.state, kind="base.broken", data={"source": "lead", "detail": "broken"})

        def dequeued() -> None:
            current = state_tool.read_state(adopter.state)
            state_tool.patch(adopter.state, writer="lead", version=current["version"], changes={"queue": []})

        def undo(row: str) -> None:
            current = state_tool.read_state(adopter.state)
            if row == "held":
                state_tool.patch(adopter.state, writer="lead", version=current["version"],
                                 assignments={"/meta/hold": None})
            elif row == "awaiting repair":
                [broken] = journaled(adopter, "base.broken")[-1:]
                state_tool.append_journal(adopter.state, kind="base.repaired", data={"source": "lead", "head": head},
                                          answers=[broken["id"]])
            else:
                adopter.enqueue("feature", head)

        for row, between in (("held", held), ("awaiting repair", awaiting_repair), ("dequeued", dequeued)):
            with self.subTest(row=row):
                kept, [later] = self.kept_through_a_retry(adopter, between)
                self.assertNotIn(kept["id"], self.claim_files())
                self.assertEqual(later["admittedBy"], "capacity")
                self.assertEqual(adopter.item("feature")["stage"] if row != "dequeued" else "queued", "queued")
                for path in (self.machine_directory / "claims").glob("*.json"):
                    path.unlink()
                undo(row)

    def test_a_setup_that_stops_after_a_retry_releases_the_kept_claim(self) -> None:
        self.capacity(1)
        adopter = self.adopter()
        self.candidate(adopter)
        restore: list[Callable[[], None]] = []

        def broken() -> None:
            git, away = adopter.operator / ".git", adopter.operator / ".git-away"
            git.rename(away)
            restore.append(lambda: away.rename(git))

        try:
            kept, [later] = self.kept_through_a_retry(adopter, broken)
        finally:
            for put_back in restore:
                put_back()
        self.assertNotIn(kept["id"], self.claim_files())
        self.assertEqual(later["admittedBy"], "capacity")
        self.assertEqual(adopter.item("feature")["stage"], "queued")


class RunChecksClaimTests(MergeQueueTestCase):
    """run-checks claims machine slots around each check, waits by default, and steps off with --now --why."""

    run_quietly = True

    def test_now_runs_at_once_and_a_capped_wait_exits_75_with_no_record(self) -> None:
        MachineClaimQueueTests.capacity(self, 1)
        adopter = self.adopter()
        holder = queue.machine.Ledger(self.machine_directory, stderr=io.StringIO()).acquire("run", "full", slots=1)
        self.addCleanup(holder.release)
        head = run("rev-parse", "origin/main", cwd=adopter.operator)
        base = [PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--remote", "origin",
                "--base", "main", "run-checks", "--head", head, "--checks", "fallback"]
        forced = subprocess.run([*base, "--now", "--why", "w"], capture_output=True, text=True, timeout=120)
        self.assertEqual(forced.returncode, 0, forced.stderr)
        [record] = json.loads(forced.stdout)
        self.assertEqual(record["result"], "passed")
        history = queue.machine.Ledger(self.machine_directory).read_history()
        [override] = [entry for entry in history if entry["event"] == "override"]
        self.assertEqual((override["subject"], override["admittedBy"], override["why"]), ("fallback", "now", "w"))
        costs = queue.machine.Ledger(self.machine_directory).costs()["entries"]
        self.assertEqual([(entry["kind"], entry["subject"], len(entry["passed"])) for entry in costs],
                         [("check", "fallback", 1)])
        capped = subprocess.run([*base, "--wait-seconds", "1"], capture_output=True, text=True, timeout=120)
        self.assertEqual(capped.returncode, 75, capped.stderr)
        self.assertEqual(capped.stdout, "")
        self.assertIn("waits for 1 slot", capped.stderr)
        self.assertIn("gave up after", capped.stderr)
        alone = subprocess.run([*base, "--now"], capture_output=True, text=True, timeout=120)
        self.assertEqual(alone.returncode, 2)
        self.assertIn("--now needs --why", alone.stderr)
        reason = subprocess.run([*base, "--why", "w"], capture_output=True, text=True, timeout=120)
        self.assertEqual(reason.returncode, 2)
        self.assertIn("--why goes with --now", reason.stderr)

    def test_a_run_says_where_it_is_as_each_check_claims_starts_and_ends_and_its_claims_say_whose_they_are(self) -> None:
        MachineClaimQueueTests.capacity(self, 1)
        ledger = queue.machine.Ledger(self.machine_directory, stderr=io.StringIO())
        path, seen = self.directory / "lane-runs/APP-1.json", self.directory / "seen.json"
        # The first check copies the file as it stands while it runs; the second needs one that fails, so it is skipped.
        looks = {"id": "looks", "argv": [PY, "-c", "import shutil, sys; shutil.copy(*sys.argv[1:])", str(path), str(seen)],
                 "cwd": ".", "reasons": ["probe"], "prerequisites": []}
        fails = {**looks, "id": "fails", "argv": [PY, "-c", "for n in range(25): print('FAIL: test_%02d' % n)\nraise SystemExit(1)"]}
        skipped = {**looks, "id": "skipped", "prerequisites": ["fails"]}
        adopter = self.adopter({"alwaysRun": [looks], "fallback": [fails, skipped],
                                "checkOutput": {"failurePattern": r"^FAIL: (?P<id>\S+)"}})
        ledger.record_cost(queue.machine.repository_identity(adopter.operator), "check", "looks",
                           queue.machine.Measured(0, 40.0, 40.0, "passed"))
        holder = ledger.acquire("run", "full", slots=1)
        self.addCleanup(holder.release)
        head = run("rev-parse", "origin/main", cwd=adopter.operator)
        run_ = queue.RunProgress.begin(path, kind="check", total=3)
        self.assertEqual((run_.document["preparing"], run_.document["done"]), (True, 0))
        begun = "2026-01-01T00:00:00Z"
        run_.write(advancedAt=begun)
        done = subprocess.Popen([PY, "-B", str(SCRIPTS / "merge_queue.py"), "--repo", str(adopter.operator), "--remote",
                                 "origin", "--base", "main", "run-checks", "--head", head, "--checks", "looks,skipped",
                                 "--delivery", "D-1", "--story", "APP-1", "--progress", str(path), "--progress-run",
                                 run_.document["run"]], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (done.poll() is None and done.kill(), done.wait(30), done.stdout.close(), done.stderr.close()))
        MachineClaimQueueTests.until(lambda: (queue.read_run_progress(path) or {}).get("waiting") or done.poll() is not None)
        self.assertIsNone(done.poll(), done.poll() is not None and done.communicate())
        waits = queue.read_run_progress(path)
        self.assertEqual((waits["preparing"], waits["check"], waits["done"], waits["total"]), (False, None, 0, 3))
        [claim] = ledger.reading()["waiting"]
        self.assertEqual(waits["waiting"], {"check": "looks", "slots": 1, "since": claim["enqueuedAt"]})
        self.assertEqual((claim["delivery"], claim["story"], "stories" in claim), ("D-1", "APP-1", False))
        self.assertGreater(waits["advancedAt"], begun, "preparation ended, which advances the run")
        holder.release()
        out, err = done.communicate(timeout=120)
        self.assertEqual(done.returncode, 1, err)
        held = json.loads(seen.read_text())
        self.assertEqual((held["check"]["id"], held["check"]["usualSeconds"], held["waiting"], held["done"]),
                         ("looks", 40.0, None, 0))
        ended = queue.read_run_progress(path)
        self.assertEqual((ended["run"], ended["check"], ended["waiting"], ended["preparing"], ended["done"]),
                         (run_.document["run"], None, None, False, 3))
        records = {record["check"]: record for record in json.loads(out)}
        self.assertEqual(ended["results"], [
            {"check": "looks", "result": "passed", "seconds": records["looks"]["seconds"]},
            {"check": "fails", "result": "failed", "seconds": records["fails"]["seconds"],
             "failing": [f"test_{n:02d}" for n in range(10)], "more": 15},
            {"check": "skipped", "result": "skipped"}])
        self.assertNotIn("logs", path.read_text())

    def test_only_the_end_of_preparation_and_a_check_starting_or_ending_advance_a_run(self) -> None:
        """In process, over a clock that moves at every reading, so each write shows whether it moved advancedAt. The run
        joined has a result already, as a gate's second run-checks does, and prepares again."""
        MachineClaimQueueTests.capacity(self, 1)
        holder = queue.machine.Ledger(self.machine_directory, stderr=io.StringIO()).acquire("run", "full", slots=1)
        self.addCleanup(holder.release)
        adopter = self.adopter()
        head = run("rev-parse", "origin/main", cwd=adopter.operator)
        path, writes, minutes = self.directory / "lane-runs/APP-1.json", [], iter(range(60))
        save = queue.RunProgress._save

        def saved(progress, take=False) -> None:
            save(progress, take)
            said = json.loads(path.read_text())
            writes.append(said)
            if said["waiting"]:
                holder.release()

        with mock.patch.object(queue, "now", lambda: f"2026-01-01T00:{next(minutes):02d}:00Z"), \
                contextlib.redirect_stderr(io.StringIO()):
            earlier = queue.RunProgress.begin(path, kind="gate", total=2)
            earlier.write(preparing=False, results=[{"check": "lint", "result": "passed"}])
            with mock.patch.object(queue.RunProgress, "_save", saved):
                [record] = queue.run_checks(adopter.operator, remote="origin", base="main", head=head,
                                            checks=["fallback"], progress=(path, earlier.document["run"]))
        self.assertEqual(record["result"], "passed")
        steps, last = [], earlier.document["advancedAt"]
        for said in writes:
            doing = "preparing" if said["preparing"] else "waiting" if said["waiting"] else \
                "checking" if said["check"] else f"{said['done']} done"
            step = (doing, said["advancedAt"] > last)
            steps += [step] if step not in steps[-1:] else []
            last = said["advancedAt"]
        self.assertEqual(steps, [("preparing", False), ("1 done", True), ("waiting", False), ("checking", True),
                                 ("2 done", True), ("2 done", False)])

    def test_a_result_says_when_only_some_of_a_checks_tests_ran(self) -> None:
        record = {"check": "unit", "result": "passed"}
        self.assertEqual(queue.run_result(record), record)
        self.assertEqual(queue.run_result({**record, "only": ["t1"]}), {**record, "partial": True})

    def test_a_progress_file_that_cannot_be_written_changes_nothing_and_a_later_runs_is_left_alone(self) -> None:
        adopter = self.adopter()
        head = run("rev-parse", "origin/main", cwd=adopter.operator)
        ran = lambda progress: queue.run_checks(adopter.operator, remote="origin", base="main", head=head,
                                                checks=["fallback"], progress=progress)
        blocked = self.directory / "a-file"
        blocked.write_text("not a folder")
        self.assertEqual([record["result"] for record in ran((blocked / "APP-1.json", None))], ["passed"])
        path = self.directory / "lane-runs/APP-1.json"
        later = queue.RunProgress.begin(path, kind="gate", total=2)
        before = path.read_bytes()
        self.assertEqual([record["result"] for record in ran((path, "an-earlier-run"))], ["passed"])
        self.assertEqual(path.read_bytes(), before)
        # With no run named it says where it is in whatever run the file names; with no file, it is a run of its own.
        ran((path, None))
        self.assertEqual((queue.read_run_progress(path)["run"], queue.read_run_progress(path)["done"]),
                         (later.document["run"], 1))
        path.unlink()
        ran((path, None))
        self.assertEqual([result["check"] for result in queue.read_run_progress(path)["results"]], ["fallback"])

    def test_a_measured_run_reads_its_output_as_text_mode_does(self) -> None:
        done = queue.run_process([PY, "-c", "import sys; sys.stdout.buffer.write(b'a\\r\\nb\\r\\xff'); "
                                            "sys.stderr.write('e')"],
                                 cwd=self.directory, env=dict(os.environ), timeout=30, measure=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr, done.timed_out), (0, "a\nb\n\ufffd", "e", False))
        self.assertIsNotNone(done.cpuSeconds)


class OwnLaneWaitingOnAnotherStoryTests(MergeQueueTestCase):
    """A candidate's own lane can wait on another story while the candidate is queued: after handing it off, its next
    story waits for a third to land. Recording that candidate's merge or stop must leave a row the record accepts, by
    the queue's own write and by a reconcile, so neither is refused and the queue doesn't journal the same stop again on
    every pass."""

    def setUp(self) -> None:
        super().setUp()
        self.record = self.adopter()

    def own_lane_waits(self, other_queued: bool = False, before: str = "working", next_planned: bool = True) -> str:
        """lane-1 hands off `feature`, then waits on `other`, lane-2's story, for its own planned `next`. `other` is
        planned, or queued behind `feature` when ``other_queued``. lane-1 waits from ``before``; with no
        ``next_planned`` it has nothing else open."""
        self.record.lead_write(lambda state: state_tool.patch(
            self.record.state, writer="lead", version=state["version"], changes={
                "lanes": [{"id": "lane-1", "title": "lane-1", "focus": "feature: building", "state": before,
                           "waitingOn": None, "since": "2026-11-03T00:00:00Z"},
                          {"id": "lane-2", "title": "lane-2", "focus": "other: building", "state": "working",
                           "waitingOn": None, "since": "2026-11-03T00:00:00Z"}],
                "planned": ([{"subject": "next", "title": "Next", "lane": "lane-1", "stage": "planned"}]
                            if next_planned else [])
                + ([] if other_queued else [{"subject": "other", "title": "Other", "lane": "lane-2", "stage": "planned"}])}))
        head = self.candidate(self.record)
        if other_queued:
            self.candidate(self.record, {"src/lib.txt": "lib two\n"}, name="other")
            self.record.lead_write(lambda state: state_tool.patch(
                self.record.state, writer="lead", version=state["version"], selector="queue[subject=other]",
                assignments={"/lane": "lane-2"}))
        state_tool.set_focus(self.record.state, "lane-1", "feature queued; next waits for other", state="waiting",
                             waiting_on="other")
        row = self.row()
        self.assertEqual((row["state"], row["waitingOn"]), ("waiting", "other"))
        return head

    def row(self, lane: str = "lane-1") -> dict:
        return next(entry for entry in state_tool.read_state(self.record.state)["lanes"] if entry["id"] == lane)

    def assertStillWaits(self, focus: str) -> None:
        row = self.row()
        self.assertEqual((row["focus"], row["state"], row["waitingOn"]), (focus, "waiting", "other"))
        self.assertIn("waitingFrom", row)
        self.assertEqual(state_tool.state_errors(state_tool.read_state(self.record.state)), [])

    def test_the_queue_records_the_merge_and_the_lane_still_waits(self) -> None:
        self.own_lane_waits()
        results = self.run_queue(self.record, "feature")
        self.assertEqual(results[-1].outcome, "merged")
        self.assertEqual(self.record.item("feature")["stage"], "merged")
        self.assertStillWaits("feature merged")

    def test_a_merge_keeps_the_lanes_own_waiting_words_about_other_work(self) -> None:
        # The lane's own word wins over the queue's when it names other work: the merge leaves it as it is.
        self.own_lane_waits()
        state_tool.set_focus(self.record.state, "lane-1", "next waits for other", state="waiting", waiting_on="other")
        self.run_queue(self.record, "feature")
        self.assertEqual(self.record.item("feature")["stage"], "merged")
        self.assertStillWaits("next waits for other")

    def test_the_wait_still_ends_when_the_story_it_waits_on_lands(self) -> None:
        self.own_lane_waits(other_queued=True)
        self.run_queue(self.record, "feature")
        self.assertStillWaits("feature merged")
        self.run_queue(self.record, "other")
        self.assertEqual(self.record.item("other")["stage"], "merged")
        row = self.row()
        self.assertNotEqual(row["state"], "waiting")
        self.assertIsNone(row["waitingOn"])

    def test_a_lane_whose_own_story_merged_while_it_waited_rests_when_the_wait_ends(self) -> None:
        # It rests as a lane does when its own story lands: assigned with other work open, idle with none. It never
        # returns to building, or to handing off, a story that has merged.
        for before, next_planned, rests in (("working", True, "assigned"), ("handed", True, "assigned"),
                                            ("working", False, "idle"), ("handed", False, "idle")):
            with self.subTest(before=before, next_planned=next_planned):
                self.fresh()
                self.record = self.adopter()
                self.own_lane_waits(other_queued=True, before=before, next_planned=next_planned)
                self.assertEqual(self.row()["waitingFrom"]["state"], before)
                self.run_queue(self.record, "feature")
                self.run_queue(self.record, "other")
                row = self.row()
                self.assertEqual((row["focus"], row["state"], row["waitingOn"]), ("feature merged", rests, None))
                self.assertEqual(state_tool.state_errors(state_tool.read_state(self.record.state)), [])

    def test_a_settlement_of_the_story_it_waits_on_rests_it_too(self) -> None:
        # The story the lane waits on settles with no change, directly or through the lead's acceptance: the lane
        # rests as when that story lands.
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                self.fresh()
                self.record = self.adopter()
                self.own_lane_waits()
                self.run_queue(self.record, "feature")
                self.record.lead_write(lambda state: state_tool.patch(
                    self.record.state, writer="lead", version=state["version"],
                    assignments={"/meta/handoffsNeedAcceptance": accepted}))
                state_tool.no_change_handoff(self.record.state, lane="lane-2", subject="other", base_head="a" * 40,
                                             evidence="its criteria already hold on the base")
                if accepted:
                    self.assertStillWaits("feature merged")
                    state_tool.accept_handoff(self.record.state, "other")
                row = self.row()
                self.assertEqual((row["focus"], row["state"], row["waitingOn"]), ("feature merged", "assigned", None))
                self.assertEqual(state_tool.state_errors(state_tool.read_state(self.record.state)), [])

    def test_a_lane_that_spoke_after_its_story_merged_returns_to_the_state_it_waited_from(self) -> None:
        # Its own word after the merge says what it is doing, so the landing returns it there as any other wait ends.
        self.own_lane_waits(other_queued=True)
        self.run_queue(self.record, "feature")
        state_tool.set_focus(self.record.state, "lane-1", "next: building while other lands", state="waiting",
                             waiting_on="other")
        self.run_queue(self.record, "other")
        row = self.row()
        self.assertEqual((row["focus"], row["state"], row["waitingOn"]),
                         ("next: building while other lands", "working", None))

    def test_a_lane_saying_the_queues_exact_words_itself_returns_to_the_state_it_waited_from(self) -> None:
        # The same words from the lane are the lane's word, not the queue's: it returns as any other wait ends.
        self.own_lane_waits(other_queued=True)
        self.run_queue(self.record, "feature")
        state_tool.set_focus(self.record.state, "lane-1", "feature merged", state="waiting", waiting_on="other")
        self.assertNotEqual(self.row().get("focusBy"), "runner")
        self.run_queue(self.record, "other")
        row = self.row()
        self.assertEqual((row["focus"], row["state"], row["waitingOn"]), ("feature merged", "working", None))

    def test_a_reconcile_records_the_merge_and_the_lane_still_waits(self) -> None:
        head = self.own_lane_waits()
        snapshot = self.directory / "forge.json"
        snapshot.write_text(json.dumps({"takenAt": state_tool.now(), "source": "forge",
                                        "items": [{"subject": "feature", "state": "merged",
                                                   "changeRequest": "change 7", "head": head}]}))
        state_tool.reconcile(self.record.state, [snapshot])
        self.assertEqual(self.record.item("feature")["stage"], "merged")
        self.assertStillWaits("feature merged")

    def test_a_stop_returns_the_lane_to_the_lead(self) -> None:
        self.own_lane_waits()
        self.candidate(self.record, {"tests/test_new.txt": "FAIL\n"}, name="broken")
        self.record.lead_write(lambda state: state_tool.patch(
            self.record.state, writer="lead", version=state["version"],
            changes={"queue": [entry for entry in state["queue"] if entry["subject"] != "feature"]}))
        self.assertStopped(self.run_queue(self.record, "broken"), "check_failed")
        row = self.row()
        self.assertEqual((row["focus"], row["waitingOn"]), ("broken stopped: check_failed", "lead"))
        self.assertNotEqual(row["state"], "waiting")
        self.assertEqual(state_tool.state_errors(state_tool.read_state(self.record.state)), [])

    def test_an_interrupted_merge_is_journalled_once_and_recorded_by_the_reconcile(self) -> None:
        head = self.own_lane_waits()
        self.record.lead_write(lambda state: state_tool.patch(
            self.record.state, writer="runner", version=state["version"], selector="queue[subject=feature]",
            assignments={"/stage": "merging"}))
        self.record.runner().recover()
        self.record.runner().recover()
        stops = [entry for entry in state_tool.read_journal(self.record.state)
                 if entry["kind"] == "candidate.stopped" and entry.get("subject") == "feature"]
        self.assertEqual([entry["data"]["reason"] for entry in stops], ["interrupted"])
        self.assertEqual(self.record.item("feature")["stage"], "stopped")
        snapshot = self.directory / "forge.json"
        snapshot.write_text(json.dumps({"takenAt": state_tool.now(), "source": "forge",
                                        "items": [{"subject": "feature", "state": "merged",
                                                   "changeRequest": "change 7", "head": head}]}))
        state_tool.reconcile(self.record.state, [snapshot])
        self.assertEqual(self.record.item("feature")["stage"], "merged")
        self.assertEqual(state_tool.state_errors(state_tool.read_state(self.record.state)), [])


class RunReadsTests(MergeQueueTestCase):
    """A queue run reads what can't change within it once: the full workRoot guard, the top level, the binding at each
    base commit, each branch name's validity and the schema file by its key. It checks the work folder again before
    each delete, and a step's load reuses prepared's only while nothing lies between them."""

    keep_adopters = True
    # One candidate's run at the base, as the characterization recorded it: git calls, loads (each of 9 git calls), full
    # guards, and schema loads, each of which read and checked the schema file.
    BASE = {"git": 144, "load": 6, "guard": 6, "schema": 195}

    def counted(self, adopter: Adopter, *subjects: str, **options: object) -> tuple[list, dict, list[int]]:
        """Run the queue, counting its git calls, its loads with the git calls each made, its full guards and the
        schema file's reads."""
        counts = {"git": 0, "load": 0, "guard": 0, "schema": 0, "bindingShows": 0}
        per_load: list[int] = []
        real_git, real_load, real_guard = queue.Runner.git, queue.Runner.load, queue.Runner.guard_work_root
        real_parse = state_tool._parse_schemas

        def git(runner, *args, **kwargs):
            counts["git"] += 1
            if per_load and loading:
                per_load[-1] += 1
            # The binding read at a commit; the slot and the turn's claim read it by ref, before the base is fetched.
            if args[:1] == ("show",) and any(re.fullmatch(rf"[0-9a-f]{{40}}:{re.escape(queue.BINDING_PATH)}", str(arg))
                                              for arg in args):
                counts["bindingShows"] += 1
            return real_git(runner, *args, **kwargs)

        loading: list[bool] = []

        def load(runner):
            counts["load"] += 1
            per_load.append(0)
            loading.append(True)
            try:
                return real_load(runner)
            finally:
                loading.pop()

        def guard(runner):
            counts["guard"] += 1
            return real_guard(runner)

        def parse(data):
            counts["schema"] += 1
            return real_parse(data)

        # The schema file is read afresh for this run, as a new process would.
        state_tool._SCHEMAS.clear()
        with mock.patch.object(queue.Runner, "git", git), mock.patch.object(queue.Runner, "load", load), \
                mock.patch.object(queue.Runner, "guard_work_root", guard), \
                mock.patch.object(state_tool, "_parse_schemas", parse):
            results = self.run_queue(adopter, *subjects, **options)
        return results, counts, per_load

    def assertMerged(self, results: list) -> None:
        self.assertEqual(results[-1].document()["outcome"], "merged", results[-1].document()["stop"])

    def test_one_candidates_run_guards_once_reads_the_schema_once_and_makes_fewer_git_calls(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        results, counts, per_load = self.counted(adopter, "feature")
        self.assertMerged(results)
        # Recorded at the head: each falls below the base's, and the step's own loads make no git call.
        self.assertEqual({key: counts[key] for key in self.BASE}, {"git": 97, "load": 6, "guard": 1, "schema": 1})
        for key in ("git", "guard", "schema"):
            self.assertLess(counts[key], self.BASE[key], key)
        self.assertEqual(counts["bindingShows"], 1, "one base commit, so its binding is read once")
        # prepared's load, then its step's: sync, check and merge each take prepared's with no git call.
        self.assertEqual(len(per_load), 6)
        self.assertEqual(per_load[1::2], [0, 0, 0], per_load)
        self.assertTrue(all(calls > 0 for calls in per_load[0::2]), per_load)

    def once(self, act: Callable[[], None]) -> Callable[[object, str], None]:
        """A seam that acts the first time it runs and never again."""
        done: list[bool] = []

        def seam(runner, subject) -> None:
            if not done:
                done.append(True)
                act()

        return seam

    def foreign_checkout(self, adopter: Adopter) -> Path:
        path = adopter.work / "planted"
        run("worktree", "add", "--quiet", "--detach", str(path), cwd=adopter.operator)
        return path

    def precious_folder(self, adopter: Adopter) -> Path:
        folder = adopter.root / "precious"
        folder.mkdir(exist_ok=True)
        (folder / "keep.txt").write_text("the operator's own file\n")
        return folder

    def assertRefusedFor(self, results: list, rule: str) -> None:
        document = self.assertStopped(results, "binding_invalid")
        self.assertEqual(document["outcome"], "refused")
        self.assertIn(rule, document["stop"]["detail"])

    def test_a_checkout_or_link_planted_after_the_guard_is_refused_before_start_deletes(self) -> None:
        for planted in ("checkout", "link", "dangling link"):
            with self.subTest(planted):
                adopter = self.adopter()
                self.candidate(adopter)
                # An earlier, killed run's folder, which start() would delete.
                leftover = adopter.work / "checkouts" / "leftover.txt"
                leftover.parent.mkdir(parents=True)
                leftover.write_text("left by a killed run\n")
                precious = self.precious_folder(adopter)
                real_guard = queue.Runner.guard_work_root

                def guard(runner) -> None:
                    real_guard(runner)
                    if planted == "checkout":
                        self.foreign_checkout(adopter)
                    else:
                        shutil.rmtree(adopter.work / "checkouts")
                        # A link to nothing is no folder, yet start() would make one through it.
                        target = precious if planted == "link" else adopter.root / "missing"
                        (adopter.work / "checkouts").symlink_to(target, target_is_directory=True)

                with mock.patch.object(queue.Runner, "guard_work_root", guard):
                    results = self.run_queue(adopter, "feature")
                self.assertRefusedFor(results, "checkout of the repository" if planted == "checkout" else "symlink")
                self.assertTrue((precious / "keep.txt").exists())
                if planted == "checkout":
                    self.assertTrue(leftover.exists(), "start() deleted nothing")

    def test_a_checkout_or_link_planted_after_the_guard_is_refused_before_the_hooks_folder_is_emptied(self) -> None:
        for planted in ("checkout", "link"):
            with self.subTest(planted):
                adopter = self.adopter()
                self.candidate(adopter)
                precious = self.precious_folder(adopter)
                hooks = adopter.work / "empty-hooks"
                leftover = hooks / "pre-commit"

                def plant() -> None:
                    # After sync's start(): the check step's load is the next to empty the hooks folder.
                    if planted == "checkout":
                        leftover.write_text("a hook a killed run left\n")
                        self.foreign_checkout(adopter)
                    else:
                        shutil.rmtree(hooks)
                        hooks.symlink_to(precious, target_is_directory=True)

                results = self.run_queue(adopter, "feature", seams={"after_start": self.once(plant)})
                self.assertRefusedFor(results, "checkout of the repository" if planted == "checkout" else "symlink")
                self.assertEqual(results[-1].document()["subcommand"], "check")
                self.assertTrue((precious / "keep.txt").exists())
                if planted == "checkout":
                    self.assertTrue(leftover.exists(), "the hooks folder was not emptied")

    def test_a_base_whose_binding_names_a_refused_work_root_is_refused_before_start_deletes(self) -> None:
        for work_root, rule in (("tools", "tracked"), (".unignored", "must be ignored")):
            with self.subTest(work_root):
                adopter = self.adopter()
                self.candidate(adopter)
                kept = adopter.operator / work_root / "checkouts" / "precious.txt"

                def move() -> None:
                    kept.parent.mkdir(parents=True, exist_ok=True)
                    kept.write_text("the operator's own file\n")
                    adopter.advance_base({queue.BINDING_PATH: json.dumps({**adopter.binding, "workRoot": work_root},
                                                                         indent=2) + "\n"})

                results, counts, _ = self.counted(adopter, "feature", seams={"after_start": self.once(move)})
                self.assertRefusedFor(results, rule)
                self.assertTrue(kept.exists())
                self.assertEqual(counts["guard"], 2, "the new workRoot was guarded in full")

    def test_a_base_moved_during_start_is_caught_by_the_next_step_and_synced_again_without_another_guard(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        moved: list[str] = []
        move = self.once(lambda: moved.append(adopter.advance_base({"src/other.txt": "other\n"})))
        results, counts, _ = self.counted(adopter, "feature", seams={"after_start": move})
        self.assertMerged(results)
        outcomes = [(result.document()["subcommand"], result.document()["outcome"]) for result in results]
        # sync took prepared's load, from before the move, as a move during the step would leave it: the check refused
        # the stale base, and the candidate synced again on the moved one.
        self.assertEqual(outcomes, [("sync", "synced"), ("check", "stopped"),
                                    ("sync", "synced"), ("check", "checked"), ("merge", "merged")])
        self.assertEqual(results[1].document()["stop"]["reason"], "base_moved")
        self.assertEqual(results[2].document()["baseHead"], moved[0])
        self.assertEqual(counts["guard"], 1, "the same workRoot at a new base is not guarded again")
        self.assertEqual(counts["bindingShows"], 2, "one read for each base commit")

    def test_a_record_write_between_prepared_and_its_step_makes_the_step_load_again(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        write = self.once(lambda: adopter.lead_set("feature", title="Retitled while the queue ran"))
        results, _, per_load = self.counted(adopter, "feature", seams={"after_start": write})
        self.assertMerged(results)
        # sync's own load fetched again; check's and merge's took prepared's.
        self.assertGreater(per_load[1], 0, per_load)
        self.assertEqual(per_load[3::2], [0, 0], per_load)

    def test_a_record_replaced_at_the_same_size_and_time_but_a_new_inode_makes_the_step_load_again(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        state = adopter.state / state_tool.STATE_FILE

        def replace() -> None:
            before = state.stat()
            copied = adopter.state / "state.copy"
            shutil.copyfile(state, copied)
            os.utime(copied, ns=(before.st_atime_ns, before.st_mtime_ns))
            os.replace(copied, state)
            after = state.stat()
            self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns))
            self.assertNotEqual(after.st_ino, before.st_ino)

        results, _, per_load = self.counted(adopter, "feature", seams={"after_start": self.once(replace)})
        self.assertMerged(results)
        self.assertGreater(per_load[1], 0, per_load)

    def test_a_record_written_while_prepareds_load_reads_it_makes_the_step_load_again(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        real_load, real_catalogue = queue.Runner.load, queue.Runner.catalogue
        loading: list[bool] = []
        written: list[bool] = []

        def load(runner):
            loading.append(True)
            try:
                return real_load(runner)
            finally:
                loading.pop()

        def catalogue(runner):
            if loading and not written:
                # Written after the load took the record's key, while it works out what it reads from the record.
                written.append(True)
                adopter.lead_set("feature", title="Retitled during the load")
            return real_catalogue(runner)

        with mock.patch.object(queue.Runner, "load", load), mock.patch.object(queue.Runner, "catalogue", catalogue):
            results, _, per_load = self.counted(adopter, "feature")
        self.assertMerged(results)
        self.assertTrue(written)
        # The key names the record from before the write, so sync's own load reads again.
        self.assertGreater(per_load[1], 0, per_load)

    def test_a_release_sees_a_base_moved_during_start_and_releases_the_landed_commit(self) -> None:
        adopter = self.adopter()
        # The commit that lands during start(), made first so the release can name it.
        run("fetch", "--quiet", "origin", cwd=adopter.lane)
        run("checkout", "--quiet", "-B", "landing", "origin/main", cwd=adopter.lane)
        adopter.write(adopter.lane, "src/other.txt", "other\n")
        run("add", "--all", cwd=adopter.lane)
        run("commit", "--quiet", "-m", "lands during start", cwd=adopter.lane)
        landed = run("rev-parse", "HEAD", cwd=adopter.lane)
        land = self.once(lambda: run("push", "--quiet", "origin", "landing:main", cwd=adopter.lane))
        runner = adopter.runner(seams={"after_start": land})
        document = runner.run_command("release", [landed], "operator")[0].document()
        # A release taking prepared's load would hold the base from before the push, and refuse the landed commit.
        self.assertEqual(document["outcome"], "released", document["stop"])
        self.assertEqual(document["baseHead"], landed)

    def test_a_lanes_hand_off_during_serves_wait_is_seen_by_the_next_read(self) -> None:
        adopter = self.adopter()
        polls: list[float] = []

        def sleep(seconds: float) -> None:
            polls.append(seconds)
            if len(polls) == 1:
                self.candidate(adopter)
            elif adopter.item("feature")["stage"] == "merged":
                raise StopServing

        with self.assertRaises(StopServing):
            queue.serve(adopter.operator, adopter.state, remote="origin", base="main", poll=0, sleep=sleep)
        self.assertEqual(adopter.item("feature")["stage"], "merged")

    def test_a_binding_is_read_once_per_commit_and_each_caller_gets_its_own_copy(self) -> None:
        adopter = self.adopter()
        runner = adopter.runner()
        self.addCleanup(shutil.rmtree, runner._bootstrap_hooks, True)
        head = runner.fetch("main", "base")
        shows: list[tuple] = []
        real_git = queue.Runner.git

        def git(this, *args, **kwargs):
            if args[:1] == ("show",):
                shows.append(args)
            return real_git(this, *args, **kwargs)

        with mock.patch.object(queue.Runner, "git", git):
            first = runner.read_binding(head)
            first["workRoot"] = "elsewhere"
            first["prepare"].append(["changed"])
            second = runner.read_binding(head)
        self.assertEqual(len(shows), 1, shows)
        self.assertEqual(second["workRoot"], str(adopter.work))
        self.assertEqual(second["prepare"], [])
        # A refused binding is kept with its refusal.
        adopter.lane_commit("broken", {queue.BINDING_PATH: "{}\n"})
        broken = runner.fetch("broken", "broken")
        shows.clear()
        with mock.patch.object(queue.Runner, "git", git):
            for _ in range(2):
                with self.assertRaises(queue.Stop) as refused:
                    runner.read_binding(broken)
                self.assertEqual(refused.exception.reason, "binding_invalid")
        self.assertEqual(len(shows), 1, shows)

    def test_a_schema_file_replaced_mid_run_is_read_again(self) -> None:
        adopter = self.adopter()
        self.candidate(adopter)
        schemas = self.directory / "schemas.json"
        shutil.copyfile(queue.delivery_state.SCHEMA_FILE, schemas)

        def replace() -> None:
            text = json.loads(schemas.read_text(encoding="utf-8"))
            text["unused/1"] = {"type": "object"}
            replacement = self.directory / "schemas.new"
            replacement.write_text(json.dumps(text, indent=2) + "\n", encoding="utf-8")
            os.replace(replacement, schemas)

        with mock.patch.object(state_tool, "SCHEMA_FILE", schemas):
            results, counts, _ = self.counted(adopter, "feature", seams={"after_start": self.once(replace)})
        self.assertMerged(results)
        self.assertEqual(counts["schema"], 2, "read once, and once more after the replace")


class ConditionalIntegrationTests(unittest.TestCase):
    """Installed writer and local atomic forge. Only the forthcoming wait and approval producers are simulated."""
    run_quietly = True

    def test_direct_and_final_require_current_decisions_and_both_heads(self):
        self.exercise_integration(resume=False)

    def test_resume_confirmed_preparation_and_verify_durable_merge_receipts(self):
        self.exercise_integration(resume=True)

    def exercise_integration(self, *, resume):
        from tests.test_run_delivery import StrategyDelivery, setup_delivery, sh

        for final in (False, True):
            def setup(fx):
                path = setup_delivery(fx)
                if final:
                    doc = json.loads(path.read_text())
                    doc["integrationTarget"] = "main"
                    path.write_text(json.dumps(doc, indent=2) + "\n")
                return path

            example = StrategyDelivery(self, setup=setup, autonomy="guided")
            example.accept()
            example.go("lead-init")
            example.terminal("controls.py", "critical", "--delivery", example.delivery)
            state = example.show()
            if final:
                for item in state["planned"]:
                    item.update(stage="settled", noChange=dict(evidence="covered", baseHead=example.head,
                                handedAt="2026-12-01T00:00:00Z", settledAt="2026-12-01T00:00:00Z"))
            else:
                candidate = sh("git", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "checked",
                               cwd=example.root).stdout.strip()
                handed = example.head if resume else candidate
                sh("git", "push", "-q", "origin", f"{handed}:refs/heads/story", cwd=example.root)
                state["planned"] = [item for item in state["planned"] if item["subject"] != "FX-2"]
                state["queue"] = [dict(order=0, subject="FX-2", title="Work", lane="lane-1", stage="merging",
                                       head=handed, syncedHead=candidate, leadInputs=[], reportedRounds=2,
                                       runId=None, checks=[])]
            (example.record / "state.json").write_text(json.dumps(state, indent=2) + "\n")
            if final:
                example.refresh_grants(example.scope(integration=True))
            hold = ["--delivery", example.delivery]
            if not resume:
                example.terminal("controls.py", "hold", *hold)
                self.assertIn("Integration held", example.terminal("controls.py", "show", *hold))
            driver = r"""
import copy, json, sys, time, subprocess
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import controls
import merge_queue as queue
writer = controls.writer
state = controls.decisions.state
delivery = "FX-1"
final = sys.argv[2] == "True"
with writer.locked(delivery) as data:
    pin = data["pin"]
    context = writer.verified(data, integration=final)
directory = Path(pin["directory"])
remote = Path(subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip())
def git(*args, stdin=None):
    return subprocess.check_output(["git", *args], text=True, cwd=remote, input=stdin).strip()
class Conditional:
    conditional_heads = True
    omit = None
    calls = 0
    applied = {}
    def inspect(self, request):
        rows = {}
        for key, scope in request["scopes"].items():
            facts = copy.deepcopy(writer.assess(data, context, key))
            facts["scope"] = facts["grant"]["scope"] = scope
            facts["evidence"] = {
              name: dict(scope=scope, check=name, role=role, actor="worker-"+name, independent=True,
                         record="proof-"+name, attestation="signature-"+name, result="passed", fresh=True)
              for name, role in (("tests","command"), ("smoke","command"), ("independent","reviewer"),
                                 ("adversarial","adversarial")) if name != self.omit}
            edit = copy.deepcopy(pin["edit"])
            edit["preferences"]["assurance"] = "critical"
            proposal = writer.strategy.proposal(dict(version=1, delivery=scope["delivery"], outcome=facts["outcome"], **edit),
                                                facts, context["policy"], context["strategy"], context["source"]["policyCommit"])
            facts["decisions"] = {name: dict(scope=scope, actor=facts["grant"]["operator"], fresh=True,
                                      result="approved", revision=proposal["revision"], evidenceDigest=proposal["evidenceDigest"])
                                  for name in ("integration", "human") if name != self.omit}
            if self.omit in ("target","candidate"):
                facts["decisions"]["human"]["scope"] = dict(scope, **{self.omit: "stale"})
            rows[key] = facts
        result = dict(request=request, facts=rows, authority=True, checks=True, review=True, expiresAt=time.time()+60)
        if self.omit in ("checks", "review", "authority"):
            result[self.omit] = False
        elif self.omit == "echo":
            result["request"] = dict(request, branch="other")
        elif self.omit == "expire":
            result["expiresAt"] = time.time()+0.1
        step = request["step"]
        if step in self.applied:
            result["applied"] = dict(step=step, operation=self.applied[step], evidence="live refs",
                                     target=git("rev-parse", request["base"]), candidate=git("rev-parse", request["branch"]))
            if isinstance(self.omit, tuple) and self.omit[0] == step:
                field = self.omit[1]
                result["applied"][field] = "" if field == "evidence" else "wrong"
        return result
    def apply(self, request, digest, authorize):
        if self.omit == "late hold":
            state.merge_held = lambda journal: {"FX-2"}
        if self.omit == "expire":
            time.sleep(0.12)
        operation = authorize()
        self.operation = operation
        self.calls += 1
        step = request["step"]
        action = dict(move="update refs/heads/{branch} {candidate} {handed}\nverify refs/heads/{base} {target}",
                      ready="verify refs/heads/{branch} {candidate}\nverify refs/heads/{base} {target}").get(
                      step, "verify refs/heads/{branch} {candidate}\nupdate refs/heads/{base} {candidate} {target}")
        git("update-ref", "--stdin", stdin=("start\n"+action+"\nprepare\ncommit\n").format(**request))
        self.applied[step] = operation
        if self.omit == "after "+step:
            state.merge_held = lambda journal: {"FX-2"}
        if self.omit == "lost":
            raise OSError("lost forge receipt")
        return dict(status="applied", operation=operation, evidence="local transaction")
adapter = Conditional()
if final:
    target = "main"
    candidate = context["source"]["head"]
    def attempt():
        controls.promote(delivery, adapter)
else:
    target = pin["branch"]
    candidate = context["state"]["queue"][0]["syncedHead"]
    runner = queue.Runner(Path.cwd(), directory, remote="origin", base=target, conditional=adapter)
    values = runner.context("FX-2", context["source"]["head"]).with_values(expectedHead=candidate, handed=candidate, branch="story")
    def attempt():
        runner.forge_step("merge", ["unreachable"], Path.cwd(), values, 10)
def refused():
    try:
        attempt()
    except (writer.Held, queue.Stop) as error:
        assert adapter.calls == 0, error
        with writer.locked(delivery) as current:
            assert not current.get("integrations")
        return str(error)
    raise AssertionError("unexpected promotion")
if sys.argv[3] == "resume":
    state.approvals_current = lambda entries, record: record == directory
    state.merge_held = lambda journal: set()
    if final:
        attempt()
        assert list(adapter.applied) == ["promote"]
    else:
        # The fixture already has a checked pair. Use the real runner and remote,
        # substituting only the binding lookup, staging checkout and candidate reader.
        runner.binding = dict(checkTimeoutSeconds=10, ready=["unreachable"], merge=["unreachable"])
        runner.load = lambda: git("rev-parse", target)
        runner.checkout = lambda *args, **kwargs: Path.cwd()
        runner.resolve = lambda *args: ("story", git("rev-parse", "story"))
        runner.render = lambda: None
        runner.push(candidate, "FX-2")
        def merge():
            runner.set_item("FX-2", stage="checked")
            result = queue.Result("merge", "FX-2")
            runner.merge("FX-2", result)
            assert result.outcome == "merged"
        handed = git("rev-parse", "story")
        assert handed != candidate
        git("update-ref", "refs/heads/story", candidate, handed)
        try:
            merge()
            raise AssertionError("resumed without a receipt")
        except queue.Stop as error:
            assert "without a confirmed receipt" in str(error) and not adapter.calls, error
        git("update-ref", "refs/heads/story", handed, candidate)
        for after in ("move", "ready"):
            adapter.omit = "after "+after
            try:
                merge()
                raise AssertionError("a late hold did not stop the next step")
            except queue.Stop as error:
                assert "outstanding" in str(error), error
            state.merge_held = lambda journal: set()
            count = adapter.calls
            for field in ("operation", "candidate", "target", "step", "evidence"):
                adapter.omit = (after, field)
                try:
                    merge()
                    raise AssertionError(("continued without independent proof", after, field))
                except queue.Stop as error:
                    assert "original branch" in str(error) and adapter.calls == count, error
        adapter.omit = None
        merge()
        assert list(adapter.applied) == ["move","ready","merge"]
    assert adapter.calls == len(adapter.applied)
    with writer.locked(delivery) as current:
        assert git("rev-parse", target) == candidate
        assert all(current["integrations"][op]["status"] == "applied" for op in adapter.applied.values())
    print("confirmed")
    sys.exit(0)
adapter.conditional_heads = False
assert "unavailable" in refused()
adapter.conditional_heads = True
# The real readers answer: this fixture's record has no plan.json, so its approvals can't be verified.
assert "Verify approvals" in refused()
state.approvals_current = state.merge_held = None
assert "Approval checks unavailable" in refused()
state.approvals_current = lambda entries, record: record == directory
state.merge_held = lambda journal: set()
if sys.argv[3] == "held":
    assert "Integration held" in refused()
    print("held")
    sys.exit(0)
state.approvals_current = lambda entries, record: False
assert "Verify approvals" in refused()
state.approvals_current = lambda entries, record: record == directory
state.merge_held = lambda journal: {"FX-2"}
assert "outstanding" in refused()
state.merge_held = lambda journal: set()
for item in ("target", "candidate", "tests", "smoke", "independent", "adversarial", "human", "integration"):
    adapter.omit = item
    reason = refused()
    assert "human decisions" in reason, (item, reason)
for item in ("checks", "review", "authority", "echo", "expire"):
    adapter.omit = item
    reason = refused()
    assert ("Refresh" if item == "expire" else "unavailable") in reason, (item, reason)
adapter.omit = "late hold"
assert "outstanding" in refused()
state.merge_held = lambda journal: set()
adapter.omit = None
original = git("rev-parse", target)
assert original != candidate
git("update-ref", "refs/heads/"+target, candidate, original)
refused()
git("update-ref", "refs/heads/"+target, original, candidate)
adapter.omit = "lost"
try:
    attempt()
except (writer.Held, queue.Stop) as error:
    assert "unknown" in str(error), error
else:
    raise AssertionError("lost receipt was confirmed")
try:
    attempt()
except (writer.Held, queue.Stop):
    pass
for bad in ("identity", "evidence"):
    def inspect(identity):
        if bad == "identity":
            identity["operation"] = "different"
        return dict(status="applied", identity=identity, evidence="" if bad == "evidence" else "another attempt")
    try:
        controls.reconcile_forge(delivery, adapter.operation, inspect)
        raise AssertionError("settled without the exact proof")
    except writer.Held:
        with writer.locked(delivery) as current:
            assert current["integrations"][adapter.operation]["status"] == "pending"
assert controls.reconcile_forge(delivery, adapter.operation, lambda identity:
    dict(identity=identity, evidence="forge record", status="applied")) == "applied"
assert git("rev-parse", target) == candidate and adapter.calls == 1
print("landed")
"""
            def exercise(mode, script=driver):
                return sh(PY, "-I", "-B", "-c", script, example.scripts, final, mode, cwd=example.root,
                          env=example.fx.env, check=False)
            if resume:
                done = exercise("resume")
                self.assertEqual(done.returncode, 0, done.stderr[-1800:])
                self.assertEqual(done.stdout.strip(), "confirmed")
                continue
            done = exercise("held")
            self.assertEqual(done.returncode, 0, done.stderr[-1800:])
            self.assertEqual(done.stdout.strip(), "held")
            example.terminal("controls.py", "release", *hold)
            example.paired("hold")
            example.paired("release")
            self.assertNotIn("Integration held", example.terminal("controls.py", "show", *hold))
            done = sh(PY, "-I", "-B", "-c", driver, example.scripts, final, "released", cwd=example.root, env=example.fx.env,
                      check=False)
            self.assertEqual(done.returncode, 0, done.stderr[-1800:])
            self.assertEqual(done.stdout.strip(), "landed")
