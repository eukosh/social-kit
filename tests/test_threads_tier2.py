"""Tier 2 options of `skit th post create` and `th reply create`: quotes, polls, ghost posts, spoilers,
styled long text, GIFs, reply approvals and geo-gating."""

import io
import json
import sys

import httpx
import pytest

from social_kit.cli import main

from .fakes import TH_ID, graph_page, meta_error, th_post, th_reply
from .test_threads_posts import CONTAINER, CREATE, IMAGE_URL, POST, TH, creates, logged_in, published, run

__all__ = ["logged_in"]


def created(capsys, fake_graph, *args: str, command: str = "post") -> dict[str, str]:
    """The container of the post (or reply) `skit th post create ARGS` asked for, after it succeeded."""
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)
    code, result = run(capsys, "th", command, "create", *args)
    assert code == 0, result
    return creates(fake_graph)[-1]


def test_long_text_styling_markers_are_stripped_and_sent_as_utf8_byte_ranges(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--text", "Read on", "--long-text", "Привет 🐎 **жирный** and *it*")

    attachment = json.loads(sent["text_attachment"])
    assert attachment == {
        "plaintext": "Привет 🐎 жирный and it",
        "text_with_styling_info": [
            {"offset": 18, "length": 12, "styling_info": ["bold"]},
            {"offset": 35, "length": 2, "styling_info": ["italic"]},
        ],
    }
    assert sent["text"] == "Read on"


def styling(sent: dict[str, str]) -> list[tuple[str, list[str]]]:
    """Each styled range as the words it covers and its styles."""
    attachment = json.loads(sent["text_attachment"])
    plain = attachment["plaintext"].encode()
    return [
        (plain[r["offset"] : r["offset"] + r["length"]].decode(), r["styling_info"])
        for r in attachment.get("text_with_styling_info", [])
    ]


@pytest.mark.parametrize(
    ("long_text", "plain", "ranges"),
    [
        ("***both*** done", "both done", [("both", ["bold", "italic"])]),
        ("==hi== ++u++ ~~s~~", "hi u s", [("hi", ["highlight"]), ("u", ["underline"]), ("s", ["strikethrough"])]),
        ("**a ==b== c**", "a b c", [("a ", ["bold"]), ("b", ["bold", "highlight"]), (" c", ["bold"])]),
        ("***a** b*", "a b", [("a", ["bold", "italic"]), (" b", ["italic"])]),
        ("2 * 3 = 6", "2 * 3 = 6", []),
        ("**2 * 3** = 6", "2 * 3 = 6", [("2 * 3", ["bold"])]),
        (r"\*\*not bold\*\* and \\ back", r"**not bold** and \ back", []),
        (r"C:\path stays", r"C:\path stays", []),
    ],
)
def test_long_text_styling_nests_and_leaves_unmatched_or_escaped_markers_as_written(
    capsys, logged_in, fake_graph, long_text, plain, ranges
):
    sent = created(capsys, fake_graph, "--text", "Hi", "--long-text", long_text)

    assert json.loads(sent["text_attachment"])["plaintext"] == plain
    assert styling(sent) == ranges


def test_partly_overlapping_styling_is_refused_before_any_call(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "th", "post", "create", "--text", "Hi", "--long-text", "**a ==b** c==")

    assert code == 2
    assert "overlap" in envelope["error"]["message"]
    assert not fake_graph.calls


def test_text_spoilers_are_stripped_and_sent_as_utf8_byte_ranges(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--text", r"Ответ: ||Ruby|| wins, a | b, \|\|kept\|\|")

    assert sent["text"] == "Ответ: Ruby wins, a | b, ||kept||"
    assert json.loads(sent["text_entities"]) == [{"entity_type": "SPOILER", "offset": 12, "length": 4}]


def test_the_main_text_takes_spoilers_only(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--text", "**not bold** here")

    assert sent["text"] == "**not bold** here"
    assert "text_entities" not in sent


def test_raw_sends_text_and_long_text_as_written(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--text", r"||a|| \|", "--long-text", r"**b** \*", "--raw")

    assert sent["text"] == r"||a|| \|"
    assert "text_entities" not in sent
    assert json.loads(sent["text_attachment"]) == {"plaintext": r"**b** \*"}


def test_long_text_comes_from_a_file_or_stdin_with_a_link_at_its_end(capsys, logged_in, fake_graph, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("Part **one**\n"))

    sent = created(
        capsys, fake_graph, "--text", "Hi", "--long-text-file", "-", "--long-text-link", "https://ranch.example/"
    )

    assert json.loads(sent["text_attachment"]) == {
        "plaintext": "Part one",
        "link_attachment_url": "https://ranch.example/",
        "text_with_styling_info": [{"offset": 5, "length": 3, "styling_info": ["bold"]}],
    }


@pytest.mark.parametrize(
    ("args", "sent"),
    [
        (("--poll", "Ruby | Jet|Max"), {"poll_attachment": '{"option_a":"Ruby","option_b":"Jet","option_c":"Max"}'}),
        (("--ghost",), {"is_ghost_post": "true"}),
        (("--reply-approval",), {"enable_reply_approvals": "true"}),
        (("--countries", "de, at"), {"allowlisted_country_codes": "DE,AT"}),
        (("--gif", "YsTs5ltWtEhnq"), {"gif_attachment": '{"gif_id":"YsTs5ltWtEhnq","provider":"GIPHY"}'}),
    ],
)
def test_each_option_becomes_its_container_parameter(capsys, logged_in, fake_graph, args, sent):
    assert created(capsys, fake_graph, "--text", "Hi", *args) == {"media_type": "TEXT", "text": "Hi", **sent}


def test_a_gif_post_needs_no_text(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--gif", "YsTs5ltWtEhnq")

    assert "text" not in sent


def test_a_ghost_post_keeps_its_text_spoilers(capsys, logged_in, fake_graph):
    sent = created(capsys, fake_graph, "--text", "Gone ||soon||", "--ghost")

    assert (sent["text"], sent["is_ghost_post"]) == ("Gone soon", "true")
    assert json.loads(sent["text_entities"]) == [{"entity_type": "SPOILER", "offset": 5, "length": 4}]


def test_spoiler_blurs_a_carousel_on_its_own_container(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "POST",
        CREATE,
        httpx.Response(200, json={"id": "C1"}),
        httpx.Response(200, json={"id": "C2"}),
        httpx.Response(200, json={"id": CONTAINER}),
    )
    for child in ("C1", "C2"):
        fake_graph.on("GET", f"{TH}/{child}", {"status": "FINISHED"})
    published(fake_graph, th_post(POST, media_type="CAROUSEL_ALBUM"))

    code, result = run(capsys, "th", "post", "create", IMAGE_URL, IMAGE_URL, "--spoiler")

    assert code == 0, result
    assert [sent.get("is_spoiler_media") for sent in creates(fake_graph)] == [None, None, "true"]


def test_quote_takes_your_post_by_shortcode(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{TH_ID}/threads", graph_page([th_post("42", "QQQ")]))

    sent = created(capsys, fake_graph, "--text", "Look", "--quote", "QQQ")

    assert sent["quote_post_id"] == "42"


def test_a_refused_quote_says_development_mode_may_be_why(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", CREATE, meta_error(100, "Unsupported post request", status=400, subcode=33))

    code, envelope = run(capsys, "th", "post", "create", "--text", "Look", "--quote", "17999999999999999")

    assert code == 3
    assert "development mode" in envelope["error"]["message"]


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("--text", "Hi", "--long-text", "L", "--poll", "A|B"), "--poll"),
        (("--text", "Hi", "--long-text", "L", "--long-text-file", "x.txt"), "not both"),
        (
            (
                "--text",
                "Hi",
                "--long-text",
                "L",
                "--long-text-link",
                "https://a.example/",
                "--link",
                "https://b.example/",
            ),
            "--link",
        ),
        (("--text", "Hi", "--long-text-link", "https://a.example/"), "long text"),
        (("--text", "Hi", "--ghost", "--topic", "Ranch"), "--topic"),
        (("--text", "Hi", "--ghost", "--who-can-reply", "followers"), "--who-can-reply"),
        (("--text", "Hi", "--ghost", "--reply-approval"), "--reply-approval"),
        (("--text", "Hi", "--ghost", "--long-text", "L"), "--long-text"),
        (("--text", "Hi", "--ghost", "--raw"), "--raw"),
        ((IMAGE_URL, "--ghost"), "media"),
        ((IMAGE_URL, "--gif", "G"), "--gif"),
        ((IMAGE_URL, "--poll", "A|B"), "--poll"),
        ((IMAGE_URL, "--long-text", "L"), "long text"),
        (("--text", "Hi", "--spoiler"), "--spoiler"),
        (("--text", "Hi", "--poll", "A"), "2 to 4"),
        (("--text", "Hi", "--poll", "A|" + "x" * 26), "25"),
        (("--text", "Hi", "--countries", "DEU"), "two-letter"),
        (("--text", "Hi", "--gif", " "), "GIPHY"),
        (("--text", "Hi", "--quote", "QQQ", "--ghost"), "--quote"),
    ],
)
def test_option_conflicts_are_refused_before_any_call(capsys, logged_in, fake_graph, args, says):
    code, envelope = run(capsys, "th", "post", "create", *args)

    assert code == 2, envelope
    assert says in envelope["error"]["message"]
    assert not fake_graph.calls


@pytest.mark.parametrize("command", ["post", "reply"])
def test_help_lists_the_option_conflicts(capsys, command):
    assert main(["th", command, "create", "--help"]) == 0

    out = " ".join(capsys.readouterr().out.split())
    assert "Refused before any call: long text (long_text or long_text_file) with poll" in out
    assert "alt_text and spoiler without media" in out


def test_reply_create_takes_the_post_options(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}", th_reply(POST))

    sent = created(
        capsys,
        fake_graph,
        POST,
        "--text",
        "||Ruby||",
        "--poll",
        "Ruby|Jet",
        "--reply-approval",
        "--quote",
        "17999999999999999",
        command="reply",
    )

    assert sent["reply_to_id"] == POST
    assert (sent["text"], sent["quote_post_id"], sent["enable_reply_approvals"]) == (
        "Ruby",
        "17999999999999999",
        "true",
    )
    assert "poll_attachment" in sent and "text_entities" in sent


@pytest.mark.parametrize("option", [("--ghost",), ("--countries", "DE")])
def test_reply_create_has_no_ghost_or_countries(capsys, logged_in, fake_graph, option):
    assert main(["th", "reply", "create", POST, "--text", "Hi", *option]) != 0
    assert not fake_graph.calls


def test_reply_create_refuses_conflicts_before_looking_up_its_target(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "th", "reply", "create", "MYCODE", IMAGE_URL, "--poll", "A|B")

    assert code == 2
    assert "--poll" in envelope["error"]["message"]
    assert not fake_graph.calls
