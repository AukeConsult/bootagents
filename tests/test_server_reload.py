"""bootagents-server --reload: what it watches and when it decides to restart (the processes themselves are covered by test_server.py)."""
import os
import pytest
from bootagents import server


def tree(tmp_path):
    for folder, name in [("bootagents", "a.py"), ("functions", "b.py"), ("handlers", "c.py"), ("skills", "role.md"), ("skills", "notes.txt"),
                         ("client", "webui/page.js"), ("bootagents", "__pycache__/x.py")]:
        p = tmp_path / folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    return tmp_path


def test_it_watches_python_and_skill_files_of_the_source_and_nothing_else(tmp_path):
    seen = server.snapshot(tree(tmp_path))
    assert sorted(seen) == ["bootagents/a.py", "functions/b.py", "handlers/c.py", "skills/role.md"]      # not the page (read from disk anyway), not caches


def test_a_change_an_addition_and_a_removal_are_each_found(tmp_path):
    root = tree(tmp_path)
    before = server.snapshot(root)
    (root / "functions" / "b.py").write_text("changed", encoding="utf-8")
    os.utime(root / "functions" / "b.py", ns=(1, 1))
    (root / "handlers" / "new.py").write_text("x", encoding="utf-8")
    (root / "skills" / "role.md").unlink()
    assert server.changed(before, server.snapshot(root)) == ["functions/b.py", "handlers/new.py", "skills/role.md"]
    assert server.changed(before, before) == []


class Alive:
    def poll(self): return None


class Dead:
    def poll(self): return 1


def test_it_waits_for_a_change_and_for_the_files_to_hold_still(tmp_path):
    root = tree(tmp_path)
    seen = server.snapshot(root)
    edits = iter([None, None, "first", "second", None])                 # each wait of the clock may save a file; the burst ends after "second"

    def clock(_seconds):
        step = next(edits)
        if step:
            (root / "functions" / "b.py").write_text(step, encoding="utf-8")
            os.utime(root / "functions" / "b.py", ns=(hash(step) % 10**9 + 10**9,) * 2)

    names, now = server.Server.wait_for_change(root, seen, [Alive()], sleep=clock)
    assert names == ["functions/b.py"] and now == server.snapshot(root)         # one restart for the whole burst, on the last state


def test_a_dead_process_is_reported_once_and_the_wait_goes_on(tmp_path, capsys):
    root = tree(tmp_path)
    seen = server.snapshot(root)
    ticks = iter(range(5))

    def clock(_seconds):
        if next(ticks) == 3:
            (root / "bootagents" / "a.py").write_text("fixed", encoding="utf-8")
            os.utime(root / "bootagents" / "a.py", ns=(5, 5))

    names, _ = server.Server.wait_for_change(root, seen, [Alive(), Dead()], sleep=clock)
    assert names == ["bootagents/a.py"] and capsys.readouterr().err.count("stopped unexpectedly") == 1


def test_the_flag_is_read_and_is_off_by_default():
    assert server.Server.from_argv(["--reload"]).reload is True and server.Server.from_argv([]).reload is False
    with pytest.raises(SystemExit):
        server.Server.from_argv(["--nonsense"])


def test_the_real_source_folder_is_found():
    root = server.source_root()
    assert all((root / folder).is_dir() for folder in server.WATCHED) and len(server.snapshot(root)) > 20
