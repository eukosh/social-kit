"""Whether a newer social-kit is on PyPI, and upgrading to it.

Notices read only the cache, which `refresh_in_background` renews daily, so no command waits on PyPI.
"""

import contextlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib.metadata import PackageNotFoundError, distribution, version
from typing import Literal

import httpx
from platformdirs import user_cache_path
from pydantic import BaseModel, Field

from .errors import NetworkError, SkitError

PACKAGE = "social-kit"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
CHANGELOG_URL = "https://github.com/eukosh/social-kit/blob/main/CHANGELOG.md"
CHECK_EVERY = timedelta(days=1)
STATE_FILE = user_cache_path(PACKAGE) / "update-check.json"
_TIMEOUT_SECONDS = 5
_RETRY_AFTER = timedelta(hours=1)
_REINSTALL = {"uv_tool": f"uv tool install {PACKAGE}@latest", "pipx": f"pipx install --force {PACKAGE}"}


class Update(BaseModel):
    current: str = Field(description="Installed version.")
    latest: str = Field(description="Newest release on PyPI.")
    command: str = Field(description="Upgrades this install.")
    changelog: str = Field(description="Changelog link.")


class UpgradeResult(BaseModel):
    previous: str = Field(description="Version before.")
    current: str = Field(description="Version now installed.")
    upgraded: bool = Field(description="False if it was already the latest.")
    changelog: str | None = Field(None, description="Changelog link, after an upgrade.")


@dataclass(frozen=True)
class Install:
    """How this copy was installed, and so how it upgrades."""

    kind: Literal["uv_tool", "pipx", "uvx", "pip"]
    argv: list[str] | None
    """What `skit upgrade` runs; None when the user must run `command` themselves."""
    command: str
    """What to tell the user to run."""


def install() -> Install | None:
    """None for an editable (development) install, which updates through git."""
    if _editable_source():
        return None
    prefix = os.path.realpath(sys.prefix)
    if os.path.isfile(os.path.join(prefix, "uv-receipt.toml")):
        return _replaces_itself("uv_tool", ["uv", "tool", "upgrade", PACKAGE])
    if os.path.isfile(os.path.join(prefix, "pipx_metadata.json")):
        return _replaces_itself("pipx", ["pipx", "upgrade", PACKAGE])
    # uvx's cached environment (archive-v0 in uv 0.9), kept until `@latest` refreshes it.
    if os.path.basename(os.path.dirname(prefix)).startswith("archive-"):
        refresh = ["uvx", f"{PACKAGE}@latest", "--version"]
        return Install("uvx", refresh, _join(refresh))
    if importlib.util.find_spec("pip"):
        pip = [sys.executable, "-m", "pip", "install", "--upgrade", PACKAGE]
    else:  # e.g. a venv made by `uv venv`
        pip = ["uv", "pip", "install", "--upgrade", PACKAGE, "--python", sys.executable]
    return Install("pip", None, _join(pip))


def _replaces_itself(kind: Literal["uv_tool", "pipx"], argv: list[str]) -> Install:
    # Windows locks the running skit's files.
    if os.name == "nt":
        return Install(kind, None, _join(argv))
    return Install(kind, argv, "skit upgrade")


def _join(argv: list[str]) -> str:
    """A command line to paste into this platform's shell."""
    if os.name != "nt":
        return shlex.join(argv)
    line = subprocess.list2cmdline(argv)
    return f"& {line}" if line.startswith('"') else line  # PowerShell runs a quoted path only after &


def enabled() -> bool:
    """Off only under CI and in an editable install; there are no opt-out variables."""
    return "CI" not in os.environ and install() is not None


def pending() -> Update | None:
    """The newer release the last check found, if any. Never touches the network."""
    target = install() if enabled() else None
    if target is None:
        return None
    latest = _load().get("latest")
    current = version(PACKAGE)
    if not isinstance(latest, str) or not _newer(latest, current):
        return None
    return Update(current=current, latest=latest, command=target.command, changelog=CHANGELOG_URL)


def refresh_in_background() -> None:
    """Ask PyPI, from a detached process, when the last check is over a day old.

    Not a thread: most commands exit before PyPI answers.
    """
    state = _load()
    due = _older_than(state.get("checked_at"), CHECK_EVERY) and _older_than(state.get("claimed_at"), _RETRY_AFTER)
    if not (due and enabled()):
        return
    # The claim stops parallel commands each asking PyPI and spaces out retries. No writable cache, no check.
    state["claimed_at"] = _now()
    if not _save(state):
        return
    detach = {"creationflags": subprocess.DETACHED_PROCESS} if os.name == "nt" else {"start_new_session": True}
    try:
        child = subprocess.Popen(
            # -P keeps cwd off sys.path; -I would also hide user site-packages.
            [sys.executable, "-P", "-m", __name__],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **detach,
        )
    except OSError:
        return
    # Reaps the child in long-lived processes such as the MCP server.
    threading.Thread(target=child.wait, daemon=True).start()


def latest_release() -> str:
    """The newest release on PyPI, also cached for the notices."""
    try:
        with _client() as client:
            response = client.get(PYPI_URL, headers={"User-Agent": f"{PACKAGE}/{version(PACKAGE)}"})
    except httpx.HTTPError as e:
        raise NetworkError(f"Could not reach PyPI ({type(e).__name__}: {e}). Retry later.") from e
    if response.status_code != 200:
        raise NetworkError(f"PyPI answered HTTP {response.status_code} for {PYPI_URL}. Retry later.")
    try:
        latest = response.json()["info"]["version"]
    except (ValueError, KeyError, TypeError) as e:
        raise SkitError(f"Unexpected answer from {PYPI_URL}: {e}") from e
    if not isinstance(latest, str):
        raise SkitError(f"Unexpected answer from {PYPI_URL}: version {latest!r}")
    state = _load()
    state.update(latest=latest, checked_at=_now())
    _save(state)
    return latest


def _client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT_SECONDS)


def upgrade() -> UpgradeResult:
    """Upgrade this install to the latest release, the way it was installed."""
    target = install()
    if target is None:
        raise SkitError(f"This is a development install from {_editable_source()}; update it with git.")
    current = version(PACKAGE)
    latest = latest_release()
    if not _newer(latest, current):
        return UpgradeResult(previous=current, current=current, upgraded=False)
    if target.argv is None:
        raise SkitError(
            f"skit can't upgrade itself here. Run `{target.command}`, or your installer's upgrade command.",
            details={"command": target.command},
        )
    command = _join(target.argv)
    try:
        done = subprocess.run(target.argv, capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SkitError(f"Could not run `{command}`: {e}", details={"command": command}) from e
    if done.returncode != 0:
        output = (done.stderr or done.stdout).strip()
        raise SkitError(f"`{command}` failed: {output}", details={"command": command})
    now = _version_after(target, done.stdout) or latest  # the command succeeded; trust it
    if now == current:
        reinstall = _REINSTALL.get(target.kind, target.command)
        raise SkitError(
            f"`{command}` kept {PACKAGE} at {current} ({latest} is out), likely due to a version pin. "
            f"Run `{reinstall}`.",
            details={"command": reinstall},
        )
    return UpgradeResult(previous=current, current=now, upgraded=True, changelog=CHANGELOG_URL)


def _version_after(target: Install, stdout: str) -> str | None:
    if target.kind == "uvx":  # the refreshed environment printed its --version
        lines = stdout.strip().splitlines()
        return lines[-1].strip() if lines else None
    # This process has the old version loaded; ask a fresh interpreter.
    probe = [sys.executable, "-P", "-c", f"from importlib.metadata import version; print(version({PACKAGE!r}))"]
    try:
        done = subprocess.run(probe, capture_output=True, text=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def notice(*, stamp: str = "noticed") -> Update | None:
    """`pending`, at most once a day per version and `stamp`.

    Agents and the MCP server use their own stamps, so reminders a person never sees don't use up theirs.
    """
    update = pending()
    if update is None:
        return None
    state = _load()
    last = state.get(stamp)
    if isinstance(last, dict) and last.get("version") == update.latest and not _older_than(last.get("at"), CHECK_EVERY):
        return None
    state[stamp] = {"version": update.latest, "at": _now()}
    # Unsaved, it would repeat on every run.
    return update if _save(state) else None


def _newer(latest: str, current: str) -> bool:
    """Plain X.Y.Z only; pre-releases and local builds never count as newer."""
    try:
        return _release(latest) > _release(current)
    except ValueError:
        return False


def _release(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _load() -> dict:
    try:
        state = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save(state: dict) -> bool:
    """Atomic, so concurrent runs never read half a file. False on failure."""
    temporary = STATE_FILE.with_name(f"{STATE_FILE.name}.{os.getpid()}")
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state))
        temporary.replace(STATE_FILE)
    except OSError:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        return False
    return True


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _older_than(stamp: object, age: timedelta) -> bool:
    """True for a missing or unreadable timestamp too."""
    try:
        return datetime.now(UTC) - datetime.fromisoformat(stamp) > age  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True


def _editable_source() -> str | None:
    try:
        direct = json.loads(distribution(PACKAGE).read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, ValueError):
        return None
    editable = isinstance(direct, dict) and direct.get("dir_info", {}).get("editable")
    return direct.get("url", "a local checkout") if editable else None


if __name__ == "__main__":  # the detached check refresh_in_background starts
    with contextlib.suppress(Exception):
        latest_release()
