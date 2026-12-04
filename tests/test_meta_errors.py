"""Meta's errors as skit errors: exit code, `type`, `details.reason`, the raw codes and `details.final`.

Error bodies are hand-written from Meta's error docs; swap in sanitised recorded ones as live runs pin them.
"""

import json

import httpx
import pytest

from social_kit.cli import main
from social_kit.meta import errors

from .fakes import IG_ID, meta_error, write_login

PROFILE_URL = f"graph.facebook.com/v26.0/{IG_ID}"
FINAL_HINT = "another login, --as or the MCP server"

# (code, subcode, HTTP status, message, exit, type, reason, final)
TABLE = {
    "checkpoint 190/459": (190, 459, 400, "User is checkpointed.", 4, "not_authorized", "account_checkpoint", True),
    "checkpoint 190/464": (190, 464, 400, "Sessions for the user are not allowed.", 4, "not_authorized", "account_checkpoint", True),
    "instagram checkpoint 25/2207050": (25, 2207050, 400, "The Instagram account is restricted.", 4, "not_authorized", "account_checkpoint", True),
    "page role lost 190/492": (190, 492, 400, "Invalid session.", 4, "not_authorized", "page_role_missing", False),
    "expired 190/463": (190, 463, 400, "Session has expired.", 4, "not_authorized", "login_expired", False),
    "other 190": (190, None, 400, "Invalid OAuth access token.", 4, "not_authorized", "login_expired", False),
    "102": (102, None, 400, "Session key invalid.", 4, "not_authorized", "login_expired", False),
    "role 10/2018028": (10, 2018028, 403, "Cannot message users who are not admins.", 6, "forbidden", "role_required", True),
    "role 200/2018028": (200, 2018028, 403, "Cannot message users who are not admins.", 6, "forbidden", "role_required", True),
    "window 10/2018278": (10, 2018278, 400, "Outside of allowed window.", 6, "forbidden", "reply_window_closed", False),
    "window 10/2534022": (10, 2534022, 400, "Outside of allowed window.", 6, "forbidden", "reply_window_closed", False),
    "messaging off 10904": (10904, None, 400, "Messaging is disabled.", 6, "forbidden", "messaging_disabled", False),
    "spam 4/2207051": (4, 2207051, 400, "Action is blocked.", 6, "forbidden", "blocked_by_meta", True),
    "policy block 368": (368, None, 400, "Temporarily blocked for policies violations.", 6, "forbidden", "blocked_by_meta", True),
    "publish limit 9/2207042": (9, 2207042, 400, "Reached publishing limit.", 5, "rate_limited", "publish_limit", True),
    "app limit 4": (4, None, 400, "Application request limit reached.", 5, "rate_limited", "rate_limit", True),
    "user limit 17": (17, None, 400, "User request limit reached.", 5, "rate_limited", "rate_limit", True),
    "page limit 32": (32, None, 400, "Page request limit reached.", 5, "rate_limited", "rate_limit", True),
    "app limit 341": (341, None, 400, "Application limit reached.", 5, "rate_limited", "rate_limit", True),
    "custom limit 613": (613, None, 400, "Calls to this api have exceeded the rate limit.", 5, "rate_limited", "rate_limit", True),
    "buc limit 80001": (80001, None, 400, "There have been too many calls to this Page account.", 5, "rate_limited", "rate_limit", True),
    "buc limit 80014": (80014, None, 400, "There have been too many calls.", 5, "rate_limited", "rate_limit", True),
    "permission 10": (10, None, 403, "Application does not have permission for this action.", 6, "forbidden", "permission_missing", False),
    "permission 200": (200, None, 403, "Requires pages_read_engagement permission.", 6, "forbidden", "permission_missing", False),
    "permission 299": (299, None, 403, "Requires extended permission.", 6, "forbidden", "permission_missing", False),
    "missing object 100/33": (100, 33, 400, "Unsupported get request.", 3, "not_found", None, True),
    "803": (803, None, 404, "Some of the aliases you requested do not exist.", 3, "not_found", None, True),
    "duplicate 506": (506, None, 400, "Duplicate status message.", 6, "forbidden", "duplicate_post", False),
    "media fetch 9004/2207052": (9004, 2207052, 400, "Media download has failed.", 2, "invalid_request", "media_unreachable", True),
    "other 100": (100, None, 400, "Invalid parameter.", 2, "invalid_request", None, True),
    "other 100 on a 500": (100, None, 500, "Invalid parameter.", 2, "invalid_request", None, True),
    "unknown 1": (1, None, 500, "An unknown error occurred.", 7, "network", "meta_unavailable", False),
    "service 2": (2, None, 503, "Service temporarily unavailable.", 7, "network", "meta_unavailable", False),
    "anything else": (1234, 5678, 400, "Something odd.", 1, "error", None, False),
}  # fmt: skip


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    return code, json.loads(capsys.readouterr().err.splitlines()[-1])["error"]


@pytest.mark.parametrize("case", TABLE, ids=str)
def test_meta_errors_map_to_exit_type_and_reason(capsys, config_dir, fake_graph, case):
    code, subcode, status, message, exit_code, kind, reason, final = TABLE[case]
    write_login(config_dir)
    fake_graph.respond("GET", PROFILE_URL, meta_error(code, message, subcode=subcode, status=status))

    exited, error = run(capsys, "ig", "profile", "get")

    assert (exited, error["type"], error["details"].get("reason")) == (exit_code, kind, reason)
    raw = {"code": code, "error_subcode": subcode, "fbtrace_id": "trace"}
    assert error["details"]["meta"] == {key: value for key, value in raw.items() if value is not None}
    assert error["details"].get("final", False) is final
    assert (FINAL_HINT in error["message"]) is final


def test_is_transient_is_meta_unavailable(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.respond("GET", PROFILE_URL, meta_error(4321, "Try again.", is_transient=True))

    exited, error = run(capsys, "ig", "profile", "get")

    assert (exited, error["details"]["reason"]) == (7, "meta_unavailable")


def test_an_error_without_a_body_on_a_5xx_is_meta_unavailable(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.respond("GET", PROFILE_URL, httpx.Response(502, text="Bad gateway"))

    exited, error = run(capsys, "ig", "profile", "get")

    assert (exited, error["details"]) == (7, {"reason": "meta_unavailable"})


def test_not_found_names_the_asset_used(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=100, subcode=33, message="Unsupported get request.")

    _, error = run(capsys, "ig", "profile", "get")

    assert "does not exist, or this login can't see it" in error["message"]
    assert f"@language_ranch ({IG_ID})" in error["message"]


def test_an_expired_login_says_to_log_in_again(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=190, subcode=463, message="Session has expired.")

    _, error = run(capsys, "ig", "profile", "get")

    assert "skit auth login" in error["message"]


def test_role_required_carries_the_instagram_note(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=200, subcode=2018028)

    _, error = run(capsys, "ig", "profile", "get")

    assert error["details"]["note"].startswith("Unless your app passed App Review")


def test_permission_missing_names_the_declared_scope_the_login_lacks(capsys, config_dir, fake_graph):
    write_login(config_dir, scopes=["instagram_basic"])
    fake_graph.error("GET", PROFILE_URL, code=10, message="Application does not have permission.")

    _, error = run(capsys, "ig", "profile", "get")

    assert error["details"]["missing_scopes"] == ["pages_read_engagement"]
    assert "pages_read_engagement" in error["message"]
    assert "skit auth login" in error["message"]


def test_a_refusal_with_every_declared_scope_granted_is_meta_s_message(capsys, config_dir, fake_graph):
    write_login(config_dir, scopes=["instagram_basic", "pages_read_engagement"])
    fake_graph.error("GET", PROFILE_URL, code=200, message="Requires business_management permission.")

    exited, error = run(capsys, "ig", "profile", "get")

    assert (exited, error["type"]) == (6, "forbidden")
    assert "reason" not in error["details"]
    assert error["message"].startswith("Requires business_management permission.")


def test_rate_limits_carry_usage_and_retry_after_in_seconds(capsys, config_dir, fake_graph):
    write_login(config_dir)
    usage = {"1": [{"type": "instagram", "call_count": 100, "total_cputime": 20, "total_time": 30,
                    "estimated_time_to_regain_access": 5}]}  # fmt: skip
    headers = {"X-Business-Use-Case-Usage": json.dumps(usage), "X-App-Usage": '{"call_count": 40}'}
    fake_graph.respond("GET", PROFILE_URL, meta_error(80002, "Too many calls.", headers=headers))

    _, error = run(capsys, "ig", "profile", "get")

    assert error["details"]["retry_after"] == 300
    assert error["details"]["usage"] == {"app": {"call_count": 40}, "business_use_case": usage}


def test_a_rate_limit_without_a_wait_has_no_retry_after(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=4)

    _, error = run(capsys, "ig", "profile", "get")

    assert "retry_after" not in error["details"]


def test_the_threads_quota_refusal_is_publish_limit():
    request = httpx.Request("POST", "https://graph.threads.net/v1.0/1/threads_publish")
    response = meta_error(4, "You have reached the publishing limit for this profile.")
    response.request = request

    error = errors.from_response(response)

    assert (error.exit_code, error.reason) == (5, "publish_limit")
