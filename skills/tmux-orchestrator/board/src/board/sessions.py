"""Live Claude Code sessions, read from each profile's sessions folder."""
import json
import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from .config import Profile

log = logging.getLogger(__name__)
TIMEOUT = 10  # seconds for one ps call: a hung ps must not stall the poll


@dataclass(frozen=True)
class LiveSession:
    pid: int
    session_id: str
    name: str
    cwd: str
    status: str
    profile: str
    tmux_session: str | None
    pane_id: str | None
    status_updated_ms: int


def parse_tmux_field(value: str) -> tuple[str, str] | None:
    """'orch-a:@3.%6' -> ('orch-a', '%6')."""
    if not value or ":" not in value or "." not in value:
        return None
    session, rest = value.rsplit(":", 1)[0], value.rsplit(":", 1)[1]
    pane = rest.rsplit(".", 1)[1]
    if not session or not pane.startswith("%"):
        return None
    return session, pane


def proc_start_utc(pid: int) -> str | None:
    env = {**os.environ, "TZ": "UTC", "LC_ALL": "C"}
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], env=env, capture_output=True, text=True,
                           timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = r.stdout.strip() if r.returncode == 0 else ""
    return out or None


def read_live_sessions(profiles: list[Profile], proc_start: Callable[[int], str | None] = proc_start_utc) -> list[LiveSession]:
    live = []
    for prof in profiles:
        for f in sorted((prof.home / "sessions").glob("*.json")):
            try:
                d = json.loads(f.read_text())
                pid = int(d["pid"])
                if proc_start(pid) != d["procStart"]:
                    continue
                tm = parse_tmux_field(d["tmux"]) if isinstance(d.get("tmux"), str) else None
                live.append(LiveSession(
                    pid=pid,
                    session_id=str(d["sessionId"]),
                    name=str(d.get("name") or ""),
                    cwd=str(d.get("cwd") or ""),
                    status=str(d.get("status") or ""),
                    profile=prof.name,
                    tmux_session=tm[0] if tm else None,
                    pane_id=tm[1] if tm else None,
                    status_updated_ms=int(d.get("statusUpdatedAt") or 0),
                ))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                log.warning("skipping unreadable session file %s", f.name)
    return live
