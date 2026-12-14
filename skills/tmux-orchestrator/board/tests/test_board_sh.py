"""board.sh against a real server on port 18492, an isolated tmux, a temp state dir and a temp HOME.
launchctl and uv are fakes on PATH: nothing here touches launchd, ~/Library/LaunchAgents or the real ~/.claude."""
import asyncio
import http.client
import json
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
if [ "$1" = bootstrap ] && [ -n "${FAKE_BOOTSTRAP_FAILS:-}" ]; then
  n=$(cat "$FAKE_BOOTSTRAP_FAILS.n" 2>/dev/null || echo 0)
  if [ "$n" -lt "$(cat "$FAKE_BOOTSTRAP_FAILS")" ]; then echo $((n + 1)) >"$FAKE_BOOTSTRAP_FAILS.n"; exit 5; fi
fi
if [ "$1" = print ] && [ -n "${FAKE_LAUNCHD_LOADED:-}" ]; then exit 0; fi
[ "$1" = print ] && exit 113
exit 0
"""
FAKE_OPEN = """#!/bin/bash
echo "$@" >>"$FAKE_OPEN_LOG"
"""
FAKE_UV = """#!/bin/bash
if [ "$1" = sync ]; then echo "$@" >>"$FAKE_UV_LOG"; exit 0; fi
echo "$@" >>"$FAKE_UV_RUN_LOG"
exec "$REAL_UV" "$@"
"""


@pytest.fixture
def env(tmp_path, isolated_tmux, monkeypatch):
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    real_uv = subprocess.run(["bash", "-c", "command -v uv"], capture_output=True, text=True).stdout.strip()
    for name, body in (("launchctl", FAKE_LAUNCHCTL), ("uv", FAKE_UV), ("open", FAKE_OPEN)):
        (fakebin / name).write_text(body)
        (fakebin / name).chmod(0o755)
    (fakebin / "claude").write_text("#!/bin/bash\n")
    (fakebin / "claude").chmod(0o755)
    state = tmp_path / "state"
    home = tmp_path / "home"  # the server collects from $HOME/.claude: never the real one
    (home / ".claude" / "sessions").mkdir(parents=True)
    e = {
        **isolated_tmux.env,
        "HOME": str(home),
        "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
        "BOARD_PORT": str(PORT),
        "BOARD_STATE_DIR": str(state),
        "BOARD_NO_WINDOW": "1",
        "BOARD_WAIT_SECS": "15",
        "LAUNCH_AGENTS_DIR": str(tmp_path / "LaunchAgents"),
        "FAKE_LAUNCHCTL_LOG": str(tmp_path / "launchctl.log"),
        "FAKE_UV_LOG": str(tmp_path / "uv.log"),
        "FAKE_OPEN_LOG": str(tmp_path / "open.log"),
        "FAKE_UV_RUN_LOG": str(tmp_path / "uv-run.log"),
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
    assert Path(env["FAKE_UV_RUN_LOG"]).read_text().splitlines() == [
        f"run --frozen --project {BOARD_DIR} python -m board --port {PORT}"]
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


def test_start_answers_on_both_loopbacks(env):
    assert run(env, "start").returncode == 0
    for addr in ("127.0.0.1", "::1"):
        c = http.client.HTTPConnection(addr, PORT, timeout=5)
        c.request("GET", "/healthz", headers={"Host": f"board.localhost:{PORT}"})
        r = c.getresponse()
        assert (r.status, r.read()) == (200, b"ok"), addr
        c.close()


def test_start_fails_when_ipv6_loopback_port_is_taken(env):
    import socket
    holder = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    holder.bind(("::1", PORT))
    holder.listen()
    try:
        r = run({**env, "BOARD_WAIT_SECS": "3"}, "start")
    finally:
        holder.close()
    assert r.returncode == 1 and "did not answer" in r.stderr
    log = Path(env["BOARD_STATE_DIR"], "board.log").read_text()
    assert f"board not started: cannot listen on ::1 port {PORT}" in log
    assert run(env, "ping").returncode != 0


def test_stop_refuses_when_launchd_manages_it(env):
    r = subprocess.run(["/bin/bash", str(BOARD_SH), "stop"], env={**env, "FAKE_LAUNCHD_LOADED": "1"},
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert "managed by launchd: run board.sh uninstall" in r.stderr + r.stdout
    s = subprocess.run(["/bin/bash", str(BOARD_SH), "status"], env={**env, "FAKE_LAUNCHD_LOADED": "1"},
                       capture_output=True, text=True)
    assert s.stdout.strip() == "running (launchd)"


@pytest.fixture
def live_claude(env):
    """A live session file under the temp HOME: a sleep child stands in for Claude (its pid and start time
    pass the liveness rule). Call it with the pane id it claims."""
    sleeper = subprocess.Popen(["sleep", "120"])

    def seed(session: str, pane: str) -> None:
        start = subprocess.run(["ps", "-o", "lstart=", "-p", str(sleeper.pid)], capture_output=True, text=True,
                               env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}).stdout.rstrip()
        assert start
        f = Path(env["HOME"], ".claude", "sessions", f"{sleeper.pid}.json")
        f.write_text(json.dumps({"pid": sleeper.pid, "sessionId": "sid-s1", "name": session, "cwd": "/tmp",
                                 "status": "idle", "procStart": start, "tmux": f"{session}:@1.{pane}",
                                 "updatedAt": 1}))
    yield seed
    sleeper.kill()
    sleeper.wait()


def test_open_session_posts_focus(env, isolated_tmux, live_claude):
    pane = isolated_tmux.run("new-session", "-d", "-s", "s1", "-x", "100", "-y", "30", "-P", "-F",
                             "#{pane_id}").strip()
    live_claude("s1", pane)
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
    assert focus == {"type": "focus", "pane": pane}


def opened(env) -> list[str]:
    p = Path(env["FAKE_OPEN_LOG"])
    return p.read_text().splitlines() if p.exists() else []


def windowed(env) -> dict:
    """Without BOARD_NO_WINDOW: windows go to the fake `open` on PATH, never to a real Chrome."""
    e = {k: v for k, v in env.items() if k != "BOARD_NO_WINDOW"}
    assert subprocess.run(["bash", "-c", "command -v open"], env=e, capture_output=True, text=True).stdout.strip() \
        == str(Path(env["FAKE_OPEN_LOG"]).parent / "fakebin" / "open")
    return e


def test_no_window_still_answers_on_both_hosts(env):
    """BOARD_NO_WINDOW opens nothing; the page's host and board.sh's host both reach the server it started."""
    assert run(env, "login").returncode == 0 and opened(env) == []
    for host, status in ((f"board.localhost:{PORT}", 401), (f"127.0.0.1:{PORT}", 302)):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        c.request("GET", "/", headers={"Host": host})
        r = c.getresponse()
        assert r.status == status, host
        if status == 302:
            assert r.getheader("Location") == f"http://board.localhost:{PORT}/"
        c.close()


def test_login_no_window(env):
    r = run(env, "login")
    assert r.returncode == 0, r.stderr
    assert run(env, "ping").stdout.strip() == "ok"  # login starts the server first
    token = Path(env["BOARD_STATE_DIR"], "token").read_text().strip()
    assert token not in r.stdout + r.stderr and opened(env) == []


def test_login_opens_chrome_at_the_login_link(env):
    e = windowed(env)
    r = run(e, "login")
    assert r.returncode == 0, r.stderr
    token = Path(env["BOARD_STATE_DIR"], "token").read_text().strip()
    assert token not in r.stdout + r.stderr
    assert opened(env) == [f"-na Google Chrome --args --app=http://board.localhost:{PORT}/login?t={token}"]


def test_open_installed_app_only_while_the_cookie_is_known_good(env):
    """The installed app can't be handed the login link: until the server has set a cookie, open logs in."""
    e = windowed(env)
    app = Path(env["HOME"], "Applications", "Chrome Apps.localized", "Conversation board.app")
    app.mkdir(parents=True)
    assert run(e, "open").returncode == 0
    token = Path(env["BOARD_STATE_DIR"], "token").read_text().strip()
    assert opened(env) == [f"-na Google Chrome --args --app=http://board.localhost:{PORT}/login?t={token}"]
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)  # what that window does: Chrome sends the Host
    c.request("GET", f"/login?t={token}", headers={"Host": f"board.localhost:{PORT}"})
    resp = c.getresponse()
    assert resp.status == 302 and "board_auth=" in resp.getheader("Set-Cookie", "")
    c.close()
    assert run(e, "open").returncode == 0
    assert opened(env)[1:] == [str(app)]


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
    assert d["ProgramArguments"][1:] == ["run", "--frozen", "--project", str(BOARD_DIR), "python", "-m", "board",
                                         "--port", str(PORT)]  # --frozen: starting at login never re-locks
    assert d["RunAtLoad"] is True and d["KeepAlive"] is True
    assert d["WorkingDirectory"] == str(BOARD_DIR)
    parts = d["EnvironmentVariables"]["PATH"].split(":")
    assert parts[0] == str(tmp_path / "fakebin")  # claude, uv: the fake bin folder, once
    assert parts.count(str(tmp_path / "fakebin")) == 1
    assert len(parts) == len(set(parts))
    for sysdir in ("/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        assert sysdir in parts
    assert d["EnvironmentVariables"]["HOME"] == env["HOME"]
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


def test_stop_and_status_ignore_unrelated_pid(env):
    sleeper = subprocess.Popen(["sleep", "60"])
    try:
        state = Path(env["BOARD_STATE_DIR"])
        state.mkdir(parents=True)
        (state / "board.pid").write_text(f"{sleeper.pid}\n")
        assert run(env, "status").stdout.strip() == "stopped"
        r = run(env, "stop")
        assert r.returncode == 0 and r.stdout.strip() == "stopped"
        assert sleeper.poll() is None  # still alive
        assert not (state / "board.pid").exists()
    finally:
        sleeper.kill()
        sleeper.wait()


def test_bare_board_sh_opens(env):
    r = run(env)
    assert r.returncode == 0, r.stderr
    assert run(env, "ping").stdout.strip() == "ok"


@pytest.mark.parametrize("port", ["abc", "18473", "80", "70000", "18 49"])
def test_bad_port_rejected(env, port):
    r = run({**env, "BOARD_PORT": port}, "status")
    assert r.returncode == 2 and "BOARD_PORT" in r.stderr


def test_install_retries_bootstrap(env, tmp_path):
    assert run(env, "start").returncode == 0
    fails = tmp_path / "fails"
    fails.write_text("2")
    r = run({**env, "FAKE_BOOTSTRAP_FAILS": str(fails)}, "install")
    assert r.returncode == 0, r.stderr
    calls = Path(env["FAKE_LAUNCHCTL_LOG"]).read_text().splitlines()
    assert len([c for c in calls if c.startswith("bootstrap")]) == 3


def test_install_gives_up_after_five_bootstraps(env, tmp_path):
    fails = tmp_path / "fails"
    fails.write_text("99")
    r = run({**env, "FAKE_BOOTSTRAP_FAILS": str(fails)}, "install")
    assert r.returncode == 1
    assert "bootstrap failed after 5 tries" in r.stderr
    calls = Path(env["FAKE_LAUNCHCTL_LOG"]).read_text().splitlines()
    assert len([c for c in calls if c.startswith("bootstrap")]) == 5
