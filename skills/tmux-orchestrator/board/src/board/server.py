"""Local aiohttp server: token login, board snapshot, WebSocket push, the poll loop, terminals, open, resume, jump."""
import argparse
import asyncio
import json
import logging
import os
import re
import socket
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple, TypeVar

from aiohttp import WSCloseCode, WSMsgType, web

from . import docs, shell
from .auth import (COOKIE, COOKIE_MAX_AGE, authed, bearer_ok, host_kind, load_or_create_token, origin_ok,
                   page_host, token_matches)
from .checkpoint import WordCache
from .collect import collect
from .config import DEFAULT_PORT, profiles, state_dir
from .ended import tmux_safe_name
from .jump import JumpError, jump
from .launch import (LaunchError, clean_name, clean_prompt, folder_choices, new_orchestrator,
                     resolve_folder)
from .model import Board, Row, Seen, to_json
from .order import clean_keys, load_order, save_order
from .links import LinkError, open_link
from .prlist import PrBook
from .prs import PrLinkCache, PrStatusCache
from .rename import RenameConflict, rename_orchestrator
from .resume import ResumeConflict, resume_orchestrator, root_pane_of
from .schedule import ScheduleCache
from .term import PANE_RE, TermError, TmuxClient
from .usage import UsageStore

log = logging.getLogger("board")

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
PUBLIC_PATHS = {"/healthz", "/login", "/manifest.webmanifest", "/sw.js", "/offline.html"}
BROWSER_PATHS = (PUBLIC_PATHS - {"/healthz"}) | {"/"}  # and /static/*: what a window loads
CTX = web.AppKey("ctx", SimpleNamespace)
NO_STORE = {"Cache-Control": "no-store"}
OUTBOX_MAX = 32        # text frames queued for one page; a page this far behind has stopped reading
RESUME_WAIT = 5.0      # seconds a resumed root pane gets to appear in the board before focus is sent
OPEN_WAIT = 8.0        # seconds /api/open waits for a new session to appear (board.sh's curl allows 15)
MAX_COLS = MAX_ROWS = 1000
PENDING_FOCUS_TTL = 60.0  # seconds a focus from /api/open waits for a page to connect
COOKIE_MARGIN = 3600.0    # seconds of life a cookie must have left for board.sh to count on it
PR_SECONDS = 15.0  # seconds between PR status rounds; each PR is looked up at most every prs.TTL
OUTSIDE_KEY_RE = re.compile(r"pid:(\d{1,10})")  # an outside row's key
_clock = time.monotonic
_wall = time.time         # cookie ages: wall time, which counts the time the Mac slept
T = TypeVar("T")

LOGIN_HELP = (
    "Board login failed.\n"
    "Run `board.sh open` to open the board with a fresh login link.\n"
)


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/static/")


def _browser_path(path: str) -> bool:
    return path in BROWSER_PATHS or path.startswith("/static/")


@web.middleware
async def guard(request: web.Request, handler):
    """board.localhost:<port> is the page: cookie only, Origin checked. 127.0.0.1:<port> is board.sh's: Bearer only,
    and a browser that lands there is sent to board.localhost before any cookie is set. Any other Host: 421."""
    app = request.app
    port, token = app[CTX].port, app[CTX].token
    kind = host_kind(request, port)
    if kind is None:
        return web.Response(status=421, text="misdirected request")
    if request.path == "/healthz":
        return await handler(request)
    if kind == "api":
        if request.path != "/login" and authed(request, token, port):
            return await handler(request)
        if request.method in ("GET", "HEAD") and _browser_path(request.path):
            return web.Response(status=302, headers={"Location": f"http://{page_host(port)}{request.path_qs}",
                                                     **NO_STORE})
        return web.Response(status=401, text="unauthorized", headers=NO_STORE)
    if _is_public(request.path):
        return await handler(request)
    if not authed(request, token, port):
        if request.path == "/" and request.method in ("GET", "HEAD"):  # a window opening the board: say how
            return web.Response(status=401, text=(STATIC_DIR / "relogin.html").read_text(),
                                content_type="text/html", headers=NO_STORE)
        return web.Response(status=401, text="unauthorized", headers=NO_STORE)
    # The cookie rides along on cross-site requests: anything that changes state, and the WebSocket, needs Origin.
    needs_origin = (request.method not in ("GET", "HEAD", "OPTIONS")
                    or request.headers.get("Upgrade", "").lower() == "websocket"
                    or request.path in ("/ws", "/ws/shell"))
    if needs_origin and not origin_ok(request, port):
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
        if k == "Content-Security-Policy" and response.headers.get(k) == DOC_CSP:
            continue  # a document page brings a stricter policy, which also has frame-ancestors 'none'
        response.headers[k] = v


async def healthz(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def _set_cookie(app: web.Application, resp: web.StreamResponse) -> None:
    """Issue the login cookie (again): 30 days from now. The server notes when it runs out, for board.sh."""
    resp.set_cookie(COOKIE, app[CTX].token, max_age=COOKIE_MAX_AGE, path="/", httponly=True, samesite="Strict")
    app[CTX].cookie_until = _wall() + COOKIE_MAX_AGE


async def login(request: web.Request) -> web.Response:  # redirects by raising; guard lets only board.localhost in
    if not token_matches(request.query.get("t"), request.app[CTX].token):
        return web.Response(status=403, text=LOGIN_HELP, headers=NO_STORE)
    resp = web.HTTPFound("/")
    _set_cookie(request.app, resp)
    raise resp


def _file(relative: str, headers: dict | None = None) -> web.StreamResponse:
    path = (STATIC_DIR / relative).resolve()
    if STATIC_DIR.resolve() not in path.parents or not path.is_file():
        raise web.HTTPNotFound()
    # no-cache: the browser keeps its copy but asks first, so a reload always gets the page's current script
    return web.FileResponse(path, headers=headers or {"Cache-Control": "no-cache"})


async def index(request: web.Request) -> web.StreamResponse:
    resp = _file("index.html", NO_STORE)
    if host_kind(request, request.app[CTX].port) == "page":  # a window (cookie): sliding, so monthly use stays in
        _set_cookie(request.app, resp)
    return resp


async def api_cookie(request: web.Request) -> web.Response:
    """board.sh: is the browser's cookie known good? The installed app can't be handed the login link."""
    app = request.app
    if not bearer_ok(request, app[CTX].token):
        return web.json_response({"error": "bearer only"}, status=403, headers=NO_STORE)
    return web.json_response({"fresh": app[CTX].cookie_until - _wall() > COOKIE_MARGIN}, headers=NO_STORE)


def _static_root(name: str):
    async def handler(request: web.Request) -> web.StreamResponse:
        return _file(name)
    return handler


# A document page: the board's own script and style, nothing from anywhere else, no inline code.
DOC_CSP = ("default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self'; "
           "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
DOC_HEADERS = {**NO_STORE, "Content-Security-Policy": DOC_CSP}


def _doc_path(request: web.Request) -> Path:
    """The file a document request names, checked. Raises DocError."""
    raw = request.query.get("path", "")
    if not raw.startswith("/") or "\x00" in raw or len(raw) > 4096:
        raise docs.DocError("No such file")
    return docs.allowed(raw, request.app[CTX].home)


async def doc_page(request: web.Request) -> web.Response:
    """A document a conversation named, formatted. The page host and cookie only (guard)."""
    home = request.app[CTX].home
    try:
        path = _doc_path(request)
        text = await asyncio.to_thread(docs.page, path, home)
    except docs.DocError as e:
        return web.Response(status=404, text=docs.problem_page(str(e)), content_type="text/html",
                            headers=DOC_HEADERS)
    except OSError:
        return web.Response(status=404, text=docs.problem_page("No such file"), content_type="text/html",
                            headers=DOC_HEADERS)
    return web.Response(text=text, content_type="text/html", headers=DOC_HEADERS)


async def api_doc_stat(request: web.Request) -> web.Response:
    """What an open document page polls: a value that changes when the file does."""
    try:
        return web.json_response({"stamp": docs.stamp(_doc_path(request))}, headers=NO_STORE)
    except (docs.DocError, OSError):
        return web.json_response({"stamp": None}, status=404, headers=NO_STORE)


async def doc_at(app: web.Application, conn: "Conn", col, row) -> None:
    """Cmd+click in a terminal: tell the page which document is named there, if one is."""
    path = None
    if conn.term is not None and conn.term.alive:
        try:
            path = await docs.at(conn.term.tty, col, row, app[CTX].home)
        except OSError:
            path = None
    if path is None:
        conn.post(json.dumps({"type": "doc-none"}))
        return
    log.info("doc opened kind=%s", path.suffix.lower())
    conn.post(json.dumps({"type": "doc", "url": docs.doc_url(path)}))


async def static_file(request: web.Request) -> web.StreamResponse:
    return _file(request.match_info["path"])


def snapshot(app: web.Application) -> str | None:
    board = app[CTX].board
    if board is None:
        return None
    return json.dumps({"type": "board", "board": to_json(board, app[CTX].seen, app[CTX].order)}, sort_keys=True)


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
    return web.json_response(to_json(board, app[CTX].seen, app[CTX].order), headers=NO_STORE,
                             dumps=lambda o: json.dumps(o, sort_keys=True))


class Conn:
    """One page: its WebSocket, a bounded queue of text frames, and its own tmux client (started on first open)."""

    def __init__(self, ws: web.WebSocketResponse, transport: asyncio.BaseTransport | None) -> None:
        self.ws = ws
        self.transport = transport
        self.outbox: asyncio.Queue[str] = asyncio.Queue(OUTBOX_MAX)
        self.sender = asyncio.create_task(self._send_text())
        self.term: TmuxClient | None = None
        self.pump: asyncio.Task | None = None
        self.cols, self.rows = 80, 24
        self._closer: asyncio.Future | None = None

    def post(self, text: str) -> bool:
        try:
            self.outbox.put_nowait(text)
        except asyncio.QueueFull:
            return False
        return True

    def drop(self) -> None:
        """Cut the connection without waiting on it; the handler then cleans up."""
        if self.transport is not None:
            self.transport.abort()

    async def _send_text(self) -> None:
        try:
            while True:
                await self.ws.send_str(await self.outbox.get())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the page is gone
            self.drop()

    async def _send_terminal(self, term: TmuxClient) -> None:
        # A slow page only stalls this task; the client's bounded buffer then pauses reading the pty.
        try:
            while data := await term.read():
                await self.ws.send_bytes(data)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the page is gone
            self.drop()

    def write(self, data: bytes) -> None:
        if self.term is not None:
            self.term.write(data)

    def resize(self, cols, rows) -> None:
        if not (_dim(cols, MAX_COLS) and _dim(rows, MAX_ROWS)):
            return
        self.cols, self.rows = cols, rows
        if self.term is not None:
            self.term.resize(cols, rows)

    async def ensure_term(self, session: str) -> TmuxClient:
        if self.term is not None and self.term.alive:
            return self.term
        await self._close_term()  # it exited: reap it, then start again
        term = TmuxClient()
        await term.start(session, self.cols, self.rows)
        self.term = term
        self.pump = asyncio.create_task(self._send_terminal(term))
        return term

    async def _close_term(self) -> None:
        pump, term = self.pump, self.term
        self.pump = self.term = None
        if pump is not None:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
        if term is not None:
            await term.close()

    def close(self) -> asyncio.Future:
        """Start closing once; the future is done when the tmux client is detached. Await it shielded."""
        if self._closer is None:
            self._closer = asyncio.ensure_future(self._close())
        return self._closer

    async def _close(self) -> None:
        self.sender.cancel()
        await asyncio.gather(self.sender, return_exceptions=True)
        await self._close_term()


def _dim(v, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= hi


def _error(message: str) -> str:
    return json.dumps({"type": "error", "message": message})


def _focus(pane: str) -> str:
    return json.dumps({"type": "focus", "pane": pane})


def _note(message: str) -> str:
    return json.dumps({"type": "note", "message": message})


async def broadcast(app: web.Application, text: str) -> None:
    """Queue text for every page without waiting on any; a page whose queue is full is dropped."""
    for conn in list(app[CTX].clients):
        if not conn.post(text):
            log.warning("page dropped: not reading")
            app[CTX].clients.discard(conn)
            conn.drop()


async def push_board(app: web.Application) -> None:
    text = snapshot(app)
    if text is not None and text != app[CTX].last_json:
        app[CTX].last_json = text
        await broadcast(app, text)


async def refresh(app: web.Application) -> Board:
    board = await asyncio.to_thread(app[CTX].collect_fn)
    app[CTX].board = board
    await push_board(app)
    return board


async def ensure_board(app: web.Application) -> Board | None:
    if app[CTX].board is None:
        try:
            app[CTX].board = await asyncio.to_thread(app[CTX].collect_fn)
        except Exception as e:  # noqa: BLE001
            log.warning("collect failed: %s", type(e).__name__)
    return app[CTX].board


async def focus_pages(app: web.Application, pane: str) -> None:
    """Focus the pane on every page, or on the next page to connect when none is open."""
    if app[CTX].clients:
        await broadcast(app, _focus(pane))
    else:
        app[CTX].pending_focus = (_focus(pane), _clock())


def openable_row(board: Board | None, pane) -> Row | None:
    if board is None or not isinstance(pane, str) or not PANE_RE.fullmatch(pane):
        return None
    for g in board.groups:
        for r in g.rows:
            if r.pane == pane and r.openable and r.session:
                return r
    return None


def root_pane(board: Board | None, session) -> str | None:
    if board is None or not isinstance(session, str):
        return None
    for g in board.groups:
        if g.kind == "tmux" and g.key == session and g.rows:
            return g.rows[0].pane  # build_board puts the root first
    return None


def rename_target(board: Board | None, pane) -> tuple[str, Row] | None:
    """(tmux session name, head row) when pane is the root pane of a tmux group in the board and an orchestrator."""
    if board is None or not isinstance(pane, str) or not PANE_RE.fullmatch(pane):
        return None
    for g in board.groups:
        if g.kind == "tmux" and g.rows and g.rows[0].pane == pane and g.rows[0].role == "orchestrator":
            return g.key, g.rows[0]
    return None


def outside_target(board: Board | None, key) -> tuple[int, str] | None:
    """(pid, cwd) of an outside row in the current board, by its key."""
    if board is None or not isinstance(key, str):
        return None
    m = OUTSIDE_KEY_RE.fullmatch(key)
    if m is None:
        return None
    for g in board.groups:
        for r in g.rows:
            if g.kind == "outside" and r.role == "outside" and r.key == key:
                return int(m.group(1)), r.cwd
    return None


class Target(NamedTuple):
    title: str
    cwd: str
    profile: str | None
    pane: str | None


class UnknownSession(Exception):
    """Not a dead-root orchestrator or an ended orchestrator in the current board."""


def resume_target(board: Board | None, session_id) -> Target | None:
    if board is None or not isinstance(session_id, str) or not session_id:
        return None
    for g in board.groups:
        for r in g.rows:
            if r.session_id == session_id and r.role == "orchestrator" and r.resume_button:
                return Target(r.title, r.cwd, r.profile, r.pane)
    for e in board.ended:
        if e.session_id == session_id and e.role == "orchestrator":
            return Target(e.title, e.cwd, e.profile, None)
    return None


async def do_resume(app: web.Application, session_id) -> str:
    """Resume an orchestrator taken from the current board; returns its root pane once the board shows it."""
    ctx = app[CTX]
    target = resume_target(ctx.board, session_id)
    claude_cmd = ctx.claude_cmds().get(target.profile) if target else None
    if target is None or not claude_cmd:
        raise UnknownSession()
    label = target.pane or tmux_safe_name(target.title)
    async with ctx.resume_lock:
        try:
            session = await asyncio.to_thread(resume_orchestrator, session_id, target.title, target.cwd,
                                              claude_cmd, target.pane)
        except ResumeConflict as e:
            log.info("resume refused, %s: %s", e.reason, label)
            raise
        pane = await asyncio.to_thread(root_pane_of, session, target.pane)
    if pane is None:
        raise TermError("resumed session has no pane")
    log.info("resume session=%s pane=%s", session, pane)
    await _wait_openable(app, pane)
    return pane


async def _refresh_until(app: web.Application, found: Callable[[Board | None], T | None], wait: float) -> T | None:
    """Collect again, every half second, until found(board) gives a value or `wait` seconds pass.
    Raises what collect raises."""
    loop = asyncio.get_running_loop()
    end = loop.time() + wait
    while True:
        await refresh(app)
        value = found(app[CTX].board)
        if value is not None or loop.time() >= end:
            return value
        await asyncio.sleep(0.5)


async def _wait_openable(app: web.Application, pane: str) -> None:
    """The page answers focus with open, which needs the pane in the board: give a new session time to show."""
    if openable_row(app[CTX].board, pane) is not None:
        return
    try:
        await _refresh_until(app, lambda b: openable_row(b, pane), RESUME_WAIT)
    except Exception as e:  # noqa: BLE001
        log.warning("collect failed: %s", type(e).__name__)


async def page_open(app: web.Application, conn: Conn, pane) -> None:
    row = openable_row(app[CTX].board, pane)
    if row is None:
        conn.post(_error("not openable"))
        return
    try:
        term = await conn.ensure_term(row.session)
        await term.show(row.pane)
    except (TermError, OSError) as e:
        log.warning("open failed pane=%s session=%s: %s", row.pane, row.session, type(e).__name__)
        conn.post(_error("open failed"))
        return
    log.info("open pane=%s session=%s", row.pane, row.session)
    app[CTX].seen.mark(row)
    await push_board(app)


async def page_resume(app: web.Application, conn: Conn, session_id) -> None:
    try:
        pane = await do_resume(app, session_id)
    except UnknownSession:
        conn.post(_error("unknown session"))
        return
    except ResumeConflict as e:
        conn.post(_error(e.reason))
        return
    except Exception as e:  # noqa: BLE001
        log.warning("resume failed: %s", type(e).__name__)
        conn.post(_error("resume failed"))
        return
    conn.post(_focus(pane))


def _new_error(message: str) -> str:
    return json.dumps({"type": "new-error", "message": message})  # shown in the page's New form


async def page_new_form(app: web.Application, conn: Conn) -> None:
    """What the New form offers: folders (the board's own, then ~/git) and the profile names."""
    ctx = app[CTX]
    b = ctx.board
    recent = [r.cwd for g in b.groups for r in g.rows] + [e.cwd for e in b.ended] if b else []
    folders = await asyncio.to_thread(folder_choices, ctx.home, recent)
    conn.post(json.dumps({"type": "new-form", "folders": folders, "profiles": list(ctx.claude_cmds())}))


async def page_new(app: web.Application, conn: Conn, msg: dict) -> None:
    """Start a new orchestrator and open it. A name that is already an openable row is opened instead."""
    ctx = app[CTX]
    profile = msg.get("profile") or "claude"
    try:
        name = clean_name(msg.get("name"))
        cwd = resolve_folder(msg.get("folder"), ctx.home)
        prompt = clean_prompt(msg.get("prompt"))
        claude_cmd = ctx.claude_cmds().get(profile) if isinstance(profile, str) else None
        if not claude_cmd:
            raise LaunchError("Unknown profile")
    except LaunchError as e:
        conn.post(_new_error(str(e)))
        return
    try:
        async with ctx.resume_lock:
            started = await asyncio.to_thread(new_orchestrator, name, cwd, claude_cmd, prompt)
            pane = await asyncio.to_thread(root_pane_of, name)
    except Exception as e:  # noqa: BLE001
        log.warning("new failed session=%s: %s", name, type(e).__name__)
        conn.post(_new_error("Could not start it: tmux refused"))
        return
    if pane is None:
        conn.post(_new_error("Could not start it: the session has no pane"))
        return
    if started:
        log.info("new session=%s pane=%s profile=%s", name, pane, profile)
        await _wait_openable(app, pane)
    elif openable_row(ctx.board, pane) is None:  # a tmux session the board does not list: not ours to open
        conn.post(_new_error(f"A tmux session named {name} already exists"))
        return
    conn.post(json.dumps({"type": "new-done", "started": started}))
    conn.post(_focus(pane))


async def page_jump(app: web.Application, conn: Conn, key) -> None:
    target = outside_target(app[CTX].board, key)
    if target is None:
        conn.post(_error("not an outside conversation"))
        return
    try:
        note = await asyncio.to_thread(app[CTX].jump_fn, *target)
    except JumpError as e:
        log.info("jump pid=%s: %s", target[0], e)
        conn.post(_error(str(e)))
        return
    except Exception as e:  # noqa: BLE001
        log.warning("jump failed pid=%s: %s", target[0], type(e).__name__)
        conn.post(_error("jump failed"))
        return
    log.info("jump pid=%s", target[0])
    conn.post(_note(note))


async def page_link(app: web.Application, conn: Conn, url) -> None:
    """Open a pull request in the Chrome profile set for its owner. link_fn refuses any other URL."""
    ctx = app[CTX]
    try:
        note = await asyncio.to_thread(ctx.link_fn, url, ctx.home)
    except LinkError as e:
        conn.post(_error(str(e)))
        return
    except Exception as e:  # noqa: BLE001
        log.warning("link failed: %s", type(e).__name__)
        conn.post(_error("link failed"))
        return
    log.info("link opened in another Chrome profile")
    conn.post(_note(note))


async def page_order(app: web.Application, conn: Conn, keys) -> None:
    ctx = app[CTX]
    cleaned = clean_keys(keys)
    if cleaned is None:
        conn.post(_error("bad order"))
        return
    if ctx.order_path is not None:  # saved before it shows, so a page never sees an order the file lacks
        try:
            await asyncio.to_thread(save_order, ctx.order_path, cleaned)
        except OSError as e:
            log.warning("order not saved: %s", type(e).__name__)
    ctx.order = cleaned
    log.info("order set: %d groups", len(cleaned))
    await push_board(app)


async def on_page_message(app: web.Application, conn: Conn, raw: str) -> None:
    try:
        msg = json.loads(raw)
    except ValueError:
        return
    if not isinstance(msg, dict):
        return
    kind = msg.get("type")
    if kind == "open":
        await page_open(app, conn, msg.get("pane"))
    elif kind == "resize":
        conn.resize(msg.get("cols"), msg.get("rows"))
    elif kind == "resume":
        await page_resume(app, conn, msg.get("session_id"))
    elif kind == "jump":
        await page_jump(app, conn, msg.get("key"))
    elif kind == "link":
        await page_link(app, conn, msg.get("url"))
    elif kind == "order":
        await page_order(app, conn, msg.get("keys"))
    elif kind == "new-form":
        await page_new_form(app, conn)
    elif kind == "new":
        await page_new(app, conn, msg)
    elif kind == "doc-at":
        await doc_at(app, conn, msg.get("col"), msg.get("row"))


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    conn = Conn(ws, request.transport)
    try:
        await ensure_board(app)
        # No await from here to clients.add: no board is missed, and focus follows the board it names.
        text = snapshot(app)
        if text is not None:
            conn.post(text)
        pending, app[CTX].pending_focus = app[CTX].pending_focus, None
        if pending is not None and _clock() - pending[1] <= PENDING_FOCUS_TTL:
            conn.post(pending[0])
        app[CTX].clients.add(conn)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                conn.write(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await on_page_message(app, conn, msg.data)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        app[CTX].clients.discard(conn)
        await _close_conn(app, conn)
    return ws


SHELL_SECONDS = 2.0  # how often an open shell panel hears about its tabs


def _row_folder(app: web.Application, pane) -> str:
    """Where a new shell starts: the folder of the conversation the page has open, else the home folder."""
    row = openable_row(app[CTX].board, pane)
    return row.cwd if row and os.path.isdir(row.cwd) else str(app[CTX].home)


def _shell_error(message: str) -> str:
    return json.dumps({"type": "shell-error", "message": message})


async def _shell_watch(conn: Conn, seconds: float) -> None:
    """Tell the page about its tabs when they change, and once when the last shell has exited."""
    last = None
    while True:
        if conn.term is None or not conn.term.alive:
            conn.post(json.dumps({"type": "shell-ended"}))
            return
        text = json.dumps({"type": "tabs", "tabs": await shell.tabs()})
        if text != last:
            last = text
            conn.post(text)
        await asyncio.sleep(seconds)


async def on_shell_message(app: web.Application, conn: Conn, raw: str, state: SimpleNamespace) -> None:
    try:
        msg = json.loads(raw)
    except ValueError:
        return
    if not isinstance(msg, dict):
        return
    kind = msg.get("type")
    if kind == "resize":
        conn.resize(msg.get("cols"), msg.get("rows"))
        return
    if kind == "doc-at":
        await doc_at(app, conn, msg.get("col"), msg.get("row"))
        return
    try:
        if kind == "start":  # also restarts it after the last shell exited
            conn.resize(msg.get("cols"), msg.get("rows"))
            if await shell.ensure_session(_row_folder(app, msg.get("pane"))):
                log.info("shell session started")
            await conn.ensure_term(shell.SESSION)
        elif kind == "tab-new":
            await shell.new_tab(_row_folder(app, msg.get("pane")))
        elif kind == "tab-select":
            await shell.select_tab(msg.get("id"))
        else:
            return
    except (TermError, OSError) as e:
        log.warning("shell %s failed: %s", kind, e if isinstance(e, TermError) else type(e).__name__)
        conn.post(_shell_error(str(e) if isinstance(e, TermError) else "shell failed"))
        return
    if state.watch is not None:  # start it again: the page hears the new tabs at once
        state.watch.cancel()
        await asyncio.gather(state.watch, return_exceptions=True)
    state.watch = asyncio.create_task(_shell_watch(conn, SHELL_SECONDS))


async def shell_ws_handler(request: web.Request) -> web.WebSocketResponse:
    """The shell panel's own socket: bytes both ways for its tmux client, text for its tabs."""
    app = request.app
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    conn = Conn(ws, request.transport)
    state = SimpleNamespace(watch=None)
    app[CTX].shells.add(conn)
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                conn.write(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await on_shell_message(app, conn, msg.data, state)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        app[CTX].shells.discard(conn)
        if state.watch is not None:
            state.watch.cancel()
        await _close_conn(app, conn)
    return ws


async def _close_conn(app: web.Application, conn: Conn) -> None:
    # aiohttp may cancel this handler when the page goes (handler_cancellation): the close must still finish
    closer = conn.close()
    app[CTX].closing.add(closer)
    closer.add_done_callback(app[CTX].closing.discard)
    await asyncio.shield(closer)


async def _json_body(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def api_open(request: web.Request) -> web.Response:
    """board.sh open <session>: focus that session's root pane on the page(s)."""
    app = request.app
    if not bearer_ok(request, app[CTX].token):
        return web.json_response({"error": "bearer only"}, status=403, headers=NO_STORE)
    body = await _json_body(request)
    session = body.get("session") if body else None
    if not isinstance(session, str) or not session:
        return web.json_response({"error": "session required"}, status=400, headers=NO_STORE)
    pane = root_pane(app[CTX].board, session)
    if pane is None:  # just created: Claude writes its session file up to a second or so after tmux-claude calls
        try:
            pane = await _refresh_until(app, lambda b: root_pane(b, session), OPEN_WAIT)
        except Exception as e:  # noqa: BLE001
            log.warning("collect failed: %s", type(e).__name__)
            return web.json_response({"error": "unavailable"}, status=503, headers=NO_STORE)
    if pane is None:
        return web.json_response({"error": "unknown session"}, status=404, headers=NO_STORE)
    log.info("focus session=%s pane=%s", session, pane)
    await focus_pages(app, pane)
    return web.json_response({"pane": pane}, headers=NO_STORE)


async def api_resume(request: web.Request) -> web.Response:
    """The WebSocket `resume` message over HTTP: same checks (do_resume), then focus on the page(s)."""
    app = request.app
    body = await _json_body(request)
    if body is None:
        return web.json_response({"error": "bad request"}, status=400, headers=NO_STORE)
    try:
        pane = await do_resume(app, body.get("session_id"))
    except UnknownSession:
        return web.json_response({"error": "unknown session"}, status=404, headers=NO_STORE)
    except ResumeConflict as e:
        return web.json_response({"error": e.reason}, status=409, headers=NO_STORE)
    except Exception as e:  # noqa: BLE001
        log.warning("resume failed: %s", type(e).__name__)
        return web.json_response({"error": "resume failed"}, status=500, headers=NO_STORE)
    await focus_pages(app, pane)
    return web.json_response({"pane": pane}, headers=NO_STORE)


async def api_rename(request: web.Request) -> web.Response:
    """Rename an orchestrator's tmux session, and its Claude session when Claude waits at its prompt."""
    app = request.app
    ctx = app[CTX]
    body = await _json_body(request)
    if body is None:
        return web.json_response({"error": "bad request"}, status=400, headers=NO_STORE)
    try:
        new = clean_name(body.get("name"))  # the rule New uses, not a looser one
    except LaunchError as e:
        return web.json_response({"error": str(e)}, status=400, headers=NO_STORE)
    target = rename_target(ctx.board, body.get("pane"))
    if target is None:
        return web.json_response({"error": "unknown orchestrator"}, status=404, headers=NO_STORE)
    old, row = target
    try:
        async with ctx.resume_lock:
            result = await asyncio.to_thread(rename_orchestrator, old, new, row.pane, row.state,
                                             row.session_id is not None)
    except RenameConflict:
        return web.json_response({"error": f"A tmux session named {new} already exists"}, status=409,
                                 headers=NO_STORE)
    except Exception as e:  # noqa: BLE001
        log.warning("rename failed session=%s: %s", old, type(e).__name__)
        return web.json_response({"error": "rename failed"}, status=500, headers=NO_STORE)
    if result["tmux"] == "renamed":
        log.info("rename session=%s to=%s claude=%s", old, new, result["claude"])
        if old in ctx.order:  # the renamed group keeps the place it was dragged to
            ctx.order = [new if k == old else k for k in ctx.order if k != new]
            if ctx.order_path is not None:
                try:
                    await asyncio.to_thread(save_order, ctx.order_path, ctx.order)
                except OSError as e:
                    log.warning("order not saved: %s", type(e).__name__)
        try:
            await refresh(app)
        except Exception as e:  # noqa: BLE001
            log.warning("collect failed: %s", type(e).__name__)
    return web.json_response(result, headers=NO_STORE)


async def poll_loop(app: web.Application) -> None:
    while True:
        try:
            await refresh(app)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the loop must survive anything
            log.warning("poll failed: %s", type(e).__name__)
        await asyncio.sleep(app[CTX].poll_seconds)


async def pr_loop(app: web.Application) -> None:
    """Look up PR states off the poll path: gh can take seconds per PR."""
    while True:
        try:
            await asyncio.to_thread(app[CTX].pr_refresh)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the loop must survive anything
            log.warning("pr refresh failed: %s", type(e).__name__)
        await asyncio.sleep(app[CTX].pr_seconds)


async def on_startup(app: web.Application) -> None:
    app[CTX].poller = asyncio.create_task(poll_loop(app))
    if app[CTX].pr_refresh is not None:
        app[CTX].pr_task = asyncio.create_task(pr_loop(app))


async def _shut(app: web.Application, conn: Conn) -> None:
    await conn.ws.close(code=WSCloseCode.GOING_AWAY)
    await _close_conn(app, conn)  # detaches its tmux client


async def _stop(app: web.Application) -> None:
    for task in (app[CTX].poller, app[CTX].pr_task):
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    pages = [*app[CTX].clients, *app[CTX].shells]
    await asyncio.gather(*(_shut(app, c) for c in pages), return_exceptions=True)
    await asyncio.gather(*list(app[CTX].closing), return_exceptions=True)  # pages that left just before


async def on_shutdown(app: web.Application) -> None:
    await _stop(app)  # before aiohttp waits for open handlers


async def on_cleanup(app: web.Application) -> None:
    await _stop(app)  # backstop


def _profile_cmds() -> dict[str, str]:
    return {p.name: p.claude_cmd for p in profiles(Path.home())}


def make_app(token: str, port: int, collect_fn: Callable[[], Board], poll_seconds: float = 2.0,
             claude_cmds: Callable[[], dict[str, str]] = _profile_cmds,
             jump_fn: Callable[[int, str], str] = jump, order_path: Path | None = None,
             pr_refresh: Callable[[], object] | None = None, pr_seconds: float = PR_SECONDS,
             home: Path | None = None, link_fn: Callable[[str, Path], str] = open_link) -> web.Application:
    """claude_cmds maps profile name to its claude command; resume and New use it. jump_fn brings an outside row's
    terminal forward. order_path keeps the dragged group order. pr_refresh looks up PR states in the background.
    home is where New looks for ~/ and ~/git. link_fn opens a pull request in another Chrome profile. Tests pass
    fakes for each."""
    app = web.Application(middlewares=[guard])
    app[CTX] = SimpleNamespace(token=token, port=port, collect_fn=collect_fn, poll_seconds=poll_seconds,
                               claude_cmds=claude_cmds, jump_fn=jump_fn, order_path=order_path,
                               link_fn=link_fn,
                               home=home or Path.home(), shells=set(),
                               order=load_order(order_path) if order_path else [], pr_refresh=pr_refresh,
                               pr_seconds=pr_seconds, pr_task=None, seen=Seen(), board=None, last_json=None,
                               clients=set(), closing=set(), poller=None, pending_focus=None,
                               resume_lock=asyncio.Lock(), cookie_until=0.0)
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/login", login)
    app.router.add_get("/", index)
    app.router.add_get("/api/board", api_board)
    app.router.add_get("/api/cookie", api_cookie)
    app.router.add_get("/doc", doc_page)
    app.router.add_get("/api/doc/stat", api_doc_stat)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ws/shell", shell_ws_handler)
    app.router.add_post("/api/open", api_open)
    app.router.add_post("/api/resume", api_resume)
    app.router.add_post("/api/rename", api_rename)
    for name in ("manifest.webmanifest", "sw.js", "offline.html"):
        app.router.add_get("/" + name, _static_root(name))
    app.router.add_get("/static/{path:.+}", static_file)
    app.on_startup.append(on_startup)
    app.on_response_prepare.append(add_security_headers)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)
    return app


LOOPBACK = ("127.0.0.1", "::1")  # both, never a wildcard: Chrome tries [::1] first for board.localhost


def listen_sockets(port: int) -> list[socket.socket]:
    """Bind the port on both loopback addresses, listening on neither yet. A process holding either one would get
    the board's login link and cookie at the board's own origin, so a failed bind raises (naming the address)."""
    socks: list[socket.socket] = []
    try:
        for addr in LOOPBACK:
            family = socket.AF_INET6 if ":" in addr else socket.AF_INET
            sock = socket.socket(family, socket.SOCK_STREAM)
            socks.append(sock)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a restart may find old connections
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            try:
                sock.bind((addr, port))
            except OSError as e:
                raise OSError(e.errno, f"{addr} port {port}: {e.strerror}") from None
    except OSError:
        for sock in socks:
            sock.close()
        raise
    return socks


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="board")
    default_port = int(os.environ.get("BOARD_PORT", DEFAULT_PORT))
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args(argv)
    for name in ("TMUX", "TMUX_PANE"):  # started from a tmux pane: still the default socket, never nested
        os.environ.pop(name, None)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        socks = listen_sockets(args.port)
    except OSError as e:
        log.error("board not started: cannot listen on %s. Another process holds it, and a browser could reach "
                  "that process as the board; stop it or set BOARD_PORT", e.strerror)
        sys.exit(1)
    state = state_dir(Path.home())
    token = load_or_create_token(state)
    words, prlinks, prstatus, schedule = WordCache(), PrLinkCache(), PrStatusCache(), ScheduleCache()
    usage, prbook = UsageStore(state / "usage.json"), PrBook(state / "open-prs.json")
    app = make_app(token, args.port,
                   lambda: collect(Path.home(), datetime.now(), words, prlinks, prstatus, usage, schedule, prbook),
                   order_path=state / "order.json", pr_refresh=prstatus.refresh_due)
    log.info("board listening on 127.0.0.1 and [::1] port %d, page http://%s/", args.port, page_host(args.port))
    web.run_app(app, sock=socks, access_log=None, print=None)
