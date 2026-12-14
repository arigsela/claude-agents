"""The shell session on a private tmux server: created once, tabs listed, added and selected."""
import pytest

from board import shell
from board.term import TermError


@pytest.fixture
def t(isolated_tmux):
    isolated_tmux.run("set", "-g", "default-shell", "/bin/sh")  # never the real login shell inside tests
    isolated_tmux.run("set", "-g", "default-command", "exec sleep 30")
    return isolated_tmux


async def test_session_is_created_once_in_the_folder_without_a_status_line(t, tmp_path):
    work = tmp_path / "work #H dir"  # tmux format-expands -c: #H would become the host name
    work.mkdir()
    assert await shell.tabs() == []
    assert await shell.ensure_session(str(work)) is True
    assert await shell.ensure_session(str(tmp_path)) is False
    assert t.run("display", "-p", "-t", f"={shell.SESSION}:", "#{pane_start_path}").strip() == str(work)
    assert t.run("show-options", "-t", f"={shell.SESSION}:", "status").strip() == "status off"
    assert t.run("show-options", "-g", "status").strip() != "status off"  # only this session's


async def test_tabs_new_and_select(t, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    await shell.ensure_session(str(a))
    await shell.new_tab(str(b))
    tabs = await shell.tabs()
    assert [(x["active"], x["command"]) for x in tabs] == [(False, "sleep"), (True, "sleep")]
    assert all(set(x) == {"id", "active", "folder", "command"} for x in tabs)
    assert t.run("display", "-p", "-t", tabs[1]["id"], "#{pane_start_path}").strip() == str(b)
    await shell.select_tab(tabs[0]["id"])
    assert [x["active"] for x in await shell.tabs()] == [True, False]


async def test_select_refuses_windows_of_other_sessions_and_bad_ids(t, tmp_path):
    await shell.ensure_session(str(tmp_path))
    other = t.run("display", "-p", "-t", "=t:", "#{window_id}").strip()
    for bad in (other, "@999", "=t:", "%1", "", None, 5):
        with pytest.raises(TermError):
            await shell.select_tab(bad)
    assert t.run("display", "-p", "-t", "=t:", "#{window_active}").strip() == "1"


async def test_new_tab_stops_at_the_limit(t, tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "TABS_MAX", 2)
    await shell.ensure_session(str(tmp_path))
    await shell.new_tab(str(tmp_path))
    with pytest.raises(TermError):
        await shell.new_tab(str(tmp_path))
    assert len(await shell.tabs()) == 2
