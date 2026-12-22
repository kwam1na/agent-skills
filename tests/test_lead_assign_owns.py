"""What lead-assign and lead-accept take a lane to own: co-changed files claimed at assignment, a pin outside the lane
taken at acceptance with a reason, an insertion at a span's edge judged at acceptance as review judges it, and a named
path, such as a story's solution note, granted with the assignment."""

from __future__ import annotations

import json
import unittest

from agent_skills.validate import sentence_text
from tests.test_region_claims import CommandCase, command_fixture, numbered


class AssignAcceptOwnsTests(CommandCase, unittest.TestCase):
    """Decisions 6 and 7 through lead-assign and lead-accept, and Decision 4 at acceptance: an insertion at a span's
    edge is the span's unless another lane claims the far side."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx, cls.delivery = command_fixture(cls, {"FX-5": "lane-1", "FX-6": "lane-1", "FX-7": "lane-2", "FX-8": "lane-3",
                                                     "FX-9": "lane-2", "FX-10": "lane-1", "FX-11": "lane-3",
                                                     "FX-12": "lane-2", "FX-13": "lane-1", "FX-14": "lane-1",
                                                     "FX-15": "lane-2", "FX-16": "lane-3", "FX-17": "lane-3",
                                                     "FX-18": "lane-3"})

    def names(self, key: str, path: str) -> None:
        """The story's plan section names ``path``, so lead-assign reads it as one of the story's files."""
        plan = self.fx.main / "docs/plan.md"
        section = f"### S9 ({key}). Thing {key}\n\n- Scenarios: it works.\n"
        self.push_base({"docs/plan.md": plan.read_text().replace(section, section + f"- Files: `{path}`.\n")
                        .splitlines(True)}, f"FX-1: {key} names {path}")

    def co_change(self, named: str, *partners: str) -> None:
        """``named`` and each partner change together four times on the base: a co-change lead-assign warns of."""
        for k in range(4):
            self.push_base({named: [f"{k}\n"], **{path: [f"{path} {k}\n"] for path in partners}}, f"FX-1: change {k}")

    def share(self, path: str, pattern: str | None = None) -> None:
        """``path`` becomes a declared shared output of the binding, on the base, and with ``pattern`` every path that
        pattern matches, on the base or not."""
        from tests.test_run_delivery import commit
        binding_path = self.fx.main / ".agents/orchestration.json"
        binding = json.loads(binding_path.read_text())
        regenerable = binding.get("regenerable") or {}
        binding["regenerable"] = {"paths": [*regenerable.get("paths", []), path, *([pattern] if pattern else [])],
                                  "regenerators": [["true"]],
                                  "listings": [*regenerable.get("listings", []), {"path": path, "argv": ["true"]}],
                                  **({"shared": [*regenerable.get("shared", []), pattern]} if pattern
                                     else {"shared": regenerable["shared"]} if "shared" in regenerable else {})}
        binding_path.write_text(json.dumps(binding, indent=2))
        commit(self.fx.main, f"FX-1: {path} is a shared output")
        self.git("push", "-q", "origin", "HEAD:feature/FX-1")

    def record_bytes(self) -> dict[str, bytes]:
        """Every file of the delivery record, by its path in the record's folder."""
        folder = self.fx.tmp / "record"
        return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*"))
                if path.is_file()}

    def git(self, *argv: str) -> str:
        from tests.test_run_delivery import sh
        return sh("git", *argv, cwd=self.fx.main).stdout.strip()

    def test_own_co_changed_claims_each_warned_file_in_one_commit_and_names_another_lane_s_move(self) -> None:
        self.flow("lead-own", "--grant", "lib/held5.txt", "--lane", "lane-2")
        self.names("FX-5", "lib/c5.txt")
        self.co_change("lib/c5.txt", "lib/p5.txt", "lib/held5.txt", "lib/span5.txt", "gen/shared5.json")
        self.grant("lib/span5.txt", "lane-3", self.git("rev-parse", "HEAD"), 1, 2)
        self.share("gen/shared5.json")
        before, since = self.git("rev-parse", "HEAD"), self.last_id()
        out = self.flow("lead-assign", "FX-5", "--lane", "lane-1", "--title", "lane-1", "--own-co-changed")
        owns = self.record()["state"]["laneOwnership"]
        self.assertIn("lib/p5.txt", owns["lane-1"])
        self.assertNotIn("lib/held5.txt", owns["lane-1"])
        self.assertIn("lib/held5.txt", owns["lane-2"])
        self.assertIn("lead-own --lane lane-1 --move lib/held5.txt --from lane-2", out)
        self.assertIn("lib/span5.txt is shared by lines, so it isn't added", out)
        self.assertNotIn("gen/shared5.json", out)  # every lane may change a declared shared output: no warning names it
        for left in ("lib/span5.txt", "gen/shared5.json"):
            self.assertNotIn(left, owns["lane-1"])
        # One commit, of the delivery file alone, holding the same claim; nothing left for a hand edit.
        [made] = self.git("rev-list", f"{before}..HEAD").split()
        relative = self.delivery.relative_to(self.fx.main).as_posix()
        self.assertEqual(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", made).split(), [relative])
        self.assertIn("lib/p5.txt", json.loads(self.delivery.read_text())["lanes"]["lane-1"]["owns"])
        for left in ("lib/held5.txt", "lib/span5.txt", "gen/shared5.json"):
            self.assertNotIn(left, json.loads(self.delivery.read_text())["lanes"]["lane-1"]["owns"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        granted = [(entry["lane"], entry["data"]["path"]) for entry in self.entries("ownership.granted", since)]
        self.assertEqual(granted, [("lane-1", "lib/p5.txt")])
        self.assertNotIn("Move each to", out)
        self.git("push", "-q", "origin", "HEAD:feature/FX-1")

    def test_without_the_flag_the_warning_ends_by_naming_it_and_claims_nothing(self) -> None:
        self.names("FX-6", "lib/c6.txt")
        self.co_change("lib/c6.txt", "lib/p6.txt")
        before, since = self.git("rev-parse", "HEAD"), self.last_id()
        out = self.flow("lead-assign", "FX-6", "--lane", "lane-1", "--title", "lane-1")
        lead, lane = out.split("Assignment message for lane-1", 1)
        self.assertIn("model_policy.py assignment", lead)
        self.assertIn("before launch and before every later assignment or return", lead)
        self.assertNotIn("model_policy.py assignment", lane)
        warning = out.split("Files outside lane-1's owns", 1)[1].split("\n\n", 1)[0]
        self.assertIn("lib/p6.txt (no lane's; with lib/c6.txt in 4 of 4 changes)", warning)
        self.assertTrue(warning.rstrip().endswith("--own-co-changed."), warning)
        self.assertNotIn("Move each to", out)
        self.assertNotIn("lib/p6.txt", self.record()["state"]["laneOwnership"]["lane-1"])
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(self.entries("ownership.granted", since), [])

    def test_own_co_changed_refuses_a_dirty_checkout_and_commits_nothing_when_every_file_is_another_lane_s(self) -> None:
        self.flow("lead-own", "--grant", "lib/held10.txt", "--lane", "lane-2")
        self.names("FX-10", "lib/c10.txt")
        self.co_change("lib/c10.txt", "lib/held10.txt")
        before, since = self.git("rev-parse", "HEAD"), self.last_id()
        owns = self.record()["state"]["laneOwnership"]
        stray = self.fx.main / "stray.txt"
        stray.write_text("uncommitted\n")
        try:
            out = self.flow("lead-assign", "FX-10", "--lane", "lane-1", "--title", "lane-1", "--own-co-changed", ok=False)
        finally:
            stray.unlink()
        self.assertIn("has uncommitted changes", out)
        self.assertEqual((self.record()["state"]["laneOwnership"], self.git("rev-parse", "HEAD"), self.last_id()),
                         (owns, before, since))
        out = self.flow("lead-assign", "FX-10", "--lane", "lane-1", "--title", "lane-1", "--own-co-changed")
        self.assertIn("lead-own --lane lane-1 --move lib/held10.txt --from lane-2", out)
        self.assertNotIn("committed the delivery file", out)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(self.entries("ownership.granted", since), [])
        self.assertEqual(self.record()["state"]["laneOwnership"], owns)

    def test_a_warning_of_named_files_alone_keeps_its_last_line(self) -> None:
        self.names("FX-11", "lib/c11.txt")
        out = self.flow("lead-assign", "FX-11", "--lane", "lane-3", "--title", "lane-3")
        self.assertIn("FX-11 names lib/c11.txt (no lane's)\n"
                      "Move each to lane-3's owns now, or plan the story on the lane that owns it.\n", out)
        self.assertNotIn("--own-co-changed", out)
        # A no-change hand-off changes no file, so --take has nothing to take, and is refused writing nothing.
        wt = self.fx.lane("FX-11")
        self.flow("handoff", "FX-11", "--no-change", "--evidence", "fx-11-works: it works at the base", cwd=wt)
        state, length = self.record()["state"], len(self.record()["journal"])
        out = self.flow("lead-accept", "FX-11", "--take", "lib/c11.txt", "--why", "a pin", ok=False)
        self.assertIn("FX-11 has a no-change hand-off, which changes no file, so there is nothing to take", out)
        self.assertEqual((self.record()["state"]["laneOwnership"], self.record()["state"]["planned"],
                          len(self.record()["journal"])), (state["laneOwnership"], state["planned"], length))

    def test_own_co_changed_with_nothing_outside_the_lane_commits_nothing_and_claims_nothing(self) -> None:
        # FX-13 names a file lane-1 holds, and that file changes only with another lane-1 file.
        for path in ("lib/c13.txt", "lib/p13.txt"):
            self.flow("lead-own", "--grant", path, "--lane", "lane-1")
        self.names("FX-13", "lib/c13.txt")
        self.co_change("lib/c13.txt", "lib/p13.txt")
        before, since = self.git("rev-parse", "HEAD"), self.last_id()
        state, delivery = self.record()["state"], self.delivery.read_bytes()
        out = self.flow("lead-assign", "FX-13", "--lane", "lane-1", "--title", "lane-1", "--own-co-changed")
        for said in ("Files outside", "committed the delivery file", "isn't added", "Move each to"):
            self.assertNotIn(said, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.delivery.read_bytes(), delivery)
        after = self.record()["state"]
        for member in ("laneOwnership", "laneRegions"):
            with self.subTest(member=member):
                self.assertEqual(json.dumps(after.get(member), sort_keys=True), json.dumps(state.get(member), sort_keys=True))
        # The assignment is all it writes: its own entries, and no ownership change.
        self.assertEqual({entry["kind"] for entry in self.record()["journal"] if entry["id"] > since}, {"lane.assigned"})

    def test_with_the_flag_a_warning_of_named_files_alone_ends_on_its_named_line(self) -> None:
        self.names("FX-14", "lib/c14.txt")
        before, since = self.git("rev-parse", "HEAD"), self.last_id()
        out = self.flow("lead-assign", "FX-14", "--lane", "lane-1", "--title", "lane-1", "--own-co-changed")
        warning = out[out.index("Files outside lane-1's owns"):out.index("Assignment message for")]
        self.assertEqual(warning, "Files outside lane-1's owns, before it starts (lead-accept refuses a change to any of "
                                  "them):\n  FX-14 names lib/c14.txt (no lane's)\n\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(self.entries("ownership.granted", since), [])
        self.assertNotIn("lib/c14.txt", self.record()["state"]["laneOwnership"]["lane-1"])

    def test_take_accepts_a_pin_outside_the_lane_with_its_reason_and_refuses_what_it_can_t_take(self) -> None:
        from tests.test_run_delivery import commit, sh
        from tests.test_run_delivery_supervisor import hand_off
        m = self.fx.main
        self.share("gen/shared9.json")  # a declared shared output, which no lane takes
        base = self.push_base({"lib/pin1.txt": ["one\n"], "lib/pin2.txt": ["two\n"], "lib/held9.txt": ["held\n"],
                               "lib/untouched9.txt": ["untouched\n"], "gen/shared9.json": ["{}\n"],
                               "lib/span9.txt": numbered(6, "s")})
        self.flow("lead-own", "--grant", "lib/held9.txt", "--lane", "lane-1")
        self.grant("lib/span9.txt", "lane-1", base, 1, 3)
        # The lane held both pins when it handed off; the lead narrowed its claims since.
        for path in ("lib/pin1.txt", "lib/pin2.txt"):
            self.flow("lead-own", "--grant", path, "--lane", "lane-2")
        hand_off(self.fx, "FX-9", "lane-2", files={"lib/pin1.txt": "one pinned\n", "lib/pin2.txt": "two pinned\n"})
        for path in ("lib/pin1.txt", "lib/pin2.txt"):
            self.flow("lead-own", "--revoke", path, "--lane", "lane-2")
        refused = self.flow("lead-accept", "FX-9", ok=False)
        self.assertIn("changes files outside lane-2's", refused)
        state, length = self.record()["state"], len(self.record()["journal"])
        for argv, said in ((("--take", "lib/held9.txt", "--why", "a pin"), "lib/held9.txt is lane-1's"),
                           (("--take", "gen/shared9.json", "--why", "a pin"), "gen/shared9.json is a declared shared output"),
                           (("--take", "lib/untouched9.txt", "--why", "a pin"), "FX-9 doesn't change lib/untouched9.txt"),
                           (("--take", "src/two.txt", "--why", "a pin"), "lane-2 holds src/two.txt already"),
                           (("--take", "lib/span9.txt", "--why", "a pin"), "lanes share lib/span9.txt by lines"),
                           (("--take", "/lib/pin1.txt", "--why", "a pin"), "name a repository-relative file"),
                           (("--take", "lib/pin1.txt"), "--take needs --why")):
            with self.subTest(argv=argv):
                self.assertIn(said, self.flow("lead-accept", "FX-9", *argv, ok=False))
                record = self.record()
                self.assertEqual((record["state"]["laneOwnership"], record["state"]["queue"], len(record["journal"])),
                                 (state["laneOwnership"], state["queue"], length))
        since = self.last_id()
        out = self.flow("lead-accept", "FX-9", "--take", "lib/pin1.txt", "--take", "lib/pin2.txt", "--why",
                        "one-line pins the story needs in files no lane holds")
        self.assertIn("accepted FX-9", out)
        owns = self.record()["state"]["laneOwnership"]["lane-2"]
        self.assertTrue({"lib/pin1.txt", "lib/pin2.txt"} <= set(owns), owns)
        granted = [(entry["lane"], entry["data"]["path"]) for entry in self.entries("ownership.granted", since)]
        self.assertEqual(granted, [("lane-2", "lib/pin1.txt"), ("lane-2", "lib/pin2.txt")])
        [decision] = self.entries("decision.recorded", since)
        self.assertEqual(decision["subject"], "FX-9")
        self.assertIn("lib/pin1.txt, lib/pin2.txt", decision["data"]["text"])
        self.assertEqual(decision["data"]["why"], "one-line pins the story needs in files no lane holds")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        # Once the story has merged, --take has no candidate to grant a file to: refused, writing nothing.
        self.land("FX-9", {"lib/pin1.txt": ["one pinned\n"], "lib/pin2.txt": ["two pinned\n"]})
        doc = self.record()
        queue = [{key: value for key, value in {**item, "stage": "merged"}.items() if key != "pending"}
                 if item["subject"] == "FX-9" else item for item in doc["state"]["queue"]]
        self.state("patch", "--writer", "runner", "--version", str(doc["state"]["version"]),
                   "--patch", json.dumps({"queue": queue}))
        written = self.record_bytes()
        refused = self.flow("lead-accept", "FX-9", "--take", "lib/pin1.txt", "--why", "a pin", ok=False)
        self.assertIn("FX-9 has merged: --take grants a file to a candidate waiting for acceptance", refused)
        self.assertEqual(self.record_bytes(), written)

    def test_handoff_names_the_grant_or_move_that_clears_an_out_of_lane_file_before_review(self) -> None:
        from tests.test_run_delivery_supervisor import hand_off
        base = self.push_base({"lib/out12.txt": ["out\n"], "lib/g12/other.txt": ["other\n"],
                               "lib/span12.txt": numbered(6, "s"), "lib/unrelated12.txt": ["unrelated\n"]})
        for pattern in ("lib/out12.txt", "lib/g12/*"):
            self.flow("lead-own", "--grant", pattern, "--lane", "lane-2")
        self.grant("lib/span12.txt", "lane-2", base, 1, 3)
        self.grant("lib/span12.txt", "lane-3", base, 4, 6)
        self.flow("lead-own", "--grant", "lib/unrelated12.txt", "--lane", "lane-3")  # lane-3 holds more than the glob
        refusals = []

        def narrowed(wt, url) -> None:
            # Narrowed after review: a file no lane holds, a file another lane holds by a glob, and a file lanes
            # share by lines whose changed span no lane holds.
            self.flow("lead-own", "--revoke", "lib/out12.txt", "--lane", "lane-2")
            self.flow("lead-own", "--move", "lib/g12/*", "--lane", "lane-3", "--from", "lane-2")
            self.flow("lead-own", "--revoke-region", "lib/span12.txt", "--lane", "lane-2", "--base", base,
                      "--start", "1", "--end", "3")
            refused = self.flow("handoff", "FX-12", "--pr", url, cwd=wt, ok=False)
            refusals.append(refused)
            self.assertIn("writer_not_owned: FX-12 changes files outside lane-2's", refused)
            self.assertIn("the lead clears each whole file before hand-off with:", refused)
            self.assertIn("lead-own --grant lib/out12.txt --lane lane-2\n", refused)
            # The other lane's own pattern, which lead-own --move takes, not the file's path.
            self.assertIn("lead-own --move 'lib/g12/*' --lane lane-2 --from lane-3", refused)
            self.assertIn("lib/span12.txt: ", refused)
            for wrong in ("--take", "lib/g12/other.txt --lane", "--grant lib/span12.txt", "--grant 'lib/span12.txt",
                          "lib/unrelated12.txt"):
                self.assertNotIn(wrong, refused)
            # The named commands, and a span for the shared file, are what clear it: the hand-off that follows succeeds.
            self.flow("lead-own", "--grant", "lib/out12.txt", "--lane", "lane-2")
            self.flow("lead-own", "--move", "lib/g12/*", "--lane", "lane-2", "--from", "lane-3")
            self.grant("lib/span12.txt", "lane-2", base, 1, 3)

        hand_off(self.fx, "FX-12", "lane-2", before=narrowed,
                 files={"lib/out12.txt": "out changed\n", "lib/g12/other.txt": "other changed\n",
                        "lib/span12.txt": "".join(["s 1 changed\n", *numbered(6, "s")[1:]])})
        self.assertEqual(len(refusals), 1)

    def test_a_note_granted_at_assignment_passes_review_prepare_and_a_second_run_grants_nothing(self) -> None:
        from tests.test_run_delivery import commit, sh
        note = "docs/solutions/fx/note15-2026-12-09.md"
        since = self.last_id()
        out = self.flow("lead-assign", "FX-15", "--lane", "lane-2", "--title", "lane-2", "--grant", note)
        message = out[out.index("Assignment message for"):]
        self.assertIn(f"Granted to you with this assignment, each a whole-file claim: {note}", message)
        self.assertIn(note, self.record()["state"]["laneOwnership"]["lane-2"])
        granted = [(entry["lane"], entry["data"]["path"]) for entry in self.entries("ownership.granted", since)]
        self.assertEqual(granted, [("lane-2", note)])
        # The ownership is granted before the story is assigned.
        kinds = [entry["kind"] for entry in self.record()["journal"] if entry["id"] > since]
        self.assertLess(kinds.index("ownership.granted"), kinds.index("lane.assigned"))
        # The same assignment again grants nothing new, and its message still names the path.
        again = self.last_id()
        out = self.flow("lead-assign", "FX-15", "--lane", "lane-2", "--title", "lane-2", "--grant", note)
        self.assertIn(f"lane-2 holds {note} already", out)
        self.assertIn(f"Granted to you with this assignment, each a whole-file claim: {note}", out)
        self.assertEqual(self.entries("ownership.granted", again), [])
        self.assertEqual(self.record()["state"]["laneOwnership"]["lane-2"].count(note), 1)
        # The lane's change holds the note, and a stray file nobody granted.
        wt = self.fx.lane("FX-15")
        for rel, text in ((note, "what it learned\n"), ("lib/stray15.txt", "stray\n")):
            (wt / rel).parent.mkdir(parents=True, exist_ok=True)
            (wt / rel).write_text(text)
        commit(wt, "FX-15: its note and a stray file")
        review = wt / ".orchestration/review/FX-15"
        review.mkdir(parents=True, exist_ok=True)
        (review / "context.md").write_text("- fixture evidence\n")
        refused = self.flow("review-prepare", "FX-15", "--round", "1", cwd=wt, ok=False)
        self.assertIn("writer_not_owned: FX-15 changes files outside lane-2's", refused)
        self.assertIn("lead-own --grant lib/stray15.txt --lane lane-2", refused)
        self.assertNotIn(note, refused)
        sh("git", "rm", "-q", "lib/stray15.txt", cwd=wt)
        commit(wt, "FX-15: its note alone")
        self.flow("review-prepare", "FX-15", "--round", "1", cwd=wt)
        self.assertTrue((review / "round-1.meta.json").is_file())

    def test_a_grant_another_lane_holds_is_refused_and_a_failed_second_path_assigns_nothing(self) -> None:
        base = self.push_base({"lib/held16.txt": ["held\n"], "lib/span16.txt": numbered(6, "s")})
        self.flow("lead-own", "--grant", "lib/held16.txt", "--lane", "lane-1")
        self.grant("lib/span16.txt", "lane-1", base, 1, 3)
        self.share("gen/shared16.json", "gen16/*.json")
        state, since = self.record()["state"], self.last_id()
        for path, said in (("lib/held16.txt", "lib/held16.txt is lane-1's: lead-assign granted nothing and assigned "
                                              "nothing. To take it: "),
                           ("lib/span16.txt", "whole-file claim conflicts with region claims for lib/span16.txt"),
                           ("gen/shared16.json", "gen/shared16.json is a declared shared output, which every lane may "
                                                 "change and none owns"),
                           # Declared by the binding's pattern, though the base doesn't hold it yet.
                           ("gen16/new.json", "gen16/new.json is a declared shared output")):
            with self.subTest(path=path):
                out = self.flow("lead-assign", "FX-16", "--lane", "lane-3", "--title", "lane-3", "--grant", path, ok=False)
                self.assertIn(said, out)
                record = self.record()
                self.assertEqual((record["state"]["laneOwnership"], record["state"]["lanes"], self.last_id()),
                                 (state["laneOwnership"], state["lanes"], since))
        self.assertIn("lead-own --lane lane-3 --move lib/held16.txt --from lane-1",
                      self.flow("lead-assign", "FX-16", "--lane", "lane-3", "--title", "lane-3", "--grant",
                                "lib/held16.txt", ok=False))
        # The first path is granted, and journalled; the second is refused, and nothing is assigned.
        out = self.flow("lead-assign", "FX-16", "--lane", "lane-3", "--title", "lane-3", "--grant", "docs/n16.md",
                        "--grant", "lib/held16.txt", ok=False)
        self.assertIn("lib/held16.txt is lane-1's: lead-assign granted only docs/n16.md and assigned nothing.", out)
        granted = [(entry["lane"], entry["data"]["path"]) for entry in self.entries("ownership.granted", since)]
        self.assertEqual(granted, [("lane-3", "docs/n16.md")])
        self.assertEqual(self.entries("lane.assigned", since), [])
        # Run again with the second path changed: only it is granted, and the story is assigned.
        again = self.last_id()
        self.flow("lead-assign", "FX-16", "--lane", "lane-3", "--title", "lane-3", "--grant", "docs/n16.md",
                  "--grant", "docs/n16b.md")
        granted = [(entry["lane"], entry["data"]["path"]) for entry in self.entries("ownership.granted", again)]
        self.assertEqual(granted, [("lane-3", "docs/n16b.md")])
        self.assertEqual([entry["subject"] for entry in self.entries("lane.assigned", again)], ["FX-16"])

    def test_an_unheld_named_file_s_warning_ends_with_the_grant_that_claims_it(self) -> None:
        base = self.push_base({"lib/span17.txt": numbered(6, "s")})
        self.flow("lead-own", "--grant", "lib/h17.txt", "--lane", "lane-1")
        self.grant("lib/span17.txt", "lane-1", base, 1, 3)
        self.names("FX-17", "lib/c17.txt")
        self.names("FX-17", "lib/h17.txt")
        self.names("FX-17", "lib/span17.txt")
        since = self.last_id()
        out = self.flow("lead-assign", "FX-17", "--lane", "lane-3", "--title", "lane 3")
        warning = out[out.index("Files outside lane-3's owns"):out.index("Assignment message for")]
        self.assertIn("Move each to lane-3's owns now, or plan the story on the lane that owns it.\n\n"
                      "Or claim each file no lane holds with the assignment: python3 -B .agent-skills/current/skills/"
                      "run-delivery/scripts/run_delivery.py --delivery FX-1 lead-assign ", warning)
        self.assertTrue(warning.rstrip().endswith("lead-assign FX-17 --lane lane-3 --title 'lane 3' --grant lib/c17.txt"),
                        warning)
        for held in ("--grant lib/h17.txt", "--grant lib/span17.txt"):  # another lane's, and one shared by lines
            self.assertNotIn(held, warning)
        self.assertEqual(self.entries("ownership.granted", since), [])
        # The rerun it names carries the assignment's own note, --force and earlier grants.
        out = self.flow("lead-assign", "FX-17", "--lane", "lane-3", "--title", "lane 3", "--note", "a note", "--force",
                        "--grant", "docs/n17.md")
        warning = out[out.index("Files outside lane-3's owns"):out.index("Assignment message for")]
        self.assertTrue(warning.rstrip().endswith(
            "lead-assign FX-17 --lane lane-3 --title 'lane 3' --note 'a note' --force --grant docs/n17.md "
            "--grant lib/c17.txt"), warning)
        out = self.flow("lead-assign", "FX-17", "--lane", "lane-3", "--title", "lane 3", "--grant", "lib/c17.txt")
        self.assertNotIn("FX-17 names lib/c17.txt", out)
        self.assertNotIn("Or claim each file", out)
        self.assertIn("lib/c17.txt", self.record()["state"]["laneOwnership"]["lane-3"])

    def test_on_a_legacy_record_grant_is_refused_writing_nothing(self) -> None:
        state = self.fx.tmp / "record/state.json"
        kept = state.read_bytes()
        legacy = json.loads(kept)
        legacy.pop("laneOwnership")
        state.write_text(json.dumps(legacy, indent=2) + "\n")
        try:
            before = self.record_bytes()
            out = self.flow("lead-assign", "FX-18", "--lane", "lane-3", "--title", "lane-3", "--grant", "docs/n18.md",
                            ok=False)
            self.assertIn("--grant claims files in the record: seed this record with lead-own --seed first", out)
            self.assertEqual(self.record_bytes(), before)
        finally:
            state.write_bytes(kept)


    def test_take_is_described_as_for_a_file_narrowed_out_after_hand_off(self) -> None:
        from tests.test_run_delivery import ROOT
        flat = " ".join((ROOT / "skills/run-delivery/SKILL.md").read_text(encoding="utf-8").split())
        self.assertIn("`--take PATH --why T`, repeatable with one `--why`, is for a file the lead narrowed out of the "
                      "lane's claims after the lane handed off, and accepts its change: review-prepare, review-reduce "
                      "and handoff already refuse a change to a file outside the lane, and the `lead-own --grant` that "
                      "refusal names, or `--move` for a file another lane holds, clears it before review.", flat)
        help_text = " ".join(self.flow("lead-accept", "--help").split())
        self.assertIn("for a file the lead narrowed out of the lane's claims after it handed off: grant the lane a "
                      "whole-file claim on it, then accept; repeatable, and needs --why. Before hand-off, "
                      "review-prepare and handoff refuse an out-of-lane file, and lead-own --grant clears it", help_text)
        sentence = ("lead-accept --take is for a file the lead narrowed out of the lane's claims after the lane handed "
                    "off.")
        catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
        texts = {"catalog.json": next(skill["degradedBehavior"] for skill in catalog["skills"]
                                      if skill["id"] == "run-delivery")}
        for name in ("jira", "linear", "run-delivery"):
            texts[f"profiles/{name}.json"] = json.loads((ROOT / f"profiles/{name}.json").read_text(encoding="utf-8"))[
                "description"]
        for name, sentences in texts.items():
            with self.subTest(file=name):
                self.assertIn(sentence, sentence_text(sentences))

    def test_acceptance_refuses_an_edge_insertion_next_to_another_lane_and_takes_it_otherwise(self) -> None:
        from tests.test_run_delivery_supervisor import hand_off
        lines = numbered(20, "a")
        base = self.push_base({"lib/a.txt": lines})
        self.grant("lib/a.txt", "lane-2", base, 5, 10)
        # lane-2's last line, replaced by itself and a new line: an insertion just past its span.
        hand_off(self.fx, "FX-7", "lane-2", files={"lib/a.txt": "".join([*lines[:9], "a 10 more\n", *lines[9:]])})
        self.grant("lib/a.txt", "lane-3", base, 10, 12, "--story", "FX-8")
        out = self.flow("lead-accept", "FX-7", ok=False)
        self.assertIn("changes files outside lane-2's", out)
        self.assertIn("lib/a.txt: insertion before line 10, next to lane-3's claim is outside a single owned span", out)
        self.flow("lead-own", "--revoke-region", "lib/a.txt", "--lane", "lane-3", "--base", base, "--start", 10, "--end", 12)
        self.flow("lead-accept", "FX-7")


if __name__ == "__main__":
    unittest.main()
