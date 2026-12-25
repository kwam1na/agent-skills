"""Two machines, end to end: one shared delivery written by two clones of one bare remote, from its plan's first draft
to its adoption, driven only through the commands an engineer runs and the supervisors those commands start.

Seat a is the run-delivery fixture's first checkout and seat b a second clone of its remote, each with its own state
directory. Nothing here pushes, fetches or ingests a partition: every write travels through the running supervisors'
sync loops, with `collab.pollSeconds` at 2, and reaches the other machine's record within 10 seconds. After each step
both records compose to the same state and hold the same journal origins in an order consistent with causality.
A peer's record is read from its files, never asked to ingest.

Each step is also measured in passes of the two sync loops, which a shim in every sync loop's process logs: the passes
each loop began after the step's last entry, and the seconds. A step that misses the reach bound fails the row once the
delivery has run to its end, so one run measures every step.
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

# In a sync loop's process, each pass the loop begins, logged with its record folder and the wall-clock time: the
# first when the process starts, and one each time the loop's own poll sleep returns, which `polled` marks.
PASSES_SHIM = """
def passes():
    import json, os, sys, time
    log = os.environ.get("COLLAB_PASS_LOG")
    if not log or sys.argv[:1] == [] or not sys.argv[0].endswith("collab.py") or sys.argv[1:2] != ["serve"]:
        return
    folder = os.path.realpath(sys.argv[sys.argv.index("--dir") + 1])
    def mark(polled):
        with open(log, "a") as out:
            out.write(json.dumps({"dir": folder, "at": time.time(), "polled": polled}) + "\\n")
    real = time.sleep
    def sleep(seconds):
        real(seconds)
        if sys._getframe(1).f_code.co_name == "serve":
            mark(True)
    time.sleep = sleep
    mark(False)
passes()
"""

# b's own publishing credential, so a request to the hosted origin says which machine sent it.
B_TOKEN = "SYNTHETIC_PUBLISHER_CANARY_" + "b" * 30

# The section nobody was given, which b asks for and a's supervisor grants.
A_SECTION = "### S1 (FX-2). Thing one (AC1). Regex `/api/one$`"

RUN_QUIETLY = True  # two supervisors, each with its live view and sync loop, and real git throughout

# A write on one machine shows on the other within this many seconds: two ticks of the sync loop and one push.
REACH_SECONDS = 10
# What each step may take in passes, fixed before it was measured (decision 6 of the steady-tests plan): a sync loop
# pushes and ingests once a pass, so an entry needs one pass of its writer's loop and one of its peer's, and a step may
# take this many passes of each loop after its last entry. A poll that did nothing counts as a pass.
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
        self.passes_log = fx.tmp / "passes.jsonl"
        # The steps that missed the reach bound, which fail the row at its end, and every step's measurement.
        self.misses, self.measured = [], []
        self.env = {**fx.env, "RUN_DELIVERY_SUPERVISOR": "on", "FIXTURE_PUBLISH_TOKEN": publisher_fixtures.TOKEN,
                    "PYTHONPATH": str(shim), "COLLAB_PASS_LOG": str(self.passes_log),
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

    def converged(self, what: str, since: float) -> None:
        """Both records come to hold the same origins, causally ordered, and the same shared state, within the
        backstop of `since`, the moment the step's last command ended. The step is measured; past the reach bound of
        `since`, it is a miss, which fails the row at its end."""
        late = None
        while True:
            same = sorted(origins(self.a)) == sorted(origins(self.b)) and shared_state(self.a) == shared_state(self.b)
            if same and causal(self.a) and causal(self.b):
                done = time.time()
                break
            if late is None and time.monotonic() >= since + REACH_SECONDS:
                late = (f"a {sorted(set(origins(self.a)) ^ set(origins(self.b)))} differ, states equal: "
                        f"{shared_state(self.a) == shared_state(self.b)}")
            if time.monotonic() >= since + BACKSTOP_SECONDS:
                self.fail(f"{what}: the two records didn't converge within the {BACKSTOP_SECONDS}s backstop: {late}")
            time.sleep(0.25)
        begun = self.wall(since)
        # The entries written since the step's last command, with the seconds after it: a merge or the close is
        # measured from a moment its answer was already written by, so their answers count from the command before it.
        command = self.wall(min(since, getattr(self, "ran", since)))
        written = self.written()
        after = [{"kind": entry["kind"], "by": name, "seconds": round(at - command, 2)}
                 for at, name, entry in written if at > command]
        row = self.measure(what, "converged", begun, done, written[-1][0] if written else begun, written=after,
                           answers=[item for item in after if item["kind"] in ANSWERS[what]])
        if late is not None:
            self.missed(f"{what}: the two records didn't converge within {REACH_SECONDS}s: {late}", row)

    def reaches(self, folder: Path, kind: str, what: str, **data) -> dict:
        """The entry of `kind` (matching `data`) that reaches `folder` within the backstop. The reach is measured from
        now; past the reach bound, it is a miss, which fails the row at its end."""
        called, late = time.monotonic(), False
        while True:
            found = [entry for entry in journal(folder) if entry["kind"] == kind
                     and all(entry["data"].get(name) == value for name, value in data.items())]
            if found:
                done = time.time()
                break
            late = late or time.monotonic() >= called + REACH_SECONDS
            if time.monotonic() >= called + BACKSTOP_SECONDS:
                self.fail(f"{what}: no {kind} reached {folder} within the {BACKSTOP_SECONDS}s backstop")
            time.sleep(0.25)
        begun = self.wall(called)
        written = [at for at, _, entry in self.written() if entry["origin"] == found[-1]["origin"]]
        row = self.measure(what, "reached", begun, done, written[0] if written else begun)
        if late:
            self.missed(f"{what}: no {kind} reached {folder} within {REACH_SECONDS}s", row)
        return found[-1]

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

    def marks(self, folder: Path) -> list[dict]:
        """The shim's marks for the sync loop of the record at `folder`, oldest first."""
        log = getattr(self, "passes_log", None)
        # The last piece after the final newline is a line a loop may still be writing.
        lines = log.read_text().split("\n")[:-1] if log is not None and log.is_file() else []
        return [mark for mark in map(json.loads, filter(str.strip, lines)) if mark["dir"] == os.path.realpath(folder)]

    def passes(self, after: float, through: float) -> dict | None:
        """How many passes each machine's sync loop began after `after` and by `through`, from the shim's log; None
        where the log holds none of that machine's passes at all."""
        counted = {}
        for name, folder in (("a", self.a), ("b", self.b)):
            own = [mark["at"] for mark in self.marks(folder)]
            counted[name] = sum(after < at <= through for at in own) if own else None
        return counted

    def measure(self, step: str, kind: str, begun: float, done: float, last: float, **more) -> dict:
        """One step's measurement, kept and appended to the file MEASUREMENTS names: the seconds from `begun` to
        `done`, the moment it was seen to hold, and from `last`, the step's last entry, with the passes each loop began
        after that entry and by `done`."""
        row = {"step": step, "kind": kind, "seconds": round(done - begun, 2), "fromLastEntry": round(done - last, 2),
               "passes": self.passes(last, done), "allowed": PASSES_PER_LOOP, "load": round(os.getloadavg()[0], 1),
               **more}
        self.measured.append(row)
        if os.environ.get(MEASUREMENTS):
            with open(os.environ[MEASUREMENTS], "a") as out:
                out.write(json.dumps({"test": self.id(), **row}) + "\n")
        return row

    def missed(self, message: str, row: dict) -> None:
        self.misses.append(f"{message} (took {row['seconds']}s, {row['fromLastEntry']}s after its last entry, "
                           f"passes {row['passes']})")

    def judged(self) -> None:
        """The row's verdict on its steps, once the delivery has run to its end: every step reached the other machine
        within the reach bound, and the shim logged both sync loops' poll passes, not only each process's start."""
        self.assertFalse(self.misses, "\n".join(self.misses))
        self.assertTrue(self.measured, "no step was measured")
        for name, folder in (("a", self.a), ("b", self.b)):
            self.assertTrue(any(mark.get("polled") for mark in self.marks(folder)),
                            f"the shim logged no poll pass of {name}'s sync loop")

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
        deadline = time.monotonic() + REACH_SECONDS * 3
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
        """`key`'s candidate merges on the base within the queue's own time, and the merge reaches the other machine
        within the backstop of the moment the merging seat's own record held it: that seat, and that moment. The reach
        is measured from that moment; past the reach bound, it is a miss, which fails the row at its end."""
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
        peer = self.b if folder == self.a else self.a
        late = False
        while not any(found["origin"] == entry["origin"] for found in merges(peer)):
            late = late or time.monotonic() >= at + REACH_SECONDS
            if time.monotonic() >= at + BACKSTOP_SECONDS:
                self.fail(f"{key}'s merge didn't reach {peer} within the {BACKSTOP_SECONDS}s backstop of its seat's record")
            time.sleep(0.25)
        row = self.measure(f"{key}'s merge reaches {'a' if peer == self.a else 'b'}", "merged", self.wall(at), time.time(),
                           stamp(entry["at"]))
        if late:
            self.missed(f"{key}'s merge didn't reach {peer} within {REACH_SECONDS}s of its seat's record", row)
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


class ReachBoundTests(unittest.TestCase):
    """`TwoMachinesTests`' reach bound and its measurement over two record folders a timer writes: no fixture, no
    supervisor. Each guards a step's verdict: a reach past the bound is a miss, which fails the row at its end, a step
    that never converges fails at the backstop, and its passes count from its last entry."""

    SEAT_A, SEAT_B = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb"

    def setUp(self) -> None:
        self.enterContext(mock.patch(f"{__name__}.REACH_SECONDS", 0.5))
        self.enterContext(mock.patch(f"{__name__}.BACKSTOP_SECONDS", 2))
        self.enterContext(mock.patch.dict(os.environ, {MEASUREMENTS: ""}))
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.case = TwoMachinesTests("test_a_delivery_two_machines_share_from_its_first_draft")
        self.case.a, self.case.b = tmp / "a", tmp / "b"
        self.case.passes_log = tmp / "passes.jsonl"
        self.case.misses, self.case.measured = [], []
        for folder in (self.case.a, self.case.b):
            folder.mkdir()
            (folder / "state.json").write_text(json.dumps({"meta": {}}))
            self.write(folder, [])
        self.case.tool_seat = {self.case.a: self.SEAT_A, self.case.b: self.SEAT_B}.get

    def write(self, folder: Path, entries: list[dict]) -> None:
        (folder / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def later(self, seconds: float, folder: Path, entries: list[dict]) -> None:
        timer = threading.Timer(seconds, self.write, (folder, entries))
        timer.start()
        self.addCleanup(timer.cancel)

    def merge(self, seat: str, at: float | None = None) -> dict:
        written = datetime.datetime.fromtimestamp(time.time() if at is None else at, datetime.timezone.utc)
        return {"id": 1, "at": written.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "kind": "candidate.merged", "subject": "FX-3",
                "data": {}, "origin": {"seat": seat, "seq": 1}}

    def passed(self, folder: Path, *ats: float) -> None:
        with open(self.case.passes_log, "a") as out:
            out.writelines(json.dumps({"dir": os.path.realpath(folder), "at": at, "polled": True}) + "\n" for at in ats)

    def test_the_merge_reaches_the_peer_within_the_bound_of_the_merging_seat_s_own_record(self) -> None:
        # The merge was written 2s before the seat's record was read; a's loop began a pass between, b's one after.
        now = time.time()
        self.write(self.case.a, [self.merge(self.SEAT_A, at=now - 2)])
        self.later(0.3, self.case.b, [self.merge(self.SEAT_A)])
        self.passed(self.case.a, now - 1)
        self.passed(self.case.b, now - 3, now + 0.1)
        called = time.monotonic()
        seat, at = self.case.merged("FX-3")
        self.assertEqual(seat, self.SEAT_A)
        # The moment returned is the merging seat's, taken before the peer's copy arrived 0.3s later.
        self.assertLess(at - called, 0.2)
        self.assertEqual(self.case.misses, [])
        # The reach is measured from that moment, its passes and last entry from the merge's own stamp.
        row = self.case.measured[-1]
        self.assertEqual((row["step"], row["kind"], row["passes"]), ("FX-3's merge reaches b", "merged", {"a": 1, "b": 1}))
        self.assertAlmostEqual(row["seconds"], 0.4, delta=0.3)
        self.assertAlmostEqual(row["fromLastEntry"], 2.4, delta=0.3)
        # The peer's copy coming later than the bound is a miss, however soon the queue merged.
        self.write(self.case.b, [])
        self.later(1.0, self.case.b, [self.merge(self.SEAT_A)])
        self.case.merged("FX-3")
        self.assertEqual(len(self.case.misses), 1)
        self.assertRegex(self.case.misses[0], "merge didn't reach .* within 0.5s of its seat's record")
        # A copy that never comes fails at the backstop, by name.
        self.write(self.case.b, [])
        with self.assertRaisesRegex(AssertionError, "merge didn't reach .* within the 2s backstop"):
            self.case.merged("FX-3")

    def test_convergence_is_measured_from_the_step_s_last_command(self) -> None:
        self.write(self.case.a, [self.merge(self.SEAT_A)])
        self.later(0.3, self.case.b, [self.merge(self.SEAT_A)])
        # 0.4s already spent since the command, and 0.3s more before b holds it: past the 0.5s bound, a miss.
        self.case.converged("after the admission", since=time.monotonic() - 0.4)
        self.assertEqual(len(self.case.misses), 1)
        self.assertIn("after the admission: the two records didn't converge within 0.5s", self.case.misses[0])
        # Measured from the command just run, the same reach is inside it.
        self.write(self.case.b, [])
        self.later(0.3, self.case.b, [self.merge(self.SEAT_A)])
        self.case.converged("after the admission", since=time.monotonic())
        self.assertEqual(len(self.case.misses), 1)
        # The row's verdict, at its end, names the miss.
        with self.assertRaisesRegex(AssertionError, "after the admission: the two records didn't converge"):
            self.case.judged()

    def test_a_step_that_never_converges_fails_at_the_backstop(self) -> None:
        self.write(self.case.a, [self.merge(self.SEAT_A)])
        with self.assertRaisesRegex(AssertionError, "after the grant: the two records didn't converge within the 2s "
                                                    r"backstop: a \[\('s-aaaaaaaaaaaa', 1\)\] differ"):
            self.case.converged("after the grant", since=time.monotonic())

    def test_a_step_s_passes_count_from_its_last_entry(self) -> None:
        self.enterContext(mock.patch(f"{__name__}.BACKSTOP_SECONDS", 30))
        now = time.time()
        # As in the row: the command ended 3.5s ago, its merge was written 3s ago and seen 2.8s ago, the moment the step
        # is measured from, and the merge reaches b 0.3s from now. a's loop began a pass before the merge, one between
        # the merge and the moment, and one after; b's loop began one after.
        # a also wrote an entry before the command, which the step doesn't count, and one after it that is no answer.
        self.case.ran = time.monotonic() - 3.5
        stamped = lambda entry, number, at: {**entry, "id": number, "at": self.merge(self.SEAT_A, at=at)["at"],
                                             "origin": {"seat": self.SEAT_A, "seq": number}}
        entries = [stamped({"kind": "lane.assigned", "subject": "FX-3", "data": {}}, 1, now - 5),
                   stamped({"kind": "cleanup.done", "subject": None, "data": {}}, 2, now - 3.2),
                   stamped(self.merge(self.SEAT_A), 3, now - 3)]
        self.write(self.case.a, entries)
        self.write(self.case.b, entries[:2])
        self.later(0.3, self.case.b, entries)
        # A pass begun after the step holds, 30s from now, is no pass of the step's.
        self.passed(self.case.a, now - 4, now - 2.9, now - 0.5, now + 30)
        self.passed(self.case.b, now - 5, now - 1)
        self.case.converged("after a's queue merged b's candidate", since=time.monotonic() - 2.8)
        row = self.case.measured[-1]
        self.assertEqual(row["passes"], {"a": 2, "b": 1})
        self.assertEqual(row["allowed"], PASSES_PER_LOOP)
        self.assertAlmostEqual(row["fromLastEntry"], 3.5, delta=0.5)
        self.assertAlmostEqual(row["seconds"], 3.3, delta=0.5)
        # The answer the step waits for is recorded apart, with the seconds it took to write after the command, though
        # it was written before the step's moment.
        self.assertEqual([(item["kind"], item["by"]) for item in row["written"]],
                         [("cleanup.done", "a"), ("candidate.merged", "a")])
        self.assertEqual([(item["kind"], item["by"]) for item in row["answers"]], [("candidate.merged", "a")])
        self.assertAlmostEqual(row["answers"][0]["seconds"], 0.5, delta=0.1)
        # Measured past the bound, the step is a miss that names its passes.
        self.assertIn("passes {'a': 2, 'b': 1}", self.case.misses[0])
        # A machine whose loop the shim logged only at its start leaves the row with nothing to judge its passes by.
        self.case.misses = []
        self.case.judged()
        self.case.passes_log.write_text(json.dumps({"dir": os.path.realpath(self.case.a), "at": now, "polled": True})
                                        + "\n" + json.dumps({"dir": os.path.realpath(self.case.b), "at": now,
                                                              "polled": False}) + "\n")
        with self.assertRaisesRegex(AssertionError, "the shim logged no poll pass of b's sync loop"):
            self.case.judged()
        # Nor does a row that measured no step.
        self.case.measured = []
        with self.assertRaisesRegex(AssertionError, "no step was measured"):
            self.case.judged()

    def test_a_reach_past_the_bound_is_a_miss_and_one_that_never_comes_fails_at_the_backstop(self) -> None:
        self.write(self.case.a, [self.merge(self.SEAT_A)])
        self.later(0.3, self.case.b, [self.merge(self.SEAT_A)])
        self.assertEqual(self.case.reaches(self.case.b, "candidate.merged", "the merge reaches b")["origin"]["seat"],
                         self.SEAT_A)
        self.assertEqual(self.case.misses, [])
        self.assertEqual(self.case.measured[-1]["kind"], "reached")
        # Past the 0.5s bound, the reach is a miss, which the row's verdict names at its end.
        self.write(self.case.b, [])
        self.later(1.0, self.case.b, [self.merge(self.SEAT_A)])
        self.case.reaches(self.case.b, "candidate.merged", "the late merge reaches b")
        self.assertEqual(len(self.case.misses), 1)
        self.assertIn("the late merge reaches b: no candidate.merged reached", self.case.misses[0])
        with self.assertRaisesRegex(AssertionError, "the late merge reaches b: no candidate.merged reached .* within 0.5s"):
            self.case.judged()
        # One that never comes fails at the backstop, by name: in a thread of its own, so a wait with no backstop fails
        # this row rather than holding it.
        self.write(self.case.b, [])
        raised = []

        def lost() -> None:
            try:
                self.case.reaches(self.case.b, "candidate.merged", "the lost merge reaches b")
            except AssertionError as error:
                raised.append(str(error))
        waiting = threading.Thread(target=lost, daemon=True)
        waiting.start()
        waiting.join(10)
        self.assertFalse(waiting.is_alive(), "the reach that never came was still waiting 10s on, past its 2s backstop")
        self.assertEqual(len(raised), 1)
        self.assertRegex(raised[0], "the lost merge reaches b: no candidate.merged reached .* within the 2s backstop")

    def test_the_shim_marks_a_sync_loop_s_start_and_each_of_its_poll_passes(self) -> None:
        tmp = self.case.passes_log.parent
        shim = tmp / "shim"
        shim.mkdir()
        (shim / "sitecustomize.py").write_text(PASSES_SHIM)
        # A stand-in `collab.py serve`: two poll sleeps in `serve`, and one in a helper, which is no pass.
        (tmp / "collab.py").write_text("import time\n\ndef helper():\n    time.sleep(0)\n\n"
                                       "def serve():\n    time.sleep(0)\n    helper()\n    time.sleep(0)\n\nserve()\n")
        (tmp / "other.py").write_text((tmp / "collab.py").read_text())
        env = {**os.environ, "PYTHONPATH": str(shim), "COLLAB_PASS_LOG": str(self.case.passes_log)}
        for script, command in (("collab.py", "serve"), ("collab.py", "status"), ("other.py", "serve")):
            folder = tmp / f"{script}-{command}"
            folder.mkdir()
            subprocess.run([sys.executable, "-B", str(tmp / script), command, "--dir", str(folder)], env=env, check=True,
                           cwd=tmp)
        self.assertEqual([mark["polled"] for mark in self.case.marks(tmp / "collab.py-serve")], [False, True, True])
        self.assertEqual(self.case.marks(tmp / "collab.py-status"), [])
        self.assertEqual(self.case.marks(tmp / "other.py-serve"), [])

    def test_every_step_the_row_measures_lists_its_answers(self) -> None:
        source = Path(__file__).read_text()
        steps = set(re.findall(r'self\.converged\("([^"]+)"', source)) - {"after the step"}
        self.assertEqual(steps, set(ANSWERS))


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
