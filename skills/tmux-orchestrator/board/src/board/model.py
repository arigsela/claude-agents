"""Pure model: states, the orchestrator tree, order, badge and JSON. No I/O."""
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum

from .ended import Ended, agent_command, orchestrator_command, tmux_safe_name
from .order import apply_order
from .sessions import LiveSession
from .tmuxdata import Pane


class State(str, Enum):  # most urgent first (the list itself keeps start order)
    NEEDS_YOU = "needs-you"
    ASKS_YOU = "asks-you"              # idle, and its last reply starts NEEDS_YES, NEEDS_CONTEXT or BLOCKED
    YOUR_TURN = "your-turn"
    DONE = "done"                      # idle, and its last reply starts DONE
    WORKING = "working"
    WAITING_AGENTS = "waiting-agents"  # idle, and its agents are still at work, or its last reply starts WAITING
    WAITING_ORCH = "waiting-orchestrator"
    ENDED = "ended"


PROMPTS = ("trust", "permission", "question")  # pane states that only Ari may answer


def board_state(pane_state: str, from_: str | None, role: str) -> State:
    if pane_state in PROMPTS:
        return State.NEEDS_YOU
    if pane_state == "working":
        return State.WORKING
    if pane_state == "idle":
        if role == "agent" and from_ == "orchestrator":
            return State.WAITING_ORCH
        return State.YOUR_TURN
    return State.ENDED  # dead, shell, or anything unknown


def outside_state(status: str) -> State:
    return State.WORKING if status == "busy" else State.YOUR_TURN


ASKS_WORDS = ("NEEDS_YES", "NEEDS_CONTEXT", "BLOCKED")


def with_word(state: State, word: str | None) -> State:
    """A your-turn row's status word says whether it asks something, finished, or waits on its agents."""
    if state is not State.YOUR_TURN:
        return state
    if word in ASKS_WORDS:
        return State.ASKS_YOU
    if word == "DONE":
        return State.DONE
    if word == "WAITING":
        return State.WAITING_AGENTS
    return state


@dataclass
class Row:
    key: str
    name: str
    title: str
    cwd: str
    profile: str | None
    role: str
    state: State
    since: str | None
    word: str | None
    pane: str | None
    session: str | None
    openable: bool
    resume_command: str | None
    resume_button: bool
    session_id: str | None
    prs: list[dict] = field(default_factory=list)  # PRs it opened, from prs.row_prs: URL, repo, number, states
    timers: list[dict] = field(default_factory=list)  # what it has waiting to run: schedule.ScheduleCache.timers


# Fixed on purpose: names, states, times, words, PR numbers and what is scheduled (time and a one-line label).
# Adding a Row field must be a deliberate edit here.
ROW_KEYS = frozenset({
    "key", "name", "title", "cwd", "profile", "role", "state", "since", "word",
    "pane", "session", "openable", "resume_command", "resume_button", "session_id", "prs", "timers", "unseen",
})


@dataclass
class Group:
    key: str
    kind: str  # "tmux" or "outside"
    rows: list[Row]


@dataclass
class Board:
    groups: list[Group]
    ended: list[Ended]
    usage: dict = field(default_factory=dict)  # usage.UsageStore.snapshot(): plan usage per profile
    open_prs: dict = field(default_factory=dict)  # prlist.PrBook.update(): open PRs, kept after their row ends
    link_owners: list[str] = field(default_factory=list)  # owners whose PR links the server opens: links.py


def live_title(s: LiveSession) -> str:
    return s.name or os.path.basename(s.cwd.rstrip("/"))


def _hhmm(ms: int) -> str | None:
    return datetime.fromtimestamp(ms / 1000).strftime("%H:%M") if ms else None


def _group_key(g: Group, created: dict[str, int]) -> tuple:
    """Stable on purpose: tmux sessions in the order they started, then the outside group. A state change
    recolours a row's dot and never moves it."""
    return (g.kind == "outside", created.get(g.key, 0), g.key)


def _pick_root(panes: list[Pane], live_ids: set[str]) -> Pane:
    for p in panes:
        if p.agent == "orchestrator":
            return p
    liveps = [p for p in panes if p.pane_id in live_ids]
    return liveps[0] if liveps else panes[0]


def _by_session(panes: list[Pane]) -> dict[str, list[Pane]]:
    """Each tmux session's panes, in window and pane order."""
    sessions: dict[str, list[Pane]] = {}
    for p in sorted(panes, key=lambda p: (p.window_index, p.pane_index)):
        sessions.setdefault(p.session, []).append(p)
    return sessions


def _ended_orchestrator(sess: str, root: Pane, ended: list[Ended]) -> bool:
    """A tmux session named after an orchestrator that ended today, sitting in its folder: that orchestrator's."""
    return any(e.role == "orchestrator" and tmux_safe_name(e.title) == sess and e.cwd == root.path for e in ended)


def _kept_without_claude(sess: str, sps: list[Pane], live_ids: set[str], ended: list[Ended]) -> bool:
    """No live Claude and no @agent pane, yet an orchestrator's session: started by tmux-claude, or named after an
    orchestrator that ended today. Its root is its first pane. Every other such session stays hidden."""
    if any(p.pane_id in live_ids or p.agent for p in sps):
        return False
    return any(p.tmux_claude for p in sps) or _ended_orchestrator(sess, sps[0], ended)


def state_requests(live: list[LiveSession], panes: list[Pane], ended: list[Ended]) -> dict[str, str | None]:
    """What pane_states needs for every row pane that can hold Claude: a live session's pane gets its status; an
    @agent pane without one, or the root of a session kept without Claude (it may sit at the trust dialog before
    Claude writes its session file), gets None, and pane-state.sh then looks it up, as agents.sh does."""
    ids = {p.pane_id for p in panes}
    live_ids = {s.pane_id for s in live if s.pane_id in ids}
    req: dict[str, str | None] = {p.pane_id: None for p in panes if p.agent}
    for sess, sps in _by_session(panes).items():
        if _kept_without_claude(sess, sps, live_ids, ended):
            req[sps[0].pane_id] = None
    req.update({s.pane_id: s.status for s in live if s.pane_id in ids})
    return req


def _match_ended(unused: list[Ended], title: str, sess: str, role: str) -> Ended | None:
    e = next((e for e in unused if e.title == title), None)
    if e is None and role == "orchestrator":  # a title with characters tmux names can't hold
        e = next((e for e in unused if e.role == "orchestrator" and tmux_safe_name(e.title) == sess), None)
    return e


def build_board(
    live: list[LiveSession],
    panes: list[Pane],
    states: dict[str, str],
    words: dict[str, str],
    ended: list[Ended],
    claude_cmds: dict[str, str],
    prs: dict[str, list[dict]] | None = None,
    timers: dict[str, list[dict]] | None = None,
    asking: set[str] | None = None,
) -> Board:
    """asking: sessions whose last reply ends with a question. Such an orchestrator stays your turn while its
    agents work; any other idle one with a working agent is waiting on them, status word or not."""
    prs = prs or {}
    timers = timers or {}
    asking = asking or set()
    by_id = {p.pane_id: p for p in panes}
    live_by_pane = {s.pane_id: s for s in live if s.pane_id in by_id}
    outside_live = [s for s in live if s.pane_id not in by_id]
    unused = list(ended)

    def cmd(profile: str) -> str:
        return claude_cmds.get(profile, "claude")

    live_ids = set(live_by_pane)
    groups = []
    for sess, sps in _by_session(panes).items():
        if not any(p.pane_id in live_ids or p.agent for p in sps) and not _kept_without_claude(
                sess, sps, live_ids, ended):
            continue
        root = _pick_root(sps, live_ids)
        rows = []
        for p in sps:
            s = live_by_pane.get(p.pane_id)
            if p is not root and not s and not p.agent:
                continue
            role = "orchestrator" if p is root else "agent"
            agent = p.agent if p.agent and p.agent != "orchestrator" else None
            ps = states.get(p.pane_id)
            if s:
                title = live_title(s)
                if ps is None:  # pane_states failed: fall back to the session file's own status
                    ps = "working" if s.status == "busy" else "idle"
            else:
                title = sess if role == "orchestrator" else f"{sess}-{p.agent}"
                # an @agent pane gets the shared rule; a pane with neither Claude nor @agent has ended, unless it
                # shows a prompt (Claude at the trust dialog has written no session file yet)
                ps = (ps if p.agent or ps in PROMPTS else None) or "dead"
            name = agent or title
            word = words.get(s.session_id) if s else None
            state = with_word(board_state(ps, p.from_, role), word)
            row = Row(p.pane_id, name, title, s.cwd if s else p.path, s.profile if s else None, role, state,
                      p.since, word, p.pane_id, sess, True,
                      None, False, s.session_id if s else None, list(prs.get(s.session_id, [])) if s else [],
                      list(timers.get(s.session_id, [])) if s else [])
            if not s and state is State.ENDED:  # a pane at a prompt runs Claude: nothing to resume
                e = _match_ended(unused, title, sess, role)
                if e:
                    unused.remove(e)
                    row.session_id, row.profile, row.cwd = e.session_id, e.profile, e.cwd
                    row.resume_button = role == "orchestrator"
                    row.resume_command = (orchestrator_command(e, cmd(e.profile)) if role == "orchestrator"
                                          else agent_command(e, cmd(e.profile), root.pane_id, name))
            rows.append(row)
        head = next(r for r in rows if r.pane == root.pane_id)
        rest = [r for r in rows if r is not head]  # pane order, from _by_session
        if (head.state is State.YOUR_TURN and head.session_id not in asking
                and any(r.state is State.WORKING for r in rest)):
            head.state = State.WAITING_AGENTS  # it stopped to let them work: nothing here is for the person yet
        groups.append(Group(sess, "tmux", [head, *rest]))

    if outside_live:
        orows = []
        for s in sorted(outside_live, key=lambda s: s.pid):  # roughly the order they started
            t, word = live_title(s), words.get(s.session_id)
            state = with_word(outside_state(s.status), word)
            orows.append(Row(f"pid:{s.pid}", t, t, s.cwd, s.profile, "outside", state,
                             _hhmm(s.status_updated_ms), word, None, None, False,
                             None, False, s.session_id, list(prs.get(s.session_id, [])),
                             list(timers.get(s.session_id, []))))
        groups.append(Group("outside", "outside", orows))

    created = {}
    for p in panes:
        created[p.session] = min(created.get(p.session, p.created), p.created)
    groups.sort(key=lambda g: _group_key(g, created))
    # Ended today lists orchestrators only. An agent that ended is resumed from its orchestrator, and a dead
    # agent pane still gets its resume command above.
    return Board(groups, [e for e in unused if e.role == "orchestrator"])


class Seen:
    """In-memory record of the state each row had when the user last looked."""

    def __init__(self) -> None:
        self._tokens: dict[str, str] = {}

    @staticmethod
    def _token(row: Row) -> str:
        return f"{row.state.value}:{row.since}"

    def mark(self, row: Row) -> None:
        self._tokens[row.key] = self._token(row)

    def unseen(self, row: Row) -> bool:
        return self._tokens.get(row.key) != self._token(row)


def badge(board: Board, seen: Seen) -> int:
    """Rows that need or ask you, plus unseen your-turn and done rows the page can open (an outside row is never
    marked seen)."""
    n = 0
    for g in board.groups:
        for r in g.rows:
            if r.state in (State.NEEDS_YOU, State.ASKS_YOU) or (
                    r.state in (State.YOUR_TURN, State.DONE) and r.role != "outside" and seen.unseen(r)):
                n += 1
    return n


def counts(board: Board) -> dict:
    rows = [r for g in board.groups for r in g.rows]
    return {
        "needs": sum(r.state in (State.NEEDS_YOU, State.ASKS_YOU) for r in rows),
        "working": sum(r.state is State.WORKING for r in rows),
        "done": sum(r.state is State.DONE for r in rows),
        "prs": sum(p.get("state") == "ready" for r in rows for p in r.prs),
    }


def to_json(board: Board, seen: Seen, order: list[str] | None = None) -> dict:
    def row(r: Row) -> dict:
        d = asdict(r)
        d["state"] = r.state.value
        d["unseen"] = seen.unseen(r)
        return d

    groups = apply_order(board.groups, order) if order else board.groups
    return {
        "groups": [{"key": g.key, "kind": g.kind, "rows": [row(r) for r in g.rows]} for g in groups],
        "ended": [asdict(e) for e in board.ended],
        "badge": badge(board, seen),
        "usage": board.usage,
        "counts": counts(board),
        "open_prs": board.open_prs,
        "link_owners": list(board.link_owners),
        "order": list(order or []),
    }
