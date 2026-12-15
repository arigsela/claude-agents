"""prlist.py: the open PRs the board's conversations opened, kept after the conversation ends."""
import json
import stat

from board.prlist import MAX_ENTRIES, Found, PrBook
from board.prs import PrLink, PrStatus

URL = "https://github.com/acme/app/pull/12"
URL2 = "https://github.com/acme/app/pull/13"
OPEN = PrStatus("OPEN", False, "pass", "approved")


def link(url=URL):
    return PrLink(url, "acme/app", int(url.rsplit("/", 1)[1]))


def found(url=URL, group="orch-a", agent="agent1", role="agent"):
    return Found(group, agent, role, link(url))


def test_an_open_pr_is_listed_with_who_opened_it_and_its_states():
    out = PrBook().update([found()], {URL: OPEN}.get)
    assert out == {"unread": 0, "items": [{"url": URL, "repo": "acme/app", "number": 12, "group": "orch-a",
                                           "agent": "agent1", "draft": False, "checks": "pass",
                                           "review": "approved"}]}


def test_a_pr_stays_after_its_conversation_ends_until_merged_or_closed():
    book = PrBook()
    status = {URL: OPEN}
    book.update([found()], status.get)
    assert [p["number"] for p in book.update([], status.get)["items"]] == [12]  # the agent is gone
    status[URL] = PrStatus("MERGED", False, "pass")
    assert book.update([], status.get) == {"unread": 0, "items": []}
    status[URL] = OPEN  # it is forgotten, not hidden
    assert book.update([], status.get)["items"] == []


def test_a_merged_pr_of_a_running_conversation_is_never_added():
    book = PrBook()
    assert book.update([found()], {URL: PrStatus("CLOSED", False, None)}.get)["items"] == []
    assert book.update([], {URL: OPEN}.get)["items"] == []


def test_a_draft_is_listed_and_marked():
    out = PrBook().update([found()], {URL: PrStatus("OPEN", True, "pending")}.get)
    assert [(p["draft"], p["checks"], p["review"]) for p in out["items"]] == [(True, "pending", None)]


def test_a_pr_gh_cannot_read_is_counted_not_listed_and_one_not_yet_read_is_neither():
    book = PrBook()
    out = book.update([found(), found(URL2)], {URL: PrStatus("UNKNOWN", False, None)}.get)
    assert out == {"unread": 1, "items": []}
    out = book.update([], {URL: OPEN, URL2: OPEN}.get)  # both were kept, and show once gh reads them
    assert [p["number"] for p in out["items"]] == [12, 13]


def test_an_agent_owns_a_pr_its_orchestrator_also_saw():
    book = PrBook()
    orch = found(agent="orch-a", role="orchestrator")
    assert book.update([orch, found()], {URL: OPEN}.get)["items"][0]["agent"] == "agent1"
    book = PrBook()
    book.update([orch], {URL: OPEN}.get)
    assert book.update([found(), orch], {URL: OPEN}.get)["items"][0]["agent"] == "agent1"
    assert book.update([found(agent="agent2")], {URL: OPEN}.get)["items"][0]["agent"] == "agent1"  # first agent stays


def test_the_list_survives_a_restart_in_a_private_file(tmp_path):
    path = tmp_path / "state" / "open-prs.json"
    PrBook(path).update([found(), found(URL2, agent="agent2")], {URL: OPEN, URL2: OPEN}.get)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert set(json.loads(path.read_text())[0]) == {"url", "repo", "number", "group", "agent", "role"}
    out = PrBook(path).update([], {URL: OPEN, URL2: OPEN}.get)
    assert [(p["number"], p["agent"]) for p in out["items"]] == [(12, "agent1"), (13, "agent2")]


def test_the_file_is_written_only_when_the_list_changes(tmp_path):
    path = tmp_path / "open-prs.json"
    book = PrBook(path)
    book.update([found()], {URL: OPEN}.get)
    path.write_text("changed by hand")
    book.update([found()], {URL: OPEN}.get)
    assert path.read_text() == "changed by hand"
    book.update([found(), found(URL2)], {URL: OPEN}.get)
    assert len(json.loads(path.read_text())) == 2


def test_a_bad_file_or_bad_entries_are_ignored(tmp_path):
    path = tmp_path / "open-prs.json"
    path.write_text("not json")
    assert PrBook(path).update([], {}.get) == {"unread": 0, "items": []}
    good = {"url": URL, "repo": "acme/app", "number": 12, "group": "g", "agent": "a", "role": "agent"}
    path.write_text(json.dumps([good, {**good, "url": "https://evil.example/pull/1"}, {**good, "number": 99},
                                {**good, "url": URL2, "number": 13, "group": 5}, "junk",
                                {**good, "url": URL2, "number": 13, "agent": "x" * 500}]))
    assert [p["url"] for p in PrBook(path).update([], {URL: OPEN, URL2: OPEN}.get)["items"]] == [URL]


def test_a_write_failure_keeps_the_list_in_memory(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    book = PrBook(blocker / "open-prs.json")  # its folder cannot be made
    assert len(book.update([found()], {URL: OPEN}.get)["items"]) == 1
    assert len(book.update([], {URL: OPEN}.get)["items"]) == 1


def test_the_oldest_entries_go_when_the_list_is_full():
    book = PrBook()
    urls = [f"https://github.com/acme/app/pull/{i}" for i in range(1, MAX_ENTRIES + 3)]
    for u in urls:
        book.update([found(u)], lambda url: OPEN)
    numbers = [p["number"] for p in book.update([], lambda url: OPEN)["items"]]
    assert numbers == list(range(3, MAX_ENTRIES + 3))
