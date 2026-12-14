"""Documents: the path under a click, which files the board shows, and how each is rendered."""
import os

import pytest

from board import docs
from board.docs import DocError, allowed, candidates, render, render_markdown, render_table, resolve


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / "notes" / "validation-2026").mkdir(parents=True)
    (h / "notes" / "validation-2026" / "validation-report.md").write_text("# Report\n")
    (h / "notes" / "plan.md").write_text("# Plan\n")
    return h


def test_candidates_take_the_word_under_the_click_without_its_punctuation():
    lines = ["Report: (`/h/notes/plan.md`).  Next: read it", ""]
    assert candidates(lines, 0, 12) == ["/h/notes/plan.md"]
    assert candidates(lines, 0, 2) == ["Report"]          # a word that is no path: the file check drops it
    assert candidates(lines, 0, 7) == []                  # a space
    assert candidates(lines, 5, 0) == [] and candidates(lines, -1, 0) == []
    assert candidates(["see src/board/server.py:120:4 for it"], 0, 6) == ["src/board/server.py"]
    assert candidates(["out=/h/notes/plan.md"], 0, 3) == ["out=/h/notes/plan.md", "/h/notes/plan.md"]


def test_candidates_join_a_path_the_program_wrapped_over_lines():
    lines = ["Report: /h/notes/validation-2",
             "026/validation-report.md",
             "Proposed labels: none"]
    assert candidates(lines, 0, 20) == ["/h/notes/validation-2", "/h/notes/validation-2026/validation-report.md",
                                        "/h/notes/validation-2026/validation-report.mdProposed"]
    back = candidates(lines, 1, 3)  # a click on the second line reaches back for the start
    assert back[0] == "026/validation-report.md" and "/h/notes/validation-2026/validation-report.md" in back
    indented = ["- /h/notes/valid", "  ation-2026/vali", "  dation-report.md (## Health)"]  # a list item
    assert "/h/notes/validation-2026/validation-report.md" in candidates(indented, 0, 4)
    assert "/h/notes/validation-2026/validation-report.md" in candidates(indented, 1, 4)
    assert "/h/notes/validation-2026/validation-report.md" in candidates(indented, 2, 4)
    assert candidates(["first /h/a.md and more", "next line"], 0, 8) == ["/h/a.md"]  # not at the line's end


def test_resolve_picks_the_first_real_document(home):
    wrapped = candidates([f"Report: {home}/notes/validation-2", "026/validation-report.md"], 0, 12)
    assert resolve(wrapped, "", home) == home / "notes" / "validation-2026" / "validation-report.md"
    assert resolve(["~/notes/plan.md"], "", home) == home / "notes" / "plan.md"
    assert resolve(["plan.md"], str(home / "notes"), home) == home / "notes" / "plan.md"
    assert resolve(["../notes/plan.md"], str(home / "notes"), home) == home / "notes" / "plan.md"
    assert resolve(["plan.md"], "", home) is None            # relative, and the pane's folder is unknown
    assert resolve(["Report", "~/notes/none.md", "~/notes"], str(home), home) is None


def test_allowed_keeps_to_text_documents_under_home(home, tmp_path):
    assert allowed(home / "notes" / "plan.md", home) == home / "notes" / "plan.md"
    outside = tmp_path / "outside.md"
    outside.write_text("x")
    (home / "notes" / "link.md").symlink_to(outside)        # a link out of home is followed, then refused
    (home / "notes" / "keys.json").write_text("{}")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "notes.md").write_text("x")
    (home / ".claude" / "plans").mkdir(parents=True)
    (home / ".claude" / "plans" / "p.md").write_text("x")
    (home / "notes" / "big.txt").write_bytes(b"x" * (docs.MAX_BYTES + 1))
    for bad in (outside, home / "notes" / "link.md", home / "notes" / "keys.json", home / ".ssh" / "notes.md",
                home / "notes" / "none.md", home / "notes", home / "notes" / "big.txt", "/etc/hosts"):
        with pytest.raises(DocError) as e:
            allowed(bad, home)
        assert str(home) not in str(e.value) and os.path.basename(str(bad)) not in str(e.value)
    assert allowed(home / ".claude" / "plans" / "p.md", home)  # plans live in a dot-folder that is open
    assert allowed(home / "notes" / "PLAN.MD".lower(), home)


def test_markdown_is_formatted_and_its_html_is_only_text(home):
    folder = home / "notes"
    text = ("---\nname: x\n---\n# Title one\n\n## Next & last\n\n## Next & last\n\n"
            "<script>alert(1)</script> and <b>bold</b>\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n- [ ] open\n- [x] closed\n\n"
            "[other](validation-2026/validation-report.md#health) [web](https://example.com/x) "
            "[bad](javascript:alert(1)) [top](#title-one) ![a chart](https://example.com/c.png)\n\n"
            "~~gone~~ `code`\n\n```\n<pre>\n```\n")
    out = render_markdown(text, folder)
    assert '<pre class="front">name: x</pre>' in out
    assert '<h1 id="title-one">Title one</h1>' in out
    assert '<h2 id="next-last">' in out and '<h2 id="next-last-1">' in out
    assert "<script>" not in out and "&lt;script&gt;alert(1)&lt;/script&gt;" in out and "<b>" not in out
    assert "<table>" in out and "<td>1</td>" in out
    assert '<li class="task"><span class="box">☐</span> open</li>' in out
    assert '<li class="task"><span class="box">☑</span> closed</li>' in out
    assert f'<a href="/doc?path={folder}/validation-2026/validation-report.md#health">other</a>' in out
    assert '<a href="https://example.com/x" target="_blank" rel="noopener noreferrer">web</a>' in out
    assert "javascript:" not in out.replace("[bad](javascript:alert(1))", "")  # left as text, never a link
    assert '<a href="#title-one">top</a>' in out
    assert "<img" not in out and '<span class="img">[image: a chart]</span>' in out
    assert "<s>gone</s>" in out and "<code>code</code>" in out and "&lt;pre&gt;" in out


def test_tables_and_text_are_escaped(home):
    out = render_table("id\tname\n1\t<i>x</i>\n\n2\ty\tz\n", "\t")
    assert "<th>id</th><th>name</th>" in out.replace("\n", "")
    assert "<td>1</td><td>&lt;i&gt;x&lt;/i&gt;</td>" in out and "<td>2</td><td>y</td><td>z</td>" in out
    assert render_table('a,b\n"x, y",2\n', ",").count("<td>") == 2
    assert "empty" in render_table("", "\t")
    assert "3 more rows" in render_table("h\n" + "r\n" * (docs.MAX_TABLE_ROWS + 3), "\t")
    (home / "notes" / "a.tsv").write_text("k\tv\n")
    (home / "notes" / "a.txt").write_text("plain <b>\r\nline\n")
    assert render(home / "notes" / "a.tsv")[0] == "table"
    assert render(home / "notes" / "a.txt") == ("text", "<pre>plain &lt;b&gt;\nline\n</pre>")
    assert render(home / "notes" / "plan.md") == ("md", '<h1 id="plan">Plan</h1>\n')


def test_page_names_the_file_and_escapes_it(home):
    odd = home / "notes" / 'a "b" <c>.md'
    odd.write_text("# x\n")
    html = docs.page(odd, home)
    assert "<title>a &quot;b&quot; &lt;c&gt;.md</title>" in html
    assert 'data-path="' + str(odd).replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;") + '"' in html
    assert '<span id="where">~/notes</span>' in html and '<main class="doc md">' in html
    assert "<script src=\"/static/doc.js\"></script>" in html and "<script>" not in html
    assert docs.stamp(odd) in html
    assert "&lt;no&gt;" in docs.problem_page("<no>")
    assert docs.doc_url("/h/a b/c#d.md", "x y") == "/doc?path=/h/a%20b/c%23d.md#x%20y"
