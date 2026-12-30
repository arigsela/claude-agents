#!/usr/bin/env python3
"""Validate a project proposal: ten sections, each ending with a page brief.

Usage: python3 -I check_proposal.py <proposal.md> [--json]

Exit 0 when the proposal is clean, 1 on any failure (one line per failure,
naming the section and the field), 2 when the file cannot be read or PyYAML
is missing.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import string
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

try:
    import yaml
except ImportError:  # reported by main(); the module still imports
    yaml = None

LAYOUTS = ("diagram", "table", "diagram+table", "diagram+list", "table+list", "list")
SECTION_NAMES = {
    1: "Problem & requirements",
    2: "Architecture & data flow",
    3: "Services & decisions",
    4: "Networking & security",
    5: "Deployment / build order",
    6: "Infrastructure code & CI/CD",
    7: "Testing & observability",
    8: "Scale, HA & DR",
    9: "Cost & troubleshooting",
    10: "Risks, open questions & rollback",
}
FRONT_KEYS = ("title", "slug", "date", "status", "author", "problem", "stack", "sources", "version", "changes")
STATUSES = ("draft", "approved")
NOT_APPLICABLE = "Not applicable:"

HEADING = re.compile(r"^## (\d{2}) · (.+)$")
FENCE = re.compile(r"^(`{3,}|~{3,})\s*(.*)$")
TAKEAWAY_LINE = re.compile(r"^\*\*Takeaway:\*\*[ \t]*(.+)$", re.M)


@dataclass
class Section:
    number: int
    name: str
    prose: str  # everything in the section except its page-brief blocks
    brief: dict | None
    brief_error: str | None
    brief_count: int
    brief_is_last: bool
    not_applicable: bool


@dataclass
class Proposal:
    front: dict
    sections: list[Section]
    front_error: str | None


class Failure(NamedTuple):
    section: int | None  # None for the front matter
    field: str
    message: str


def _norm(value) -> str:
    """Text with runs of whitespace collapsed to one space, ends stripped."""
    return " ".join(str(value).split())


def _one_line(error: Exception) -> str:
    return _norm(str(error))


WHOLE_NUMBER = re.compile(r"^[-+]?(0|[1-9][0-9]*)$")
_plain_loader = None


def _loader():
    """A YAML loader that keeps values as written. Only whole numbers become
    numbers; Yes, 1.10, 12:30 and 2026-12-01 stay text, so a table cell is
    never turned into a true/false value, a rounded number or a date."""
    global _plain_loader
    if _plain_loader is None:

        class PlainLoader(yaml.SafeLoader):
            pass

        retyped = {"tag:yaml.org,2002:" + name for name in ("bool", "float", "int", "timestamp")}
        PlainLoader.yaml_implicit_resolvers = {
            first: [(tag, pattern) for tag, pattern in resolvers if tag not in retyped]
            for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
        }
        PlainLoader.add_implicit_resolver("tag:yaml.org,2002:int", WHOLE_NUMBER, list("-+0123456789"))
        _plain_loader = PlainLoader
    return _plain_loader


def _refers_to_itself(value, trail: frozenset = frozenset()) -> bool:
    if not isinstance(value, (dict, list)):
        return False
    if id(value) in trail:
        return True
    children = value.values() if isinstance(value, dict) else value
    return any(_refers_to_itself(child, trail | {id(value)}) for child in children)


def _load_yaml(source: str):
    """Return (data, error). Never raises on bad input."""
    try:
        data = yaml.load(source, Loader=_loader())  # a SafeLoader subclass
    except (yaml.YAMLError, ValueError, RecursionError) as error:
        return None, _one_line(error) or type(error).__name__
    if _refers_to_itself(data):
        return None, "a value refers to itself through an alias (`&name` and `*name`)"
    return data, None


def _load_brief(source: str) -> tuple[dict | None, str | None]:
    data, error = _load_yaml(source)
    if error:
        return None, error
    if not isinstance(data, dict):
        return None, "the brief must be a list of `key: value` lines"
    return data, None


def _parse_front(lines: list[str]) -> tuple[dict, str | None, int]:
    """Return (front matter, error, index of the first body line)."""
    if not lines or lines[0] != "---":
        return {}, "missing: the file must start with front matter between two `---` lines", 0
    try:
        end = lines.index("---", 1)
    except ValueError:
        return {}, "the front matter has no closing `---` line", len(lines)
    data, error = _load_yaml("\n".join(lines[1:end]))
    if error:
        return {}, f"YAML: {error}", end + 1
    if not isinstance(data, dict):
        return {}, "the front matter must be a list of `key: value` lines", end + 1
    return data, None, end + 1


def parse_proposal(text: str) -> Proposal:
    # splitlines() takes \n, \r\n and \r alike; trailing spaces never matter.
    lines = [line.rstrip() for line in text.lstrip("\ufeff").splitlines()]
    front, front_error, start = _parse_front(lines)

    sections: list[Section] = []
    current = None  # the section being read, as a dict of parts
    fence = None  # (marker character, marker length, is a page brief)

    def close(part):
        brief, error, briefs = None, None, part["briefs"]
        if briefs:
            brief, error = _load_brief("\n".join(briefs[-1]))
        if part["unclosed"]:
            brief, error = None, "the page-brief block has no closing ``` line"
        prose = "\n".join(part["prose"]).strip("\n")
        sections.append(
            Section(
                number=part["number"],
                name=part["name"],
                prose=prose,
                brief=brief,
                brief_error=error,
                brief_count=len(briefs),
                brief_is_last=bool(briefs) and not part["text_after_brief"],
                not_applicable=prose.lstrip().startswith(NOT_APPLICABLE),
            )
        )

    for line in lines[start:]:
        if fence is not None:
            char, length, is_brief = fence
            closes = len(line) >= length and set(line) == {char}
            if closes:
                fence = None
            if current is None:
                continue
            if is_brief:
                if closes:
                    current["unclosed"] = False
                else:
                    current["briefs"][-1].append(line)
            else:
                current["prose"].append(line)
            continue

        heading = HEADING.match(line)
        if heading:
            if current is not None:
                close(current)
            current = {
                "number": int(heading.group(1)),
                "name": heading.group(2).strip(),
                "prose": [],
                "briefs": [],
                "text_after_brief": False,
                "unclosed": False,
            }
            continue

        opening = FENCE.match(line)
        if opening:
            marker, info = opening.group(1), opening.group(2).strip()
            is_brief = info == "page-brief"
            fence = (marker[0], len(marker), is_brief)
            if current is None:
                continue
            if is_brief:
                current["briefs"].append([])
                current["text_after_brief"] = False
                current["unclosed"] = True
            else:
                current["prose"].append(line)
                current["text_after_brief"] = True
            continue

        if current is not None:
            current["prose"].append(line)
            if line.strip():
                current["text_after_brief"] = True

    if current is not None:
        close(current)
    return Proposal(front=front, sections=sections, front_error=front_error)


def _check_front(p: Proposal) -> list[Failure]:
    if p.front_error:
        return [Failure(None, "block", p.front_error)]
    out = []
    front = p.front
    for key in FRONT_KEYS:
        if key not in front:
            out.append(Failure(None, key, "missing"))
    for key in ("title", "slug", "date", "problem"):
        if key in front and not _norm(front[key] if front[key] is not None else ""):
            out.append(Failure(None, key, "empty"))
    if _norm(front.get("date") or ""):
        try:
            datetime.date.fromisoformat(_norm(front["date"]))
        except ValueError:
            out.append(Failure(None, "date", f"must be a real date written as YYYY-MM-DD, found {_norm(front['date'])!r}"))
    if "\n" in str(front.get("problem") or "").strip():
        out.append(Failure(None, "problem", "must be one line"))
    if "status" in front and front["status"] not in STATUSES:
        out.append(Failure(None, "status", f"must be draft or approved, found {front['status']!r}"))
    for key in ("stack", "sources", "changes"):
        if key in front and not isinstance(front[key], list):
            out.append(Failure(None, key, "must be a list"))
    if "version" in front:
        version = front["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            out.append(Failure(None, "version", f"must be a whole number, 1 or more, found {version!r}"))
        elif isinstance(front.get("changes"), list) and len(front["changes"]) != version - 1:
            out.append(
                Failure(
                    None,
                    "changes",
                    f"version {version} needs {version - 1} line(s), one per version after the first; "
                    f"found {len(front['changes'])}",
                )
            )
    return out


def _check_headings(p: Proposal) -> list[Failure]:
    out = []
    seen: list[int] = []
    for section in p.sections:
        n = section.number
        if n not in SECTION_NAMES:
            out.append(Failure(n, "heading", "unexpected section: a proposal has exactly ten, `## 01` to `## 10`"))
        elif n in seen:
            out.append(Failure(n, "heading", "appears more than once"))
        else:
            if seen and n < max(seen):
                out.append(Failure(n, "heading", f"out of order: it comes after section {max(seen):02d}"))
            if _norm(section.name).lower() != SECTION_NAMES[n].lower():
                out.append(
                    Failure(n, "heading", f"must be `## {n:02d} · {SECTION_NAMES[n]}`, found the name {section.name!r}")
                )
            seen.append(n)
    for n, name in SECTION_NAMES.items():
        if n not in seen:
            out.append(Failure(n, "heading", f"missing section: expected a heading of the form `## {n:02d} · {name}`"))
    return out


def _check_section(section: Section) -> list[Failure]:
    n = section.number
    if section.brief_count == 0:
        return [Failure(n, "page-brief", "missing: the section must end with one fenced `page-brief` block")]
    out = []
    if section.brief_count > 1:
        out.append(Failure(n, "page-brief", f"found {section.brief_count} page-brief blocks, expected exactly one"))
    if not section.brief_is_last:
        out.append(Failure(n, "page-brief", "must be the last block in the section: move the text after it above it"))
    if section.brief_error:
        out.append(Failure(n, "page-brief", f"YAML: {section.brief_error}"))
        return out
    brief = section.brief

    page = brief.get("page")
    if isinstance(page, bool) or page != n:
        out.append(Failure(n, "page", f"must be {n}, the section number, found {page!r}"))

    title = brief.get("title")
    if not isinstance(title, str) or not title.strip():
        out.append(Failure(n, "title", "missing"))
    elif _norm(title).lower() != _norm(section.name).lower():
        out.append(Failure(n, "title", f"must match the heading {section.name!r}, found {title!r}"))

    layout = brief.get("layout")
    if layout not in LAYOUTS:
        out.append(Failure(n, "layout", f"must be one of {' | '.join(LAYOUTS)}, found {layout!r}"))

    takeaway = brief.get("takeaway")
    if not isinstance(takeaway, str) or not takeaway.strip():
        out.append(Failure(n, "takeaway", "missing"))
    else:
        lines = [_norm(line).lower() for line in TAKEAWAY_LINE.findall(section.prose)]
        if not lines:
            out.append(Failure(n, "takeaway", "the section text has no `**Takeaway:** ...` line"))
        elif _norm(takeaway).lower() not in lines:
            out.append(Failure(n, "takeaway", "differs from the `**Takeaway:**` line in the section text"))
    return out


MAX_NODES = 12
MAX_EDGES = 12
MAX_BOUNDARY_LEVELS = 3
MAX_TABLES = 2
MAX_ROWS = 7
MAX_CODE_LINES = 12
MAX_TAKEAWAY_WORDS = 20
MIN_WORDS = 40
MIN_WORDS_NOT_APPLICABLE = 10
MAX_WORDS = 260


def _is_text(value) -> bool:
    """A non-empty string or a number: something a page can show."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    return bool(str(value).strip())


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _diagram(brief: dict) -> dict:
    diagram = brief.get("diagram")
    return diagram if isinstance(diagram, dict) else {}


def _labels(brief: dict):
    """Yield (field path, text) for every label the page shows, other than
    the title, the takeaway and the code lines."""
    diagram = _diagram(brief)
    for kind in ("boundaries", "nodes", "edges"):
        for i, entry in enumerate(_as_list(diagram.get(kind))):
            if isinstance(entry, dict) and _is_text(entry.get("label")):
                yield f"diagram.{kind}[{i}].label", str(entry["label"])
    for i, table in enumerate(_as_list(brief.get("tables"))):
        if not isinstance(table, dict):
            continue
        if _is_text(table.get("title")):
            yield f"tables[{i}].title", str(table["title"])
        for j, column in enumerate(_as_list(table.get("columns"))):
            if _is_text(column):
                yield f"tables[{i}].columns[{j}]", str(column)
        for j, row in enumerate(_as_list(table.get("rows"))):
            for k, cell in enumerate(_as_list(row)):
                if _is_text(cell):
                    yield f"tables[{i}].rows[{j}][{k}]", str(cell)
    for i, entry in enumerate(_as_list(brief.get("lists"))):
        if not isinstance(entry, dict):
            continue
        if _is_text(entry.get("title")):
            yield f"lists[{i}].title", str(entry["title"])
        for j, item in enumerate(_as_list(entry.get("items"))):
            if _is_text(item):
                yield f"lists[{i}].items[{j}]", str(item)
    for i, entry in enumerate(_as_list(brief.get("code"))):
        if isinstance(entry, dict) and _is_text(entry.get("title")):
            yield f"code[{i}].title", str(entry["title"])


def _code_lines(brief: dict):
    """Yield (field path, line) for every code line in the brief."""
    for i, entry in enumerate(_as_list(brief.get("code"))):
        if isinstance(entry, dict):
            for j, line in enumerate(_as_list(entry.get("lines"))):
                if line is not None:
                    yield f"code[{i}].lines[{j}]", str(line)


def visible_words(brief: dict) -> int:
    """Words the page shows: title, takeaway, every label, cell and item, the
    code titles and the code lines. Words are split on whitespace."""
    parts = [brief.get("title"), brief.get("takeaway")]
    parts += [text for _, text in _labels(brief)]
    parts += [line for _, line in _code_lines(brief)]
    return sum(len(str(part).split()) for part in parts if part is not None)


KEYS = {
    "brief": ("page", "title", "layout", "takeaway", "diagram", "tables", "lists", "code"),
    "diagram": ("boundaries", "nodes", "edges"),
    "nodes": ("id", "label"),
    "boundaries": ("id", "label", "contains"),
    "edges": ("from", "to", "step", "label"),
    "tables": ("title", "columns", "rows"),
    "lists": ("title", "items"),
    "code": ("title", "lang", "lines"),
}
CODE_LANG = re.compile(r"^[A-Za-z0-9+#._-]{1,20}$")
# A proposal says what the infrastructure code defines; it does not print the code.
IAC_LANGS = frozenset({"hcl", "tf", "tfvars", "terraform", "tofu", "opentofu", "cloudformation", "cfn", "bicep"})
IAC_MESSAGE = ("infrastructure code is not shown in a proposal: say what it defines in words, "
               "a table or a list, and name the file")


def _only_keys(holder: dict, kind: str, path: str, fail) -> None:
    """Fail on a key the format does not name: the page would show it, or
    silently drop it, and nothing else checks it."""
    for key in holder:
        if key not in KEYS[kind]:
            fail(f"{path}{key}", f"unknown key; this part of a brief holds only: {', '.join(KEYS[kind])}")


def _entries(holder: dict, key: str, path: str, fail) -> list[tuple[int, dict]]:
    """The dict entries of holder[key], reporting anything of another shape."""
    value = holder.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        fail(path, "must be a list")
        return []
    out = []
    for i, entry in enumerate(value):
        if isinstance(entry, dict):
            out.append((i, entry))
            _only_keys(entry, key, f"{path}[{i}].", fail)
        else:
            fail(f"{path}[{i}]", "must be a set of `key: value` pairs")
    return out


def _boundary_levels(contains: dict[str, list[str]]) -> int | None:
    """The longest chain of boundaries inside boundaries, or None for a cycle."""

    def depth(boundary: str, trail: frozenset) -> int:
        if boundary in trail:
            raise RecursionError
        inner = [depth(child, trail | {boundary}) for child in contains.get(boundary, [])]
        return 1 + max(inner, default=0)

    try:
        return max((depth(boundary, frozenset()) for boundary in contains), default=0)
    except RecursionError:
        return None


def check_brief(section: Section) -> list[Failure]:
    """The content and size rules for one parsed brief."""
    n, brief = section.number, section.brief
    out: list[Failure] = []

    def fail(field: str, message: str) -> None:
        out.append(Failure(n, field, message))

    _only_keys(brief, "brief", "", fail)

    # --- diagram
    diagram = brief.get("diagram")
    nodes = boundaries = edges = []
    if diagram is not None and not isinstance(diagram, dict):
        fail("diagram", "must hold `nodes`, and optionally `boundaries` and `edges`")
    elif diagram is not None:
        _only_keys(diagram, "diagram", "diagram.", fail)
        nodes = _entries(diagram, "nodes", "diagram.nodes", fail)
        boundaries = _entries(diagram, "boundaries", "diagram.boundaries", fail)
        edges = _entries(diagram, "edges", "diagram.edges", fail)

    kinds: dict[str, str] = {}  # id -> "nodes" or "boundaries"
    for kind, entries in (("nodes", nodes), ("boundaries", boundaries)):
        for i, entry in entries:
            path = f"diagram.{kind}[{i}]"
            if not _is_text(entry.get("id")):
                fail(f"{path}.id", "missing")
            elif str(entry["id"]) in kinds:
                fail(f"{path}.id", f"the id {str(entry['id'])!r} is used twice")
            else:
                kinds[str(entry["id"])] = kind
            if not _is_text(entry.get("label")):
                fail(f"{path}.label", "missing")

    for i, entry in edges:
        for end in ("from", "to"):
            path = f"diagram.edges[{i}].{end}"
            if not _is_text(entry.get(end)):
                fail(path, "missing")
            elif str(entry[end]) not in kinds:
                fail(path, f"{str(entry[end])!r} is not the id of a node or boundary")
        step = entry.get("step")
        if "step" in entry and (isinstance(step, bool) or not isinstance(step, int) or step < 1):
            fail(f"diagram.edges[{i}].step", f"must be a whole number, 1 or more, found {step!r}")
        if "label" in entry and not _is_text(entry["label"]):
            fail(f"diagram.edges[{i}].label", "must be a short text")

    contains: dict[str, list[str]] = {}
    for i, entry in boundaries:
        inside = entry.get("contains", [])
        if not isinstance(inside, list):
            fail(f"diagram.boundaries[{i}].contains", "must be a list of ids")
            continue
        unknown = [str(item) for item in inside if not _is_text(item) or str(item) not in kinds]
        if unknown:
            fail(f"diagram.boundaries[{i}].contains", f"not the id of a node or boundary: {', '.join(unknown)}")
        if _is_text(entry.get("id")):
            contains[str(entry["id"])] = [
                str(item) for item in inside if _is_text(item) and kinds.get(str(item)) == "boundaries"
            ]
    levels = _boundary_levels(contains)
    if levels is None:
        fail("diagram.boundaries", "a boundary contains itself, directly or through another boundary")
    elif levels > MAX_BOUNDARY_LEVELS:
        fail("diagram.boundaries", f"{levels} levels of boundaries inside each other, at most {MAX_BOUNDARY_LEVELS}")

    if len(nodes) > MAX_NODES:
        fail("diagram.nodes", f"{len(nodes)} nodes, at most {MAX_NODES}")
    if len(edges) > MAX_EDGES:
        fail("diagram.edges", f"{len(edges)} edges, at most {MAX_EDGES}")

    # --- tables
    tables = _entries(brief, "tables", "tables", fail)
    if len(tables) > MAX_TABLES:
        fail("tables", f"{len(tables)} tables, at most {MAX_TABLES}")
    for i, table in tables:
        path = f"tables[{i}]"
        if not _is_text(table.get("title")):
            fail(f"{path}.title", "missing")
        columns = table.get("columns")
        if not isinstance(columns, list) or not columns or not all(_is_text(c) for c in columns):
            fail(f"{path}.columns", "must be a list of column names")
            columns = None
        rows = table.get("rows")
        if not isinstance(rows, list):
            fail(f"{path}.rows", "must be a list of rows")
            continue
        if len(rows) > MAX_ROWS:
            fail(f"{path}.rows", f"{len(rows)} rows, at most {MAX_ROWS}")
        for j, row in enumerate(rows):
            if not isinstance(row, list) or not all(_is_text(cell) or cell == "" for cell in row):
                fail(f"{path}.rows[{j}]", "must be a list of cells")
            elif columns is not None and len(row) != len(columns):
                fail(f"{path}.rows[{j}]", f"{len(row)} cells for {len(columns)} columns")

    # --- lists
    lists = _entries(brief, "lists", "lists", fail)
    for i, entry in lists:
        path = f"lists[{i}]"
        if not _is_text(entry.get("title")):
            fail(f"{path}.title", "missing")
        items = entry.get("items")
        if not isinstance(items, list) or not items or not all(_is_text(item) for item in items):
            fail(f"{path}.items", "must be a list of one or more items")

    # --- code
    code_lines = 0
    for i, entry in _entries(brief, "code", "code", fail):
        if "title" in entry and not _is_text(entry["title"]):
            fail(f"code[{i}].title", "must be a short text")
        if "lang" in entry and not (isinstance(entry["lang"], str) and CODE_LANG.match(entry["lang"])):
            fail(f"code[{i}].lang", f"must be one short word such as sh, json or yaml, found {entry['lang']!r}")
        elif isinstance(entry.get("lang"), str) and entry["lang"].lower() in IAC_LANGS:
            fail(f"code[{i}].lang", IAC_MESSAGE)
        lines = entry.get("lines")
        if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
            fail(f"code[{i}].lines", "must be a list of lines, each in quotes")
        else:
            code_lines += len(lines)
    if code_lines > MAX_CODE_LINES:
        fail("code", f"{code_lines} code lines on the page, at most {MAX_CODE_LINES}")

    # --- what the layout promises
    layout = brief.get("layout")
    if layout in LAYOUTS:
        have = {"diagram": bool(nodes), "table": bool(tables), "list": bool(lists)}
        need = {"diagram": "a diagram with at least one node", "table": "at least one table", "list": "at least one list"}
        for part in layout.split("+"):
            if not have[part]:
                fail("layout", f"layout `{layout}` needs {need[part]}")

    # --- size
    takeaway = brief.get("takeaway")
    if isinstance(takeaway, str) and len(takeaway.split()) > MAX_TAKEAWAY_WORDS:
        fail("takeaway", f"{len(takeaway.split())} words, at most {MAX_TAKEAWAY_WORDS}")
    low = MIN_WORDS_NOT_APPLICABLE if section.not_applicable else MIN_WORDS
    total = visible_words(brief)
    if not low <= total <= MAX_WORDS:
        fail("words", f"{total} visible words on the page, expected {low} to {MAX_WORDS}")
    return out


EDGE_PUNCTUATION = string.punctuation + "“”‘’…–—"


def _contains(text: str, piece: str) -> bool:
    """Substring test that does not let a number match inside a longer one
    (5 is not in 15, 200 is not in 1,200, 0.10 is not in 0.105)."""
    if not piece:
        return True
    pattern = re.escape(piece)
    if piece[0].isdigit():
        pattern = r"(?<!\d)(?<!\d[.,])" + pattern
    if piece[-1].isdigit():
        pattern += r"(?!\d)(?![.,]\d)"
    return re.search(pattern, text) is not None


def _plain(text: str) -> str:
    """Lower-case text without inline code marks and emphasis stars, so that
    `EventsApi` and **EventsApi** in the text back the label EventsApi."""
    return _norm(str(text).replace("`", "").replace("*", "")).lower()


def grounded(label: str, text: str) -> bool:
    """Is this label backed by the text?

    Case, whitespace, inline code marks and emphasis stars are ignored. A label of 3 words or fewer must appear
    in the text as written. A longer label must share its key terms: every
    word holding a digit, and at least 60% (rounded up) of its other words of
    4 or more letters. A longer label with no such words must appear as
    written.
    """
    label = _plain(label)
    text = _plain(text)
    words = label.split()
    if len(words) <= 3:
        return _contains(text, label)
    tokens = [word.strip(EDGE_PUNCTUATION) for word in words]
    numbers = [token for token in tokens if any(char.isdigit() for char in token)]
    keys = [token for token in tokens if len(token) >= 4 and token not in numbers]
    if not numbers and not keys:
        return _contains(text, label)
    if not all(_contains(text, number) for number in numbers):
        return False
    needed = -(-len(keys) * 3 // 5)  # 60%, rounded up
    return sum(1 for key in keys if key in text) >= needed


def _flatten(value) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _flatten(item)]
    if isinstance(value, list):
        return [text for item in value for text in _flatten(item)]
    return [] if value is None else [str(value)]


def check_grounding(section: Section, front: dict) -> list[Failure]:
    """Every label and code line of the brief must come from the section's
    text or the front matter, so the page shows nothing the proposal lacks."""
    n, brief = section.number, section.brief
    text = "\n".join([section.prose] + _flatten(front))
    out = []
    for path, label in _labels(brief):
        if not grounded(label, text):
            out.append(Failure(n, path, f'not found in the section text or the front matter: "{_norm(label)}"'))
    prose = _norm(section.prose)
    for path, line in _code_lines(brief):
        line = _norm(line)
        if line and line != "..." and line not in prose:
            out.append(Failure(n, path, f'code line is not in the section text: "{line}"'))
    return out


def _check_text_code(section: Section) -> list[Failure]:
    """Fenced blocks of infrastructure code in the section's text."""
    out, open_fence = [], None
    for line in section.prose.splitlines():
        match = FENCE.match(line)
        if not match:
            continue
        marks, info = match.group(1), match.group(2).strip()
        if open_fence is None:
            open_fence = marks
            words = info.split()
            if words and words[0].lower() in IAC_LANGS:
                out.append(Failure(section.number, "text", f"a `{words[0]}` block: {IAC_MESSAGE}"))
        elif marks[0] == open_fence[0] and len(marks) >= len(open_fence) and not info:
            open_fence = None
    return out


def check(p: Proposal) -> list[Failure]:
    out = _check_front(p)
    out += _check_headings(p)
    for section in p.sections:
        if section.number in SECTION_NAMES:
            out += _check_section(section)
            out += _check_text_code(section)
            if section.brief is not None:
                out += check_brief(section)
                out += check_grounding(section, p.front)
    return out


def _canonical_value(obj):
    if isinstance(obj, str):
        return _norm(obj)
    if isinstance(obj, dict):
        return {str(key): _canonical_value(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_canonical_value(value) for value in obj]
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    return str(obj)  # a YAML date, for example


def canonical(obj) -> str:
    """One spelling for equal content: strings with whitespace collapsed and
    stripped, keys sorted, no optional spaces."""
    return json.dumps(_canonical_value(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def brief_hashes(p: Proposal) -> dict:
    """What each image is drawn from, as hashes. A page is redrawn only when
    its hash changes: the cover from the title, problem and date; the contents
    page from the ten titles; a section page from its brief."""
    briefs = {s.number: s.brief or {} for s in reversed(p.sections) if s.number in SECTION_NAMES}
    pages = [
        {"page": n, "title": _norm(briefs[n].get("title", "")), "hash": _sha256(briefs[n])}
        for n in sorted(briefs)
    ]
    return {
        "version": p.front.get("version"),
        "cover": _sha256({key: p.front.get(key) for key in ("title", "problem", "date")}),
        "contents": _sha256([page["title"] for page in pages]),
        "pages": pages,
    }


def format_failure(failure: Failure) -> str:
    where = "front matter" if failure.section is None else f"section {failure.section:02d}"
    return f"{where} · {failure.field}: {failure.message}"


def main(argv: list[str]) -> int:
    paths = [arg for arg in argv if arg != "--json"]
    if len(paths) != 1 or paths[0].startswith("-"):
        print("usage: check_proposal.py <proposal.md> [--json]", file=sys.stderr)
        return 2
    if yaml is None:
        print("PyYAML is required: python3 -m pip install pyyaml", file=sys.stderr)
        return 2
    try:
        text = Path(paths[0]).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        print(f"cannot read {paths[0]}: {error}", file=sys.stderr)
        return 2

    proposal = parse_proposal(text)
    failures = check(proposal)
    if failures:
        for failure in failures:
            print(format_failure(failure))
        print(f"{len(failures)} failure(s) in {paths[0]}", file=sys.stderr)
        return 1
    if "--json" in argv:
        print(json.dumps(brief_hashes(proposal), indent=2, ensure_ascii=False))
    else:
        print(f"OK: {paths[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))



