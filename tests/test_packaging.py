"""The Linux packaging files (packaging/linux): they cannot be run here (that needs Docker), so these check the things that
would silently go wrong: secrets in the build context, a build that does not match the spec, a smoke test that tests nothing."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINUX = ROOT / "packaging" / "linux"


def lines(name):
    return [l.strip() for l in (ROOT / name).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def test_the_docker_build_context_never_holds_secrets_or_runtime_data():
    ignored = lines(".dockerignore")
    for name in (".env", "secrets.env", "apikeys.txt", "works", ".git"):
        assert name in ignored, name


def test_the_secrets_are_also_git_ignored_and_so_is_the_linux_output():
    ignored = lines(".gitignore")
    assert "/secrets.env" in ignored and "/apikeys.txt" in ignored and "/dist-linux/" in ignored


def test_the_dockerfile_builds_the_spec_and_packs_exactly_the_builds_the_spec_makes():
    spec = (ROOT / "bootagents.spec").read_text(encoding="utf-8")
    builds = re.findall(r'^build\("([\w-]+)"', spec, re.M)
    assert builds == ["bootagents", "bootagents-web", "bootagents-sql"]
    docker = (LINUX / "Dockerfile").read_text(encoding="utf-8")
    assert "pyinstaller bootagents.spec" in docker
    assert re.search(r"tar -czf .* " + " ".join(builds), docker)             # the archive holds all three, side by side
    copied = re.findall(r"^COPY (?!--from)(.+) \./?\s*$", docker, re.M)       # what the build stage copies in from the project
    assert not any(".env" in c or "secrets" in c or "apikeys" in c or "works" in c for c in copied)


def test_the_package_is_smoke_tested_before_it_is_handed_out():
    docker = (LINUX / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM debian:bookworm-slim AS smoke" in docker                      # a machine with no Python
    assert "COPY --from=smoke" in docker                                       # the output stage waits for the smoke test
    smoke = (LINUX / "smoke.sh").read_text(encoding="utf-8")
    for what in ("bootagents server", "/api/skills", "send lead", "bootagents-web", "bootagents-sql", "set -eu"):
        assert what in smoke, what


def test_the_build_scripts_export_to_dist_linux():
    for script in ("build.ps1", "build.sh"):
        text = (LINUX / script).read_text(encoding="utf-8")
        assert "--target out" in text and "dist-linux" in text and "Dockerfile" in text, script


def test_the_shell_scripts_have_unix_line_endings():
    for script in ("build.sh", "smoke.sh"):
        assert b"\r" not in (LINUX / script).read_bytes(), script
