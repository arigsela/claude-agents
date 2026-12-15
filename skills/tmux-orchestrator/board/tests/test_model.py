import json
from dataclasses import fields

from board.ended import Ended
from board.model import (ROW_KEYS, Row, Seen, State, badge, board_state, build_board, counts, outside_state,
                         state_requests, to_json, with_word)
from board.sessions import LiveSession
from board.tmuxdata import Pane

CMDS = {"claude": "claude", "client": "/opt/client/claude"}


def pane(pid, session, wi=0, pi=0, agent=None, from_=None, since=None, dead=False, path="/w/x", tmux_claude=False,
         created=0):
    return Pane(pid, session, "@1", wi, pi, agent, None, from_, since, "", dead, "claude", path, tmux_claude, created)


def live(pid, sid, name, pane_id, session, status="idle", cwd="/w/x", profile="claude", ms=0):
    return LiveSession(pid, sid, name, cwd, status, profile, session, pane_id, ms)


def ended(sid, title, role="orchestrator", profile="claude", cwd="/w/old"):
    return Ended(sid, profile, title, cwd, 1.0, role, "cmd")


def rows(b):
    return {r.key: r for g in b.groups for r in g.rows}


def row_by_name(b, name):
    return next(r for g in b.groups for r in g.rows if r.name == name)


def test_board_state_table():
    for s in ("trust", "permission", "question"):
        assert board_state(s, None, "agent") is State.NEEDS_YOU
    assert board_state("working", None, "agent") is State.WORKING
    assert board_state("dead", None, "agent") is State.ENDED
    assert board_state("shell", None, "orchestrator") is State.ENDED
    assert board_state("idle", None, "orchestrator") is State.YOUR_TURN
    assert board_state("idle", "orchestrator", "orchestrator") is State.YOUR_TURN
    assert board_state("idle", None, "outside") is State.YOUR_TURN
    assert board_state("idle", "user", "agent") is State.YOUR_TURN
    assert board_state("idle", None, "agent") is State.YOUR_TURN
    assert board_state("idle", "orchestrator", "agent") is State.WAITING_ORCH
    assert outside_state("busy") is State.WORKING
    assert outside_state("idle") is State.YOUR_TURN
    assert outside_state("") is State.YOUR_TURN


def test_state_sort_order():
    assert sorted(State, key=list(State).index) == [
        State.NEEDS_YOU, State.ASKS_YOU, State.YOUR_TURN, State.DONE, State.WORKING, State.WAITING_AGENTS,
        State.WAITING_ORCH, State.ENDED]


def test_status_word_splits_your_turn():
    for w in ("NEEDS_YES", "NEEDS_CONTEXT", "BLOCKED"):
        assert with_word(State.YOUR_TURN, w) is State.ASKS_YOU
    assert with_word(State.YOUR_TURN, "DONE") is State.DONE
    assert with_word(State.YOUR_TURN, "WAITING") is State.WAITING_AGENTS
    assert with_word(State.YOUR_TURN, None) is State.YOUR_TURN
    assert with_word(State.YOUR_TURN, "OTHER") is State.YOUR_TURN
    for s in (State.NEEDS_YOU, State.WORKING, State.WAITING_ORCH, State.ENDED):
        for w in ("NEEDS_YES", "DONE", "WAITING", None):
            assert with_word(s, w) is s  # a prompt, a spinner or an agent waiting on its orchestrator wins


def test_orchestrator_word_sets_its_row_state():
    panes, lv = _two()
    b = build_board(lv, panes, {"%1": "idle", "%2": "idle"}, {"s1": "NEEDS_YES", "s2": "DONE"}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.ASKS_YOU
    assert row_by_name(b, "agent1").state is State.WAITING_ORCH  # its DONE went to the orchestrator
    for w, st in (("DONE", State.DONE), ("WAITING", State.WAITING_AGENTS), ("BLOCKED", State.ASKS_YOU)):
        b = build_board(lv, panes, {"%1": "idle", "%2": "idle"}, {"s1": w}, [], CMDS)
        assert row_by_name(b, "orch-a").state is st
    b = build_board(lv, panes, {"%1": "working", "%2": "idle"}, {"s1": "DONE"}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.WORKING
    b = build_board(lv, panes, {"%1": "permission", "%2": "idle"}, {"s1": "DONE"}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.NEEDS_YOU


def test_idle_orchestrator_with_a_working_agent_waits_on_its_agents():
    panes, lv = _two()
    states = {"%1": "idle", "%2": "working"}
    b = build_board(lv, panes, states, {}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.WAITING_AGENTS   # no status word needed
    assert row_by_name(b, "agent1").state is State.WORKING
    assert badge(b, Seen()) == 0 and counts(b)["needs"] == 0        # nothing here is for the person yet
    b = build_board(lv, panes, states, {}, [], CMDS, asking={"s1"})  # its last reply ends with a question
    assert row_by_name(b, "orch-a").state is State.YOUR_TURN
    for word, st in (("NEEDS_YES", State.ASKS_YOU), ("DONE", State.DONE), ("WAITING", State.WAITING_AGENTS)):
        b = build_board(lv, panes, states, {"s1": word}, [], CMDS)
        assert row_by_name(b, "orch-a").state is st                  # a status word still decides
    b = build_board(lv, panes, {"%1": "idle", "%2": "idle"}, {}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.YOUR_TURN         # its agents stopped: it is yours
    b = build_board(lv, panes, {"%1": "permission", "%2": "working"}, {}, [], CMDS)
    assert row_by_name(b, "orch-a").state is State.NEEDS_YOU
    b = build_board(lv, panes, {"%1": "idle", "%2": "working"}, {}, [], CMDS, asking={"s2"})
    assert row_by_name(b, "orch-a").state is State.WAITING_AGENTS    # an agent's question is not the orchestrator's


def test_outside_row_word_sets_its_state():
    lv = [live(7, "s7", "asks", None, None), live(8, "s8", "done", None, None),
          live(9, "s9", "busy", None, None, status="busy")]
    b = build_board(lv, [], {}, {"s7": "NEEDS_CONTEXT", "s8": "DONE", "s9": "DONE"}, [], CMDS)
    assert [(r.name, r.state) for r in b.groups[0].rows] == [
        ("asks", State.ASKS_YOU), ("done", State.DONE), ("busy", State.WORKING)]


def _two():
    panes = [pane("%1", "orch-a", agent="orchestrator", since="09:00"),
             pane("%2", "orch-a", pi=1, agent="agent1", from_="orchestrator", since="09:05")]
    lv = [live(1, "s1", "orch-a", "%1", "orch-a"), live(2, "s2", "orch-a-agent1", "%2", "orch-a")]
    return panes, lv


def test_root_without_agent_option():
    panes = [pane("%9", "orch-b")]
    lv = [live(9, "s9", "orch-b", "%9", "orch-b")]
    b = build_board(lv, panes, {"%9": "idle"}, {}, [], CMDS)
    assert len(b.groups) == 1 and b.groups[0].kind == "tmux"
    r = b.groups[0].rows[0]
    assert (r.name, r.title, r.state, r.role, r.openable) == ("orch-b", "orch-b", State.YOUR_TURN, "orchestrator", True)


def test_tree_and_titles():
    panes, lv = _two()
    b = build_board(lv, panes, {"%1": "idle", "%2": "working"}, {"s1": "DONE"}, [], CMDS)
    g = b.groups[0]
    assert g.key == "orch-a"
    assert [r.pane for r in g.rows] == ["%1", "%2"]
    root, agent = g.rows
    assert (root.name, root.title, root.word, root.session_id) == ("orch-a", "orch-a", "DONE", "s1")
    assert (agent.name, agent.title, agent.role, agent.state) == ("agent1", "orch-a-agent1", "agent", State.WORKING)


def test_live_empty_name_uses_cwd_basename():
    b = build_board([live(1, "s1", "", "%1", "o", cwd="/w/proj/")], [pane("%1", "o")], {"%1": "idle"}, {}, [], CMDS)
    assert b.groups[0].rows[0].title == "proj"


def test_spawned_agent_idle_waits_on_orchestrator():
    panes, lv = _two()
    b = build_board(lv, panes, {"%1": "idle", "%2": "idle"}, {}, [], CMDS)
    assert row_by_name(b, "agent1").state is State.WAITING_ORCH


def test_groups_keep_start_order_whatever_their_state():
    panes = [pane("%1", "orch-b", since="08:00", created=200), pane("%2", "orch-a", since="09:00", created=100)]
    lv = [live(1, "s1", "orch-b", "%1", "orch-b"), live(2, "s2", "orch-a", "%2", "orch-a"),
          live(3, "s3", "outside", None, None)]
    for states in ({"%1": "permission", "%2": "working"}, {"%1": "working", "%2": "permission"}):
        b = build_board(lv, panes, states, {}, [], CMDS)
        assert [g.key for g in b.groups] == ["orch-a", "orch-b", "outside"]  # oldest session first, outside last


def test_order_ties_by_key_and_agents_keep_pane_order():
    panes = [pane("%1", "g2", since="09:00"), pane("%2", "g1", since="09:00"),
             pane("%3", "g3", since="08:00", created=-1),
             pane("%4", "g2", pi=1, agent="b", from_="user", since="09:10"),
             pane("%5", "g2", pi=2, agent="a", from_="user", since="09:20"),
             pane("%6", "g2", pi=3, agent="c", from_="user", since="09:01")]
    lv = [live(i, f"s{i}", f"n{i}", f"%{i}", p.session) for i, p in enumerate(panes, 1)]
    st = {"%1": "idle", "%2": "idle", "%3": "idle", "%4": "working", "%5": "idle", "%6": "working"}
    b = build_board(lv, panes, st, {}, [], CMDS)
    assert [g.key for g in b.groups] == ["g3", "g1", "g2"]
    g2 = next(g for g in b.groups if g.key == "g2")
    # root first, then the agents in pane order, whatever their state
    assert [r.pane for r in g2.rows] == ["%1", "%4", "%5", "%6"]


def test_dead_root_gets_resume_button_and_ended_entry_removed():
    panes = [pane("%1", "orch-a", agent="orchestrator", dead=True)]
    e = ended("sx", "orch-a", cwd="/w/o")
    b = build_board([], panes, {"%1": "dead"}, {}, [e], CMDS)
    r = b.groups[0].rows[0]
    assert (r.state, r.title, r.session_id, r.resume_button) == (State.ENDED, "orch-a", "sx", True)
    assert "tmux-claude orch-a /w/o" in r.resume_command and "--resume sx" in r.resume_command
    assert b.ended == []


def test_dead_root_resume_uses_profile_command():
    panes = [pane("%1", "orch-a", agent="orchestrator")]
    e = ended("sx", "orch-a", profile="client")
    b = build_board([], panes, {"%1": "dead"}, {}, [e], CMDS)
    assert "/opt/client/claude" in b.groups[0].rows[0].resume_command


def test_dead_agent_gets_agents_sh_restart_command():
    panes = [pane("%1", "orch-a", agent="orchestrator"), pane("%2", "orch-a", pi=1, agent="agent1")]
    lv = [live(1, "s1", "orch-a", "%1", "orch-a")]
    e = ended("sa", "orch-a-agent1", role="agent")
    b = build_board(lv, panes, {"%1": "idle", "%2": "dead"}, {}, [e, ended("other", "zzz")], CMDS)
    ag = row_by_name(b, "agent1")
    assert (ag.state, ag.title, ag.session_id, ag.resume_button) == (State.ENDED, "orch-a-agent1", "sa", False)
    assert "ORCH_PANE=%1" in ag.resume_command and "restart agent1" in ag.resume_command
    assert [x.session_id for x in b.ended] == ["other"]


def test_dead_row_without_ended_has_no_resume():
    b = build_board([], [pane("%1", "orch-a", agent="orchestrator")], {"%1": "dead"}, {}, [], CMDS)
    r = b.groups[0].rows[0]
    assert (r.state, r.resume_command, r.session_id) == (State.ENDED, None, None)


def test_vanished_pane_with_live_session_is_ended():
    b = build_board([live(1, "s1", "orch-a", "%1", "orch-a")], [pane("%1", "orch-a")], {"%1": "dead"}, {}, [], CMDS)
    assert b.groups[0].rows[0].state is State.ENDED


def test_missing_state_falls_back_to_session_status():
    b = build_board([live(1, "s1", "orch-a", "%1", "orch-a", status="busy")], [pane("%1", "orch-a")], {}, {}, [], CMDS)
    assert b.groups[0].rows[0].state is State.WORKING


def test_session_without_rows_is_not_a_group():
    b = build_board([], [pane("%1", "plain")], {}, {}, [], CMDS)
    assert b.groups == []


def test_tmux_claude_session_without_claude_is_an_ended_orchestrator():
    panes = [pane("%2", "orch-a", wi=1, tmux_claude=True), pane("%1", "orch-a", tmux_claude=True)]
    e = ended("sx", "orch-a", cwd="/w/o")
    b = build_board([], panes, {"%1": "idle", "%2": "idle"}, {}, [e], CMDS)
    assert [g.key for g in b.groups] == ["orch-a"]
    (r,) = b.groups[0].rows  # root only: the first pane (lowest window, then pane index)
    assert (r.pane, r.role, r.state, r.title, r.openable) == ("%1", "orchestrator", State.ENDED, "orch-a", True)
    assert (r.session_id, r.resume_button) == ("sx", True) and "--resume sx" in r.resume_command
    assert b.ended == []


def test_session_named_after_ended_orchestrator_is_an_ended_orchestrator():
    e = ended("sb", "orch b", cwd="/w/b")  # tmux_safe_name: orch-b
    b = build_board([], [pane("%3", "orch-b", path="/w/b")], {}, {}, [e], CMDS)
    (r,) = b.groups[0].rows
    assert (r.pane, r.state, r.session_id, r.resume_button) == ("%3", State.ENDED, "sb", True)
    assert b.ended == []


def test_unrelated_tmux_sessions_stay_hidden():
    panes = [pane("%4", "notes", path="/w/n"), pane("%5", "orch-c", path="/elsewhere"),
             pane("%6", "orch-a-agent1", path="/w/a")]
    es = [ended("sc", "orch-c", cwd="/w/c"),  # same name, other folder: not that orchestrator's session
          ended("sa", "orch-a-agent1", role="agent", cwd="/w/a")]  # agents never make a session show
    b = build_board([], panes, {}, {}, es, CMDS)
    assert b.groups == []
    assert [e.session_id for e in b.ended] == ["sc"]  # Ended today lists orchestrators only


def test_state_requests_cover_every_row_pane():
    panes = [pane("%1", "orch-a", agent="orchestrator"), pane("%2", "orch-a", pi=1, agent="agent1"),
             pane("%3", "orch-a", pi=2), pane("%4", "plain")]
    lv = [live(1, "s1", "orch-a", "%1", "orch-a", status="busy"), live(9, "s9", "ghost", "%99", "gone")]
    # live panes carry their session file's status; @agent panes without one let pane-state.sh look it up
    assert state_requests(lv, panes, []) == {"%1": "busy", "%2": None}


def test_state_requests_include_kept_roots_without_claude():
    """A kept root may sit at a prompt before Claude writes its session file (the folder trust dialog)."""
    panes = [pane("%2", "orch-a", wi=1, tmux_claude=True), pane("%1", "orch-a", tmux_claude=True),
             pane("%3", "orch-b", path="/w/b"), pane("%4", "notes")]
    assert state_requests([], panes, [ended("sb", "orch-b", cwd="/w/b")]) == {"%1": None, "%3": None}


def test_kept_root_at_a_prompt_needs_you():
    panes = [pane("%1", "orch-a", tmux_claude=True), pane("%5", "orch-z", tmux_claude=True)]
    e = ended("sx", "orch-a")
    b = build_board([], panes, {"%1": "trust", "%5": "shell"}, {}, [e], CMDS)
    assert [g.key for g in b.groups] == ["orch-a", "orch-z"]  # needs-you sorts first
    r = b.groups[0].rows[0]
    assert (r.state, r.role, r.openable) == (State.NEEDS_YOU, "orchestrator", True)
    assert (r.session_id, r.resume_button, r.resume_command) == (None, False, None)  # Claude runs: nothing to resume
    assert [x.session_id for x in b.ended] == ["sx"]
    assert badge(b, Seen()) == 1
    for st in ("permission", "question"):
        assert build_board([], panes, {"%1": st}, {}, [], CMDS).groups[0].rows[0].state is State.NEEDS_YOU
    for st in ("idle", "working", "shell", "dead"):
        assert build_board([], panes, {"%1": st}, {}, [], CMDS).groups[0].rows[0].state is State.ENDED


def test_agent_pane_without_session_file_uses_pane_state():
    panes = [pane("%1", "orch-a", agent="orchestrator"), pane("%2", "orch-a", pi=1, agent="agent1")]
    lv = [live(1, "s1", "orch-a", "%1", "orch-a")]
    b = build_board(lv, panes, {"%1": "idle", "%2": "trust"}, {}, [], CMDS)
    assert row_by_name(b, "agent1").state is State.NEEDS_YOU


def test_outside_group_not_openable():
    lv = [live(7, "s7", "solo", None, None, status="busy", ms=1_700_000_000_000),
          live(8, "s8", "ghost", "%99", "gone")]  # pane not in list_panes -> outside too
    b = build_board(lv, [], {}, {}, [], CMDS)
    assert [g.key for g in b.groups] == ["outside"] and b.groups[0].kind == "outside"
    rs = b.groups[0].rows
    assert all(not r.openable and r.pane is None and r.role == "outside" for r in rs)
    solo = next(r for r in rs if r.name == "solo")
    assert solo.key == "pid:7" and solo.state is State.WORKING
    assert len(solo.since) == 5 and solo.since[2] == ":"


def _badge_board(since4="09:00"):
    panes = [pane("%1", "g1", since="08:00"), pane("%2", "g2", since="08:01"),
             pane("%3", "g3", since="08:02"), pane("%4", "g4", since=since4)]
    lv = [live(i, f"s{i}", f"n{i}", f"%{i}", p.session) for i, p in enumerate(panes, 1)]
    st = {"%1": "permission", "%2": "idle", "%3": "idle", "%4": "idle"}
    return build_board(lv, panes, st, {}, [], CMDS)


def test_badge_counts_needs_you_and_unseen_your_turn():
    b = _badge_board(); s = Seen()
    assert badge(b, s) == 4
    s.mark(rows(b)["%4"]); assert badge(b, s) == 3
    s.mark(rows(b)["%1"]); assert badge(b, s) == 3  # NEEDS_YOU always counts
    b2 = _badge_board("09:10")
    assert badge(b2, s) == 4  # same key, new since: re-armed


def test_badge_counts_asks_you_always_and_done_until_seen():
    panes = [pane(f"%{i}", f"g{i}", since=f"08:0{i}") for i in (1, 2, 3)]
    lv = [live(i, f"s{i}", f"n{i}", f"%{i}", f"g{i}") for i in (1, 2, 3)]
    words = {"s1": "NEEDS_YES", "s2": "DONE", "s3": "WAITING"}
    b = build_board(lv, panes, {"%1": "idle", "%2": "idle", "%3": "idle"}, words, [], CMDS)
    s = Seen()
    assert badge(b, s) == 2  # waiting-agents never counts
    s.mark(rows(b)["%1"]); s.mark(rows(b)["%2"])
    assert badge(b, s) == 1  # asks-you counts until it is answered
    out = build_board([live(7, "s7", "solo", None, None), live(8, "s8", "fin", None, None)], [], {},
                      {"s7": "BLOCKED", "s8": "DONE"}, [], CMDS)
    assert badge(out, Seen()) == 1  # an outside row that asks counts; an outside done can never be marked seen


def test_badge_leaves_out_idle_outside_rows():
    """Outside rows can't be opened, so never marked seen: their your-turn would count forever."""
    lv = [live(7, "s7", "solo", None, None, status="idle"), live(8, "s8", "busy", None, None, status="busy")]
    b = build_board(lv, [], {}, {}, [], CMDS)
    assert {r.state for r in b.groups[0].rows} == {State.YOUR_TURN, State.WORKING}
    assert badge(b, Seen()) == 0
    b.groups[0].rows[0].state = State.NEEDS_YOU  # needs-you still counts, wherever it shows
    assert badge(b, Seen()) == 1


def test_to_json_has_no_text_fields():
    panes, lv = _two()
    b = build_board(lv, panes, {"%1": "idle", "%2": "working"}, {"s1": "DONE"}, [ended("e", "t")], CMDS)
    j = to_json(b, Seen())
    assert set(j) == {"groups", "ended", "badge", "usage", "counts", "order", "open_prs", "link_owners"}
    rj = j["groups"][0]["rows"][0]
    assert set(rj) == ROW_KEYS
    assert rj["state"] == "done" and rj["unseen"] is True  # idle, and its last reply starts DONE
    assert j["ended"][0]["session_id"] == "e"
    json.dumps(j)


def test_prs_reach_live_rows_only():
    panes, lv = _two()
    pr = {"url": "https://github.com/a/b/pull/1", "repo": "a/b", "number": 1, "state": "ready", "checks": "pass"}
    lv.append(live(9, "s9", "solo", None, None))
    b = build_board(lv, panes, {"%1": "idle", "%2": "idle"}, {}, [], CMDS, prs={"s2": [pr], "s9": [pr, pr]})
    assert row_by_name(b, "orch-a").prs == [] and row_by_name(b, "agent1").prs == [pr]
    assert row_by_name(b, "solo").prs == [pr, pr]


def test_to_json_counts_usage_and_order():
    panes = [pane(f"%{i}", f"g{i}", since=f"08:0{i}") for i in (1, 2, 3, 4)]
    lv = [live(i, f"s{i}", f"n{i}", f"%{i}", f"g{i}") for i in (1, 2, 3, 4)]
    ready = {"url": "https://github.com/a/b/pull/1", "repo": "a/b", "number": 1, "state": "ready", "checks": None}
    unknown = dict(ready, state="unknown")
    b = build_board(lv, panes, {"%1": "permission", "%2": "idle", "%3": "working", "%4": "idle"},
                    {"s2": "NEEDS_YES", "s4": "DONE"}, [], CMDS, prs={"s3": [ready, unknown], "s4": [ready]})
    b.usage = {"claude": {"seven_day": {"used": 42, "resets_at": 9, "seen": 1}}}
    j = to_json(b, Seen())
    assert j["counts"] == {"needs": 2, "working": 1, "done": 1, "prs": 2}
    assert j["usage"] == b.usage and j["order"] == []
    assert [g["key"] for g in j["groups"]] == ["g1", "g2", "g3", "g4"]
    j = to_json(b, Seen(), order=["g3", "g1"])
    assert [g["key"] for g in j["groups"]] == ["g3", "g1", "g2", "g4"] and j["order"] == ["g3", "g1"]


def test_row_keys_guard_forces_deliberate_edit():
    assert {f.name for f in fields(Row)} | {"unseen"} == ROW_KEYS
