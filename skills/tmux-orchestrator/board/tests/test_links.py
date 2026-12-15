"""links.py: which Chrome profile opens a pull request link, by the repository's owner."""
import json
import subprocess

import pytest

from board.links import LinkError, chrome_args, link_rules, open_link

URL = "https://github.com/Acme/app/pull/12"


def write(tmp_path, data):
    d = tmp_path / ".claude" / "board"
    d.mkdir(parents=True, exist_ok=True)
    (d / "links.json").write_text(data if isinstance(data, str) else json.dumps(data))


def test_rules_read_owners_in_lower_case_and_skip_bad_entries(tmp_path, monkeypatch):
    monkeypatch.delenv("BOARD_STATE_DIR", raising=False)
    assert link_rules(tmp_path) == {}
    write(tmp_path, "not json")
    assert link_rules(tmp_path) == {}
    write(tmp_path, {"owner": "acme"})
    assert link_rules(tmp_path) == {}
    write(tmp_path, [
        {"owner": "Acme", "chrome_profile": "Profile 2"},
        {"owner": "acme", "chrome_profile": "Default"},              # the first entry for an owner wins
        {"owner": "other-org", "chrome_profile": "dev@example.com"},
        {"owner": "a/b", "chrome_profile": "Default"},
        {"owner": "x", "chrome_profile": "--user-data-dir=/tmp/x"},
        {"owner": "y", "chrome_profile": "Profile 2 --incognito=1"},
        {"owner": "z", "chrome_profile": ""},
        {"owner": "w"}, "junk", {"owner": 3, "chrome_profile": "Default"},
    ])
    assert link_rules(tmp_path) == {"acme": "Profile 2", "other-org": "dev@example.com"}


def test_chrome_args_pick_the_profile_by_folder_or_email():
    assert chrome_args(URL, {"acme": "Profile 2"}) == [
        "open", "-na", "Google Chrome", "--args", "--profile-directory=Profile 2", URL]
    assert chrome_args(URL, {"acme": "dev@example.com"})[4] == "--profile-email=dev@example.com"


@pytest.mark.parametrize("url", [
    None, 7, "", "https://github.com/acme/app", "https://github.com/acme/app/pull/12/files",
    "https://evil.example/acme/app/pull/12", "http://github.com/acme/app/pull/12",
    "https://github.com/acme/app/pull/12 --incognito", "--profile-directory=Default",
    "file:///etc/passwd", "https://github.com/acme/app/pull/12\nhttps://evil.example/",
])
def test_only_a_pull_request_url_is_handed_to_chrome(url):
    with pytest.raises(LinkError, match="Not a GitHub pull request link"):
        chrome_args(url, {"acme": "Default"})


def test_an_owner_without_a_rule_is_refused():
    with pytest.raises(LinkError, match="No Chrome profile is set"):
        chrome_args(URL, {"other": "Default"})


def test_open_link_runs_open_and_reports_failures(tmp_path, monkeypatch):
    monkeypatch.delenv("BOARD_STATE_DIR", raising=False)
    write(tmp_path, [{"owner": "acme", "chrome_profile": "Profile 2"}])
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        assert kw["timeout"] and "shell" not in kw
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert open_link(URL, tmp_path, run=run).startswith("Opened")
    assert calls == [["open", "-na", "Google Chrome", "--args", "--profile-directory=Profile 2", URL]]

    def fails(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, "", "secret detail")

    def raises(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 10)

    for bad in (fails, raises):
        with pytest.raises(LinkError, match="^Chrome did not open the link$"):
            open_link(URL, tmp_path, run=bad)
    with pytest.raises(LinkError):
        open_link("https://github.com/nobody/app/pull/1", tmp_path, run=run)
    assert len(calls) == 1
