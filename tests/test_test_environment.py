from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.corpus_copy import copy_corpus


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bootstrap-test-environment.py"


def _load_bootstrap():
    spec = importlib.util.spec_from_file_location("bootstrap_test_environment", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NamedEnvironmentTests(unittest.TestCase):
    def test_the_command_line_names_the_environment_and_only_a_venv_in_the_checkout(self) -> None:
        bootstrap = _load_bootstrap()
        with mock.patch.object(bootstrap, "bootstrap", return_value=Path("python")) as run, mock.patch("builtins.print"):
            bootstrap.main([])
            bootstrap.main(["--environment", ".venv-3.11"])
        self.assertEqual([call.kwargs["environment"] for call in run.call_args_list], [".venv", ".venv-3.11"])
        for refused in ("../outside", "/tmp/absolute", "skills", ".", "", "venv311", ".venv-a/b", ".venv-"):
            with self.subTest(refused=refused), mock.patch.object(bootstrap, "bootstrap") as run, \
                    mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                bootstrap.main(["--environment", refused])
            run.assert_not_called()

    def test_an_environment_can_be_named_and_the_default_stays_the_checkouts_venv(self) -> None:
        bootstrap = _load_bootstrap()
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(bootstrap.subprocess, "run") as run:
            root = Path(temporary)
            named = bootstrap.bootstrap(root, environment=".venv-3.11")
            default = bootstrap.bootstrap(root)
        root = root.resolve()
        self.assertEqual(named, bootstrap.environment_python(root / ".venv-3.11"))
        self.assertEqual(default, bootstrap.environment_python(root / ".venv"))
        created = [call.args[0][-1] for call in run.call_args_list if "venv" in call.args[0]]
        self.assertEqual(created, [str(root / ".venv-3.11"), str(root / ".venv")])


class PinnedPythonTests(unittest.TestCase):
    """A checkout's `.python-version` chooses the default environment's Python, so it matches CI's."""

    NOT_RUNNING = "3.99"
    REPOSITORY = SCRIPT.parents[1]

    def setUp(self) -> None:
        self.bootstrap = _load_bootstrap()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def pin(self, version: str) -> None:
        (self.root / ".python-version").write_text(f"{version}\n", encoding="utf-8")

    def build(self, *, path: dict[str, str] | None = None, stdout: str = "", returncode: int = 0, **kwargs) -> list[list[str]]:
        """Bootstrap with nothing really run, and return the commands it asked for, in order."""
        answer = subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")
        with mock.patch.object(self.bootstrap.subprocess, "run", return_value=answer) as run, \
                mock.patch.object(self.bootstrap.shutil, "which", side_effect=(path or {}).get):
            try:
                self.bootstrap.bootstrap(self.root, **kwargs)
            finally:
                self.commands = [call.args[0] for call in run.call_args_list]
        return self.commands

    def venv_commands(self, commands: list[list[str]]) -> list[list[str]]:
        return [command for command in commands if command[1:3] == ["-m", "venv"]]

    def test_the_default_environment_uses_the_pinned_python_found_on_the_path(self) -> None:
        self.pin(self.NOT_RUNNING)
        commands = self.build(path={f"python{self.NOT_RUNNING}": "/found/python"})
        self.assertEqual(self.venv_commands(commands), [["/found/python", "-m", "venv", str(self.root / ".venv")]])

    def test_a_python_only_uv_knows_of_is_found_through_uv(self) -> None:
        self.pin(self.NOT_RUNNING)
        commands = self.build(path={"uv": "/found/uv"}, stdout="/uv/python\n")
        self.assertEqual(commands[0], ["/found/uv", "python", "find", self.NOT_RUNNING])
        self.assertEqual(self.venv_commands(commands), [["/uv/python", "-m", "venv", str(self.root / ".venv")]])

    def test_running_the_pinned_python_already_uses_it_and_looks_nowhere_else(self) -> None:
        self.pin(f"{sys.version_info.major}.{sys.version_info.minor}")
        commands = self.build()
        self.assertEqual(self.venv_commands(commands), [[sys.executable, "-m", "venv", str(self.root / ".venv")]])

    def test_a_missing_pinned_python_says_how_to_install_it_and_creates_nothing(self) -> None:
        for path, returncode in (({}, 0), ({"uv": "/found/uv"}, 2)):
            with self.subTest(path=path):
                self.pin(self.NOT_RUNNING)
                with self.assertRaises(SystemExit) as raised:
                    self.build(path=path, returncode=returncode, stdout="/not/an/answer\n")
                self.assertIn(f"uv python install {self.NOT_RUNNING}", str(raised.exception.code))
                self.assertEqual(self.venv_commands(self.commands), [])
                self.assertFalse((self.root / ".venv").exists())

    def test_a_named_environment_keeps_the_python_running_the_script(self) -> None:
        self.pin(self.NOT_RUNNING)
        commands = self.build(environment=".venv-other")
        self.assertEqual(self.venv_commands(commands), [[sys.executable, "-m", "venv", str(self.root / ".venv-other")]])

    def test_an_unpinned_checkout_keeps_the_python_running_the_script(self) -> None:
        commands = self.build()
        self.assertEqual(self.venv_commands(commands), [[sys.executable, "-m", "venv", str(self.root / ".venv")]])

    def test_an_environment_on_another_python_is_rebuilt_and_a_matching_one_is_not(self) -> None:
        self.pin(self.NOT_RUNNING)
        (self.root / ".venv").mkdir()
        path = {f"python{self.NOT_RUNNING}": "/found/python"}
        target = str(self.root / ".venv")
        for line, command in (("version = 3.14.3", ["/found/python", "-m", "venv", "--clear", target]),
                              ("version_info = 3.14.3", ["/found/python", "-m", "venv", "--clear", target]),
                              ("home = /somewhere", ["/found/python", "-m", "venv", "--clear", target]),
                              (f"version = {self.NOT_RUNNING}.1", ["/found/python", "-m", "venv", target])):
            with self.subTest(line=line):
                (self.root / ".venv/pyvenv.cfg").write_text(f"{line}\n", encoding="utf-8")
                self.assertEqual(self.venv_commands(self.build(path=path)), [command])

    def test_the_pin_is_what_ci_and_the_release_run_and_the_declared_minimum(self) -> None:
        pin = (self.REPOSITORY / ".python-version").read_text(encoding="utf-8").strip()
        self.assertIn(f'requires-python = ">={pin}"', (self.REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))
        workflows = self.REPOSITORY / ".github/workflows"
        ci = (workflows / "ci.yml").read_text(encoding="utf-8")
        versions = re.findall(r'python-version: "([^"]+)"', ci)
        self.assertTrue(versions)
        self.assertEqual(set(versions), {pin})


def _write_dependency_wheel(path: Path, identity: str) -> None:
    dist_info = "fixture_dependency-1.0.dist-info"
    files = {
        "fixture_dependency.py": f"IDENTITY = {identity!r}\n",
        f"{dist_info}/METADATA": "Metadata-Version: 2.1\nName: fixture-dependency\nVersion: 1.0\n",
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: isolation-test\n"
            "Root-Is-Purelib: true\nTag: py3-none-any\n"
        ),
    }
    files[f"{dist_info}/RECORD"] = "".join(f"{name},,\n" for name in (*files, f"{dist_info}/RECORD"))
    with zipfile.ZipFile(path, "w") as wheel:
        for name, contents in files.items():
            wheel.writestr(name, contents)


def _write_checkout(root: Path, identity: str) -> None:
    root.mkdir()
    (root / "checkout_marker.py").write_text(f"IDENTITY = {identity!r}\n", encoding="utf-8")
    dependency = root / "fixture_dependency-1.0-py3-none-any.whl"
    _write_dependency_wheel(dependency, identity)
    (root / "pyproject.toml").write_text(
        "[build-system]\nrequires = []\nbuild-backend = \"fixture_backend\"\n"
        "backend-path = [\".\"]\n",
        encoding="utf-8",
    )
    (root / "fixture_backend.py").write_text(
        "from pathlib import Path\n"
        "import zipfile\n\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "DIST_INFO = 'fixture_checkout-1.0.dist-info'\n"
        "WHEEL = 'fixture_checkout-1.0-py3-none-any.whl'\n\n"
        "def build_editable(wheel_directory, config_settings=None, metadata_directory=None):\n"
        "    files = {\n"
        "        'fixture_checkout.pth': f'{ROOT}\\n',\n"
        "        f'{DIST_INFO}/METADATA': (\n"
        "            'Metadata-Version: 2.1\\nName: fixture-checkout\\nVersion: 1.0\\n'\n"
        "            'Provides-Extra: test\\n'\n"
        f"            'Requires-Dist: fixture-dependency @ {dependency.as_uri()} ; extra == \\\"test\\\"\\n'\n"
        "        ),\n"
        "        f'{DIST_INFO}/WHEEL': (\n"
        "            'Wheel-Version: 1.0\\nGenerator: isolation-test\\n'\n"
        "            'Root-Is-Purelib: true\\nTag: py3-none-any\\n'\n"
        "        ),\n"
        "    }\n"
        "    files[f'{DIST_INFO}/RECORD'] = ''.join(\n"
        "        f'{name},,\\n' for name in (*files, f'{DIST_INFO}/RECORD')\n"
        "    )\n"
        "    with zipfile.ZipFile(Path(wheel_directory) / WHEEL, 'w') as wheel:\n"
        "        for name, contents in files.items():\n"
        "            wheel.writestr(name, contents)\n"
        "    return WHEEL\n",
        encoding="utf-8",
    )


class TestEnvironmentTests(unittest.TestCase):
    def test_each_worktree_bootstrap_installs_its_own_source_and_test_dependency(self) -> None:
        bootstrap = _load_bootstrap()
        with tempfile.TemporaryDirectory() as temporary:
            worktrees = [Path(temporary) / f"worktree-{index}" for index in range(2)]
            for index, worktree in enumerate(worktrees):
                _write_checkout(worktree, f"worktree-{index}")

            environment = {
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "PIP_NO_INDEX": "1",
                "PIP_QUIET": "1",
            }
            with mock.patch.dict(os.environ, environment):
                interpreters = [bootstrap.bootstrap(worktree) for worktree in worktrees]

            self.assertNotEqual(*interpreters)
            observations = [
                subprocess.run(
                    [
                        str(interpreter),
                        "-I",
                        "-c",
                        (
                            "import checkout_marker, fixture_dependency; "
                            "print(checkout_marker.IDENTITY); "
                            "print(fixture_dependency.IDENTITY); "
                            "print(checkout_marker.__file__); "
                            "print(fixture_dependency.__file__)"
                        ),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.splitlines()
                for interpreter in interpreters
            ]
            for index, (worktree, lines) in enumerate(zip(worktrees, observations, strict=True)):
                self.assertEqual(lines[:2], [f"worktree-{index}", f"worktree-{index}"])
                resolved = worktree.resolve()
                self.assertTrue(Path(lines[2]).is_relative_to(resolved))
                self.assertTrue(Path(lines[3]).is_relative_to(resolved / ".venv"))

    def test_page_lane_without_node_fails_naming_node_before_creating_anything(self) -> None:
        bootstrap = _load_bootstrap()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "worktree"
            root.mkdir()
            (root / "package-lock.json").write_text("{}\n", encoding="utf-8")
            with mock.patch.object(bootstrap.shutil, "which", return_value=None):
                with self.assertRaises(SystemExit) as raised:
                    bootstrap.bootstrap(root)
            self.assertIn("Node.js 20 or newer", str(raised.exception.code))
            self.assertFalse((root / ".venv").exists())



TESTS = Path(__file__).resolve().parent
CACHED_MAIN = TESTS / "cached_main.py"

# What a script sees of its own start, printed as JSON: compared between a plain start and one through the helper.
SEEN = r'''
import json, os, sys
import seen_sibling
marker = "the script's own globals"
print(json.dumps({"argv": sys.argv, "file": __file__, "name": __name__, "path0": sys.path[0],
                  "main_is_own": sys.modules["__main__"].__dict__ is globals(),
                  "sibling_reads": seen_sibling.read(), "cwd": os.getcwd()}))
sys.exit(int(os.environ.get("SEEN_EXIT", "0")))
'''
# A module the script imports that reads the script's globals through sys.modules['__main__'], as delivery_state.py's
# collab binding does.
SEEN_SIBLING = r'''
import sys
def read():
    return getattr(sys.modules["__main__"], "marker", None)
'''
FAILS = 'def inner():\n    raise ValueError("the script failed")\n\n\ninner()\n'
# A tool and a module it imports, as an installed release holds them; the tool prints what the module sees of its own
# import, and the module raises when asked to, so a traceback through it can be read.
TOOL = r'''
import json, os, sys
import tool_module
print(json.dumps(tool_module.seen()))
if os.environ.get("TOOL_RAISE"):
    tool_module.fail()
'''
TOOL_MODULE = r'''
import sys
VALUE = "one"
def seen():
    me = sys.modules[__name__]
    return {"file": __file__, "name": __name__, "package": __package__, "cached": __cached__,
            "origin": __spec__.origin, "loader_is_source": isinstance(__loader__, __import__("importlib.machinery").machinery.SourceFileLoader),
            "globals": sorted(name for name in globals() if name != "__builtins__"), "own": me.__dict__ is globals(),
            "value": VALUE}
def fail():
    raise ValueError("the module failed")
'''


class CachedMainTests(unittest.TestCase):
    """`tests/cached_main.py` starts a script as `python -B <script>` does, from a code object it keeps."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "real").mkdir()
        (self.root / "real/seen.py").write_text(SEEN)
        (self.root / "real/seen_sibling.py").write_text(SEEN_SIBLING)
        (self.root / "real/fails.py").write_text(FAILS)
        (self.root / "link").symlink_to(self.root / "real")
        self.cache = self.root / "cache"

    def start(self, *argv: str, cached: bool, cache: bool = True, **environment: str) -> subprocess.CompletedProcess:
        env = {key: value for key, value in os.environ.items() if key != "AGENT_SKILLS_CODE_CACHE"}
        env.update(environment)
        if cache:
            env["AGENT_SKILLS_CODE_CACHE"] = str(self.cache)
        helper = [str(CACHED_MAIN)] if cached else []
        return subprocess.run([sys.executable, "-B", *helper, *argv], cwd=self.root, env=env, text=True,
                              capture_output=True, timeout=60)

    def kept(self) -> list[str]:
        return sorted(path.name for path in self.cache.iterdir()) if self.cache.exists() else []

    def test_a_cached_start_sees_what_a_plain_start_sees_and_is_kept(self) -> None:
        for script in ("link/seen.py", str(self.root / "link/seen.py")):
            with self.subTest(script=script):
                plain = self.start(script, "one", "--two", cached=False)
                first = self.start(script, "one", "--two", cached=True)
                again = self.start(script, "one", "--two", cached=True)
                for done in (plain, first, again):
                    self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(first.stdout), json.loads(plain.stdout))
                self.assertEqual(json.loads(again.stdout), json.loads(plain.stdout))
                seen = json.loads(plain.stdout)
                self.assertEqual(seen["argv"], [script, "one", "--two"])
                self.assertEqual(seen["name"], "__main__")
                self.assertEqual(seen["file"], str(self.root / "link/seen.py"))
                self.assertEqual(seen["path0"], str((self.root / "real").resolve()))
                self.assertTrue(seen["main_is_own"])
                self.assertEqual(seen["sibling_reads"], "the script's own globals")
        # One code object for the script, kept across both spellings of its path, and one for the module it imports.
        self.assertEqual(len([name for name in self.kept() if name.endswith(".code")]), 2)

    def test_an_exit_code_and_an_uncaught_exception_read_as_a_plain_start_reads(self) -> None:
        plain = self.start("real/seen.py", cached=False, SEEN_EXIT="7")
        cached = self.start("real/seen.py", cached=True, SEEN_EXIT="7")
        self.assertEqual((plain.returncode, cached.returncode), (7, 7))
        plain = self.start("real/fails.py", cached=False)
        cached = self.start("real/fails.py", cached=True)
        self.assertEqual((plain.returncode, cached.returncode), (1, 1))
        self.assertEqual(cached.stderr, plain.stderr)
        self.assertIn('ValueError: the script failed', cached.stderr)
        self.assertNotIn("cached_main", cached.stderr)

    def test_one_source_at_two_paths_keeps_a_code_object_for_each(self) -> None:
        # The code names the file it was compiled from: each path's traceback names that path, never the other.
        (self.root / "real/also_fails.py").write_text(FAILS)
        first = self.start("real/fails.py", cached=True)
        second = self.start("real/also_fails.py", cached=True)
        self.assertIn(str(self.root / "real/fails.py"), first.stderr)
        self.assertIn(str(self.root / "real/also_fails.py"), second.stderr)
        self.assertNotIn(str(self.root / "real/fails.py"), second.stderr)
        # One source is kept once, whatever path holds it: the code is given each path's name as it is loaded.
        self.assertEqual(len(self.kept()), 1)

    def release(self, name: str) -> Path:
        """An installed release of the tool, at a path of its own."""
        folder = self.root / name
        folder.mkdir()
        (folder / "tool.py").write_text(TOOL)
        (folder / "tool_module.py").write_text(TOOL_MODULE)
        return folder

    def stamps(self) -> dict[str, int]:
        return {path.name: path.stat().st_mtime_ns for path in self.cache.iterdir()}

    def test_a_second_release_of_the_same_source_compiles_neither_the_tool_nor_its_imports(self) -> None:
        first, second = self.release("one"), self.release("two")
        started = self.start(str(first / "tool.py"), cached=True)
        self.assertEqual(started.returncode, 0, started.stderr)
        kept = self.stamps()
        self.assertEqual(len(kept), 2, kept)
        again = self.start(str(second / "tool.py"), cached=True)
        self.assertEqual(again.returncode, 0, again.stderr)
        # Nothing compiled is written again, and the module took the second release's name.
        self.assertEqual(self.stamps(), kept)
        self.assertEqual(json.loads(again.stdout)["file"], str(second / "tool_module.py"))
        # Each release's traceback names its own files, the tool's and the module's.
        for release, other in ((first, second), (second, first)):
            failed = self.start(str(release / "tool.py"), cached=True, TOOL_RAISE="1")
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertIn(f'File "{release / "tool.py"}"', failed.stderr)
            self.assertIn(f'File "{release / "tool_module.py"}"', failed.stderr)
            self.assertNotIn(str(other), failed.stderr)
        self.assertEqual(self.stamps(), kept)
        self.assertEqual(list(self.root.rglob("__pycache__")), [])

    def test_a_module_imported_through_the_kept_code_sees_what_a_plain_start_gives_it(self) -> None:
        release = self.release("one")
        plain = self.start(str(release / "tool.py"), cached=False)
        cached = self.start(str(release / "tool.py"), cached=True)
        again = self.start(str(release / "tool.py"), cached=True)
        for done in (plain, cached, again):
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(cached.stdout), json.loads(plain.stdout))
        self.assertEqual(json.loads(again.stdout), json.loads(plain.stdout))
        self.assertEqual(json.loads(plain.stdout)["name"], "tool_module")
        self.assertTrue(json.loads(plain.stdout)["own"])

    def test_a_unit_under_the_runner_keeps_code_in_the_run_s_folder_and_leaves_it_for_the_run(self) -> None:
        probe = "import os, tests; print(tests.CODE_CACHE); print(os.environ['AGENT_SKILLS_CODE_CACHE'])"
        run_folder = self.root / "run-code"
        run_folder.mkdir()
        for given, adopted in ((str(run_folder), True), (None, False), (str(self.root / "missing"), False)):
            with self.subTest(given=given):
                env = {key: value for key, value in os.environ.items()
                       if key not in {"AGENT_SKILLS_CODE_CACHE", "AGENT_SKILLS_RUN_CODE_CACHE"}}
                if given is not None:
                    env["AGENT_SKILLS_RUN_CODE_CACHE"] = given
                done = subprocess.run([sys.executable, "-B", "-c", probe], cwd=TESTS.parent, env=env, text=True,
                                      capture_output=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                held, exported = done.stdout.split()
                self.assertEqual(held, exported)
                if adopted:
                    # The run's folder is used, and left for the runner to remove as the run ends.
                    self.assertEqual(held, str(run_folder))
                    self.assertTrue(run_folder.is_dir())
                else:
                    # A process of its own makes a fresh folder and removes it as it exits.
                    self.assertNotEqual(held, str(run_folder))
                    self.assertFalse(Path(held).exists())

    def test_a_tool_loaded_in_process_keeps_the_code_of_the_modules_it_imports(self) -> None:
        release = self.release("one")
        probe = (f"import sys; sys.path.insert(0, {str(release)!r}); import importlib.util as u; "
                 f"spec = u.spec_from_file_location('cached_main', {str(CACHED_MAIN)!r}); m = u.module_from_spec(spec); "
                 f"spec.loader.exec_module(m); tool = m.load('tool', {str(release / 'tool.py')!r})")
        env = {**os.environ, "AGENT_SKILLS_CODE_CACHE": str(self.cache)}
        done = subprocess.run([sys.executable, "-B", "-c", probe], cwd=self.root, env=env, text=True,
                              capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        # The tool's own code and the module it imports.
        self.assertEqual(len([name for name in self.kept() if name.endswith(".code")]), 2, self.kept())

    def test_a_same_length_edit_with_its_time_put_back_is_seen_by_the_next_start(self) -> None:
        release = self.release("one")
        self.assertEqual(json.loads(self.start(str(release / "tool.py"), cached=True).stdout)["value"], "one")
        for path, old, new in ((release / "tool_module.py", 'VALUE = "one"', 'VALUE = "two"'),
                               (release / "tool.py", "print(json.dumps(", "print(json.dumpz(")):
            with self.subTest(path=path.name):
                before = path.stat()
                text = path.read_text()
                path.write_text(text.replace(old, new))
                self.assertEqual(path.stat().st_size, before.st_size)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                done = self.start(str(release / "tool.py"), cached=True)
                if path.name == "tool_module.py":
                    self.assertEqual(json.loads(done.stdout)["value"], "two")
                else:
                    self.assertIn("AttributeError", done.stderr)
                    self.assertIn("dumpz", done.stderr)

    def test_a_changed_source_is_compiled_afresh(self) -> None:
        script = self.root / "real/changes.py"
        script.write_text('print("before")\n')
        self.assertEqual(self.start("real/changes.py", cached=True).stdout, "before\n")
        script.write_text('print("after!")\n')
        self.assertEqual(self.start("real/changes.py", cached=True).stdout, "after!\n")
        self.assertEqual(len(self.kept()), 2)

    def test_two_processes_starting_at_once_share_the_cache(self) -> None:
        # A large source, so both compile it at once.
        script = self.root / "real/large.py"
        script.write_text("".join(f"def f{n}(x):\n    return x + {n}\n" for n in range(20000)) + 'print("ran")\n')
        env = {**os.environ, "AGENT_SKILLS_CODE_CACHE": str(self.cache)}
        starts = [subprocess.Popen([sys.executable, "-B", str(CACHED_MAIN), "real/large.py"], cwd=self.root, env=env,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        outputs = [start.communicate(timeout=120) for start in starts]
        self.assertEqual([(start.returncode, out) for start, (out, _) in zip(starts, outputs)], [(0, "ran\n")] * 2,
                         [err for _, err in outputs])
        self.assertEqual(len(self.kept()), 1, self.kept())
        self.assertTrue(self.kept()[0].endswith(".code"))
        self.assertEqual(self.start("real/large.py", cached=True).stdout, "ran\n")

    def test_a_state_tool_command_that_loads_its_collab_module_reads_as_a_plain_start(self) -> None:
        # The state tool binds its collab module's `state_tool` to sys.modules['__main__']: a start that left the helper
        # registered there would hand collab a module without the state tool's names.
        tool = TESTS.parent / "skills/orchestrate-work/scripts/delivery_state.py"
        record = self.root / "record"
        made = self.start(str(tool), "--dir", str(record), "init", "--headline", "a fixture", cached=False)
        self.assertEqual(made.returncode, 0, made.stderr)
        argv = (str(tool), "--dir", str(record), "collab-ingest", "--key", "FX-1")
        plain, cached = self.start(*argv, cached=False), self.start(*argv, cached=True)
        self.assertEqual((cached.returncode, cached.stdout, cached.stderr),
                         (plain.returncode, plain.stdout, plain.stderr))
        self.assertEqual(plain.returncode, 1, plain.stderr)
        self.assertEqual(json.loads(cached.stdout)["code"], "collab.not_shared")

    def test_without_a_cache_folder_it_runs_and_keeps_nothing(self) -> None:
        done = self.start("real/seen.py", cached=True, cache=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["main_is_own"])
        self.assertEqual(self.kept(), [])


RELEASE_PROBE = """
import json, os, sys, unittest
from tests.test_run_delivery import installed_release
built = installed_release()
skill = built.generation / "skills/run-delivery/SKILL.md"
unchanged = not skill.read_text().endswith("changed")
attempts = {}
shared = built.shared or built.build
for name, path, write in (
        ("its installed file", skill, lambda p: open(p, "a").write("changed")),
        ("a new file in its generation", built.generation / "new.txt", lambda p: p.write_text("new")),
        ("a new file in its install", built.install / "new.txt", lambda p: p.write_text("new")),
        ("the archive", built.archive, lambda p: open(p, "ab").write(b"changed")),
        ("the shared install", shared / "install/README.md", lambda p: open(p, "a").write("changed")),
        ("a new file beside the archive", built.archive.parent / "new.txt", lambda p: p.write_text("new")),
        ("a file removed from the shared install", shared / "install/README.md", os.unlink)):
    try:
        write(path)
        attempts[name] = "written"
    except OSError as error:
        attempts[name] = type(error).__name__
archive = os.stat(built.archive)
print(json.dumps({"generation": str(built.generation), "archive": str(built.archive), "build": str(built.build),
                  "shared": built.shared and str(built.shared), "unchanged": unchanged,
                  "archiveStamp": [archive.st_ino, archive.st_mtime_ns, archive.st_ctime_ns], "attempts": attempts,
                  "tool": built.tool.is_file()}))
if os.environ.get("PROBE_CLEANUP"):
    unittest.case.doModuleCleanups()
"""


class SharedReleaseTests(unittest.TestCase):
    """`installed_release()` in `tests/test_run_delivery.py`: built once in a run, kept by what it is built from."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="shared-release-")).resolve()
        self.addCleanup(self.remove, self.root)
        self.releases = self.root / "releases"
        self.releases.mkdir()

    @staticmethod
    def remove(path: Path) -> None:
        for folder, _, _ in os.walk(path):
            os.chmod(folder, 0o700)
        shutil.rmtree(path, ignore_errors=True)

    def environment(self, releases: Path | None, **extra: str) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if key != "AGENT_SKILLS_RUN_RELEASES"}
        if releases is not None:
            env["AGENT_SKILLS_RUN_RELEASES"] = str(releases)
        return {**env, **extra}

    def probe(self, env: dict[str, str]) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-B", "-c", RELEASE_PROBE], cwd=TESTS.parent, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def finish(self, started: subprocess.Popen) -> dict:
        out, err = started.communicate(timeout=300)
        self.assertEqual(started.returncode, 0, err)
        return json.loads(out)

    def test_the_units_of_a_run_share_one_build_that_no_case_can_change(self) -> None:
        env = self.environment(self.releases, PROBE_CLEANUP="1")
        # Two units asking at once, and a third after them.
        first, second = self.probe(env), self.probe(env)
        reports = [self.finish(first), self.finish(second)]
        reports.append(self.finish(self.probe(env)))
        # One build, the run's: the archive each saw is the one still there.
        self.assertEqual({report["shared"] for report in reports}, {reports[0]["shared"]})
        self.assertTrue(Path(reports[0]["shared"]).is_relative_to(self.releases))
        self.assertEqual({report["archive"] for report in reports}, {reports[0]["archive"]})
        archive = os.stat(reports[0]["archive"])
        stamp = [archive.st_ino, archive.st_mtime_ns, archive.st_ctime_ns]
        self.assertEqual([report["archiveStamp"] for report in reports], [stamp] * 3)
        self.assertEqual(len([entry for entry in self.releases.iterdir() if entry.is_dir()]), 1)
        # Each unit installs it in a folder of its own, which its cases may change, and which no other unit sees: each
        # found its install unchanged although the units before it wrote into theirs. The shared build refuses a write.
        self.assertEqual(len({report["generation"] for report in reports}), 3)
        self.assertTrue(all(Path(report["generation"]).is_relative_to(Path(report["build"]).resolve()) for report in reports))
        self.assertEqual([report["unchanged"] for report in reports], [True] * 3)
        attempts = {"its installed file": "written", "a new file in its generation": "written",
                    "a new file in its install": "written", "the archive": "PermissionError",
                    "the shared install": "PermissionError", "a new file beside the archive": "PermissionError",
                    "a file removed from the shared install": "PermissionError"}
        self.assertEqual([report["attempts"] for report in reports], [attempts] * 3)
        self.assertTrue(all(report["tool"] for report in reports))
        # Each unit's own copy goes with it, and the run's build stays for the runner to remove.
        self.assertEqual([Path(report["build"]).exists() for report in reports], [False] * 3)
        self.assertTrue(Path(reports[0]["archive"]).is_file())

    def test_a_build_a_stopped_unit_left_half_done_is_built_again(self) -> None:
        import tests.test_run_delivery as harness
        half = self.releases / harness.release_key(harness.ROOT, harness.PROFILE)
        (half / "runtime").mkdir(parents=True)
        (half / "runtime/stray.txt").write_text("left by a unit stopped mid-build")
        report = self.finish(self.probe(self.environment(self.releases, PROBE_CLEANUP="1")))
        self.assertEqual(report["shared"], str(half))
        self.assertTrue((half / "built").is_file())
        self.assertFalse((half / "runtime/stray.txt").exists())
        self.assertTrue(report["tool"])

    def test_a_unit_without_the_runner_builds_its_own_release_and_removes_it(self) -> None:
        report = self.finish(self.probe(self.environment(None, PROBE_CLEANUP="1")))
        self.assertTrue(report["tool"])
        self.assertIsNone(report["shared"])
        self.assertTrue(Path(report["generation"]).is_relative_to(Path(report["build"]).resolve()))
        self.assertFalse(Path(report["build"]).exists())
        self.assertFalse(Path(report["generation"]).exists())
        self.assertEqual(list(self.releases.iterdir()), [])

    def test_a_same_size_edit_with_its_time_put_back_keys_a_new_build(self) -> None:
        import tests.test_run_delivery as harness
        corpus = copy_corpus(self.root / "corpus")
        key = harness.release_key(corpus, harness.PROFILE)
        # Kept by content alone: the copy at another path has the source's key.
        self.assertEqual(key, harness.release_key(harness.ROOT, harness.PROFILE))
        for relative in ("skills/run-delivery/SKILL.md", "product-runtime/kernel.mjs", "agent_skills/release.py"):
            with self.subTest(relative=relative):
                path = corpus / relative
                before = os.stat(path)
                data = path.read_bytes()
                edited = data[:-2] + bytes([data[-2] ^ 1]) + data[-1:]
                path.write_bytes(edited)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                self.assertEqual(os.stat(path).st_size, before.st_size)
                self.assertNotEqual(harness.release_key(corpus, harness.PROFILE), key)
                path.write_bytes(data)
                self.assertEqual(harness.release_key(corpus, harness.PROFILE), key)
        # The steps that build and seal it are part of what it is built from too.
        for step in ("build_installed", "seal"):
            with self.subTest(step=step), mock.patch.object(harness, step, harness.remove_release):
                self.assertNotEqual(harness.release_key(corpus, harness.PROFILE), key)


class CredentialTests(unittest.TestCase):
    """No test process, and nothing a test starts, holds a provider token the delivery views list."""

    def test_every_listed_credential_leaves_a_test_process_and_what_it_starts(self) -> None:
        views = json.loads((TESTS.parent / ".agents/delivery-views.json").read_text(encoding="utf-8"))
        listed = sorted({*views["scrubEnv"], views["hosted"]["tokenEnv"]})
        self.assertIn("LINEAR_API_KEY", listed)
        with tempfile.TemporaryDirectory() as temporary:
            seen = Path(temporary) / "seen.json"
            env = {**os.environ, **{name: f"sentinel-{name}" for name in listed}, CredentialProbe.OUT: str(seen)}
            # Named by its import path: a direct start of this file runs as __main__, which the child can't import.
            probe = "tests.test_test_environment.CredentialProbe"
            done = subprocess.run([sys.executable, "-B", "-m", "unittest", probe], cwd=TESTS.parent, env=env, text=True,
                                  capture_output=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            self.assertIn("Ran 1 test", done.stderr)
            self.assertNotIn("skipped", done.stderr)
            reached = json.loads(seen.read_text(encoding="utf-8"))
        self.assertEqual(reached, {"probe": [], "child": []})


class CredentialProbe(unittest.TestCase):
    """The case `CredentialTests` starts through the tests package: it reports which listed credentials it and its
    own child still hold. Skipped in any other run."""

    OUT = "AGENT_SKILLS_CREDENTIAL_PROBE"

    def test_report_the_credentials_held_here(self) -> None:
        out = os.environ.get(self.OUT)
        if not out:
            self.skipTest("started only by CredentialTests")
        sentinel = [name for name, value in os.environ.items() if value == f"sentinel-{name}"]
        child = subprocess.run([sys.executable, "-B", "-c",
                                "import json, os; print(json.dumps(sorted(n for n, v in os.environ.items() "
                                "if v == 'sentinel-' + n)))"], text=True, capture_output=True, timeout=60, check=True)
        Path(out).write_text(json.dumps({"probe": sorted(sentinel), "child": json.loads(child.stdout)}),
                             encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
