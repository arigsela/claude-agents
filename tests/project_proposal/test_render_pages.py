"""Tests for render_pages.py: a proposal's pages as one HTML file.

Run from the repo root:  python3 -m pytest tests/project_proposal -q
"""
import html
import re
import shutil
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills" / "project-proposal" / "skills" / "project-proposal"
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import check_proposal as cp  # noqa: E402
import render_pages as rp  # noqa: E402

VALID_PATH = Path(__file__).parent / "fixtures" / "valid.md"
VALID = VALID_PATH.read_text(encoding="utf-8")


def fake_svg(diagram, extra=()):
    """What a plain-text draw.io export holds: one <text> for each line of each label."""
    texts = [n["label"] for n in diagram.get("nodes", [])]
    texts += [b["label"] for b in diagram.get("boundaries", [])]
    for edge in diagram.get("edges", []):
        if "label" in edge:
            texts.append(edge["label"])
        if "step" in edge:
            texts.append(str(edge["step"]))
    texts += list(extra)
    body = "".join('<text x="1" y="2">%s</text>' % html.escape(t) for t in texts)
    return '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="10px" height="10px" viewBox="0 0 10 10"><g>%s</g></svg>' % body


def project(tmp_path, text=VALID, draw=True, stamp=True):
    """A proposal folder with the fixture, its diagrams drawn and stamped."""
    folder = tmp_path / "proposal"
    folder.mkdir()
    path = folder / "event-check-in-api-proposal.md"
    path.write_text(text, encoding="utf-8")
    proposal = cp.parse_proposal(text)
    if draw:
        (folder / "diagrams").mkdir()
        for section in proposal.sections:
            if section.brief and section.brief.get("diagram"):
                svg = folder / "diagrams" / ("page-%02d.svg" % section.number)
                svg.write_text(fake_svg(section.brief["diagram"]), encoding="utf-8")
        if stamp:
            rp.stamp(proposal, folder)
    return path, folder, proposal


def diagram_of(proposal, n=2):
    return proposal.sections[n - 1].brief["diagram"]


# --- the document

def test_fixture_builds_twelve_pages(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    assert doc.startswith("<!DOCTYPE html>")
    assert len(re.findall(r'<section class="page', doc)) == 12
    assert "P02 \u2022 2/10" in doc and "P10 \u2022 10/10" in doc
    assert "Event check-in API \u00b7 draft \u00b7 2</footer>" in doc
    assert "CONTENTS" in doc and "PROPOSAL" in doc and "TAKEAWAY" in doc


def test_text_is_escaped(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    assert "<h1>Architecture &amp; data flow</h1>" in doc
    assert "<h1>Architecture & data flow</h1>" not in doc


def test_markup_in_a_cell_is_shown_not_run(tmp_path):
    text = VALID.replace("Runs on merge to main", "Runs <b>on</b> merge to main")
    _, folder, proposal = project(tmp_path, text)
    assert cp.check(proposal) == []
    doc = rp.build_document(proposal, folder)
    assert "Runs &lt;b&gt;on&lt;/b&gt; merge to main" in doc


def test_every_word_of_every_brief_reaches_its_page(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    for section in proposal.sections:
        brief = section.brief
        wanted = [brief["title"], brief["takeaway"]]
        for table in brief.get("tables") or []:
            wanted += [table["title"], *table["columns"], *[c for row in table["rows"] for c in row]]
        for lst in brief.get("lists") or []:
            wanted += [lst["title"], *[re.sub(r"^\d+\s+", "", str(i)) for i in lst["items"]]]
        for code in brief.get("code") or []:
            wanted += [code["title"], *[line for line in code["lines"] if line.strip()]]
        for piece in wanted:
            assert html.escape(str(piece), quote=True) in doc, (section.number, piece)


def test_numbered_items_get_a_number_circle_and_others_a_dot(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    assert '<span class="num">1</span><span>Add the check-ins table</span>' in doc
    assert '<span class="dot"></span><span>One action, dynamodb:PutItem</span>' in doc


def test_blocks_the_layout_names_come_first(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    page6 = doc[doc.index('id="p06"'):doc.index('id="p07"')]
    assert page6.index("Pipeline stages") < page6.index("What the role allows")  # layout: table, then the list
    page5 = doc[doc.index('id="p05"'):doc.index('id="p06"')]
    assert page5.index("Build order") < page5.index("Try it")  # layout: list, then the code


def test_contents_lists_the_ten_titles_in_order(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    contents = doc[doc.index('id="contents"'):doc.index('id="p01"')]
    found = re.findall(r'<span class="no">(\d\d)</span><span>([^<]+)</span>', contents)
    assert [n for n, _ in found] == ["%02d" % n for n in range(1, 11)]
    assert html.unescape(found[5][1]) == "Infrastructure code & CI/CD"


def test_cover_shows_title_problem_and_date_only(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    cover = doc[doc.index('id="cover"'):doc.index('id="contents"')]
    assert "Door staff record attendee check-ins on paper" in cover
    assert "2026-12-21" in cover
    assert "version" not in cover.lower() and "author" not in cover.lower()


def test_a_draft_says_so_on_the_cover_and_in_every_footer(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    assert "PROPOSAL \u00b7 DRAFT" in doc[doc.index('id="cover"'):doc.index('id="contents"')]
    assert doc.count("\u00b7 draft") == 11  # the contents page and the ten section pages


def test_an_approved_proposal_carries_no_draft_mark(tmp_path):
    _, folder, proposal = project(tmp_path, VALID.replace("status: draft", "status: approved"))
    doc = rp.build_document(proposal, folder)
    assert "DRAFT" not in doc and "\u00b7 draft" not in doc
    assert "Event check-in API \u00b7 2</footer>" in doc


# --- diagrams

def test_diagram_page_without_a_drawing_is_a_problem(tmp_path):
    _, folder, proposal = project(tmp_path, draw=False)
    with pytest.raises(rp.RenderError) as err:
        rp.build_document(proposal, folder)
    assert any("page 2" in p and "page-02.svg" in p for p in err.value.problems)


def test_drawing_that_matches_its_brief_has_no_problems(tmp_path):
    _, _, proposal = project(tmp_path)
    assert rp.diagram_problems(fake_svg(diagram_of(proposal)), diagram_of(proposal)) == []


def test_label_broken_over_lines_still_matches(tmp_path):
    _, _, proposal = project(tmp_path)
    svg = fake_svg(diagram_of(proposal)).replace(
        "<text x=\"1\" y=\"2\">Organiser dashboard</text>",
        "<text x=\"1\" y=\"2\">Organiser</text><text x=\"1\" y=\"3\">dashboard</text>")
    assert rp.diagram_problems(svg, diagram_of(proposal)) == []


def test_missing_label_is_reported(tmp_path):
    _, _, proposal = project(tmp_path)
    svg = fake_svg(diagram_of(proposal)).replace("conditional put", "put")
    problems = rp.diagram_problems(svg, diagram_of(proposal))
    assert any("conditional put" in p and "missing" in p for p in problems)


def test_text_the_brief_does_not_list_is_reported(tmp_path):
    _, _, proposal = project(tmp_path)
    problems = rp.diagram_problems(fake_svg(diagram_of(proposal), extra=["Lambda@Edge"]), diagram_of(proposal))
    assert any("Lambda@Edge" in p and "not in the brief" in p for p in problems)


def test_missing_step_number_is_reported(tmp_path):
    _, _, proposal = project(tmp_path)
    svg = fake_svg(diagram_of(proposal)).replace('<text x="1" y="2">3</text>', "")
    problems = rp.diagram_problems(svg, diagram_of(proposal))
    assert any("step 3" in p for p in problems)


def test_label_that_is_part_of_another_is_counted_once(tmp_path):
    diagram = {"nodes": [{"id": "a", "label": "API"}, {"id": "b", "label": "Partner API"}]}
    only_long = '<svg><text x="1" y="1">Partner API</text></svg>'
    assert any("API" in p and "missing" in p for p in rp.diagram_problems(only_long, diagram))
    assert rp.diagram_problems(fake_svg(diagram), diagram) == []


def test_drawing_with_html_labels_is_rejected(tmp_path):
    _, _, proposal = project(tmp_path)
    svg = fake_svg(diagram_of(proposal)).replace("</g>", "<foreignObject><div>AWS account</div></foreignObject></g>")
    assert any("plain text" in p for p in rp.diagram_problems(svg, diagram_of(proposal)))


def test_unstamped_drawing_is_a_problem(tmp_path):
    _, folder, proposal = project(tmp_path, stamp=False)
    with pytest.raises(rp.RenderError) as err:
        rp.build_document(proposal, folder)
    assert any("page 2" in p and "--stamp" in p for p in err.value.problems)


def test_diagram_changed_after_the_stamp_is_a_problem(tmp_path):
    # the same labels, one arrow turned round: only the stamp can catch it
    text = VALID.replace('{from: dash, to: table, step: 4, label: "reads the count"}',
                         '{from: table, to: dash, step: 4, label: "reads the count"}')
    assert text != VALID
    path, folder, _ = project(tmp_path)
    path.write_text(text, encoding="utf-8")
    changed = cp.parse_proposal(text)
    assert cp.check(changed) == []
    with pytest.raises(rp.RenderError) as err:
        rp.build_document(changed, folder)
    assert any("page 2" in p and "changed" in p for p in err.value.problems)


def test_drawing_changed_after_the_stamp_is_a_problem(tmp_path):
    # the same words, another picture: the stamp covers the drawing as well as the brief
    _, folder, proposal = project(tmp_path)
    svg = folder / "diagrams" / "page-02.svg"
    svg.write_text(svg.read_text(encoding="utf-8").replace("</g>", '<path d="M0 0L9 9"/></g>'), encoding="utf-8")
    with pytest.raises(rp.RenderError) as err:
        rp.build_document(proposal, folder)
    assert any("page 2" in p and "page-02.svg changed" in p and "--stamp" in p for p in err.value.problems)


def test_stamp_refuses_a_drawing_that_does_not_match(tmp_path):
    _, folder, proposal = project(tmp_path, stamp=False)
    svg = folder / "diagrams" / "page-02.svg"
    svg.write_text(svg.read_text(encoding="utf-8").replace("HTTP API", "REST API"), encoding="utf-8")
    with pytest.raises(rp.RenderError):
        rp.stamp(proposal, folder)
    assert not (folder / "diagrams" / "page-02.hash").exists()


def test_the_drawing_is_put_into_the_page(tmp_path):
    _, folder, proposal = project(tmp_path)
    doc = rp.build_document(proposal, folder)
    page2 = doc[doc.index('id="p02"'):doc.index('id="p03"')]
    assert "<svg" in page2 and "check-ins table</text>" in page2
    assert "<?xml" not in doc and 'width="10px"' not in page2


# --- cover art

def test_cover_art_is_optional(tmp_path):
    _, folder, proposal = project(tmp_path)
    assert 'class="cover-art"' not in rp.build_document(proposal, folder)
    (folder / "graphics").mkdir()
    (folder / "graphics" / "cover.svg").write_text('<svg viewBox="0 0 9 9"><path d="M0 0h9"/></svg>', encoding="utf-8")
    assert 'class="cover-art"' in rp.build_document(proposal, folder)


def test_cover_art_with_words_is_a_problem(tmp_path):
    _, folder, proposal = project(tmp_path)
    (folder / "graphics").mkdir()
    (folder / "graphics" / "cover.svg").write_text('<svg viewBox="0 0 9 9"><text>Fast</text></svg>', encoding="utf-8")
    with pytest.raises(rp.RenderError) as err:
        rp.build_document(proposal, folder)
    assert any("cover.svg" in p and "words" in p for p in err.value.problems)


# --- the command

def test_command_writes_the_page_file(tmp_path, capsys):
    path, folder, _ = project(tmp_path)
    assert rp.main([str(path), "--no-pdf"]) == 0
    out = folder / "pages" / "index.html"
    assert out.exists() and out.read_text(encoding="utf-8").count('<section class="page') == 12
    assert str(out) in capsys.readouterr().out


def test_command_draws_nothing_from_a_proposal_that_fails_the_check(tmp_path, capsys):
    path, folder, _ = project(tmp_path, VALID.replace("status: draft", "status: final"))
    assert rp.main([str(path), "--no-pdf"]) == 1
    assert not (folder / "pages").exists()
    assert "status" in capsys.readouterr().out


def test_command_reports_drawing_problems_and_writes_nothing(tmp_path, capsys):
    path, folder, _ = project(tmp_path, draw=False)
    assert rp.main([str(path), "--no-pdf"]) == 1
    assert not (folder / "pages").exists()
    assert "page-02.svg" in capsys.readouterr().out


def test_command_stamps(tmp_path, capsys):
    path, folder, _ = project(tmp_path, stamp=False)
    assert rp.main([str(path), "--stamp"]) == 0
    assert (folder / "diagrams" / "page-02.hash").exists()
    assert rp.main([str(path), "--no-pdf"]) == 0


def test_command_without_a_path_explains_itself(capsys):
    assert rp.main([]) == 2
    assert "render_pages.py" in capsys.readouterr().out


def test_pages_that_do_not_fit_are_read_from_the_browser_output():
    dom = ('<section class="page" id="p03" data-scale="0.6" data-overflow="yes"></section>'
           '<section class="page" id="p04" data-scale="0.96"></section>')
    assert rp.pages_that_overflow(dom) == ["p03"]


def test_pages_are_named_by_section_in_messages():
    assert rp.page_name("p10") == "the page of section 10"
    assert rp.page_name("cover") == "the cover"
    assert rp.page_name("contents") == "the contents page"


@pytest.mark.skipif(rp.find_browser() is None, reason="no Chrome or Chromium on this machine")
def test_command_prints_a_pdf(tmp_path, capsys):
    path, folder, _ = project(tmp_path)
    assert rp.main([str(path)]) == 0
    pdf = folder / "event-check-in-api-proposal.pdf"
    assert pdf.exists() and pdf.read_bytes().startswith(b"%PDF")


def test_the_skills_example_diagram_matches_the_fixture_brief():
    assets = SKILL_DIR / "assets"
    svg = (assets / "diagram-example.svg").read_text(encoding="utf-8")
    proposal = cp.parse_proposal(VALID)
    assert rp.diagram_problems(svg, diagram_of(proposal)) == []
    assert "html=1" not in (assets / "diagram-example.drawio").read_text(encoding="utf-8")
