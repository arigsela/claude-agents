"""board.sh against a real server on port 18492, an isolated tmux and a temp state dir.
launchctl and uv are fakes on PATH: nothing here touches launchd or ~/Library/LaunchAgents."""
import asyncio
import os
import plistlib
import subprocess
import time
from pathlib import Path

import aiohttp
import pytest

BOARD_DIR = Path(__file__).resolve().parents[1]
BOARD_SH = BOARD_DIR / "board.sh"
PORT = 18492

FAKE_LAUNCHCTL = """#!/bin/bash
echo "$@" >>"$FAKE_LAUNCHCTL_LOG"
if [ "$1" = print ] && [ -n "${FAKE_LAUNCHD_LOADED:-}" ]; then exit 0; fi
[ "$1" = print ] && exit 113
exit 0
"""
FAKE_UV = """#!/bin/bash
if [ "$1" = sync ]; then echo "$@" >>"$FAKE_UV_LOG"; exit 0; fi
exec "$REAL_UV" "$@"
"""


@pytest.fixture
def env(tmp_path, isolated_tmux, monkeypatch):
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    real_uv = subprocess.run(["bash", "-c", "command -v uv"], capture_output=True, text=True).stdout.strip()
    for name, body in (("launchctl", FAKE_LAUNCHCTL), ("uv", FAKE_UV)):
        (fakebin / name).write_text(body)
        (fakebin / name).chmod(0o755)
    (fakebin / "claude").write_text("#!/bin/bash\n")
    (fakebin / "claude").chmod(0o755)
    state = tmp_path / "state"
    e = {
        **isolated_tmux.env,
        "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
        "BOARD_PORT": str(PORT),
        "BOARD_STATE_DIR": str(state),
        "BOARD_NO_WINDOW": "1",
        "BOARD_WAIT_SECS": "15",
        "LAUNCH_AGENTS_DIR": str(tmp_path / "LaunchAgents"),
        "FAKE_LAUNCHCTL_LOG": str(tmp_path / "launchctl.log"),
        "FAKE_UV_LOG": str(tmp_path / "uv.log"),
        "REAL_UV": real_uv,
    }
    yield e
    pidfile = state / "board.pid"
    if pidfile.exists():  # teardown even when the test failed
        pid = int(pidfile.read_text() or 0)
        subprocess.run(["pkill", "-TERM", "-P", str(pid)], capture_output=True)
        subprocess.run(["kill", "-TERM", str(pid)], capture_output=True)
        for _ in range(50):
            if subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0:
                break
            time.sleep(0.1)
        subprocess.run(["kill", "-KILL", str(pid)], capture_output=True)
    subprocess.run(["pkill", "-f", f"python -m board --port {PORT}"], capture_output=True)


def run(env, *args, **kw):
    return subprocess.run(["/bin/bash", str(BOARD_SH), *args], env=env, capture_output=True, text=True, **kw)


def test_ping_fails_when_stopped(env):
    assert run(env, "ping").returncode != 0


def test_status_and_stop_when_nothing_runs(env):
    assert run(env, "status").stdout.strip() == "stopped"
    r = run(env, "stop")
    assert r.returncode == 0 and r.stdout.strip() == "stopped"


def test_start_ping_stop(env):
    r = run(env, "start")
    assert r.returncode == 0, r.stderr
    p = run(env, "ping")
    assert p.returncode == 0 and p.stdout.strip() == "ok"
    s = run(env, "status")
    assert s.stdout.startswith("running (pid ")
    token = Path(env["BOARD_STATE_DIR"], "token")
    assert token.exists() and token.stat().st_mode & 0o777 == 0o600
    assert run(env, "start").returncode == 0  # already up: no second server
    assert run(env, "stop").stdout.strip() == "stopped"
    assert run(env, "ping").returncode != 0
    assert run(env, "status").stdout.strip() == "stopped"
    assert not Path(env["BOARD_STATE_DIR"], "board.pid").exists()
    token_text = token.read_text().strip()
    log = Path(env["BOARD_STATE_DIR"], "board.log").read_text()
    assert token_text not in log


def test_stop_refuses_when_launchd_manages_it(env):
    r = subprocess.run(["/bin/bash", str(BOARD_SH), "stop"], env={**env, "FAKE_LAUNCHD_LOADED": "1"},
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert "managed by launchd: run board.sh uninstall" in r.stderr + r.stdout
    s = subprocess.run(["/bin/bash", str(BOARD_SH), "status"], env={**env, "FAKE_LAUNCHD_LOADED": "1"},
                       capture_output=True, text=True)
    assert s.stdout.strip() == "running (launchd)"


def test_open_session_posts_focus(env, isolated_tmux):
    isolated_tmux.run("new-session", "-d", "-s", "s1", "-x", "100", "-y", "30")
    assert run(env, "start").returncode == 0
    r = run(env, "open", "s1")
    assert r.returncode == 0, r.stderr
    token = Path(env["BOARD_STATE_DIR"], "token").read_text().strip()
    assert token not in r.stdout + r.stderr  # BOARD_NO_WINDOW: the token is never printed

    async def listen():
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"http://127.0.0.1:{PORT}/ws", headers={"Authorization": f"Bearer {token}"})
            try:
                for _ in range(10):
                    m = await asyncio.wait_for(ws.receive_json(), 5)
                    if m.get("type") == "focus":
                        return m
            finally:
                await ws.close()

    focus = asyncio.run(listen())
    assert focus and focus["pane"].startswith("%")


def test_open_unknown_session_fails(env):
    assert run(env, "start").returncode == 0
    r = run(env, "open", "no-such-session")
    assert r.returncode != 0


def test_install_and_uninstall_with_fake_launchctl(env, tmp_path):
    assert run(env, "start").returncode == 0  # so install's wait for ping succeeds
    r = run(env, "install")
    assert r.returncode == 0, r.stderr
    plist = Path(env["LAUNCH_AGENTS_DIR"]) / "local.tmux-orchestrator.board.plist"
    assert subprocess.run(["plutil", "-lint", str(plist)], capture_output=True).returncode == 0
    d = plistlib.loads(plist.read_bytes())
    assert d["Label"] == "local.tmux-orchestrator.board"
    uv = d["ProgramArguments"][0]
    assert uv.endswith("/uv") and uv == str(tmp_path / "fakebin" / "uv")  # command -v uv at install time
    assert d["ProgramArguments"][1:] == ["run", "--project", str(BOARD_DIR), "python", "-m", "board",
                                         "--port", str(PORT)]
    assert d["RunAtLoad"] is True and d["KeepAlive"] is True
    assert d["WorkingDirectory"] == str(BOARD_DIR)
    parts = d["EnvironmentVariables"]["PATH"].split(":")
    assert parts[0] == str(tmp_path / "fakebin")  # claude, uv: the fake bin folder, once
    assert parts.count(str(tmp_path / "fakebin")) == 1
    assert len(parts) == len(set(parts))
    for sysdir in ("/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        assert sysdir in parts
    assert d["EnvironmentVariables"]["HOME"] == os.environ["HOME"]
    assert d["EnvironmentVariables"]["BOARD_STATE_DIR"] == env["BOARD_STATE_DIR"]
    log = str(Path(env["BOARD_STATE_DIR"]) / "board.log")
    assert d["StandardOutPath"] == log and d["StandardErrorPath"] == log
    calls = Path(env["FAKE_LAUNCHCTL_LOG"]).read_text().splitlines()
    uid = str(os.getuid())
    assert f"bootout gui/{uid}/local.tmux-orchestrator.board" in calls
    assert f"bootstrap gui/{uid} {plist}" in calls
    assert Path(env["FAKE_UV_LOG"]).read_text().strip() == f"sync --project {BOARD_DIR}"

    u = run(env, "uninstall")
    assert u.returncode == 0, u.stderr
    assert not plist.exists()
    assert f"bootout gui/{uid} {plist}" in Path(env["FAKE_LAUNCHCTL_LOG"]).read_text().splitlines()


def test_install_omits_state_dir_when_unset(env):
    assert run(env, "start").returncode == 0
    e = {k: v for k, v in env.items() if k != "BOARD_STATE_DIR"}
    e["HOME"] = str(Path(env["BOARD_STATE_DIR"]).parent / "home")
    Path(e["HOME"], ".claude", "board").mkdir(parents=True)
    e["BOARD_WAIT_SECS"] = "1"
    run(e, "install")  # ping may fail (state differs); only the plist matters here
    plist = Path(env["LAUNCH_AGENTS_DIR"]) / "local.tmux-orchestrator.board.plist"
    d = plistlib.loads(plist.read_bytes())
    assert "BOARD_STATE_DIR" not in d["EnvironmentVariables"]
    assert d["StandardOutPath"] == str(Path(e["HOME"], ".claude", "board", "board.log"))
