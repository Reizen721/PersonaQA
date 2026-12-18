"""CLI for deterministic W17 browser acceptance on the local fixture."""

import argparse
import json
import platform
import sys
from importlib.metadata import version
from pathlib import Path

from . import __version__


def doctor():
    info = dict(personaqa=__version__, python=platform.python_version(), platform=platform.platform(),
                playwright=None, browser=None, browser_version=None, available=False, model="NOT_RUN")
    try:
        info["playwright"] = version("playwright")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                info.update(browser=browser.browser_type.name, browser_version=browser.version)
                if not browser.is_connected() or not browser.version:
                    raise RuntimeError("Chromium not connected")
            finally:
                browser.close()
            info["available"] = not browser.is_connected()
    except Exception as exc:
        info.update(error=type(exc).__name__, detail=str(exc).splitlines()[0] if str(exc) else "launch failed",
                    recovery="See docs/ENVIRONMENT.md for the matching Playwright and headless shell.")
    return info


def parser():
    cli = argparse.ArgumentParser(prog="personaqa", description=__doc__, allow_abbrev=False)
    commands = cli.add_subparsers(dest="command", required=True)
    from . import draft
    from .probes import MODES
    propose = draft.register(commands)
    propose.add_argument("--provider", choices=("mock", "openai"), default="mock")
    propose.add_argument("--max-micros", type=int, help="whole draft and cross-review ceiling in micro-USD")
    ux = commands.add_parser("ux", help="paired synthetic UI interventions, no human claims")
    ux.add_argument("--out", type=Path, required=True)
    commands.add_parser("doctor", help="probe Chromium launch and shutdown").add_argument(
        "--json", action="store_true", help="machine-readable output")
    commands.add_parser("baseline", help="verify the original HTTP regression in a disposable copy")
    dryrun = commands.add_parser("dryrun", help="six local tasks with three controllers and fresh replays")
    dryrun.add_argument("--out", type=Path, required=True)
    dryrun.add_argument("--provider", choices=("mock", "openai"), default="mock")
    dryrun.add_argument("--max-micros", type=int, help="explicit whole-batch micro-USD ceiling")
    contract = commands.add_parser("contract", help="show the approved digest or compare a draft")
    contract.add_argument("--compare", type=Path)
    replay = commands.add_parser("replay", help="re-execute an existing W17 observation and action sequence")
    replay.add_argument("--batch", type=Path, required=True)
    replay.add_argument("--case", required=True)
    replay.add_argument("--attempt", type=int, choices=(1, 2, 3), required=True)
    replay.add_argument("--out", type=Path, required=True)
    replay.add_argument("--mode", choices=("reference", "explore"), default="reference")
    report = commands.add_parser("report", help="export offline HTML, JSON or JUnit from evidence")
    report.add_argument("--batch", type=Path, required=True)
    report.add_argument("--out", type=Path, required=True)
    for name in ("run", "suite"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--scenario", choices=["w17"], required=True)
        cmd.add_argument("--engine", choices=["browser"], required=True)
        cmd.add_argument("--out", type=Path, required=True, help="new or empty evidence directory")
        if name == "run":
            cmd.add_argument("--case", required=True)
            cmd.add_argument("--mode", choices=("reference", "explore"), default="reference")
            cmd.add_argument("--controller", choices=("script", "single", "multi"), default="script")
            cmd.add_argument("--provider", choices=("mock", "openai"), default="mock")
            cmd.add_argument("--probe", choices=MODES)
            cmd.add_argument("--reads", type=int, help="0..7 optional browser reads in exploration")
            cmd.add_argument("--seed", type=int, help="unsigned 32-bit probe seed")
            cmd.add_argument("--max-micros", type=int, help="explicit USD micro-unit limit for one live run")
        else:
            cmd.add_argument("--repeat", type=int, choices=(1, 2, 3), default=3)
    return cli


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.command == "doctor":
        info = doctor()
        print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else
              "\n".join(f"{k} = {v}" for k, v in info.items()))
        return 0 if info["available"] else 3

    try:
        if args.command in ("draft", "review", "ux"):
            if args.command == "ux":
                from .ux import run as run_ux
                summary = run_ux(args.out)
            elif args.command == "draft" and args.provider == "openai":
                from .draft_live import generate
                summary = generate(args.out, args.max_micros)
            else:
                from .draft import handle
                summary = handle(args)
            print(json.dumps(summary, ensure_ascii=False))
            return 0 if summary["status"] == "complete" else 3
        if args.command == "dryrun":
            from .dryrun import compare
            summary = compare(args.out, args.provider, args.max_micros)
            return 0 if summary["status"] == "complete" else 3
        if args.command == "baseline":
            from .baseline_check import run
            print(json.dumps(run(), ensure_ascii=False))
            return 0
        if args.command == "contract":
            from .contracts import CONTRACT, changes, digest, load
            info = dict(version=CONTRACT["version"], sha256=digest(CONTRACT), rules=len(CONTRACT["rules"]))
            if args.compare:
                draft = load(args.compare)
                info.update(candidate_sha256=digest(draft), changes=changes(CONTRACT, draft))
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        if args.command == "report":
            from .publish import publish
            publish(args.batch, args.out)
            print(args.out)
            return 0
        from .fixtures.w17 import CASES
        if args.command in ("run", "replay") and args.case not in CASES:
            cli.error("unknown W17 case, choose from " + ", ".join(CASES))
        if args.command == "replay":
            if args.mode == "explore":
                from .explore import replay as explore_replay
                from .explore_replay import read
                info, _, _ = read(args.batch)
                if info["case"] != args.case or args.attempt != 1:
                    raise ValueError("exploration case or attempt mismatch")
                if "probe_plan" in info:
                    from .probes.runner import replay as explore_replay
                result = explore_replay(args.batch, args.out)
                print(json.dumps(result, ensure_ascii=False))
                return {"REPRODUCED": 0, "DRIFT": 1, "ERROR": 3}[result["replay"]]
            from .replay import replay
            return replay(args.batch, args.case, args.attempt, args.out)
        if args.command == "run":
            if args.mode == "reference" and (args.controller != "script" or args.provider != "mock"
                                              or args.max_micros is not None or args.probe not in (None, "fixed")
                                              or args.reads is not None or args.seed is not None):
                raise ValueError("reference only accepts the fixed script")
            if args.mode == "explore":
                from .explore import run, LIMITS
                provider, limits = None, dict(LIMITS)
                if args.provider == "openai":
                    if args.controller == "script" or not args.max_micros or args.max_micros < 1:
                        raise ValueError("live run requires an agent and a positive --max-micros")
                    from .providers.openai import OpenAI
                    provider = OpenAI()
                    limits["max_micros"] = args.max_micros
                options = {}
                if args.probe is not None or args.reads is not None or args.seed is not None:
                    from .probes.runner import run
                    options = dict(probe=args.probe or "fixed", reads=7 if args.reads is None else args.reads,
                                   seed=17 if args.seed is None else args.seed)
                result = run(args.out, args.case, args.controller, provider=provider, limits=limits, **options)
                print(json.dumps(result, ensure_ascii=False))
                return 3 if result["status"] == "error" else {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[result["verdict"]]
        from .batch import execute
        return execute(args.out, case=getattr(args, "case", None), repeat=getattr(args, "repeat", 1))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
