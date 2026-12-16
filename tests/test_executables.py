"""The web and sql agents run in their own executables (bootagents-web, bootagents-sql), found next to the main build.

Frozen behaviour is simulated (sys.frozen and sys.executable are patched, nothing is started), and one test checks in a real
process that the main build's code never imports the web or sql agent classes, which is what lets the spec leave them out."""
import os, subprocess, sys
from pathlib import Path
import pytest
import skills
from bootagents import __main__ as launcher
from bootagents.sql_worker import SQLWorker
from bootagents.web_worker import WebWorker
from bootagents.worker import Worker
from functions import env
from functions.core.runnable import Runnable


@pytest.fixture
def dist(tmp_path, monkeypatch):
    """A dist folder with the three builds (empty files) and this process pretending to be the main one."""
    tmp_path = tmp_path.resolve()
    for name in ("bootagents", "bootagents-web", "bootagents-sql"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bootagents" / "bootagents.exe"))
    monkeypatch.setattr(env, "ROOT", tmp_path / "bootagents")
    monkeypatch.delenv(env.HOME_VAR, raising=False)
    return tmp_path


def test_from_source_every_runnable_starts_with_python(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert WebWorker.launcher() == (sys.executable, None) and Worker.launcher() == (sys.executable, None)


def test_a_frozen_main_build_starts_web_and_sql_roles_from_their_own_exes(dist):
    exe, environment = WebWorker.launcher()
    assert Path(exe) == dist / "bootagents-web" / "bootagents-web.exe"
    assert environment[env.HOME_VAR] == str(dist / "bootagents")           # it reads .env, secrets.env and works/ from the main folder
    assert Path(SQLWorker.launcher()[0]) == dist / "bootagents-sql" / "bootagents-sql.exe"
    assert Worker.launcher() == (sys.executable, None)                      # everything else is the main exe itself


def test_popen_runs_the_module_with_the_other_exe(dist, monkeypatch):
    started = {}
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: started.update(cmd=cmd, **kw) or object())
    WebWorker.popen("web_reader", 9401, "--depth", 1)
    assert started["cmd"][1:] == ["-m", "bootagents.web_worker", "web_reader", "9401", "--depth", "1"]
    assert Path(started["cmd"][0]) == dist / "bootagents-web" / "bootagents-web.exe"
    assert started["env"][env.HOME_VAR] == str(dist / "bootagents")


def test_credentials_still_go_by_stdin_only_when_another_exe_is_started(dist, monkeypatch):
    seen = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: seen.append((cmd, kw)) or object())
    monkeypatch.setattr("functions.vault.hand_over", lambda proc, creds: seen.append(("handed", dict(creds))))
    WebWorker.popen("web_researcher", 9402, credentials={"brave_api_key": "CANARY-123"})
    (cmd, kw), handed = seen
    assert "CANARY-123" not in " ".join(map(str, cmd)) and "CANARY-123" not in str(list(kw["env"].values()))
    assert handed == ("handed", {"brave_api_key": "CANARY-123"}) and cmd[-1] == "--secrets-stdin"


def test_a_missing_exe_is_named_in_the_error(dist):
    (dist / "bootagents-web" / "bootagents-web.exe").unlink()
    with pytest.raises(RuntimeError, match=r"bootagents-web\.exe was not found at .*bootagents-web.*pyinstaller bootagents.spec"):
        WebWorker.launcher()


def test_the_separate_exe_starts_its_own_runnable_with_itself(dist, monkeypatch):
    web = str(dist / "bootagents-web" / "bootagents-web.exe")
    monkeypatch.setattr(sys, "executable", web)
    assert WebWorker.launcher() == (web, None)


def test_a_separate_exe_takes_the_main_folder_as_its_root(tmp_path):
    code = ("import sys; sys.frozen = True; sys.executable = sys.argv[1]\n"
            "from functions import env; print(env.ROOT)")
    web, home = tmp_path / "bootagents-web" / "bootagents-web.exe", tmp_path / "bootagents"
    for extra, expected in (({}, web.parent), ({env.HOME_VAR: str(home)}, home)):
        out = subprocess.run([sys.executable, "-c", code, str(web)], capture_output=True, text=True, timeout=60,
                             env={**os.environ, **extra})
        assert out.returncode == 0, out.stderr
        assert Path(out.stdout.strip()).resolve() == expected.resolve()


def test_a_worker_refuses_the_kinds_that_run_in_another_exe():
    with pytest.raises(SystemExit, match="runs plain/llm/loop/repeat/api/files roles, not a web role.*bootagents.web_worker:WebWorker"):
        Worker.from_argv(["web_reader", "9400"])
    with pytest.raises(SystemExit, match="not a sql role.*bootagents.sql_worker:SQLWorker"):
        Worker.from_argv(["sql", "9400"])
    with pytest.raises(SystemExit, match="runs web roles, not a plain role"):
        WebWorker.from_argv(["word_counter", "9400"])
    with pytest.raises(SystemExit, match="runs sql roles, not a web role"):
        SQLWorker.from_argv(["web_reader", "9400"])


def test_web_and_sql_skills_must_name_their_own_runnable():
    for kind, extra in (("web", "sites: a.com\n"), ("sql", "database: x.db\n")):
        text = (f"---\nname: x\nrunnable: bootagents.worker:Worker\ninput: i\noutput: o\ndescription: d\nuse_when: u\n"
                f"avoid_when: a\nasks_user: never\nkind: {kind}\n{extra}---\nBody\n")
        with pytest.raises(ValueError, match=f"a {kind} skill runs in its own executable: its runnable must be {skills.KIND_RUNNABLE[kind]}"):
            skills.parse(text)
    assert {s.runnable for s in skills.load().values() if s.kind == "web"} == {"bootagents.web_worker:WebWorker"}
    assert {s.runnable for s in skills.load().values() if s.kind == "sql"} == {"bootagents.sql_worker:SQLWorker"}


def test_the_two_runnables_name_their_executable_and_the_launcher_has_commands_for_them():
    assert (WebWorker.executable, SQLWorker.executable) == ("bootagents-web", "bootagents-sql")
    assert launcher.COMMANDS["web"] == "bootagents.web_worker" and launcher.COMMANDS["sql"] == "bootagents.sql_worker"
    assert Runnable.executable is None and Worker.executable is None


def test_nothing_the_main_build_runs_imports_the_web_or_sql_agent_classes():
    """So the spec can leave functions.core.web_agent and sql_agent out of the main build, and a browser out of it."""
    code = ("import importlib, sys\n"
            "for m in ('bootagents.__main__', 'bootagents.server', 'bootagents.lead', 'bootagents.monitor', 'bootagents.demo',\n"
            "          'bootagents.worker', 'bootagents.web_worker', 'bootagents.sql_worker', 'bootagents.send', 'bootagents.dummy',\n"
            "          'bootagents.context', 'functions.core.loop_agent', 'functions.core.repeat_agent'):\n"
            "    importlib.import_module(m)\n"
            "import skills; skills.load()\n"
            "from bootagents.worker import Worker\n"
            "for kind in ('plain', 'llm', 'loop', 'repeat'): Worker.agent_class(kind)\n"
            "print(sorted(m for m in ('functions.core.web_agent', 'functions.core.sql_agent', 'playwright') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


# ---------------------------------------------------------------- Linux: the same layout, executables without a suffix

@pytest.fixture
def linux_dist(tmp_path, monkeypatch):
    """The three builds as a Linux package unpacks them (no .exe) and this process pretending to be the main one."""
    tmp_path = tmp_path.resolve()
    for name in ("bootagents", "bootagents-web", "bootagents-sql"):
        (tmp_path / name).mkdir()
        (tmp_path / name / name).write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bootagents" / "bootagents"))
    monkeypatch.setattr(env, "ROOT", tmp_path / "bootagents")
    monkeypatch.delenv(env.HOME_VAR, raising=False)
    return tmp_path


def test_a_linux_build_finds_the_other_executables_without_a_suffix(linux_dist):
    exe, environment = WebWorker.launcher()
    assert Path(exe) == linux_dist / "bootagents-web" / "bootagents-web"
    assert environment[env.HOME_VAR] == str(linux_dist / "bootagents")
    assert Path(SQLWorker.launcher()[0]) == linux_dist / "bootagents-sql" / "bootagents-sql"
    assert Worker.launcher() == (sys.executable, None)


def test_a_linux_executable_that_is_one_of_the_others_starts_itself(linux_dist, monkeypatch):
    web = str(linux_dist / "bootagents-web" / "bootagents-web")
    monkeypatch.setattr(sys, "executable", web)
    assert WebWorker.launcher() == (web, None)


def test_a_missing_linux_executable_is_named_without_a_suffix(linux_dist):
    (linux_dist / "bootagents-sql" / "bootagents-sql").unlink()
    with pytest.raises(RuntimeError, match=r"bootagents-sql was not found at .*bootagents-sql.*pyinstaller bootagents.spec") as e:
        SQLWorker.launcher()
    assert ".exe" not in str(e.value)
