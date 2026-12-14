"""Starting a new orchestrator: input checks, the shell command, and a real start on a private tmux server."""
import time
from pathlib import Path

import pytest

from board.launch import (PROMPT_MAX, LaunchError, clean_name, clean_prompt, folder_choices, launch_command,
                          new_orchestrator, resolve_folder)

FAKE = """#!/bin/sh
printf '%s\\n' "$@" > "$(dirname "$0")/ran"
exec sleep 30
"""
PROMPT = """Use tmux-orchestrator $(touch pwned) "q" 'x'; rm -rf ~ #H
second line"""


def until(pred, timeout: float = 3.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not met in time"
        time.sleep(0.02)


def test_clean_name_accepts_tmux_safe_names_only():
    assert clean_name("ifs-665_b") == "ifs-665_b"
    for bad in ("", "-x", "a b", "a.b", "a:b", "a/b", "x" * 65, "a;b", None, 5, ["a"]):
        with pytest.raises(LaunchError):
            clean_name(bad)


def test_resolve_folder_forms(tmp_path):
    home = tmp_path / "home"
    (home / "git" / "repo").mkdir(parents=True)
    (home / "notes").mkdir()
    assert resolve_folder("repo", home) == str(home / "git" / "repo")       # a name under ~/git
    assert resolve_folder(" ~/notes/ ", home) == str(home / "notes")
    assert resolve_folder("~", home) == str(home)
    assert resolve_folder(str(home / "git" / "repo") + "/../repo", home) == str(home / "git" / "repo")
    for bad in ("", "  ", "missing", "~/missing", str(home / "git" / "repo" / "file"), "a\nb", "x" * 2000, None, 3):
        with pytest.raises(LaunchError):
            resolve_folder(bad, home)


def test_clean_prompt():
    assert clean_prompt(None) == "" and clean_prompt("  ") == ""
    assert clean_prompt("  do it\nnow ") == "do it\nnow"
    for bad in ("--dangerously-skip-permissions", " -p", "a\x00b", "x" * (PROMPT_MAX + 1), 5, ["a"]):
        with pytest.raises(LaunchError):
            clean_prompt(bad)


def test_launch_command_quotes_every_word():
    assert launch_command("claude", "n1", "") == "claude -n n1; exec ${SHELL:-/bin/zsh} -l"
    cmd = launch_command("/my bin/claude x", "n1", "it's $(x)")
    assert cmd == """'/my bin/claude x' -n n1 'it'"'"'s $(x)'; exec ${SHELL:-/bin/zsh} -l"""


def test_folder_choices_board_folders_first_then_git(tmp_path):
    home = tmp_path / "home"
    for n in ("b-repo", "a-repo", ".hidden"):
        (home / "git" / n).mkdir(parents=True)
    (home / "git" / "a-file").write_text("")
    other = tmp_path / "elsewhere"
    other.mkdir()
    recent = [str(home / "git" / "b-repo"), str(other), str(tmp_path / "gone"), "", str(other)]
    assert folder_choices(home, recent) == ["~/git/b-repo", str(other), "~/git/a-repo"]
    assert folder_choices(tmp_path / "no-home", []) == []


def test_new_orchestrator_starts_claude_in_the_folder_and_marks_the_session(isolated_tmux):
    t = isolated_tmux
    t.run("set", "-g", "default-shell", "/bin/sh")  # never the real login shell inside tests
    t.run("set-environment", "-g", "SHELL", "/bin/sh")
    root = Path(t.tmpdir)
    bindir = root / "my bin $(touch pwned)"
    bindir.mkdir()
    cmd = bindir / "fake claude"
    cmd.write_text(FAKE)
    cmd.chmod(0o755)
    work = root / "work #H dir"  # tmux format-expands -c: #H would become the host name
    work.mkdir()

    assert new_orchestrator("orch-new", str(work), str(cmd), PROMPT) is True
    until((bindir / "ran").exists)
    assert (bindir / "ran").read_text() == f"-n\norch-new\n{PROMPT}\n"
    assert t.run("display", "-p", "-t", "=orch-new:", "#{pane_start_path}|#{@tmux_claude}|#{window_name}").strip() \
        == f"{work}|1|claude"
    assert not list(root.rglob("pwned"))

    (bindir / "ran").unlink()
    assert new_orchestrator("orch-new", str(work), str(cmd), "") is False  # the name is taken: nothing starts
    time.sleep(0.2)
    assert not (bindir / "ran").exists()
    assert t.run("list-sessions", "-F", "#{session_name}").split() == ["orch-new", "t"]
