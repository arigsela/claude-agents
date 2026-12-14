"""Token, cookie, Host and Origin checks for the local board server."""
import hmac
import os
import secrets
import stat
import time
from pathlib import Path

from aiohttp import web

COOKIE = "board_auth"
COOKIE_MAX_AGE = 30 * 24 * 3600


def _read_existing(path: Path) -> str:
    """Read a token another process may still be writing; empty after ~1 s means unusable."""
    for _ in range(100):
        value = path.read_text().strip()
        if value:
            return value
        time.sleep(0.01)
    return ""


def load_or_create_token(state_dir: Path) -> str:
    path = state_dir / "token"
    state_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = _read_existing(path)
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            os.chmod(path, 0o600)
        if existing:
            return existing
        path.write_text(token + "\n")  # empty leftover file: fill it
        return token
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return token


def token_matches(candidate: str | None, token: str) -> bool:
    """Constant-time compare on bytes; a missing or empty candidate never matches."""
    if not candidate or not token:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), token.encode("utf-8"))


PAGE_HOST = "board.localhost"  # the page's own name: cookies ignore ports, so on 127.0.0.1 every local server got it


def page_host(port: int) -> str:
    return f"{PAGE_HOST}:{port}"


def host_kind(request: web.Request, port: int) -> str | None:
    """"page" for board.localhost:<port> (browsers, cookie), "api" for 127.0.0.1:<port> (board.sh, Bearer)."""
    host = request.headers.get("Host")
    if host == page_host(port):
        return "page"
    if host == f"127.0.0.1:{port}":
        return "api"
    return None


def origin_ok(request: web.Request, port: int) -> bool:
    return request.headers.get("Origin") == f"http://{page_host(port)}"


def bearer_ok(request: web.Request, token: str) -> bool:
    header = request.headers.get("Authorization", "")
    prefix = "Bearer "
    return header.startswith(prefix) and token_matches(header[len(prefix):], token)


def cookie_ok(request: web.Request, token: str) -> bool:
    return token_matches(request.cookies.get(COOKIE), token)


def authed(request: web.Request, token: str, port: int) -> bool:
    """The page host takes only the cookie, the API host only the Bearer token."""
    kind = host_kind(request, port)
    if kind == "page":
        return cookie_ok(request, token)
    return kind == "api" and bearer_ok(request, token)
