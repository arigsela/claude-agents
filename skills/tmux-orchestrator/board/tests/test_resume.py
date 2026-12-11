"""resume_orchestrator on a private tmux server, with a fake Claude that records its arguments and sleeps."""
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from board.ended import tmux_safe_name
from board.resume import ResumeConflict, resume_command, resume_orchestrator, root_pane_of

TITLE = """orch a $(touch pwned2) "q" 'x'"""
FAKE = """#!/bin/sh
printf '%s\\n' "$@" > "$(dirname "$0")/ran"
printf 'ARG<%s>\\n' "$@"
exec sleep 30
"""


def until(pred, timeout: float = 3.0):
    end = time.monotonic() + timeout
    while True:
        value = pred()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


@pytest.fixture
def fake(isolated_tmux):
    t = isolated_tmux
    t.run("set", "-g", "default-shell", "/bin/sh")  # never Ari's login shell inside tests
    t.run("set-environment", "-g", "SHELL", "/bin/sh")
    t.run("set", "-g", "remain-on-exit", "on")
    root = Path(t.tmpdir)
    work = root / "work dir"
    work.mkdir()
    bindir = root / "my bin $(touch pwned)"
    bindir.mkdir()
    cmd = bindir / "fake claude"
    cmd.write_text(FAKE)
    cmd.chmod(0o755)
    return SimpleNamespace(t=t, cmd=str(cmd), ran=bindir / "ran", work=work)


def pane_of(t, target: str) -> str:
    pane = t.run("display", "-p", "-t", target, "#{pane_id}").strip()
    assert pane, target  # an empty target would silently mean "the current pane"
    return pane


def at_shell(t, pane: str) -> bool:
    # macOS /bin/sh is bash in sh mode
    return t.run("display", "-p", "-t", pane, "#{pane_current_command}").strip() in ("sh", "bash")


def names(t) -> set[str]:
    return set(t.run("list-sessions", "-F", "#{session_name}").split())


def assert_resumed(fake, pane: str, sid: str, title: str) -> None:
    until(fake.ran.exists)
    assert fake.ran.read_text().splitlines() == ["--resume", sid, "-n", title]
    t = fake.t
    assert t.run("display", "-p", "-t", pane, "#{pane_dead}").strip() == "0"
    path = until(lambda: t.run("display", "-p", "-t", pane, "#{pane_current_path}").strip())
    assert os.path.realpath(path) == os.path.realpath(fake.work)
    assert not (fake.work / "pwned").exists() and not (fake.work / "pwned2").exists()


def test_resume_command_quotes_every_word():
    cmd = resume_command("/x y/claude $(z)", "id-1", "a $(b) 'c'")
    assert cmd == ("""'/x y/claude $(z)' --resume id-1 -n 'a $(b) '"'"'c'"'"''"""
                   "; exec ${SHELL:-/bin/zsh} -l")


@pytest.mark.parametrize("root", ["dead", "shell"])
def test_resume_in_place_respawns_dead_root(fake, root):
    t = fake.t
    if root == "dead":
        t.run("new-session", "-d", "-s", "orch-a", "-c", str(fake.work), "true")
        until(lambda: t.run("display", "-p", "-t", "orch-a", "#{pane_dead}").strip() == "1")
    else:
        t.run("new-session", "-d", "-s", "orch-a", "-c", str(fake.work), "/bin/sh")
        until(lambda: at_shell(t, "orch-a"))
    pane = pane_of(t, "orch-a")
    assert resume_orchestrator("sid-1", TITLE, str(fake.work), fake.cmd, pane) == "orch-a"
    assert_resumed(fake, pane, "sid-1", TITLE)
    assert pane_of(t, "orch-a") == pane
    assert names(t) == {"t", "orch-a"}


def test_resume_new_session_when_gone(fake):
    t = fake.t
    name = resume_orchestrator("sid-2", TITLE, str(fake.work), fake.cmd, None)
    assert name == tmux_safe_name(TITLE)
    assert names(t) == {"t", name}
    assert_resumed(fake, pane_of(t, f"={name}:"), "sid-2", TITLE)


def test_resume_root_pane_gone_starts_new_session(fake):
    name = resume_orchestrator("sid-2", "orch-z", str(fake.work), fake.cmd, "%999")
    assert name == "orch-z"
    assert names(fake.t) == {"t", "orch-z"}
    assert_resumed(fake, pane_of(fake.t, "=orch-z:"), "sid-2", "orch-z")


def test_resume_existing_session_by_name_uses_orchestrator_pane(fake):
    t = fake.t
    t.run("new-session", "-d", "-s", "orch-c", "-c", str(fake.work), "cat")
    agent = pane_of(t, "orch-c")
    t.run("set", "-p", "-t", agent, "@agent", "agent1")
    root = t.run("split-window", "-P", "-F", "#{pane_id}", "-t", "orch-c", "-c", str(fake.work), "/bin/sh").strip()
    t.run("set", "-p", "-t", root, "@agent", "orchestrator")
    until(lambda: at_shell(t, root))
    assert root_pane_of("orch-c") == root
    assert root_pane_of("orch-c", prefer=agent) == agent
    assert root_pane_of("orch-c", prefer="%999") == root
    assert resume_orchestrator("sid-4", "orch-c", str(fake.work), fake.cmd, None) == "orch-c"
    assert_resumed(fake, root, "sid-4", "orch-c")
    assert t.run("display", "-p", "-t", agent, "#{pane_current_command}").strip() == "cat"


def test_resume_conflict_when_root_running(fake):
    t = fake.t
    t.run("new-session", "-d", "-s", "orch-b", "-c", str(fake.work), "cat")
    pane = pane_of(t, "orch-b")
    pid = t.run("display", "-p", "-t", pane, "#{pane_pid}").strip()
    with pytest.raises(ResumeConflict):
        resume_orchestrator("sid-3", "orch-b", str(fake.work), fake.cmd, pane)
    with pytest.raises(ResumeConflict):
        resume_orchestrator("sid-3", "orch-b", str(fake.work), fake.cmd, None)  # found by name
    time.sleep(0.2)
    assert not fake.ran.exists()
    assert t.run("display", "-p", "-t", pane, "#{pane_pid}").strip() == pid
    assert names(t) == {"t", "orch-b"}
