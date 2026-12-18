"""Rerun the archived W17 HTTP regression in a disposable, offline copy."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .snapshot import BASE, compare, verify


def run() -> dict:
    """Validate the frozen snapshot and return counts only, without traces or paths."""
    try:
        files = verify()
        with TemporaryDirectory(prefix="w17-http-") as directory:
            work = Path(directory)
            for name in files:
                target = work / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(BASE / name, target)

            # Keep sibling imports in the temporary directory. Ignore Python
            # environment variables, user site packages, and .pth startup code.
            result = subprocess.run(
                [sys.executable, "-E", "-S", "-B", "-X", "utf8", "regression.py",
                 "--repeat", "3", "--out", "http"],
                cwd=work, timeout=150, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if result.returncode:
                raise ValueError(f"HTTP regression exited with code {result.returncode}")
            try:
                report = compare(work / "http" / "v3.jsonl", "http")
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError("invalid HTTP regression records") from exc
        verify()
    except SystemExit as exc:
        raise ValueError("frozen snapshot verification failed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("HTTP regression timed out after 150 seconds") from exc
    except OSError as exc:
        raise ValueError(f"HTTP baseline I/O failure ({type(exc).__name__})") from exc

    if report["n_differences"] or report["counts"] != {"FAIL": 51, "PASS": 30, "UNKNOWN": 3}:
        raise ValueError("HTTP regression disagrees with the frozen W17 records")
    return dict(status="BASELINE_OK", engine="http", browser="NOT_RUN", model="NOT_RUN",
                snapshot=len(files), **report)
