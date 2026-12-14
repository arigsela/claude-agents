"""Shared fixtures: a fake tmux on PATH, and private real tmux servers. Never touches the user's tmux."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
FAKEBIN = TESTS / "fakebin"
SCRIPTS = TESTS.parents[1] / "scripts"


@pytest.fixture
def fake_tmux(monkeypatch, tmp_path):
    """tests/fakebin first on PATH; each test gets its own FAKE_TMUX_DIR (returned)."""
    d = tmp_path / "fake-tmux"
    d.mkdir()
    monkeypatch.setenv("PATH", f"{FAKEBIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_TMUX_DIR", str(d))
    return d


class Tmux:
    def __init__(self, tmpdir: str):
        self.tmpdir = tmpdir
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env["TMUX_TMPDIR"] = tmpdir

    def run(self, *args: str) -> str:
        r = subprocess.run(["tmux", *args], env=self.env, capture_output=True, text=True)
        return r.stdout

    def kill(self) -> None:
        subprocess.run(["tmux", "kill-server"], env=self.env, capture_output=True)
        shutil.rmtree(self.tmpdir, ignore_errors=True)


def _make(monkeypatch, start: bool):
    tmpdir = tempfile.mkdtemp(prefix="bt", dir="/tmp")  # short: macOS caps socket paths at 104 bytes
    monkeypatch.setenv("TMUX_TMPDIR", tmpdir)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    t = Tmux(tmpdir)
    if start:
        t.run("new-session", "-d", "-s", "t", "-x", "100", "-y", "30")
    return t


@pytest.fixture
def isolated_tmux(monkeypatch):
    t = _make(monkeypatch, True)
    yield t
    t.kill()


@pytest.fixture
def isolated_tmux_empty(monkeypatch):
    t = _make(monkeypatch, False)
    yield t
    t.kill()
