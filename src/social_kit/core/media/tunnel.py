"""Local files as public URLs for one command, through a Cloudflare Quick Tunnel (ADR 0006).

A server on 127.0.0.1 serves exactly the command's files at `/<128-bit token>/<n>.<ext>`; `cloudflared`
exposes it under a random trycloudflare.com hostname. Started only when a command has a local file,
and closed when the command is done with it, fails or is interrupted.
"""

import collections
import contextlib
import http.server
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import IO, Self

import httpx

from .. import cloudflared, notices
from ..errors import NetworkError, SkitError
from . import Media

BUDGET_SECONDS = 30.0
"""From spawning cloudflared to a hostname that resolves."""
DOH_URL = "https://cloudflare-dns.com/dns-query"
REGISTERED = "Registered tunnel connection"
CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "m4v": "video/x-m4v",
}
_POLL_SECONDS = 0.25
_STOP_SECONDS = 5.0


class Tunnel:
    """Use as a context manager; `urls` starts the tunnel the first time it is given a local file."""

    def __init__(self) -> None:
        self._items: dict[str, Media] = {}
        """Each local file by the path it is served at."""
        self._served: set[str] = set()
        self._base: str | None = None
        self._server: http.server.ThreadingHTTPServer | None = None
        self._process: subprocess.Popen | None = None
        self._config: Path | None = None
        self._log: collections.deque[str] = collections.deque(maxlen=20)
        self._registered = threading.Event()
        self._reader: threading.Thread | None = None
        self._signals: dict[int, object] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None):
        self.close()

    def urls(self, items: list[Media]) -> list[str]:
        """A URL Meta can fetch for each item: URLs as given, local files on the tunnel. Call it once."""
        if self._items:
            raise RuntimeError("one call per tunnel")
        token = secrets.token_hex(16)
        local = [item for item in items if item.path is not None]
        self._items = {f"/{token}/{n}.{item.ext}": item for n, item in enumerate(local)}
        if local:
            self._start()
        at = {id(item): path for path, item in self._items.items()}
        return [item.url if item.url is not None else f"{self._base}{at[id(item)]}" for item in items]

    def alive(self) -> bool:
        return self._process is None or self._process.poll() is None

    def check(self) -> None:
        """Raise `tunnel_failed` when the tunnel has died."""
        if not self.alive():
            if self._reader is not None:
                self._reader.join(1)  # for cloudflared's last words
            raise _failed(f"The temporary tunnel closed unexpectedly ({self._last_line()}).")

    def lost(self, url: str) -> bool:
        """Whether a failed fetch of `url` is the tunnel's fault: it died, or never served that file."""
        if self._base is None or not url.startswith(f"{self._base}/"):
            return False
        return not self.alive() or url.removeprefix(self._base) not in self._served

    def failure(self, error: SkitError) -> NetworkError:
        """Meta's failure to fetch a file (`error`) put down to the tunnel, once `lost` says it is to blame."""
        what = "closed" if not self.alive() else "never delivered the file"
        details = {key: value for key, value in error.details.items() if key not in ("reason", "final")}
        return _failed(f"The temporary tunnel {what} before Meta fetched it.", meta_said=str(error), **details)

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            _stop(process)
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._config is not None:
            self._config.unlink(missing_ok=True)
            self._config = None
        for number, handler in self._signals.items():
            signal.signal(number, handler)  # type: ignore[arg-type]
        self._signals = {}

    def _start(self) -> None:
        executable = _find()
        if executable is None:
            line = cloudflared.install_line()
            raise SkitError(
                f"Local files reach Meta through a temporary Cloudflare tunnel, which needs cloudflared. "
                f"Install it ({line}), or pass a URL you host.",
                reason="tunnel_unavailable",
                details={"install": line},
            )
        count = len(self._items)
        notices.progress(
            "tunnel_opening",
            f"Exposing {count} file{'s' if count != 1 else ''} through a temporary tunnel.",
            files=count,
        )
        self._catch_signals()
        deadline = time.monotonic() + BUDGET_SECONDS
        self._server = _serve({path: item.path for path, item in self._items.items() if item.path}, self._served)
        origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        handle, name = tempfile.mkstemp(prefix="skit-cloudflared-", suffix=".yml")
        os.close(handle)
        # Empty, so a user's own config (its ingress rules would override --url) is never read.
        self._config = Path(name)
        metrics = f"127.0.0.1:{_free_port()}"
        self._process = _spawn(
            [executable, "tunnel", "--no-autoupdate", "--config", name, "--metrics", metrics, "--url", origin]
        )
        self._reader = threading.Thread(target=self._read_log, args=(self._process.stderr,), daemon=True)
        self._reader.start()
        while not self._registered.wait(_POLL_SECONDS):
            self._give_up_if(deadline)
        hostname = self._hostname(metrics, deadline)
        while not _resolves(hostname):
            self._give_up_if(deadline)
            time.sleep(_POLL_SECONDS)
        self._base = f"https://{hostname}"

    def _hostname(self, metrics: str, deadline: float) -> str:
        """From cloudflared's metrics server, not its log."""
        while True:
            with contextlib.suppress(httpx.HTTPError, ValueError, AttributeError):
                response = httpx.get(f"http://{metrics}/quicktunnel", timeout=2, trust_env=False)
                if hostname := response.json().get("hostname"):
                    return hostname
            self._give_up_if(deadline)
            time.sleep(_POLL_SECONDS)

    def _give_up_if(self, deadline: float) -> None:
        self.check()
        if time.monotonic() > deadline:
            raise _failed(f"The temporary tunnel didn't come up within {BUDGET_SECONDS:g} s ({self._last_line()}).")

    def _read_log(self, stream: IO[bytes]) -> None:
        # Drained to the end, so cloudflared never blocks on a full pipe.
        for raw in stream:
            line = raw.decode(errors="replace").strip()
            self._log.append(line)
            if REGISTERED in line:
                self._registered.set()

    def _last_line(self) -> str:
        return f"cloudflared said: {self._log[-1]}" if self._log else "cloudflared said nothing"

    def _catch_signals(self) -> None:
        """Termination raises KeyboardInterrupt like Ctrl-C does, so the tunnel still closes."""
        if threading.current_thread() is not threading.main_thread():
            return
        for name in ("SIGTERM", "SIGHUP"):
            if (number := getattr(signal, name, None)) is not None:
                self._signals[number] = signal.signal(number, _interrupt)


def _failed(what: str, **details: object) -> NetworkError:
    return NetworkError(
        f"{what} Nothing was published; rerun, or pass a URL you host.", reason="tunnel_failed", details=details
    )


def _interrupt(number: int, frame: object) -> None:
    raise KeyboardInterrupt


def _find() -> str | None:
    return shutil.which("cloudflared")


def _spawn(argv: list[str]) -> subprocess.Popen:
    """In its own process group, so a terminal's Ctrl-C reaches skit and skit stops it."""
    group: dict = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **group)


def _stop(process: subprocess.Popen) -> None:
    """Kill the whole process group and reap it."""
    if sys.platform == "win32":
        process.kill()
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(_STOP_SECONDS)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    process.wait()
    if process.stderr is not None:
        process.stderr.close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _resolves(hostname: str) -> bool:
    """Looked up over DNS over HTTPS, as local resolvers cache a too-early miss."""
    try:
        with _client() as client:
            response = client.get(
                DOH_URL, params={"name": hostname, "type": "A"}, headers={"accept": "application/dns-json"}
            )
        answer = response.json()
    except (httpx.HTTPError, ValueError):
        return False
    return isinstance(answer, dict) and answer.get("Status") == 0 and bool(answer.get("Answer"))


def _client() -> httpx.Client:
    return httpx.Client(timeout=5)


def _serve(files: dict[str, Path], served: set[str]) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._answer(body=True)

        def do_HEAD(self) -> None:
            self._answer(body=False)

        def _answer(self, *, body: bool) -> None:
            path = files.get(self.path)
            if path is None:
                self.send_error(404)
                return
            try:
                file = path.open("rb")
            except OSError:
                self.send_error(404)
                return
            with file:
                self.send_response(200)
                self.send_header("Content-Type", CONTENT_TYPES[self.path.rpartition(".")[2]])
                self.send_header("Content-Length", str(os.fstat(file.fileno()).st_size))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if body:
                    shutil.copyfileobj(file, self.wfile)
                    served.add(self.path)

        def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
            """404 for anything but a served file, whatever the method or request; nothing cached."""
            self.send_response(404)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
