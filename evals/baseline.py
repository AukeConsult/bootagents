"""Approved results, and how a run compares with them.

`python -m evals --approve [<run folder>]` writes what a live run measured into baselines/<role>.json (commit those files).
Every later live run is compared with them case by case. A case is updated only when it was in the approved run, so approving
a part of the cases leaves the others as they were."""
import hashlib
import json
import time
from pathlib import Path

BASELINES = Path(__file__).parent / "baselines"


def case_hash(case) -> str:
    """Changes when what a case asks or checks changes: results across that are not comparable."""
    parts = (case.input, case.checks, case.expect, case.answers, case.setup_sql)
    if case.secrets is not None:                                  # added only when set, so older baselines still match
        parts += (case.secrets,)
    text = repr(parts)
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def summarize(rows: list) -> dict:
    """{(role, case): what the runs of that case measured}."""
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["role"], r["case"]), []).append(r)
    mean = lambda values: round(sum(values) / len(values), 2)
    return {key: {"runs": len(g), "passed": sum(r["passed"] for r in g),
                  "tokens": mean([r["tokens"].get("total", 0) for r in g]),
                  "model_seconds": mean([r["model_seconds"] for r in g]),
                  "model": g[0]["model"], "judge_model": g[0]["judge_model"], "role_hash": g[0]["role_hash"],
                  "case_hash": g[0]["case_hash"], "commit": g[0]["commit"]}
            for key, g in groups.items()}


def load(role: str, folder: Path = BASELINES) -> dict:
    path = folder / f"{role}.json"
    return json.loads(path.read_text(encoding="utf-8"))["cases"] if path.is_file() else {}


def approve(results: Path, folder: Path = BASELINES) -> list:
    """Make the results of a run (its results.jsonl) the baseline of the cases in it; returns their (role, case)."""
    rows = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError(f"{results} holds no runs")
    if any(r["mode"] != "live" for r in rows):
        raise ValueError("only a live run can be a baseline: an offline run says nothing about the model")
    if any("case_hash" not in r for r in rows):
        raise ValueError(f"{results} is from an older version of the rig; run the cases again")
    summary = summarize(rows)
    folder.mkdir(exist_ok=True)
    for role in sorted({role for role, _ in summary}):
        cases = load(role, folder)
        cases.update({case: {**entry, "approved": time.strftime("%Y-%m-%d")}
                      for (r, case), entry in summary.items() if r == role})
        (folder / f"{role}.json").write_text(json.dumps({"role": role, "cases": cases}, indent=2) + "\n", encoding="utf-8")
    return sorted(summary)


def compare(rows: list, folder: Path = BASELINES) -> list:
    """For each case of a run that has a baseline: {"role", "case", "verdict", "now", "then", "notes"}. The verdict is
    worse, better or same by pass rate, or "changed case" when the case itself is no longer the one approved."""
    out = []
    for (role, case), now in summarize(rows).items():
        then = load(role, folder).get(case)
        if then is None:
            continue
        notes = [f"{what} {then[key]} -> {now[key]}" for key, what in
                 (("model", "model"), ("judge_model", "judge"), ("role_hash", "role changed:")) if then.get(key) != now[key]]
        if then["case_hash"] != now["case_hash"]:
            verdict = "changed case"
        else:
            difference = now["passed"] / now["runs"] - then["passed"] / then["runs"]
            verdict = "worse" if difference < 0 else "better" if difference > 0 else "same"
        out.append({"role": role, "case": case, "verdict": verdict, "now": now, "then": then, "notes": notes})
    return out


def _change(now: float, then: float) -> str:
    return f"{now:,.0f}" if not then else f"{now:,.0f} ({(now - then) / then:+.0%})"


def markdown(compared: list) -> list:
    """The report's section; empty without a baseline for any case of the run."""
    if not compared:
        return []
    lines = ["## Compared with the baseline", "",
             "| | result | passed then | passed now | tokens now | model seconds then / now | notes |",
             "|---|---|---|---|---|---|---|"]
    for c in compared:
        now, then = c["now"], c["then"]
        lines.append(f"| {c['role']} / {c['case']} | {c['verdict']} | {then['passed']}/{then['runs']} | {now['passed']}/{now['runs']} "
                     f"| {_change(now['tokens'], then['tokens'])} | {then['model_seconds']:.1f} / {now['model_seconds']:.1f} "
                     f"| {'; '.join(c['notes'])} |")
    return lines + ["", "With few repeats one run more or less is noise.", ""]
