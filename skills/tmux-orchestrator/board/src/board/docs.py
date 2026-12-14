"""Documents a conversation names: find the file under a click in a pane, check the board may show it, render it."""
import csv
import html
import io
import os
import re
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt

from .term import run_tmux

MAX_BYTES = 2_000_000
MAX_TABLE_ROWS = 5000
MARKDOWN = (".md", ".markdown")
TABLES = {".tsv": "\t", ".csv": ","}
SUFFIXES = (*MARKDOWN, *TABLES, ".txt")  # text a person reads; never a config, key or log file
OPEN_HIDDEN = {".claude", ".github", ".superpowers"}  # every other dot-folder under home stays closed
JOIN_MAX = 3      # lines of a wrapped path looked at on each side of the click
CELL_MAX = 2000   # a column or row number past this is not a terminal cell
_LEAD = "([{<\"'`"
_TRAIL = ")]}>\"'`.,;:!?"
_LINE_NO = re.compile(r":\d+(?::\d+)?$")
_INNER = re.compile(r"[=:(\[{\"'`](~/|/)")
_TASK = re.compile(r"<li>(\s*<p>)?\[([ xX])\]\s")
_FRONT = re.compile(r"\A---\n(.*?\n)---\n", re.S)


class DocError(Exception):
    """The board will not show this path. The message is safe to show: it never repeats the path."""


# ---- which file a click means ---------------------------------------------------------------------

def _tokens(line: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", line)]


def _clean(s: str) -> str:
    return _LINE_NO.sub("", s.lstrip(_LEAD).rstrip(_TRAIL))


def candidates(lines: list[str], row: int, col: int) -> list[str]:
    """Strings that may be the path under a click, shortest join first. A long path is wrapped by the program
    that printed it, so the word under the click is tried alone, then joined with up to JOIN_MAX lines after it
    and before it. Only the caller's file check tells a real path from a wrong join."""
    if not (0 <= row < len(lines)):
        return []
    here = _tokens(lines[row])
    hit = [i for i, (a, b, _) in enumerate(here) if a <= col < b]
    if not hit:
        return []
    word = here[hit[0]][2]
    after: list[str] = []   # the next lines' text, while each is one unbroken word (the last may have more)
    if hit[0] == len(here) - 1:
        for line in lines[row + 1:row + 1 + JOIN_MAX]:
            toks = _tokens(line)
            if not toks:
                break
            after.append(toks[0][2])
            if len(toks) > 1:
                break
    before: list[str] = []  # the previous lines' last words, nearest first
    if hit[0] == 0:
        for line in reversed(lines[max(0, row - JOIN_MAX):row]):
            toks = _tokens(line)
            if not toks:
                break
            before.append(toks[-1][2])
            if len(toks) > 1:
                break
    out: list[str] = []
    joins = sorted(((b, f) for b in range(len(before) + 1) for f in range(len(after) + 1)),
                   key=lambda bf: (bf[0] + bf[1], bf[0]))
    for b, f in joins:
        joined = "".join(reversed(before[:b])) + word + "".join(after[:f])
        forms = [_clean(joined)]
        m = _INNER.search(joined)  # key=/path, "see:/path"
        if m:
            forms.append(_clean(joined[m.start(1):]))
        out.extend(s for s in forms if s and s not in out)
    return out


def allowed(path: str | os.PathLike, home: Path) -> Path:
    """The real path, if it is a readable text document under home. Raises DocError otherwise."""
    try:
        real = Path(os.path.realpath(path))
        base = Path(os.path.realpath(home))
        rel = real.relative_to(base)
    except (OSError, ValueError):
        raise DocError("The board only shows files under your home folder") from None
    if any(part.startswith(".") and part not in OPEN_HIDDEN for part in rel.parts):
        raise DocError("The board does not show files in hidden folders")
    if real.suffix.lower() not in SUFFIXES:
        raise DocError("The board shows .md, .txt, .tsv and .csv files only")
    try:
        if not real.is_file():
            raise DocError("No such file")
        if real.stat().st_size > MAX_BYTES:
            raise DocError("That file is too large to show")
    except OSError:
        raise DocError("No such file") from None
    return real


def resolve(found: list[str], cwd: str, home: Path) -> Path | None:
    """The first candidate that is a document the board may show. ~ is home; a relative path starts at cwd."""
    for text in found:
        if text == "~" or text.startswith("~/"):
            text = str(home) + text[1:]
        elif not text.startswith("/"):
            if not cwd:
                continue
            text = os.path.join(cwd, text)
        try:
            return allowed(os.path.normpath(text), home)
        except DocError:
            continue
    return None


def _cell(n) -> bool:
    return isinstance(n, int) and not isinstance(n, bool) and 0 <= n < CELL_MAX


async def at(tty: str, col, row, home: Path) -> Path | None:
    """The document named under cell (col, row) of the tmux client on this tty, or None."""
    if not (tty and _cell(col) and _cell(row)):
        return None
    _, out = await run_tmux("list-clients", "-F",
                            "#{client_tty}\t#{window_id}\t#{window_zoomed_flag}\t#{status}\t#{status-position}")
    mine = [f for f in (line.split("\t") for line in out.splitlines()) if len(f) == 5 and f[0] == tty]
    if not mine:
        return None
    _, window, zoomed, status, where = mine[0]
    if where == "top" and status != "off":  # the status lines sit above the panes
        row -= int(status) if status.isdigit() else 1
    _, out = await run_tmux("list-panes", "-t", window, "-F",
                            "#{pane_id}\t#{pane_left}\t#{pane_top}\t#{pane_width}\t#{pane_height}\t#{pane_active}"
                            "\t#{pane_current_path}")
    for f in (line.split("\t") for line in out.splitlines()):
        if len(f) != 7 or not all(x.isdigit() for x in f[1:6]):
            continue
        pane, (left, top, width, height, active), cwd = f[0], map(int, f[1:6]), f[6]
        if zoomed == "1" and not active:  # a zoomed window shows its active pane only
            continue
        if left <= col < left + width and top <= row < top + height:
            rc, text = await run_tmux("capture-pane", "-p", "-t", pane)
            if rc != 0:
                return None
            return resolve(candidates(text.split("\n"), row - top, col - left), cwd, home)
    return None


# ---- showing it -----------------------------------------------------------------------------------

def shown(path: Path, home: Path) -> str:
    """The path as the page prints it: ~ for the home folder."""
    try:
        return "~/" + str(path.relative_to(Path(os.path.realpath(home))))
    except ValueError:
        return str(path)


def doc_url(path: str | os.PathLike, fragment: str = "") -> str:
    return "/doc?path=" + quote(str(path), safe="/") + (f"#{quote(fragment)}" if fragment else "")


def _slug(text: str, seen: dict[str, int]) -> str:
    slug = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", text.lower()).strip()) or "section"
    n = seen.get(slug, 0)
    seen[slug] = n + 1
    return slug if n == 0 else f"{slug}-{n}"


def _image(self, tokens, idx, options, env) -> str:  # no image is fetched: the page shows its description
    return f'<span class="img">[image: {html.escape(tokens[idx].content or "no description")}]</span>'


def _markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])  # raw HTML shows as text
    md.add_render_rule("image", _image)
    return md


def _link(token, folder: Path) -> None:
    href = token.attrGet("href") or ""
    parts = urlsplit(href)
    if parts.scheme or parts.netloc:  # a web link: its own window, told nothing about this one
        token.attrSet("target", "_blank")
        token.attrSet("rel", "noopener noreferrer")
    elif parts.path:  # another file: through the board, which checks it when it is opened
        target = os.path.normpath(os.path.join(folder, unquote(parts.path)))
        token.attrSet("href", doc_url(target, unquote(parts.fragment)))


def render_markdown(text: str, folder: Path) -> str:
    front = _FRONT.match(text)
    if front:
        text = text[front.end():]
    md = _markdown()
    tokens = md.parse(text)
    seen: dict[str, int] = {}
    for i, tok in enumerate(tokens):
        if tok.type == "heading_open" and i + 1 < len(tokens):
            plain = "".join(c.content for c in tokens[i + 1].children or [] if c.type in ("text", "code_inline"))
            tok.attrSet("id", _slug(plain, seen))
        for child in tok.children or []:
            if child.type == "link_open":
                _link(child, folder)
    body = md.renderer.render(tokens, md.options, {})
    body = _TASK.sub(lambda m: (f'<li class="task">{m.group(1) or ""}'
                                f'<span class="box">{"☐" if m.group(2) == " " else "☑"}</span> '), body)
    if front:
        body = f'<pre class="front">{html.escape(front.group(1).rstrip())}</pre>\n' + body
    return body


def render_table(text: str, delimiter: str) -> str:
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    rows = [r for r in rows if r]
    if not rows:
        return '<p class="note">This file is empty.</p>'
    more = len(rows) - 1 - MAX_TABLE_ROWS
    head, body = rows[0], rows[1:1 + MAX_TABLE_ROWS]
    out = ["<table>", "<thead><tr>", *(f"<th>{html.escape(c)}</th>" for c in head), "</tr></thead>", "<tbody>"]
    for r in body:
        out.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>")
    out.append("</tbody></table>")
    if more > 0:
        out.append(f'<p class="note">{more} more rows are not shown.</p>')
    return "\n".join(out)


def render(path: Path) -> tuple[str, str]:
    """(kind, body HTML) for an allowed file. Every piece of the file's text is escaped."""
    with open(path, "rb") as f:
        text = f.read(MAX_BYTES + 1)[:MAX_BYTES].decode("utf-8", errors="replace").replace("\r\n", "\n")
    suffix = path.suffix.lower()
    if suffix in MARKDOWN:
        return "md", render_markdown(text, path.parent)
    if suffix in TABLES:
        return "table", render_table(text, TABLES[suffix])
    return "text", f"<pre>{html.escape(text)}</pre>"


def stamp(path: Path) -> str:
    """Changes when the file does: what the open page polls for."""
    st = path.stat()
    return f"{st.st_mtime_ns}-{st.st_size}"


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
<link rel="stylesheet" href="/static/doc.css">
</head>
<body data-path="{path}" data-stamp="{stamp}">
<header><span id="name">{name}</span><span id="where">{where}</span><span id="when">{when}</span></header>
<main class="doc {kind}">
{body}
</main>
<script src="/static/doc.js"></script>
</body>
</html>
"""


def page(path: Path, home: Path) -> str:
    kind, body = render(path)
    e = html.escape
    when = time.strftime("changed %b %-d %H:%M", time.localtime(path.stat().st_mtime))
    return PAGE.format(name=e(path.name), path=e(str(path)), stamp=e(stamp(path)), kind=kind, body=body,
                       where=e(shown(path.parent, home)), when=e(when))


def problem_page(message: str) -> str:
    e = html.escape(message)
    return PAGE.format(name="Document", path="", stamp="", kind="text", where="", when="",
                       body=f'<p class="note">{e}</p>')
