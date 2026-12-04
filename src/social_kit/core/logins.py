"""The login store and the default asset per platform, and the status skit reports about them. Local only.

A login file is `logins/<login-id>.json`; `defaults.json` maps a platform to its default asset id. Every
change runs under the config lock, and afterwards no default points at an asset no login exposes.
"""

import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import assets, config, operation
from .errors import InvalidRequest, NotFound
from .models import Time
from .platforms import PLATFORMS, Platform

DAY = 86400
CHECK_FRESH = DAY
WARN_DAYS = 7


def logins_dir() -> Path:
    return config.config_dir() / "logins"


def defaults_path() -> Path:
    return config.config_dir() / "defaults.json"


def load() -> dict[str, dict]:
    """Every stored login by id."""
    return {path.stem: config.read_json(path) for path in sorted(logins_dir().glob("*.json"))}


def save(login_id: str, login: dict) -> None:
    """Store the login; its first asset on a platform without a default becomes that default."""
    with config.locked():
        config.write_json(logins_dir() / f"{login_id}.json", login)
        _settle_defaults(first=login.get("assets", []))


def update(login_id: str, changes: dict) -> None:
    """Merge `changes` into a stored login, unless it was deleted meanwhile; defaults settle as in `save`."""
    with config.locked():
        path = logins_dir() / f"{login_id}.json"
        if not (login := config.read_json(path)):
            return
        login.update(changes)
        config.write_json(path, login)
        _settle_defaults(first=changes.get("assets"))


def delete(login_ids: list[str]) -> None:
    with config.locked():
        for login_id in login_ids:
            config.remove(logins_dir() / f"{login_id}.json")
        _settle_defaults()


def switch(platform: Platform, ref: str) -> None:
    variable = f"SKIT_{platform.name.upper()}"
    if os.environ.get(variable, "").strip():
        raise InvalidRequest(
            f"{variable} is set and overrides the default {platform.asset_kind}. Unset it, then switch again."
        )
    asset = assets.find(platform, ref)
    with config.locked():
        stored = config.read_json(defaults_path())
        config.write_json(defaults_path(), {**stored, platform.name: asset.id})


def find_logins(ref: str | None, *, everything: bool = False) -> list[str]:
    """The logins `ref` names by login id, account id, username or name, or any asset of theirs."""
    stored = load()
    if everything:
        return list(stored)
    if not stored:
        raise NotFound("No login is stored. Run `skit auth login`.")
    if ref is None or not ref.strip():
        if len(stored) == 1:
            return list(stored)
        raise InvalidRequest(
            f"Several logins are stored: {_login_labels(stored)}. Name one (username, Page name or id), or pass --all.",
            details={"logins": list(stored)},
        )
    wanted = ref.strip().casefold().removeprefix("@")
    matches = [login_id for login_id, login in stored.items() if wanted in _names(login_id, login)]
    if len(matches) == 1:
        return matches
    if matches:
        raise InvalidRequest(
            f"{ref!r} matches several logins: {', '.join(matches)}. Name one by its login id.",
            details={"logins": matches},
        )
    raise NotFound(f"No login matches {ref!r}. Logins: {_login_labels(stored)}.", details={"logins": list(stored)})


def _names(login_id: str, login: dict) -> set[str]:
    values = [login_id, login.get("user_id"), login.get("name"), login.get("username")]
    for entry in login.get("assets", []):
        values += [entry.get("id"), entry.get("name"), entry.get("username")]
    return {str(value).casefold().removeprefix("@") for value in values if value}


def _login_labels(stored: dict[str, dict]) -> str:
    return ", ".join(f"{login_id} ({_who(login)})" if _who(login) else login_id for login_id, login in stored.items())


def _who(login: dict) -> str | None:
    return f"@{login['username']}" if login.get("username") else login.get("name")


def _settle_defaults(first: list[dict] | None = None) -> None:
    """Drop defaults pointing at assets no login exposes; give platforms without one the first of `first`."""
    exposed: dict[str, set[str]] = {}
    for login in load().values():
        for entry in login.get("assets", []):
            if entry.get("id"):
                exposed.setdefault(str(entry.get("platform")), set()).add(str(entry["id"]))
    stored = config.read_json(defaults_path())
    settled = {name: str(value) for name, value in stored.items() if str(value) in exposed.get(name, set())}
    for entry in first or []:
        if entry.get("id") and entry.get("platform") not in settled:
            settled[str(entry["platform"])] = str(entry["id"])
    if settled != stored:
        config.write_json(defaults_path(), settled)


class LoginStatus(BaseModel):
    id: str
    kind: str | None = None
    who: str | None = Field(None, description="Name or @username of the account the login belongs to.")
    app_id: str | None = Field(None, description="The app that issued it.")
    issued_at: Time | None = None
    expires_at: Time | None = Field(None, description="Absent when the token never expires.")
    days_left: int | None = None
    data_access_expires_at: Time | None = Field(None, description="When Meta's data access for it ends, if ever.")
    scopes: list[str] = []
    missing: list[str] = Field([], description="Permissions skit's commands use that the login wasn't granted.")
    declined: list[str] = []
    skipped: list[str] = []
    checked_at: Time | None = None
    check: Literal["passed", "failed", "unchecked"] = Field(
        "unchecked", description="The last live check; unchecked when there was none in the last 24 hours."
    )
    regressed: bool | None = Field(None, description="True when it passed its previous check and failed its latest.")
    warning: str | None = None
    note: str | None = None


class AssetStatus(BaseModel):
    id: str
    username: str | None = None
    name: str | None = None
    login: str = Field(description="The login serving it.")
    default: bool | None = None


class Status(BaseModel):
    config_dir: str
    app: dict[str, dict[str, str]] = Field(description="App credentials per provider; secrets show as 'set'.")
    logins: list[LoginStatus]
    assets: dict[str, list[AssetStatus]] = Field(description="Assets per platform.")
    defaults: dict[str, str] = Field(
        description="Per platform, the id of the asset commands act as when none is named; absent when they'd ask."
    )
    note: str | None = None


def status(note: str | None = None) -> Status:
    stored = load()
    defaults: dict[str, str] = {}
    by_platform: dict[str, list[AssetStatus]] = {}
    for platform in PLATFORMS.values():
        seen = assets.logged_in(platform)
        if seen:
            if chosen := assets.default(platform):
                defaults[platform.name] = chosen.id
            by_platform[platform.name] = [
                AssetStatus(
                    id=item.asset.id,
                    username=item.asset.username,
                    name=item.asset.name,
                    login=item.asset.login,
                    default=item.asset.id == defaults.get(platform.name) or None,
                )
                for item in seen
            ]
    return Status(
        config_dir=str(config.config_dir()),
        app=_app(),
        logins=[_login_status(login_id, login) for login_id, login in stored.items()],
        assets=by_platform,
        defaults=defaults,
        note=note,
    )


def _app() -> dict[str, dict[str, str]]:
    shown: dict[str, dict[str, str]] = {}
    providers = {platform.provider: platform for platform in PLATFORMS.values()}
    stored = config.read_json(config.config_dir() / "app.json")
    for provider in sorted({*providers, *stored}):
        keys = sorted(
            {*stored.get(provider, {}), *(p.app_id_key for p in PLATFORMS.values() if p.provider == provider)}
        )
        values = {key: config.app_credential(provider, key) for key in keys}
        shown[provider] = {key: "set" if "secret" in key else value for key, value in values.items() if value}
    return shown


def _login_status(login_id: str, login: dict) -> LoginStatus:
    now = time.time()
    expires = int(login.get("expires_at") or 0) or None
    data_access = int(login.get("data_access_expires_at") or 0) or None
    platforms = [PLATFORMS[name] for name in _platforms(login) if name in PLATFORMS]
    warnings = []
    days_left = None
    if expires:
        days_left = max(0, int((expires - now) // DAY))
        if expires <= now:
            warnings.append(f"The token expired on {_date(expires)}. Run `skit auth login` again.")
        elif days_left < WARN_DAYS:
            warnings.append(f"The token expires in {days_left} days, on {_date(expires)}.")
    if other := [platform for platform in platforms if not assets.issuing_app_matches(login, platform)]:
        warnings.append(
            f"Issued by app {login.get('app_id')}, not the app skit is set up with now. "
            f"Run `skit auth login {other[0].name}` again."
        )
    check = login.get("check") or {}
    checked_at = check.get("at")
    if not checked_at or now - checked_at > CHECK_FRESH:
        verdict = "unchecked"
    else:
        verdict = "passed" if check.get("valid") else "failed"
    if verdict == "failed" and check.get("error"):
        warnings.append(f"The last live check failed: {check['error']}")
    previous = login.get("previous_check") or {}
    notes = [platform.data_access_note for platform in platforms if platform.data_access_note]
    note = notes[0].format(date=_date(data_access)) if notes and data_access else None
    granted = set(login.get("scopes", []))
    used = {
        scope
        for info in map(operation.info, operation.OPERATIONS)
        if info.platform in platforms
        for scope in info.scopes
        if scope not in info.platform.optional_scopes
    }
    return LoginStatus(
        id=login_id,
        kind=login.get("kind"),
        who=_who(login),
        app_id=str(login["app_id"]) if login.get("app_id") else None,
        issued_at=_time(login.get("issued_at")),
        expires_at=_time(expires),
        days_left=days_left,
        data_access_expires_at=_time(data_access),
        scopes=sorted(granted),
        missing=sorted(used - granted),
        declined=login.get("declined", []),
        skipped=login.get("skipped", []),
        checked_at=_time(checked_at),
        check=verdict,
        regressed=bool(previous.get("valid") and check and not check.get("valid")) or None,
        warning=" ".join(warnings) or None,
        note=note,
    )


def _platforms(login: dict) -> list[str]:
    return list(dict.fromkeys(str(entry.get("platform")) for entry in login.get("assets", [])))


def _time(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if value else None


def _date(value: int) -> str:
    return datetime.fromtimestamp(value, UTC).strftime("%Y-%m-%d")
