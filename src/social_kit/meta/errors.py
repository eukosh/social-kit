"""Meta's error responses as skit errors, from the table in the spec's Errors section.

Subcodes match before codes: the first row whose subcode matches wins, then the first row whose code matches.
"""

import re
from dataclasses import dataclass
from typing import Any

import httpx

from ..core.assets import Asset
from ..core.errors import Forbidden, InvalidRequest, NetworkError, NotAuthorized, NotFound, RateLimited, SkitError
from ..core.operation import OperationInfo
from . import setup, usage

THREADS_HOST = "graph.threads.net"
INSTAGRAM_DM_NOTE = (
    "Unless your app passed App Review, this shows only conversations with people who hold a role on your app. "
    "See the Instagram app for the rest."
)
WINDOW_HINT = "The reply window has closed; within 7 days of their last message, send with --human-agent."
FINAL_HINT = "Retrying through another login, --as or the MCP server won't get around it."
FINAL_REASONS = {"blocked_by_meta", "rate_limit", "publish_limit", "account_checkpoint", "role_required"}
# Unpinned: Meta documents no code or text for the Threads publishing quota. Pin it from a recorded refusal.
THREADS_QUOTA = re.compile(r"\b(quota|publishing limit|posting limit)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Row:
    error: type[SkitError]
    reason: str | None
    hint: str = ""
    codes: tuple[int, ...] = ()
    subcodes: tuple[int, ...] = ()


PUBLISH_LIMIT = Row(
    RateLimited,
    "publish_limit",
    "The publishing limit is reached; run `{platform}post quota` to see when it frees up.",
    subcodes=(2207042,),
)
UNAVAILABLE = Row(NetworkError, "meta_unavailable", codes=(1, 2))
TABLE = [
    Row(
        NotAuthorized,
        "account_checkpoint",
        "Meta has put a checkpoint on the account: sign in on facebook.com or instagram.com and clear it.",
        subcodes=(459, 464, 2207050),
    ),
    Row(
        NotAuthorized,
        "page_role_missing",
        "The person behind this login lost their role on the Page. Restore it, then run `skit auth login`.",
        subcodes=(492,),
    ),
    Row(
        Forbidden,
        "role_required",
        "In development mode Meta only lets the app reach people who hold a role on it.",
        subcodes=(2018028,),
    ),
    Row(
        Forbidden,
        "reply_window_closed",
        WINDOW_HINT,
        subcodes=(2018278, 2534022),
    ),
    Row(Forbidden, "blocked_by_meta", "Meta flagged the action as spam. Stop for now.", subcodes=(2207051,)),
    PUBLISH_LIMIT,
    Row(NotFound, None, subcodes=(33,)),
    Row(
        InvalidRequest,
        "media_unreachable",
        "Meta could not fetch the media; check the URL is public and reachable.",
        codes=(9004,),
        subcodes=(2207052,),
    ),
    Row(NotAuthorized, "login_expired", "Run `skit auth login` to sign in again.", codes=(190, 102)),
    Row(Forbidden, "messaging_disabled", "Turn on messaging in the Page settings, then retry.", codes=(10904,)),
    Row(
        Forbidden,
        "blocked_by_meta",
        "Meta has blocked this action for a while under its policies. Stop for this session, then go later and slower.",
        codes=(368,),
    ),
    Row(
        RateLimited,
        "rate_limit",
        "Meta's rate limit is reached; wait before calling again.",
        codes=(4, 17, 32, 341, 613, *range(80001, 80015)),
    ),
    Row(Forbidden, None, codes=(10, *range(200, 300))),
    Row(NotFound, None, codes=(803,)),
    Row(Forbidden, "duplicate_post", "Meta rejected it as a duplicate of a recent post.", codes=(506,)),
    Row(InvalidRequest, None, codes=(100,)),
    UNAVAILABLE,
]


def from_response(
    response: httpx.Response, *, asset: Asset | None = None, operation: OperationInfo | None = None
) -> SkitError:
    """`asset` and `operation` (whose declared scopes enrich a permission refusal) come from the running call."""
    try:
        error = response.json()["error"]
        if not isinstance(error, dict):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        error = {}
    code, subcode = error.get("code"), error.get("error_subcode")
    message = error.get("message") or f"HTTP {response.status_code}"
    raw = {"code": code, "error_subcode": subcode, "fbtrace_id": error.get("fbtrace_id")}
    details: dict[str, Any] = {"meta": {key: value for key, value in raw.items() if value is not None}}
    if not details["meta"]:
        details = {}

    row = _match(response, code, subcode, message)
    if row is None and (response.status_code >= 500 or error.get("is_transient")):
        row = UNAVAILABLE
    if row is None:
        codes = f"{code}/{subcode}" if subcode else f"{code}"
        return SkitError(f"Meta API error ({codes}): {message}", details=details)
    if row.error is NetworkError:
        return NetworkError(
            f"Meta is unavailable (HTTP {response.status_code}). Retry later.", reason=row.reason, details=details
        )

    reason, hint = row.reason, row.hint.replace("{platform}", f"skit {operation.platform.alias} " if operation else "")
    if row.error is Forbidden and reason is None:
        reason, hint = _permission(asset, operation, details)
    elif row.error is NotFound:
        who = asset.label() if asset else "this login"
        hint = f"It does not exist, or this login can't see it (acting as {who})."
    elif reason == "role_required" and (operation is None or operation.platform.name == "instagram"):
        details["note"] = INSTAGRAM_DM_NOTE
    elif reason == "login_expired" and asset:
        details["login"] = asset.login
    if row.error is RateLimited and (seen := usage.parse(response.headers)):
        details["usage"] = seen
        if (seconds := usage.retry_after(seen)) is not None:
            details["retry_after"] = seconds
            hint += f" Meta expects to let calls through in about {max(1, round(seconds / 60))} min."
    final = reason in FINAL_REASONS or row.error in (NotFound, InvalidRequest)
    if final:
        details["final"] = True
    text = " ".join(filter(None, [_sentence(message), hint, FINAL_HINT if final else ""]))
    return row.error(text, reason=reason, details=details)


def _match(response: httpx.Response, code: Any, subcode: Any, message: str) -> Row | None:
    if response.request.url.host == THREADS_HOST and THREADS_QUOTA.search(message):
        return PUBLISH_LIMIT
    if subcode is not None and (row := next((row for row in TABLE if subcode in row.subcodes), None)):
        return row
    return next((row for row in TABLE if code in row.codes), None) if code is not None else None


def _permission(asset: Asset | None, operation: OperationInfo | None, details: dict) -> tuple[str | None, str]:
    """`permission_missing` when the login lacks a scope the operation declares, else just Meta's refusal."""
    if asset is None or asset.scopes is None or operation is None:
        return None, ""
    missing = [scope for scope in operation.scopes if scope not in asset.scopes]
    if not missing:
        return None, ""
    details["missing_scopes"] = missing
    # The lead permissions are asked for only on request.
    login = "skit auth login facebook --leads" if set(missing) & set(setup.LEAD_SCOPES) else "skit auth login"
    return (
        "permission_missing",
        f"This login lacks {', '.join(missing)}. Run `{login}` and grant {'it' if len(missing) == 1 else 'them'}.",
    )


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."
