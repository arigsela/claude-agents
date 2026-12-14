"""order.py: the manual group order, saved in the state folder."""
import json
import stat

from board.model import Group
from board.order import apply_order, clean_keys, load_order, save_order


def groups(*keys):
    return [Group(k, "outside" if k == "outside" else "tmux", []) for k in keys]


def test_apply_order_puts_new_groups_first_then_the_saved_order():
    gs = groups("new-b", "orch-a", "outside", "orch-c", "new-a")  # already urgency-sorted
    out = apply_order(gs, ["outside", "orch-c", "gone", "orch-a"])
    assert [g.key for g in out] == ["new-b", "new-a", "outside", "orch-c", "orch-a"]


def test_apply_order_empty_keeps_urgency_order():
    gs = groups("b", "a")
    assert [g.key for g in apply_order(gs, [])] == ["b", "a"]


def test_clean_keys_drops_junk_and_duplicates():
    assert clean_keys(["a", "b", "a", "", 7, None, "x" * 201, "c"]) == ["a", "b", "c"]
    assert clean_keys("not a list") is None
    assert clean_keys(["k"] * 3 + [f"k{i}" for i in range(600)]) [:2] == ["k", "k0"]
    assert len(clean_keys([f"k{i}" for i in range(600)])) == 500


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "order.json"
    save_order(path, ["orch-a", "outside"])
    assert load_order(path) == ["orch-a", "outside"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    save_order(path, [])
    assert load_order(path) == []


def test_load_missing_or_bad_file_is_empty(tmp_path):
    assert load_order(tmp_path / "missing.json") == []
    bad = tmp_path / "bad.json"
    for text in ("", "nope", '{"a": 1}', json.dumps([1, 2])):
        bad.write_text(text)
        assert load_order(bad) == []
