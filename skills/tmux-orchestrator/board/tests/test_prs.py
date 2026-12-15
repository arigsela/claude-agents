"""prs.py: PRs a conversation opened (its transcript's pr-link records) and their state on GitHub."""
import json
import subprocess

from board.prs import PrLink, PrLinkCache, PrStatus, PrStatusCache, checks_summary, review_summary, row_prs

URL = "https://github.com/acme/app/pull/12"
URL2 = "https://github.com/acme/app/pull/13"


def pr_link(url, number, repo="acme/app"):
    return json.dumps({"type": "pr-link", "sessionId": "s", "prNumber": number, "prRepository": repo,
                       "prUrl": url, "timestamp": "2026-12-14T00:00:00Z"}) + "\n"


def text(t):
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}}) + "\n"


def test_links_in_order_without_duplicates(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(text("hi pr-link mention") + pr_link(URL, 12) + text("x") + pr_link(URL, 12) + pr_link(URL2, 13))
    assert PrLinkCache().links(p) == [PrLink(URL, "acme/app", 12), PrLink(URL2, "acme/app", 13)]


def test_links_read_only_what_was_appended(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(pr_link(URL, 12) + '{"type": "pr-link", "prUrl": "' + URL2[:20])  # last line still being written
    cache = PrLinkCache()
    assert cache.links(p) == [PrLink(URL, "acme/app", 12)]
    with open(p, "a") as f:
        f.write(URL2[20:] + '", "prNumber": 13, "prRepository": "acme/app"}\n')
    assert cache.links(p) == [PrLink(URL, "acme/app", 12), PrLink(URL2, "acme/app", 13)]


def test_links_start_over_when_the_file_shrinks(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(pr_link(URL, 12) + pr_link(URL2, 13))
    cache = PrLinkCache()
    assert len(cache.links(p)) == 2
    p.write_text(pr_link(URL2, 13))
    assert cache.links(p) == [PrLink(URL2, "acme/app", 13)]


def test_links_refuse_anything_but_a_github_pull_url(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(pr_link("https://evil.example/acme/app/pull/1", 1) + pr_link("javascript:alert(1)", 2)
                 + pr_link("https://github.com/acme/app/pull/3?x=1", 3) + pr_link(URL, "12")
                 + pr_link(URL, 12, repo="other/repo"))
    assert PrLinkCache().links(p) == []


def test_links_missing_file(tmp_path):
    assert PrLinkCache().links(tmp_path / "nope.jsonl") == []


def test_checks_summary():
    assert checks_summary([]) == "none"
    assert checks_summary(None) == "none"
    ok = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}
    skip = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"}
    run = {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}
    bad = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}
    ctx_ok = {"__typename": "StatusContext", "state": "SUCCESS"}
    ctx_pending = {"__typename": "StatusContext", "state": "PENDING"}
    assert checks_summary([ok, skip, ctx_ok]) == "pass"
    assert checks_summary([ok, run]) == "pending"
    assert checks_summary([ok, ctx_pending]) == "pending"
    assert checks_summary([run, bad]) == "fail"
    assert checks_summary(["junk", 3]) == "none"


class FakeGh:
    def __init__(self, answers):
        self.answers = answers  # url -> (returncode, dict)
        self.calls = []

    def __call__(self, argv, **kw):
        assert kw.get("timeout") and kw["env"]["GH_PROMPT_DISABLED"] == "1"
        url = argv[3]
        self.calls.append(argv)
        rc, data = self.answers[url]
        return subprocess.CompletedProcess(argv, rc, json.dumps(data) if rc == 0 else "", "boom" if rc else "")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_status_cache_fetches_only_wanted_and_due():
    gh = FakeGh({URL: (0, {"state": "OPEN", "isDraft": False, "statusCheckRollup": []}),
                 URL2: (0, {"state": "MERGED", "isDraft": False, "statusCheckRollup": []})})
    clock = Clock()
    c = PrStatusCache(run=gh, clock=clock, ttl=120)
    assert c.get(URL) is None and c.get(URL2) is None  # nothing fetched yet; both are now wanted
    assert c.refresh_due() == 2
    assert c.get(URL) == PrStatus("OPEN", False, "none") and c.get(URL2).state == "MERGED"
    assert gh.calls[0][:3] == ["gh", "pr", "view"] and "--json" in gh.calls[0]
    clock.t += 60
    assert c.refresh_due() == 0  # fresh
    clock.t += 61
    assert c.refresh_due() == 1  # the open one again; a merged PR never changes back
    c.get(URL)  # only URL wanted in this round
    clock.t += 1000
    c.begin_round()
    c.get(URL)
    assert c.refresh_due() == 1
    assert [a[3] for a in gh.calls].count(URL2) == 1


def test_status_cache_failure_is_unknown_and_retried_later():
    gh = FakeGh({URL: (1, {})})
    clock = Clock()
    c = PrStatusCache(run=gh, clock=clock, ttl=120)
    c.get(URL)
    c.refresh_due()
    assert c.get(URL) == PrStatus("UNKNOWN", False, None)
    assert c.refresh_due() == 0
    clock.t += 121
    assert c.refresh_due() == 1


def test_status_cache_reads_the_review_decision():
    base = {"state": "OPEN", "isDraft": False, "statusCheckRollup": []}
    urls = {d: f"https://github.com/a/b/pull/{i}" for i, d in enumerate(
        ("APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED", "", "SOMETHING_NEW"))}
    gh = FakeGh({u: (0, {**base, "reviewDecision": d}) for d, u in urls.items()})
    c = PrStatusCache(run=gh, clock=Clock(), ttl=120)
    for u in urls.values():
        c.get(u)
    c.refresh_due()
    argv = gh.calls[0]
    assert "reviewDecision" in argv[argv.index("--json") + 1] and "latestReviews" in argv[argv.index("--json") + 1]
    assert "body" not in argv[argv.index("--jq") + 1] and "author" not in argv[argv.index("--jq") + 1]
    assert {d: c.get(u).review for d, u in urls.items()} == {
        "APPROVED": "approved", "CHANGES_REQUESTED": "changes", "REVIEW_REQUIRED": "required", "": None,
        "SOMETHING_NEW": None}


def test_review_summary_falls_back_to_the_latest_reviews():
    assert review_summary("", ["COMMENTED", "APPROVED"]) == "approved"
    assert review_summary(None, ["APPROVED", "CHANGES_REQUESTED"]) == "changes"
    assert review_summary("", ["COMMENTED", "DISMISSED", 3]) is None
    assert review_summary("", None) is None and review_summary("", "APPROVED") is None
    assert review_summary("REVIEW_REQUIRED", ["APPROVED"]) == "required"  # GitHub's decision wins


def test_status_cache_caps_one_round():
    answers = {f"https://github.com/a/b/pull/{i}": (0, {"state": "OPEN", "isDraft": False}) for i in range(30)}
    c = PrStatusCache(run=FakeGh(answers), clock=Clock(), ttl=120)
    for u in answers:
        c.get(u)
    assert c.refresh_due(limit=10) == 10


def test_row_prs_keeps_open_non_draft_only():
    statuses = {URL: PrStatus("OPEN", False, "pass"), URL2: PrStatus("OPEN", True, "pass"),
                "https://github.com/acme/app/pull/14": PrStatus("MERGED", False, "pass"),
                "https://github.com/acme/app/pull/15": PrStatus("UNKNOWN", False, None)}
    links = [PrLink(u, "acme/app", int(u.rsplit("/", 1)[1])) for u in
             (URL, URL2, "https://github.com/acme/app/pull/14", "https://github.com/acme/app/pull/15",
              "https://github.com/acme/app/pull/16")]
    out = row_prs(links, statuses.get)
    assert out == [
        {"url": URL, "repo": "acme/app", "number": 12, "state": "ready", "checks": "pass"},
    ]
