import json
import subprocess
from pathlib import Path

import pytest

from conftest import SCRIPTS, TESTS

SCRIPT = SCRIPTS / "pane-state.sh"
SCREENS = TESTS / "fixtures" / "screens"


def run_pane_state(*args, env=None):
    r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def make_pane(d: Path, pane="%1", dead="0", cmd="claude", pid="1000", screen="idle.txt", state=None, children=True):
    p = d / pane
    p.mkdir(exist_ok=True)
    (p / "dead").write_text(dead + "\n")
    (p / "cmd").write_text(cmd + "\n")
    (p / "pid").write_text(pid + "\n")
    (p / "screen").write_text((SCREENS / screen).read_text())
    if state:
        (p / "state").write_text(state + "\n")
    if children:
        (d / f"children-{pid}").write_text("")


@pytest.mark.parametrize("setup, expected", [
    ({"dead": "1"}, "dead"),
    ({"cmd": "zsh", "children": False}, "shell"),
    ({"screen": "trust.txt"}, "trust"),
    ({"screen": "permission.txt", "state": "working"}, "permission"),
    ({"screen": "question.txt"}, "question"),
    ({"state": "needs-you"}, "permission"),
    ({"state": "done", "claude_status": "busy"}, "working"),
    ({"state": "done"}, "idle"),
    ({"state": "working", "screen": "interrupted.txt"}, "idle"),
    ({"state": "working"}, "working"),
    ({"screen": "spinner.txt"}, "working"),
    ({"screen": "idle.txt"}, "idle"),
])
def test_rule_order(fake_tmux, setup, expected):
    setup = dict(setup)
    cstatus = setup.pop("claude_status", "")
    make_pane(fake_tmux, **setup)
    assert run_pane_state(f"%1={cstatus}") == f"%1\t{expected}"


def test_session_file_lookup_uses_live_file_only(fake_tmux, tmp_path, monkeypatch):
    make_pane(fake_tmux, state="done")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (fake_tmux / "lstart-111").write_text("Fri Dec 11 13:29:47 2026\n")
    (fake_tmux / "lstart-222").write_text("Fri Dec 11 13:30:00 2026   \n")
    # stale: lstart mismatch, claims busy
    (sessions / "111.json").write_text(json.dumps(
        {"pid": 111, "procStart": "Fri Dec 11 10:00:00 2026", "tmux": "orch-a:@1.%1", "status": "busy", "updatedAt": 5}))
    # live: lstart matches, status idle
    (sessions / "222.json").write_text(json.dumps(
        {"pid": 222, "procStart": "Fri Dec 11 13:30:00 2026", "tmux": "orch-a:@1.%1", "status": "idle", "updatedAt": 4}))
    monkeypatch.setenv("CLAUDE_SESSION_DIRS", str(sessions))
    assert run_pane_state("%1") == "%1\tidle"


def test_live_busy_file_beats_done(fake_tmux, tmp_path, monkeypatch):
    make_pane(fake_tmux, state="done")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (fake_tmux / "lstart-333").write_text("Fri Dec 11 13:29:47 2026\n")
    (sessions / "333.json").write_text(json.dumps(
        {"pid": 333, "procStart": "Fri Dec 11 13:29:47 2026", "tmux": "orch-a:@1.%1", "status": "busy"}))
    monkeypatch.setenv("CLAUDE_SESSION_DIRS", str(sessions))
    assert run_pane_state("%1") == "%1\tworking"


def test_profiles_json_adds_session_folder(fake_tmux, tmp_path, monkeypatch):
    make_pane(fake_tmux, state="done")
    home = tmp_path / "home"
    (home / ".claude-client" / "sessions").mkdir(parents=True)
    (home / "bs").mkdir()
    (home / "bs" / "profiles.json").write_text(json.dumps(
        [{"name": "client", "home": "~/.claude-client", "claude_cmd": "/bin/claude-client"}]))
    (fake_tmux / "lstart-444").write_text("Fri Dec 11 13:29:47 2026\n")
    (home / ".claude-client" / "sessions" / "444.json").write_text(json.dumps(
        {"pid": 444, "procStart": "Fri Dec 11 13:29:47 2026", "tmux": "orch-a:@1.%1", "status": "busy"}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("BOARD_STATE_DIR", str(home / "bs"))
    monkeypatch.delenv("CLAUDE_SESSION_DIRS", raising=False)
    assert run_pane_state("%1") == "%1\tworking"


def test_many_panes_keep_order_and_missing_pane_is_dead(fake_tmux):
    make_pane(fake_tmux, "%1", screen="spinner.txt")
    make_pane(fake_tmux, "%2", screen="idle.txt")
    out = run_pane_state("%2=", "%9=", "%1=")
    assert out.splitlines() == ["%2\tidle", "%9\tdead", "%1\tworking"]


def test_sourcing_defines_function_without_output():
    r = subprocess.run(["bash", "-c", f"source {SCRIPT}; type pane_state >/dev/null && echo ok"],
                       capture_output=True, text=True)
    assert r.returncode == 0
    assert r.stdout.strip() == "ok"
    assert r.stderr == ""


def test_sourced_one_arg_looks_up_busy_session(fake_tmux, tmp_path, monkeypatch):
    make_pane(fake_tmux, state="done")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (fake_tmux / "lstart-555").write_text("Fri Dec 11 13:29:47 2026\n")
    (sessions / "555.json").write_text(json.dumps(
        {"pid": 555, "procStart": "Fri Dec 11 13:29:47 2026", "tmux": "orch-a:@1.%1", "status": "busy"}))
    monkeypatch.setenv("CLAUDE_SESSION_DIRS", str(sessions))
    def call(args):
        r = subprocess.run(["bash", "-c", f"source {SCRIPT}; pane_state {args}"], capture_output=True, text=True)
        return r.stdout.strip()
    assert call("%1") == "working"
    assert call("%1 ''") == "idle"  # explicit empty status is used as given


def test_malformed_session_file_does_not_hide_valid_one(fake_tmux, tmp_path, monkeypatch):
    make_pane(fake_tmux, state="done")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "100.json").write_text('{"pid": 100, "procStart": "x", "tmux": "orch-a:@1.%2", "sta')
    (fake_tmux / "lstart-666").write_text("Fri Dec 11 13:29:47 2026\n")
    (sessions / "666.json").write_text(json.dumps(
        {"pid": 666, "procStart": "Fri Dec 11 13:29:47 2026", "tmux": "orch-a:@1.%1", "status": "busy"}))
    monkeypatch.setenv("CLAUDE_SESSION_DIRS", str(sessions))
    assert run_pane_state("%1") == "%1\tworking"
