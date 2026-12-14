"""Paths, ports and Claude profiles for the conversation board."""
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_PORT = 18490
SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"


def state_dir(home: Path | None = None) -> Path:
    env = os.environ.get("BOARD_STATE_DIR")
    if env:
        return Path(env)
    return (home if home is not None else Path.home()) / ".claude/board"


STATE_DIR = state_dir(Path.home())


@dataclass(frozen=True)
class Profile:
    name: str
    home: Path
    claude_cmd: str


def _expand(home: Path, value: str) -> Path:
    return home / value[2:] if value.startswith("~/") else Path(value)


def profiles(home: Path, config: Path | None = None) -> list[Profile]:
    result = [Profile("claude", home / ".claude", "claude")]
    path = config if config is not None else state_dir(home) / "profiles.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return result
    except (OSError, ValueError):
        log.warning("profiles file unreadable or not valid JSON; using claude only")
        return result
    if not isinstance(data, list):
        log.warning("profiles file is not a JSON list; using claude only")
        return result
    for i, e in enumerate(data):
        if not (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("name", "home", "claude_cmd"))):
            log.warning("profiles entry %d skipped: needs string name, home and claude_cmd", i)
            continue
        if e["name"] == "claude":
            log.warning("profiles entry %d skipped: name 'claude' is built in", i)
            continue
        result.append(Profile(e["name"], _expand(home, e["home"]), e["claude_cmd"]))
    return result
