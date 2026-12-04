"""`skit auth login`: the guided Facebook Login, driven through the CLI with a scripted terminal and browser."""

import json

import httpx
import pytest

from social_kit.meta import setup

from .fakes import IG_ID, PAGE_ID, ig_user, meta_error, write_app, write_json, write_login
from .test_auth import FB, NOW, defaults, error_of, graph_page, run, stored

USER_ID = "10229"
LONG_TOKEN = "EAAlong-lived"
APPROVED = {"code": "AQD123", "state": "STATE"}
DENIED = {"error": "access_denied", "error_reason": "user_denied", "state": "STATE"}
LANDED = "http://localhost:8765/callback?code=AQD123&state=STATE#_=_"
EVERY_SCOPE = list(setup.FACEBOOK_SCOPES)
ALL_BUT_ONE = [scope for scope in EVERY_SCOPE if scope != "pages_read_engagement"]


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr("time.time", lambda: float(NOW))


@pytest.fixture
def check_the_app(at_terminal) -> None:
    """App credentials are set up but nobody signed in yet: Enter past the "check the app" list first."""
    at_terminal.append("")


def answer_sign_in(fake_graph, *pages: dict, scopes=EVERY_SCOPE, declined=()) -> None:
    """Meta's side of one Facebook Login: code exchange, long-lived exchange, debug_token, permissions, discovery."""
    fake_graph.pages("GET", f"{FB}/oauth/access_token", {"access_token": "EAAshort"}, {"access_token": LONG_TOKEN})
    fake_graph.on("GET", f"{FB}/debug_token", user_debug(scopes))
    permissions = [{"permission": scope, "status": "granted"} for scope in scopes]
    permissions += [{"permission": scope, "status": "declined"} for scope in declined]
    fake_graph.on("GET", f"{FB}/me/permissions", {"data": permissions})
    fake_graph.on("GET", f"{FB}/me", {"id": USER_ID, "name": "Alex"})
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": list(pages) if pages else [graph_page()]})


def user_debug(scopes) -> dict:
    """debug_token on a long-lived user token from Facebook Login."""
    data = {"app_id": "1", "type": "USER", "application": "social-kit", "is_valid": True, "user_id": USER_ID}
    data |= {"issued_at": NOW, "expires_at": 0, "data_access_expires_at": NOW + 90 * 86400, "scopes": list(scopes)}
    return {"data": data}


def answer_app_check(fake_graph, app_id: str = "1") -> None:
    fake_graph.on("GET", f"{FB}/{app_id}", {"id": app_id, "name": "social-kit"})


def paths(fake_graph) -> list[str]:
    return [call.url.path.removeprefix("/v26.0") for call in fake_graph.calls]


def test_a_first_run_walks_the_dashboard_checks_the_app_then_signs_in(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    answer_app_check(fake_graph)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "1", "app-secret"])
    browser.outcomes.append(APPROVED)

    code, out, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "Privacy Policy URL: https://github.com/eukosh/social-kit/blob/main/PRIVACY.md" in err
    assert "Add all required permissions" in err
    assert "Threads Tester" not in err
    assert "check the app" not in err
    assert "All current and future" in err
    assert json.loads((isolated_env / "app.json").read_text()) == {"meta": {"app_id": "1", "app_secret": "app-secret"}}
    assert paths(fake_graph)[:2] == ["/1", "/oauth/access_token"]
    sign_in = browser.query()
    assert sign_in["redirect_uri"] == ["http://localhost:8765/callback"]
    assert (sign_in["client_id"], sign_in["state"]) == (["1"], ["STATE"])
    login = stored(isolated_env, f"facebook-{USER_ID}")
    assert (login["kind"], login["token"], login["name"]) == ("oauth", LONG_TOKEN, "Alex")
    assert defaults(isolated_env) == {"facebook": PAGE_ID, "instagram": IG_ID}
    assert out["assets"]["facebook"][0]["login"] == f"facebook-{USER_ID}"


@pytest.mark.parametrize(
    ("granular", "choice"),
    [
        ([{"scope": "pages_show_list"}], "all"),
        ([{"scope": "pages_show_list", "target_ids": [PAGE_ID]}], "picked"),
    ],
    ids=["all current and future", "picked"],
)
def test_the_login_records_whether_the_user_shared_everything_or_picked(
    capsys, config_dir, fake_graph, check_the_app, browser, granular, choice
):
    answer_sign_in(fake_graph)
    debugged = user_debug(EVERY_SCOPE)
    debugged["data"]["granular_scopes"] = granular
    fake_graph.on("GET", f"{FB}/debug_token", debugged)
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert stored(config_dir, f"facebook-{USER_ID}")["choice"] == choice


def test_app_credentials_meta_rejects_are_not_saved_and_asked_again(
    capsys, isolated_env, fake_graph, at_terminal, browser
):
    fake_graph.error("GET", f"{FB}/9", code=190, message="Invalid OAuth access token signature.")
    answer_app_check(fake_graph)
    answer_sign_in(fake_graph)
    at_terminal.extend(["", "9", "wrong", "1", "app-secret"])
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "Meta rejected that App ID and secret" in err
    assert json.loads((isolated_env / "app.json").read_text())["meta"]["app_id"] == "1"
    assert "wrong" not in err


THREADS_ID = "25000000000001"
OTHER_IG = "17841400000000002"


def everything_connected(config_dir) -> None:
    write_app(config_dir, threads_app_id="9", threads_app_secret="th-secret")
    write_login(config_dir, scopes=EVERY_SCOPE)
    write_login(
        config_dir,
        {"platform": "facebook", "id": "200", "name": "Second Page", "token": "page-token-200"},
        {"platform": "instagram", "id": OTHER_IG, "username": "other", "via": "200"},
        login_id="facebook-2",
        scopes=EVERY_SCOPE,
    )
    threads = {"platform": "threads", "id": THREADS_ID, "username": "language_ranch", "token": "THAA"}
    write_login(config_dir, threads, login_id=f"threads-{THREADS_ID}", kind="threads", app_id="9", token="THAA")
    write_json(config_dir / "defaults.json", {"instagram": IG_ID, "facebook": PAGE_ID, "threads": THREADS_ID})


def answer_checks(fake_graph) -> None:
    valid = {"app_id": "1", "is_valid": True, "expires_at": 0, "data_access_expires_at": NOW + 86400}
    fake_graph.on("GET", f"{FB}/debug_token", {"data": valid})
    fake_graph.on("GET", "graph.threads.net/v1.0/debug_token", {"data": {"is_valid": True}})


@pytest.fixture
def cloudflared(tmp_path, monkeypatch):
    """A cloudflared on PATH that reports its version."""
    folder = tmp_path / "bin"
    folder.mkdir()
    binary = folder / "cloudflared"
    binary.write_text("#!/bin/sh\necho 'cloudflared version 2025.8.1 (built 2025-08-12)'\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))


def test_the_summary_checks_each_login_once_stars_defaults_and_enter_stops(
    capsys, isolated_env, fake_graph, at_terminal, cloudflared
):
    everything_connected(isolated_env)
    answer_checks(fake_graph)
    at_terminal.append("")

    code, out, err = run(capsys, "auth", "login")

    assert code == 0, err
    assert sorted(paths(fake_graph)) == ["/debug_token", "/debug_token", "/v1.0/debug_token"]
    assert stored(isolated_env, "facebook-2")["check"] == {"at": NOW, "valid": True}
    assert "Instagram    @language_ranch ★, @other" in err
    assert "Threads      @language_ranch\n" in err
    assert "App          app 1, Threads app 9\n" in err
    assert "cloudflared  2025.8.1" in err
    assert "Add another Instagram account or Facebook Page" in err
    assert "Choice [Enter to stop]" in err
    assert sorted(path.name for path in isolated_env.iterdir()) == [".lock", "app.json", "defaults.json", "logins"]
    assert out["defaults"]["threads"] == THREADS_ID


def test_without_cloudflared_the_summary_gives_the_install_line_and_why(
    capsys, isolated_env, fake_graph, at_terminal, monkeypatch
):
    everything_connected(isolated_env)
    answer_checks(fake_graph)
    monkeypatch.setenv("PATH", "")
    at_terminal.append("")

    _, _, err = run(capsys, "auth", "login")

    assert "cloudflared  not installed:" in err
    assert "needed to post local files to Instagram and Threads" in err


def test_adding_a_page_finds_it_with_the_stored_token_without_opening_the_browser(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    write_login(config_dir, scopes=EVERY_SCOPE, issued_at=NOW - 10)
    answer_checks(fake_graph)
    fake_graph.on("GET", f"{FB}/me", {"id": "1", "name": "Alex"})
    fake_graph.on("GET", f"{FB}/me/accounts", {"data": [graph_page(), graph_page("300", "Third", "third", ig=False)]})

    code, out, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "Choice" not in err
    assert "New with your current sign-in: Third" in err
    assert not browser.opened
    assert dict(fake_graph.calls[-1].url.params)["access_token"] == "user-token"
    assert [entry["id"] for entry in out["assets"]["facebook"]] == [PAGE_ID, "300"]


def test_adding_with_nothing_new_opens_the_browser(capsys, config_dir, fake_graph, at_terminal, browser):
    write_login(config_dir, scopes=EVERY_SCOPE, issued_at=NOW - 10)
    answer_checks(fake_graph)
    answer_sign_in(fake_graph)
    browser.outcomes.append(APPROVED)
    at_terminal.append("2")

    code, _, err = run(capsys, "auth", "login")

    assert code == 0, err
    assert "Nothing new with your current sign-in" in err
    assert "needs their own sign-in" in err
    assert len(browser.opened) == 1


def test_leads_signs_in_again_asking_for_the_lead_permissions_too(capsys, config_dir, fake_graph, at_terminal, browser):
    write_login(config_dir, scopes=EVERY_SCOPE, issued_at=NOW - 10)
    answer_checks(fake_graph)
    answer_sign_in(fake_graph, scopes=[*EVERY_SCOPE, *setup.LEAD_SCOPES])
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "facebook", "--leads")

    assert code == 0, err
    asked = browser.query()["scope"][0].split(",")
    assert asked == [*setup.FACEBOOK_SCOPES, *setup.LEAD_SCOPES]
    assert set(setup.LEAD_SCOPES) <= set(stored(config_dir, f"facebook-{USER_ID}")["scopes"])


def test_without_leads_the_lead_permissions_are_neither_asked_for_nor_missed(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "leads_retrieval" not in browser.query()["scope"][0]
    assert "leads_retrieval" not in err


def test_with_credentials_saved_the_first_sign_in_lists_what_to_check_in_the_app(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "check the app. skit can't read these settings" in err
    assert "Valid OAuth Redirect URIs: add http://localhost:8765/callback" in err
    assert "Create a Business app" not in err


def test_enter_on_the_waiting_prompt_explains_what_the_browser_shows_then_reopens(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    browser.outcomes.extend([None, APPROVED])
    at_terminal.append("")

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    for shown in ('"URL blocked"', '"not available"', "won't load", "--no-browser"):
        assert shown in err
    assert len(browser.opened) == 2


def test_a_cancelled_sign_in_is_detected_and_opened_again(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    browser.outcomes.extend([DENIED, APPROVED])
    at_terminal.append("")

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "Facebook sign-in was cancelled." in err
    assert paths(fake_graph).count("/oauth/access_token") == 2


def test_an_address_from_another_sign_in_is_refused(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    browser.outcomes.extend([{"code": "AQD999", "state": "FORGED"}, APPROVED])

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "isn't from this sign-in" in err
    assert dict(fake_graph.calls[0].url.params)["code"] == "AQD123"


def test_a_sign_in_that_shares_no_page_starts_again_asking_again(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    fake_graph.pages("GET", f"{FB}/me/accounts", {"data": []}, {"data": [graph_page()]})
    browser.outcomes.extend([APPROVED, APPROVED])
    at_terminal.append("")

    code, _, err = run(capsys, "auth", "login", "facebook")

    assert code == 0, err
    assert "Facebook shared no Page with skit" in err
    assert "auth_type" not in browser.query(0)
    assert browser.query(1)["auth_type"] == ["rerequest"]
    assert stored(config_dir, f"facebook-{USER_ID}")["assets"][0]["id"] == PAGE_ID


def test_no_browser_prints_the_link_and_takes_the_landed_address(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    at_terminal.extend(["", LANDED])

    code, _, err = run(capsys, "auth", "login", "facebook", "--no-browser")

    assert code == 0, err
    assert not browser.opened
    assert "https://www.facebook.com/v26.0/dialog/oauth?client_id=1&redirect_uri=http%3A%2F%2Flocalhost" in err
    assert '"URL blocked"' in err
    assert dict(fake_graph.calls[0].url.params)["code"] == "AQD123"
    assert stored(config_dir, f"facebook-{USER_ID}")["token"] == LONG_TOKEN


def test_a_missing_permission_names_the_commands_that_wont_work_and_the_dashboard_fix(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    limited = ALL_BUT_ONE
    answer_sign_in(fake_graph)
    fake_graph.pages("GET", f"{FB}/debug_token", user_debug(limited), user_debug(EVERY_SCOPE))
    browser.outcomes.extend([APPROVED, APPROVED])
    at_terminal.append("")

    code, _, err = run(capsys, "auth", "login", "instagram")

    assert code == 0, err
    [line] = [line for line in err.splitlines() if line.endswith(": needs pages_read_engagement")]
    assert {"skit ig profile get", "skit ig post list", "skit ig post get"} <= set(
        line.strip().split(": ")[0].split(", ")
    )
    fixes = err.split("Add them to your app (https://developers.facebook.com/apps/), then sign in again:\n")[1]
    assert fixes.startswith("  Manage everything on your Page → Customize → Permissions")
    assert browser.query(1)["auth_type"] == ["rerequest"]
    assert "pages_read_engagement" in stored(config_dir, f"facebook-{USER_ID}")["scopes"]


def test_a_declined_permission_is_told_apart_and_s_skips_it_for_good(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph, scopes=ALL_BUT_ONE, declined=["pages_read_engagement"])
    browser.outcomes.append(APPROVED)
    at_terminal.append("s")

    code, out, err = run(capsys, "auth", "login", "instagram")

    assert code == 0, err
    assert "You unticked pages_read_engagement in Facebook's dialog" in err
    assert "Add them to your app" not in err
    login = stored(config_dir, f"facebook-{USER_ID}")
    assert (login["declined"], login["skipped"]) == (["pages_read_engagement"], ["pages_read_engagement"])
    assert out["logins"][0]["skipped"] == ["pages_read_engagement"]


@pytest.mark.parametrize(
    ("granted", "skipped"),
    [(ALL_BUT_ONE, ["pages_read_engagement"]), (EVERY_SCOPE, None)],
    ids=["still missing: not asked", "granted now: cleared"],
)
def test_a_skip_is_not_asked_again_and_clears_once_meta_grants_it(
    capsys, config_dir, fake_graph, at_terminal, browser, granted, skipped
):
    write_login(
        config_dir, login_id=f"facebook-{USER_ID}", scopes=["instagram_basic"], skipped=["pages_read_engagement"]
    )
    answer_sign_in(fake_graph, scopes=granted)
    browser.outcomes.append(APPROVED)

    code, _, err = run(capsys, "auth", "login", "instagram")

    assert code == 0, err
    assert "Skipped, not asked again: pages_read_engagement" in err
    assert stored(config_dir, f"facebook-{USER_ID}").get("skipped") == skipped


def test_no_linked_instagram_shows_both_ways_and_enter_checks_again_with_the_stored_token(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph)
    fake_graph.pages("GET", f"{FB}/me/accounts", {"data": [graph_page(ig=False)]}, {"data": [graph_page()]})
    browser.outcomes.append(APPROVED)
    at_terminal.append("")

    code, out, err = run(capsys, "auth", "login", "instagram")

    assert code == 0, err
    assert "No Instagram account is linked to Language Ranch" in err
    assert "Edit profile → Page" in err
    assert "Linked accounts → Instagram" in err
    assert "Found Instagram @language_ranch." in err
    assert dict(fake_graph.calls[-1].url.params)["access_token"] == LONG_TOKEN
    assert len(browser.opened) == 1
    assert out["defaults"]["instagram"] == IG_ID


def test_r_signs_in_again_and_s_skips_linking_for_good(
    capsys, config_dir, check_the_app, fake_graph, at_terminal, browser
):
    answer_sign_in(fake_graph, graph_page(ig=False))
    browser.outcomes.extend([APPROVED, APPROVED])
    at_terminal.extend(["r", "s"])

    code, out, err = run(capsys, "auth", "login", "instagram")

    assert code == 0, err
    assert browser.query(1)["auth_type"] == ["rerequest"]
    assert stored(config_dir, f"facebook-{USER_ID}")["skipped"] == ["instagram"]
    assert "instagram" not in out["assets"]


PROFILE = f"{FB}/{IG_ID}"


def expired_then_fine(fake_graph):
    expired = meta_error(190, "Session has expired.", subcode=463)
    fake_graph.respond("GET", PROFILE, expired, httpx.Response(200, json=ig_user()))


def test_an_expired_login_at_a_terminal_offers_the_sign_in_and_carries_on(
    capsys, config_dir, fake_graph, at_terminal, browser
):
    write_login(config_dir, scopes=EVERY_SCOPE)
    expired_then_fine(fake_graph)
    answer_sign_in(fake_graph)
    browser.outcomes.append(APPROVED)
    at_terminal.append("")

    code, out, err = run(capsys, "ig", "profile", "get")

    assert code == 0, err
    assert "Login for facebook-1 expired. Open the browser to log in again? [Y/n]" in err
    assert out["username"] == "language_ranch"
    assert "Connected so far" not in err


def test_an_expired_login_declined_at_the_prompt_is_exit_4(capsys, config_dir, fake_graph, at_terminal, browser):
    write_login(config_dir)
    expired_then_fine(fake_graph)
    at_terminal.append("n")

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 4
    # A real terminal echoes the answer's newline; the scripted one doesn't.
    assert error_of(err[err.index('{"error"') :])["details"]["reason"] == "login_expired"
    assert not browser.opened


def test_an_expired_login_without_a_terminal_is_exit_4_naming_the_login(capsys, config_dir, fake_graph, browser):
    write_login(config_dir)
    expired_then_fine(fake_graph)

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 4
    error = error_of(err)
    assert (error["details"]["reason"], error["details"]["login"]) == ("login_expired", "facebook-1")
    assert "skit auth login" in error["message"]
    assert not browser.opened


def test_without_a_terminal_the_browser_sign_in_points_at_token(capsys, config_dir, monkeypatch):
    code, _, err = run(capsys, "auth", "login", stdin="", monkeypatch=monkeypatch)

    assert code == 2
    assert "--token" in error_of(err)["message"]
