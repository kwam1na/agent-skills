"""Run a script as `python -B <script> args` does, from code objects compiled once and kept.

`python -B tests/cached_main.py <script> args` runs `<script>` with the same `sys.argv`, `__file__`, `__name__`,
`sys.path[0]` and `sys.modules['__main__']` a plain start gives it, and the same exit code and traceback. Compiling a
large tool from source on every start costs a fixture most of the start, so the compiled code is kept in
`$AGENT_SKILLS_CODE_CACHE`, and so is the code of each module the script imports from outside the standard library and
the installed packages, whose own bytecode Python finds as it always does.

Code is kept by the sha256 of its source alone, read in full on every start, so an edit that keeps the file's size
and modification time is still seen, where Python's own check would miss it. The path is no part of the key: two
installed releases of one source share their code. As it is loaded the code takes the name of the file it was loaded
for, so a traceback names that file, never the other release's. A module imported this way gets the `__file__`,
`__name__`, `__cached__`, `__spec__` and globals a plain import gives it.

Without that variable it compiles as a plain start would and keeps nothing. The cache folder belongs to the test run
or the test process that set it (`tests/__init__.py`), never to a checkout or a generation. Nothing here writes
bytecode beside a source, and nothing sets `PYTHONPYCACHEPREFIX`, so a tool started plainly is still judged by its own
guard against writing it.
"""

from __future__ import annotations

import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import marshal
import os
import sys
import sysconfig
import traceback
import types

CACHE_VARIABLE = "AGENT_SKILLS_CODE_CACHE"


def renamed(code: types.CodeType, path: str) -> types.CodeType:
    """``code`` and every code object it holds, named for the file at ``path``."""
    if code.co_filename == path:
        return code
    constants = tuple(renamed(constant, path) if isinstance(constant, types.CodeType) else constant
                      for constant in code.co_consts)
    return code.replace(co_filename=path, co_consts=constants)


def compiled(path: str, source: bytes):
    """The code of ``source``, named for ``path``: from the cache when an identical source was compiled before."""
    folder = os.environ.get(CACHE_VARIABLE)
    if not folder:
        return compile(source, path, "exec", dont_inherit=True)
    digest = hashlib.sha256(importlib.util.MAGIC_NUMBER + source).hexdigest()
    kept = os.path.join(folder, digest + ".code")
    try:
        with open(kept, "rb") as handle:
            return renamed(marshal.load(handle), path)
    except (OSError, EOFError, ValueError, TypeError):
        pass
    code = compile(source, path, "exec", dont_inherit=True)
    # Written beside its name and moved into place, so a process reading it at the same time sees all of it or none.
    partial = f"{kept}.{os.getpid()}.partial"
    try:
        os.makedirs(folder, exist_ok=True)
        with open(partial, "wb") as handle:
            marshal.dump(code, handle)
        os.replace(partial, kept)
    except OSError:
        try:
            os.unlink(partial)
        except OSError:
            pass
    return code


# Where the standard library and the installed packages live: their modules keep Python's own bytecode.
_PYTHON_OWN = tuple(sorted({os.path.realpath(path) + os.sep for name in ("stdlib", "platstdlib", "purelib", "platlib")
                            if (path := sysconfig.get_paths().get(name))}))


class KeptSourceLoader(importlib.machinery.SourceFileLoader):
    """A source module's loader whose code comes from the kept code, as `compiled` keeps it."""

    def get_code(self, fullname: str) -> types.CodeType:
        path = self.get_filename(fullname)
        return compiled(path, self.get_data(path))


class KeptCodeFinder(importlib.abc.MetaPathFinder):
    """Finds what Python's own path finder finds, and serves a repository's source modules from the kept code."""

    def find_spec(self, fullname, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or type(spec.loader) is not importlib.machinery.SourceFileLoader or not spec.origin:
            return spec
        if os.path.realpath(spec.origin).startswith(_PYTHON_OWN):
            return spec
        # The same spec Python made, with only its loader's way of getting the code changed.
        spec.loader = KeptSourceLoader(spec.loader.name, spec.loader.path)
        return spec


def keep_imports() -> None:
    """Serve the modules imported from now on from the kept code, once, when there is a folder to keep it in."""
    if os.environ.get(CACHE_VARIABLE) and not any(isinstance(finder, KeptCodeFinder) for finder in sys.meta_path):
        index = next((at for at, finder in enumerate(sys.meta_path) if finder is importlib.machinery.PathFinder),
                     len(sys.meta_path))
        sys.meta_path.insert(index, KeptCodeFinder())


def load(name: str, path: str) -> types.ModuleType:
    """Import the module at `path` as `name`, as `import name` would with its folder on the path, from the kept code."""
    keep_imports()
    path = os.path.abspath(path)
    with open(path, "rb") as handle:
        source = handle.read()
    module = importlib.util.module_from_spec(importlib.util.spec_from_file_location(name, path))
    sys.modules[name] = module
    try:
        exec(compiled(path, source), module.__dict__)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: python -B tests/cached_main.py <script> [args...]")
    given = sys.argv[1]
    path = os.path.abspath(given)
    with open(path, "rb") as handle:
        source = handle.read()
    code = compiled(path, source)
    keep_imports()
    # What a plain start sets: argv as given, the script's real folder first on the path, and the script's own module
    # registered as __main__, the one whose globals it runs in.
    sys.argv[:] = sys.argv[1:]
    sys.path[0] = os.path.dirname(os.path.realpath(path))
    module = types.ModuleType("__main__")
    module.__file__ = path
    module.__cached__ = None
    module.__package__ = None
    module.__spec__ = None
    module.__loader__ = importlib.machinery.SourceFileLoader("__main__", path)
    module.__builtins__ = __builtins__
    sys.modules["__main__"] = module
    try:
        exec(code, module.__dict__)
    except SystemExit:
        raise
    except BaseException as error:  # noqa: BLE001 - reported as the interpreter reports an uncaught one
        if isinstance(error, KeyboardInterrupt):
            raise
        traceback.print_exception(type(error), error, error.__traceback__.tb_next)
        sys.exit(1)


if __name__ == "__main__":
    main()
