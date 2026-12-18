"""Run a script as `python -B <script> args` does, from a code object compiled once and kept.

`python -B tests/cached_main.py <script> args` runs `<script>` with the same `sys.argv`, `__file__`, `__name__`,
`sys.path[0]` and `sys.modules['__main__']` a plain start gives it, and the same exit code and traceback. Compiling a
large tool from source on every start costs a fixture most of the start, so the compiled code is kept in
`$AGENT_SKILLS_CODE_CACHE`, by the sha256 of the script's path and source, and a changed source is compiled afresh.
Without that variable it compiles as a plain start would and keeps nothing. The cache folder belongs to the test
process that set it (`tests/__init__.py`), never to a checkout or a generation.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import marshal
import os
import sys
import traceback
import types

CACHE_VARIABLE = "AGENT_SKILLS_CODE_CACHE"


def compiled(path: str, source: bytes):
    """The script's code: from the cache when an identical source at the same path was compiled before."""
    folder = os.environ.get(CACHE_VARIABLE)
    if not folder:
        return compile(source, path, "exec", dont_inherit=True)
    digest = hashlib.sha256(importlib.util.MAGIC_NUMBER + path.encode() + b"\0" + source).hexdigest()
    kept = os.path.join(folder, digest + ".code")
    try:
        with open(kept, "rb") as handle:
            return marshal.load(handle)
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


def load(name: str, path: str) -> types.ModuleType:
    """Import the module at `path` as `name`, as `import name` would with its folder on the path, from the kept code."""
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
