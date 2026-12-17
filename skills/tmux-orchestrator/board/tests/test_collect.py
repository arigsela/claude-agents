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


def test_collect_prs_and_usage_flow_into_the_board(wired, monkeypatch, tmp_path):
    from board.prs import PrLinkCache, PrStatus, PrStatusCache
    from board.usage import UsageStore
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "pr-link", "prUrl": "https://github.com/a/b/pull/7", "prRepository": "a/b",
                             "prNumber": 7}) + "\n")
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: t if sid == "s2" else None)
    status = PrStatusCache(run=lambda *a, **k: None)
    status._status["https://github.com/a/b/pull/7"] = (PrStatus("OPEN", False, "pending"), 0.0)
    ipc = tmp_path / "ipc"
    ipc.mkdir()
    (ipc / "shared.json").write_text(json.dumps({"session_id": "s1", "rate_limits": {
        "seven_day": {"used_percentage": 30, "resets_at": int(NOW.timestamp()) + 99}}}))
    usage = UsageStore(tmp_path / "usage.json", ipc)
    b = C.collect(tmp_path, NOW, WordCache(), prlinks=PrLinkCache(), prstatus=status, usage=usage)
    agent = next(r for g in b.groups for r in g.rows if r.name == "agent1")
    assert agent.prs == [{"url": "https://github.com/a/b/pull/7", "repo": "a/b", "number": 7, "state": "ready",
                          "checks": "pending"}]
    assert b.usage["claude"]["seven_day"]["used"] == 30


def test_collect_open_prs_outlive_the_agent_that_opened_them(wired, monkeypatch, tmp_path):
    from board.model import Seen, to_json
    from board.prlist import PrBook
    from board.prs import PrLinkCache, PrStatus, PrStatusCache
    url = "https://github.com/a/b/pull/7"
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "pr-link", "prUrl": url, "prRepository": "a/b", "prNumber": 7}) + "\n")
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: t if sid == "s2" else None)
    status = PrStatusCache(run=lambda *a, **k: None)
    status._status[url] = (PrStatus("OPEN", False, "pass", "changes"), 0.0)
    links, book = PrLinkCache(), PrBook(tmp_path / "open-prs.json")
    b = C.collect(tmp_path, NOW, WordCache(), prlinks=links, prstatus=status, prbook=book)
    want = {"unread": 0, "items": [{"url": url, "repo": "a/b", "number": 7, "group": "orch-a", "agent": "agent1",
                                    "draft": False, "checks": "pass", "review": "changes"}]}
    assert b.open_prs == want and to_json(b, Seen())["open_prs"] == want
    monkeypatch.setattr(C, "read_live_sessions", lambda profs: [_live(1, "orch-a", "%1", "orch-a")])
    monkeypatch.setattr(C, "list_panes", lambda: [_pane("%1", "orch-a", "orchestrator")])
    monkeypatch.setattr(C, "ended_today", lambda *a, **k: [])
    b = C.collect(tmp_path, NOW, WordCache(), prlinks=links, prstatus=status, prbook=book)
    assert _keys(b) == {"orch-a": ["orch-a"]} and b.open_prs == want
    assert status._wanted == {url}  # still looked up, so a merge takes it off the list
    assert C.collect(tmp_path, NOW, WordCache()).open_prs == {}


def test_collect_link_owners_come_from_the_links_file(wired, monkeypatch, tmp_path):
    from board.model import Seen, to_json
    monkeypatch.delenv("BOARD_STATE_DIR", raising=False)
    assert C.collect(tmp_path, NOW, WordCache()).link_owners == []
    state = tmp_path / ".claude" / "board"
    state.mkdir(parents=True)
    (state / "links.json").write_text(json.dumps([{"owner": "Zed", "chrome_profile": "Profile 2"},
                                                  {"owner": "acme", "chrome_profile": "dev@example.com"}]))
    b = C.collect(tmp_path, NOW, WordCache())
    assert b.link_owners == ["acme", "zed"] and to_json(b, Seen())["link_owners"] == ["acme", "zed"]


def test_collect_timers_flow_into_the_row_and_its_json(wired, monkeypatch, tmp_path):
    from board.model import ROW_KEYS, Seen, to_json

    class Fake:
        def timers(self, pid, transcript):
            return [{"due": 1_800_000_000 + pid, "label": "At 14:47Z log check", "kind": "command",
                     "repeats": False}] if transcript else []
    t = tmp_path / "t.jsonl"
    t.write_text("")
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: t if sid == "s2" else None)
    b = C.collect(tmp_path, NOW, WordCache(), schedule=Fake())
    rows = [r for g in b.groups for r in g.rows]
    with_timers = [r for r in rows if r.timers]
    assert [r.name for r in with_timers] == ["agent1"] and with_timers[0].timers[0]["label"] == "At 14:47Z log check"
    sent = [r for g in to_json(b, Seen())["groups"] for r in g["rows"]]
    assert all(set(r) == ROW_KEYS for r in sent) and sum(len(r["timers"]) for r in sent) == 1

    class Broken:
        def timers(self, pid, transcript):
            raise RuntimeError("ps failed")
    b = C.collect(tmp_path, NOW, WordCache(), schedule=Broken())  # one failing source leaves the board up
    assert b.groups and not any(r.timers for g in b.groups for r in g.rows)


def test_collect_a_question_keeps_an_orchestrator_your_turn(wired, monkeypatch, tmp_path):
    from board.model import State
    t = tmp_path / "t.jsonl"
    monkeypatch.setattr(C, "find_transcript", lambda home, sid: t if sid == "s1" else None)

    def orch_state(text):
        t.write_text(json.dumps({"type": "user", "message": {"content": "go"}}) + "\n" + json.dumps(
            {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
        b = C.collect(tmp_path, NOW, WordCache())
        return next(r for g in b.groups for r in g.rows if r.role == "orchestrator").state
    assert orch_state("The agent is on it.") is State.WAITING_AGENTS   # the wired agent pane is working
    assert orch_state("The agent is on it. Should I also open the PR?") is State.YOUR_TURN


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
    panes = [_pane("%1", "orch-a", "orchestrator"), _pane("%2", "orch-a", "agent1"), _pane("%3", "orch-a", "agent2"),
             _pane("%4", "orch-a")]
    monkeypatch.setattr(C, "list_panes", lambda: panes)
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


def _wait_for(t, pane, pred):
    for _ in range(100):
        if pred(t, pane):
            return
        time.sleep(0.05)
    raise AssertionError(f"pane {pane} not ready")


def test_collect_tmux_claude_root_at_trust_dialog_needs_you(isolated_tmux, monkeypatch, tmp_path):
    """Live trial: tmux-claude in a new folder sits at the trust dialog before Claude writes a session file."""
    home = tmp_path / "home"
    (home / ".claude" / "sessions").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("BOARD_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("CLAUDE_SESSION_DIRS", raising=False)
    t = isolated_tmux
    screen = Path(__file__).parent / "fixtures" / "screens" / "trust.txt"
    for name, cmd in (("orch-a", "/bin/sh"), ("orch-b", f"cat {screen}; exec sleep 30")):
        t.run("new-session", "-d", "-s", name, "-x", "120", "-y", "40", cmd)
        t.run("set-option", "-t", f"={name}:", "@tmux_claude", "1")
    pane_a = t.run("display", "-p", "-t", "=orch-a:", "#{pane_id}").strip()
    pane_b = t.run("display", "-p", "-t", "=orch-b:", "#{pane_id}").strip()
    # /bin/sh runs bash on macOS: either name is a shell to pane-state.sh
    at_shell = lambda t, p: t.run("display", "-p", "-t", p, "#{pane_current_command}").strip() in ("sh", "bash")
    _wait_for(t, pane_a, at_shell)
    _wait_for(t, pane_b, lambda t, p: "trust" in t.run("capture-pane", "-p", "-t", p))

    b = C.collect(home, NOW, WordCache())
    assert sorted(g.key for g in b.groups) == ["orch-a", "orch-b"]  # start order: a state never moves a group
    assert {(r.pane, r.state) for g in b.groups for r in g.rows} == {(pane_b, State.NEEDS_YOU), (pane_a, State.ENDED)}

    t.run("respawn-pane", "-k", "-t", pane_b, "/bin/sh")  # the same session, back at a plain shell
    _wait_for(t, pane_b, at_shell)
    b = C.collect(home, NOW, WordCache())
    assert [(g.key, g.rows[0].state) for g in b.groups] == [("orch-a", State.ENDED), ("orch-b", State.ENDED)]


def test_collect_skips_ended_when_sessions_source_fails(wired, monkeypatch, tmp_path):
    calls = []

    def boom(profs):
        raise ValueError("x")
    monkeypatch.setattr(C, "read_live_sessions", boom)
    monkeypatch.setattr(C, "ended_today", lambda *a, **k: calls.append(1) or [])
    b = C.collect(tmp_path, NOW, WordCache())
    assert b.ended == [] and calls == []
