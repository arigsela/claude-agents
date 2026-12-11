import builtins
import os
import shlex
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from board import ended
from board.config import Profile
from board.ended import Ended, agent_command, ended_today, orchestrator_command, tmux_safe_name

FIX = Path(__file__).parent / "fixtures/projects"
NOW = datetime(2026, 12, 11, 15, 0, 0)
MIDNIGHT = NOW.replace(hour=0).timestamp()
HOUR = 3600.0
# file -> seconds after local midnight (negative = yesterday)
MTIMES = {
    "id-orch": 10 * HOUR, "id-agent": 9 * HOUR, "live-id": 8 * HOUR, "id-head": 7 * HOUR,
    "id-folder": 6 * HOUR, "id-noentry": 5 * HOUR, "id-bad": 4 * HOUR, "id-old": -HOUR,
    "id-client": 3 * HOUR, "id-nocwd": 1 * HOUR, "id-nested": 2 * HOUR,
}


@pytest.fixture
def projects(tmp_path):
    shutil.copytree(FIX, tmp_path / "projects")
    for f in (tmp_path / "projects").rglob("*.jsonl"):
        t = MIDNIGHT + MTIMES[f.stem]
        os.utime(f, (t, t))
    return tmp_path


@pytest.fixture
def P(projects):
    # base home holds projects/-tmp-work-orch-a; the client profile holds -tmp-work-client
    client = projects / "client-home"
    (client / "projects").mkdir(parents=True)
    shutil.move(str(projects / "projects/-tmp-work-client"), client / "projects")
    cmd = str(projects / "bin/claude-client")
    return [Profile("claude", projects, "claude"), Profile("client", client, cmd)]


def titles(es):
    return [e.title for e in es]


def test_today_only_and_not_live(P):
    assert titles(ended_today(P, {"live-id"}, NOW)) == ["orch-a", "orch-a-agent1", "folder-x", "client-job"]


def test_headless_excluded(P):
    assert "headless" not in titles(ended_today(P, set(), NOW))


def test_headless_entrypoint_value_is_sdk_cli():
    # pinned from a real `claude -p` run: headless transcripts carry entrypoint "sdk-cli"
    assert '"entrypoint":"sdk-cli"' in (FIX / "-tmp-work-orch-a/id-head.jsonl").read_text()


def test_excluded_old_nested_noentry_bad(P):
    t = titles(ended_today(P, set(), NOW))
    assert not {"orch-old", "orch-nested", "noentry-title"} & set(t)
    assert "id-bad" not in {e.session_id for e in ended_today(P, set(), NOW)}


def test_title_falls_back_to_folder(P):
    e = next(e for e in ended_today(P, set(), NOW) if e.session_id == "id-folder")
    assert e.title == "folder-x" and e.cwd == "/tmp/work/folder-x"


def test_newest_first_and_mtime(P):
    es = ended_today(P, set(), NOW)
    assert [e.ended_at for e in es] == sorted((e.ended_at for e in es), reverse=True)
    assert es[0].ended_at == MIDNIGHT + 10 * HOUR


def test_midnight_boundary(P, projects):
    f = projects / "projects/-tmp-work-orch-a/id-old.jsonl"
    os.utime(f, (MIDNIGHT, MIDNIGHT))
    assert "orch-old" in titles(ended_today(P, set(), NOW))
    os.utime(f, (MIDNIGHT - 1, MIDNIGHT - 1))
    ended._cache.clear()
    assert "orch-old" not in titles(ended_today(P, set(), NOW))


def test_roles(P):
    roles = {e.title: e.role for e in ended_today(P, set(), NOW)}
    assert roles["orch-a-agent1"] == "agent" and roles["orch-a"] == "orchestrator"


def test_role_agent_when_parent_only_live(P, projects):
    (projects / "projects/-tmp-work-orch-a/id-orch.jsonl").unlink()
    es = lambda **k: {e.title: e.role for e in ended_today(P, set(), NOW, **k)}
    assert es()["orch-a-agent1"] == "orchestrator"
    assert es(live_titles=["orch-a"])["orch-a-agent1"] == "agent"


def test_commands_by_role(P):
    by = {e.title: e for e in ended_today(P, set(), NOW)}
    assert by["orch-a"].command.startswith("TMUX_CLAUDE_CMD='claude --resume id-orch' tmux-claude orch-a ")
    assert by["orch-a-agent1"].command == "cd /tmp/work/orch-a && claude --resume id-agent"


def test_extra_profile_uses_its_command(P, projects):
    e = next(e for e in ended_today(P, set(), NOW) if e.profile == "client")
    assert f"{projects}/bin/claude-client --resume id-client" in e.command


def test_unreadable_file_skipped(P, monkeypatch):
    real = builtins.open

    def boom(p, *a, **k):
        if str(p).endswith("id-orch.jsonl"):
            raise PermissionError
        return real(p, *a, **k)

    monkeypatch.setattr(builtins, "open", boom)
    assert "orch-a" not in titles(ended_today(P, set(), NOW))


def test_cache_by_mtime(P, monkeypatch):
    ended_today(P, set(), NOW)
    monkeypatch.setattr(builtins, "open", lambda *a, **k: pytest.fail("reopened"))
    assert titles(ended_today(P, set(), NOW))


def test_no_message_text_returned(P):
    assert "not parsed" not in repr(ended_today(P, set(), NOW))


def test_odd_titles_quoted():
    assert tmux_safe_name("Weekly report: draft v2.1") == "Weekly-report-draft-v2-1"
    assert tmux_safe_name("::") == "resumed" and tmux_safe_name("-a--b-") == "a-b"
    cmd = orchestrator_command(Ended("id1", "claude", "it's: a.b", "/tmp/a b", 0, "orchestrator", ""), "claude")
    assert shlex.split(cmd)[-1] == "/tmp/a b" and "it-s-a-b" in cmd


def test_commands_do_not_execute_when_pasted():
    cwd = "/tmp/a b's $(touch pwned)"
    e = Ended("id$(x)", "claude", "t $(touch pwned) 'q'", cwd, 0, "orchestrator", "")
    parts = shlex.split(orchestrator_command(e, "/p q/claude"))
    assert parts[0] == "TMUX_CLAUDE_CMD='/p q/claude' --resume 'id$(x)'"
    assert parts[1] == "tmux-claude" and parts[-1] == cwd and len(parts) == 4
    parts = shlex.split(agent_command(e, "/p q/claude", None, None))
    assert parts == ["cd", cwd, "&&", "/p q/claude", "--resume", "id$(x)"]


def test_spaced_claude_cmd_survives_two_shell_levels():
    e = Ended("id-1", "claude", "t", "/tmp/x", 0, "orchestrator", "")
    parts = shlex.split(orchestrator_command(e, "/p q/claude"))
    value = parts[0].split("=", 1)[1]
    assert shlex.split(value) == ["/p q/claude", "--resume", "id-1"]


def test_no_cwd_skipped_even_with_title(P):
    assert "nocwd-title" not in titles(ended_today(P, set(), NOW))


def test_agent_command_with_pane():
    e = Ended("id1", "claude", "t", "/tmp/x", 0, "agent", "")
    cmd = agent_command(e, "claude", "%6", "agent1")
    assert cmd == f"ORCH_PANE=%6 bash {Path.home()}/.claude/skills/tmux-orchestrator/scripts/agents.sh restart agent1"
