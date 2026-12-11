import stat

from board.auth import authed, host_ok, load_or_create_token, origin_ok, token_matches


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
    assert host_ok(Req({"Host": "127.0.0.1:5"}), 5)
    assert not host_ok(Req({"Host": "localhost:5"}), 5)
    assert not host_ok(Req({"Host": "127.0.0.1:6"}), 5)
    assert not host_ok(Req(), 5)
    assert origin_ok(Req({"Origin": "http://127.0.0.1:5"}), 5)
    assert not origin_ok(Req({"Origin": "http://127.0.0.1:5.evil.com"}), 5)
    assert not origin_ok(Req(), 5)


def test_authed_cookie_bearer_and_empty():
    assert authed(Req(cookies={"board_auth": "tok"}), "tok")
    assert authed(Req({"Authorization": "Bearer tok"}), "tok")
    assert not authed(Req(cookies={"board_auth": ""}), "tok")
    assert not authed(Req(), "tok")
    assert not authed(Req({"Authorization": "Bearer "}), "tok")
    assert not token_matches("tök", "tok")  # non-ASCII must not raise
