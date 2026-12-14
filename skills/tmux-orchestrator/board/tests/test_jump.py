"""jump.py: find the app an outside-tmux Claude runs in and bring it forward. Never runs osascript or open."""
import json
import subprocess

import pytest

from board import jump as jumpmod
from board.jump import Host, JumpError, find_host, jump, vscode_folder

GHOSTTY = "/Applications/Ghostty.app"
VSCODE = "/Applications/Visual Studio Code.app"

# Real `ps -axo pid=,ppid=,tty=,comm=` shapes, seen 2026-12-13.
PS = """\
    1     0 ??       /sbin/launchd
  770     1 ??       /Applications/Ghostty.app/Contents/MacOS/ghostty
  898   770 ttys014  /usr/bin/login
  996   898 ttys014  -/bin/zsh
39522   996 ttys014  claude
17619     1 ??       /Applications/Visual Studio Code.app/Contents/MacOS/Code
18601 17619 ??       /Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper.app/Contents/MacOS/Code Helper
18638 18601 ttys021  /bin/zsh
23463 18638 ttys021  claude
 5000     1 ??       tmux
 5001  5000 ttys030  -zsh
 5002  5001 ttys030  claude
  600     1 ??       /System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal
  601   600 ttys040  /usr/bin/login
  602   601 ttys040  claude
  700     1 ??       /Applications/Ghostty.app/Contents/MacOS/ghostty
  701   700 ??       claude
"""


class FakeRun:
    """Stands in for subprocess.run: answers ps from PS, records every other call."""

    def __init__(self, ps=PS, osascript=None):
        self.ps = ps
        self.osascript = osascript or (lambda argv: subprocess.CompletedProcess(argv, 0, "found\n", ""))
        self.calls = []

    def __call__(self, argv, **kw):
        assert kw.get("timeout"), "every call has a timeout"
        if argv[0] == "ps":
            return subprocess.CompletedProcess(argv, 0, self.ps, "")
        self.calls.append(argv)
        if argv[0] == "osascript":
            return self.osascript(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_find_host_ghostty_through_login_and_shell():
    assert find_host(39522, FakeRun()) == Host(GHOSTTY, "/dev/ttys014")


def test_find_host_takes_the_outermost_bundle():
    assert find_host(23463, FakeRun()) == Host(VSCODE, "/dev/ttys021")


def test_find_host_none_without_an_app_or_process():
    assert find_host(5002, FakeRun()) is None   # under a tmux server the board does not know
    assert find_host(424242, FakeRun()) is None  # gone


def test_find_host_no_tty():
    assert find_host(701, FakeRun()) == Host(GHOSTTY, None)


def test_find_host_survives_a_parent_loop_and_junk_lines():
    ps = "  10    11 ttys001  claude\n  11    10 ttys001  zsh\nnot a line\n  x  y z w\n"
    assert find_host(10, FakeRun(ps=ps)) is None


def test_jump_ghostty_focuses_the_tab_by_tty_passed_as_an_argument():
    run = FakeRun()
    assert jump(39522, "/w", run) == "Opened its Ghostty tab."
    [argv] = run.calls
    assert argv[0] == "osascript" and argv[-1] == "/dev/ttys014"
    script = argv[argv.index("-e") + 1]
    assert "ttys014" not in script  # the tty is data, never script text
    assert 'tell application "Ghostty"' in script and "focus" in script


def test_jump_ghostty_tab_missing_brings_ghostty_forward():
    run = FakeRun(osascript=lambda argv: subprocess.CompletedProcess(argv, 0, "missing\n", ""))
    assert jump(39522, "/w", run) == "Brought Ghostty forward: its tab was not found."
    assert run.calls[-1] == ["open", "-a", GHOSTTY]


def test_jump_ghostty_not_allowed_says_where_to_allow_it():
    err = "execution error: Not authorized to send Apple events to Ghostty. (-1743)"
    run = FakeRun(osascript=lambda argv: subprocess.CompletedProcess(argv, 1, "", err))
    with pytest.raises(JumpError, match="Automation"):
        jump(39522, "/w", run)
    assert [c[0] for c in run.calls] == ["osascript"]


def test_jump_ghostty_prompt_unanswered_times_out_cleanly():
    def slow(argv):
        raise subprocess.TimeoutExpired(argv, jumpmod.TIMEOUT)
    with pytest.raises(JumpError, match="did not answer"):
        jump(39522, "/w", FakeRun(osascript=slow))


def test_jump_ghostty_without_tty_skips_osascript():
    run = FakeRun()
    assert jump(701, "/w", run) == "Brought Ghostty forward: its tab was not found."
    assert run.calls == [["open", "-a", GHOSTTY]]


def test_jump_ghostty_odd_tty_is_never_passed_on():
    ps = "  770     1 ??       /Applications/Ghostty.app/Contents/MacOS/ghostty\n  9   770 ttys1;x  claude\n"
    run = FakeRun(ps=ps)
    jump(9, "/w", run)
    assert run.calls == [["open", "-a", GHOSTTY]]


def storage(tmp_path, windows):
    d = tmp_path / "Library/Application Support/Code/User/globalStorage"
    d.mkdir(parents=True)
    (d / "storage.json").write_text(json.dumps({"windowsState": windows}))
    return d / "storage.json"


def test_vscode_folder_picks_the_deepest_open_folder(tmp_path):
    f = storage(tmp_path, {
        "lastActiveWindow": {"folder": "file:///src/proj-b"},
        "openedWindows": [{"folder": "file:///src"}, {"folder": "file:///src/my%20proj/"},
                          {"workspaceIdentifier": {"id": "x"}}, {"folder": "vscode-remote://ssh/x"}, "junk"],
    })
    assert vscode_folder("/src/my proj", f) == "/src/my proj"
    assert vscode_folder("/src/my proj/sub", f) == "/src/my proj"
    assert vscode_folder("/src/other", f) == "/src"
    assert vscode_folder("/srcx", f) is None
    assert vscode_folder("/elsewhere", f) is None


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"windowsState": 3}',
                                  '{"windowsState": {"openedWindows": 3}}'])
def test_vscode_folder_bad_file_is_none(tmp_path, text):
    f = tmp_path / "storage.json"
    f.write_text(text)
    assert vscode_folder("/x", f) is None
    assert vscode_folder("/x", tmp_path / "missing.json") is None


def test_jump_vscode_opens_the_window_for_its_folder(tmp_path):
    storage(tmp_path, {"openedWindows": [{"folder": "file:///src/proj-a"}]})
    run = FakeRun()
    msg = jump(23463, "/src/proj-a", run, home=tmp_path)
    assert msg == "Brought its Visual Studio Code window forward: pick its terminal tab there."
    assert run.calls == [["open", "-a", VSCODE, "/src/proj-a"]]


def test_jump_vscode_without_a_matching_window_brings_the_app_forward(tmp_path):
    storage(tmp_path, {"openedWindows": [{"folder": "file:///src/proj-b"}]})
    run = FakeRun()
    msg = jump(23463, "/src/proj-a", run, home=tmp_path)
    assert msg == "Brought Visual Studio Code forward: its window was not found."
    assert run.calls == [["open", "-a", VSCODE]]


def test_jump_other_app_brings_it_forward(tmp_path):
    run = FakeRun()
    assert jump(602, "/w", run, home=tmp_path) == "Brought Terminal forward."
    assert run.calls == [["open", "-a", "/System/Applications/Utilities/Terminal.app"]]


def test_jump_unknown_host_raises():
    run = FakeRun()
    with pytest.raises(JumpError, match="Can't tell which app"):
        jump(5002, "/w", run)
    assert run.calls == []


def test_jump_open_failure_raises():
    class Failing(FakeRun):
        def __call__(self, argv, **kw):
            if argv[0] == "open":
                return subprocess.CompletedProcess(argv, 1, "", "nope")
            return super().__call__(argv, **kw)
    with pytest.raises(JumpError, match="Could not bring Terminal forward"):
        jump(602, "/w", Failing())
