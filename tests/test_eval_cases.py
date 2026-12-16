"""The eval cases (evals/, run by hand with the model): every built-in role has some, they load, and every judge rubric can
be tested. Nothing here starts an agent or calls a model."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))          # `evals` is not installed

import skills                                                            # noqa: E402
from evals import loader                                                 # noqa: E402


def test_every_built_in_role_has_eval_cases():
    missing = sorted(set(skills.builtin()) - {path.stem for path in loader.CASES.glob("*.toml")})
    assert not missing, f"no eval cases for: {', '.join(missing)} (add evals/cases/<role>.toml, see evals/README.md)"


def test_every_case_file_loads():
    assert loader.load()                                                  # raises CaseError, naming the file and the fault


def test_every_judge_rubric_has_answers_to_test_it():
    untested = [f"{suite.role}/{case.id}" for suite in loader.load() for case in suite.cases
                if any(c["type"] == "judge" for c in case.checks) and not (case.judge_good and case.judge_bad)]
    assert not untested, f"a judge check needs judge_good and judge_bad answers: {', '.join(untested)}"
