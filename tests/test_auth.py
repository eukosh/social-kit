"""`skit auth`: pasted tokens, and the local commands that manage stored logins."""

import io
import json
import sys
from unittest import mock

import pytest

from social_kit.cli import main

from .fakes import IG_ID, PAGE_ID, USER_TOKEN, instagram, page, write_json, write_login

FB = "graph.facebook.com/v26.0"
TH = "graph.threads.net/v1.0"
SYSTEM_TOKEN = "EAAsystem-token"
THREADS_TOKEN = "THAAthreads-token"
SYSTEM_USER_ID = "61500000000001"
THREADS_ID = "25000000000001"
NOW = 1796000000  # 2026-11-30


def run(capsys, *argv: str, stdin: str | None = None, monkeypatch=None) -> tuple[int, dict | None, str]:
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    # stderr is swapped by capture between fixture setup and the call, so its TTY-ness is set here.
    with mock.patch.object(sys.stderr, "isatty", lambda: sys.stdin.isatty()):
        code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out) if out else None, err


def error_of(err: str) -> dict:
    return json.loads(err.strip().splitlines()[-1])["error"]


def debug(**overrides) -> dict:
    return {
        "data": {
            "app_id": "1",
            "type": "SYSTEM_USER",
            "application": "social-kit",
            "is_valid": True,
            "user_id": SYSTEM_USER_ID,
            "issued_at": NOW - 100,
            "expires_at": 0,
            "data_access_expires_at": 0,
            "scopes": ["pages_show_list", "instagram_basic", "pages_read_engagement"],
            **overrides,
        }
    }


def graph_page(page_id=PAGE_ID, name="Language Ranch", username="languageranch", ig=True) -> dict:
    found = {"id": page_id, "name": name, "username": username, "access_token": f"page-token-{page_id}"}
    if ig:
        found["instagram_business_account"] = {"id": IG_ID, "username": "language_ranch", "name": "Language Ranch"}
    return found


def answer_system_user(fake_graph, *pages: dict, **overrides) -> None:
    fake_graph.on("GET", f"{FB}/debug_token", debug(**overrides))
    fake_graph.on("GET", f"{FB}/me", {"id": SYSTEM_USER_ID, "name": "social-kit"})
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": list(pages) if pages else [graph_page()]})


def answer_threads(fake_graph, **overrides) -> None:
    data = {"type": "USER", "is_valid": True, "user_id": THREADS_ID, "issued_at": NOW - 100}
    data |= {"expires_at": NOW + 59 * 86400, "data_access_expires_at": NOW + 89 * 86400}
    fake_graph.on("GET", f"{TH}/debug_token", {"data": {**data, "scopes": ["threads_basic"], **overrides}})
    fake_graph.on("GET", f"{TH}/me", {"id": THREADS_ID, "username": "language_ranch", "name": "Language Ranch"})


def stored(config_dir, login_id: str) -> dict:
    return json.loads((config_dir / "logins" / f"{login_id}.json").read_text())


def defaults(config_dir) -> dict:
    path = config_dir / "defaults.json"
    return json.loads(path.read_text()) if path.exists() else {}


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr("time.time", lambda: float(NOW))


def test_a_piped_system_user_token_is_saved_with_its_pages_and_instagram(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph)

    code, out, _ = run(capsys, "auth", "login", "--token", stdin=f"{SYSTEM_TOKEN}\n", monkeypatch=monkeypatch)

    assert code == 0
    login = stored(config_dir, f"facebook-{SYSTEM_USER_ID}")
    assert login == {
        "kind": "system_user",
        "app_id": "1",
        "user_id": SYSTEM_USER_ID,
        "name": "social-kit",
        "token": SYSTEM_TOKEN,
        "issued_at": NOW - 100,
        "expires_at": 0,
        "data_access_expires_at": 0,
        "scopes": ["pages_show_list", "instagram_basic", "pages_read_engagement"],
        "assets": [
            {
                "platform": "facebook",
                "id": PAGE_ID,
                "name": "Language Ranch",
                "username": "languageranch",
                "token": f"page-token-{PAGE_ID}",
            },
            {
                "platform": "instagram",
                "id": IG_ID,
                "username": "language_ranch",
                "name": "Language Ranch",
                "via": PAGE_ID,
            },
        ],
    }
    assert defaults(config_dir) == {"facebook": PAGE_ID, "instagram": IG_ID}
    assert SYSTEM_TOKEN not in json.dumps(out)
    assert [entry["id"] for entry in out["assets"]["instagram"]] == [IG_ID]


def test_debug_token_runs_on_the_app_token_and_discovery_on_the_pasted_one(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph)

    run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    by_path = {call.url.path: dict(call.url.params) for call in fake_graph.calls}
    assert by_path["/v26.0/debug_token"]["access_token"] == "1|app-secret"
    assert by_path["/v26.0/debug_token"]["input_token"] == SYSTEM_TOKEN
    assert by_path["/v26.0/me/accounts"]["access_token"] == SYSTEM_TOKEN
    assert "appsecret_proof" in by_path["/v26.0/me/accounts"]


def test_the_token_is_never_taken_as_an_argument(capsys, config_dir):
    code, _, _ = run(capsys, "auth", "login", "--token", SYSTEM_TOKEN)

    assert code == 2


def test_an_empty_paste_is_refused(capsys, config_dir, fake_graph, monkeypatch):
    code, _, _ = run(capsys, "auth", "login", "--token", stdin="\n", monkeypatch=monkeypatch)

    assert code == 2
    assert not fake_graph.calls


def test_at_a_terminal_the_token_is_read_hidden_after_the_steps(capsys, config_dir, fake_graph, at_terminal):
    answer_system_user(fake_graph)
    at_terminal.append(f"  {SYSTEM_TOKEN}  ")

    code, _, err = run(capsys, "auth", "login", "--token")

    assert code == 0
    assert "Expiration: Never" in err
    assert stored(config_dir, f"facebook-{SYSTEM_USER_ID}")["token"] == SYSTEM_TOKEN


def test_a_threads_token_is_told_apart_and_saved_as_a_threads_login(capsys, isolated_env, fake_graph, monkeypatch):
    write_json(isolated_env / "app.json", {"meta": {"threads_app_id": "9", "threads_app_secret": "th-secret"}})
    answer_threads(fake_graph)

    code, out, _ = run(capsys, "auth", "login", "--token", stdin=THREADS_TOKEN, monkeypatch=monkeypatch)

    assert code == 0
    login = stored(isolated_env, f"threads-{THREADS_ID}")
    assert (login["kind"], login["app_id"], login["user_id"], login["token"]) == (
        "threads",
        "9",
        THREADS_ID,
        THREADS_TOKEN,
    )
    assert login["expires_at"] == NOW + 59 * 86400
    assert login["assets"] == [
        {
            "platform": "threads",
            "id": THREADS_ID,
            "username": "language_ranch",
            "name": "Language Ranch",
            "token": THREADS_TOKEN,
        }
    ]
    assert defaults(isolated_env) == {"threads": THREADS_ID}
    assert dict(fake_graph.calls[0].url.params)["access_token"] == "TH|9|th-secret"
    assert out["assets"]["threads"][0]["username"] == "language_ranch"


def test_a_token_from_another_app_is_refused(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph, app_id="777", application="Ads CLI")

    code, _, err = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 4
    assert "Ads CLI" in error_of(err)["message"]
    assert not (config_dir / "logins").exists()


def test_a_token_meta_says_is_invalid_is_refused_with_meta_reason(capsys, config_dir, fake_graph, monkeypatch):
    fake_graph.on(
        "GET",
        f"{FB}/debug_token",
        {"data": {"is_valid": False, "error": {"code": 190, "message": "The session was invalidated."}}},
    )

    code, _, err = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 4
    assert "The session was invalidated." in error_of(err)["message"]


def test_a_threads_token_needs_the_threads_platform(capsys, config_dir, fake_graph, monkeypatch):
    code, _, err = run(capsys, "auth", "login", "instagram", "--token", stdin=THREADS_TOKEN, monkeypatch=monkeypatch)

    assert code == 2
    assert "Threads" in error_of(err)["message"]
    assert not fake_graph.calls


def test_an_expiring_token_asks_to_keep_it_and_no_is_the_default(capsys, config_dir, fake_graph, at_terminal):
    answer_system_user(fake_graph, expires_at=NOW + 60 * 86400)
    at_terminal.extend([SYSTEM_TOKEN, ""])

    code, _, err = run(capsys, "auth", "login", "--token")

    assert code == 1
    assert "60 days" in err
    assert not (config_dir / "logins").exists()


def test_an_expiring_token_kept_at_the_prompt_is_saved(capsys, config_dir, fake_graph, at_terminal):
    answer_system_user(fake_graph, expires_at=NOW + 60 * 86400)
    at_terminal.extend([SYSTEM_TOKEN, "y"])

    assert run(capsys, "auth", "login", "--token")[0] == 0
    assert stored(config_dir, f"facebook-{SYSTEM_USER_ID}")["expires_at"] == NOW + 60 * 86400


def test_an_expiring_piped_token_is_kept_with_a_note(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph, expires_at=NOW + 60 * 86400)

    code, out, _ = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 0
    assert "Expiration: Never" in out["note"]


def test_a_token_that_sees_no_page_gets_the_assign_the_page_hint(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph)
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": []})

    code, _, err = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 4
    message = error_of(err)["message"]
    assert "assign the Page" in message
    assert "generate a new token" in message
    assert not (config_dir / "logins").exists()


def test_pages_are_read_across_every_page_of_results(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph)
    first = {"data": [graph_page()], "paging": {"cursors": {"after": "A"}, "next": "https://graph.facebook.com/next"}}
    second = {"data": [graph_page("200", "Second", "second", ig=False)]}
    fake_graph.pages("GET", f"{FB}/me/accounts", first, second)

    assert run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)[0] == 0
    pages_seen = [
        a["id"] for a in stored(config_dir, f"facebook-{SYSTEM_USER_ID}")["assets"] if a["platform"] == "facebook"
    ]
    assert pages_seen == [PAGE_ID, "200"]
    assert dict(fake_graph.calls[-1].url.params)["after"] == "A"


def test_missing_app_credentials_are_asked_for_and_saved_once_meta_accepts_them(
    capsys, isolated_env, fake_graph, at_terminal
):
    answer_system_user(fake_graph)
    at_terminal.extend([SYSTEM_TOKEN, "1", "app-secret"])

    code, _, _ = run(capsys, "auth", "login", "--token")

    assert code == 0
    assert json.loads((isolated_env / "app.json").read_text()) == {"meta": {"app_id": "1", "app_secret": "app-secret"}}


def test_missing_app_credentials_without_a_terminal_name_the_variables(capsys, isolated_env, fake_graph, monkeypatch):
    code, _, err = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 4
    assert "SKIT_META_APP_ID" in error_of(err)["message"]
    assert not fake_graph.calls


def test_the_first_asset_per_platform_becomes_the_default_and_later_logins_keep_it(
    capsys, config_dir, fake_graph, monkeypatch
):
    write_login(config_dir)
    write_json(config_dir / "defaults.json", {"facebook": PAGE_ID})
    answer_system_user(fake_graph, graph_page("300", "Third", "third", ig=False))

    run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert defaults(config_dir) == {"facebook": PAGE_ID}


def test_a_pasted_user_token_is_stored_as_an_oauth_login(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph, type="USER", data_access_expires_at=NOW + 80 * 86400)

    run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert stored(config_dir, f"facebook-{SYSTEM_USER_ID}")["kind"] == "oauth"


def test_a_page_token_is_refused(capsys, config_dir, fake_graph, monkeypatch):
    answer_system_user(fake_graph, type="PAGE", profile_id=PAGE_ID)

    code, _, err = run(capsys, "auth", "login", "--token", stdin=SYSTEM_TOKEN, monkeypatch=monkeypatch)

    assert code == 2
    assert "Page token" in error_of(err)["message"]


def profile_token(capsys, fake_graph) -> str:
    fake_graph.on("GET", f"{FB}/{IG_ID}", {"id": IG_ID, "username": "language_ranch"})
    assert main(["ig", "profile", "get"]) == 0, capsys.readouterr().err
    return dict(fake_graph.calls[-1].url.params)["access_token"]


def system_user_login(config_dir, **overrides) -> None:
    system_page = {**page(), "token": "system-page-token"}
    write_login(
        config_dir,
        system_page,
        instagram(),
        login_id=f"facebook-{SYSTEM_USER_ID}",
        kind="system_user",
        issued_at=NOW - 5000,
        data_access_expires_at=0,
        **overrides,
    )


def test_the_longest_lived_login_serves_a_shared_asset(capsys, config_dir, fake_graph):
    write_login(config_dir, issued_at=NOW - 10, data_access_expires_at=NOW + 80 * 86400)
    system_user_login(config_dir)

    assert profile_token(capsys, fake_graph) == "system-page-token"


def test_an_expired_login_loses_to_a_valid_one(capsys, config_dir, fake_graph):
    write_login(config_dir, issued_at=NOW - 10, data_access_expires_at=NOW + 80 * 86400)
    system_user_login(config_dir, expires_at=NOW - 1)

    assert profile_token(capsys, fake_graph) == "page-token"


def test_equal_lifetimes_go_to_the_newest_login(capsys, config_dir, fake_graph):
    write_login(config_dir, issued_at=NOW - 10, data_access_expires_at=0)
    system_user_login(config_dir)

    assert profile_token(capsys, fake_graph) == "page-token"


def test_a_login_pinned_to_another_app_says_to_log_in_again(capsys, config_dir, fake_graph):
    write_login(config_dir, app_id="555")

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 4
    error = error_of(err)
    assert "skit auth login instagram" in error["message"]
    assert error["details"]["reason"] == "login_other_app"
    assert not fake_graph.calls


def test_a_login_from_the_current_app_serves_before_one_pinned_to_another(capsys, config_dir, fake_graph):
    write_login(config_dir, issued_at=NOW - 10)
    system_user_login(config_dir, app_id="555")

    assert profile_token(capsys, fake_graph) == "page-token"


def test_status_lists_logins_assets_and_defaults_without_a_token(capsys, config_dir):
    write_login(config_dir, name="Eugene", data_access_expires_at=NOW + 50 * 86400)
    system_user_login(config_dir, name="social-kit")
    write_json(config_dir / "defaults.json", {"instagram": IG_ID})

    code, out, _ = run(capsys, "auth", "status")

    assert code == 0
    assert USER_TOKEN not in json.dumps(out)
    assert "app-secret" not in json.dumps(out)
    assert out["app"] == {"meta": {"app_id": "1", "app_secret": "set"}}
    # The only Page is the default without one stored.
    assert out["defaults"] == {"instagram": IG_ID, "facebook": PAGE_ID}
    assert out["assets"]["instagram"] == [
        {
            "id": IG_ID,
            "username": "language_ranch",
            "name": "Language Ranch",
            "login": f"facebook-{SYSTEM_USER_ID}",
            "default": True,
        }
    ]
    oauth = next(login for login in out["logins"] if login["id"] == "facebook-1")
    assert oauth["kind"] == "oauth"
    assert oauth["who"] == "Eugene"
    assert "expires_at" not in oauth
    assert oauth["data_access_expires_at"] == "2027-01-19T00:53:20Z"
    assert "Page tokens never expire" in oauth["note"]
    assert oauth["check"] == "unchecked"
    assert "pages_read_engagement" in oauth["missing"]


def test_status_defaults_are_what_a_command_would_act_as(capsys, config_dir, monkeypatch):
    other = instagram("17841400000000002", username="other", via="200")
    write_login(config_dir, page(), page("200", name="Second Page"), instagram(), other)
    monkeypatch.setenv("SKIT_INSTAGRAM", "@other")

    _, out, _ = run(capsys, "auth", "status")

    # The variable picks Instagram; two Pages and no stored default leave Facebook to ask.
    assert out["defaults"] == {"instagram": "17841400000000002"}
    assert [asset.get("default") for asset in out["assets"]["instagram"]] == [None, True]


def test_status_warns_under_seven_days_and_shows_days_left(capsys, isolated_env):
    write_json(isolated_env / "app.json", {"meta": {"threads_app_id": "9", "threads_app_secret": "s"}})
    threads = {"platform": "threads", "id": THREADS_ID, "username": "language_ranch", "token": THREADS_TOKEN}
    write_login(
        isolated_env,
        threads,
        login_id=f"threads-{THREADS_ID}",
        kind="threads",
        app_id="9",
        expires_at=NOW + 3 * 86400 + 60,
        data_access_expires_at=0,
        username="language_ranch",
    )

    _, out, _ = run(capsys, "auth", "status")

    [login] = out["logins"]
    assert (login["who"], login["days_left"]) == ("@language_ranch", 3)
    assert "expires in 3 days" in login["warning"]


def test_status_flags_a_login_from_another_app(capsys, config_dir):
    write_login(config_dir, app_id="555")

    _, out, _ = run(capsys, "auth", "status")

    assert "skit auth login" in out["logins"][0]["warning"]


def test_status_check_records_one_debug_token_per_login(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", f"{FB}/debug_token", debug(user_id="1", type="USER"))

    code, out, _ = run(capsys, "auth", "status", "--check")

    assert code == 0
    assert out["logins"][0]["check"] == "passed"
    assert out["logins"][0]["checked_at"] == "2026-11-30T00:53:20Z"
    assert [call.url.path for call in fake_graph.calls] == ["/v26.0/debug_token"]
    assert stored(config_dir, "facebook-1")["check"] == {"at": NOW, "valid": True}


def test_a_login_that_passed_then_failed_is_regressed(capsys, config_dir, fake_graph):
    write_login(config_dir, check={"at": NOW - 100, "valid": True})
    fake_graph.on("GET", f"{FB}/debug_token", {"data": {"is_valid": False, "error": {"message": "Session expired."}}})

    _, out, _ = run(capsys, "auth", "status", "--check")

    login = out["logins"][0]
    assert (login["check"], login["regressed"]) == ("failed", True)


def test_check_explains_the_inactive_app_invalidation(capsys, config_dir, fake_graph):
    write_login(config_dir)
    inactive = "The access token was invalidated because the app has been inactive."
    fake_graph.on("GET", f"{FB}/debug_token", {"data": {"is_valid": False, "error": {"message": inactive}}})

    run(capsys, "auth", "status", "--check")

    assert "90 days" in stored(config_dir, "facebook-1")["check"]["error"]


def test_status_shows_why_the_latest_check_failed(capsys, config_dir, fake_graph):
    write_login(config_dir)
    inactive = "The access token was invalidated because the app has been inactive."
    fake_graph.on("GET", f"{FB}/debug_token", {"data": {"is_valid": False, "error": {"message": inactive}}})

    _, out, _ = run(capsys, "auth", "status", "--check")

    assert "90 days" in out["logins"][0]["warning"]


def test_status_does_not_count_the_optional_lead_permissions_as_missing(capsys, config_dir):
    write_login(config_dir)

    _, out, _ = run(capsys, "auth", "status")

    assert "pages_read_engagement" in out["logins"][0]["missing"]
    assert not {"leads_retrieval", "pages_manage_ads", "ads_management"} & set(out["logins"][0]["missing"])


def test_an_old_check_reads_unchecked(capsys, config_dir):
    write_login(config_dir, check={"at": NOW - 2 * 86400, "valid": True})

    _, out, _ = run(capsys, "auth", "status")

    assert out["logins"][0]["check"] == "unchecked"


def two_accounts(config_dir) -> None:
    write_login(config_dir)
    write_login(config_dir, page("200"), instagram("17841400000000002", "other", via="200"), login_id="facebook-2")


def test_switch_changes_the_default(capsys, config_dir):
    two_accounts(config_dir)

    code, out, _ = run(capsys, "auth", "switch", "ig", "@other")

    assert code == 0
    assert defaults(config_dir) == {"instagram": "17841400000000002"}
    assert out["defaults"] == {"instagram": "17841400000000002"}


def test_switch_is_blocked_while_the_platform_variable_is_set(capsys, config_dir, monkeypatch):
    two_accounts(config_dir)
    monkeypatch.setenv("SKIT_INSTAGRAM", "@language_ranch")

    code, _, err = run(capsys, "auth", "switch", "instagram", "@other")

    assert code == 2
    assert "SKIT_INSTAGRAM" in error_of(err)["message"]
    assert defaults(config_dir) == {}


def test_switch_to_an_unknown_asset_is_exit_3(capsys, config_dir):
    two_accounts(config_dir)

    assert run(capsys, "auth", "switch", "ig", "@nobody")[0] == 3


def test_logout_of_the_only_login_needs_no_name_and_points_at_revocation(capsys, config_dir):
    write_login(config_dir)
    write_json(config_dir / "defaults.json", {"instagram": IG_ID, "facebook": PAGE_ID})

    code, out, _ = run(capsys, "auth", "logout")

    assert code == 0
    assert not (config_dir / "logins" / "facebook-1.json").exists()
    assert defaults(config_dir) == {}
    assert "Business Integrations" in out["note"]


def test_logout_with_several_logins_needs_one_named(capsys, config_dir):
    two_accounts(config_dir)

    code, _, err = run(capsys, "auth", "logout")

    assert code == 2
    assert "--all" in error_of(err)["message"]


@pytest.mark.parametrize("ref", ["facebook-2", "@other", "200"])
def test_logout_by_login_id_username_or_page_id_clears_orphaned_defaults(capsys, config_dir, ref):
    two_accounts(config_dir)
    write_json(config_dir / "defaults.json", {"instagram": "17841400000000002", "facebook": PAGE_ID})

    assert run(capsys, "auth", "logout", ref)[0] == 0
    assert sorted(p.name for p in (config_dir / "logins").iterdir()) == ["facebook-1.json"]
    assert defaults(config_dir) == {"facebook": PAGE_ID}


def test_logout_all(capsys, config_dir):
    two_accounts(config_dir)

    assert run(capsys, "auth", "logout", "--all")[0] == 0
    assert not list((config_dir / "logins").iterdir())


def test_a_login_kept_by_another_keeps_the_default(capsys, config_dir):
    write_login(config_dir)
    system_user_login(config_dir)
    write_json(config_dir / "defaults.json", {"instagram": IG_ID})

    run(capsys, "auth", "logout", "facebook-1")

    assert defaults(config_dir) == {"instagram": IG_ID}


def test_refresh_rediscovers_with_the_stored_token(capsys, config_dir, fake_graph):
    write_login(config_dir, page(), name="Eugene")
    fake_graph.on("GET", f"{FB}/me", {"id": "1", "name": "Eugene"})
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": [graph_page()]})

    code, out, _ = run(capsys, "auth", "refresh")

    assert code == 0
    assert dict(fake_graph.calls[-1].url.params)["access_token"] == USER_TOKEN
    assert [entry["platform"] for entry in stored(config_dir, "facebook-1")["assets"]] == ["facebook", "instagram"]
    assert defaults(config_dir) == {"facebook": PAGE_ID, "instagram": IG_ID}
    assert out["assets"]["instagram"][0]["id"] == IG_ID


def test_refresh_drops_defaults_for_assets_gone(capsys, config_dir, fake_graph):
    write_login(config_dir)
    write_json(config_dir / "defaults.json", {"instagram": IG_ID, "facebook": PAGE_ID})
    fake_graph.on("GET", f"{FB}/me", {"id": "1", "name": "Eugene"})
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": [graph_page(ig=False)]})

    run(capsys, "auth", "refresh")

    assert defaults(config_dir) == {"facebook": PAGE_ID}


def test_refresh_reports_a_login_meta_refuses_and_goes_on(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", f"{FB}/me", code=190, message="Session expired.")

    code, out, _ = run(capsys, "auth", "refresh")

    assert code == 0
    assert "facebook-1" in out["note"]
