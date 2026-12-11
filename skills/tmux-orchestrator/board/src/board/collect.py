"""One poll: call each data source, build the Board. A failing source contributes nothing."""
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from .checkpoint import WordCache, find_transcript
from .config import profiles
from .ended import ended_today
from .model import Board, build_board, live_title
from .sessions import read_live_sessions
from .tmuxdata import list_panes, pane_states

log = logging.getLogger(__name__)
T = TypeVar("T")


def _safe(source: str, fn: Callable[[], T], default: T) -> T:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - one source must not take the board down
        log.warning("source %s failed: %s", source, type(e).__name__)  # name only, never content
        return default


def collect(home: Path, now: datetime, words: WordCache) -> Board:
    profs = profiles(home)
    homes = {p.name: p.home for p in profs}
    cmds = {p.name: p.claude_cmd for p in profs}
    live_or_none = _safe("sessions", lambda: read_live_sessions(profs), None)
    live = live_or_none or []
    panes = _safe("panes", list_panes, [])
    claude_status = {s.pane_id: s.status for s in live if s.pane_id}
    states = _safe("pane_states", lambda: pane_states(claude_status), {})

    def read_words() -> dict[str, str]:
        out = {}
        for s in live:
            path = find_transcript(homes[s.profile], s.session_id) if s.profile in homes else None
            word = words.get(path) if path else None
            if word:
                out[s.session_id] = word
        return out

    word_map = _safe("words", read_words, {})
    # Without the live list every running conversation would look ended (and resumable twice).
    ended = [] if live_or_none is None else _safe(
        "ended",
        lambda: ended_today(profs, {s.session_id for s in live}, now, live_titles=[live_title(s) for s in live]),
        [],
    )
    return build_board(live, panes, states, word_map, ended, cmds)
