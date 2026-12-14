import os
import shutil
import subprocess
import tempfile

import pytest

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
    assert p.created > 1_000_000_000  # session_created, the board's list order
    other = next(q for q in panes if q.pane_id != pane)
    assert (other.agent, other.state, other.from_, other.since) == (None, None, None, None)


def test_pane_states_vanished_pane(isolated_tmux):
    assert pane_states({"%999": ""}) == {"%999": "dead"}


def test_list_panes_reads_tmux_claude_session_option(isolated_tmux):
    t = isolated_tmux
    t.run("new-session", "-d", "-s", "orch-a")
    t.run("set-option", "-t", "=orch-a:", "@tmux_claude", "1")
    by_session = {p.session: p.tmux_claude for p in list_panes()}
    assert by_session == {"orch-a": True, "t": False}


def test_pane_states_bare_id_looks_up_the_session_file(isolated_tmux, monkeypatch, tmp_path):
    """None: pane-state.sh gets "%id" with no "=" and finds the status itself (a busy live file: working)."""
    import json
    t = isolated_tmux
    pane = t.run("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "t:", "sleep 30").strip()
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    start = subprocess.run(["ps", "-o", "lstart=", "-p", str(os.getpid())], capture_output=True, text=True,
                           env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}).stdout.rstrip()
    (sessions / "1.json").write_text(json.dumps(
        {"pid": os.getpid(), "procStart": start, "tmux": f"t:@9.{pane}", "status": "busy", "updatedAt": 1}))
    monkeypatch.setenv("CLAUDE_SESSION_DIRS", str(sessions))
    assert pane_states({pane: None}) == {pane: "working"}
    assert pane_states({pane: ""}) == {pane: "idle"}  # "=" given: no lookup


def test_pane_states_empty():
    assert pane_states({}) == {}


@pytest.fixture
def elsewhere(isolated_tmux):
    """A second private tmux server; yields the TMUX value of a client inside it."""
    d = tempfile.mkdtemp(prefix="bt", dir="/tmp")
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    env["TMUX_TMPDIR"] = d
    subprocess.run(["tmux", "new-session", "-d", "-s", "other"], env=env, capture_output=True)
    sock = subprocess.run(["tmux", "display", "-p", "#{socket_path}"], env=env, capture_output=True,
                          text=True).stdout.strip()
    assert sock
    yield f"{sock},1,0"
    subprocess.run(["tmux", "kill-server"], env=env, capture_output=True)
    shutil.rmtree(d, ignore_errors=True)


def test_list_panes_and_states_ignore_tmux_of_another_server(isolated_tmux, elsewhere, monkeypatch):
    """The board runs on the default socket, like its terminal (TMUX is dropped), whoever started it."""
    t = isolated_tmux
    pane = t.run("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "t:", "cat").strip()
    monkeypatch.setenv("TMUX", elsewhere)
    monkeypatch.setenv("TMUX_PANE", "%0")
    assert {p.session for p in list_panes()} == {"t"}
    assert pane_states({pane: ""}) == {pane: "idle"}  # the other server has no such pane: it would read dead


def _slow(tmp_path, name):
    d = tmp_path / "slow"
    d.mkdir(exist_ok=True)
    (d / name).write_text("#!/bin/bash\nexec sleep 5\n")  # exec: the timeout's kill reaches the sleep
    (d / name).chmod(0o755)
    return d


def test_list_panes_times_out(monkeypatch, tmp_path, isolated_tmux_empty):
    import time

    from board import tmuxdata
    monkeypatch.setenv("PATH", f"{_slow(tmp_path, 'tmux')}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(tmuxdata, "TIMEOUT", 0.3)
    t0 = time.monotonic()
    assert list_panes() == []
    assert time.monotonic() - t0 < 3


def test_pane_states_times_out(monkeypatch, tmp_path):
    import time

    from board import tmuxdata
    monkeypatch.setattr(tmuxdata, "SCRIPTS_DIR", _slow(tmp_path, "pane-state.sh"))
    monkeypatch.setattr(tmuxdata, "TIMEOUT", 0.3)
    t0 = time.monotonic()
    assert pane_states({"%1": "idle"}) == {}
    assert time.monotonic() - t0 < 3
