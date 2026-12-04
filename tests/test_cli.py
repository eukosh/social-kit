"""CLI contract: one JSON document on stdout, the error envelope on stderr, stable exit codes."""

import hashlib
import hmac
import io
import json
import os
import re
import subprocess
import sys
from importlib.metadata import version

import httpx
import pytest

from social_kit.cli import main

from .fakes import APP_SECRET, IG_ID, PAGE_ID, PAGE_TOKEN, ig_user, instagram, page, write_json, write_login

PROFILE_URL = f"graph.facebook.com/v26.0/{IG_ID}"


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.mark.parametrize("platform", ["ig", "instagram"])
def test_profile_get_prints_the_profile_as_compact_json(capsys, config_dir, fake_graph, platform):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(website=None))

    code, out, err = run(capsys, platform, "profile", "get")

    assert (code, err) == (0, "")
    assert out.count("\n") == 1
    assert json.loads(out) == {
        "id": IG_ID,
        "username": "language_ranch",
        "name": "Language Ranch",
        "biography": "Learn languages on the ranch.",
        "profile_picture_url": "https://scontent.example/pic.jpg",
        "followers_count": 120,
        "follows_count": 15,
        "media_count": 42,
        "url": "https://www.instagram.com/language_ranch/",
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }


def test_instagram_calls_carry_the_page_token_and_its_appsecret_proof(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user())

    run(capsys, "ig", "profile", "get")

    params = fake_graph.params
    assert params["access_token"] == PAGE_TOKEN
    assert params["appsecret_proof"] == hmac.new(APP_SECRET.encode(), PAGE_TOKEN.encode(), hashlib.sha256).hexdigest()


def two_instagram_accounts(config_dir) -> None:
    write_login(config_dir)
    write_login(
        config_dir,
        page("200", "Other Page", "otherpage"),
        instagram("17841400000000002", "Other_Account", "Other Shop", via="200"),
        login_id="facebook-2",
    )


@pytest.mark.parametrize("ref", ["17841400000000002", "@other_account", "OTHER_ACCOUNT", "other shop"])
def test_as_picks_the_asset_by_id_username_or_name(capsys, config_dir, fake_graph, ref):
    two_instagram_accounts(config_dir)
    fake_graph.on("GET", "graph.facebook.com/v26.0/17841400000000002", ig_user(id="17841400000000002"))

    code, _, _ = run(capsys, "ig", "profile", "get", "--as", ref)

    assert code == 0
    assert fake_graph.calls[-1].url.path == "/v26.0/17841400000000002"


def test_the_default_asset_acts_when_none_is_named(capsys, config_dir, fake_graph):
    two_instagram_accounts(config_dir)
    write_json(config_dir / "defaults.json", {"instagram": "17841400000000002"})
    fake_graph.on("GET", "graph.facebook.com/v26.0/17841400000000002", ig_user(id="17841400000000002"))

    assert run(capsys, "ig", "profile", "get")[0] == 0


def test_several_assets_and_no_default_is_exit_2_naming_them(capsys, config_dir, fake_graph):
    two_instagram_accounts(config_dir)

    code, out, err = run(capsys, "ig", "profile", "get")

    assert (code, out) == (2, "")
    error = json.loads(err)["error"]
    assert error["type"] == "invalid_request"
    assert "@language_ranch" in error["message"]
    assert "@Other_Account" in error["message"]
    assert not fake_graph.calls


def test_as_matching_nothing_is_exit_3_listing_the_assets(capsys, config_dir, fake_graph):
    two_instagram_accounts(config_dir)

    code, _, err = run(capsys, "ig", "profile", "get", "--as", "@nobody")

    error = json.loads(err)["error"]
    assert (code, error["type"]) == (3, "not_found")
    assert {asset["id"] for asset in error["details"]["assets"]} == {IG_ID, "17841400000000002"}
    assert "skit auth login instagram" in error["message"]


def test_no_login_is_exit_4(capsys, config_dir):
    code, _, err = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(err)["error"]["type"]) == (4, "not_authorized")


def test_meta_errors_keep_the_raw_codes(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=1234, subcode=5678, message="Something odd.")

    code, out, err = run(capsys, "ig", "profile", "get")

    assert (code, out) == (1, "")
    assert json.loads(err) == {
        "error": {
            "type": "error",
            "message": "Meta API error (1234/5678): Something odd.",
            "details": {"meta": {"code": 1234, "error_subcode": 5678, "fbtrace_id": "trace"}},
        }
    }


def test_meta_server_errors_are_exit_7(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, {}, status=502)

    code, _, err = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(err)["error"]["details"]["reason"]) == (7, "meta_unavailable")


def test_usage_errors_are_exit_2_with_type_usage(capsys):
    code, out, err = run(capsys, "ig", "profile", "get", "--nope")

    assert (code, out) == (2, "")
    assert json.loads(err)["error"]["type"] == "usage"


def test_version(capsys):
    code, out, _ = run(capsys, "--version")

    assert code == 0
    assert out.strip() == version("social-kit")


def test_a_terminal_gets_indented_coloured_json(capsys, config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user())
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TTY_COMPATIBLE", "1")

    code, out, _ = run(capsys, "ig", "profile", "get")

    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    assert code == 0
    assert plain != out
    assert '\n  "username": "language_ranch"' in plain
    assert json.loads(plain)["id"] == IG_ID


def test_a_closed_pipe_is_not_an_error(config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user())

    class ClosedPipe(io.StringIO):
        def write(self, text):
            raise BrokenPipeError

    monkeypatch.setattr(sys, "stdout", ClosedPipe())

    assert main(["ig", "profile", "get"]) == 0


def test_an_asset_whose_page_is_missing_from_its_login_asks_to_log_in_again(capsys, config_dir, fake_graph):
    write_login(config_dir, instagram())

    code, _, err = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(err)["error"]["type"]) == (4, "not_authorized")
    assert not fake_graph.calls


def test_a_blank_as_means_none_given(capsys, config_dir, fake_graph):
    write_login(config_dir, page(), instagram(), instagram("17841400000000002", "nameless", None))
    write_json(config_dir / "defaults.json", {"instagram": IG_ID})
    fake_graph.on("GET", PROFILE_URL, ig_user())

    assert run(capsys, "ig", "profile", "get", "--as", " ")[0] == 0
    assert fake_graph.calls[-1].url.path == f"/v26.0/{IG_ID}"


def test_a_numeric_default_matches(capsys, config_dir, fake_graph):
    two_instagram_accounts(config_dir)
    (config_dir / "defaults.json").write_text('{"instagram": 17841400000000002}')
    fake_graph.on("GET", "graph.facebook.com/v26.0/17841400000000002", ig_user(id="17841400000000002"))

    assert run(capsys, "ig", "profile", "get")[0] == 0


def test_an_asset_never_falls_back_to_the_user_token(capsys, config_dir, fake_graph):
    unlinked = {key: value for key, value in instagram().items() if key != "via"}
    write_login(config_dir, page(), unlinked)

    code, _, err = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(err)["error"]["type"]) == (4, "not_authorized")
    assert not fake_graph.calls


def test_a_broken_asset_does_not_block_a_healthy_one(capsys, config_dir, fake_graph):
    write_login(config_dir, page(), instagram(), instagram("17841400000000002", "broken", via="404"))
    fake_graph.on("GET", PROFILE_URL, ig_user())

    assert run(capsys, "ig", "profile", "get", "--as", "@language_ranch")[0] == 0


def test_a_stale_platform_variable_is_named_in_the_error(capsys, config_dir, monkeypatch):
    write_login(config_dir)
    monkeypatch.setenv("SKIT_INSTAGRAM", "@gone")

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 3
    assert "SKIT_INSTAGRAM" in json.loads(err)["error"]["message"]


def test_a_login_file_that_is_not_an_object_is_named(capsys, config_dir):
    write_login(config_dir)
    (config_dir / "logins" / "facebook-1.json").write_text("[]")

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 4
    assert "facebook-1.json" in json.loads(err)["error"]["message"]


def test_local_commands_work_whatever_the_http_settings():
    env = {**os.environ, "SSL_CERT_FILE": "/nonexistent.pem"}
    code = "import sys; from social_kit.cli import main; sys.exit(main(['--version']))"
    assert subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, check=False).returncode == 0


def test_output_is_utf8_whatever_the_stream_encoding(config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(biography="Ranch 🤠"))
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stdout)

    assert main(["ig", "profile", "get"]) == 0
    stdout.flush()
    assert json.loads(stdout.buffer.getvalue().decode())["biography"] == "Ranch 🤠"


def test_an_asset_without_an_id_is_ignored(capsys, config_dir, fake_graph):
    write_login(config_dir, page(), instagram(), {"platform": "instagram", "username": "no_id", "via": PAGE_ID})
    fake_graph.on("GET", PROFILE_URL, ig_user())

    assert run(capsys, "ig", "profile", "get")[0] == 0
    assert [call.url.path for call in fake_graph.calls] == [f"/v26.0/{IG_ID}"]


def test_an_ambiguous_platform_variable_is_named_in_the_error(capsys, config_dir, monkeypatch):
    write_login(config_dir, page(), instagram(), instagram("17841400000000002", "other"))
    monkeypatch.setenv("SKIT_INSTAGRAM", "Language Ranch")

    code, _, err = run(capsys, "ig", "profile", "get")

    assert code == 2
    assert "SKIT_INSTAGRAM" in json.loads(err)["error"]["message"]


def test_an_error_with_a_broken_character_still_prints_the_envelope(config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    broken = rb'{"error": {"message": "Cut \ud83d", "code": 1234}}'
    fake_graph.respond("GET", PROFILE_URL, httpx.Response(400, content=broken))
    stderr = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stderr", stderr)

    assert main(["ig", "profile", "get"]) == 1
    stderr.flush()
    assert json.loads(stderr.buffer.getvalue().decode())["error"]["message"].endswith("Cut \ud83d")


def test_secrets_never_reach_the_error_envelope(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=1234, message="Bad call /me?access_token=EAAB123&appsecret_proof=abc")

    _, _, err = run(capsys, "ig", "profile", "get")

    assert "EAAB123" not in err
    assert "access_token=***&appsecret_proof=***" in json.loads(err)["error"]["message"]


def test_secrets_never_reach_a_usage_error(capsys):
    code, _, err = run(capsys, "ig", "profile", "get", "--token", "EAAB123")

    assert code == 2
    assert "EAAB123" not in err


def test_reads_retry_meta_being_unavailable_twice(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.respond(
        "GET",
        PROFILE_URL,
        httpx.Response(503),
        httpx.ConnectError("refused"),
        httpx.Response(200, json=ig_user()),
    )

    code, out, _ = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(out)["id"]) == (0, IG_ID)
    assert len(fake_graph.calls) == 3


def test_reads_give_up_after_two_retries(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.respond("GET", PROFILE_URL, httpx.ConnectError("refused"))

    code, _, _ = run(capsys, "ig", "profile", "get")

    assert (code, len(fake_graph.calls)) == (7, 3)


def test_a_refusal_is_not_retried(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=4)

    run(capsys, "ig", "profile", "get")

    assert len(fake_graph.calls) == 1


def usage_headers(percent: int) -> dict[str, str]:
    return {"X-App-Usage": json.dumps({"call_count": percent, "total_cputime": 5, "total_time": 5})}


def test_usage_above_75_percent_warns_on_stderr_with_the_usage(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(), headers=usage_headers(76))

    code, out, err = run(capsys, "ig", "profile", "get")

    assert (code, json.loads(out)["id"]) == (0, IG_ID)
    [line] = err.splitlines()
    warning = json.loads(line)["warning"]
    assert warning["reason"] == "rate_limit_near"
    assert warning["details"]["usage"] == {"app": {"call_count": 76, "total_cputime": 5, "total_time": 5}}


def test_usage_at_75_percent_stays_quiet(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(), headers=usage_headers(75))

    assert run(capsys, "ig", "profile", "get")[2] == ""


def test_usage_warns_once_per_command(capsys, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.respond(
        "GET",
        PROFILE_URL,
        httpx.Response(503, headers=usage_headers(80)),
        httpx.Response(200, json=ig_user(), headers=usage_headers(90)),
    )

    _, _, err = run(capsys, "ig", "profile", "get")

    assert len(err.splitlines()) == 1


def test_a_person_gets_the_warning_as_a_plain_line(capsys, config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(), headers=usage_headers(90))
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)

    _, _, err = run(capsys, "ig", "profile", "get")

    assert len(err.splitlines()) == 1
    assert re.sub(r"\x1b\[[0-9;]*m", "", err).startswith("Warning: Meta's rate limit is 90 % used.")
