"""`skit fb page|post|comment ...`: the Page, its posts and reels, and comments on them."""

import json

import pytest

from social_kit.cli import main

from .fakes import FB_POST, PAGE_ID, PAGE_TOKEN, fb_post, fb_reel, graph_page, write_login

GRAPH = "graph.facebook.com/v26.0"
PAGE = {"id": PAGE_ID, "username": "languageranch"}


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_page_get_prints_the_page_on_its_own_token(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{GRAPH}/{PAGE_ID}",
        {
            "id": PAGE_ID,
            "name": "Language Ranch",
            "username": "languageranch",
            "about": "Learn languages on the ranch.",
            "category": "Education",
            "followers_count": 321,
            "link": "https://www.facebook.com/languageranch",
        },
    )

    code, result = run(capsys, "fb", "page", "get")

    assert code == 0
    assert result == {
        "id": PAGE_ID,
        "name": "Language Ranch",
        "username": "languageranch",
        "about": "Learn languages on the ranch.",
        "category": "Education",
        "followers_count": 321,
        "link": "https://www.facebook.com/languageranch",
        "url": "https://www.facebook.com/languageranch",
        "asset": PAGE,
    }
    assert fake_graph.params["access_token"] == PAGE_TOKEN


POSTS = f"{GRAPH}/{PAGE_ID}/published_posts"
REELS = f"{GRAPH}/{PAGE_ID}/video_reels"


def test_post_list_merges_posts_and_reels_newest_first(capsys, logged_in, fake_graph):
    photo = fb_post(
        f"{PAGE_ID}_2", "2026-11-28T10:00:00+0000", status_type="added_photos", full_picture="https://x/p.jpg"
    )
    fake_graph.on("GET", POSTS, graph_page([fb_post(), photo]))
    fake_graph.on("GET", REELS, graph_page([fb_reel()]))

    code, result = run(capsys, "fb", "post", "list")

    assert code == 0
    assert [(item["id"], item["kind"]) for item in result["items"]] == [
        (FB_POST, "text"),
        ("300000000000001", "reel"),
        (f"{PAGE_ID}_2", "photo"),
    ]
    assert result["items"][0] == {
        "id": FB_POST,
        "kind": "text",
        "message": "Ranch day",
        "created_time": "2026-11-30T10:00:00Z",
        "permalink_url": f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001",
        "is_published": True,
        "url": f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001",
        "asset": PAGE,
    }
    assert result["items"][1]["message"] == "Reel day"
    assert result["items"][1]["url"] == "https://www.facebook.com/reel/300000000000001/"
    assert result["items"][2]["picture"] == "https://x/p.jpg"
    assert "next_cursor" not in result


def test_post_list_pages_on_from_the_oldest_item_returned(capsys, logged_in, fake_graph):
    newest, middle = (
        fb_post(f"{PAGE_ID}_3", "2026-11-30T10:00:00+0000"),
        fb_post(f"{PAGE_ID}_2", "2026-11-28T10:00:00+0000"),
    )
    reel = fb_reel(created="2026-11-29T10:00:00+0000")
    fake_graph.pages("GET", POSTS, graph_page([newest, middle], after="A"), graph_page([middle]))
    fake_graph.pages("GET", REELS, graph_page([reel]), graph_page([]))

    code, first = run(capsys, "fb", "post", "list", "--limit", "2")
    assert code == 0
    assert [item["id"] for item in first["items"]] == [f"{PAGE_ID}_3", "300000000000001"]

    code, second = run(capsys, "fb", "post", "list", "--limit", "2", "--cursor", first["next_cursor"])

    assert code == 0
    assert [item["id"] for item in second["items"]] == [f"{PAGE_ID}_2"]
    assert "next_cursor" not in second
    # The reel was the oldest returned: the next page reads up to its time, and the reels edge is done.
    assert fake_graph.params["until"] == "1795946400"
    assert [call.url.path for call in fake_graph.calls[2:]] == [f"/v26.0/{PAGE_ID}/published_posts"]


def test_post_list_scheduled_reads_scheduled_posts(capsys, logged_in, fake_graph):
    scheduled = fb_post(is_published=False, scheduled_publish_time=1796000000)
    fake_graph.on("GET", f"{GRAPH}/{PAGE_ID}/scheduled_posts", graph_page([scheduled]))

    code, result = run(capsys, "fb", "post", "list", "--scheduled")

    assert code == 0
    [item] = result["items"]
    assert item["scheduled_publish_time"] == "2026-11-30T00:53:20Z"
    assert item["is_published"] is False


def reactions(**counts: int) -> dict:
    """The aliased reaction summaries `post get` asks for."""
    return {f"reactions_{name}": {"data": [], "summary": {"total_count": n}} for name, n in counts.items()}


def test_post_get_by_post_id_carries_reaction_counts_by_type(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", {**fb_post(), **reactions(like=4, love=2, sad=0)})

    code, result = run(capsys, "fb", "post", "get", FB_POST)

    assert code == 0
    assert result["kind"] == "text"
    assert result["reactions"] == {"like": 4, "love": 2, "sad": 0}
    assert "reactions.type(SORRY).limit(0).summary(total_count).as(reactions_sad)" in fake_graph.params["fields"]
    assert len(fake_graph.calls) == 1


def test_post_get_routes_a_reels_video_id_to_the_video(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/300000000000001", fb_reel(metadata={"type": "video"}))

    code, result = run(capsys, "fb", "post", "get", "300000000000001")

    assert code == 0
    assert (result["kind"], result["message"]) == ("reel", "Reel day")
    metadata, read = fake_graph.calls
    assert metadata.url.params["metadata"] == "1"
    assert "description" in read.url.params["fields"]


def test_post_get_routes_a_bare_post_id_to_the_pages_post(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/200000000000001", {"id": "200000000000001", "metadata": {"type": "post"}})
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post())

    code, result = run(capsys, "fb", "post", "get", "200000000000001")

    assert (code, result["id"]) == (0, FB_POST)


@pytest.mark.parametrize("photo", ["500000000000001", "facebook.com/photo/?fbid=500000000000001&set=a.1"])
def test_post_get_finds_a_photos_post(capsys, logged_in, fake_graph, photo):
    node = {"id": "500000000000001", "metadata": {"type": "photo"}, "page_story_id": FB_POST}
    fake_graph.on("GET", f"{GRAPH}/500000000000001", node)
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(status_type="added_photos"))

    code, result = run(capsys, "fb", "post", "get", photo)

    assert (code, result["id"], result["kind"]) == (0, FB_POST, "photo")
    assert fake_graph.calls[-2].url.params["fields"] == "page_story_id"


@pytest.mark.parametrize(
    ("link", "node"),
    [
        (f"https://www.facebook.com/permalink.php?story_fbid=200000000000001&id={PAGE_ID}", FB_POST),
        (f"facebook.com/story.php?story_fbid=200000000000001&id={PAGE_ID}&rdid=x", FB_POST),
        ("m.facebook.com/reel/300000000000001?s=share", "300000000000001"),
        ("https://web.facebook.com/languageranch/videos/300000000000001/", "300000000000001"),
        ("facebook.com/watch/videos/300000000000001", "300000000000001"),
    ],
    ids=["permalink", "story", "reel", "videos", "watch-videos"],
)
def test_post_get_takes_links_that_carry_the_id(capsys, logged_in, fake_graph, link, node):
    fake_graph.on("GET", f"{GRAPH}/{node}", fb_post(node) if "_" in node else fb_reel(node))

    code, result = run(capsys, "fb", "post", "get", link)

    assert (code, result["id"]) == (0, node)
    assert [call.url.path for call in fake_graph.calls] == [f"/v26.0/{node}"]


def test_post_get_takes_a_posts_link_through_its_bare_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/200000000000001", {"id": "200000000000001", "metadata": {"type": "post"}})
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post())

    code, result = run(capsys, "fb", "post", "get", "https://www.facebook.com/languageranch/posts/200000000000001/")

    assert (code, result["id"]) == (0, FB_POST)


@pytest.mark.parametrize(
    "link",
    [
        "https://www.facebook.com/share/p/1AbCdEfGh/",
        "facebook.com/share/r/1AbCdEfGh",
        "https://www.facebook.com/languageranch/posts/pfbid02abcDEF",
        "pfbid02abcDEF",
        "https://www.facebook.com/permalink.php?story_fbid=pfbid02abc&id=1",
    ],
    ids=["share-post", "share-reel", "pfbid-link", "pfbid", "pfbid-permalink"],
)
def test_post_get_refuses_links_without_an_id_and_points_at_post_list(capsys, logged_in, fake_graph, link):
    code, result = run(capsys, "fb", "post", "get", link)

    assert code == 2
    assert "skit fb post list" in result["error"]["message"]
    assert not fake_graph.calls


@pytest.mark.parametrize(
    "given", ["https://www.instagram.com/p/DA1bC2dE3fG/", "hello", "facebook.com/languageranch"], ids=str
)
def test_post_get_refuses_what_is_not_a_post(capsys, logged_in, fake_graph, given):
    code, result = run(capsys, "fb", "post", "get", given)

    assert code == 2
    assert result["error"]["type"] == "invalid_request"
    assert not fake_graph.calls
