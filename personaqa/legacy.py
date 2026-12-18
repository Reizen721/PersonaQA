"""Read the pinned, flat Python snapshot without installing its global imports."""

import builtins
from functools import cache
from types import ModuleType

from .snapshot import BASE, verify


@cache
def _check_snapshot():
    try:
        verify()
    except SystemExit as exc:
        raise ValueError("frozen W17 snapshot mismatch") from exc

_MODULES = frozenset({"fixture", "challenge", "holdout", "lab", "runner", "judge", "regression"})


def _resolve(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name in _MODULES:
        return legacy(name)
    return builtins.__import__(name, globals, locals, fromlist, level)


@cache
def legacy(name: str) -> ModuleType:
    """Only trusted repository files. No sys.path, sys.modules or bytecode writes.

    The snapshot imports its siblings by bare name. Give each module a private
    import resolver so e.g. 'judge' cannot shadow the product's judge.
    """
    if name not in _MODULES:
        raise ValueError("unknown snapshot module")
    _check_snapshot()
    path = BASE / (name + ".py")
    module = ModuleType("_w17." + name)
    module.__file__ = str(path)
    module.__dict__["__builtins__"] = {**vars(builtins), "__import__": _resolve}
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    return module
