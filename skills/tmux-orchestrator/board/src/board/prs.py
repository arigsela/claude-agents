"""PRs a conversation opened, from its transcript's pr-link records, and their state on GitHub through gh.

Privacy: only pr-link lines are parsed, and only a PR's URL, repository and number leave this module.
"""
import json
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)
URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d{1,9})")
GH_TIMEOUT = 20      # seconds for one gh call
TTL = 120.0          # seconds before an open PR is looked up again
ROUND_LIMIT = 10     # gh calls in one refresh
DONE_STATES = ("CLOSED", "MERGED")
FAIL = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
PENDING = {"PENDING", "EXPECTED"}
REVIEW = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes", "REVIEW_REQUIRED": "required"}
GH_FIELDS = "state,isDraft,statusCheckRollup,reviewDecision,latestReviews"
# gh keeps each reviewer's name and review text; only the review states come out of it
GH_JQ = "{state, isDraft, statusCheckRollup, reviewDecision, reviews: [.latestReviews[]?.state]}"


class PrLink(NamedTuple):
    url: str
    repo: str
    number: int


class PrStatus(NamedTuple):
    state: str          # OPEN, CLOSED, MERGED, or UNKNOWN when gh could not read it
    draft: bool
    checks: str | None  # pass, fail, pending, none; None when unknown
    review: str | None = None  # approved, changes, required; None when no review is asked for, or unknown


def _link(rec) -> PrLink | None:
    if not isinstance(rec, dict) or rec.get("type") != "pr-link":
        return None
    url, repo, number = rec.get("prUrl"), rec.get("prRepository"), rec.get("prNumber")
    m = URL_RE.fullmatch(url) if isinstance(url, str) else None
    if m is None or not isinstance(number, int) or isinstance(number, bool):
        return None
    if repo != m.group(1) or number != int(m.group(2)):
        return None
    return PrLink(url, repo, number)


class PrLinkCache:
    """Reads each transcript once, then only what was appended since."""

    def __init__(self) -> None:
        self._seen: dict[Path, tuple[int, int, list[PrLink]]] = {}  # path -> (inode, offset, links)

    def links(self, path: Path) -> list[PrLink]:
        path = Path(path)
        try:
            st = path.stat()
        except OSError:
            self._seen.pop(path, None)
            return []
        ino, offset, found = self._seen.get(path, (st.st_ino, 0, []))
        if ino != st.st_ino or st.st_size < offset:
            offset, found = 0, []
        if st.st_size > offset:
            try:
                with open(path, "rb") as f:
                    f.seek(offset)
                    data = f.read(st.st_size - offset)
            except OSError:
                return list(found)
            end = data.rfind(b"\n") + 1  # a last line still being written waits for the next read
            found = list(found)
            for line in data[:end].split(b"\n"):
                if b'"pr-link"' not in line:
                    continue
                try:
                    link = _link(json.loads(line))
                except ValueError:
                    continue
                if link is not None and link not in found:
                    found.append(link)
            offset += end
        self._seen[path] = (st.st_ino, offset, found)
        return list(found)


def checks_summary(rollup) -> str:
    states = set()
    for c in rollup if isinstance(rollup, list) else []:
        if not isinstance(c, dict):
            continue
        if c.get("__typename") == "StatusContext":
            s = c.get("state")
            states.add("fail" if s in FAIL else "pending" if s in PENDING else "pass")
        elif c.get("__typename") == "CheckRun":
            if c.get("status") != "COMPLETED":
                states.add("pending")
            else:
                states.add("fail" if c.get("conclusion") in FAIL else "pass")
    for s in ("fail", "pending", "pass"):
        if s in states:
            return s
    return "none"


def review_summary(decision, reviews) -> str | None:
    """GitHub's own decision when it gives one. It gives none where the branch asks for no review, so then each
    reviewer's latest review decides: any that asks for changes, else any approval."""
    if decision in REVIEW:
        return REVIEW[decision]
    states = {s for s in reviews if isinstance(s, str)} if isinstance(reviews, list) else set()
    for s in ("CHANGES_REQUESTED", "APPROVED"):
        if s in states:
            return REVIEW[s]
    return None


def _gh_env() -> dict[str, str]:
    return {**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}


class PrStatusCache:
    """PR states from gh. The poll asks with get(); a slower loop calls refresh_due() for what was asked."""

    def __init__(self, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                 clock: Callable[[], float] = time.monotonic, ttl: float = TTL) -> None:
        self._run, self._clock, self._ttl = run, clock, ttl
        self._status: dict[str, tuple[PrStatus, float]] = {}
        self._wanted: set[str] = set()
        self._lock = threading.Lock()

    def begin_round(self) -> None:
        """A new poll: only the PRs it asks for stay wanted."""
        with self._lock:
            self._wanted = set()

    def get(self, url: str) -> PrStatus | None:
        with self._lock:
            self._wanted.add(url)
            hit = self._status.get(url)
        return hit[0] if hit else None

    def _due(self) -> list[str]:
        now = self._clock()
        with self._lock:
            missing = [u for u in self._wanted if u not in self._status]
            stale = sorted((u for u in self._wanted if u in self._status
                            and self._status[u][0].state not in DONE_STATES
                            and now - self._status[u][1] >= self._ttl), key=lambda u: self._status[u][1])
        return sorted(missing) + stale

    def _fetch(self, url: str) -> PrStatus:
        try:
            r = self._run(["gh", "pr", "view", url, "--json", GH_FIELDS, "--jq", GH_JQ],
                          capture_output=True, text=True, timeout=GH_TIMEOUT, env=_gh_env())
            d = json.loads(r.stdout) if r.returncode == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            d = None
        state = d.get("state") if isinstance(d, dict) else None
        if state not in ("OPEN", *DONE_STATES):
            return PrStatus("UNKNOWN", False, None)
        return PrStatus(state, d.get("isDraft") is True, checks_summary(d.get("statusCheckRollup")),
                        review_summary(d.get("reviewDecision"), d.get("reviews")))

    def refresh_due(self, limit: int = ROUND_LIMIT) -> int:
        due = self._due()[:limit]
        for url in due:
            status = self._fetch(url)
            with self._lock:
                self._status[url] = (status, self._clock())
        if due:
            log.info("pr status refreshed: %d", len(due))
        return len(due)


def row_prs(links: list[PrLink], status_of: Callable[[str], PrStatus | None]) -> list[dict]:
    """The PRs a row shows: only those gh read as open and not a draft. Merged, closed, draft, not yet read
    and unreadable PRs drop out, so a merged PR gh cannot see never shows as active."""
    out = []
    for link in links:
        st = status_of(link.url)
        if st is None or st.state != "OPEN" or st.draft:
            continue
        out.append({"url": link.url, "repo": link.repo, "number": link.number, "state": "ready",
                    "checks": st.checks})
    return out
