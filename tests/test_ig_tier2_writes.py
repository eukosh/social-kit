"""Instagram tier 2 writes: likes, collab invites, post create extras, and mentions answered from a link."""

import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, ig_media, write_login

GRAPH = "graph.facebook.com/v26.0"
POST = "17900000000000001"


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_post_like_likes_a_post_by_id(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{IG_ID}/likes", {"success": True})

    code, result = run(capsys, "ig", "post", "like", "17900000000000555")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"media_id": "17900000000000555"}
    assert (result["post_id"], result["liked"]) == ("17900000000000555", True)
    assert result["asset"] == {"id": IG_ID, "username": "language_ranch"}
    assert result["details"]["pacing"]["writes_last_hour"] == 0


def test_post_unlike_takes_your_own_post_by_link(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/media", {"data": [ig_media(POST)]})
    fake_graph.on("DELETE", f"{GRAPH}/{IG_ID}/likes", {"success": True})

    code, result = run(capsys, "ig", "post", "unlike", "https://www.instagram.com/p/DA1bC2dE3fG/")

    assert code == 0
    assert fake_graph.params["media_id"] == POST
    assert (result["post_id"], result["liked"]) == (POST, False)


@pytest.mark.parametrize(("verb", "accept"), [("accept", "true"), ("decline", "false")])
def test_collab_accept_and_decline_answer_an_invite_by_its_media_id(capsys, logged_in, fake_graph, verb, accept):
    fake_graph.on("POST", f"{GRAPH}/{IG_ID}/collaboration_invites", {"success": True})

    code, result = run(capsys, "ig", "collab", verb, "17900000000000321")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"media_id": "17900000000000321", "accept": accept}
    assert (result["media_id"], result["accepted"]) == ("17900000000000321", accept == "true")


def test_collab_accept_refuses_what_is_not_an_invite_id_before_calling(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "collab", "accept", "https://www.instagram.com/p/DA1bC2dE3fG/")

    assert code == 2
    assert "collab list" in result["error"]["message"]
    assert not fake_graph.calls


def test_collab_answer_meta_reports_unsuccessful_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{IG_ID}/collaboration_invites", {"success": False})

    code, result = run(capsys, "ig", "collab", "accept", "17900000000000321")

    assert code != 0
    assert "skit ig collab list" in result["error"]["message"]


CREATE = f"{GRAPH}/{IG_ID}/media"
CONTAINER = "17890000000000001"
PHOTO_URL = "https://cdn.example/photo.jpg"
VIDEO_URL = "https://cdn.example/clip.mp4"


def published(fake_graph, **overrides) -> None:
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})
    fake_graph.on("POST", f"{CREATE}_publish", {"id": POST})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, **overrides))


def creates(fake_graph) -> list[dict]:
    """The container create calls' forms, JSON-valued parameters decoded."""
    found = []
    for call in fake_graph.calls:
        if call.method == "POST" and call.url.path == f"/v26.0/{IG_ID}/media":
            sent = form(call)
            found.append({key: json.loads(value) if value[:1] in "[{" else value for key, value in sent.items()})
    return found


def test_a_photo_takes_collaborators_tags_and_a_location(capsys, logged_in, fake_graph):
    published(fake_graph)

    code, _ = run(
        capsys,
        "ig", "post", "create", PHOTO_URL,
        "--collaborator", "@Friend.One",
        "--collaborator", "https://instagram.com/friend_two/",
        "--tag", "@rider:0.25,0.75",
        "--tag", "@horse",
        "--location", "110843418940484",
    )  # fmt: skip

    assert code == 0
    assert creates(fake_graph) == [
        {
            "image_url": PHOTO_URL,
            "collaborators": ["friend.one", "friend_two"],
            "user_tags": [{"username": "rider", "x": 0.25, "y": 0.75}, {"username": "horse", "x": 0.5, "y": 0.5}],
            "location_id": "110843418940484",
        }
    ]


def test_a_sponsor_is_found_by_username_and_sent_by_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}", {"business_discovery": {"id": "17841400000000777"}, "id": IG_ID})
    published(fake_graph)

    code, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--sponsor", "@BlueBottle")

    assert code == 0
    assert fake_graph.calls[0].url.params["fields"] == "business_discovery.username(bluebottle){id}"
    assert creates(fake_graph) == [{"image_url": PHOTO_URL, "branded_content_sponsor_ids": ["17841400000000777"]}]


def test_a_sponsor_discovery_cannot_find_stops_before_any_container(capsys, logged_in, fake_graph):
    fake_graph.error("GET", f"{GRAPH}/{IG_ID}", code=110, subcode=2207013, message="The user cannot be found.")

    code, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--sponsor", "@nobody")

    assert code == 3
    assert not creates(fake_graph)


def test_a_caption_with_a_poll_becomes_its_question(capsys, logged_in, fake_graph):
    published(fake_graph)

    code, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--caption", "Which horse?", "--poll", "Ruby|Jet|Max")

    assert code == 0
    assert creates(fake_graph) == [
        {
            "image_url": PHOTO_URL,
            "caption": "Which horse?",
            "poll_attachment": {"option_a": "Ruby", "option_b": "Jet", "option_c": "Max"},
        }
    ]


def test_a_comment_prompt_turns_the_caption_into_the_prompt(capsys, logged_in, fake_graph):
    published(fake_graph)

    code, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--caption", "Name the foal", "--comment-prompt")

    assert code == 0
    assert creates(fake_graph)[0]["is_comment_prompt_used"] == "true"


def test_a_reel_takes_audio_a_trial_and_tags_without_a_position(capsys, logged_in, fake_graph):
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    code, _ = run(
        capsys,
        "ig", "post", "create", VIDEO_URL,
        "--audio", "587784541076604",
        "--trial", "auto",
        "--tag", "@rider",
        "--collaborator", "friend",
    )  # fmt: skip

    assert code == 0
    assert creates(fake_graph) == [
        {
            "media_type": "REELS",
            "video_url": VIDEO_URL,
            "collaborators": ["friend"],
            "user_tags": [{"username": "rider"}],
            "audio_configuration": {"audio_id": "587784541076604"},
            "trial_params": {"graduation_strategy": "SS_PERFORMANCE"},
        }
    ]


def test_a_manual_trial_reel_waits_for_you_to_share_it(capsys, logged_in, fake_graph):
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    run(capsys, "ig", "post", "create", VIDEO_URL, "--trial", "manual")

    assert creates(fake_graph)[0]["trial_params"] == {"graduation_strategy": "MANUAL"}


def test_a_carousel_tags_its_first_item_and_takes_the_rest_on_the_post(capsys, logged_in, fake_graph):
    fake_graph.pages("POST", CREATE, {"id": "C1"}, {"id": "C2"}, {"id": CONTAINER})
    for container in ("C1", "C2", CONTAINER):
        fake_graph.on("GET", f"{GRAPH}/{container}", {"status_code": "FINISHED"})
    fake_graph.on("POST", f"{CREATE}_publish", {"id": POST})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, media_type="CAROUSEL_ALBUM"))

    code, _ = run(
        capsys,
        "ig", "post", "create", PHOTO_URL, VIDEO_URL,
        "--caption", "Pick one",
        "--tag", "@rider:0.1,0.2",
        "--collaborator", "friend",
        "--location", "110843418940484",
        "--poll", "A|B",
    )  # fmt: skip

    assert code == 0
    first, second, parent = creates(fake_graph)
    assert first == {
        "is_carousel_item": "true",
        "image_url": PHOTO_URL,
        "user_tags": [{"username": "rider", "x": 0.1, "y": 0.2}],
    }
    assert "user_tags" not in second
    assert parent == {
        "media_type": "CAROUSEL",
        "children": "C1,C2",
        "caption": "Pick one",
        "collaborators": ["friend"],
        "location_id": "110843418940484",
        "poll_attachment": {"option_a": "A", "option_b": "B"},
    }


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        (("--collaborator", "a", "--collaborator", "b", "--collaborator", "c", "--collaborator", "d"), "3"),
        (("--sponsor", "a", "--sponsor", "b", "--sponsor", "c"), "2"),
        (("--audio", "587784541076604"), "reel"),
        (("--trial", "auto"), "reel"),
        (("--poll", "A|B"), "caption"),
        (("--comment-prompt",), "caption"),
        (("--caption", "Q", "--poll", "A|B", "--comment-prompt"), "not both"),
        (("--caption", "Q", "--poll", "A"), "2 to 4"),
        (("--caption", "Q", "--poll", "A|B|C|D|E"), "2 to 4"),
        (("--caption", "Q", "--poll", "A|" + "x" * 26), "25"),
        (("--caption", "Q", "--poll", "A||B"), "25"),
        (("--tag", "@rider:1.5,0.2"), "0 to 1"),
        (("--tag", "@rider:half"), "x,y"),
        (("--location", "Berlin"), "Page id"),
    ],
)
def test_extras_that_cannot_apply_are_refused_before_calling(capsys, logged_in, fake_graph, argv, says):
    code, result = run(capsys, "ig", "post", "create", PHOTO_URL, *argv)

    assert code == 2
    assert says in result["error"]["message"]
    assert not fake_graph.calls


MENTIONING = "17900000000000888"
LINK = "https://www.instagram.com/p/DfARgC_sXEI/?igsh=abc"


def author_post(media_id: str, code: str) -> dict:
    return {"id": media_id, "permalink": f"https://www.instagram.com/p/{code}/"}


def mentioned(**overrides) -> dict:
    """`mentioned_media` as Meta answers it: no permalink."""
    return {
        "id": MENTIONING,
        "caption": "Lessons with @language_ranch",
        "media_type": "IMAGE",
        "media_url": "https://scontent.example/m.jpg",
        "timestamp": "2026-12-02T10:00:00+0000",
        "username": "uncle_sams_donuts",
        "like_count": 4,
        "comments_count": 1,
        "comments": {
            "data": [
                {
                    "id": "17950000000000444",
                    "text": "@language_ranch see you there",
                    "timestamp": "2026-12-02T11:00:00+0000",
                    "username": "visitor",
                    "like_count": 0,
                }
            ]
        },
        **overrides,
    }


def ig_user_node(*discovery_pages: dict, mention: dict | None = None):
    """GET /{ig-user-id}: business discovery pages in turn, or the mentioned media."""
    queued = list(discovery_pages)

    def answer(request: httpx.Request) -> httpx.Response:
        fields = request.url.params["fields"]
        if fields.startswith("mentioned_media"):
            return httpx.Response(200, json={"mentioned_media": mention or mentioned(), "id": IG_ID})
        page = queued.pop(0) if len(queued) > 1 else queued[0]
        return httpx.Response(200, json={"business_discovery": {"media": page}, "id": IG_ID})

    return answer


def discovered(items: list[dict], after: str | None = None) -> dict:
    return {"data": items, "paging": {"cursors": {"before": "B", **({"after": after} if after else {})}}}


def test_mention_get_finds_the_post_by_its_link_among_the_authors_posts(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "GET",
        f"{GRAPH}/{IG_ID}",
        ig_user_node(
            discovered([author_post("1", "Other1")], after="A"),
            discovered([author_post(MENTIONING, "DfARgC_sXEI")]),
        ),
    )

    code, result = run(capsys, "ig", "mention", "get", LINK, "--from", "@Uncle_Sams_Donuts")

    assert code == 0
    first, second, read = (call.url.params["fields"] for call in fake_graph.calls)
    assert first.startswith("business_discovery.username(uncle_sams_donuts){media.limit(")
    assert "shortcode" not in first
    assert "media.after(A)" in second
    assert read.startswith(f"mentioned_media.media_id({MENTIONING}){{")
    assert (result["id"], result["kind"], result["username"]) == (MENTIONING, "photo", "uncle_sams_donuts")
    assert result["url"] == "https://www.instagram.com/p/DfARgC_sXEI/"
    assert [(c["id"], c["username"], c["post_id"]) for c in result["comments"]] == [
        ("17950000000000444", "visitor", MENTIONING)
    ]


def test_mention_get_for_a_link_not_among_the_authors_posts_is_not_found(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{IG_ID}", ig_user_node(discovered([author_post("1", "Other1")])))

    code, result = run(capsys, "ig", "mention", "get", LINK, "--from", "@uncle_sams_donuts")

    assert code == 3
    assert "@uncle_sams_donuts" in result["error"]["message"]


def test_mention_get_refuses_what_is_not_a_post_link_before_calling(capsys, logged_in, fake_graph):
    code, _ = run(capsys, "ig", "mention", "get", "https://example.com/p/x", "--from", "@a")

    assert code == 2
    assert not fake_graph.calls


def test_mention_reply_comments_on_the_mentioning_post(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{IG_ID}", ig_user_node(discovered([author_post(MENTIONING, "DfARgC_sXEI")])))
    fake_graph.on("POST", f"{GRAPH}/{IG_ID}/mentions", {"id": "17846319838228163"})

    code, result = run(capsys, "ig", "mention", "reply", LINK, "Thanks!", "--from", "uncle_sams_donuts")

    assert code == 0
    assert form(fake_graph.calls[-1]) == {"media_id": MENTIONING, "message": "Thanks!"}
    assert (result["id"], result["text"], result["post_id"]) == ("17846319838228163", "Thanks!", MENTIONING)
    assert result["username"] == "language_ranch"
    assert result["url"] == "https://www.instagram.com/p/DfARgC_sXEI/"
    assert result["details"]["pacing"]["writes_last_hour"] == 0


def test_mention_reply_with_a_comment_replies_under_it(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{IG_ID}", ig_user_node(discovered([author_post(MENTIONING, "DfARgC_sXEI")])))
    fake_graph.on("POST", f"{GRAPH}/{IG_ID}/mentions", {"id": "17846319838254687"})

    code, result = run(
        capsys,
        "ig",
        "mention",
        "reply",
        LINK,
        "See you",
        "--from",
        "@uncle_sams_donuts",
        "--comment",
        "17950000000000444",
    )

    assert code == 0
    assert form(fake_graph.calls[-1]) == {
        "media_id": MENTIONING,
        "comment_id": "17950000000000444",
        "message": "See you",
    }
    assert result["parent_id"] == "17950000000000444"
