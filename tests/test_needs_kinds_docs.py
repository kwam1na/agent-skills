"""Every "Needs you" kind a standing doc names is one the supervisor emits.

A standing doc names a kind as `` `kind` item``, as in "an open question is a `question` item in "Needs you"". The
standing docs are every skill's Markdown and the journal-kinds registry, whose instructions are read by agents. The
kinds the supervisor emits are read from the source of the two scripts that make "Needs you" items, never from the
docs, so a promise a doc makes that no code keeps is named with the doc that makes it.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "skills/orchestrate-work/references/journal-kinds.json"
PRODUCERS = (ROOT / "skills/run-delivery/scripts/run_delivery.py",
             ROOT / "skills/run-delivery/scripts/tracker_publisher.py")
# How a standing doc names a kind, and how a producer gives an item its kind, as needs_you and its helpers write it:
# a literal, or one of two literals picked by a condition.
NAMED = re.compile(r"`([a-z][A-Za-z]+)` items?\b")
EMITTED = re.compile(r'"kind": "(\w+)"(?: if \w+ else "(\w+)")?')
# Kinds the docs must go on naming: the operator's two, the lead's listener, one that hears nothing, a lane gone quiet,
# its own suite run, a hosted publisher that stopped, and a named party a merge or the release waits on.
CORE = {"question", "drafts", "listener", "listenerDeaf", "laneQuiet", "suiteRunning", "hostedStopped", "namedWait"}


def standing_docs(root: Path = ROOT) -> list[Path]:
    return [*sorted((root / "skills").glob("**/*.md")), root / REGISTRY.relative_to(ROOT)]


def documented(docs: list[Path]) -> dict[str, list[str]]:
    """Each kind the docs name, with the docs that name it, from their `skills/` folder down."""
    named: dict[str, list[str]] = {}
    for doc in docs:
        for kind in NAMED.findall(doc.read_text(encoding="utf-8")):
            where = shown(doc)
            if where not in named.setdefault(kind, []):
                named[kind].append(where)
    return named


def shown(doc: Path) -> str:
    """A doc as the check names it: its path from the `skills/` folder down."""
    parts = doc.parts
    return "/".join(parts[parts.index("skills"):]) if "skills" in parts else doc.name


def produced(sources: list[str]) -> set[str]:
    """The kinds the producers' source gives an item."""
    return {kind for source in sources for pair in EMITTED.findall(source) for kind in pair if kind}


def undelivered(docs: list[Path], sources: list[str]) -> list[str]:
    """Each documented kind no producer emits, as "`kind` in doc", sorted: empty when every promise is kept."""
    made = produced(sources)
    return sorted(f"`{kind}` in {doc}" for kind, where in documented(docs).items() if kind not in made for doc in where)


def sources() -> list[str]:
    return [path.read_text(encoding="utf-8") for path in PRODUCERS]


class NeedsKindsDocsTests(unittest.TestCase):
    def test_every_kind_a_standing_doc_names_is_one_a_producer_emits(self) -> None:
        self.assertEqual(undelivered(standing_docs(), sources()), [],
                         "a standing doc names a Needs you kind the supervisor never emits")

    def test_the_docs_name_the_operator_s_kinds_the_listener_and_the_suite_run(self) -> None:
        named = documented(standing_docs())
        self.assertTrue(named, "no standing doc names a Needs you kind: the check would hold nothing")
        self.assertEqual(CORE - set(named), set(), named)
        self.assertEqual(named["suiteRunning"], ["skills/run-delivery/SKILL.md"])
        # A skill's nested references are standing docs, and so is the journal-kinds registry.
        self.assertEqual(named["trackerLag"], ["skills/run-delivery/references/config.md"])
        self.assertIn(REGISTRY, standing_docs())

    def test_the_standing_docs_reach_nested_references_and_the_registry_under_any_root(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "skills/example/references/deep/notes.md"
            registry = root / REGISTRY.relative_to(ROOT)
            for path, kind in ((nested, "nestedGhost"), (registry, "registryGhost")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"A ghost is a `{kind}` item.\n", encoding="utf-8")
            self.assertEqual(undelivered(standing_docs(root), sources()),
                             ["`nestedGhost` in skills/example/references/deep/notes.md",
                              "`registryGhost` in skills/orchestrate-work/references/journal-kinds.json"])

    def test_the_producers_are_read_from_source_not_from_the_docs(self) -> None:
        made = produced(sources())
        self.assertTrue(CORE <= made, made)
        # The tracker's ledger items are given their kind by run-delivery, and the publisher's own source names none.
        self.assertTrue({"trackerLag", "trackerLedger", "trackerHeld"}
                        <= produced([PRODUCERS[0].read_text(encoding="utf-8")]))
        self.assertEqual(produced(["no kinds here: `question` item, `drafts` item"]), set())

    def test_a_planted_kind_no_producer_emits_is_named_with_its_document(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            doc = Path(folder) / "skills/example/SKILL.md"
            doc.parent.mkdir(parents=True)
            doc.write_text("An open question is a `question` item. A ghost is a `ghostKind` item in \"Needs you\".\n",
                           encoding="utf-8")
            self.assertEqual(undelivered([doc], sources()), ["`ghostKind` in skills/example/SKILL.md"])
            self.assertEqual(undelivered([*standing_docs(), doc], sources()), ["`ghostKind` in skills/example/SKILL.md"])
            # A kind two docs name is named once for each.
            other = Path(folder) / "skills/other/SKILL.md"
            other.parent.mkdir(parents=True)
            other.write_text("Another `ghostKind` item.\n", encoding="utf-8")
            self.assertEqual(undelivered([doc, other], sources()),
                             ["`ghostKind` in skills/example/SKILL.md", "`ghostKind` in skills/other/SKILL.md"])

    def test_a_kind_whose_producer_is_dropped_is_named_in_every_doc_that_names_it(self) -> None:
        dropped = [source.replace('"kind": "question"', '"kind": "asked"') for source in sources()]
        self.assertEqual(undelivered(standing_docs(), dropped), ["`question` in skills/run-delivery/SKILL.md"])
        # Either literal of a conditional kind counts as produced, so dropping one of the pair is seen too.
        conditional = 'x = {"kind": "runnerHold" if runners else "blocker"}'
        self.assertEqual(produced([conditional]), {"runnerHold", "blocker"})


if __name__ == "__main__":
    unittest.main()
