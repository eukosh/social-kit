import contextlib
import os
import sys
import webbrowser
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from social_kit.core import downloads, media, updates
from social_kit.core.media import tunnel
from social_kit.meta import callback, containers, graph

from .fakes import FakeGraph, write_app


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Never read the developer's real logins or app credentials."""
    for name in [*os.environ]:
        if name.startswith("SKIT_"):
            monkeypatch.delenv(name)
    config_dir = tmp_path / "config"
    monkeypatch.setenv("SKIT_CONFIG_DIR", str(config_dir))
    # The update check stays quiet and off PyPI; tests of it turn it back on.
    monkeypatch.setenv("CI", "1")
    monkeypatch.setattr(updates, "STATE_FILE", tmp_path / "cache" / "update-check.json")
    monkeypatch.setattr(updates, "_client", _no_web)
    monkeypatch.setattr(media, "_client", _no_web)
    monkeypatch.setattr(downloads, "_client", _no_web)
    monkeypatch.setattr(tunnel, "_client", _no_web)
    monkeypatch.setattr(tunnel, "_find", _no_cloudflared)
    # Run with -s at a terminal, a command would open the real browser; the browser fixture records instead.
    monkeypatch.setattr(webbrowser, "open", lambda url, *args, **kwargs: False)
    return config_dir


def _no_cloudflared() -> str:
    raise AssertionError("a test reached for the real cloudflared; use the fake_cloudflared fixture")


def _no_web() -> httpx.Client:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"a test reached for {request.url}")

    return httpx.Client(transport=httpx.MockTransport(refuse))


@pytest.fixture(autouse=True)
def fake_graph(monkeypatch) -> FakeGraph:
    """Every Graph call lands here; nothing reaches Meta."""
    fake = FakeGraph()
    client = httpx.Client(transport=httpx.MockTransport(fake.handle))
    monkeypatch.setattr(graph, "_client", lambda: client)
    monkeypatch.setattr(graph, "RETRY_DELAYS", (0.0, 0.0))
    return fake


@pytest.fixture
def clock(monkeypatch) -> list[float]:
    """Polling for Meta's processing on a fake clock; returns the waits slept."""
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(containers, "_now", lambda: now[0])
    monkeypatch.setattr(containers, "_sleep", sleep)
    return slept


@pytest.fixture
def config_dir(isolated_env):
    write_app(isolated_env)
    return isolated_env


@pytest.fixture
def at_terminal(monkeypatch) -> list[str]:
    """stdin and stderr are TTYs; the returned list feeds prompts and hidden prompts in order."""
    answers: list[str] = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))
    monkeypatch.setattr("getpass.getpass", lambda prompt="", stream=None: answers.pop(0))
    return answers


@dataclass
class Browser:
    """Stands in for the user's browser and the localhost listener: each wait gives the next outcome
    (a callback query, or None for Enter on the waiting prompt)."""

    outcomes: list[dict | None] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)

    def query(self, index: int = -1) -> dict[str, list[str]]:
        return parse_qs(urlsplit(self.opened[index]).query)


@pytest.fixture
def browser(monkeypatch) -> Browser:
    fake = Browser()
    monkeypatch.setattr("secrets.token_urlsafe", lambda nbytes=None: "STATE")
    monkeypatch.setattr(webbrowser, "open", lambda url, *args, **kwargs: fake.opened.append(url) or True)
    monkeypatch.setattr(callback, "listening", lambda port=callback.PORT: contextlib.nullcontext(None))
    monkeypatch.setattr(callback, "wait", lambda listener: fake.outcomes.pop(0))
    return fake


@pytest.fixture
def registry(monkeypatch) -> list:
    """A throwaway copy of the operation registry, so a test can register operations of its own."""
    from social_kit import surface
    from social_kit.core import operation

    copy = [*operation.OPERATIONS]
    monkeypatch.setattr(operation, "OPERATIONS", copy)
    monkeypatch.setattr(surface, "OPERATIONS", copy)
    return copy
