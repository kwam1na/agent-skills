"""Every function in the tests that makes a Git repository makes it quiet, as `tests/quiet_git.py` sets out.

A repository with automatic maintenance on starts a detached `git maintenance run --auto` after a commit, a fetch
or a push, which races a fixture's clones and its removal of the folder. The guard reads each `tests/*.py` by its
syntax tree, runs no git, and names every function that makes a repository with none of `quieten`, `quiet_clone`
or `QUIET` in it.
"""

from __future__ import annotations

import ast
import tempfile
import textwrap
import unittest
from collections.abc import Iterator
from pathlib import Path

TESTS = Path(__file__).resolve().parent
QUIET_NAMES = frozenset({"quieten", "quiet_clone", "QUIET"})
QUIET_SETTINGS = ("maintenance.auto=false", "gc.auto=0")
MAKES = frozenset({"init", "clone"})
SHARING = frozenset({"commit", "push", "merge"})
# Functions that make a repository and may stay loud, each as (module, function, why). A repository only read
# once, never committed in, starts no maintenance.
ALLOWLIST: tuple[tuple[str, str, str], ...] = ()


def _strings(node: ast.AST) -> Iterator[str]:
    """The string constants a call argument holds, in order, through lists, tuples, starred lists and f-strings."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.JoinedStr):
        for part in node.values:
            yield from _strings(part)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for element in node.elts:
            yield from _strings(element)
    elif isinstance(node, ast.Starred):
        yield from _strings(node.value)


def _words(call: ast.Call) -> list[str]:
    """Every word of the call's string arguments, in order: a shell line counts word by word."""
    return [word for argument in call.args for text in _strings(argument) for word in text.split()]


def _name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _runs_git_to_make(call: ast.Call) -> bool:
    """A call whose string arguments hold "git" followed, later, by "init" or "clone"."""
    words = _words(call)
    return "git" in words and any(word in MAKES for word in words[words.index("git") + 1:])


def _helper_makes(call: ast.Call) -> bool:
    """A call to a helper named ``*git`` whose first string argument is "init" or "clone"."""
    if not _name(call.func).lower().endswith("git"):
        return False
    first = next((text for argument in call.args for text in _strings(argument)), None)
    return first in MAKES


def _passes_quiet_settings(definition: ast.AST) -> bool:
    texts = [text for node in ast.walk(definition) for text in _strings(node)]
    return all(any(setting in text for text in texts) for setting in QUIET_SETTINGS)


def _is_quiet(function: ast.AST) -> bool:
    return any(isinstance(node, ast.Name) and node.id in QUIET_NAMES
               or isinstance(node, ast.Attribute) and node.attr in QUIET_NAMES
               or isinstance(node, ast.alias) and (node.asname or node.name) in QUIET_NAMES
               for node in ast.walk(function))


class Module:
    """One test module's tree, with where its names come from."""

    def __init__(self, folder: Path, name: str) -> None:
        self.folder = folder
        self.name = name
        self.tree = ast.parse((folder / f"{name}.py").read_text(encoding="utf-8"))
        # A name imported from another module of the folder, as that module and the name there.
        self.imported: dict[str, tuple[str, str]] = {}
        self.modules: dict[str, str] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                source = node.module.rpartition(".")[2] if node.level or node.module.startswith("tests.") \
                    else node.module
                for alias in node.names:
                    self.imported[alias.asname or alias.name] = (source, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.modules[alias.asname or alias.name] = alias.name.rpartition(".")[2]

    def definitions(self, name: str) -> list[ast.AST]:
        return [node for node in ast.walk(self.tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]

    def functions(self) -> Iterator[tuple[str, ast.AST, ast.AST | None]]:
        """Every function with its qualified name and the class it sits in, if any."""

        def visit(node: ast.AST, prefix: str, owner: ast.AST | None):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ClassDef):
                    yield from visit(child, f"{prefix}{child.name}.", child)
                elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{prefix}{child.name}", child, owner
                    yield from visit(child, f"{prefix}{child.name}.", owner)
                else:
                    yield from visit(child, prefix, owner)

        yield from visit(self.tree, "", None)


class Reader:
    """Reads a folder of test modules and names each function that makes a repository without the quiet settings."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.loaded: dict[str, Module | None] = {}

    def module(self, name: str) -> Module | None:
        if name not in self.loaded:
            path = self.folder / f"{name}.py"
            self.loaded[name] = Module(self.folder, name) if path.is_file() else None
        return self.loaded[name]

    def helper_is_quiet(self, module: Module, call: ast.Call) -> bool:
        """Whether the helper's own definition passes both settings; one it can't find counts as not quiet."""
        name = _name(call.func)
        definitions = module.definitions(name)
        if isinstance(call.func, ast.Name) and name in module.imported:
            source, original = module.imported[name]
            found = self.module(source)
            definitions = found.definitions(original) if found else []
        elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) \
                and call.func.value.id in module.modules:
            found = self.module(module.modules[call.func.value.id])
            definitions = found.definitions(name) if found else []
        return bool(definitions) and all(_passes_quiet_settings(definition) for definition in definitions)

    def loud(self) -> list[str]:
        """``module:function (line N)`` for each function that makes a repository with no quiet setting."""
        found = []
        for path in sorted(self.folder.glob("*.py")):
            module = self.module(path.stem)
            for qualified, function, _owner in module.functions():
                if _is_quiet(function):
                    continue
                for node in _own_nodes(function):
                    if isinstance(node, ast.Call) and (
                            _runs_git_to_make(node) or _helper_makes(node) and not self.helper_is_quiet(module, node)):
                        found.append(f"{module.name}:{qualified} (line {node.lineno})")
                        break
        return found

    def sharing(self, module_name: str, function_name: str) -> list[str]:
        """Calls that commit, push or merge, by name or string argument, in the class (or module) holding a function."""
        module = self.module(module_name)
        if module is None:
            return [f"{module_name}: no such module"]
        owners = [owner for qualified, _function, owner in module.functions() if qualified == function_name]
        if not owners:
            return [f"{module_name}:{function_name}: no such function"]
        scope = owners[0] or module.tree
        return [f"{module_name} line {line}" for line in sorted(
            node.lineno for node in ast.walk(scope) if isinstance(node, ast.Call)
            and (_name(node.func) in SHARING or SHARING & set(_words(node))))]


def _own_nodes(function: ast.AST) -> Iterator[ast.AST]:
    """The function's nodes, leaving out those of a function defined inside it, which is read on its own."""
    for child in ast.iter_child_nodes(function):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield child
        yield from _own_nodes(child)


def loud_functions(folder: Path, allowlist: tuple[tuple[str, str, str], ...] = ALLOWLIST) -> list[str]:
    allowed = {f"{module}:{function}" for module, function, _why in allowlist}
    return [entry for entry in Reader(folder).loud() if entry.rpartition(" (line")[0] not in allowed]


class GuardTests(unittest.TestCase):
    def test_every_fixture_repository_in_the_tests_is_quiet(self) -> None:
        self.assertEqual(loud_functions(TESTS), [],
                         "quieten each with tests/quiet_git.py: quieten(path) after git init, quiet_clone for a clone, "
                         "QUIET appended to a config it writes, or both settings in the helper's own definition")

    def test_each_allowlisted_function_shares_nothing(self) -> None:
        reader = Reader(TESTS)
        for module, function, why in ALLOWLIST:
            with self.subTest(function=f"{module}:{function}"):
                self.assertTrue(why.strip())
                self.assertEqual(reader.sharing(module, function), [])


class ReaderTests(unittest.TestCase):
    """The guard's reader over planted modules."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def plant(self, name: str, body: str) -> None:
        (self.folder / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")

    def test_plain_git_init_in_a_function_is_named_with_its_line(self) -> None:
        self.plant("test_loud", """
            import subprocess
            class Fixture:
                def setUp(self):
                    subprocess.run(["git", "init", "-q", "repo"], check=True)
            def make(path):
                subprocess.run(f"git -C {path} clone origin copy", shell=True)
            def reads(path):
                subprocess.run(["git", "log"], cwd=path)
            def not_git(path):
                subprocess.run(["npm", "init", "-y"], cwd=path)
                subprocess.run(["echo", "clone", "before", "git"])
        """)
        self.assertEqual(loud_functions(self.folder),
                         ["test_loud:Fixture.setUp (line 5)", "test_loud:make (line 7)"])

    def test_a_function_with_a_quiet_setting_passes(self) -> None:
        self.plant("test_quiet", """
            import subprocess
            import tests.quiet_git as quiet_git
            from tests.quiet_git import QUIET, quiet_clone, quieten
            def through_the_module(path):
                subprocess.run(["git", "init", path])
                quiet_git.quieten(path)
            def initialised(path):
                subprocess.run(["git", "init", path])
                quieten(path)
            def cloned(origin, path):
                quiet_clone(origin, path)
            def configured(path):
                subprocess.run(["git", "init", path])
                (path / ".git/config").write_text(QUIET)
        """)
        self.assertEqual(loud_functions(self.folder), [])

    def test_a_function_inside_another_is_read_on_its_own(self) -> None:
        self.plant("test_nested", """
            import subprocess
            from tests.quiet_git import quieten
            def outer(path):
                def inner():
                    subprocess.run(["git", "init", path])
                quieten(path)
                inner()
            def loud_outer(path):
                def inner():
                    subprocess.run(["git", "init", path])
                inner()
        """)
        self.assertEqual(loud_functions(self.folder),
                         ["test_nested:outer.inner (line 6)", "test_nested:loud_outer.inner (line 11)"])

    def test_a_helper_making_a_repository_is_quiet_only_when_its_definition_passes_both_settings(self) -> None:
        self.plant("test_helpers", """
            import subprocess
            def _git(cwd, *arguments):
                subprocess.run(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *arguments], cwd=cwd)
            def run_git(cwd, *arguments):
                subprocess.run(["git", "-c", "maintenance.auto=false", *arguments], cwd=cwd)
            def quiet_one(path):
                _git(path, "init")
            def loud_one(path):
                run_git(path, "clone", "origin", "copy")
            def neither(path):
                run_git(path, "status")
        """)
        self.assertEqual(loud_functions(self.folder), ["test_helpers:loud_one (line 10)"])

    def test_a_helper_from_another_module_is_read_through_the_import(self) -> None:
        self.plant("support", """
            import subprocess
            def run_git(cwd, *arguments):
                subprocess.run(["git", *arguments], cwd=cwd, check=True)
            def quiet_git(cwd, *arguments):
                subprocess.run(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *arguments], cwd=cwd)
        """)
        self.plant("test_imports", """
            import tests.support as support
            from tests.support import quiet_git, run_git
            from .support import run_git as relative_git
            def plain(path):
                run_git(path, "init")
            def relative(path):
                relative_git(path, "init")
            def attribute(path):
                support.run_git(path, "init")
            def quiet(path):
                quiet_git(path, "init")
            def attribute_quiet(path):
                support.quiet_git(path, "init")
            def nowhere(path):
                from elsewhere import sh_git
                sh_git(path, "init")
        """)
        self.assertEqual(loud_functions(self.folder),
                         ["test_imports:plain (line 6)", "test_imports:relative (line 8)",
                          "test_imports:attribute (line 10)", "test_imports:nowhere (line 17)"])

    def test_an_allowlisted_function_passes_and_its_class_must_share_nothing(self) -> None:
        self.plant("test_allowed", """
            import subprocess
            class Install:
                def setUp(self):
                    subprocess.run(["git", "init", "folder"])
                def test_reads(self):
                    subprocess.run(["git", "log"])
            class Shared:
                def setUp(self):
                    sh("git", "init", "repo")
                def test_commits(self):
                    sh("git", "commit", "-m", "x")
            def module_level(path):
                subprocess.run(["git", "init", path])
            def pushes(repo):
                repo.push()
        """)
        allowlist = (("test_allowed", "Install.setUp", "read once"), ("test_allowed", "Shared.setUp", "planted"),
                     ("test_allowed", "module_level", "planted"))
        self.assertEqual(loud_functions(self.folder, allowlist), [])
        reader = Reader(self.folder)
        self.assertEqual(reader.sharing("test_allowed", "Install.setUp"), [])
        self.assertEqual(reader.sharing("test_allowed", "Shared.setUp"), ["test_allowed line 12"])
        # A module-level function's scope is its whole module, the other class's commit included.
        self.assertEqual(reader.sharing("test_allowed", "module_level"), ["test_allowed line 12", "test_allowed line 16"])
        self.assertEqual(reader.sharing("test_allowed", "Gone.setUp"), ["test_allowed:Gone.setUp: no such function"])


if __name__ == "__main__":
    unittest.main()
