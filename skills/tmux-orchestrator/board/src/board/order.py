"""The manual order of the board's groups: set by dragging, saved in the state folder."""
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import Group

log = logging.getLogger(__name__)
MAX_KEYS = 500
MAX_KEY_LEN = 200


def clean_keys(value) -> list[str] | None:
    """Group keys from the page or the file: strings only, no duplicates, at most MAX_KEYS. None if not a list."""
    if not isinstance(value, list):
        return None
    out: list[str] = []
    seen: set[str] = set()
    for k in value:
        if isinstance(k, str) and 0 < len(k) <= MAX_KEY_LEN and k not in seen:
            seen.add(k)
            out.append(k)
            if len(out) == MAX_KEYS:
                break
    return out


def load_order(path: Path) -> list[str]:
    try:
        return clean_keys(json.loads(path.read_text())) or []
    except (OSError, ValueError):
        return []


def save_order(path: Path, keys: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keys, f)
    os.replace(tmp, path)


def apply_order(groups: "list[Group]", keys: list[str]) -> "list[Group]":
    """The saved order, then groups not in it, in the order they came in: a new group never moves the others."""
    pos = {k: i for i, k in enumerate(keys)}
    new = [g for g in groups if g.key not in pos]
    placed = sorted((g for g in groups if g.key in pos), key=lambda g: pos[g.key])
    return placed + new
