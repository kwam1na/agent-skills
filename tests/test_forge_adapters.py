"""The shipped forge adapters merge a branch's pull request only into the base the merge step names."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import agent_skills


# The product under test: this repository, or the extracted release candidate qualification puts first on the path.
PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
ADAPTERS = PRODUCT_ROOT / "skills/run-delivery/adapters"

# A gh that logs each call, lists FAKE_GH_PRS open pull requests targeting FAKE_GH_BASE (none named when it is unset)
# with only the fields --json asks for, and, as gh does, refuses a merge pinned to a head other than "abc". Its merged
# pull requests are FAKE_GH_MERGED's. A `pr view` of a merge's reads answers FAKE_GH_VIEWS in turn (its last one from
# then on); without it, a pull request at "abc" reads OPEN until a merge is logged and MERGED after.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
command = sys.argv[1:3]
if command == ["pr", "list"] and sys.argv[sys.argv.index("--state") + 1] == "merged":
    fields = sys.argv[sys.argv.index("--json") + 1].split(",")
    print(json.dumps([{key: value for key, value in entry.items() if key in fields}
                      for entry in json.loads(os.environ.get("FAKE_GH_MERGED", "[]"))]))
elif command == ["pr", "list"]:
    count = int(os.environ.get("FAKE_GH_PRS", "1"))
    fields = sys.argv[sys.argv.index("--json") + 1].split(",")
    listed = []
    for i in range(count):
        entry = {"url": "https://github.com/o/n/pull/%d" % (3 + i)}
        if "FAKE_GH_BASE" in os.environ:
            entry["baseRefName"] = os.environ["FAKE_GH_BASE"]
        listed.append({key: value for key, value in entry.items() if key in fields})
    print(json.dumps(listed))
elif sys.argv[1] == "api":
    if os.environ.get("FAKE_GH_API_FAIL"):
        sys.exit("gh: HTTP 401: Bad credentials for token " + os.environ.get("GH_TOKEN", ""))
    # As GitHub's matching-refs does: every ref that starts with the asked-for name, with its case, from FAKE_GH_REFS.
    asked = "refs/" + sys.argv[2].split("/git/matching-refs/", 1)[1]
    refs = json.loads(os.environ.get("FAKE_GH_REFS", "{}"))
    print(json.dumps([{"ref": "refs/heads/" + name, "object": {"sha": sha, "type": "commit"}}
                      for name, sha in refs.items() if ("refs/heads/" + name).startswith(asked)]))
elif command == ["pr", "view"] and "state,baseRefName" in sys.argv:
    print(json.dumps({"state": os.environ.get("FAKE_GH_STATE", "OPEN"), "baseRefName": os.environ.get("FAKE_GH_BASE")}))
elif command == ["pr", "view"] and "state,headRefOid" in sys.argv:
    with open(os.environ["FAKE_GH_LOG"]) as log:
        calls = [json.loads(line) for line in log]
    reads = sum(1 for call in calls if call[:2] == ["pr", "view"] and "state,headRefOid" in call)
    if "FAKE_GH_VIEWS" in os.environ:
        views = json.loads(os.environ["FAKE_GH_VIEWS"])
        print(json.dumps(views[min(reads, len(views)) - 1]))
    else:
        merged = any(call[:2] == ["pr", "merge"] for call in calls)
        print(json.dumps({"state": "MERGED" if merged else "OPEN", "headRefOid": "abc"}))
elif command == ["pr", "edit"]:
    print(sys.argv[3])
elif command == ["pr", "merge"]:
    if sys.argv[sys.argv.index("--match-head-commit") + 1] != "abc":
        sys.exit("gh: head branch was modified; not merged")
    print("done")
else:
    sys.exit("fake gh: unexpected " + " ".join(sys.argv[1:]))
'''


class GitHubMergeCase(unittest.TestCase):
    """A fake gh on the path, logging each call, for the merge rows."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        self.log = root / "gh.jsonl"
        self.log.write_text("")
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_GH_LOG": str(self.log), "FLOW_FORGE_REPOSITORY": "o/n", "FAKE_GH_BASE": "release-1"}

    def merge(self, *argv: str, **env: str) -> subprocess.CompletedProcess:
        self.log.write_text("")
        return subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "merge", *argv],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def merges(self) -> list[list[str]]:
        return [call for call in map(json.loads, self.log.read_text().splitlines()) if call[:2] == ["pr", "merge"]]


class GitHubMergeDestinationTests(GitHubMergeCase):
    def test_a_pull_request_targeting_the_destination_merges_at_the_head(self) -> None:
        done = self.merge("--source", "feature/X-1", "--head", "abc", "--strategy", "squash",
                          "--destination", "release-1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"url": "https://github.com/o/n/pull/3", "state": "merged"})
        self.assertEqual(self.merges(), [["pr", "merge", "https://github.com/o/n/pull/3", "--squash",
                                          "--match-head-commit", "abc", "--repo", "o/n"]])

    def test_a_pull_request_retargeted_to_another_base_is_refused_and_named(self) -> None:
        # release-10 has the destination as a prefix: the comparison is exact.
        for base in ("release-2", "release-10"):
            with self.subTest(base=base):
                done = self.merge("--source", "feature/X-1", "--head", "abc", "--strategy", "merge",
                                  "--destination", "release-1", FAKE_GH_BASE=base)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(f"github: feature/X-1's open pull request targets {base}, not release-1; not merged",
                              done.stderr)
                self.assertEqual(self.merges(), [], "a merge was attempted on a refusal")

    def test_a_pull_request_whose_base_is_not_reported_is_refused(self) -> None:
        env = {key: value for key, value in self.env.items() if key != "FAKE_GH_BASE"}
        self.log.write_text("")
        done = subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "merge", "--source",
                               "feature/X-1", "--head", "abc", "--strategy", "merge", "--destination", "release-1"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("targets None, not release-1; not merged", done.stderr)
        self.assertEqual(self.merges(), [])

    def test_without_a_destination_the_merge_is_as_before(self) -> None:
        done = self.merge("--source", "feature/X-1", "--head", "abc", "--strategy", "merge", FAKE_GH_BASE="release-2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.merges()), 1)

    def test_the_head_and_one_open_pull_request_checks_are_unchanged(self) -> None:
        for argv, env, words in (
            (["--head", "abc"], {"FAKE_GH_PRS": "0"}, "feature/X-1 has no open pull requests, not one; not merged"),
            (["--head", "abc"], {"FAKE_GH_PRS": "2"}, "feature/X-1 has 2 open pull requests, not one; not merged"),
            ([], {}, "merge --source needs --head"),
        ):
            with self.subTest(words=words):
                done = self.merge("--source", "feature/X-1", "--strategy", "merge", "--destination", "release-1",
                                  *argv, **env)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(words, done.stderr)
                self.assertEqual(self.merges(), [])
        # A moved head is still refused by gh itself, at the head the merge was pinned to.
        done = self.merge("--source", "feature/X-1", "--head", "def", "--strategy", "merge", "--destination", "release-1")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("head branch was modified", done.stderr)

    def test_a_destination_without_a_source_is_refused(self) -> None:
        done = self.merge("--url", "https://github.com/o/n/pull/3", "--head", "abc", "--strategy", "merge",
                          "--destination", "release-1")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("merge --destination applies only with --source", done.stderr)
        self.assertEqual(self.merges(), [])


class GitHubMergeConfirmTests(GitHubMergeCase):
    """A merge is merged only once the pull request reads merged, and one already merged at its head is not merged
    again."""

    URL = "https://github.com/o/n/pull/3"

    def views(self) -> int:
        return sum(1 for call in map(json.loads, self.log.read_text().splitlines())
                   if call[:2] == ["pr", "view"] and "state,headRefOid" in call)

    def test_a_merge_is_merged_once_the_pull_request_reads_merged(self) -> None:
        views = json.dumps([{"state": "OPEN", "headRefOid": "abc"}] * 2 + [{"state": "MERGED", "headRefOid": "abc"}])
        done = self.merge("--url", self.URL, "--head", "abc", "--strategy", "merge", FAKE_GH_VIEWS=views,
                          FLOW_FORGE_MERGE_WAIT_SECONDS="5")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"url": self.URL, "state": "merged"})
        self.assertEqual(len(self.merges()), 1)
        self.assertEqual(self.views(), 3, "the pull request wasn't read before the merge and twice after it")

    def test_a_merge_still_open_at_the_bound_exits_75_saying_the_forge_accepted_it(self) -> None:
        views = json.dumps([{"state": "OPEN", "headRefOid": "abc"}])
        done = self.merge("--url", self.URL, "--head", "abc", "--strategy", "merge", FAKE_GH_VIEWS=views,
                          FLOW_FORGE_MERGE_WAIT_SECONDS="0.5")
        self.assertEqual(done.returncode, 75, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertIn(f"github: the forge accepted the merge of {self.URL} and hasn't finished it within 0.5s", done.stderr)
        # Read before the merge, after it, and once more after one wait of the 0.5s left: the reads wait 5 seconds
        # apart, never less than what is left.
        self.assertEqual(self.views(), 3)

    def test_a_merge_that_reads_closed_exits_1(self) -> None:
        views = json.dumps([{"state": "OPEN", "headRefOid": "abc"}, {"state": "CLOSED", "headRefOid": "abc"}])
        done = self.merge("--url", self.URL, "--head", "abc", "--strategy", "merge", FAKE_GH_VIEWS=views)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(f"github: {self.URL} reads closed after the merge; not merged", done.stderr)

    def test_a_wait_that_is_not_a_number_is_refused(self) -> None:
        done = self.merge("--url", self.URL, "--head", "abc", "--strategy", "merge",
                          FLOW_FORGE_MERGE_WAIT_SECONDS="soon")
        self.assertEqual(done.returncode, 1)
        self.assertIn("FLOW_FORGE_MERGE_WAIT_SECONDS must be a number of seconds", done.stderr)
        self.assertEqual(self.merges(), [])

    def test_a_url_already_merged_at_the_head_is_merged_without_merging_again(self) -> None:
        merged = json.dumps([{"state": "MERGED", "headRefOid": "abc"}])
        for argv in (["--head", "abc"], []):
            with self.subTest(argv=argv):
                done = self.merge("--url", self.URL, "--strategy", "merge", *argv, FAKE_GH_VIEWS=merged)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout), {"url": self.URL, "state": "merged"})
                self.assertEqual(self.merges(), [])
        done = self.merge("--url", self.URL, "--head", "def", "--strategy", "merge", FAKE_GH_VIEWS=merged)
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"github: {self.URL} is merged at abc, not def; not merged again", done.stderr)
        self.assertEqual(self.merges(), [])

    def test_a_source_with_one_merged_at_the_head_is_merged_without_merging_again(self) -> None:
        merged = [{"url": self.URL, "headRefOid": "abc", "baseRefName": "release-1"}]
        done = self.merge("--source", "feature/X-1", "--head", "abc", "--strategy", "merge", "--destination",
                          "release-1", FAKE_GH_PRS="0", FAKE_GH_MERGED=json.dumps(merged))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.merges(), [])
        # Without --destination, one merged at the head is enough, whatever its base.
        done = self.merge("--source", "feature/X-1", "--head", "abc", "--strategy", "merge", FAKE_GH_PRS="0",
                          FAKE_GH_MERGED=json.dumps([{**merged[0], "baseRefName": "release-2"}]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.merges(), [])
        for label, head, entries in (
            ("another head", "def", merged),
            ("another base", "abc", [{**merged[0], "baseRefName": "release-2"}]),
            ("none merged", "abc", []),
            ("two merged", "abc", [*merged, {**merged[0], "url": "https://github.com/o/n/pull/4"}]),
        ):
            with self.subTest(label):
                done = self.merge("--source", "feature/X-1", "--head", head, "--strategy", "merge", "--destination",
                                  "release-1", FAKE_GH_PRS="0", FAKE_GH_MERGED=json.dumps(entries))
                self.assertEqual(done.returncode, 1)
                self.assertIn("feature/X-1 has no open pull requests, not one; not merged", done.stderr)
                self.assertEqual(self.merges(), [])


class BitbucketMergeDestinationTests(unittest.TestCase):
    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo/pullrequests/7"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_destination_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[tuple[str, str, dict | None]] = []
        self.open_prs = 1
        self.target = "release-1"  # the pull request's base as read just before the merge; None leaves it out
        self.listed_target = None  # its base in the open-pull-request listing, when that differs

    def answer(self, request, timeout=None):
        self.calls.append((request.get_method(), request.full_url, json.loads(request.data) if request.data else None))
        listed = {"branch": {"name": self.listed_target or self.target}}
        if "?q=" in request.full_url:
            body = {"values": [{"links": {"html": {"href": f"https://bitbucket.org/ws/repo/pull-requests/{7 + i}"}},
                                "destination": listed} for i in range(self.open_prs)]}
        elif request.get_method() == "GET":
            # Open until the merge, as Bitbucket reads it then.
            merged = any(call[0] == "POST" for call in self.calls)
            body = {"state": "MERGED" if merged else "OPEN", "source": {"commit": {"hash": "abc123def456"}}}
            if self.target is not None:
                body["destination"] = {"branch": {"name": self.target}}
        else:
            body = {}
        return contextlib.closing(io.BytesIO(json.dumps(body).encode()))

    def merge(self, *argv: str) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        self.calls.clear()
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret"}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "merge", *argv]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    def refused(self, *argv: str) -> str:
        with self.assertRaises(SystemExit) as refusal:
            self.merge(*argv)
        self.assertFalse([call for call in self.calls if call[0] == "POST"], "merged on a refusal")
        return str(refusal.exception.code)

    def test_a_pull_request_targeting_the_destination_merges_at_the_head(self) -> None:
        self.assertEqual(self.merge("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "squash",
                                    "--destination", "release-1"), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.calls[-3:], [("GET", self.API, None),
                                           ("POST", self.API + "/merge", {"merge_strategy": "squash",
                                                                          "close_source_branch": False}),
                                           ("GET", self.API, None)])

    def test_a_pull_request_retargeted_to_another_base_is_refused_and_named(self) -> None:
        # release-10 has the destination as a prefix: the comparison is exact.
        for base in ("release-2", "release-10"):
            with self.subTest(base=base):
                self.target = base
                message = self.refused("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "merge",
                                       "--destination", "release-1")
                self.assertIn(f"bitbucket: feature/X-1's open pull request targets {base}, not release-1; not merged",
                              message)

    def test_the_base_is_read_from_the_pull_request_just_before_the_merge(self) -> None:
        # Listed against the destination, retargeted before the merge: the fresh read decides.
        self.listed_target, self.target = "release-1", "release-2"
        message = self.refused("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "merge",
                               "--destination", "release-1")
        self.assertIn("targets release-2, not release-1; not merged", message)

    def test_a_pull_request_whose_base_is_not_reported_is_refused(self) -> None:
        self.listed_target, self.target = "release-1", None
        message = self.refused("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "merge",
                               "--destination", "release-1")
        self.assertIn("targets None, not release-1; not merged", message)

    def test_without_a_destination_the_merge_is_as_before(self) -> None:
        self.target = "release-2"
        self.assertEqual(self.merge("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "merge"),
                         {"url": self.URL, "state": "merged"})

    def test_the_head_and_one_open_pull_request_checks_are_unchanged(self) -> None:
        for count, argv, words in ((0, ["--head", "abc123def456"], "feature/X-1 has no open pull requests"),
                                   (2, ["--head", "abc123def456"], "feature/X-1 has 2 open pull requests"),
                                   (1, ["--head", "fff000"], "is at abc123def456, not fff000; not merged"),
                                   (1, [], "merge --source needs --head")):
            with self.subTest(words=words):
                self.open_prs = count
                self.assertIn(words, self.refused("--source", "feature/X-1", "--strategy", "merge",
                                                  "--destination", "release-1", *argv))

    def test_a_destination_without_a_source_is_refused(self) -> None:
        message = self.refused("--url", self.URL, "--head", "abc123def456", "--strategy", "merge",
                               "--destination", "release-1")
        self.assertIn("merge --destination applies only with --source", message)
        self.assertEqual(self.calls, [], "nothing was asked of the forge")


class MergeAnswer(io.BytesIO):
    """An answer `urlopen` gives a merge's calls, with its status and headers."""

    def __init__(self, document: object, status: int = 200, headers: dict | None = None) -> None:
        super().__init__(json.dumps(document).encode())
        self.status, self.headers = status, headers or {}


class BitbucketMergeConfirmTests(unittest.TestCase):
    """A merge is merged only once the pull request reads merged, following a 202's merge task; one already merged at
    its head is not merged again."""

    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo/pullrequests/7"
    TASK = API + "/merge/task-status/t-1"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_confirm_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[tuple[str, str]] = []
        self.states = ["OPEN", "MERGED"]  # the pull request's state at each read, its last from then on
        self.tasks: list[dict] = []  # the merge task's answers in turn; none answers the merge with 200
        self.merged: list[dict] = []  # the branch's merged pull requests
        self.clock = 0.0

    def answer(self, request, timeout=None):
        url, method = request.full_url, request.get_method()
        self.calls.append((method, url))
        if "?q=" in url:
            query = urllib.parse.unquote(url)
            listed = self.merged if 'state="MERGED"' in query else []
            return MergeAnswer({"values": listed})
        if method == "POST":
            if self.tasks:
                return MergeAnswer({}, 202, {"Location": self.TASK})
            return MergeAnswer({"state": "MERGED"})
        if url == self.TASK:
            return MergeAnswer(self.tasks.pop(0) if len(self.tasks) > 1 else self.tasks[0])
        reads = sum(1 for call in self.calls if call == ("GET", self.API))
        return MergeAnswer({"state": self.states[min(reads, len(self.states)) - 1],
                                "source": {"commit": {"hash": "abc123def456"}},
                                "destination": {"branch": {"name": "release-1"}},
                                "links": {"html": {"href": self.URL}}})

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def run_merge(self, *argv: str, wait: str = "120"):
        module = importlib.util.module_from_spec(self.spec)
        self.calls.clear()
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret", "FLOW_FORGE_MERGE_WAIT_SECONDS": wait}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "merge", *argv]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                mock.patch("time.sleep", self.sleep), mock.patch("time.monotonic", lambda: self.clock), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
                code = 0
            except SystemExit as exit:
                code = exit.code if isinstance(exit.code, int) else 1
                err.write(exit.code if isinstance(exit.code, str) else "")
            finally:
                sys.dont_write_bytecode = previous
        return code, out.getvalue(), err.getvalue()

    def posts(self) -> list[str]:
        return [url for method, url in self.calls if method == "POST"]

    def test_a_202_is_followed_through_its_task_then_the_pull_request_reads_merged(self) -> None:
        self.tasks = [{"task_status": "PENDING"}, {"task_status": "PENDING"}, {"task_status": "SUCCESS"}]
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.calls, [("GET", self.API), ("POST", self.API + "/merge"), ("GET", self.TASK),
                                      ("GET", self.TASK), ("GET", self.TASK), ("GET", self.API)])
        self.assertEqual(self.clock, 10.0, "the task wasn't read every 5 seconds")

    def test_a_task_still_pending_at_the_bound_exits_75_saying_the_forge_accepted_it(self) -> None:
        self.tasks = [{"task_status": "PENDING"}]
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge", wait="12")
        self.assertEqual((code, out), (75, ""), err)
        self.assertIn(f"bitbucket: the forge accepted the merge of {self.URL} and hasn't finished it within 12s", err)
        self.assertEqual(self.clock, 12.0)

    def test_a_task_that_reads_failed_exits_1_with_its_reason(self) -> None:
        self.tasks = [{"task_status": "PENDING"}, {"task_status": "FAILED", "error": {"message": "merge conflict"}}]
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge")
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(f"bitbucket: the merge of {self.URL} failed: merge conflict; not merged", err)

    def test_a_task_with_no_status_exits_1(self) -> None:
        self.tasks = [{}]
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge")
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(f"bitbucket: the merge of {self.URL} failed: no task status; not merged", err)
        self.assertEqual(self.clock, 0.0)

    def test_a_task_off_the_api_is_refused_and_never_read(self) -> None:
        self.tasks = [{"task_status": "SUCCESS"}]
        self.TASK = "https://elsewhere.example/2.0/task-status/t-1"
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge")
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(f"bitbucket: the merge of {self.URL} names a task off", err)
        self.assertNotIn(("GET", self.TASK), self.calls)

    def test_a_full_head_merges_the_pull_request_the_forge_reports_by_12_characters(self) -> None:
        code, out, err = self.run_merge("--url", self.URL, "--head", "abc123def456" + "0" * 28, "--strategy", "merge")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.posts(), [self.API + "/merge"])

    def test_a_pull_request_still_open_after_the_merge_answer_exits_75_and_declined_exits_1(self) -> None:
        self.states = ["OPEN"]
        code, _, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge", wait="7")
        self.assertEqual(code, 75, err)
        self.assertIn("hasn't finished it within 7s", err)
        self.states = ["OPEN", "DECLINED"]
        code, _, err = self.run_merge("--url", self.URL, "--head", "abc123def456", "--strategy", "merge")
        self.assertEqual(code, 1, err)
        self.assertIn(f"bitbucket: {self.URL} reads declined after the merge; not merged", err)

    def test_a_pull_request_already_merged_at_the_head_is_merged_without_merging_again(self) -> None:
        self.states = ["MERGED"]
        # The forge reports 12 characters of the head; a binding passes all 40.
        for argv in (["--head", "abc123def456"], ["--head", "abc123def456" + "0" * 28], ["--head", "abc123"], []):
            with self.subTest(argv=argv):
                code, out, err = self.run_merge("--url", self.URL, "--strategy", "merge", *argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out), {"url": self.URL, "state": "merged"})
                self.assertEqual(self.posts(), [])
        code, _, err = self.run_merge("--url", self.URL, "--head", "fff000", "--strategy", "merge")
        self.assertEqual(code, 1)
        self.assertIn(f"bitbucket: {self.URL} is merged at abc123def456, not fff000; not merged again", err)
        self.assertEqual(self.posts(), [])

    def test_a_source_with_one_merged_at_the_head_is_merged_without_merging_again(self) -> None:
        merged = {"links": {"html": {"href": self.URL}}, "source": {"commit": {"hash": "abc123def456"}},
                  "destination": {"branch": {"name": "release-1"}}}
        self.merged = [merged]
        code, out, err = self.run_merge("--source", "feature/X-1", "--head", "abc123def456", "--strategy", "merge",
                                        "--destination", "release-1")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.posts(), [])
        # Without --destination, one merged at the head is enough, whatever its base.
        self.merged = [{**merged, "destination": {"branch": {"name": "release-2"}}}]
        code, out, err = self.run_merge("--source", "feature/X-1", "--head", "abc123def456" + "0" * 28,
                                        "--strategy", "merge")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"url": self.URL, "state": "merged"})
        self.assertEqual(self.posts(), [])
        for label, head, entries in (("another head", "fff000", [merged]),
                                     ("another base", "abc123def456",
                                      [{**merged, "destination": {"branch": {"name": "release-2"}}}]),
                                     ("none merged", "abc123def456", []),
                                     ("two merged", "abc123def456",
                                      [merged, {**merged, "links": {"html": {"href": self.URL[:-1] + "8"}}}])):
            with self.subTest(label):
                self.merged = entries
                code, _, err = self.run_merge("--source", "feature/X-1", "--head", head, "--strategy", "merge",
                                              "--destination", "release-1")
                self.assertEqual(code, 1)
                self.assertIn("feature/X-1 has no open pull requests, not one; not merged", err)
                self.assertEqual(self.posts(), [])


class GitHubRetargetTests(unittest.TestCase):
    """`retarget` moves an open pull request to another base, as the lead's move onto an integration base asks."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        self.log = root / "gh.jsonl"
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_GH_LOG": str(self.log), "FLOW_FORGE_REPOSITORY": "o/n", "FAKE_GH_BASE": "main"}

    def retarget(self, **env: str) -> subprocess.CompletedProcess:
        self.log.write_text("")
        return subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "retarget", "--url",
                               "https://github.com/o/n/pull/3", "--destination", "integrate/one"],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def edits(self) -> list[list[str]]:
        return [call for call in map(json.loads, self.log.read_text().splitlines()) if call[:2] == ["pr", "edit"]]

    def test_an_open_pull_request_moves_to_the_destination(self) -> None:
        done = self.retarget()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"url": "https://github.com/o/n/pull/3", "destination": "integrate/one"})
        self.assertEqual(self.edits(), [["pr", "edit", "https://github.com/o/n/pull/3", "--base", "integrate/one",
                                         "--repo", "o/n"]])

    def test_one_already_on_the_destination_is_left_as_it_is(self) -> None:
        done = self.retarget(FAKE_GH_BASE="integrate/one")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.edits(), [])

    def test_a_merged_or_closed_pull_request_is_refused(self) -> None:
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                done = self.retarget(FAKE_GH_STATE=state)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(f"is {state.lower()}, not open; not retargeted", done.stderr)
                self.assertEqual(self.edits(), [])


class BitbucketRetargetTests(unittest.TestCase):
    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo/pullrequests/7"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_retarget_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[tuple[str, str, dict | None]] = []
        self.state, self.target = "OPEN", "main"

    def answer(self, request, timeout=None):
        self.calls.append((request.get_method(), request.full_url, json.loads(request.data) if request.data else None))
        assert request.full_url == self.API, request.full_url
        body = {"state": self.state, "destination": {"branch": {"name": self.target}}} if request.get_method() == "GET" else {}
        return contextlib.closing(io.BytesIO(json.dumps(body).encode()))

    def retarget(self) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        self.calls.clear()
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret"}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "retarget", "--url", self.URL, "--destination",
                                                "integrate/one"]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    def test_an_open_pull_request_moves_to_the_destination(self) -> None:
        self.assertEqual(self.retarget(), {"url": self.URL, "destination": "integrate/one"})
        self.assertEqual(self.calls, [("GET", self.API, None),
                                      ("PUT", self.API, {"destination": {"branch": {"name": "integrate/one"}}})])

    def test_one_already_on_the_destination_is_left_as_it_is(self) -> None:
        self.target = "integrate/one"
        self.assertEqual(self.retarget(), {"url": self.URL, "destination": "integrate/one"})
        self.assertEqual([method for method, *_ in self.calls], ["GET"])

    def test_a_merged_or_declined_pull_request_is_refused(self) -> None:
        for state in ("MERGED", "DECLINED"):
            with self.subTest(state=state):
                self.state = state
                with self.assertRaises(SystemExit) as refusal:
                    self.retarget()
                self.assertIn(f"is {state.lower()}, not open; not retargeted", str(refusal.exception.code))
                self.assertEqual([method for method, *_ in self.calls], ["GET"])


HEAD = "0123456789abcdef0123456789abcdef01234567"
OTHER = "fedcba9876543210fedcba9876543210fedcba98"


class GitHubCandidateTests(unittest.TestCase):
    """`candidate` turns a story key into its conventional branch and that branch's tip, as the queue's step needs."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        self.log = root / "gh.jsonl"
        self.log.write_text("")
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_GH_LOG": str(self.log), "FLOW_FORGE_REPOSITORY": "o/n"}

    def candidate(self, refs: dict[str, str], *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "candidate", *argv],
                              env={**self.env, "FAKE_GH_REFS": json.dumps(refs)}, capture_output=True, text=True,
                              timeout=60)

    def test_a_key_resolves_to_its_feature_branch_and_its_tip(self) -> None:
        # A longer key and a branch below this one share the name's start; neither is this story's branch.
        refs = {"feature/X-1": HEAD, "feature/X-10": OTHER, "feature/X-1/spike": OTHER, "main": OTHER}
        done = self.candidate(refs, "--key", "X-1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"branch": "feature/X-1", "head": HEAD})

    def test_another_prefix_names_another_branch(self) -> None:
        done = self.candidate({"feature/X-1": OTHER, "story/X-1": HEAD}, "--key", "X-1", "--prefix", "story/")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"branch": "story/X-1", "head": HEAD})

    def test_a_missing_branch_is_refused(self) -> None:
        # A branch that differs only in case is not this story's branch either.
        for refs in ({"feature/X-10": OTHER}, {"feature/x-1": OTHER}):
            with self.subTest(refs=refs):
                done = self.candidate(refs, "--key", "X-1")
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, "")
                self.assertIn("github: no branch feature/X-1 on o/n; not resolved", done.stderr)

    def test_a_name_a_branch_under_another_case_of_the_prefix_answers_to_is_refused(self) -> None:
        done = self.candidate({"feature/X-1": HEAD, "Feature/X-1": OTHER}, "--key", "X-1")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")
        self.assertIn("github: 2 branches on o/n answer to feature/X-1 (Feature/X-1, feature/X-1), not one; "
                      "not resolved", done.stderr)

    def test_only_a_full_hash_is_a_tip(self) -> None:
        sha256 = HEAD + HEAD[:24]
        done = self.candidate({"feature/X-1": sha256}, "--key", "X-1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"branch": "feature/X-1", "head": sha256})
        for tip in (HEAD[:12], HEAD + "0"):
            with self.subTest(tip=tip):
                done = self.candidate({"feature/X-1": tip}, "--key", "X-1")
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, "")
                self.assertIn("not a full commit hash", done.stderr)

    def test_a_failing_gh_api_is_reported_without_its_token(self) -> None:
        done = subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "candidate", "--key", "X-1"],
                              env={**self.env, "FAKE_GH_API_FAIL": "1", "GH_TOKEN": "ghp-secret-value"},
                              capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")
        self.assertTrue(done.stderr.startswith("gh api:"), done.stderr)
        self.assertNotIn("ghp-secret-value", done.stderr)
        self.assertIn("[redacted]", done.stderr)

    def test_a_name_several_branches_answer_to_is_refused(self) -> None:
        # Names that differ only in case are one branch to a case-insensitive checkout.
        done = self.candidate({"feature/X-1": HEAD, "feature/x-1": OTHER}, "--key", "X-1")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")
        self.assertIn("github: 2 branches on o/n answer to feature/X-1 (feature/X-1, feature/x-1), not one; "
                      "not resolved", done.stderr)


class BitbucketCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_candidate_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.branches: dict[str, str] = {}
        self.calls: list[str] = []
        self.page_size = 100

    def answer(self, request, timeout=None):
        self.calls.append(request.full_url)
        url = urllib.parse.urlsplit(request.full_url)
        query = urllib.parse.parse_qs(url.query).get("q", [""])[0]
        # As Bitbucket's `~` does: every branch whose name contains the text, ignoring case.
        text = query.split('"')[1].lower() if '"' in query else ""
        values = [{"name": name, "target": {"hash": sha}} for name, sha in self.branches.items() if text in name.lower()]
        assert url.path.endswith("/refs/branches") and query.startswith("name ~ "), request.full_url
        # Paged, as Bitbucket pages: `page_size` values a page, and a `next` link while more are left.
        page = int(urllib.parse.parse_qs(url.query).get("page", ["1"])[0])
        body = {"values": values[(page - 1) * self.page_size:page * self.page_size]}
        if page * self.page_size < len(values):
            body["next"] = request.full_url.split("&page=")[0] + f"&page={page + 1}"
        return contextlib.closing(io.BytesIO(json.dumps(body).encode()))

    def candidate(self, *argv: str) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret"}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "candidate", *argv]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    def refused(self, *argv: str) -> str:
        with self.assertRaises(SystemExit) as refusal:
            self.candidate(*argv)
        return str(refusal.exception.code)

    def test_a_key_resolves_to_its_feature_branch_and_its_full_tip(self) -> None:
        self.branches = {"feature/X-1": HEAD, "feature/X-10": OTHER, "feature/X-1/spike": OTHER, "main": OTHER}
        self.assertEqual(self.candidate("--key", "X-1"), {"branch": "feature/X-1", "head": HEAD})

    def test_another_prefix_names_another_branch(self) -> None:
        self.branches = {"feature/X-1": OTHER, "story/X-1": HEAD}
        self.assertEqual(self.candidate("--key", "X-1", "--prefix", "story/"), {"branch": "story/X-1", "head": HEAD})

    def test_a_missing_branch_is_refused(self) -> None:
        # A branch that differs only in case is not this story's branch either.
        for branches in ({"feature/X-10": OTHER}, {"feature/x-1": OTHER}):
            with self.subTest(branches=branches):
                self.branches = branches
                self.assertIn("bitbucket: no branch feature/X-1 on ws/repo; not resolved", self.refused("--key", "X-1"))

    def test_a_name_several_branches_answer_to_is_refused(self) -> None:
        self.branches = {"feature/X-1": HEAD, "feature/x-1": OTHER}
        self.assertIn("bitbucket: 2 branches on ws/repo answer to feature/X-1 (feature/X-1, feature/x-1), not one; "
                      "not resolved", self.refused("--key", "X-1"))

    def test_a_name_a_branch_under_another_case_of_the_prefix_answers_to_is_refused(self) -> None:
        self.branches = {"feature/X-1": HEAD, "Feature/X-1": OTHER}
        self.assertIn("bitbucket: 2 branches on ws/repo answer to feature/X-1 (Feature/X-1, feature/X-1), not one; "
                      "not resolved", self.refused("--key", "X-1"))

    def test_every_page_of_the_listing_is_read(self) -> None:
        # The name's longer neighbours fill the first pages; the branch, or its twin, is only on a later one.
        neighbours = {f"feature/X-1{n}": OTHER for n in range(5)}
        self.page_size = 2
        self.branches = {**neighbours, "feature/X-1": HEAD}
        self.assertEqual(self.candidate("--key", "X-1"), {"branch": "feature/X-1", "head": HEAD})
        self.assertGreater(len(self.calls), 1)
        self.branches = {"feature/X-1": HEAD, **neighbours, "feature/x-1": OTHER}
        self.assertIn("2 branches on ws/repo answer to feature/X-1", self.refused("--key", "X-1"))

    def test_only_a_full_hash_is_a_tip(self) -> None:
        # The queue takes only a full object name; a short or overlong one must not reach it.
        sha256 = HEAD + HEAD[:24]
        self.branches = {"feature/X-1": sha256}
        self.assertEqual(self.candidate("--key", "X-1"), {"branch": "feature/X-1", "head": sha256})
        for tip in (HEAD[:12], HEAD + "0"):
            with self.subTest(tip=tip):
                self.branches = {"feature/X-1": tip}
                self.assertIn("not a full commit hash", self.refused("--key", "X-1"))



# A gh that answers only `pr view <url> --json headRefOid,reviews,statusCheckRollup`, from FAKE_GH_VIEW, and fails any
# other call, so a row proves which call `reviews` made.
FAKE_GH_VIEW = r"""#!/usr/bin/env python3
import json, os, sys
expected = ["pr", "view", "https://github.com/o/n/pull/3", "--json", "headRefOid,reviews,statusCheckRollup", "--repo", "o/n"]
if sys.argv[1:] != expected:
    sys.exit("fake gh: unexpected " + " ".join(sys.argv[1:]))
print(os.environ["FAKE_GH_VIEW"])
"""


class GitHubApprovalsTests(unittest.TestCase):
    """`reviews` returns the pull request's approvals: reviews in state APPROVED, each tied to its commit."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH_VIEW.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "FLOW_FORGE_REPOSITORY": "o/n"}

    def reviews(self, view: dict) -> dict:
        done = subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "reviews", "--url",
                               "https://github.com/o/n/pull/3", "--head", HEAD],
                              env={**self.env, "FAKE_GH_VIEW": json.dumps(view)}, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_approved_reviews_are_the_approvals_with_their_commit(self) -> None:
        view = {"headRefOid": HEAD, "statusCheckRollup": [], "reviews": [
            {"author": {"login": "codex-bot"}, "state": "APPROVED", "submittedAt": "2026-11-11T10:00:00Z",
             "body": "", "commit": {"oid": HEAD}},
            {"author": {"login": "claude-bot", "name": "Claude"}, "state": "APPROVED",
             "submittedAt": "2026-11-11T09:00:00Z", "body": "LGTM", "commit": {"oid": OTHER}},
            {"author": {"login": "human"}, "state": "CHANGES_REQUESTED", "submittedAt": "2026-11-11T11:00:00Z",
             "body": "no", "commit": {"oid": HEAD}},
            {"author": {"login": "old"}, "state": "DISMISSED", "submittedAt": "2026-11-11T08:00:00Z", "body": "",
             "commit": {"oid": OTHER}},
            {"author": {"login": "chatty"}, "state": "COMMENTED", "submittedAt": "2026-11-11T12:00:00Z", "body": "hm",
             "commit": {"oid": HEAD}}]}
        # In the order they were given.
        self.assertEqual(self.reviews(view)["approvals"], [
            {"account": "claude-bot", "name": "Claude", "at": "2026-11-11T09:00:00Z", "commit": OTHER},
            {"account": "codex-bot", "name": "codex-bot", "at": "2026-11-11T10:00:00Z", "commit": HEAD}])

    def test_a_later_request_for_changes_withdraws_an_approval_and_a_later_approval_restores_it(self) -> None:
        def by(state: str, at: str, commit: str = HEAD) -> dict:
            return {"author": {"login": "codex-bot"}, "state": state, "submittedAt": at, "body": "",
                    "commit": {"oid": commit}}
        # Listed out of time order: the latest by submittedAt decides, and a comment decides nothing.
        withdrawn = [by("CHANGES_REQUESTED", "2026-11-11T11:00:00Z"), by("APPROVED", "2026-11-11T10:00:00Z"),
                     by("COMMENTED", "2026-11-11T12:00:00Z")]
        self.assertEqual(self.reviews({"headRefOid": HEAD, "statusCheckRollup": [], "reviews": withdrawn})["approvals"],
                         [])
        restored = [*withdrawn, by("APPROVED", "2026-11-11T13:00:00Z", OTHER)]
        self.assertEqual(self.reviews({"headRefOid": HEAD, "statusCheckRollup": [], "reviews": restored})["approvals"],
                         [{"account": "codex-bot", "name": "codex-bot", "at": "2026-11-11T13:00:00Z", "commit": OTHER}])

    def test_a_dismissed_latest_review_withdraws_an_earlier_approval(self) -> None:
        reviews = [{"author": {"login": "codex-bot"}, "state": "APPROVED", "submittedAt": "2026-11-11T10:00:00Z",
                    "body": "", "commit": {"oid": OTHER}},
                   {"author": {"login": "codex-bot"}, "state": "DISMISSED", "submittedAt": "2026-11-11T11:00:00Z",
                    "body": "", "commit": {"oid": HEAD}}]
        self.assertEqual(self.reviews({"headRefOid": HEAD, "statusCheckRollup": [], "reviews": reviews})["approvals"],
                         [])

    def test_no_approval_is_an_empty_list(self) -> None:
        found = self.reviews({"headRefOid": HEAD, "statusCheckRollup": [], "reviews": []})
        self.assertEqual(found["approvals"], [])
        self.assertEqual(found["reviews"], [])

    def test_github_says_it_has_no_reports(self) -> None:
        # Null, not empty: a reviewer with `report` is refused under this adapter rather than waited on.
        found = self.reviews({"headRefOid": HEAD, "statusCheckRollup": [], "reviews": []})
        self.assertIn("reports", found)
        self.assertIsNone(found["reports"])

    def test_an_approval_without_its_commit_still_names_one(self) -> None:
        # Named empty, so the gate never takes it for an approval the forge ties to no commit.
        view = {"headRefOid": HEAD, "statusCheckRollup": [], "reviews": [
            {"author": {"login": "codex-bot"}, "state": "APPROVED", "submittedAt": "t", "body": ""}]}
        self.assertEqual(self.reviews(view)["approvals"], [{"account": "codex-bot", "name": "codex-bot", "at": "t",
                                                            "commit": ""}])


class BitbucketApprovalsTests(unittest.TestCase):
    """`reviews` returns the pull request's approvals: its participants with `approved`, tied to no commit."""

    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_approvals_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[str] = []
        self.participants: list[dict] = []

    def answer(self, request, timeout=None):
        # Only the paths `reviews` reads: the head's statuses, the comments, the pull request itself and the head's
        # reports.
        self.calls.append(request.full_url)
        answers = {f"{self.API}/commit/{HEAD}/statuses?pagelen=100": {"values": []},
                   f"{self.API}/pullrequests/7/comments?pagelen=100": {"values": []},
                   f"{self.API}/pullrequests/7": {"participants": self.participants},
                   f"{self.API}/commit/{HEAD}/reports": {"values": []}}
        assert request.get_method() == "GET" and request.full_url in answers, request.full_url
        return contextlib.closing(io.BytesIO(json.dumps(answers[request.full_url]).encode()))

    def reviews(self) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret"}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "reviews", "--url", self.URL, "--head", HEAD]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    def test_approving_participants_are_the_approvals_with_no_commit(self) -> None:
        self.participants = [
            {"user": {"uuid": "{codex}", "display_name": "Codex"}, "role": "REVIEWER", "approved": True,
             "state": "approved", "participated_on": "2026-11-11T10:00:00+00:00"},
            {"user": {"uuid": "{human}", "display_name": "Human"}, "role": "REVIEWER", "approved": False,
             "state": "changes_requested", "participated_on": "2026-11-11T11:00:00+00:00"},
            {"user": {"uuid": "{author}", "display_name": "Author"}, "role": "PARTICIPANT", "approved": False,
             "state": None, "participated_on": "2026-11-11T09:00:00+00:00"}]
        self.assertEqual(self.reviews()["approvals"],
                         [{"account": "{codex}", "name": "Codex", "at": "2026-11-11T10:00:00+00:00"}])
        self.assertIn(f"{self.API}/pullrequests/7", self.calls)

    def test_no_participant_is_an_empty_list(self) -> None:
        found = self.reviews()
        self.assertEqual(found["approvals"], [])
        self.assertEqual(found["checks"], [])
        self.assertEqual(found["reviews"], [])


class BitbucketReportsTests(unittest.TestCase):
    """`reviews` returns the Code Insights reports at exactly --head: external id, result, updated time, data."""

    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo"
    PR_HEAD = OTHER  # what the PR itself says its head is, when it has moved on

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_reports_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[str] = []
        self.reports: dict[str, list] = {}

    def answer(self, request, timeout=None):
        self.calls.append(request.full_url)
        answers = {f"{self.API}/commit/{HEAD}/statuses?pagelen=100": {"values": []},
                   f"{self.API}/pullrequests/7/comments?pagelen=100": {"values": []},
                   f"{self.API}/pullrequests/7": {"participants": [], "source": {"commit": {"hash": self.PR_HEAD[:12]}}}}
        for sha, values in self.reports.items():
            answers[f"{self.API}/commit/{sha}/reports"] = {"values": values}
        assert request.get_method() == "GET" and request.full_url in answers, request.full_url
        return contextlib.closing(io.BytesIO(json.dumps(answers[request.full_url]).encode()))

    def reviews(self) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret"}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "reviews", "--url", self.URL, "--head", HEAD]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                module.main()
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    @staticmethod
    def insight(external_id: str, result: str | None, updated: str = "2026-11-11T10:06:00+00:00", **extra) -> dict:
        return {"uuid": "{r-1}", "external_id": external_id, "title": "Review", "report_type": "TEST",
                "result": result, "created_on": "2026-11-11T10:01:00+00:00", "updated_on": updated, **extra}

    def test_the_heads_reports_are_returned_and_only_its_path_is_read(self) -> None:
        self.reports = {
            OTHER: [self.insight("primary-review", "PASSED")],
            HEAD: [self.insight("primary-review", "FAILED", data=[
                {"title": "Verdict", "type": "TEXT", "value": "Request changes"},
                {"title": "Findings", "type": "NUMBER", "value": 3}])],
        }
        found = self.reviews()
        self.assertEqual(found["reports"], [
            {"id": "primary-review", "result": "FAILED", "at": "2026-11-11T10:06:00+00:00",
             "data": [{"title": "Verdict", "type": "TEXT", "value": "Request changes"},
                      {"title": "Findings", "type": "NUMBER", "value": 3}]}])
        reads = [url for url in self.calls if url.endswith("/reports")]
        self.assertEqual(reads, [f"{self.API}/commit/{HEAD}/reports"])

    def test_no_report_at_the_head_is_an_empty_list_though_another_sha_has_one(self) -> None:
        self.reports = {OTHER: [self.insight("primary-review", "PASSED")], HEAD: []}
        self.assertEqual(self.reviews()["reports"], [])

    def test_each_report_at_the_head_is_listed_and_a_report_without_a_result_is_pending(self) -> None:
        self.reports = {HEAD: [self.insight("primary-review", "PASSED"), self.insight("codex-review", None),
                               self.insight("lint", "PENDING")]}
        found = self.reviews()["reports"]
        self.assertEqual([(r["id"], r["result"], r["data"]) for r in found],
                         [("primary-review", "PASSED", []), ("codex-review", "PENDING", []), ("lint", "PENDING", [])])

    def test_the_reports_pages_are_followed(self) -> None:
        second = f"{self.API}/commit/{HEAD}/reports?page=2"
        self.reports = {HEAD: [self.insight("a", "PASSED")]}
        original = self.answer

        def paged(request, timeout=None):
            if request.full_url == f"{self.API}/commit/{HEAD}/reports":
                self.calls.append(request.full_url)
                page = {"values": [self.insight("a", "PASSED")], "next": second}
                return contextlib.closing(io.BytesIO(json.dumps(page).encode()))
            if request.full_url == second:
                self.calls.append(request.full_url)
                page = {"values": [self.insight("b", "FAILED")]}
                return contextlib.closing(io.BytesIO(json.dumps(page).encode()))
            return original(request, timeout)
        self.answer = paged
        self.assertEqual([r["id"] for r in self.reviews()["reports"]], ["a", "b"])


if __name__ == "__main__":
    unittest.main()


# -- the PR review: each comment's account, and a transient failure's exit 75 ----------------------------------

# A gh that answers `pr view` with FAKE_GH_VIEW, or fails as gh does, with FAKE_GH_FAIL on stderr and exit 1.
REVIEW_GH = r'''#!/usr/bin/env python3
import os, sys
if os.environ.get("FAKE_GH_FAIL"):
    sys.exit(os.environ["FAKE_GH_FAIL"])
if sys.argv[1:3] != ["pr", "view"]:
    sys.exit("fake gh: unexpected " + " ".join(sys.argv[1:]))
print(os.environ["FAKE_GH_VIEW"])
'''


class GitHubReviewsTests(unittest.TestCase):
    URL = "https://github.com/o/n/pull/3"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = self.root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(REVIEW_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        view = {"headRefOid": HEAD, "statusCheckRollup": [],
                "reviews": [{"author": {"login": "review-bot"}, "submittedAt": "2026-01-01T00:00:30Z", "body": "fine"}]}
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "FLOW_FORGE_REPOSITORY": "o/n", "FAKE_GH_VIEW": json.dumps(view)}

    def reviews(self, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), "reviews", "--url", self.URL,
                               "--head", HEAD], env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def test_each_review_carries_its_authors_login_as_its_account(self) -> None:
        done = self.reviews()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["reviews"],
                         [{"author": "review-bot", "account": "review-bot", "at": "2026-01-01T00:00:30Z", "body": "fine"}])

    def test_a_finished_check_carries_its_completed_at_as_done_at(self) -> None:
        view = {"headRefOid": HEAD, "reviews": [], "statusCheckRollup": [
            {"name": "build", "conclusion": "SUCCESS", "startedAt": "2026-01-01T00:00:01Z",
             "completedAt": "2026-01-01T00:05:00Z"},
            {"name": "test", "status": "IN_PROGRESS", "startedAt": "2026-01-01T00:00:02Z",
             "completedAt": "0001-01-01T00:00:00Z"},
            {"context": "lint", "state": "PENDING"}]}
        done = self.reviews(FAKE_GH_VIEW=json.dumps(view))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["checks"], [
            {"name": "build", "state": "passed", "at": "2026-01-01T00:05:00Z", "doneAt": "2026-01-01T00:05:00Z"},
            {"name": "test", "state": "pending", "at": "0001-01-01T00:00:00Z"},
            {"name": "lint", "state": "pending", "at": ""}])

    def test_a_transient_failure_exits_75_and_any_other_exits_1(self) -> None:
        for said, code in (
            ("HTTP 503: Service Unavailable (https://api.github.com/graphql)", 75),
            ("HTTP 429: API rate limit exceeded", 75),
            ("Post \"https://api.github.com/graphql\": net/http: request canceled (Client.Timeout exceeded)", 75),
            ("Post \"https://api.github.com/graphql\": dial tcp 140.82.112.6:443: connect: connection refused", 75),
            ("HTTP 401: Bad credentials (https://api.github.com/graphql)", 1),
            ("HTTP 404: Not Found (https://api.github.com/repos/o/n/pulls/3)", 1),
        ):
            with self.subTest(said=said):
                # Each on a machine directory of its own: a rate limit backs off every later call on the account.
                done = self.reviews(FAKE_GH_FAIL=said, AGENT_SKILLS_MACHINE_DIR=tempfile.mkdtemp(dir=self.root))
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertIn(said.split(" (")[0][:30], done.stderr)


class BitbucketReviewsTests(unittest.TestCase):
    URL = "https://bitbucket.org/ws/repo/pull-requests/7"
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_review_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        self.calls: list[str] = []
        self.failure: Exception | None = None

    def answer(self, request, timeout=None):
        """Only the head's statuses, the PR's comments, the PR itself (its approvals) and the head's reports are
        answered; any other path fails the row."""
        self.calls.append(request.full_url)
        if self.failure is not None:
            raise self.failure
        if request.full_url == f"{self.API}/commit/{HEAD}/statuses?pagelen=100":
            body = {"values": [{"name": "pipe", "state": "SUCCESSFUL", "created_on": "2026-01-01T00:00:10+00:00",
                                "updated_on": "2026-01-01T00:09:10+00:00"},
                               {"name": "lint", "state": "INPROGRESS", "created_on": "2026-01-01T00:00:11+00:00",
                                "updated_on": "2026-01-01T00:01:00+00:00"},
                               {"name": "test", "state": "FAILED", "created_on": "2026-01-01T00:00:12+00:00",
                                "updated_on": "2026-01-01T00:02:00+00:00"},
                               {"name": "old", "state": "SUCCESSFUL", "created_on": "2026-01-01T00:00:13+00:00"}]}
        elif request.full_url == f"{self.API}/pullrequests/7/comments?pagelen=100":
            body = {"values": [{"user": {"display_name": "Review Bot", "uuid": "{u-1}"}, "updated_on": "2026-01-01T00:00:30+00:00",
                                "content": {"raw": "fine"}}]}
        elif request.full_url == f"{self.API}/pullrequests/7":
            body = {"participants": []}
        elif request.full_url == f"{self.API}/commit/{HEAD}/reports":
            body = {"values": []}
        else:
            raise AssertionError(f"an unexpected path: {request.full_url}")
        return contextlib.closing(io.BytesIO(json.dumps(body).encode()))

    def reviews(self) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        # A machine directory of its own each time: a rate limit backs off every later call on the account.
        machine = tempfile.TemporaryDirectory()
        self.addCleanup(machine.cleanup)
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret", "AGENT_SKILLS_MACHINE_DIR": machine.name}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "reviews", "--url", self.URL, "--head", HEAD]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                try:
                    module.main()
                except SystemExit as stopped:
                    return {"exit": stopped.code, "stderr": err.getvalue()}
            finally:
                sys.dont_write_bytecode = previous
        return json.loads(out.getvalue())

    def test_a_finished_status_carries_its_last_update_as_done_at(self) -> None:
        """A status no longer in progress finished when it was last updated; one still running has no doneAt."""
        self.assertEqual(self.reviews()["checks"], [
            {"name": "pipe", "state": "passed", "at": "2026-01-01T00:00:10+00:00", "doneAt": "2026-01-01T00:09:10+00:00"},
            {"name": "lint", "state": "pending", "at": "2026-01-01T00:00:11+00:00"},
            {"name": "test", "state": "failed", "at": "2026-01-01T00:00:12+00:00", "doneAt": "2026-01-01T00:02:00+00:00"},
            {"name": "old", "state": "passed", "at": "2026-01-01T00:00:13+00:00"}])  # no update time: no doneAt

    def test_each_comment_carries_its_authors_uuid_as_its_account(self) -> None:
        self.assertEqual(self.reviews()["reviews"], [{"author": "Review Bot", "account": "{u-1}",
                                                      "at": "2026-01-01T00:00:30+00:00", "body": "fine"}])

    def test_a_transient_failure_exits_75_and_any_other_exits_1(self) -> None:
        import urllib.error

        def http(code: int) -> urllib.error.HTTPError:
            return urllib.error.HTTPError(f"{self.API}/x", code, "said", {}, io.BytesIO(b"forge says no"))
        for what, failure, code in (
            ("a 503", http(503), 75),
            ("a 429", http(429), 75),
            ("a timeout", TimeoutError("timed out"), 75),
            ("a connection error", urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")), 75),
            ("a 401", http(401), 1),
            ("a 404", http(404), 1),
        ):
            with self.subTest(what):
                self.failure = failure
                answer = self.reviews()
                # sys.exit(message) exits 1, the message its code; exit 75 prints the message first.
                exited = 1 if isinstance(answer["exit"], str) else answer["exit"]
                said = answer["stderr"] if exited == 75 else answer["exit"]
                self.assertEqual(exited, code, answer)
                self.assertIn("bitbucket GET /commit/", said)
                self.assertNotIn("bb-secret", said)


# -- the forge budget: every call admitted by the account's budget, and a rate limit backing off the account ---------

# A gh that logs each call to FAKE_GH_LOG, fails as gh does with FAKE_GH_FAIL on stderr and exit 1, and otherwise
# answers `pr list` with one pull request and `pr view` with an open one.
BUDGET_GH = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_GH_FAIL"):
    sys.exit(os.environ["FAKE_GH_FAIL"])
if sys.argv[1:3] == ["pr", "list"]:
    print(json.dumps([{"url": "https://github.com/o/n/pull/3"}]))
elif sys.argv[1:3] == ["pr", "view"]:
    print(json.dumps({"headRefOid": "abc", "reviews": [], "statusCheckRollup": []}))
else:
    print("done")
"""


def forge_budget():
    """The product's forge budget module, as the adapters import it."""
    path = str(PRODUCT_ROOT / "skills/orchestrate-work/scripts")
    if path not in sys.path:
        sys.path.insert(0, path)
    import forge_budget as module  # noqa: E402
    return module


class GitHubBudgetTests(unittest.TestCase):
    TOKEN = "gh-budget-sentinel"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(BUDGET_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        gh.chmod(0o755)
        self.log = root / "gh.jsonl"
        self.machine = root / "machine"
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_LOG": str(self.log),
                    "FLOW_FORGE_REPOSITORY": "o/n", "GH_TOKEN": self.TOKEN,
                    "AGENT_SKILLS_MACHINE_DIR": str(self.machine)}
        self.budget = forge_budget().Budget("github.com", self.TOKEN, directory=self.machine)

    def adapter(self, *argv: str, **env: str) -> subprocess.CompletedProcess:
        self.log.write_text("")
        return subprocess.run([sys.executable, "-B", str(ADAPTERS / "forge_github.py"), *argv],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def document(self) -> dict:
        return json.loads(self.budget.path.read_text(encoding="utf-8"))

    def test_each_call_is_admitted_by_the_accounts_budget_in_its_subcommands_class(self) -> None:
        for argv, cls in ((["find", "--source", "feature/X-1"], "review"),
                          (["reviews", "--url", "https://github.com/o/n/pull/3", "--head", "abc"], "review"),
                          (["ready", "--url", "https://github.com/o/n/pull/3"], "merge")):
            with self.subTest(command=argv[0]):
                done = self.adapter(*argv)
                self.assertEqual(done.returncode, 0, done.stderr)
                last = self.document()["calls"][-1]
                self.assertEqual(last["class"], cls)
                self.assertIn("reportedAt", last)
        done = self.adapter("reviews", "--url", "https://github.com/o/n/pull/3", "--head", "abc",
                            FLOW_FORGE_PRIORITY="merge")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.document()["calls"][-1]["class"], "merge", "FLOW_FORGE_PRIORITY didn't override")
        done = self.adapter("find", "--source", "feature/X-1", FLOW_FORGE_PRIORITY="urgent")
        self.assertEqual(done.returncode, 1)
        self.assertIn("FLOW_FORGE_PRIORITY must be one of merge, review, snapshot", done.stderr)

    def test_a_rate_limit_gh_reports_backs_off_the_account_and_exits_75(self) -> None:
        for said in ("HTTP 429: Too Many Requests (https://api.github.com/graphql)",
                     "HTTP 403: API rate limit exceeded for user ID 1. (https://api.github.com/repos/o/n/pulls)",
                     "GraphQL: API rate limit exceeded for user ID 1.",
                     "HTTP 403: You have exceeded a secondary rate limit. Please wait a few minutes before you try again."):
            with self.subTest(said=said):
                self.budget.path.unlink(missing_ok=True)
                before = time.time()
                done = self.adapter("find", "--source", "feature/X-1", FAKE_GH_FAIL=said)
                self.assertEqual(done.returncode, 75, done.stderr)
                self.assertIn(said[:30], done.stderr)
                document = self.document()
                self.assertGreaterEqual(document["backoffUntil"], before + 60)
                self.assertLessEqual(document["backoffUntil"], time.time() + 60)
                self.assertTrue(document["backoffReason"].startswith("gh: "), document["backoffReason"])
        self.assertNotIn(self.TOKEN, self.budget.path.read_text(encoding="utf-8"))

    def test_an_ordinary_403_is_a_refusal_that_backs_off_nothing(self) -> None:
        done = self.adapter("ready", "--url", "https://github.com/o/n/pull/3",
                            FAKE_GH_FAIL="HTTP 403: Resource not accessible by integration (https://api.github.com/graphql)")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("Resource not accessible by integration", done.stderr)
        self.assertIsNone(self.document()["backoffUntil"])

    def test_a_call_held_past_its_wait_exits_75_naming_when_the_budget_opens_and_never_calls_gh(self) -> None:
        self.budget.report(status=429, headers={"retry-after": "600"})
        opens = self.document()["backoffUntil"]
        done = self.adapter("find", "--source", "feature/X-1", FLOW_FORGE_WAIT_SECONDS="1")
        self.assertEqual(done.returncode, 75, done.stderr)
        account = hashlib.sha256(self.TOKEN.encode()).hexdigest()[:8]
        self.assertIn(f"github: the forge budget for github.com account {account} is backing off", done.stderr)
        self.assertIn("opens at " + forge_budget().shown_time(opens), done.stderr)
        self.assertEqual(self.log.read_text(), "", "gh was called while the budget was held")
        self.assertNotIn(self.TOKEN, done.stderr)


class BitbucketAnswer(io.BytesIO):
    """An answer with a status and headers, as urlopen's."""

    def __init__(self, body: bytes, headers: dict) -> None:
        super().__init__(body)
        self.status, self.headers = 200, headers


class BitbucketBudgetTests(unittest.TestCase):
    API = "https://api.bitbucket.org/2.0/repositories/ws/repo"

    def setUp(self) -> None:
        self.spec = importlib.util.spec_from_file_location("forge_bitbucket_for_budget_tests",
                                                           ADAPTERS / "forge_bitbucket.py")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.machine = Path(temporary.name)
        self.budget = forge_budget().Budget("bitbucket.org", "bb-secret", directory=self.machine)
        self.failure: Exception | None = None
        self.headers: dict = {}

    def answer(self, request, timeout=None):
        if self.failure is not None:
            raise self.failure
        return BitbucketAnswer(json.dumps({"values": []}).encode(), self.headers)

    def find(self, **env: str) -> dict:
        module = importlib.util.module_from_spec(self.spec)
        with mock.patch.dict(os.environ, {"FLOW_FORGE_REPOSITORY": "ws/repo", "FLOW_FORGE_TOKEN_ENV": "FX_TOKEN",
                                          "FX_TOKEN": "bb-secret", "AGENT_SKILLS_MACHINE_DIR": str(self.machine), **env}), \
                mock.patch.object(sys, "argv", ["forge_bitbucket.py", "find", "--source", "feature/X-1"]), \
                mock.patch("urllib.request.urlopen", self.answer), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                self.spec.loader.exec_module(module)
                try:
                    module.main()
                except SystemExit as stopped:
                    exited = 1 if isinstance(stopped.code, str) else stopped.code
                    return {"exit": exited, "said": err.getvalue() if exited == 75 else str(stopped.code)}
            finally:
                sys.dont_write_bytecode = previous
        return {"exit": 0, "out": json.loads(out.getvalue())}

    def document(self) -> dict:
        return json.loads(self.budget.path.read_text(encoding="utf-8"))

    def test_a_429_with_retry_after_backs_off_the_account_until_then(self) -> None:
        import urllib.error
        self.failure = urllib.error.HTTPError(f"{self.API}/pullrequests", 429, "said", {"Retry-After": "30"},
                                              io.BytesIO(b"slow down"))
        before = time.time()
        answer = self.find()
        self.assertEqual(answer["exit"], 75, answer)
        document = self.document()
        self.assertGreaterEqual(document["backoffUntil"], before + 30)
        self.assertLessEqual(document["backoffUntil"], time.time() + 30)
        self.assertEqual(document["calls"][-1]["class"], "review")
        # The next call waits for it, past its own wait: held, and the forge isn't asked.
        self.failure = AssertionError("the forge was asked while the budget was held")
        answer = self.find(FLOW_FORGE_WAIT_SECONDS="1")
        self.assertEqual(answer["exit"], 75, answer)
        self.assertIn("bitbucket: the forge budget for bitbucket.org account", answer["said"])
        self.assertNotIn("bb-secret", answer["said"])

    def test_the_forges_rate_limit_headers_are_recorded_and_a_403_they_mark_is_a_rate_limit(self) -> None:
        self.headers = {"X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "990"}
        self.assertEqual(self.find()["exit"], 0)
        document = self.document()
        self.assertEqual((document["limit"], document["remaining"]), (1000, 990))
        import urllib.error
        self.failure = urllib.error.HTTPError(f"{self.API}/pullrequests", 403, "said",
                                              {"X-RateLimit-Remaining": "0"}, io.BytesIO(b"limited"))
        self.assertEqual(self.find()["exit"], 75)
        self.assertIsNotNone(self.document()["backoffUntil"])
