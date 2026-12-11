"""One real `tmux attach` client in a pseudo-terminal, read and written without blocking the event loop."""
import asyncio
import fcntl
import os
import re
import signal
import struct
import termios
from contextlib import suppress

PANE_RE = re.compile(r"%\d+")
READ_CHUNK = 65536
MAX_BUFFER = 256 * 1024     # unread terminal output; reading pauses above this until read() drains it
MAX_INPUT = 1024 * 1024     # unwritten keyboard/paste input; more than this is dropped
ATTACH_TIMEOUT = 5.0
DETACH_TIMEOUT = 2.0


class TermError(Exception):
    """The tmux client could not start, or could not show a pane."""


def tmux_env() -> dict[str, str]:
    """The current environment without TMUX and TMUX_PANE (tmux refuses to nest), with a 256-colour TERM."""
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    env["TERM"] = "xterm-256color"
    return env


async def run_tmux(*args: str, timeout: float = 5.0) -> tuple[int, str]:
    """Run one tmux command; (exit code, stdout). Never raises for tmux's own failures."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "tmux", *args, env=tmux_env(), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return 127, ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, ""
    return proc.returncode or 0, out.decode(errors="replace")


def _set_size(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class TmuxClient:
    """A tmux client of its own: `tmux attach` in a pty, moved between panes with switch-client on its own tty."""

    def __init__(self) -> None:
        self.tty = ""
        self._master: int | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._chunks: list[bytes] = []
        self._size = 0
        self._paused = False
        self._eof = False
        self._ready = asyncio.Event()
        self._pending = bytearray()
        self._writing = False
        self._closer: asyncio.Future | None = None

    @property
    def alive(self) -> bool:
        return (self._proc is not None and self._proc.returncode is None and not self._eof
                and self._closer is None)

    async def start(self, session: str, cols: int, rows: int) -> None:
        if self._proc is not None:
            raise TermError("already started")
        master, slave = os.openpty()
        try:
            _set_size(slave, cols, rows)
            self.tty = os.ttyname(slave)
            # A new session, so the pty is no controlling terminal: resize() signals the client itself.
            self._proc = await asyncio.create_subprocess_exec(
                "tmux", "attach", "-t", f"={session}", stdin=slave, stdout=slave, stderr=slave,
                env=tmux_env(), start_new_session=True)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self._master = master
        os.set_blocking(master, False)
        asyncio.get_running_loop().add_reader(master, self._on_readable)
        try:
            await self._wait_attached()
        except BaseException:
            await self.close()
            raise

    async def _wait_attached(self) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + ATTACH_TIMEOUT
        while True:
            _, out = await run_tmux("list-clients", "-F", "#{client_tty}")
            if self.tty in out.split("\n"):
                return
            if self._proc.returncode is not None or self._eof:
                raise TermError("tmux attach exited")
            if loop.time() > end:
                raise TermError("tmux attach timed out")
            await asyncio.sleep(0.02)

    def _on_readable(self) -> None:
        try:
            data = os.read(self._master, READ_CHUNK)
        except BlockingIOError:
            return
        except OSError:  # EIO: every slave fd is closed
            data = b""
        loop = asyncio.get_running_loop()
        if not data:
            self._eof = True
            loop.remove_reader(self._master)
        else:
            self._chunks.append(data)
            self._size += len(data)
            if self._size >= MAX_BUFFER:  # nobody is reading: leave the rest in the pty and in tmux
                self._paused = True
                loop.remove_reader(self._master)
        self._ready.set()

    async def read(self) -> bytes:
        """Terminal output gathered since the last call; b"" once the client has exited."""
        while not self._chunks and not self._eof:
            self._ready.clear()
            await self._ready.wait()
        data = b"".join(self._chunks)
        self._chunks.clear()
        self._size = 0
        if self._paused and not self._eof and self._master is not None:
            self._paused = False
            asyncio.get_running_loop().add_reader(self._master, self._on_readable)
        return data

    def write(self, data: bytes) -> None:
        if not self.alive or len(self._pending) + len(data) > MAX_INPUT:
            return
        self._pending += data
        self._flush()

    def _flush(self) -> None:
        loop = asyncio.get_running_loop()
        while self._pending and self._master is not None:
            try:
                n = os.write(self._master, self._pending)
            except BlockingIOError:
                if not self._writing:
                    self._writing = True
                    loop.add_writer(self._master, self._flush)
                return
            except OSError:
                self._pending.clear()
                break
            del self._pending[:n]
        if self._writing:
            self._writing = False
            if self._master is not None:
                loop.remove_writer(self._master)

    def resize(self, cols: int, rows: int) -> None:
        if self._master is None:
            return
        _set_size(self._master, cols, rows)
        if self._proc is not None and self._proc.returncode is None:
            with suppress(ProcessLookupError):
                self._proc.send_signal(signal.SIGWINCH)

    async def show(self, pane: str) -> None:
        """Move this client to the pane's session, then make that pane's window and the pane active."""
        if not isinstance(pane, str) or not PANE_RE.fullmatch(pane):
            raise TermError("bad pane id")
        if not self.alive:
            raise TermError("client not running")
        rc, out = await run_tmux("display", "-p", "-t", pane, "#{session_name}")
        session = out.strip()
        if rc != 0 or not session:  # tmux 3.8 prints nothing and exits 0 for a missing pane
            raise TermError("pane not found")
        for args in (("switch-client", "-c", self.tty, "-t", f"={session}"),
                     ("select-window", "-t", pane),
                     ("select-pane", "-t", pane)):
            rc, _ = await run_tmux(*args)
            if rc != 0:
                raise TermError(f"tmux {args[0]} failed")

    async def close(self) -> None:
        """Detach this client only, reap it and close the pty. Safe to call more than once."""
        if self._closer is None:
            self._closer = asyncio.ensure_future(self._close())
        await asyncio.shield(self._closer)

    async def _close(self) -> None:
        proc = self._proc
        if proc is not None:
            if proc.returncode is None and self.tty:
                await run_tmux("detach-client", "-t", self.tty)
            try:
                await asyncio.wait_for(proc.wait(), DETACH_TIMEOUT)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        if self._master is not None:
            loop = asyncio.get_running_loop()
            loop.remove_reader(self._master)
            loop.remove_writer(self._master)
            os.close(self._master)
            self._master = None
        self._pending.clear()
        self._chunks.clear()  # closed on purpose: unread output has nobody to go to
        self._size = 0
        self._eof = True
        self._ready.set()
