"""The guided `skit auth login` for Instagram, Facebook Pages and Threads. Terminal only: everything it says goes
to stderr.

No progress file: each run works out what is missing from app.json, the logins and what Meta reports. It opens
with a summary checked live (one debug_token per login), then a menu unless a platform was named; a first run
walks the dashboard once, takes the app credentials, then signs in through Facebook Login and Threads' own OAuth.
"""

import contextlib
import getpass
import secrets
import sys
import webbrowser
from dataclasses import dataclass, field

from ..core import cloudflared, config, logins
from ..core.errors import InvalidRequest, NetworkError, NotAuthorized
from . import auth, callback, setup

FB, IG, TH = setup.FB, setup.IG, setup.TH
TITLES = {IG: "Instagram", FB: "Facebook", TH: "Threads"}

CONSENT_STEPS = """\
  1. Sign in as the person who manages the Page.
  2. Facebook asks about Pages, businesses and Instagram accounts in turn. Choose "All current and future" on each,
     so accounts you add later show up without signing in again.
  3. If it says the app isn't reviewed: it's your own app in development mode, so continue."""
FACEBOOK_HELP = f"""\
Nothing came back from Facebook. What the browser shows:
  "URL blocked", or a redirect error: {setup.REDIRECT_FIX}
  "Invalid Scopes": the app lacks a permission skit asks for. Add it on your app's Use cases page.
  "not available" or "isn't set up": the Facebook account you're signed in with has no role on the app. Sign in as
     the app's admin, or add that person under App roles → Roles → Add People.
  a localhost page that won't load: skit runs on another machine. Run `skit auth login --no-browser` and paste the
     address the browser lands on."""
NO_PAGE = """\
You signed in, but Facebook shared no Page with skit.
  1. Sign in again and tick your Page, or choose "All current and future".
  2. No Page offered? This Facebook account has no role on one: give it one in the Page's settings → Page access,
     or sign in as someone who manages the Page."""
LINK_INSTAGRAM = (
    "No Instagram account is linked to {pages}. skit reaches Instagram only through a linked Page.\n"
    + "\n".join(f"  {number}. {way}" for number, way in enumerate(setup.LINK_INSTAGRAM, 1))
    + f"\n  {setup.PROFESSIONAL}"
)
OTHER_MANAGER = (
    "A Page someone else manages needs their own sign-in, and they need a role on your app first: "
    "App roles → Roles → Add People."
)
THREADS_CONSENT = """\
  Approve every permission. Afterwards the browser lands on a localhost page that won't load. That's expected:
  copy its address."""
SWITCH_FIRST = """\
  1. Threads signs in whoever is signed in to threads.com in this browser. To add another account, switch to it or
     log out there first; otherwise Threads signs in the connected account again.
  2. That account needs its own Threads Tester invite: App roles → Roles → Add People, then accept it on Threads."""
THREADS_HELP = f"""\
Nothing pasted. What Threads shows instead of the localhost page:
  a redirect error, or "URL blocked": register {setup.THREADS_REDIRECT} under Access the Threads API → Settings →
     Redirect Callback URLs. Threads refuses http, so it must be https.
  "not available", or an error about testers: the Threads account you're signed in with hasn't accepted the app's
     invite. Invite it under App roles → Roles → Add People → Threads Tester, then accept it on Threads, signed in
     as that account: Settings → Account → Website permissions → Invites ({setup.THREADS_INVITES})."""
CHECK_THE_APP = "skit can't read these settings; if one is missing, it tells you after you sign in."


@dataclass
class Want:
    """What one run connects."""

    platforms: set[str]
    adding: bool = False
    """Add another asset: re-discover with the stored token before opening the browser."""
    redo: bool = False
    """Sign in through the browser even when a login exists."""
    leads: bool = False
    """Ask Facebook Login for the lead permissions too."""


@dataclass
class Seen:
    """What the summary found."""

    ready: dict[str, bool] = field(default_factory=dict)
    failed: bool = False
    """A Facebook login failed its live check."""
    threads_failed: bool = False
    instagram_skipped: bool = False
    missing: list[str] = field(default_factory=list)


def run(platform: str | None, *, no_browser: bool, leads: bool = False) -> None:
    if leads and platform == TH:
        raise InvalidRequest("Leads are Facebook's: run `skit auth login facebook --leads`.")
    seen = _summary()
    if leads:
        want: Want | None = Want({platform or FB}, redo=True, leads=True)
    else:
        want = _menu(seen) if platform is None else _target(platform, seen)
    if want is not None:
        _connect(want, no_browser=no_browser)


def can_sign_in(platform: str) -> bool:
    """Whether `platform` has a browser sign-in here."""
    return platform in (FB, IG, TH)


def sign_in_again(platform: str) -> None:
    """Straight to the browser sign-in for `platform`, as after an expired login."""
    _connect(Want({platform}, redo=True), no_browser=False)


def _summary() -> Seen:
    stored = logins.load()
    checked = True
    for login_id, login in stored.items():
        try:
            auth.check(login_id, login)
        except NetworkError:
            checked = False
            break
    status = logins.status()
    seen = Seen()
    current = _facebook_login()
    skipped = set(current[1].get("skipped", [])) if current else set()
    seen.instagram_skipped = "instagram" in skipped
    lines = ["Connected so far" + (" (checked with Meta):" if checked and stored else ":")]
    app = status.app.get(auth.PROVIDER, {})
    pairs = [
        f"{title} {app[pair.id_key]}" if app.get(pair.id_key) else f"{title} not set up"
        for pair, title in ((auth.FACEBOOK, "app"), (auth.THREADS, "Threads app"))
    ]
    lines.append(f"  App          {', '.join(pairs)}")
    for name in (IG, FB, TH):
        found = status.assets.get(name, [])
        seen.ready[name] = bool(found)
        star = len(found) > 1
        names = ", ".join(
            _label(name, entry.username, entry.name) + (" ★" if star and entry.default else "") for entry in found
        )
        if not found:
            names = "not connected"
            if name == IG and status.assets.get(FB):
                names = "no account linked to a Page" + (", skipped" if seen.instagram_skipped else "")
        lines.append(f"  {TITLES[name]:<12} {names}")
    version = cloudflared.version()
    tunnel = version or f"not installed: {cloudflared.install_line()} ({setup.CLOUDFLARED_NEEDED_FOR})"
    lines.append(f"  cloudflared  {tunnel}")
    if not checked:
        lines.append("  Couldn't reach Meta, so the logins weren't checked.")
    for login in status.logins:
        if login.check == "failed":
            seen.failed |= login.kind != "threads"
            seen.threads_failed |= login.kind == "threads"
            error = stored.get(login.id, {}).get("check", {}).get("error") or ""
            lines.append(f"  ! Meta no longer accepts login {login.id}. {error}".rstrip())
    if current:
        seen.missing = sorted(_missing(current[1], {FB, IG}) - skipped)
        if seen.missing:
            lines.append(f"  Not granted: {', '.join(seen.missing)}")
        if skipped:
            lines.append(f"  Skipped, not asked again: {', '.join(sorted(skipped))}")
    _say("\n".join(lines))
    return seen


def _menu(seen: Seen) -> Want | None:
    facebook_open = (
        not seen.ready[FB] or seen.failed or (not seen.ready[IG] and not seen.instagram_skipped) or bool(seen.missing)
    )
    threads_open = not seen.ready[TH] or seen.threads_failed
    missing = ({FB, IG} if facebook_open else set()) | ({TH} if threads_open else set())
    options: list[tuple[str, Want]] = []
    if missing:
        what = " and ".join(
            part
            for part in (
                "Instagram and Facebook Pages" if facebook_open else "",
                "Threads" if TH in missing else "",
            )
            if part
        )
        options.append((f"Connect what's missing: {what}", Want(missing, redo=seen.failed)))
    if seen.ready[FB] and not seen.failed:
        options.append(("Add another Instagram account or Facebook Page", Want({FB, IG}, adding=True)))
    if seen.ready[TH]:
        options.append(("Add another Threads account", Want({TH}, adding=True)))
    _say("\n".join(f"  {number}  {label}" for number, (label, _) in enumerate(options, 1)))
    prompt = "Choice [1]: " if missing else "Choice [Enter to stop]: "
    while True:
        answer = _ask(prompt).strip()
        if not answer:
            return options[0][1] if missing else None
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][1]
        _say(f"Pick a number from 1 to {len(options)}.")


def _target(platform: str, seen: Seen) -> Want:
    if platform == TH:
        return Want({TH}, adding=seen.ready[TH])
    adding = seen.ready.get(platform, False) and not seen.failed
    return Want({platform}, adding=adding, redo=seen.failed or adding)


def _connect(want: Want, *, no_browser: bool) -> None:
    """The dashboard pass and every missing credential pair first, then the sign-ins back to back."""
    apps = ([auth.FACEBOOK] if want.platforms & {FB, IG} else []) + ([auth.THREADS] if TH in want.platforms else [])
    unset = [app for app in apps if auth.missing_credentials(app)]
    if unset:
        _dashboard(want.platforms, no_browser=no_browser)
    for app in unset:
        _credentials(app)
    if want.platforms & {FB, IG}:
        login_id = _facebook(want, no_browser=no_browser, shown_dashboard=bool(unset))
        login_id = _permissions(login_id, want, no_browser=no_browser)
        _link_instagram(login_id, want, no_browser=no_browser)
    if TH in want.platforms:
        _threads(want, no_browser=no_browser, shown_dashboard=bool(unset))


def _dashboard(platforms: set[str], *, no_browser: bool) -> None:
    _say(f"\nOne-time Meta app setup: one pass through the dashboard.\n{setup.dashboard(platforms)}")
    if not no_browser:
        webbrowser.open(setup.CREATE_APP)
    _ask("Already have an app set up like this? Press Enter. Otherwise press Enter when done: ")


def _credentials(app: auth.App) -> None:
    threads = app is auth.THREADS
    prefix = "Threads app" if threads else "App"
    if threads:
        _say("\nThreads has its own app ID and secret: on App settings → Basic, under Threads.")
    else:
        _say(
            "\nYour app's ID and secret are on App settings → Basic in its dashboard; click Show to reveal the secret."
        )
    while True:
        app_id = _ask(f"{prefix} ID: ").strip()
        secret = getpass.getpass(f"{prefix} secret (input hidden): ", stream=sys.stderr).strip()
        try:
            if threads:
                auth.check_threads_app(app_id, secret)
            else:
                name = auth.check_app(app_id, secret)
        except NotAuthorized as e:
            _say(str(e))
            continue
        config.save_app_credentials(auth.PROVIDER, {app.id_key: app_id, app.secret_key: secret})
        _say("Meta knows the Threads app. Saved." if threads else f'Meta knows this app: "{name}". Saved.')
        return


def _facebook(want: Want, *, no_browser: bool, shown_dashboard: bool) -> str:
    """The login to carry on with: the stored one, or a new browser sign-in."""
    current = _facebook_login()
    if current and want.adding:
        before = _asset_ids()
        for login_id, login in logins.load().items():
            if login.get("kind") != "threads":
                # A login Meta no longer accepts finds nothing; the browser sign-in below replaces it.
                with contextlib.suppress(NotAuthorized):
                    auth.rediscover(login_id, login)
        status = logins.status()
        new = [
            _label(name, entry.username, entry.name)
            for name in (FB, IG)
            for entry in status.assets.get(name, [])
            if entry.id not in before
        ]
        if new:
            _say(f"New with your current sign-in: {', '.join(new)}")
            return current[0]
        _say(f"Nothing new with your current sign-in. Opening Facebook so you can choose more.\n{OTHER_MANAGER}")
    elif current and not want.redo:
        return current[0]
    elif not current and not shown_dashboard:
        _say(f"\nBefore you sign in, check the app. {CHECK_THE_APP}\n{setup.facebook_steps()}")
        _ask("Press Enter when done: ")
    return _sign_in(no_browser=no_browser, leads=want.leads)


def _sign_in(*, no_browser: bool, rerequest: bool = False, leads: bool = False) -> str:
    while True:
        state = secrets.token_urlsafe(16)
        got = _consent(auth.login_url(state, rerequest=rerequest, leads=leads), no_browser=no_browser)
        if got.get("error"):
            if got["error"] == "access_denied":
                _say("Facebook sign-in was cancelled.")
            else:
                _say(f"Facebook returned an error: {got.get('error_description') or got['error']}.")
            _ask("Press Enter to open the sign-in again: ")
            continue
        if got.get("state") != state or not got.get("code"):
            _say("That address isn't from this sign-in. Sign in again.")
            continue
        token = auth.exchange(got["code"])
        pasted = auth.inspect(token)
        try:
            login_id = auth.save(pasted, declined=auth.declined(token))
        except NotAuthorized as e:
            if e.reason != "no_pages":
                raise
            _say(NO_PAGE)
            _ask("Press Enter to sign in again: ")
            rerequest = True
            continue
        login = logins.load()[login_id]
        found = ", ".join(
            _label(entry["platform"], entry.get("username"), entry.get("name")) for entry in login.get("assets", [])
        )
        _say(f"Signed in as {login.get('name') or login_id}. Found {found}. Page tokens never expire.")
        return login_id


def _consent(url: str, *, no_browser: bool) -> dict[str, str]:
    """The callback query: from the listener, or from the address the user pastes."""
    if no_browser:
        _say(f"\nOpen Facebook's sign-in in any browser:\n  {url}\n{CONSENT_STEPS}")
        while True:
            landed = _ask(
                "Afterwards the browser lands on a localhost page that won't load. Paste its address here "
                "(Enter for help): "
            )
            if landed.strip():
                return callback.parse(landed)
            _say(FACEBOOK_HELP)
    with callback.listening() as listener:
        _say(f"\nFacebook's sign-in opens in your browser. If it doesn't, open:\n  {url}\n{CONSENT_STEPS}")
        webbrowser.open(url)
        while True:
            _say("Waiting for Facebook… If the browser shows an error instead, press Enter for help.")
            if (got := callback.wait(listener)) is not None:
                return got
            _say(FACEBOOK_HELP)
            _ask("Fix it, then press Enter to open the sign-in again: ")
            webbrowser.open(url)


def _permissions(login_id: str, want: Want, *, no_browser: bool) -> str:
    """Name what Meta didn't grant; Enter signs in again asking for it, s skips it for good."""
    while True:
        if logins.load()[login_id].get("kind") != "oauth" or _settled(login_id, want.platforms & {FB, IG}, FB):
            return login_id
        login_id = _sign_in(no_browser=no_browser, rerequest=True, leads=want.leads)


def _settled(login_id: str, platforms: set[str], sign_in: str) -> bool:
    """True once the login has every permission `platforms` use or the user skips the rest; False to sign in
    again."""
    login = logins.load()[login_id]
    missing = sorted(_missing(login, platforms) - set(login.get("skipped", [])))
    if not missing:
        return True
    lines = ["Meta didn't grant everything skit uses. These commands won't work:"]
    for scope in missing:
        lines.append(f"  {', '.join(setup.commands_needing(scope, platforms))}: needs {scope}")
    if unticked := [scope for scope in missing if scope in login.get("declined", [])]:
        lines.append(
            f"You unticked {', '.join(unticked)} in Facebook's dialog. Signing in again asks for "
            f"{'it' if len(unticked) == 1 else 'them'} again."
        )
    fixes = dict.fromkeys(setup.fix(scope) for scope in missing if scope not in unticked)
    if fixes:
        lines.append(f"Add them to your app ({setup.APPS}), then sign in again:")
        lines += [f"  {text}" for text in fixes]
    _say("\n".join(lines))
    if _ask("Press Enter to sign in again, or s to skip (skit won't ask again): ").strip().lower() == "s":
        logins.update(login_id, {"skipped": sorted({*login.get("skipped", []), *missing})})
        _say(f"Noted in the login. `skit auth login {sign_in}` brings it back once Meta grants it.")
        return True
    return False


def _link_instagram(login_id: str, want: Want, *, no_browser: bool) -> None:
    """Instagram works only through a linked Page: show how to link one, then check again."""
    if IG not in want.platforms:
        return
    while True:
        login = logins.load()[login_id]
        if logins.status().assets.get(IG) or "instagram" in login.get("skipped", []):
            return
        pages = ", ".join(entry.get("name") or entry["id"] for entry in login["assets"] if entry["platform"] == FB)
        _say(LINK_INSTAGRAM.format(pages=pages or "your Pages"))
        answer = _ask("Press Enter to check again, r to sign in again, or s to skip: ").strip().lower()
        if answer == "s":
            logins.update(login_id, {"skipped": sorted({*login.get("skipped", []), "instagram"})})
            _say("Noted in the login. `skit auth refresh` finds the account once it is linked.")
            return
        if answer == "r":
            login_id = _sign_in(no_browser=no_browser, rerequest=True, leads=want.leads)
            continue
        found = [entry for entry in auth.rediscover(login_id, login) if entry["platform"] == IG]
        if found:
            _say(
                f"Found Instagram {', '.join(_label(IG, entry.get('username'), entry.get('name')) for entry in found)}."
            )
            return
        _say(
            "Still no Instagram account on the Page. A new link can take a minute to show up. If you picked Pages "
            'in Facebook\'s dialog instead of "All current and future", press r to share the account with skit.'
        )


def _threads(want: Want, *, no_browser: bool, shown_dashboard: bool) -> None:
    """Threads' sign-in. Its redirect is https, which nothing here can serve, so the landed address is pasted back."""
    connected = _threads_logins()
    if connected and not want.adding and not want.redo and not _any_failed(connected):
        return
    if not connected and not shown_dashboard:
        _say(f"\nBefore you sign in to Threads, check the app. {CHECK_THE_APP}\n{setup.threads_steps()}")
        _ask("Press Enter when done: ")
    while True:
        state = secrets.token_urlsafe(16)
        url = auth.threads_login_url(state)
        if no_browser:
            lines = ["\nOpen Threads' sign-in in any browser:", f"  {url}"]
        else:
            lines = ["\nThreads' sign-in opens in your browser. If it doesn't, open:", f"  {url}"]
        if connected and want.adding:
            lines.append(SWITCH_FIRST)
        _say("\n".join([*lines, THREADS_CONSENT]))
        if not no_browser:
            webbrowser.open(url)
        landed = _ask("Paste that address here (Enter for help): ")
        if not landed.strip():
            _say(THREADS_HELP)
            _ask("Fix it, then press Enter to open the sign-in again: ")
            continue
        got = callback.parse(landed)
        if got.get("error"):
            if got["error"] == "access_denied":
                _say("Threads sign-in was cancelled.")
            else:
                _say(f"Threads returned an error: {got.get('error_description') or got['error']}.")
            continue
        if got.get("state") != state or not got.get("code"):
            _say("That address isn't from this sign-in. Sign in again.")
            continue
        pasted = auth.inspect(auth.threads_exchange(got["code"]))
        login_id = auth.save(pasted)
        login = logins.load()[login_id]
        who = _label(TH, login.get("username"), login.get("name")) or login_id
        if login_id in connected:
            _say(
                f"Signed in as {who} again: already connected, so skit only renewed its token. To add a different "
                "account, switch to it or log out of Threads in the browser first."
            )
        else:
            _say(f"Signed in to Threads as {who}. skit renews its 60-day token as it uses it.")
        if _settled(login_id, {TH}, TH):
            return


def _facebook_login() -> tuple[str, dict] | None:
    """The newest Facebook login: the one a sign-in renews and whose permissions count."""
    found = [(login_id, login) for login_id, login in logins.load().items() if login.get("kind") != "threads"]
    return max(found, key=lambda item: item[1].get("issued_at") or 0) if found else None


def _threads_logins() -> dict[str, dict]:
    return {login_id: login for login_id, login in logins.load().items() if login.get("kind") == "threads"}


def _any_failed(found: dict[str, dict]) -> bool:
    return any((login.get("check") or {}).get("valid") is False for login in found.values())


def _missing(login: dict, platforms: set[str]) -> set[str]:
    return setup.used_scopes(platforms) - set(login.get("scopes", []))


def _asset_ids() -> set[str]:
    return {entry.id for entries in logins.status().assets.values() for entry in entries}


def _label(platform: str, username: str | None, name: str | None) -> str:
    if platform == FB:
        return name or username or ""
    return f"@{username}" if username else name or ""


def _say(text: str) -> None:
    print(text, file=sys.stderr)


def _ask(prompt: str) -> str:
    """A line from the user; the prompt goes to stderr, since stdout carries only the result."""
    print(prompt, end="", file=sys.stderr, flush=True)
    return input()
