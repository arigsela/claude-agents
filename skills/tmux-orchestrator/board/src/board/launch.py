"""Start a new orchestrator from the board, the way tmux-claude does: a detached tmux session running Claude."""
import os
import re
import shlex
from pathlib import Path

from .resume import _check, _tmux, _tmux_dir

NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")  # a tmux session name: no '.', ':' or spaces
FOLDER_MAX = 1024
PROMPT_MAX = 4000
FOLDERS_LIMIT = 300


class LaunchError(Exception):
    """The request cannot be run. The message is shown in the page's form."""


def clean_name(value) -> str:
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        raise LaunchError("Name: letters, digits, - and _ only, up to 64, starting with a letter or digit")
    return value


def resolve_folder(value, home: Path) -> str:
    """An existing folder: an absolute path, one under ~/, or a folder name under ~/git (as tmux-claude takes)."""
    if not isinstance(value, str) or not value.strip():
        raise LaunchError("Folder needed")
    v = value.strip()
    if len(v) > FOLDER_MAX or any(ord(c) < 32 for c in v):
        raise LaunchError("Folder: not a usable path")
    if v == "~":
        path = home
    elif v.startswith("~/"):
        path = home / v[2:]
    elif os.path.isabs(v):
        path = Path(v)
    else:
        path = home / "git" / v
    if not path.is_dir():
        raise LaunchError("No such folder")
    return os.path.normpath(path)


def clean_prompt(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or "\x00" in value:
        raise LaunchError("First message: not usable text")
    v = value.strip()
    if len(v) > PROMPT_MAX:
        raise LaunchError(f"First message: at most {PROMPT_MAX} characters")
    if v.startswith("-"):  # Claude would read it as an option
        raise LaunchError("First message can't start with -")
    return v


def launch_command(claude_cmd: str, name: str, prompt: str) -> str:
    # tmux hands this string to a shell: every word is quoted, and ${SHELL:-/bin/zsh} is left for that shell.
    # -n names the Claude session after the tmux session; the trailing shell keeps the session after Claude exits.
    words = [claude_cmd, "-n", name, *([prompt] if prompt else [])]
    return " ".join(shlex.quote(w) for w in words) + "; exec ${SHELL:-/bin/zsh} -l"


def new_orchestrator(name: str, cwd: str, claude_cmd: str, prompt: str) -> bool:
    """Start Claude in a new detached tmux session. False, and nothing started, when the name is taken."""
    if _tmux("has-session", "-t", f"={name}").returncode == 0:
        return False
    _check("new-session", "-d", "-s", name, "-c", _tmux_dir(cwd), "-n", "claude",
           launch_command(claude_cmd, name, prompt))
    _tmux("set-option", "-t", f"={name}:", "@tmux_claude", "1")  # the board's mark for an orchestrator
    return True


def _tilde(path: str, home: Path) -> str:
    h = str(home)
    return "~" + path[len(h):] if path == h or path.startswith(h + os.sep) else path


def folder_choices(home: Path, recent: list[str]) -> list[str]:
    """Folders the form offers: those of the board's conversations, then the folders under ~/git."""
    try:
        names = sorted(e.name for e in os.scandir(home / "git") if e.is_dir() and not e.name.startswith("."))
    except OSError:
        names = []
    out: list[str] = []
    for path in [*recent, *(str(home / "git" / n) for n in names)]:
        if path and os.path.isdir(path) and (shown := _tilde(os.path.normpath(path), home)) not in out:
            out.append(shown)
    return out[:FOLDERS_LIMIT]
