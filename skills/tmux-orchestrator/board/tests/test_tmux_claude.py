"""tmux-claude: opens in the board when it runs, today's attach otherwise. Private tmux, no real Claude, no tty."""
import os
import shutil
import stat
import subprocess

import pytest

from conftest import SCRIPTS

SCRIPT = SCRIPTS / "tmux-claude.sh"
REAL_TMUX = shutil.which("tmux")


@pytest.fixture
def env(isolated_tmux, tmp_path):
    """Env with a tmux wrapper that logs attach/switch-client (no tty) and passes the rest to the private server."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    wrapper = bindir / "tmux"
    wrapper.write_text(
        '#!/bin/bash\n'
        'case "$1" in\n'
        f'  attach|switch-client) echo "$*" >> "{tmp_path}/tmux.log"; exit 0 ;;\n'
        'esac\n'
        f'exec "{REAL_TMUX}" "$@"\n'
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    e = dict(isolated_tmux.env)
    e["PATH"] = f"{bindir}{os.pathsep}{e['PATH']}"
    e["TMUX_CLAUDE_CMD"] = "sleep 30"
    e["STUB_LOG"] = str(tmp_path / "board.log")
    e["TMUX_CLAUDE_BOARD"] = str(tmp_path / "board.sh")
    e["_tmp"] = str(tmp_path)
    return e


def stub_board(env, ping_ok=True, open_ok=True):
    p = env["TMUX_CLAUDE_BOARD"]
    with open(p, "w") as f:
        f.write(
            '#!/bin/bash\n'
            'echo "$*" >> "$STUB_LOG"\n'
            f'[ "$1" = ping ] && exit {0 if ping_ok else 1}\n'
            f'[ "$1" = open ] && exit {0 if open_ok else 1}\n'
            'exit 0\n'
        )


def run(shell, env, *args):
    r = subprocess.run(
        [shell, "-c", f'source "{SCRIPT}"; tmux-claude "$@"', "x", *args],
        env=env, capture_output=True, text=True, cwd=env["_tmp"], timeout=30,
    )
    return r


def read(env, name):
    p = os.path.join(env["_tmp"], name)
    if not os.path.exists(p):
        return ""
    with open(p) as f:
        return f.read()


def has_session(env, name):
    return subprocess.run([REAL_TMUX, "has-session", "-t", f"={name}"], env=env, capture_output=True).returncode == 0


SHELLS = ["bash", "zsh"]


@pytest.mark.parametrize("shell", SHELLS)
def test_board_running_opens_in_board(shell, env):
    stub_board(env)
    r = run(shell, env, "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert "tmux-claude: opened 'orch-a' in the board" in r.stdout
    assert has_session(env, "orch-a")
    assert read(env, "board.log").splitlines() == ["ping", "open orch-a"]
    assert read(env, "tmux.log") == ""


@pytest.mark.parametrize("shell", SHELLS)
def test_board_running_existing_session_opens_in_board(shell, env):
    stub_board(env, ping_ok=False)
    run(shell, env, "orch-a", env["_tmp"])
    stub_board(env)
    open(env["STUB_LOG"], "w").close()
    r = run(shell, env, "orch-a")
    assert r.returncode == 0, r.stderr
    assert "tmux-claude: opened 'orch-a' in the board" in r.stdout
    assert read(env, "board.log").splitlines() == ["ping", "open orch-a"]
    assert read(env, "tmux.log").count("attach") == 1  # only the first (board-down) run attached


@pytest.mark.parametrize("shell", SHELLS)
def test_board_down_attaches(shell, env):
    stub_board(env, ping_ok=False)
    r = run(shell, env, "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert "in the board" not in r.stdout
    assert has_session(env, "orch-a")
    assert read(env, "tmux.log").strip() == "attach -t =orch-a"
    assert "open" not in read(env, "board.log")


@pytest.mark.parametrize("shell", SHELLS)
def test_board_missing_attaches_silently(shell, env):
    # no stub file written: board.sh is missing
    r = run(shell, env, "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    assert read(env, "tmux.log").strip() == "attach -t =orch-a"


@pytest.mark.parametrize("shell", SHELLS)
def test_attach_flag_skips_board(shell, env):
    stub_board(env)
    r = run(shell, env, "--attach", "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert has_session(env, "orch-a")
    assert read(env, "board.log") == ""
    assert read(env, "tmux.log").strip() == "attach -t =orch-a"


@pytest.mark.parametrize("shell", SHELLS)
def test_inside_tmux_switches_client_when_board_down(shell, env):
    stub_board(env, ping_ok=False)
    env["TMUX"] = f'{env["TMUX_TMPDIR"]}/tmux-{os.getuid()}/default,1,0'
    r = run(shell, env, "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert read(env, "tmux.log").strip() == "switch-client -t =orch-a"


@pytest.mark.parametrize("shell", SHELLS)
def test_inside_tmux_board_running_does_not_switch(shell, env):
    stub_board(env)
    env["TMUX"] = f'{env["TMUX_TMPDIR"]}/tmux-{os.getuid()}/default,1,0'
    r = run(shell, env, "orch-a", env["_tmp"])
    assert "opened 'orch-a' in the board" in r.stdout
    assert read(env, "tmux.log") == ""


@pytest.mark.parametrize("shell", SHELLS)
def test_open_failure_falls_back_to_attach(shell, env):
    stub_board(env, open_ok=False)
    r = run(shell, env, "orch-a", env["_tmp"])
    assert r.returncode == 0, r.stderr
    assert "opened 'orch-a' in the board" not in r.stdout
    assert "tmux-claude: the board couldn't open 'orch-a', attaching here" in r.stdout
    assert read(env, "tmux.log").strip() == "attach -t =orch-a"


@pytest.mark.parametrize("shell", SHELLS)
def test_session_naming_and_prompt_unchanged(shell, env):
    stub_board(env, ping_ok=False)
    run(shell, env, "orch-a", env["_tmp"], "hello world")
    cmd = subprocess.run([REAL_TMUX, "list-panes", "-t", "=orch-a", "-F", "#{pane_start_command}"],
                         env=env, capture_output=True, text=True).stdout
    assert "sleep 30 -n orch-a hello" in cmd and "world; exec" in cmd


@pytest.mark.parametrize("shell", SHELLS)
def test_bad_repo_fails_before_board(shell, env):
    stub_board(env)
    r = run(shell, env, "orch-a", "no-such-dir-xyz")
    assert r.returncode == 1
    assert "no directory" in r.stderr
    assert read(env, "board.log") == ""
    assert not has_session(env, "orch-a")


@pytest.mark.parametrize("shell", SHELLS)
def test_usage_names_attach(shell, env):
    r = run(shell, env, "--help")
    assert r.returncode == 0
    assert "usage: tmux-claude [--attach] <session> [repo] [prompt]" in r.stdout


def tmux_claude_mark(env, name):
    return subprocess.run([REAL_TMUX, "show-options", "-v", "-t", f"={name}:", "@tmux_claude"], env=env,
                          capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("shell", SHELLS)
def test_new_session_is_marked_for_the_board(shell, env):
    stub_board(env, ping_ok=False)
    subprocess.run([REAL_TMUX, "new-session", "-d", "-s", "mine"], env=env, check=True)
    run(shell, env, "orch-a", env["_tmp"])
    assert tmux_claude_mark(env, "orch-a") == "1"
    run(shell, env, "mine")  # an existing session is reattached as-is: never marked
    assert tmux_claude_mark(env, "mine") == ""
