import shutil
from pathlib import Path

import pytest

from board.config import profiles, state_dir
from board.sessions import parse_tmux_field, proc_start_utc, read_live_sessions

FIX = Path(__file__).parent / "fixtures"
STARTS = {28020: "Fri Dec 11 13:29:47 2026", 1121: "Fri Dec 11 07:00:00 2026", 4242: "Fri Dec 11 10:00:00 2026"}


@pytest.fixture(autouse=True)
def _no_state_env(monkeypatch):
    monkeypatch.delenv("BOARD_STATE_DIR", raising=False)


@pytest.fixture
def tmp_home(tmp_path):
    shutil.copytree(FIX / "sessions/claude", tmp_path / ".claude/sessions")
    shutil.copytree(FIX / "sessions/client", tmp_path / ".claude-client/sessions")
    (tmp_path / ".claude/board").mkdir()
    shutil.copy(FIX / "profiles.json", tmp_path / ".claude/board/profiles.json")
    return tmp_path


def starts(table):
    return lambda pid: table.get(pid)


def test_parse_tmux_field():
    assert parse_tmux_field("orch-a:@3.%6") == ("orch-a", "%6")
    assert parse_tmux_field("") is None
    assert parse_tmux_field("garbage") is None


def test_live_only_when_start_matches(tmp_home):
    live = read_live_sessions(profiles(tmp_home), proc_start=starts(STARTS))
    assert sorted(s.pid for s in live if s.profile == "claude") == [28020]


def test_fields(tmp_home):
    s = next(s for s in read_live_sessions(profiles(tmp_home), proc_start=starts(STARTS)) if s.pid == 28020)
    assert (s.name, s.cwd, s.status, s.tmux_session, s.pane_id, s.status_updated_ms) == (
        "orch-a", "/work/proj", "busy", "orch-a", "%6", 1781000005000)


def test_extra_profile_from_config_and_outside_tmux(tmp_home):
    live = read_live_sessions(profiles(tmp_home), proc_start=starts(STARTS))
    assert {s.profile for s in live} == {"claude", "client"}
    c = next(s for s in live if s.profile == "client")
    assert c.tmux_session is None and c.pane_id is None


def test_missing_profiles_json_means_claude_only(tmp_home):
    (tmp_home / ".claude/board/profiles.json").unlink()
    ps = profiles(tmp_home)
    assert [p.name for p in ps] == ["claude"]
    live = read_live_sessions(ps, proc_start=starts(STARTS))
    assert {s.profile for s in live} == {"claude"}


def test_bad_json_skipped(tmp_home, caplog):
    (tmp_home / ".claude/board/profiles.json").write_text("{secret-ish not json")
    with caplog.at_level("WARNING"):
        assert [p.name for p in profiles(tmp_home)] == ["claude"]
    assert "secret-ish" not in caplog.text and caplog.records


def test_not_a_list_skipped(tmp_home, caplog):
    (tmp_home / ".claude/board/profiles.json").write_text('{"name": "x"}')
    with caplog.at_level("WARNING"):
        assert [p.name for p in profiles(tmp_home)] == ["claude"]
    assert len(caplog.records) == 1


def test_bad_entries_and_builtin_name_skipped(tmp_home, caplog):
    (tmp_home / ".claude/board/profiles.json").write_text(
        '[{"name": "a", "home": "~/h"}, {"name": "claude", "home": "~/x", "claude_cmd": "c"},'
        ' {"name": "ok", "home": "~/h2", "claude_cmd": "/bin/c"}]')
    with caplog.at_level("WARNING"):
        ps = profiles(tmp_home)
    assert [(p.name, p.home) for p in ps] == [("claude", tmp_home / ".claude"), ("ok", tmp_home / "h2")]
    assert len(caplog.records) == 2


def test_tilde_home_expanded(tmp_home):
    p = profiles(tmp_home)[1]
    assert (p.name, p.home, p.claude_cmd) == ("client", tmp_home / ".claude-client", "/opt/bin/claude-client")


def test_state_dir_env(monkeypatch, tmp_path):
    assert state_dir(tmp_path) == tmp_path / ".claude/board"
    monkeypatch.setenv("BOARD_STATE_DIR", "")
    assert state_dir(tmp_path) == tmp_path / ".claude/board"
    monkeypatch.setenv("BOARD_STATE_DIR", str(tmp_path / "s"))
    assert state_dir(tmp_path) == tmp_path / "s"
    (tmp_path / "s").mkdir()
    (tmp_path / "s/profiles.json").write_text('[{"name": "z", "home": "~/z", "claude_cmd": "c"}]')
    assert [p.name for p in profiles(tmp_path)] == ["claude", "z"]


def test_proc_start_utc():
    import os
    out = proc_start_utc(os.getpid())
    assert out and out == out.strip() and "20" in out
    assert proc_start_utc(2**22 + 12345) is None


def slow_bin(tmp_path, name):
    """A fake binary that hangs; exec, so the timeout's kill reaches the sleeping process itself."""
    d = tmp_path / "slowbin"
    d.mkdir(exist_ok=True)
    (d / name).write_text("#!/bin/bash\nexec sleep 5\n")
    (d / name).chmod(0o755)
    return d


def test_proc_start_utc_times_out(monkeypatch, tmp_path):
    import os
    import time

    from board import sessions
    monkeypatch.setenv("PATH", f"{slow_bin(tmp_path, 'ps')}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(sessions, "TIMEOUT", 0.3)
    t0 = time.monotonic()
    assert proc_start_utc(os.getpid()) is None
    assert time.monotonic() - t0 < 3
