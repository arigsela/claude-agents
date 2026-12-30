#!/usr/bin/env python3
"""Draw a proposal's twelve pages as one HTML file and a PDF, from its page briefs.

    python3 -I render_pages.py <proposal.md>            build pages/index.html and the PDF
    python3 -I render_pages.py <proposal.md> --stamp    accept the diagram drawings as they are now
    python3 -I render_pages.py <proposal.md> --no-pdf   build the HTML alone, with no browser

Every word on a page is copied from the proposal's front matter and page briefs.
Two kinds of drawing are made by hand and read from the proposal's folder:

    diagrams/page-NN.svg   the diagram of page NN, with plain-text labels
    graphics/cover.svg     the cover illustration, with no words (optional)

A diagram is used only when its words match the brief and it carries a stamp
(diagrams/page-NN.hash) made from the brief's diagram block as it is now.

A draft says so on its cover and in every footer, until its status is approved.

Exit 0: built. Exit 1: the proposal, a drawing or a page has a problem. Exit 2: usage.
When the only problem is a page that does not fit, or no browser, pages/index.html is
still written so that it can be looked at, and no PDF is.
"""
from __future__ import annotations

import collections
import hashlib
import html
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_proposal as cp  # noqa: E402

BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
)


class RenderError(Exception):
    """One or more drawings cannot be used. `problems` holds one line for each."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def _norm(value) -> str:
    return " ".join(str(value).split())


# --- drawings

def diagram_hash(diagram: dict) -> str:
    return hashlib.sha256(cp.canonical(diagram).encode("utf-8")).hexdigest()


def _svg_texts(svg: str) -> list[str]:
    found = re.findall(r"<text\b[^>]*>(.*?)</text>", svg, re.S)
    texts = [_norm(html.unescape(re.sub(r"<[^>]+>", "", t))) for t in found]
    return [t for t in texts if t]


def _find_whole(haystack: str, needle: str) -> int:
    """Where `needle` stands in `haystack` as whole words, or -1."""
    start = 0
    while True:
        at = haystack.find(needle, start)
        if at < 0:
            return -1
        before = haystack[at - 1] if at else " "
        after = haystack[at + len(needle)] if at + len(needle) < len(haystack) else " "
        if before in " \x00" and after in " \x00":
            return at
        start = at + 1


def diagram_problems(svg: str, diagram: dict) -> list[str]:
    """Compare the words in a drawing with the brief's diagram block."""
    problems = []
    if "<foreignObject" in svg:
        problems.append("labels must be plain text (html=0 on every cell, no whiteSpace=wrap), so their words can be checked")
    joined = " ".join(_svg_texts(svg))
    labels = [_norm(n["label"]) for n in diagram.get("nodes") or []]
    labels += [_norm(b["label"]) for b in diagram.get("boundaries") or []]
    labels += [_norm(e["label"]) for e in diagram.get("edges") or [] if "label" in e]
    for label in sorted(labels, key=len, reverse=True):
        at = _find_whole(joined, label)
        if at < 0:
            problems.append("label missing from the drawing: %r" % label)
        else:
            joined = joined[:at] + "\x00" + joined[at + len(label):]
    steps = collections.Counter(str(e["step"]) for e in diagram.get("edges") or [] if "step" in e)
    extra = []
    for token in joined.replace("\x00", " ").split():
        if steps[token] > 0:
            steps[token] -= 1
        else:
            extra.append(token)
    if extra:
        problems.append("text in the drawing that is not in the brief: %r" % " ".join(extra))
    for step, left in sorted(steps.items()):
        if left > 0:
            problems.append("step %s is missing from the drawing (%d more circle%s expected)"
                            % (step, left, "" if left == 1 else "s"))
    return problems


def _diagram_pages(proposal: cp.Proposal) -> list[tuple[int, dict]]:
    return [(s.number, s.brief["diagram"]) for s in proposal.sections if s.brief and s.brief.get("diagram")]


def _drawing_problems(number: int, diagram: dict, folder: pathlib.Path, need_stamp: bool) -> list[str]:
    svg = folder / "diagrams" / ("page-%02d.svg" % number)
    if not svg.exists():
        return ["page %d: its brief has a diagram but %s does not exist" % (number, svg)]
    problems = ["page %d: %s (%s)" % (number, p, svg.name) for p in diagram_problems(svg.read_text(encoding="utf-8"), diagram)]
    if need_stamp and not problems:
        stamp_file = svg.with_suffix(".hash")
        held = _read_stamp(stamp_file)
        if "brief" not in held or "drawing" not in held:
            problems.append("page %d: %s is not accepted yet: compare it with the brief, then run --stamp" % (number, svg.name))
        elif held["brief"] != diagram_hash(diagram):
            problems.append("page %d: the brief's diagram block changed since %s was accepted: "
                            "redraw it, compare it with the brief, then run --stamp" % (number, svg.name))
        elif held["drawing"] != _file_hash(svg):
            problems.append("page %d: %s changed since it was accepted: "
                            "compare it with the brief again, then run --stamp" % (number, svg.name))
    return problems


def _file_hash(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_stamp(path: pathlib.Path) -> dict:
    """The stamp's two hashes: the brief's diagram block and the drawing, as they were when accepted."""
    if not path.exists():
        return {}
    pairs = (line.split() for line in path.read_text(encoding="utf-8").splitlines())
    return {pair[0]: pair[1] for pair in pairs if len(pair) == 2}


def stamp(proposal: cp.Proposal, folder: pathlib.Path) -> list[int]:
    """Accept every diagram drawing whose words match its brief. Returns the pages stamped."""
    pages = _diagram_pages(proposal)
    problems = [p for number, diagram in pages for p in _drawing_problems(number, diagram, folder, need_stamp=False)]
    if problems:
        raise RenderError(problems)
    for number, diagram in pages:
        svg = folder / "diagrams" / ("page-%02d.svg" % number)
        svg.with_suffix(".hash").write_text(
            "brief %s\ndrawing %s\n" % (diagram_hash(diagram), _file_hash(svg)), encoding="utf-8")
    return [number for number, _ in pages]


def inline_svg(text: str, css_class: str) -> str:
    """The file's <svg> element, sized by the page's CSS and not by its own width."""
    text = text[text.index("<svg"):]
    head, rest = text.split(">", 1)
    head = re.sub(r'\s(width|height|style)="[^"]*"', "", head)
    return '%s class="%s">%s' % (head, css_class, rest)


# --- blocks

def block_table(table: dict) -> str:
    out = ["<h2>%s</h2>" % esc(table["title"]), "<table><thead><tr>"]
    out += ["<th>%s</th>" % esc(c) for c in table["columns"]]
    out.append("</tr></thead><tbody>")
    for row in table["rows"]:
        out.append("<tr>%s</tr>" % "".join("<td>%s</td>" % esc(c) for c in row))
    out.append("</tbody></table>")
    return "".join(out)


def block_list(lst: dict) -> str:
    out = ["<h2>%s</h2>" % esc(lst["title"]), '<ul class="items">']
    for item in lst["items"]:
        numbered = re.match(r"^(\d+)\s+(.*)$", str(item), re.S)
        if numbered:
            out.append('<li><span class="num">%s</span><span>%s</span></li>' % (esc(numbered.group(1)), esc(numbered.group(2))))
        else:
            out.append('<li><span class="dot"></span><span>%s</span></li>' % esc(item))
    out.append("</ul>")
    return "".join(out)


def block_code(code: dict) -> str:
    lines = "\n".join(esc(line) for line in code["lines"])
    lang = '<span class="lang">%s</span>' % esc(code["lang"]) if code.get("lang") else ""
    title = esc(code["title"]) if code.get("title") else ""
    return '<h2 class="code-title"><span>%s</span>%s</h2><pre>%s</pre>' % (title, lang, lines)


def body_blocks(brief: dict, drawing: str) -> str:
    """The brief's blocks: the kinds the layout names first, in its order, then the rest."""
    made = {
        "diagram": ['<div class="diagram">%s</div>' % drawing] if drawing else [],
        "table": [block_table(t) for t in brief.get("tables") or []],
        "list": [block_list(x) for x in brief.get("lists") or []],
        "code": [block_code(c) for c in brief.get("code") or []],
    }
    order = str(brief["layout"]).split("+")
    order += [kind for kind in ("diagram", "table", "list", "code") if kind not in order]
    return "".join("".join(made[kind]) for kind in order)


def is_draft(front: dict) -> bool:
    return front.get("status") != "approved"


def footer_name(front: dict) -> str:
    """The title, and the word draft until the proposal is approved, so a draft cannot pass for the approved one."""
    return esc(front["title"]) + (" \u00b7 draft" if is_draft(front) else "")


def header(tag: str, front: dict) -> str:
    return ('<header><span class="tag">%s</span><div class="project"><b>%s</b><br>%s</div></header>'
            % (esc(tag), esc(front["title"]), esc(front["date"])))


def section_page(number: int, brief: dict, front: dict, drawing: str) -> str:
    return (
        '<section class="page" id="p%02d">%s<h1>%s</h1><div class="title-rule"></div>'
        '<div class="body">%s</div>'
        '<div class="takeaway"><span class="label">TAKEAWAY</span>%s</div>'
        "<footer>%s \u00b7 %d</footer></section>"
        % (number, header("P%02d \u2022 %d/10" % (number, number), front), esc(brief["title"]),
           body_blocks(brief, drawing), esc(brief["takeaway"]), footer_name(front), number)
    )


def contents_page(briefs: list[dict], front: dict) -> str:
    rows = "".join(
        '<a class="row" href="#p%02d"><span class="no">%02d</span><span>%s</span></a>' % (n, n, esc(b["title"]))
        for n, b in enumerate(briefs, start=1)
    )
    return ('<section class="page contents" id="contents">%s<div class="body"><div class="toc">%s</div></div>'
            "<footer>%s</footer></section>" % (header("CONTENTS", front), rows, footer_name(front)))


def cover_page(front: dict, art: str) -> str:
    kicker = "PROPOSAL \u00b7 DRAFT" if is_draft(front) else "PROPOSAL"
    return ('<section class="page cover" id="cover"><div class="kicker">%s</div><div class="kicker-rule"></div>'
            '<div class="cover-title">%s</div><p class="problem">%s</p><div class="art">%s</div>'
            '<div class="date">%s</div></section>'
            % (kicker, esc(front["title"]), esc(front["problem"]), art, esc(front["date"])))


CSS = r"""
:root{--page:#FFFFFF;--ink:#1A2233;--muted:#5B6577;--rule:#C9CFD8;--tint:#F2F4F7;--accent:#1D5FD1;--accent-tint:#EAF1FC}
*{box-sizing:border-box;margin:0;padding:0}
html{background:#E6E9EE}
body{font-family:"Helvetica Neue",Helvetica,Arial,sans-serif;color:var(--ink);-webkit-font-smoothing:antialiased}
.deck{width:1456px;margin:0 auto;padding:24px 0;transform-origin:top center}
.page{--k:1;position:relative;width:1456px;height:1944px;background:var(--page);margin:0 auto 24px;padding:72px 96px 64px;
  display:flex;flex-direction:column;font-size:calc(28px*var(--k));line-height:1.35;overflow:hidden;
  box-shadow:0 2px 18px rgba(26,34,51,.16)}
header{display:flex;justify-content:space-between;align-items:flex-start;padding-bottom:22px;border-bottom:2px solid var(--rule);flex:none}
.tag{font-size:22px;font-weight:600;color:var(--muted);letter-spacing:.04em;border:2px solid var(--rule);border-radius:999px;padding:8px 22px}
.project{text-align:right;font-size:22px;color:var(--muted);line-height:1.4}
.project b{font-weight:600;color:var(--ink)}
h1{font-size:64px;font-weight:700;text-align:center;margin-top:44px;letter-spacing:-.01em;flex:none}
.title-rule{width:120px;height:6px;background:var(--accent);margin:18px auto 0;flex:none}
.body{flex:1 1 auto;min-height:0;overflow:hidden;margin-top:20px}
h2{font-size:calc(36px*var(--k));font-weight:600;margin:calc(34px*var(--k)) 0 calc(14px*var(--k))}
.diagram{margin-top:calc(26px*var(--k))}
.diagram-svg{display:block;width:100%;height:auto;max-height:calc(820px*var(--k))}
.diagram-svg text{font-family:"Helvetica Neue",Helvetica,Arial,sans-serif}
table{width:100%;border-collapse:collapse}
th,td{border:2px solid var(--rule);padding:calc(11px*var(--k)) calc(18px*var(--k));text-align:left;vertical-align:top}
th{background:var(--tint);font-weight:600}
ul.items{list-style:none}
ul.items li{display:flex;align-items:flex-start;gap:18px;margin-bottom:calc(12px*var(--k))}
.num{flex:none;min-width:calc(36px*var(--k));height:calc(36px*var(--k));padding:0 6px;border-radius:999px;background:var(--accent);color:#fff;
  font-size:calc(20px*var(--k));font-weight:700;display:flex;align-items:center;justify-content:center;margin-top:1px}
.dot{flex:none;width:10px;height:10px;border-radius:50%;background:var(--ink);margin:calc(14px*var(--k)) 13px 0 13px}
.code-title{display:flex;justify-content:space-between;align-items:baseline;gap:24px}
.lang{font-size:22px;font-weight:400;color:var(--muted)}
pre{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:calc(23px*var(--k));line-height:1.4;background:var(--tint);
  border:2px solid var(--rule);padding:calc(20px*var(--k)) calc(26px*var(--k));white-space:pre;overflow:hidden}
.takeaway{flex:none;margin:28px 0 40px;border:2px solid var(--rule);border-left:10px solid var(--accent);background:var(--tint);
  padding:24px 32px;font-size:28px}
.takeaway .label{display:block;font-size:20px;font-weight:700;letter-spacing:.12em;color:var(--muted);margin-bottom:6px}
footer{flex:none;border-top:2px solid var(--rule);padding-top:18px;text-align:right;font-size:22px;color:var(--muted)}
.contents .body{margin-top:120px}
.toc .row{display:flex;gap:40px;align-items:baseline;padding:26px 8px;border-bottom:2px solid var(--rule);font-size:36px;color:var(--ink);text-decoration:none}
.toc .row:first-child{border-top:2px solid var(--rule)}
.toc .no{color:var(--muted);font-weight:600;font-variant-numeric:tabular-nums;width:60px}
.cover{padding:120px 96px 96px}
.kicker{font-size:24px;font-weight:600;letter-spacing:.42em;color:var(--muted)}
.kicker-rule{width:120px;height:6px;background:var(--accent);margin-top:26px}
.cover-title{font-size:128px;font-weight:700;letter-spacing:-.025em;line-height:1.05;margin-top:120px}
.problem{font-size:40px;line-height:1.35;margin-top:44px;max-width:1180px}
.art{flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;padding:40px 0}
.cover-art{width:900px;max-width:100%;max-height:100%;height:auto}
.date{font-size:26px;color:var(--muted)}
.one .page{display:none;margin:0;box-shadow:none}
.one .page.show{display:flex}
.one .deck{padding:0}
@page{size:1456px 1944px;margin:0}
@media print{
  html{background:#fff}
  .deck{padding:0;transform:none!important;height:auto!important;margin:0!important}
  .page{margin:0;box-shadow:none;break-after:page;break-inside:avoid}
}
"""


JS = r"""
(function () {
  var pages = Array.prototype.slice.call(document.querySelectorAll('.page'));
  // Fit: when a page's blocks need more room than the page has, draw its body smaller, in steps.
  pages.forEach(function (page) {
    var body = page.querySelector('.body');
    if (!body) return;
    var k = 1;
    while (body.scrollHeight > body.clientHeight + 1 && k > 0.6) {
      k = Math.round((k - 0.02) * 100) / 100;
      page.style.setProperty('--k', k);
    }
    page.setAttribute('data-scale', k);
    if (body.scrollHeight > body.clientHeight + 1) page.setAttribute('data-overflow', 'yes');
  });
  var only = new URLSearchParams(location.search).get('only');
  if (only !== null) {            // ?only=3 shows one page at full size, for a screenshot
    document.documentElement.classList.add('one');
    if (pages[+only]) pages[+only].classList.add('show');
    return;
  }
  var deck = document.querySelector('.deck');
  function scale() {              // on screen, shrink the deck so a whole page fits the window
    var s = Math.min(1, (window.innerWidth - 32) / 1456, (window.innerHeight - 16) / 1992);
    deck.style.transform = 'scale(' + s + ')';
    deck.style.height = (deck.scrollHeight * s) + 'px';
    deck.style.marginBottom = '0';
  }
  deck.style.height = 'auto'; scale(); window.addEventListener('resize', function () { deck.style.height = 'auto'; scale(); });
  function go(step) {
    var mid = window.scrollY + window.innerHeight / 2, at = 0;
    pages.forEach(function (p, i) { var r = p.getBoundingClientRect(); if (r.top + window.scrollY <= mid) at = i; });
    var next = pages[Math.max(0, Math.min(pages.length - 1, at + step))];
    window.scrollTo({ top: next.getBoundingClientRect().top + window.scrollY - 8, behavior: 'smooth' });
  }
  window.addEventListener('keydown', function (e) {
    if (['ArrowRight', 'ArrowDown', 'PageDown', ' '].indexOf(e.key) >= 0) { e.preventDefault(); go(1); }
    if (['ArrowLeft', 'ArrowUp', 'PageUp'].indexOf(e.key) >= 0) { e.preventDefault(); go(-1); }
  });
})();
"""


def build_document(proposal: cp.Proposal, folder: pathlib.Path) -> str:
    """The whole HTML document. Raises RenderError when a drawing cannot be used."""
    front = proposal.front
    problems, drawings = [], {}
    for number, diagram in _diagram_pages(proposal):
        found = _drawing_problems(number, diagram, folder, need_stamp=True)
        problems += found
        if not found:
            svg = (folder / "diagrams" / ("page-%02d.svg" % number)).read_text(encoding="utf-8")
            drawings[number] = inline_svg(svg, "diagram-svg")
    art = ""
    cover = folder / "graphics" / "cover.svg"
    if cover.exists():
        text = cover.read_text(encoding="utf-8")
        if re.search(r"<(text|foreignObject)\b", text):
            problems.append("graphics/cover.svg holds words: the cover illustration has no words, numbers or logos")
        else:
            art = inline_svg(text, "cover-art")
    if problems:
        raise RenderError(problems)
    briefs = [section.brief for section in proposal.sections]
    pages = [cover_page(front, art), contents_page(briefs, front)]
    pages += [section_page(n, brief, front, drawings.get(n, "")) for n, brief in enumerate(briefs, start=1)]
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>%s</title><style>%s</style></head><body><main class=\"deck\">%s</main><script>%s</script></body></html>\n"
        % (esc(front["title"]), CSS, "\n".join(pages), JS)
    )


# --- the browser: fit check and PDF

def find_browser() -> str | None:
    named = os.environ.get("PROPOSAL_BROWSER")
    for candidate in ([named] if named else []) + list(BROWSERS):
        if os.path.sep in candidate:
            if os.path.exists(candidate):
                return candidate
        elif shutil.which(candidate):
            return shutil.which(candidate)
    return None


def page_name(page_id: str) -> str:
    """A page as a reader would name it, from its id in the document."""
    if page_id in ("cover", "contents"):
        return "the cover" if page_id == "cover" else "the contents page"
    return "the page of section %d" % int(page_id.lstrip("p"))


def pages_that_overflow(dom: str) -> list[str]:
    """Ids of the pages the browser could not fit, read from the DOM it printed."""
    out = []
    for tag in re.findall(r"<section\b[^>]*>", dom):
        if 'data-overflow="yes"' in tag:
            found = re.search(r'\bid="([^"]+)"', tag)
            out.append(found.group(1) if found else "?")
    return out


def _run_browser(browser: str, *args: str) -> str:
    done = subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", *args],
                          capture_output=True, text=True, timeout=180)
    return done.stdout


def main(argv: list[str]) -> int:
    flags = {a for a in argv if a.startswith("--")}
    paths = [a for a in argv if not a.startswith("--")]
    if len(paths) != 1 or flags - {"--stamp", "--no-pdf"}:
        print(__doc__)
        return 2
    source = pathlib.Path(paths[0]).resolve()
    folder = source.parent
    proposal = cp.parse_proposal(source.read_text(encoding="utf-8"))
    failures = cp.check(proposal)
    if failures:
        for failure in failures:
            print(cp.format_failure(failure))
        print("The proposal does not pass the check. Nothing was drawn.")
        return 1
    try:
        if "--stamp" in flags:
            for number in stamp(proposal, folder):
                print("accepted diagrams/page-%02d.svg" % number)
            return 0
        document = build_document(proposal, folder)
    except RenderError as error:
        for problem in error.problems:
            print(problem)
        print("Nothing was written.")
        return 1
    out = folder / "pages" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(document, encoding="utf-8")
    print(out)
    if "--no-pdf" in flags:
        print("No PDF was written and the fit of the pages was not checked (--no-pdf).")
        return 0
    browser = find_browser()
    if browser is None:
        print("No Chrome or Chromium was found, so there is no PDF and the fit of the pages was not checked. "
              "Set PROPOSAL_BROWSER to a browser's path, or pass --no-pdf to accept the HTML alone.")
        return 1
    dom = _run_browser(browser, "--dump-dom", out.as_uri())
    if 'class="page' not in dom:
        print("The browser at %s printed no page. Nothing was checked and no PDF was written." % browser)
        return 1
    overflow = pages_that_overflow(dom)
    if overflow:
        print("These pages hold more than fits, even at the smallest size: %s. Shorten their briefs. "
              "%s shows them as they are; no PDF was written." % (", ".join(page_name(i) for i in overflow), out))
        return 1
    for tag in re.findall(r"<section\b[^>]*>", dom):
        scale = re.search(r'data-scale="([^"]+)"', tag)
        if scale and scale.group(1) != "1":
            name = page_name(re.search(r'\bid="([^"]+)"', tag).group(1))
            print("%s%s is drawn at %s of full size to fit" % (name[0].upper(), name[1:], scale.group(1)))
    pdf = folder / ("%s-proposal.pdf" % proposal.front["slug"])
    _run_browser(browser, "--no-pdf-header-footer", "--print-to-pdf=%s" % pdf, out.as_uri())
    if not pdf.exists():
        print("The browser wrote no PDF at %s." % pdf)
        return 1
    print(pdf)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
