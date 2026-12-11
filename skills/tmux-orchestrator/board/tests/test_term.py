"""TmuxClient: a real `tmux attach` in a pty, on a private tmux server only."""
import asyncio

import pytest

from board import term as termmod
from board.term import TermError, TmuxClient


def clients(t) -> dict[str, dict[str, str]]:
    out = t.run("list-clients", "-F", "#{client_tty}\t#{client_session}\t#{client_width}\t#{client_height}"
                "\t#{client_termname}")
    res = {}
    for line in out.splitlines():
        tty, session, w, h, term = line.split("\t")
        res[tty] = {"session": session, "width": w, "height": h, "term": term}
    return res


def session_names(t) -> set[str]:
    return set(t.run("list-sessions", "-F", "#{session_name}").split())


async def until(pred, timeout: float = 3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        value = pred()
        if value:
            return value
        if loop.time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


async def read_until(c: TmuxClient, needle: bytes, timeout: float = 3.0) -> bytes:
    acc = b""
    async def go():
        nonlocal acc
        while needle not in acc:
            data = await c.read()
            assert data, "client exited before the text arrived"
            acc += data
    await asyncio.wait_for(go(), timeout)
    return acc


@pytest.fixture
def two(isolated_tmux):
    """s1: one pane running cat. s2: window 0 pane A (cat), window 1 pane B (cat, active). No session t."""
    t = isolated_tmux
    t.run("new-session", "-d", "-s", "s1", "-x", "100", "-y", "30", "cat")
    t.run("new-session", "-d", "-s", "s2", "-x", "100", "-y", "30", "cat")
    t.run("new-window", "-t", "s2", "cat")
    t.run("kill-session", "-t", "t")
    t.s1 = t.run("display", "-p", "-t", "s1:0.0", "#{pane_id}").strip()
    t.s2a = t.run("display", "-p", "-t", "s2:0.0", "#{pane_id}").strip()
    t.s2b = t.run("display", "-p", "-t", "s2:1.0", "#{pane_id}").strip()
    return t


@pytest.fixture
async def make(two):
    made = []

    def factory() -> TmuxClient:
        c = TmuxClient()
        made.append(c)
        return c

    yield factory
    for c in made:
        await c.close()


@pytest.fixture
def calls(monkeypatch):
    """Records every tmux command TmuxClient runs (args only), then runs it."""
    seen = []
    real = termmod.run_tmux

    async def spy(*args, **kw):
        seen.append(args)
        return await real(*args, **kw)

    monkeypatch.setattr(termmod, "run_tmux", spy)
    return seen


async def test_attach_and_type_reaches_pane(two, make):
    c = make()
    await c.start("s1", 100, 30)
    assert c.tty.startswith("/dev/")
    assert clients(two)[c.tty]["session"] == "s1"
    await read_until(c, b"\x1b")  # tmux drew the screen
    c.write(b"hi\r")
    await until(lambda: "hi" in two.run("capture-pane", "-p", "-t", two.s1))


async def test_child_env_drops_tmux_vars_and_sets_term(two, make, monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/elsewhere,1,0")  # tmux refuses to nest while TMUX is set
    monkeypatch.setenv("TMUX_PANE", "%0")
    monkeypatch.setenv("TERM", "dumb")
    c = make()
    await c.start("s1", 100, 30)
    assert clients(two)[c.tty]["term"] == "xterm-256color"


async def test_show_switches_to_other_session_pane(two, make, calls):
    c, ghostty = make(), make()  # ghostty stands in for another client attached to s1
    await c.start("s1", 100, 30)
    await ghostty.start("s1", 100, 30)
    await c.show(two.s2a)
    cl = clients(two)
    assert cl[c.tty]["session"] == "s2"
    assert cl[ghostty.tty]["session"] == "s1"  # only the board's own client moved
    assert two.run("display", "-p", "-t", "s2", "#{window_index} #{pane_id}").strip() == f"0 {two.s2a}"
    assert ("switch-client", "-c", c.tty, "-t", "=s2") in calls
    assert ("select-window", "-t", two.s2a) in calls
    assert ("select-pane", "-t", two.s2a) in calls
    switches = [a for a in calls if a[0] in ("switch-client", "detach-client")]
    assert all(a[1] in ("-c", "-t") and a[2] == c.tty for a in switches)


async def test_show_rejects_bad_or_missing_pane(two, make, calls):
    c = make()
    await c.start("s1", 100, 30)
    for bad in ("s2", "%1; kill-server", ""):
        with pytest.raises(TermError):
            await c.show(bad)
    with pytest.raises(TermError):
        await c.show("%999")
    assert not any(a[0] == "switch-client" for a in calls)
    assert clients(two)[c.tty]["session"] == "s1"


async def test_resize_changes_client_size(two, make):
    c = make()
    await c.start("s1", 90, 25)
    assert (clients(two)[c.tty]["width"], clients(two)[c.tty]["height"]) == ("90", "25")
    c.resize(120, 40)
    await until(lambda: (clients(two)[c.tty]["width"], clients(two)[c.tty]["height"]) == ("120", "40"))


async def test_two_clients_independent(two, make):
    a, b = make(), make()
    await a.start("s1", 100, 30)
    await b.start("s1", 100, 30)
    assert a.tty != b.tty and {a.tty, b.tty} <= set(clients(two))
    await a.close()
    assert a.tty not in clients(two) and b.tty in clients(two)
    assert await asyncio.wait_for(a.read(), 1) == b""
    b.write(b"again\r")
    await read_until(b, b"again")
    assert b.alive


async def test_close_detaches_without_killing_session(two, make, calls):
    c = make()
    await c.start("s1", 100, 30)
    tty = c.tty
    await c.close()
    assert ("detach-client", "-t", tty) in calls
    assert tty not in clients(two)
    assert "s1" in session_names(two)
    assert two.run("display", "-p", "-t", two.s1, "#{pane_current_command}").strip() == "cat"
    assert not c.alive
    assert await asyncio.wait_for(c.read(), 1) == b""
    await c.close()  # twice is fine


async def test_no_grouped_sessions_created(two, make):
    a, b = make(), make()
    await a.start("s1", 100, 30)
    await b.start("s2", 100, 30)
    await a.show(two.s2b)
    await b.show(two.s1)
    assert session_names(two) == {"s1", "s2"}
    await a.close()
    await b.close()
    assert session_names(two) == {"s1", "s2"}


async def test_read_returns_empty_once_client_exits(two, make):
    c = make()
    await c.start("s1", 100, 30)
    two.run("detach-client", "-t", c.tty)  # the client goes away from tmux's side

    async def drain():
        while await c.read():
            pass
    await asyncio.wait_for(drain(), 3)
    await until(lambda: not c.alive)


async def test_start_unknown_session_raises(two, make):
    c = make()
    with pytest.raises(TermError):
        await c.start("nope", 100, 30)
    assert not c.alive
    assert clients(two) == {}


async def test_output_buffer_is_bounded(two, make, monkeypatch):
    monkeypatch.setattr(termmod, "MAX_BUFFER", 4096)
    c = make()
    await c.start("s1", 100, 30)
    for _ in range(200):  # far more screen output than the buffer holds, and nobody reads
        c.write(b"x" * 90 + b"\r")
    await until(lambda: c._paused)
    assert c._size <= 4096 + termmod.READ_CHUNK
    assert await asyncio.wait_for(c.read(), 1)  # reading resumes the reader
    assert not c._paused
