import datetime
import json
import logging

import time
from pathlib import Path

import pytest

from board import collect as C
from board.checkpoint import WordCache
from board.config import Profile
from board.ended import Ended
from board.model import State
from board.sessions import LiveSession
from board.tmuxdata import Pane

NOW = datetime.datetime(2026, 12, 11, 12, 0)


def _pane(pid, session, agent=None):
    return Pane(pid, session, "@1", 0, int(pid[1:]), agent, None, None, "09:00", "", False, "claude", "/w/x")


def _live(pid, name, pane_id, session):
    return LiveSession(pid, f"s{pid}", name, "/w/x", "idle", "claude", session, pane_id, 0)


@pytest.fixture
def wired(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "profiles", lambda home: [Profile("claude", tmp_path, "claude"),
                                                     Profile("client", tmp_path / "c", "/opt/client/claude")])
    monkeypatch.setattr(C, "read_live_sessions", lambda profs: [_live(1, "orch-a", "%1", "orch-a"),
                                                                _live(2, "orch-a-agent1", "%2", "orch-a"),
                                                                _live(3, "solo", None, None)])
    monkeypatch.setattr(C, "list_panes", lambda: [_pane("%1", "orch-a", "orchestrator"), _pane("%2", "orch-a", "agent1")])
    monkeypatch.setattr(C, "pane_states", lambda cs: {"%1": "idle", "%2": "working"})
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: tmp_path / "nope.jsonl")
    seen_titles = []

    def fake_ended(profs, live_ids, now, *, live_titles=()):
        seen_titles.extend(live_titles)
        assert live_ids == {"s1", "s2", "s3"}
        return [Ended("old", "claude", "t", "/w/o", 1.0, "orchestrator", "cmd")]

    monkeypatch.setattr(C, "ended_today", fake_ended)
    return seen_titles


def _keys(b):
    return {g.key: [r.name for r in g.rows] for g in b.groups}


def test_collect_builds_board(wired, tmp_path):
    b = C.collect(tmp_path, NOW, WordCache())
    assert _keys(b) == {"orch-a": ["orch-a", "agent1"], "outside": ["solo"]}
    assert [e.session_id for e in b.ended] == ["old"]
    assert set(wired) == {"orch-a", "orch-a-agent1", "solo"}


def test_collect_passes_profile_commands(wired, monkeypatch, tmp_path):
    monkeypatch.setattr(C, "list_panes", lambda: [_pane("%1", "orch-a", "orchestrator")])
    monkeypatch.setattr(C, "pane_states", lambda cs: {"%1": "dead"})
    monkeypatch.setattr(C, "read_live_sessions", lambda profs: [])
    monkeypatch.setattr(C, "ended_today", lambda *a, **k: [Ended("x", "client", "orch-a", "/w/o", 1.0, "orchestrator", "")])
    b = C.collect(tmp_path, NOW, WordCache())
    assert "/opt/client/claude" in b.groups[0].rows[0].resume_command


def test_collect_survives_failing_pane_states(wired, monkeypatch, tmp_path, caplog):
    def boom(cs):
        raise RuntimeError("secret screen text")
    monkeypatch.setattr(C, "pane_states", boom)
    with caplog.at_level(logging.WARNING):
        b = C.collect(tmp_path, NOW, WordCache())
    assert _keys(b) == {"orch-a": ["orch-a", "agent1"], "outside": ["solo"]}
    assert "pane_states" in caplog.text and "RuntimeError" in caplog.text
    assert "secret" not in caplog.text


def test_collect_list_panes_failure_puts_everyone_outside(wired, monkeypatch, tmp_path):
    def boom():
        raise OSError("x")
    monkeypatch.setattr(C, "list_panes", boom)
    b = C.collect(tmp_path, NOW, WordCache())
    assert list(_keys(b)) == ["outside"] and len(b.groups[0].rows) == 3


def test_collect_survives_sessions_ended_and_words_failures(wired, monkeypatch, tmp_path):
    def boom(*a, **k):
        raise ValueError("x")
    monkeypatch.setattr(C, "ended_today", boom)
    monkeypatch.setattr(C, "find_transcript", boom)
    b = C.collect(tmp_path, NOW, WordCache())
    assert b.ended == [] and len(b.groups) == 2
    monkeypatch.setattr(C, "read_live_sessions", boom)
    b = C.collect(tmp_path, NOW, WordCache())
    assert list(_keys(b)) == ["orch-a"] and b.ended == []  # tmux panes still show, as ended


def test_collect_words_flow_into_rows(wired, monkeypatch, tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "assistant"}) + "\n")
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: t)

    class W:
        def get(self, p):
            return "DONE"
    b = C.collect(tmp_path, NOW, W())
    assert b.groups[0].rows[0].word == "DONE"


def test_collect_asks_pane_states_for_every_row_pane(wired, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(C, "list_panes", lambda: [_pane("%1", "orch-a", "orchestrator"), _pane("%2", "orch-a", "agent1"),
                                                  _pane("%3", "orch-a", "agent2"), _pane("%4", "orch-a")])
    monkeypatch.setattr(C, "pane_states", lambda req: asked.append(req) or {})
    C.collect(tmp_path, NOW, WordCache())
    assert asked == [{"%1": "idle", "%2": "idle", "%3": None}]


def test_collect_agent_pane_with_trust_screen_and_no_session_file(isolated_tmux, monkeypatch, tmp_path):
    """Real tmux (private), real pane-state.sh, no session files: the @agent pane still gets the shared rule."""
    home = tmp_path / "home"
    (home / ".claude" / "sessions").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("BOARD_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("CLAUDE_SESSION_DIRS", raising=False)
    t = isolated_tmux
    screen = Path(__file__).parent / "fixtures" / "screens" / "trust.txt"
    t.run("new-session", "-d", "-s", "orch-a", "-x", "120", "-y", "40", "sleep 30")
    t.run("set-option", "-p", "-t", "=orch-a:", "@agent", "orchestrator")
    agent = t.run("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", "=orch-a:",
                  f"cat {screen}; exec sleep 30").strip()
    t.run("set-option", "-p", "-t", agent, "@agent", "agent1")
    for _ in range(100):
        if "trust" in t.run("capture-pane", "-p", "-t", agent):
            break
        time.sleep(0.05)
    b = C.collect(home, NOW, WordCache())
    rows = {r.name: r for g in b.groups for r in g.rows}
    assert rows["agent1"].state is State.NEEDS_YOU
    assert rows["orch-a"].state is State.YOUR_TURN  # sleep, no prompt on screen: idle


def test_collect_skips_ended_when_sessions_source_fails(wired, monkeypatch, tmp_path):
    calls = []

    def boom(profs):
        raise ValueError("x")
    monkeypatch.setattr(C, "read_live_sessions", boom)
    monkeypatch.setattr(C, "ended_today", lambda *a, **k: calls.append(1) or [])
    b = C.collect(tmp_path, NOW, WordCache())
    assert b.ended == [] and calls == []
