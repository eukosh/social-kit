"""What is ready and what the user still has to do, for an agent: `skit auth guide` and the MCP `setup_guide`.

Local files only, plus whether cloudflared is installed. Sign-ins and credentials stay in the user's terminal, so
every step that needs one says to run `skit auth login` there.
"""

from pydantic import BaseModel, Field

from ..core import cloudflared, logins
from ..core.platforms import PLATFORMS
from . import auth, setup

FB, IG, TH = setup.FB, setup.IG, setup.TH


class Step(BaseModel):
    title: str
    tasks: list[str]


class Guide(BaseModel):
    ready: dict[str, bool] = Field(description="Per platform: at least one asset is logged in.")
    defaults: dict[str, str] = Field(description="Per platform, the asset commands act as when none is named.")
    skipped: list[str] = Field(
        [], description="What the user chose to skip at sign-in (permissions, or instagram); not asked again."
    )
    cloudflared: str = Field(description="Its version, or not installed.")
    steps: list[Step] = Field(description="What is left, in order. Empty when everything is set up.")


def guide() -> Guide:
    status = logins.status()
    ready = {name: bool(status.assets.get(name)) for name in PLATFORMS}
    facebook = _facebook_login()
    skipped = sorted(facebook.get("skipped", [])) if facebook else []
    steps: list[Step] = []
    open_sign_ins = [name for name, done in ((FB, facebook), (TH, ready[TH])) if not done]
    if open_sign_ins:
        if auth.missing_credentials(auth.FACEBOOK):
            steps.append(
                Step(title="Set up the Meta app (one dashboard pass)", tasks=setup.dashboard_steps(set(open_sign_ins)))
            )
        else:
            checks = [task for name in open_sign_ins for task in setup.steps_for(name)]
            steps.append(Step(title="Check the app", tasks=[*checks, "skit can't read these settings."]))
        steps.append(Step(title="Sign in", tasks=_sign_in(open_sign_ins)))
    if facebook and (missing := sorted(setup.used_scopes({FB, IG}) - {*facebook.get("scopes", []), *skipped})):
        steps.append(Step(title="Grant the missing permissions", tasks=_grant(missing, facebook)))
    if facebook and not ready[IG] and IG not in skipped:
        tasks = [*setup.LINK_INSTAGRAM, setup.PROFESSIONAL, "Then run `skit auth refresh`."]
        steps.append(Step(title="Link Instagram to a Page", tasks=tasks))
    version = cloudflared.version()
    if not version:
        steps.append(
            Step(title="Install cloudflared", tasks=[f"{cloudflared.install_line()}: {setup.CLOUDFLARED_NEEDED_FOR}."])
        )
    return Guide(
        ready=ready,
        defaults={
            name: _label(name, entry.username, entry.name, entry.id)
            for name, entries in status.assets.items()
            for entry in entries
            if entry.default
        },
        skipped=skipped,
        cloudflared=version or "not installed",
        steps=steps,
    )


def _sign_in(platforms: list[str]) -> list[str]:
    command = "skit auth login" if len(platforms) > 1 else f"skit auth login {platforms[0]}"
    return [
        (
            f"Run `{command}` in a terminal, yourself: it asks for the app ID and secret it doesn't have yet, then "
            "opens the sign-in in the browser. Credentials and sign-ins never go through the agent."
        ),
        "Over SSH, add --no-browser: it prints the link, and you paste back the address the browser lands on.",
        "With a system-user token (Facebook and Instagram) or a long-lived Threads token: `skit auth login --token`.",
    ]


def _grant(missing: list[str], login: dict) -> list[str]:
    commands = dict.fromkeys(command for scope in missing for command in setup.commands_needing(scope, {FB, IG}))
    unticked = [scope for scope in missing if scope in login.get("declined", [])]
    fixes = dict.fromkeys(setup.fix(scope) for scope in missing if scope not in unticked)
    again = (
        "Then generate a new system-user token with them and run `skit auth login --token` in a terminal."
        if login.get("kind") == "system_user"
        else "Then run `skit auth login facebook` in a terminal: signing in again asks Meta for them again."
    )
    return [
        f"Not granted: {', '.join(missing)}. These commands won't work: {', '.join(commands)}.",
        *([f"Unticked in Facebook's dialog: {', '.join(unticked)}."] if unticked else []),
        *([f"Add them to your app ({setup.APPS}):", *fixes] if fixes else []),
        again,
    ]


def _facebook_login() -> dict | None:
    """The newest Facebook login: the one a sign-in renews and whose permissions count."""
    found = [login for login in logins.load().values() if login.get("kind") != "threads"]
    return max(found, key=lambda login: login.get("issued_at") or 0) if found else None


def _label(platform: str, username: str | None, name: str | None, asset_id: str) -> str:
    handle = (name or username) if platform == FB else (f"@{username}" if username else name)
    return f"{handle} ({asset_id})" if handle else asset_id
