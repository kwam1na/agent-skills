"""`mutants`: each named mutant applied in a private copy of HEAD, the scoped check run there, and the copy restored, so
a story's specs are proved to kill them without the checkout it runs from ever changing.

The cases run the installed tool on the delivery fixture `tests/test_run_delivery.py` builds, from story checkouts of
its own, with a check that is one short Python command. One class builds the fixture once and keeps it; each case
works in a checkout of its own, on a story of its own where two would share a copy."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_run_delivery import (POSIX_ONLY, Fixture, case_machine, commit, group_alive, installed_release,
                                     kept_fixture, setup_delivery, sh)

RUN_QUIETLY = True

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_NOTE_WORDS = ("declined", "not filed", "surviving mutant")

CALC = "def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return a * 2\n"
# The scoped check: add is pinned, and double only by type, so a mutant in double's arithmetic survives.
CHECK = [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); import calc; "
         "sys.exit(0 if calc.add(2, 3) == 5 and isinstance(calc.double(2), int) else 1)"]
# The fixture's generated digests: lock.json holds the sha256 of src/listed.txt, which the regenerator rewrites, and
# the verifier fails on a stale digest before its own assertion, which only reads the file's first word.
REGEN = ("import hashlib, json, pathlib, sys\n"
         "text = pathlib.Path('src/listed.txt').read_bytes()\n"
         "if b'BREAK' in text:\n"
         "    sys.exit('the regenerator refuses this file')\n"
         "pathlib.Path('lock.json').write_text(json.dumps({'src/listed.txt': hashlib.sha256(text).hexdigest()}) + '\\n')\n")
VERIFY = [sys.executable, "-c",
          "import hashlib, json, pathlib, sys; text = pathlib.Path('src/listed.txt').read_bytes(); "
          "lock = json.loads(pathlib.Path('lock.json').read_text()); "
          "lock['src/listed.txt'] == hashlib.sha256(text).hexdigest() or sys.exit('source_validation: stale digest'); "
          "sys.exit(0 if text.split()[0] == b'listed' else 1)"]
LISTED = "listed one\n"


def lock_text() -> str:
    return json.dumps({"src/listed.txt": hashlib.sha256(LISTED.encode()).hexdigest()}) + "\n"


def build() -> Fixture:
    """The fixture delivery, its binding declaring the lock's regenerator and an environment, on the base."""
    release = installed_release()
    fx = Fixture(release.generation, release.receipt)
    m = fx.main
    setup_delivery(fx)
    (m / ".agents/orchestration.json").write_text(json.dumps({
        "base": {"remote": "origin", "ref": "feature/FX-1"}, "checkTimeoutSeconds": 600,
        "state": {"forgeSnapshot": {"argv": ["true"]}},
        "environment": {"PYTHONDONTWRITEBYTECODE": "1", "MUTANTS_FIXTURE_ENV": "from-binding"},
        "regenerable": {"paths": ["lock.json"], "regenerators": [[sys.executable, "-B", "tools/regen.py"]],
                        "listings": [{"path": "lock.json", "argv": [sys.executable, "-c", "print('[\"src/listed.txt\"]')"]}]},
    }, indent=2) + "\n")
    (m / "src/calc.py").write_text(CALC)
    (m / "src/listed.txt").write_text(LISTED)
    (m / "lock.json").write_text(lock_text())
    (m / "tools/regen.py").write_text(REGEN)
    (m / "src/link.py").symlink_to("calc.py")
    commit(m, "FX-1: the mutants fixture")
    sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
    return fx


def snapshot(checkout: Path) -> dict:
    """HEAD, the index, and every tracked and untracked file's bytes: what a run must leave as it found it."""
    git = lambda *a: sh("git", *a, cwd=checkout).stdout  # noqa: E731
    # Settle the index's stat cache first: a restored fixture's files are newer than it, and the status below would
    # rewrite it between two snapshots of an unchanged checkout.
    git("update-index", "-q", "--refresh")
    files = git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
    return {"head": git("rev-parse", "HEAD"), "index": (checkout / git("rev-parse", "--git-path", "index").strip()).read_bytes(),
            "status": git("status", "--porcelain", "--untracked-files=all"),
            "files": {name: (checkout / name).read_bytes() if not (checkout / name).is_symlink()
                      else os.readlink(checkout / name) for name in files if name}}


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class MutantsTests(unittest.TestCase):

    def setUp(self) -> None:
        self.fx = kept_fixture(self, build)
        self.ledger = case_machine(self.fx, 8)

    def checkout(self, name: str) -> Path:
        """A story checkout of the case's own, on a branch from the base."""
        path = self.fx.tmp / "cases" / name
        sh("git", "fetch", "-q", "origin", cwd=self.fx.main)
        sh("git", "worktree", "add", "-q", "--no-track", "-b", f"case/{name}", path, "origin/feature/FX-1", cwd=self.fx.main)
        return path

    def mutants_file(self, entries: list) -> Path:
        path = Path(tempfile.mkdtemp(dir=self.fx.tmp)) / "mutants.json"
        path.write_text(json.dumps(entries))
        return path

    def mutants(self, checkout: Path, entries, *flags, check=CHECK, key="FX-2", name="run") -> tuple[int, str]:
        listed = entries if isinstance(entries, Path) else self.mutants_file(entries)
        return self.fx.flow("mutants", key, name, "--mutants", listed, *flags, "--", *check, cwd=checkout)

    def record(self, checkout: Path, key: str = "FX-2", name: str = "run") -> dict:
        return json.loads((checkout / f".orchestration/review/{key}/mutants/{name}.json").read_text())

    def copy(self, checkout: Path, key: str = "FX-2") -> Path:
        return checkout / ".orchestration/mutants" / key

    def assert_copy_clean(self, checkout: Path, key: str = "FX-2") -> None:
        copy = self.copy(checkout, key)
        self.assertEqual(sh("git", "status", "--porcelain", "--untracked-files=all", cwd=copy).stdout, "")
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=copy).stdout, sh("git", "rev-parse", "HEAD", cwd=checkout).stdout)

    def test_one_killed_and_one_survived_with_each_exit_and_the_checkout_untouched(self) -> None:
        wt = self.checkout("two")
        (wt / "out").mkdir()
        (wt / "out/ignored.txt").write_text("git ignores this folder\n")
        before = snapshot(wt)
        # The check passes only with the binding's environment, the baseline included: a name only the fixture's
        # binding supplies, which no runner's environment carries in.
        check = [*CHECK[:2], "import os, sys; os.environ.get('MUTANTS_FIXTURE_ENV') == 'from-binding' or sys.exit(9); "
                 + CHECK[2]]
        code, out = self.mutants(wt, [{"id": "add-sub", "file": "src/calc.py", "find": "a + b", "replace": "a - b"},
                                      {"file": "src/calc.py", "find": "a * 2", "replace": "a * 3"}], check=check)
        self.assertEqual(code, 1, out)
        self.assertEqual(snapshot(wt), before)
        self.assertEqual((wt / "out/ignored.txt").read_text(), "git ignores this folder\n")
        record = self.record(wt)
        self.assertEqual([(m["id"], m["result"], m["exit"]) for m in record["mutants"]],
                         [("add-sub", "killed", 1), ("m2", "survived", 0)])
        self.assertTrue(all(isinstance(m["seconds"], float) for m in record["mutants"]))
        self.assertEqual((record["finished"], record["interrupted"], record["baseline"]["exit"]), (True, False, 0))
        self.assertEqual(record["head"], before["head"].strip())
        self.assertEqual(record["counts"], {"killed": 1, "survived": 1, "not applied": 0, "not judged": 0})
        last = out.strip().splitlines()[-1]
        path = (wt / ".orchestration/review/FX-2/mutants/run.json").resolve()
        self.assertIn(f"record {path} sha256 {hashlib.sha256(path.read_bytes()).hexdigest()}", last)
        self.assertIn("1 killed, 1 survived, 0 not applied, 0 not judged", last)
        self.assertEqual([word for word in EVIDENCE_NOTE_WORDS if word in out.lower()], [])
        self.assert_copy_clean(wt)
        # The run claimed its own slot, under its label.
        self.assertIn(("run", "mutants FX-2 run"), [(e.get("kind"), e.get("subject")) for e in self.ledger.read_history()
                                                    if e.get("event") == "admitted"])
        # Every mutant killed exits 0, and a commit since the last run brings the copy to the new HEAD, with --out
        # writing the record where it says and not under the review folder.
        (wt / "src/calc.py").write_text(CALC.replace("return a * 2", "return a * 2  # doubled"))
        commit(wt, "a comment")
        out_path = self.fx.tmp / "elsewhere" / "kills.json"
        code, out = self.mutants(wt, [{"file": "src/calc.py", "find": "a + b", "replace": "a * b"}], "--out", out_path,
                                 name="kills")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out_path.read_text())["head"], sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip())
        self.assertFalse((wt / ".orchestration/review/FX-2/mutants/kills.json").exists())
        self.assert_copy_clean(wt)

    def test_usage_errors_and_refusals_write_no_copy_or_record(self) -> None:
        wt = self.checkout("usage")
        code, out = self.mutants(wt, [])
        self.assertEqual(code, 2, out)
        self.assertIn("at least one", out)
        code, out = self.mutants(wt, [{"file": "src/calc.py", "find": "a"}])
        self.assertEqual(code, 2, out)
        one = {"file": "src/calc.py", "find": "a + b", "replace": "a - b"}
        for said, (entries, flags, check, name) in {
            "names an id twice": ([{**one, "id": "x"}, {**one, "id": "x"}], (), CHECK, "run"),
            "--timeout must be more than zero": ([one], ("--timeout", "0"), CHECK, "run"),
            "lowercase letters, digits and dashes": ([one], (), CHECK, "Run_1"),
            "give the check to run after --": ([one], (), [], "run"),
        }.items():
            with self.subTest(said):
                code, out = self.mutants(wt, entries, *flags, check=check, name=name)
                self.assertEqual(code, 2, out)
                self.assertIn(said, out)
        self.assertFalse((wt / ".orchestration/mutants").exists())
        self.assertFalse((wt / ".orchestration/review/FX-2/mutants").exists())
        # Uncommitted changes are refused before anything is made.
        (wt / "src/calc.py").write_text(CALC + "# edited\n")
        code, out = self.mutants(wt, [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}])
        self.assertEqual(code, 2, out)
        self.assertIn("uncommitted or untracked", out)
        self.assertFalse((wt / ".orchestration/mutants").exists())
        sh("git", "checkout", "--", "src/calc.py", cwd=wt)
        # A check that fails with no mutant is refused, and no mutant is judged.
        code, out = self.mutants(wt, [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}],
                                 check=[sys.executable, "-c", "raise SystemExit(4)"])
        self.assertEqual(code, 2, out)
        self.assertIn("fails (exit 4) with no mutant applied", out)
        self.assertFalse((wt / ".orchestration/review/FX-2/mutants/run.json").exists())

    def test_a_mutant_that_does_not_apply_is_never_killed_and_the_check_never_runs_for_it(self) -> None:
        wt = self.checkout("unapplied")
        before = snapshot(wt)
        counted = self.fx.tmp / "check-runs.txt"
        check = [sys.executable, "-c", f"open({str(counted)!r}, 'a').write('run\\n')"]
        code, out = self.mutants(wt, [
            {"id": "missing", "file": "src/calc.py", "find": "a / b", "replace": "a"},
            {"id": "twice", "file": "src/calc.py", "find": "return", "replace": "yield"},
            {"id": "overlapping", "file": "src/calc.py", "find": "\n\n", "replace": "\n"},
            {"id": "same", "file": "src/calc.py", "find": "a + b", "replace": "a + b"},
            {"id": "outside", "file": "../outside.py", "find": "x", "replace": "y"},
            {"id": "link", "file": "src/link.py", "find": "a + b", "replace": "a - b"},
            {"id": "untracked", "file": "src/none.py", "find": "x", "replace": "y"},
        ], check=check)
        self.assertEqual(code, 1, out)
        reasons = {m["id"]: (m["result"], m["reason"]) for m in self.record(wt)["mutants"]}
        self.assertEqual({result for result, _ in reasons.values()}, {"not applied"})
        self.assertIn("doesn't match", reasons["missing"][1])
        self.assertIn("matches 2 times", reasons["twice"][1])
        self.assertIn("matches 2 times", reasons["overlapping"][1])  # the blank lines between two functions
        self.assertIn("same as find", reasons["same"][1])
        self.assertIn("outside the checkout", reasons["outside"][1])
        self.assertIn("a symlink", reasons["link"][1])
        self.assertIn("isn't a tracked file", reasons["untracked"][1])
        self.assertEqual(counted.read_text(), "run\n")  # the baseline alone
        self.assertEqual(snapshot(wt), before)

    def test_a_timeout_is_not_judged_and_its_processes_are_gone(self) -> None:
        wt = self.checkout("timeout")
        pids = self.fx.tmp / "timeout-pids.txt"
        # With no mutant the check passes at once; with one it starts a child and both outlast the timeout.
        check = [sys.executable, "-c",
                 "import os, subprocess, sys, time; src = open('src/calc.py').read(); "
                 "'a - b' in src or sys.exit(0); "
                 f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                 f"open({str(pids)!r}, 'w').write(f'{{os.getpgid(0)}}\\n'); time.sleep(60)"]
        code, out = self.mutants(wt, [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}], "--timeout", "3",
                                 check=check)
        self.assertEqual(code, 1, out)
        mutant = self.record(wt)["mutants"][0]
        self.assertEqual(mutant["result"], "not judged")
        self.assertIn("ran past --timeout 3s", mutant["reason"])
        group = int(pids.read_text())
        deadline = time.monotonic() + 10
        while group_alive(group) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(group_alive(group))
        self.assert_copy_clean(wt)

    def test_a_check_that_writes_edits_or_commits_leaves_the_next_mutant_a_clean_copy_at_head(self) -> None:
        wt = self.checkout("dirty")
        seen = self.fx.tmp / "dirty-seen.txt"
        # Each mutant run records what it found, then writes an untracked file, edits a tracked one and, for the
        # second mutant, commits in the copy, so the restore alone would leave it off HEAD's tree.
        check = [sys.executable, "-c",
                 "import pathlib, subprocess, sys; src = pathlib.Path('src/calc.py').read_text(); "
                 "'a + b' in src and sys.exit(0); "
                 "state = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all'], capture_output=True, text=True).stdout; "
                 "head = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout; "
                 f"open({str(seen)!r}, 'a').write(repr((state, head)) + '\\n'); "
                 "pathlib.Path('left.txt').write_text('x'); pathlib.Path('src/app.txt').write_text('edited'); "
                 "'a * b' in src and subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'in the copy'], check=True); "
                 "sys.exit(1)"]
        head = sh("git", "rev-parse", "HEAD", cwd=wt).stdout
        code, out = self.mutants(wt, [{"id": "one", "file": "src/calc.py", "find": "a + b", "replace": "a - b"},
                                      {"id": "two", "file": "src/calc.py", "find": "a + b", "replace": "a * b"},
                                      {"id": "three", "file": "src/calc.py", "find": "a + b", "replace": "a ** b"}],
                                 check=check)
        self.assertEqual(code, 0, out)
        runs = [eval(line) for line in seen.read_text().splitlines()]  # noqa: S307 - the case's own repr lines
        self.assertEqual([state for state, _ in runs], [" M src/calc.py\n"] * 3)
        self.assertEqual([at for _, at in runs], [head] * 3)
        self.assert_copy_clean(wt)

    def test_regenerators_keep_the_digests_in_step_so_the_assertion_judges(self) -> None:
        wt = self.checkout("regen")
        lock = (wt / "lock.json").read_bytes()
        planted = [{"id": "word", "file": "src/listed.txt", "find": "one", "replace": "two"}]
        code, out = self.mutants(wt, planted, check=VERIFY, name="regen")
        self.assertEqual(code, 1, out)
        record = self.record(wt, name="regen")
        self.assertEqual(record["mutants"][0]["result"], "survived")
        self.assertEqual(record["regenerated"]["ran"], True)
        self.assertEqual((wt / "lock.json").read_bytes(), lock)
        code, out = self.mutants(wt, planted, "--no-regenerate", check=VERIFY, name="stale")
        self.assertEqual(code, 0, out)
        record = self.record(wt, name="stale")
        self.assertEqual(record["mutants"][0]["result"], "killed")
        self.assertEqual((record["regenerated"]["ran"], record["regenerated"]["noRegenerate"]), (False, True))
        # A regenerator that fails judges nothing.
        code, out = self.mutants(wt, [{"file": "src/listed.txt", "find": "one", "replace": "BREAK"}], check=VERIFY,
                                 name="broken")
        self.assertEqual(code, 1, out)
        mutant = self.record(wt, name="broken")["mutants"][0]
        self.assertEqual(mutant["result"], "not judged")
        self.assertIn("the regenerator", mutant["reason"])
        self.assertEqual((wt / "lock.json").read_bytes(), lock)
        self.assert_copy_clean(wt)

    def started(self, checkout: Path, entries: list, check: list[str], key: str) -> subprocess.Popen:
        listed = self.mutants_file(entries)
        # SIGINT at its default, as a terminal gives it: a run started from a background job inherits it ignored.
        proc = subprocess.Popen([sys.executable, "-B", str(self.fx.tool), "mutants", key, "run", "--mutants", str(listed),
                                 "--", *check], cwd=checkout, env=self.fx.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc: subprocess.Popen) -> None:
        """Stop a run the case started, by its pid, if a failed assertion left it running."""
        if proc.poll() is None:
            proc.kill()
        proc.communicate()

    def slow_check(self, marker: Path) -> list[str]:
        """Passes at once with no mutant; with one, says so in `marker` with its group and sleeps."""
        return [sys.executable, "-c",
                "import os, sys, time; 'a + b' in open('src/calc.py').read() and sys.exit(0); "
                f"open({str(marker)!r}, 'w').write(str(os.getpgid(0))); time.sleep(120)"]

    def wait_for(self, path: Path, proc: subprocess.Popen) -> int:
        """The group the slow check wrote to `path` once a mutant applied, failing with the run's output if it ended
        first."""
        deadline = time.monotonic() + 120
        while not (path.exists() and path.read_text()) and time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"the run ended (exit {proc.returncode}) before its check started: {proc.communicate()[0]}")
            time.sleep(0.1)
        return int(path.read_text())

    def test_an_interrupted_run_stops_its_check_restores_the_copy_and_leaves_an_unfinished_record(self) -> None:
        for number, key in ((signal.SIGINT, "FX-2"), (signal.SIGTERM, "FX-3")):
            with self.subTest(signal=number.name):
                wt = self.checkout(f"interrupt-{number.name.lower()}")
                before = snapshot(wt)
                marker = self.fx.tmp / f"{number.name}.pgid"
                proc = self.started(wt, [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"},
                                         {"file": "src/calc.py", "find": "a * 2", "replace": "a * 3"}],
                                    self.slow_check(marker), key)
                group = self.wait_for(marker, proc)
                self.addCleanup(lambda g=group: group_alive(g) and os.killpg(g, signal.SIGKILL))
                proc.send_signal(number)
                out, _ = proc.communicate(timeout=60)
                self.assertEqual(proc.returncode, 130, out)
                self.assertFalse(group_alive(group))
                record = self.record(wt, key)
                self.assertEqual((record["finished"], record["interrupted"]), (False, True))
                self.assertEqual([m["result"] for m in record["mutants"]], ["not judged", "not judged"])
                self.assert_copy_clean(wt, key)
                self.assertEqual(snapshot(wt), before)

    def test_after_a_kill_the_next_run_takes_the_lock_resets_the_copy_and_judges(self) -> None:
        wt = self.checkout("killed")
        before = snapshot(wt)
        marker = self.fx.tmp / "killed.pgid"
        entries = [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}]
        # The first mutant leaves `a + b`, so the slow check judges it at once; the second keeps it running.
        quick = {"id": "quick", "file": "src/calc.py", "find": "a * 2", "replace": "a * 3"}
        proc = self.started(wt, [quick, *entries], self.slow_check(marker), "FX-2")
        group = self.wait_for(marker, proc)
        # While it holds the copy, a second run is refused, naming the holder.
        code, out = self.mutants(wt, entries)
        self.assertEqual(code, 2, out)
        self.assertIn(f"pid {proc.pid}", out)
        os.kill(proc.pid, signal.SIGKILL)
        proc.communicate(timeout=30)
        os.killpg(group, signal.SIGKILL)
        self.assertIn("a - b", (self.copy(wt) / "src/calc.py").read_text())  # left half-applied
        # The record, written after each mutant, holds what the killed run judged and claims nothing more.
        record = self.record(wt)
        self.assertEqual((record["finished"], record["interrupted"]), (False, False))
        self.assertEqual([(m["id"], m["result"]) for m in record["mutants"]], [("quick", "survived")])
        code, out = self.mutants(wt, entries)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.record(wt)["mutants"][0]["result"], "killed")
        self.assert_copy_clean(wt)
        self.assertEqual(snapshot(wt), before)

    def test_run_from_a_lens_checkout_the_record_is_at_out_and_the_checkout_is_untouched(self) -> None:
        wt = self.checkout("lens-lane")
        lens = wt / ".orchestration/lens/FX-2-tests"
        sh("git", "worktree", "add", "-q", "--detach", lens, "HEAD", cwd=wt)
        before = snapshot(lens)
        result = self.fx.tmp / "results" / "r1-tests.json"
        out_path = result.with_name("r1-tests.mutants.json")
        code, out = self.mutants(lens, [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}], "--out", out_path)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out_path.read_text())["counts"]["killed"], 1)
        self.assertEqual(snapshot(lens), before)

    def integration_round(self, kind: str, n: int = 1, subject: str = "FX-1", **data) -> None:
        """The record with an integration step, and `kind` journalled for round n under `subject`, the delivery's key by
        default, with the facts `lead-integrate review-prepare` and `review-reduce` journal."""
        tool = [sys.executable, "-B", self.fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                "--dir", self.fx.tmp / "record"]
        state = self.fx.tmp / "record/state.json"
        if not state.exists():
            sh(*tool, "init", "--headline", "FX-1")
            doc = json.loads(state.read_text())
            doc["meta"]["integration"] = {"base": "feature/FX-1", "target": "main", "remote": "origin"}
            state.write_text(json.dumps(doc, indent=2) + "\n")
        head = sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()
        facts = ({"round": n, "head": head, "lenses": ["lens.adversarial-testing"], "restart": False} if kind == "review.started"
                 else {"round": n, "head": head, "startedAt": "2026-01-01T00:00:00Z", "finishedAt": "2026-01-01T00:01:00Z",
                       "verdicts": {"lens.adversarial-testing": "approve"}, "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 0}})
        sh(*tool, "journal", "--kind", kind, "--subject", subject, "--data", json.dumps({**facts, **data}))

    def test_the_delivery_s_key_runs_while_an_integration_round_is_prepared_in_the_lead_s_and_a_lens_s_checkout(self):
        lead = self.fx.main
        lens = lead / ".orchestration/lens/FX-1-integration-tests"
        sh("git", "worktree", "add", "-q", "--detach", lens, "HEAD", cwd=lead)
        one = [{"file": "src/calc.py", "find": "a + b", "replace": "a - b"}]
        integration = lead / ".orchestration/review/FX-1/integration"

        def refused(checkout: Path, said: str) -> None:
            copy = checkout / ".orchestration/mutants/FX-1"
            had = copy.exists() and sh("git", "rev-parse", "HEAD", cwd=copy).stdout
            code, out = self.mutants(checkout, one, key="FX-1", name="refused")
            self.assertEqual(code, 2, out)
            self.assertIn("FX-1 is the delivery's key, which mutants takes only while an integration review round is "
                          "prepared", out)
            self.assertIn(said, out)
            self.assertEqual(copy.exists() and sh("git", "rev-parse", "HEAD", cwd=copy).stdout, had)
            self.assertFalse((checkout / ".orchestration/review/FX-1/integration/mutants/refused.json").exists())

        # No integration step, then a step with no round prepared: refused in either checkout, nothing written.
        for checkout in (lead, lens):
            refused(checkout, "the record has no integration step")
        self.integration_round("review.started", restart=False)
        self.integration_round("review.round")
        for checkout in (lead, lens):
            refused(checkout, "no integration round is prepared")
        # Round 2 prepared: the lead's checkout runs it under the delivery's key, its record in the integration review's
        # folder and its copy under the delivery's key.
        self.integration_round("review.started", 2)
        # A story's round of the same number, reduced, leaves the integration round prepared: only the delivery key's
        # entries count.
        self.integration_round("review.round", 2, subject="FX-2")
        before = snapshot(lead)
        code, out = self.mutants(lead, one, key="FX-1")
        self.assertEqual(code, 0, out)
        record = json.loads((integration / "mutants/run.json").read_text())
        self.assertEqual((record["key"], record["counts"]["killed"]), ("FX-1", 1))
        self.assertFalse((lead / ".orchestration/review/FX-1/mutants").exists())
        self.assertEqual(snapshot(lead), before)
        self.assert_copy_clean(lead, key="FX-1")
        # Restarted, it is the same round, and a lens's checkout runs it with --out beside its result, untouched.
        self.integration_round("review.started", 2, restart=True)
        before = snapshot(lens)
        out_path = integration / "result-r2-tests.mutants.json"
        code, out = self.mutants(lens, one, "--out", out_path, key="FX-1", name="lens")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out_path.read_text())["counts"]["killed"], 1)
        self.assertEqual(snapshot(lens), before)
        self.assert_copy_clean(lens, key="FX-1")
        # Once round 2 is reduced, the key is refused again, and the round's records stay as they were.
        self.integration_round("review.round", 2)
        # A story's round started since prepares no integration round.
        self.integration_round("review.started", 3, subject="FX-2")
        kept = {path: path.read_bytes() for path in (integration / "mutants/run.json", out_path)}
        for checkout in (lead, lens):
            refused(checkout, "no integration round is prepared")
        self.assertEqual({path: path.read_bytes() for path in kept}, kept)

    def test_the_review_contexts_seed_names_the_command(self) -> None:
        source = (ROOT / "skills/run-delivery/scripts/run_delivery.py").read_text(encoding="utf-8")
        self.assertIn("(run_delivery.py gate), mutants tried (run_delivery.py mutants), and known limits.", source)

    def test_the_mutants_row_says_when_the_delivery_s_key_is_taken(self) -> None:
        skill = (ROOT / "skills/run-delivery/SKILL.md").read_text(encoding="utf-8")
        row = next(line for line in skill.splitlines() if line.startswith("| Lane or lens | `mutants <key>"))
        self.assertIn("The delivery's own key is taken, in any checkout, a lens's included, while an integration review "
                      "round is prepared: the delivery key's latest `review.started` has no `review.round` journalled for "
                      "its round, a restart being the same round.", row)


if __name__ == "__main__":
    unittest.main()
