"""What a conversation has waiting to run later: a background command that sleeps until its time, a /loop
wake-up, or a cron job set in the session.

Claude Code keeps no list of these. A waiting command is found from the processes (a `sleep` under the
conversation's own process: when it started and for how long) and named from the transcript. Wake-ups and cron
jobs live only in the session's memory, so they are read from the transcript and count only while the process
that set them is still the one running.

Privacy: only tool calls that schedule something are parsed, and of each only its time and its one-line label
(the description the model gave the command, the wake-up's reason, the start of the cron prompt).
"""
import json
import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)
PS_TIMEOUT = 10        # seconds for the one ps call
PS_TTL = 5.0           # seconds a process list is reused: the board polls faster than this matters
MIN_SLEEP = 60         # a shorter sleep is a retry or a polling loop, not something scheduled
LABEL_MAX = 120
CRON_HORIZON = 8 * 24 * 60  # minutes ahead a cron job's next run is looked for
START_SLACK = 5        # seconds a record may predate the process start as ps reports it
PER_ROW = 8            # timers one conversation shows
_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
_SLEEP_ARG = re.compile(r"(\d+(?:\.\d+)?)([smhd]?)")
_JOB_ID = re.compile(r"\b(?:task|job) ([0-9a-f]{6,16})\b")
_NEEDLES = (b"run_in_background", b"ScheduleWakeup", b"CronCreate", b"CronDelete")


class Proc(NamedTuple):
    pid: int
    ppid: int
    age: int      # seconds since it started
    args: str


class Timer(NamedTuple):
    due: int        # epoch seconds
    label: str
    kind: str       # command, wakeup or cron
    repeats: bool


# ---- processes ------------------------------------------------------------------------------------

def _age(etime: str) -> int | None:
    """ps etime, [[dd-]hh:]mm:ss, in seconds."""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", etime)
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def parse_ps(text: str) -> list[Proc]:
    out = []
    for line in text.splitlines():
        f = line.split(None, 3)
        if len(f) < 4 or not (f[0].isdigit() and f[1].isdigit()):
            continue
        age = _age(f[2])
        if age is not None:
            out.append(Proc(int(f[0]), int(f[1]), age, f[3]))
    return out


def read_procs() -> list[Proc]:
    try:
        r = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,etime=,args="], capture_output=True, text=True,
                           timeout=PS_TIMEOUT, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_ps(r.stdout) if r.returncode == 0 else []


def sleep_seconds(args: str) -> float | None:
    """How long `sleep 600`, `/bin/sleep 5m` or `sleep 1h 30m` waits; None for anything else."""
    words = args.split()
    if len(words) < 2 or os.path.basename(words[0]) != "sleep":
        return None
    total = 0.0
    for w in words[1:]:
        m = _SLEEP_ARG.fullmatch(w)
        if not m:
            return None
        total += float(m.group(1)) * _UNITS[m.group(2)]
    return total


def waiting_commands(procs: list[Proc], root: int, now: float) -> list[tuple[int, str]]:
    """(due, command line) for each command started by process root that is asleep until later. The command
    line is that of root's own child, which holds the whole command the conversation ran."""
    by_pid = {p.pid: p for p in procs}
    latest: dict[int, int] = {}
    for p in procs:
        secs = sleep_seconds(p.args)
        if secs is None or secs < MIN_SLEEP:
            continue
        due = int(now - p.age + secs)
        top, hops = p, 0
        while top.ppid != root and top.ppid in by_pid and hops < 32:
            top, hops = by_pid[top.ppid], hops + 1
        if top.ppid != root or top.pid == p.pid or due <= now:
            continue
        latest[top.pid] = max(due, latest.get(top.pid, 0))
    return sorted((due, by_pid[pid].args) for pid, due in latest.items())


# ---- cron -----------------------------------------------------------------------------------------

def _field(spec: str, lo: int, hi: int) -> set[int] | None:
    out: set[int] = set()
    for part in spec.split(","):
        m = re.fullmatch(r"(\*|\d+(?:-\d+)?)(?:/(\d+))?", part)
        if not m:
            return None
        rng, step = m.group(1), int(m.group(2) or 1)
        if step < 1:
            return None
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (int(x) for x in rng.split("-"))
        else:
            a = int(rng)
            b = hi if m.group(2) else a
        if not (lo <= a <= b <= hi):
            return None
        out.update(range(a, b + 1, step))
    return out


def cron_next(expr: str, after: float, horizon: int = CRON_HORIZON) -> int | None:
    """Epoch seconds of the first minute after `after` that a 5-field cron expression matches, in local time.
    None when it is malformed or nothing matches within the horizon."""
    parts = expr.split()
    if len(parts) != 5:
        return None
    mins, hours, doms, months = (_field(p, lo, hi) for p, (lo, hi) in zip(parts[:4], ((0, 59), (0, 23), (1, 31),
                                                                                    (1, 12)), strict=True))
    dows = _field(parts[4], 0, 7)
    if None in (mins, hours, doms, months, dows):
        return None
    dows = {d % 7 for d in dows}  # 7 is Sunday too
    any_dom, any_dow = parts[2] == "*", parts[4] == "*"
    t = datetime.fromtimestamp(after).replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(horizon):
        dom_ok, dow_ok = t.day in doms, (t.isoweekday() % 7) in dows
        day_ok = (dom_ok and dow_ok) if (any_dom or any_dow) else (dom_ok or dow_ok)  # cron: either, if both set
        if t.minute in mins and t.hour in hours and t.month in months and day_ok:
            return int(t.timestamp())
        t += timedelta(minutes=1)
    return None


# ---- the transcript -------------------------------------------------------------------------------

def _label(text) -> str:
    line = " ".join(str(text or "").split())
    line = "".join(ch for ch in line if ch.isprintable())
    return line if len(line) <= LABEL_MAX else line[:LABEL_MAX - 1].rstrip() + "…"


def _epoch(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


@dataclass
class Seen:
    """What one transcript has scheduled so far."""
    commands: dict[str, str] = field(default_factory=dict)   # a sleeping command's text -> its description
    wakeup: tuple[float, float, str] | None = None            # (set at, delay seconds, reason); None once stopped
    crons: dict[str, tuple[float, str, str, bool]] = field(default_factory=dict)  # call id -> at, expr, label, repeats
    job_ids: dict[str, str] = field(default_factory=dict)     # cron job id -> the call that made it


def _take(rec: dict, seen: Seen) -> None:
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return
    at = _epoch(rec.get("timestamp"))
    for c in content:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "tool_result" and c.get("tool_use_id") in seen.crons:
            body = c.get("content")
            m = _JOB_ID.search(body if isinstance(body, str) else json.dumps(body))
            if m:
                seen.job_ids[m.group(1)] = c["tool_use_id"]
            continue
        if c.get("type") != "tool_use" or rec.get("type") != "assistant":
            continue
        name, inp = c.get("name"), c.get("input")
        if not isinstance(inp, dict):
            continue
        if name == "Bash" and inp.get("run_in_background") is True:
            command = inp.get("command")
            if isinstance(command, str) and "sleep" in command:
                seen.commands[command] = _label(inp.get("description")) or "Background command"
        elif name == "ScheduleWakeup" and at is not None:
            delay = inp.get("delaySeconds")
            if inp.get("stop") is True or not isinstance(delay, (int, float)) or isinstance(delay, bool):
                seen.wakeup = None
            else:
                seen.wakeup = (at, float(delay), _label(inp.get("reason")) or "Wake-up")
        elif name == "CronCreate" and at is not None and isinstance(inp.get("cron"), str) and c.get("id"):
            seen.crons[c["id"]] = (at, inp["cron"], _label(inp.get("prompt")) or "Cron job",
                                   inp.get("recurring") is not False)
        elif name == "CronDelete":
            seen.crons.pop(seen.job_ids.pop(str(inp.get("id")), ""), None)


def _matches(command: str, args: str) -> bool:
    """Whether a process's command line carries this command: Claude Code runs it as eval '<command>'."""
    return command in args or command.replace("'", "'\\''") in args


class ScheduleCache:
    """Reads each transcript once, then only what was appended since; one process list serves a whole poll."""

    def __init__(self, procs: Callable[[], list[Proc]] = read_procs, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time) -> None:
        self._procs_fn, self._clock, self._wall = procs, clock, wall
        self._procs: tuple[float, list[Proc]] | None = None
        self._files: dict[Path, tuple[int, int, Seen]] = {}  # path -> (inode, offset, what it scheduled)

    def _proc_list(self) -> list[Proc]:
        now = self._clock()
        if self._procs is None or now - self._procs[0] >= PS_TTL:
            self._procs = (now, self._procs_fn())
        return self._procs[1]

    def _seen(self, path: Path | None) -> Seen:
        if path is None:
            return Seen()
        path = Path(path)
        try:
            st = path.stat()
        except OSError:
            self._files.pop(path, None)
            return Seen()
        ino, offset, seen = self._files.get(path, (st.st_ino, 0, Seen()))
        if ino != st.st_ino or st.st_size < offset:
            offset, seen = 0, Seen()
        if st.st_size > offset:
            try:
                with open(path, "rb") as f:
                    f.seek(offset)
                    data = f.read(st.st_size - offset)
            except OSError:
                return seen
            end = data.rfind(b"\n") + 1  # a last line still being written waits for the next read
            for line in data[:end].split(b"\n"):
                wanted = any(n in line for n in _NEEDLES) or (
                    seen.crons and b"tool_result" in line and any(i.encode() in line for i in seen.crons))
                if not wanted or line.startswith(b'{"type":"api-request'):  # requests repeat every tool's schema
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("type") in ("assistant", "user"):
                    _take(rec, seen)
            offset += end
        self._files[path] = (st.st_ino, offset, seen)
        return seen

    def timers(self, pid: int, transcript: Path | None) -> list[dict]:
        """What the conversation running as process pid has waiting, soonest first."""
        now = self._wall()
        procs = self._proc_list()
        me = next((p for p in procs if p.pid == pid), None)
        if me is None:
            return []
        started = now - me.age - START_SLACK  # what an earlier run of this session set died with that run
        seen = self._seen(transcript)
        found: list[Timer] = []
        for due, args in waiting_commands(procs, pid, now):
            label = next((d for c, d in seen.commands.items() if _matches(c, args)), None)
            if label is None and " eval '" not in args:
                continue  # not a command the conversation ran: a tool server of its own, say
            found.append(Timer(due, label or "Background command", "command", False))
        if seen.wakeup and seen.wakeup[0] >= started and seen.wakeup[0] + seen.wakeup[1] > now:
            found.append(Timer(int(seen.wakeup[0] + seen.wakeup[1]), seen.wakeup[2], "wakeup", False))
        for at, expr, label, repeats in seen.crons.values():
            if at < started:
                continue
            due = cron_next(expr, now if repeats else at)
            if due is not None and due > now:
                found.append(Timer(due, label, "cron", repeats))
        return [t._asdict() for t in sorted(found)[:PER_ROW]]
