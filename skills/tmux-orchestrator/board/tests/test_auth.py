import stat

from board.auth import authed, host_kind, load_or_create_token, origin_ok, token_matches


class Req:
    def __init__(self, headers=None, cookies=None):
        self.headers = headers or {}
        self.cookies = cookies or {}


def test_token_created_0600_and_reused(tmp_path):
    t = load_or_create_token(tmp_path / "state")
    assert len(t) >= 40
    mode = stat.S_IMODE((tmp_path / "state" / "token").stat().st_mode)
    assert mode == 0o600
    assert load_or_create_token(tmp_path / "state") == t


def test_host_and_origin_exact():
    """board.localhost:<port> is the page, 127.0.0.1:<port> is board.sh's; nothing else."""
    assert host_kind(Req({"Host": "board.localhost:5"}), 5) == "page"
    assert host_kind(Req({"Host": "127.0.0.1:5"}), 5) == "api"
    for host in ("localhost:5", "127.0.0.1:6", "board.localhost:6", "board.localhost", "evil.localhost:5",
                 "BOARD.localhost:5", "[::1]:5", ""):
        assert host_kind(Req({"Host": host}), 5) is None, host
    assert host_kind(Req(), 5) is None
    assert origin_ok(Req({"Origin": "http://board.localhost:5"}), 5)
    for origin in ("http://127.0.0.1:5", "http://board.localhost:5.evil.com", "http://board.localhost:6",
                   "https://board.localhost:5"):
        assert not origin_ok(Req({"Origin": origin}), 5), origin
    assert not origin_ok(Req(), 5)


PAGE = {"Host": "board.localhost:5"}
API = {"Host": "127.0.0.1:5"}


def test_authed_cookie_on_page_bearer_on_api_only():
    assert authed(Req(PAGE, cookies={"board_auth": "tok"}), "tok", 5)
    assert not authed(Req(API, cookies={"board_auth": "tok"}), "tok", 5)  # cookies reach every 127.0.0.1 port
    assert authed(Req({**API, "Authorization": "Bearer tok"}), "tok", 5)
    assert not authed(Req({**PAGE, "Authorization": "Bearer tok"}), "tok", 5)
    assert not authed(Req({"Host": "evil:5", "Authorization": "Bearer tok"}, {"board_auth": "tok"}), "tok", 5)
    assert not authed(Req(PAGE, cookies={"board_auth": ""}), "tok", 5)
    assert not authed(Req(PAGE), "tok", 5)
    assert not authed(Req({**API, "Authorization": "Bearer "}), "tok", 5)
    assert not token_matches("tök", "tok")  # non-ASCII must not raise


def test_reused_token_file_chmodded_to_0600(tmp_path):
    d = tmp_path / "state"
    d.mkdir()
    (d / "token").write_text("existing-token\n")
    (d / "token").chmod(0o644)
    assert load_or_create_token(d) == "existing-token"
    assert stat.S_IMODE((d / "token").stat().st_mode) == 0o600


def test_token_created_exclusively_no_widened_window(tmp_path, monkeypatch):
    import os
    seen = []
    real = os.open

    def spy(path, flags, mode=0o777, **kw):
        seen.append((str(path), flags, mode))
        return real(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", spy)
    load_or_create_token(tmp_path / "state")
    mine = [x for x in seen if x[0].endswith("token")]
    assert mine and mine[0][1] & os.O_EXCL and mine[0][2] == 0o600


def test_concurrent_creators_agree(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        results = set(ex.map(lambda _: load_or_create_token(tmp_path / "s"), range(16)))
    assert len(results) == 1
