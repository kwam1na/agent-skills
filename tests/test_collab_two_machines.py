"""Two machines, end to end: one shared delivery written by two clones of one bare remote, from its plan's first draft
to its adoption, driven only through the commands an engineer runs and the supervisors those commands start.

Seat a is the run-delivery fixture's first checkout and seat b a second clone of its remote, each with its own state
directory. Nothing here pushes, fetches or ingests a partition: every write travels through the running supervisors'
sync loops, with `collab.pollSeconds` at 2. After each step both records compose to the same state and hold the same
journal origins in an order consistent with causality. A peer's record is read from its files, never asked to ingest.

Each step is judged in passes of the two sync loops (decision 6 of the steady-tests plan), not in seconds. A shim in
every sync loop's process holds the loop at the start of each pass until the row has read both records there, so a
step's passes are exactly those begun before its convergence was first seen. A step may take two passes of each loop
toward its last entry: its writer's counted from the entry, its peer's from when the writer's push of it landed, which
the shim also logs (decision 153). One that takes more fails the row once the delivery has run to its end, so one run
judges every step. Wall time is only a backstop, which fails by name.
"""

from __future__ import annotations

import ast
import contextlib
import datetime
import fcntl
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_delivery_views_hosted as publisher_fixtures
from tests import test_collab_partitions as partitions
from tests.collab_remotes import assert_fast_forwards_only
from tests.quiet_git import quiet_clone, quieten
from tests.test_planning_record import B_SECTION, KEY, PlanningRecordCase, journal, record
from tests.test_run_delivery import CACHED_MAIN, POSIX_ONLY, commit, nothing_was_hard, plan_delivery, sh, write_results
from tests.test_run_delivery_supervisor import hand_off, supervised, wait_for
from tests.test_run_delivery_plan_review import OC, results, slug_store
from tests.test_run_delivery_tracker import FAKE_ADAPTER, WORKFLOW, blank_store

# The hosted publisher reaches the fake origin on loopback in place of the configured one, on both machines.
SHIM = """import http.client
Real = http.client.HTTPConnection
def fixture(host, port=None, timeout=None, context=None):
    assert host == "deliveries.example.com"
    return Real("127.0.0.1", {port}, timeout=timeout)
http.client.HTTPSConnection = fixture
"""

# In a sync loop's process, each pass boundary the loop reaches, logged with its record folder, the wall-clock time
# and a key: the first when the process starts, and one each time the loop's own poll sleep returns, which `polled`
# marks. Each push of the loop's partition that succeeds is logged too, once git says so, with the tip it pushed. With COLLAB_PASS_GATE set, the loop then waits there, before its pass begins, until the row writes the key's
# file in that folder; past COLLAB_PASS_GATE_SECONDS it goes on, and logs that the pass began ungated.
PASSES_SHIM = """
def passes():
    import json, os, sys, time
    log = os.environ.get("COLLAB_PASS_LOG")
    if not log or sys.argv[:1] == [] or not sys.argv[0].endswith("collab.py") or sys.argv[1:2] != ["serve"]:
        return
    folder = os.path.realpath(sys.argv[sys.argv.index("--dir") + 1])
    gate = os.environ.get("COLLAB_PASS_GATE")
    limit = float(os.environ.get("COLLAB_PASS_GATE_SECONDS", "30"))
    real = time.sleep
    count = [0]
    def write(mark):
        with open(log, "a") as out:
            out.write(json.dumps(mark) + "\\n")
    def boundary(polled):
        count[0] += 1
        key = f"{os.getpid()}-{count[0]}"
        write({"dir": folder, "at": time.time(), "polled": polled, "key": key})
        if not gate:
            return
        deadline = time.monotonic() + limit
        while not os.path.exists(os.path.join(gate, key)):
            if time.monotonic() >= deadline:
                write({"dir": folder, "at": time.time(), "key": key, "ungated": True})
                return
            real(0.01)
    def sleep(seconds):
        real(seconds)
        if sys._getframe(1).f_code.co_name == "serve":
            boundary(True)
    time.sleep = sleep
    import subprocess
    run = subprocess.run
    def pushing(args, *rest, **options):
        result = run(args, *rest, **options)
        refs = [arg.split(":")[0] for arg in args if isinstance(arg, str) and arg.startswith("refs/agent-skills/")] \
            if isinstance(args, (list, tuple)) and list(args[:2]) == ["git", "push"] else []
        if refs and result.returncode == 0:
            landed, repo = time.time(), os.path.realpath(str(options.get("cwd") or os.getcwd()))
            tip = run(["git", "rev-parse", refs[0]], cwd=repo, capture_output=True, text=True).stdout.strip()
            write({"dir": folder, "at": landed, "push": refs[0], "tip": tip, "repo": repo})
        return result
    subprocess.run = pushing
    boundary(False)
passes()
"""

# b's own publishing credential, so a request to the hosted origin says which machine sent it.
B_TOKEN = "SYNTHETIC_PUBLISHER_CANARY_" + "b" * 30

# The section nobody was given, which b asks for and a's supervisor grants.
A_SECTION = "### S1 (FX-2). Thing one (AC1). Regex `/api/one$`"

RUN_QUIETLY = True  # two supervisors, each with its live view and sync loop, and real git throughout

# What each step may take in passes, fixed before it was measured (decision 6 of the steady-tests plan): a sync loop
# pushes and ingests once a pass, so an entry needs one pass of its writer's loop and one of its peer's, and a step may
# take this many passes of each loop toward its last entry. A poll that did nothing counts as a pass. The writer's
# passes count from the entry, its peer's from when the writer's push of it landed (decision 153): a peer pass begun
# while the push is in flight can ingest nothing, and counting it would measure the push's latency, not passes.
PASSES_PER_LOOP = 2
# The answers each convergence step waits for: entries the other machine's supervisor writes, not the sync loop, whose
# time to write is recorded apart. Every step the row measures is listed here.
ANSWERS = {
    "after the admission": (),
    "after the grant": ("scope.transferred",),
    "after the section's transfer": (),
    "after the feedback": (),
    "after both endorsements": (),
    "after lead-init": (),
    "after the lanes split": (),
    "after a's queue merged b's candidate": ("candidate.merged",),
    "after b's queue merged a's candidate": ("candidate.merged",),
    "after delivery moved to b": (),
    "after the hand-back": (),
    "after the close": ("delivery.closed",),
}
# How long a step may take at all before the row fails by its name: a backstop, never the verdict on the step.
BACKSTOP_SECONDS = 120
# How long b's supervisor has to stop once a's archived close reaches it.
STOP_SECONDS = 30
# The environment variable naming a file each step's measurement is appended to, one JSON line a step.
MEASUREMENTS = "TWO_MACHINES_MEASUREMENTS"
# The fields a record keeps for its own machine only, which the two machines never compare (D6's `local` rows).
LOCAL_META = ("updatedAt", "writerGeneration", "closing")


def tracker_publisher_entry() -> dict:
    """The binding's tracker publisher, from the release the fixture runs, as lead-setup adds it."""
    return {"id": "tracker", "argv": [sys.executable, "-B", ".agent-skills/current/skills/run-delivery/scripts/"
                                      "tracker_publisher.py", "--state-dir", "{stateDirectory}"], "timeoutSeconds": 600}


def fetch_branch(root: Path, branch: str) -> str:
    """Fetch the remote's `branch` into the clone at `root`: the ref it landed in. It lands in a ref of the test's own,
    since the running supervisors' sync loops fetch `refs/remotes/origin/*` and hold its locks. The empty refmap stops
    git also updating the remote-tracking ref a fetch of a named remote's branch would."""
    ref = f"refs/test/{branch}"
    sh("git", "fetch", "-q", "--refmap=", "origin", f"+refs/heads/{branch}:{ref}", cwd=root)
    return ref


def fetch_base(root: Path) -> str:
    """Fetch the delivery base into the clone at `root`: the ref to add a worktree from."""
    return fetch_branch(root, "feature/FX-1")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A stopped child of this process lingers as a zombie until reaped; it counts as gone.
    with contextlib.suppress(ChildProcessError):
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    return True


def tracker_publisher(generation: Path):
    """The installed generation's tracker publisher, in process: the kinds it posts and the markers it writes."""
    script = generation / "skills/run-delivery/scripts/tracker_publisher.py"
    spec = importlib.util.spec_from_file_location("tracker_publisher_of_the_generation", script)
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def stamp(at: str) -> float:
    """A journal entry's `at`, which the record writes in UTC, as wall-clock seconds."""
    return datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=datetime.timezone.utc).timestamp()


def origins(folder: Path) -> list[tuple[str, int]]:
    return [(entry["origin"]["seat"], entry["origin"]["seq"]) for entry in journal(folder) if entry.get("origin")]


def origin_of(folder: Path, entry: int) -> dict | None:
    """The origin of the record's journal entry `entry`, which is a local id: the same entry has another on the peer."""
    return next((item["origin"] for item in journal(folder) if item["id"] == entry), None)


def settled_origin(folder: Path) -> dict | None:
    """The origin of the merge regionsSettled names, which each machine keeps as its own local id."""
    settled = record(folder).get("regionsSettled")
    return origin_of(folder, settled) if settled else None


def own_log(folder: Path, name: str) -> list[dict]:
    """This machine's own entries of a flow log, never the copies its peers carried to it."""
    path = folder.parent / "flow-log" / f"{KEY}.{name}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []


def run_in_flight(folder: Path) -> bool:
    """Whether a process holds this machine's fullHealth run lock: its run at a head is still going."""
    lock = folder.parent / "flow-log" / f"{KEY}.full-health.lock"
    if not lock.is_file():
        return False
    with open(lock, "a+") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(probe, fcntl.LOCK_UN)
    return False


def shared_state(folder: Path) -> dict:
    """The record's state as both machines must agree on it: everything but the machine-local fields, each seat's
    view of its peers among them, with the entry regionsSettled names by its origin."""
    state = record(folder)
    state.pop("version", None)
    if state.get("regionsSettled"):
        state["regionsSettled"] = settled_origin(folder)
    state["meta"] = {name: value for name, value in state["meta"].items() if name not in LOCAL_META}
    state["meta"].get("collab", {}).pop("peers", None)
    return state


def causal(folder: Path) -> bool:
    """Whether every entry follows each entry its `seen` names, and its own seat's earlier ones."""
    at: dict[tuple[str, int], int] = {}
    for index, entry in enumerate(journal(folder)):
        origin = entry.get("origin")
        if not origin:
            continue
        if origin["seq"] > 1 and at.get((origin["seat"], origin["seq"] - 1), index) >= index:
            return False
        if any(at.get((seat, seq), index) >= index for seat, seq in (origin.get("seen") or {}).items() if seq):
            return False
        at[(origin["seat"], origin["seq"])] = index
    return True


class Boundaries:
    """The sync loops' pass boundaries, which the shim logs and holds: each is read, with `look`, while its loop waits,
    then released, so a pass begun after convergence was first seen is never counted toward it. With no boundary for
    IDLE seconds, as once both supervisors have stopped, it reads anyway: every pass released after a read was read at
    its own boundary first, so no read can count a pass begun after convergence. Runs in a thread of its own beside
    the row; `step` does one round of it, for a test."""

    IDLE = 1.0

    def __init__(self, log: Path, gate: Path, look) -> None:
        self.log, self.gate, self.look = log, gate, look
        self.offset = 0
        self.read_at = time.monotonic()
        self.looks: list[dict] = []
        # Each pass the row let begin: its loop's record folder, when it was released, whether it was a poll's, and
        # the read of both records it was released after.
        self.released: list[dict] = []
        self.ungated: list[dict] = []
        # Each push of a loop's partition that landed: its loop's record folder, when, and the tip it pushed.
        self.pushes: list[dict] = []
        self.tips: dict[tuple[str, str], set] = {}
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.thread.join(10)

    def run(self) -> None:
        while not self.stopping.is_set():
            self.step()
            self.stopping.wait(0.02)

    def marks(self) -> list[dict]:
        """The marks logged since the last read; a last line a loop may still be writing waits for the next."""
        if not self.log.is_file():
            return []
        with open(self.log) as source:
            source.seek(self.offset)
            text = source.read()
        complete = text[:text.rfind("\n") + 1]
        self.offset += len(complete.encode())
        return [json.loads(line) for line in complete.splitlines() if line.strip()]

    def step(self) -> None:
        marks = self.marks()
        if not marks and time.monotonic() >= self.read_at + self.IDLE:
            self.read()
        for mark in marks:
            if "push" in mark:
                with self.lock:
                    self.pushes.append(mark)
                continue
            if mark.get("ungated"):
                with self.lock:
                    self.ungated.append(mark)
                continue
            look = self.read()
            with self.lock:
                (self.gate / mark["key"]).touch()
                self.released.append({"dir": mark["dir"], "at": time.time(), "polled": mark["polled"], "look": look,
                                      "key": mark["key"]})

    def read(self) -> dict | None:
        """Both records as they stand now, kept unless one was caught mid-write."""
        self.read_at = time.monotonic()
        try:
            look = self.look()
        except (OSError, ValueError, KeyError):
            return None
        if look is not None:
            with self.lock:
                self.looks.append(look)
        return look

    def first(self, holds, deadline: float, failure) -> dict:
        """The first read that `holds`, waiting for it until the monotonic `deadline`; past it, AssertionError with
        `failure` of the last read."""
        while True:
            with self.lock:
                found = next((look for look in self.looks if holds(look)), None)
                last = self.looks[-1] if self.looks else None
            if found is not None:
                return found
            if time.monotonic() >= deadline:
                raise AssertionError(failure(last))
            time.sleep(0.05)

    def holds(self, push: dict, origin: tuple[str, int]) -> bool:
        """Whether the partition `push` landed holds the entry `origin`: read from its tip's journal, once a tip."""
        if "origins" in push:  # a push a test logs names what it held
            return list(origin) in push["origins"]
        key = (push["repo"], push["tip"])
        if key not in self.tips:
            shown = subprocess.run(["git", "show", f"{push['tip']}:journal.jsonl"], cwd=push["repo"], capture_output=True,
                                   text=True)
            self.tips[key] = {(entry["origin"]["seat"], entry["origin"]["seq"])
                              for entry in map(json.loads, shown.stdout.splitlines()) if entry.get("origin")}
        return origin in self.tips[key]

    def landed(self, folder: Path, origin: tuple[str, int], before: float) -> float | None:
        """When the first push from the loop over `folder` that held the entry `origin` landed, before `before`."""
        own = os.path.realpath(folder)
        with self.lock:
            pushes = [push for push in self.pushes if push["dir"] == own and push["at"] < before]
        return next((push["at"] for push in pushes if self.holds(push, origin)), None)

    def begun(self, folder: Path, origin: tuple[str, int], before: float, after: float | None = None) -> list[dict]:
        """How many passes of the loop over the record at `folder` began once the entry `origin` was in a record: those
        released, before `before`, after a read that held it. A pass begun after the entry was stamped but before it
        was written could not have seen it."""
        own = os.path.realpath(folder)
        with self.lock:
            return [item for item in self.released if item["dir"] == own and item["at"] < before
                    and (after is None or item["at"] > after) and item["look"] is not None
                    and (origin in item["look"]["a"] or origin in item["look"]["b"])]

    def polled(self, folder: Path) -> bool:
        own = os.path.realpath(folder)
        with self.lock:
            return any(item["dir"] == own and item["polled"] for item in self.released)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class TwoMachinesTests(PlanningRecordCase):
    """The finish line's two-machine delivery, step by step, on one pair of clones: a TestCase on the planning
    record's fixture, which installs the release once per class and keeps git to each clone's own settings."""

    def setUp(self) -> None:
        fx = self.fx = self.fixture()
        binding = fx.main / ".agents/run-delivery.json"
        raw = json.loads(binding.read_text())
        raw["collab"] = {"pollSeconds": 2, "autoGrant": True}
        binding.write_text(json.dumps(raw, indent=2) + "\n")
        commit(fx.main, "two seats, a short poll")
        plan = fx.main / "docs/plan.md"
        plan.write_text(plan.read_text() + "\nIt comes after COLLAB-1.\n")
        commit(fx.main, "the plan names a placeholder key")
        # The fixture delivery with a binding whose queue merges for real, its record left the planning record's, and
        # the fixture's in-app check kept, which b's lane runs and a records evidence from.
        in_app = json.loads(binding.read_text())["inApp"]
        path = plan_delivery(fx, supervised(fx))
        d = json.loads(path.read_text())
        del d["stateDirectory"]
        # FX-3's hand-off needs its loading state held on its pinned request, which b's lane checks.
        d["stories"]["FX-3"].update(pinned=["/api/two$"], inApp=[{"mode": "hold", "pattern": "/api/two$"}])
        # FX-2's lane, on a, runs no in-app check.
        d["stories"]["FX-2"]["inApp"] = "none"
        path.write_text(json.dumps(d, indent=2))
        # One tracker both machines post to, each through its own ledger, and one hosted origin both publish to.
        (fx.main / "tools/fake_adapter.py").write_text(FAKE_ADAPTER)
        self.tracker = fx.tmp / "tracker.json"
        store = blank_store()
        store["issues"] = {key: {"status": "Backlog", "comments": [], "markers": [], "labels": [], "parent": None,
                                 "summary": key} for key in ("FX-1", "FX-2", "FX-3")}
        self.tracker.write_text(json.dumps(store))
        conf = json.loads(binding.read_text())
        conf["tracker"] = {**conf.get("tracker", {}), "argv": [sys.executable, "-B", "tools/fake_adapter.py"]}
        conf["inApp"] = in_app
        binding.write_text(json.dumps(conf, indent=2) + "\n")
        bound = fx.main / ".agents/orchestration.json"
        flow = json.loads(bound.read_text())
        flow["state"]["publishers"] = [tracker_publisher_entry()]
        bound.write_text(json.dumps(flow, indent=2) + "\n")
        (fx.main / ".agents/delivery-views.json").write_text(json.dumps(publisher_fixtures.CFG, indent=2) + "\n")
        commit(fx.main, "FX-1: the record stays the planning record, with its tracker and hosted page")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        sh("git", "switch", "-q", "-c", "lead/FX-1", cwd=fx.main)
        sh("git", "push", "-q", "-u", "origin", "lead/FX-1", cwd=fx.main)
        self.origin = publisher_fixtures.ReceiverTests("test_actual_lost_response_reconciles_and_confirmation_is_fresh_"
                                                       "collection_only")
        self.origin.setUp()
        self.addCleanup(self.origin.doCleanups)
        # Each request's path, which names the delivery's public id, and its credential, in the order they arrived.
        self.requests = requests = []

        class Seen(self.origin.server.RequestHandlerClass):
            def handle_api(self):
                requests.append((self.path, self.headers.get("Authorization")))
                super().handle_api()
        self.origin.server.RequestHandlerClass = Seen
        shim = fx.tmp / "shim"
        shim.mkdir()
        (shim / "sitecustomize.py").write_text(SHIM.format(port=self.origin.server.server_port) + PASSES_SHIM)
        self.passes_log, gate = fx.tmp / "passes.jsonl", fx.tmp / "gate"
        gate.mkdir()
        # The steps that took more than their passes, which fail the row at its end, and every step's measurement.
        self.misses, self.measured = [], []
        # Each sync loop waits at its pass boundary until this has read both records there.
        self.boundaries = Boundaries(self.passes_log, gate, self.look)
        self.boundaries.start()
        self.addCleanup(self.boundaries.stop)
        self.env = {**fx.env, "RUN_DELIVERY_SUPERVISOR": "on", "FIXTURE_PUBLISH_TOKEN": publisher_fixtures.TOKEN,
                    "PYTHONPATH": str(shim), "COLLAB_PASS_LOG": str(self.passes_log), "COLLAB_PASS_GATE": str(gate),
                    "FAKE_TRACKER_STORE": str(self.tracker), "FAKE_TRACKER_TOKEN": "good",
                    "FAKE_TRACKER_WORKFLOW": json.dumps(WORKFLOW)}
        fx.env = {**self.env, "RUN_DELIVERY_SUPERVISOR": "off"}
        self.b_repo = fx.tmp / "b"
        sh("git", "clone", "-q", "-b", "lead/FX-1", fx.origin, self.b_repo)
        quieten(self.b_repo)
        sh("git", "config", "user.name", "Ben", cwd=self.b_repo)

    # -- driving the two machines ---------------------------------------------------------------------------------

    def run_at(self, where: Path, *argv, code: int = 0) -> str:
        """The command's output; `ran` keeps the moment it ended, which a step's reach is measured from."""
        done, out = self.fx.flow(*argv, cwd=where, env=self.env_at(where))
        self.ran = time.monotonic()
        self.assertEqual(done, code, out)
        return out

    def env_at(self, where: Path) -> dict:
        """The environment commands run with on the machine `where` is on: b's publishes with its own credential."""
        return {**self.env, "FIXTURE_PUBLISH_TOKEN": B_TOKEN} if Path(where).is_relative_to(self.b_repo) else self.env

    def stop_supervisors(self, *folders: Path) -> None:
        """Each supervisor the commands started, and its hosted owner, stopped by the pid its lock records."""
        for folder in folders:
            for lock in folder.parent.glob("flow-log/*.supervisor.lock"):
                with_pid = json.loads(lock.read_text() or "{}").get("pid") if lock.is_file() else None
                if isinstance(with_pid, int) and with_pid > 1:
                    try:
                        os.killpg(with_pid, signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        pass
            owner = folder / "hosted-owner.json"
            pid = json.loads(owner.read_text()).get("pid") if owner.is_file() else None
            if isinstance(pid, int) and pid > 1:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def look(self) -> dict | None:
        """Both records as they stand at a pass boundary: when the read began, each record's origins, and whether the
        two have converged. None until both records exist."""
        folders = [getattr(self, name, None) for name in ("a", "b")]
        if None in folders or not all((folder / "journal.jsonl").is_file() for folder in folders):
            return None
        start = time.time()
        # The origins last, just before the boundary is released, so an entry written while the rest is read can't
        # leave the pass that then begins out of the count.
        states = shared_state(self.a) == shared_state(self.b) and causal(self.a) and causal(self.b)
        a, b = set(origins(self.a)), set(origins(self.b))
        return {"start": start, "a": a, "b": b, "converged": a == b and states}

    def converged(self, what: str, since: float) -> None:
        """Both records come to hold the same origins, causally ordered, and the same shared state, with every entry
        either held when this was called: first seen at a pass boundary read, within the backstop of `since`, the moment
        the step's last command ended. That read may come before the command ended: a command writes its entries while
        it runs, and a pass begun once the records had converged is never counted. The step may take two passes of each
        loop toward its last entry, the newest that read holds; more is a miss, which fails the row at its end."""
        required = set(origins(self.a)) | set(origins(self.b))
        begun = self.wall(since)
        look = self.boundaries.first(
            lambda look: look["converged"] and required <= look["a"], since + BACKSTOP_SECONDS,
            lambda last: f"{what}: the two records didn't converge within the {BACKSTOP_SECONDS}s backstop: "
                         + (f"a {sorted(last['a'] ^ last['b'])} differ, states equal: {last['converged']}" if last
                            else "no pass boundary was read"))
        # The entries written since the step's last command, with the seconds after it: a merge or the close is
        # measured from a moment its answer was already written by, so their answers count from the command before it.
        command = self.wall(min(since, getattr(self, "ran", since)))
        written = [item for item in self.written() if item[0] <= look["start"]]
        held = [item for item in written if (item[2]["origin"]["seat"], item[2]["origin"]["seq"]) in look["a"]]
        after = [{"kind": entry["kind"], "by": name, "seconds": round(at - command, 2)}
                 for at, name, entry in written if at > command]
        row = self.measure(what, "converged", begun, look["start"], held[-1][2], written=after,
                           answers=[item for item in after if item["kind"] in ANSWERS[what]])
        self.within(what, row)

    def reaches(self, folder: Path, kind: str, what: str, **data) -> dict:
        """The entry of `kind` (matching `data`) that reaches `folder`: written in its writer's own journal within the
        backstop, then first seen in `folder` at a pass boundary read after it, within the backstop of it. The reach may
        take two passes of each loop after the entry; more is a miss, which fails the row at its end."""
        called = time.monotonic()
        while True:
            found = [(at, entry) for at, _, entry in self.written() if entry["kind"] == kind
                     and all(entry["data"].get(name) == value for name, value in data.items())]
            if found:
                break
            if time.monotonic() >= called + BACKSTOP_SECONDS:
                self.fail(f"{what}: no {kind} was written within the {BACKSTOP_SECONDS}s backstop")
            time.sleep(0.25)
        at, entry = found[-1]
        origin = (entry["origin"]["seat"], entry["origin"]["seq"])
        side = "a" if folder == self.a else "b"
        look = self.boundaries.first(
            lambda look: look["start"] > at and origin in look[side], time.monotonic() + BACKSTOP_SECONDS,
            lambda last: f"{what}: no {kind} reached {folder} within the {BACKSTOP_SECONDS}s backstop")
        self.within(what, self.measure(what, "reached", self.wall(called), look["start"], entry))
        return next(item for item in journal(folder) if item.get("origin") == entry["origin"])

    def within(self, what: str, row: dict) -> None:
        """A step's verdict: no loop began more than its passes after the step's last entry."""
        over = {name: count for name, count in row["passes"].items() if count is not None and count > PASSES_PER_LOOP}
        if over:
            self.missed(f"{what}: took more than {PASSES_PER_LOOP} passes of {', '.join(sorted(over))}'s sync loop "
                        f"toward its last entry", row)

    # -- measuring the steps --------------------------------------------------------------------------------------

    def wall(self, moment: float) -> float:
        """The wall-clock time of the monotonic `moment`: journal entries and the pass log are stamped in it."""
        return time.time() - (time.monotonic() - moment)

    def written(self) -> list[tuple[float, str, dict]]:
        """Each entry a machine wrote itself, read from its own journal: when, which machine, and the entry, oldest
        first."""
        found = []
        for name, folder in (("a", self.a), ("b", self.b)):
            seat = self.tool_seat(folder)
            found += [(stamp(entry["at"]), name, entry) for entry in journal(folder)
                      if (entry.get("origin") or {}).get("seat") == seat]
        return sorted(found, key=lambda item: item[0])

    def passes(self, origin: tuple[str, int], before: float) -> tuple[dict, float | None]:
        """The passes each machine's sync loop began before `before` toward the entry `origin` (decision 153): the
        writer's once the entry was written, and its peer's once the writer's push of it landed, since a pass begun
        while the push is in flight can ingest nothing. With the time the push landed; with no push of it found, the
        peer's count from the entry too."""
        folders = {"a": self.a, "b": self.b}
        writer = next((name for name, folder in folders.items() if self.tool_seat(folder) == origin[0]), None)
        landed = self.boundaries.landed(folders[writer], origin, before) if writer else None
        return {name: self.boundaries.begun(folder, origin, before, None if name == writer else landed)
                for name, folder in folders.items()}, landed

    def measure(self, step: str, kind: str, begun: float, seen: float, last: dict, **more) -> dict:
        """One step's measurement, kept and appended to the file MEASUREMENTS names: the seconds from `begun` to
        `seen`, the start of the read that first saw it hold, and from `last`, the step's last entry, with the passes
        each loop began toward that entry before that read, and the seconds its push took to land."""
        origin = (last["origin"]["seat"], last["origin"]["seq"])
        row = {"step": step, "kind": kind, "seconds": round(seen - begun, 2),
               "fromLastEntry": round(seen - stamp(last["at"]), 2)}
        begun_passes, landed = self.passes(origin, seen)
        row |= {"passes": {name: len(found) for name, found in begun_passes.items()},
                # The seconds from the entry to its writer's push landing, which the peer's passes count from.
                "push": None if landed is None else round(landed - stamp(last["at"]), 2),
                # Which passes counted: the loop's process and pass, and its seconds after the entry was stamped.
                "counted": {name: [[item["key"], round(item["at"] - stamp(last["at"]), 2), item["polled"]]
                                   for item in found] for name, found in begun_passes.items()}, "allowed": PASSES_PER_LOOP, "load": round(os.getloadavg()[0], 1),
               **more}
        self.measured.append(row)
        if os.environ.get(MEASUREMENTS):
            with open(os.environ[MEASUREMENTS], "a") as out:
                out.write(json.dumps({"test": self.id(), **row}) + "\n")
        return row

    def missed(self, message: str, row: dict) -> None:
        self.misses.append(f"{message} (passes {row['passes']}, {row['fromLastEntry']}s after its last entry, its push "
                           f"landing {row['push']}s after it, {row['seconds']}s in all)")

    def judged(self) -> None:
        """The row's verdict on its steps, once the delivery has run to its end: every step converged within its
        passes, the row released both sync loops' poll passes, and no pass began ungated."""
        self.assertFalse(self.misses, "\n".join(self.misses))
        self.assertTrue(self.measured, "no step was measured")
        for name, folder in (("a", self.a), ("b", self.b)):
            self.assertTrue(self.boundaries.polled(folder), f"the row released no poll pass of {name}'s sync loop")
        self.assertEqual(self.boundaries.ungated, [], "a sync loop began a pass the row never read")

    def edit(self, where: Path, old: str, new: str) -> None:
        path = where / "docs/plan.md"
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    # -- the delivery ---------------------------------------------------------------------------------------------

    def test_a_delivery_two_machines_share_from_its_first_draft(self) -> None:
        fx, b_repo = self.fx, self.b_repo
        # plan-open on the first clone makes seat a, holding every scope, and starts its supervisor.
        out = self.run_at(fx.main, "plan-open", "--plan", "docs/plan.md", "--key", KEY)
        self.assertIn("supervisor: running", out)
        self.a = Path(re.search(r"planning record of \S+ at (\S+):", out).group(1))
        self.b = b_repo / self.a.relative_to(fx.main.resolve())
        self.addCleanup(self.stop_supervisors, self.a, self.b)
        seat_a = self.tool_seat(self.a)
        # collab join on the second builds its record from a's partition, starts its supervisor, and asks for a seat.
        out = self.run_at(b_repo, "collab", "join", "--key", KEY)
        self.assertIn("supervisor: running", out)
        seat_b = self.tool_seat(self.b)
        self.assertNotEqual(seat_a, seat_b)
        self.assertEqual(journal(self.b)[0]["origin"]["seat"], seat_a)
        self.reaches(self.a, "seat.requested", "b's request reaches a", seat=seat_b)
        self.run_at(fx.main, "collab", "admit", "--seat", seat_b)
        self.reaches(self.b, "seat.admitted", "a's admission reaches b", seat=seat_b)
        self.converged("after the admission", self.ran)
        # b asks for a section nobody was given, and a's supervisor, holding delivery with autoGrant on, grants it.
        self.run_at(b_repo, "collab", "request", "--scope", f"plan:{A_SECTION}", "--reason", "I'll write story one")
        self.reaches(self.b, "scope.transferred", "a's grant reaches b", scope=f"plan:{A_SECTION}", to=seat_b)
        self.converged("after the grant", self.ran)
        # a passes b a section; each seat edits a section it holds, concurrently, and both edits compose.
        self.run_at(fx.main, "collab", "give", "--scope", f"plan:{B_SECTION}", "--to", seat_b)
        self.reaches(self.b, "scope.transferred", "the section reaches b", scope=f"plan:{B_SECTION}")
        self.converged("after the section's transfer", self.ran)
        self.edit(fx.main, '| Copy | "Couldn\'t be loaded." |', "| Copy | a's copy |")
        self.edit(b_repo, "- Scenarios: it renders.", "- Scenarios: it renders, b says.")
        self.run_at(fx.main, "plan-sync", "--plan", "docs/plan.md", "--message", "a's decision")
        self.run_at(b_repo, "plan-sync", "--plan", "docs/plan.md", "--message", "b's scenario")
        self.run_at(fx.main, "plan-sync", "--plan", "docs/plan.md")
        for where in (fx.main, b_repo):
            text = (where / "docs/plan.md").read_text()
            self.assertIn("| Copy | a's copy |", text)
            self.assertIn("- Scenarios: it renders, b says.", text)
        # An edit to a section b doesn't hold is refused before anything is written, naming the section.
        self.edit(b_repo, "| Copy | a's copy |", "| Copy | b's copy |")
        out = self.run_at(b_repo, "plan-sync", "--plan", "docs/plan.md", code=2)
        self.assertIn("plan.section_not_held", out)
        self.assertIn("## Decisions", out)
        sh("git", "checkout", "-q", "--", "docs/plan.md", cwd=b_repo)
        # Feedback raised by b on a's section reaches a, and a, its holder, settles it.
        self.run_at(b_repo, "collab", "feedback", "add", "--anchor", "## Decisions", "--text", "Say why the copy changed.",
                    "--blocking")
        raised = self.reaches(self.a, "feedback.raised", "b's feedback reaches a")
        self.run_at(fx.main, "collab", "feedback", "resolve", "--id", raised["id"], "--outcome", "answered", "--reason",
                    "The old copy blamed the shopper.")
        self.reaches(self.b, "feedback.resolved", "a's settlement reaches b")
        self.converged("after the feedback", self.ran)
        # Plan review aligns on the plan as it stands, and both approver seats endorse that commit.
        self.review(fx)
        branch = sh("git", "symbolic-ref", "--short", "HEAD", cwd=b_repo).stdout.strip()
        sh("git", "merge", "-q", "--ff-only", fetch_branch(b_repo, branch), cwd=b_repo)
        current = sh("git", "rev-list", "-1", "HEAD", "--", "docs/plan.md", cwd=fx.main).stdout.strip()
        # b endorses first; a, endorsing once b's has reached it, rebuilds the plan's view with both.
        self.run_at(b_repo, "lead-plan", "endorse", "--plan", "docs/plan.md")
        self.reaches(self.a, "plan.endorsed", "b's endorsement reaches a", commit=current)
        self.run_at(fx.main, "lead-plan", "endorse", "--plan", "docs/plan.md")
        self.converged("after both endorsements", self.ran)
        plan = json.loads((self.a / "plan.json").read_text())["preview"]
        self.assertEqual(plan["approval"], "endorsed")
        # lead-init adopts the planning record in place: one record, one journal, the same seats.
        # The identity's sequence and receipt move as it publishes; its public id is the link.
        link = lambda: json.loads((self.a / "hosted-identity.json").read_text())["publicId"]
        hosted = link()
        self.run_at(fx.main, "lead-init")
        self.assertEqual(record(self.a)["meta"]["phase"], "delivery")
        self.assertEqual(link(), hosted)
        # lead-init writes the delivery's seed over the record in place; b's record shows it, as a delivery.
        self.converged("after lead-init", self.ran)
        self.assertEqual(record(self.b)["meta"]["phase"], "delivery")
        # The two lanes split between the seats: a, holding delivery, assigns both and passes lane-2 to b.
        for key, lane in (("FX-2", "lane-1"), ("FX-3", "lane-2")):
            self.run_at(fx.main, "lead-assign", key, "--lane", lane, "--title", lane)
        self.run_at(fx.main, "collab", "give", "--scope", "lane:lane-2", "--to", seat_b)
        self.reaches(self.b, "scope.transferred", "lane-2 reaches b", scope="lane:lane-2")
        self.converged("after the lanes split", self.ran)
        # b's lane works in b's clone, and b, holding its lane, accepts its hand-off; a's queue merges it.
        self.lane_on(b_repo, "FX-3", "lane-2")
        # a's fullHealth run at the head FX-3's merge reaches is held open until the test opens its gate.
        (fx.tmp / "health").write_text("gated")
        self.run_at(b_repo, "lead-accept", "FX-3")
        seat, at = self.merged("FX-3")
        self.assertEqual(seat, seat_a, "a's queue merges b's candidate")
        self.converged("after a's queue merged b's candidate", at)
        # b captured FX-3's review at its hand-off; a's record holds that artifact byte for byte, carried by b's partition.
        captured = next(entry for entry in journal(self.b) if entry["kind"] == "review.recorded" and entry["subject"] == "FX-3")
        artifact = f"review-artifacts/{captured['data']['digest']}.json"
        self.assertEqual((self.a / artifact).read_bytes(), (self.b / artifact).read_bytes())
        # Only the delivery holder records evidence: b's recording is refused while a holds delivery.
        out = self.run_at(b_repo, "lead-evidence", "record", "FX-3", "--after-build", self.base_build(b_repo), code=2)
        self.assertIn("scope.not_held: only the holder of delivery", out)
        # The queue moves to b while a's run is still going: the give waits for it to record, and keeps its result in
        # a's partition before the transfer, so b, taking the queue, finds that head run and doesn't run it again.
        wait_for(lambda: run_in_flight(self.a), "a's fullHealth run at FX-3's merge", 120)
        said = fx.tmp / "give-queue.out"
        with open(said, "w") as out:
            give = subprocess.Popen([sys.executable, "-B", CACHED_MAIN, str(fx.tool), "collab", "give", "--scope", "queue",
                                     "--to", seat_b, "--wait", "120"], cwd=fx.main, env=self.env, text=True,
                                    stdout=out, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: give.poll() is None and (give.kill(), give.wait()))
        wait_for(lambda: "to record before the queue moves" in said.read_text() or give.poll() is not None,
                 "the queue's give to wait for a's run", 60)
        self.assertIsNone(give.poll(), f"the queue moved while a's run was in flight: {said.read_text()}")
        self.assertNotIn("queue", [e["data"]["scope"] for e in journal(self.a) if e["kind"] == "scope.transferred"])
        (fx.tmp / "health.release").touch()
        self.assertEqual(give.wait(timeout=180), 0, said.read_text())
        self.reaches(self.b, "scope.transferred", "the queue reaches b", scope="queue")
        # The queue moves to b, whose supervisor starts serving it; a's lane hands off, a accepts, and b's queue merges.
        hand_off(fx, "FX-2", "lane-1", assign=False)
        self.run_at(fx.main, "lead-accept", "FX-2")
        seat, at = self.merged("FX-2")
        self.assertEqual(seat, seat_b, "b's queue merges a's candidate")
        self.converged("after b's queue merged a's candidate", at)
        # The base head FX-2's merge produced, which b's queue row keeps: full health runs at it, not at the synced
        # candidate head its candidate.merged names.
        fx2_head = next(item["landedSha"] for item in record(self.b)["queue"] if item["subject"] == "FX-2")
        # delivery moves to b, whose supervisor takes the hosted identity a carried and publishes as it: the public
        # link is unchanged, and no tracker update is posted twice.
        identity = json.loads((self.a / "hosted-identity.json").read_text())
        self.run_at(fx.main, "collab", "give", "--scope", "delivery", "--to", seat_b, "--wait", "60")
        # Counted once the give has returned: a snapshot a sent while parking for it can't meet the wait for b's.
        published = len(self.requests)
        self.reaches(self.b, "scope.transferred", "delivery reaches b", scope="delivery")
        self.converged("after delivery moved to b", self.ran)
        self.taken(identity, published)
        self.posted_once()
        for scope in ("delivery", "queue", "lane:lane-2"):
            self.run_at(b_repo, "collab", "give", "--scope", scope, "--to", seat_a, "--wait", "60")
            self.reaches(self.a, "scope.transferred", f"{scope} comes back to a", scope=scope, to=seat_a)
        self.converged("after the hand-back", self.ran)
        # a, holding delivery again, records FX-3's loading clip on the merged base from the hold b's lane ran, which
        # reached a in b's carried app-checks log.
        build = self.base_build(fx.main)
        out = self.run_at(fx.main, "lead-evidence", "record", "FX-3", "--after-build", build)
        clips = [json.loads(path.read_text()) for path in (fx.main / ".orchestration/review/FX-3/videos").glob("*.json")]
        base = sh("git", "rev-parse", "HEAD", cwd=build.parent).stdout.strip()
        self.assertEqual([(clip["mode"], clip["path"], clip["held"], clip["head"]) for clip in clips],
                         [("hold", "/two", ["/api/two$"], base)], out)
        # The close: both lanes done and the learning decided, a's supervisor closes the delivery and pushes the
        # archived close, b counts it closed and its supervisor stops.
        self.converged("after the close", self.close())
        self.posted_once()
        # Full health ran once a head, across both machines: whichever seat held the queue ran it, and neither ran a
        # head the other had.
        runs = [entry for folder in (self.a, self.b) for entry in own_log(folder, "full-health")]
        self.assertTrue(runs, "full health never ran")
        self.assertEqual(sorted(entry["head"] for entry in runs), sorted({entry["head"] for entry in runs}), runs)
        self.assertEqual(len((fx.tmp / "health.runs").read_text().splitlines()), len(runs))
        self.assertIn(fx2_head, [entry["head"] for entry in own_log(self.b, "full-health")],
                      "b held the queue, not delivery, when FX-2 merged, so b ran full health for that base head")
        # Entries the two machines name by local id are the same entries on both, by origin.
        self.assertEqual(settled_origin(self.a), settled_origin(self.b))
        self.assertIsNotNone(settled_origin(self.a), "no landing settled the regions")
        # a's close marks, started and finished, both name the delivery.closed b holds, by its origin.
        closing = record(self.a)["meta"]["closing"]
        self.assertEqual(set(closing), {"started", "finished"})
        named = {(found["seat"], found["seq"]) for found in (origin_of(self.a, mark["entry"]) for mark in closing.values())}
        closed = [(entry["origin"]["seat"], entry["origin"]["seq"]) for entry in journal(self.b)
                  if entry["kind"] == "delivery.closed"]
        self.assertEqual(named, set(closed[-1:]))
        # a's archived copy takes the finished mark too. Its archive is in the fixture's temporary folder, which no
        # checkout holds, so the copy has no seat and only the close's --archived lets it: closed.json and a's own marks
        # are written before the copy's, so this is the one read that shows it. The pass may still be writing it.
        archive = json.loads((self.a.parent / "flow-log" / f"{KEY}.closed.json").read_text())["archive"]
        copy = Path(archive) / self.a.name / "state.json"
        wait_for(lambda: ((json.loads(copy.read_text())["meta"].get("closing") or {}).get("finished") or {}).get(
            "entry") == closing["finished"]["entry"], "a's archived copy taking the close's finished mark", 60)
        # The plan's branch and both seats' chains only ever moved forward on the remote.
        for ref in ("refs/heads/lead/FX-1", f"refs/agent-skills/{KEY}/{seat_a}", f"refs/agent-skills/{KEY}/{seat_b}"):
            assert_fast_forwards_only(fx.origin, ref)
        self.judged()

    def base_build(self, root: Path) -> Path:
        """A stamped build of the merged delivery base, as the lead builds it in its own checkout at `root`."""
        base = fetch_base(root)
        self.builds = getattr(self, "builds", 0) + 1
        wt = self.fx.tmp / f"base-{self.builds}"
        sh("git", "worktree", "add", "-q", "--detach", wt, base, cwd=root)
        sh("sh", "-c", "mkdir -p out && cp src/*.txt out/", cwd=wt)
        head = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        tree = sh("git", "rev-parse", "HEAD^{tree}", cwd=wt).stdout.strip()
        self.fx.call("write_stamp", wt / "out", head, tree, cwd=wt)
        return wt / "out"

    def close(self) -> float:
        """Both lanes done and the learning decided on a: a's supervisor closes the delivery and archives it, and b,
        seeing the archived close a pushed, counts it closed and its supervisor stops. The moment a's close was
        seen, which the close's reach is measured from."""
        fx = self.fx
        for lane in ("lane-1", "lane-2"):
            sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py", "--dir", self.a,
               "focus", "--lane", lane, "--text", "done", "--state", "done", cwd=fx.main)
        nothing_was_hard(self.a.parent / "flow-log", KEY)
        self.run_at(fx.main, "lead-compound", "--not-required", "--why", "the fixture taught nothing new")
        closed = self.a.parent / "flow-log" / f"{KEY}.closed.json"
        deadline = time.monotonic() + 120
        while not closed.is_file():
            if time.monotonic() >= deadline:
                passes = (self.a.parent / "flow-log" / f"{KEY}.supervisor.jsonl").read_text().splitlines()
                self.fail(f"a's supervisor didn't close the delivery within 120s: {passes[-1:]}")
            time.sleep(0.5)
        at = time.monotonic()
        self.reaches(self.b, "delivery.closed", "a's close reaches b")
        lock = self.b.parent / "flow-log" / f"{KEY}.supervisor.lock"
        pid = json.loads(lock.read_text() or "{}").get("pid") if lock.is_file() else None
        deadline = time.monotonic() + STOP_SECONDS
        while isinstance(pid, int) and alive(pid):
            if time.monotonic() >= deadline:
                self.fail(f"b's supervisor ({pid}) didn't stop once a's archived close reached it")
            time.sleep(0.5)
        return at

    def snapshots(self, since: int, token: str, public_id: str) -> int:
        """How many snapshots the hosted origin has received after its first `since` requests, sent with `token` for
        the delivery `public_id`."""
        return sum(1 for path, auth in self.requests[since:]
                   if path.split("/")[-2:] == [public_id, "snapshots"] and auth == f"Bearer {token}")

    def taken(self, identity: dict, published: int) -> None:
        """b's supervisor writes the identity a carried as its own and publishes under it, within its next passes: a
        snapshot after the handover's first `published` requests, sent with b's credential for a's public id."""
        deadline = time.monotonic() + 60
        path = self.b / "hosted-identity.json"
        while not (path.is_file() and json.loads(path.read_text()).get("publicId") == identity["publicId"]):
            if time.monotonic() >= deadline:
                self.fail(f"b didn't take a's hosted identity within 60s: {path.read_text() if path.is_file() else None}")
            time.sleep(0.5)
        while not self.snapshots(published, B_TOKEN, identity["publicId"]):
            if time.monotonic() >= deadline:
                self.fail("b never published under the identity it took")
            time.sleep(0.5)

    def posted_once(self) -> None:
        """Every tracker marker, a comment's or a transition's, was posted once, by whichever seat held delivery; and
        within the publisher's next passes, every journal entry the tracker takes an update for has its comment: the
        comment markers are those entries' markers, each exactly once. A story's assignment takes one only once a
        start is recorded for the story, as the publisher's start rule has it; this fixture's lanes record none."""
        publisher = tracker_publisher(self.generation)
        updates = publisher.kind_updates()
        deadline = time.monotonic() + 60
        while True:
            store = json.loads(self.tracker.read_text())
            posted = [marker for issue in store["issues"].values()
                      for marker in [*issue["markers"], *(m for comment in issue["comments"] for m in comment["markers"])]]
            self.assertTrue(posted, "the tracker publisher posted nothing")
            self.assertEqual(sorted(posted), sorted(set(posted)), "a tracker update was posted twice")
            entries, state = journal(self.a), record(self.a)
            started = {start.get("subject") for start in
                       publisher.read_flow(self.a.parent / "flow-log", KEY, publisher.LANE_STARTS)}
            init = publisher.init_id(entries)
            eligible = sorted(publisher.marker(KEY, init, publisher.entry_ref(entry), "comment") for entry in entries
                              if publisher.posts_on(state, entry["kind"], entry.get("subject"), updates)[0]
                              and (entry["kind"] != "lane.assigned" or entry.get("subject") in started))
            comments = sorted(marker for marker in posted if marker.endswith(":comment"))
            if comments == eligible:
                return
            if time.monotonic() >= deadline:
                kinds = {publisher.marker(KEY, init, publisher.entry_ref(entry), "comment"):
                         f"{entry['kind']} {entry.get('subject')}" for entry in entries}
                self.fail(f"the tracker's comments aren't the eligible entries' within 60s: missing "
                          f"{[(marker, kinds.get(marker)) for marker in sorted(set(eligible) - set(comments))]}, "
                          f"not eligible {[(marker, kinds.get(marker)) for marker in sorted(set(comments) - set(eligible))]}")
            time.sleep(0.5)

    def merged(self, key: str) -> tuple[str, float]:
        """`key`'s candidate merges on the base within the queue's own time, and the merge reaches the other machine:
        first seen there at a pass boundary read after the merging seat wrote it, within the backstop of the moment
        its own record held it. That seat, and that moment. The reach may take two passes of each loop after the
        merge; more is a miss, which fails the row at its end."""
        def merges(folder: Path) -> list[dict]:
            return [entry for entry in journal(folder) if entry["kind"] == "candidate.merged" and entry.get("subject") == key]

        seats = {folder: self.tool_seat(folder) for folder in (self.a, self.b)}
        deadline = time.monotonic() + 120
        while True:
            own = [(folder, entry) for folder in (self.a, self.b) for entry in merges(folder)
                   if entry["origin"]["seat"] == seats[folder]]
            if own:
                break
            if time.monotonic() >= deadline:
                self.fail(f"{key} didn't merge within 120s")
            time.sleep(0.25)
        (folder, entry), at = own[0], time.monotonic()
        peer, written = (self.b, "b") if folder == self.a else (self.a, "a"), stamp(entry["at"])
        origin = (entry["origin"]["seat"], entry["origin"]["seq"])
        look = self.boundaries.first(
            lambda look: look["start"] > written and origin in look[peer[1]], at + BACKSTOP_SECONDS,
            lambda last: f"{key}'s merge didn't reach {peer[0]} within the {BACKSTOP_SECONDS}s backstop of its seat's "
                         f"record")
        what = f"{key}'s merge reaches {peer[1]}"
        self.within(what, self.measure(what, "merged", self.wall(at), look["start"], entry))
        return entry["origin"]["seat"], at

    def lane_on(self, root: Path, key: str, lane: str) -> Path:
        """A lane's whole flow for `key` in the clone at `root`: its checkout, its change, its gate, one approved
        review round, its draft pull request and its hand-off, as the fixture's lanes run it on the first clone."""
        fx = self.fx
        base = fetch_base(root)
        wt = root / "lanes" / key
        sh("git", "worktree", "add", "-q", "--no-track", "-b", f"feature/{key}", wt, base, cwd=root)
        name = {"lane-1": "one", "lane-2": "two"}[lane]
        (wt / f"src/{name}.txt").write_text(f"{name}\n")
        commit(wt, f"{key}: {name}")
        review = wt / ".orchestration/review" / key
        review.mkdir(parents=True, exist_ok=True)
        (review / "context.md").write_text("- fixture evidence\n")
        # The lane's in-app check of its loading state, on its own build: the hold the evidence is recorded from.
        for argv in (("gate", key), ("build", key), ("app-check", key, "loading", "--mode", "hold", "--path", f"/{name}",
                                                     "--hold", f"/api/{name}$", "--eval", "true",
                                                     "--after-eval", "true"),
                     ("review-prepare", key, "--round", "1")):
            code, out = fx.flow(*argv, cwd=wt, env=self.env_at(wt))
            self.assertEqual(code, 0, out)
        meta = json.loads((review / "round-1.meta.json").read_text())
        write_results(review, 1, key, [entry for entry in fx.lenses(wt) if entry[0] in meta["lenses"]])
        code, out = fx.flow("review-reduce", key, "--round", "1", cwd=wt)
        self.assertEqual(code, 0, out)
        sh("git", "push", "-q", "-u", "origin", f"HEAD:feature/{key}", cwd=wt)
        body = fx.tmp / f"{key}.md"
        body.write_text(f"{key}\n")
        code, out = fx.flow("open-pr", key, "--title", f"{key}: {name}", "--body-file", body, cwd=wt)
        self.assertEqual(code, 0, out)
        url = next(u for u, pr in json.loads((fx.tmp / "forge.json").read_text()).items() if pr["source"] == f"feature/{key}")
        code, out = fx.flow("handoff", key, "--pr", url, cwd=wt)
        self.assertEqual(code, 0, out)
        return wt

    def review(self, fx) -> str:
        """One aligned round of the plan's own review, kept beside the plan and pushed: the commit it aligned on."""
        code, out = fx.flow("plan-review", "prepare", "--plan", "docs/plan.md", "--lenses", OC,
                            cwd=fx.main, env=self.env)
        self.assertEqual(code, 0, out)
        source = slug_store(fx, "fixture-plan")
        results(fx, 1, {}, source, "fixture-plan.plan")
        code, out = fx.flow("plan-review", "reduce", "--plan", "docs/plan.md", cwd=fx.main, env=self.env)
        self.assertEqual(code, 0, out)
        self.kept_review(fx)
        return json.loads((source / "round-1.json").read_text())["candidate"]

    def tool_seat(self, folder: Path) -> str:
        found = sh("git", "config", "--local", "--get", f"agent-skills.seat.{KEY}", cwd=folder).stdout.strip()
        self.assertRegex(found, r"^s-[0-9a-f]{12}$")
        return found


class PrivateDecisionWriterTests(partitions.SharedFixture):
    def test_a_revocation_while_queued_at_the_original_holder_prevents_acceptance_and_the_effect(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        self.open()
        self.join(self.b)
        lead = questions.private_lead(self, self.a.directory, delivery=partitions.KEY)
        number = lead.ask(questions.private_question())
        panel = self.enterContext(decisions.QuestionDashboard(lead, number))
        original = lead.answer
        before = self.a.surfaces(self.remote)
        for revoke in (True, False):
            code, request = panel.begin()
            self.assertTrue(panel.authorize_answer(code))
            result = panel.complete(code, request)
            proof = {k: result[k] for k in ("grant", "scope", "proof")}
            status, view = panel.request("/read", dict(proof, serial=1, edit=None))
            self.assertEqual(status, 200)
            body = dict(proof, serial=1, question=number, revision=view["view"]["revision"],
                        choice="wait", confirmation=view["view"]["controls"]["wait"])

            def admit(*args, **kwargs):
                if revoke:
                    panel.revoke()
                return original(*args, **kwargs)

            with mock.patch.object(lead, "answer", side_effect=admit) as arrived, \
                    mock.patch.object(decisions, "persist", wraps=decisions.persist) as accepted:
                status, response = panel.request("/answer", body)
            arrived.assert_called_once()
            self.assertEqual(status, 403 if revoke else 200)
            self.assertEqual(accepted.call_count, 0 if revoke else 1)
            self.assertEqual(sum(e["kind"] == "question.answered" for e in self.a.journal()), 0 if revoke else 1)
            if revoke:
                self.assertEqual(self.a.surfaces(self.remote), before)
                self.assertEqual(lead.read(number)["status"], "open")

    def test_a_disconnected_peer_and_a_former_holder_cannot_commit_even_with_the_original_revision(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        self.open()
        second = self.join(self.b)
        lead = questions.private_lead(self, self.a.directory, delivery=partitions.KEY)
        number = lead.ask(questions.private_question())
        revision = lead.read(number)["revision"]
        self.a.push()
        self.b.take()
        # Neither peer can settle a decision from its copy. The original writer loses delivery between
        # reading the operator's response and taking the state lock. No sync follows the handover.
        partitions.collab.give_scope(self.a.directory, "delivery", second)
        peer = decisions.Lead(self.b.directory, lambda: dict(self.authority, directory=str(self.b.directory)))
        for machine, client in ((self.a, lead), (self.b, peer)):
            before = machine.surfaces(self.remote)
            with self.assertRaises(decisions.Refused):
                client.answer(number, revision, "session", "wait")
            self.assertEqual(machine.surfaces(self.remote), before)
            self.assertFalse(any(row["kind"] == "question.answered" for row in machine.journal()))


class PassBoundTests(unittest.TestCase):
    """`TwoMachinesTests`' verdict in passes, over two record folders the test writes and a `Boundaries` thread reading
    marks the test logs: no fixture, no supervisor. Each guards a step's verdict: passes count from the step's last
    entry to the first pass boundary read that sees it hold, never a pass begun after; more than two passes of a loop
    is a miss, which fails the row at its end; and a step that never holds fails at the backstop, by name."""

    SEAT_A, SEAT_B = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb"

    def setUp(self) -> None:
        self.enterContext(mock.patch(f"{__name__}.BACKSTOP_SECONDS", 2))
        self.enterContext(mock.patch.dict(os.environ, {MEASUREMENTS: ""}))
        self.tmp = tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.case = case = TwoMachinesTests("test_a_delivery_two_machines_share_from_its_first_draft")
        case.a, case.b = tmp / "a", tmp / "b"
        case.misses, case.measured = [], []
        for folder in (case.a, case.b):
            folder.mkdir()
            (folder / "state.json").write_text(json.dumps({"meta": {}}))
            self.write(folder, [])
        case.tool_seat = {case.a: self.SEAT_A, case.b: self.SEAT_B}.get
        (tmp / "gate").mkdir()
        case.boundaries = Boundaries(tmp / "passes.jsonl", tmp / "gate", case.look)
        # Every read a row expects is at a boundary it releases; only the idle read's own row reads between them.
        case.boundaries.IDLE = 3600
        case.boundaries.start()
        self.addCleanup(case.boundaries.stop)
        self.keys = 0

    def write(self, folder: Path, entries: list[dict]) -> None:
        (folder / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def entry(self, seq: int, kind: str = "candidate.merged", seat: str | None = None) -> dict:
        written = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return {"id": seq, "at": written, "kind": kind, "subject": "FX-3", "data": {},
                "origin": {"seat": seat or self.SEAT_A, "seq": seq}}

    def boundary(self, folder: Path, polled: bool = True) -> None:
        """One pass boundary of `folder`'s loop, as the shim logs it: back once the row has released it."""
        self.keys += 1
        key = f"test-{self.keys}"
        with open(self.case.boundaries.log, "a") as out:
            out.write(json.dumps({"dir": os.path.realpath(folder), "at": time.time(), "polled": polled, "key": key})
                      + "\n")
        deadline = time.monotonic() + 10
        while not (self.case.boundaries.gate / key).exists():
            self.assertLess(time.monotonic(), deadline, "the row never released a boundary")
            time.sleep(0.01)
        time.sleep(0.02)

    def push(self, folder: Path, *held: dict) -> None:
        """A push of `folder`'s partition landing, as the shim logs it, holding the entries `held`: back once read."""
        count = len(self.case.boundaries.pushes)  # before the write, which the reader may take at once
        with open(self.case.boundaries.log, "a") as out:
            out.write(json.dumps({"dir": os.path.realpath(folder), "at": time.time(), "push": "refs/agent-skills/FX-1/s",
                                  "origins": [[entry["origin"]["seat"], entry["origin"]["seq"]] for entry in held]})
                      + "\n")
        deadline = time.monotonic() + 10
        while len(self.case.boundaries.pushes) == count:
            self.assertLess(time.monotonic(), deadline, "the row never read the push")
            time.sleep(0.01)
        time.sleep(0.02)

    def test_the_peer_s_passes_count_from_when_the_writer_s_push_of_the_entry_landed(self) -> None:
        a, b = self.case.a, self.case.b
        since = time.monotonic()
        time.sleep(0.02)
        first, merge = self.entry(1, kind="lane.assigned"), self.entry(2)
        self.write(a, [first, merge])
        self.push(a, first)  # an earlier push, which lacks the merge: not its landing
        # b's loop polls while a's push of the merge is in flight: those passes ingest nothing, and don't count.
        for _ in range(3):
            self.boundary(b)
        self.boundary(a)
        self.push(a, first, merge)
        self.boundary(b)
        self.write(b, [first, merge])
        self.boundary(b)
        self.case.converged("after a's queue merged b's candidate", since)
        row = self.case.measured[-1]
        self.assertEqual(row["passes"], {"a": 1, "b": 1})
        self.assertGreater(row["push"], 0)
        self.assertLess(row["push"], row["fromLastEntry"])
        self.assertEqual(self.case.misses, [])
        # The same from b's side: b writes, and a's passes count from b's push.
        request = self.entry(1, kind="scope.requested", seat=self.SEAT_B)
        self.write(b, [first, merge, request])
        for _ in range(3):
            self.boundary(a)
        self.push(b, request)
        self.boundary(a)
        self.write(a, [first, merge, {**request, "id": 9}])
        self.boundary(b)
        self.case.reaches(a, "scope.requested", "b's request reaches a")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 1, "b": 0})
        # Past the push's landing, a third pass of the peer's loop is still a miss.
        grant = self.entry(3, kind="scope.transferred")
        self.write(a, [first, merge, grant])
        self.push(a, grant)
        for _ in range(3):
            self.boundary(b)
        self.write(b, [first, merge, {**request, "id": 9}, grant])
        self.boundary(a)
        self.case.reaches(b, "scope.transferred", "a's grant reaches b")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 0, "b": 3})
        self.assertIn("a's grant reaches b: took more than 2 passes of b's sync loop", self.case.misses[0])

    def test_the_peer_counts_from_the_first_push_that_held_the_entry_not_a_later_one(self) -> None:
        a, b = self.case.a, self.case.b
        since = time.monotonic()
        time.sleep(0.02)
        merge, cleanup = self.entry(1), self.entry(2, kind="cleanup.done")
        self.write(a, [merge])
        self.push(a, merge)
        landed = time.time()
        self.boundary(b)  # a peer pass past the first landing, which counts
        self.write(a, [merge, cleanup])
        self.push(a, merge, cleanup)  # a later push that holds the merge too
        self.boundary(b)
        self.write(b, [merge])
        self.boundary(b)
        self.case.reaches(b, "candidate.merged", "the merge reaches b")
        row = self.case.measured[-1]
        self.assertEqual(row["passes"]["b"], 2)
        self.assertLessEqual(row["push"], round(landed - stamp(merge["at"]), 2))

    def test_a_push_that_lands_after_the_step_was_seen_is_not_its_landing(self) -> None:
        a, b = self.case.a, self.case.b
        merge = self.entry(1)
        self.write(a, [merge])
        self.boundary(b)
        self.boundary(b)
        self.write(b, [merge])
        self.boundary(a)  # the read that sees it reach b
        self.push(a, merge)  # a push of it, logged once the step was already seen
        self.case.reaches(b, "candidate.merged", "the merge reaches b")
        row = self.case.measured[-1]
        self.assertEqual((row["passes"], row["push"]), ({"a": 0, "b": 2}, None))

    def test_a_step_s_passes_are_those_begun_before_it_was_first_seen_to_hold(self) -> None:
        a, b = self.case.a, self.case.b
        self.boundary(a)  # a pass before the command, which the step doesn't count
        since = time.monotonic()
        time.sleep(0.02)
        merge = self.entry(1)
        # A pass begun once the merge was stamped but before it was written could not have pushed it: not counted.
        self.boundary(a)
        self.write(a, [merge])
        # a's loop takes two passes to push the merge, the most it may, and b's ingests it in its next.
        self.boundary(a)
        self.boundary(a)
        self.boundary(b)
        self.write(b, [merge])
        # The next boundaries come after the records converged: the first read sees it, and none of them counts, however
        # many begin before the step looks.
        self.boundary(a)
        self.boundary(b)
        self.boundary(a)
        self.case.converged("after a's queue merged b's candidate", since)
        row = self.case.measured[-1]
        self.assertEqual(row["passes"], {"a": 2, "b": 1})
        self.assertEqual(row["allowed"], PASSES_PER_LOOP)
        self.assertEqual(self.case.misses, [])
        self.assertEqual([(item["kind"], item["by"]) for item in row["answers"]], [("candidate.merged", "a")])

    def test_a_read_that_doesn_t_hold_every_entry_of_the_step_is_not_its_convergence(self) -> None:
        a, b = self.case.a, self.case.b
        first = self.entry(1, kind="lane.assigned")
        self.write(a, [first])
        self.write(b, [first])
        since = time.monotonic()
        time.sleep(0.02)
        self.boundary(a)  # converged, but on the entry before the step's
        second = self.entry(2, kind="cleanup.done")
        self.write(a, [first, second])
        self.boundary(a)
        self.boundary(b)
        self.write(b, [first, second])
        self.boundary(b)
        self.case.converged("after the admission", since)
        row = self.case.measured[-1]
        self.assertEqual(row["passes"], {"a": 1, "b": 1})
        self.assertEqual([item["kind"] for item in row["written"]], ["cleanup.done"])
        self.assertEqual(row["answers"], [])

    def test_a_step_that_converges_while_its_command_runs_counts_no_pass_begun_after(self) -> None:
        a, b = self.case.a, self.case.b
        # The command writes its last entry, the records converge, and both loops pass on while it is still running.
        grant = self.entry(1, kind="scope.transferred")
        self.write(a, [grant])
        self.boundary(a)
        self.write(b, [grant])
        self.boundary(b)  # the first read that sees the step hold
        for _ in range(3):
            self.boundary(a)
            self.boundary(b)
        since = time.monotonic()
        self.boundary(a)
        self.case.converged("after the grant", since)
        row = self.case.measured[-1]
        self.assertEqual(row["passes"], {"a": 1, "b": 0})
        self.assertLess(row["seconds"], 0)
        self.assertEqual(self.case.misses, [])

    def test_an_entry_b_writes_counts_from_b_s_record_and_reaches_a_in_passes(self) -> None:
        a, b = self.case.a, self.case.b
        request = self.entry(1, kind="scope.requested", seat=self.SEAT_B)
        self.write(b, [request])
        # b's loop pushes it in its next pass; a's ingests it in its next.
        self.boundary(b)
        self.boundary(a)
        self.write(a, [{**request, "id": 4}])
        self.boundary(b)
        found = self.case.reaches(a, "scope.requested", "b's request reaches a")
        self.assertEqual(found["id"], 4)
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 1, "b": 1})
        self.assertEqual(self.case.misses, [])
        # A third pass of b's loop before a holds it is a miss.
        feedback = self.entry(2, kind="feedback.given", seat=self.SEAT_B)
        self.write(b, [request, feedback])
        for _ in range(3):
            self.boundary(b)
        self.write(a, [{**request, "id": 4}, {**feedback, "id": 5}])
        self.boundary(a)
        self.case.reaches(a, "feedback.given", "b's feedback reaches a")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 0, "b": 3})
        self.assertIn("b's feedback reaches a: took more than 2 passes of b's sync loop", self.case.misses[0])
        self.case.misses.clear()
        # A merge b's own queue makes reaches a, measured from b's own record.
        merge = {**self.entry(3, seat=self.SEAT_B), "subject": "FX-2"}
        self.write(b, [request, feedback, merge])
        self.boundary(b)
        self.boundary(a)
        self.write(a, [{**request, "id": 4}, {**feedback, "id": 5}, {**merge, "id": 6}])
        self.boundary(b)
        seat, _ = self.case.merged("FX-2")
        self.assertEqual(seat, self.SEAT_B)
        row = self.case.measured[-1]
        self.assertEqual((row["step"], row["passes"]), ("FX-2's merge reaches a", {"a": 1, "b": 1}))
        self.assertEqual(self.case.misses, [])

    def test_an_entry_written_while_a_boundary_s_states_are_read_counts_the_pass_released_after(self) -> None:
        a, b = self.case.a, self.case.b
        since = time.monotonic()
        time.sleep(0.02)
        merge = self.entry(1)
        real, calls = shared_state, []

        def writing(folder):
            if not calls:
                self.write(a, [merge])
            calls.append(folder)
            return real(folder)

        with mock.patch(f"{__name__}.shared_state", side_effect=writing):
            self.boundary(a)
        self.boundary(b)
        self.write(b, [merge])
        self.boundary(b)
        self.case.converged("after a's queue merged b's candidate", since)
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 1, "b": 1})

    def test_a_third_pass_of_a_loop_is_a_miss_the_row_names_at_its_end(self) -> None:
        a, b = self.case.a, self.case.b
        since = time.monotonic()
        time.sleep(0.02)
        merge = self.entry(1)
        self.write(a, [merge])
        for _ in range(3):
            self.boundary(a)
        self.boundary(b)
        self.write(b, [merge])
        self.boundary(b)
        self.case.converged("after b's queue merged a's candidate", since)
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 3, "b": 1})
        self.assertEqual(len(self.case.misses), 1)
        self.assertIn("after b's queue merged a's candidate: took more than 2 passes of a's sync loop", self.case.misses[0])
        with self.assertRaisesRegex(AssertionError, "after b's queue merged a's candidate: took more than 2 passes"):
            self.case.judged()

    def test_records_that_never_converge_fail_at_the_backstop_by_name(self) -> None:
        self.write(self.case.a, [self.entry(1)])
        self.boundary(self.case.a)
        waiting = Waiting(lambda: self.case.converged("after the grant", time.monotonic()))
        self.boundary(self.case.b)
        waiting.join(self)
        self.assertRegex(waiting.raised, r"after the grant: the two records didn't converge within the 2s backstop: "
                                         r"a \[\('s-aaaaaaaaaaaa', 1\)\] differ")

    def test_a_reach_counts_from_its_writer_s_own_entry_and_one_that_never_comes_fails_at_the_backstop(self) -> None:
        a, b = self.case.a, self.case.b
        merge = self.entry(1)
        self.write(a, [merge])
        self.boundary(a)
        self.boundary(b)
        # b holds it under its own local id.
        self.write(b, [{**merge, "id": 7}])
        self.boundary(a)
        found = self.case.reaches(b, "candidate.merged", "the merge reaches b")
        self.assertEqual(found["id"], 7)
        row = self.case.measured[-1]
        self.assertEqual((row["kind"], row["passes"]), ("reached", {"a": 1, "b": 1}))
        self.assertEqual(self.case.misses, [])
        # A reach that takes a third pass of a loop is a miss, by name.
        grant = self.entry(2, kind="scope.transferred")
        self.write(a, [merge, grant])
        for _ in range(3):
            self.boundary(b)
        self.write(b, [{**merge, "id": 7}, grant])
        self.boundary(a)
        self.case.reaches(b, "scope.transferred", "a's grant reaches b")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 0, "b": 3})
        self.assertEqual(len(self.case.misses), 1)
        self.assertIn("a's grant reaches b: took more than 2 passes of b's sync loop", self.case.misses[0])
        self.case.misses.clear()
        self.write(a, [merge])
        self.write(b, [{**merge, "id": 7}])
        # An entry nobody wrote fails at the backstop, by name; so does one that never reaches.
        waiting = Waiting(lambda: self.case.reaches(b, "delivery.closed", "a's close reaches b"))
        waiting.join(self)
        self.assertEqual(waiting.raised, "a's close reaches b: no delivery.closed was written within the 2s backstop")
        self.write(a, [merge, self.entry(2, kind="delivery.closed")])
        waiting = Waiting(lambda: self.case.reaches(b, "delivery.closed", "a's close reaches b"))
        self.boundary(b)
        waiting.join(self)
        self.assertRegex(waiting.raised, "a's close reaches b: no delivery.closed reached .* within the 2s backstop")

    def test_once_both_loops_have_stopped_the_row_still_reads_what_their_last_passes_left(self) -> None:
        a, b = self.case.a, self.case.b
        self.boundary(a)
        self.boundary(b)
        # The close reaches b in b's last pass, and then neither loop reaches another boundary.
        self.case.boundaries.IDLE = Boundaries.IDLE
        close = self.entry(1, kind="delivery.closed")
        self.write(a, [close])
        self.write(b, [close])
        self.case.reaches(b, "delivery.closed", "a's close reaches b")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 0, "b": 0})

    def test_the_merge_reaches_the_peer_in_passes_counted_from_the_merge_s_own_stamp(self) -> None:
        a, b = self.case.a, self.case.b
        merge = self.entry(1)
        self.write(a, [merge])
        self.boundary(a)
        self.boundary(b)
        self.write(b, [merge])
        self.boundary(b)
        seat, at = self.case.merged("FX-3")
        self.assertEqual(seat, self.SEAT_A)
        row = self.case.measured[-1]
        self.assertEqual((row["step"], row["kind"], row["passes"]), ("FX-3's merge reaches b", "merged", {"a": 1, "b": 1}))
        self.assertGreater(row["fromLastEntry"], row["seconds"])
        self.assertEqual(self.case.misses, [])
        # A merge that takes a third pass of a loop to reach the peer is a miss, by name.
        late = {**self.entry(3), "subject": "FX-4"}
        self.write(a, [merge, late])
        for _ in range(3):
            self.boundary(a)
        self.write(b, [merge, late])
        self.boundary(b)
        self.case.merged("FX-4")
        self.assertEqual(self.case.measured[-1]["passes"], {"a": 3, "b": 0})
        self.assertIn("FX-4's merge reaches b: took more than 2 passes of a's sync loop", self.case.misses[0])
        # A merge that never reaches the peer fails at the backstop, by name.
        self.write(b, [])
        self.write(a, [merge, late, {**self.entry(2), "subject": "FX-2"}])
        waiting = Waiting(lambda: self.case.merged("FX-2"))
        self.boundary(b)
        waiting.join(self)
        self.assertRegex(waiting.raised, "FX-2's merge didn't reach .* within the 2s backstop")

    def test_the_row_s_verdict_needs_a_measured_step_released_poll_passes_and_no_ungated_pass(self) -> None:
        a, b = self.case.a, self.case.b
        merge = self.entry(1)
        self.write(a, [merge])
        self.write(b, [merge])
        with self.assertRaisesRegex(AssertionError, "no step was measured"):
            self.case.judged()
        self.boundary(a, polled=False)
        self.boundary(b)
        self.case.reaches(b, "candidate.merged", "the merge reaches b")
        with self.assertRaisesRegex(AssertionError, "the row released no poll pass of a's sync loop"):
            self.case.judged()
        self.boundary(a)
        self.case.judged()
        with open(self.case.boundaries.log, "a") as out:
            out.write(json.dumps({"dir": os.path.realpath(a), "at": time.time(), "key": "late", "ungated": True}) + "\n")
        deadline = time.monotonic() + 10
        while not self.case.boundaries.ungated:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        with self.assertRaisesRegex(AssertionError, "a sync loop began a pass the row never read"):
            self.case.judged()

    def test_the_shim_holds_each_pass_of_a_sync_loop_until_the_row_has_read_its_boundary(self) -> None:
        tmp, gate = self.tmp, self.tmp / "gate"
        shim = tmp / "shim"
        shim.mkdir()
        (shim / "sitecustomize.py").write_text(PASSES_SHIM)
        # A stand-in `collab.py serve`: a pass after each poll sleep in `serve`, which notes that it began, and a
        # helper's sleep, which is no boundary.
        began = tmp / "began"
        (tmp / "collab.py").write_text(
            "import time\n\ndef helper():\n    time.sleep(0)\n\n"
            f"def serve():\n    for _ in range(2):\n        open({str(began)!r}, 'a').write('x')\n"
            "        time.sleep(0)\n        helper()\n\nserve()\n")
        (tmp / "other.py").write_text((tmp / "collab.py").read_text())
        env = {**os.environ, "PYTHONPATH": str(shim), "COLLAB_PASS_LOG": str(self.case.boundaries.log),
               "COLLAB_PASS_GATE": str(gate), "COLLAB_PASS_GATE_SECONDS": "30"}
        folder = tmp / "loop"
        folder.mkdir()
        # The row's reads see the loop waiting: no pass has begun past the boundaries released so far.
        seen = []
        self.case.boundaries.look = lambda: seen.append((len(began.read_text()) if began.exists() else 0,
                                                          len(self.case.boundaries.released)))
        subprocess.run([sys.executable, "-B", str(tmp / "collab.py"), "serve", "--dir", str(folder)], env=env,
                       check=True, cwd=tmp, timeout=60)
        self.assertEqual(seen, [(0, 0), (1, 1), (2, 2)])
        self.assertEqual([item["polled"] for item in self.case.boundaries.released], [False, True, True])
        self.assertTrue(self.case.boundaries.polled(folder))
        # A push of a partition ref that succeeds is logged with its tip, whose journal says what the push held.
        remote, work = tmp / "remote.git", tmp / "work"
        sh("git", "init", "-q", "--bare", remote)
        sh("git", "init", "-q", work)
        quieten(work)
        (work / "journal.jsonl").write_text(json.dumps({"origin": {"seat": self.SEAT_A, "seq": 4}}) + "\n")
        sh("git", "add", "journal.jsonl", cwd=work)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "p", cwd=work)
        sh("git", "update-ref", "refs/agent-skills/FX-1/s", "HEAD", cwd=work)
        pusher = tmp / "pusher"
        pusher.mkdir()
        (pusher / "collab.py").write_text(
            "import subprocess, sys\n\ndef serve():\n"
            f"    subprocess.run(['git', 'push', '--quiet', {str(remote)!r}, 'refs/agent-skills/FX-1/s:refs/agent-skills/FX-1/s'],"
            f" cwd={str(work)!r}, capture_output=True, text=True, check=True)\n"
            f"    subprocess.run(['git', 'push', '--quiet', {str(remote)!r}, 'refs/agent-skills/FX-1/none:refs/agent-skills/FX-1/none'],"
            f" cwd={str(work)!r}, capture_output=True, text=True)\n\nserve()\n")
        subprocess.run([sys.executable, "-B", str(pusher / "collab.py"), "serve", "--dir", str(folder)], env=env,
                       check=True, cwd=tmp, timeout=60)
        deadline = time.monotonic() + 10
        while not self.case.boundaries.pushes:
            self.assertLess(time.monotonic(), deadline, "the row never read the push")
            time.sleep(0.01)
        push = self.case.boundaries.pushes[0]
        self.assertEqual((len(self.case.boundaries.pushes), push["push"]), (1, "refs/agent-skills/FX-1/s"))
        self.assertTrue(self.case.boundaries.holds(push, (self.SEAT_A, 4)))
        self.assertFalse(self.case.boundaries.holds(push, (self.SEAT_A, 5)))
        # Unread, a loop waits out its gate's seconds at each boundary and says so; a status command, or another
        # script, has no boundaries at all.
        self.case.boundaries.stop()
        env["COLLAB_PASS_GATE_SECONDS"] = "0.3"
        log = self.case.boundaries.log
        for script, command in (("collab.py", "serve"), ("collab.py", "status"), ("other.py", "serve")):
            here = tmp / f"{script}-{command}"
            here.mkdir()
            started = time.monotonic()
            subprocess.run([sys.executable, "-B", str(tmp / script), command, "--dir", str(here)], env=env, check=True,
                           cwd=tmp, timeout=60)
            marks = [json.loads(line) for line in log.read_text().splitlines()
                     if json.loads(line)["dir"] == os.path.realpath(here)]
            if command == "serve" and script == "collab.py":
                self.assertEqual(sum(bool(mark.get("ungated")) for mark in marks), 3)
                self.assertGreaterEqual(time.monotonic() - started, 0.9)
            else:
                self.assertEqual(marks, [])

    def test_every_step_the_row_measures_lists_its_answers(self) -> None:
        source = Path(__file__).read_text()
        steps = set(re.findall(r'self\.converged\("([^"]+)"', source)) - {"after the step"}
        self.assertEqual(steps, set(ANSWERS))


class Waiting(threading.Thread):
    """A wait in a thread of its own, so a wait with no backstop fails its row rather than holding it: what it raised."""

    def __init__(self, wait) -> None:
        super().__init__(daemon=True)
        self.wait, self.raised = wait, None
        self.start()

    def run(self) -> None:
        try:
            self.wait()
        except AssertionError as error:
            self.raised = str(error)

    def join(self, case: unittest.TestCase) -> None:
        super().join(10)
        case.assertFalse(self.is_alive(), "the wait was still waiting 10s on, past its 2s backstop")
        case.assertIsNotNone(self.raised, "the wait returned without failing")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class BaseFetchTests(unittest.TestCase):
    """The test's own fetch of the delivery base never takes a ref a running supervisor's sync loop writes."""

    def test_the_base_fetch_leaves_the_supervisors_remote_refs_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            remote, seed, clone = tmp / "remote.git", tmp / "seed", tmp / "clone"
            sh("git", "init", "-q", "--bare", "--initial-branch=main", remote)
            quieten(remote)
            sh("git", "init", "-q", "--initial-branch=main", seed)
            quieten(seed)
            sh("git", "remote", "add", "origin", remote, cwd=seed)
            for name in ("main", "feature/FX-1"):
                sh("git", "commit", "-q", "--allow-empty", "-m", name, cwd=seed)
                sh("git", "push", "-q", "origin", f"HEAD:refs/heads/{name}", cwd=seed)
            quiet_clone(remote, clone)
            tracking = sh("git", "rev-parse", "refs/remotes/origin/feature/FX-1", cwd=clone).stdout.strip()
            sh("git", "commit", "-q", "--allow-empty", "-m", "the base moves", cwd=seed)
            sh("git", "push", "-q", "origin", "HEAD:refs/heads/feature/FX-1", cwd=seed)
            moved = sh("git", "rev-parse", "HEAD", cwd=seed).stdout.strip()
            # A supervisor's fetch is part-way through updating the remote-tracking ref, and holds its lock.
            lock = clone / ".git/refs/remotes/origin/feature/FX-1.lock"
            lock.write_text(tracking + "\n")
            base = fetch_base(clone)
            self.assertEqual(sh("git", "rev-parse", f"{base}^{{commit}}", cwd=clone).stdout.strip(), moved)
            self.assertEqual(sh("git", "rev-parse", "refs/remotes/origin/feature/FX-1", cwd=clone).stdout.strip(),
                             tracking, "the test's fetch moved a ref the supervisor writes")
            self.assertTrue(lock.is_file(), "the supervisor's lock was taken")

    def test_the_module_fetches_only_through_fetch_branch(self) -> None:
        """Every call in this module that names a fetch or a pull, however it is spelled, is `fetch_branch`'s own, and
        nothing adds a worktree from the remote-tracking ref the supervisors write. (The names are built here, so the
        pin's own words aren't among the module's strings.)"""
        tree = ast.parse(Path(__file__).read_text())
        fetches, tracking = {"fet" + "ch", "pu" + "ll"}, "origin/" + "feature/FX-1"
        found = [(function.name, call.lineno) for function in ast.walk(tree) if isinstance(function, ast.FunctionDef)
                 for call in ast.walk(function) if isinstance(call, ast.Call)
                 if any(isinstance(arg, ast.Constant) and arg.value in fetches for arg in call.args)]
        self.assertEqual([name for name, _ in found], ["fetch_branch"],
                         f"another fetch in this module can take a supervisor's ref: {found}")
        named = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value == tracking]
        self.assertEqual(named, [], "a worktree added from the supervisors' remote-tracking ref")


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(os.name == "nt", "Needs an interactive terminal")
class ScopedControlTests(unittest.TestCase):
    run_quietly = True

    def test_a_pause_grant_cannot_cancel_and_a_stale_tab_cannot_change_the_successor(self):
        from tests.test_run_delivery import StrategyDelivery, setup_delivery, sh
        def setup(fx):
            path = setup_delivery(fx)
            doc = json.loads(path.read_text())
            doc["lanes"]["lane-3"] = {"owns": ["src/three*"]}
            path.write_text(json.dumps(doc, indent=2) + "\n")
            return path
        example = StrategyDelivery(self, autonomy="guided", setup=setup)
        example.snapshot["subjects"]["FX-2"]["capacity"].remove("human")
        example.save()
        example.view = example.preview()
        example.accept()
        example.go("lead-init")
        launch = example.dispatch("FX-2")
        start = ["lane-start", "FX-2", "--base", "feature/FX-1"]
        example.go(*start)
        self.assertIn("human", example.terminal("controls.py", "critical", "--delivery", example.delivery, ok=False))
        update = ["lead-assign", "FX-2", "--lane", "lane-1", "--title", "First", "--note"]
        example.go(*update, "Additional work")
        example.dispatch("FX-2")
        self.assertEqual(example.received()[-1]["action"], "message")
        driver = """
import sys
sys.path.insert(0, sys.argv[1])
import controls, decisions
decisions.terminal_identity = lambda: "test terminal"
def pair(panel):
    code, pending = panel.begin()
    assert panel.authorize_answer(code)
    auth = panel.complete(code, pending)
    auth = {key: auth[key] for key in ("grant","scope","proof")}
    status, result = panel.request("/read", dict(auth, serial=1, edit=None))
    assert status == 200
    view = result["view"]
    key, = view["controls"]
    return dict(auth, serial=1, question=1, choice=key, revision=view["revision"], confirmation=view["controls"][key])
def dashboard(action):
    return decisions.QuestionDashboard(controls.Control("FX-1", action, "FX-2"), 1)
with dashboard("pause") as first, dashboard("cancel") as second:
    stop, cancel = pair(first), pair(second)
    assert first.request("/answer", dict(stop, choice="cancel"))[0] == 403
    assert second.request("/answer", stop)[0] == 403
    assert first.request("/answer", stop)[0] == 200
    assert first.request("/answer", stop)[0] == 403
    assert second.request("/answer", cancel)[0] == 409
"""
        done = sh(sys.executable, "-I", "-B", "-c", driver, example.scripts, cwd=example.root,
                  env=example.fx.env, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("paused", example.go(*update, "Intercepted draft", ok=False))
        driver = driver.split('with dashboard("pause")')[0] + """
with dashboard("reassign") as panel:
    request = pair(panel)
    assert panel.request("/answer", request)[0] == 200
    print(request["revision"])
    assert panel.question()["receipt"]["status"] == "Waiting for evidence"
"""
        done = sh(sys.executable, "-I", "-B", "-c", driver, example.scripts, cwd=example.root,
                  env=example.fx.env, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        resume = ["controls.py", "resume", "--delivery", example.delivery, "--subject", "FX-2"]
        self.assertIn("Stop requested", example.terminal(*resume, ok=False))
        assign = ["lead-assign", "FX-2", "--lane", "lane-3", "--title", "Lane two"]
        self.assertIn("reconcile", example.go(*assign, ok=False))
        proof = example.stop_proof("FX-2", launch["session"], example.received(), done.stdout.strip())
        self.assertIn("unconfirmed", example.driver("reconcile", proof, reply="different-session", ok=False))
        self.assertIn("reconcile", example.go(*assign, ok=False))
        self.assertEqual(example.driver("reconcile", proof)["status"], "Stop confirmed")
        example.paired("resume", "FX-2")
        self.assertIn("lead-assign", example.dispatch("FX-2", ok=False))
        self.assertIn("consent", example.go(*assign, ok=False))
        wrong = [*assign[:3], "lane-1", *assign[4:]]
        self.assertIn("successor", example.go(*wrong, ok=False))
        example.terminal("admission.py", "consent", "--delivery", example.delivery, "--subject", "FX-2",
                         "--lane", "lane-3")
        example.go(*assign)
        self.assertEqual(example.show()["planned"][0]["lane"], "lane-3")
        self.assertEqual(len(example.received()), 2)

        example.story["FX-2"]["lane"] = "lane-3"
        example.dispatch("FX-2")
        example.go(*start)
        example.paired("restart", "FX-2")
        example.driver("reconcile", dict(delivery=example.delivery, subject="FX-2"))
        self.assertIn("consent", example.go(*assign, ok=False))
        self.assertIn("successor", example.go(*wrong, ok=False))
        example.consent("FX-2")
        example.go(*assign)
        example.dispatch("FX-2")
        self.assertEqual(len(example.received()), 4)
        self.assertEqual(len({row["operation"] for row in example.received()}), 4)
        self.assertEqual(example.paired("cancel", "FX-2")["status"], "Waiting for evidence")
        self.assertIn("Waiting for evidence", example.terminal("controls.py", "show", "--delivery", example.delivery,
                                                              "--subject", "FX-2"))
        self.assertEqual(len(example.received()), 4)
