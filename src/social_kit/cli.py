"""`skit`: the command-line adapter. The `skit <platform> <noun> <verb>` tree is built from the registry.

Contract:
- stdout carries exactly one JSON document per successful command, nulls dropped; indented and
  coloured at a terminal, compact otherwise.
- Failures print {"error": {"type", "message", "details"}} to stderr and exit with the error's code;
  argument errors exit 2 with type "usage".
- When a newer release is out, stderr starts with an {"update": {...}} line, at most once a day per
  version (at a terminal, a reminder after the output), and usage errors carry it in `details.update`.
"""

import functools
import getpass
import inspect
import io
import json
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from typing import Annotated, Literal

import cyclopts
from cyclopts import CycloptsError
from rich.console import Console
from rich.markup import escape

from . import surface
from .core import errors, logins, notices, platforms, updates
from .core.operation import ASSET, info, publish_parameters
from .core.output import jsonable
from .core.redact import redact
from .meta import auth as meta_auth
from .meta import guide as meta_guide
from .meta import login as meta_login

app = cyclopts.App(
    name="skit",
    help="Instagram, Facebook Pages and Threads through Meta's official APIs. Prints JSON; see `skit <command> --help`.",
    version=version("social-kit"),
    # No --no-X / --empty-X flags unless an operation asks for them.
    default_parameter=cyclopts.Parameter(negative_bool=(), negative_iterable=()),
)
SETUP = "Setup"  # commands about skit itself, grouped apart in --help


def _build_tree(operations: list[Callable]) -> None:
    apps: dict[tuple[str, ...], cyclopts.App] = {}
    for operation in operations:
        op_info = info(operation)
        platform = op_info.platform
        if (platform.name,) not in apps:
            apps[(platform.name,)] = cyclopts.App(name=platform.name, help=f"{platform.title}.")
            app.command(apps[(platform.name,)], name=[platform.name, platform.alias])
        if (platform.name, op_info.noun) not in apps:
            apps[(platform.name, op_info.noun)] = apps[(platform.name,)].command(cyclopts.App(name=op_info.noun))
        # A verb of several words nests: `page settings set` is `set` under the `page settings` command.
        *heads, verb = op_info.verb.split()
        parent = apps[(platform.name, op_info.noun)]
        for head in heads:
            parent = parent[head] if head in parent else parent.command(cyclopts.App(name=head))
        if verb in parent:
            parent[verb].default(_command(operation))
        else:
            parent.command(_command(operation), name=verb)


def _command(operation: Callable) -> Callable:
    """The operation with its `asset` parameter spelled `--as`."""

    @functools.wraps(operation)
    def command(*args, **kwargs):
        if info(operation).safety != "delete" or not _interactive():
            return operation(*args, **kwargs)
        try:
            return operation(*args, **kwargs)
        except errors.ConfirmationRequired as e:
            if not _agreed(e.details):
                raise errors.SkitError("Nothing was deleted.", reason="delete_declined") from None
            # The operation reads the target again before deleting it.
            return operation(*args, **{**kwargs, "confirm": e.details["confirm"]})

    spelled = Annotated[str | None, cyclopts.Parameter(name="--as")]
    parameters = [
        p.replace(annotation=spelled)
        if p.name == ASSET
        # `--text-file -` reads stdin; cyclopts would otherwise take `-` for a flag.
        else p.replace(annotation=Annotated[p.annotation, cyclopts.Parameter(allow_leading_hyphen=True)])
        if p.name.endswith("_file")
        # A tri-state switch (`bool | None`, None for "skit decides") is the one flag spelled both ways.
        else p.replace(annotation=Annotated[p.annotation, cyclopts.Parameter(negative_bool="no-")])
        if p.annotation == bool | None
        else p
        for p in inspect.signature(operation).parameters.values()
    ]
    publish_parameters(command, parameters)
    return command


_build_tree(surface.OPERATIONS)

auth_app = app.command(cyclopts.App(name="auth", help="Log in, and manage the stored logins.", group=SETUP))
PlatformName = Literal[tuple(name for p in platforms.PLATFORMS.values() for name in (p.name, p.alias))]  # type: ignore[valid-type]


@auth_app.command(name="login")
def auth_login(
    platform: PlatformName | None = None, /, *, token: bool = False, no_browser: bool = False, leads: bool = False
) -> logins.Status:
    """Connect your Instagram accounts, Facebook Pages or Threads account.

    Opens with what is connected, checked with Meta, then a menu of what to connect; naming a platform skips
    the menu. The first run walks you through your Meta app's dashboard once. The first asset found on a
    platform becomes its default (`skit auth switch` changes it).

    Args:
        platform: Only this platform.
        token: Paste a token instead of signing in through the browser: a system-user token (Facebook and
            Instagram) or a long-lived Threads token. It is read from a hidden prompt or stdin, never an argument.
        no_browser: Print the sign-in link instead of opening a browser, and take the address the browser lands
            on as a paste. For SSH.
        leads: Sign in to Facebook again, also asking for the permissions `skit fb lead` needs (leads_retrieval,
            pages_manage_ads, ads_management). Your app must offer them, and you must be able to advertise on the Page.
    """
    name = platforms.named(platform).name if platform else None
    if token:
        return _login_with_token(name)
    if not _interactive():
        raise errors.InvalidRequest(
            "Signing in through the browser needs a terminal: run `skit auth login` in one. "
            "Or pipe a system-user or Threads token to `skit auth login --token`."
        )
    meta_login.run(name, no_browser=no_browser, leads=leads)
    return logins.status()


def _login_with_token(platform: str | None) -> logins.Status:
    interactive = _interactive()
    wanted = meta_auth.app_for_platform(platform) if platform else None
    if sys.stdin.isatty():
        _say(meta_auth.THREADS_STEPS if wanted is meta_auth.THREADS else meta_auth.SYSTEM_USER_STEPS)
        text = getpass.getpass("Token (input hidden): ", stream=sys.stderr).strip()
    else:
        text = sys.stdin.read().strip()
    if not text:
        raise errors.InvalidRequest("No token was pasted. Pipe it on stdin or paste it at the prompt.")
    kind = meta_auth.app_for_token(text)
    if wanted and kind is not wanted:
        raise errors.InvalidRequest(
            f"That's a {kind.title} token, but you asked to log in to {platform}. "
            "Run `skit auth login --token` without a platform to take it as it is."
        )
    credentials = None
    if interactive and meta_auth.missing_credentials(kind):
        _say(f"Your {kind.title} app ID and secret are on App settings > Basic in your app's dashboard.")
        credentials = {
            kind.id_key: _ask(f"{kind.title} app ID: ").strip(),
            kind.secret_key: getpass.getpass(f"{kind.title} app secret (input hidden): ", stream=sys.stderr).strip(),
        }
    pasted = meta_auth.inspect(text, credentials)
    note = None
    if pasted.app is meta_auth.FACEBOOK and pasted.expires_at:
        days = int((pasted.expires_at - time.time()) // logins.DAY)
        on = datetime.fromtimestamp(pasted.expires_at, UTC).strftime("%Y-%m-%d")
        note = f"This token expires in {days} days, on {on}, and skit can't renew it. {meta_auth.KEEP_NEVER}"
        if interactive:
            _say(note)
            if _ask("Keep it? [y/N] ").strip().lower() not in ("y", "yes"):
                raise errors.SkitError("The token was not saved. Generate one with Expiration: Never and paste it.")
    meta_auth.save(pasted)
    return logins.status(note=note)


@auth_app.command(name="status")
def auth_status(*, check: bool = False) -> logins.Status:
    """Logins, assets per platform with the default and serving login, and what each login is missing.

    Local by default; never shows a token or secret.

    Args:
        check: Also ask Meta about each login (one debug_token each) and record the result.
    """
    if check:
        for login_id, login in logins.load().items():
            meta_auth.check(login_id, login)
    return logins.status()


@auth_app.command(name="guide")
def auth_guide() -> meta_guide.Guide:
    """What is ready per platform, and the steps left: the app's dashboard, the sign-ins, permissions, cloudflared.

    Local only: it reads the stored logins and checks whether cloudflared is installed. Every sign-in it lists
    runs in your own terminal with `skit auth login`.
    """
    return meta_guide.guide()


@auth_app.command(name="switch")
def auth_switch(platform: PlatformName, asset: str, /) -> logins.Status:
    """Make a logged-in asset the default on its platform. Blocked while SKIT_INSTAGRAM (or its sibling) is set.

    Args:
        platform: The platform.
        asset: Id, @username or exact name of a logged-in asset.
    """
    logins.switch(platforms.named(platform), asset)
    return logins.status()


@auth_app.command(name="logout")
def auth_logout(
    login: str | None = None, /, *, all_: Annotated[bool, cyclopts.Parameter(name="--all")] = False
) -> logins.Status:
    """Delete stored logins. Meta keeps the access until you revoke it there; the result says where.

    Args:
        login: Login id, username, Page name or id. Needed when several logins are stored.
        all_: Delete every login.
    """
    logins.delete(logins.find_logins(login, everything=all_))
    return logins.status(note=meta_auth.REVOKE)


@auth_app.command(name="refresh")
def auth_refresh() -> logins.Status:
    """Renew each Threads token, then read every login's Pages, Instagram accounts and Threads account again."""
    failed = []
    for login_id, login in logins.load().items():
        if meta_auth.app_for_login(login) is meta_auth.THREADS:
            try:
                login = meta_auth.refresh_threads(login_id, login)
            except errors.NetworkError:
                raise
            except errors.SkitError as e:
                failed.append(f"{login_id}: {e}")
        try:
            meta_auth.rediscover(login_id, login)
        except errors.NetworkError:
            raise
        except errors.SkitError as e:
            failed.append(f"{login_id}: {e}")
    return logins.status(note=f"Not refreshed: {' '.join(failed)}" if failed else None)


def _interactive() -> bool:
    """Questions run only when stdin and stderr are both terminals."""
    return sys.stdin.isatty() and sys.stderr.isatty()


def _say(text: str) -> None:
    print(text, file=sys.stderr)


PLAN_SKIPS = ("confirm", "rerun", "asset", "reason")


def _agreed(plan: dict) -> bool:
    """Show what a delete would delete and ask the person at the terminal."""
    asset = plan.get("asset") or {}
    who = f"@{asset['username']}" if asset.get("username") else asset.get("id", "")
    _say(f"This deletes, acting as {who}:")
    for key, value in plan.items():
        if key not in PLAN_SKIPS:
            _say(f"  {key}: {value}")
    print("Delete it? [y/N] ", end="", file=sys.stderr, flush=True)
    return input().strip().lower() in ("y", "yes")


def _ask(prompt: str) -> str:
    """A line from the user; the prompt goes to stderr, since stdout carries only the result."""
    print(prompt, end="", file=sys.stderr, flush=True)
    return input()


@app.command(name="mcp", group=SETUP)
def serve_mcp(*, platform: str | None = None, read_only: bool = False) -> None:
    """Run the MCP server over stdio, exposing the same operations as tools.

    Args:
        platform: Serve only these platforms, comma-separated, e.g. ig,th. Default: all.
        read_only: Serve only the read-only tools.
    """
    chosen = None if platform is None else {platforms.named(name).name for name in platform.split(",")}
    from . import mcp_server  # deferred: FastMCP is slow to import and only needed here

    updates.refresh_in_background()
    # No terminal here, so the model passes the reminder on.
    update = updates.notice(stamp="noticed_mcp")
    mcp_server.build_server(chosen, read_only=read_only, update=update).run(show_banner=False)


@app.command(name="upgrade", group=SETUP)
def upgrade() -> updates.UpgradeResult:
    """Upgrade skit to the latest release, the way it was installed (uv tool, uvx or pipx).

    Does nothing if already the latest. Where it can't (pip; uv tool or pipx on Windows), exits 1
    with the command to run in `details.command`. Restart MCP clients afterwards.
    """
    if not sys.stderr.isatty():
        return updates.upgrade()
    with Console(stderr=True).status("Looking for a newer skit…"):
        return updates.upgrade()


class _Stderr:
    """Where notices go. A percentage is a line rewritten in place for a person, a JSON line per 10 % for agents."""

    def __init__(self, human: bool) -> None:
        self.human = human
        self.line_open = False
        self.steps: dict[str, int] = {}

    def __call__(self, notice: dict) -> None:
        progress = notice.get("progress") or {}
        percent = (progress.get("details") or {}).get("percent")
        if not self.human:
            if percent is None or self._new_step(progress["reason"], percent):
                print(json.dumps(notice, ensure_ascii=False), file=sys.stderr)
            return
        if percent is not None:
            done = percent >= 100
            print(f"\r{progress['message']} {percent}%", end="\n" if done else "", file=sys.stderr, flush=True)
            self.line_open = not done
            return
        self.end_line()
        if "warning" in notice:
            Console(stderr=True, highlight=False).print(
                f"Warning: {notice['warning']['message']}", style="yellow", markup=False, soft_wrap=True
            )
        else:
            Console(stderr=True, highlight=False).print(progress["message"], markup=False, soft_wrap=True)

    def _new_step(self, reason: str, percent: int) -> bool:
        step = percent // 10
        if percent and step <= self.steps.get(reason, -1):
            return False
        self.steps[reason] = step
        return True

    def end_line(self) -> None:
        """Finish a percentage line cut short, so what follows starts on its own line."""
        if self.line_open:
            print(file=sys.stderr)
            self.line_open = False


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # JSON goes out as UTF-8 even where the console default isn't (Windows before Python 3.15). A lone
    # surrogate, which UTF-8 can't encode, goes out as a \udXXX escape: still valid JSON, never a crash.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    human = sys.stderr.isatty()
    stderr = _Stderr(human)
    notices.set_sink(stderr)
    # mcp owns stdio and puts the notice in its instructions; upgrade reports versions itself.
    remind = argv[:1] not in (["mcp"], ["upgrade"])
    if remind:
        updates.refresh_in_background()
    # Own stamp, so agent runs don't use up the person's daily reminder.
    if remind and not human and (update := updates.notice(stamp="noticed_agent")):
        print(json.dumps({"update": jsonable(update)}, ensure_ascii=False), file=sys.stderr)
    code = _run(argv, human, stderr)
    # After the output, never after an error.
    if remind and human and code == 0 and (update := updates.notice()):
        Console(stderr=True, highlight=False).print(
            f"[yellow]Update available:[/] skit {update.current} → {update.latest}. Run `{escape(update.command)}`."
            f" [dim]Changelog: {update.changelog}[/]",
            soft_wrap=True,
        )
    return code


def _run(argv: list[str], human: bool, stderr: _Stderr) -> int:
    def call() -> object:
        return app(argv, exit_on_error=False, print_error=human, result_action="return_value")

    try:
        try:
            result = call()
        except errors.NotAuthorized as e:
            if not _logged_in_again(e, argv):
                raise
            result = call()
    except CycloptsError as e:
        # The command may only exist in a newer release.
        update = updates.pending()
        if human:  # a person got cyclopts' formatted message already
            if update:
                Console(stderr=True, highlight=False).print(
                    f"[dim]skit {update.latest} is out and may have this command. Run `{escape(update.command)}`.[/]",
                    soft_wrap=True,
                )
        else:
            details = {"update": jsonable(update)} if update else {}
            error = {"type": "usage", "message": redact(str(e)), "details": details}
            print(json.dumps({"error": error}, ensure_ascii=False), file=sys.stderr)
        return 2
    except errors.SkitError as e:
        return _fail(e, stderr)
    except KeyboardInterrupt:
        stderr.end_line()
        return 130
    except Exception as e:  # noqa: BLE001  -- keep the JSON contract even for bugs and odd responses
        return _fail(errors.SkitError(f"{type(e).__name__}: {e}"), stderr)
    if result is not None:
        _print(result)
    return 0


def _logged_in_again(error: errors.NotAuthorized, argv: list[str]) -> bool:
    """At a terminal, an expired login on a platform command offers the browser sign-in; True once it is done."""
    if error.reason != "login_expired" or not _interactive() or not argv:
        return False
    try:
        platform = platforms.named(argv[0])
    except errors.InvalidRequest:
        return False
    if not meta_login.can_sign_in(platform.name):
        return False
    _say(str(error))
    login = error.details.get("login") or f"your {platform.asset_kind}"
    answer = _ask(f"Login for {login} expired. Open the browser to log in again? [Y/n] ")
    if answer.strip().lower() not in ("", "y", "yes"):
        return False
    meta_login.sign_in_again(platform.name)
    return True


def _print(result: object) -> None:
    text = json.dumps(jsonable(result), ensure_ascii=False)
    try:
        if sys.stdout.isatty():
            Console(highlight=True).print_json(text, indent=2)
        else:
            print(text)
            sys.stdout.flush()
    except BrokenPipeError:  # e.g. piped into head
        sys.stdout = None  # stop the interpreter's final flush from raising again


def _fail(error: errors.SkitError, stderr: _Stderr) -> int:
    stderr.end_line()
    print(json.dumps({"error": error.envelope()}, ensure_ascii=False), file=sys.stderr)
    return error.exit_code
