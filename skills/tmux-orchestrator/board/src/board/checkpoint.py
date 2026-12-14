"""Last checkpoint status word of a Claude Code transcript, and whether its last reply ends with a question.

Privacy: transcripts hold client data. Only the matched status word and that yes or no leave
this module; no transcript text appears in return values, exceptions or logs.
"""
import json
import re
from pathlib import Path

STATUS_WORDS = ("DONE", "NEEDS_YES", "NEEDS_CONTEXT", "BLOCKED", "WAITING")  # WAITING: an orchestrator's agents work
_WORD_RE = re.compile(r"^(DONE|NEEDS_YES|NEEDS_CONTEXT|BLOCKED|WAITING)\b")
_STRIP = " \t\r\n\f\v*#>`"


def find_transcript(profile_home: Path, session_id: str) -> Path | None:
    for p in sorted(Path(profile_home).glob(f"projects/*/{session_id}.jsonl")):
        return p
    return None


def _read_tail_lines(path: Path, tail_bytes: int) -> list[str]:
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            start = max(0, size - tail_bytes)
            f.seek(start)
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").split("\n")
    if start > 0:
        lines = lines[1:]
    return lines


def _starts_turn(rec: dict) -> bool:
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text" for b in content)
    return False


def _match(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    for line in text.split("\n"):
        line = line.lstrip(_STRIP)
        if line:
            m = _WORD_RE.match(line)
            return m.group(1) if m else None
    return None


def _asks(text: object) -> bool:
    """Whether the reply's last line ends with a question mark, markdown and quotes aside."""
    if not isinstance(text, str):
        return False
    lines = [ln for ln in (ln.rstrip(" \t\r*_`\"')”’") for ln in text.split("\n")) if ln]
    return bool(lines) and lines[-1].endswith(("?", "？"))


def last_status_word(path: Path, tail_bytes: int = 262144) -> str | None:
    return last_reply(path, tail_bytes)[0]


def last_reply(path: Path, tail_bytes: int = 262144) -> tuple[str | None, bool]:
    """(status word, whether the last text to the person ends with a question) of the last turn."""
    try:
        recs = []
        for line in _read_tail_lines(Path(path), tail_bytes):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and not rec.get("isSidechain", False):
                recs.append(rec)
        turn: list[dict] = []
        for rec in recs:
            if rec.get("type") == "user" and _starts_turn(rec):
                turn = []
            elif rec.get("type") == "assistant":
                turn.append(rec)
        last_send = last_text = None
        for rec in turn:
            content = (rec.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("name") == "SendMessage":
                    inp = b.get("input")
                    last_send = inp.get("message") if isinstance(inp, dict) else None
                elif b.get("type") == "text":
                    last_text = b.get("text")
        return _match(last_send if last_send is not None else last_text), _asks(last_text)
    except Exception:
        return None, False


class WordCache:
    def __init__(self) -> None:
        self._seen: dict[Path, tuple[tuple[int, int], tuple[str | None, bool]]] = {}

    def _reply(self, path: Path) -> tuple[str | None, bool]:
        path = Path(path)
        try:
            st = path.stat()
        except OSError:
            self._seen.pop(path, None)
            return None, False
        key = (st.st_mtime_ns, st.st_size)
        hit = self._seen.get(path)
        if hit and hit[0] == key:
            return hit[1]
        reply = last_reply(path)
        self._seen[path] = (key, reply)
        return reply

    def get(self, path: Path) -> str | None:
        return self._reply(path)[0]

    def asks(self, path: Path) -> bool:
        """Whether the last reply ends with a question: read with the word, from the same pass."""
        return self._reply(path)[1]
