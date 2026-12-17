"""Rename an orchestrator from the board: its tmux session, then its Claude session through Claude's own /rename."""
import time

from .launch import clean_name
from .model import State
from .resume import _tmux
from .tmuxdata import pane_states

ENTER_DELAY = 0.5  # a separate Enter after the text, as agents.sh send does, so Claude does not read it as a paste
# Board states that only an idle Claude shows: your-turn, and the status-word states that start from it.
IDLE_STATES = frozenset({State.YOUR_TURN, State.DONE, State.ASKS_YOU, State.WAITING_AGENTS})
PROMPT_STATES = ("trust", "permission", "question")


class RenameConflict(Exception):
    """Another tmux session already has the name. Nothing was changed."""


class RenameError(Exception):
    """tmux refused the rename."""


def _input_text(pane: str) -> str:
    """Text on Claude's input line, the way agents.sh input_text reads it: a draft, or a grey suggestion."""
    r = _tmux("capture-pane", "-p", "-J", "-t", pane)
    if r.returncode != 0:
        return ""
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("❯")]
    return lines[-1][1:].strip() if lines else ""


def skip_reason(state: State, has_claude: bool, pane: str) -> str | None:
    """Why /rename must not be typed into the pane, or None when Claude waits at its own prompt. The board's
    state may be seconds old, so the pane is read again."""
    if not has_claude or state is State.ENDED:
        return "no live Claude session in the pane"
    if state is State.WORKING:
        return "Claude is working"
    if state is State.NEEDS_YOU:
        return "Claude is at a prompt that needs you"
    if state not in IDLE_STATES:
        return "Claude is not at its prompt"
    live = pane_states({pane: None}).get(pane)
    if live in PROMPT_STATES:
        return "Claude is at a prompt that needs you"
    if live == "working":
        return "Claude is working"
    if live != "idle":
        return "no live Claude session in the pane"
    if _input_text(pane):
        return "the input line holds text"
    return None


def rename_orchestrator(old: str, new: str, pane: str, state: State, has_claude: bool) -> dict:
    """Rename tmux session `old` to `new` (already checked by launch.clean_name). Raises RenameConflict when
    another session has the name, RenameError when tmux refuses. The only keystrokes typed are `/rename <new>` and
    Enter, into `pane`, and only when skip_reason says Claude is idle there. Claude's files are never written."""
    if new == old:
        return {"tmux": "unchanged", "claude": "skipped", "reason": "the name is already that"}
    if _tmux("has-session", "-t", f"={new}").returncode == 0:
        raise RenameConflict(new)
    if _tmux("rename-session", "-t", f"={old}", new).returncode != 0:
        raise RenameError("tmux rename-session failed")
    reason = skip_reason(state, has_claude, pane)
    if reason is not None:
        return {"tmux": "renamed", "claude": "skipped", "reason": reason}
    typed = _tmux("send-keys", "-t", pane, "-l", "--", f"/rename {clean_name(new)}")
    time.sleep(ENTER_DELAY)
    if typed.returncode != 0 or _tmux("send-keys", "-t", pane, "Enter").returncode != 0:
        return {"tmux": "renamed", "claude": "skipped", "reason": "tmux could not type into the pane"}
    return {"tmux": "renamed", "claude": "renamed", "reason": None}
