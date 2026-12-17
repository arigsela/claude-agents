"""The open PRs the board's conversations opened, kept after the conversation ends.

A row shows its PRs only while its conversation runs. This list keeps each PR, under the group and the row that
opened it, until gh reads it as merged or closed. Drafts stay on it, marked.

Privacy: the file in the state folder holds a PR's URL, repository and number, the group's key and the row's name
and role. Nothing else.
"""
import json
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from .prs import DONE_STATES, URL_RE, PrLink, PrStatus

log = logging.getLogger(__name__)
MAX_ENTRIES = 200   # the oldest go first
MAX_NAME_LEN = 200
ROLES = ("orchestrator", "agent", "outside")


class Found(NamedTuple):
    group: str  # the board group's key: the tmux session, or "outside"
    agent: str  # the row's name
    role: str   # the row's role
    link: PrLink


def _entry(e) -> dict | None:
    """One entry from the file, or None when it is not one this module wrote."""
    if not isinstance(e, dict):
        return None
    url, repo, number = e.get("url"), e.get("repo"), e.get("number")
    m = URL_RE.fullmatch(url) if isinstance(url, str) else None
    if m is None or repo != m.group(1) or isinstance(number, bool) or number != int(m.group(2)):
        return None
    group, agent, role = e.get("group"), e.get("agent"), e.get("role")
    if not all(isinstance(v, str) and 0 < len(v) <= MAX_NAME_LEN for v in (group, agent)) or role not in ROLES:
        return None
    return {"url": url, "repo": repo, "number": number, "group": group, "agent": agent, "role": role}


def _load(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    for e in data if isinstance(data, list) else []:
        entry = _entry(e)
        if entry is not None:
            out.setdefault(entry["url"], entry)
    return out


def _save(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(entries, f)
    os.replace(tmp, path)


class PrBook:
    """Every PR a board row opened, oldest first. path None keeps it in memory only."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._entries: dict[str, dict] = _load(path) if path else {}
        self._lock = threading.Lock()  # two polls can run at once

    def update(self, found: list[Found], status_of: Callable[[str], PrStatus | None]) -> dict:
        """Take in what the running conversations show, drop what gh reads as merged or closed, and return the
        list: {"items": the open PRs, "unread": how many gh could not read}. A PR gh has not read yet, or cannot
        read, is kept and not listed, so a merged PR gh cannot see never shows as open."""
        with self._lock:
            return self._update(found, status_of)

    def _update(self, found: list[Found], status_of: Callable[[str], PrStatus | None]) -> dict:
        before = json.dumps(list(self._entries.values()))
        for f in found:
            st = status_of(f.link.url)
            if st is not None and st.state in DONE_STATES:
                continue
            new = _entry({"url": f.link.url, "repo": f.link.repo, "number": f.link.number, "group": f.group,
                          "agent": f.agent, "role": f.role})
            old = self._entries.get(f.link.url)
            # The first row to show a PR owns it, but an agent takes it from a row that is not one: an
            # orchestrator's transcript can name its agent's PR.
            if new is not None and (old is None or (old["role"] != "agent" and f.role == "agent")):
                self._entries[f.link.url] = new if old is None else {**old, **new}
        items, unread = [], 0
        for url in list(self._entries):
            e, st = self._entries[url], status_of(url)
            if st is None:
                continue
            if st.state in DONE_STATES:
                del self._entries[url]
            elif st.state != "OPEN":
                unread += 1
            else:
                items.append({"url": url, "repo": e["repo"], "number": e["number"], "group": e["group"],
                              "agent": e["agent"], "draft": st.draft, "checks": st.checks, "review": st.review})
        for url in list(self._entries)[:max(0, len(self._entries) - MAX_ENTRIES)]:
            del self._entries[url]
            items = [i for i in items if i["url"] != url]
        after = list(self._entries.values())
        if self._path and json.dumps(after) != before:
            try:
                _save(self._path, after)
            except OSError as e:
                log.warning("open PR list not saved: %s", type(e).__name__)
        return {"items": items, "unread": unread}
