"""Resume an ended orchestrator in tmux: in place when its session is still there, else in a new session."""
import os
import shlex
import subprocess

from .ended import tmux_safe_name
from .tmuxdata import pane_states, tmux_env

RUNNING = "already running"
NAME_IN_USE = "name in use"


class ResumeConflict(Exception):
    """Nothing was started. reason: RUNNING (the root still runs something, Claude most likely) or NAME_IN_USE
    (a session of that name belongs to something else)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ResumeError(Exception):
    """tmux refused a command."""


def resume_command(claude_cmd: str, session_id: str, title: str) -> str:
    # tmux hands this string to a shell: every word is quoted, and ${SHELL:-/bin/zsh} is left for that shell
    return (f"{shlex.quote(claude_cmd)} --resume {shlex.quote(session_id)} -n {shlex.quote(title)}"
            "; exec ${SHELL:-/bin/zsh} -l")


def _tmux(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["tmux", *args], env=tmux_env(), capture_output=True, text=True, timeout=10)


def _check(*args: str) -> None:
    if _tmux(*args).returncode != 0:
        raise ResumeError(f"tmux {args[0]} failed")


def _tmux_dir(path: str) -> str:
    return path.replace("#", "##")  # tmux expands formats in -c: ## is a literal #


def _started_in(pane: str, cwd: str) -> bool:
    r = _tmux("display", "-p", "-t", pane, "#{pane_start_path}")
    start = r.stdout.rstrip("\n") if r.returncode == 0 else ""
    return bool(start) and os.path.realpath(start) == os.path.realpath(cwd)


def _pane_session(pane: str) -> str:
    r = _tmux("display", "-p", "-t", pane, "#{session_name}")
    return r.stdout.strip() if r.returncode == 0 else ""  # tmux 3.8: empty output for a missing pane


def root_pane_of(session: str, prefer: str | None = None) -> str | None:
    """`prefer` if it is in the session, else the pane marked @agent orchestrator, else the first pane."""
    r = _tmux("list-panes", "-s", "-t", f"={session}", "-F",
              "#{window_index}\t#{pane_index}\t#{pane_id}\t#{@agent}")
    if r.returncode != 0:
        return None
    panes = []
    for line in r.stdout.splitlines():
        f = line.split("\t")
        if len(f) == 4 and f[0].isdigit() and f[1].isdigit():
            panes.append((int(f[0]), int(f[1]), f[2], f[3]))
    if not panes:
        return None
    panes.sort()
    ids = [p[2] for p in panes]
    if prefer in ids:
        return prefer
    return next((p[2] for p in panes if p[3] == "orchestrator"), ids[0])


def _respawn(pane: str, cwd: str, command: str) -> None:
    if pane_states({pane: ""}).get(pane) not in ("dead", "shell"):  # unknown counts as running
        raise ResumeConflict(RUNNING)
    _check("respawn-pane", "-k", "-t", pane, "-c", _tmux_dir(cwd), command)


def resume_orchestrator(session_id: str, title: str, cwd: str, claude_cmd: str, root_pane: str | None) -> str:
    """Start `claude --resume` for an ended orchestrator; returns the tmux session it now runs in.

    root_pane comes from the board, which vouches for it. A session found only by name is the orchestrator's
    own only if its root pane was started in the conversation's folder (tmux-claude starts it with -c).
    """
    command = resume_command(claude_cmd, session_id, title)
    if root_pane:
        session = _pane_session(root_pane)
        if session:
            _respawn(root_pane, cwd, command)
            return session
    name = tmux_safe_name(title)
    root = root_pane_of(name)
    if root:
        if not _started_in(root, cwd):
            raise ResumeConflict(NAME_IN_USE)
        _respawn(root, cwd, command)
        return name
    _check("new-session", "-d", "-s", name, "-c", _tmux_dir(cwd), command)
    return name
