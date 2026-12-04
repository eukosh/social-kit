"""Where Facebook Login hands the sign-in back: a localhost listener, or the landed address pasted with --no-browser."""

import contextlib
import http.server
import queue
import socket
import sys
import threading
from collections.abc import Iterator
from urllib.parse import parse_qsl, urlsplit

from ..core.errors import SkitError

PORT = 8765
PATH = "/callback"
DONE_PAGE = b"skit got the sign-in. You can close this tab and go back to the terminal."


class Listener:
    """Collects the query of each request to /callback."""

    def __init__(self) -> None:
        self.received: queue.Queue[dict[str, str]] = queue.Queue()

    def poll(self, timeout: float = 0.0) -> dict[str, str] | None:
        try:
            return self.received.get(timeout=timeout) if timeout else self.received.get_nowait()
        except queue.Empty:
            return None


@contextlib.contextmanager
def listening(port: int = PORT) -> Iterator[Listener]:
    """Serve http://localhost:`port`/callback for the block, on IPv4 and, where there is one, IPv6 loopback."""
    listener = Listener()
    handler = _handler(listener)
    servers = []
    try:
        servers.append(_Server(("127.0.0.1", port), handler))
    except OSError as e:
        raise SkitError(
            f"Port {port} on this machine is busy ({e.strerror}), and Facebook returns the sign-in there. "
            "Close what uses it, or run `skit auth login --no-browser` and paste the address back.",
            reason="port_busy",
        ) from e
    with contextlib.suppress(OSError):
        servers.append(_Server6(("::1", port), handler))
    for server in servers:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    try:
        yield listener
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def wait(listener: Listener) -> dict[str, str] | None:
    """The redirect's query once it arrives, or None as soon as the user presses Enter."""
    while True:
        if (got := listener.poll(timeout=0.2)) is not None:
            return got
        if _enter_pressed():
            return None


def parse(landed: str) -> dict[str, str]:
    """The query of an address pasted from the browser; the scheme may be missing and `#_=_` trails it."""
    text = landed.strip()
    if "://" not in text:
        text = f"http://{text}"
    return dict(parse_qsl(urlsplit(text).query))


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


class _Server6(_Server):
    address_family = socket.AF_INET6


def _handler(listener: Listener) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if url.path.rstrip("/") != PATH:
                self.send_error(404)
                return
            listener.received.put(dict(parse_qsl(url.query)))
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(DONE_PAGE)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


def _enter_pressed() -> bool:
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            if msvcrt.getwch() in "\r\n":
                return True
        return False
    import select

    if select.select([sys.stdin], [], [], 0)[0]:
        sys.stdin.readline()
        return True
    return False
