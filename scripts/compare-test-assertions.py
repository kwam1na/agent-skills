#!/usr/bin/env python3
"""Check that no test id or assertion leaves the suite without a line saying where it went.

Two checks read one list, ``docs/plans/delivery-cost/suite-budget.moved.json``
(``suite-moved/1``), which names each id or assertion a change removes,
renames, changes or moves, with where it is now or the behaviour that was
removed:

    scripts/compare-test-assertions.py ids --reference baseline/timings.json ...
    scripts/compare-test-assertions.py assertions --base <commit> [--head <commit>]

``ids`` discovers the suite's test ids with ``scripts/run-tests.py
--list-ids`` and fails on each id a reference file's ``discoveredTests`` holds
that is neither in the suite nor listed. A listed id still in the suite, and a
listed target that isn't, are refused too.

``assertions`` reads the test modules under ``tests/`` at two commits, the
fixtures' own files left out, and compares each function's assertions, the
tests' and their helpers'. An assertion is a call to ``self.assert*`` or
``self.fail``, a bare ``assert``, a ``raise AssertionError``, or a call to a
helper that holds one: a function of the same module, or of a ``tests`` module
it imports from, with one of these in its body or a call to such a helper,
``expect()`` among them. Its text is its statement as ``ast.unparse`` writes
it, after the header of every loop, condition and ``with`` around it. A loop
carries the rows of each literal what it runs over names: one the function,
its class (as ``self.``, ``cls.`` or the class's name, its bases in the module
included) or its module binds, as in ``CASES``, ``self.ROWS`` or
``table.items()``. A function's assertions are counted by text. One removed or
changed, a function removed with its assertions included, fails unless the list
names it; one only added is no difference. A listed target must be a function
at the head, and its module is read wherever it is.

Both print what they found, or that there was nothing, and exit 0 when
nothing is unlisted, 1 when something is, and 2 on a usage error or a list
that is refused. Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOVED = Path("docs/plans/delivery-cost/suite-budget.moved.json")
SCHEMA = "suite-moved/1"
# The fixtures' own files are tools and replays the tests start, not tests.
LEFT_OUT = ("tests/fixtures/",)
LITERALS = (ast.Tuple, ast.List, ast.Set, ast.Dict)


class Refused(Exception):
    """A list, or an argument, the check can't read."""


def git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if done.returncode != 0:
        raise Refused(f"git {' '.join(args)}: {done.stderr.strip() or done.returncode}")
    return done.stdout


def read_moved(root: Path, path: Path | None) -> dict:
    """The list's ``ids`` and ``assertions``, both empty when it has no file."""
    path = root / (path or MOVED)
    if not path.exists():
        return {"ids": [], "assertions": []}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Refused(f"{path}: not JSON: {error}") from None
    if not isinstance(document, dict) or document.get("schemaVersion") != SCHEMA:
        raise Refused(f"{path}: not {SCHEMA}")
    lists = {}
    for name, keys in (("ids", ("id",)), ("assertions", ("function", "assertion"))):
        entries = document.get(name, [])
        if not isinstance(entries, list):
            raise Refused(f"{path}: {name} is not a list")
        for index, entry in enumerate(entries):
            where = f"{path}: {name}[{index}]"
            if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) and entry[key] for key in keys):
                raise Refused(f"{where}: needs {' and '.join(keys)}")
            # Where it went, or the behaviour that went with it: one or the other, never neither.
            if (("to" in entry) == ("removed" in entry)) or not isinstance(entry.get("to", entry.get("removed")), str) \
                    or not entry.get("to", entry.get("removed")).strip():
                raise Refused(f"{where}: needs either a target in to or the removed behaviour in removed")
            count = entry.get("count", 1)
            if isinstance(count, bool) or not isinstance(count, int) or count < 1:
                raise Refused(f"{where}: count must be a whole number of at least 1")
        lists[name] = entries
    return lists


# Ids.

def suite_ids(root: Path) -> set[str]:
    done = subprocess.run([sys.executable, "-B", str(root / "scripts" / "run-tests.py"), "--list-ids"], cwd=root,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if done.returncode != 0:
        raise Refused(f"run-tests.py --list-ids: {done.stderr.strip()[-400:] or done.returncode}")
    return set(done.stdout.split())


def check_ids(now: set[str], references: dict[str, set[str]], listed: list[dict]) -> tuple[list[str], list[str]]:
    """What the id check finds: the ids gone unlisted, and the entries it refuses."""
    refused = []
    for entry in listed:
        if entry["id"] in now:
            refused.append(f"{entry['id']}: listed as gone, but it is still in the suite")
        if "to" in entry and entry["to"] not in now:
            refused.append(f"{entry['id']}: its target {entry['to']} is not in the suite")
    named = {entry["id"] for entry in listed}
    gone = []
    for reference, ids in references.items():
        for test in sorted(ids - now - named):
            gone.append(f"{test}: in {reference}, not in the suite and not listed")
    return gone, refused


def run_ids(arguments: argparse.Namespace) -> int:
    root = Path(arguments.root).resolve()
    listed = read_moved(root, arguments.moved)["ids"]
    references = {}
    for reference in arguments.reference:
        try:
            ids = json.loads((root / reference).read_text(encoding="utf-8"))["discoveredTests"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise Refused(f"{reference}: no discoveredTests: {error}") from None
        references[str(reference)] = set(ids)
    now = suite_ids(root)
    gone, refused = check_ids(now, references, listed)
    for line in refused:
        print(f"REFUSED: {line}")
    for line in gone:
        print(f"GONE: {line}")
    if refused:
        return 2
    if gone:
        return 1
    print(f"ids: each of the {len(set().union(*references.values()))} reference ids is in the suite's {len(now)} "
          f"or listed")
    return 0


# Assertions.

def is_assertion_error(node: ast.expr | None) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return isinstance(target, ast.Name) and target.id == "AssertionError" or (
        isinstance(target, ast.Attribute) and target.attr == "AssertionError")


def called_name(node: ast.Call) -> tuple[str | None, bool]:
    """The name a call calls, and whether it is called on ``self``."""
    if isinstance(node.func, ast.Name):
        return node.func.id, False
    if isinstance(node.func, ast.Attribute):
        on_self = isinstance(node.func.value, ast.Name) and node.func.value.id in ("self", "cls")
        return node.func.attr, on_self
    return None, False


def assertion_nodes(statement: ast.AST, helpers: set[str]) -> int:
    """How many assertions ``statement`` holds outside any function defined in it."""
    found = 0
    stack = [statement]
    while stack:
        node = stack.pop()
        if node is not statement and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Assert):
            found += 1
        elif isinstance(node, ast.Raise) and is_assertion_error(node.exc):
            found += 1
        elif isinstance(node, ast.Call):
            name, on_self = called_name(node)
            if name is not None and ((on_self and (name.startswith("assert") or name == "fail")) or name in helpers):
                found += 1
        stack.extend(ast.iter_child_nodes(node))
    return found


def literal_name(node: ast.AST) -> str | None:
    """The name a literal may be bound to: ``NAME``, or ``self.NAME``, ``cls.NAME`` or ``Class.NAME``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return None


def header(node: ast.stmt, literals: dict[str, str]) -> str | None:
    """The header a loop, condition or ``with`` puts on what it holds."""
    if isinstance(node, (ast.For, ast.AsyncFor)):
        rows = ast.unparse(node.iter)
        # Each name in what it runs over that is bound to a literal carries the literal's rows: `CASES`,
        # `self.CASES`, `cases.items()`.
        bound = sorted({name for part in ast.walk(node.iter) if (name := literal_name(part)) in literals})
        if bound:
            rows += " with " + "; ".join(f"{name} = {literals[name]}" for name in bound)
        return f"for {ast.unparse(node.target)} in {rows}:"
    if isinstance(node, ast.While):
        return f"while {ast.unparse(node.test)}:"
    if isinstance(node, ast.If):
        return f"if {ast.unparse(node.test)}:"
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return f"with {', '.join(ast.unparse(item) for item in node.items)}:"
    return None


def bound_literals(body: list[ast.stmt]) -> dict[str, str]:
    """The names a module's or a class's own statements bind to a literal."""
    literals = {}
    for statement in body:
        value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else None
        if isinstance(value, LITERALS):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    literals[target.id] = ast.unparse(value)
    return literals


def function_assertions(function: ast.FunctionDef | ast.AsyncFunctionDef, helpers: set[str],
                        outer: dict[str, str] | None = None) -> collections.Counter:
    # Names bound to a literal, the module's and its class's (``outer``) and then the function's own: a loop over one
    # runs over its rows.
    literals = dict(outer or {})
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and isinstance(node.value, LITERALS):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    literals[target.id] = ast.unparse(node.value)
    found: collections.Counter = collections.Counter()

    def visit(body: list[ast.stmt], around: tuple[str, ...]) -> None:
        for statement in body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            own = header(statement, literals)
            if own is None and isinstance(statement, (ast.Try, getattr(ast, "TryStar", ast.Try))):
                visit(statement.body, around)
                for handler in statement.handlers:
                    visit(handler.body, around)
                visit(statement.orelse, around)
                visit(statement.finalbody, around)
                continue
            if own is None and isinstance(statement, ast.Match):
                for case in statement.cases:
                    visit(case.body, around)
                continue
            if own is None:
                count = assertion_nodes(statement, helpers)
                if count:
                    found[" | ".join((*around, ast.unparse(statement)))] += count
                continue
            # The header's own expressions may assert, as `with self.assertRaises(...)` does.
            parts = ([statement.iter] if isinstance(statement, (ast.For, ast.AsyncFor))
                     else [statement.test] if isinstance(statement, (ast.While, ast.If))
                     else [item.context_expr for item in statement.items])
            count = sum(assertion_nodes(part, helpers) for part in parts)
            if count:
                found[" | ".join((*around, own))] += count
            visit(statement.body, (*around, own))
            if getattr(statement, "orelse", None):
                visit(statement.orelse, (*around, f"else of {own}"))

    visit(function.body, ())
    return found


def statements_in(node: ast.AST):
    """The statement lists a statement holds: a compound one's bodies, a handler's and a case's included."""
    for field in ("body", "orelse", "finalbody"):
        value = getattr(node, field, None)
        if isinstance(value, list):
            yield value
    for handler in getattr(node, "handlers", ()):
        yield handler.body
    for case in getattr(node, "cases", ()):
        yield case.body


def functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Every function in a module by its qualified name, those nested in another included."""
    found = {}

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for statement in body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{statement.name}"
                found.setdefault(name, statement)
                visit(statement.body, name + ".")
            elif isinstance(statement, ast.ClassDef):
                visit(statement.body, f"{prefix}{statement.name}.")
            else:
                for inner in statements_in(statement):
                    visit(inner, prefix)

    visit(tree.body, "")
    return found


def imported_modules(tree: ast.Module) -> set[str]:
    """The ``tests`` modules a module imports from, by path."""
    found = set()
    statements, nodes = [tree.body], []
    while statements:
        for statement in statements.pop():
            nodes.append(statement)
            statements.extend(statements_in(statement))
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module:
            module = node.module if node.level == 0 else f"tests.{node.module}"
            if module.startswith("tests."):
                found.add(module.replace(".", "/") + ".py")
        elif isinstance(node, ast.ImportFrom) and node.level and not node.module:
            found.update(f"tests/{alias.name}.py" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name.replace(".", "/") + ".py" for alias in node.names if alias.name.startswith("tests."))
    return found


def calls_and_asserts(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[set[str], bool]:
    """The names a function calls outside the functions defined in it, and whether it asserts with no helper."""
    called, asserts = set(), False
    stack = list(function.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            name, on_self = called_name(node)
            if name is not None:
                called.add(name)
                asserts = asserts or (on_self and (name.startswith("assert") or name == "fail"))
        asserts = asserts or isinstance(node, ast.Assert) or (isinstance(node, ast.Raise) and is_assertion_error(node.exc))
        stack.extend(ast.iter_child_nodes(node))
    return called, asserts


def own_helpers(tree: ast.Module, seed: set[str] = frozenset()) -> set[str]:
    """The names of a module's functions that hold an assertion, directly or through another such function, a helper
    in ``seed``, those of the modules it imports, included."""
    defined = functions(tree)
    read = {name.rsplit(".", 1)[-1]: [] for name in defined}
    for name, function in defined.items():
        read[name.rsplit(".", 1)[-1]].append(calls_and_asserts(function))
    helpers = set(seed) | {name for name, found in read.items() if any(asserts for _, asserts in found)}
    while True:
        more = {name for name, found in read.items()
                if name not in helpers and any(called & helpers for called, _ in found)}
        if not more:
            return helpers - (set(seed) - set(read))
        helpers |= more


def assertions_at(sources: dict[str, str], everything: dict[str, str] | None = None) -> dict[str, collections.Counter]:
    """Each function's assertions, ``path::qualified name`` to a count by text, over ``{path: source}``; a module they
    import from is taken from ``everything`` for its helpers, when it isn't among them."""
    def parsed(path: str, source: str) -> ast.Module | None:
        try:
            return ast.parse(source, filename=path)
        except SyntaxError:
            return None
    trees = {path: tree for path, source in sources.items() if (tree := parsed(path, source)) is not None}
    imported = dict(trees)
    waiting = list(trees.values())
    while waiting:
        for module in imported_modules(waiting.pop()):
            if module not in imported and module in (everything or {}):
                if (other := parsed(module, everything[module])) is not None:
                    imported[module] = other
                    waiting.append(other)
    helpers: dict[str, set[str]] = {}

    def helpers_of(path: str, seen: frozenset[str] = frozenset()) -> set[str]:
        """A module's helpers, those of the modules it imports from seeding its own: a wrapper of ``expect()`` is one."""
        if path in helpers:
            return helpers[path]
        tree = imported.get(path)
        if tree is None or path in seen:
            return set()
        seed = set().union(*(helpers_of(module, seen | {path}) for module in imported_modules(tree)))
        helpers[path] = own_helpers(tree, seed)
        return helpers[path]

    found = {}
    for path, tree in trees.items():
        known = set(helpers_of(path))
        for module in imported_modules(tree):
            known |= helpers_of(module)
        module_literals = bound_literals(tree.body)
        classes = {}

        def visit_classes(body: list[ast.stmt], prefix: str) -> None:
            for statement in body:
                if isinstance(statement, ast.ClassDef):
                    classes[f"{prefix}{statement.name}"] = statement
                    visit_classes(statement.body, f"{prefix}{statement.name}.")

        visit_classes(tree.body, "")

        def class_literals(qualified: str) -> dict[str, str]:
            """A class's literals as ``self.``, ``cls.`` and its own name see them, its bases in the module first."""
            node = classes.get(qualified)
            if node is None:
                return {}
            literals = {}
            for base in node.bases:
                if isinstance(base, ast.Name) and base.id in classes and base.id != qualified:
                    literals.update(class_literals(base.id))
            for name, value in bound_literals(node.body).items():
                for owner in ("self", "cls", node.name):
                    literals[f"{owner}.{name}"] = value
            return literals

        for name, function in functions(tree).items():
            owner = name.rsplit(".", 1)[0] if "." in name else ""
            found[f"{path}::{name}"] = function_assertions(function, known,
                                                           {**module_literals, **class_literals(owner)})
    return found


def blobs_at(root: Path, revision: str) -> dict[str, str]:
    """Each test module's blob at ``revision``, by path."""
    blobs = {}
    for line in git(root, "ls-tree", "-r", revision, "--", "tests").splitlines():
        meta, path = line.split("\t", 1)
        if path.endswith(".py") and not path.startswith(LEFT_OUT):
            blobs[path] = meta.split()[2]
    return blobs


def sources_at(root: Path, revision: str, paths: list[str]) -> dict[str, str]:
    # One git process for every file, rather than one a file.
    done = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], input="".join(
        f"{revision}:{path}\n" for path in paths).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        raise Refused(f"git cat-file: {done.stderr.decode(errors='replace').strip()}")
    sources, data, at = {}, done.stdout, 0
    for path in paths:
        end = data.index(b"\n", at)
        fields = data[at:end].split()
        if len(fields) != 3:
            raise Refused(f"git cat-file: {path}: {data[at:end].decode(errors='replace')}")
        size = int(fields[2])
        sources[path] = data[end + 1:end + 1 + size].decode("utf-8")
        at = end + 1 + size + 1
    return sources


def compare(base: dict[str, collections.Counter], head: dict[str, collections.Counter],
            listed: list[dict]) -> tuple[list[str], list[str]]:
    """The assertions removed or changed and not listed, and the entries refused, by ``path::function``."""
    refused = [f"{entry['function']}: its target {entry['to']} is not a function at the head"
               for entry in listed if "to" in entry and entry["to"] not in head]
    allowed: collections.Counter = collections.Counter()
    for entry in listed:
        allowed[(entry["function"], entry["assertion"])] += entry.get("count", 1)
    lost = []
    for function, counted in sorted(base.items()):
        for text, count in sorted((counted - head.get(function, collections.Counter())).items()):
            unlisted = count - allowed[(function, text)]
            if unlisted > 0:
                lost.append(f"{function}: {unlisted} of {text}")
    return lost, refused


def run_assertions(arguments: argparse.Namespace) -> int:
    root = Path(arguments.root).resolve()
    listed = read_moved(root, arguments.moved)["assertions"]
    blobs = {revision: blobs_at(root, revision) for revision in (arguments.base, arguments.head)}
    base_blobs, head_blobs = blobs[arguments.base], blobs[arguments.head]
    changed = {path for path in {*base_blobs, *head_blobs} if base_blobs.get(path) != head_blobs.get(path)}
    # A module unchanged at both ends asserts the same, unless a helper it imports from a changed one did: it is read
    # when its source names a changed module. What a read module imports is read for its helpers.
    names = {Path(path).with_suffix("").as_posix().replace("/", ".") for path in changed}
    short = {name.rsplit(".", 1)[-1] for name in names}
    every = {revision: sources_at(root, revision, sorted(found)) for revision, found in blobs.items()}
    read = set(changed) | {path for revision in every for path, source in every[revision].items()
                           if any(name in source for name in names) or any(f"import {name}" in source or
                                                                           f".{name} import" in source
                                                                           for name in short)}
    # A listed target's module is read too, so a target in a module the range leaves alone is still found.
    read |= {entry["to"].split("::", 1)[0] for entry in listed if "to" in entry}
    base = assertions_at({path: source for path, source in every[arguments.base].items() if path in read}, every[arguments.base])
    head = assertions_at({path: source for path, source in every[arguments.head].items() if path in read}, every[arguments.head])
    lost, refused = compare(base, head, listed)
    for line in refused:
        print(f"REFUSED: {line}")
    for line in lost:
        print(f"LOST: {line}")
    if refused:
        return 2
    if lost:
        return 1
    print(f"assertions: none removed or changed from {arguments.base} to {arguments.head} but those listed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="the checkout; this script's own when absent")
    parser.add_argument("--moved", type=Path, help=f"the list, under the root; {MOVED} when absent")
    commands = parser.add_subparsers(dest="command", required=True)
    ids = commands.add_parser("ids", help="every reference id is in the suite or listed")
    ids.add_argument("--reference", action="append", required=True, type=Path,
                     help="a --timings file whose discoveredTests the suite keeps; repeat it for several")
    assertions = commands.add_parser("assertions", help="every assertion at the base is at the head or listed")
    assertions.add_argument("--base", required=True)
    assertions.add_argument("--head", default="HEAD")
    arguments = parser.parse_args(argv)
    try:
        return run_ids(arguments) if arguments.command == "ids" else run_assertions(arguments)
    except Refused as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
