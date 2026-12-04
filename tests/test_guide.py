"""`skit auth guide`: what is ready and what the user still has to do, from local files and the cloudflared check."""

import pytest

from social_kit.meta import setup

from .fakes import IG_ID, PAGE_ID, page, write_login
from .test_auth import run
from .test_login import EVERY_SCOPE, THREADS_ID, everything_connected


@pytest.fixture
def cloudflared(tmp_path, monkeypatch):
    """A cloudflared on PATH that reports its version."""
    folder = tmp_path / "bin"
    folder.mkdir()
    binary = folder / "cloudflared"
    binary.write_text("#!/bin/sh\necho 'cloudflared version 2025.8.1 (built 2025-08-12)'\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))


@pytest.fixture
def no_cloudflared(monkeypatch):
    monkeypatch.setenv("PATH", "")


def titles(guide: dict) -> list[str]:
    return [step["title"] for step in guide["steps"]]


def tasks(guide: dict, title: str) -> str:
    [step] = [step for step in guide["steps"] if step["title"] == title]
    return "\n".join(step["tasks"])


def test_with_nothing_set_up_it_gives_the_whole_dashboard_pass_then_the_terminal_sign_in(
    capsys, isolated_env, fake_graph, cloudflared
):
    code, out, err = run(capsys, "auth", "guide")

    assert code == 0, err
    assert out["ready"] == {"instagram": False, "facebook": False, "threads": False}
    assert titles(out) == ["Set up the Meta app (one dashboard pass)", "Sign in"]
    dashboard = tasks(out, "Set up the Meta app (one dashboard pass)")
    assert "Create a Business app named social-kit" in dashboard
    assert "instagram_manage_contents" in dashboard
    assert setup.THREADS_REDIRECT in dashboard
    assert "Threads Tester" in dashboard
    assert setup.PRIVACY_URL in dashboard
    sign_in = tasks(out, "Sign in")
    assert "Run `skit auth login` in a terminal" in sign_in
    assert "--no-browser" in sign_in
    assert "skit auth login --token" in sign_in
    assert out["cloudflared"] == "2025.8.1"
    assert not fake_graph.calls


def test_with_the_app_set_up_and_nobody_signed_in_it_lists_what_to_check_in_the_app(
    capsys, config_dir, fake_graph, cloudflared
):
    code, out, err = run(capsys, "auth", "guide")

    assert code == 0, err
    assert titles(out) == ["Check the app", "Sign in"]
    check = tasks(out, "Check the app")
    assert "Create a Business app" not in check
    assert setup.FACEBOOK_REDIRECT in check
    assert setup.THREADS_REDIRECT in check
    assert "Run `skit auth login` in a terminal" in tasks(out, "Sign in")


def test_with_everything_connected_no_step_is_left_and_the_defaults_are_named(
    capsys, isolated_env, fake_graph, cloudflared
):
    everything_connected(isolated_env)

    code, out, err = run(capsys, "auth", "guide")

    assert code == 0, err
    assert out["ready"] == {"instagram": True, "facebook": True, "threads": True}
    assert out["defaults"] == {
        "instagram": f"@language_ranch ({IG_ID})",
        "facebook": f"Language Ranch ({PAGE_ID})",
        "threads": f"@language_ranch ({THREADS_ID})",
    }
    assert out["steps"] == []
    assert not fake_graph.calls


def test_with_facebook_connected_only_threads_is_left_to_check_and_sign_in(capsys, config_dir, fake_graph, cloudflared):
    write_login(config_dir, scopes=EVERY_SCOPE)

    _, out, _ = run(capsys, "auth", "guide")

    assert out["ready"] == {"instagram": True, "facebook": True, "threads": False}
    assert titles(out) == ["Check the app", "Sign in"]
    assert setup.FACEBOOK_REDIRECT not in tasks(out, "Check the app")
    assert "Threads Tester" in tasks(out, "Check the app")
    assert "Run `skit auth login threads` in a terminal" in tasks(out, "Sign in")


def test_permissions_meta_did_not_grant_name_the_commands_the_fix_and_signing_in_again(
    capsys, isolated_env, fake_graph, cloudflared
):
    everything_connected(isolated_env)
    granted = [scope for scope in EVERY_SCOPE if scope not in ("instagram_manage_contents", "pages_manage_engagement")]
    write_login(isolated_env, scopes=granted, login_id="facebook-3", issued_at=1793103248)

    _, out, _ = run(capsys, "auth", "guide")

    assert titles(out) == ["Grant the missing permissions"]
    missing = tasks(out, "Grant the missing permissions")
    assert "Not granted: instagram_manage_contents, pages_manage_engagement" in missing
    assert "skit ig post delete" in missing and "skit fb comment hide" in missing
    assert setup.INSTAGRAM_EXTRAS_FIX in missing
    assert setup.PAGES_FIX in missing
    assert "skit auth login facebook" in missing


def test_a_skipped_permission_is_listed_as_skipped_and_not_as_a_step(capsys, config_dir, fake_graph, cloudflared):
    granted = [scope for scope in EVERY_SCOPE if scope != "instagram_manage_insights"]
    write_login(config_dir, scopes=granted, skipped=["instagram_manage_insights"])

    _, out, _ = run(capsys, "auth", "guide")

    assert out["skipped"] == ["instagram_manage_insights"]
    assert "Grant the missing permissions" not in titles(out)


def test_a_page_without_a_linked_instagram_account_says_how_to_link_one_then_refresh(
    capsys, config_dir, fake_graph, cloudflared
):
    write_login(config_dir, page(), scopes=EVERY_SCOPE)

    _, out, _ = run(capsys, "auth", "guide")

    assert out["ready"]["instagram"] is False
    link = tasks(out, "Link Instagram to a Page")
    assert "Edit profile → Page" in link
    assert link.endswith("Then run `skit auth refresh`.")


def test_linking_instagram_skipped_at_sign_in_is_not_a_step(capsys, config_dir, fake_graph, cloudflared):
    write_login(config_dir, page(), scopes=EVERY_SCOPE, skipped=["instagram"])

    _, out, _ = run(capsys, "auth", "guide")

    assert out["skipped"] == ["instagram"]
    assert "Link Instagram to a Page" not in titles(out)


def test_without_cloudflared_the_last_step_is_installing_it_and_why(capsys, isolated_env, no_cloudflared):
    everything_connected(isolated_env)

    _, out, _ = run(capsys, "auth", "guide")

    assert out["cloudflared"] == "not installed"
    assert titles(out) == ["Install cloudflared"]
    assert "needed to post local files to Instagram and Threads" in tasks(out, "Install cloudflared")
