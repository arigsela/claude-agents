"""The board's shell: one tmux session of plain login shells, a window per tab, for the panel under the terminal.

The session has no Claude and no @agent pane, so the board's list leaves it out. It outlives the page and the
server: a command keeps running in it, and the panel finds it again.
"""
import re

from .resume import _tmux_dir
from .term import TermError, run_tmux

SESSION = "board-shell"
WINDOW_RE = re.compile(r"@\d+")
TABS_MAX = 12
_FMT = "#{window_id}\t#{window_active}\t#{pane_current_path}\t#{pane_current_command}"


async def _exists() -> bool:
    rc, _ = await run_tmux("has-session", "-t", f"={SESSION}")
    return rc == 0


async def ensure_session(cwd: str) -> bool:
    """Start the shell session in cwd unless it is there. True when this call started it."""
    if await _exists():
        return False
    rc, _ = await run_tmux("new-session", "-d", "-s", SESSION, "-c", _tmux_dir(cwd))
    if rc != 0:
        if await _exists():  # another page started it at the same moment
            return False
        raise TermError("tmux new-session failed")
    await run_tmux("set-option", "-t", f"={SESSION}:", "status", "off")  # the panel draws the tabs itself
    return True


async def tabs() -> list[dict]:
    """One entry per window: its id, whether it is the one shown, its folder and what runs in it."""
    rc, out = await run_tmux("list-windows", "-t", f"={SESSION}:", "-F", _FMT)
    if rc != 0:
        return []
    result = []
    for line in out.splitlines():
        f = line.split("\t")
        if len(f) == 4 and WINDOW_RE.fullmatch(f[0]):
            result.append({"id": f[0], "active": f[1] == "1", "folder": f[2], "command": f[3]})
    return result


async def new_tab(cwd: str) -> None:
    if len(await tabs()) >= TABS_MAX:
        raise TermError(f"at most {TABS_MAX} shell tabs")
    rc, _ = await run_tmux("new-window", "-t", f"={SESSION}:", "-c", _tmux_dir(cwd))
    if rc != 0:
        raise TermError("tmux new-window failed")


async def select_tab(window) -> None:
    """Show a window of the shell session. An id from anywhere else is refused."""
    if not isinstance(window, str) or window not in [t["id"] for t in await tabs()]:
        raise TermError("no such shell tab")
    rc, _ = await run_tmux("select-window", "-t", window)
    if rc != 0:
        raise TermError("tmux select-window failed")
