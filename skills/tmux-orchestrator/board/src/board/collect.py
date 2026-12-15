"""One poll: call each data source, build the Board. A failing source contributes nothing."""
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from .checkpoint import WordCache, find_transcript
from .config import profiles
from .ended import ended_today
from .model import Board, build_board, live_title, state_requests
from .links import link_rules
from .prlist import Found, PrBook
from .prs import PrLinkCache, PrStatusCache, row_prs
from .schedule import ScheduleCache
from .sessions import read_live_sessions
from .tmuxdata import list_panes, pane_states
from .usage import UsageStore

log = logging.getLogger(__name__)
T = TypeVar("T")


def _safe(source: str, fn: Callable[[], T], default: T) -> T:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - one source must not take the board down
        log.warning("source %s failed: %s", source, type(e).__name__)  # name only, never content
        return default


def collect(home: Path, now: datetime, words: WordCache, prlinks: PrLinkCache | None = None,
            prstatus: PrStatusCache | None = None, usage: UsageStore | None = None,
            schedule: ScheduleCache | None = None, prbook: PrBook | None = None) -> Board:
    profs = profiles(home)
    homes = {p.name: p.home for p in profs}
    cmds = {p.name: p.claude_cmd for p in profs}
    live_or_none = _safe("sessions", lambda: read_live_sessions(profs), None)
    live = live_or_none or []
    panes = _safe("panes", list_panes, [])
    # Without the live list every running conversation would look ended (and resumable twice).
    ended = [] if live_or_none is None else _safe(
        "ended",
        lambda: ended_today(profs, {s.session_id for s in live}, now, live_titles=[live_title(s) for s in live]),
        [],
    )
    states = _safe("pane_states", lambda: pane_states(state_requests(live, panes, ended)), {})

    paths = _safe("transcripts", lambda: {
        s.session_id: find_transcript(homes[s.profile], s.session_id) for s in live if s.profile in homes}, {})

    def read_words() -> dict[str, str]:
        out = {}
        for sid, path in paths.items():
            word = words.get(path) if path else None
            if word:
                out[sid] = word
        return out

    def read_asking() -> set[str]:
        return {sid for sid, path in paths.items() if path and words.asks(path)}

    def read_prs() -> dict[str, list[dict]]:
        prstatus.begin_round()
        out = {}
        for sid, path in paths.items():
            rows = row_prs(prlinks.links(path), prstatus.get) if path else []
            if rows:
                out[sid] = rows
        return out

    def read_timers() -> dict[str, list[dict]]:
        out = {}
        for s in live:
            found = schedule.timers(s.pid, paths.get(s.session_id))
            if found:
                out[s.session_id] = found
        return out

    word_map = _safe("words", read_words, {})
    asking = _safe("asking", read_asking, set())
    timer_map = _safe("schedule", read_timers, {}) if schedule else {}
    pr_map = _safe("prs", read_prs, {}) if prlinks and prstatus else {}
    board = build_board(live, panes, states, word_map, ended, cmds, prs=pr_map, timers=timer_map, asking=asking)

    def read_open_prs() -> dict:  # after read_prs: its begin_round() must not forget what this asks for
        found = []
        for g in board.groups:
            for r in g.rows:
                path = paths.get(r.session_id) if r.session_id else None
                if path:
                    found.extend(Found(g.key, r.name, r.role, link) for link in prlinks.links(path))
        return prbook.update(found, prstatus.get)

    if prbook and prlinks and prstatus:
        board.open_prs = _safe("open_prs", read_open_prs, {})
    board.link_owners = sorted(_safe("links", lambda: link_rules(home), {}))
    if usage is not None:
        ts = int(now.timestamp())
        if live_or_none is not None:
            _safe("usage", lambda: usage.update(live, ts), None)
        board.usage = _safe("usage", lambda: usage.snapshot(ts), {})
    return board
