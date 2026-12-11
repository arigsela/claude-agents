"""Conversations that ended today (interactive only, not live), with safe resume commands."""
import json
import logging
import os
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import Profile

log = logging.getLogger(__name__)

_KEYS = ('"custom-title"', '"cwd"', '"entrypoint"')
_cache: dict[tuple[str, int], tuple[str | None, str | None, str | None]] = {}


@dataclass(frozen=True)
class Ended:
    session_id: str
    profile: str
    title: str
    cwd: str
    ended_at: float
    role: str  # "orchestrator" or "agent"
    command: str


def tmux_safe_name(title: str) -> str:
    name = re.sub(r"-+", "-", re.sub(r"[^A-Za-z0-9_-]", "-", title)).strip("-")
    return name or "resumed"


def orchestrator_command(e: Ended, claude_cmd: str) -> str:
    # tmux-claude.sh pastes the value into a shell string, so its words are quoted too
    inner = shlex.quote(f"{shlex.quote(claude_cmd)} --resume {shlex.quote(e.session_id)}")
    return f"TMUX_CLAUDE_CMD={inner} tmux-claude {shlex.quote(tmux_safe_name(e.title))} {shlex.quote(e.cwd)}"


def agent_command(e: Ended, claude_cmd: str, orch_pane: str | None, agent: str | None) -> str:
    if orch_pane and agent:
        script = Path.home() / ".claude/skills/tmux-orchestrator/scripts/agents.sh"
        return f"ORCH_PANE={shlex.quote(orch_pane)} bash {shlex.quote(str(script))} restart {shlex.quote(agent)}"
    return f"cd {shlex.quote(e.cwd)} && {shlex.quote(claude_cmd)} --resume {shlex.quote(e.session_id)}"


def _read(path: Path, mtime_ns: int) -> tuple[str | None, str | None, str | None]:
    """(custom title, cwd, entrypoint) of one transcript; only those fields are read."""
    key = (str(path), mtime_ns)
    if key in _cache:
        return _cache[key]
    title = cwd = entry = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not any(k in line for k in _KEYS):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("type") == "custom-title" and isinstance(rec.get("customTitle"), str):
                title = rec["customTitle"]
            if cwd is None and isinstance(rec.get("cwd"), str):
                cwd = rec["cwd"]
            if entry is None and isinstance(rec.get("entrypoint"), str):
                entry = rec["entrypoint"]
    _cache[key] = (title, cwd, entry)
    return title, cwd, entry


def ended_today(
    profiles: list[Profile], live_ids: set[str], now: datetime, *, live_titles: Iterable[str] = ()
) -> list[Ended]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    found: list[tuple[Profile, str, str, str, float]] = []
    for p in profiles:
        for path in (p.home / "projects").glob("*/*.jsonl"):
            if path.stem in live_ids:
                continue
            try:
                st = path.stat()
                if st.st_mtime < midnight:
                    continue
                title, cwd, entry = _read(path, st.st_mtime_ns)
            except OSError:
                continue
            if entry != "cli":
                continue
            if not cwd:  # resuming from an empty cwd cannot find the session
                continue
            name = title or os.path.basename(cwd.rstrip("/"))
            if not name:
                continue
            found.append((p, path.stem, name, cwd, st.st_mtime))
    found.sort(key=lambda x: x[4], reverse=True)
    titles = {f[2] for f in found} | set(live_titles)
    cmds = {p.name: p.claude_cmd for p in profiles}
    out = []
    for p, sid, name, cwd, mtime in found:
        is_agent = any(t != name and name.startswith(t + "-") for t in titles)
        e = Ended(sid, p.name, name, cwd, mtime, "agent" if is_agent else "orchestrator", "")
        cmd = agent_command(e, cmds[p.name], None, None) if is_agent else orchestrator_command(e, cmds[p.name])
        out.append(Ended(sid, p.name, name, cwd, mtime, e.role, cmd))
    return out
