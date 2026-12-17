import asyncio
import json
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from board import server as servermod
from board.ended import Ended
from board.model import Board, Group, Row, State
from board.server import CTX, make_app

TOKEN = "test-token-abc"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Source:
    def __init__(self):
        self.board = Board(groups=[], ended=[])
        self.calls = 0
        self.fail = False
        self.next_boards = []  # each call takes the next one first, then keeps it

    def __call__(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        if self.next_boards:
            self.board = self.next_boards.pop(0)
        return self.board


@pytest.fixture
def source():
    return Source()


@pytest.fixture
async def client(aiohttp_client, source):
    port = free_port()
    app = make_app(TOKEN, port, source, poll_seconds=0.05)
    c = await aiohttp_client(app, server_kwargs={"port": port})
    c.bport = port
    return c


BEARER = {"Authorization": f"Bearer {TOKEN}"}  # board.sh's: on 127.0.0.1, the test client's own Host


def page(c) -> dict:
    """The browser's Host: the page lives on board.localhost:<port>."""
    return {"Host": f"board.localhost:{c.bport}"}


def cookie(c) -> dict:
    return {**page(c), "Cookie": f"board_auth={TOKEN}"}


async def test_healthz(client):
    r = await client.get("/healthz")
    assert r.status == 200 and await r.text() == "ok"


async def test_bad_host_421(client):
    for host in ("evil.com", f"localhost:{client.bport}", f"127.0.0.1:{client.bport + 1}",
                 f"board.localhost:{client.bport + 1}", f"evil.localhost:{client.bport}"):
        assert (await client.get("/healthz", headers={"Host": host})).status == 421
    assert (await client.get("/healthz", skip_auto_headers=["Host"], headers={"Host": ""})).status == 421


async def test_unauthenticated_401(client):
    assert (await client.get("/", headers=page(client), allow_redirects=False)).status == 401
    assert (await client.get("/api/board", headers=page(client))).status == 401
    assert (await client.get("/api/board")).status == 401
    assert (await client.get("/api/board", headers={**page(client), "Cookie": "board_auth="})).status == 401


async def test_healthz_on_both_hosts(client):
    for h in (page(client), {}):
        r = await client.get("/healthz", headers=h, allow_redirects=False)
        assert r.status == 200 and await r.text() == "ok"


async def test_cookie_on_api_host_is_not_a_login(client):
    """Cookies ignore ports, so every 127.0.0.1 server may hold one: 127.0.0.1 takes only the Bearer token."""
    ck = {"Cookie": f"board_auth={TOKEN}", "Origin": f"http://board.localhost:{client.bport}"}
    assert (await client.get("/api/board", headers=ck)).status == 401
    assert (await client.post("/api/resume", headers=ck, json={"session_id": "x"})).status == 401
    assert (await client.get("/ws", headers={**ck, "Upgrade": "websocket", "Connection": "Upgrade"})).status == 401
    r = await client.get("/", headers=ck, allow_redirects=False)
    assert r.status == 302 and "Set-Cookie" not in r.headers
    assert (await client.get("/api/board", headers={**page(client), **BEARER})).status == 401  # nor Bearer the page


async def test_page_origin_only(client):
    for origin in (f"http://127.0.0.1:{client.bport}", f"http://localhost:{client.bport}"):
        h = {**cookie(client), "Origin": origin}
        assert (await client.post("/api/resume", headers=h, json={"session_id": "x"})).status == 403, origin
        assert (await client.get("/ws", headers=h)).status == 403, origin


@pytest.mark.parametrize("path", ["/", f"/login?t={TOKEN}&x=a%20b", "/static/style.css", "/manifest.webmanifest",
                                  "/sw.js", "/offline.html"])
async def test_api_host_sends_browsers_to_the_page(client, path):
    """A window that lands on 127.0.0.1 moves to board.localhost before any cookie is set."""
    for method in ("get", "head"):
        r = await getattr(client, method)(path, allow_redirects=False)
        assert r.status == 302, (method, path)
        assert r.headers["Location"] == f"http://board.localhost:{client.bport}{path}"
        assert "Set-Cookie" not in r.headers
        assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"
    r = await client.get(f"/login?t={TOKEN}", headers=BEARER, allow_redirects=False)  # even with Bearer
    assert r.status == 302 and "Set-Cookie" not in r.headers
    assert (await client.post("/", allow_redirects=False)).status == 401  # a browser only navigates with GET


async def test_login_sets_cookie_and_redirects(client):
    r = await client.get(f"/login?t={TOKEN}", headers=page(client), allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/"
    c = r.headers["Set-Cookie"]
    for part in COOKIE_PARTS:
        assert part in c


COOKIE_PARTS = ("board_auth=", "HttpOnly", "SameSite=Strict", "Max-Age=2592000", "Path=/")


async def test_index_refreshes_the_cookie(client):
    """Each load of the page slides the cookie another 30 days: an app opened monthly never locks out."""
    r = await client.get("/", headers=cookie(client))
    assert r.status == 200
    c = r.headers["Set-Cookie"]
    assert f"board_auth={TOKEN}" in c
    for part in COOKIE_PARTS:
        assert part in c


async def test_page_401_explains_login_without_any_token(client):
    for h in ({}, {"Cookie": "board_auth=zzz-secret-probe"}):
        r = await client.get("/", headers={**page(client), **h}, allow_redirects=False)
        body = await r.text()
        assert r.status == 401 and r.content_type == "text/html"
        assert "bash ~/.claude/skills/tmux-orchestrator/board/board.sh login" in body
        assert TOKEN not in body and "zzz-secret-probe" not in body
        assert r.headers["Cache-Control"] == "no-store" and "Set-Cookie" not in r.headers
    r = await client.get("/api/board", headers=page(client))  # API calls stay a plain 401
    assert r.status == 401 and r.content_type == "text/plain" and await r.text() == "unauthorized"


async def test_cookie_state_for_board_sh(client, monkeypatch):
    """board.sh opens the installed app only while the server knows it set a cookie that is still good."""
    now = [1_000_000.0]
    monkeypatch.setattr(servermod, "_wall", lambda: now[0])
    assert (await client.get("/api/cookie", headers=cookie(client))).status == 403  # bearer only
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": False}
    await client.get(f"/login?t={TOKEN}", allow_redirects=False)  # on 127.0.0.1: moved on, no cookie
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": False}
    await client.get(f"/login?t={TOKEN}", headers=page(client), allow_redirects=False)
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": True}
    now[0] += 30 * 24 * 3600 - 3599  # under an hour left: too close to call
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": False}
    client.session.cookie_jar.clear()  # /login put the cookie in the client's jar
    r = await client.get("/", headers=BEARER)  # not a browser window: no cookie handed out, nothing learnt
    assert r.status == 200 and "Set-Cookie" not in r.headers
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": False}
    await client.get("/", headers=cookie(client))  # the page loads: slid another 30 days
    assert await (await client.get("/api/cookie", headers=BEARER)).json() == {"fresh": True}


async def test_bad_token_403_no_echo(client):
    r = await client.get("/login?t=zzz-secret-probe", headers=page(client))
    body = await r.text()
    assert r.status == 403 and "board.sh open" in body and "zzz-secret-probe" not in body
    assert "Set-Cookie" not in r.headers


async def test_api_board_cookie_no_store(client):
    r = await client.get("/api/board", headers=cookie(client))
    assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
    assert set(await r.json()) == {"groups", "ended", "badge", "usage", "counts", "order", "open_prs", "link_owners"}


async def test_api_board_has_no_text_fields(client, source):
    source.board = Board(groups=[Group("orch-a", "tmux", [
        Row(key="k", name="orch-a-agent1", title="t", cwd="/x", profile="claude", role="agent",
            state=State.WORKING, since=None, word=None, pane="%1", session="orch-a",
            openable=True, resume_command=None, resume_button=False, session_id=None)])], ended=[])
    await asyncio.sleep(0.3)  # one poll picks the new board up
    j = await (await client.get("/api/board", headers=cookie(client))).json()
    row = j["groups"][0]["rows"][0]
    assert "text" not in row and "message" not in row and "screen" not in row


async def test_bearer_works_without_origin(client):
    assert (await client.get("/api/board", headers=BEARER)).status == 200
    ws = await client.ws_connect("/ws", headers=BEARER)
    assert (await ws.receive_json())["type"] == "board"
    await ws.close()


async def test_ws_rejects_wrong_origin(client):
    for origin in (None, "http://evil.com", f"http://localhost:{client.bport}", f"http://127.0.0.1:{client.bport}"):
        h = cookie(client)
        if origin:
            h["Origin"] = origin
        r = await client.get("/ws", headers=h)
        assert r.status == 403


async def test_cookie_post_needs_origin(client):
    r = await client.post("/api/open", headers=cookie(client), json={})
    assert r.status == 403
    r = await client.post("/api/open", headers=BEARER, json={})
    assert r.status == 400  # past the guard; the body names no session


async def test_ws_sends_board_on_connect(client):
    h = page_headers(client)
    ws = await client.ws_connect("/ws", headers=h)
    m = await ws.receive_json()
    assert m["type"] == "board" and "groups" in m["board"]
    await ws.close()


async def test_ws_broadcast_on_change_only(client, source):
    h = page_headers(client)
    ws = await client.ws_connect("/ws", headers=h)
    await ws.receive_json()
    with pytest.raises(asyncio.TimeoutError):
        await ws.receive_json(timeout=0.4)  # polls ran, nothing changed
    assert source.calls > 2
    source.board = Board(groups=[Group("orch-a", "tmux", [])], ended=[])
    m = await ws.receive_json(timeout=2)
    assert m["board"]["groups"][0]["key"] == "orch-a"
    await ws.close()


async def test_poll_loop_survives_collect_error(client, source):
    h = page_headers(client)
    ws = await client.ws_connect("/ws", headers=h)
    await ws.receive_json()
    source.fail = True
    await asyncio.sleep(0.3)
    source.fail = False
    source.board = Board(groups=[Group("orch-b", "tmux", [])], ended=[])
    m = await ws.receive_json(timeout=2)
    assert m["board"]["groups"][0]["key"] == "orch-b"
    await ws.close()


async def test_static_serving(client, monkeypatch, tmp_path):
    (tmp_path / "static").mkdir()
    (tmp_path / "index.html").write_bytes(b"<html>idx</html>")
    (tmp_path / "sw.js").write_bytes(b"// sw")
    (tmp_path / "relogin.html").write_bytes(b"<html>log in</html>")
    (tmp_path / "static" / "x.js").write_bytes(b"var x;")
    (tmp_path.parent / "secret.txt").write_bytes(b"outside")
    monkeypatch.setattr("board.server.STATIC_DIR", tmp_path)
    r = await client.get("/", headers=cookie(client))
    assert r.status == 200 and await r.read() == b"<html>idx</html>"
    assert r.headers["Cache-Control"] == "no-store"
    client.session.cookie_jar.clear()  # GET / just refreshed the cookie into the client's jar
    r = await client.get("/", headers=page(client))
    assert r.status == 401 and await r.read() == b"<html>log in</html>"
    r = await client.get("/sw.js", headers=page(client))
    assert r.status == 200 and await r.read() == b"// sw"
    r = await client.get("/static/static/x.js", headers=page(client))
    assert r.status == 200 and await r.read() == b"var x;"
    assert r.headers["Cache-Control"] == "no-cache"  # a reload always asks for the current script
    assert (await client.get("/offline.html", headers=page(client))).status == 404
    assert (await client.get("/static/missing.js", headers=page(client))).status == 404
    from yarl import URL
    for raw in ("/static/..%2fsecret.txt", "/static/%2e%2e/secret.txt"):
        assert (await client.get(URL(raw, encoded=True), headers=page(client))).status == 404


async def test_security_headers_on_every_response(client):
    want = {
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    responses = [
        await client.get("/", headers=page(client), allow_redirects=False),  # first: GET / with a cookie fills the jar
        await client.get("/", headers=cookie(client)),
        await client.get("/api/board", headers=cookie(client)),
        await client.get("/login?t=bad", headers=page(client)),
        await client.get(f"/login?t={TOKEN}", headers=page(client), allow_redirects=False),
        await client.get("/healthz"),
        await client.get("/healthz", headers={"Host": "evil.com"}),
        await client.get("/static/none.js", headers=page(client)),
        await client.get("/nope", headers=cookie(client)),
        await client.get("/", allow_redirects=False),  # 127.0.0.1: moved to board.localhost
    ]
    assert [r.status for r in responses] == [401, 200, 200, 403, 302, 200, 421, 404, 404, 302]
    for r in responses:
        for k, v in want.items():
            assert r.headers.get(k) == v, (r.status, k)


async def test_shutdown_closes_open_ws_promptly(client):
    h = page_headers(client)
    ws = await client.ws_connect("/ws", headers=h)
    await ws.receive_json()
    await asyncio.wait_for(client.app.shutdown(), 2)
    msg = await asyncio.wait_for(ws.receive(), 2)
    assert msg.type.name in ("CLOSE", "CLOSING", "CLOSED")


async def test_cookie_unsafe_methods_need_origin(client):
    for method in ("put", "delete", "patch", "post"):
        r = await getattr(client, method)("/api/board", headers=cookie(client))
        assert r.status == 403, method
    # Origin present: guard passes (route has no such method: 405, not 403)
    ok = page_headers(client)
    assert (await client.put("/api/board", headers=ok)).status == 405
    assert (await client.post("/api/board", headers=ok)).status == 405
    assert (await client.delete("/api/board", headers=BEARER)).status == 405
    # Upgrade header on any path needs Origin too
    r = await client.get("/api/board", headers={**cookie(client), "Upgrade": "websocket"})
    assert r.status == 403


# ---- Task 10: terminal, open, resume ----------------------------------------------------------

FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$(dirname "$0")/ran"
exec sleep 30
"""


@pytest.fixture(autouse=True)
def no_real_tmux_or_profiles(monkeypatch, tmp_path):
    """A stray tmux call outside isolated_tmux finds no server; profiles come from an empty state dir.

    The folder must exist and be short: tmux skips a TMUX_TMPDIR it cannot resolve and falls back to /tmp,
    which is Ari's real server.
    """
    d = tempfile.mkdtemp(prefix="bt", dir="/tmp")
    monkeypatch.setenv("TMUX_TMPDIR", d)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("BOARD_STATE_DIR", str(tmp_path / "state"))
    yield
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    env["TMUX_TMPDIR"] = d
    subprocess.run(["tmux", "kill-server"], env=env, capture_output=True)  # in case anything started one
    shutil.rmtree(d, ignore_errors=True)


def test_stray_tmux_finds_no_server():
    d = os.environ["TMUX_TMPDIR"]
    # Checked before running tmux at all: otherwise this very call would reach the default server.
    assert os.path.isdir(d) and len(f"{os.path.realpath(d)}/tmux-{os.getuid()}/default") < 104
    r = subprocess.run(["tmux", "list-sessions"], capture_output=True, text=True)
    assert r.returncode != 0 and r.stdout == ""
    assert f"{os.path.realpath(d)}/tmux-{os.getuid()}/default" in r.stderr  # it looked here, found nothing


def _run_app_capture(monkeypatch) -> list:
    ran = []

    def fake(app, **kw):
        ran.append(kw)
        for sock in kw.get("sock", []):
            sock.close()
    monkeypatch.setattr(servermod.web, "run_app", fake)
    return ran


def test_main_drops_tmux_vars(monkeypatch):
    """Started from inside tmux, the board still talks to the default server, like its terminals do."""
    monkeypatch.setenv("TMUX", "/tmp/elsewhere/default,1,0")
    monkeypatch.setenv("TMUX_PANE", "%3")
    ran = _run_app_capture(monkeypatch)
    servermod.main(["--port", str(free_port())])
    assert len(ran) == 1
    assert "TMUX" not in os.environ and "TMUX_PANE" not in os.environ


def test_main_binds_both_loopbacks_and_nothing_else(monkeypatch):
    """Chrome tries [::1] first for board.localhost: the board must hold that address too."""
    port = free_port()
    names = []

    def fake(app, **kw):
        assert "host" not in kw and "port" not in kw
        for sock in kw["sock"]:
            names.append(sock.getsockname()[:2])
            sock.close()
    monkeypatch.setattr(servermod.web, "run_app", fake)
    servermod.main(["--port", str(port)])
    assert sorted(names) == [("127.0.0.1", port), ("::1", port)]


def _hold(addr: str, port: int):
    import socket
    s = socket.socket(socket.AF_INET6 if ":" in addr else socket.AF_INET, socket.SOCK_STREAM)
    s.bind((addr, port))
    s.listen()
    return s


@pytest.mark.parametrize("taken", ["::1", "127.0.0.1"])
def test_listen_sockets_refuse_a_taken_loopback(taken):
    import socket
    port = free_port()
    holder = _hold(taken, port)
    try:
        with pytest.raises(OSError) as e:
            servermod.listen_sockets(port)
        assert taken in str(e.value) and str(port) in str(e.value)
        other = "127.0.0.1" if taken == "::1" else "::1"
        s = socket.socket(socket.AF_INET6 if ":" in other else socket.AF_INET, socket.SOCK_STREAM)
        s.bind((other, port))  # nothing was left bound on the other address
        s.close()
    finally:
        holder.close()


def test_board_will_not_start_when_ipv6_loopback_port_is_taken(tmp_path):
    """Another process on [::1]:<port> would get the login link and the cookie at the board's origin."""
    import sys
    port = free_port()
    holder = _hold("::1", port)
    try:
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        env.update(HOME=str(tmp_path / "home"), BOARD_STATE_DIR=str(tmp_path / "state"))
        r = subprocess.run([sys.executable, "-m", "board", "--port", str(port)], env=env, capture_output=True,
                           text=True, timeout=60)
    finally:
        holder.close()
    assert r.returncode == 1
    assert f"board not started: cannot listen on ::1 port {port}" in r.stderr
    assert "Traceback" not in r.stderr


@pytest.fixture
def make_client(aiohttp_client, source):
    async def make(**kw):
        port = free_port()
        kw.setdefault("poll_seconds", 0.05)
        app = make_app(TOKEN, port, source, **kw)
        c = await aiohttp_client(app, server_kwargs={"port": port})
        c.bport = port
        return c
    return make


def mkrow(pane, session, **kw) -> Row:
    d = dict(key=pane, name=session, title=session, cwd="/x", profile="claude", role="orchestrator",
             state=State.YOUR_TURN, since="10:00", word=None, pane=pane, session=session, openable=True,
             resume_command=None, resume_button=False, session_id=None)
    d.update(kw)
    return Row(**d)


def page_headers(c):
    return {**cookie(c), "Origin": f"http://board.localhost:{c.bport}"}


async def connect(c):
    ws = await c.ws_connect("/ws", headers=page_headers(c))
    first = await ws.receive_json(timeout=3)
    assert first["type"] == "board"
    return ws


async def next_msg(ws, kind, timeout=3.0):
    """Next text message of this type; skips terminal bytes and other messages."""
    async def go():
        while True:
            m = await ws.receive()
            if m.type.name == "TEXT":
                j = m.json()
                if j["type"] == kind:
                    return j
            elif m.type.name != "BINARY":
                raise AssertionError(f"socket ended: {m.type}")
    return await asyncio.wait_for(go(), timeout)


async def until(pred, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        value = pred()
        if value:
            return value
        if loop.time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


async def terminal_bytes_with(ws, needle: bytes, timeout=3.0) -> None:
    async def go():
        acc = b""
        while needle not in acc:
            m = await ws.receive()
            if m.type.name == "BINARY":
                acc += m.data
            elif m.type.name != "TEXT":
                raise AssertionError(f"socket ended: {m.type}")
    await asyncio.wait_for(go(), timeout)


def tmux_clients(t) -> list[tuple[str, str]]:
    return [tuple(line.split("\t")) for line in
            t.run("list-clients", "-F", "#{client_tty}\t#{client_width}").splitlines()]


@pytest.fixture
def live(isolated_tmux, source):
    """A private tmux session orch-a running cat, and a board whose root row is that pane."""
    t = isolated_tmux
    t.run("new-session", "-d", "-s", "orch-a", "-x", "100", "-y", "30", "cat")
    pane = t.run("display", "-p", "-t", "orch-a", "#{pane_id}").strip()
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow(pane, "orch-a")])], ended=[])
    return SimpleNamespace(t=t, pane=pane)


async def test_ws_open_rejects_unknown_pane(client, source, monkeypatch):
    started = []
    monkeypatch.setattr(servermod, "TmuxClient", lambda: started.append(1))
    source.board = Board(groups=[
        Group("orch-a", "tmux", [mkrow("%5", "orch-a"), mkrow("%7", "orch-a", openable=False)]),
        Group("outside", "outside", [mkrow(None, None, key="pid:1", role="outside", openable=False)]),
    ], ended=[])
    await asyncio.sleep(0.2)
    ws = await connect(client)
    for pane in ("%999", "%7", None, "", "orch-a", "%5; kill-server", 5, ["%5"]):
        await ws.send_json({"type": "open", "pane": pane})
        assert await next_msg(ws, "error") == {"type": "error", "message": "not openable"}
    assert started == []
    await ws.close()


async def test_ws_open_attaches_types_resizes_and_detaches(live, make_client):
    c = await make_client(poll_seconds=3600)  # no poll: the board after open comes from open itself
    ws = await connect(c)
    await ws.send_json({"type": "resize", "cols": 110, "rows": 33})
    await ws.send_json({"type": "open", "pane": live.pane})
    m = await next_msg(ws, "board")
    assert m["board"]["groups"][0]["rows"][0]["unseen"] is False  # opening marked it seen
    assert m["board"]["badge"] == 0
    (tty, width), = await until(lambda: tmux_clients(live.t))
    assert width == "110"
    await ws.send_bytes(b"typed-here\r")
    await until(lambda: "typed-here" in live.t.run("capture-pane", "-p", "-t", live.pane))
    await terminal_bytes_with(ws, b"typed-here")  # the screen comes back as binary frames
    await ws.send_json({"type": "resize", "cols": 120, "rows": 40})
    await until(lambda: tmux_clients(live.t) == [(tty, "120")])
    for bad in ({"cols": 0, "rows": 10}, {"cols": "9", "rows": 10}, {"cols": True, "rows": 10}, {"cols": 5000}):
        await ws.send_json({"type": "resize", **bad})
    await asyncio.sleep(0.2)
    assert tmux_clients(live.t) == [(tty, "120")]
    await ws.close()
    await until(lambda: tmux_clients(live.t) == [])
    assert "orch-a" in live.t.run("list-sessions", "-F", "#{session_name}")


async def test_two_pages_get_their_own_tmux_client(live, client):
    a, b = await connect(client), await connect(client)
    await a.send_json({"type": "open", "pane": live.pane})
    await next_msg(a, "board")
    await b.send_json({"type": "open", "pane": live.pane})
    await until(lambda: len(tmux_clients(live.t)) == 2)
    await a.close()
    await until(lambda: len(tmux_clients(live.t)) == 1)
    await b.send_bytes(b"still-here\r")
    await terminal_bytes_with(b, b"still-here")
    await b.close()


async def test_open_restarts_exited_client(live, client):
    ws = await connect(client)
    await ws.send_json({"type": "open", "pane": live.pane})
    (tty, _), = await until(lambda: tmux_clients(live.t))
    live.t.run("detach-client", "-t", tty)
    await until(lambda: tmux_clients(live.t) == [])
    await ws.send_json({"type": "open", "pane": live.pane})
    await until(lambda: len(tmux_clients(live.t)) == 1)
    await ws.close()


async def test_shutdown_detaches_terminal(live, client):
    ws = await connect(client)
    await ws.send_json({"type": "open", "pane": live.pane})
    await until(lambda: tmux_clients(live.t))
    await asyncio.wait_for(client.app.shutdown(), 3)
    await until(lambda: tmux_clients(live.t) == [])
    await ws.close()


async def test_ws_resume_rejects_unknown_session_id(client, source, monkeypatch):
    ran = []
    monkeypatch.setattr(servermod, "resume_orchestrator", lambda *a: ran.append(a))
    source.board = Board(groups=[Group("orch-a", "tmux", [
        mkrow("%5", "orch-a", session_id="live-1"),                       # live: no resume button
        mkrow("%6", "orch-a", role="agent", session_id="agent-1", state=State.ENDED),
    ])], ended=[Ended("ended-agent", "claude", "orch-a-agent2", "/x", 0.0, "agent", "cmd")])
    await asyncio.sleep(0.2)
    ws = await connect(client)
    for sid in ("nope", "live-1", "agent-1", "ended-agent", None, "", 7):
        await ws.send_json({"type": "resume", "session_id": sid})
        assert await next_msg(ws, "error") == {"type": "error", "message": "unknown session"}
    assert ran == []
    for sid in ("nope", "live-1", "ended-agent"):
        r = await client.post("/api/resume", headers=BEARER, json={"session_id": sid})
        assert r.status == 404
    assert (await client.post("/api/resume", headers=BEARER, data=b"not json")).status == 400
    assert ran == []
    await ws.close()


@pytest.fixture
def fake_claude(isolated_tmux):
    t = isolated_tmux
    t.run("set", "-g", "default-shell", "/bin/sh")
    t.run("set-environment", "-g", "SHELL", "/bin/sh")
    t.run("set", "-g", "remain-on-exit", "on")
    bindir = Path(t.tmpdir) / "my bin $(touch pwned)"
    bindir.mkdir()
    cmd = bindir / "fake claude"
    cmd.write_text(FAKE_CLAUDE)
    cmd.chmod(0o755)
    work = Path(t.tmpdir) / "work"
    work.mkdir()
    return SimpleNamespace(t=t, cmd=str(cmd), ran=bindir / "ran", work=str(work))


async def test_ws_resume_dead_root_in_place_then_conflict(fake_claude, make_client, source):
    t = fake_claude.t
    t.run("new-session", "-d", "-s", "orch-a", "-c", fake_claude.work, "true")
    await until(lambda: t.run("display", "-p", "-t", "orch-a", "#{pane_dead}").strip() == "1")
    pane = t.run("display", "-p", "-t", "orch-a", "#{pane_id}").strip()
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow(
        pane, "orch-a", state=State.ENDED, profile="client", cwd=fake_claude.work, session_id="sid-1",
        resume_button=True)])], ended=[])
    c = await make_client(claude_cmds=lambda: {"client": fake_claude.cmd})
    ws = await connect(c)
    await ws.send_json({"type": "resume", "session_id": "sid-1"})
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": pane}
    await until(fake_claude.ran.exists)
    assert fake_claude.ran.read_text().splitlines() == ["--resume", "sid-1", "-n", "orch-a"]
    await ws.send_json({"type": "resume", "session_id": "sid-1"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "already running"}
    r = await c.post("/api/resume", headers=BEARER, json={"session_id": "sid-1"})
    assert r.status == 409
    await ws.close()


async def test_api_resume_ended_orchestrator_new_session(fake_claude, make_client, source, monkeypatch):
    monkeypatch.setattr(servermod, "RESUME_WAIT", 0.2)
    source.board = Board(groups=[], ended=[
        Ended("sid-9", "client", "orch-n", fake_claude.work, 0.0, "orchestrator", "cmd")])
    c = await make_client(claude_cmds=lambda: {"client": fake_claude.cmd})
    ws = await connect(c)
    r = await c.post("/api/resume", headers=BEARER, json={"session_id": "sid-9"})
    assert r.status == 200
    pane = (await r.json())["pane"]
    assert pane == fake_claude.t.run("display", "-p", "-t", "=orch-n:", "#{pane_id}").strip()
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": pane}
    await until(fake_claude.ran.exists)
    assert fake_claude.ran.read_text().splitlines() == ["--resume", "sid-9", "-n", "orch-n"]
    r = await c.post("/api/resume", headers=page_headers(c),
                     json={"session_id": "sid-9"})
    assert r.status == 409
    await ws.close()


async def test_resume_waits_until_new_root_is_openable(fake_claude, make_client, source):
    """The page answers focus with open, so focus goes out once the new pane is in the snapshot."""
    t = fake_claude.t
    source.board = Board(groups=[], ended=[
        Ended("sid-8", "client", "orch-w", fake_claude.work, 0.0, "orchestrator", "cmd")])
    c = await make_client(poll_seconds=3600, claude_cmds=lambda: {"client": fake_claude.cmd})
    ws = await connect(c)
    await ws.send_json({"type": "resume", "session_id": "sid-8"})
    await until(fake_claude.ran.exists)
    pane = t.run("display", "-p", "-t", "=orch-w:", "#{pane_id}").strip()
    with pytest.raises(asyncio.TimeoutError):
        await next_msg(ws, "focus", timeout=0.5)  # not in the board yet: an open would be refused
    source.board = Board(groups=[Group("orch-w", "tmux", [mkrow(pane, "orch-w")])], ended=[])
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": pane}
    await ws.send_json({"type": "open", "pane": pane})
    await until(lambda: len(tmux_clients(t)) == 1)
    await ws.close()


async def test_api_open_pending_focus_delivered_on_connect(client, source):
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow("%5", "orch-a"), mkrow("%6", "orch-a")])],
                         ended=[])
    await asyncio.sleep(0.2)
    r = await client.post("/api/open", headers=BEARER, json={"session": "orch-a"})
    assert r.status == 200 and (await r.json()) == {"pane": "%5"}
    ws = await connect(client)
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": "%5"}
    ws2 = await connect(client)  # delivered once
    with pytest.raises(asyncio.TimeoutError):
        await next_msg(ws2, "focus", timeout=0.3)
    r = await client.post("/api/open", headers=BEARER, json={"session": "orch-a"})
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": "%5"}
    assert await next_msg(ws2, "focus") == {"type": "focus", "pane": "%5"}
    await ws.close()
    await ws2.close()


async def test_api_open_runs_fresh_collect_then_404(make_client, source, monkeypatch):
    monkeypatch.setattr(servermod, "OPEN_WAIT", 0.3)
    c = await make_client(poll_seconds=3600)
    assert (await c.get("/api/board", headers=BEARER)).status == 200
    before = source.calls
    r = await c.post("/api/open", headers=BEARER, json={"session": "orch-new"})
    assert r.status == 404 and source.calls >= before + 2  # collected again until the wait ran out
    source.board = Board(groups=[Group("orch-new", "tmux", [mkrow("%8", "orch-new")])], ended=[])
    r = await c.post("/api/open", headers=BEARER, json={"session": "orch-new"})
    assert r.status == 200 and (await r.json()) == {"pane": "%8"}
    source.board = Board(groups=[Group("outside", "outside", [
        mkrow(None, None, key="pid:1", role="outside", openable=False)])], ended=[])
    assert (await c.post("/api/open", headers=BEARER, json={"session": "outside"})).status == 404


async def test_api_open_waits_for_a_session_claude_has_not_written_yet(make_client, source):
    """tmux-claude opens ~0.1 s after new-session; Claude writes its session file up to a second later."""
    c = await make_client(poll_seconds=3600)
    assert (await c.get("/api/board", headers=BEARER)).status == 200
    before = source.calls
    source.next_boards = [Board(groups=[], ended=[]),
                          Board(groups=[Group("orch-new", "tmux", [mkrow("%8", "orch-new")])], ended=[])]
    r = await c.post("/api/open", headers=BEARER, json={"session": "orch-new"})
    assert r.status == 200 and (await r.json()) == {"pane": "%8"}
    assert source.calls == before + 2


async def test_api_open_is_bearer_only(client):
    r = await client.post("/api/open", headers=page_headers(client), json={"session": "orch-a"})
    assert r.status == 403
    for body in ({}, {"session": 5}, {"session": ""}, ["orch-a"]):
        assert (await client.post("/api/open", headers=BEARER, json=body)).status == 400
    assert (await client.post("/api/open", headers=BEARER, data=b"{")).status == 400


class StalledWS:
    async def send_str(self, text):
        await asyncio.Event().wait()  # never returns: a page that stopped reading

    async def close(self, **kw):
        pass


class Transport:
    aborted = False

    def abort(self):
        self.aborted = True


async def test_broadcast_never_waits_for_a_stalled_page(client):
    ws = await connect(client)
    stalled = servermod.Conn(StalledWS(), Transport())
    client.app[CTX].clients.add(stalled)
    for i in range(servermod.OUTBOX_MAX + 2):
        await asyncio.wait_for(servermod.broadcast(client.app, '{"type": "ping", "n": %d}' % i), 0.5)
        await asyncio.sleep(0)  # polls are apart in time: let the healthy page's sender run
    assert stalled.transport.aborted and stalled not in client.app[CTX].clients
    for i in range(servermod.OUTBOX_MAX + 2):
        assert (await next_msg(ws, "ping"))["n"] == i  # the healthy page got every message, in order
    await stalled.close()  # a future: awaiting it waits for the close
    await ws.close()


async def test_dropped_page_is_cleaned_up(client):
    ws = await connect(client)
    conn = await until(lambda: next(iter(client.app[CTX].clients), None))
    conn.drop()
    m = await asyncio.wait_for(ws.receive(), 3)
    assert m.type.name in ("CLOSE", "CLOSING", "CLOSED", "ERROR")
    await until(lambda: not client.app[CTX].clients)


async def test_resume_refuses_name_in_use(fake_claude, make_client, source):
    """An ended conversation whose name matches someone else's session (not in the board, other folder)."""
    t = fake_claude.t
    other = Path(t.tmpdir) / "other"
    other.mkdir()
    t.run("new-session", "-d", "-s", "orch-x", "-c", str(other), "/bin/sh")
    pane = t.run("display", "-p", "-t", "=orch-x:", "#{pane_id}").strip()
    await until(lambda: t.run("display", "-p", "-t", pane, "#{pane_current_command}").strip() in ("sh", "bash"))
    pid = t.run("display", "-p", "-t", pane, "#{pane_pid}").strip()
    source.board = Board(groups=[], ended=[
        Ended("sid-7", "client", "orch-x", fake_claude.work, 0.0, "orchestrator", "cmd")])
    c = await make_client(claude_cmds=lambda: {"client": fake_claude.cmd})
    ws = await connect(c)
    await ws.send_json({"type": "resume", "session_id": "sid-7"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "name in use"}
    r = await c.post("/api/resume", headers=BEARER, json={"session_id": "sid-7"})
    assert r.status == 409 and (await r.json()) == {"error": "name in use"}
    await asyncio.sleep(0.2)
    assert not fake_claude.ran.exists()
    assert t.run("display", "-p", "-t", pane, "#{pane_pid}").strip() == pid
    await ws.close()


async def test_pending_focus_expires_after_60s(client, source, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(servermod, "_clock", lambda: now[0])
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow("%5", "orch-a")])], ended=[])
    await asyncio.sleep(0.2)
    assert (await client.post("/api/open", headers=BEARER, json={"session": "orch-a"})).status == 200
    now[0] += 59
    ws = await connect(client)
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": "%5"}
    await ws.close()
    await until(lambda: not client.app[CTX].clients)
    assert (await client.post("/api/open", headers=BEARER, json={"session": "orch-a"})).status == 200
    now[0] += 61
    ws = await connect(client)
    with pytest.raises(asyncio.TimeoutError):
        await next_msg(ws, "focus", timeout=0.3)
    await ws.close()


REAL_STATIC = Path(servermod.__file__).resolve().parents[2] / "static"


def _refs(html: str) -> list[str]:
    import re
    return re.findall(r'(?:src|href)="([^"]+)"', html)


async def test_index_references_exist(client):
    r = await client.get("/", headers=cookie(client))
    assert r.status == 200
    html = await r.text()
    refs = _refs(html)
    assert refs
    for ref in refs:
        assert ref.startswith("/static/") or ref == "/manifest.webmanifest", ref
        assert (await client.get(ref, headers=page(client))).status == 200, ref
    assert "<style" not in html
    import re
    assert not re.search(r'\son[a-z]+=', html)
    assert not re.search(r'<script(?![^>]*\ssrc=)', html)


async def test_offline_page_assets_and_text(client):
    r = await client.get("/offline.html", headers=page(client))
    assert r.status == 200
    html = await r.text()
    assert "The board isn't running" in html
    assert "bash ~/.claude/skills/tmux-orchestrator/board/board.sh open" in html
    for ref in _refs(html):
        assert (await client.get(ref, headers=page(client))).status == 200, ref
    assert (await client.get("/sw.js", headers=page(client))).status == 200


async def test_manifest_public(client):
    r = await client.get("/manifest.webmanifest", headers=page(client))
    assert r.status == 200
    import json
    m = json.loads(await r.text())
    assert m["name"] == m["short_name"] == "Conversation board"
    assert m["display"] == "standalone" and m["start_url"] == "/"
    for icon in m["icons"]:
        assert (await client.get(icon["src"], headers=page(client))).status == 200


def test_real_static_has_no_hardcoded_origin():
    for name in ("app.js", "index.html", "offline.html", "relogin.html", "sw.js", "manifest.webmanifest"):
        text = (REAL_STATIC / name).read_text()
        assert "127.0.0.1" not in text and "localhost" not in text and "innerHTML" not in text, name


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_page_title_has_no_zero_count():
    import re
    text = (REAL_STATIC / "app.js").read_text()
    lines = [m.group(0) for m in (re.search(r"const BASE_TITLE = .*;", text), re.search(r"const pageTitle = .*;", text))
             if m]
    assert len(lines) == 2, "app.js defines BASE_TITLE and pageTitle on one line each"
    js = "\n".join(lines) + "\nconsole.log(JSON.stringify([pageTitle(0), pageTitle(3)]));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30).stdout
    assert out.strip() == '["Conversation board","(3) Conversation board"]'
    assert "<title>Conversation board</title>" in (REAL_STATIC / "index.html").read_text()  # before the first board


async def test_ws_jump_only_for_outside_rows(make_client, source):
    calls = []

    def fake_jump(pid, cwd):
        calls.append((pid, cwd))
        if pid == 456:
            raise servermod.JumpError("Can't tell which app it runs in.")
        return "Opened its Ghostty tab."

    c = await make_client(jump_fn=fake_jump)
    source.board = Board(groups=[
        Group("orch-a", "tmux", [mkrow("%5", "orch-a")]),
        Group("outside", "outside", [
            mkrow(None, None, key="pid:123", role="outside", cwd="/w", openable=False),
            mkrow(None, None, key="pid:456", role="outside", cwd="/v", openable=False),
        ]),
    ], ended=[])
    await asyncio.sleep(0.2)
    ws = await connect(c)
    await ws.send_json({"type": "jump", "key": "pid:123"})
    assert await next_msg(ws, "note") == {"type": "note", "message": "Opened its Ghostty tab."}
    await ws.send_json({"type": "jump", "key": "pid:456"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "Can't tell which app it runs in."}
    for key in ("%5", "pid:999", "pid:12a", "pid:", None, 7, ["pid:123"]):
        await ws.send_json({"type": "jump", "key": key})
        assert await next_msg(ws, "error") == {"type": "error", "message": "not an outside conversation"}
    assert calls == [(123, "/w"), (456, "/v")]
    await ws.close()


async def test_ws_jump_unexpected_failure_is_generic(make_client, source):
    def broken(pid, cwd):
        raise OSError("secret detail")

    c = await make_client(jump_fn=broken)
    source.board = Board(groups=[Group("outside", "outside", [
        mkrow(None, None, key="pid:123", role="outside", openable=False)])], ended=[])
    await asyncio.sleep(0.2)
    ws = await connect(c)
    await ws.send_json({"type": "jump", "key": "pid:123"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "jump failed"}
    await ws.close()


async def test_ws_link_opens_through_the_server_and_reports_refusals(make_client, tmp_path):
    calls = []

    def fake_link(url, home):
        calls.append((url, home))
        if url != "https://github.com/acme/app/pull/12":
            raise servermod.LinkError("Not a GitHub pull request link")
        return "Opened in the Chrome profile set for this owner."

    c = await make_client(link_fn=fake_link, home=tmp_path)
    ws = await connect(c)
    await ws.send_json({"type": "link", "url": "https://github.com/acme/app/pull/12"})
    assert (await next_msg(ws, "note"))["message"].startswith("Opened")
    for url in ("https://evil.example/", None, ["x"]):
        await ws.send_json({"type": "link", "url": url})
        assert await next_msg(ws, "error") == {"type": "error", "message": "Not a GitHub pull request link"}
    assert calls[0] == ("https://github.com/acme/app/pull/12", tmp_path) and len(calls) == 4
    await ws.close()


async def test_ws_link_unexpected_failure_is_generic(make_client):
    def broken(url, home):
        raise OSError("secret detail")

    c = await make_client(link_fn=broken)
    ws = await connect(c)
    await ws.send_json({"type": "link", "url": "https://github.com/acme/app/pull/12"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "link failed"}
    await ws.close()


async def test_ws_order_saves_reorders_and_resets(make_client, source, tmp_path):
    path = tmp_path / "order.json"
    c = await make_client(order_path=path)
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow("%5", "orch-a")]),
                                 Group("orch-b", "tmux", [mkrow("%6", "orch-b")])], ended=[])
    await asyncio.sleep(0.2)
    ws = await connect(c)
    await ws.send_json({"type": "order", "keys": ["orch-b", "orch-a"]})
    while True:
        b = (await next_msg(ws, "board"))["board"]
        if b["order"] == ["orch-b", "orch-a"]:
            break
    assert [g["key"] for g in b["groups"]] == ["orch-b", "orch-a"]
    assert json.loads(path.read_text()) == ["orch-b", "orch-a"]
    r = await c.get("/api/board", headers=BEARER)
    assert [g["key"] for g in (await r.json())["groups"]] == ["orch-b", "orch-a"]
    await ws.send_json({"type": "order", "keys": "nope"})
    assert await next_msg(ws, "error") == {"type": "error", "message": "bad order"}
    await ws.send_json({"type": "order", "keys": []})
    while True:
        b = (await next_msg(ws, "board"))["board"]
        if b["order"] == []:
            break
    assert [g["key"] for g in b["groups"]] == ["orch-a", "orch-b"]
    await ws.close()
    c2 = await make_client(order_path=path)  # a restart reads the saved order
    assert c2.app[CTX].order == []


async def test_saved_order_loads_at_start(make_client, tmp_path):
    path = tmp_path / "order.json"
    path.write_text(json.dumps(["x", "y"]))
    c = await make_client(order_path=path)
    assert c.app[CTX].order == ["x", "y"]


async def test_pr_loop_runs_the_refresh(make_client):
    calls = []
    c = await make_client(pr_refresh=lambda: calls.append(1) or 0, pr_seconds=0.05)
    await until(lambda: len(calls) >= 2)
    assert c.app[CTX].pr_task is not None


# ---- New: start an orchestrator from the page ---------------------------------------------------

async def test_ws_new_starts_an_orchestrator_and_focuses_it(fake_claude, make_client, source, tmp_path):
    t = fake_claude.t
    home = tmp_path / "home"
    (home / "git" / "repo").mkdir(parents=True)
    c = await make_client(poll_seconds=3600, claude_cmds=lambda: {"claude": "true", "client": fake_claude.cmd},
                          home=home)
    ws = await connect(c)
    await ws.send_json({"type": "new", "name": "orch-new", "folder": "repo", "profile": "client",
                        "prompt": "Use tmux-orchestrator; $(touch pwned)"})
    await until(fake_claude.ran.exists)
    assert fake_claude.ran.read_text().splitlines() == ["-n", "orch-new", "Use tmux-orchestrator; $(touch pwned)"]
    pane = t.run("display", "-p", "-t", "=orch-new:", "#{pane_id}").strip()
    assert t.run("display", "-p", "-t", pane, "#{pane_start_path}|#{@tmux_claude}").strip() \
        == f"{home / 'git' / 'repo'}|1"
    with pytest.raises(asyncio.TimeoutError):
        await next_msg(ws, "new-done", timeout=0.5)  # not in the board yet: an open would be refused
    source.board = Board(groups=[Group("orch-new", "tmux", [mkrow(pane, "orch-new")])], ended=[])
    assert await next_msg(ws, "new-done") == {"type": "new-done", "started": True}
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": pane}

    fake_claude.ran.unlink()
    await ws.send_json({"type": "new", "name": "orch-new", "folder": "repo"})  # same name: opens it, starts nothing
    assert await next_msg(ws, "new-done") == {"type": "new-done", "started": False}
    assert await next_msg(ws, "focus") == {"type": "focus", "pane": pane}
    assert not fake_claude.ran.exists()
    assert not list(Path(t.tmpdir).rglob("pwned")) and not list(tmp_path.rglob("pwned"))
    await ws.close()


async def test_ws_new_refuses_bad_input_and_foreign_sessions(fake_claude, make_client, source, tmp_path, monkeypatch):
    monkeypatch.setattr(servermod, "RESUME_WAIT", 0.2)
    home = tmp_path / "home"
    (home / "git" / "repo").mkdir(parents=True)
    c = await make_client(claude_cmds=lambda: {"claude": fake_claude.cmd}, home=home)
    ws = await connect(c)
    ok = {"type": "new", "name": "orch-x", "folder": "repo"}
    for change, text in (({"name": "bad name"}, "Name:"), ({"name": None}, "Name:"), ({"folder": "nope"}, "No such"),
                         ({"folder": ""}, "Folder needed"), ({"prompt": "-p x"}, "can't start with -"),
                         ({"profile": "other"}, "Unknown profile"), ({"profile": ["x"]}, "Unknown profile"),
                         ({"name": "t"}, "already exists")):  # "t": the fixture's own session, not on the board
        await ws.send_json({**ok, **change})
        m = await next_msg(ws, "new-error")
        assert text in m["message"], (change, m)
    assert not fake_claude.ran.exists()
    assert fake_claude.t.run("list-sessions", "-F", "#{session_name}").split() == ["t"]
    await ws.close()


async def test_ws_new_form_lists_folders_and_profiles(make_client, source, tmp_path):
    home = tmp_path / "home"
    (home / "git" / "repo").mkdir(parents=True)
    live = tmp_path / "live"
    live.mkdir()
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow("%1", "orch-a", cwd=str(live))])], ended=[])
    c = await make_client(claude_cmds=lambda: {"claude": "claude", "client": "/x/claude-client"}, home=home)
    ws = await connect(c)
    await ws.send_json({"type": "new-form"})
    assert await next_msg(ws, "new-form") == {"type": "new-form", "folders": [str(live), "~/git/repo"],
                                              "profiles": ["claude", "client"]}
    await ws.close()


# ---- Shell panel: /ws/shell -----------------------------------------------------------------------

async def test_shell_socket_needs_the_page_cookie_and_origin(client):
    assert (await client.get("/ws/shell", headers=page(client))).status == 401
    for origin in (f"http://127.0.0.1:{client.bport}", f"http://localhost:{client.bport}", "https://evil.example"):
        assert (await client.get("/ws/shell", headers={**cookie(client), "Origin": origin})).status == 403, origin
    assert (await client.get("/ws/shell", headers=cookie(client))).status == 403  # no Origin at all


async def test_shell_starts_in_the_open_conversations_folder_types_and_adds_tabs(live, make_client, source,
                                                                                  tmp_path, monkeypatch):
    monkeypatch.setattr(servermod, "SHELL_SECONDS", 0.05)
    t = live.t
    t.run("set", "-g", "default-shell", "/bin/sh")  # never the real login shell inside tests
    t.run("set", "-g", "default-command", "cat")
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir(), home.mkdir()
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow(live.pane, "orch-a", cwd=str(repo))])], ended=[])
    c = await make_client(home=home)
    ws = await c.ws_connect("/ws/shell", headers=page_headers(c))
    await ws.send_json({"type": "start", "cols": 90, "rows": 20, "pane": live.pane})
    m = await next_msg(ws, "tabs")
    assert [(x["active"], x["command"]) for x in m["tabs"]] == [(True, "cat")]
    first = m["tabs"][0]["id"]
    assert t.run("display", "-p", "-t", first, "#{session_name}|#{pane_start_path}").strip() == f"board-shell|{repo}"
    (tty, width), = await until(lambda: tmux_clients(t))
    assert width == "90"
    await ws.send_bytes(b"typed-in-shell\r")
    await until(lambda: "typed-in-shell" in t.run("capture-pane", "-p", "-t", first))
    await terminal_bytes_with(ws, b"typed-in-shell")

    await ws.send_json({"type": "tab-new", "pane": "%999"})  # no such conversation: the home folder
    m = await until_msg(ws, "tabs", lambda m: len(m["tabs"]) == 2)
    second = m["tabs"][1]["id"]
    assert m["tabs"][1]["active"] and t.run("display", "-p", "-t", second, "#{pane_start_path}").strip() == str(home)
    await ws.send_json({"type": "tab-select", "id": first})
    await until_msg(ws, "tabs", lambda m: [x["active"] for x in m["tabs"]] == [True, False])
    orch_window = t.run("display", "-p", "-t", live.pane, "#{window_id}").strip()
    await ws.send_json({"type": "tab-select", "id": orch_window})  # a conversation's window is not a shell tab
    assert await next_msg(ws, "shell-error") == {"type": "shell-error", "message": "no such shell tab"}

    t.run("kill-session", "-t", "=board-shell")  # what the last `exit` does
    assert await next_msg(ws, "shell-ended") == {"type": "shell-ended"}
    await ws.send_json({"type": "start", "cols": 90, "rows": 20})
    m = await next_msg(ws, "tabs")
    assert len(m["tabs"]) == 1 and m["tabs"][0]["folder"] == str(home)
    await ws.close()
    await until(lambda: tmux_clients(t) == [])
    assert "board-shell" in t.run("list-sessions", "-F", "#{session_name}")  # the shell outlives the page


async def until_msg(ws, kind, pred, timeout=3.0):
    async def go():
        while True:
            m = await next_msg(ws, kind, timeout)
            if pred(m):
                return m
    return await asyncio.wait_for(go(), timeout)


# ---- Documents: /doc, /api/doc/stat and Cmd+click --------------------------------------------------

def doc_home(tmp_path):
    home = tmp_path / "home"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "report.md").write_text("# Report\n\n<script>x</script>\n")
    (home / "notes" / "keys.json").write_text("{}")
    return home


async def test_doc_page_shows_a_document_to_the_page_only(make_client, tmp_path):
    home = doc_home(tmp_path)
    c = await make_client(home=home)
    path = str(home / "notes" / "report.md")
    assert (await c.get("/doc", params={"path": path}, headers=page(c))).status == 401   # no cookie
    assert (await c.get("/doc", params={"path": path}, headers=BEARER)).status == 200    # board.sh's own login
    r = await c.get("/doc", params={"path": path}, headers=cookie(c))
    body = await r.text()
    assert r.status == 200 and r.content_type == "text/html"
    assert '<h1 id="report">Report</h1>' in body and "<script>x" not in body and "&lt;script&gt;" in body
    assert r.headers["Cache-Control"] == "no-store"
    csp = r.headers["Content-Security-Policy"]
    assert csp.startswith("default-src 'none'") and "frame-ancestors 'none'" in csp and "unsafe" not in csp
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["X-Content-Type-Options"] == "nosniff"
    for bad in (str(home / "notes" / "keys.json"), str(home / "notes" / "none.md"), "/etc/hosts", "notes/report.md",
                str(tmp_path / "outside.md"), "", path + "\x00"):
        r = await c.get("/doc", params={"path": bad}, headers=cookie(c))
        text = await r.text()
        assert r.status == 404 and "Report" not in text and (not bad or bad not in text), bad
        assert r.headers["Content-Security-Policy"].startswith("default-src 'none'")


async def test_doc_stat_changes_with_the_file(make_client, tmp_path):
    home = doc_home(tmp_path)
    c = await make_client(home=home)
    path = home / "notes" / "report.md"
    assert (await c.get("/api/doc/stat", params={"path": str(path)}, headers=page(c))).status == 401
    first = await (await c.get("/api/doc/stat", params={"path": str(path)}, headers=cookie(c))).json()
    path.write_text("# Report, longer now\n")
    second = await (await c.get("/api/doc/stat", params={"path": str(path)}, headers=cookie(c))).json()
    assert first["stamp"] and second["stamp"] and first != second
    r = await c.get("/api/doc/stat", params={"path": str(home / "notes" / "keys.json")}, headers=cookie(c))
    assert r.status == 404 and await r.json() == {"stamp": None}


async def test_cmd_click_finds_the_wrapped_path_in_the_pane_under_it(live, make_client, source, tmp_path):
    home = doc_home(tmp_path)
    report = home / "notes" / "report.md"
    t = live.t
    c = await make_client(home=home, poll_seconds=3600)
    ws = await connect(c)
    await ws.send_json({"type": "doc-at", "col": 3, "row": 0})        # nothing is open yet
    assert await next_msg(ws, "doc-none") == {"type": "doc-none"}
    await ws.send_json({"type": "resize", "cols": 100, "rows": 30})
    await ws.send_json({"type": "open", "pane": live.pane})
    await next_msg(ws, "board")
    other = t.run("split-window", "-h", "-d", "-P", "-F", "#{pane_id}", "-t", live.pane, "cat").strip()
    t.run("send-keys", "-t", other, "-l", f"see {report} now")        # the right pane is too narrow for the path
    lines = await until(lambda: (lambda ls: ls if any(x.rstrip().endswith("report.md now") for x in ls) else None)(
        t.run("capture-pane", "-p", "-t", other).split("\n")))
    start = next(i for i, x in enumerate(lines) if x.startswith("see "))
    end = next(i for i, x in enumerate(lines) if x.rstrip().endswith("report.md now"))
    assert end > start                                                 # it did wrap
    left, top = (int(x) for x in t.run("display", "-p", "-t", other, "#{pane_left} #{pane_top}").split())
    want = {"type": "doc", "url": "/doc?path=" + str(report.resolve())}
    for row, col in ((start, 6), (end, 1)):                            # the first line of the path, and its last
        await ws.send_json({"type": "doc-at", "col": left + col, "row": top + row})
        assert await next_msg(ws, "doc") == want
    await ws.send_json({"type": "doc-at", "col": left, "row": top + start})   # the word "see"
    assert await next_msg(ws, "doc-none") == {"type": "doc-none"}
    await ws.send_json({"type": "doc-at", "col": 2, "row": top + start})      # the other pane, which shows no path
    assert await next_msg(ws, "doc-none") == {"type": "doc-none"}
    for bad in ({"col": "6", "row": 1}, {"col": -1, "row": 1}, {"col": True, "row": 1}, {"col": 10 ** 6, "row": 1},
                {}):
        await ws.send_json({"type": "doc-at", **bad})
        assert await next_msg(ws, "doc-none") == {"type": "doc-none"}
    await ws.close()



# --- POST /api/rename ---

def rename_board(source, **row_kw):
    source.board = Board(groups=[Group("orch-a", "tmux", [
        mkrow("%5", "orch-a", **{"session_id": "sid-1", **row_kw}),
        mkrow("%6", "orch-a", role="agent", session_id="sid-2"),
    ]), Group("outside", "outside", [mkrow(None, None, key="pid:7", role="outside")])], ended=[])


@pytest.fixture
def rename_calls(monkeypatch):
    calls = []

    def fake(old, new, pane, state, has_claude):
        calls.append((old, new, pane, state, has_claude))
        return {"tmux": "renamed", "claude": "renamed", "reason": None}

    monkeypatch.setattr(servermod, "rename_orchestrator", fake)
    return calls


async def test_api_rename_runs_for_a_root_orchestrator_pane(client, source, rename_calls):
    rename_board(source)
    await asyncio.sleep(0.2)
    for headers in (BEARER, page_headers(client)):
        rename_calls.clear()
        r = await client.post("/api/rename", headers=headers, json={"pane": "%5", "name": "orch-b"})
        assert r.status == 200
        assert await r.json() == {"tmux": "renamed", "claude": "renamed", "reason": None}
        assert rename_calls == [("orch-a", "orch-b", "%5", State.YOUR_TURN, True)]


async def test_api_rename_refuses_other_auth_and_origins(client, source, rename_calls):
    rename_board(source)
    await asyncio.sleep(0.2)
    body = {"pane": "%5", "name": "orch-b"}
    assert (await client.post("/api/rename", json=body)).status == 401
    assert (await client.post("/api/rename", headers=page(client), json=body)).status == 401
    assert (await client.post("/api/rename", headers={"Cookie": f"board_auth={TOKEN}"}, json=body)).status == 401
    assert (await client.post("/api/rename", headers={**page(client), **BEARER}, json=body)).status == 401
    for origin in (f"http://127.0.0.1:{client.bport}", f"http://localhost:{client.bport}", "http://evil.example"):
        h = {**cookie(client), "Origin": origin}
        assert (await client.post("/api/rename", headers=h, json=body)).status == 403, origin
    assert (await client.post("/api/rename", headers=cookie(client), json=body)).status == 403  # no Origin
    assert rename_calls == []


async def test_api_rename_validates_the_name_with_the_rule_new_uses(client, source, rename_calls):
    rename_board(source)
    await asyncio.sleep(0.2)
    for bad in ("", "-x", "a b", "a.b", "a:b", "x" * 65, "a;b", None, 5, ["a"]):
        r = await client.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": bad})
        assert r.status == 400, bad
        assert "Name:" in (await r.json())["error"]
    assert (await client.post("/api/rename", headers=BEARER, json={"pane": "%5"})).status == 400
    assert (await client.post("/api/rename", headers=BEARER, data=b"not json")).status == 400
    assert (await client.post("/api/rename", headers=BEARER, json=["%5"])).status == 400
    assert rename_calls == []


async def test_api_rename_only_for_a_listed_root_orchestrator(client, source, rename_calls):
    rename_board(source)
    await asyncio.sleep(0.2)
    for pane in ("%6", "%99", "pid:7", "%5; rm", "", None, 5):  # an agent pane, unknown, outside, junk
        r = await client.post("/api/rename", headers=BEARER, json={"pane": pane, "name": "orch-b"})
        assert r.status == 404, pane
    assert rename_calls == []
    source.board = Board(groups=[], ended=[])
    await asyncio.sleep(0.2)
    assert (await client.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-b"})).status == 404


async def test_api_rename_conflict_is_409_and_failure_500(client, source, monkeypatch):
    rename_board(source)
    await asyncio.sleep(0.2)

    def clash(*a):
        raise servermod.RenameConflict("orch-b")

    monkeypatch.setattr(servermod, "rename_orchestrator", clash)
    r = await client.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-b"})
    assert r.status == 409 and "already exists" in (await r.json())["error"]

    def boom(*a):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(servermod, "rename_orchestrator", boom)
    r = await client.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-b"})
    assert r.status == 500 and await r.json() == {"error": "rename failed"}


async def test_api_rename_passes_the_rows_state_and_claude(client, source, rename_calls):
    rename_board(source, state=State.WORKING, session_id=None)
    await asyncio.sleep(0.2)
    await client.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-b"})
    assert rename_calls == [("orch-a", "orch-b", "%5", State.WORKING, False)]


async def test_api_rename_keeps_the_dragged_place(make_client, source, rename_calls, tmp_path):
    order = tmp_path / "order.json"
    order.write_text(json.dumps(["other", "orch-a", "last"]))
    c = await make_client(order_path=order)
    rename_board(source)
    await asyncio.sleep(0.2)
    assert (await c.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-b"})).status == 200
    assert json.loads(order.read_text()) == ["other", "orch-b", "last"]


async def test_api_rename_a_no_op_leaves_the_order_alone(make_client, source, monkeypatch, tmp_path):
    order = tmp_path / "order.json"
    order.write_text(json.dumps(["orch-a"]))
    monkeypatch.setattr(servermod, "rename_orchestrator", lambda *a: {
        "tmux": "unchanged", "claude": "skipped", "reason": "the name is already that"})
    c = await make_client(order_path=order)
    rename_board(source)
    await asyncio.sleep(0.2)
    r = await c.post("/api/rename", headers=BEARER, json={"pane": "%5", "name": "orch-a"})
    assert r.status == 200 and (await r.json())["tmux"] == "unchanged"
    assert json.loads(order.read_text()) == ["orch-a"]


async def test_api_rename_end_to_end_on_a_private_tmux(isolated_tmux, client, source, monkeypatch):
    t = isolated_tmux
    t.run("new-session", "-d", "-s", "orch-a", "-x", "100", "-y", "30", "cat")
    pane = t.run("display", "-p", "-t", "=orch-a:", "#{pane_id}").strip()
    source.board = Board(groups=[Group("orch-a", "tmux", [mkrow(pane, "orch-a", session_id="sid-1")])], ended=[])
    await asyncio.sleep(0.2)
    monkeypatch.setattr("board.rename.ENTER_DELAY", 0.05)
    r = await client.post("/api/rename", headers=BEARER, json={"pane": pane, "name": "orch-b"})
    assert r.status == 200 and await r.json() == {"tmux": "renamed", "claude": "renamed", "reason": None}
    assert t.run("list-sessions", "-F", "#{session_name}").split().count("orch-b") == 1
    await until(lambda: "/rename orch-b" in t.run("capture-pane", "-p", "-t", pane))
    r = await client.post("/api/rename", headers=BEARER, json={"pane": pane, "name": "t"})
    assert r.status == 409
