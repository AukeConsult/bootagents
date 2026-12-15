"""The `bootagents` launcher (what the PyInstaller exe runs) and the frozen project root."""
import subprocess, sys
import pytest
from bootagents import __main__ as launcher


@pytest.fixture
def ran(monkeypatch):
    """Records the module run and the sys.argv it saw instead of running it."""
    calls = []
    def fake(module, run_name=None, alter_sys=False): calls.append((module, run_name, alter_sys, list(sys.argv)))
    monkeypatch.setattr(launcher.runpy, "run_module", fake)
    monkeypatch.setattr(sys, "argv", ["bootagents"])
    return calls


def test_command_runs_the_runnable_module_as_main(ran):
    assert launcher.main(["demo", "do it", "now"]) == 0
    assert ran == [("bootagents.demo", "__main__", True, ["bootagents.demo", "do it", "now"])]


def test_dash_m_runs_any_module_like_python(ran):
    """This is how Runnable.popen starts a child when sys.executable is the exe."""
    assert launcher.main(["-m", "bootagents.worker", "researcher", "9401", "--depth", "1"]) == 0
    assert ran == [("bootagents.worker", "__main__", True, ["bootagents.worker", "researcher", "9401", "--depth", "1"])]


@pytest.mark.parametrize("argv, code", [([], 2), (["nothing"], 2), (["-m"], 2), (["--help"], 0)])
def test_unknown_or_missing_command_prints_usage(ran, capsys, argv, code):
    assert launcher.main(argv) == code
    assert "usage: bootagents" in capsys.readouterr().err
    assert ran == []


def test_every_command_is_a_runnable_module():
    import importlib
    for name, module in launcher.COMMANDS.items():
        assert hasattr(importlib.import_module(module), "main"), name


def test_a_child_started_through_the_launcher_sees_the_same_main_module(tmp_path):
    """Runnable.popen finds the module to start from __main__.__spec__; runpy must set it, as `python -m` does."""
    code = ("import sys; from functions.core.runnable import Runnable\n"
            "class R(Runnable):\n"
            "    def run(self): print(sys.argv[1:], sys.modules['__main__'].__spec__.name)\n"
            "R.__module__ = '__main__'\n")
    (tmp_path / "fake_mod.py").write_text(code + "\nif __name__ == '__main__': R.main()\n")
    out = subprocess.run([sys.executable, "-m", "bootagents", "-m", "fake_mod", "a", "b"], cwd=tmp_path,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "['a', 'b'] fake_mod"


def test_project_root_is_the_exe_folder_when_frozen(tmp_path):
    code = ("import sys; sys.frozen = True; sys.executable = sys.argv[1]\n"
            "from functions import env; print(env.ROOT)")
    exe = tmp_path / "bootagents.exe"
    out = subprocess.run([sys.executable, "-c", code, str(exe)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str(tmp_path.resolve())
