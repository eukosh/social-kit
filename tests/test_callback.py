"""The localhost listener Facebook redirects to, and the landed address pasted with --no-browser."""

import socket

import httpx
import pytest

from social_kit.core.errors import SkitError
from social_kit.meta import callback


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_listener_hands_over_the_callback_query_and_thanks_the_browser():
    port = free_port()
    with callback.listening(port) as listener:
        page = httpx.get(f"http://localhost:{port}/callback?code=AQD123&state=STATE#_=_")

        assert listener.poll(timeout=2) == {"code": "AQD123", "state": "STATE"}
    assert page.status_code == 200
    assert "back to the terminal" in page.text


def test_other_paths_are_ignored():
    port = free_port()
    with callback.listening(port) as listener:
        assert httpx.get(f"http://localhost:{port}/favicon.ico").status_code == 404

        assert listener.poll(timeout=0.1) is None


def test_a_busy_port_says_to_use_no_browser():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]

        with pytest.raises(SkitError, match="--no-browser"), callback.listening(port):
            pass


@pytest.mark.parametrize(
    "landed",
    [
        "http://localhost:8765/callback?code=AQD123&state=STATE#_=_",
        "  localhost:8765/callback?state=STATE&code=AQD123  ",
    ],
)
def test_a_pasted_landed_address_gives_its_query(landed):
    assert callback.parse(landed) == {"code": "AQD123", "state": "STATE"}
