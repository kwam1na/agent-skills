"""Region claims follow the work: release and carry on landing, the carve, touching claims, the all-at-once report, claims-check and lead-claims."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.quiet_git import quieten

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/orchestrate-work/scripts"


def _load(name: str):
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(f"region_claims_{name}", SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


regions = _load("region_ownership")


class Repo:
    """A small repository: one file of numbered lines, changed and committed by the case."""

    def __init__(self, case: unittest.TestCase) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="region-claims-"))
        case.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q", "-b", "main")
        quieten(self.root)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=fx", "-c", "user.email=fx@example.test", "-c",
                               "commit.gpgsign=false", *args], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, files: dict[str, list[str]], message: str = "change") -> str:
        for path, lines in files.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("".join(lines))
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


def numbered(count: int, name: str = "line") -> list[str]:
    return [f"{name} {i}\n" for i in range(1, count + 1)]


def claim(lane: str, base: str, start: int, end: int, story: str | None = None, path: str = "f.txt") -> dict:
    made = {"lane": lane, "path": path, "baseHead": base, "start": start, "end": end}
    return {**made, "story": story} if story else made


class SettleTests(unittest.TestCase):
    """Decision 2 on the claims alone: what a landing releases, carries, keeps and marks for a regrant."""

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.lines = numbered(30)
        self.base = self.repo.commit({"f.txt": self.lines, "g.txt": numbered(5)}, "base")

    def land(self, lines: list[str]) -> str:
        return self.repo.commit({"f.txt": lines}, "land")

    def test_the_story_s_claim_is_released_and_its_lane_s_claim_is_carried_over_the_same_lines(self) -> None:
        own = claim("lane-1", self.base, 3, 8, "S1")
        lane = claim("lane-1", self.base, 10, 16)
        other = claim("lane-2", self.base, 20, 25)
        # The story replaced line 4 inside its own claim and lines 12 and 13 with three inside its lane's.
        landed = self.lines[:3] + ["four\n"] + self.lines[4:11] + ["a\n", "b\n", "c\n"] + self.lines[13:]
        merge = self.land(landed)
        result = regions.settle(self.repo.root, [own, lane, other], "S1", "lane-1", merge)
        self.assertEqual(result["released"], [own])
        self.assertEqual(result["carried"], [(lane, claim("lane-1", merge, 10, 17))])
        self.assertEqual(result["regions"], [claim("lane-1", merge, 10, 17), other])
        self.assertEqual(result["regrant"], [])
        # The carried claim covers the same lines at the merge, with the landed hunk inside.
        self.assertEqual(landed[9:16], self.lines[9:11] + ["a\n", "b\n", "c\n"] + self.lines[13:15])

    def test_a_carried_claim_keeps_its_story_and_is_released_when_that_story_lands(self) -> None:
        later = claim("lane-1", self.base, 10, 16, "S2")
        merge = self.land(self.lines[:11] + ["inside\n"] + self.lines[11:])
        result = regions.settle(self.repo.root, [later], "S1", "lane-1", merge)
        self.assertEqual(result["regions"], [{"lane": "lane-1", "path": "f.txt", "baseHead": merge, "start": 10,
                                              "end": 17, "story": "S2"}])
        second = self.repo.commit({"f.txt": self.lines[:11] + ["inside\n", "more\n"] + self.lines[11:]})
        released = regions.settle(self.repo.root, result["regions"], "S2", "lane-1", second)
        self.assertEqual((released["released"], released["regions"]), (result["regions"], []))

    def test_a_lane_claim_a_landed_hunk_crosses_at_an_edge_is_marked_for_a_regrant_not_carried(self) -> None:
        lane = claim("lane-1", self.base, 10, 16)
        merge = self.land(self.lines[:14] + ["x\n", "y\n", "z\n"] + self.lines[17:])  # replaces lines 15-17
        result = regions.settle(self.repo.root, [lane], "S1", "lane-1", merge)
        self.assertEqual(result["carried"], [])
        [marked] = result["regrant"]
        self.assertEqual({name: marked[name] for name in regions.COORDINATES}, lane)
        self.assertEqual(marked["regrant"]["merge"], merge)
        self.assertIn("crosses the span's edge", marked["regrant"]["reason"])
        self.assertEqual(result["regions"], [marked])

    def test_the_landing_lane_s_own_claim_with_an_insertion_at_its_edge_needs_a_regrant(self) -> None:
        lane = claim("lane-1", self.base, 10, 16)
        for name, landed in (("after", [*self.lines[:15], "after\n", *self.lines[15:]]),
                             ("before", [*self.lines[:9], "before\n", *self.lines[9:]])):
            with self.subTest(name):
                merge = self.land(landed)
                result = regions.settle(self.repo.root, [lane], "S1", "lane-1", merge)
                self.assertEqual(result["carried"], [])
                [marked] = result["regrant"]
                self.assertIn("sits at the span's edge", marked["regrant"]["reason"])

    def test_a_carry_onto_lines_another_claim_holds_at_the_merge_needs_a_regrant_instead(self) -> None:
        lane = claim("lane-1", self.base, 10, 16)
        merge = self.land([*self.lines[:11], "twelve\n", *self.lines[12:]])
        granted = claim("lane-2", merge, 14, 18)  # granted after the landing, before its settle
        result = regions.settle(self.repo.root, [lane, granted], "S1", "lane-1", merge)
        self.assertEqual(result["carried"], [])
        [marked] = result["regrant"]
        self.assertIn("would overlap lane-2's [14, 18)", marked["regrant"]["reason"])
        self.assertEqual(result["regions"], [marked, granted])

    def test_another_lane_s_claim_at_the_edge_of_a_landed_insertion_keeps_its_place_and_needs_a_regrant(self) -> None:
        own = claim("lane-1", self.base, 5, 10, "S1")
        neighbour = claim("lane-2", self.base, 10, 14)
        # The story's insertion after its last line sits at the edge both claims share.
        merge = self.land(self.lines[:9] + ["appended\n"] + self.lines[9:])
        result = regions.settle(self.repo.root, [own, neighbour], "S1", "lane-1", merge)
        self.assertEqual(result["carried"], [])
        [marked] = result["regrant"]
        self.assertEqual({name: marked[name] for name in regions.COORDINATES}, neighbour)
        self.assertEqual(result["regions"], [marked])

    def test_a_replaced_last_line_leaves_the_neighbouring_claim_mapping_as_it_was(self) -> None:
        own = claim("lane-1", self.base, 5, 10, "S1")
        neighbour = claim("lane-2", self.base, 10, 14)
        merge = self.land(self.lines[:8] + ["nine replaced\n"] + self.lines[9:])
        result = regions.settle(self.repo.root, [own, neighbour], "S1", "lane-1", merge)
        self.assertEqual((result["regions"], result["regrant"]), ([neighbour], []))

    def test_claims_the_landing_leaves_alone_keep_their_base_and_coordinates(self) -> None:
        untouched = claim("lane-2", self.base, 20, 25)
        elsewhere = claim("lane-2", self.base, 1, 3, path="g.txt")
        merge = self.land(["top\n"] + self.lines)  # shifts every line of f.txt: lane-2's claim still maps
        later = claim("lane-3", merge, 2, 4)  # granted at the merge: the merge is already in its history
        result = regions.settle(self.repo.root, [untouched, elsewhere, later], "S1", "lane-1", merge)
        self.assertEqual(result["regions"], [untouched, elsewhere, later])
        self.assertEqual((result["carried"], result["regrant"], result["released"]), ([], [], []))

    def test_the_merge_commit_is_found_for_a_squash_and_for_a_merge(self) -> None:
        main = self.base
        self.repo.git("checkout", "-q", "-b", "story")
        synced = self.repo.commit({"f.txt": ["story\n", *self.lines]})
        self.repo.git("checkout", "-q", "main")
        tree = self.repo.git("rev-parse", f"{synced}^{{tree}}")
        squash = self.repo.git("commit-tree", tree, "-p", main, "-m", "squash")
        self.repo.git("update-ref", "refs/heads/main", squash)
        self.assertEqual(regions.merge_commit(self.repo.root, "main", synced), squash)
        merged = self.repo.git("commit-tree", tree, "-p", squash, "-p", synced, "-m", "merge")
        self.repo.git("update-ref", "refs/heads/main", merged)
        self.assertEqual(regions.merge_commit(self.repo.root, "main", synced), squash)
        self.assertIsNone(regions.merge_commit(self.repo.root, main, synced))


class CarveTests(unittest.TestCase):
    """Decisions 4 and 5 on the claims alone: a carve's whole result, and touching claims made one."""

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.lines = numbered(40)
        self.old = self.repo.commit({"f.txt": self.lines}, "old")
        self.base = self.repo.commit({"f.txt": ["header\n", *self.lines]}, "base")

    def test_gives_cut_two_lanes_claims_and_every_written_claim_is_anchored_at_the_carve_s_base(self) -> None:
        one = claim("lane-1", self.old, 2, 12)          # [3, 13) at the base
        two = claim("lane-2", self.old, 14, 24, "S2")   # [15, 25) at the base
        far = claim("lane-3", self.old, 30, 35)         # no give touches it
        result = regions.carve(self.repo.root, [one, two, far], "f.txt", self.base,
                               [{"lane": "lane-3", "start": 10, "end": 18, "story": "S3"}])
        self.assertEqual(result["claims"], [
            claim("lane-1", self.base, 3, 10), claim("lane-2", self.base, 18, 25, "S2"), far,
            claim("lane-3", self.base, 10, 18, "S3")])
        self.assertEqual(result["removed"], [one, two])
        self.assertEqual(result["added"], [claim("lane-1", self.base, 3, 10), claim("lane-2", self.base, 18, 25, "S2"),
                                           claim("lane-3", self.base, 10, 18, "S3")])

    def test_a_give_touching_a_claim_of_its_lane_and_story_leaves_one_claim(self) -> None:
        held = claim("lane-1", self.old, 2, 7)  # [3, 8) at the base
        result = regions.carve(self.repo.root, [held], "f.txt", self.base, [{"lane": "lane-1", "start": 8, "end": 12}])
        self.assertEqual(result["claims"], [claim("lane-1", self.base, 3, 12)])
        self.assertEqual((result["removed"], result["added"]), ([held], [claim("lane-1", self.base, 3, 12)]))

    def test_a_carve_is_refused_whole_when_a_claim_on_the_path_does_not_map_or_gives_overlap(self) -> None:
        stale = claim("lane-1", self.base, 1, 3)  # the header line is not in the old blob
        with self.assertRaisesRegex(regions.RegionError, f"the file changed since {self.old[:12]} in {self.base[:12]} "):
            regions.carve(self.repo.root, [stale], "f.txt", self.old, [{"lane": "lane-2", "start": 5, "end": 9}])
        with self.assertRaisesRegex(regions.RegionError, "overlap"):
            regions.carve(self.repo.root, [], "f.txt", self.base,
                          [{"lane": "lane-2", "start": 5, "end": 9}, {"lane": "lane-3", "start": 8, "end": 12}])

    def test_touching_claims_of_one_lane_and_story_become_one_and_others_stay_apart(self) -> None:
        claims = [claim("lane-1", self.old, 2, 6), claim("lane-1", self.base, 7, 9),   # touch at 7 on the base
                  claim("lane-1", self.base, 9, 11, "S1"),                             # another story
                  claim("lane-2", self.base, 11, 13),                                   # another lane
                  claim("lane-1", self.base, 14, 16), claim("lane-1", self.base, 17, 19)]  # a line apart
        joined, runs = regions.coalesce(self.repo.root, claims, self.base)
        self.assertEqual(joined, [claim("lane-1", self.base, 3, 9), claims[2], claims[3], claims[4], claims[5]])
        self.assertEqual(runs, [claims[:2]])


class ForkTests(unittest.TestCase):
    """A claim granted after the lane's fork holds there while its file is unchanged since, and is refused naming what
    changed it."""

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.lines = numbered(20)
        self.fork = self.repo.commit({"f.txt": self.lines, "g.txt": ["g\n"]}, "the lane forks")

    def refusal(self, claimed: dict) -> list[str]:
        said = []
        for read in (regions.mapped, regions.carry_span):
            with self.assertRaises(regions.RegionError) as caught:
                read(self.repo.root, claimed, self.fork)
            said.append(str(caught.exception))
        return said

    def test_a_claim_ahead_of_the_target_on_an_unchanged_file_holds_as_recorded(self) -> None:
        later = self.repo.commit({"g.txt": ["g changed\n"]}, "another file")
        ahead = claim("lane-1", later, 8, 13)
        self.assertEqual(regions.mapped(self.repo.root, ahead, self.fork), (8, 13))
        self.assertEqual(regions.carry_span(self.repo.root, ahead, self.fork), (8, 13))

    def test_a_claim_ahead_of_the_target_on_a_changed_file_is_refused_naming_the_change(self) -> None:
        elsewhere = self.repo.commit({"g.txt": ["g changed\n"]}, "another file")
        changed = self.repo.commit({"f.txt": [*self.lines[:1], "line 2 changed\n", *self.lines[2:]]}, "change f")
        later = self.repo.commit({"g.txt": ["g again\n"]}, "another file again")
        again = self.repo.commit({"f.txt": [*self.lines[:1], "line 2 changed\n", *self.lines[2:19], "end\n"]},
                                 "change f again")
        for said in self.refusal(claim("lane-1", again, 8, 13)):
            self.assertIn(f"the file changed since {self.fork[:12]} in {again[:12]} (change f again), {changed[:12]} "
                          f"(change f). Regrant it at {self.fork[:12]}", said)
            self.assertIn("once the story has an aligned round", said)
            self.assertNotIn(elsewhere[:12], said)
            self.assertNotIn(later[:12] + " (", said)
            self.assertNotIn("outside the target base's history", said)
            self.assertNotIn("against the current base", said)

    def test_a_claim_off_the_target_s_history_is_refused_as_before_even_on_an_identical_file(self) -> None:
        off = self.repo.commit({"g.txt": ["g changed\n"]}, "another file")
        self.repo.git("checkout", "-q", "--detach", self.fork)
        target = self.repo.commit({"g.txt": ["g elsewhere\n"]}, "off that history")
        for read in (regions.mapped, regions.carry_span):
            with self.assertRaisesRegex(regions.RegionError, "outside the target base's history"):
                read(self.repo.root, claim("lane-1", off, 8, 13), target)

    def test_mapped_back_holds_a_claim_ahead_of_the_target_where_its_lines_read_the_same(self) -> None:
        below = self.repo.commit({"f.txt": [*self.lines[:17], "line 18 changed\n", *self.lines[18:]]}, "below it")
        self.assertEqual(regions.mapped(self.repo.root, claim("lane-1", below, 8, 13), self.fork, back=True), (8, 13))
        above = self.repo.commit({"f.txt": ["inserted\n", *self.lines[:17], "line 18 changed\n", *self.lines[18:]]},
                                 "above it")
        ahead = claim("lane-1", above, 9, 14)
        self.assertEqual(regions.mapped(self.repo.root, ahead, self.fork, back=True), (8, 13))
        with self.assertRaises(regions.RegionError) as caught:
            regions.mapped(self.repo.root, ahead, self.fork)
        self.assertIn(f"Regrant it at {self.fork[:12]}", str(caught.exception))

    def test_mapped_back_refuses_changed_claimed_lines_and_an_ambiguous_shift_as_before(self) -> None:
        inside = self.repo.commit({"f.txt": [*self.lines[:9], "line 10 changed\n", *self.lines[10:]]}, "inside it")
        # Three x lines at the fork and four ahead of it: the x the fork lacks could be the claim's own, and only the
        # check for a shift over repeated lines says so, since both diff algorithms and the round trip agree.
        fork = self.repo.commit({"f.txt": [*self.lines[:4], "x\n", "x\n", "x\n", *self.lines[8:]]}, "three x")
        repeated = self.repo.commit({"f.txt": [*self.lines[:4], "x\n", "x\n", "x\n", "x\n", *self.lines[8:]]},
                                    "four x")
        for ahead, target in ((claim("lane-1", inside, 8, 13), self.fork), (claim("lane-1", repeated, 3, 6), fork)):
            with self.subTest(anchor=ahead["baseHead"]), self.assertRaises(regions.RegionError) as caught:
                regions.mapped(self.repo.root, ahead, target, back=True)
            self.assertIn(f"Regrant it at {target[:12]}", str(caught.exception))
            self.assertNotIn("against the current base", str(caught.exception))

    def test_before_carries_follows_each_claim_s_own_carries_back_to_the_merge_base(self) -> None:
        from unittest import mock
        from tests.test_run_delivery_supervisor import loaded_run_delivery
        tool = loaded_run_delivery(self, "region_claims_before_carries")
        history = ["fork", "m1", "m2"]  # one line of base history: each landing's merge descends from the last
        carry = lambda lane, path, was, start, end, to, head: {
            "kind": "ownership.carried", "lane": lane, "data": {
                "path": path, "was": was, "from": {"first": start, "after": end},
                "to": {"first": to[0], "after": to[1]}, "base": {"ref": "base", "head": head}}}
        journal = [
            carry("lane-1", "r.txt", "fork", 50, 60, (10, 22), "m2"),  # older than the carry that made the claim
            carry("lane-1", "r.txt", "fork", 10, 20, (10, 21), "m1"),
            carry("lane-1", "r.txt", "fork", 29, 33, (30, 34), "m1"),
            carry("lane-1", "r.txt", "m1", 10, 21, (10, 22), "m2"),
            carry("lane-1", "r.txt", "m1", 30, 34, (31, 35), "m2"),
            carry("lane-1", "r.txt", "fork", 70, 80, (10, 21), "m2"),  # its to, at another merge
            carry("lane-1", "s.txt", "fork", 1, 2, (10, 22), "m2"),  # its to and merge, on another path
            carry("lane-2", "r.txt", "fork", 3, 4, (10, 22), "m2"),  # its to and merge, of another lane
            {"kind": "ownership.released", "lane": "lane-1", "data": {"path": "r.txt"}},
        ]
        claims = [claim("lane-1", "m2", 10, 22, path="r.txt"), claim("lane-1", "m2", 31, 35, path="r.txt"),
                  claim("lane-2", "fork", 40, 45, path="r.txt"), claim("lane-1", "m2", 1, 5, path="t.txt")]
        ancestor = lambda older, newer: history.index(older) <= history.index(newer)
        with mock.patch.object(tool, "load_state", return_value={"journal": journal}), \
                mock.patch.object(tool, "is_ancestor", side_effect=ancestor):
            at_fork = tool.before_carries(None, {}, claims, "fork")
            at_m1 = tool.before_carries(None, {}, claims, "m1")
            at_m2 = tool.before_carries(None, {}, claims, "m2")
        coordinates = lambda found: [(c["path"], c["baseHead"], c["start"], c["end"]) for c in found]
        # Carried twice, each claim goes back through both of its own carries; one no carry moved stays as it is.
        self.assertEqual(coordinates(at_fork), [("r.txt", "fork", 10, 20), ("r.txt", "fork", 29, 33),
                                                ("r.txt", "fork", 40, 45), ("t.txt", "m2", 1, 5)])
        self.assertEqual(coordinates(at_m1), [("r.txt", "m1", 10, 21), ("r.txt", "m1", 30, 34),
                                              ("r.txt", "fork", 40, 45), ("t.txt", "m2", 1, 5)])
        self.assertIs(at_m2, claims)

    def test_a_mode_change_since_the_target_is_refused_naming_it(self) -> None:
        elsewhere = self.repo.commit({"g.txt": ["g changed\n"]}, "another file")
        (self.repo.root / "f.txt").chmod(0o755)
        moded = self.repo.commit({}, "make it executable")
        for said in self.refusal(claim("lane-1", moded, 8, 13)):
            self.assertIn(f"the file changed since {self.fork[:12]} in {moded[:12]} (make it executable)", said)
            self.assertNotIn(elsewhere[:12], said)


class ReportTests(unittest.TestCase):
    """Decision 6: every hunk outside the lane's spans is named, not only the first."""

    def test_check_change_names_every_hunk_outside_and_problems_reads_the_same(self) -> None:
        repo = Repo(self)
        lines = numbered(20)
        base = repo.commit({"f.txt": lines})
        head = repo.commit({"f.txt": ["first\n", *lines[1:9], "inside\n", *lines[10:17], "near the end\n", *lines[18:]]})
        mine = [claim("lane-1", base, 8, 13)]
        spans, rows = regions.change_report(repo.root, "f.txt", base, head, mine)
        self.assertEqual(spans, [(8, 13)])
        self.assertEqual([(row["where"], row["claim"] is not None) for row in rows],
                         [("[1, 2)", False), ("[10, 11)", True), ("[18, 19)", False)])
        with self.assertRaisesRegex(regions.RegionError, r"\[1, 2\), \[18, 19\) are outside a single owned span"):
            regions.check_change(repo.root, "f.txt", base, head, mine)
        found = regions.problems(repo.root, "lane-1", base, head, ["f.txt"], mine)
        self.assertIn("[1, 2), [18, 19) are outside", found["f.txt"])


    def held(self, changed: list[str], mine: list[dict], others: list[dict]) -> list[tuple[str, bool]]:
        head = self.repo.commit({"f.txt": changed})
        _, rows = regions.change_report(self.repo.root, "f.txt", self.base, head, mine, others=others)
        return [(row["where"], row["claim"] is not None) for row in rows]

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.lines = numbered(20)
        self.base = self.repo.commit({"f.txt": self.lines})

    def test_an_insertion_at_a_span_s_edge_is_its_unless_another_lane_claims_the_far_side(self) -> None:
        lines, mine = self.lines, [claim("lane-1", self.base, 8, 13)]
        above, below = claim("lane-2", self.base, 5, 8), claim("lane-2", self.base, 13, 16)
        before, after = [*lines[:7], "new\n", *lines[7:]], [*lines[:12], "new\n", *lines[12:]]
        self.assertEqual(self.held(before, mine, [below]), [("insertion before line 8", True)])
        self.assertEqual(self.held(before, mine, [above]), [("insertion before line 8, next to lane-2's claim", False)])
        self.assertEqual(self.held(after, mine, [above]), [("insertion before line 13", True)])
        self.assertEqual(self.held(after, mine, [below]), [("insertion before line 13, next to lane-2's claim", False)])
        # The span's last line replaced by that line and new ones: an insertion just past it, the span's.
        more = [*lines[:12], "more\n", "and more\n", *lines[12:]]
        self.assertEqual(self.held(more, mine, [above]), [("insertion before line 13", True)])
        # A claim that ends where the other lane's begins is still another lane's: refused, naming it.
        self.assertEqual(self.held(more, mine, [claim("lane-3", self.base, 13, 14)]),
                         [("insertion before line 13, next to lane-3's claim", False)])

    def test_an_insertion_at_the_file_s_edge_is_the_span_s(self) -> None:
        lines = self.lines
        self.assertEqual(self.held(["new\n", *lines], [claim("lane-1", self.base, 1, 4)], [claim("lane-2", self.base, 4, 8)]),
                         [("insertion before line 1", True)])
        self.assertEqual(self.held([*lines, "new\n"], [claim("lane-1", self.base, 18, 21)],
                                   [claim("lane-2", self.base, 1, 18)]), [("insertion before line 21", True)])
        # No line lies past the file's edge, so even another lane's claim that no longer maps can't cover it.
        stale = claim("lane-2", self.repo.commit({"f.txt": [*lines, "later\n"]}, "a later base"), 4, 8)
        self.repo.git("checkout", "-q", "--detach", self.base)
        self.assertEqual(self.held(["new\n", *lines], [claim("lane-1", self.base, 1, 4)], [stale]),
                         [("insertion before line 1", True)])
        self.assertEqual(self.held([*lines, "new\n"], [claim("lane-1", self.base, 18, 21)], [stale]),
                         [("insertion before line 21", True)])
        self.assertEqual(self.held([*lines[:3], "new\n", *lines[3:]], [claim("lane-1", self.base, 1, 4)], [stale]),
                         [("insertion before line 4, next to lane-2's claim", False)])

    def test_an_insertion_between_spans_is_one_lane_s_and_refused_between_two_lanes(self) -> None:
        between = [*self.lines[:7], "new\n", *self.lines[7:]]
        ours = [claim("lane-1", self.base, 4, 8), claim("lane-1", self.base, 8, 13)]
        self.assertEqual(self.held(between, ours, []), [("insertion before line 8", True)])
        # The far side is the lane's own line, which no other lane's claim can cover, even one that no longer maps.
        stale = claim("lane-2", self.repo.commit({"f.txt": [*self.lines, "later\n"]}, "a later base"), 15, 18)
        self.repo.git("checkout", "-q", "--detach", self.base)
        self.assertEqual(self.held(between, ours, [stale]), [("insertion before line 8", True)])
        self.assertEqual(self.held(between, [claim("lane-1", self.base, 4, 8)], [claim("lane-2", self.base, 8, 13)]),
                         [("insertion before line 8, next to lane-2's claim", False)])

    def test_a_stale_claim_of_another_lane_refuses_only_an_edge_insertion_next_to_it(self) -> None:
        # Ahead of the base the change is judged at, with one of its own lines changed: it maps neither way.
        moved = self.repo.commit({"f.txt": [*self.lines[:5], "moved\n", *self.lines[6:]]}, "the base moves")
        stale = claim("lane-2", moved, 5, 8)
        with self.assertRaises(regions.RegionError):
            regions.mapped(self.repo.root, stale, self.base, back=True)
        # Ahead too, past a change above it alone: it maps back to where it sits, so it no longer covers line 13.
        above = self.repo.commit({"f.txt": [*self.lines[:2], "moved\n", *self.lines[3:]]}, "the base moves above")
        mapped_back = claim("lane-2", above, 5, 8)
        mine = [claim("lane-1", self.base, 8, 13)]
        self.repo.git("checkout", "-q", "--detach", self.base)
        inside = [*self.lines[:9], "inside\n", *self.lines[10:]]
        self.assertEqual(self.held(inside, mine, [stale]), [("[10, 11)", True)])
        edge = [*self.lines[:12], "new\n", *self.lines[12:]]
        self.assertEqual(self.held(edge, mine, [mapped_back]), [("insertion before line 13", True)])
        # Its back-mapped span [5, 8) still refuses an insertion at lane-1's first line, whose far side it holds.
        start = [*self.lines[:7], "new\n", *self.lines[7:]]
        self.assertEqual(self.held(start, mine, [mapped_back]), [("insertion before line 8, next to lane-2's claim", False)])
        self.assertEqual(self.held(edge, mine, [stale]), [("insertion before line 13, next to lane-2's claim", False)])
        found = regions.problems(self.repo.root, "lane-1", self.base, self.repo.git("rev-parse", "HEAD"), ["f.txt"],
                                 [*mine, stale])
        self.assertIn("insertion before line 13, next to lane-2's claim is outside", found["f.txt"])


class CarryTests(unittest.TestCase):
    """Decision 5 on the claims alone: a stale span carried past base hunks that miss its lines, or refused."""

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.lines = numbered(20)
        self.base = self.repo.commit({"f.txt": self.lines}, "base")

    def test_a_span_the_base_shifted_but_did_not_touch_is_carried(self) -> None:
        own = claim("lane-1", self.base, 8, 13)
        moved = self.repo.commit({"f.txt": ["top\n", *self.lines[:6], *self.lines[7:]]}, "around it")
        self.assertEqual(regions.carry_span(self.repo.root, own, moved), (8, 13))
        edge = self.repo.commit({"f.txt": ["top\n", *self.lines[:6], *self.lines[7:], "end\n"]}, "at its edge")
        self.assertEqual(regions.carry_span(self.repo.root, own, edge), (8, 13))
        at_start = self.repo.commit({"f.txt": [*self.lines[:7], "x\n", "y\n", *self.lines[7:]]}, "before its first line")
        with self.assertRaises(regions.RegionError):
            regions.mapped(self.repo.root, own, at_start)  # the edge insertion makes it stale
        self.assertEqual(regions.carry_span(self.repo.root, own, at_start), (10, 15))

    def test_a_base_edit_starting_at_the_span_s_end_carries_it_unchanged(self) -> None:
        own = claim("lane-1", self.base, 8, 13)
        inserted = self.repo.commit({"f.txt": [*self.lines[:12], "past it\n", *self.lines[12:]]}, "just past its last line")
        self.assertEqual(regions.carry_span(self.repo.root, own, inserted), (8, 13))
        replaced = self.repo.commit({"f.txt": [*self.lines[:12], "line 13 changed\n", *self.lines[13:]]}, "its next line")
        self.assertEqual(regions.carry_span(self.repo.root, claim("lane-1", inserted, 8, 13), replaced), (8, 13))

    def test_a_carry_is_refused_across_unrelated_history_or_a_mode_change(self) -> None:
        later = self.repo.commit({"f.txt": ["top\n", *self.lines]}, "a later base")
        self.repo.git("checkout", "-q", "--detach", self.base)
        elsewhere = self.repo.commit({"g.txt": ["other\n"]}, "off that history")
        with self.assertRaisesRegex(regions.RegionError, "outside the target base's history"):
            regions.carry_span(self.repo.root, claim("lane-1", later, 9, 14), elsewhere)
        (self.repo.root / "f.txt").chmod(0o755)
        moded = self.repo.commit({}, "make it executable")
        with self.assertRaisesRegex(regions.RegionError, "the base changed the file mode"):
            regions.carry_span(self.repo.root, claim("lane-1", self.base, 8, 13), moded)

    def test_a_hunk_ending_just_before_the_first_line_carries_and_one_touching_a_line_is_named(self) -> None:
        own = claim("lane-1", self.base, 8, 13)
        ending = self.repo.commit({"f.txt": [*self.lines[:5], "six\n", "seven\n", *self.lines[7:]]}, "lines 6-7")
        self.assertEqual(regions.carry_span(self.repo.root, own, ending), (8, 13))
        touched = self.repo.commit({"f.txt": [*self.lines[:5], "six\n", "seven\n", "eight\n", *self.lines[8:]]})
        with self.assertRaisesRegex(regions.RegionError, r"the base hunk \[6, 9\) since .* touches its lines"):
            regions.carry_span(self.repo.root, own, touched)
        inside = self.repo.commit({"f.txt": [*self.lines[:9], "in\n", *self.lines[9:]]}, "inside")
        with self.assertRaisesRegex(regions.RegionError, "the insertion before line 10"):
            regions.carry_span(self.repo.root, claim("lane-1", ending, 8, 13), inside)



# -- the commands ------------------------------------------------------------------------------------------------

def command_fixture(case: type, stories: dict[str, str]):
    """One delivery for a class: the supervised fixture, a third lane, ``stories`` added on their lanes, and the
    record started. Returns the fixture and the delivery file."""
    from tests.test_run_delivery import Fixture, add_story, installed_release, sh
    from tests.test_run_delivery_supervisor import supervised
    for name, value in vars(installed_release()).items():
        setattr(case, name, value)
    fx = Fixture(case.generation, case.receipt)
    case.addClassCleanup(fx.close)
    path = supervised(fx)
    d = json.loads(path.read_text())
    d["lanes"]["lane-3"] = {"owns": []}
    path.write_text(json.dumps(d, indent=2))
    for key, lane in stories.items():
        add_story(fx, path, key, lane=lane)
    sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
    code, out = fx.flow("lead-init", cwd=fx.main)
    assert code == 0, out
    return fx, path


class CommandCase(unittest.TestCase):
    fx = None

    def flow(self, *argv, cwd: Path | None = None, ok: bool | None = True) -> str:
        code, out = self.fx.flow(*argv, cwd=cwd or self.fx.main)
        if ok is True:
            self.assertEqual(code, 0, out)
        elif ok is False:
            self.assertNotEqual(code, 0, out)
        return out

    def push_base(self, files: dict[str, list[str]], message: str = "FX-1: the base moves") -> str:
        from tests.test_run_delivery import commit, sh
        for path, lines in files.items():
            (self.fx.main / path).parent.mkdir(parents=True, exist_ok=True)
            (self.fx.main / path).write_text("".join(lines))
        commit(self.fx.main, message)
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=self.fx.main)
        return sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()

    def land(self, key: str, files: dict[str, list[str]]) -> str:
        """A story's landing as the queue leaves it: its change on the base, then its candidate.merged."""
        head = self.push_base(files, f"Merge feature/{key}")
        self.state("journal", "--kind", "candidate.merged", "--subject", key, "--data", json.dumps({"head": head}))
        return head

    def state(self, *argv) -> None:
        from tests.test_run_delivery_supervisor import state_tool
        state_tool(self.fx, *argv)

    def record(self) -> dict:
        from tests.test_run_delivery_supervisor import record
        return record(self.fx)

    def claims(self, path: str) -> list[dict]:
        return [claim for claim in self.record()["state"].get("laneRegions", []) if claim["path"] == path]

    def entries(self, kind: str, since: int = 0) -> list[dict]:
        return [entry for entry in self.record()["journal"] if entry["kind"] == kind and entry["id"] > since]

    def last_id(self) -> int:
        return self.record()["journal"][-1]["id"]

    def one_pass(self) -> dict:
        from tests.test_run_delivery_supervisor import passes
        self.flow("lead-run", "--once")
        return passes(self.fx)[-1]

    def grant(self, path: str, lane: str, base: str, start: int, end: int, *more, ok: bool | None = True) -> str:
        return self.flow("lead-own", "--region", path, "--lane", lane, "--base", base, "--start", start, "--end", end,
                         *more, ok=ok)


class LandingTests(CommandCase):
    """Decisions 1 to 3 through the supervisor's pass: each merge settled once, in order, under the ownership lock."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx, _ = command_fixture(cls, {"FX-5": "lane-1", "FX-6": "lane-1", "FX-7": "lane-2", "FX-8": "lane-3",
                                          "FX-9": "lane-1", "FX-10": "lane-1", "FX-11": "lane-1", "FX-12": "lane-1",
                                          "FX-13": "lane-1"})
        doc = json.loads(subprocess.run([sys.executable, "-B", cls.fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                                         "--dir", cls.fx.tmp / "record", "show"], capture_output=True, text=True,
                                        check=True).stdout)
        cls.initialized = doc["state"].get("regionsSettled")

    def test_a_landing_releases_its_story_s_claim_carries_its_lane_s_and_flags_the_rest(self) -> None:
        lines = numbered(30, "a")
        base = self.push_base({"lib/a.txt": lines, "lib/b.txt": numbered(12, "b")})
        self.assertEqual(self.initialized, 0)
        self.one_pass()
        self.assertEqual(self.record()["state"]["regionsSettled"], 0)
        self.grant("lib/a.txt", "lane-1", base, 3, 8, "--story", "FX-5")
        self.grant("lib/a.txt", "lane-1", base, 10, 16)
        self.grant("lib/a.txt", "lane-2", base, 20, 25)
        self.grant("lib/b.txt", "lane-2", base, 4, 8)
        # FX-6 is in flight on a branch that began before the landing.
        from tests.test_run_delivery import sh
        sh("git", "push", "-q", "origin", f"{base}:refs/heads/feature/FX-6", cwd=self.fx.main)
        since = self.last_id()
        landed = [*lines[:3], "a four\n", *lines[4:11], "x\n", "y\n", "z\n", *lines[13:18], "crossing\n", *lines[20:]]
        merge = self.land("FX-5", {"lib/a.txt": landed, "lib/b.txt": numbered(5, "b") + ["b over\n"] + numbered(12, "b")[6:]})
        merged_id = self.last_id()
        sh("git", "push", "-q", "origin", f"{merge}:refs/heads/feature/FX-9", cwd=self.fx.main)  # began at the merge
        last = self.one_pass()
        state = self.record()["state"]
        self.assertEqual(state["regionsSettled"], merged_id, last.get("regions"))
        a = self.claims("lib/a.txt")
        self.assertEqual(a[0], {"lane": "lane-1", "path": "lib/a.txt", "baseHead": merge, "start": 10, "end": 17})
        self.assertEqual({k: a[1][k] for k in ("lane", "baseHead", "start", "end")},
                         {"lane": "lane-2", "baseHead": base, "start": 20, "end": 25})
        self.assertEqual(a[1]["regrant"]["merge"], merge)
        [released] = self.entries("ownership.released", since)
        self.assertEqual((released["lane"], released["subject"], released["data"]["span"], released["data"]["merge"]),
                         ("lane-1", "FX-5", {"first": 3, "after": 8}, merge))
        [carried] = self.entries("ownership.carried", since)
        self.assertEqual(carried["data"]["from"], {"first": 10, "after": 16})
        self.assertEqual(carried["data"]["to"], {"first": 10, "after": 17})
        self.assertEqual(carried["data"]["inFlight"], ["FX-6"])
        regrants = [item for item in last["needsYou"] if item["kind"] == "regrant"]
        self.assertEqual(sorted(item["text"].split(" on ")[1].split(" ")[0] for item in regrants), ["lib/a.txt", "lib/b.txt"])
        self.assertTrue(all(item["holding"] is False for item in regrants))
        self.assertEqual(sorted(item["said"]["headline"] for item in regrants),
                         ["Lane 2's lines in lib/a.txt need a regrant", "Lane 2's lines in lib/b.txt need a regrant"])
        self.assertTrue(all(item["said"]["clears"] and item["said"]["why"] for item in regrants))
        # A grant to another lane on the file succeeds past the flagged claim, and names it.
        out = self.grant("lib/a.txt", "lane-3", merge, 26, 30)
        self.assertIn("lane-2's [20, 25)", out)
        self.assertIn("needs a regrant", out)
        # A grant to lane-2 for one of its stories replaces none of its flagged claims, which are the lane's.
        self.grant("lib/a.txt", "lane-2", merge, 17, 20, "--story", "FX-7")
        self.assertTrue(any(c["lane"] == "lane-2" and "regrant" in c for c in self.claims("lib/a.txt")))
        # The flagged claim is regranted on a.txt, and revoked on b.txt: each clears its item.
        out = self.grant("lib/a.txt", "lane-2", merge, 21, 25)
        self.assertIn("replaces lane-2's [20, 25)", out)
        [b_claim] = self.claims("lib/b.txt")
        self.flow("lead-own", "--revoke-region", "lib/b.txt", "--lane", "lane-2", "--base", base, "--start", 4, "--end", 8)
        self.assertEqual(self.claims("lib/b.txt"), [])
        last = self.one_pass()
        self.assertEqual([item for item in last["needsYou"] if item["kind"] == "regrant"], [])
        self.assertFalse(any("regrant" in claim for claim in self.claims("lib/a.txt")))

    def test_a_round_taken_before_a_landing_carried_its_claim_reduces_and_carries_across_the_base_merge(self) -> None:
        import shlex
        from tests.test_run_delivery import commit, sh, write_results
        lines = numbered(30, "r")
        base = self.push_base({"lib/r.txt": lines})
        self.one_pass()
        self.grant("lib/r.txt", "lane-1", base, 10, 20)

        def changed(key: str, edited: list[str]) -> Path:
            self.flow("lead-assign", key, "--lane", "lane-1", "--title", key)
            wt = self.fx.lane(key)
            (wt / "lib/r.txt").write_text("".join(edited))
            commit(wt, f"{key}: change r")
            (wt / ".orchestration/review" / key).mkdir(parents=True)
            (wt / ".orchestration/review" / key / "context.md").write_text("- fixture evidence\n")
            return wt

        def prepared(key: str, edited: list[str]) -> Path:
            wt = changed(key, edited)
            self.flow("review-prepare", key, "--round", 1, cwd=wt)
            write_results(wt / ".orchestration/review" / key, 1, key, self.fx.lenses(wt))
            return wt

        # Both fork before the landing. FX-10 edits a line inside the claim and prepares its round; FX-11 edits the
        # line just past the claim, which the carried span covers at the fork's coordinates.
        inside = prepared("FX-10", [*lines[:14], "r 15 lane\n", *lines[15:]])
        reviewed = sh("git", "rev-parse", "HEAD", cwd=inside).stdout.strip()
        past = changed("FX-11", [*lines[:19], "r 20 lane\n", *lines[20:]])
        unmerged = prepared("FX-13", [*lines[:16], "r 17 lane\n", *lines[17:]])
        # lane-1's FX-5 lands a line inside the claim, and the settle carries the claim to the merge commit.
        since = self.last_id()
        merge = self.land("FX-5", {"lib/r.txt": [*lines[:12], "r landed\n", *lines[12:]]})
        self.one_pass()
        [carried] = [e for e in self.entries("ownership.carried", since) if e["data"]["path"] == "lib/r.txt"]
        self.assertEqual((carried["data"]["was"], carried["data"]["to"]), (base, {"first": 10, "after": 21}))
        self.assertEqual([(c["baseHead"], c["start"], c["end"]) for c in self.claims("lib/r.txt")], [(merge, 10, 21)])
        self.assertNotIn("writer_not_owned", self.flow("review-reduce", "FX-10", "--round", 1, cwd=inside))
        out = self.flow("review-prepare", "FX-11", "--round", 1, cwd=past, ok=False)
        self.assertIn("writer_not_owned", out)
        self.assertIn("[20, 21) is outside a single owned span [(10, 20)]", out)
        # A story forked after the landing edits the landed line inside the carried claim.
        after = prepared("FX-12", [*lines[:12], "r landed, edited\n", *lines[12:]])
        self.assertNotIn("writer_not_owned", self.flow("review-reduce", "FX-12", "--round", 1, cwd=after))

        def handed(key: str, wt: Path) -> None:
            sh("git", "push", "-q", "-u", "origin", f"HEAD:feature/{key}", cwd=wt)
            body = self.fx.tmp / f"{key}.md"
            body.write_text(f"{key}\n")
            self.flow("open-pr", key, "--title", f"{key}: r", "--body-file", body, cwd=wt)
            url = next(u for u, pr in json.loads((self.fx.tmp / "forge.json").read_text()).items()
                       if pr["source"] == f"feature/{key}")
            self.flow("gate", key, cwd=wt)
            self.flow("handoff", key, "--pr", url, cwd=wt)

        # FX-13 hands off without merging the base, and the lead accepts it as its review and hand-off judged it.
        self.flow("review-reduce", "FX-13", "--round", 1, cwd=unmerged)
        handed("FX-13", unmerged)
        self.assertNotIn("NOT accepted", self.flow("lead-accept", "FX-13"))
        # FX-10 merges the base and hands off with its review carried.
        out = self.flow("base-merge", "FX-10", cwd=inside)
        sh(*shlex.split(next(line for line in out.splitlines() if line.startswith("git merge "))), cwd=inside)
        head = sh("git", "rev-parse", "HEAD", cwd=inside).stdout.strip()
        handed("FX-10", inside)
        [hand] = [e for e in self.entries("candidate.handed", since) if e["subject"] == "FX-10"]
        self.assertEqual((hand["data"]["head"], hand["data"]["carry"]["from"], hand["data"]["carry"]["baseCommits"]),
                         (head, reviewed, [merge]))

    def test_a_merge_the_base_does_not_hold_yet_waits_and_one_it_never_will_is_said(self) -> None:
        from tests.test_run_delivery import sh
        lines = numbered(10, "m")
        base = self.push_base({"lib/m.txt": lines})
        self.one_pass()
        self.grant("lib/m.txt", "lane-1", base, 2, 5, "--story", "FX-5")
        (self.fx.main / "lib/m.txt").write_text("".join(["m top\n", *lines]))
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "Merge feature/FX-5", cwd=self.fx.main)
        head = sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()
        settled = self.record()["state"]["regionsSettled"]
        self.state("journal", "--kind", "candidate.merged", "--subject", "FX-5", "--data", json.dumps({"head": head}))
        last = self.one_pass()
        self.assertIn("isn't on origin/feature/FX-1 yet", last["regions"])
        self.assertEqual(self.record()["state"]["regionsSettled"], settled)
        self.assertEqual(len(self.claims("lib/m.txt")), 1)
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=self.fx.main)
        self.one_pass()
        self.assertEqual(self.claims("lib/m.txt"), [])
        self.assertEqual(self.record()["state"]["regionsSettled"], self.entries("candidate.merged")[-1]["id"])
        # A merge whose head never reaches the base, followed by one that does: the settle says so, and waits.
        sh("git", "checkout", "-q", "-b", "never", cwd=self.fx.main)
        (self.fx.main / "lib/m.txt").write_text("never\n")
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "never landed", cwd=self.fx.main)
        never = sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()
        sh("git", "checkout", "-q", "feature/FX-1", cwd=self.fx.main)
        self.state("journal", "--kind", "candidate.merged", "--subject", "FX-6", "--data", json.dumps({"head": never}))
        stuck = self.record()["state"]["regionsSettled"]
        self.land("FX-9", {"lib/m.txt": ["m later\n", *lines]})
        last = self.one_pass()
        self.assertIn("failed: can't find where FX-6", last["regions"])
        self.assertIn("though a later merge is there", last["regions"])
        self.assertEqual(self.record()["state"]["regionsSettled"], stuck)
        state = self.record()["state"]
        self.state("patch", "--writer", "lead", "--version", str(state["version"]), "--patch",
                   json.dumps({"regionsSettled": self.entries("candidate.merged")[-1]["id"]}))

    def test_a_story_landed_beside_two_outside_commits_settles_and_carries_its_lane_s_claim(self) -> None:
        from tests.test_run_delivery import commit, sh
        lines = numbered(12, "s")
        base = self.push_base({"lib/s.txt": lines})
        self.one_pass()
        self.grant("lib/s.txt", "lane-1", base, 2, 5, "--story", "FX-5")
        self.grant("lib/s.txt", "lane-1", base, 8, 10)
        main = self.fx.main
        # FX-5's synced head, from the base, changes a line inside its story's claim and one inside its lane's.
        sh("git", "checkout", "-q", "-b", "fx5-beside", base, cwd=main)
        (main / "lib/s.txt").write_text("".join([*lines[:3], "s story\n", *lines[4:8], "s lane\n", *lines[9:]]))
        commit(main, "FX-5: its change")
        head = sh("git", "rev-parse", "HEAD", cwd=main).stdout.strip()
        sh("git", "checkout", "-q", "feature/FX-1", cwd=main)
        # Two commits land on the base outside the queue, then the queue lands FX-5 beside them.
        for name in ("a", "b"):
            self.push_base({f"lib/outside-{name}.txt": [f"outside {name}\n"]}, f"FX-1: outside {name}")
        beside = sh("git", "rev-list", "--reverse", "HEAD~2..HEAD", cwd=main).stdout.split()
        sh("git", "merge", "-q", "--no-ff", "-m", "Merge feature/FX-5", head, cwd=main)
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=main)
        landed = sh("git", "rev-parse", "HEAD", cwd=main).stdout.strip()
        since = self.last_id()
        self.state("journal", "--kind", "candidate.merged", "--subject", "FX-5",
                   "--data", json.dumps({"head": head, "beside": beside}))
        merged_id = self.last_id()
        last = self.one_pass()
        self.assertEqual(self.record()["state"]["regionsSettled"], merged_id, last.get("regions"))
        self.assertEqual(self.claims("lib/s.txt"),
                         [{"lane": "lane-1", "path": "lib/s.txt", "baseHead": landed, "start": 8, "end": 10}])
        [released] = self.entries("ownership.released", since)
        self.assertEqual((released["subject"], released["data"]["merge"]), ("FX-5", landed))
        [carried] = self.entries("ownership.carried", since)
        self.assertEqual(carried["data"]["base"]["head"], landed)

    def test_the_settle_waits_for_the_ownership_lock(self) -> None:
        import fcntl
        lines = numbered(10, "l")
        base = self.push_base({"lib/l.txt": lines})
        self.one_pass()
        self.grant("lib/l.txt", "lane-1", base, 2, 5, "--story", "FX-5")
        self.land("FX-5", {"lib/l.txt": ["l top\n", *lines]})
        settled = self.record()["state"]["regionsSettled"]
        with (self.fx.tmp / "record/lane-ownership.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            passing = subprocess.Popen([sys.executable, "-B", str(self.fx.tool), "lead-run", "--once"], cwd=self.fx.main,
                                       env=self.fx.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: passing.poll() is None and (passing.kill(), passing.wait()))
            import time
            deadline = time.monotonic() + 60
            # The pass goes on past the settle only once the lock is free: until then the claim stays.
            while time.monotonic() < deadline and passing.poll() is None and not (self.fx.tmp / "flow-log").exists():
                time.sleep(0.2)
            time.sleep(3)
            self.assertIsNone(passing.poll())
            self.assertEqual(self.record()["state"]["regionsSettled"], settled)
            self.assertEqual(len(self.claims("lib/l.txt")), 1)
        self.assertEqual(passing.wait(timeout=120), 0)
        self.assertEqual(self.claims("lib/l.txt"), [])
        self.assertGreater(self.record()["state"]["regionsSettled"], settled)

    def test_merges_settle_in_order_once_and_a_record_from_an_earlier_release_is_seeded(self) -> None:
        lines = numbered(20, "c")
        base = self.push_base({"lib/c.txt": lines})
        self.one_pass()
        self.grant("lib/c.txt", "lane-2", base, 2, 6, "--story", "FX-7")
        self.grant("lib/c.txt", "lane-3", base, 10, 14, "--story", "FX-8")
        since = self.last_id()
        first = self.land("FX-7", {"lib/c.txt": ["c top\n", *lines]})
        second = self.land("FX-8", {"lib/c.txt": ["c top\n", *lines, "c end\n"]})
        # Granted at the second merge on the file the first changed: already in its history.
        self.grant("lib/c.txt", "lane-1", second, 16, 19)
        after_grant = self.claims("lib/c.txt")
        self.one_pass()
        released = [e for e in self.entries("ownership.released", since) if e["data"]["path"] == "lib/c.txt"]
        self.assertEqual([(entry["subject"], entry["data"]["merge"]) for entry in released], [("FX-7", first), ("FX-8", second)])
        self.assertEqual(self.claims("lib/c.txt"), [after_grant[-1]])
        self.assertEqual(self.record()["state"]["regionsSettled"], self.entries("candidate.merged")[-1]["id"])
        # A supervisor restarted after a settle repeats nothing.
        settled = self.record()["state"]["regionsSettled"]
        self.one_pass()
        self.assertEqual([e for e in self.entries("ownership.released", since) if e["data"]["path"] == "lib/c.txt"], released)
        self.assertEqual(self.record()["state"]["regionsSettled"], settled)

        # A record from an earlier release, with past merges and no settled id: seeded at the latest, settling none.
        d_lines = numbered(20, "d")
        base = self.push_base({"lib/d.txt": d_lines})
        self.one_pass()
        self.grant("lib/d.txt", "lane-1", base, 4, 10)
        self.grant("lib/d.txt", "lane-2", base, 12, 16)
        self.land("FX-6", {"lib/d.txt": [*d_lines[:5], "d inside\n", *d_lines[5:13], "d crossing\n", *d_lines[14:]]})
        state = self.record()["state"]
        self.state("patch", "--writer", "lead", "--version", str(state["version"]), "--patch", json.dumps({"regionsSettled": None}))
        before, since = self.claims("lib/d.txt"), self.last_id()
        last = self.one_pass()
        self.assertEqual(self.claims("lib/d.txt"), before)
        self.assertEqual([e["kind"] for e in self.record()["journal"] if e["id"] > since and e["kind"].startswith("ownership.")], [])
        self.assertEqual([item for item in last["needsYou"] if item["kind"] == "regrant"
                          and "lib/d.txt" in item["text"]], [])
        self.assertEqual(self.record()["state"]["regionsSettled"], self.entries("candidate.merged")[-1]["id"])



# A carve that meets version_stale: the first patch it sends finds a concurrent write already made, which changes a
# claim on the carved path, so the record moved under the carve's first read.
RACING_CARVE = r"""
import importlib.util, json, sys
tool, change = sys.argv[1], json.loads(sys.argv[2])
spec = importlib.util.spec_from_file_location("run_delivery", tool)
module = importlib.util.module_from_spec(spec)
sys.modules["run_delivery"] = module
spec.loader.exec_module(module)
real, fired = module.state_tool, []
def racing(*args, check=True):
    if args and args[0] == "patch" and not fired:
        fired.append(True)
        doc = module.load_state()
        regions = [dict(claim, **change["to"]) if all(claim.get(k) == v for k, v in change["match"].items()) else claim
                   for claim in doc["state"]["laneRegions"]]
        real("patch", "--writer", "lead", "--version", str(doc["state"]["version"]), "--set",
             json.dumps({"/laneRegions": regions}))
    return real(*args, check=check)
module.state_tool = racing
sys.argv = [tool, *sys.argv[3:]]
module.main()
"""


class GrantCarveTests(CommandCase):
    """Decisions 1, 3, 4 and 5 through lead-own: stories, grants past a stale claim, the carve, touching claims."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx, _ = command_fixture(cls, {"FX-5": "lane-1", "FX-7": "lane-2", "FX-8": "lane-3"})

    def unchanged(self, path: str, before: list[dict]) -> None:
        self.assertEqual(self.claims(path), before)

    def test_a_claim_names_a_story_of_its_lane_that_the_record_holds(self) -> None:
        base = self.push_base({"lib/s.txt": numbered(10, "s")})
        out = self.grant("lib/s.txt", "lane-1", base, 2, 4, "--story", "FX-99", ok=False)
        self.assertIn("FX-99", out)
        out = self.grant("lib/s.txt", "lane-1", base, 2, 4, "--story", "FX-7", ok=False)
        self.assertIn("FX-7 is lane-2's story, not lane-1's", out)
        self.unchanged("lib/s.txt", [])
        self.grant("lib/s.txt", "lane-1", base, 2, 4, "--story", "FX-5")
        self.grant("lib/s.txt", "lane-1", base, 6, 8)
        self.assertEqual([claim.get("story") for claim in self.claims("lib/s.txt")], ["FX-5", None])
        state = self.record()["state"]
        wrong = [dict(claim, story="FX-99") if claim["path"] == "lib/s.txt" else claim for claim in state["laneRegions"]]
        from tests.test_run_delivery import sh
        done = sh(sys.executable, "-B", self.fx.release / "skills/orchestrate-work/scripts/delivery_state.py", "--dir",
                  self.fx.tmp / "record", "patch", "--writer", "lead", "--version", state["version"], "--set",
                  json.dumps({"/laneRegions": wrong}), check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("/story: name a story the record holds", done.stdout + done.stderr)

    def test_a_claim_that_no_longer_maps_refuses_no_grant_and_a_grant_still_refuses_its_own_problems(self) -> None:
        lines = numbered(24, "e")
        base = self.push_base({"lib/e.txt": lines})
        self.grant("lib/e.txt", "lane-1", base, 4, 8)
        self.grant("lib/e.txt", "lane-2", base, 14, 18)
        newer = self.push_base({"lib/e.txt": [*lines[:7], "e edge\n", *lines[7:]]})  # at lane-1's end: it no longer maps
        before = self.claims("lib/e.txt")
        out = self.grant("lib/e.txt", "lane-3", newer, 10, 13)
        self.assertIn("lane-1's [4, 8) at", out)
        self.assertIn("needs a regrant", out)
        before = self.claims("lib/e.txt")
        out = self.grant("lib/e.txt", "lane-3", base, 6, 10, ok=False)  # its own span doesn't map to the current base
        self.assertIn("Regrant it against the current base", out)
        self.unchanged("lib/e.txt", before)
        out = self.grant("lib/e.txt", "lane-3", newer, 17, 20, ok=False)
        self.assertIn("overlaps lane-2's [15, 19)", out)
        self.unchanged("lib/e.txt", before)

    def test_a_carry_moves_spans_a_base_edit_shifted_and_refuses_all_when_one_was_touched(self) -> None:
        lines = numbered(30, "c")
        base = self.push_base({"lib/c.txt": lines})
        self.grant("lib/c.txt", "lane-1", base, 4, 8, "--story", "FX-5")
        self.grant("lib/c.txt", "lane-1", base, 12, 16)
        self.grant("lib/c.txt", "lane-2", base, 20, 24)
        # The base inserts at the edge of both of lane-1's claims, touching neither one's lines: neither maps now.
        newer = self.push_base({"lib/c.txt": [*lines[:3], "c above\n", *lines[3:11], "c between\n", *lines[11:]]})
        since = self.last_id()
        before = self.claims("lib/c.txt")
        out = self.flow("lead-own", "--carry", "lib/c.txt", "--lane", "lane-1", "--story", "FX-5")
        self.assertIn(f"carried lane-1's for FX-5 [4, 8) at {base[:12]} to lane-1's for FX-5 [5, 9) at {newer[:12]}", out)
        self.assertIn("line 5: 'c 4' ... line 8: 'c 7'", out)
        self.assertEqual(self.claims("lib/c.txt"), [claim("lane-1", newer, 5, 9, "FX-5", "lib/c.txt"), *before[1:]])
        [carried] = self.entries("ownership.carried", since)
        self.assertEqual((carried["lane"], carried["subject"]), ("lane-1", "FX-5"))
        self.assertEqual(carried["data"], {"path": "lib/c.txt", "from": {"first": 4, "after": 8},
                                           "to": {"first": 5, "after": 9}, "was": base,
                                           "base": {"ref": "feature/FX-1", "head": newer}, "story": "FX-5", "by": "lead"})
        # Another base edit touches the lane's other claim; a carry of the lane's claims writes neither.
        touched = self.push_base({"lib/c.txt": [*lines[:3], "c above\n", *lines[3:11], "c between\n", *lines[11:13],
                                                "c 14 changed\n", *lines[14:]]})
        before = self.claims("lib/c.txt")
        since = self.last_id()
        out = self.flow("lead-own", "--carry", "lib/c.txt", "--lane", "lane-1", ok=False)
        self.assertIn("the carry of lib/c.txt writes nothing: lane-1's [12, 16) at", out)
        # The insertion before line 12 sits at the claim's edge, outside its lines: only the hunk inside is named.
        self.assertIn("the base hunk [14, 15) since", out)
        self.assertIn("touches its lines. Regrant it against the current base", out)
        self.assertNotIn("FX-5", out)  # the claim carried to the base before maps: only the touched one is named
        self.unchanged("lib/c.txt", before)
        self.assertEqual(self.entries("ownership.carried", since), [])
        for argv, said in ((("--lane", "lane-3"), "lane-3 has no region claim on lib/c.txt"),
                           (("--lane", "lane-1", "--start", 1), "it takes --lane and --story only"),
                           (("--lane", "lane-2", "--story", "FX-5"), "FX-5 is lane-1's story, not lane-2's")):
            with self.subTest(argv=argv):
                self.assertIn(said, self.flow("lead-own", "--carry", "lib/c.txt", *argv, ok=False))
        # Another lane's span, shifted by the same edits, carries on its own, and carrying it again changes nothing.
        out = self.flow("lead-own", "--carry", "lib/c.txt", "--lane", "lane-2")
        self.assertIn(f"carried lane-2's [20, 24) at {base[:12]} to lane-2's [22, 26) at {touched[:12]}", out)
        self.assertEqual(self.claims("lib/c.txt"), [*before[:2], claim("lane-2", touched, 22, 26, path="lib/c.txt")])
        self.assertIn(f"lane-2's claims on lib/c.txt are already at {touched[:12]}",
                      self.flow("lead-own", "--carry", "lib/c.txt", "--lane", "lane-2"))

    def test_a_carve_writes_the_whole_new_set_of_claims_or_nothing(self) -> None:
        lines = numbered(40, "f")
        base = self.push_base({"lib/f.txt": lines})
        self.grant("lib/f.txt", "lane-1", base, 2, 12)
        self.grant("lib/f.txt", "lane-2", base, 14, 24, "--story", "FX-7")
        newer = self.push_base({"lib/f.txt": ["f top\n", *lines]})
        # A --base older than the current base, whose result doesn't map to it: the base inserted above line 1.
        before = self.claims("lib/f.txt")
        out = self.flow("lead-own", "--carve", "lib/f.txt", "--base", base, "--give", "lane-3:1-2", ok=False)
        self.assertIn("lib/f.txt [1, 2)", out)
        self.unchanged("lib/f.txt", before)
        since = self.last_id()
        out = self.flow("lead-own", "--carve", "lib/f.txt", "--give", "lane-3:10-18@FX-8", "--give", "lane-1:30-33")
        self.assertIn(f"carved lib/f.txt at {newer}", out)
        claim_ = lambda lane, start, end, story=None: claim(lane, newer, start, end, story, "lib/f.txt")
        self.assertEqual(self.claims("lib/f.txt"), [claim_("lane-1", 3, 10), claim_("lane-2", 18, 25, "FX-7"),
                                                    claim_("lane-3", 10, 18, "FX-8"), claim_("lane-1", 30, 33)])
        [carved] = self.entries("ownership.carved", since)
        self.assertEqual(carved["data"]["base"]["head"], newer)
        self.assertEqual([(c["lane"], c["start"], c["end"], c["baseHead"]) for c in carved["data"]["removed"]],
                         [("lane-1", 2, 12, base), ("lane-2", 14, 24, base)])
        self.assertEqual(len(carved["data"]["added"]), 4)
        before = self.claims("lib/f.txt")
        for gives, said in ((["lane-3:34-38", "lane-1:36-39"], "overlap"), (["lane-9:34-38"], "lane-9"),
                            (["lane-3:34-38@FX-7"], "FX-7 is lane-2's story")):
            with self.subTest(gives=gives):
                out = self.flow("lead-own", "--carve", "lib/f.txt", *[a for g in gives for a in ("--give", g)], ok=False)
                self.assertIn(said, out)
                self.unchanged("lib/f.txt", before)
        # A claim on the path that no longer maps to --base refuses the carve.
        self.push_base({"lib/f.txt": ["f top\n", *lines[:31], "f edge\n", *lines[31:]]})  # at lane-1's [30, 33)
        out = self.flow("lead-own", "--carve", "lib/f.txt", "--give", "lane-2:36-39", ok=False)
        self.assertIn("the carve of lib/f.txt changes nothing", out)
        self.assertIn("Regrant it against the current base", out)
        self.unchanged("lib/f.txt", before)

    def test_a_carve_that_meets_a_concurrent_write_is_computed_again_over_it(self) -> None:
        lines = numbered(30, "g")
        base = self.push_base({"lib/g.txt": lines})
        self.grant("lib/g.txt", "lane-2", base, 10, 20)
        since = self.last_id()
        from tests.test_run_delivery import sh
        change = {"match": {"path": "lib/g.txt", "lane": "lane-2"}, "to": {"end": 18}}
        done = sh(sys.executable, "-B", "-c", RACING_CARVE, self.fx.tool, json.dumps(change), "lead-own", "--carve",
                  "lib/g.txt", "--give", "lane-3:16-22", cwd=self.fx.main, env=self.fx.env, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.claims("lib/g.txt"), [claim("lane-2", base, 10, 16, path="lib/g.txt"),
                                                    claim("lane-3", base, 16, 22, path="lib/g.txt")])
        [carved] = self.entries("ownership.carved", since)
        self.assertEqual([(c["lane"], c["start"], c["end"]) for c in carved["data"]["removed"]], [("lane-2", 10, 18)])

    def test_touching_spans_of_one_lane_and_story_become_one_and_others_stay_two(self) -> None:
        lines = numbered(30, "h")
        base = self.push_base({"lib/h.txt": lines})
        self.grant("lib/h.txt", "lane-1", base, 2, 6)
        out = self.grant("lib/h.txt", "lane-1", base, 6, 9)
        self.assertIn("made one claim", out)
        self.assertEqual(self.claims("lib/h.txt"), [claim("lane-1", base, 2, 9, path="lib/h.txt")])
        out = self.grant("lib/h.txt", "lane-1", base, 5, 11)  # overlapping its own claim: made one, not refused
        self.assertIn("made one claim", out)
        self.assertEqual(self.claims("lib/h.txt"), [claim("lane-1", base, 2, 11, path="lib/h.txt")])
        # An edit replacing lines across the old boundary now lies in one span.
        head = self.push_base({"lib/h.txt": [*lines[:4], "h five\n", "h six\n", *lines[6:]]}, "FX-1: across the boundary")
        regions_ = _load("region_ownership")
        regions_.check_change(self.fx.main, "lib/h.txt", base, head, self.claims("lib/h.txt"))
        self.grant("lib/h.txt", "lane-2", head, 11, 12)
        self.grant("lib/h.txt", "lane-1", head, 12, 14, "--story", "FX-5")
        self.grant("lib/h.txt", "lane-1", head, 14, 16)
        self.grant("lib/h.txt", "lane-1", head, 17, 19)
        self.assertEqual(len(self.claims("lib/h.txt")), 5)
        # Over its own lane's claim of another story (here, of none), a grant is still refused.
        before = self.claims("lib/h.txt")
        out = self.grant("lib/h.txt", "lane-1", head, 13, 15, "--story", "FX-5", ok=False)
        self.assertIn("overlaps lane-1's [14, 16)", out)
        self.unchanged("lib/h.txt", before)
        self.grant("lib/h.txt", "lane-3", head, 16, 17)



class ClaimsCheckTests(CommandCase):
    """Decisions 6 to 8: every problem in one refusal, claims-check's requests, and lead-claims against the queue."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx, _ = command_fixture(cls, {"FX-5": "lane-1", "FX-7": "lane-2", "FX-8": "lane-3", "FX-9": "lane-3",
                                               "FX-6": "lane-2"})

    def requests(self, out: str) -> list[list[str]]:
        import shlex
        return [shlex.split(line.split("run_delivery.py ", 1)[1].split("   (", 1)[0])
                for line in out.splitlines() if "run_delivery.py lead-own " in line]

    def test_claims_check_lists_what_it_needs_and_the_lead_s_requests_settle_it(self) -> None:
        from tests.test_run_delivery import commit, sh
        k = numbered(30, "k")
        base = self.push_base({"lib/k.txt": k, "lib/del.txt": ["gone\n"], "lib/mode.sh": ["echo\n"],
                               "lib/whole.txt": ["whole\n"]})
        self.grant("lib/k.txt", "lane-1", base, 5, 10)
        self.grant("lib/k.txt", "lane-2", base, 20, 25)
        wt = self.fx.lane("FX-5")
        doc = self.record()
        self.assertIn("nothing more to claim", self.flow("claims-check", "FX-5", cwd=wt))
        self.assertEqual(self.record(), doc)
        # Another lane's change lands on the base after the branch began.
        self.push_base({"lib/k.txt": [*k[:27], "k landed\n", *k[28:]]})
        (wt / "lib/k.txt").write_text("".join([*k[:6], "k inside\n", *k[7:9], "k at the edge\n", *k[9:14], "k outside\n",
                                               *k[15:]]))
        (wt / "lib/new.txt").write_text("new\n")
        (wt / "lib/del.txt").unlink()
        (wt / "lib/mode.sh").chmod(0o755)
        (wt / "lib/whole.txt").write_text("changed\n")
        commit(wt, "FX-5: five changes")
        code, out = self.fx.flow("claims-check", "FX-5", cwd=wt)
        self.assertEqual(code, 1, out)
        for said in ("lib/k.txt [7, 8): inside lane-1's", "lib/k.txt insertion before line 10: inside lane-1's [5, 10)",
                     "lib/k.txt [15, 16): outside lane-1's spans",
                     "lib/new.txt: needs a whole-file claim", "lib/del.txt: needs a whole-file claim",
                     "lib/mode.sh: needs a whole-file claim", "lib/whole.txt: needs a whole-file claim"):
            self.assertIn(said, out)
        self.assertNotIn("[28, 29)", out)
        requests = self.requests(out)
        self.assertEqual(len(requests), 5, out)
        for argv in requests:
            self.flow(*argv)
        self.assertIn("nothing more to claim", self.flow("claims-check", "FX-5", cwd=wt))
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-5", cwd=wt)
        out = self.flow("lead-claims", "FX-5")
        self.assertIn("FX-5 (lane-1), its pushed branch feature/FX-5", out)
        self.assertIn("the queue would accept its ownership", out)
        self.assertIn("holds lib/k.txt insertion before line 10: inside lane-1's", out)

    def test_every_problem_is_refused_at_once_and_lead_claims_judges_as_the_queue_does(self) -> None:
        from tests.test_run_delivery import sh
        from tests.test_run_delivery_supervisor import hand_off, queue_run
        r = numbered(30, "r")
        base = self.push_base({"lib/r.txt": r})
        self.grant("lib/r.txt", "lane-2", base, 4, 20)
        self.flow("lead-own", "--grant", "lib/r-new.txt", "--lane", "lane-2")
        changed = [*r[:4], "r five\n", *r[5:15], "r sixteen\n", *r[16:]]
        refusals = {}

        def narrowed(wt: Path, url: str) -> None:
            self.flow("lead-own", "--revoke-region", "lib/r.txt", "--lane", "lane-2", "--base", base, "--start", 4, "--end", 20)
            self.flow("lead-own", "--revoke", "lib/r-new.txt", "--lane", "lane-2")
            self.grant("lib/r.txt", "lane-2", base, 8, 12)
            refusals["prepare"] = self.flow("review-prepare", "FX-7", "--round", "2", cwd=wt, ok=False)
            refusals["handoff"] = self.flow("handoff", "FX-7", "--pr", url, cwd=wt, ok=False)
            self.flow("lead-own", "--revoke-region", "lib/r.txt", "--lane", "lane-2", "--base", base, "--start", 8, "--end", 12)
            self.grant("lib/r.txt", "lane-2", base, 4, 20)
            self.flow("lead-own", "--grant", "lib/r-new.txt", "--lane", "lane-2")

        wt = hand_off(self.fx, "FX-7", "lane-2", files={"lib/r.txt": "".join(changed), "lib/r-new.txt": "new\n"},
                      before=narrowed)
        handed = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        self.flow("lead-own", "--revoke", "lib/r-new.txt", "--lane", "lane-2")
        self.flow("lead-own", "--revoke-region", "lib/r.txt", "--lane", "lane-2", "--base", base, "--start", 4, "--end", 20)
        self.grant("lib/r.txt", "lane-2", base, 8, 12)
        refusals["accept"] = self.flow("lead-accept", "FX-7", ok=False)
        for step, out in refusals.items():
            with self.subTest(step=step):
                self.assertIn("writer_not_owned" if step != "accept" else "changes files outside lane-2's", out)
                self.assertIn("lib/r.txt: [5, 6), [16, 17) are outside a single owned span", out)
                self.assertIn("lib/r-new.txt", out)
        self.flow("lead-own", "--revoke-region", "lib/r.txt", "--lane", "lane-2", "--base", base, "--start", 8, "--end", 12)
        self.grant("lib/r.txt", "lane-2", base, 4, 20)
        self.flow("lead-own", "--grant", "lib/r-new.txt", "--lane", "lane-2")
        self.flow("lead-accept", "FX-7")
        # A pushed branch that conflicts with the base.
        conflicting = self.fx.lane("FX-8")
        (conflicting / "lib/r.txt").write_text("".join([*r[:25], "r mine\n", *r[26:]]))
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "FX-8: conflicting", cwd=conflicting)
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-8", cwd=conflicting)
        # The base moves with an insertion at lane-2's span's end, so its claim no longer maps.
        self.push_base({"lib/r.txt": [*r[:19], "r at the edge\n", *r[19:25], "r theirs\n", *r[26:]]})
        out = self.flow("lead-claims")
        self.assertIn(f"FX-7 (lane-2), its handed head {handed[:12]}", out)
        self.assertIn("the queue would refuse it: region ownership refused lane-2's changes: lib/r.txt", out)
        self.assertIn("FX-8 (lane-3), its pushed branch feature/FX-8", out)
        self.assertIn("conflicts with", out)
        self.assertNotIn("FX-2", out)
        reason = out.split("region ownership refused lane-2's changes: ", 1)[1].splitlines()[0]
        queue_run(self.fx, "FX-7")
        [stopped] = [entry for entry in self.entries("candidate.stopped") if entry["subject"] == "FX-7"]
        self.assertEqual(stopped["data"]["reason"], "unreviewed_change")
        self.assertIn(reason, stopped["data"]["detail"])
        # A newer push after the hand-off: lead-claims checks the handed head.
        (wt / "lib/r-new.txt").write_text("newer\n")
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "FX-7: newer", cwd=wt)
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-7", cwd=wt)
        self.assertIn(f"FX-7 (lane-2), its handed head {handed[:12]}", self.flow("lead-claims", "FX-7"))

    def test_claims_check_wait_returns_once_the_lead_grants_the_last_request_and_names_what_remains_when_time_runs_out(
            self) -> None:
        import subprocess
        import sys
        import time
        from tests.test_run_delivery import CACHED_MAIN, commit
        w = numbered(20, "w")
        self.push_base({"lib/w.txt": w})
        wt = self.fx.lane("FX-9")
        (wt / "lib/w.txt").write_text("".join([*w[:2], "w three, changed\n", *w[3:]]))
        commit(wt, "FX-9: one line")
        # Nothing granted: the wait runs out and exits 1, naming what is still needed.
        code, out = self.fx.flow("claims-check", "FX-9", "--wait", "1", cwd=wt)
        self.assertEqual(code, 1, out)
        self.assertIn("lib/w.txt: needs a whole-file claim", out)
        self.assertIn("still needs a claim after 1s", out)
        [request] = self.requests(out[out.index("still needs a claim after 1s"):])
        # The lead grants the file while a longer wait polls: it exits 0 as soon as the grant covers the request.
        proc = subprocess.Popen([sys.executable, "-B", CACHED_MAIN, str(self.fx.tool), "claims-check", "FX-9", "--wait", "60"],
                                cwd=wt, env=self.fx.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        seen = []
        for line in proc.stdout:
            seen.append(line)
            if "run_delivery.py lead-own " in line:
                break
        self.assertEqual(self.requests("".join(seen)), [request], "".join(seen))
        # Two polls or more read the same request before the lead grants it; once granted, the next poll ends the wait.
        time.sleep(5)
        self.flow(*request)
        granted = time.monotonic()
        rest = proc.stdout.read()
        self.assertEqual(proc.wait(timeout=10), 0, "".join(seen) + rest)
        self.assertLess(time.monotonic() - granted, 10, "the wait reads the record every 2 seconds")
        self.assertIn("nothing more to claim", rest)
        # The request is printed once while it stays the same, and the grant then holds the file.
        self.assertEqual(self.requests("".join(seen) + rest), [request], "".join(seen) + rest)
        self.assertIn("holds lib/w.txt", rest)

    def test_claims_check_judges_the_change_from_the_newest_base_the_lead_authorized_the_lane_to_merge(self) -> None:
        import shlex
        from tests.test_run_delivery import commit, sh, write_results
        a = numbered(10, "a")
        base = self.push_base({"lib/auth.txt": a})
        self.grant("lib/auth.txt", "lane-2", base, 2, 4)
        wt = self.fx.lane("FX-6")
        (wt / "lib/auth.txt").write_text("".join([*a[:2], "a 3 lane\n", *a[3:]]))
        commit(wt, "FX-6: one line")
        review = wt / ".orchestration/review/FX-6"
        review.mkdir(parents=True)
        (review / "context.md").write_text("- fixture evidence\n")
        self.flow("review-prepare", "FX-6", "--round", 1, cwd=wt)
        write_results(review, 1, "FX-6", self.fx.lenses(wt))
        self.flow("review-reduce", "FX-6", "--round", 1, cwd=wt)
        # The base moves outside the lane's span and gains a file no lane owns; the lane merges it as authorized.
        moved = self.push_base({"lib/auth.txt": [*a[:8], "a 9 landed\n", *a[9:]], "lib/auth-base.txt": ["base\n"]})
        out = self.flow("base-merge", "FX-6", cwd=wt)
        sh(*shlex.split(next(line for line in out.splitlines() if line.startswith("git merge "))), cwd=wt)
        out = self.flow("claims-check", "FX-6", cwd=wt)
        self.assertIn(f"against {moved[:12]}, its merge base with origin/feature/FX-1 or the newest base it merged", out)
        self.assertIn("holds lib/auth.txt [3, 4): inside lane-2's [2, 4)", out)
        self.assertIn("nothing more to claim", out)
        self.assertNotIn("lib/auth-base.txt", out)
        self.assertNotIn("[8, 9)", out)


if __name__ == "__main__":
    unittest.main()
