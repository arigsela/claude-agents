"""tmux panes and their states."""
import subprocess
from dataclasses import dataclass

from .config import SCRIPTS_DIR

_FIELDS = ["#{pane_id}", "#{session_name}", "#{window_id}", "#{window_index}", "#{pane_index}",
           "#{@agent}", "#{@state}", "#{@from}", "#{@since}", "#{pane_title}", "#{pane_dead}",
           "#{pane_current_command}", "#{pane_current_path}"]
_FMT = "\t".join(_FIELDS)


@dataclass(frozen=True)
class Pane:
    pane_id: str
    session: str
    window_id: str
    window_index: int
    pane_index: int
    agent: str | None
    state: str | None
    from_: str | None
    since: str | None
    title: str
    dead: bool
    command: str
    path: str


def list_panes() -> list[Pane]:
    try:
        r = subprocess.run(["tmux", "list-panes", "-a", "-F", _FMT], capture_output=True, text=True)
    except OSError:
        return []
    if r.returncode != 0:
        return []
    panes = []
    for line in r.stdout.splitlines():
        f = line.split("\t")
        if len(f) != len(_FIELDS):
            continue
        panes.append(Pane(f[0], f[1], f[2], int(f[3]), int(f[4]), f[5] or None, f[6] or None,
                          f[7] or None, f[8] or None, f[9], f[10] == "1", f[11], f[12]))
    return panes


def pane_states(claude_status: dict[str, str]) -> dict[str, str]:
    if not claude_status:
        return {}
    args = [f"{pid}={status}" for pid, status in claude_status.items()]
    try:
        r = subprocess.run(["/bin/bash", str(SCRIPTS_DIR / "pane-state.sh"), *args], capture_output=True, text=True)
    except OSError:
        return {}
    if r.returncode != 0:
        return {}
    out = {}
    for line in r.stdout.splitlines():
        pid, _, state = line.partition("\t")
        if pid and state:
            out[pid] = state
    return out
