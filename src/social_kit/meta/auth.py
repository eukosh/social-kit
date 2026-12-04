"""Meta logins: Facebook Login's code exchange, pasted tokens checked with `debug_token`, asset discovery, and live
checks of stored logins.

Facebook tokens (system user or user) are debugged with the app token `{app_id}|{app_secret}`, Threads
tokens with `TH|{threads_app_id}|{threads_app_secret}`; app-token calls carry no `appsecret_proof`.
"""

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from ..core import config, logins
from ..core.assets import Asset
from ..core.errors import InvalidRequest, NetworkError, NotAuthorized, SkitError
from . import graph, setup
from .graph import FACEBOOK_HOST, THREADS_HOST

PROVIDER = "meta"
REFRESH_AFTER = logins.DAY
REFRESH_WITHIN = 30 * logins.DAY
"""A Threads token is refreshed on use once it is REFRESH_AFTER seconds old and within REFRESH_WITHIN of expiry."""
PAGE_FIELDS = "id,name,username,access_token,instagram_business_account{id,username,name}"
NO_PAGES = (
    "This token sees no Facebook Page. In Business settings, assign the Page to the system user (its linked "
    "Instagram account comes with it), then paste the same token again; if it still sees nothing, generate a new "
    "token."
)
KEEP_NEVER = "A system-user token generated with Expiration: Never doesn't expire."
INACTIVE_APP = (
    "Meta invalidates the tokens of an app that made no API calls for 90 days. Run `skit auth login` again; "
    "any skit command keeps the app active."
)
SYSTEM_USER_STEPS = """\
Paste a system-user token. To make one, in Business settings (https://business.facebook.com/latest/settings/system_users):
  1. Pick the business portfolio that owns your Page and app, and add a system user named social-kit (Employee).
  2. Assign assets: your Page without full control (its linked Instagram account comes with it), and your app with
     full control.
  3. Generate token: pick your app, Expiration: Never, and untick every permission the dialog marks as not added to
     the app (keeping one would add it and accept the Product Catalog Terms).
A long-lived Threads token goes in the same way."""
THREADS_STEPS = """\
Paste a long-lived Threads token: in your app's dashboard, Use cases > Access the Threads API > Settings >
User Token Generator, generate a token for your Threads account."""
REVOKE = (
    "skit deleted only its local copy. To revoke access too: Facebook Settings > Business Integrations "
    "(https://www.facebook.com/settings/?tab=business_tools) for Facebook Login, Business settings > System users > "
    "Revoke tokens for a system user, and Threads Settings > Account > Website permissions for Threads."
)


@dataclass(frozen=True)
class App:
    """One of the Meta app's two credential pairs, and the host its tokens are checked on."""

    host: str
    id_key: str
    secret_key: str
    token_prefix: str
    login_prefix: str
    title: str

    def variables(self) -> str:
        return " and ".join(f"SKIT_{PROVIDER}_{key}".upper() for key in (self.id_key, self.secret_key))


FACEBOOK = App(FACEBOOK_HOST, "app_id", "app_secret", "", "facebook", "Facebook")
THREADS = App(THREADS_HOST, "threads_app_id", "threads_app_secret", "TH|", "threads", "Threads")


def app_for_token(token: str) -> App:
    """Threads user tokens start with TH; Facebook ones (EAA…) don't."""
    return THREADS if token.startswith("TH") else FACEBOOK


def app_for_platform(name: str) -> App:
    """Threads signs in with its own app pair; Instagram and Facebook through Facebook Login."""
    return THREADS if name == setup.TH else FACEBOOK


def app_for_login(login: dict) -> App:
    return THREADS if login.get("kind") == "threads" else FACEBOOK


def missing_credentials(app: App) -> list[str]:
    return [key for key in (app.id_key, app.secret_key) if not config.app_credential(PROVIDER, key)]


@dataclass(frozen=True)
class Pasted:
    """A pasted token Meta confirmed, not yet saved."""

    app: App
    token: str
    kind: str
    debug: dict
    credentials: dict[str, str]
    """The app credentials it was checked with."""
    new_credentials: bool
    """The credentials came from the user just now and are saved with the login."""

    @property
    def expires_at(self) -> int:
        return int(self.debug.get("expires_at") or 0)


def inspect(token: str, credentials: dict[str, str] | None = None) -> Pasted:
    """Check a pasted token with Meta: valid, issued by this app, and of a kind skit can use."""
    token = token.strip()
    if not token:
        raise InvalidRequest("No token was pasted.")
    app = app_for_token(token)
    if credentials:
        given = dict(credentials)
    else:
        if missing_credentials(app):
            raise NotAuthorized(
                f"No {app.title} app credentials are set up. Set {app.variables()}, "
                "or run `skit auth login --token` in a terminal to enter them."
            )
        given = {key: str(config.app_credential(PROVIDER, key)) for key in (app.id_key, app.secret_key)}
    data = _debug(app, given, token)
    app_id = given[app.id_key]
    if data.get("app_id") and str(data["app_id"]) != app_id:
        raise NotAuthorized(
            f"This token belongs to another app ({data.get('application') or data['app_id']}), not to your "
            f"app {app_id}. Generate the token for your own app and paste it again.",
            reason="token_other_app",
        )
    if not data.get("is_valid"):
        reason = (data.get("error") or {}).get("message") or "no reason given"
        raise NotAuthorized(f"Meta says this token isn't valid ({reason}). Generate a new one and paste it again.")
    kind = "threads" if app is THREADS else _facebook_kind(data)
    return Pasted(app, token, kind, data, given, new_credentials=bool(credentials))


def _facebook_kind(data: dict) -> str:
    kind = str(data.get("type") or "SYSTEM_USER").upper().replace(" ", "_")
    if kind == "PAGE":
        raise InvalidRequest("That's a Page token. Paste the system user's token; skit reads the Page tokens from it.")
    return "oauth" if kind == "USER" else "system_user"


def check_app(app_id: str, secret: str) -> str:
    """Meta's name for the app, which proves the id and secret belong together."""
    try:
        answer = graph.send(
            "GET", _url(FACEBOOK_HOST, f"/{app_id}"), {"fields": "id,name", "access_token": f"{app_id}|{secret}"}
        )
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(
            "Meta rejected that App ID and secret. Both are on App settings → Basic in your app's dashboard; "
            "click Show to reveal the secret.",
            reason="app_rejected",
            details=e.details,
        ) from e
    return str(answer.get("name") or app_id)


def check_threads_app(app_id: str, secret: str) -> None:
    """Threads grants an app token only for a matching id and secret."""
    params = {"client_id": app_id, "client_secret": secret, "grant_type": "client_credentials"}
    try:
        graph.send("GET", f"https://{THREADS_HOST}/oauth/access_token", params)
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(
            "Meta rejected that Threads app ID and secret. Make sure it's the Threads pair, not the app's own: "
            "both are on App settings → Basic, under Threads.",
            reason="app_rejected",
            details=e.details,
        ) from e


def login_url(state: str, *, rerequest: bool = False, leads: bool = False) -> str:
    """Facebook Login's consent page; `rerequest` asks again for permissions the user declined, `leads` for the
    lead permissions too."""
    params = {
        "client_id": config.app_credential(PROVIDER, FACEBOOK.id_key),
        "redirect_uri": setup.FACEBOOK_REDIRECT,
        "state": state,
        "response_type": "code",
        "scope": ",".join([*setup.FACEBOOK_SCOPES, *(setup.LEAD_SCOPES if leads else ())]),
    }
    if rerequest:
        params["auth_type"] = "rerequest"
    return f"https://www.facebook.com/{graph.VERSIONS[FACEBOOK_HOST]}/dialog/oauth?{urlencode(params)}"


def exchange(code: str) -> str:
    """The sign-in's code, traded for a short-lived user token and that for a long-lived one."""
    app = {
        "client_id": config.app_credential(PROVIDER, FACEBOOK.id_key),
        "client_secret": config.app_credential(PROVIDER, FACEBOOK.secret_key),
    }
    url = _url(FACEBOOK_HOST, "/oauth/access_token")
    try:
        short = graph.send("GET", url, {**app, "redirect_uri": setup.FACEBOOK_REDIRECT, "code": code})
        long = graph.send(
            "GET", url, {**app, "grant_type": "fb_exchange_token", "fb_exchange_token": short["access_token"]}
        )
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(f"Facebook refused the sign-in ({e}). Sign in again.", details=e.details) from e
    return str(long["access_token"])


def threads_login_url(state: str) -> str:
    """Threads' own consent page. Its redirect is https, so nothing listens there: the user pastes it back."""
    params = {
        "client_id": config.app_credential(PROVIDER, THREADS.id_key),
        "redirect_uri": setup.THREADS_REDIRECT,
        "state": state,
        "response_type": "code",
        "scope": ",".join(setup.THREADS_SCOPES),
    }
    return f"https://threads.com/oauth/authorize?{urlencode(params)}"


def threads_exchange(code: str) -> str:
    """The sign-in's code, traded for a short-lived Threads token and that for a 60-day one."""
    app_id = config.app_credential(PROVIDER, THREADS.id_key)
    secret = config.app_credential(PROVIDER, THREADS.secret_key)
    try:
        short = graph.send(
            "POST",
            f"https://{THREADS_HOST}/oauth/access_token",
            {
                "client_id": app_id,
                "client_secret": secret,
                "grant_type": "authorization_code",
                "redirect_uri": setup.THREADS_REDIRECT,
                "code": code,
            },
        )
        long = graph.send(
            "GET",
            f"https://{THREADS_HOST}/access_token",
            {"grant_type": "th_exchange_token", "client_secret": secret, "access_token": short["access_token"]},
        )
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(f"Threads refused the sign-in ({e}). Sign in again.", details=e.details) from e
    return str(long["access_token"])


def refresh_threads(login_id: str, login: dict) -> dict:
    """A new 60-day token for a Threads login, stored on the login and its account; returns the updated login.

    Meta refuses tokens under 24 h old or already expired."""
    old = login.get("token", "")
    try:
        answer = graph.send(
            "GET",
            f"https://{THREADS_HOST}/refresh_access_token",
            {"grant_type": "th_refresh_token", "access_token": old},
        )
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(f"Threads refused to renew the token ({e}).", details=e.details) from e
    token, now = str(answer["access_token"]), int(time.time())
    assets = [
        {**entry, "token": token} if entry.get("platform") == "threads" and entry.get("token") == old else entry
        for entry in login.get("assets", [])
    ]
    changes = {
        "token": token,
        "issued_at": now,
        "expires_at": now + int(answer.get("expires_in") or 0),
        "assets": assets,
    }
    logins.update(login_id, changes)
    return {**login, **changes}


def threads_token(asset: Asset) -> str:
    """The token a Threads call goes out with: refreshed first, silently, once it is at least 24 h old and within
    30 days of expiry. A refused refresh leaves the current token, which works until it expires."""
    login = logins.load().get(asset.login) or {}
    expires_at, now = int(login.get("expires_at") or 0), time.time()
    due = now - int(login.get("issued_at") or 0) >= REFRESH_AFTER and now < expires_at <= now + REFRESH_WITHIN
    if not due:
        return asset.token
    try:
        return refresh_threads(asset.login, login)["token"]
    except SkitError:
        return asset.token


def declined(token: str) -> list[str]:
    """Permissions the user unticked in Facebook's dialog."""
    secret = config.app_credential(PROVIDER, FACEBOOK.secret_key) or ""
    answer = _get(FACEBOOK_HOST, "/me/permissions", token, secret)
    return sorted(entry["permission"] for entry in answer.get("data", []) if entry.get("status") == "declined")


def save(pasted: Pasted, *, declined: list[str] | None = None) -> str:
    """Discover the token's assets and store the login; returns its id.

    `declined` comes from a browser sign-in. Skips stored earlier stay until Meta grants what was skipped.
    """
    secret = pasted.credentials[pasted.app.secret_key]
    who, found = _discover(pasted.app, pasted.token, secret)
    if pasted.app is FACEBOOK and not any(entry["platform"] == "facebook" for entry in found):
        raise NotAuthorized(NO_PAGES, reason="no_pages")
    data = pasted.debug
    login_id = f"{pasted.app.login_prefix}-{data['user_id']}"
    login = {
        "kind": pasted.kind,
        "app_id": pasted.credentials[pasted.app.id_key],
        "user_id": str(data["user_id"]),
        **who,
        "token": pasted.token,
        "issued_at": data.get("issued_at"),
        "expires_at": int(data.get("expires_at") or 0),
        "data_access_expires_at": int(data.get("data_access_expires_at") or 0),
        "scopes": data.get("scopes", []),
        "assets": found,
    }
    if pasted.kind == "oauth":
        login["choice"] = _choice(data)
    if declined is not None:
        login["declined"] = declined
    if skipped := still_skipped(logins.load().get(login_id, {}).get("skipped", []), login):
        login["skipped"] = skipped
    if pasted.new_credentials:
        config.save_app_credentials(PROVIDER, pasted.credentials)
    logins.save(login_id, login)
    return login_id


def _choice(debug: dict) -> str:
    """ "picked" when the user shared chosen assets (Meta lists their ids per scope), else "all" current and
    future. Read off `granular_scopes`; unverified live."""
    picked = any(entry.get("target_ids") for entry in debug.get("granular_scopes") or [])
    return "picked" if picked else "all"


def rediscover(login_id: str, login: dict) -> list[dict]:
    """Read the login's assets again with its stored token; returns them."""
    app = app_for_login(login)
    secret = config.app_credential(PROVIDER, app.secret_key)
    if not secret:
        raise NotAuthorized(f"No {app.title} app credentials are set up. Set {app.variables()}.")
    who, found = _discover(app, login.get("token", ""), secret)
    changes: dict[str, Any] = {**who, "assets": found}
    if "skipped" in login:
        changes["skipped"] = still_skipped(login["skipped"], {**login, "assets": found})
    logins.update(login_id, changes)
    return found


def still_skipped(skipped: list[str], login: dict) -> list[str]:
    """What stays skipped: permissions still not granted, and "instagram" while no Instagram account is linked."""
    granted = set(login.get("scopes", []))
    linked = any(entry.get("platform") == "instagram" for entry in login.get("assets", []))
    return [item for item in skipped if (not linked if item == "instagram" else item not in granted)]


def check(login_id: str, login: dict) -> None:
    """One `debug_token` on the login's token, recorded as its last live check."""
    app = app_for_login(login)
    credentials = {key: config.app_credential(PROVIDER, key) or "" for key in (app.id_key, app.secret_key)}
    result: dict[str, Any] = {"at": int(time.time())}
    changes: dict[str, Any] = {}
    try:
        data = _debug(app, credentials, login.get("token", ""))
    except NetworkError:
        raise
    except SkitError as e:
        result |= {"valid": False, "error": str(e)}
    else:
        result["valid"] = bool(data.get("is_valid"))
        if not result["valid"]:
            result["error"] = (data.get("error") or {}).get("message") or "Meta reports the token as not valid."
        changes = {key: int(data[key] or 0) for key in ("expires_at", "data_access_expires_at") if key in data}
    if "inactive" in result.get("error", "").lower():
        result["error"] += f" {INACTIVE_APP}"
    logins.update(login_id, {**changes, "check": result, "previous_check": login.get("check")})


def _debug(app: App, credentials: dict[str, str], token: str) -> dict:
    app_token = f"{app.token_prefix}{credentials[app.id_key]}|{credentials[app.secret_key]}"
    try:
        answer = graph.send("GET", _url(app.host, "/debug_token"), {"input_token": token, "access_token": app_token})
    except NetworkError:
        raise
    except SkitError as e:
        raise NotAuthorized(
            f"Meta refused to check the token with app {credentials[app.id_key]} ({e}). "
            f"Check the {app.title} app id and secret.",
            details=e.details,
        ) from e
    return answer.get("data") or {}


def _discover(app: App, token: str, secret: str) -> tuple[dict, list[dict]]:
    """Who the token belongs to, and the assets it exposes."""
    if app is THREADS:
        me = _get(app.host, "/me", token, secret, fields="id,username,name")
        entry = {"platform": "threads", "id": str(me["id"]), "username": me.get("username"), "name": me.get("name")}
        who = {"username": me.get("username"), "name": me.get("name")}
        return _present(who), [_present({**entry, "token": token})]
    me = _get(app.host, "/me", token, secret, fields="id,name")
    pages = _all(app.host, "/me/accounts", token, secret, fields=PAGE_FIELDS, limit=100)
    found = [
        _present(
            {
                "platform": "facebook",
                "id": str(page["id"]),
                "name": page.get("name"),
                "username": page.get("username"),
                "token": page.get("access_token"),
            }
        )
        for page in pages
    ]
    for page in pages:
        if linked := page.get("instagram_business_account"):
            found.append(
                _present(
                    {
                        "platform": "instagram",
                        "id": str(linked["id"]),
                        "username": linked.get("username"),
                        "name": linked.get("name"),
                        "via": str(page["id"]),
                    }
                )
            )
    return _present({"name": me.get("name")}), found


def _get(host: str, path: str, token: str, secret: str, **params: Any) -> dict:
    signed = {**params, "access_token": token, "appsecret_proof": graph.appsecret_proof(secret, token)}
    return graph.send("GET", _url(host, path), signed)


def _all(host: str, path: str, token: str, secret: str, **params: Any) -> list[dict]:
    items: list[dict] = []
    while True:
        page = _get(host, path, token, secret, **params)
        items += page.get("data", [])
        paging = page.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not after:
            return items
        params["after"] = after


def _url(host: str, path: str) -> str:
    return f"https://{host}/{graph.VERSIONS[host]}{path}"


def _present(values: dict) -> dict:
    return {key: value for key, value in values.items() if value is not None}
