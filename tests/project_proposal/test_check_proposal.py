"""Tests for check_proposal.py.

Run from the repo root:
    python3 -m pytest tests/project_proposal -q
Broken inputs are built by editing the valid fixture inside each test.
"""
import re
import sys
from pathlib import Path

import yaml

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills" / "project-proposal" / "skills" / "project-proposal"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import check_proposal as cp  # noqa: E402
from check_proposal import Failure, check, main, parse_proposal  # noqa: E402

VALID_PATH = Path(__file__).parent / "fixtures" / "valid.md"
VALID = VALID_PATH.read_text(encoding="utf-8")
BRIEF_RE = re.compile(r"```page-brief\n(.*?)\n```", re.S)


def with_brief(n, mutate, text=VALID):
    """Return the text with section n's brief changed by mutate(brief_dict)."""
    m = list(BRIEF_RE.finditer(text))[n - 1]
    brief = yaml.safe_load(m.group(1))
    mutate(brief)
    body = yaml.safe_dump(brief, sort_keys=False, allow_unicode=True, width=1000).rstrip("\n")
    return text[: m.start(1)] + body + text[m.end(1):]


def brief_block(n, text=VALID):
    return list(BRIEF_RE.finditer(text))[n - 1]


def failures(text):
    return check(parse_proposal(text))


def has(fs, section, field):
    return any(f.section == section and f.field == field for f in fs)


def messages(fs, section, field):
    return [f.message for f in fs if f.section == section and f.field == field]


def write(tmp_path, text, name="p.md"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


# --- Task 1: parsing, front matter, sections, CLI -------------------------


def test_valid_fixture_passes():
    assert check(parse_proposal(VALID)) == []


def test_cli_exit_codes(tmp_path, capsys):
    assert main([str(VALID_PATH)]) == 0
    broken = write(tmp_path, VALID.replace("status: draft", "status: final"))
    assert main([broken]) == 1
    assert main([str(tmp_path / "missing.md")]) == 2


def test_cli_prints_one_line_per_failure_with_section_and_field(tmp_path, capsys):
    text = with_brief(3, lambda b: b.update(layout="poster"))
    text = text.replace("status: draft", "status: final")
    assert main([write(tmp_path, text)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("front matter · status: ") for line in out)
    assert any(line.startswith("section 03 · layout: ") for line in out)


def test_cli_without_pyyaml_exits_2_with_install_hint(monkeypatch, capsys):
    monkeypatch.setattr(cp, "yaml", None)
    assert main([str(VALID_PATH)]) == 2
    assert "PyYAML is required: python3 -m pip install pyyaml" in capsys.readouterr().err


def test_missing_front_matter_key():
    text = re.sub(r"^problem: .*\n", "", VALID, flags=re.M)
    assert has(failures(text), None, "problem")


def test_front_matter_bad_yaml_reported_not_raised():
    text = VALID.replace("status: draft", "status: [draft", 1)
    fs = failures(text)
    assert [f.section for f in fs if f.field == "block"] == [None]


def test_file_without_front_matter_fails():
    text = VALID[VALID.index("# Event check-in API"):]
    assert has(failures(text), None, "block")


def test_status_must_be_draft_or_approved():
    assert has(failures(VALID.replace("status: draft", "status: final")), None, "status")
    assert failures(VALID.replace("status: draft", "status: approved")) == []


def test_changes_length_matches_version():
    assert has(failures(VALID.replace("version: 1", "version: 2")), None, "changes")
    ok = VALID.replace("version: 1", "version: 2").replace(
        "changes: []", 'changes: ["2, 2026-12-22: new peak load, section 01"]'
    )
    assert failures(ok) == []


def test_eleven_or_nine_sections_fail():
    nine = VALID[: VALID.index("## 10 · ")]
    assert has(failures(nine), 10, "heading")
    eleven = VALID + "\n## 11 · Extra\n\nMore text.\n"
    assert has(failures(eleven), 11, "heading")


def test_sections_out_of_order_fail():
    a, b, c = (VALID.index(f"## {n:02d} · ") for n in (2, 3, 4))
    swapped = VALID[:a] + VALID[b:c] + VALID[a:b] + VALID[c:]
    assert has(failures(swapped), 2, "heading")


def test_wrong_separator_reported_as_missing():
    text = VALID.replace("## 01 · Problem & requirements", "## 01 - Problem & requirements")
    msgs = messages(failures(text), 1, "heading")
    assert len(msgs) == 1
    assert "## 01 · " in msgs[0]


def test_heading_without_number_reported_as_missing():
    text = VALID.replace("## 05 · Deployment / build order", "## Deployment / build order")
    msgs = messages(failures(text), 5, "heading")
    assert len(msgs) == 1
    assert "## 05 · " in msgs[0]


def test_heading_inside_a_code_fence_is_not_a_section():
    text = VALID.replace(
        "**Takeaway:** One new route",
        "```md\n## 03 · Not a real heading\n```\n\n**Takeaway:** One new route",
    )
    assert failures(text) == []


def test_section_without_brief_fails():
    m = brief_block(3)
    text = VALID[: m.start()] + VALID[m.end():]
    assert has(failures(text), 3, "page-brief")


def test_two_briefs_fail():
    m = brief_block(3)
    text = VALID[: m.end()] + "\n\n" + m.group(0) + VALID[m.end():]
    msgs = messages(failures(text), 3, "page-brief")
    assert any("2" in msg for msg in msgs)


def test_text_after_brief_fails():
    m = brief_block(3)
    text = VALID[: m.end()] + "\n\nA trailing note.\n" + VALID[m.end():]
    assert has(failures(text), 3, "page-brief")
    assert parse_proposal(text).sections[2].brief_is_last is False


def test_other_fenced_block_before_brief_ok():
    section = parse_proposal(VALID).sections[4]
    assert section.brief_count == 1
    assert section.brief["page"] == 5
    assert "curl -X POST $API_URL/check-ins" in section.prose


def test_bad_yaml_reported_not_raised(tmp_path, capsys):
    text = VALID.replace("page: 3\n", "page: 3\n\tbroken: [\n")
    msgs = messages(failures(text), 3, "page-brief")
    assert len(msgs) == 1
    assert msgs[0].startswith("YAML: ")
    assert main([write(tmp_path, text)]) == 1
    captured = capsys.readouterr()
    assert "section 03 · page-brief: YAML: " in captured.out
    assert "Traceback" not in captured.out + captured.err


def test_brief_that_is_not_a_mapping_fails():
    m = brief_block(3)
    text = VALID[: m.start(1)] + "- just\n- a list" + VALID[m.end(1):]
    assert has(failures(text), 3, "page-brief")


def test_page_number_must_match_section():
    assert has(failures(with_brief(3, lambda b: b.update(page=4))), 3, "page")


def test_title_must_match_heading_name():
    assert has(failures(with_brief(3, lambda b: b.update(title="Something else"))), 3, "title")
    upper = with_brief(3, lambda b: b.update(title="SERVICES  & Decisions"))
    assert not has(failures(upper), 3, "title")


def test_brief_without_title_or_takeaway_fails():
    fs = failures(with_brief(3, lambda b: (b.pop("title"), b.pop("takeaway"))))
    assert has(fs, 3, "title")
    assert has(fs, 3, "takeaway")


def test_layout_must_be_allowed():
    assert has(failures(with_brief(3, lambda b: b.update(layout="poster"))), 3, "layout")
    assert has(failures(with_brief(3, lambda b: b.pop("layout"))), 3, "layout")


def test_takeaway_line_must_match_brief():
    changed = with_brief(3, lambda b: b.update(takeaway="A different takeaway."))
    assert has(failures(changed), 3, "takeaway")
    same = with_brief(
        3,
        lambda b: b.update(
            takeaway="REUSE what the events app   already runs; the conditional put removes the duplicate race."
        ),
    )
    assert not has(failures(same), 3, "takeaway")
    no_line = VALID.replace("**Takeaway:** Reuse what", "Reuse what")
    assert has(failures(no_line), 3, "takeaway")


# --- Task 2: brief content and limits -------------------------------------

import pytest  # noqa: E402

from check_proposal import visible_words  # noqa: E402

TAKEAWAY_3 = "Reuse what the events app already runs; the conditional put removes the duplicate race."


def words_brief(n, title, items):
    """A list-only brief: the title's words + 1 (takeaway) + 1 (list title) + one per item."""

    def mutate(b):
        b.clear()
        b.update(
            page=n,
            title=title,
            layout="list",
            lists=[{"title": "Items", "items": ["word"] * items}],
            takeaway="Short.",
        )

    return with_brief(n, mutate)


def test_edge_to_unknown_id_fails():
    text = with_brief(2, lambda b: b["diagram"]["edges"][0].update(to="nowhere"))
    assert has(failures(text), 2, "diagram.edges[0].to")


def test_edge_may_point_at_a_boundary():
    text = with_brief(2, lambda b: b["diagram"]["edges"][0].update(to="account"))
    assert not has(failures(text), 2, "diagram.edges[0].to")


def test_contains_unknown_id_fails():
    text = with_brief(2, lambda b: b["diagram"]["boundaries"][0]["contains"].append("ghost"))
    assert has(failures(text), 2, "diagram.boundaries[0].contains")


def test_duplicate_id_fails():
    text = with_brief(2, lambda b: b["diagram"]["boundaries"][0].update(id="api"))
    assert has(failures(text), 2, "diagram.boundaries[0].id")


def test_layout_diagram_needs_nodes():
    def empty(b):
        b["diagram"] = {"nodes": [], "edges": [], "boundaries": []}

    assert has(failures(with_brief(2, empty)), 2, "layout")
    assert has(failures(with_brief(2, lambda b: b.pop("diagram"))), 2, "layout")


def test_layout_table_needs_table():
    assert has(failures(with_brief(3, lambda b: b.pop("tables"))), 3, "layout")


def test_layout_list_needs_list():
    assert has(failures(with_brief(4, lambda b: b.pop("lists"))), 4, "layout")


def extra_nodes(count):
    return lambda b: b["diagram"]["nodes"].extend({"id": f"x{i}", "label": "Door app"} for i in range(count))


def test_thirteen_nodes_fail():
    assert has(failures(with_brief(2, extra_nodes(8))), 2, "diagram.nodes")
    assert not has(failures(with_brief(2, extra_nodes(7))), 2, "diagram.nodes")


def extra_edges(count):
    return lambda b: b["diagram"]["edges"].extend({"from": "door", "to": "api", "label": "invoke"} for _ in range(count))


def test_thirteen_edges_fail():
    assert has(failures(with_brief(2, extra_edges(9))), 2, "diagram.edges")
    assert not has(failures(with_brief(2, extra_edges(8))), 2, "diagram.edges")


def nested(ids):
    def mutate(b):
        chain = list(ids) + ["fn"]
        b["diagram"]["boundaries"] = [
            {"id": outer, "label": "AWS account", "contains": [inner]} for outer, inner in zip(chain, chain[1:])
        ]

    return mutate


def test_four_boundary_levels_fail():
    assert has(failures(with_brief(2, nested(["region", "vpc", "subnet", "az"]))), 2, "diagram.boundaries")
    assert not has(failures(with_brief(2, nested(["region", "vpc", "subnet"]))), 2, "diagram.boundaries")


def test_boundary_cycle_fails():
    def cycle(b):
        b["diagram"]["boundaries"] = [
            {"id": "a", "label": "AWS account", "contains": ["b"]},
            {"id": "b", "label": "AWS account", "contains": ["a"]},
        ]

    assert has(failures(with_brief(2, cycle)), 2, "diagram.boundaries")


def test_three_tables_fail():
    text = with_brief(7, lambda b: b["tables"].append(dict(b["tables"][0])))
    assert has(failures(text), 7, "tables")
    assert not has(failures(VALID), 7, "tables")


def extra_rows(count):
    return lambda b: b["tables"][0]["rows"].extend([list(b["tables"][0]["rows"][0])] * count)


def test_table_with_eight_rows_fails():
    assert has(failures(with_brief(3, extra_rows(4))), 3, "tables[0].rows")
    assert not has(failures(with_brief(3, extra_rows(3))), 3, "tables[0].rows")


def test_row_with_a_missing_cell_fails():
    text = with_brief(3, lambda b: b["tables"][0]["rows"][1].pop())
    assert has(failures(text), 3, "tables[0].rows[1]")


def extra_code(count):
    return lambda b: b["code"].append({"title": "More", "lang": "sh", "lines": ["}"] * count})


def test_thirteen_code_lines_fail():
    # section 05 already has 1 line; the limit counts every code entry together
    assert has(failures(with_brief(5, extra_code(12))), 5, "code")
    assert not has(failures(with_brief(5, extra_code(11))), 5, "code")


def test_takeaway_21_words_fails():
    twenty = " ".join(["word"] * 20) + "."
    twenty_one = " ".join(["word"] * 21) + "."
    assert not has(failures(VALID.replace(TAKEAWAY_3, twenty)), 3, "takeaway")
    assert has(failures(VALID.replace(TAKEAWAY_3, twenty_one)), 3, "takeaway")


def test_visible_words_bounds():
    # "Services & decisions" is 3 words, so the page shows 5 + items
    assert has(failures(words_brief(3, "Services & decisions", 34)), 3, "words")  # 39
    assert not has(failures(words_brief(3, "Services & decisions", 35)), 3, "words")  # 40
    assert not has(failures(words_brief(3, "Services & decisions", 255)), 3, "words")  # 260
    assert has(failures(words_brief(3, "Services & decisions", 256)), 3, "words")  # 261


def test_not_applicable_section_min_10():
    # section 04's prose starts "Not applicable:"; "Networking & security" is 3 words
    assert not has(failures(words_brief(4, "Networking & security", 5)), 4, "words")  # 10
    assert has(failures(words_brief(4, "Networking & security", 4)), 4, "words")  # 9
    # the same ten words in a section that applies are too few
    assert has(failures(words_brief(3, "Services & decisions", 5)), 3, "words")


def test_visible_words_counts():
    brief = {
        "page": 8,
        "title": "Scale, HA & DR",  # 4
        "layout": "diagram+table",
        "diagram": {
            "boundaries": [{"id": "a", "label": "Cloud account", "contains": ["n1"]}],  # 2
            "nodes": [{"id": "n1", "label": "API"}, {"id": "n2", "label": "Door app"}],  # 3
            "edges": [{"from": "n2", "to": "n1", "step": 1, "label": "POST /x"}],  # 2
        },
        "tables": [
            {
                "title": "Costs now",  # 2
                "columns": ["Item", "Estimate"],  # 2
                "rows": [["Logs", 5], ["Function requests", "Under $1"]],  # 6
            }
        ],
        "lists": [{"title": "Next", "items": ["One two three", "four"]}],  # 5
        "code": [{"title": "Core resource", "lang": "sh", "lines": ["echo hello world", "  ...", ""]}],  # 2 + 4
        "takeaway": "Keep it small.",  # 3
    }
    assert visible_words(brief) == 35


@pytest.mark.parametrize(
    "section, mutate, field",
    [
        (2, lambda b: b.update(diagram="x"), "diagram"),
        (2, lambda b: b["diagram"].update(nodes="x"), "diagram.nodes"),
        (2, lambda b: b["diagram"]["nodes"].__setitem__(0, "x"), "diagram.nodes[0]"),
        (2, lambda b: b["diagram"]["nodes"][0].pop("label"), "diagram.nodes[0].label"),
        (2, lambda b: b["diagram"]["nodes"][0].update(id=[1]), "diagram.nodes[0].id"),
        (2, lambda b: b["diagram"]["edges"][0].pop("from"), "diagram.edges[0].from"),
        (2, lambda b: b["diagram"]["boundaries"][0].update(contains="api"), "diagram.boundaries[0].contains"),
        (3, lambda b: b.update(tables="x"), "tables"),
        (3, lambda b: b["tables"][0]["rows"].__setitem__(0, "x"), "tables[0].rows[0]"),
        (3, lambda b: b["tables"][0].pop("columns"), "tables[0].columns"),
        (3, lambda b: b["tables"][0].pop("title"), "tables[0].title"),
        (3, lambda b: b["lists"][0].update(items="x"), "lists[0].items"),
        (3, lambda b: b["lists"][0].pop("title"), "lists[0].title"),
        (5, lambda b: b["code"][0].update(lines="x"), "code[0].lines"),
        (5, lambda b: b.update(code="x"), "code"),
    ],
)
def test_wrong_shapes_are_reported_not_raised(section, mutate, field):
    assert has(failures(with_brief(section, mutate)), section, field)


# --- Task 3: grounding ------------------------------------------------------

from check_proposal import grounded  # noqa: E402


def test_short_label_substring_grounded():
    assert grounded("API Gateway", "the api gateway routes")


def test_short_label_ignores_case_and_line_breaks():
    assert grounded("check-ins   TABLE", "writes to the check-ins\n  table")


def test_short_label_missing_not_grounded():
    assert not grounded("DynamoDB", "the table in postgres")


def test_long_label_sixty_percent():
    label = "Orders flow from queue to worker"  # key words: orders, flow, from, queue, worker
    assert grounded(label, "orders flow from the shop")  # 3 of 5
    assert not grounded(label, "orders flow to the shop")  # 2 of 5


def test_long_label_number_must_be_in_text():
    assert grounded("p95 < 200 ms", "the target is p95 < 200 ms at the door")
    assert not grounded("p95 < 200 ms", "latency stays low")
    assert not grounded("p95 < 200 ms", "the p95 target is 1200 ms")


def test_number_is_not_grounded_by_a_longer_number():
    assert grounded("5 ms", "about 5 ms")
    assert not grounded("5 ms", "about 15 ms")
    assert not grounded("Under $0.10 a month", "it stays under $0.105 a month in most cases")


def test_long_label_of_small_words_falls_back_to_substring():
    assert grounded("is it on or off", "ask: is it on or off today")
    assert not grounded("is it on or off", "it is on")


def test_numbers_must_be_grounded():
    text = with_brief(2, lambda b: b["diagram"]["nodes"][0].update(label="p95 < 200 ms"))
    msgs = messages(failures(text), 2, "diagram.nodes[0].label")
    assert len(msgs) == 1
    assert "p95 < 200 ms" in msgs[0]


def test_ungrounded_table_cell_and_list_item_fail():
    text = with_brief(3, lambda b: b["tables"][0]["rows"][0].__setitem__(2, "MongoDB"))
    assert has(failures(text), 3, "tables[0].rows[0][2]")
    text = with_brief(3, lambda b: b["lists"][0]["items"].__setitem__(0, "Global secondary index"))
    assert has(failures(text), 3, "lists[0].items[0]")


def test_code_line_not_in_prose_fails():
    text = with_brief(5, lambda b: b["code"][0]["lines"].__setitem__(0, "curl -X DELETE $API_URL/check-ins"))
    assert has(failures(text), 5, "code[0].lines[0]")


def test_code_ellipsis_and_blank_lines_need_no_grounding():
    text = with_brief(5, lambda b: b["code"][0]["lines"].extend(["  ...", ""]))
    assert failures(text) == []


def test_front_matter_value_grounds_label():
    # "Python 3.13" is in the front matter's stack, not in section 02's text
    in_stack = with_brief(2, lambda b: b["diagram"]["nodes"][0].update(label="Python 3.13"))
    assert not has(failures(in_stack), 2, "diagram.nodes[0].label")
    not_in_stack = with_brief(2, lambda b: b["diagram"]["nodes"][0].update(label="Ruby 3.3"))
    assert has(failures(not_in_stack), 2, "diagram.nodes[0].label")


# --- Task 4: --json hashes --------------------------------------------------

import hashlib  # noqa: E402
import json  # noqa: E402

from check_proposal import brief_hashes, canonical  # noqa: E402

TITLES = [
    "Problem & requirements",
    "Architecture & data flow",
    "Services & decisions",
    "Networking & security",
    "Deployment / build order",
    "Infrastructure code & CI/CD",
    "Testing & observability",
    "Scale, HA & DR",
    "Cost & troubleshooting",
    "Risks, open questions & rollback",
]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hashes(text):
    return brief_hashes(parse_proposal(text))


def page_hashes(text):
    return [page["hash"] for page in hashes(text)["pages"]]


def changed_pages(text):
    return [n for n, (a, b) in enumerate(zip(page_hashes(VALID), page_hashes(text)), start=1) if a != b]


def test_canonical_sorts_keys_and_collapses_whitespace():
    value = {"b": "  x \n  y ", "a": [1, {"d": "é  q", "c": True}]}
    assert canonical(value) == '{"a":[1,{"c":true,"d":"é q"}],"b":"x y"}'


def test_json_shape(capsys):
    assert main([str(VALID_PATH), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {"version", "cover", "contents", "pages"}
    assert data["version"] == 1
    assert [page["page"] for page in data["pages"]] == list(range(1, 11))
    assert [page["title"] for page in data["pages"]] == TITLES
    assert all(set(page) == {"page", "title", "hash"} for page in data["pages"])
    every = [data["cover"], data["contents"]] + [page["hash"] for page in data["pages"]]
    assert all(re.fullmatch(r"[0-9a-f]{64}", value) for value in every)


def test_hashes_are_sha256_of_the_canonical_form():
    data = hashes(VALID)
    brief_4 = (
        '{"layout":"list","lists":[{"items":["Existing authorizer","No new network path"],"title":"Unchanged"}],'
        '"page":4,"takeaway":"No new way in: the route sits behind the existing authorizer.",'
        '"title":"Networking & security"}'
    )
    assert data["pages"][3]["hash"] == sha(brief_4)
    cover = (
        '{"date":"2026-12-21","problem":"Door staff record attendee check-ins on paper, '
        'so organisers see attendance a day late.","title":"Event check-in API"}'
    )
    assert data["cover"] == sha(cover)
    assert data["contents"] == sha(json.dumps(TITLES, separators=(",", ":"), ensure_ascii=False))


def test_version_comes_from_the_front_matter():
    text = VALID.replace("version: 1", "version: 2").replace("changes: []", 'changes: ["2: section 08"]')
    assert hashes(text)["version"] == 2


def test_prose_change_keeps_hashes():
    text = VALID.replace("Nothing records attendance.", "Nothing records attendance today.")
    assert text != VALID
    assert hashes(text) == hashes(VALID)


def test_key_order_change_keeps_hash():
    def reorder(b):
        items = list(b.items())
        b.clear()
        b.update(reversed(items))

    text = with_brief(3, reorder)
    assert brief_block(3, text).group(1) != brief_block(3).group(1)
    assert hashes(text) == hashes(VALID)


def test_spacing_inside_a_brief_string_keeps_hash():
    text = with_brief(3, lambda b: b["lists"][0].update(title="Key   design "))
    assert hashes(text) == hashes(VALID)


def test_crlf_and_trailing_spaces_keep_hashes():
    text = "\r\n".join(line + "  " for line in VALID.split("\n"))
    assert failures(text) == []
    assert hashes(text) == hashes(VALID)


def test_one_brief_change_changes_one_page_hash():
    text = with_brief(8, lambda b: b["tables"][0]["rows"][2].__setitem__(2, "Default rate limit"))
    assert failures(text) == []
    assert changed_pages(text) == [8]
    assert hashes(text)["cover"] == hashes(VALID)["cover"]
    assert hashes(text)["contents"] == hashes(VALID)["contents"]


def test_title_change_changes_contents_hash():
    text = with_brief(3, lambda b: b.update(title="SERVICES & DECISIONS"))
    assert failures(text) == []
    assert hashes(text)["contents"] != hashes(VALID)["contents"]
    assert changed_pages(text) == [3]
    assert hashes(text)["cover"] == hashes(VALID)["cover"]


def test_problem_change_changes_cover_hash_only():
    text = re.sub(r"^problem: .*$", "problem: Organisers see attendance a day late.", VALID, flags=re.M)
    assert hashes(text)["cover"] != hashes(VALID)["cover"]
    assert hashes(text)["contents"] == hashes(VALID)["contents"]
    assert changed_pages(text) == []


def test_json_not_printed_on_failure(tmp_path, capsys):
    broken = write(tmp_path, VALID.replace("status: draft", "status: final"))
    assert main([broken, "--json"]) == 1
    out = capsys.readouterr().out
    assert "front matter · status: " in out
    assert '"pages"' not in out
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)


# --- Task 5: references and template ----------------------------------------


def test_template_has_ten_sections_and_briefs():
    template = parse_proposal((SKILL_DIR / "assets" / "proposal-template.md").read_text(encoding="utf-8"))
    assert template.front_error is None
    assert set(template.front) == set(cp.FRONT_KEYS)
    assert (template.front["status"], template.front["version"], template.front["changes"]) == ("draft", 1, [])
    assert [(s.number, s.name) for s in template.sections] == list(enumerate(TITLES, start=1))
    for section in template.sections:
        assert section.brief_count == 1
        assert section.brief_is_last
        assert section.brief["page"] == section.number
        assert section.brief["title"] == section.name
        assert "**Takeaway:**" in section.prose


def test_page_brief_example_passes_brief_rules():
    reference = (SKILL_DIR / "references" / "page-brief.md").read_text(encoding="utf-8")
    examples = BRIEF_RE.findall(reference)
    assert len(examples) == 1
    stub = "## 02 · Architecture & data flow\n\nText.\n\n```page-brief\n" + examples[0] + "\n```\n"
    section = parse_proposal(stub).sections[0]
    assert section.brief_error is None
    assert section.brief["layout"] == "diagram+list"
    assert cp.check_brief(section) == []


# --- found by the first run of the skill: text formatting must not block grounding


def test_inline_code_and_bold_marks_do_not_block_grounding():
    assert grounded("Errors of CheckInFunction", "| Errors of `CheckInFunction` | 1 or more |")
    assert grounded("Door app", "the **Door app** sends the scan")
    assert not grounded("Errors of CheckInFunction", "| Errors of `ListEventsFunction` | 1 or more |")


def test_label_backed_by_text_in_backticks_passes_the_check():
    # section 03's brief has the items "Partition key event_id" and "Sort key attendee_id"
    text = VALID.replace(
        "partition key event_id and sort key attendee_id", "partition key `event_id` and sort key `attendee_id`"
    )
    assert text != VALID
    assert failures(text) == []


# --- found by the final review ----------------------------------------------

HA_ROW = "[HTTP API, Managed, Default rate limit of the stage]"
HA_TEXT = "| HTTP API | Managed | Default rate limit of the stage |"


def with_cell(value):
    """Section 08, with the cell "Managed" replaced in the text and, unquoted, in the brief."""
    assert HA_ROW in VALID and HA_TEXT in VALID
    return VALID.replace(HA_ROW, HA_ROW.replace("Managed", value)).replace(HA_TEXT, HA_TEXT.replace("Managed", value))


@pytest.mark.parametrize("value", ["Yes", "No", "1.10", "0.50", "2026-12-01", "12:30", "2026-02-30"])
def test_unquoted_cells_are_read_as_written(value):
    assert failures(with_cell(value)) == []


def test_page_with_a_leading_zero_is_not_the_number():
    assert has(failures(VALID.replace("page: 8\n", "page: 08\n")), 8, "page")


def test_impossible_front_matter_date_is_reported_not_raised(tmp_path, capsys):
    text = VALID.replace("date: 2026-12-21", "date: 2026-02-30")
    assert has(failures(text), None, "date")
    assert main([write(tmp_path, text)]) == 1
    captured = capsys.readouterr()
    assert "front matter · date: " in captured.out
    assert "Traceback" not in captured.out + captured.err


def test_number_too_long_to_read_is_reported_not_raised():
    text = VALID.replace(HA_ROW, HA_ROW.replace("Managed", "9" * 5000))
    msgs = messages(failures(text), 8, "page-brief")
    assert len(msgs) == 1 and msgs[0].startswith("YAML: ")


def test_alias_loop_is_reported_not_raised(tmp_path):
    in_brief = VALID.replace("page: 4\n", "page: 4\nloop: &a [*a]\n")
    assert has(failures(in_brief), 4, "page-brief")
    in_front = VALID.replace("changes: []", "changes: &a [*a]")
    assert has(failures(in_front), None, "block")
    assert main([write(tmp_path, in_brief), "--json"]) == 1


@pytest.mark.parametrize(
    "section, mutate, field",
    [
        (3, lambda b: b.update(notes="Certified and 99.999% available since 2019"), "notes"),
        (5, lambda b: b.update(codes=b.pop("code")), "codes"),
        (2, lambda b: b["diagram"].update(legend="x"), "diagram.legend"),
        (2, lambda b: b["diagram"]["nodes"][0].update(detail="512 MB, arm64"), "diagram.nodes[0].detail"),
        (2, lambda b: b["diagram"]["boundaries"][0].update(note="x"), "diagram.boundaries[0].note"),
        (2, lambda b: b["diagram"]["edges"][0].update(style="dashed"), "diagram.edges[0].style"),
        (3, lambda b: b["tables"][0].update(caption="x"), "tables[0].caption"),
        (3, lambda b: b["lists"][0].update(footer="x"), "lists[0].footer"),
        (5, lambda b: b["code"][0].update(caption="x"), "code[0].caption"),
    ],
)
def test_keys_the_format_does_not_name_fail(section, mutate, field):
    assert has(failures(with_brief(section, mutate)), section, field)


def test_code_title_must_be_in_the_text():
    text = with_brief(5, lambda b: b["code"][0].update(title="Audited by an external firm"))
    assert has(failures(text), 5, "code[0].title")
    assert not has(failures(VALID), 5, "code[0].title")


def test_code_lang_is_one_short_word():
    assert has(failures(with_brief(5, lambda b: b["code"][0].update(lang="Pulumi 9.9 (TypeScript)"))), 5, "code[0].lang")
    assert not has(failures(with_brief(5, lambda b: b["code"][0].update(lang="c++"))), 5, "code[0].lang")


# --- no infrastructure code in a proposal

@pytest.mark.parametrize("lang", ["hcl", "tf", "terraform", "tofu", "HCL", "cloudformation", "bicep"])
def test_infrastructure_code_on_a_page_fails(lang):
    fs = failures(with_brief(5, lambda b: b["code"][0].update(lang=lang)))
    assert has(fs, 5, "code[0].lang")
    assert any("infrastructure code" in m for m in messages(fs, 5, "code[0].lang"))


@pytest.mark.parametrize("lang", ["sh", "json", "yaml", "python"])
def test_other_code_on_a_page_is_allowed(lang):
    assert not has(failures(with_brief(5, lambda b: b["code"][0].update(lang=lang))), 5, "code[0].lang")


@pytest.mark.parametrize("fence", ["```hcl", "```terraform", "~~~tf", "``` hcl title=main.tf"])
def test_infrastructure_code_block_in_the_text_fails(fence):
    close = fence[:3]
    block = f'{fence}\nresource "aws_sqs_queue" "q" {{}}\n{close}\n\n'
    text = VALID.replace("**Takeaway:** Table first", block + "**Takeaway:** Table first")
    assert text != VALID
    fs = failures(text)
    assert has(fs, 5, "text")
    assert any("infrastructure code" in m for m in messages(fs, 5, "text"))


def test_the_word_hcl_inside_another_block_is_not_a_block():
    text = VALID.replace("curl -X POST $API_URL/check-ins -H", "```hcl\ncurl -X POST $API_URL/check-ins -H", 1)
    # the line above sits inside the sh block, so it opens nothing
    assert not has(failures(text), 5, "text")


def test_valid_fixture_has_no_infrastructure_code():
    assert "```hcl" not in VALID
    assert not any(e.get("lang") == "hcl" for s in parse_proposal(VALID).sections for e in (s.brief.get("code") or []))


def test_edge_step_is_a_whole_number_from_1():
    def step(value):
        return with_brief(2, lambda b: b["diagram"]["edges"][0].update(step=value))

    assert has(failures(step("99.99% uptime")), 2, "diagram.edges[0].step")
    assert has(failures(step(0)), 2, "diagram.edges[0].step")
    assert has(failures(step(True)), 2, "diagram.edges[0].step")
    # two arrows may share a step, as in a fan-out
    assert failures(step(2)) == []


def test_edge_label_must_be_text():
    text = with_brief(2, lambda b: b["diagram"]["edges"][0].update(label=["made", "up"]))
    assert has(failures(text), 2, "diagram.edges[0].label")


def test_section_name_must_be_the_fixed_one():
    text = VALID.replace("## 03 · Services & decisions", "## 03 · Banana")
    text = with_brief(3, lambda b: b.update(title="Banana"), text)
    msgs = messages(failures(text), 3, "heading")
    assert len(msgs) == 1 and "## 03 · Services & decisions" in msgs[0]
    upper = VALID.replace("## 03 · Services & decisions", "## 03 · SERVICES & DECISIONS")
    assert failures(upper) == []
