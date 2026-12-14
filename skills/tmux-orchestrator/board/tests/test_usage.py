"""usage.py: plan usage per profile, from the status-line files Claude Code feeds the claude-console handler."""
import json
import os

from board.sessions import LiveSession
from board.usage import UsageStore

NOW = 1_797_000_000


def live(sid, profile):
    return LiveSession(1, sid, "n", "/w", "idle", profile, None, None, 0)


def write(ipc, name, sid, limits, mtime=None):
    f = ipc / name
    f.write_text(json.dumps({"session_id": sid, "cwd": "/private/should-not-matter", "rate_limits": limits}))
    if mtime is not None:
        os.utime(f, (mtime, mtime))
    return f


def store(tmp_path):
    ipc = tmp_path / "ipc"
    ipc.mkdir(mode=0o700)
    return ipc, UsageStore(tmp_path / "state" / "usage.json", ipc)


def test_reads_limits_per_profile_by_session(tmp_path):
    ipc, st = store(tmp_path)
    write(ipc, "shared.json", "s1", {"seven_day": {"used_percentage": 42, "resets_at": NOW + 3600},
                                     "five_hour": {"used_percentage": 17.6, "resets_at": NOW + 600}})
    st.update([live("s1", "claude"), live("s2", "client")], NOW)
    assert st.snapshot(NOW) == {"claude": {"seven_day": {"used": 42, "resets_at": NOW + 3600, "seen": NOW},
                                           "five_hour": {"used": 18, "resets_at": NOW + 600, "seen": NOW}}}


def test_keeps_each_profile_when_the_shared_file_changes_hands(tmp_path):
    ipc, st = store(tmp_path)
    f = write(ipc, "shared.json", "s1", {"seven_day": {"used_percentage": 42, "resets_at": NOW + 3600}}, NOW - 10)
    st.update([live("s1", "claude"), live("s2", "client")], NOW)
    write(ipc, f.name, "s2", {"seven_day": {"used_percentage": 7, "resets_at": NOW + 7200}}, NOW - 5)
    st.update([live("s1", "claude"), live("s2", "client")], NOW + 1)
    snap = st.snapshot(NOW + 1)
    assert snap["claude"]["seven_day"]["used"] == 42 and snap["client"]["seven_day"]["used"] == 7


def test_unknown_session_and_bad_values_are_skipped(tmp_path):
    ipc, st = store(tmp_path)
    write(ipc, "a.json", "stranger", {"seven_day": {"used_percentage": 50, "resets_at": NOW + 1}})
    write(ipc, "b.json", "s1", {"seven_day": {"used_percentage": "50", "resets_at": NOW + 1},
                                "five_hour": {"used_percentage": 500, "resets_at": NOW + 1},
                                "other": {"used_percentage": 5, "resets_at": NOW + 1}})
    (ipc / "c.json").write_text("not json")
    (ipc / "d.json").write_text("[]")
    st.update([live("s1", "claude")], NOW)
    assert st.snapshot(NOW) == {}


def test_a_window_past_its_reset_drops_out(tmp_path):
    ipc, st = store(tmp_path)
    write(ipc, "shared.json", "s1", {"seven_day": {"used_percentage": 42, "resets_at": NOW + 60}})
    st.update([live("s1", "claude")], NOW)
    assert st.snapshot(NOW + 61) == {}


def test_survives_a_restart(tmp_path):
    ipc, st = store(tmp_path)
    write(ipc, "shared.json", "s1", {"seven_day": {"used_percentage": 42, "resets_at": NOW + 3600}})
    st.update([live("s1", "claude")], NOW)
    again = UsageStore(tmp_path / "state" / "usage.json", ipc)
    assert again.snapshot(NOW)["claude"]["seven_day"]["used"] == 42


def test_missing_folder_or_one_owned_by_someone_else_reads_nothing(tmp_path, monkeypatch):
    st = UsageStore(tmp_path / "usage.json", tmp_path / "missing")
    st.update([live("s1", "claude")], NOW)
    assert st.snapshot(NOW) == {}
    ipc, st = store(tmp_path)
    write(ipc, "shared.json", "s1", {"seven_day": {"used_percentage": 42, "resets_at": NOW + 3600}})
    monkeypatch.setattr(os, "getuid", lambda: os.stat(ipc).st_uid + 1)
    st.update([live("s1", "claude")], NOW)
    assert st.snapshot(NOW) == {}


def test_bad_saved_file_starts_empty(tmp_path):
    (tmp_path / "usage.json").write_text('{"claude": "x"}')
    assert UsageStore(tmp_path / "usage.json", tmp_path / "ipc").snapshot(NOW) == {}
