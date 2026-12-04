"""One redaction function blanks secrets in every message, detail and stderr line."""

import pytest

from social_kit.core.redact import redact


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("GET /me?access_token=EAAB123&fields=id", "GET /me?access_token=***&fields=id"),
        ("appsecret_proof=9f86d081884c7d65", "appsecret_proof=***"),
        ("client_secret=s3cr3t&grant_type=x", "client_secret=***&grant_type=x"),
        ("redirect?code=AQBx-y_z#_", "redirect?code=***#_"),
        ("token=abc def", "token=*** def"),
        ("key=AIzaSy", "key=***"),
        ("signature=deadbeef", "signature=***"),
        ("fb_exchange_token=EAAB&input_token=EAAC", "fb_exchange_token=***&input_token=***"),
        ('{"access_token": "EAAB123", "id": "1"}', '{"access_token": "***", "id": "1"}'),
        ("{'client_secret': 's3cr3t'}", "{'client_secret': '***'}"),
        ("skit auth login --token EAAB123 --as x", "skit auth login --token *** --as x"),
        ("--token=EAAB123", "--token=***"),
        ("https://user:pass@proxy.example:8080/path", "https://***@proxy.example:8080/path"),
        ("socks5://token@proxy.example", "socks5://***@proxy.example"),
        ("error_subcode=463 and subcode=1", "error_subcode=463 and subcode=1"),
        ("country_code=DE&error_code=2207&sort_key=x", "country_code=DE&error_code=2207&sort_key=x"),
        ("app_secret=s3cr3t&secret=s", "app_secret=***&secret=***"),
        (
            "no secrets here: https://graph.facebook.com/v26.0/me",
            "no secrets here: https://graph.facebook.com/v26.0/me",
        ),
    ],
)
def test_secret_values_in_text_are_blanked(text, expected):
    assert redact(text) == expected


def test_details_are_redacted_through_and_through_keeping_numeric_codes():
    details = {
        "meta": {"code": 190, "error_subcode": 463, "fbtrace_id": "trace"},
        "url": "https://graph.facebook.com/me?access_token=EAAB",
        "token": "EAAB",
        "code": "AQBx",
        "items": ["key=abc", 3, None],
        "country_code": "DE",
        "error_code": "OAuthException",
        "threads_app_secret": "s3cr3t",
    }

    assert redact(details) == {
        "meta": {"code": 190, "error_subcode": 463, "fbtrace_id": "trace"},
        "url": "https://graph.facebook.com/me?access_token=***",
        "token": "***",
        "code": "***",
        "items": ["key=***", 3, None],
        "country_code": "DE",
        "error_code": "OAuthException",
        "threads_app_secret": "***",
    }
