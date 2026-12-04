"""The update check: cached, never in the way, and upgrading the way skit was installed."""

import importlib.util
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastmcp import FastMCP

from social_kit import mcp_server
from social_kit.cli import main
from social_kit.core import updates
from social_kit.core.errors import NetworkError, SkitError

from .fakes import IG_ID, ig_user, write_login


@pytest.fixture
def tool_env(tmp_path):
    """An environment directory the way `uv tool install` lays it out."""
    prefix = tmp_path / "tools" / "social-kit"
    prefix.mkdir(parents=True)
    (prefix / "uv-receipt.toml").write_text("[tool]\n")
    return prefix


@pytest.fixture
def released(monkeypatch):
    """Not an editable install."""
    monkeypatch.setattr(updates, "_editable_source", lambda: None)


class FakePyPI:
    """PyPI's JSON API for social-kit, recording requests."""

    def __init__(self):
        self.latest = "0.7.0"
        self.status = 200
        self.error: Exception | None = None
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        return httpx.Response(self.status, json={"info": {"version": self.latest}})


class FakeChild:
    def wait(self) -> int:
        return 0


@pytest.fixture
def pypi(monkeypatch) -> FakePyPI:
    fake = FakePyPI()
    monkeypatch.setattr(updates, "_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle)))
    return fake


@pytest.fixture
def spawned(monkeypatch) -> list[list[str]]:
    """The detached checks started, none for real."""
    started: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kwargs: started.append(argv) or FakeChild())
    return started


@pytest.fixture
def check_on(monkeypatch, released, tool_env, pypi, spawned):
    """The check as a user's uv tool install of 0.6.0 sees it, outside CI, with PyPI faked."""
    monkeypatch.delenv("CI")
    monkeypatch.setattr(updates, "version", lambda name: "0.6.0")
    monkeypatch.setattr(sys, "prefix", str(tool_env))


def remember(latest: str, checked: timedelta = timedelta(0)) -> None:
    updates.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    stamp = (datetime.now(UTC) - checked).isoformat()
    updates.STATE_FILE.write_text(json.dumps({"latest": latest, "checked_at": stamp}))


@pytest.mark.parametrize(
    ("marker", "argv"),
    [
        ("uv-receipt.toml", ["uv", "tool", "upgrade", "social-kit"]),
        ("pipx_metadata.json", ["pipx", "upgrade", "social-kit"]),
    ],
)
def test_tool_installs_upgrade_through_skit(released, monkeypatch, tmp_path, marker, argv):
    (tmp_path / marker).write_text("")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))

    install = updates.install()

    assert (install.argv, install.command) == (argv, "skit upgrade")


def test_uvx_refreshes_its_cached_environment_with_latest(released, monkeypatch, tmp_path):
    prefix = tmp_path / "uv" / "archive-v0" / "QYjGkokefR0Ta"
    prefix.mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(prefix))

    install = updates.install()

    assert install.argv == ["uvx", "social-kit@latest", "--version"]
    assert install.command == "uvx social-kit@latest --version"


@pytest.mark.parametrize(
    ("has_pip", "command"),
    [(True, "-m pip install --upgrade social-kit"), (False, "uv pip install --upgrade social-kit --python ")],
)
def test_pip_installs_get_a_command_to_run_themselves(released, monkeypatch, tmp_path, has_pip, command):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if has_pip else None)

    install = updates.install()

    assert install.argv is None
    assert command in install.command


@pytest.mark.parametrize(
    ("executable", "command"),
    [
        (r"C:\Python\python.exe", r"C:\Python\python.exe -m pip install --upgrade social-kit"),
        (
            r"C:\Program Files\Python\python.exe",
            r'& "C:\Program Files\Python\python.exe" -m pip install --upgrade social-kit',
        ),
    ],
)
def test_windows_commands_paste_into_powershell(released, monkeypatch, tmp_path, executable, command):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "executable", executable)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(updates.os, "name", "nt")

    assert updates.install().command == command


def test_windows_tool_installs_upgrade_after_skit_exits(released, monkeypatch, tool_env):
    monkeypatch.setattr(sys, "prefix", str(tool_env))
    monkeypatch.setattr(updates.os, "name", "nt")

    install = updates.install()

    assert (install.argv, install.command) == (None, "uv tool upgrade social-kit")


def test_this_checkout_is_an_editable_install():
    assert updates.install() is None


def test_quiet_under_ci_and_in_an_editable_install(check_on, monkeypatch):
    remember("0.7.0")
    assert updates.pending() is not None

    monkeypatch.setenv("CI", "false")
    assert updates.pending() is None
    monkeypatch.delenv("CI")

    monkeypatch.setattr(updates, "_editable_source", lambda: "file:///src/social-kit")
    assert updates.pending() is None


@pytest.mark.parametrize("variable", ["NO_UPDATE_NOTIFIER", "SKIT_NO_UPDATE_CHECK"])
def test_no_opt_out_variables(check_on, monkeypatch, variable):
    remember("0.7.0")
    monkeypatch.setenv(variable, "1")

    assert updates.pending() is not None


def test_pending_reads_only_the_cache(check_on, pypi):
    assert updates.pending() is None

    remember("0.7.0")

    assert updates.pending() == updates.Update(
        current="0.6.0", latest="0.7.0", command="skit upgrade", changelog=updates.CHANGELOG_URL
    )
    assert pypi.requests == []


@pytest.mark.parametrize("latest", ["0.6.0", "0.5.9", "0.7.0rc1", "garbage"])
def test_only_newer_plain_releases_count(check_on, latest):
    remember(latest)
    assert updates.pending() is None


def test_notice_is_once_a_day_per_version(check_on):
    remember("0.7.0")
    assert updates.notice().latest == "0.7.0"
    assert updates.notice() is None
    assert updates.pending() is not None  # asking directly still answers

    remember("0.8.0")
    assert updates.notice().latest == "0.8.0"

    state = json.loads(updates.STATE_FILE.read_text())
    state["noticed"]["at"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    updates.STATE_FILE.write_text(json.dumps(state))
    assert updates.notice().latest == "0.8.0"


def test_people_agents_and_mcp_have_separate_stamps(check_on):
    remember("0.7.0")

    assert updates.notice(stamp="noticed_agent") is not None
    assert updates.notice(stamp="noticed_mcp") is not None
    assert updates.notice() is not None
    assert updates.notice(stamp="noticed_agent") is None


def test_no_writable_cache_means_no_notice(check_on, monkeypatch):
    remember("0.7.0")
    monkeypatch.setattr(updates, "_save", lambda state: False)

    assert updates.notice() is None
    assert updates.pending().latest == "0.7.0"  # still on usage errors


@pytest.mark.parametrize(
    ("content", "latest"),
    [
        ("not json", None),
        ("[1, 2]", None),
        ('{"latest": 7, "checked_at": "yesterday"}', None),
        ('{"latest": "0.7.0", "noticed": "x", "checked_at": "2026-01-01T00:00:00"}', "0.7.0"),
    ],
)
def test_a_damaged_cache_counts_as_unknown(check_on, content, latest):
    updates.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    updates.STATE_FILE.write_text(content)

    update = updates.notice()

    assert (update and update.latest) == latest


def test_refresh_starts_one_detached_check_a_day(check_on, spawned):
    remember("0.6.0", checked=timedelta(hours=1))
    updates.refresh_in_background()
    assert spawned == []

    remember("0.6.0", checked=timedelta(days=2))
    updates.refresh_in_background()
    updates.refresh_in_background()  # the first one claimed the check
    assert spawned == [[sys.executable, "-P", "-m", "social_kit.core.updates"]]


def test_failed_check_is_retried_an_hour_later(check_on, spawned):
    updates.refresh_in_background()  # the child fails, so nothing records a check

    state = json.loads(updates.STATE_FILE.read_text())
    state["claimed_at"] = (datetime.now(UTC) - timedelta(minutes=59)).isoformat()
    updates.STATE_FILE.write_text(json.dumps(state))
    updates.refresh_in_background()
    assert len(spawned) == 1

    state["claimed_at"] = (datetime.now(UTC) - timedelta(minutes=61)).isoformat()
    updates.STATE_FILE.write_text(json.dumps(state))
    updates.refresh_in_background()
    assert len(spawned) == 2


def test_no_check_under_ci_or_in_an_editable_install(check_on, monkeypatch, spawned):
    monkeypatch.setenv("CI", "true")
    updates.refresh_in_background()
    monkeypatch.delenv("CI")
    monkeypatch.setattr(updates, "_editable_source", lambda: "file:///src/social-kit")
    updates.refresh_in_background()

    assert spawned == []


def test_no_writable_cache_means_no_check(check_on, monkeypatch, spawned, tmp_path):
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("a file where the cache directory should be")
    monkeypatch.setattr(updates, "STATE_FILE", blocked / "update-check.json")

    updates.refresh_in_background()

    assert spawned == []


def test_asking_pypi_records_the_answer(check_on, pypi):
    assert updates.latest_release() == "0.7.0"
    assert updates.pending().latest == "0.7.0"
    assert str(pypi.requests[0].url) == "https://pypi.org/pypi/social-kit/json"
    assert pypi.requests[0].headers["User-Agent"] == "social-kit/0.6.0"


def test_unreachable_pypi_is_a_network_error(check_on, pypi):
    pypi.error = httpx.ConnectTimeout("timed out")

    with pytest.raises(NetworkError, match="Could not reach PyPI"):
        updates.latest_release()


def test_a_pypi_error_status_is_a_network_error(check_on, pypi):
    pypi.status = 503

    with pytest.raises(NetworkError, match="HTTP 503"):
        updates.latest_release()


def fake_run(monkeypatch, *, after: str = "0.7.0", returncode: int = 0) -> list[list[str]]:
    """The installer exits with `returncode`; a fresh interpreter then reports `after` as installed."""
    calls: list[list[str]] = []

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[0] == sys.executable:
            return subprocess.CompletedProcess(argv, 0, f"{after}\n", "")
        return subprocess.CompletedProcess(argv, returncode, "", "uv: boom")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_upgrade_when_already_latest_changes_nothing(check_on, monkeypatch, pypi):
    pypi.latest = "0.6.0"
    calls = fake_run(monkeypatch)

    result = updates.upgrade()

    assert (result.previous, result.current, result.upgraded) == ("0.6.0", "0.6.0", False)
    assert calls == []


@pytest.mark.parametrize(
    ("marker", "argv"),
    [
        ("uv-receipt.toml", ["uv", "tool", "upgrade", "social-kit"]),
        ("pipx_metadata.json", ["pipx", "upgrade", "social-kit"]),
    ],
)
def test_upgrade_runs_the_installer_and_reports_the_new_version(check_on, monkeypatch, tmp_path, marker, argv):
    (tmp_path / marker).write_text("")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    calls = fake_run(monkeypatch)

    result = updates.upgrade()

    assert calls[0] == argv
    assert (result.previous, result.current, result.upgraded) == ("0.6.0", "0.7.0", True)
    assert result.changelog == updates.CHANGELOG_URL


def test_uvx_upgrade_refreshes_the_cache_and_reads_the_new_version(check_on, monkeypatch, tmp_path):
    prefix = tmp_path / "uv" / "archive-v0" / "abc"
    prefix.mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "0.7.0\n", "Installed 86 packages")

    monkeypatch.setattr(subprocess, "run", run)

    result = updates.upgrade()

    assert calls == [["uvx", "social-kit@latest", "--version"]]
    assert (result.current, result.upgraded) == ("0.7.0", True)


def test_upgrade_that_did_not_move_says_how_to_unpin(check_on, monkeypatch):
    fake_run(monkeypatch, after="0.6.0")

    with pytest.raises(SkitError, match=r"kept social-kit at 0\.6\.0 \(0\.7\.0 is out\)") as raised:
        updates.upgrade()

    assert raised.value.details == {"command": "uv tool install social-kit@latest"}


def test_failed_upgrade_says_what_ran(check_on, monkeypatch):
    fake_run(monkeypatch, returncode=2)

    with pytest.raises(SkitError, match="uv: boom") as raised:
        updates.upgrade()

    assert raised.value.details == {"command": "uv tool upgrade social-kit"}


def test_pip_installs_get_the_command_instead(check_on, monkeypatch, tool_env):
    (tool_env / "uv-receipt.toml").unlink()
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    calls = fake_run(monkeypatch)

    with pytest.raises(SkitError, match="can't upgrade itself here") as raised:
        updates.upgrade()

    assert "pip install --upgrade social-kit" in raised.value.details["command"]
    assert calls == []


def test_windows_tool_installs_get_the_command_instead(check_on, monkeypatch):
    monkeypatch.setattr(updates.os, "name", "nt")
    calls = fake_run(monkeypatch)

    with pytest.raises(SkitError, match="can't upgrade itself here") as raised:
        updates.upgrade()

    assert raised.value.details == {"command": "uv tool upgrade social-kit"}
    assert calls == []


def test_editable_installs_are_left_to_git(check_on, monkeypatch, pypi):
    monkeypatch.setattr(updates, "_editable_source", lambda: "file:///src/social-kit")

    with pytest.raises(SkitError, match="development install"):
        updates.upgrade()
    assert pypi.requests == []


PROFILE_URL = f"graph.facebook.com/v26.0/{IG_ID}"
NOTICE = {
    "update": {
        "current": "0.6.0",
        "latest": "0.7.0",
        "command": "skit upgrade",
        "changelog": updates.CHANGELOG_URL,
    }
}


@pytest.fixture
def profile(config_dir, fake_graph):
    """`skit ig profile get` succeeds."""
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user())


def at_a_terminal(monkeypatch) -> None:
    """Called in the test body: capsys swaps sys.stderr again once the test starts."""
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_agents_get_one_json_line_first_on_stderr(check_on, profile, capsys):
    remember("0.7.0")

    assert main(["ig", "profile", "get"]) == 0
    assert main(["ig", "profile", "get"]) == 0

    err = capsys.readouterr().err
    assert [json.loads(line) for line in err.splitlines()] == [NOTICE]


def test_agents_get_the_notice_before_an_error_too(check_on, config_dir, capsys):
    remember("0.7.0")

    assert main(["ig", "profile", "get"]) == 4

    first, error = capsys.readouterr().err.splitlines()
    assert json.loads(first) == NOTICE
    assert json.loads(error)["error"]["type"] == "not_authorized"


def test_people_get_a_plain_line_after_the_output(check_on, profile, capsys, monkeypatch):
    remember("0.7.0")
    at_a_terminal(monkeypatch)

    assert main(["ig", "profile", "get"]) == 0

    out, err = capsys.readouterr()
    assert json.loads(out)["username"] == "language_ranch"
    assert plain(err).strip() == (
        f"Update available: skit 0.6.0 → 0.7.0. Run `skit upgrade`. Changelog: {updates.CHANGELOG_URL}"
    )


def test_people_get_no_reminder_after_an_error(check_on, config_dir, capsys, monkeypatch):
    remember("0.7.0")
    at_a_terminal(monkeypatch)

    assert main(["ig", "profile", "get"]) == 4

    assert "Update available" not in capsys.readouterr().err
    assert updates.notice() is not None  # still due


def test_an_agents_notice_does_not_use_up_the_persons(check_on, profile, capsys, monkeypatch):
    remember("0.7.0")

    assert main(["ig", "profile", "get"]) == 0
    assert '"update"' in capsys.readouterr().err

    at_a_terminal(monkeypatch)
    assert main(["ig", "profile", "get"]) == 0
    assert "Update available" in capsys.readouterr().err


def test_usage_errors_say_an_update_is_out(check_on, capsys):
    remember("0.7.0")
    updates.notice(stamp="noticed_agent")  # today's notice was already shown

    assert main(["ig", "frobnicate"]) == 2

    error = json.loads(capsys.readouterr().err)["error"]
    assert error["type"] == "usage"
    assert error["details"]["update"]["latest"] == "0.7.0"


def test_people_get_a_hint_instead_of_the_reminder_after_a_usage_error(check_on, capsys, monkeypatch):
    remember("0.7.0")
    at_a_terminal(monkeypatch)

    assert main(["ig", "frobnicate"]) == 2

    err = plain(capsys.readouterr().err)
    assert "Update available" not in err
    assert "skit 0.7.0 is out and may have this command. Run `skit upgrade`." in err


def test_every_command_starts_the_check(check_on, capsys, spawned):
    assert main(["ig", "frobnicate"]) == 2

    assert len(spawned) == 1


def test_quiet_under_ci(check_on, profile, capsys, monkeypatch, spawned):
    remember("0.7.0", checked=timedelta(days=2))
    monkeypatch.setenv("CI", "true")

    assert main(["ig", "profile", "get"]) == 0

    assert capsys.readouterr().err == ""
    assert spawned == []


def test_upgrade_prints_the_result_and_no_notice(check_on, capsys, monkeypatch, spawned):
    remember("0.7.0", checked=timedelta(days=2))
    fake_run(monkeypatch)

    assert main(["upgrade"]) == 0

    out, err = capsys.readouterr()
    assert json.loads(out) == {
        "previous": "0.6.0",
        "current": "0.7.0",
        "upgraded": True,
        "changelog": updates.CHANGELOG_URL,
    }
    assert err == ""
    assert spawned == []


def test_a_failed_upgrade_is_the_error_envelope_with_the_command(check_on, capsys, monkeypatch, tool_env):
    (tool_env / "uv-receipt.toml").unlink()
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())

    assert main(["upgrade"]) == 1

    error = json.loads(capsys.readouterr().err)["error"]
    assert "pip install --upgrade social-kit" in error["details"]["command"]


@pytest.fixture
def served(monkeypatch) -> list:
    """The MCP servers `skit mcp` started, without serving stdio."""
    servers = []
    monkeypatch.setattr(FastMCP, "run", lambda self, **kwargs: servers.append(self))
    return servers


def test_mcp_puts_the_notice_in_the_server_instructions(check_on, capsys, served):
    remember("0.7.0")

    assert main(["mcp"]) == 0
    assert main(["mcp"]) == 0

    first, second = (server.instructions for server in served)
    assert first.startswith(mcp_server.INSTRUCTIONS)
    assert "social-kit 0.7.0 is out (this server runs 0.6.0)" in first
    assert "`skit upgrade`" in first
    assert len(first) < 4096
    assert second == mcp_server.INSTRUCTIONS  # once a day
    assert capsys.readouterr().err == ""  # stdio belongs to the protocol
    assert updates.notice() is not None  # the person's reminder is separate


def test_mcp_starts_the_check(check_on, served, spawned):
    assert main(["mcp"]) == 0

    assert len(spawned) == 1
