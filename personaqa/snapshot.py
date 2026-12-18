"""Resolve the same frozen inputs and checkers from a checkout or a wheel."""

from pathlib import Path
from types import ModuleType

_package = Path(__file__).resolve().parent
_root = _package / "_snapshot"
if not _root.is_dir():
    _root = _package.parent

BASE = _root / "baseline"
CONTRACT_PATH = _root / "contracts" / "w17.json"


def _checker(name):
    # The original scripts resolve their inputs from __file__. Keep that layout
    # private and never search sys.path for a possibly unrelated "tools" package.
    path = _root / "tools" / f"{name}.py"
    module = ModuleType(f"{__name__}.{name}")
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    return module


verify = _checker("preflight").verify
_comparison = _checker("verify_runs")
GOLD = _comparison.GOLD
canonical = _comparison.canonical
index = _comparison.index
compare = _comparison.compare
