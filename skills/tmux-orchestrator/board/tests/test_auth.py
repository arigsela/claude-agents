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
