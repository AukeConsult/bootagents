"""What an evaluation leaves behind: results.jsonl (one line per run, everything) and report.md (for a person)."""
import hashlib
import json
import subprocess
from pathlib import Path

import skills
from evals import baseline, checks
from functions.env import ROOT


def role_hash(role: str) -> str:
    """Changes when the role's definition or instructions change, so a changed score can be traced to it."""
    return hashlib.sha1(repr(skills.get(role)).encode()).hexdigest()[:8]


def git_commit() -> str:
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    try:
        head = git("rev-parse", "--short", "HEAD")
        return head + (" + uncommitted changes" if head and git("status", "--porcelain") else "") or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def row(role: str, case, number: int, run, outcomes: list, box: Path) -> dict:
    """One run, as written to results.jsonl."""
    return dict(role=role, case=case.id, run=number, passed=all(o["passed"] for o in outcomes), state=run.state,
                expect=case.expect, input=case.input, output=run.output, checks=outcomes, questions=run.questions,
                seconds=round(run.seconds, 2), model_seconds=round(run.model_seconds, 2), tokens=run.tokens, logs=run.logs, role_hash=role_hash(role),
                folder=str(box), case_hash=baseline.case_hash(case),
                calls=[{"role": e["role"], "tool": e["name"], "input": e["input"], "error": e["error"]}
                       for e in checks.tool_events(run)])


def table(rows: list, key) -> list:
    """A Markdown table of pass rate, tokens and time, one line per value of key(row)."""
    groups: dict = {}
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    lines = ["| | passed | rate | avg tokens | avg model calls | avg model seconds | avg total seconds |",
             "|---|---|---|---|---|---|---|"]
    for name, group in groups.items():
        n, ok = len(group), sum(r["passed"] for r in group)
        mean = lambda values: sum(values) / n
        model = mean([r['model_seconds'] for r in group])
        lines.append(f"| {name} | {ok}/{n} | {ok / n:.0%} | {mean([r['tokens'].get('total', 0) for r in group]):,.0f} "
                     f"| {mean([r['tokens'].get('calls', 0) for r in group]):.1f} | {f'{model:.1f}' if model else '-'} "
                     f"| {mean([r['seconds'] for r in group]):.1f} |")
    return lines


def markdown(rows: list, meta: dict) -> str:
    out = [f"# Eval {meta['started']}", "", f"- mode: {meta['mode']}", f"- model: {meta['model']}",
           f"- commit: {meta['commit']}", f"- repeats of model roles: {meta['repeats']}",
           f"- passed: {sum(r['passed'] for r in rows)} of {len(rows)} runs",
           f"- judge: {meta['judge_model']}, {meta.get('judge_calls', 0)} calls, {meta.get('judge_tokens', 0):,} tokens", ""]
    if meta["mode"] == "offline":
        out += ["> Offline: the model is a scripted stand-in. The scores say nothing about how the AI performs; only roles "
                "without a model (plain) and the rig itself are tested.", ""]
    out += ["## By role", "", *table(rows, lambda r: f"{r['role']} ({r['role_hash']})"), "",
            "## By case", "", *table(rows, lambda r: f"{r['role']} / {r['case']}"), ""]
    if meta["mode"] == "live":
        out += baseline.markdown(baseline.compare([{**r, **meta} for r in rows]))
    failed = [r for r in rows if not r["passed"]]
    if failed:
        out += ["## Failed runs", ""]
        for r in failed:
            out += [f"### {r['role']} / {r['case']} #{r['run']}", ""]
            out += [f"- {o['type']}: {o['detail']}" for o in r["checks"] if not o["passed"]]
            out += [f"- called {c['role']}: {c['tool']} {json.dumps(c['input'], ensure_ascii=False)[:200]}"
                    f"{' (error)' if c['error'] else ''}" for c in r["calls"]]
            shown = r["output"] if len(r["output"]) <= 600 else r["output"][:600] + " [cut]"
            out += [f"- folder: `{r['folder']}`", "", "~~~~text", shown, "~~~~", ""]
    return "\n".join(out) + "\n"


def write(folder: Path, rows: list, meta: dict) -> Path:
    """(Re)write both files, after every run, so a stopped evaluation keeps what it measured."""
    (folder / "results.jsonl").write_text("".join(json.dumps({**r, **meta}, ensure_ascii=False) + "\n" for r in rows),
                                          encoding="utf-8")
    report = folder / "report.md"
    report.write_text(markdown(rows, meta), encoding="utf-8")
    return report
