"""Bring a conversation that runs outside tmux forward in its own app: the exact Ghostty tab, else the app's window."""
import json
import logging
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlparse

log = logging.getLogger(__name__)
TIMEOUT = 30    # seconds for one call: the first Ghostty jump waits on macOS's Automation prompt
MAX_DEPTH = 32  # parents walked from the Claude process before giving up
TTY_RE = re.compile(r"ttys\d{1,4}")
BUNDLE_RE = re.compile(r"^(/.+?\.app)/")  # shortest prefix: the outermost bundle, not a helper app inside it
VSCODE_STORAGE = {"Visual Studio Code.app": "Code"}  # bundle -> folder under ~/Library/Application Support
NOT_AUTHORIZED = "(-1743)"  # osascript's error when macOS has not allowed Apple events to Ghostty
ALLOW_GHOSTTY = "Allow the board to control Ghostty: System Settings, Privacy & Security, Automation."
NO_ANSWER = "Ghostty did not answer. If macOS asked to let the board control Ghostty, allow it and click again."

# The tty arrives as argv, never as script text.
GHOSTTY_SCRIPT = """on run argv
	set want to item 1 of argv
	tell application "Ghostty"
		repeat with w in windows
			repeat with t in tabs of w
				repeat with s in terminals of t
					if (tty of s) is want then
						select tab t
						focus s
						activate
						return "found"
					end if
				end repeat
			end repeat
		end repeat
	end tell
	return "missing"
end run"""

Run = Callable[..., subprocess.CompletedProcess]


class JumpError(Exception):
    """A jump that could not be made; the message is for the page."""


class Host(NamedTuple):
    bundle: str       # the outermost .app in the Claude process's ancestry
    tty: str | None   # /dev/ttysNNN of the Claude process, when it has one


def _ps_table(run: Run) -> dict[int, tuple[int, str, str]]:
    """pid -> (ppid, tty, command path), from one ps call."""
    r = run(["ps", "-axo", "pid=,ppid=,tty=,comm="], capture_output=True, text=True, timeout=TIMEOUT)
    table = {}
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = (int(parts[1]), parts[2], parts[3])
    return table


def find_host(pid: int, run: Run = subprocess.run) -> Host | None:
    table = _ps_table(run)
    if pid not in table:
        return None
    tty = table[pid][1]
    tty = f"/dev/{tty}" if TTY_RE.fullmatch(tty) else None
    p = pid
    for _ in range(MAX_DEPTH):
        entry = table.get(p)
        if entry is None:
            return None
        m = BUNDLE_RE.match(entry[2])
        if m:
            return Host(m.group(1), tty)
        if entry[0] <= 1:
            return None
        p = entry[0]
    return None


def vscode_folder(cwd: str, storage: Path) -> str | None:
    """The deepest folder open in a VS Code window that holds cwd, from VS Code's own window list."""
    try:
        d = json.loads(storage.read_text())
    except (OSError, ValueError):
        return None
    ws = d.get("windowsState") if isinstance(d, dict) else None
    if not isinstance(ws, dict):
        return None
    opened = ws.get("openedWindows")
    windows = [ws.get("lastActiveWindow"), *(opened if isinstance(opened, list) else [])]
    best = None
    for w in windows:
        uri = w.get("folder") if isinstance(w, dict) else None
        if not isinstance(uri, str) or not uri.startswith("file://"):
            continue
        folder = unquote(urlparse(uri).path).rstrip("/")
        if folder and (cwd == folder or cwd.startswith(folder + "/")) and (best is None or len(folder) > len(best)):
            best = folder
    return best


def _bring_forward(run: Run, bundle: str, *paths: str) -> None:
    r = run(["open", "-a", bundle, *paths], capture_output=True, text=True, timeout=TIMEOUT)
    if r.returncode != 0:
        raise JumpError(f"Could not bring {Path(bundle).stem} forward.")


def _ghostty_focus(run: Run, tty: str) -> bool:
    try:
        r = run(["osascript", "-e", GHOSTTY_SCRIPT, tty], capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise JumpError(NO_ANSWER) from None
    if r.returncode != 0:
        if NOT_AUTHORIZED in r.stderr:
            raise JumpError(ALLOW_GHOSTTY)
        log.warning("ghostty focus failed rc=%s", r.returncode)
        return False
    return r.stdout.strip() == "found"


def jump(pid: int, cwd: str, run: Run = subprocess.run, home: Path | None = None) -> str:
    """Bring the conversation's terminal forward; returns a line for the page, or raises JumpError."""
    host = find_host(pid, run)
    if host is None:
        raise JumpError("Can't tell which app it runs in.")
    bundle, name = Path(host.bundle).name, Path(host.bundle).stem
    if bundle == "Ghostty.app":
        if host.tty and _ghostty_focus(run, host.tty):
            return "Opened its Ghostty tab."
        _bring_forward(run, host.bundle)
        return "Brought Ghostty forward: its tab was not found."
    if bundle in VSCODE_STORAGE:
        storage = (home or Path.home()) / "Library/Application Support" / VSCODE_STORAGE[bundle] / \
            "User/globalStorage/storage.json"
        folder = vscode_folder(cwd, storage)
        _bring_forward(run, host.bundle, *([folder] if folder else []))
        if folder:
            return f"Brought its {name} window forward: pick its terminal tab there."
        return f"Brought {name} forward: its window was not found."
    _bring_forward(run, host.bundle)
    return f"Brought {name} forward."
