"""tmux panes and their states."""
import os
import subprocess
from dataclasses import dataclass

from .config import SCRIPTS_DIR

_FIELDS = ["#{pane_id}", "#{session_name}", "#{window_id}", "#{window_index}", "#{pane_index}",
           "#{@agent}", "#{@state}", "#{@from}", "#{@since}", "#{pane_title}", "#{pane_dead}",
           "#{pane_current_command}", "#{pane_current_path}", "#{@tmux_claude}", "#{session_created}"]
_FMT = "\t".join(_FIELDS)
TIMEOUT = 10  # seconds for one tmux or pane-state.sh call: a hung tmux must not stall the poll


def tmux_env() -> dict[str, str]:
    """The environment for every tmux call: without TMUX and TMUX_PANE, so the board always uses the default
    socket (for TMUX_TMPDIR), whichever tmux started it, and an attach is not refused as nested."""
    return {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}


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
    tmux_claude: bool = False  # the session option tmux-claude sets on the sessions it creates
    created: int = 0  # when its tmux session started (epoch seconds): the board's list order


def list_panes() -> list[Pane]:
    try:
        r = subprocess.run(["tmux", "list-panes", "-a", "-F", _FMT], capture_output=True, text=True,
                           env=tmux_env(), timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    panes = []
    for line in r.stdout.splitlines():
        f = line.split("\t")
        if len(f) != len(_FIELDS):
            continue
        panes.append(Pane(f[0], f[1], f[2], int(f[3]), int(f[4]), f[5] or None, f[6] or None,
                          f[7] or None, f[8] or None, f[9], f[10] == "1", f[11], f[12], f[13] == "1",
                          int(f[14]) if f[14].isdigit() else 0))
    return panes


def pane_states(claude_status: dict[str, str | None]) -> dict[str, str]:
    """pane id -> its Claude status from the session file, or None to let pane-state.sh look the status up."""
    if not claude_status:
        return {}
    args = [pid if status is None else f"{pid}={status}" for pid, status in claude_status.items()]
    try:
        r = subprocess.run(["/bin/bash", str(SCRIPTS_DIR / "pane-state.sh"), *args], capture_output=True, text=True,
                           env=tmux_env(), timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if r.returncode != 0:
        return {}
    out = {}
    for line in r.stdout.splitlines():
        pid, _, state = line.partition("\t")
        if pid and state:
            out[pid] = state
    return out
