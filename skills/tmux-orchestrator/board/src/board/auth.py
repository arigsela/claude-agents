"""Token, cookie, Host and Origin checks for the local board server."""
import hmac
import secrets
from pathlib import Path

from aiohttp import web

COOKIE = "board_auth"
COOKIE_MAX_AGE = 30 * 24 * 3600


def load_or_create_token(state_dir: Path) -> str:
    path = state_dir / "token"
    try:
        existing = path.read_text().strip()
        if existing:
            return existing
    except FileNotFoundError:
        pass
    state_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(token + "\n")
    return token


def token_matches(candidate: str | None, token: str) -> bool:
    """Constant-time compare on bytes; a missing or empty candidate never matches."""
    if not candidate or not token:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), token.encode("utf-8"))


def host_ok(request: web.Request, port: int) -> bool:
    return request.headers.get("Host") == f"127.0.0.1:{port}"


def origin_ok(request: web.Request, port: int) -> bool:
    return request.headers.get("Origin") == f"http://127.0.0.1:{port}"


def bearer_ok(request: web.Request, token: str) -> bool:
    header = request.headers.get("Authorization", "")
    prefix = "Bearer "
    return header.startswith(prefix) and token_matches(header[len(prefix):], token)


def cookie_ok(request: web.Request, token: str) -> bool:
    return token_matches(request.cookies.get(COOKIE), token)


def authed(request: web.Request, token: str) -> bool:
    return bearer_ok(request, token) or cookie_ok(request, token)
