"""python -m evals [role ...]   (from the project root; see README.md here)

Exit code: 0 every run passed, 1 some failed, 2 nothing was run (a broken case file, no API key, ...)."""
import argparse
import asyncio
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", module="fastapi")          # a library's deprecation notices, not about this run

from functions import env as values_file    # importing functions reads .env, before the program's settings are read below
from functions.env import works_dir
import skills
from evals import baseline, judge, loader, report, runner


def parse(argv):
    p = argparse.ArgumentParser(prog="python -m evals", description="Run agent roles against their case files.")
    p.add_argument("roles", nargs="*", help="the roles to evaluate (default: every case file)")
    p.add_argument("--case", action="append", default=[], help="only the case with this id (may be repeated)")
    p.add_argument("--repeats", type=int, default=1, help="run each case of a model role this many times")
    p.add_argument("--offline", action="store_true", help="no model: the scripted stand-in (tries the rig and the case files)")
    p.add_argument("--list", action="store_true", help="check the case files and list them; run nothing")
    p.add_argument("--cases", type=Path, default=loader.CASES, help="the folder of case files")
    p.add_argument("--secrets", type=Path, help="a .env of values for the agents (default: none; of the project's .env only the model settings are used)")
    p.add_argument("--judge-model", default="", help=f"the model of the judge checks (default {judge.MODEL})")
    p.add_argument("--check-judge", action="store_true", help="grade the known good and bad answers of the cases; run no agent")
    p.add_argument("--approve", nargs="?", const="latest", metavar="RUN_FOLDER",
                   help="make a live run (default: the newest) the baseline later runs are compared with")
    return p.parse_args(argv)


async def evaluate(suites, args, folder: Path, meta: dict, grader) -> list:
    rows = []
    for suite in suites:
        repeats = 1 if skills.get(suite.role).kind == "plain" else args.repeats     # no model: every run is the same
        for case in suite.cases:
            for number in range(1, repeats + 1):
                box = folder / "runs" / suite.role / f"{case.id}-{number}"
                run = await runner.run_case(suite.role, case, box, args.offline, args.secrets)
                run.judge = grader
                rows.append(report.row(suite.role, case, number, run, runner.judge_run(case, run), box))
                if grader:
                    meta.update(judge_calls=grader.calls, judge_tokens=grader.tokens)
                report.write(folder, rows, meta)
                print(f"{'PASS' if rows[-1]['passed'] else 'FAIL'}  {suite.role} / {case.id} #{number}  "
                      f"{run.seconds:.1f}s  {run.tokens.get('total', 0):,.0f} tokens", flush=True)
                for outcome in rows[-1]["checks"]:
                    if not outcome["passed"]:
                        print(f"        {outcome['type']}: {outcome['detail']}"[:200], flush=True)
    return rows


def approve(which: str) -> int:
    if which == "latest":
        runs = sorted(p.parent for p in (works_dir() / "evals").glob("*/results.jsonl"))
        if not runs:
            print("there is no run to approve", file=sys.stderr)
            return 2
        which = runs[-1]
    try:
        approved = baseline.approve(Path(which) / "results.jsonl")
    except (OSError, ValueError, KeyError) as e:
        print(f"not approved: {e}", file=sys.stderr)
        return 2
    for role, case in approved:
        print(f"approved  {role} / {case}")
    print(f"\nBaseline from {which} written to {baseline.BASELINES}")
    return 0


def main(argv=None) -> int:
    args = parse(argv)
    if args.approve:
        return approve(args.approve)
    try:
        suites = loader.load(args.cases, args.roles)
        if args.case:
            suites = [loader.Suite(s.role, tuple(c for c in s.cases if c.id in args.case)) for s in suites]
            suites = [s for s in suites if s.cases]
            if not suites:
                raise loader.CaseError(f"no case with id {', '.join(args.case)}")
    except loader.CaseError as e:
        print(e, file=sys.stderr)
        return 2
    if args.list:
        for s in suites:
            print(f"{s.role} ({skills.get(s.role).kind}): {', '.join(c.id for c in s.cases)}")
        return 0
    if args.repeats < 1:
        print("--repeats must be at least 1", file=sys.stderr)
        return 2
    if args.check_judge and args.offline:
        print("--check-judge needs the model", file=sys.stderr)
        return 2
    if not args.offline and not values_file.value("llm_key"):
        print("No LLM_KEY in .env. Set it, or use --offline to try the rig without a model.",
              file=sys.stderr)
        return 2

    grader = None if args.offline else judge.Judge(args.judge_model)
    if args.check_judge:
        try:
            agreed, total = judge.self_check(suites, grader)
        except Exception as e:
            print(f"the judge could not be checked: {type(e).__name__}: {e}", file=sys.stderr)
            return 2
        print(f"\n{grader.model} agreed on {agreed} of {total} known answers ({grader.calls} calls, {grader.tokens:,} tokens)")
        return 0 if agreed == total else 1

    started = time.strftime("%Y-%m-%d %H:%M:%S")
    folder = works_dir() / "evals" / time.strftime("%Y%m%d-%H%M%S")
    while folder.exists():
        folder = folder.with_name(folder.name + "x")
    folder.mkdir(parents=True)
    meta = dict(started=started, mode="offline" if args.offline else "live", commit=report.git_commit(), repeats=args.repeats,
                model="offline stand-in" if args.offline else values_file.value("llm_model") or "claude-sonnet-5-5",
                judge_model=grader.model if grader else "none")
    try:
        rows = asyncio.run(evaluate(suites, args, folder, meta, grader))
    except KeyboardInterrupt:
        print(f"\nstopped; what was measured is in {folder}", file=sys.stderr)
        return 1
    passed = sum(r["passed"] for r in rows)
    if not args.offline:
        for c in baseline.compare([{**r, **meta} for r in rows]):
            if c["verdict"] == "worse":
                print(f"WORSE than the baseline: {c['role']} / {c['case']}")
            elif c["verdict"] == "changed case":
                print(f"not comparable with the baseline, the case changed: {c['role']} / {c['case']}")
    print(f"\n{passed} of {len(rows)} runs passed. Report: {folder / 'report.md'}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
