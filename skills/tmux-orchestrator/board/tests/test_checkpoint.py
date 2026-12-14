import json
import os
from pathlib import Path

from board.checkpoint import STATUS_WORDS, WordCache, find_transcript, last_status_word

FX = Path(__file__).parent / "fixtures" / "transcripts"


def fx(name):
    return FX / name


def rec(kind, text=None, **extra):
    if kind == "user":
        return {"type": "user", "isSidechain": False, "message": {"content": text}, **extra}
    return {
        "type": "assistant",
        "isSidechain": False,
        "message": {"content": [{"type": "text", "text": text}]},
        **extra,
    }


def write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def test_word_from_sendmessage():
    assert last_status_word(fx("sendmessage_needs_yes.jsonl")) == "NEEDS_YES"


def test_word_from_printed_block():
    assert last_status_word(fx("printed_done.jsonl")) == "DONE"


def test_bold_word():
    assert last_status_word(fx("bold_blocked.jsonl")) == "BLOCKED"


def test_word_alone_when_line_continues():
    assert last_status_word(fx("done_continues.jsonl")) == "DONE"


def test_newer_user_prompt_clears_word():
    assert last_status_word(fx("done_then_user.jsonl")) is None


def test_sendmessage_beats_later_text():
    assert last_status_word(fx("send_then_text.jsonl")) == "NEEDS_CONTEXT"


def test_tool_result_does_not_end_turn():
    assert last_status_word(fx("tool_result_between.jsonl")) == "DONE"


def test_sidechain_ignored():
    assert last_status_word(fx("sidechain_ignored.jsonl")) is None


def test_orchestrator_waiting_word(tmp_path):
    p = write(tmp_path / "w.jsonl", [rec("user", "go"), rec("assistant", "WAITING on agent1 and agent2")])
    assert last_status_word(p) == "WAITING"
    assert "WAITING" in STATUS_WORDS


def test_last_reply_says_whether_it_ends_with_a_question(tmp_path):
    from board.checkpoint import WordCache, last_reply

    def reply(*texts):
        return last_reply(write(tmp_path / "q.jsonl", [rec("user", "go"), *(rec("assistant", t) for t in texts)]))
    assert reply("Two agents are on it.\n\nShould I push the branch?") == (None, True)
    assert reply("Is it done? Yes.\n\nWAITING on agent1") == (None, False)     # only the last line counts
    assert reply("NEEDS_YES\n**Should I deploy?**  \n\n") == ("NEEDS_YES", True)  # markdown and blank lines aside
    assert reply('He asked "why?"') == (None, True)
    assert reply("An earlier question?", "All set.") == (None, False)          # the last text of the turn
    assert reply("") == (None, False)
    assert last_reply(tmp_path / "none.jsonl") == (None, False)
    p = write(tmp_path / "c.jsonl", [rec("user", "go"), rec("assistant", "DONE\nAnything else?")])
    cache = WordCache()
    assert cache.get(p) == "DONE" and cache.asks(p) is True
    assert cache.asks(tmp_path / "none.jsonl") is False


def test_prose_yields_none():
    assert last_status_word(fx("prose_only.jsonl")) is None


def test_whole_word_only(tmp_path):
    assert last_status_word(fx("done_with_concerns.jsonl")) is None
    p = write(tmp_path / "a.jsonl", [rec("user", "hi"), rec("assistant", "DONEZO")])
    assert last_status_word(p) is None


def test_missing_and_empty_file(tmp_path):
    assert last_status_word(tmp_path / "nope.jsonl") is None
    empty = tmp_path / "e.jsonl"
    empty.write_text("")
    assert last_status_word(empty) is None


def test_unreadable_file(tmp_path):
    p = write(tmp_path / "u.jsonl", [rec("assistant", "DONE")])
    p.chmod(0)
    try:
        assert last_status_word(p) is None
    finally:
        p.chmod(0o644)


def test_small_file_keeps_first_line(tmp_path):
    p = write(tmp_path / "s.jsonl", [rec("assistant", "DONE")])
    assert last_status_word(p) == "DONE"


def test_missing_sidechain_key_counts_as_main(tmp_path):
    r = {"type": "assistant", "message": {"content": [{"type": "text", "text": "DONE"}]}}
    assert last_status_word(write(tmp_path / "n.jsonl", [r])) == "DONE"


def test_non_dict_blocks_skipped(tmp_path):
    r = rec("assistant", "DONE")
    r["message"]["content"].insert(0, "stray")
    r["message"]["content"].append(42)
    assert last_status_word(write(tmp_path / "b.jsonl", [r])) == "DONE"


def test_garbage_lines_skipped(tmp_path):
    p = tmp_path / "g.jsonl"
    p.write_text("not json\n" + json.dumps(rec("assistant", "DONE")) + "\n{broken")
    assert last_status_word(p) == "DONE"


def test_truncated_first_line_dropped(tmp_path):
    filler = [rec("user", "x" * 5000)]
    p = write(tmp_path / "t.jsonl", filler + [rec("assistant", "DONE")])
    assert last_status_word(p, tail_bytes=1000) == "DONE"


def test_turn_past_tail_not_seen(tmp_path):
    recs = [rec("user", "go"), rec("assistant", "DONE")]
    recs += [rec("assistant", "y" * 400) for _ in range(30)]
    p = write(tmp_path / "far.jsonl", recs)
    assert last_status_word(p, tail_bytes=2000) is None


def test_large_file_reads_only_tail(tmp_path, monkeypatch):
    p = tmp_path / "big.jsonl"
    with p.open("w") as f:
        line = json.dumps(rec("assistant", "z" * 1000)) + "\n"
        for _ in range(3000):
            f.write(line)
        f.write(json.dumps(rec("user", "go")) + "\n")
        f.write(json.dumps(rec("assistant", "DONE")) + "\n")
    read = []
    real = open

    def spy(file, *a, **k):
        fh = real(file, *a, **k)
        orig = fh.read

        class Wrapped:
            def __getattr__(self, name):
                return getattr(fh, name)

            def __enter__(self):
                fh.__enter__()
                return self

            def __exit__(self, *exc):
                return fh.__exit__(*exc)

            def read(self, *x):
                data = orig(*x)
                read.append(len(data))
                return data

        return Wrapped()

    monkeypatch.setattr("board.checkpoint.open", spy, raising=False)
    assert last_status_word(p) == "DONE"
    assert read
    assert sum(read) <= 262144 + 4096


def test_only_word_returned():
    for name in os.listdir(FX):
        assert last_status_word(FX / name) in STATUS_WORDS + (None,)


def test_find_transcript(tmp_path):
    d = tmp_path / "projects" / "-some-proj"
    d.mkdir(parents=True)
    f = d / "abc123.jsonl"
    f.write_text("")
    assert find_transcript(tmp_path, "abc123") == f
    assert find_transcript(tmp_path, "zzz") is None


def test_cache_recomputes_on_change(tmp_path):
    p = write(tmp_path / "c.jsonl", [rec("user", "go"), rec("assistant", "DONE")])
    cache = WordCache()
    assert cache.get(p) == "DONE"
    with p.open("a") as f:
        f.write(json.dumps(rec("user", "again")) + "\n")
    assert cache.get(p) is None


def test_cache_uses_cached_value_when_unchanged(tmp_path, monkeypatch):
    p = write(tmp_path / "c.jsonl", [rec("assistant", "DONE")])
    cache = WordCache()
    assert cache.get(p) == "DONE"
    import board.checkpoint as cp

    def boom(*a, **k):
        raise AssertionError("recomputed")

    monkeypatch.setattr(cp, "last_status_word", boom)
    assert cache.get(p) == "DONE"


def test_cache_vanished_file(tmp_path):
    p = write(tmp_path / "c.jsonl", [rec("assistant", "DONE")])
    cache = WordCache()
    assert cache.get(p) == "DONE"
    p.unlink()
    assert cache.get(p) is None
