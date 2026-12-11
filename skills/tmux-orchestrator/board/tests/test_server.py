import asyncio
import socket

import pytest

from board.model import Board, Group, Row, State
from board.server import make_app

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

    def __call__(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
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


COOKIE = {"Cookie": f"board_auth={TOKEN}"}
BEARER = {"Authorization": f"Bearer {TOKEN}"}


async def test_healthz(client):
    r = await client.get("/healthz")
    assert r.status == 200 and await r.text() == "ok"


async def test_bad_host_421(client):
    for host in ("evil.com", f"localhost:{client.bport}", f"127.0.0.1:{client.bport + 1}"):
        assert (await client.get("/healthz", headers={"Host": host})).status == 421
    assert (await client.get("/healthz", skip_auto_headers=["Host"], headers={"Host": ""})).status == 421


async def test_unauthenticated_401(client):
    assert (await client.get("/", allow_redirects=False)).status == 401
    assert (await client.get("/api/board")).status == 401
    assert (await client.get("/api/board", headers={"Cookie": "board_auth="})).status == 401


async def test_login_sets_cookie_and_redirects(client):
    r = await client.get(f"/login?t={TOKEN}", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/"
    c = r.headers["Set-Cookie"]
    for part in ("board_auth=", "HttpOnly", "SameSite=Strict", "Max-Age=2592000", "Path=/"):
        assert part in c


async def test_bad_token_403_no_echo(client):
    r = await client.get("/login?t=zzz-secret-probe")
    body = await r.text()
    assert r.status == 403 and "board.sh open" in body and "zzz-secret-probe" not in body
    assert "Set-Cookie" not in r.headers


async def test_api_board_cookie_no_store(client):
    r = await client.get("/api/board", headers=COOKIE)
    assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
    assert set(await r.json()) == {"groups", "ended", "badge"}


async def test_api_board_has_no_text_fields(client, source):
    source.board = Board(groups=[Group("orch-a", "tmux", [
        Row(key="k", name="orch-a-agent1", title="t", cwd="/x", profile="claude", role="agent",
            state=State.WORKING, since=None, word=None, pane="%1", session="orch-a",
            openable=True, resume_command=None, resume_button=False, session_id=None)])], ended=[])
    await asyncio.sleep(0.3)  # one poll picks the new board up
    j = await (await client.get("/api/board", headers=COOKIE)).json()
    row = j["groups"][0]["rows"][0]
    assert "text" not in row and "message" not in row and "screen" not in row


async def test_bearer_works_without_origin(client):
    assert (await client.get("/api/board", headers=BEARER)).status == 200
    ws = await client.ws_connect("/ws", headers=BEARER)
    assert (await ws.receive_json())["type"] == "board"
    await ws.close()


async def test_ws_rejects_wrong_origin(client):
    for origin in (None, "http://evil.com", f"http://localhost:{client.bport}"):
        h = dict(COOKIE)
        if origin:
            h["Origin"] = origin
        r = await client.get("/ws", headers=h)
        assert r.status == 403


async def test_cookie_post_needs_origin(client):
    r = await client.post("/api/open", headers=COOKIE, json={})
    assert r.status == 403
    r = await client.post("/api/open", headers=BEARER, json={})
    assert r.status != 403 and r.status != 401  # route arrives in Task 10: 404 or 405 is fine


async def test_ws_sends_board_on_connect(client):
    h = {**COOKIE, "Origin": f"http://127.0.0.1:{client.bport}"}
    ws = await client.ws_connect("/ws", headers=h)
    m = await ws.receive_json()
    assert m["type"] == "board" and "groups" in m["board"]
    await ws.close()


async def test_ws_broadcast_on_change_only(client, source):
    h = {**COOKIE, "Origin": f"http://127.0.0.1:{client.bport}"}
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
    h = {**COOKIE, "Origin": f"http://127.0.0.1:{client.bport}"}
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
    (tmp_path / "static" / "x.js").write_bytes(b"var x;")
    (tmp_path.parent / "secret.txt").write_bytes(b"outside")
    monkeypatch.setattr("board.server.STATIC_DIR", tmp_path)
    r = await client.get("/", headers=COOKIE)
    assert r.status == 200 and await r.read() == b"<html>idx</html>"
    assert r.headers["Cache-Control"] == "no-store"
    assert (await client.get("/")).status == 401
    r = await client.get("/sw.js")
    assert r.status == 200 and await r.read() == b"// sw"
    r = await client.get("/static/static/x.js")
    assert r.status == 200 and await r.read() == b"var x;"
    assert (await client.get("/offline.html")).status == 404
    assert (await client.get("/static/missing.js")).status == 404
    from yarl import URL
    for raw in ("/static/..%2fsecret.txt", "/static/%2e%2e/secret.txt"):
        assert (await client.get(URL(raw, encoded=True))).status == 404


async def test_security_headers_on_every_response(client):
    want = {
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    responses = [
        await client.get("/", headers=COOKIE),
        await client.get("/", allow_redirects=False),
        await client.get("/api/board", headers=COOKIE),
        await client.get("/login?t=bad"),
        await client.get(f"/login?t={TOKEN}", allow_redirects=False),
        await client.get("/healthz"),
        await client.get("/healthz", headers={"Host": "evil.com"}),
        await client.get("/static/none.js"),
        await client.get("/nope", headers=COOKIE),
    ]
    assert [r.status for r in responses][5:7] == [200, 421]
    for r in responses:
        for k, v in want.items():
            assert r.headers.get(k) == v, (r.status, k)


async def test_shutdown_closes_open_ws_promptly(client):
    h = {**COOKIE, "Origin": f"http://127.0.0.1:{client.bport}"}
    ws = await client.ws_connect("/ws", headers=h)
    await ws.receive_json()
    await asyncio.wait_for(client.app.shutdown(), 2)
    msg = await asyncio.wait_for(ws.receive(), 2)
    assert msg.type.name in ("CLOSE", "CLOSING", "CLOSED")


async def test_cookie_unsafe_methods_need_origin(client):
    for method in ("put", "delete", "patch", "post"):
        r = await getattr(client, method)("/api/board", headers=COOKIE)
        assert r.status == 403, method
    # Origin present: guard passes (route has no such method: 405, not 403)
    ok = {**COOKIE, "Origin": f"http://127.0.0.1:{client.bport}"}
    assert (await client.put("/api/board", headers=ok)).status == 405
    assert (await client.post("/api/board", headers=ok)).status == 405
    assert (await client.delete("/api/board", headers=BEARER)).status == 405
    # Upgrade header on any path needs Origin too
    r = await client.get("/api/board", headers={**COOKIE, "Upgrade": "websocket"})
    assert r.status == 403
