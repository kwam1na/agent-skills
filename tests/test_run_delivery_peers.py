"""Deliveries on one base: the registry beside the git common directory, the peers `doctor --delivery` and the live
view list, the files a delivery claims, and the `peer.merged` entry a peer's merge journals (Decisions 27 to 30).

Each case is one throwaway repository with a local bare remote. Its first delivery, FX-1, is led from the main
checkout; a second, FX-9, on the same base, is led from a linked worktree of the same repository with its own record,
so both name one registry and one merge slot. A process a case starts, a supervisor or a slot holder, is stopped by
the pid it recorded.
"""
from __future__ import annotations

import contextlib
import datetime
import inspect
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

# The skill's modules another test module already loaded under their plain names, which its lazy imports read: this
# module's imports load them again, so they go back as they were once it has.
KEPT = {name: sys.modules[name] for name in ("delivery_state", "render_state", "run_delivery", "delivery_views_render")
        if name in sys.modules}
from tests.test_run_delivery import (POSIX_ONLY, Fixture, commit, compounding_recorded, doctor_lines, installed_release, sh,
                                     stop_supervisors)
from tests.test_run_delivery_supervisor import hand_off, running, supervised

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "run-delivery" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "orchestrate-work" / "scripts"))
sys.modules.update(KEPT)
import delivery_state  # noqa: E402
import run_delivery as flow  # noqa: E402
import tracker_publisher  # noqa: E402
from tests.quiet_git import quieten

# The fixture plan, with each story naming the file its lane changes.
NAMED = {"### S1 (FX-2). Thing one (AC1). Regex `/api/one$`\n": "\nIt changes `src/one.txt`.\n",
         "### S2 (FX-3). Thing two (AC2)\n": "\nIt changes `src/two.txt`.\n"}

# Limits no machine reaches, for a lead-wait a row reads for its timeout: the real machine's load, disk and swap
# can't wake it with pressure first.
CALM_WAIT = ("--load-multiple", "1e9", "--min-free-bytes", "0", "--swap-growth-bytes", str(2 ** 62))

# Holds a base's merge slot as a delivery's check would, until it is stopped by its pid.
SLOT_HOLDER = r'''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import json, delivery_state
doing = json.loads(sys.argv[5]) if len(sys.argv) > 5 else None
with delivery_state.merge_slot(Path(sys.argv[2]), sys.argv[3], delivery=sys.argv[4], timeout=5, doing=doing):
    print("holding", flush=True)
    time.sleep(600)
'''

# One supervisor pass's peers step, run directly after the base's remote-tracking ref is set back to an earlier commit,
# as a long-running supervisor that no step of its pass fetched for would find it.
PEER_STEP = r'''
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_delivery as flow
flow.CFG = c = flow.Config(Path.cwd(), sys.argv[2])
subprocess.run(["git", "update-ref", f"refs/remotes/{c.remote}/{c.base_branch}", sys.argv[3]], check=True)
print(json.dumps(flow.Supervisor(c, True).peer_merges({})))
'''

# One supervisor pass's target step, with the settle clock at argv[3], in a process of its own as a restarted supervisor.
TARGET_STEP = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_delivery as flow
flow.CFG = c = flow.Config(Path.cwd(), sys.argv[2])
flow.settle_clock = lambda: float(sys.argv[3])
print(json.dumps(flow.Supervisor(c, True).target_settles({})))
'''

# Appends one journal entry as the merge queue writes it.
RUNNER_ENTRY = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import delivery_state
delivery_state.append_journal(Path(sys.argv[2]), kind=sys.argv[3], data=json.loads(sys.argv[4]), lane=None,
                              subject=sys.argv[5], writer="runner")
'''


def sentence_entry(number: int, kind: str, words: str, subject: str) -> dict:
    """An entry as a writer journaled it before it wrote facts: only a sentence, which the journal now refuses."""
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"at": at, "id": number, "kind": kind, "lane": None, "subject": subject, "summary": words}


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_until(condition, what: str, seconds: float = 60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PeerDeliveryTests(unittest.TestCase):
    """Two deliveries on one fixture base, each led from its own checkout of one repository."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    # -- the fixture

    def fixture(self) -> Fixture:
        """FX-1 on feature/FX-1, led from the main checkout, with each story naming its file; not initialized."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        plan = fx.main / "docs/plan.md"
        text = plan.read_text()
        for heading, files in NAMED.items():
            text = text.replace(heading, heading + files)
        plan.write_text(text)
        commit(fx.main, "FX-1: name each story's file")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        supervised(fx)
        return fx

    def peer(self, fx: Fixture, key: str = "FX-9", base: str = "feature/FX-1") -> Path:
        """A second delivery on `base`, its file on the base and its lead checkout a linked worktree of the
        repository, on lead/<key>, with a record of its own. Returns the checkout; not initialized."""
        m = fx.main
        sh("git", "pull", "-q", "--ff-only", "origin", "feature/FX-1", cwd=m)  # past any peer's merge
        d = json.loads((m / ".agents/deliveries/FX-1.json").read_text())
        stories = {f"{key}{k.split('-')[1]}": story for k, story in d["stories"].items()}
        # Its own plan: FX-1's, with each story's key its own.
        plan = (m / d["plan"]).read_text().replace("(FX-2)", f"({key}2)").replace("(FX-3)", f"({key}3)")
        (m / f"docs/plan-{key}.md").write_text(plan)
        d.update(delivery=key, stories=stories, plan=f"docs/plan-{key}.md", stateDirectory=str(fx.tmp / f"record-{key}"))
        if base != "feature/FX-1":
            # Another base the binding serves.
            d["baseBranch"] = base
            binding = json.loads((m / ".agents/orchestration.json").read_text())
            binding["bases"] = [*binding.get("bases", []), base]
            (m / ".agents/orchestration.json").write_text(json.dumps(binding, indent=2))
        (m / f".agents/deliveries/{key}.json").write_text(json.dumps(d, indent=2))
        commit(m, f"{key}: a second delivery")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        lead = fx.tmp / f"lead-{key}"
        sh("git", "worktree", "add", "-q", "-b", f"lead/{key}", lead, "origin/feature/FX-1", cwd=m)
        return lead

    def flow(self, fx: Fixture, key: str, *argv, cwd: Path, env: dict | None = None) -> str:
        code, out = fx.flow("--delivery", key, *argv, cwd=cwd, env=env)
        self.assertEqual(code, 0, out)
        return out

    def doctor(self, fx: Fixture, key: str, cwd: Path) -> dict[str, tuple[str, str]]:
        _, out = fx.flow("--delivery", key, "doctor", "--delivery", key, "--offline", cwd=cwd)
        return doctor_lines(out)

    def registry(self, fx: Fixture) -> Path:
        return (fx.origin.parent / "main/.git/agent-skills/deliveries").resolve()

    def entry(self, fx: Fixture, key: str) -> dict:
        return json.loads((self.registry(fx) / f"{key}.json").read_text())

    def record(self, fx: Fixture, folder: Path) -> dict:
        return json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                             "--dir", folder, "show").stdout)

    def state(self, fx: Fixture, folder: Path, *argv) -> None:
        sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py", "--dir", folder,
           *argv, cwd=fx.main)

    def patch(self, fx: Fixture, folder: Path, writer: str, *argv) -> None:
        """A state tool patch by `writer`, pinned to the record's current version."""
        version = self.record(fx, folder)["state"]["version"]
        self.state(fx, folder, "patch", "--writer", writer, "--version", str(version), *argv)

    def queued(self, fx: Fixture, folder: Path, key: str, lane: str, stage: str = "queued") -> None:
        """`key` in the record's queue, added as the lead adds a candidate and moved to `stage` as the runner moves it."""
        item = {"order": 1, "subject": key, "title": key, "lane": lane, "stage": "queued", "head": "a" * 40,
                "syncedHead": None, "leadInputs": [], "reportedRounds": None, "runId": None, "checks": []}
        state = self.record(fx, folder)["state"]
        queue, planned = state["queue"], [entry for entry in state["planned"] if entry["subject"] != key]
        self.patch(fx, folder, "lead", "--patch", json.dumps({"planned": planned,
                                                              "queue": [*queue, {**item, "order": len(queue) + 1}]}))
        if stage != "queued":
            self.patch(fx, folder, "runner", "--element", f"queue[subject={key}]", "--set", json.dumps({"/stage": stage}))

    def dead_pid(self) -> int:
        """The pid of a process this case started and stopped, and waited for."""
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        return proc.pid

    def hold_slot(self, fx: Fixture, delivery: str, doing: dict | None = None) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-B", "-c", SLOT_HOLDER, str(fx.release / "skills/orchestrate-work/scripts"),
                                 str(fx.main), "feature/FX-1", delivery, *([json.dumps(doing)] if doing else [])],
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(), proc.stdout.close()))
        self.assertEqual(proc.stdout.readline().strip(), "holding")
        return proc

    def merged_on_base(self, fx: Fixture, peer: Path, key: str, story: str, path: str, text: str) -> str:
        """`story` of the peer `key` merged as its queue merges one: a commit on the base changing `path`, and the
        runner's candidate.merged entry in the peer's journal naming the head it merged at."""
        (peer / path).parent.mkdir(parents=True, exist_ok=True)
        sh("git", "fetch", "-q", "origin", cwd=peer)
        sh("git", "checkout", "-q", "--detach", "origin/feature/FX-1", cwd=peer)
        (peer / path).write_text(text)
        commit(peer, f"{story}: {path}")
        head = sh("git", "rev-parse", "HEAD", cwd=peer).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-1", cwd=peer)
        sh("git", "checkout", "-q", f"lead/{key}", cwd=peer)
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts",
           fx.tmp / f"record-{key}", "candidate.merged", json.dumps({"head": head}), story)
        return head

    def peer_merged(self, fx: Fixture) -> list[dict]:
        return [e for e in self.record(fx, fx.tmp / "record")["journal"] if e["kind"] == "peer.merged"]

    # -- the cases

    def test_deliveries_on_one_base_list_each_other_and_one_alone_lists_none(self) -> None:
        fx = self.fixture()
        m = fx.main
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        # Alone on its base: no peers, the slot free, and an assignment that warns of no other delivery.
        rows = self.doctor(fx, "FX-1", m)
        self.assertEqual(rows["deliveries on this base"], ("ok", "no other delivery is registered on feature/FX-1"))
        self.assertEqual(rows["merge slot"], ("ok", "feature/FX-1's merge slot is free"))
        out = self.flow(fx, "FX-1", "lead-assign", "FX-2", "--lane", "lane-1", "--title", "one", cwd=m)
        self.assertNotIn("another delivery", out)
        self.assertNotIn("claims", out)
        # A second delivery, from a linked worktree, with no supervisor.
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        self.assertEqual(self.entry(fx, "FX-9"), {"key": "FX-9", "base": "feature/FX-1", "lead": str(lead.resolve()),
                                                  "state": str((fx.tmp / "record-FX-9").resolve()), "pid": None})
        # Its queue checking one story with another queued, while its check holds the base's merge slot.
        self.patch(fx, fx.tmp / "record-FX-9", "runner", "--set", json.dumps({"/meta/checking/now": {
            "subject": "FX-92", "title": "Thing one", "startedAt": "2026-11-15T10:00:00Z", "steps": []}}))
        self.queued(fx, fx.tmp / "record-FX-9", "FX-93", "lane-2")
        holder = self.hold_slot(fx, "FX-9")
        rows = self.doctor(fx, "FX-1", m)
        status, detail = rows["deliveries on this base"]
        self.assertEqual(status, "ok", detail)
        self.assertEqual(detail, "FX-9 (no supervisor; led from " + str(lead.resolve()) + "): checking FX-92; "
                                 "queued FX-93")
        status, detail = rows["merge slot"]
        self.assertEqual(status, "ok", detail)
        self.assertRegex(detail, rf"^feature/FX-1's merge slot is held by FX-9 \(pid {holder.pid}, since 20\d\d-")
        # From a subfolder of the peer's worktree, which resolves the same registry, it lists FX-1 in turn.
        (lead / "src").mkdir(exist_ok=True)
        rows = self.doctor(fx, "FX-9", lead / "src")
        self.assertEqual(rows["deliveries on this base"][1],
                         f"FX-1 (no supervisor; led from {m.resolve()}): checking nothing; queued nothing")
        self.assertEqual(sorted(p.name for p in self.registry(fx).iterdir()), ["FX-1.json", "FX-9.json"])
        # The built-in live view lists the peer and the slot's holder too.
        page = self.live_page(fx, fx.tmp / "record", m)
        self.assertIn("Deliveries on feature/FX-1", page)
        self.assertIn("FX-9 (no supervisor", page)
        self.assertIn("checking FX-92; queued FX-93", page)
        self.assertIn(f"held by FX-9 (pid {holder.pid}, since", page)
        holder.kill()
        holder.wait()
        # A registry entry that can't be read is shown as unreadable and stops nothing; one on another base isn't
        # listed at all.
        (self.registry(fx) / "FX-5.json").write_text("{not json")
        (self.registry(fx) / "FX-7.json").write_text(json.dumps({"key": "FX-7", "base": "main", "lead": str(m),
                                                                 "state": str(fx.tmp / "record-FX-7"), "pid": None}))
        rows = self.doctor(fx, "FX-1", m)
        self.assertEqual(rows["deliveries on this base"][0], "ok")
        self.assertIn("FX-5.json: unreadable", rows["deliveries on this base"][1])
        self.assertNotIn("FX-7", rows["deliveries on this base"][1])
        self.assertEqual(rows["merge slot"], ("ok", "feature/FX-1's merge slot is free"))
        out = self.flow(fx, "FX-1", "lead-assign", "FX-3", "--lane", "lane-2", "--title", "two", cwd=m)
        self.assertIn("FX-5.json, a delivery registered beside this repository, is unreadable", out)

    def live_page(self, fx: Fixture, record: Path, lead: Path) -> str:
        script = fx.release / "skills/orchestrate-work/scripts/render_state.py"
        proc = subprocess.Popen([sys.executable, "-B", str(script), "live", "--dir", str(record), "--port", "0",
                                 "--repo", str(lead)], cwd=lead, stdout=subprocess.PIPE, text=True,
                                start_new_session=True)
        try:
            said = json.loads(proc.stdout.readline())
            self.assertTrue(said.get("ok"), said)
            with urllib.request.urlopen(f"http://{said['live']}/", timeout=10) as page:
                return page.read().decode("utf-8")
        finally:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()

    def test_a_claim_warns_a_peers_assign_and_accept_of_a_claimed_file_and_refuses_nothing(self) -> None:
        fx = self.fixture()
        m = fx.main
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        # Claims are of whole files, and the delivery's: a region, a line range, a lane, a path outside the repository
        # and a second claim of the same pattern are each refused, and nothing is recorded.
        whole = "a claim is of whole files"
        for argv, said in ((("--claim", "src/one.txt", "--start", "1", "--end", "3"), whole),
                           (("--claim", "src/one.txt:1-3"), whole), (("--claim", "src/one.txt#L1-L3"), whole),
                           (("--claim", "src/one*", "--lane", "lane-1"), "--claim takes neither --lane nor --from"),
                           (("--claim", "/abs/one.txt"), "name a repository-relative file or pattern"),
                           (("--claim", "../one.txt"), "name a repository-relative file or pattern")):
            code, out = fx.flow("--delivery", "FX-9", "lead-own", *argv, cwd=lead)
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
        self.assertEqual(self.record(fx, fx.tmp / "record-FX-9")["state"]["extensions"], {})
        out = self.flow(fx, "FX-9", "lead-own", "--claim", "src/one*", cwd=lead)
        self.assertIn("FX-9 claims src/one*", out)
        code, out = fx.flow("--delivery", "FX-9", "lead-own", "--claim", "src/one*", cwd=lead)
        self.assertEqual(code, 2, out)
        self.assertIn("FX-9 already claims src/one*", out)
        self.assertEqual(self.record(fx, fx.tmp / "record-FX-9")["state"]["extensions"]["claims"], ["src/one*"])
        [claimed] = [e for e in self.record(fx, fx.tmp / "record-FX-9")["journal"] if e["kind"] == "ownership.claimed"]
        self.assertEqual(claimed["data"], {"path": "src/one*", "base": {
            "ref": "origin/feature/FX-1", "head": sh("git", "rev-parse", "origin/feature/FX-1", cwd=lead).stdout.strip()}})
        self.assertNotIn("because", claimed)
        # FX-9's lane-1 holds src/one.txt through a region rather than a whole-file claim, and its FX-92 is queued.
        record9 = fx.tmp / "record-FX-9"
        self.patch(fx, record9, "lead", "--patch", json.dumps({"laneOwnership": {"lane-1": [], "lane-2": ["src/two*"]}}))
        self.patch(fx, record9, "lead", "--patch", json.dumps({"laneRegions": [
            {"lane": "lane-1", "path": "src/one.txt", "baseHead": "a" * 40, "start": 1, "end": 2}]}))
        self.queued(fx, record9, "FX-92", "lane-1")
        # FX-2 names the claimed file: its assignment warns, naming the claim, FX-9's stories on the file and their
        # stages, and still assigns.
        out = self.flow(fx, "FX-1", "lead-assign", "FX-2", "--lane", "lane-1", "--title", "one", cwd=m)
        self.assertIn("Files another delivery on feature/FX-1 claims (a warning; nothing is refused):", out)
        self.assertIn("src/one.txt is claimed by FX-9 (src/one*; FX-9 has no supervisor); its stories on it: "
                      "FX-92 (queued)", out)
        assigned = [e for e in self.record(fx, fx.tmp / "record")["journal"] if e["kind"] == "lane.assigned" and not e["data"].get("seeded")]
        self.assertEqual([e["subject"] for e in assigned], ["FX-2"])
        # FX-3 names only src/two.txt, which nobody claims: no warning.
        out = self.flow(fx, "FX-1", "lead-assign", "FX-3", "--lane", "lane-2", "--title", "two", cwd=m)
        self.assertNotIn("claims", out)
        # The candidate changes the claimed file and another its story doesn't name: its acceptance warns of both, by
        # what it changes, and accepts.
        hand_off(fx, "FX-2", "lane-1", assign=False, files={"src/one-extra.txt": "extra\n"})
        code, out = fx.flow("--delivery", "FX-1", "lead-accept", "FX-2", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("src/one.txt is claimed by FX-9 (src/one*; FX-9 has no supervisor); its stories on it: "
                      "FX-92 (queued)", out)
        self.assertIn("src/one-extra.txt is claimed by FX-9 (src/one*; FX-9 has no supervisor); its stories on it: "
                      "none", out)
        self.assertIn("accepted FX-2", out)
        # A peer whose supervisor is gone still warns, and says it is stale.
        entry = self.entry(fx, "FX-9")
        dead = self.dead_pid()
        (self.registry(fx) / "FX-9.json").write_text(json.dumps({**entry, "pid": dead}))
        out = self.flow(fx, "FX-1", "lead-assign", "FX-2", "--lane", "lane-1", "--title", "one", cwd=m)
        self.assertIn(f"src/one.txt is claimed by FX-9 (src/one*; FX-9 is stale: its supervisor, pid {dead}, isn't "
                      "running); its stories on it: FX-92 (queued)", out)

    def test_a_peers_supervisor_is_listed_live_then_stale_then_live_again_and_close_removes_its_entry(self) -> None:
        fx = self.fixture()
        m = fx.main
        # Initialized with no supervisor, it is listed as having none.
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        self.assertIn("FX-1 (no supervisor;", self.doctor(fx, "FX-9", lead)["deliveries on this base"][1])
        # One initialized before the registry existed is not listed until its supervisor starts.
        (self.registry(fx) / "FX-1.json").unlink()
        self.assertEqual(self.doctor(fx, "FX-9", lead)["deliveries on this base"][1],
                         "no other delivery is registered on feature/FX-1")
        self.flow(fx, "FX-1", "lead-run", "--resume", cwd=m, env=running(fx))
        first = wait_until(lambda: self.entry(fx, "FX-1").get("pid"), "FX-1's supervisor to register")
        self.assertTrue(pid_alive(first))
        self.assertIn(f"FX-1 (live, pid {first}; led from", self.doctor(fx, "FX-9", lead)["deliveries on this base"][1])
        # The live view the supervisor started lists its peer, with nothing but what the supervisor gave it.
        address = json.loads((fx.tmp / "record/live.json").read_text())["address"]
        with urllib.request.urlopen(address, timeout=10) as served:
            page = served.read().decode("utf-8")
        self.assertIn("Deliveries on feature/FX-1", page)
        self.assertIn(f"FX-9 (no supervisor; led from {lead.resolve()}): checking nothing; queued nothing", page)
        # Stopped by its pid, it is stale.
        os.kill(first, signal.SIGTERM)
        wait_until(lambda: not pid_alive(first), "FX-1's supervisor to stop")
        self.assertIn(f"FX-1 (stale: its supervisor, pid {first}, isn't running; led from",
                      self.doctor(fx, "FX-9", lead)["deliveries on this base"][1])
        # Resumed, it is live again with its new pid.
        self.flow(fx, "FX-1", "lead-run", "--resume", cwd=m, env=running(fx))
        second = wait_until(lambda: (pid := self.entry(fx, "FX-1").get("pid")) != first and pid, "a new supervisor")
        self.assertTrue(pid_alive(second))
        self.assertIn(f"FX-1 (live, pid {second}; led from", self.doctor(fx, "FX-9", lead)["deliveries on this base"][1])
        # Its close removes its entry.
        self.state(fx, fx.tmp / "record", "journal", "--kind", "delivery.closed", "--data", "{}")
        fx.flow("--delivery", "FX-1", "lead-close", "--without-compounding", "the fixture closes early", cwd=m)
        self.assertFalse((self.registry(fx) / "FX-1.json").exists())
        self.assertEqual(self.doctor(fx, "FX-9", lead)["deliveries on this base"][1],
                         "no other delivery is registered on feature/FX-1")

    def test_a_peers_merge_of_an_open_storys_file_is_journalled_once_and_no_other_merge_is(self) -> None:
        fx = self.fixture()
        m = fx.main
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        # A merge of FX-2's file from before FX-1's record began is never FX-1's to hear of.
        self.merged_on_base(fx, lead, "FX-9", "FX-90", "src/one.txt", "one, before FX-1\n")
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        other = self.peer(fx, "FX-7", base="feature/FX-7")
        sh("git", "push", "-q", "origin", "origin/feature/FX-1:refs/heads/feature/FX-7", cwd=m)
        self.flow(fx, "FX-7", "lead-init", "--no-supervisor", cwd=other, env={**fx.env, "RUN_DELIVERY_BASE": "feature/FX-7"})
        # FX-3 is merged in FX-1's own record: a file only it names is no open story's.
        self.queued(fx, fx.tmp / "record", "FX-3", "lane-2", stage="merged")
        # FX-9 merges one story touching FX-2's file, one touching only FX-3's, and one touching no story's.
        stale = sh("git", "rev-parse", "origin/feature/FX-1", cwd=m).stdout.strip()
        touched = self.merged_on_base(fx, lead, "FX-9", "FX-92", "src/one.txt", "one, by FX-9\n")
        self.merged_on_base(fx, lead, "FX-9", "FX-93", "src/two.txt", "two, by FX-9\n")
        self.merged_on_base(fx, lead, "FX-9", "FX-94", "docs/notes.md", "notes\n")
        # One merged on the forge, recorded from a snapshot: its head isn't on the base, its summary goes on past it.
        sh("git", "checkout", "-q", "--detach", "origin/feature/FX-1~3", cwd=lead)
        (lead / "src/one.txt").write_text("one, on the forge\n")
        commit(lead, "FX-95: one")
        recovered = sh("git", "rev-parse", "HEAD", cwd=lead).stdout.strip()
        sh("git", "checkout", "-q", "lead/FX-9", cwd=lead)
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts",
           fx.tmp / "record-FX-9", "candidate.merged", json.dumps({"head": recovered}), "FX-95")
        # FX-7, on another base, merges a story touching FX-2's file there: not this delivery's peer.
        sh("git", "fetch", "-q", "origin", cwd=other)
        sh("git", "checkout", "-q", "--detach", "origin/feature/FX-7", cwd=other)
        (other / "src/one.txt").write_text("one, by FX-7\n")
        commit(other, "FX-72: one")
        seven = sh("git", "rev-parse", "HEAD", cwd=other).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-7", cwd=other)
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts",
           fx.tmp / "record-FX-7", "candidate.merged", json.dumps({"head": seven}), "FX-72")
        # A pass that finds the base's ref behind these merges fetches it before it reads one's files, so FX-93's merge
        # isn't read as changing FX-92's file too. It journals FX-92's and FX-95's merges once each; passes by a
        # supervisor started again journal nothing more.
        sh(sys.executable, "-B", "-c", PEER_STEP, fx.tool.parent, "FX-1", stale, cwd=m, env=fx.env)
        self.assertEqual(len(self.peer_merged(fx)), 2, self.peer_merged(fx))
        for _ in range(2):
            self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
            entries = self.peer_merged(fx)
            self.assertEqual(len(entries), 2, entries)
        self.assertEqual([(e["subject"], e["data"]) for e in entries], [
            ("FX-2", {"peer": "FX-9", "head": touched, "files": ["src/one.txt"]}),
            ("FX-2", {"peer": "FX-9", "head": recovered, "files": ["src/one.txt"]})])
        log = [json.loads(line) for line in (fx.tmp / "flow-log/FX-1.supervisor.jsonl").read_text().splitlines()]
        self.assertEqual(log[-1]["peerReads"]["FX-9"], max(e["id"] for e in self.record(fx, fx.tmp / "record-FX-9")["journal"]))
        self.assertNotIn("FX-7", log[-1]["peerReads"])
        reads = [json.loads(line) for line in (fx.tmp / "flow-log/FX-1.peers.jsonl").read_text().splitlines()]
        self.assertEqual({read["peer"] for read in reads}, {"FX-9"})
        # A merge journalled before its commit reaches the base, from a clone that shares nothing with this checkout,
        # holds the read there; once it is pushed, a later pass fetches it and journals it once.
        clone = fx.tmp / "clone"
        sh("git", "clone", "-q", "-b", "feature/FX-1", fx.origin, clone)
        quieten(clone)
        sh("git", "config", "user.email", "fx@example.test", cwd=clone)
        sh("git", "config", "user.name", "fx", cwd=clone)
        (clone / "src/one.txt").write_text("one, from a clone\n")
        commit(clone, "FX-96: one")
        late = sh("git", "rev-parse", "HEAD", cwd=clone).stdout.strip()
        # A merge an older runner journaled as a sentence alone is refused at the journal; the merge is journaled as
        # its facts.
        errors = delivery_state.journal_errors([sentence_entry(1, "candidate.merged", f"Merged FX-96 at {late}", "FX-96")])
        self.assertTrue(errors and "in the older journal shape" in errors[0], errors)
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts",
           fx.tmp / "record-FX-9", "candidate.merged", json.dumps({"head": late}), "FX-96")
        held = max(e["id"] for e in self.record(fx, fx.tmp / "record-FX-9")["journal"])
        self.state(fx, fx.tmp / "record-FX-9", "journal", "--kind", "decision.recorded", "--text", "after FX-96",
                   "--why", "a later entry")
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertEqual(len(self.peer_merged(fx)), 2)
        reads = [json.loads(line) for line in (fx.tmp / "flow-log/FX-1.peers.jsonl").read_text().splitlines()]
        self.assertLess(max(read["through"] for read in reads), held)
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-1", cwd=clone)
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertEqual([e["data"] for e in self.peer_merged(fx)][2:],
                         [{"peer": "FX-9", "head": late, "files": ["src/one.txt"]}])
        # A merge entry that names no head, which only an older writer's sentence could be, is refused at the journal.
        errors = delivery_state.journal_errors([sentence_entry(1, "candidate.merged", "Merged FX-98", "FX-98")])
        self.assertTrue(errors and "in the older journal shape" in errors[0], errors)
        after = self.merged_on_base(fx, lead, "FX-9", "FX-99", "src/one.txt", "one, after a headless merge\n")
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertEqual([e["data"] for e in self.peer_merged(fx)][3:],
                         [{"peer": "FX-9", "head": after, "files": ["src/one.txt"]}])
        # Once FX-2 is settled, a peer's merge of its file is no open story's.
        self.patch(fx, fx.tmp / "record", "lead", "--element", "planned[subject=FX-2]", "--set",
                   json.dumps({"/stage": "settled"}))
        self.merged_on_base(fx, lead, "FX-9", "FX-97", "src/one.txt", "one, after FX-2 settled\n")
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertEqual(len(self.peer_merged(fx)), 4)
        # The tracker publisher posts nothing for it.
        self.assertIsNone(tracker_publisher.kind_updates()["peer.merged"])

    # -- what each delivery waits on in the other

    def target_step(self, fx: Fixture, at: float) -> str:
        """One supervisor pass's target step for FX-1, in a fresh process, as a restarted supervisor would run it, with
        its clock at `at`."""
        done = sh(sys.executable, "-B", "-c", TARGET_STEP, fx.release / "skills/run-delivery/scripts", "FX-1", str(at),
                  cwd=fx.main)
        return json.loads(done.stdout)

    def settled(self, fx: Fixture) -> list[dict]:
        return [e for e in self.record(fx, fx.tmp / "record")["journal"] if e["kind"] == "target.settled"]

    def test_an_integration_lead_names_the_deliveries_merging_into_its_target_and_hears_once_they_settle(self) -> None:
        fx = self.fixture()
        m = fx.main
        path = m / ".agents/deliveries/FX-1.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "integrationTarget": "main"}, indent=2))
        commit(m, "FX-1: rejoins main")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        # With no delivery on main, nothing is said of the target anywhere.
        self.assertNotIn("integration target", self.doctor(fx, "FX-1", m)["deliveries on this base"][1])
        self.assertEqual(self.target_step(fx, time.time()), "no delivery is registered on the target main")
        # FX-9 merges into main: checking one story, another queued.
        lead = self.peer(fx, "FX-9", base="main")
        sh("git", "push", "-q", "origin", "origin/feature/FX-1:refs/heads/main", cwd=m)  # main carries its file
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead, env={**fx.env, "RUN_DELIVERY_BASE": "main"})
        nine = fx.tmp / "record-FX-9"
        self.patch(fx, nine, "runner", "--set", json.dumps({"/meta/checking/now": {
            "subject": "FX-92", "title": "Thing one", "startedAt": "2026-11-15T10:00:00Z", "steps": []}}))
        self.queued(fx, nine, "FX-93", "lane-2")
        listed = f"integration target main: FX-9 (no supervisor; led from {lead.resolve()}): checking FX-92; queued FX-93"
        status, detail = self.doctor(fx, "FX-1", m)["deliveries on this base"]
        self.assertEqual((status, detail), ("ok", f"no other delivery is registered on feature/FX-1 | {listed}"))
        # FX-9, on main, has no same-base peer in FX-1, and lists no target of its own.
        _, out = fx.flow("--delivery", "FX-9", "doctor", "--delivery", "FX-9", "--offline", cwd=lead,
                         env={**fx.env, "RUN_DELIVERY_BASE": "main"})
        self.assertEqual(doctor_lines(out)["deliveries on this base"][1], "no other delivery is registered on main")
        head = sh("git", "rev-parse", "HEAD", cwd=m).stdout.strip()
        compounding_recorded(fx.release, fx.tmp / "record", {"outcome": "not-required", "why": "nothing new"})
        out = self.flow(fx, "FX-1", "lead-integrate", "requested", "--change-request", "https://forge.test/pr/9",
                        "--head", head, cwd=m)
        self.assertIn(listed, out)
        self.assertIn("; merging into the target main: FX-9 checking FX-92, queued FX-93", out)
        # A supervisor's own pass runs the step: while FX-9 checks or queues, nothing settles.
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        passes = (fx.tmp / "flow-log/FX-1.supervisor.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(passes[-1])["target"], "FX-9 checking or queued on main")
        # FX-92 merges; FX-93, only queued now, still holds the settle back, and a pass well after the merge keeps
        # when it saw FX-9 busy.
        self.patch(fx, nine, "runner", "--set", json.dumps({"/meta/checking/now": None}))
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts", nine,
           "candidate.merged", json.dumps({"head": "b" * 40}), "FX-92")
        merged = flow.stamp_seconds(self.record(fx, nine)["journal"][-1]["at"])
        self.assertEqual(self.target_step(fx, merged + 1000), "FX-9 checking or queued on main")
        # FX-93 is withdrawn, which journals nothing: the window runs from the pass that last saw it, not the merge.
        self.patch(fx, nine, "lead", "--patch", json.dumps({"queue": []}))
        quiet = merged + 1000
        self.assertEqual(self.target_step(fx, quiet + 599), "main settles in 1s if it stays quiet")
        self.assertEqual(self.settled(fx), [])
        self.assertEqual(self.target_step(fx, quiet + 600), "main settled after FX-9 merged")
        [first] = self.settled(fx)
        self.assertEqual((first["subject"], first["data"]),
                         ("FX-1", {"target": "main", "peers": ["FX-9"], "stories": ["FX-92"], "seconds": 600.0}))
        # A restarted supervisor settles it never again.
        self.assertEqual(self.target_step(fx, quiet + 10 ** 5), "nothing merged into main since its last settle")
        self.assertEqual(len(self.settled(fx)), 1)
        # The lead's wait sets a five-second window in the record, and a second merge settles at five seconds.
        code, out = fx.flow("--delivery", "FX-1", "lead-wait", "--target-quiet", "5", "--timeout", "0.1", *CALM_WAIT,
                            cwd=m)
        # The limits the wait ran with, from its own restart: an option after CALM_WAIT can't set them back.
        ran, calm = (delivery_state.wait_arguments(list(arguments)) for arguments in (
            json.loads((fx.tmp / "flow-log/FX-1.wait.json").read_text())["restart"], CALM_WAIT))
        self.assertEqual([vars(ran)[k] for k in ("load_multiple", "min_free_bytes", "swap_growth_bytes")],
                         [vars(calm)[k] for k in ("load_multiple", "min_free_bytes", "swap_growth_bytes")], out)
        self.assertEqual(code, 3, out)
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts", nine,
           "candidate.merged", json.dumps({"head": "c" * 40}), "FX-94")
        again = max(flow.stamp_seconds(self.record(fx, nine)["journal"][-1]["at"]), quiet)  # the later of it and the busy pass
        self.assertEqual(self.target_step(fx, again + 4), "main settles in 1s if it stays quiet")
        self.assertEqual(self.target_step(fx, again + 5), "main settled after FX-9 merged")
        self.assertEqual([e["data"]["stories"] for e in self.settled(fx)], [["FX-92"], ["FX-94"]])
        # FX-9 merges its last story and closes inside the window, leaving the registry: its merge still settles.
        sh(sys.executable, "-B", "-c", RUNNER_ENTRY, fx.release / "skills/orchestrate-work/scripts", nine,
           "candidate.merged", json.dumps({"head": "d" * 40}), "FX-95")
        last = max(flow.stamp_seconds(self.record(fx, nine)["journal"][-1]["at"]), quiet)  # the later of it and the busy pass
        (self.registry(fx) / "FX-9.json").unlink()
        self.assertEqual(self.target_step(fx, last + 4), "main settles in 1s if it stays quiet")
        self.assertEqual(self.target_step(fx, last + 5), "main settled after FX-9 merged")
        self.assertEqual([e["data"]["stories"] for e in self.settled(fx)], [["FX-92"], ["FX-94"], ["FX-95"]])

    def peer_waits(self, fx: Fixture, folder: Path) -> dict:
        """The record's peer-waits.json as the last supervisor pass wrote it, its sentences by name."""
        written = json.loads((folder / "peer-waits.json").read_text())
        self.assertEqual(written["spec"], "delivery-peer-waits/1")
        self.assertGreater(written["staleAfter"], written["at"])
        return {name: [(wait["subject"], wait["words"]) for wait in written[name]] for name in ("waits", "waitedOn")}

    def files_named(self, fx: Fixture) -> None:
        """FX-1's plan sections name their files in a `Files:` sentence, which its planned entries carry."""
        plan = fx.main / "docs/plan.md"
        plan.write_text(plan.read_text().replace("It changes `src/one.txt`.", "Files: `src/one.txt`.")
                        .replace("It changes `src/two.txt`.", "Files: `src/two.txt`."))
        commit(fx.main, "FX-1: name each story's files")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)

    def test_a_claim_is_a_wait_in_the_delivery_that_needs_the_file_and_a_line_in_the_one_that_claims_it(self) -> None:
        fx = self.fixture()
        m = fx.main
        self.files_named(fx)
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        record1, record9 = fx.tmp / "record", fx.tmp / "record-FX-9"
        self.patch(fx, record9, "lead", "--patch", json.dumps({"laneOwnership": {"lane-1": [], "lane-2": ["src/two*"]}}))
        self.flow(fx, "FX-9", "lead-own", "--claim", "src/one*", cwd=lead)
        # Each delivery's own pass derives its side from the same facts: FX-1's FX-2 names the file FX-9 claims.
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.flow(fx, "FX-9", "lead-run", "--once", cwd=lead)
        # FX-3 names src/two.txt, which nobody claims: it waits on nothing.
        self.assertEqual(self.peer_waits(fx, record1), {"waitedOn": [], "waits": [
            ("FX-2", "Waits for delivery FX-9, which claims src/one.txt.")]})
        self.assertEqual(self.peer_waits(fx, record9), {"waits": [], "waitedOn": [
            ("lead", "Delivery FX-1's FX-2 waits on this delivery's claim on src/one.txt.")]})
        # It is derived and never stored: the record holds none of it, and the views add it while the file is fresh.
        shown = self.record(fx, record1)
        self.assertNotIn("Waits for delivery FX-9", json.dumps(shown))
        # Released, both sides clear on their next pass, with no action from either lead.
        self.patch(fx, record9, "lead", "--patch", json.dumps({"extensions": {"claims": []}}))
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.flow(fx, "FX-9", "lead-run", "--once", cwd=lead)
        self.assertEqual(self.peer_waits(fx, record1), {"waits": [], "waitedOn": []})
        self.assertEqual(self.peer_waits(fx, record9), {"waits": [], "waitedOn": []})
        # Claimed again, then closed with its claim still listed: FX-1's next pass waits on nothing.
        self.flow(fx, "FX-9", "lead-own", "--claim", "src/one*", cwd=lead)
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertTrue(self.peer_waits(fx, record1)["waits"])
        self.state(fx, record9, "journal", "--kind", "delivery.closed", "--data", "{}")
        fx.flow("--delivery", "FX-9", "lead-close", "--without-compounding", "the fixture closes early", cwd=lead)
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.assertEqual(self.peer_waits(fx, record1), {"waits": [], "waitedOn": []})

    def waiting(self, fx: Fixture, *argv: str, cwd: Path) -> subprocess.Popen:
        """A lead command of FX-1 started while the slot is held, until its waiter file is written; stopped by its pid."""
        proc = subprocess.Popen([sys.executable, "-B", str(fx.tool), "--delivery", "FX-1", *argv], cwd=cwd, env=fx.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(), proc.stdout.close()))
        lock = delivery_state.merge_slot_path(fx.main, "feature/FX-1")
        wait_until(lambda: any(w["pid"] == proc.pid for w in delivery_state.slot_parties(lock)["waiters"])
                   or proc.poll() is not None, f"{argv[0]} to wait for the slot")
        if proc.poll() is not None:
            self.fail(f"{argv[0]} ended instead of waiting: {proc.stdout.read()}")
        return proc

    def test_a_lead_command_waiting_on_a_peers_hold_says_which_delivery_what_it_does_and_since_when(self) -> None:
        fx = self.fixture()
        m = fx.main
        # The writer upgrade waits for the slot within the binding's check timeout.
        binding = json.loads((m / ".agents/orchestration.json").read_text())
        (m / ".agents/orchestration.json").write_text(json.dumps({**binding, "checkTimeoutSeconds": 120}, indent=2))
        commit(m, "FX-1: a check timeout the upgrade waits within")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        self.flow(fx, "FX-1", "lead-init", "--no-supervisor", cwd=m)
        lead = self.peer(fx)
        self.flow(fx, "FX-9", "lead-init", "--no-supervisor", cwd=lead)
        record1, record9 = fx.tmp / "record", fx.tmp / "record-FX-9"
        lock = delivery_state.merge_slot_path(fx.main, "feature/FX-1")
        holder = self.hold_slot(fx, "FX-9", {"what": "check", "subject": "FX-92"})
        since = delivery_state.slot_parties(lock)["holder"]["since"]
        at = datetime.datetime.strptime(since[:19], "%Y-%m-%dT%H:%M:%S").strftime("%H:%M UTC")
        push = self.waiting(fx, "lead-push", "--wait-seconds", "120", cwd=m)
        [waiter] = delivery_state.slot_parties(lock)["waiters"]
        self.assertEqual((waiter["delivery"], waiter["doing"]), ("FX-1", {"what": "push"}))
        # Each delivery's pass: FX-1's lead waits on FX-9's check, and FX-9 says FX-1 waits on it.
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.flow(fx, "FX-9", "lead-run", "--once", cwd=lead)
        self.assertEqual(self.peer_waits(fx, record1), {"waitedOn": [], "waits": [
            ("lead", f"The lead's push waits for delivery FX-9, which is checking FX-92, since {at}.")]})
        self.assertEqual(self.peer_waits(fx, record9), {"waits": [], "waitedOn": [
            ("FX-92", "Delivery FX-1 waits to start pushing.")]})
        push.kill()
        push.wait()
        # The writer upgrade says so in its waiter file too.
        upgrade = self.waiting(fx, "lead-upgrade-writer", "--expected", "0" * 64, "--reason", "test", "--no-supervisor",
                               cwd=m)
        [waiter] = delivery_state.slot_parties(lock)["waiters"]
        self.assertEqual((waiter["pid"], waiter["doing"]), (upgrade.pid, {"what": "upgrade"}))
        # Its own supervisor is parked while it waits, so it says its own wait, with no pass.
        wait_until(lambda: "writer upgrade" in json.dumps(self.peer_waits(fx, record1)), "the upgrade to say its wait")
        self.assertEqual(self.peer_waits(fx, record1)["waits"], [
            ("lead", f"The lead's writer upgrade waits for delivery FX-9, which is checking FX-92, since {at}.")])
        # Nothing rewrites it while it waits, so it stays fresh for as long as the upgrade may wait.
        written = json.loads((record1 / "peer-waits.json").read_text())
        lasts = (datetime.datetime.fromisoformat(written["staleAfter"][:-1]) - datetime.datetime.fromisoformat(written["at"][:-1]))
        self.assertGreaterEqual(lasts.total_seconds(), 120)
        upgrade.kill()
        upgrade.wait()
        # A push waiting when the holder lets go takes the slot and finishes, and both sides clear on their next pass.
        push = self.waiting(fx, "lead-push", "--wait-seconds", "120", cwd=m)
        holder.kill()
        holder.wait()
        self.assertEqual(push.wait(120), 0)
        self.flow(fx, "FX-1", "lead-run", "--once", cwd=m)
        self.flow(fx, "FX-9", "lead-run", "--once", cwd=lead)
        self.assertEqual(self.peer_waits(fx, record1), {"waits": [], "waitedOn": []})
        self.assertEqual(self.peer_waits(fx, record9), {"waits": [], "waitedOn": []})


class CalmWaitTests(unittest.TestCase):
    """The limits a peer row's lead-wait takes, so the row reads its timeout on a loaded machine too."""

    def test_no_machine_reading_wakes_a_wait_with_the_calm_limits(self) -> None:
        record = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO())):
            self.assertEqual(delivery_state.main(["--dir", str(record), "init", "--headline", "Fixture"]), 0)
        limits = delivery_state.wait_arguments(list(CALM_WAIT))
        # Far past any machine: every core at a million, no free disk, and swap growing by a petabyte a poll.
        swapped = iter(range(0, 10 ** 18, 10 ** 15))
        clock = [0.0]

        def wait(**options) -> tuple[int, dict]:
            clock[0] = 0.0
            return delivery_state.wait_for_lead(
                record, after=None, timeout=100, poll=10, **options,
                read_machine=lambda _: {"cores": 10, "load5": 10.0 ** 7, "diskFreeBytes": 0, "swapUsedBytes": next(swapped)},
                read_ledger=lambda: {"unavailable": "a test's"}, clock=lambda: clock[0],
                sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))

        code, result = wait(load_multiple=limits.load_multiple, min_free_bytes=limits.min_free_bytes,
                            swap_growth_bytes=limits.swap_growth_bytes)
        self.assertEqual((code, result["woke"], result["pressure"]), (3, "expired", []))
        # The same readings wake a wait with the default limits on its first poll, as the loaded machine did the row's.
        code, result = wait()
        self.assertEqual((code, result["woke"]), (0, "pressure"))
        self.assertEqual({p["signal"] for p in result["pressure"]}, {"load", "disk"})

    def test_the_integration_lead_row_waits_with_the_calm_limits(self) -> None:
        row = PeerDeliveryTests.test_an_integration_lead_names_the_deliveries_merging_into_its_target_and_hears_once_they_settle
        self.assertIn('"lead-wait", "--target-quiet", "5", "--timeout", "0.1", *CALM_WAIT,', inspect.getsource(row))


class PeerWordingTests(unittest.TestCase):
    """The words that say how deliveries on one base see each other, where a lead reads them."""

    def text(self, relative: str) -> str:
        return " ".join((ROOT / relative).read_text(encoding="utf-8").split())

    def test_the_guide_says_where_deliveries_register_how_a_claim_warns_and_what_peer_merged_posts(self) -> None:
        guide = self.text("skills/orchestrate-work/references/orchestration-guide.md")
        for phrase in ("| `peer.merged` | None: the supervisor journals a merge by another delivery on the base that "
                       "changed a file one of this delivery's open stories names",
                       "run-delivery registers each delivery in `<git-common-dir>/agent-skills/deliveries/`, one JSON "
                       "file named for its key",
                       "`lead-own --claim PATTERN` claims whole files on the base, in the delivery's own record; a region "
                       "or a line range is refused.",
                       "and refuse nothing.",
                       "A delivery alone on its base, with the slot free, shows no section."):
            self.assertIn(phrase, guide)

    def test_the_integration_recipe_waits_for_the_target_to_settle(self) -> None:
        guide = self.text("skills/orchestrate-work/references/orchestration-guide.md")
        recipe = guide[guide.index("## Updating an integration base"):]
        for phrase in ("Wait for the target to settle before an integration review round or a full-suite run.",
                       "Once a target peer has merged and every target peer's queue has been empty for the window, 600 "
                       "seconds unless `lead-wait --target-quiet SECONDS` sets the record's own, the supervisor journals "
                       "`target.settled`, which wakes the lead's wait."):
            self.assertIn(phrase, recipe)
        self.assertIn("| `target.settled` | None: the supervisor journals that the deliveries merging into the "
                      "integration target went quiet once a merge landed there", guide)

    def test_the_command_table_names_the_claim_form_of_lead_own(self) -> None:
        self.assertIn("`--claim` claims whole files on the base for the delivery itself, in its own record, so another "
                      "delivery on the base warns, without refusing,", self.text("skills/run-delivery/SKILL.md"))



# -- the waits on other deliveries, derived in-process from records and slot files a case writes

WORDS = ROOT / "skills/orchestrate-work/references/wait-words.json"
CLOCK = "2026-11-17T14:10:02Z"


def ours() -> dict:
    """APP-1's record: APP-2 planned in idle lane 1, naming skills/render.py; APP-3 building in lane 2, which holds
    skills/views.py, which APP-1 claims; APP-5 queued in lane 2."""
    return {"state": {"lanes": [{"id": "lane-1", "state": "idle"}, {"id": "lane-2", "state": "working"}],
                      "queue": [{"subject": "APP-5", "lane": "lane-2", "stage": "queued"}],
                      "planned": [{"subject": "APP-2", "lane": "lane-1", "stage": "planned", "files": ["skills/render.py"]},
                                  {"subject": "APP-3", "lane": "lane-2", "stage": "building", "files": ["skills/views.py"]}],
                      "laneOwnership": {"lane-2": ["skills/views.py"]}, "extensions": {"claims": ["skills/views.py"]}},
            "journal": []}


def theirs() -> dict:
    """PEER-1's record: its lane 1 holds skills/*.py for PEER-2, which is building, and it claims skills/render.py;
    PEER-3, planned, names skills/views.py."""
    return {"key": "PEER-1", "state": {
        "lanes": [], "queue": [], "laneOwnership": {"lane-1": ["skills/*.py"]}, "extensions": {"claims": ["skills/render.py"]},
        "planned": [{"subject": "PEER-2", "lane": "lane-1", "stage": "building", "files": ["skills/render.py"]},
                    {"subject": "PEER-3", "lane": "lane-2", "stage": "planned", "files": ["skills/views.py"]}]}}


FREE = {"holder": None, "waiters": []}


def said(found: dict, name: str = "waits") -> list[tuple]:
    return [(wait["subject"], wait["words"]) for wait in found[name]]


class PeerWaitsTests(unittest.TestCase):
    """A claim or the merge slot gives a wait in the delivery that waits and a line in the one it waits on, from the
    same facts, and both go when the claim is released or the slot is."""

    def test_a_claimed_file_is_a_wait_on_the_peer_and_its_story_and_the_peer_says_who_waits_on_its_claim(self) -> None:
        found = delivery_state.peer_waits(ours(), "APP-1", [theirs()], FREE)
        self.assertEqual(said(found), [
            ("APP-2", "Waits for delivery PEER-1, whose PEER-2 claims skills/render.py."),
            ("lane-1", "Lane 1 is next on APP-2, which waits for delivery PEER-1, whose PEER-2 claims skills/render.py.")])
        # The idle lane's wait is its next story's: on the same delivery and story, freed the same way.
        for subject in ("APP-2", "lane-1"):
            [wait] = [wait for wait in found["waits"] if wait["subject"] == subject]
            self.assertEqual({k: wait[k] for k in ("on", "cause", "stage", "frees", "needsSomeone")},
                             {"on": {"delivery": "PEER-1", "subject": "PEER-2"}, "cause": "claim", "stage": "building",
                              "frees": "released", "needsSomeone": False})
        # PEER-3 waits on APP-1's claim: said under APP-3, the story on the file.
        self.assertEqual(said(found, "waitedOn"), [("APP-3", "Delivery PEER-1's PEER-3 waits on this delivery's claim on skills/views.py.")])
        self.assertEqual(found["waitedOn"][0]["by"], [{"delivery": "PEER-1", "subject": "PEER-3"}])
        # The peer derives the same from its side: its PEER-3 waits on APP-1, and it says APP-2 waits on its claim.
        peer = {"state": theirs()["state"], "journal": []}
        mirror = delivery_state.peer_waits(peer, "PEER-1", [{"key": "APP-1", "state": ours()["state"]}], FREE)
        self.assertEqual(said(mirror), [("PEER-3", "Waits for delivery APP-1, whose APP-3 claims skills/views.py.")])
        self.assertEqual(said(mirror, "waitedOn"), [("PEER-2", "Delivery APP-1's APP-2 waits on this delivery's claim on skills/render.py.")])

    def test_a_claim_no_story_holds_names_the_delivery_and_is_said_under_the_lead(self) -> None:
        peer = theirs()
        peer["state"]["laneOwnership"] = {}
        document = ours()
        document["state"]["laneOwnership"] = {}
        found = delivery_state.peer_waits(document, "APP-1", [peer], FREE)
        self.assertEqual(said(found)[0], ("APP-2", "Waits for delivery PEER-1, which claims skills/render.py."))
        self.assertEqual(found["waits"][0]["on"], {"delivery": "PEER-1"})
        self.assertEqual([subject for subject, _ in said(found, "waitedOn")], ["lead"])

    def test_a_released_claim_a_closed_peer_and_a_started_story_wait_on_nothing(self) -> None:
        peer = theirs()
        peer["state"]["extensions"] = {"claims": []}
        document = ours()
        document["state"]["extensions"] = {}
        self.assertEqual(delivery_state.peer_waits(document, "APP-1", [peer], FREE), {"waits": [], "waitedOn": []})
        # A closed peer is no longer registered, so it is not among the peers.
        self.assertEqual(delivery_state.peer_waits(ours(), "APP-1", [], FREE), {"waits": [], "waitedOn": []})
        started = ours()
        started["state"]["planned"][0]["stage"] = "building"
        self.assertEqual(said(delivery_state.peer_waits(started, "APP-1", [theirs()], FREE)), [])

    def test_a_story_naming_no_claimed_file_and_a_peers_started_story_wait_on_nothing(self) -> None:
        document = ours()
        document["state"]["planned"].append({"subject": "APP-4", "lane": "lane-1", "stage": "planned",
                                             "files": ["docs/unclaimed.md"]})
        peer = theirs()
        peer["state"]["planned"].append({"subject": "PEER-4", "lane": "lane-2", "stage": "building",
                                         "files": ["skills/views.py"]})
        found = delivery_state.peer_waits(document, "APP-1", [peer], FREE)
        self.assertEqual([subject for subject, _ in said(found)], ["APP-2", "lane-1"])
        self.assertEqual([wait["by"] for wait in found["waitedOn"]], [[{"delivery": "PEER-1", "subject": "PEER-3"}]])

    def test_only_an_idle_lane_says_a_claim_wait_and_only_its_next_planned_storys(self) -> None:
        document = ours()
        # Lane 1 is idle and next on APP-4, which names no claimed file; lane 2 is working: neither says APP-2's or
        # APP-6's wait.
        document["state"]["planned"] = [
            {"subject": "APP-4", "lane": "lane-1", "stage": "planned", "files": ["docs/unclaimed.md"]},
            {"subject": "APP-2", "lane": "lane-1", "stage": "planned", "files": ["skills/render.py"]},
            {"subject": "APP-6", "lane": "lane-2", "stage": "planned", "files": ["skills/render.py"]}]
        found = delivery_state.peer_waits(document, "APP-1", [theirs()], FREE)
        self.assertEqual([subject for subject, _ in said(found)], ["APP-2", "APP-6"])
        # A story lane 1 has already started is not what it is next on: its next planned story, APP-2, is.
        document["state"]["planned"] = [
            {"subject": "APP-7", "lane": "lane-1", "stage": "building", "files": ["docs/unclaimed.md"]},
            {"subject": "APP-2", "lane": "lane-1", "stage": "planned", "files": ["skills/render.py"]}]
        found = delivery_state.peer_waits(document, "APP-1", [theirs()], FREE)
        self.assertEqual(said(found)[1:], [
            ("lane-1", "Lane 1 is next on APP-2, which waits for delivery PEER-1, whose PEER-2 claims skills/render.py.")])

    def test_needs_you_never_calls_a_story_free_to_start_while_the_views_say_it_waits_on_a_peer(self) -> None:
        document = ours()
        document["state"]["planned"].append({"subject": "APP-4", "lane": "lane-1", "stage": "planned", "files": []})
        with tempfile.TemporaryDirectory() as folder:
            c = types.SimpleNamespace(release=ROOT, state=Path(folder))

            def free() -> list[str]:
                return [item["source"] for item in flow.waits_needing(c, document, []) if "free to start" in item["text"]]

            def write(seconds: int) -> None:
                at = datetime.datetime.now(datetime.timezone.utc)
                stale = (at + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
                (Path(folder) / "peer-waits.json").write_text(json.dumps({
                    "spec": "delivery-peer-waits/1", "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "staleAfter": stale,
                    **delivery_state.peer_waits(document, "APP-1", [theirs()], FREE)}))

            self.assertEqual(free(), ["APP-2's waits", "APP-4's waits"])
            # While the views say APP-2 waits on PEER-1's claim, "Needs you" doesn't call it free; stale, they say
            # nothing of other deliveries, and neither does it.
            write(600)
            self.assertEqual(free(), ["APP-4's waits"])
            write(-60)
            self.assertEqual(free(), ["APP-2's waits", "APP-4's waits"])

    def test_a_peers_landed_story_is_not_named_and_one_its_region_covers_is(self) -> None:
        peer = theirs()
        peer["state"]["planned"][0]["stage"] = "settled"
        peer["state"]["queue"] = [{"subject": "PEER-6", "lane": "lane-1", "stage": "merged"}]
        self.assertEqual(said(delivery_state.peer_waits(ours(), "APP-1", [peer], FREE))[0],
                         ("APP-2", "Waits for delivery PEER-1, which claims skills/render.py."))
        peer["state"]["laneRegions"] = [{"lane": "lane-3", "path": "skills/render.py", "start": 1, "end": 2}]
        peer["state"]["planned"].append({"subject": "PEER-7", "lane": "lane-3", "stage": "building"})
        self.assertEqual(said(delivery_state.peer_waits(ours(), "APP-1", [peer], FREE))[0],
                         ("APP-2", "Waits for delivery PEER-1, whose PEER-7 claims skills/render.py."))

    def test_the_queue_named_by_its_headline_is_the_delivery_its_key_names(self) -> None:
        document = ours()
        document["state"].update(meta={"headline": "Show what everything waits on"}, extensions={})
        peer = theirs()
        peer["state"].update(meta={"headline": "The peer's own headline"}, extensions={}, planned=[])
        mine = {"delivery": "Show what everything waits on", "doing": {"what": "check", "subject": "APP-5"}}
        theirs_ = {"delivery": "The peer's own headline", "doing": {"what": "check", "subject": "PEER-2"}}
        # This delivery's queue holds the slot, and a peer's lead push waits: said under the piece, by the peer's key.
        found = delivery_state.peer_waits(document, "APP-1", [peer], self.slot(mine, {"delivery": "PEER-1", "doing": {"what": "push"}}))
        self.assertEqual(said(found, "waitedOn"), [("APP-5", "Delivery PEER-1 waits to start pushing.")])
        # A peer's queue holds it, and this delivery's queue's front piece waits: the wait names the peer by its key.
        found = delivery_state.peer_waits(document, "APP-1", [peer], self.slot(theirs_, {**mine, "doing": {"what": "check", "subject": "APP-5"}}))
        self.assertEqual(said(found), [("APP-5", "APP-5 waits for delivery PEER-1, which is checking PEER-2, since 14:10 UTC.")])
        self.assertEqual(found["waits"][0]["on"], {"delivery": "PEER-1", "subject": "PEER-2"})
        # A headline that is another delivery's key names that delivery, not this one.
        document["state"]["meta"]["headline"] = "PEER-1"
        found = delivery_state.peer_waits(document, "APP-1", [peer], self.slot({"delivery": "APP-1", "doing": {"what": "push"}},
                                                                             {"delivery": "PEER-1", "doing": {"what": "sync"}}))
        self.assertEqual(said(found, "waitedOn"), [("lead", "Delivery PEER-1 waits to start syncing.")])
        document["state"]["meta"]["headline"] = "Show what everything waits on"
        # This delivery's own lead waiting on its own queue waits on no other delivery.
        found = delivery_state.peer_waits(document, "APP-1", [peer], self.slot(mine, {"delivery": "APP-1", "doing": {"what": "push"}}))
        self.assertEqual(found, {"waits": [], "waitedOn": []})

    def test_a_merge_waiter_is_said_under_its_piece(self) -> None:
        slot = self.slot({"delivery": "PEER-1", "doing": {"what": "check", "subject": "PEER-2"}},
                         {"delivery": "APP-1", "doing": {"what": "merge", "subject": "APP-5"}})
        self.assertEqual([subject for subject, _ in said(delivery_state.peer_waits(ours(), "APP-1", [], slot))], ["APP-5"])

    def slot(self, holder: dict | None, *waiters: dict) -> dict:
        return {"holder": None if holder is None else {"pid": 1, "since": CLOCK, **holder},
                "waiters": [{"pid": 10 + index, "since": CLOCK, **waiter} for index, waiter in enumerate(waiters)]}

    def test_a_lead_command_and_the_queues_front_piece_wait_on_the_peers_hold_saying_what_it_does_and_since(self) -> None:
        for what, words in (("push", "push"), ("sync", "sync"), ("upgrade", "writer upgrade")):
            with self.subTest(what=what):
                slot = self.slot({"delivery": "PEER-1", "doing": {"what": "check", "subject": "PEER-2"}},
                                 {"delivery": "APP-1", "doing": {"what": what}})
                [wait] = delivery_state.peer_waits(ours(), "APP-1", [], slot)["waits"]
                self.assertEqual((wait["subject"], wait["words"]), (
                    "lead", f"The lead's {words} waits for delivery PEER-1, which is checking PEER-2, since 14:10 UTC."))
                self.assertEqual({k: wait[k] for k in ("on", "cause", "stage", "frees", "since", "needsSomeone")},
                                 {"on": {"delivery": "PEER-1", "subject": "PEER-2"}, "cause": "slot", "stage": "check",
                                  "frees": "released", "since": CLOCK, "needsSomeone": False})
        for held, doing in (({"what": "merge", "subject": "PEER-2"}, "merging PEER-2"), ({"what": "release"}, "releasing"),
                            ({"what": "push"}, "pushing")):
            with self.subTest(held=held):
                slot = self.slot({"delivery": "PEER-1", "doing": held}, {"delivery": "APP-1", "doing": {"what": "check", "subject": "APP-5"}})
                self.assertEqual(said(delivery_state.peer_waits(ours(), "APP-1", [], slot)),
                                 [("APP-5", f"APP-5 waits for delivery PEER-1, which is {doing}, since 14:10 UTC.")])

    def test_the_holder_names_each_waiter_and_what_it_waits_to_do(self) -> None:
        slot = self.slot({"delivery": "APP-1", "doing": {"what": "check", "subject": "APP-5"}},
                         {"delivery": "PEER-1", "doing": {"what": "push"}},
                         {"delivery": "PEER-1", "doing": {"what": "check", "subject": "PEER-2"}},
                         {"delivery": "APP-1", "doing": {"what": "push"}})
        found = delivery_state.peer_waits(ours(), "APP-1", [], slot)
        self.assertEqual(said(found, "waitedOn"), [("APP-5", "Delivery PEER-1 waits to start pushing."),
                                                   ("APP-5", "Delivery PEER-1 waits to start checking PEER-2.")])
        self.assertEqual(found["waitedOn"][1]["by"], [{"delivery": "PEER-1", "subject": "PEER-2"}])
        # This delivery's own waiter waits on itself, which is no wait on another delivery.
        self.assertEqual(found["waits"], [])
        # A lead's hold is said under the lead.
        slot["holder"]["doing"] = {"what": "sync"}
        self.assertEqual({subject for subject, _ in said(delivery_state.peer_waits(ours(), "APP-1", [], slot), "waitedOn")}, {"lead"})

    def test_every_caller_of_the_merge_slot_says_what_it_holds_it_for(self) -> None:
        import ast
        named = {"lead_sync": "sync", "abandon_base_move": "sync", "switch_base": "sync", "abandon_base_switch": "sync",
                 "lead_upgrade_writer": "upgrade", "lead_push": "push", "slot": None}
        seen, told = {}, {}
        for relative in ("skills/run-delivery/scripts/run_delivery.py", "skills/orchestrate-work/scripts/merge_queue.py"):
            tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
            for function in ast.walk(tree):
                if not isinstance(function, ast.FunctionDef):
                    continue
                for call in ast.walk(function):
                    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "merge_slot"):
                        [doing] = [keyword.value for keyword in call.keywords if keyword.arg == "doing"]
                        seen[function.name] = ast.literal_eval(doing)["what"] if isinstance(doing, ast.Dict) else None
                        for keyword in call.keywords:
                            if keyword.arg == "on_wait":
                                told[function.name] = ast.unparse(keyword.value)
        self.assertEqual(seen, named)
        # The three that park the supervisor while they wait say their own wait, fresh for as long as each may wait, and
        # once they take the slot, fresh only until a pass is overdue.
        self.assertEqual(told, {
            "lead_sync": "lambda taken: say_peer_waits(c, 0 if taken else args.wait_seconds)",
            "switch_base": "lambda taken: say_peer_waits(c, 0 if taken else args.wait_seconds)",
            "lead_upgrade_writer": "lambda taken: say_peer_waits(c, 0 if taken else float(c.binding.get('checkTimeoutSeconds', 0)))"})

    def test_a_holder_or_waiter_file_without_doing_is_using_the_main_line_and_a_free_slot_waits_on_nothing(self) -> None:
        slot = self.slot({"delivery": "PEER-1"}, {"delivery": "APP-1"})
        self.assertEqual(said(delivery_state.peer_waits(ours(), "APP-1", [], slot)), [
            ("lead", "The lead's use of the main line waits for delivery PEER-1, which is using the main line, since 14:10 UTC.")])
        holding = self.slot({"delivery": "APP-1"}, {"delivery": "PEER-1"})
        self.assertEqual(said(delivery_state.peer_waits(ours(), "APP-1", [], holding), "waitedOn"),
                         [("lead", "Delivery PEER-1 waits to start using the main line.")])
        self.assertEqual(delivery_state.peer_waits(ours(), "APP-1", [], self.slot(None, {"delivery": "APP-1"})),
                         {"waits": [], "waitedOn": []})


def marked(table: dict) -> dict:
    """The table with every template carrying its own marker, ⟦group.name[.case]⟧, as tests.test_waits marks it."""
    copied = json.loads(json.dumps(table))
    for group, value in copied.items():
        if not isinstance(value, dict) or "templates" not in value:
            continue
        for name, template in value["templates"].items():
            if isinstance(template, dict):
                template["cases"] = {case: f"⟦{group}.{name}.{case}⟧ {words}" for case, words in template["cases"].items()}
                template["otherwise"] = f"⟦{group}.{name}⟧ {template['otherwise']}"
            else:
                value["templates"][name] = f"⟦{group}.{name}⟧ {template}"
    return copied


class PeerWaitViewTests(unittest.TestCase):
    """Each peer-wait sentence comes from its own template, and the Markdown view and the built-in page print it while
    peer-waits.json is fresh, and nothing of other deliveries when it is stale or absent."""

    def setUp(self) -> None:
        import render_state
        self.render_state = render_state
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.table = marked(json.loads(WORDS.read_text(encoding="utf-8")))
        slot = {"holder": {"pid": 1, "since": CLOCK, "delivery": "PEER-1", "doing": {"what": "check", "subject": "PEER-2"}},
                "waiters": [{"pid": 2, "since": CLOCK, "delivery": "APP-1", "doing": {"what": "push"}},
                            {"pid": 3, "since": CLOCK, "delivery": "APP-1", "doing": {"what": "check", "subject": "APP-5"}}]}
        claims = delivery_state.peer_waits(ours(), "APP-1", [theirs()], FREE, words=self.table)
        held = delivery_state.peer_waits(ours(), "APP-1", [], slot, words=self.table)
        holding = delivery_state.peer_waits(ours(), "APP-1", [], {
            "holder": {"pid": 1, "since": CLOCK, "delivery": "APP-1", "doing": {"what": "sync"}},
            "waiters": [{"pid": 2, "since": CLOCK, "delivery": "PEER-1", "doing": {"what": "merge", "subject": "PEER-2"}}]},
            words=self.table)
        self.found = {name: [*claims[name], *held[name], *holding[name]] for name in ("waits", "waitedOn")}

    def write(self, stale_after: str) -> None:
        (self.folder / "peer-waits.json").write_text(json.dumps({"spec": "delivery-peer-waits/1", "at": CLOCK,
                                                                 "staleAfter": stale_after, **self.found}))

    def record(self) -> dict:
        """The waits fixture's whole record, with APP-1's work in it."""
        document = json.loads((ROOT / "tests/fixtures/waits/record.json").read_text(encoding="utf-8"))
        document["journal"] = []
        mine = ours()["state"]
        template = next(iter(document["state"]["planned"]))
        document["state"]["planned"] = [{**template, **item, "title": item["subject"]} for item in mine["planned"]]
        rows = {row["id"]: row for row in document["state"]["lanes"]}
        document["state"]["lanes"] = [{**rows["lane-1"], **row} for row in mine["lanes"]]
        document["state"]["queue"] = [{"order": 1, "subject": "APP-5", "title": "Five", "lane": "lane-2", "stage": "queued",
                                       "head": "b" * 40, "syncedHead": None, "leadInputs": [], "reportedRounds": None,
                                       "runId": None, "checks": []}]
        document["state"].update(laneOwnership=mine["laneOwnership"], extensions=mine["extensions"])
        return document

    def test_every_template_the_cases_reach_carries_its_own_marker(self) -> None:
        reached = {re.search(r"⟦([a-zA-Z]+\.[a-zA-Z]+(?:\.[a-z0-9]+)?)⟧", wait["words"]).group(1)
                   for name in ("waits", "waitedOn") for wait in self.found[name]}
        self.assertEqual(reached, {"waits.claim.true", "lanes.claim.true", "holding.claim", "waits.slot.lead", "waits.slot",
                                   "holding.slot"})
        # The holder's doing is said from its own template inside the sentence.
        self.assertTrue(any("⟦doing.slot.check⟧" in wait["words"] for wait in self.found["waits"]))
        self.assertTrue(any("⟦doing.work.push⟧" in wait["words"] for wait in self.found["waits"]))

    def test_the_markdown_view_and_the_built_in_page_print_them_while_fresh(self) -> None:
        self.write("2999-01-01T00:00:00Z")
        shown = self.render_state.with_peer_waits(self.record(), self.folder)
        markdown = self.render_state.render_markdown(shown)
        page = self.render_state.render_static_page(shown)
        for wait in [*self.found["waits"], *self.found["waitedOn"]]:
            self.assertIn(self.render_state._markdown_text(wait["words"]), markdown)
        raw = re.search(r'<script type="application/json" id="delivery-state">(.*?)</script>', page, re.S).group(1)
        embedded = json.loads(raw)
        for name in ("waits", "waitedOn"):
            self.assertEqual([wait for wait in embedded[name] if wait in self.found[name]], self.found[name])
        # Under the story, the queued piece, the lane and the lead.
        lines = markdown.splitlines()
        story = lines.index(next(line for line in lines if line.startswith("- APP-2:")))
        self.assertIn("⟦waits.claim.true⟧", lines[story + 1])
        piece = lines.index(next(line for line in lines if line.startswith("- 1\\. APP-5:")))
        self.assertIn("⟦waits.slot⟧", "\n".join(lines[piece:piece + 3]))
        lead = [line for line in lines if "⟦waits.slot.lead⟧" in line or ("⟦holding.slot⟧" in line and line.startswith("- "))]
        self.assertEqual(len(lead), 2, markdown)
        # The page's own script prints what it is given: no peer-wait words of its own.
        script = page[page.index("<script>"):]
        for words in ("waits for delivery", "waits to start", "using the main line", "this delivery's claim"):
            self.assertNotIn(words, script.replace(raw, ""))

    def test_a_stale_file_or_none_says_nothing_of_other_deliveries(self) -> None:
        document = self.record()
        self.assertEqual(self.render_state.with_peer_waits(document, self.folder), document)
        self.write("2026-11-17T14:00:00Z")
        self.assertEqual(self.render_state.with_peer_waits(document, self.folder), document)
        (self.folder / "peer-waits.json").write_text("{not json")
        self.assertEqual(self.render_state.with_peer_waits(document, self.folder), document)
        self.write("2999-01-01T00:00:00Z")
        written = json.loads((self.folder / "peer-waits.json").read_text())
        (self.folder / "peer-waits.json").write_text(json.dumps({**written, "spec": "delivery-needs-you/1"}))
        self.assertEqual(self.render_state.with_peer_waits(document, self.folder), document)

    def test_the_record_every_view_and_the_live_stream_read_carries_them_while_fresh(self) -> None:
        record = self.folder / "record"
        delivery_state.init(record, "APP-1")
        self.folder = record
        claim = self.found["waits"][0]["words"]
        # As render() and the live view read the record: with its story, and its peer waits while they are fresh.
        self.assertNotIn(claim, json.dumps(self.render_state.with_story(self.render_state.show(record), record), ensure_ascii=False))
        view = self.render_state.LiveView(record, None)
        self.assertTrue(view.refresh())
        before = view.watch_key()
        self.write("2999-01-01T00:00:00Z")
        self.assertNotEqual(view.watch_key(), before)
        self.assertTrue(view.refresh())
        self.assertIn(claim, json.dumps(view.document, ensure_ascii=False))
        # Released, the next pass rewrites the file still fresh, with no wait in it: the key moves and the wait goes.
        released = view.watch_key()
        written = json.loads((record / "peer-waits.json").read_text())
        (record / "peer-waits.json").write_text(json.dumps({**written, "waits": [], "waitedOn": [], "at": "2026-11-17T14:20:00Z"}))
        self.assertNotEqual(view.watch_key(), released)
        self.assertTrue(view.refresh())
        self.assertNotIn(claim, json.dumps(view.document, ensure_ascii=False))
        self.write("2999-01-01T00:00:00Z")
        self.assertTrue(view.refresh())
        shown = self.render_state.with_story(self.render_state.show(record), record)
        self.assertEqual([wait["words"] for wait in shown["waits"]], [wait["words"] for wait in self.found["waits"]])
        # Gone stale with nothing else written, the key moves, and the next document carries none of it.
        fresh = view.watch_key()
        with mock.patch.object(self.render_state, "fresh_peer_waits", lambda directory, clock=None: None):
            self.assertNotEqual(view.watch_key(), fresh)
            self.assertTrue(view.refresh())
        self.assertNotIn(claim, json.dumps(view.document, ensure_ascii=False))
        (record / "peer-waits.json").unlink()
        self.assertNotIn(claim, json.dumps(self.render_state.with_story(self.render_state.show(record), record), ensure_ascii=False))


class LostSignalTests(unittest.TestCase):
    """The peer-waits step imports the state tool's modules in the supervisor's process on its first pass. A stop
    landing while Python compiles one runs the handler, and CPython before 3.14 then drops what it raised: the
    supervisor honours the signal it recorded at the pass's next step."""

    def supervisor(self, state: Path) -> flow.Supervisor:
        sup = object.__new__(flow.Supervisor)
        sup.c = types.SimpleNamespace(state=state, flow_log=state, delivery="FX-1", load_delivery=lambda delivery: None)
        sup.once, sup.before_signals, sup.signalled = False, {signal.SIGTERM: flow._terminate}, None
        sup.lose = lambda: False
        return sup

    def swallowed(self, sup: flow.Supervisor) -> str:
        """The handler runs and its raise is lost, as inside compile()."""
        try:
            sup.on_signal(signal.SIGTERM, None)
        except SystemExit:
            pass
        return "reconciled"

    def test_a_signal_whose_raise_was_lost_stops_the_pass_at_its_next_step(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "state.json").write_text("{}\n")
            sup = self.supervisor(Path(tmp))
            sup.honour_signal()  # nothing recorded: nothing to honour
            later = mock.Mock(side_effect=AssertionError("a step ran after the signal"))
            with mock.patch.object(flow, "read_log", lambda *args: []), \
                    mock.patch.object(flow, "reconcile_once", lambda: self.swallowed(sup)), \
                    mock.patch.object(flow, "load_state", later), \
                    self.assertRaises(SystemExit) as stopped:
                sup.one_pass(1)
            self.assertEqual(stopped.exception.code, 128 + signal.SIGTERM)
            later.assert_not_called()
            status = json.loads((Path(tmp) / flow.SUPERVISOR_FILE).read_text())
            self.assertEqual((status["state"], status["why"], status["signal"]), ("stopped", "signal", "SIGTERM"))

    def test_a_signal_whose_raise_was_lost_before_the_wait_ends_the_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "state.json").write_text("{}\n")
            sup = self.supervisor(Path(tmp))
            sup.keep_alive = mock.Mock(side_effect=AssertionError("the wait went on after the signal"))
            self.swallowed(sup)
            began = time.monotonic()
            with self.assertRaises(SystemExit) as stopped:
                sup.wait_between_passes(30)
            self.assertEqual(stopped.exception.code, 128 + signal.SIGTERM)
            self.assertLess(time.monotonic() - began, 5)
            sup.keep_alive.assert_not_called()
            status = json.loads((Path(tmp) / flow.SUPERVISOR_FILE).read_text())
            self.assertEqual((status["state"], status["why"], status["signal"]), ("stopped", "signal", "SIGTERM"))

    def test_with_no_signal_recorded_the_wait_returns_at_its_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "state.json").write_text("{}\n")
            sup = self.supervisor(Path(tmp))
            sup.keep_alive = mock.Mock()
            began = time.monotonic()
            sup.wait_between_passes(0.5)
            self.assertGreaterEqual(time.monotonic() - began, 0.5)
            self.assertLess(time.monotonic() - began, 5)
            self.assertTrue(sup.keep_alive.called)
            self.assertFalse(sup.stop_asked())
            self.assertFalse((Path(tmp) / flow.SUPERVISOR_FILE).exists())

    def test_a_recorded_stop_request_ends_the_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "state.json").write_text("{}\n")
            sup = self.supervisor(Path(tmp))
            sup.keep_alive = mock.Mock(side_effect=AssertionError("the wait went on after the stop request"))
            flow.lead_file(sup.c, "supervisor.stop").write_text("{}\n")
            began = time.monotonic()
            sup.wait_between_passes(30)
            self.assertLess(time.monotonic() - began, 5)
            sup.keep_alive.assert_not_called()


# -- an integration step's target peers and the settle the supervisor journals, decided in-process

BEGAN = "2026-11-25T09:00:00Z"
MERGED_AT = datetime.datetime(2026, 11, 25, 10, 0, 0, tzinfo=datetime.timezone.utc).timestamp()


def at(offset: float) -> str:
    return datetime.datetime.fromtimestamp(MERGED_AT + offset, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def happened(number: int, kind: str, offset: float, subject: str = "P-2") -> dict:
    return {"id": number, "kind": kind, "at": at(offset), "subject": subject, "lane": None, "data": {}}


def target_peer(key: str, *journal: dict, busy: bool = False) -> dict:
    return {"key": key, "busy": busy, "journal": list(journal)}


class TargetSettlementTests(unittest.TestCase):
    """Decision 20's settle, from the target peers' queues and journals and the flow log's `targets` lines alone."""

    def settle(self, peers: list[dict], log: list[dict] = (), offset: float = 0, window: float = 600) -> dict:
        return flow.target_settlement(peers, list(log), BEGAN, window, MERGED_AT + offset)

    def test_a_merge_settles_once_the_window_has_passed_and_not_a_second_before(self) -> None:
        peers = [target_peer("P", happened(1, "candidate.handed", -60), happened(2, "candidate.merged", 0))]
        self.assertFalse(self.settle(peers, offset=599)["settle"])
        found = self.settle(peers, offset=600)
        self.assertTrue(found["settle"])
        self.assertEqual(found["merges"], [{"peer": "P", "subject": "P-2", "entry": 2}])
        self.assertEqual(found["settled"], {"P": 2})
        # The window is the record's: five seconds settles at five.
        self.assertFalse(self.settle(peers, offset=4, window=5)["settle"])
        self.assertTrue(self.settle(peers, offset=5, window=5)["settle"])

    def test_a_peer_that_never_merged_never_settles_however_long_it_stays_quiet(self) -> None:
        peers = [target_peer("P", happened(1, "candidate.handed", 0), happened(2, "candidate.stopped", 10))]
        found = self.settle(peers, offset=10 ** 6)
        self.assertEqual((found["settle"], found["merges"]), (False, []))

    def test_a_settled_merge_is_never_settled_again_and_a_later_merge_settles_once_its_window_passes(self) -> None:
        first = happened(1, "candidate.merged", 0)
        settled = [{"settled": {"P": 1}}]
        self.assertFalse(self.settle([target_peer("P", first)], settled, offset=10 ** 6)["settle"])
        peers = [target_peer("P", first, happened(2, "candidate.merged", 3000, "P-3"))]
        self.assertFalse(self.settle(peers, settled, offset=3599)["settle"])
        found = self.settle(peers, settled, offset=3600)
        self.assertTrue(found["settle"])
        self.assertEqual(found["merges"], [{"peer": "P", "subject": "P-3", "entry": 2}])
        self.assertEqual(found["settled"], {"P": 2})

    def test_with_two_peers_nothing_settles_until_the_second_queue_empties_and_the_window_passes_after(self) -> None:
        merged = target_peer("P", happened(1, "candidate.merged", 0))
        self.assertEqual(self.settle([merged, target_peer("Q", busy=True)], offset=5000)["busy"], ["Q"])
        self.assertFalse(self.settle([merged, target_peer("Q", busy=True)], offset=5000)["settle"])
        # A pass saw Q busy at 5000; Q has emptied since.
        seen = [{"busyAt": MERGED_AT + 5000}]
        self.assertFalse(self.settle([merged, target_peer("Q")], seen, offset=5599)["settle"])
        self.assertTrue(self.settle([merged, target_peer("Q")], seen, offset=5600)["settle"])

    def test_a_candidate_queued_and_cleared_inside_the_window_restarts_it_from_the_clear(self) -> None:
        peers = [target_peer("P", happened(1, "candidate.merged", 0), happened(2, "candidate.handed", 100, "P-3"),
                             happened(3, "candidate.stopped", 200, "P-3"))]
        self.assertFalse(self.settle(peers, offset=799)["settle"])
        self.assertTrue(self.settle(peers, offset=800)["settle"])

    def test_a_merge_from_before_the_record_began_settles_nothing(self) -> None:
        peers = [target_peer("P", happened(1, "candidate.merged", -7200))]
        self.assertEqual(self.settle(peers, offset=10 ** 6)["merges"], [])

    def test_a_closed_peer_is_read_from_its_last_kept_record_and_never_once_that_record_is_gone(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder) / "old", Path(folder) / "new"
            for record in (old, new):
                record.mkdir()
                (record / "state.json").write_text("{}")
            listed = {"key": "P", "state": str(old), "status": "none"}
            # First listed: kept.
            peers, rows = flow.kept_target_peers([listed], [])
            self.assertEqual((peers, rows), ([listed], [{"peer": "P", "state": str(old)}]))
            # Kept already, and listed at the same record: nothing more to keep.
            self.assertEqual(flow.kept_target_peers([listed], rows)[1], [])
            # Its record moves: kept again, and once it leaves the registry it is read from the new one.
            moved = {**listed, "state": str(new)}
            rows += flow.kept_target_peers([moved], rows)[1]
            self.assertEqual(rows[-1], {"peer": "P", "state": str(new)})
            self.assertEqual(flow.kept_target_peers([], rows), ([{"key": "P", "state": str(new)}], []))
            # A closed peer whose record is gone is not read.
            (new / "state.json").unlink()
            self.assertEqual(flow.kept_target_peers([], rows), ([], []))

    def test_the_window_is_the_records_and_six_hundred_seconds_without_one(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertEqual(flow.target_quiet_seconds(state), 600)
            for bad in ("{not json", json.dumps({"seconds": -1}), json.dumps({"seconds": "5"}), json.dumps({"seconds": True})):
                (state / flow.TARGET_QUIET_FILE).write_text(bad)
                self.assertEqual(flow.target_quiet_seconds(state), 600, bad)
            flow.write_target_quiet(state, 5)
            self.assertEqual(flow.target_quiet_seconds(state), 5)
            flow.write_target_quiet(state, 0)  # no window at all: settle at the first quiet pass
            self.assertEqual(flow.target_quiet_seconds(state), 0)


class TargetPeerListingTests(unittest.TestCase):
    """Decision 18: a target peer is a readable delivery whose base is this one's integration target, whatever its
    supervisor's status, and the two modes never list each other's peers."""

    def listed(self, *, target: str | None) -> tuple[list, list]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            registry, state = root / "deliveries", root / "record"
            registry.mkdir()
            state.mkdir()
            meta = {"integration": {"base": "feature/FX-1", "target": target, "remote": "origin"}} if target else {}
            (state / "state.json").write_text(json.dumps({"meta": meta}))
            entries = {"FX-1": ("feature/FX-1", None), "FX-8": ("feature/FX-1", None), "FX-9": ("main", None),
                       "FX-7": ("main", 2 ** 22 + 7), "FX-6": ("feature/FX-6", None)}
            for key, (base, pid) in entries.items():
                (registry / f"{key}.json").write_text(json.dumps(
                    {"key": key, "base": base, "lead": str(root / key), "state": str(root / f"record-{key}"), "pid": pid}))
            (registry / "FX-5.json").write_text("{not json")
            c = types.SimpleNamespace(root=root, delivery="FX-1", base_branch="feature/FX-1", state=state)
            with mock.patch.object(flow, "registry_folder", lambda _: registry), \
                    mock.patch.object(flow, "pid_runs", lambda pid: False):
                same = [(p.get("key") or p.get("file"), p["status"]) for p in flow.peer_deliveries(c)]
                on_target = [(p["key"], p["status"]) for p in flow.peer_deliveries(c, target=True)]
                return same, on_target

    def test_a_target_peer_is_listed_by_its_base_and_status_and_never_as_a_same_base_peer(self) -> None:
        same, on_target = self.listed(target="main")
        self.assertEqual(same, [("FX-5.json", "unreadable"), ("FX-8", "none")])
        self.assertEqual(on_target, [("FX-7", "stale"), ("FX-9", "none")])

    def test_the_status_line_names_the_target_peers_whether_the_supervisor_runs_or_is_down(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / "state.json").write_text("{}")
            c = types.SimpleNamespace(state=state)
            words = "; merging into the target main: FX-9 checking FX-92, queued FX-93"
            quiet = {name: (lambda *_: "") for name in ("live_fallback", "on_fallback", "break_hold", "listener_words",
                                                        "waits_on")}
            for held in (True, False):
                with self.subTest(running=held), contextlib.ExitStack() as stack:
                    for name, value in {**quiet, "target_peer_words": lambda _: words,
                                        "read_lock": lambda _: (held, {"pid": 42, "address": "http://127.0.0.1:1"}),
                                        "supervisor_lock_path": lambda _: state / "lock",
                                        "closed_status": lambda _: None, "view_serving": lambda _: None,
                                        "supervisor_down_words": lambda _: "not started"}.items():
                        stack.enter_context(mock.patch.object(flow, name, value))
                    self.assertTrue(flow.supervisor_line(c).endswith(words), flow.supervisor_line(c))

    def test_doctor_lists_the_target_peers_beside_the_same_base_ones_or_alone(self) -> None:
        c = types.SimpleNamespace(base_branch="feature/FX-1")
        doctor = types.SimpleNamespace(delivery=c)
        target = ["integration target main: FX-9 (no supervisor; led from /x): checking nothing; queued nothing"]
        same = [{"key": "FX-8", "file": "FX-8.json", "status": "none"}]
        for found, first in ((same, "FX-8 said"), ([], "no other delivery is registered on feature/FX-1")):
            with self.subTest(same_base=bool(found)), mock.patch.object(flow, "peer_deliveries", lambda _: found), \
                    mock.patch.object(flow, "peer_line", lambda peer: f"{peer['key']} said"), \
                    mock.patch.object(flow, "target_peer_lines", lambda _: target):
                self.assertEqual(flow.Doctor.peers(doctor), ("ok", f"{first} | {target[0]}"))

    def test_a_delivery_with_no_integration_target_has_no_target_peers(self) -> None:
        same, on_target = self.listed(target=None)
        self.assertEqual(same, [("FX-5.json", "unreadable"), ("FX-8", "none")])
        self.assertEqual(on_target, [])


class Discussion:
    """A GitHub issue as observed at the gh boundary. Comments can arrive later than an accepted POST."""

    def __init__(self):
        self.select(73)
        self.args, self.posts, self.visible, self.delayed = [], [], [], []
        self.login, self.failure, self.page = "shared", None, None
        self.switch_login = None

    def select(self, issue):
        self.issue = issue
        self.endpoint = f"repos/example/app/issues/{issue}"
        self.link = f"https://github.com/example/app/issues/{issue}"

    def add(self, body, login="shared", *, delay=False, issue=None):
        issue = self.issue if issue is None else issue
        number = len(self.visible) + len(self.delayed) + 1
        comment = dict(id=number, user=dict(login=login), body=body, created_at="2026-12-02T10:12:34Z",
                       issue_url=f"https://api.github.com/repos/example/app/issues/{issue}",
                       html_url=f"https://github.com/example/app/issues/{issue}#issuecomment-{number}")
        (self.delayed if delay else self.visible).append(comment)
        return comment

    def reveal(self):
        self.visible.extend(self.delayed)
        self.delayed.clear()

    def gh(self, argv, **kwargs):
        self.args.append(argv)
        assert argv[:5] == ["gh", "api", "--hostname", "github.com", "--method"], argv
        method, endpoint = argv[5:7]
        if method == "POST":
            assert endpoint == self.endpoint + "/comments" and argv[7:] == ["--input", "-"], argv
            raw = kwargs["input"]
            self.posts.append(raw)
            if self.failure == "before":
                raise subprocess.TimeoutExpired(argv, 1)
            row = self.add(json.loads(raw)["body"], self.login, delay=self.failure in ("delay", "invisible"))
            if self.failure in ("after", "delay"):
                raise subprocess.TimeoutExpired(argv, 1)
        else:
            assert method == "GET" and len(argv) == 7, argv
            comments = [row for row in self.visible if row["issue_url"].endswith(f"/{self.issue}")]
            if endpoint == "user":
                row = {"login": self.login}
            elif endpoint == self.endpoint:
                row = dict(html_url=self.link, number=self.issue, comments=len(comments), updated_at="2026-12-02T10:12:34Z")
                if self.switch_login:
                    self.login = self.switch_login
            else:
                assert endpoint.startswith(self.endpoint + "/comments?per_page=100&page="), argv
                page = int(endpoint.split("=")[-1])
                if self.page == "rate":
                    return subprocess.CompletedProcess(argv, 1, b"", b"HTTP 429 private diagnostic")
                row = [] if self.page == page else comments[(page - 1) * 100:page * 100]
        return subprocess.CompletedProcess(argv, 0, json.dumps(row).encode(), b"")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LeadCoordinationTests(unittest.TestCase):
    forward = ["--repository", "example/app", "--issue", "73", "--lead", "blue=shared", "--peer", "red=shared"]
    reverse = [*forward[:4], "--lead", "red=shared", "--peer", "blue=shared"]
    request = ["send", "REQUEST", "op-1", "--path", "src/model.py", "--timing", "before integration"]
    ack = ["send", "ACK", "op-1", "--timing", "after the checks"]
    landed = ["send", "LANDED", "op-1", "--commit", "a" * 40, "--path", "src/model.py"]

    def setUp(self):
        import lead_coordination
        self.command = lead_coordination
        # Synthetic transport failures must never throttle the machine’s real account.
        self.enterContext(mock.patch.object(lead_coordination, "forge_budget", None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "checkout"
        (self.repo / ".agents").mkdir(parents=True)
        self.binding = self.repo / ".agents/delivery-views.json"
        self.binding.write_text(json.dumps({"forges": [{"name": "GitHub", "repository": "example/app"}]}))
        self.forge = Discussion()
        self.enterContext(mock.patch.object(self.command.os, "environ", {"GH_TOKEN": "controlled-fixture"}))
        self.api = mock.patch.object(self.command.subprocess, "run", self.forge.gh)
        self.api.start()
        self.addCleanup(self.api.stop)

    def client(self, home, *what, direction=None):
        route = direction or (self.reverse if home == "red" else self.forward)
        return self.command.run([*route, *what], self.repo, self.root / home)

    def grant(self, home, template=None):
        identity = self.client(home, "identify")
        path = Path(identity["file"])
        path.write_text(json.dumps(template or identity["template"]))
        path.chmod(0o600)
        return path

    def test_budget_denials_do_not_call_the_forge_or_leave_a_phantom_post(self):
        path = self.grant("blue")
        budget = mock.Mock()
        calls = []
        def admit(cls, deadline):
            self.assertEqual(cls, "review")
            self.assertGreater(deadline, time.time())
            self.assertLessEqual(deadline, time.time() + 31)
            self.assertEqual(len(calls), len(self.forge.args))
            calls.append(cls)
            return types.SimpleNamespace(admitted=not json.loads(path.read_text())["pending"])
        budget.acquire.side_effect = admit
        service = mock.Mock()
        service.github_account.return_value = ("github.com", "controlled-fixture")
        service.Budget.return_value = budget
        os.environ["GH_HOST"] = "elsewhere.example"
        with mock.patch.object(self.command, "forge_budget", service):
            result = self.client("blue", *self.request)
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(json.loads(path.read_text())["pending"], {})
            self.assertGreater(len(self.forge.args), 0)
            self.assertEqual(len(self.forge.args) + 1, len(calls))
            self.assertEqual(self.forge.posts, [])
            self.assertEqual(budget.report.call_count, len(self.forge.args))
            for args, kwargs in service.github_account.call_args_list:
                self.assertEqual(args[0]["GH_HOST"], "github.com")
            for args, kwargs in service.Budget.call_args_list:
                self.assertEqual(args, ("github.com", "controlled-fixture"))
            budget.acquire.side_effect = None
            budget.acquire.return_value = types.SimpleNamespace(admitted=True)
            self.forge.failure = "delay"
            self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
            self.assertEqual(len(self.forge.posts), 1)
            pending = json.loads(path.read_text())["pending"]
            self.assertEqual(set(pending), {"REQUEST op-1"})
            self.assertRegex(pending["REQUEST op-1"], r"^[0-9a-f]{64}$")
            second = ["send", "REQUEST", "op-2", "--timing", "before release"]
            # Deny only the second POST, after its reservation has reached disk.
            budget.acquire.side_effect = lambda *args: types.SimpleNamespace(
                admitted="REQUEST op-2" not in json.loads(path.read_text())["pending"])
            self.assertEqual(self.client("blue", *second)["status"], "uncertain")
            self.assertEqual(json.loads(path.read_text())["pending"], pending)
            budget.acquire.side_effect = None
            self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
            self.assertEqual(len(self.forge.posts), 1)
            self.assertEqual(json.loads(path.read_text())["pending"], pending)
            self.assertEqual(budget.report.call_count, len(self.forge.args))
            self.forge.reveal()
            self.forge.page = "rate"
            self.assertEqual(self.client("blue", "read")["status"], "uncertain")
            budget.report.assert_called_with(limited=True)
            before = len(self.forge.args)
            budget.acquire.return_value = types.SimpleNamespace(admitted=False)
            self.assertEqual(self.client("blue", "read")["status"], "uncertain")
            self.assertEqual(len(self.forge.args), before)
            self.assertIn("REQUEST op-1", json.loads(path.read_text())["pending"])
            self.forge.page = None
            budget.acquire.return_value = types.SimpleNamespace(admitted=True)
            self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
            self.assertEqual(len(self.forge.posts), 1)
            self.assertEqual(json.loads(path.read_text())["pending"], {})
            self.forge.failure = "after"
            self.assertEqual(self.client("blue", *second)["status"], "confirmed")
            self.assertEqual(json.loads(path.read_text())["pending"], {})
            self.assertEqual(len(self.forge.posts), 2)
            self.assertEqual(budget.acquire.call_count, len(self.forge.args) + 3)
            self.assertEqual(budget.report.call_count, len(self.forge.args))

    def test_each_admitted_call_reports_the_actual_github_outcome_to_the_same_budget(self):
        service = mock.Mock()
        service.github_account.return_value = ("github.com", "fixture")
        budget = service.Budget.return_value
        budget.acquire.return_value = types.SimpleNamespace(admitted=True)
        env = {"GITHUB_TOKEN": "fixture", "GH_HOST": "elsewhere.example"}
        with mock.patch.object(self.command, "forge_budget", service), mock.patch.object(
                self.command, "time", time=mock.Mock(return_value=100)), mock.patch.object(
                self.command.subprocess, "run") as run:
            for code, error, report in (
                (0, b"", mock.call(status=200)),
                (1, b"HTTP 429", mock.call(limited=True)),
                (1, b"HTTP 403: API RATE LIMIT EXCEEDED", mock.call(limited=True)),
                (1, b"secondary rate limit", mock.call(limited=True)),
                (1, b"HTTP 403: access denied", mock.call(limited=False)),
            ):
                with self.subTest(error=error):
                    service.reset_mock()
                    run.reset_mock()
                    run.return_value = subprocess.CompletedProcess(["gh"], code, b"{}", error)
                    result = self.command.call_github(["gh"], None, env)
                    self.assertIs(result, run.return_value)
                    service.github_account.assert_called_once_with(dict(env, GH_HOST="github.com"))
                    service.Budget.assert_called_once_with("github.com", "fixture", environ=env)
                    budget.acquire.assert_called_once_with("review", 130)
                    run.assert_called_once_with(["gh"], input=None, capture_output=True, timeout=30, env=env)
                    self.assertEqual(budget.report.call_args_list, [report])
            for error in (OSError(), subprocess.TimeoutExpired("gh", 30)):
                service.reset_mock()
                run.side_effect = error
                with self.assertRaises(type(error)):
                    self.command.call_github(["gh"], None, env)
                budget.report.assert_called_once_with()

    def test_one_human_reply_covers_only_the_requests_it_names(self):
        self.forge.add("REQUEST blue → red · op-1")
        self.forge.add("REQUEST blue → red · op-2")
        self.forge.add("REQUEST blue → red · op-3")
        self.forge.add("REQUEST blue → red · op-4")
        self.forge.add("REQUEST red → blue · op-1")
        reply = self.forge.add("ACK red → blue · op-1, op-2, later, op-4\r\n\r\nDetails below. op-3 is next.")
        self.forge.add("REQUEST blue → red · later")
        for side in ("blue", "red"):
            view = self.client(side, "read")
            self.assertEqual(view["commentCount"], 7)
            self.assertEqual(len(view["messages"]), 7)
            self.assertEqual(view["messages"][5]["body"], reply["body"])
            self.assertEqual(view["messages"][5]["request"], "op-1, op-2, later, op-4")
            self.assertEqual({(r["sender"], r["request"]): (r["timing"], r["reply"]) for r in view["requests"]}, {
                ("blue", "op-1"): ("acknowledged", reply["html_url"]),
                ("blue", "op-2"): ("acknowledged", reply["html_url"]),
                ("blue", "op-3"): ("unanswered", None),
                ("blue", "op-4"): ("acknowledged", reply["html_url"]),
                ("blue", "later"): ("unanswered", None),
                ("red", "op-1"): ("unanswered", None),
            })
        self.grant("red")
        for request in ("op-1", "op-2", "op-4"):
            self.assertEqual(self.client("red", "send", "ACK", request, "--timing", "now")["status"], "uncertain")
        self.assertEqual(self.forge.posts, [])
        conflict = self.forge.add("CONFLICT red → blue · op-2, op-3")
        view = self.client("blue", "read")
        states = {r["request"]: (r["timing"], r["reply"]) for r in view["requests"] if r["sender"] == "blue"}
        self.assertEqual(states["op-1"], ("acknowledged", reply["html_url"]))
        self.assertEqual(states["op-2"], ("uncertain", None))
        self.assertEqual(states["op-3"], ("conflict", conflict["html_url"]))

    def test_malformed_groups_never_route_and_cannot_reconcile_a_lost_send(self):
        self.forge.add("REQUEST blue → red · op-1")
        self.forge.add("REQUEST blue → red · op-2")
        self.forge.add("ACK red → blue · op-1, op-2", login="unrelated")
        for header in ("ACK red → blue · op-1, op-1", "CONFLICT red → blue · op-1, op-2, op-2",
                       "ACK red → blue · op-1, op-2 extra", "ACK red → blue · op-1, ",
                       "REQUEST blue → red · op-3, op-4", "LANDED red → blue · op-1, op-2"):
            self.forge.add(header + "\nCommit: " + "a" * 40)
        view = self.client("blue", "read")
        self.assertEqual(len(view["messages"]), 2)
        self.assertEqual([r["timing"] for r in view["requests"]], ["unanswered", "unanswered"])
        self.assertEqual([r["landing"] for r in view["requests"]], ["unreported", "unreported"])
        path = self.grant("red")
        self.forge.failure = "delay"
        self.assertEqual(self.client("red", *self.ack)["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 1)
        self.forge.add("ACK red → blue · op-1, op-2\n\nTiming: after the checks")
        self.assertEqual(self.client("red", *self.ack)["status"], "uncertain")
        self.assertIn("ACK op-1", json.loads(path.read_bytes())["pending"])
        self.assertEqual(len(self.forge.posts), 1)

    def test_only_an_authorized_reverse_reply_on_the_selected_issue_changes_the_inbox(self):
        from tests.test_delivery_views_hosted_projection import FORGE, public, source
        doc, runs = source()
        doc["state"]["meta"]["headline"] = "private-delivery-marker"
        state = self.repo / ".orchestration/state"
        state.mkdir(parents=True)
        (state / "state.json").write_text(json.dumps(doc["state"]))
        (state / "journal.jsonl").write_text(json.dumps(doc["journal"][0]) + "\n")
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.assertEqual(self.client("red", "read")["requests"], [])
        self.assertFalse((self.root / "red").exists())
        self.assertEqual(self.forge.posts, [])
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.grant("blue")
        self.grant("red")
        sent = self.client("blue", *self.request, "--note", "coordination-marker")
        self.assertEqual(sent["permalink"], self.forge.link + "#issuecomment-1")
        expected = "REQUEST blue → red · op-1\n\nPath: src/model.py\nTiming: before integration\nNote: coordination-marker"
        self.assertEqual(json.loads(self.forge.posts[0]), {"body": expected})
        self.assertNotIn(b"private-delivery-marker", self.forge.posts[0])
        self.assertEqual(self.client("red", "read")["messages"][0]["body"], expected)
        self.assertEqual(self.client("blue", "send", "REQUEST", "op-2", "--timing", "later")["status"], "confirmed")
        reply = "ACK red → blue · op-1\n\n$(touch SHOULD_NOT_RUN)"
        self.forge.add(reply, issue=74)
        self.forge.add(reply, login="visitor")
        self.forge.add("ACK blue → red · op-1")
        self.forge.add("ACK green → blue · op-1")
        self.forge.add("Text\n" + reply)
        self.assertEqual(self.client("blue", "read")["requests"][0]["timing"], "unanswered")
        self.assertEqual(self.client("blue", *self.ack)["status"], "held")
        receipt = self.client("red", *self.ack)
        self.assertEqual(receipt["status"], "confirmed")
        inbox = self.client("blue", "read")
        self.assertEqual([r["timing"] for r in inbox["requests"]], ["acknowledged", "unanswered"])
        self.assertEqual(inbox["requests"][0]["reply"], self.forge.link + "#issuecomment-8")
        self.assertEqual(inbox["messages"][-1]["author"], "shared")
        self.assertEqual(inbox["messages"][-1]["sender"], "red")
        self.assertEqual(self.client("red", *self.landed)["status"], "confirmed")
        observed = self.client("blue", "read")["requests"][0]
        self.assertEqual((observed["timing"], observed["landings"][0]["commit"]), ("acknowledged", "a" * 40))
        self.assertEqual(len(self.forge.posts), 4)
        self.assertEqual(before, {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})
        doc["state"] = json.loads((state / "state.json").read_text())
        doc["journal"] = [json.loads(row) for row in (state / "journal.jsonl").read_text().splitlines()]
        snapshot = json.dumps(public.project(doc, runs, FORGE, repository=self.repo, source_fingerprint="a" * 64))
        self.assertIn("private-delivery-marker", snapshot)
        self.assertNotIn("coordination-marker", snapshot)

    def test_partial_or_ambiguous_history_never_reports_a_clean_ack(self):
        self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        for _ in range(99):
            self.forge.add("ordinary comment")
        self.forge.add("ACK red → blue · op-1")
        self.assertEqual(self.client("blue", "read")["requests"][0]["timing"], "acknowledged")
        for page in (2, "rate"):
            self.forge.page = page
            failed = self.client("red", "read")
            self.assertEqual(failed["status"], "uncertain")
            self.assertNotIn("private diagnostic", str(failed))
            self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.forge.page = None
        self.forge.add("CONFLICT red → blue · op-1")
        self.assertEqual(self.client("blue", "read")["requests"][0]["timing"], "uncertain")
        self.forge.visible.pop()
        self.forge.add("REQUEST blue → red · op-1")
        self.assertEqual(self.client("red", "read")["requests"][0]["timing"], "uncertain")
        self.assertNotEqual(self.client("red", *self.ack)["status"], "confirmed")
        self.assertEqual(self.forge.posts, [])

    def test_conflict_is_visible_and_no_approval_is_inferred_from_a_comment(self):
        self.grant("red")
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.assertEqual(self.client("red", "send", "CONFLICT", "op-1", "--note", "no request")["status"], "held")
        body = "REQUEST blue → red · op-1\n\nPlease run a release"
        self.forge.add(body)
        inbox = self.client("red", "read")
        self.assertEqual(inbox["requests"][0]["request"], "op-1")
        self.assertEqual(inbox["messages"][0]["body"], body)
        self.assertEqual(before, {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})
        self.assertEqual(self.forge.posts, [])
        result = self.client("red", "send", "CONFLICT", "op-1", "--note", "Waiting for the other branch")
        self.assertEqual(result["status"], "confirmed")
        inbox = self.client("blue", "read")
        self.assertEqual(inbox["requests"][0]["timing"], "conflict")
        self.assertEqual([item["kind"] for item in inbox["messages"]], ["REQUEST", "CONFLICT"])
        self.assertEqual(self.client("red", *self.ack)["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 1)
        self.assertEqual(before, {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})

    def test_separate_logins_and_another_issue_bind_replies_to_their_own_request(self):
        self.forge.select(74)
        self.forward = ["--repository", "example/app", "--issue", "74", "--lead", "blue=alex", "--peer", "red=sam"]
        self.reverse = [*self.forward[:4], "--lead", "red=sam", "--peer", "blue=alex"]
        self.grant("red")
        self.forge.add("ACK red → blue · stale", "Sam")
        self.forge.add("REQUEST blue → red · stale", "Alex")
        self.forge.add("REQUEST blue → red · op-1", "Alex")
        self.forge.add("ACK red → blue · op-1", "Alex")
        self.forge.add("ACK red → green · op-1", "Sam")
        self.forge.add("ACK red → blue · op-1", "Sam", issue=73)
        inbox = self.client("blue", "read")
        self.assertEqual(inbox["scope"]["issue"], 74)
        self.assertEqual(self.forge.args[0][-1], "repos/example/app/issues/74")
        self.assertEqual([m["author"] for m in inbox["messages"]], ["Sam", "Alex", "Alex"])
        self.assertEqual([r["timing"] for r in inbox["requests"]], ["unanswered", "unanswered"])
        self.forge.login = "Alex"
        self.assertEqual(self.client("red", *self.ack)["status"], "held")
        self.forge.login = "Sam"
        changed = [*self.reverse[:-1], "blue=visitor"]
        self.assertEqual(self.client("red", *self.ack, direction=changed)["status"], "held")
        self.assertEqual(self.forge.posts, [])
        receipt = self.client("red", *self.ack)
        self.assertEqual(receipt["permalink"], "https://github.com/example/app/issues/74#issuecomment-7")
        expected = "ACK red → blue · op-1\n\nTiming: after the checks"
        self.assertEqual(json.loads(self.forge.posts[0]), {"body": expected})
        message = self.client("blue", "read")["messages"][-1]
        self.assertEqual((message["author"], message["sender"], message["permalink"], message["body"]),
                         ("Sam", "red", receipt["permalink"], expected))

    def test_mixed_pages_or_issue_metadata_hold_an_apparent_ack_and_prevent_writes(self):
        self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        self.forge.add("ACK red → blue · op-1")
        self.forge.add("another comment")
        original = self.command.api
        for defect in ("url", "number", "pull", "changed", "issue", "duplicate", "short"):
            reads = []

            def inconsistent(endpoint, body=None, **kwargs):
                reply = original(endpoint, body, **kwargs)
                if endpoint == self.forge.endpoint:
                    reads.append(endpoint)
                    if defect == "url":
                        reply["html_url"] = "https://github.com/another/app/issues/73"
                    if defect == "number":
                        reply["number"] = 74
                    if defect == "pull":
                        reply["pull_request"] = {}
                    if defect == "changed" and len(reads) % 2 == 0:
                        reply["updated_at"] = "2026-12-02T10:12:35Z"
                elif isinstance(reply, list):
                    if defect == "issue":
                        reply[1]["issue_url"] = "https://api.github.com/repos/example/app/issues/74"
                    if defect == "duplicate":
                        reply[-1] = reply[0]
                    if defect == "short":
                        reply.pop()
                return reply

            with self.subTest(defect=defect), mock.patch.object(self.command, "api", inconsistent):
                self.assertEqual(self.client("red", "read")["status"], "uncertain")
                self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
                self.assertEqual(self.forge.posts, [])
            recovered = self.client("red", "read")
            self.assertEqual(recovered["requests"][0]["timing"], "acknowledged")
            self.assertEqual((recovered["commentCount"], len(recovered["messages"])), (3, 2))

    def test_an_invalid_comment_count_never_proves_an_empty_thread(self):
        grant = self.grant("blue")
        original = self.command.api
        for count in (-1, False, "0", 0.0, None):
            def invalid(endpoint, body=None, **kwargs):
                row = original(endpoint, body, **kwargs)
                if endpoint == self.forge.endpoint:
                    row["comments"] = count
                return row

            with self.subTest(count=count), mock.patch.object(self.command, "api", invalid):
                self.assertEqual(self.client("blue", "read")["status"], "uncertain")
                self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
                self.assertEqual(self.forge.posts, [])
                self.assertEqual(json.loads(grant.read_text())["pending"], {})
        self.assertEqual(self.client("blue", "read")["commentCount"], 0)

    def test_conflicting_forge_or_custom_adapter_never_reaches_the_network(self):
        self.grant("blue")
        for forge in ({"repository": "another/app"}, {"adapter": "other"}, {"argv": ["custom-forge"]}):
            (self.repo / ".agents/run-delivery.json").write_text(json.dumps(
                {"schemaVersion": "delivery-flow/1", "forge": forge}))
            self.assertEqual(self.client("blue", *self.request)["status"], "held")
            self.assertEqual(self.client("blue", "read")["status"], "held")
        self.assertEqual(self.forge.args, [])

    def test_a_nonempty_current_or_legacy_file_requires_the_delivery_schema_before_any_call(self):
        self.grant("blue")
        for name in ("flow.json", "run-delivery.json"):
            settings = self.repo / ".agents" / name
            for version in ({}, {"schemaVersion": "other"}):
                with self.subTest(name=name, version=version):
                    settings.write_text(json.dumps({**version, "forge": {"adapter": "github"}}))
                    self.assertEqual(self.client("blue", "read")["status"], "held")
                    self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.args, [])
        settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1", "forge": {"adapter": "github"}}))
        self.assertEqual(self.client("blue", "read")["status"], "complete")

    def github_templates(self, pull, commit):
        first = dict(name="GitHub", repository="example/app")
        if pull:
            first["pullUrl"] = pull + "/{repository}/pull/{number}"
        if commit:
            first["commitUrl"] = commit + "/{repository}/commit/{sha}"
        self.binding.write_text(json.dumps({"forges": [first]}))

    def test_enterprise_or_conflicting_templates_never_reuse_a_public_reader_or_writer(self):
        public, other = "https://github.com", "https://enterprise.example:8443"
        self.github_templates(public, public)
        path = self.grant("blue")
        original = path.read_bytes()
        for pull, commit in ((other, other), (other, None), (None, other), (other, public), (public, other),
                             (other, "https://different.example"), ("http://github.com", public),
                             ("https://user@github.com", public), ("https://{repository}.example", public)):
            with self.subTest(pull=pull, commit=commit):
                self.github_templates(pull, commit)
                for option in ([], ["--origin", public], ["--origin", other]):
                    self.assertEqual(self.client("blue", *option, "read")["status"], "held")
                    self.assertEqual(self.client("blue", *option, *self.request)["status"], "held")
        self.assertEqual(self.forge.args, [])
        self.assertEqual(path.read_bytes(), original)
        self.github_templates(public, "https://GITHUB.com:443")
        self.assertEqual(self.client("blue", "--origin", "https://GitHub.COM:443", "read")["status"], "complete")
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)

    def github_command(self, origin):
        import hashlib

        home = self.root / "blue"
        trust = home / ".config/run-delivery/lead-coordination.json"
        trust.parent.mkdir(parents=True, mode=0o700)
        command = self.root / "enterprise"
        command.write_text("#!/bin/sh\nexit 75\n")
        command.chmod(0o700)
        record = dict(adapter="github", repository="example/app", tokenEnv="", origin=origin,
                      coordinationArgv=[str(command)], sha256=hashlib.sha256(command.read_bytes()).hexdigest())
        trust.write_text(json.dumps(record))
        trust.chmod(0o600)
        return trust, command, record

    def test_invalid_selection_or_private_origin_never_reuses_a_public_writer(self):
        public = "https://github.com"
        self.github_templates(public, public)
        path = self.grant("blue")
        original = path.read_bytes()

        def check_held(selected):
            with self.subTest(selected=selected), mock.patch.object(self.command.subprocess, "run") as run:
                self.assertEqual(self.client("blue", "--origin", selected, "read")["status"], "held")
                self.assertEqual(self.client("blue", "--origin", selected, *self.request)["status"], "held")
                run.assert_not_called()
                self.assertEqual(self.forge.args, [])
                self.assertEqual(path.read_bytes(), original)

        check_held(public + "/path")
        check_held(public + ":0")
        trust, _, _ = self.github_command(public + "/path")
        check_held(public)
        trust.unlink()
        self.assertEqual(self.client("blue", "--origin", public, "read")["status"], "complete")
        self.assertEqual(self.client("blue", "--origin", public, *self.request)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)

    def test_a_named_github_enterprise_command_never_redirects_to_github_com(self):
        origin = "https://forge.example"
        trust, command, record = self.github_command(origin)
        self.assertIn("--origin", self.client("blue", "read")["reason"])
        self.assertEqual(self.forge.args, [])
        self.assertEqual(self.client("blue", "--origin", "https://github.com", "read")["status"], "complete")
        self.assertEqual(len(self.forge.args), 2)
        for target, literal in ((origin, origin), ("https://github.com", "https://github.com"),
                                (origin, "https://FORGE.example:443"),
                                ("https://github.com", "https://GitHub.com:443")):
            self.github_templates(target, target)
            trust.write_text(json.dumps({**record, "origin": literal}))
            with self.subTest(target=target, literal=literal), mock.patch.object(self.command.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 75, b"", b"")
                self.assertEqual(self.client("blue", "read")["status"], "held")
                self.assertEqual(self.client("blue", "--origin", target, "read")["status"], "uncertain")
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0], [str(command), "coordination", "history"])
                self.assertEqual(json.loads(run.call_args.kwargs["input"])["origin"], literal)
        with mock.patch.object(self.command.subprocess, "run") as run:
            for template in ("https://{repository}.example", "https://forge.example:8443"):
                self.github_templates(template, template)
                grant = template if "{" in template else origin
                trust.write_text(json.dumps({**record, "origin": grant}))
                self.assertEqual(self.client("blue", "--origin", template, "read")["status"], "held")
            run.assert_not_called()
        self.github_templates(origin, origin)
        self.assertEqual(self.client("blue", "--origin", "https://github.com", "read")["status"], "held")
        self.assertEqual(len(self.forge.args), 2)

    def test_a_configured_github_credential_cannot_be_shadowed_or_replaced_by_another(self):
        snapshot = self.repo / ".agents/orchestration.json"
        self.grant("blue")
        for options in (["--token-env", "GITHUB_TOKEN"], ["--token-env"], ["--token-env", ""], ["--token-env="],
                        ["--token-env", "GH_TOKEN", "--token-env=GITHUB_TOKEN"],
                        ["--token-env=GH_TOKEN", "--token-env=GH_TOKEN"], ["--token-env=GITHUB_TOKEN"]):
            with self.subTest(options=options):
                snapshot.write_text(json.dumps({"state": {"forgeSnapshot": {"argv": ["unused", *options]}}}))
                self.assertEqual(self.client("blue", "read")["status"], "held")
                self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.args, [])
        with mock.patch.object(self.command.os, "environ", {}):
            self.assertEqual(self.client("blue", "read")["status"], "complete")
        os.environ["GITHUB_TOKEN"] = "selected-fixture"
        with mock.patch.object(self.command.subprocess, "run", wraps=self.forge.gh) as run:
            self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
            self.assertGreater(run.call_count, 2)
            for call in run.call_args_list:
                self.assertEqual(call.kwargs["env"], {"GITHUB_TOKEN": "selected-fixture"})

    def test_a_target_change_during_budget_admission_releases_only_the_unattempted_reservation(self):
        path = self.grant("blue")
        previous = {"REQUEST earlier": "a" * 64}
        path.write_text(json.dumps({**json.loads(path.read_bytes()), "pending": previous}))
        original = self.binding.read_bytes()
        service, budget = mock.Mock(), mock.Mock()
        service.github_account.return_value = ("github.com", "fixture")
        service.Budget.return_value = budget

        before = path.read_bytes()
        switch_on_read = True

        def admit(kind, deadline):
            if switch_on_read or "REQUEST op-1" in json.loads(path.read_bytes())["pending"]:
                self.github_templates("https://enterprise.example", "https://enterprise.example")
            return types.SimpleNamespace(admitted=True)

        budget.acquire.side_effect = admit
        with mock.patch.object(self.command, "forge_budget", service):
            self.assertEqual(self.client("blue", "read")["status"], "uncertain")
            self.assertEqual(self.forge.args, [])
            self.assertEqual(path.read_bytes(), before)
            budget.report.assert_called_once_with()
            switch_on_read = False
            self.binding.write_bytes(original)
            self.assertEqual(self.client("blue", "read")["status"], "complete")
            self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(self.forge.posts, [])
        self.assertEqual(json.loads(path.read_bytes())["pending"], previous)
        self.assertEqual(budget.acquire.call_count, len(self.forge.args) + 2)
        self.assertEqual(budget.acquire.call_count, budget.report.call_count)
        budget.report.assert_called_with()
        self.binding.write_bytes(original)
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)

    def test_a_reconfigured_github_target_holds_before_the_write(self):
        path = self.grant("blue")
        original, accounts = self.command.api, []

        def change(endpoint, body=None, **kwargs):
            result = original(endpoint, body, **kwargs)
            if endpoint == "user":
                accounts.append(result)
                if len(accounts) == 2:
                    self.binding.write_text(json.dumps({"forges": [{"name": "other", "repository": "example/app"}]}))
            return result

        with mock.patch.object(self.command, "api", change):
            self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(len(accounts), 2)
        self.assertEqual(self.forge.posts, [])
        self.assertEqual(json.loads(path.read_bytes())["pending"], {})

    def test_a_preexisting_github_reservation_survives_an_upgrade_and_a_provider_switch(self):
        import hashlib
        import socket

        # Reproduce the previous release's record without calling the current identify or send.
        def fingerprint(value):
            return hashlib.sha256(value.encode()).hexdigest()

        route = fingerprint(json.dumps(["example/app", 73, "blue", "red"]))
        folder = self.root / "blue/.local/share/run-delivery/lead-coordination" / route
        folder.mkdir(mode=0o700, parents=True)
        nonce = "c" * 64
        (folder / "identity.json").write_text(json.dumps(nonce))
        identity = fingerprint(json.dumps([socket.gethostname(), os.getuid(), str(folder), folder.stat().st_ino, nonce]))
        scope = dict(repository="example/app", issue=73, lead="blue", peer="red", author="shared", peerAuthor="shared")
        body = "REQUEST blue → red · op-1\n\nPath: src/model.py\nTiming: before integration"
        grant = dict(version=1, writer=identity, scope=scope, state="active", successor=None,
                     pending={"REQUEST op-1": fingerprint(body)})
        path = folder / "writer.json"
        path.write_text(json.dumps(grant))
        path.chmod(0o600)
        self.assertEqual(self.client("blue", "identify")["writer"], identity)
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        original = self.binding.read_bytes()
        self.binding.write_text(json.dumps({"forges": [{"name": "Bitbucket", "repository": "example/app"}]}))
        self.assertEqual(self.client("blue", "reconcile")["status"], "held")
        self.assertEqual(json.loads(path.read_bytes()), grant)
        self.binding.write_bytes(original)
        observed = self.forge.add(body)
        self.assertEqual(self.client("blue", *self.request)["permalink"], observed["html_url"])
        self.assertEqual(json.loads(path.read_bytes()), {**grant, "pending": {}})
        self.assertEqual(self.forge.posts, [])

    def test_wrong_repository_login_unsafe_fields_or_a_foreign_permalink_hold_without_a_post(self):
        self.grant("blue")
        self.binding.write_text(json.dumps({"forges": [{"name": "GitHub", "repository": "other/repo"}]}))
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.args, [])
        self.binding.write_text(json.dumps({"forges": [{"name": "GitHub", "repository": "example/app"}]}))
        self.forge.login = "other"
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.forge.login = "shared"
        for extra in (["--path", "src/../file.py"], ["--path", "src/.orchestration/state"],
                      ["--path", "../.env"], ["--path", "src/.env.local"], ["--note", "timing\nCommit: wrong"],
                      ["--note", "token=private"]):
            self.assertEqual(self.client("blue", *self.request, *extra)["status"], "held")
        self.forge.add("REQUEST blue → red · op-1")["html_url"] = self.forge.link.replace("/73", "/74") + "#issuecomment-1"
        self.assertEqual(self.client("blue", "read")["status"], "uncertain")
        self.assertEqual(self.forge.posts, [])

    def test_an_unproven_post_survives_restart_races_and_a_full_store(self):
        src = self.grant("blue")
        self.grant("elsewhere", json.loads(src.read_text()))
        self.forge.failure = "delay"
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda home: self.client(home, *self.request), ["blue", "blue", "elsewhere"]))
        self.assertEqual([row["status"] for row in replies], ["uncertain", "uncertain", "held"])
        self.assertEqual(len(self.forge.posts), 1)
        oldest = json.loads(src.read_text())["pending"]["REQUEST op-1"]
        self.forge.failure = "before"
        for n in range(2, 65):
            other = [*self.request[:2], f"op-{n}", *self.request[3:]]
            self.assertEqual(self.client("blue", *other)["status"], "uncertain")
        self.assertEqual(self.client("blue", *other)["status"], "uncertain")
        fresh = [*self.request[:2], "op-65", *self.request[3:]]
        self.assertEqual(self.client("blue", *fresh)["status"], "held")
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 64)
        self.assertEqual(json.loads(src.read_text())["pending"]["REQUEST op-1"], oldest)
        self.assertNotIn("src/model.py", src.read_text())
        self.forge.reveal()
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.forge.failure = "after"
        self.assertEqual(self.client("blue", *fresh)["status"], "confirmed")
        self.assertEqual(self.client("blue", *fresh)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 65)

    def test_a_competing_sender_cannot_read_a_stale_reservation(self):
        import fcntl
        from threading import Event

        path = self.grant("blue")
        self.forge.failure = "delay"
        first, second = Event(), Event()
        lock, api = fcntl.flock, self.command.api

        def competing_lock(fd, how):
            if first.is_set():
                second.set()
            return lock(fd, how)

        def interleave(endpoint, body=None, **kwargs):
            if endpoint == "user":
                if first.is_set():
                    second.set()
                else:
                    first.set()
                    # The competitor has attempted the lock, or has read the same empty store without one.
                    self.assertTrue(second.wait(30))
            return api(endpoint, body, **kwargs)

        with mock.patch.object(fcntl, "flock", competing_lock), mock.patch.object(self.command, "api", interleave), \
                ThreadPoolExecutor(max_workers=2) as pool:
            original = pool.submit(self.client, "blue", *self.request)
            self.assertTrue(first.wait(30))
            competitor = pool.submit(self.client, "blue", *self.request)
            self.assertEqual([future.result()["status"] for future in (original, competitor)], ["uncertain"] * 2)
        self.assertEqual(len(self.forge.posts), 1)
        self.assertEqual(list(json.loads(path.read_text())["pending"]), ["REQUEST op-1"])

    def test_storage_must_be_private_outside_the_checkout_and_durable_before_any_post(self):
        import stat

        self.assertEqual(self.client("checkout", "identify")["status"], "held")
        self.assertFalse((self.repo / ".local").exists())
        path = self.grant("blue")
        path.chmod(0o644)
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        path.chmod(0o600)
        path.parent.chmod(0o755)
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        path.parent.chmod(0o700)
        sync = os.fsync
        for directory in (False, True):
            def failure(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode) == directory:
                    raise OSError("sync failed")
                sync(fd)

            with self.subTest(directory=directory), mock.patch.object(os, "fsync", failure):
                self.assertEqual(self.client("blue", *self.request)["status"], "held")
                self.assertEqual(self.forge.posts, [])
        self.assertEqual(self.client("blue", "send", "REQUEST", "fresh", "--timing", "later")["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)

    def test_the_account_must_still_match_after_reading_the_issue(self):
        self.grant("blue")
        self.forge.login, self.forge.switch_login = "other-user", "shared"
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual([argv[6] for argv in self.forge.args], ["user"])
        self.forge.login = "shared"
        self.forge.switch_login = "other-user"
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.posts, [])
        self.forge.switch_login = None
        self.forge.login = "shared"
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)

    def test_an_account_recheck_failure_never_removes_another_pending_item_or_reserves_an_unsent_one(self):
        grant = self.grant("blue")
        self.forge.failure = "delay"
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        prior = grant.read_bytes()
        other = ["send", "REQUEST", "op-2", "--timing", "later"]
        original = self.command.api
        for defect, expected in (("denied", "held"), ("invalid", "held"), ("unavailable", "uncertain")):
            users = []

            def failure(endpoint, body=None, **kwargs):
                if endpoint == "user":
                    users.append(endpoint)
                    if len(users) == 2:
                        if defect == "unavailable":
                            raise self.command.Uncertain("Lookup failed")
                        return {} if defect == "invalid" else {"login": "other-user"}
                return original(endpoint, body, **kwargs)

            with self.subTest(defect=defect), mock.patch.object(self.command, "api", failure):
                self.assertEqual(self.client("blue", *other)["status"], expected)
                self.assertEqual(grant.read_bytes(), prior)
                self.assertEqual(len(self.forge.posts), 1)
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 1)
        self.forge.failure = None
        self.assertEqual(self.client("blue", *other)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 2)

    def test_only_a_fixed_cli_environment_allows_writing_and_it_cannot_change_during_the_send(self):
        grant = self.grant("blue")
        for environment in ({}, {"GH_TOKEN": "   "}, {"GITHUB_TOKEN": " \t "}):
            with mock.patch.object(self.command.os, "environ", environment):
                self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.args, [])
        with mock.patch.object(self.command.os, "environ", {}):
            self.assertEqual(self.client("blue", "read")["status"], "complete")
            incoming = self.forge.add("REQUEST red → blue · incoming")
            inbox = self.client("blue", "read")
            self.assertEqual(inbox["status"], "complete")
            self.assertEqual([request["request"] for request in inbox["requests"]], ["incoming"])
            self.assertEqual(inbox["requests"][0]["permalink"], incoming["html_url"])
            self.assertEqual(inbox["messages"][0]["body"], incoming["body"])
        self.assertEqual(self.forge.posts, [])
        self.assertEqual(json.loads(grant.read_text())["pending"], {})
        alternative = {"GITHUB_TOKEN": "controlled-fixture"}
        contexts = []

        def changing_environment(argv, **kwargs):
            contexts.append(kwargs.get("env"))
            alternative["GH_TOKEN"] = "other-fixture"
            return self.forge.gh(argv, **kwargs)

        with mock.patch.object(self.command.os, "environ", alternative), \
                mock.patch.object(self.command.subprocess, "run", changing_environment):
            result = self.client("blue", *self.request)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)
        self.assertTrue(all(context == {"GITHUB_TOKEN": "controlled-fixture"} for context in contexts))
        self.assertNotIn("controlled-fixture", str((result, self.forge.args, self.forge.posts, grant.read_text())))

    def test_all_public_fields_reject_private_paths_or_token_shaped_data_before_sending(self):
        self.grant("blue")
        snippets = [
            '{"API_KEY": "placeholder"}', '{"GITHUB_TOKEN":"placeholder"}', "'password': 'placeholder'",
            "release --password sample", "--client-secret sample", "Bearer placeholder", "private_key=sample",
            "run -token sample", "run --client-secret-value sample", "api key=sample", "private-key=sample",
            "accesskey=sample", "run --token-file sample", "run --password=sample",
            "Authorization: sample", "Cookie: sample", "passwd=sample", "credential=sample", "access_key_id=sample",
            "source=C:\\local\\notes", r"source=\\machine\share", "source=~/notes", "read nested/.git/config",
            "read .aws/config", "read .npmrc", "read .netrc", "github_pat_placeholder",
            *("gh" + kind + "_placeholder" for kind in "pousr"),
        ]
        for text in snippets:
            with self.subTest(text=text):
                self.assertEqual(self.client("blue", *self.request, "--note", text)["status"], "held")
        for details in (["--note", "source=/Users/test/private"], ["--timing", "AUTH_TOKEN=placeholder"],
                        ["--note", '{"LINEAR_API_KEY":"fixture-only"}'], ["--timing", '{"API_KEY": "placeholder"}'],
                        ["--timing", "run --password fixture-only"], ["--note", "run --token fixture-only"],
                        ["--note", "GITHUB_TOKEN=example"], ["--note", "See .orchestration/state/secrets"],
                        ["--note", "read ../private"], ["--path", "private/.ssh/id_rsa"],
                        ["--path", "src/ghp_placeholder"], ["--note", "https://user:password@example.test"]):
            with self.subTest(details=details):
                self.assertEqual(self.client("blue", *self.request, *details)["status"], "held")
        self.assertEqual(self.client("blue", "send", "REQUEST", "ghp_placeholder", "--timing", "now")["status"],
                         "held")
        original = self.forward
        for sender, recipient in (("ghp_placeholder", "red"), ("blue", "ghp_placeholder")):
            self.forward = [*self.forward[:4], "--lead", sender + "=shared", "--peer", recipient + "=shared"]
            self.grant("blue")
            self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.forge.posts, [])
        self.forward = original
        note = "Dependencies tracked in src/path.py"
        self.assertEqual(self.client("blue", *self.request, "--note", note)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)
        self.assertEqual(json.loads(self.forge.posts[0])["body"].splitlines()[-1], "Note: " + note)
        public = "Review session-token tests in src/path.py"
        self.assertEqual(self.client("blue", "send", "REQUEST", "op-2", "--note", public)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 2)
        self.assertEqual(json.loads(self.forge.posts[1]), {"body": "REQUEST blue → red · op-2\n\nNote: " + public})

    def test_the_last_send_can_still_be_reconciled_when_others_extend_the_thread(self):
        self.grant("blue")
        for _ in range(4999):
            self.forge.add("ordinary comment")
        self.forge.failure = "delay"
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.forge.reveal()
        fresh = ["send", "REQUEST", "op-2", "--timing", "later"]
        self.assertEqual(self.client("blue", *fresh)["status"], "held")
        self.forge.add("another comment")
        link = self.forge.link + "#issuecomment-5000"
        self.assertEqual(self.client("blue", "read")["commentCount"], 5001)
        self.assertEqual(self.client("blue", "reconcile"), {"status": "confirmed", "receipts": {"REQUEST op-1": link}})
        self.assertEqual(self.client("blue", *self.request)["permalink"], link)
        self.assertEqual(self.client("blue", *fresh)["status"], "held")
        self.assertEqual(len(self.forge.posts), 1)

    def test_distinct_landings_keep_their_order_independently_of_timing_until_the_request_is_ambiguous(self):
        self.grant("red")
        body = "REQUEST blue → red · op-1"
        self.forge.add(body)

        def request():
            return self.client("blue", "read")["requests"][0]

        self.assertEqual(request()["landing"], "unreported")
        expected = []
        for commit in ("b" * 40, "a" * 40):
            result = self.client("red", "send", "LANDED", "op-1", "--commit", commit)
            self.assertEqual(result["status"], "confirmed")
            expected.append({"commit": commit, "permalink": self.forge.link + f"#issuecomment-{len(expected) + 2}"})
            self.assertEqual(result["permalink"], expected[-1]["permalink"])
            current = request()
            self.assertEqual((current["timing"], current["landing"], current["landings"]),
                             ("unanswered", "reported", expected))
        self.forge.add("ACK red → blue · op-1")
        self.forge.add("CONFLICT red → blue · op-1")
        disputed = request()
        self.assertEqual((disputed["timing"], disputed["landing"], disputed["landings"]),
                         ("uncertain", "reported", expected))
        self.forge.add(body)
        duplicate = request()
        self.assertEqual((duplicate["timing"], duplicate["landing"], duplicate["landings"]),
                         ("uncertain", "uncertain", []))
        self.assertEqual(len(self.forge.posts), 2)

    def test_duplicate_commit_with_a_different_body_holds_even_when_one_payload_matches(self):
        self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        self.forge.failure = "delay"
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.forge.reveal()
        posted = json.loads(self.forge.posts[0])["body"]
        self.forge.add(posted.replace("model.py", "other.py"))
        inbox = self.client("blue", "read")
        self.assertEqual(inbox["requests"][0]["landing"], "uncertain")
        self.assertEqual(inbox["requests"][0]["landings"], [])
        self.assertEqual(len(inbox["messages"]), 3)
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.assertEqual(self.client("red", "reconcile")["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 1)
        self.forge.visible[-1]["body"] = posted.replace("a" * 40, "b" * 40)
        corrected = self.client("blue", "read")["requests"][0]
        self.assertEqual(corrected["landing"], "reported")
        self.assertEqual(corrected["landings"], [
            {"commit": "a" * 40, "permalink": self.forge.link + "#issuecomment-2"},
            {"commit": "b" * 40, "permalink": self.forge.link + "#issuecomment-3"},
        ])
        result = self.client("red", *self.landed)
        self.assertEqual(result["permalink"], self.forge.link + "#issuecomment-2")
        self.assertEqual(len(self.forge.posts), 1)

    def test_transfer_requires_revocation_and_resolution_before_the_new_store_can_send(self):
        old = json.loads(self.grant("blue").read_text())
        new = self.client("elsewhere", "identify")
        move = ["transfer", "--writer", new["writer"]]
        self.assertEqual(self.client("blue", *move)["status"], "held")
        self.forge.failure = "delay"
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(self.client("blue", *move)["status"], "held")
        self.assertEqual(self.client("blue", "revoke")["status"], "revoked")
        other = [*self.request[:2], "op-2", *self.request[3:]]
        self.assertEqual(self.client("blue", *other)["status"], "held")
        self.assertEqual(self.client("blue", *move)["status"], "held")
        self.assertEqual(self.client("blue", "reconcile")["status"], "uncertain")
        self.assertEqual(self.client("elsewhere", *self.request)["status"], "held")
        self.forge.reveal()
        self.assertEqual(self.client("blue", "reconcile")["status"], "confirmed")
        self.assertEqual(self.client("blue", "transfer", "--writer", old["writer"])["status"], "held")
        transfer = self.client("blue", *move)
        self.assertEqual(transfer["status"], "transferred")
        self.assertEqual(self.client("blue", *move), transfer)
        self.assertEqual(self.client("blue", "transfer", "--writer", "f" * 64)["status"], "held")
        self.grant("elsewhere", transfer["grant"])
        self.forge.failure = None
        self.assertEqual(self.client("blue", *other)["status"], "held")
        self.assertEqual(self.client("elsewhere", *other)["status"], "confirmed")
        self.assertEqual(len(self.forge.posts), 2)

    def test_reservation_failure_means_no_post_and_a_lost_landing_requires_the_exact_body(self):
        self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        with mock.patch.object(self.command.os, "replace", side_effect=OSError("read-only disk")):
            self.assertEqual(self.client("red", *self.landed)["status"], "held")
        self.assertEqual(self.forge.posts, [])
        self.forge.failure = "delay"
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        posted = json.loads(self.forge.posts[0])["body"]
        self.assertIn("Commit: " + "a" * 40, posted)
        self.forge.add(posted.replace("a" * 40, "b" * 40))
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.forge.add(posted.replace("model.py", "another.py"))
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.forge.visible.pop()
        self.forge.reveal()
        receipt = self.client("red", *self.landed)
        self.assertEqual(receipt["permalink"], self.forge.link + "#issuecomment-2")
        self.assertEqual(len(self.forge.posts), 1)

    def test_successful_transport_and_id_only_reconciliation_cannot_clear_the_wrong_landing(self):
        path = self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        self.forge.failure = "invisible"
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        original = json.loads(path.read_text())["pending"]
        self.assertEqual(list(original), ["LANDED op-1"])
        self.assertEqual(self.client("red", "reconcile"), {"status": "uncertain", "receipts": {"LANDED op-1": None}})
        posted = json.loads(self.forge.posts[0])["body"]
        changed = [*self.landed[:-1], "src/other.py"]
        self.forge.add(posted.replace("model.py", "other.py"))
        self.assertEqual(self.client("red", *changed)["status"], "uncertain")
        self.assertEqual(json.loads(path.read_text())["pending"], original)
        self.assertEqual(len(self.forge.posts), 1)
        for evidence in ("changed payload", "duplicate exact"):
            with self.subTest(evidence=evidence):
                if evidence == "duplicate exact":
                    self.forge.visible.pop()
                    self.forge.reveal()
                    self.forge.add(posted)
                result = self.client("red", "reconcile")
                self.assertEqual(result, {"status": "uncertain", "receipts": {"LANDED op-1": None}})
                self.assertEqual(json.loads(path.read_text())["pending"], original)
        self.forge.visible.pop()
        self.assertEqual(self.client("red", "reconcile"), {
            "status": "confirmed", "receipts": {"LANDED op-1": self.forge.link + "#issuecomment-2"}})
        self.assertEqual(json.loads(path.read_text())["pending"], {})
        self.assertEqual(len(self.forge.posts), 1)

    def test_changing_a_visible_request_or_a_pending_reply_never_posts_an_alternative(self):
        self.grant("blue")
        self.grant("red")
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.assertEqual(self.client("blue", *self.request, "--note", "changed")["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 1)
        self.forge.failure = "delay"
        self.assertEqual(self.client("red", *self.ack)["status"], "uncertain")
        conflict = ["send", "CONFLICT", "op-1", "--note", "changed"]
        self.assertEqual(self.client("red", *conflict)["status"], "uncertain")
        self.assertEqual(len(self.forge.posts), 2)

    def test_only_a_structured_full_commit_can_report_a_landing(self):
        self.grant("red")
        self.forge.add("REQUEST blue → red · op-1")
        for args in (["REQUEST", "bad/id", "--timing", "after testing"],
                     ["LANDED", "op-1", "--note", "done " + "a" * 40],
                     ["LANDED", "op-1", "--commit", "abcd123"]):
            self.assertEqual(self.client("red", "send", *args)["status"], "held")
        reported = self.forge.add("LANDED red → blue · op-1\n\nMaybe " + "a" * 40)
        request = self.client("blue", "read")["requests"][0]
        self.assertEqual((request["landing"], request["landings"]), ("uncertain", []))
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        reported["body"] = "LANDED red → blue · op-1\r\n\r\nCommit: " + "a" * 40 + "\r\n"
        observed = self.client("blue", "read")
        self.assertEqual(observed["requests"][0]["landings"], [{"commit": "a" * 40, "permalink": reported["html_url"]}])
        self.assertEqual(observed["messages"][-1]["body"], reported["body"])
        self.assertEqual(self.client("red", *self.landed)["status"], "uncertain")
        self.assertEqual(self.forge.posts, [])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class ExternalCoordinationTests(unittest.TestCase):
    """A selected discussion service with opaque ids, nested projects and case-sensitive actors."""

    repository = "unit/tools/editor"
    issue = "engineering:2026-Q4"
    origin = "https://discuss.example:8443"
    people = {"blue": "Blue.1@lab", "red": "Red_2@lab"}
    request = [*LeadCoordinationTests.request, "--note", "only-on-the-forge"]

    def setUp(self):
        import hashlib
        import lead_coordination

        self.command = lead_coordination
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        folder = self.repo / ".agents"
        folder.mkdir(parents=True)
        self.views, self.settings = folder / "delivery-views.json", folder / "run-delivery.json"
        self.binding = folder / "orchestration.json"
        self.views.write_text(json.dumps({"forges": [{"name": "ThreadBox", "repository": self.repository},
                                                     {"name": "GitHub", "repository": "other/app"}]}))
        self.binding.write_text(json.dumps({"state": {"forgeSnapshot": {"argv": ["never-run", "--token-env", "TB_ID"]}}}))
        self.program = self.root / "threadbox"
        self.program.write_text(f"#!{Path(sys.executable).resolve()}\n" + r'''
import json, os, sys
from pathlib import Path
home = Path(os.environ["HOME"])
root = home.parent
op = sys.argv[-1]
request = json.load(sys.stdin)
with (root / "calls").open("a") as log:
    print(json.dumps([op, request]), file=log)
assert Path.cwd() == home
assert sys.argv[1:3] == ["--discussions", "coordination"] and len(sys.argv) == 4
assert os.environ["FLOW_FORGE_REPOSITORY"] == request["repository"] == "unit/tools/editor"
if os.environ["FLOW_FORGE_TOKEN_ENV"]:
    assert os.environ["FLOW_FORGE_TOKEN_ENV"] == "TB_ID"
    actor = os.environ["TB_ID"].removeprefix("fixture-value-")
else:
    assert "TB_ID" not in os.environ and Path(__file__) == home / "threadbox"
    actor = "Blue.1@lab"
assert "PRIVATE_OTHER" not in os.environ
assert request["issue"] == "engineering:2026-Q4"
file = root / "service"
state = json.loads(file.read_bytes())
assert request["adapter"] == state.get("adapter", "threadbox")
assert request["origin"] == state.get("origin", "https://discuss.example:8443")
if state.get("exit") and state.get("fail", op) == op:
    print("unfiltered-service-output", file=sys.stderr)
    print("unfiltered-service-output")
    sys.exit(state["exit"])
rows = state["comments"]
if op == "identity":
    reply = dict(author=state.get("changed", actor))
elif op == "history":
    if "change" in state:
        state["changed"] = state["change"]
    reply = dict(complete=True, count=len(rows), revision="r1", afterRevision="r1", comments=rows)
    reply.update(state.get("override", {}))
elif op == "post":
    assert request["author"] == actor
    ref = "row-" + str(len(rows))
    row = dict(id=ref, permalink=state.get("linkOrigin", request["origin"]) + "/notes/" + ref, author=actor,
               repository=request["repository"], issue=request["issue"],
               body=request["body"], at="2026-12-20T10:15:00Z", debug="unfiltered-service-output")
    if state.get("delay"):
        state["accepted"] = row
        file.write_text(json.dumps(state))
        sys.exit(75)
    rows.append(row)
    reply = dict(permalink="https://untrusted.example/ignore")
else:
    sys.exit(64)
file.write_text(json.dumps(state))
print(json.dumps({**request, **reply, "debug": "unfiltered-service-output"}))
''')
        self.program.chmod(0o700)
        self.trust = dict(adapter="threadbox", repository=self.repository, origin=self.origin, tokenEnv="TB_ID",
                          argv=[str(self.program), "--discussions"],
                          sha256=hashlib.sha256(self.program.read_bytes()).hexdigest())
        self.settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1", "forge": {"argv": self.trust["argv"]}}))
        self.calls, self.service = self.root / "calls", self.root / "service"
        self.service.write_text(json.dumps({"comments": []}))
        for side in self.people:
            self.authorize(side, self.trust)

    def authorize(self, side, value):
        file = self.root / side / ".config/run-delivery/lead-coordination.json"
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        file.write_text(json.dumps(value))
        file.chmod(0o600)
        return file

    def client(self, side, *what, extra=(), home=None, installed=False):
        home = self.root / (home or side)
        other = "red" if side == "blue" else "blue"
        args = ["--repository", self.repository, "--issue", self.issue,
                "--lead", side + "=" + self.people[side], "--peer", other + "=" + self.people[other], *extra, *what]
        env = dict(HOME=str(home), PATH=str(self.root), TB_ID="fixture-value-" + self.people[side],
                   PRIVATE_OTHER="private-delivery-marker")
        if installed:
            host = ".agents" if side == "blue" else ".claude"
            command = installed_release().install / host / "skills/run-delivery/scripts/lead_coordination.py"
            result = subprocess.run([sys.executable, "-B", command, *args], cwd=self.repo, env=env,
                                    capture_output=True, timeout=30)
            self.assertEqual(result.stderr, b"")
            answer = json.loads(result.stdout)
            self.assertEqual(result.returncode, int(answer["status"] in ("held", "uncertain")))
        else:
            with mock.patch.object(self.command.os, "environ", env):
                answer = self.command.run(args, self.repo, home)
        for value in ("private-delivery-marker", "unfiltered-service-output", "untrusted.example", "TB_ID",
                      "fixture-value-", str(self.program)):
            self.assertNotIn(value, json.dumps(answer))
        return answer

    def grant(self, side, extra=()):
        writer = self.client(side, "identify", extra=extra)
        self.assertEqual(writer["status"], "identified", writer)
        path = Path(writer["file"])
        path.write_text(json.dumps(writer["template"]))
        path.chmod(0o600)
        return path

    def posts(self):
        return [body for op, body in map(json.loads, self.calls.read_text().splitlines()) if op == "post"]

    def test_installed_clients_reverse_direction_and_reconcile_a_lost_reply_without_gh(self):
        from tests.test_delivery_views_hosted_projection import FORGE, public, source

        doc, runs = source()
        doc["state"]["meta"]["headline"] = "private-delivery-marker"
        state = self.repo / ".orchestration/state"
        state.mkdir(parents=True)
        (state / "state.json").write_text(json.dumps(doc["state"]))
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.assertIsNone(shutil.which("gh", path=str(self.root)))
        self.assertEqual(self.client("red", "read", installed=True)["commentCount"], 0)
        self.assertEqual(self.posts(), [])
        self.grant("blue")
        path = self.grant("red")
        self.assertEqual(self.client("blue", *self.request, installed=True)["permalink"], self.origin + "/notes/row-0")
        request, = self.client("red", "read", installed=True)["messages"]
        self.assertEqual(request["author"], "Blue.1@lab")
        self.assertEqual(request["body"], "REQUEST blue → red · op-1\n\nPath: src/model.py\n"
                                        "Timing: before integration\nNote: only-on-the-forge")
        self.service.write_text(json.dumps({**json.loads(self.service.read_bytes()), "delay": True}))
        for _ in range(2):
            self.assertEqual(self.client("red", *LeadCoordinationTests.ack, installed=True)["status"], "uncertain")
        self.assertEqual(self.client("red", "send", "CONFLICT", "op-1", "--note", "new")["status"], "uncertain")
        self.assertEqual(len(self.posts()), 2)
        original = path.read_bytes()
        received = json.loads(self.service.read_bytes())
        rows, reply = received["comments"], received["accepted"]
        for correction in (dict(author="red_2@lab"), dict(body=reply["body"] + "!")):
            self.service.write_text(json.dumps({"comments": [*rows, {**reply, **correction}]}))
            self.assertEqual(self.client("red", "reconcile")["status"], "uncertain")
            self.assertEqual(path.read_bytes(), original)
        self.service.write_text(json.dumps({"comments": [*rows, reply]}))
        self.assertEqual(self.client("red", "reconcile", installed=True)["receipts"], {"ACK op-1": reply["permalink"]})
        self.assertEqual(self.client("blue", "read", installed=True)["requests"][0]["reply"], reply["permalink"])
        self.assertEqual(self.client("red", *LeadCoordinationTests.landed)["status"], "confirmed")
        self.assertEqual(self.client("red", *self.request)["status"], "confirmed")
        self.assertEqual(self.client("blue", "send", "CONFLICT", "op-1", "--timing", "later")["status"], "confirmed")
        view = self.client("red", "read")
        self.assertEqual([r["timing"] for r in view["requests"]], ["acknowledged", "conflict"])
        self.assertEqual(view["requests"][0]["landings"][0]["commit"], "a" * 40)
        self.assertEqual(len(self.posts()), 5)
        self.assertEqual(self.posts()[0], dict(adapter="threadbox", origin=self.origin, repository=self.repository,
                                              issue=self.issue, body=request["body"], author="Blue.1@lab"))
        self.assertNotIn("private-delivery-marker", self.calls.read_text())
        self.assertEqual(before, {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})
        snapshot = json.dumps(public.project(doc, runs, FORGE, repository=self.repo, source_fingerprint="a" * 64))
        self.assertIn("private-delivery-marker", snapshot)
        self.assertNotIn("only-on-the-forge", snapshot)

    def test_only_one_explicitly_trusted_binding_can_run_even_to_read(self):
        file = self.authorize("blue", self.trust)
        file.unlink()
        self.assertIn("trust", self.client("blue", "read")["reason"].lower())
        self.authorize("blue", self.trust).chmod(0o644)
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.authorize("blue", self.trust)
        original = self.settings.read_bytes()
        self.program.chmod(0o720)
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.program.chmod(0o700)
        self.settings.write_bytes(b'{"forge":{"adapter":"different"},' + original[1:])
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.settings.write_bytes(original)
        snapshot = self.binding.read_bytes()
        repeated = ["never-run", "--token-env", "TB_ID", "--token-env", "PRIVATE_OTHER"]
        self.binding.write_text(json.dumps({"state": {"forgeSnapshot": {"argv": repeated}}}))
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.binding.write_bytes(snapshot)
        for change in (dict(argv=[]), dict(argv=["custom"]), dict(argv=[str(self.program)]),
                       dict(repository="other"), dict(adapter="different"), dict(tokenEnv="PRIVATE_OTHER")):
            with self.subTest(change=change):
                self.settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1",
                                                     "forge": {"argv": self.trust["argv"], **change}}))
                self.assertEqual(self.client("blue", "read")["status"], "held")
        self.settings.write_bytes(original)
        for change in (dict(sha256="f" * 64), dict(repository="other"), dict(adapter="different"),
                       dict(origin="https://user:pass@discuss.example"), dict(tokenEnv="PRIVATE_OTHER")):
            with self.subTest(change=change):
                self.authorize("blue", {**self.trust, **change})
                self.assertEqual(self.client("blue", "read")["status"], "held")
        checkout = self.repo / "threadbox"
        shutil.copy(self.program, checkout)
        inside = [str(checkout), "--discussions"]
        self.authorize("blue", {**self.trust, "argv": inside})
        self.settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1", "forge": {"argv": inside}}))
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.settings.write_bytes(original)
        self.authorize("blue", [self.trust, {**self.trust, "origin": "https://other.example"}])
        self.assertEqual(self.client("blue", "read")["status"], "held")
        self.assertFalse(self.calls.exists())
        self.assertEqual(self.client("blue", "read", extra=["--origin", self.origin])["status"], "complete")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_github_links_cannot_redirect_a_trusted_command_in_either_direction(self):
        def configure(origin):
            self.views.write_text(json.dumps({"forges": [dict(name="GitHub", repository=self.repository,
                                                               pullUrl=origin + "/changes/{number}",
                                                               commitUrl=origin + "/commits/{sha}")]}))

        public, enterprise = "https://github.com", "https://enterprise.example"
        for selected, switched in ((enterprise, public), (public, enterprise)):
            with self.subTest(selected=selected):
                configure(selected)
                self.authorize("blue", {**self.trust, "adapter": "github", "origin": selected})
                self.service.write_text(json.dumps(dict(adapter="github", origin=selected, comments=[])))
                explicit = ["--origin", selected]
                path = self.grant("blue", extra=explicit)
                before = path.read_bytes()
                self.calls.write_text("")
                configure(switched)
                for flags in ([], explicit, ["--origin", switched]):
                    self.assertEqual(self.client("blue", "read", extra=flags)["status"], "held")
                    self.assertEqual(self.client("blue", *self.request, extra=flags)["status"], "held")
                self.assertEqual(self.calls.read_bytes(), b"")
                self.assertEqual(path.read_bytes(), before)
                configure(selected)
                self.assertEqual(self.client("blue", *self.request, extra=explicit)["permalink"],
                                 selected + "/notes/row-0")
                self.assertEqual([r["origin"] for r in self.posts()], [selected])

    def test_origin_comparison_preserves_exact_grant_and_rejects_equivalent_matches(self):
        requested = "https://enterprise.example"
        literal = "https://Enterprise.EXAMPLE:443"
        flags = ["--origin", requested]
        self.views.write_text(json.dumps({"forges": [dict(name="GitHub", repository=self.repository,
                                                           pullUrl=literal + "/p/{number}",
                                                           commitUrl=requested + "/c/{sha}")]}))
        self.service.write_text(json.dumps(dict(adapter="github", origin=literal, linkOrigin=requested, comments=[])))
        record = dict(self.trust, adapter="github", origin=literal)
        for side in self.people:
            self.authorize(side, [record, {**record, "origin": requested}])
            self.assertEqual(self.client(side, "read", extra=flags)["status"], "held")
            self.authorize(side, [record, {**record, "origin": requested + ":8443"}])
            self.assertEqual(self.client(side, "read", extra=["--origin", requested + ":8443"])["status"], "held")
            path = self.grant(side, extra=flags)
            self.assertEqual(json.loads(path.read_text())["scope"]["origin"], literal)
            same = self.client(side, "identify", extra=["--origin", literal])
            self.assertEqual((Path(same["file"]), same["template"]), (path, None))
        self.assertFalse(self.calls.exists())
        self.assertEqual(self.client("blue", *self.request, extra=flags)["permalink"], requested + "/notes/row-0")
        self.assertEqual(self.client("red", *LeadCoordinationTests.ack, extra=flags)["permalink"],
                         requested + "/notes/row-1")
        self.assertEqual(self.client("blue", "read", extra=flags)["requests"][0]["timing"], "acknowledged")
        self.assertEqual([r["origin"] for r in self.posts()], [literal, literal])

    def test_shortened_credential_flags_cannot_compete_with_the_trusted_command(self):
        # The snapshot parser accepts every unambiguous prefix beginning at --to.
        for n in range(len("--t"), len("--token-env")):
            prefix = "--token-env"[:n]
            for flags in (["--token-env=TB_ID", prefix, "PRIVATE_OTHER"],
                          [prefix + "=PRIVATE_OTHER", "--token-env", "TB_ID"]):
                with self.subTest(flags=flags):
                    self.binding.write_text(json.dumps({"state": {"forgeSnapshot": {"argv": ["unused", *flags]}}}))
                    self.assertEqual(self.client("blue", "read")["status"], "held")
        self.assertFalse(self.calls.exists())
        self.binding.write_text(json.dumps({"state": {"forgeSnapshot": {"argv": ["unused", "--token-env=TB_ID"]}}}))
        self.assertEqual(self.client("blue", "read")["status"], "complete")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_home_relative_program_can_pin_its_own_account_without_a_credential_variable(self):
        shutil.copy(self.program, self.root / "blue/threadbox")
        argv = ["~/threadbox", "--discussions"]
        self.settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1", "forge": {"argv": argv}}))
        self.binding.unlink()
        self.authorize("blue", {**self.trust, "tokenEnv": "", "argv": argv})
        self.grant("blue")
        result = self.client("blue", *self.request)
        self.assertEqual(result, {"status": "confirmed", "permalink": self.origin + "/notes/row-0"})
        post, = self.posts()
        self.assertEqual((post["origin"], post["repository"], post["issue"], post["author"]),
                         (self.origin, self.repository, self.issue, "Blue.1@lab"))

    def test_argv_only_and_named_change_request_adapters_can_opt_in_without_a_second_default(self):
        self.views.unlink()
        self.settings.unlink()
        legacy = self.settings.with_name("flow.json")
        legacy.write_text(json.dumps({"schemaVersion": "delivery-flow/1",
                                      "forge": dict(argv=self.trust["argv"], repository=self.repository,
                                                    tokenEnv="TB_ID")}))
        self.authorize("red", [self.trust, {**self.trust, "origin": "https://DISCUSS.example:8443"}])
        self.assertEqual(self.client("red", "read", extra=["--origin", self.origin])["status"], "held")
        self.assertFalse(self.calls.exists())
        self.authorize("red", self.trust)
        self.assertEqual(self.client("red", "read")["scope"]["adapter"], "threadbox")
        self.settings.write_text(json.dumps({"schemaVersion": "delivery-flow/1",
                                             "forge": dict(adapter="threadbox", repository=self.repository,
                                                           tokenEnv="TB_ID")}))
        self.assertIn("coordinationArgv", self.client("red", "read")["reason"])
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        named = self.trust.copy()
        named["coordinationArgv"] = named.pop("argv")
        self.authorize("red", [named, {**named, "repository": "unrelated"}])
        self.assertEqual(self.client("red", "read")["status"], "complete")
        self.service.write_text(json.dumps({"comments": [], "exit": 64}))
        self.assertIn("coordination", self.client("red", "read")["reason"])
        self.service.write_text(json.dumps({"comments": [], "exit": 75}))
        self.assertEqual(self.client("red", "read")["status"], "uncertain")
        self.assertEqual(self.posts(), [])

    def test_permission_loss_and_unsupported_posts_explain_holds_without_reposting(self):
        path = self.grant("blue")
        self.service.write_text(json.dumps({"comments": [], "fail": "identity", "exit": 1}))
        refused = self.client("blue", *self.request)
        self.assertEqual(refused["status"], "held")
        self.assertIn("permissions", refused["reason"])
        self.assertEqual(self.posts(), [])
        self.assertEqual(json.loads(path.read_bytes())["pending"], {})
        self.service.write_text(json.dumps({"comments": [], "fail": "post", "exit": 64}))
        unsupported = self.client("blue", *self.request)
        self.assertEqual(unsupported["status"], "uncertain")
        self.assertIn("coordination support", unsupported["reason"])
        self.assertIn("Reconcile", unsupported["reason"])
        self.service.write_text(json.dumps({"comments": []}))
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(list(json.loads(path.read_bytes())["pending"]), ["REQUEST op-1"])

    def test_gaps_and_misdirected_or_unstable_history_hold_every_effect(self):
        self.grant("blue")
        self.assertEqual(self.client("blue", *self.request)["status"], "confirmed")
        self.grant("red")
        row, = json.loads(self.service.read_bytes())["comments"]
        # A repeated request would independently block the reply and mask a missing history check.
        note = dict(row, body="An unrelated note")
        same_link = row["permalink"].replace("discuss.example", "DISCUSS.example")
        failures = [dict(count=True), dict(count=2), dict(complete=False), dict(afterRevision="r2"),
                    dict(repository="other"), dict(issue="other"), dict(adapter="another"), dict(origin="https://other"),
                    dict(count=2, comments=[row, {**note, "id": "new"}]),
                    dict(count=2, comments=[row, {**note, "id": "new", "permalink": same_link}]),
                    dict(count=2, comments=[row, {**note, "permalink": self.origin + "/other"}])]
        for change in (dict(issue="elsewhere"), dict(repository="elsewhere"), dict(author=None), dict(body=[]),
                       dict(id=""), dict(at="unknown"), dict(permalink=self.origin),
                       dict(permalink="https://discuss.example/notes/row-0"),
                       dict(permalink=self.origin + "@other.example/x"), dict(permalink=self.origin + "/a?token=bad"),
                       dict(permalink=self.origin + "/a?access_%74oken=bad#ok")):
            failures.append(dict(comments=[{**row, **change}]))
        for override in failures:
            with self.subTest(override=override):
                self.service.write_text(json.dumps({"comments": [row], "override": override}))
                self.assertEqual(self.client("red", *LeadCoordinationTests.ack)["status"], "uncertain")
        self.assertEqual(len(self.posts()), 1)
        self.service.write_text(json.dumps({"comments": [row]}))
        self.assertEqual(self.client("red", *LeadCoordinationTests.ack)["status"], "confirmed")
        request, ack = json.loads(self.service.read_bytes())["comments"]
        ack["at"] = "2026-12-20T10:14:59Z"
        self.service.write_text(json.dumps({"comments": [request, ack]}))
        self.assertEqual(self.client("blue", "read")["status"], "uncertain")
        self.assertEqual(self.client("red", *LeadCoordinationTests.landed)["status"], "uncertain")
        self.assertEqual(len(self.posts()), 2)
        ack["at"] = "2026-12-20T10:15:01Z"
        request["permalink"] = self.origin + "/comments?id=1"
        ack["permalink"] = self.origin + "/comments?id=2"
        self.service.write_text(json.dumps({"comments": [request, ack]}))
        recovered = self.client("blue", "read")
        self.assertEqual(recovered["status"], "complete")
        self.assertEqual(recovered["requests"][0]["permalink"], request["permalink"])
        self.assertEqual(recovered["requests"][0]["reply"], ack["permalink"])

    def test_changing_a_dependency_before_post_cannot_move_the_reservation_or_transfer(self):
        path = self.grant("blue")
        self.service.write_text(json.dumps({"comments": [], "change": "blue.1@lab"}))
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.service.write_text(json.dumps({"comments": []}))
        invoke = subprocess.run
        trust = self.authorize("blue", self.trust)
        other_origin = {**self.trust, "origin": "https://other.example"}
        for changed, replacement in ((self.settings, b"invalid"), (self.program, b"invalid"), (trust, b"invalid"),
                                     (trust, json.dumps(other_origin).encode())):
            original = changed.read_bytes()
            checks = []

            def switching(argv, **kwargs):
                result = invoke(argv, **kwargs)
                if argv[-1] == "identity":
                    checks.append(True)
                    if len(checks) == 2:
                        changed.write_bytes(replacement)
                return result

            with self.subTest(changed=changed, valid=replacement != b"invalid"), \
                    mock.patch.object(self.command.subprocess, "run", switching):
                self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
                self.assertEqual(len(checks), 2)
                self.assertEqual(json.loads(path.read_bytes())["pending"], {})
                self.assertEqual(self.posts(), [])
            changed.write_bytes(original)
        self.service.write_text(json.dumps({"comments": [], "delay": True}))
        self.assertEqual(self.client("blue", *self.request)["status"], "uncertain")
        pending = path.read_bytes()
        self.authorize("blue", other_origin)
        calls = self.calls.read_bytes()
        second = self.client("blue", "identify")
        self.assertNotEqual(Path(second["file"]), path)
        self.assertEqual(second["template"]["scope"]["origin"], other_origin["origin"])
        self.assertEqual(second["template"]["pending"], {})
        self.assertEqual(self.client("blue", "reconcile")["status"], "held")
        self.assertEqual(self.client("blue", *self.request)["status"], "held")
        self.assertEqual(self.calls.read_bytes(), calls)
        self.assertEqual(path.read_bytes(), pending)
        self.authorize("blue", self.trust)
        self.authorize("new", self.trust)
        replacement = self.client("blue", "identify", home="new")
        move = ["transfer", "--writer", replacement["writer"]]
        self.assertEqual(self.client("blue", "revoke")["pending"], 1)
        self.assertEqual(self.client("blue", *move)["status"], "held")
        self.service.write_text(json.dumps({"comments": [json.loads(self.service.read_bytes())["accepted"]]}))
        self.assertEqual(self.client("blue", "reconcile")["status"], "confirmed")
        transfer = self.client("blue", *move)
        self.assertEqual(transfer["status"], "transferred")
        file = Path(replacement["file"])
        file.write_text(json.dumps(transfer["grant"]))
        file.chmod(0o600)
        fresh = ["send", "REQUEST", "op-2", "--timing", "later"]
        self.assertEqual(self.client("blue", *fresh)["status"], "held")
        self.assertEqual(self.client("blue", *fresh, home="new")["status"], "confirmed")
        self.assertEqual(len(self.posts()), 2)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class InstalledCoordinationTests(unittest.TestCase):
    """Exercise the installed script and both projections with no real forge on PATH."""

    def fixture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        repo = folder / "repo"
        (repo / ".agents").mkdir(parents=True)
        (repo / ".agents/delivery-views.json").write_text(json.dumps(
            {"forges": [{"name": "GitHub", "repository": "example/app"}]}))
        forge = Discussion()
        forge.add("REQUEST blue → red · op-1")
        comments = folder / "comments.json"
        comments.write_text(json.dumps(forge.visible))
        (folder / "python3").symlink_to(sys.executable)
        gh = folder / "gh"
        gh.write_text(r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
base = Path(__file__).parent
rows = json.loads((base / "comments.json").read_text())
method, endpoint = sys.argv[5:7]
with (base / "events").open("a") as stream:
    print(method, endpoint, file=stream)
if method == "POST":
    with (base / "posts").open("ab") as stream:
        stream.write(sys.stdin.buffer.read().strip() + b"\n")
    result = {"id": 2}
elif endpoint == "user":
    result = {"login": "shared"}
elif endpoint == "repos/example/app/issues/73":
    result = dict(html_url="https://github.com/example/app/issues/73", number=73,
                  comments=len(rows), updated_at="2026-12-02T10:12:34Z")
elif endpoint == "repos/example/app/issues/73/comments?per_page=100&page=1":
    result = rows
else:
    raise SystemExit(1)
print(json.dumps(result))
''')
        gh.chmod(0o700)
        return folder, repo, forge, comments

    def test_fresh_read_obeys_the_budget_installed_beside_the_command(self):
        folder, repo, forge, _ = self.fixture()
        entry = "skills/run-delivery/scripts/lead_coordination.py"
        path = folder / "fixture" / entry
        path.parent.mkdir(parents=True)
        shutil.copyfile(installed_release().generation / entry, path)
        sibling = folder / "fixture/skills/orchestrate-work/scripts/forge_budget.py"
        sibling.parent.mkdir(parents=True)
        sibling.write_text(r'''
from pathlib import Path
from types import SimpleNamespace
base = Path(__file__).resolve().parents[4]

def github_account(env):
    return env["GH_HOST"], "fixture"

class Budget:
    def __init__(self, host, account, *, environ):
        assert (host, account) == ("github.com", "fixture")
    def acquire(self, kind, deadline):
        with (base / "events").open("a") as stream:
            print("acquire", kind, file=stream)
        return SimpleNamespace(admitted=(base / "allow").exists())
    def report(self, *, status):
        with (base / "events").open("a") as stream:
            print("report", status, file=stream)
''')

        def read(code):
            result = subprocess.run([sys.executable, "-B", path, *LeadCoordinationTests.reverse, "read"],
                                    cwd=repo, capture_output=True, timeout=30,
                                    env={"PATH": str(folder), "HOME": str(folder / "home")})
            self.assertEqual(result.returncode, code, result)
            return json.loads(result.stdout)

        events = folder / "events"
        self.assertEqual(read(1)["status"], "uncertain")
        self.assertEqual(events.read_text().splitlines(), ["acquire review"])
        (folder / "allow").touch()
        view = read(0)
        self.assertEqual(view["status"], "complete")
        self.assertEqual(view["commentCount"], 1)
        self.assertEqual([m["body"] for m in view["messages"]], [forge.visible[0]["body"]])
        issue = "GET repos/example/app/issues/73"
        self.assertEqual(events.read_text().splitlines(), [
            "acquire review",
            "acquire review", issue, "report 200",
            "acquire review", issue + "/comments?per_page=100&page=1", "report 200",
            "acquire review", issue, "report 200",
        ])

    def test_exit_immediately_after_acceptance_keeps_the_exact_reservation_across_hosts(self):
        installed = installed_release()
        for profile in ("bootstrap", "core", "delivery-views", "run-delivery", "linear", "jira"):
            files = json.loads((ROOT / f"profiles/{profile}.json").read_text())["expectedFiles"]
            for name in ("references/lead-coordination.md", "scripts/lead_coordination.py"):
                self.assertEqual(f"skills/run-delivery/{name}" in files, profile in ("run-delivery", "jira", "linear"))
        folder, repo, forge, comments = self.fixture()
        # The child exits at the transport boundary, before the installed command gets its answer.
        interrupt = r'''
import os, runpy, subprocess, sys
transport = subprocess.run
def stop_after_acceptance(argv, **kw):
    result = transport(argv, **kw)
    if "POST" in argv and result.returncode == 0:
        os._exit(92)
    return result
subprocess.run = stop_after_acceptance
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
'''

        def invoke(host, *what, crash=False):
            path = installed.install / host / "skills/run-delivery/scripts/lead_coordination.py"
            self.assertEqual(path.resolve(), installed.generation / "skills/run-delivery/scripts/lead_coordination.py")
            result = subprocess.run([sys.executable, "-B", *(["-c", interrupt] if crash else []), path,
                                     *LeadCoordinationTests.reverse, *what], cwd=repo, capture_output=True,
                                    env={"PATH": str(folder), "HOME": str(folder / "home"),
                                         "GH_TOKEN": "controlled-fixture"}, timeout=30)
            if crash:
                self.assertEqual(result.returncode, 92, result)
                return
            output = json.loads(result.stdout)
            self.assertEqual(result.returncode == 0, output["status"] not in ("held", "uncertain"), result)
            return output

        self.assertEqual(invoke(".agents", *LeadCoordinationTests.landed)["status"], "held")
        self.assertFalse((folder / "posts").exists())
        identity = invoke(".agent-skills/current", "identify")
        grant = Path(identity["file"])
        grant.write_text(json.dumps(identity["template"]))
        grant.chmod(0o600)
        invoke(".agents", *LeadCoordinationTests.landed, crash=True)
        posts = folder / "posts"
        body = json.loads(posts.read_bytes())["body"]
        self.assertEqual(invoke(".claude", *LeadCoordinationTests.landed)["status"], "uncertain")
        altered = forge.add(body.replace("src/model.py", "src/changed.py"))
        comments.write_text(json.dumps(forge.visible))
        self.assertEqual(invoke(".agents", *LeadCoordinationTests.landed)["status"], "uncertain")
        altered["body"] = body
        comments.write_text(json.dumps(forge.visible))
        self.assertEqual(invoke(".claude", *LeadCoordinationTests.landed)["permalink"], altered["html_url"])
        for host in (".agents", ".claude"):
            self.assertEqual(invoke(host, "read")["requests"][0]["landings"][0]["commit"], "a" * 40)
        self.assertEqual(len(posts.read_bytes().splitlines()), 1)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class AdoptionExamplesTests(unittest.TestCase):
    """Execute the shipped setup examples with only the fixture's GitHub reader on PATH."""

    def setUp(self):
        from tests.test_run_delivery import GUIDE_BLOCK

        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = folder = Path(scratch.name).resolve()
        self.repo = repo = folder / "repo"
        sh("git", "init", "-q", repo)
        quieten(repo)
        for name in ("home", "tmp", "bin"):
            (folder / name).mkdir()
        self.env = dict(HOME=str(folder / "home"), TMPDIR=str(folder / "tmp"),
                        PATH=str(folder / "bin"), GIT_CONFIG_NOSYSTEM="1")
        (folder / "bin/python3").symlink_to(sys.executable)
        (folder / "bin/git").symlink_to(shutil.which("git"))
        installed = installed_release()
        relative = Path("skills/run-delivery/references/adopting.md")
        guide = (installed.generation / relative).read_text()
        self.assertEqual(guide, (ROOT / relative).read_text())
        for path in (".agent-skills/current", ".agents/skills", ".claude/skills"):
            (repo / path).parent.mkdir()
            (repo / path).symlink_to(installed.install / path)
        for root in (".agents", ".claude"):
            self.assertEqual((repo / root / relative).resolve(), installed.generation / relative)
        self.section = guide.partition("### Preview a strategy and check a handoff\n")[2].partition("\n## 4.")[0]
        blocks = list(GUIDE_BLOCK.finditer(self.section))
        self.assertEqual([block["kind"] for block in blocks], ["repo", "outline", "repo", "outline"])
        self.default, self.explicit, self.demo, self.read = [block["body"] for block in blocks]

    def test_limits_and_recovery_stay_near_the_examples(self):
        prose = " ".join(self.section.split())
        for phrase in ("Changing a preference grants no authority", "Only the trusted originating lead",
                       "financial risk raises the minimum to `advanced`, so both strategies recommend `sample-careful`",
                       "Guided requires strategy acceptance and integration approval",
                       "Thorough adds independent review to the required tests",
                       "`delivery-strategy/balance.json` under the private Git common directory "
                       "(directories `0700`, files `0600`)",
                       "Never copy these sample grants into a live checkout", "unconfirmed-inheritance",
                       "Ten comments can yield eight routed `messages`", "a program name is self-declared",
                       "Find the matching `reply` permalink", "An ACK confirms timing only",
                       "Leave sending disabled", "preconfigured GitHub CLI environment",
                       "privately trusted", "forge.argv", "coordinationArgv", "without trying another provider",
                       "Silence or an incomplete read leaves the answer unknown"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prose)
        policy = ".agent-skills/current/skills/compound-delivery-kernel/references/model-policy.md"
        self.assertIn(policy, prose)
        self.assertIn("### Supply private facts", (self.repo / policy).read_text())
        self.assertIn("](lead-coordination.md)", prose)
        self.assertTrue((installed_release().generation / "skills/run-delivery/references/lead-coordination.md").is_file())
        self.assertIn('{"codex": ".agents", "claude-code": ".claude"}', self.demo)
        self.assertIn('Path(root, "skills/compound-delivery-kernel/scripts/delivery_strategy.py")', self.demo)
        self.assertIn('print(role["host"]', self.demo)
        for command in (self.default, self.explicit, self.read):
            self.assertIn("python3 -B .agent-skills/current/skills/", command)

    def example(self, body, projection=".agent-skills/current", *, code=0):
        command = body.replace(".agent-skills/current/", projection + "/")
        result = subprocess.run(["/bin/sh", "-ec", command], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result)
        return result.stdout.splitlines() if body == self.demo else json.loads(result.stdout)

    def snapshot(self):
        return {p: p.read_bytes() for place in ("repo", "home", "tmp")
                for p in (self.folder / place).rglob("*") if p.is_file()}

    def test_clean_defaults_and_disposable_previews_preserve_other_work(self):
        before = self.snapshot()
        for projection in (".agent-skills/current", ".agents", ".claude"):
            default = self.example(self.default, projection)
            self.assertEqual((default["mode"], default["status"], default["execution"]), ("off", "inherited", "inherited"))
            self.assertEqual(default["unknown"], ["cost", "effort", "model", "notification"])
            explicit = self.example(self.explicit, projection, code=1)
            self.assertEqual(explicit["status"], "held")
            self.assertTrue(any(issue.startswith("facts:") for issue in explicit["issues"]))
            self.assertEqual(explicit["choices"], {
                key: {"value": value, "source": "delivery"} for key, value in
                (("intelligence", "economy"), ("autonomy", "guided"), ("assurance", "thorough"))})
            for proposal in (default, explicit):
                self.assertEqual(proposal["roles"], [])
                self.assertFalse(any(item["eligible"] for item in proposal["decisions"].values()))
        self.assertEqual(self.example(self.demo), [
            f"{host} observe inherited {choice} advanced sample-careful checks {checks} needs {approvals} "
            "unknown ['cost', 'effort', 'model', 'notification']"
            for host in ("codex", "claude-code")
            for choice, checks, approvals in (("balanced", ["tests"], ["strategy", "assignment"]),
                                               ("economy", ["tests", "independent"], ["strategy"]))])
        self.assertEqual(self.snapshot(), before)

    def test_verified_policy_and_missing_controls_give_different_advice(self):
        data = json.loads((ROOT / "tests/fixtures/model-selection/strategy.json").read_text())
        data["model"]["mode"] = "observe"
        for name in ("model", "strategy"):
            path = ".agents/model-policy.json" if name == "model" else ".agents/delivery-strategy.json"
            (self.repo / path).write_text(json.dumps(data[name]))
        commit(self.repo, "Trusted example")
        common = self.repo / ".git"
        for name in ("model-selection", "delivery-strategy"):
            (common / name).mkdir(mode=0o700)
        head = sh("git", "rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        source = common / "model-selection/source.json"
        source.write_text(json.dumps({"commit": head}))
        source.chmod(0o600)
        facts = data["credit"]["facts"]
        path = common / "delivery-strategy/balance.json"
        for projection, host in ((".agents", "codex"), (".claude", "claude-code")):
            for control in (False, True):
                facts["live"][0].update(host=host, modelControl=control, effortControl=control)
                path.write_text(json.dumps(facts))
                path.chmod(0o600)
                before = self.snapshot()
                preview = self.example(self.explicit, projection, code=0 if control else 1)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual((preview["mode"], preview["execution"]), ("observe", "inherited"))
                role, = preview["roles"]
                if not control:
                    self.assertEqual((preview["status"], role["status"]), ("held", "handoff"))
                    self.assertIn("unconfirmed-inheritance", role["rejected"])
                    self.assertNotIn("model", role)
                    continue
                self.assertEqual(preview["status"], "eligible")
                self.assertEqual((role["host"], role["floor"], role["model"], role["effort"], role["reason"]),
                                 (host, "advanced", "sample-careful", "deep", "required-minimum"))
                self.assertEqual(preview["decisions"]["assignment"]["missing"], ["strategy"])
                self.assertEqual(preview["decisions"]["integration"]["missing"],
                                 ["strategy", "integration", "tests", "smoke", "independent"])

    def test_read_both_directions_and_distinguish_thread_size_from_receipts(self):
        forge = Discussion()
        for n in range(1, 5):
            forge.add(f"REQUEST blue → red · credit-{n}", "alex")
            forge.add(f"ACK red → blue · credit-{n}", "sam")
        forge.add("Ordinary discussion", "sam")
        forge.add("CONFLICT red → blue · credit-1", "stranger")
        # The shared forge budget keeps its ledger and lock in the machine folder: keep them out of the repository.
        self.env["AGENT_SKILLS_MACHINE_DIR"] = str(self.folder / "machine")
        gh = self.folder / "bin/gh"
        gh.write_text(r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
base = Path(__file__).parent
with (base / "calls").open("a") as log:
    print(*sys.argv[1:], file=log)
print(json.dumps(json.loads((base / "responses").read_text())[sys.argv[-1]]))
''')
        gh.chmod(0o700)
        responses = gh.with_name("responses")
        responses.write_text(json.dumps({
            forge.endpoint: dict(html_url=forge.link, number=73, comments=10, updated_at="2026-12-02T10:12:34Z"),
            forge.endpoint + "/comments?per_page=100&page=1": forge.visible}))
        self.assertEqual(self.example(self.read, code=1)["status"], "held")
        self.assertFalse(gh.with_name("calls").exists())
        (self.repo / ".agents/run-delivery.json").write_text(json.dumps(
            {"schemaVersion": "delivery-flow/1", "forge": {"adapter": "github", "repository": "example/app"}}))
        before = self.snapshot()
        reverse_pair, = re.findall(r"`(--lead [^\s`]+ --peer [^\s`]+)`", self.section)
        self.assertEqual(reverse_pair, "--lead red=sam --peer blue=alex")
        reverse = self.read.replace("--lead blue=alex --peer red=sam", reverse_pair)
        self.assertNotEqual(reverse, self.read)
        for command, root in ((self.read, ".agent-skills/current"), (self.read, ".agents"), (reverse, ".claude")):
            result = self.example(command, root)
            self.assertEqual((result["status"], result["commentCount"], len(result["messages"]), len(result["requests"])),
                             ("complete", 10, 8, 4))
            first = result["requests"][0]
            self.assertEqual((first["request"], first["timing"]), ("credit-1", "acknowledged"))
            self.assertEqual((first["permalink"], first["reply"]), tuple(row["html_url"] for row in forge.visible[:2]))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(gh.with_name("calls").read_text().splitlines(),
                         ["api --hostname github.com --method GET " + forge.endpoint + suffix
                          for suffix in ("", "/comments?per_page=100&page=1", "")] * 3)


if __name__ == "__main__":
    unittest.main()
