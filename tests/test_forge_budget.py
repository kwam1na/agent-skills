"""One forge rate budget per account per machine: admission, reserves, order, backoff, keys and what it shows.

Every rule runs in-process on a fake clock against a machine directory of the test's own; one class runs two real
children against a local fixture forge.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_skills


PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
SCRIPTS = PRODUCT_ROOT / "skills/orchestrate-work/scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


forge_budget = _load("forge_budget", SCRIPTS / "forge_budget.py")
TOKEN = "budget-sentinel-token-5c1e"
OTHER = "budget-other-token-9d2a"
T0 = 1_800_000_000.0


class FakeClock:
    def __init__(self, now: float = T0) -> None:
        self.now = now
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class BudgetCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.machine = Path(temporary.name) / "machine"
        self.clock = FakeClock()

    def budget(self, credential: str | None = TOKEN, host: str = "github.com", clock: FakeClock | None = None):
        clock = clock or self.clock
        return forge_budget.Budget(host, credential, directory=self.machine, clock=clock, sleep=clock.sleep)

    def document(self, budget) -> dict:
        return json.loads(budget.path.read_text(encoding="utf-8"))

    def call(self, budget, kind: str = "merge", wait: float = 60.0, status: int | None = 200,
             headers: dict | None = None):
        """One call: admitted within `wait`, then reported at once (status None leaves it unreported)."""
        admission = budget.acquire(kind, self.clock() + wait)
        if admission.admitted and status is not None:
            budget.report(status=status, headers=headers or {})
        return admission


class AdmissionTests(BudgetCase):
    def test_a_set_budget_counts_a_call_from_its_admission_until_a_window_after_its_report(self) -> None:
        budget = self.budget()
        budget.set_budget(5, 10)
        first = budget.acquire("merge", self.clock() + 60)
        self.assertTrue(first.admitted)
        self.clock.now += 3  # the forge answers the first call 3 seconds after its admission
        budget.report(status=200, headers={})
        for _ in range(4):
            self.assertTrue(self.call(budget, wait=0).admitted)
        # The sixth waits until the first leaves the window: 10 seconds after its report, not its admission.
        self.clock.now = T0 + 12.5
        self.assertFalse(self.call(budget, wait=0).admitted, "the first call left the window at its admission")
        sixth = budget.acquire("merge", T0 + 60)
        self.assertTrue(sixth.admitted)
        self.assertEqual(self.clock(), T0 + 13)

    def test_a_call_admitted_and_not_yet_reported_counts(self) -> None:
        budget = self.budget()
        budget.set_budget(2, 10)
        self.assertTrue(self.call(budget, status=None).admitted)
        self.assertTrue(self.call(budget, status=None).admitted)
        held = budget.acquire("merge", self.clock() + 1)
        self.assertFalse(held.admitted)
        self.assertIn("2 of its 2 calls in 10s", held.why)

    def test_a_call_never_reported_leaves_the_window_its_wait_bound_after_its_admission(self) -> None:
        wait = 30.0
        budget = self.budget()
        budget.set_budget(1, 10)
        self.assertTrue(self.call(budget, wait=wait, status=None).admitted)  # its caller died before the answer
        other = self.budget(clock=self.clock)
        self.clock.now = T0 + 10 + wait - 1
        self.assertFalse(other.acquire("merge", self.clock()).admitted)
        self.clock.now = T0 + 10 + wait
        self.assertTrue(other.acquire("merge", self.clock()).admitted)

    def test_with_nothing_known_every_call_is_admitted(self) -> None:
        budget = self.budget()
        for kind in ("snapshot", "review", "merge") * 20:
            self.assertTrue(self.call(budget, kind, wait=0).admitted)
        self.assertEqual(self.clock.slept, [])


class ReserveTests(BudgetCase):
    def said(self, budget, remaining: int, limit: int = 1000) -> None:
        """The forge's own numbers, on an answer to a call."""
        self.call(budget, headers={"x-ratelimit-limit": str(limit), "x-ratelimit-remaining": str(remaining),
                                   "x-ratelimit-reset": str(int(T0 + 3600))})
        self.clock.now += 1  # the calls after it are admitted after its answer

    def admitted(self, budget, kind: str) -> int:
        count = 0
        while self.call(budget, kind, wait=0).admitted:
            count += 1
            self.assertLess(count, 2000)
        return count

    def test_with_a_tenth_left_a_snapshot_and_a_review_wait_and_a_merge_goes_until_none_is(self) -> None:
        budget = self.budget()
        self.said(budget, 100)
        held = self.call(budget, "snapshot", wait=0)
        self.assertFalse(held.admitted)
        self.assertIn("100 of 1000 left", held.why)
        self.assertIn("snapshot", held.why)
        self.assertEqual(held.opens_at, T0 + 3600)
        self.assertEqual(self.admitted(budget, "review"), 0)
        self.assertEqual(self.admitted(budget, "merge"), 100)
        self.assertFalse(self.call(budget, "merge", wait=0).admitted)

    def test_a_snapshot_goes_until_a_quarter_is_left_and_a_review_until_a_tenth(self) -> None:
        budget = self.budget()
        self.said(budget, 300)
        self.assertEqual(self.admitted(budget, "snapshot"), 50)
        self.assertEqual(self.admitted(budget, "review"), 150)
        self.assertEqual(self.admitted(budget, "merge"), 100)

    def test_a_reset_that_passed_forgets_what_the_forge_said(self) -> None:
        budget = self.budget()
        self.said(budget, 0)
        self.assertFalse(self.call(budget, "merge", wait=0).admitted)
        self.clock.now = T0 + 3600
        self.assertTrue(self.call(budget, "snapshot", wait=0).admitted)
        self.assertEqual(self.call(budget, "snapshot", wait=0).opens_at, None)

    def test_a_set_budget_keeps_its_reserves_too(self) -> None:
        budget = self.budget()
        budget.set_budget(20, 60)
        self.assertEqual(self.admitted(budget, "snapshot"), 15)
        self.assertEqual(self.admitted(budget, "review"), 3)
        self.assertEqual(self.admitted(budget, "merge"), 2)


class OrderTests(BudgetCase):
    def ticket(self, kind: str, since: float, seen: float | None = None, pid: int = 1) -> dict:
        return {"ticket": f"{kind}-{since}", "pid": pid, "class": kind, "since": since,
                "seen": since if seen is None else seen}

    def test_the_higher_class_goes_first_whatever_waited_longer(self) -> None:
        snapshot = self.ticket("snapshot", T0, seen=T0 + 10)
        merge = self.ticket("merge", T0 + 5, seen=T0 + 10)
        document = {**forge_budget.empty_document("github.com", "abcdef12"), "backoffUntil": T0 + 10,
                    "waiting": [snapshot, merge]}
        self.assertFalse(forge_budget.admit(document, snapshot, T0 + 9).admitted)
        self.assertFalse(forge_budget.admit(document, merge, T0 + 9).admitted)
        self.assertTrue(forge_budget.admit(document, merge, T0 + 10).admitted)
        held = forge_budget.admit(document, snapshot, T0 + 10)
        self.assertFalse(held.admitted)
        self.assertIn("a merge call waiting ahead of it", held.why)
        document["waiting"] = [snapshot]
        self.assertTrue(forge_budget.admit(document, snapshot, T0 + 10).admitted)

    def test_one_class_goes_by_arrival(self) -> None:
        first, second = self.ticket("review", T0, seen=T0 + 1), self.ticket("review", T0 + 1, seen=T0 + 1)
        document = {**forge_budget.empty_document("github.com", "abcdef12"), "waiting": [second, first]}
        self.assertTrue(forge_budget.admit(document, first, T0 + 1).admitted)
        self.assertFalse(forge_budget.admit(document, second, T0 + 1).admitted)

    def test_a_dead_waiters_ticket_stops_holding_after_ten_seconds(self) -> None:
        snapshot = self.ticket("snapshot", T0 + 20, seen=T0 + 20)
        for last_seen, holds in ((T0 + 11, True), (T0 + 9, False)):
            with self.subTest(seconds_ago=T0 + 20 - last_seen):
                merge = self.ticket("merge", T0, seen=last_seen)
                document = {**forge_budget.empty_document("github.com", "abcdef12"), "waiting": [snapshot, merge]}
                self.assertEqual(forge_budget.admit(document, snapshot, T0 + 20).admitted, not holds)

    def test_a_waiting_merge_is_admitted_before_a_waiting_snapshot_through_two_budgets(self) -> None:
        merge_side, snapshot_side = self.budget(), self.budget()
        merge_side.report(status=429, headers={"retry-after": "10"})
        snapshot_side.enter("snapshot")
        self.clock.now += 5
        merge_side.enter("merge")
        self.clock.now = T0 + 10
        self.assertFalse(snapshot_side.acquire("snapshot", self.clock()).admitted)
        self.assertTrue(merge_side.acquire("merge", self.clock()).admitted)
        self.assertTrue(snapshot_side.acquire("snapshot", self.clock()).admitted)
        self.assertEqual(self.document(merge_side)["waiting"], [])


class BackoffTests(BudgetCase):
    def test_a_rate_limit_answer_to_one_backs_off_every_budget_on_the_account(self) -> None:
        caller = self.budget()
        self.assertTrue(self.call(caller, status=None).admitted)
        self.assertTrue(caller.report(status=429, headers={"Retry-After": "30"}))
        other = self.budget()
        held = other.acquire("merge", self.clock())
        self.assertFalse(held.admitted)
        self.assertEqual(held.opens_at, T0 + 30)
        self.assertIn("the forge answered 429", held.why)
        admitted = other.acquire("merge", T0 + 60)
        self.assertTrue(admitted.admitted)
        self.assertEqual(self.clock(), T0 + 30)
        self.assertTrue(all(0 < pause <= 1 for pause in self.clock.slept), "a waiter polls at most every second")
        self.assertTrue(self.budget(OTHER).acquire("merge", T0).admitted, "another account was held")
        self.assertTrue(self.budget(TOKEN, host="bitbucket.org").acquire("merge", T0).admitted)

    def test_with_no_retry_time_the_backoff_is_60_seconds_doubling_inside_one(self) -> None:
        budget = self.budget()
        budget.report(status=429, headers={})
        self.assertEqual(self.document(budget)["backoffUntil"], T0 + 60)
        self.clock.now += 10
        budget.report(limited=True, reason="gh: API rate limit exceeded")
        self.assertEqual(self.document(budget)["backoffUntil"], T0 + 10 + 120)
        self.assertEqual(self.document(budget)["backoffReason"], "gh: API rate limit exceeded")
        self.clock.now = T0 + 10 + 120
        budget.report(status=429, headers={})
        self.assertEqual(self.document(budget)["backoffUntil"], T0 + 130 + 60, "a backoff that ended starts over")
        for _ in range(8):
            budget.report(status=429, headers={})
        document = self.document(budget)
        self.assertEqual(document["backoffUntil"] - self.clock(), 900, "the backoff stops doubling at 900")

    def test_the_forges_reset_time_sets_the_backoff_and_an_ordinary_refusal_none(self) -> None:
        budget = self.budget()
        self.assertFalse(budget.report(status=403, headers={"x-ratelimit-remaining": "12"}))
        self.assertFalse(budget.report(status=404, headers={}))
        self.assertIsNone(self.document(budget)["backoffUntil"])
        self.assertTrue(budget.report(status=403, headers={"x-ratelimit-remaining": "0",
                                                           "x-ratelimit-reset": str(int(T0 + 45))}))
        self.assertEqual(self.document(budget)["backoffUntil"], T0 + 45)
        self.assertEqual(self.document(budget)["backoffReason"], "the forge answered 403, a rate limit")

    def test_a_backoff_past_the_callers_deadline_is_not_waited_for(self) -> None:
        budget = self.budget()
        budget.report(status=429, headers={"retry-after": "300"})
        held = budget.acquire("snapshot", T0 + 20)
        self.assertFalse(held.admitted)
        self.assertEqual(self.clock.slept, [])
        self.assertIn(f"the forge budget for github.com account {forge_budget.digest(TOKEN)[:8]}", held.why)
        self.assertIn("opens at " + forge_budget.shown_time(T0 + 300), held.why)
        self.assertEqual(self.document(budget)["waiting"], [], "a caller that gave up left its ticket")


class KeyTests(BudgetCase):
    def test_two_credentials_on_one_host_are_two_accounts_and_no_token_is_written(self) -> None:
        one, two = self.budget(TOKEN), self.budget(OTHER)
        self.assertNotEqual(one.key, two.key)
        self.assertEqual(one.key, "github.com:" + hashlib.sha256(TOKEN.encode()).hexdigest()[:24])
        self.assertEqual(forge_budget.key("github.com", None), "github.com:gh-login")
        one.report(status=429, headers={"retry-after": "5"})
        two.set_budget(3, 30)
        self.assertTrue(two.acquire("merge", T0).admitted)
        self.assertEqual(len(list((self.machine / "forge").glob("*.json"))), 2)
        for path in (self.machine / "forge").iterdir():
            text = path.read_text(encoding="utf-8")
            for token in (TOKEN, OTHER):
                self.assertNotIn(token, text)
                whole = hashlib.sha256(token.encode()).hexdigest()
                self.assertNotIn(whole[8:24], text, "more of the digest than its first 8 characters was written")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        self.assertEqual(stat.S_IMODE((self.machine / "forge").stat().st_mode), 0o700)
        self.assertEqual(self.document(one)["account"], hashlib.sha256(TOKEN.encode()).hexdigest()[:8])

    def test_the_github_account_follows_ghs_own_precedence(self) -> None:
        self.assertEqual(forge_budget.github_account({"GH_TOKEN": "a", "GITHUB_TOKEN": "b"}), ("github.com", "a"))
        self.assertEqual(forge_budget.github_account({"GITHUB_TOKEN": "b"}), ("github.com", "b"))
        self.assertEqual(forge_budget.github_account({}), ("github.com", None))
        self.assertEqual(forge_budget.github_account({"GH_HOST": "git.example.com", "GH_TOKEN": "a"}),
                         ("git.example.com", "a"))

    def test_the_machine_directory_is_the_ledgers(self) -> None:
        machine = _load("machine", SCRIPTS / "machine.py")
        for environ in ({"AGENT_SKILLS_MACHINE_DIR": "/m"}, {"XDG_STATE_HOME": "/x"}, {"HOME": "/h"},
                        {"AGENT_SKILLS_MACHINE_DIR": "/m", "XDG_STATE_HOME": "/x", "HOME": "/h"}):
            with self.subTest(environ=environ):
                self.assertEqual(forge_budget.machine_directory(environ), machine.machine_directory(environ))


@unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it can't write")
class UnwritableTests(BudgetCase):
    def test_an_unwritable_folder_lets_the_call_go_and_says_so_once(self) -> None:
        self.machine.mkdir()
        self.machine.chmod(0o500)
        self.addCleanup(self.machine.chmod, 0o700)
        budget = self.budget()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertTrue(budget.acquire("merge", T0).admitted)
            self.assertFalse(budget.report(status=429, headers={}))
            self.assertTrue(budget.acquire("snapshot", T0).admitted)
        said = err.getvalue()
        self.assertEqual(said.count("\n"), 1, said)
        self.assertIn("forge budget: can't use", said)
        self.assertIn("the call goes ahead without it", said)


class CacheTests(BudgetCase):
    ADDRESS = "https://api.github.com/repos/o/r/pulls?state=all&per_page=100"

    def cache(self, seconds: float = 60, credential: str = TOKEN, host: str = "github.com"):
        return forge_budget.Cache(host, credential, seconds, directory=self.machine, clock=self.clock)

    def test_an_answer_is_served_within_its_age_and_called_again_after(self) -> None:
        cache = self.cache()
        self.assertIsNone(cache.read(self.ADDRESS))
        cache.write(self.ADDRESS, b'[{"number": 1}]', {"link": '<x>; rel="next"', "x-ratelimit-remaining": "9"})
        self.clock.now += 60
        self.assertEqual(cache.read(self.ADDRESS), (b'[{"number": 1}]', '<x>; rel="next"'))
        self.assertIsNone(cache.read(self.ADDRESS + "&page=2"), "another address was served this one's answer")
        self.clock.now += 1
        self.assertIsNone(cache.read(self.ADDRESS), "an answer older than its age was served")
        cache.write(self.ADDRESS, b"[]", {})
        self.assertEqual(cache.read(self.ADDRESS), (b"[]", None))

    def test_a_file_more_than_ten_times_its_age_is_removed_by_a_reader(self) -> None:
        cache = self.cache()
        cache.write(self.ADDRESS, b"[]", {})
        folder = self.machine / "forge" / "cache"
        self.clock.now += 600
        self.assertIsNone(cache.read(self.ADDRESS + "&page=2"))
        self.assertEqual(len(list(folder.glob("*.json"))), 1, "a file at ten times its age was removed")
        self.clock.now += 1
        self.assertIsNone(cache.read(self.ADDRESS + "&page=2"))
        self.assertEqual(list(folder.glob("*.json")), [], "a reader left a file more than ten times its age")

    def test_two_credentials_keep_two_caches_and_no_token_is_written(self) -> None:
        one, two = self.cache(credential=TOKEN), self.cache(credential=OTHER)
        one.write(self.ADDRESS, b"[1]", {})
        self.assertIsNone(two.read(self.ADDRESS), "one account was served another's answer")
        self.assertIsNone(self.cache(host="git.example.com").read(self.ADDRESS))
        two.write(self.ADDRESS, b"[2]", {})
        self.assertEqual((one.read(self.ADDRESS), two.read(self.ADDRESS)), ((b"[1]", None), (b"[2]", None)))
        folder = self.machine / "forge" / "cache"
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(folder.parent.stat().st_mode), 0o700)
        for path in folder.iterdir():
            text = path.read_text(encoding="utf-8")
            for token in (TOKEN, OTHER):
                self.assertNotIn(token, text)
                self.assertNotIn(hashlib.sha256(token.encode()).hexdigest()[:24], text)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)

    def test_an_age_of_0_reads_nothing_and_still_keeps_the_answer(self) -> None:
        self.cache().write(self.ADDRESS, b"[1]", {})
        fresh = self.cache(0)
        self.assertIsNone(fresh.read(self.ADDRESS))
        fresh.write(self.ADDRESS, b"[2]", {})
        self.assertEqual(self.cache().read(self.ADDRESS), (b"[2]", None))

    def test_a_torn_or_foreign_file_is_a_miss(self) -> None:
        cache = self.cache()
        cache.write(self.ADDRESS, b"[]", {})
        (path,) = (self.machine / "forge" / "cache").glob("*.json")
        for text in ("{", '{"schemaVersion": "other/1"}', "[]"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(cache.read(self.ADDRESS))


@unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it can't write")
class UnwritableCacheTests(BudgetCase):
    def test_an_unwritable_folder_reads_the_forge_and_says_so_once(self) -> None:
        self.machine.mkdir()
        self.machine.chmod(0o500)
        self.addCleanup(self.machine.chmod, 0o700)
        cache = forge_budget.Cache("github.com", TOKEN, 60, directory=self.machine, clock=self.clock)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            cache.write(CacheTests.ADDRESS, b"[]", {})
            self.assertIsNone(cache.read(CacheTests.ADDRESS))
            cache.write(CacheTests.ADDRESS, b"[]", {})
        said = err.getvalue()
        self.assertEqual(said.count("\n"), 1, said)
        self.assertIn("forge cache: can't use", said)


class CommandTests(BudgetCase):
    def command(self, *argv: str, environ: dict | None = None) -> tuple[int, str, str]:
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = forge_budget.main(list(argv), environ={"AGENT_SKILLS_MACHINE_DIR": str(self.machine),
                                                          **(environ or {})}, clock=self.clock)
        return code, out.getvalue(), err.getvalue()

    def test_status_shows_each_accounts_calls_by_class_its_limit_its_set_budget_and_its_backoff(self) -> None:
        github = self.budget()
        for kind in ("merge", "merge", "review", "snapshot"):
            self.call(github, kind, headers={"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4990",
                                             "x-ratelimit-reset": str(int(T0 + 1800))})
        self.clock.now -= 4000
        self.call(github, "review")  # more than an hour ago: not shown
        self.clock.now += 4000
        github.report(status=429, headers={"retry-after": "90"})
        code, out, err = self.command("budget", "--host", "bitbucket.org", "--token-env", "FX_BB",
                                      "--calls", "900", "--window-seconds", "3600", environ={"FX_BB": OTHER})
        self.assertEqual((code, err), (0, ""))
        self.call(self.budget(OTHER, host="bitbucket.org"), "snapshot")
        code, out, err = self.command("status")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 2, out)
        account = forge_budget.digest(TOKEN)[:8]
        github_line = next(line for line in lines if line.startswith("github.com"))
        self.assertIn(f"github.com account {account}: 4 calls in the last hour (merge 2, review 1, snapshot 1)",
                      github_line)
        self.assertIn(f"the forge's limit 5000, 4990 left, resets at {forge_budget.shown_time(T0 + 1800)}", github_line)
        self.assertIn(f"backoff until {forge_budget.shown_time(T0 + 90)} (the forge answered 429)", github_line)
        self.assertNotIn(TOKEN, out)
        bitbucket_line = next(line for line in lines if line.startswith("bitbucket.org"))
        self.assertIn("1 call in the last hour (snapshot 1)", bitbucket_line)
        self.assertIn("no limit the forge said", bitbucket_line)
        self.assertIn("a set budget of 900 calls in 3600s", bitbucket_line)
        self.assertIn("no backoff", bitbucket_line)

    def test_budget_then_clear_leaves_no_set_and_admission_stops_waiting_on_it(self) -> None:
        environ = {"FX_TOKEN": TOKEN}
        code, out, _ = self.command("budget", "--host", "github.com", "--token-env", "FX_TOKEN", "--calls", "1",
                                    "--window-seconds", "60", environ=environ)
        self.assertEqual(code, 0)
        self.assertIn("1 calls in 60s", out)
        budget = self.budget()
        self.assertTrue(self.call(budget, wait=0).admitted)
        self.assertFalse(self.call(budget, wait=0).admitted)
        code, out, _ = self.command("budget", "--host", "github.com", "--token-env", "FX_TOKEN", "--clear",
                                    environ=environ)
        self.assertEqual(code, 0)
        self.assertNotIn("set", self.document(budget))
        self.assertTrue(self.call(budget, wait=0).admitted)

    def test_budget_refuses_an_unset_variable_and_a_budget_without_its_window(self) -> None:
        code, _, err = self.command("budget", "--host", "github.com", "--token-env", "FX_NONE", "--calls", "5",
                                    "--window-seconds", "60")
        self.assertEqual(code, 2)
        self.assertIn("FX_NONE is unset", err)
        code, _, err = self.command("budget", "--host", "github.com", "--calls", "5")
        self.assertEqual(code, 2)
        self.assertIn("--calls and --window-seconds", err)
        self.assertFalse((self.machine / "forge").exists())


# A forge that answers every request, and refuses with 429 one past `limit` requests in any trailing window.
class CountingForge(http.server.BaseHTTPRequestHandler):
    arrivals: list[float] = []
    refused = 0
    limit, window = 5, 2.0
    lock = threading.Lock()

    def do_GET(self) -> None:  # noqa: N802
        with self.lock:
            now = time.monotonic()
            recent = [moment for moment in self.arrivals if now - moment < self.window]
            self.arrivals.append(now)
            over = len(recent) >= self.limit
            if over:
                type(self).refused += 1
        self.send_response(429 if over else 200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass


CHILD = r'''
import sys, time, urllib.error, urllib.request
sys.path.insert(0, sys.argv[1])
import forge_budget
budget = forge_budget.Budget("forge.test", sys.argv[3])
for _ in range(8):
    admission = budget.acquire("merge", time.time() + 30)
    if not admission.admitted:
        sys.exit("held: " + admission.why)
    try:
        with urllib.request.urlopen(sys.argv[2], timeout=10) as answer:
            budget.report(status=answer.status, headers=dict(answer.headers))
    except urllib.error.HTTPError as error:
        budget.report(status=error.code, headers=dict(error.headers))
'''


@unittest.skipIf(os.name == "nt", "the children share a POSIX file lock")
class TwoProcessTests(unittest.TestCase):
    run_quietly = True  # two children wait on real time against a 2-second window

    def test_two_processes_on_one_account_stay_within_its_budget(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        machine = Path(temporary.name) / "machine"
        CountingForge.arrivals, CountingForge.refused = [], 0
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CountingForge)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        forge_budget.Budget("forge.test", TOKEN, directory=machine).set_budget(5, 2)
        url = f"http://127.0.0.1:{server.server_address[1]}/pulls"
        env = {**os.environ, "AGENT_SKILLS_MACHINE_DIR": str(machine)}
        children = [subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(SCRIPTS), url, TOKEN], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        for child in children:
            out, err = child.communicate(timeout=60)
            self.assertEqual(child.returncode, 0, err)
        arrivals = sorted(CountingForge.arrivals)
        self.assertEqual(len(arrivals), 16)
        self.assertEqual(CountingForge.refused, 0)
        for index in range(len(arrivals) - 5):
            self.assertGreaterEqual(arrivals[index + 5] - arrivals[index], 2.0, "six calls reached the forge in 2s")


if __name__ == "__main__":
    unittest.main()
