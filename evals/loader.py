"""Reads the case files (cases/<role>.toml) and checks them completely before anything is started."""
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import skills
from evals import checks
from functions import vault

CASES = Path(__file__).parent / "cases"
EXPECT = ("completed", "failed", "question")          # how a case is expected to end
KEYS = {"id", "input", "expect", "checks", "answers", "setup_sql", "timeout", "judge_good", "judge_bad", "secrets"}
ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}")          # also a folder name


class CaseError(Exception):
    """A case file that cannot be run, with the file and what is wrong."""


@dataclass(frozen=True)
class Case:
    id: str
    input: str
    checks: tuple = ()
    expect: str = "completed"
    answers: tuple = ()            # replies to the agent's questions, in order
    setup_sql: tuple = ()          # statements run on the run's database before the agent starts
    timeout: float = 120.0         # seconds for the task
    judge_good: tuple = ()         # answers the judge must pass, and
    judge_bad: tuple = ()          # must fail: how the judge itself is tested (--check-judge)
    secrets: "tuple | None" = None  # (name, made-up value) pairs: the run's credentials file holds exactly these


@dataclass(frozen=True)
class Suite:
    role: str
    cases: tuple


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _case(raw: dict, where: str) -> Case:
    def wrong(what):
        raise CaseError(f"{where}: {what}")
    if unknown := set(raw) - KEYS:
        wrong(f"unknown key(s) {', '.join(sorted(unknown))}; known: {', '.join(sorted(KEYS))}")
    if not isinstance(raw.get("id"), str) or not ID.fullmatch(raw["id"]):
        wrong("id must be lower-case letters, digits, - and _")
    where = f"{where} ({raw['id']})"
    if not isinstance(raw.get("input"), str) or not raw["input"].strip():
        wrong("input must be a non-empty text")
    expect, specs = raw.get("expect", "completed"), raw.get("checks", [])
    if expect not in EXPECT:
        wrong(f"expect must be one of {', '.join(EXPECT)}")
    if not isinstance(specs, list) or (expect == "completed" and not specs):
        wrong("a case that should complete needs at least one check")
    for spec in specs:
        if why := checks.problem(spec):
            wrong(why)
    for key in ("answers", "setup_sql", "judge_good", "judge_bad"):
        if not _strings(raw.get(key, [])):
            wrong(f"{key} must be a list of texts")
    if (raw.get("judge_good") or raw.get("judge_bad")) and not any(s["type"] == "judge" for s in specs):
        wrong("judge_good and judge_bad are for a case with a judge check")
    secrets = raw.get("secrets")
    if secrets is not None and not (isinstance(secrets, dict) and all(
            vault.valid_name(n) and isinstance(v, str) and v and "\n" not in v for n, v in secrets.items())):
        wrong("secrets must be a table of credential name = made-up value")
    timeout = raw.get("timeout", 120)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        wrong("timeout must be a number of seconds")
    return Case(raw["id"], raw["input"], tuple(specs), expect, tuple(raw.get("answers", [])),
                tuple(raw.get("setup_sql", [])), float(timeout),
                tuple(raw.get("judge_good", [])), tuple(raw.get("judge_bad", [])),
                None if secrets is None else tuple(sorted(secrets.items())))


def load_file(path: Path) -> Suite:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise CaseError(f"{path.name}: {e}") from None
    role, raw = data.get("role"), data.get("case")
    if set(data) - {"role", "case"}:
        raise CaseError(f"{path.name}: the file holds `role` and [[case]] blocks only")
    if role != path.stem or role not in skills.load():
        raise CaseError(f"{path.name}: role must be a role of the catalog and the file must be named <role>.toml")
    if not isinstance(raw, list) or not raw:
        raise CaseError(f"{path.name}: no [[case]] blocks")
    cases = tuple(_case(c, f"{path.name} case {i + 1}") for i, c in enumerate(raw))
    if len({c.id for c in cases}) != len(cases):
        raise CaseError(f"{path.name}: two cases have the same id")
    return Suite(role, cases)


def load(folder: Path = CASES, roles=()) -> list:
    """The suites in `folder`, all of them or those of the named roles."""
    paths = sorted(folder.glob("*.toml"))
    if roles:
        if missing := sorted(set(roles) - {p.stem for p in paths}):
            raise CaseError(f"no case file for: {', '.join(missing)} (in {folder})")
        paths = [p for p in paths if p.stem in roles]
    if not paths:
        raise CaseError(f"no case files in {folder}")
    return [load_file(p) for p in paths]
