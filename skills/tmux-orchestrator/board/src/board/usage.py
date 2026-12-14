"""Plan usage per profile, from the JSON Claude Code pipes to its status line.

The claude-console status-line handler saves that JSON under /tmp/claude-console/sessions. Only
`session_id` and the `rate_limits` numbers are used; nothing else in the file leaves this module.
"""
import json
import logging
import os
from pathlib import Path

from .sessions import LiveSession

log = logging.getLogger(__name__)
IPC_DIR = Path("/tmp/claude-console/sessions")
WINDOWS = ("five_hour", "seven_day")


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _window(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    used, resets = v.get("used_percentage"), v.get("resets_at")
    if not (_number(used) and 0 <= used <= 100 and isinstance(resets, int) and not isinstance(resets, bool)
            and resets > 0):
        return None
    return {"used": round(used), "resets_at": resets}


def _valid_saved(d) -> dict:
    out: dict = {}
    if not isinstance(d, dict):
        return out
    for prof, wins in d.items():
        if not (isinstance(prof, str) and isinstance(wins, dict)):
            continue
        for name, w in wins.items():
            if name in WINDOWS and isinstance(w, dict) and _window({"used_percentage": w.get("used"),
                                                                     "resets_at": w.get("resets_at")}) \
                    and isinstance(w.get("seen"), int):
                out.setdefault(prof, {})[name] = {"used": w["used"], "resets_at": w["resets_at"], "seen": w["seen"]}
    return out


class UsageStore:
    def __init__(self, path: Path, ipc_dir: Path = IPC_DIR) -> None:
        self.path, self.ipc_dir = path, ipc_dir
        self._mtimes: dict[str, int] = {}
        try:
            self._data = _valid_saved(json.loads(path.read_text()))
        except (OSError, ValueError):
            self._data = {}

    def _dir_ok(self) -> bool:
        try:
            st = os.stat(self.ipc_dir)
        except OSError:
            return False
        return st.st_uid == os.getuid()  # a folder another local user made could feed the board anything

    def update(self, live: list[LiveSession], now: int) -> None:
        if not self._dir_ok():
            return
        profile_of = {s.session_id: s.profile for s in live}
        changed = False
        for f in self.ipc_dir.glob("*.json"):
            try:
                mtime = f.stat().st_mtime_ns
                if self._mtimes.get(f.name) == mtime:
                    continue
                d = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            prof = profile_of.get(d.get("session_id")) if isinstance(d, dict) else None
            if prof is None:
                continue  # not a session the board knows yet: read it again next poll
            self._mtimes[f.name] = mtime
            limits = d.get("rate_limits")
            for name in WINDOWS:
                w = _window(limits.get(name)) if isinstance(limits, dict) else None
                if w is not None:
                    self._data.setdefault(prof, {})[name] = {**w, "seen": now}
                    changed = True
        if changed:
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump(self._data, fh)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("usage not saved: %s", type(e).__name__)

    def snapshot(self, now: int) -> dict:
        """Per profile, the windows that have not reset yet."""
        out = {}
        for prof, wins in self._data.items():
            live_wins = {n: dict(w) for n, w in wins.items() if w["resets_at"] > now}
            if live_wins:
                out[prof] = live_wins
        return out
