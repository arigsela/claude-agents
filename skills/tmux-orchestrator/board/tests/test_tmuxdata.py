from board.tmuxdata import list_panes, pane_states


def test_list_panes_no_server(isolated_tmux_empty):
    assert list_panes() == []


def test_list_panes_reads_options(isolated_tmux):
    t = isolated_tmux
    pane = t.run("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "t:", "-n", "w2").strip()
    for opt, val in (("@agent", "agent1"), ("@state", "done"), ("@from", "orchestrator"), ("@since", "08:29")):
        t.run("set-option", "-p", "-t", pane, opt, val)
    panes = list_panes()
    p = next(p for p in panes if p.agent == "agent1")
    assert (p.state, p.from_, p.since) == ("done", "orchestrator", "08:29")
    assert (p.pane_id, p.session, p.dead) == (pane, "t", False)
    assert isinstance(p.window_index, int) and isinstance(p.pane_index, int)
    other = next(q for q in panes if q.pane_id != pane)
    assert (other.agent, other.state, other.from_, other.since) == (None, None, None, None)


def test_pane_states_vanished_pane(isolated_tmux):
    assert pane_states({"%999": ""}) == {"%999": "dead"}


def test_pane_states_empty():
    assert pane_states({}) == {}
