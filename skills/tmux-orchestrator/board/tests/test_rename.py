"""Renaming an orchestrator's tmux session, and typing /rename into Claude only when it waits at its prompt.
Real tmux on a private server: panes run `cat`, which echoes whatever is typed into them."""
import subprocess
import time

import pytest

from board import rename
from board.model import State
from board.rename import RenameConflict, RenameError, rename_orchestrator


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(rename, "ENTER_DELAY", 0.05)


def until(pred, timeout: float = 3.0):
    end = time.monotonic() + timeout
    while not (value := pred()):
        assert time.monotonic() < end, "condition not met in time"
        time.sleep(0.02)
    return value


def make_pane(t, session: str, shell_command: str = "cat") -> str:
    t.run("new-session", "-d", "-s", session, "-x", "100", "-y", "30", shell_command)
    return t.run("display", "-p", "-t", f"={session}:", "#{pane_id}").strip()


def screen(t, pane: str) -> str:
    return t.run("capture-pane", "-p", "-J", "-t", pane)


def sessions(t) -> list[str]:
    return sorted(t.run("list-sessions", "-F", "#{session_name}").split())


def test_renames_the_tmux_session_and_types_rename_at_an_idle_prompt(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    out = rename_orchestrator("orch-a", "orch-b", pane, State.YOUR_TURN, True)
    assert out == {"tmux": "renamed", "claude": "renamed", "reason": None}
    assert sessions(t) == ["orch-b", "t"]
    assert t.run("display", "-p", "-t", pane, "#{session_name}").strip() == "orch-b"
    until(lambda: "/rename orch-b" in screen(t, pane))
    # the Enter was sent: cat echoed the line back as output, so it shows twice (typed, then echoed)
    until(lambda: screen(t, pane).count("/rename orch-b") == 2)


@pytest.mark.parametrize("state", [State.YOUR_TURN, State.DONE, State.ASKS_YOU, State.WAITING_AGENTS])
def test_every_idle_state_gets_the_rename(isolated_tmux, state):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    assert rename_orchestrator("orch-a", "orch-b", pane, state, True)["claude"] == "renamed"


def test_the_keystrokes_are_literal_then_a_separate_enter(isolated_tmux, monkeypatch):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    calls = []
    real = rename._tmux

    def spy(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(rename, "_tmux", spy)
    rename_orchestrator("orch-a", "orch-b", pane, State.YOUR_TURN, True)
    assert ("rename-session", "-t", "=orch-a", "orch-b") in calls
    sends = [c for c in calls if c[0] == "send-keys"]
    assert sends == [("send-keys", "-t", pane, "-l", "--", "/rename orch-b"), ("send-keys", "-t", pane, "Enter")]
    assert calls.index(("rename-session", "-t", "=orch-a", "orch-b")) < calls.index(sends[0])


def test_argv_list_never_a_shell(isolated_tmux, monkeypatch):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    seen = []
    real = subprocess.run

    def spy(args, *a, **kw):
        seen.append((args, kw.get("shell", False)))
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    rename_orchestrator("orch-a", "orch-b", pane, State.YOUR_TURN, True)
    assert seen and all(isinstance(a, list) and not shell for a, shell in seen)
    assert any(a[:2] == ["tmux", "rename-session"] for a, _ in seen)


def test_a_name_in_use_changes_nothing(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    with pytest.raises(RenameConflict):
        rename_orchestrator("orch-a", "t", pane, State.YOUR_TURN, True)
    assert sessions(t) == ["orch-a", "t"]
    time.sleep(0.2)
    assert "/rename" not in screen(t, pane)


def test_the_same_name_is_a_no_op(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    out = rename_orchestrator("orch-a", "orch-a", pane, State.YOUR_TURN, True)
    assert out["tmux"] == "unchanged" and out["claude"] == "skipped" and out["reason"]
    time.sleep(0.2)
    assert "/rename" not in screen(t, pane)


def test_prefix_names_are_not_matched(isolated_tmux):
    """=name is an exact match: renaming orch-a must not trip over orch-a2, nor rename it."""
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    make_pane(t, "orch-a2")
    rename_orchestrator("orch-a", "orch-c", pane, State.YOUR_TURN, True)
    assert sessions(t) == ["orch-a2", "orch-c", "t"]


def test_a_vanished_session_is_an_error(isolated_tmux):
    t = isolated_tmux
    with pytest.raises(RenameError):
        rename_orchestrator("gone", "orch-b", "%99", State.YOUR_TURN, True)
    assert sessions(t) == ["t"]


@pytest.mark.parametrize("state,word", [(State.WORKING, "working"), (State.NEEDS_YOU, "prompt")])
def test_skips_the_rename_when_the_board_says_claude_is_busy(isolated_tmux, state, word):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    out = rename_orchestrator("orch-a", "orch-b", pane, state, True)
    assert out["tmux"] == "renamed" and out["claude"] == "skipped" and word in out["reason"]
    time.sleep(0.2)
    assert "/rename" not in screen(t, pane)


def test_skips_when_there_is_no_live_claude(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a")
    for state, has_claude in ((State.ENDED, False), (State.YOUR_TURN, False)):
        out = rename_orchestrator("orch-a", "orch-b", pane, state, has_claude)
        assert out["claude"] == "skipped" and "no live Claude" in out["reason"]
        rename_orchestrator("orch-b", "orch-a", pane, state, has_claude)
    time.sleep(0.2)
    assert "/rename" not in screen(t, pane)


def test_skips_when_the_pane_itself_shows_a_prompt_or_work(isolated_tmux):
    """The board's state can be two seconds old: the pane is looked at again before anything is typed."""
    t = isolated_tmux
    for i, (text, word) in enumerate((("Do you want to proceed?", "prompt"), ("Do you trust this folder", "prompt"),
                                      ("to navigate · enter to select · esc to cancel", "prompt"))):
        pane = make_pane(t, f"p{i}", f"echo '{text}'; cat")
        until(lambda: text in screen(t, pane))
        out = rename_orchestrator(f"p{i}", f"q{i}", pane, State.YOUR_TURN, True)
        assert out["claude"] == "skipped" and word in out["reason"], text
    pane = make_pane(t, "w", "cat")
    t.run("set-option", "-p", "-t", pane, "@state", "working")
    out = rename_orchestrator("w", "w2", pane, State.YOUR_TURN, True)
    assert out["claude"] == "skipped" and "working" in out["reason"]


def test_skips_when_the_input_line_holds_text(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a", "printf '❯ half a draft\\n'; cat")
    until(lambda: "half a draft" in screen(t, pane))
    out = rename_orchestrator("orch-a", "orch-b", pane, State.YOUR_TURN, True)
    assert out["tmux"] == "renamed" and out["claude"] == "skipped" and "input line" in out["reason"]
    time.sleep(0.2)
    assert "/rename" not in screen(t, pane)


def test_an_empty_input_line_is_not_a_draft(isolated_tmux):
    t = isolated_tmux
    pane = make_pane(t, "orch-a", "printf '❯ \\n'; cat")
    until(lambda: "❯" in screen(t, pane))
    assert rename_orchestrator("orch-a", "orch-b", pane, State.YOUR_TURN, True)["claude"] == "renamed"
