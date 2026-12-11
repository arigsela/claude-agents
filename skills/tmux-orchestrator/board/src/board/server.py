"""Local aiohttp server: token login, board snapshot, WebSocket push and the poll loop."""
import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from aiohttp import WSCloseCode, WSMsgType, web

from .auth import (COOKIE, COOKIE_MAX_AGE, authed, bearer_ok, host_ok, load_or_create_token,
                   origin_ok, token_matches)
from .checkpoint import WordCache
from .collect import collect
from .config import DEFAULT_PORT, state_dir
from .model import Board, Seen, to_json

log = logging.getLogger("board")

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
PUBLIC_PATHS = {"/healthz", "/login", "/manifest.webmanifest", "/sw.js", "/offline.html"}
CTX = web.AppKey("ctx", SimpleNamespace)
NO_STORE = {"Cache-Control": "no-store"}

LOGIN_HELP = (
    "Board login failed.\n"
    "Run `board.sh open` to open the board with a fresh login link.\n"
)


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/static/")


@web.middleware
async def guard(request: web.Request, handler):
    app = request.app
    if not host_ok(request, app[CTX].port):
        return web.Response(status=421, text="misdirected request")
    if _is_public(request.path):
        return await handler(request)
    token = app[CTX].token
    if not authed(request, token):
        return web.Response(status=401, text="unauthorized", headers=NO_STORE)
    # Cookies ride along on cross-site requests; Bearer headers do not.
    needs_origin = (request.method not in ("GET", "HEAD", "OPTIONS")
                    or request.headers.get("Upgrade", "").lower() == "websocket"
                    or request.path == "/ws")
    if needs_origin and not bearer_ok(request, token):
        if not origin_ok(request, app[CTX].port):
            return web.Response(status=403, text="bad origin")
    return await handler(request)


SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


async def add_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    for k, v in SECURITY_HEADERS.items():
        response.headers[k] = v


async def healthz(request: web.Request) -> web.Response:
    return web.Response(text="ok")


async def login(request: web.Request) -> web.Response:  # redirects by raising
    if not token_matches(request.query.get("t"), request.app[CTX].token):
        return web.Response(status=403, text=LOGIN_HELP, headers=NO_STORE)
    resp = web.HTTPFound("/")
    resp.set_cookie(COOKIE, request.app[CTX].token, max_age=COOKIE_MAX_AGE, path="/",
                    httponly=True, samesite="Strict")
    raise resp


def _file(relative: str, headers: dict | None = None) -> web.StreamResponse:
    path = (STATIC_DIR / relative).resolve()
    if STATIC_DIR.resolve() not in path.parents or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers=headers)


async def index(request: web.Request) -> web.StreamResponse:
    return _file("index.html", NO_STORE)


def _static_root(name: str):
    async def handler(request: web.Request) -> web.StreamResponse:
        return _file(name)
    return handler


async def static_file(request: web.Request) -> web.StreamResponse:
    return _file(request.match_info["path"])


def snapshot(app: web.Application) -> str | None:
    board = app[CTX].board
    if board is None:
        return None
    return json.dumps({"type": "board", "board": to_json(board, app[CTX].seen)}, sort_keys=True)


async def api_board(request: web.Request) -> web.Response:
    app = request.app
    board = app[CTX].board
    if board is None:
        try:
            board = await asyncio.to_thread(app[CTX].collect_fn)
        except Exception as e:  # noqa: BLE001
            log.warning("collect failed: %s", type(e).__name__)
            return web.json_response({"error": "unavailable"}, status=503, headers=NO_STORE)
        app[CTX].board = board
    return web.json_response(to_json(board, app[CTX].seen), headers=NO_STORE,
                             dumps=lambda o: json.dumps(o, sort_keys=True))


async def broadcast(app: web.Application, text: str) -> None:
    for ws in list(app[CTX].clients):
        try:
            await ws.send_str(text)
        except Exception:  # noqa: BLE001 - a dead client must not stop the others
            app[CTX].clients.discard(ws)


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    app[CTX].clients.add(ws)
    try:
        if app[CTX].board is None:
            try:
                app[CTX].board = await asyncio.to_thread(app[CTX].collect_fn)
            except Exception as e:  # noqa: BLE001
                log.warning("collect failed: %s", type(e).__name__)
        text = snapshot(app)
        if text is not None:
            await ws.send_str(text)
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
            # Task 10 handles open, resize, resume and terminal bytes here.
    finally:
        app[CTX].clients.discard(ws)
    return ws


async def poll_loop(app: web.Application) -> None:
    while True:
        try:
            board = await asyncio.to_thread(app[CTX].collect_fn)
            app[CTX].board = board
            text = snapshot(app)
            if text != app[CTX].last_json:
                app[CTX].last_json = text
                await broadcast(app, text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the loop must survive anything
            log.warning("poll failed: %s", type(e).__name__)
        await asyncio.sleep(app[CTX].poll_seconds)


async def on_startup(app: web.Application) -> None:
    app[CTX].poller = asyncio.create_task(poll_loop(app))


async def _stop(app: web.Application) -> None:
    poller = app[CTX].poller
    if poller is not None:
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)
    for ws in list(app[CTX].clients):
        await ws.close(code=WSCloseCode.GOING_AWAY)


async def on_shutdown(app: web.Application) -> None:
    await _stop(app)  # before aiohttp waits for open handlers


async def on_cleanup(app: web.Application) -> None:
    await _stop(app)  # backstop


def make_app(token: str, port: int, collect_fn: Callable[[], Board],
             poll_seconds: float = 2.0) -> web.Application:
    app = web.Application(middlewares=[guard])
    app[CTX] = SimpleNamespace(token=token, port=port, collect_fn=collect_fn, poll_seconds=poll_seconds,
                               seen=Seen(), board=None, last_json=None, clients=set(), poller=None)
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/login", login)
    app.router.add_get("/", index)
    app.router.add_get("/api/board", api_board)
    app.router.add_get("/ws", ws_handler)
    for name in ("manifest.webmanifest", "sw.js", "offline.html"):
        app.router.add_get("/" + name, _static_root(name))
    app.router.add_get("/static/{path:.+}", static_file)
    app.on_startup.append(on_startup)
    app.on_response_prepare.append(add_security_headers)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="board")
    default_port = int(os.environ.get("BOARD_PORT", DEFAULT_PORT))
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    token = load_or_create_token(state_dir(Path.home()))
    words = WordCache()
    app = make_app(token, args.port, lambda: collect(Path.home(), datetime.now(), words))
    log.info("board listening on 127.0.0.1:%d", args.port)
    web.run_app(app, host="127.0.0.1", port=args.port, access_log=None, print=None)
