"""`skit auth login threads`: Threads' own OAuth with a pasted landed address, and the 60-day token's refresh."""

import json

import httpx
import pytest

from social_kit.meta import setup

from . import test_login as facebook
from .fakes import meta_error, write_app, write_json
from .test_auth import NOW, THREADS_ID, defaults, run, stored

TH = "graph.threads.net"
TH_V = f"{TH}/v1.0"
LONG_TOKEN = "THAAlong-lived"
LANDED = "https://localhost:8765/callback?code=AQB123&state=STATE#_"
DAY = 86400
EVERY_SCOPE = setup.THREADS_SCOPES
WITHOUT_DELETE = [scope for scope in EVERY_SCOPE if scope != "threads_delete"]


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr("time.time", lambda: float(NOW))


def answer_app_check(fake_graph) -> None:
    fake_graph.on("GET", f"{TH}/oauth/access_token", {"access_token": "TH|9|app-token", "token_type": "bearer"})


def answer_sign_in(fake_graph, user_id: str = THREADS_ID, username: str = "language_ranch", scopes=EVERY_SCOPE) -> None:
    """Meta's side of one Threads sign-in: code exchange, long-lived exchange, debug_token, /me."""
    fake_graph.on("POST", f"{TH}/oauth/access_token", {"access_token": "THshort", "user_id": user_id})
    fake_graph.on("GET", f"{TH}/access_token", {"access_token": LONG_TOKEN, "expires_in": 60 * DAY})
    fake_graph.respond("GET", f"{TH_V}/debug_token", sign_in_debug(user_id, scopes))
    fake_graph.on("GET", f"{TH_V}/me", {"id": user_id, "username": username, "name": "Language Ranch"})


def sign_in_debug(user_id: str = THREADS_ID, scopes=EVERY_SCOPE) -> httpx.Response:
    data = {"type": "USER", "is_valid": True, "user_id": user_id, "issued_at": NOW, "expires_at": NOW + 60 * DAY}
    return httpx.Response(200, json={"data": {**data, "scopes": list(scopes)}})


def threads_login(config_dir, *, token: str = "THAAold", issued_at: int = NOW - 40 * DAY, **overrides) -> None:
    entry = {"platform": "threads", "id": THREADS_ID, "username": "language_ranch", "token": token}
    login = {
        "kind": "threads",
        "app_id": "9",
        "user_id": THREADS_ID,
        "username": "language_ranch",
        "token": token,
        "issued_at": issued_at,
        "expires_at": issued_at + 60 * DAY,
        "data_access_expires_at": 0,
        "scopes": ["threads_basic"],
        "assets": [entry],
        **overrides,
    }
    write_json(config_dir / "logins" / f"threads-{THREADS_ID}.json", login)


def with_threads_app(config_dir) -> None:
    write_app(config_dir, threads_app_id="9", threads_app_secret="th-secret")


def test_a_first_run_walks_the_threads_dashboard_checks_the_pair_then_takes_the_pasted_address(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    answer_app_check(fake_graph)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "9", "th-secret", LANDED])

    code, out, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "Access the Threads API" in err
    assert "Threads Tester" in err
    assert "Add all required permissions" not in err
    assert json.loads((isolated_env / "app.json").read_text()) == {
        "meta": {"threads_app_id": "9", "threads_app_secret": "th-secret"}
    }
    check = fake_graph.calls[0]
    assert (check.method, check.url.path) == ("GET", "/oauth/access_token")
    assert dict(check.url.params) == {
        "client_id": "9",
        "client_secret": "th-secret",
        "grant_type": "client_credentials",
    }
    sign_in = browser.query()
    assert browser.opened[-1].startswith("https://threads.com/oauth/authorize?")
    assert sign_in["redirect_uri"] == ["https://localhost:8765/callback"]
    assert (sign_in["client_id"], sign_in["state"], sign_in["response_type"]) == (["9"], ["STATE"], ["code"])
    assert "threads_basic" in sign_in["scope"][0].split(",")
    exchange = next(call for call in fake_graph.calls if call.method == "POST")
    assert b"code=AQB123" in exchange.content
    assert b"redirect_uri=https%3A%2F%2Flocalhost%3A8765%2Fcallback" in exchange.content
    login = stored(isolated_env, f"threads-{THREADS_ID}")
    assert (login["kind"], login["token"], login["expires_at"]) == ("threads", LONG_TOKEN, NOW + 60 * DAY)
    assert login["assets"][0]["token"] == LONG_TOKEN
    assert defaults(isolated_env) == {"threads": THREADS_ID}
    assert "Signed in to Threads as @language_ranch" in err
    assert out["assets"]["threads"][0]["username"] == "language_ranch"


def test_a_first_run_of_everything_takes_both_pairs_then_signs_in_back_to_back(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    facebook.answer_app_check(fake_graph)
    facebook.answer_sign_in(fake_graph)
    answer_app_check(fake_graph)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "", "1", "app-secret", "9", "th-secret", LANDED])
    browser.outcomes.append(facebook.APPROVED)

    code, out, err = run(capsys, "auth", "login")

    assert code == 0, err
    assert "Connect what's missing: Instagram and Facebook Pages and Threads" in err
    assert err.count("One-time Meta app setup") == 1
    assert "Threads Tester" in err
    assert (
        "Data deletion instructions URL: https://github.com/eukosh/social-kit/blob/main/PRIVACY.md#deleting-your-data"
        in err
    )
    assert err.index("Threads app ID") < err.index("Facebook's sign-in opens") < err.index("Threads' sign-in opens")
    assert "check the app" not in err
    assert [url.split("?")[0] for url in browser.opened] == [
        "https://developers.facebook.com/apps/creation/",
        "https://www.facebook.com/v26.0/dialog/oauth",
        "https://threads.com/oauth/authorize",
    ]
    assert {"instagram", "facebook", "threads"} <= set(out["defaults"])


def test_a_threads_pair_meta_rejects_is_not_saved_and_asked_again(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    app_token = httpx.Response(200, json={"access_token": "TH|9|app-token"})
    fake_graph.respond("GET", f"{TH}/oauth/access_token", meta_error(101, "Error validating application."), app_token)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "1234", "app-secret", "9", "th-secret", LANDED])

    code, _, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "Meta rejected that Threads app ID and secret. Make sure it's the Threads pair" in err
    assert json.loads((isolated_env / "app.json").read_text())["meta"]["threads_app_id"] == "9"


def test_enter_instead_of_a_paste_explains_redirect_and_tester_errors_then_opens_again(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "", "", LANDED])

    code, _, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "check the app" in err
    assert "Redirect Callback URLs. Threads refuses http" in err
    assert "Threads Tester, then accept it on Threads" in err
    assert len(browser.opened) == 2
    assert stored(config_dir, f"threads-{THREADS_ID}")["token"] == LONG_TOKEN


def test_no_browser_prints_the_link_and_takes_the_paste_the_same_way(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "", "", LANDED])

    code, _, err = run(capsys, "auth", "login", "threads", "--no-browser")

    assert code == 0, err
    assert not browser.opened
    assert "Open Threads' sign-in in any browser:\n  https://threads.com/oauth/authorize?client_id=9&" in err
    assert "Website permissions → Invites" in err
    assert stored(config_dir, f"threads-{THREADS_ID}")["token"] == LONG_TOKEN


def test_an_address_from_another_sign_in_is_refused_and_asked_again(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", LANDED.replace("STATE", "OTHER"), LANDED])

    code, _, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "That address isn't from this sign-in" in err
    assert len([call for call in fake_graph.calls if call.method == "POST"]) == 1


def test_signing_in_the_connected_account_again_only_renews_its_token_and_says_so(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    threads_login(config_dir)
    answer_sign_in(fake_graph)
    at_terminal.append(LANDED)

    code, out, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "Choice" not in err
    assert "Threads signs in whoever is signed in to threads.com" in err
    assert "already connected, so skit only renewed its token" in err
    assert stored(config_dir, f"threads-{THREADS_ID}")["token"] == LONG_TOKEN
    assert len(out["assets"]["threads"]) == 1


def test_adding_another_threads_account_from_the_menu_says_to_switch_first(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    threads_login(config_dir)
    answer_sign_in(fake_graph, user_id="25000000000002", username="second")
    at_terminal.extend(["2", LANDED])

    code, out, err = run(capsys, "auth", "login")

    assert code == 0, err
    assert "Add another Threads account" in err
    assert "Threads signs in whoever is signed in to threads.com" in err
    assert "its own Threads Tester invite" in err
    assert "Signed in to Threads as @second" in err
    assert sorted(entry["username"] for entry in out["assets"]["threads"]) == ["language_ranch", "second"]


def test_a_threads_login_meta_no_longer_accepts_is_offered_as_missing(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    facebook.everything_connected(isolated_env)
    fb_valid = {"app_id": "1", "is_valid": True, "expires_at": 0, "data_access_expires_at": NOW + DAY}
    fake_graph.on("GET", f"{facebook.FB}/debug_token", {"data": fb_valid})
    answer_sign_in(fake_graph)
    expired = {"is_valid": False, "error": {"message": "Session has expired."}}
    fake_graph.respond("GET", f"{TH_V}/debug_token", httpx.Response(200, json={"data": expired}), sign_in_debug())
    at_terminal.extend(["", LANDED])

    code, _, err = run(capsys, "auth", "login")

    assert code == 0, err
    assert "1  Connect what's missing: Threads" in err
    assert "already connected, so skit only renewed its token" in err
    assert stored(isolated_env, f"threads-{THREADS_ID}")["token"] == LONG_TOKEN


def test_a_missing_threads_permission_names_the_commands_and_s_skips_it(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    with_threads_app(config_dir)
    answer_sign_in(fake_graph, scopes=WITHOUT_DELETE)
    at_terminal.extend(["", LANDED, "s"])

    code, out, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert "skit th post delete" in err
    assert "needs threads_delete" in err
    assert "Access the Threads API → Customize → Permissions" in err
    assert stored(config_dir, f"threads-{THREADS_ID}")["skipped"] == ["threads_delete"]
    assert out["logins"][0]["skipped"] == ["threads_delete"]


def test_enter_on_a_missing_threads_permission_signs_in_again(capsys, config_dir, fake_graph, at_terminal, browser):
    with_threads_app(config_dir)
    answer_sign_in(fake_graph)
    fake_graph.respond(
        "GET", f"{TH_V}/debug_token", sign_in_debug(scopes=WITHOUT_DELETE), sign_in_debug(scopes=EVERY_SCOPE)
    )
    at_terminal.extend(["", LANDED, "", LANDED])

    code, _, err = run(capsys, "auth", "login", "threads")

    assert code == 0, err
    assert len([call for call in fake_graph.calls if call.method == "POST"]) == 2
    assert "threads_delete" in stored(config_dir, f"threads-{THREADS_ID}")["scopes"]


@pytest.fixture
def probe(registry):
    """A Threads operation that makes one call, standing in for any command."""
    from social_kit import threads
    from social_kit.core.operation import operation

    @operation(platform=threads.PLATFORM, noun="probe", verb="get", safety="read")
    def probe() -> dict:
        """Read the account."""
        return threads.graph.get("/me")

    return probe


def answer_refresh(fake_graph, token: str = "THAArefreshed") -> None:
    fake_graph.on("GET", f"{TH}/refresh_access_token", {"access_token": token, "expires_in": 60 * DAY})


def tokens_sent(fake_graph, path: str) -> list[str]:
    return [dict(call.url.params)["access_token"] for call in fake_graph.calls if call.url.path == path]


def test_a_token_within_30_days_of_expiry_is_refreshed_silently_on_use(config_dir, fake_graph, probe):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - 31 * DAY)
    answer_refresh(fake_graph)
    fake_graph.on("GET", f"{TH_V}/me", {"id": THREADS_ID})

    probe()

    assert tokens_sent(fake_graph, "/refresh_access_token") == ["THAAold"]
    assert fake_graph.calls[0].url.params["grant_type"] == "th_refresh_token"
    assert tokens_sent(fake_graph, "/v1.0/me") == ["THAArefreshed"]
    login = stored(config_dir, f"threads-{THREADS_ID}")
    assert (login["token"], login["issued_at"], login["expires_at"]) == ("THAArefreshed", NOW, NOW + 60 * DAY)
    assert login["assets"][0]["token"] == "THAArefreshed"


@pytest.mark.parametrize("age", [29 * DAY, 23 * 3600], ids=["over 30 days left", "under 24 h old"])
def test_a_token_not_due_is_used_as_it_is(config_dir, fake_graph, probe, age):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - age, expires_at=NOW + 20 * DAY if age < DAY else NOW - age + 60 * DAY)
    fake_graph.on("GET", f"{TH_V}/me", {"id": THREADS_ID})

    probe()

    assert tokens_sent(fake_graph, "/refresh_access_token") == []
    assert tokens_sent(fake_graph, "/v1.0/me") == ["THAAold"]


def test_a_refresh_meta_refuses_leaves_the_call_on_the_old_token(config_dir, fake_graph, probe):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - 40 * DAY)
    fake_graph.error("GET", f"{TH}/refresh_access_token", code=190, message="Session has expired.")
    fake_graph.on("GET", f"{TH_V}/me", {"id": THREADS_ID})

    assert probe() == {"id": THREADS_ID}
    assert tokens_sent(fake_graph, "/v1.0/me") == ["THAAold"]
    assert stored(config_dir, f"threads-{THREADS_ID}")["token"] == "THAAold"


def test_auth_refresh_forces_the_threads_refresh_then_rediscovers(capsys, config_dir, fake_graph):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - 2 * DAY)
    answer_refresh(fake_graph)
    fake_graph.on("GET", f"{TH_V}/me", {"id": THREADS_ID, "username": "renamed"})

    code, out, err = run(capsys, "auth", "refresh")

    assert code == 0, err
    assert tokens_sent(fake_graph, "/refresh_access_token") == ["THAAold"]
    assert tokens_sent(fake_graph, "/v1.0/me") == ["THAArefreshed"]
    assert stored(config_dir, f"threads-{THREADS_ID}")["token"] == "THAArefreshed"
    assert out["assets"]["threads"][0]["username"] == "renamed"


def test_auth_refresh_reports_a_refresh_meta_refuses(capsys, config_dir, fake_graph):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - 3600)
    fake_graph.error("GET", f"{TH}/refresh_access_token", code=190, message="Token is too new to refresh.")

    code, out, _ = run(capsys, "auth", "refresh")

    assert code == 0
    assert f"threads-{THREADS_ID}" in out["note"]
    assert "Token is too new to refresh" in out["note"]


def test_auth_refresh_rediscovers_even_when_the_token_refresh_is_refused(capsys, config_dir, fake_graph):
    with_threads_app(config_dir)
    threads_login(config_dir, issued_at=NOW - 3600)
    fake_graph.error("GET", f"{TH}/refresh_access_token", code=190, message="Token is too new to refresh.")
    fake_graph.on("GET", f"{TH_V}/me", {"id": THREADS_ID, "username": "renamed"})

    code, out, _ = run(capsys, "auth", "refresh")

    assert code == 0
    assert tokens_sent(fake_graph, "/v1.0/me") == ["THAAold"]
    assert out["assets"]["threads"][0]["username"] == "renamed"
    assert "Token is too new to refresh" in out["note"]
