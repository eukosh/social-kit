"""Instagram tier 2 reads: hashtags, business discovery, tags, collabs, audio, top comments, live broadcasts."""

import json

import pytest

from social_kit.cli import main

from .fakes import IG_ID, graph_page, ig_media, write_login

GRAPH = "graph.facebook.com/v26.0"
HASHTAG_ID = "17843853986012965"


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err)


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_hashtag_search_returns_the_hashtag_id_for_the_tag(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/ig_hashtag_search", {"data": [{"id": HASHTAG_ID}]})

    code, result = run(capsys, "ig", "hashtag", "search", "#Ranch")

    assert code == 0
    assert result == {
        "id": HASHTAG_ID,
        "name": "ranch",
        "url": "https://www.instagram.com/explore/tags/ranch/",
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }
    assert (fake_graph.params["user_id"], fake_graph.params["q"]) == (IG_ID, "ranch")


def test_hashtag_search_refuses_a_tag_with_spaces_or_emoji_before_calling(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "hashtag", "search", "ranch life")

    assert code == 2
    assert result["error"]["type"] == "invalid_request"
    assert fake_graph.calls == []


def test_hashtag_search_that_finds_nothing_is_not_found(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/ig_hashtag_search", {"data": []})

    code, _ = run(capsys, "ig", "hashtag", "search", "nosuchtag")

    assert code == 3


def hashtag_media(media_id: str, **overrides) -> dict:
    """A post as hashtag search returns it: no shortcode, username or product type."""
    item = ig_media(media_id, f"code{media_id}", **overrides)
    for key in ("shortcode", "media_product_type", "is_comment_enabled"):
        item.pop(key, None)
    return item


@pytest.fixture
def ranch_tag(fake_graph):
    fake_graph.on("GET", f"{GRAPH}/ig_hashtag_search", {"data": [{"id": HASHTAG_ID}]})


def test_hashtag_posts_reads_the_top_posts_by_default(capsys, logged_in, fake_graph, ranch_tag):
    edge = f"{HASHTAG_ID}/top_media"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([hashtag_media("1"), hashtag_media("2")], "A", edge=edge))

    code, result = run(capsys, "ig", "hashtag", "posts", "ranch", "--limit", "2")

    assert code == 0
    assert [(post["id"], post["kind"], post["url"]) for post in result["items"]] == [
        ("1", "photo", "https://www.instagram.com/p/code1/"),
        ("2", "photo", "https://www.instagram.com/p/code2/"),
    ]
    assert result["next_cursor"]
    assert (fake_graph.params["user_id"], fake_graph.params["limit"]) == (IG_ID, "2")
    assert "username" not in fake_graph.params["fields"]


def test_hashtag_posts_recent_reads_the_last_day_and_pages_on(capsys, logged_in, fake_graph, ranch_tag):
    edge = f"{HASHTAG_ID}/recent_media"
    fake_graph.pages(
        "GET",
        f"{GRAPH}/{edge}",
        graph_page([hashtag_media("1", media_type="VIDEO")], "A", edge=edge),
        graph_page([hashtag_media("2")], edge=edge),
    )

    code, first = run(capsys, "ig", "hashtag", "posts", "#ranch", "--recent", "--limit", "1")
    code, second = run(capsys, "ig", "hashtag", "posts", "#ranch", "--recent", "--cursor", first["next_cursor"])

    assert code == 0
    assert first["items"][0]["kind"] == "reel"
    assert [post["id"] for post in second["items"]] == ["2"]
    assert fake_graph.params["after"] == "A"


def test_hashtag_posts_cursor_belongs_to_its_tag_and_order(capsys, logged_in, fake_graph, ranch_tag):
    edge = f"{HASHTAG_ID}/top_media"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([hashtag_media("1")], "A", edge=edge))
    _, first = run(capsys, "ig", "hashtag", "posts", "ranch", "--limit", "1")

    code, result = run(capsys, "ig", "hashtag", "posts", "ranch", "--recent", "--cursor", first["next_cursor"])

    assert code == 2
    assert result["error"]["details"]["reason"] == "invalid_cursor"


def test_hashtag_posts_takes_top_or_recent_not_both(capsys, logged_in, fake_graph):
    code, _ = run(capsys, "ig", "hashtag", "posts", "ranch", "--top", "--recent")

    assert code == 2
    assert fake_graph.calls == []


def test_hashtag_searched_lists_the_hashtags_taking_a_slot_this_week(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{GRAPH}/{IG_ID}/recently_searched_hashtags",
        {"data": [{"id": HASHTAG_ID, "name": "ranch"}, {"id": "17843000000000002"}]},
    )

    code, result = run(capsys, "ig", "hashtag", "searched")

    assert code == 0
    assert result["items"][0]["url"] == "https://www.instagram.com/explore/tags/ranch/"
    assert result["items"][1] == {"id": "17843000000000002", "asset": {"id": IG_ID, "username": "language_ranch"}}
    assert fake_graph.params["limit"] == "30"


OTHER = {
    "id": "17841400000000099",
    "username": "bluebottle",
    "name": "Blue Bottle",
    "biography": "Coffee.",
    "followers_count": 300000,
    "follows_count": 10,
    "media_count": 900,
}


def discovery(**fields) -> dict:
    return {"business_discovery": {**OTHER, **fields}, "id": IG_ID}


def test_profile_get_user_reads_another_professional_account(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}", discovery())

    code, result = run(capsys, "ig", "profile", "get", "https://instagram.com/BlueBottle/")

    assert code == 0
    assert result == {
        **OTHER,
        "url": "https://www.instagram.com/bluebottle/",
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }
    assert fake_graph.params["fields"].startswith("business_discovery.username(bluebottle){id,username,")


def test_profile_get_user_that_discovery_cannot_find_is_not_found(capsys, logged_in, fake_graph):
    fake_graph.error("GET", f"{GRAPH}/{IG_ID}", code=110, subcode=2207013, message="The user cannot be found.")

    code, result = run(capsys, "ig", "profile", "get", "@someone")

    assert code == 3
    assert "Business or Creator" in result["error"]["message"]


def discovered_media(media_id: str, **overrides) -> dict:
    item = ig_media(media_id, f"code{media_id}", **{"username": "bluebottle", **overrides})
    for key in ("shortcode", "is_comment_enabled"):
        item.pop(key)
    return item


def media_block(items: list[dict], after: str | None = None) -> dict:
    """Discovered media: Meta gives cursors only, never a `next` link."""
    return {"data": items, "paging": {"cursors": {"before": "B", **({"after": after} if after else {})}}}


def test_post_list_user_reads_another_accounts_posts_by_cursor(capsys, logged_in, fake_graph):
    fake_graph.pages(
        "GET",
        f"{GRAPH}/{IG_ID}",
        discovery(media=media_block([discovered_media("1"), discovered_media("2")], after="A")),
        discovery(media=media_block([discovered_media("3")])),
    )

    code, first = run(capsys, "ig", "post", "list", "@bluebottle", "--limit", "2")
    assert "{media.limit(2){" in fake_graph.params["fields"]
    code, second = run(capsys, "ig", "post", "list", "@bluebottle", "--cursor", first["next_cursor"])

    assert code == 0
    assert [(post["id"], post["username"], post["url"]) for post in first["items"]] == [
        ("1", "bluebottle", "https://www.instagram.com/p/code1/"),
        ("2", "bluebottle", "https://www.instagram.com/p/code2/"),
    ]
    assert first["items"][0]["asset"] == {"id": IG_ID, "username": "language_ranch"}
    assert [post["id"] for post in second["items"]] == ["3"]
    assert "media.after(A).limit(25){" in fake_graph.params["fields"]
    assert "shortcode" not in fake_graph.params["fields"]


def test_post_list_user_ends_when_discovery_gives_no_after_cursor(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}", discovery(media=media_block([discovered_media("1")])))

    code, result = run(capsys, "ig", "post", "list", "bluebottle", "--limit", "5")

    assert code == 0
    assert "next_cursor" not in result
    assert len(fake_graph.calls) == 1


def test_post_list_user_cursor_does_not_carry_over_to_another_user(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}", discovery(media=media_block([discovered_media("1")], after="A")))
    _, first = run(capsys, "ig", "post", "list", "@bluebottle", "--limit", "1")

    code, result = run(capsys, "ig", "post", "list", "@other", "--cursor", first["next_cursor"])

    assert code == 2
    assert result["error"]["details"]["reason"] == "invalid_cursor"


def test_post_list_collab_reads_posts_you_collaborate_on(capsys, logged_in, fake_graph):
    edge = f"{IG_ID}/collaborative_media"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([discovered_media("1", username="friend")], edge=edge))

    code, result = run(capsys, "ig", "post", "list", "--collab")

    assert code == 0
    assert [(post["id"], post["username"]) for post in result["items"]] == [("1", "friend")]


@pytest.mark.parametrize(
    "argv",
    [
        ("@bluebottle", "--collab"),
        ("@bluebottle", "--since", "3d"),
        ("--collab", "--until", "2026-11-01"),
    ],
)
def test_post_list_time_bounds_and_collab_apply_to_your_own_posts_only(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, "ig", "post", "list", *argv)

    assert code == 2
    assert result["error"]["type"] == "invalid_request"
    assert fake_graph.calls == []


def test_post_tagged_pages_by_after_cursor_when_meta_gives_no_next_link(capsys, logged_in, fake_graph):
    fake_graph.pages(
        "GET",
        f"{GRAPH}/{IG_ID}/tags",
        media_block([discovered_media("1", username="fan")], after="A"),
        media_block([discovered_media("2", username="fan2")], after="B"),
        media_block([]),
    )

    code, result = run(capsys, "ig", "post", "tagged")

    assert code == 0
    assert [(post["id"], post["username"]) for post in result["items"]] == [("1", "fan"), ("2", "fan2")]
    assert [call.url.params.get("after") for call in fake_graph.calls] == [None, "A", "B"]
    assert "next_cursor" not in result


def test_collab_list_lists_the_invites_waiting_for_you(capsys, logged_in, fake_graph):
    invite = {
        "media_id": "18000000000000001",
        "media_owner_username": "friend",
        "caption": "Together",
        "media_url": "https://scontent.example/c.jpg",
    }
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/collaboration_invites", media_block([invite], after="A"))

    code, result = run(capsys, "ig", "collab", "list", "--limit", "1")

    assert code == 0
    assert result["items"] == [{**invite, "asset": {"id": IG_ID, "username": "language_ranch"}}]
    assert result["next_cursor"]
    assert fake_graph.params["limit"] == "1"


MUSIC = {
    "audio_id": "587784541076604",
    "cover_artwork_thumbnail_uri": "https://scontent.example/cover.jpg",
    "display_artist": "Shuba",
    "duration_in_ms": 153760,
    "audio_type": "music",
    "title": "Birthday Wish",
    "download_url": None,
}


def test_audio_search_finds_music_by_default(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/ig_audio", {"audio": [MUSIC]})

    code, result = run(capsys, "ig", "audio", "search", "birthday")

    assert code == 0
    assert result["items"] == [
        {
            "audio_id": "587784541076604",
            "kind": "music",
            "title": "Birthday Wish",
            "display_artist": "Shuba",
            "duration_in_ms": 153760,
            "cover_artwork_thumbnail_uri": "https://scontent.example/cover.jpg",
            "asset": {"id": IG_ID, "username": "language_ranch"},
        }
    ]
    assert (fake_graph.params["audio_type"], fake_graph.params["search_query"], fake_graph.params["user_id"]) == (
        "music",
        "birthday",
        IG_ID,
    )


def test_audio_search_original_finds_original_sounds(capsys, logged_in, fake_graph):
    sound = {"audio_id": "1", "audio_type": "original_sound", "title": "Original audio", "ig_username": "fan"}
    fake_graph.on("GET", f"{GRAPH}/ig_audio", {"audio": [sound]})

    code, result = run(capsys, "ig", "audio", "search", "ranch", "--original")

    assert code == 0
    assert (result["items"][0]["kind"], result["items"][0]["ig_username"]) == ("original", "fan")
    assert fake_graph.params["audio_type"] == "original_sound"


def test_audio_search_takes_music_or_original_not_both(capsys, logged_in, fake_graph):
    code, _ = run(capsys, "ig", "audio", "search", "ranch", "--music", "--original")

    assert code == 2
    assert fake_graph.calls == []


POST_ID = "17900000000000001"


def ig_comment(comment_id: str, **overrides) -> dict:
    return {
        "id": comment_id,
        "text": "Nice",
        "timestamp": "2026-11-30T11:00:00+0000",
        "username": "fan",
        "like_count": 3,
        "hidden": False,
        **overrides,
    }


def test_comment_list_order_top_reads_comments_as_instagram_shows_them(capsys, logged_in, fake_graph):
    edge = f"{POST_ID}/ordered_comments"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([ig_comment("1"), ig_comment("2")], "A", edge=edge))

    code, result = run(capsys, "ig", "comment", "list", POST_ID, "--order", "top", "--limit", "2")

    assert code == 0
    assert result["items"][0] == {
        "id": "1",
        "text": "Nice",
        "username": "fan",
        "timestamp": "2026-11-30T11:00:00Z",
        "like_count": 3,
        "hidden": False,
        "post_id": POST_ID,
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }
    assert result["next_cursor"]


def test_comment_list_defaults_to_newest_first(capsys, logged_in, fake_graph):
    edge = f"{POST_ID}/comments"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([ig_comment("1")], edge=edge))

    code, result = run(capsys, "ig", "comment", "list", POST_ID)

    assert code == 0
    assert [comment["id"] for comment in result["items"]] == ["1"]


def test_comment_list_finds_your_post_by_link(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/media", graph_page([ig_media(POST_ID, "DA1bC2dE3fG")]))
    edge = f"{POST_ID}/ordered_comments"
    fake_graph.on("GET", f"{GRAPH}/{edge}", graph_page([ig_comment("1")], edge=edge))

    code, result = run(capsys, "ig", "comment", "list", "https://www.instagram.com/p/DA1bC2dE3fG/", "--order", "top")

    assert code == 0
    assert result["items"][0]["post_id"] == POST_ID


BROADCAST = {
    "id": "90010498116233",
    "media_type": "BROADCAST",
    "media_product_type": "LIVE",
    "username": "language_ranch",
}


@pytest.mark.parametrize("body", [{"data": [BROADCAST]}, BROADCAST], ids=["listed", "single object"])
def test_post_live_lists_the_broadcast_in_progress(capsys, logged_in, fake_graph, body):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/live_media", body)

    code, result = run(capsys, "ig", "post", "live")

    assert code == 0
    assert result["items"] == [
        {
            "id": "90010498116233",
            "username": "language_ranch",
            "url": "https://www.instagram.com/language_ranch/live/",
            "asset": {"id": IG_ID, "username": "language_ranch"},
        }
    ]


def test_post_live_with_nothing_on_air_is_an_empty_list(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/live_media", {"data": []})

    code, result = run(capsys, "ig", "post", "live")

    assert (code, result) == (0, {"items": []})


def test_hashtag_help_states_the_weekly_limit(capsys):
    for verb in ("search", "posts"):
        assert main(["ig", "hashtag", verb, "--help"]) == 0
        assert "30 unique hashtags" in " ".join(capsys.readouterr().out.replace("│", " ").split())
