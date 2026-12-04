"""`skit th profile get` and `th post list|get|create|delete|quota` on graph.threads.net."""

import json
import sys

import httpx
import pytest

from social_kit.cli import main

from . import test_ig_publish as ig
from .fakes import TH_ID, TH_TOKEN, graph_page, meta_error, th_post, write_threads_login

TH = "graph.threads.net/v1.0"
ASSET = {"id": TH_ID, "username": "language_ranch"}
LIST = f"{TH}/{TH_ID}/threads"
CREATE = LIST
PUBLISH = f"{TH}/{TH_ID}/threads_publish"
POST = "18000000000000009"
CONTAINER = "18100000000000001"
IMAGE_URL = "https://cdn.example/photo.jpg"
VIDEO_URL = "https://cdn.example/clip.mp4"

# The fake cloudflared and DNS over HTTPS of the Instagram publishing tests.
cloudflared, photo = ig.cloudflared, ig.photo


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_threads_login(config_dir)
    return config_dir


def test_profile_get_reads_your_threads_profile_on_its_own_host_and_token(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{TH}/{TH_ID}",
        {
            "id": TH_ID,
            "username": "language_ranch",
            "name": "Language Ranch",
            "threads_profile_picture_url": "https://scontent.example/th.jpg",
            "threads_biography": "Learn languages on the ranch.",
            "is_verified": False,
        },
    )

    code, result = run(capsys, "th", "profile", "get")

    assert code == 0
    assert result == {
        "id": TH_ID,
        "username": "language_ranch",
        "name": "Language Ranch",
        "threads_profile_picture_url": "https://scontent.example/th.jpg",
        "threads_biography": "Learn languages on the ranch.",
        "is_verified": False,
        "url": "https://www.threads.com/@language_ranch",
        "asset": ASSET,
    }
    call = fake_graph.calls[-1]
    assert call.url.params["access_token"] == TH_TOKEN
    assert "threads_biography" in call.url.params["fields"].split(",")


def test_post_list_prints_your_posts_newest_first_with_kind_and_url(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        LIST,
        graph_page(
            [
                th_post("1", "AAA"),
                th_post("2", "BBB", media_type="IMAGE", media_url="https://scontent.example/2.jpg"),
                th_post("3", "CCC", media_type="VIDEO", thumbnail_url="https://scontent.example/3.jpg"),
                th_post("4", "DDD", media_type="CAROUSEL_ALBUM"),
                th_post("5", "EEE", media_type="REPOST_FACADE", permalink=None, text=None),
            ],
            after="A",
            edge=f"{TH_ID}/threads",
        ),
    )

    code, result = run(capsys, "th", "post", "list", "--limit", "5", "--since", "2026-11-01")

    assert code == 0
    assert [(post["id"], post["kind"], post["url"]) for post in result["items"]] == [
        ("1", "text", "https://www.threads.com/@language_ranch/post/AAA"),
        ("2", "image", "https://www.threads.com/@language_ranch/post/BBB"),
        ("3", "video", "https://www.threads.com/@language_ranch/post/CCC"),
        ("4", "carousel", "https://www.threads.com/@language_ranch/post/DDD"),
        ("5", "repost", "https://www.threads.com/@language_ranch/post/EEE"),
    ]
    assert result["items"][0] == {
        "id": "1",
        "kind": "text",
        "text": "Ranch day",
        "username": "language_ranch",
        "permalink": "https://www.threads.com/@language_ranch/post/AAA",
        "shortcode": "AAA",
        "timestamp": "2026-11-30T10:00:00Z",
        "is_quote_post": False,
        "url": "https://www.threads.com/@language_ranch/post/AAA",
        "asset": ASSET,
    }
    assert result["next_cursor"]
    params = fake_graph.params
    assert (params["limit"], "since" in params, "text" in params["fields"].split(",")) == ("5", True, True)


def test_post_get_by_id_reads_that_post(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}", th_post(POST, media_type="IMAGE", alt_text="A horse"))

    code, result = run(capsys, "th", "post", "get", POST)

    assert code == 0
    assert (result["id"], result["kind"], result["alt_text"]) == (POST, "image", "A horse")


@pytest.mark.parametrize(
    "given",
    [
        "https://www.threads.com/@language_ranch/post/BBB",
        "threads.net/@language_ranch/post/BBB?xmt=AQF",
        "BBB",
    ],
)
def test_post_get_finds_your_post_by_link_or_shortcode_scanning_your_posts(capsys, logged_in, fake_graph, given):
    fake_graph.pages(
        "GET",
        LIST,
        graph_page([th_post("1", "AAA")], after="A", edge=f"{TH_ID}/threads"),
        graph_page([th_post("2", "BBB")], edge=f"{TH_ID}/threads"),
    )

    code, result = run(capsys, "th", "post", "get", given)

    assert code == 0
    assert result["id"] == "2"


def test_post_get_by_a_shortcode_none_of_your_posts_has_is_not_found(capsys, logged_in, fake_graph):
    fake_graph.on("GET", LIST, graph_page([th_post("1", "AAA")], edge=f"{TH_ID}/threads"))

    code, envelope = run(capsys, "th", "post", "get", "ZZZ")

    assert code == 3
    assert "by id" in envelope["error"]["message"]


def test_a_link_to_someone_elses_post_or_reply_is_refused_with_where_to_find_its_id(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "th", "post", "get", "https://www.threads.com/@justadev.show/post/CCC")

    assert code == 2
    assert "skit th reply list" in envelope["error"]["message"]
    assert not fake_graph.calls


def test_another_accounts_root_post_refused_in_development_mode_says_so(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "GET",
        f"{TH}/{POST}",
        meta_error(100, "Object with ID does not exist, cannot be loaded due to missing permissions.", subcode=33),
    )

    code, envelope = run(capsys, "th", "post", "get", POST)

    assert code == 3
    assert "development mode" in envelope["error"]["message"]
    assert envelope["error"]["details"]["meta"]["error_subcode"] == 33


def published(fake_graph, post: dict | None = None) -> None:
    """Every container FINISHED, the publish call answers POST, and reading it back gives `post`."""
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED", "id": CONTAINER})
    fake_graph.on("POST", PUBLISH, {"id": POST})
    fake_graph.on("GET", f"{TH}/{POST}", post or th_post(POST))


def creates(fake_graph) -> list[dict[str, str]]:
    return [form(call) for call in fake_graph.calls if call.method == "POST" and call.url.path.endswith("/threads")]


def test_text_meta_refuses_as_too_long_gets_the_byte_count_hint(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", CREATE, meta_error(100, "The text is too long."))

    code, result = run(capsys, "th", "post", "create", "--text", "🐴" * 130)

    assert code == 2
    assert "The text is too long." in result["error"]["message"]
    assert "520 bytes" in result["error"]["message"]
    assert result["error"]["details"]["meta"]["code"] == 100


def test_a_text_post_is_created_waited_on_published_and_read_back(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, th_post(POST, topic_tag="Ranch life", link_attachment_url="https://ranch.example/"))

    code, result = run(
        capsys,
        "th",
        "post",
        "create",
        "--text",
        "Ranch day",
        "--topic",
        "Ranch life",
        "--link",
        "https://ranch.example/",
        "--who-can-reply",
        "following",
    )

    assert code == 0
    assert creates(fake_graph) == [
        {
            "media_type": "TEXT",
            "text": "Ranch day",
            "topic_tag": "Ranch life",
            "link_attachment": "https://ranch.example/",
            "reply_control": "accounts_you_follow",
        }
    ]
    status = next(call for call in fake_graph.calls if call.url.path.endswith(CONTAINER))
    assert status.url.params["fields"] == "status,error_message"
    assert form(next(call for call in fake_graph.calls if call.url.path.endswith("/threads_publish"))) == {
        "creation_id": CONTAINER
    }
    assert (result["id"], result["kind"], result["topic_tag"]) == (POST, "text", "Ranch life")
    assert result["details"]["pacing"]["writes_last_hour"] == 0


@pytest.mark.parametrize(
    ("choice", "sent"),
    [
        ("everyone", "everyone"),
        ("followers", "followers_only"),
        ("mentioned", "mentioned_only"),
        ("author", "parent_post_author_only"),
    ],
)
def test_who_can_reply_maps_to_metas_reply_control(capsys, logged_in, fake_graph, choice, sent):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)

    code, _ = run(capsys, "th", "post", "create", "--text", "Hi", "--who-can-reply", choice)

    assert code == 0
    assert creates(fake_graph)[0]["reply_control"] == sent


def test_the_text_length_is_left_to_meta(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)

    code, _ = run(capsys, "th", "post", "create", "--text", "🐎" * 400)

    assert code == 0
    assert creates(fake_graph)[0]["text"] == "🐎" * 400


def test_an_image_url_is_an_image_post_with_its_alt_text(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, th_post(POST, media_type="IMAGE"))

    code, result = run(capsys, "th", "post", "create", IMAGE_URL, "--text", "Ranch day", "--alt-text", "A horse")

    assert code == 0
    assert creates(fake_graph) == [
        {"media_type": "IMAGE", "image_url": IMAGE_URL, "text": "Ranch day", "alt_text": "A horse"}
    ]
    assert result["kind"] == "image"


def test_a_video_url_is_a_video_post_waited_on_while_meta_processes_it(capsys, logged_in, fake_graph, clock):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, th_post(POST, media_type="VIDEO"))
    fake_graph.pages("GET", f"{TH}/{CONTAINER}", {"status": "IN_PROGRESS"}, {"status": "FINISHED"})

    code, result = run(capsys, "th", "post", "create", VIDEO_URL)

    assert code == 0
    assert creates(fake_graph) == [{"media_type": "VIDEO", "video_url": VIDEO_URL}]
    assert clock == [2.0]
    assert result["kind"] == "video"


def test_two_to_twenty_items_are_a_carousel_with_alt_text_per_child(capsys, logged_in, fake_graph):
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

    code, result = run(
        capsys,
        "th",
        "post",
        "create",
        IMAGE_URL,
        VIDEO_URL,
        "--text",
        "Ranch week",
        "--alt-text",
        "A horse",
        "--alt-text",
        "A gallop",
        "--topic",
        "Ranch",
    )

    assert code == 0, result
    assert creates(fake_graph) == [
        {"media_type": "IMAGE", "image_url": IMAGE_URL, "is_carousel_item": "true", "alt_text": "A horse"},
        {"media_type": "VIDEO", "video_url": VIDEO_URL, "is_carousel_item": "true", "alt_text": "A gallop"},
        {"media_type": "CAROUSEL", "children": "C1,C2", "text": "Ranch week", "topic_tag": "Ranch"},
    ]
    waited = [call.url.path.rpartition("/")[2] for call in fake_graph.calls if call.method == "GET"]
    assert waited[:3] == ["C1", "C2", CONTAINER]
    assert result["kind"] == "carousel"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ((), "Give the text"),
        (tuple([IMAGE_URL] * 21), "20"),
        (("--text", "Hi", "--topic", "a.b"), "topic"),
        (("--text", "Hi", "--topic", "Q&A"), "topic"),
        (("--text", "Hi", "--topic", "x" * 51), "topic"),
        (("--text", "Hi", "--topic", ""), "topic"),
        ((IMAGE_URL, "--alt-text", "A", "--alt-text", "B"), "alt text"),
        (("--text", "Hi", "--alt-text", "A"), "alt text"),
        ((IMAGE_URL, "--link", "https://ranch.example/"), "link"),
    ],
)
def test_options_meta_would_refuse_are_refused_before_any_call(capsys, logged_in, fake_graph, args, says):
    code, envelope = run(capsys, "th", "post", "create", *args)

    assert code == 2
    assert says in envelope["error"]["message"]
    assert not fake_graph.calls


@pytest.mark.skipif(sys.platform == "win32", reason="the fake cloudflared is a POSIX script")
def test_a_local_image_reaches_meta_through_the_tunnel(capsys, logged_in, fake_graph, cloudflared, photo):
    def create(request: httpx.Request) -> httpx.Response:
        served = cloudflared.fetch(form(request)["image_url"])
        assert (served.status_code, served.content) == (200, photo.read_bytes())
        return httpx.Response(200, json={"id": CONTAINER})

    fake_graph.respond("POST", CREATE, create)
    published(fake_graph, th_post(POST, media_type="IMAGE"))

    code, result = run(capsys, "th", "post", "create", str(photo))

    assert code == 0, result
    assert creates(fake_graph)[0]["image_url"].startswith("https://fake-words.trycloudflare.com/")


def test_the_threads_quota_refusal_is_publish_limit(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED"})
    fake_graph.respond("POST", PUBLISH, meta_error(9, "You have reached your posting limit for today."))

    code, envelope = run(capsys, "th", "post", "create", "--text", "Hi")

    assert code == 5
    assert envelope["error"]["details"]["reason"] == "publish_limit"
    assert "skit th post quota" in envelope["error"]["message"]


def test_a_container_meta_could_not_process_is_media_rejected_with_its_error(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "ERROR", "error_message": "FAILED_DOWNLOADING_VIDEO"})

    code, envelope = run(capsys, "th", "post", "create", VIDEO_URL)

    assert code == 2
    assert envelope["error"]["details"]["reason"] == "media_rejected"
    assert envelope["error"]["details"]["status"] == "FAILED_DOWNLOADING_VIDEO"
    assert not [call for call in fake_graph.calls if call.url.path.endswith("/threads_publish")]


def test_a_publish_that_fails_unclearly_says_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED"})
    fake_graph.respond("POST", PUBLISH, httpx.ConnectError("reset"))

    code, envelope = run(capsys, "th", "post", "create", "--text", "Hi")

    assert code == 7
    assert envelope["error"]["details"]["check"] == "skit th post list --limit 3"
    assert len([call for call in fake_graph.calls if call.url.path.endswith("/threads_publish")]) == 1


def test_a_post_published_but_not_read_back_says_so(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED"})
    fake_graph.on("POST", PUBLISH, {"id": POST})
    fake_graph.on("GET", f"{TH}/{POST}", {}, status=500)

    code, result = run(capsys, "th", "post", "create", "--text", "Hi")

    assert code == 0
    assert (result["id"], result["kind"], result["url"]) == (POST, "text", "https://www.threads.com/@language_ranch")
    assert "post list" in result["note"]


def deletes(fake_graph) -> list[str]:
    return [call.url.path for call in fake_graph.calls if call.method == "DELETE"]


def test_post_delete_without_confirm_is_exit_8_with_the_plan_and_the_rerun(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}", th_post(POST, "AAA"))

    code, envelope = run(capsys, "th", "post", "delete", POST)

    assert code == 8
    assert envelope["error"]["details"] == {
        "id": POST,
        "kind": "text",
        "text": "Ranch day",
        "url": "https://www.threads.com/@language_ranch/post/AAA",
        "timestamp": "2026-11-30T10:00:00Z",
        "asset": ASSET,
        "confirm": POST,
        "rerun": f"skit th post delete {POST} --confirm {POST} --as {TH_ID}",
    }
    assert not deletes(fake_graph)


def test_post_delete_with_confirm_deletes_and_returns_what_it_deleted(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}", th_post(POST, "AAA", media_type="IMAGE"))
    fake_graph.on("DELETE", f"{TH}/{POST}", {"success": True, "deleted_id": POST})

    code, result = run(capsys, "th", "post", "delete", POST, "--confirm", POST)

    assert code == 0
    assert (result["id"], result["kind"], result["asset"]) == (POST, "image", ASSET)
    assert deletes(fake_graph) == [f"/v1.0/{POST}"]


def test_post_delete_by_link_takes_the_link_as_confirmation(capsys, logged_in, fake_graph):
    link = "https://www.threads.net/@language_ranch/post/AAA"
    fake_graph.on("GET", LIST, graph_page([th_post(POST, "AAA")], edge=f"{TH_ID}/threads"))
    fake_graph.on("GET", f"{TH}/{POST}", th_post(POST, "AAA"))
    fake_graph.on("DELETE", f"{TH}/{POST}", {"success": True})

    code, result = run(capsys, "th", "post", "delete", link, "--confirm", link)

    assert code == 0, result
    assert deletes(fake_graph) == [f"/v1.0/{POST}"]


def test_post_delete_with_a_confirmation_naming_something_else_deletes_nothing(capsys, logged_in, fake_graph):
    code, _ = run(capsys, "th", "post", "delete", POST, "--confirm", "18000000000000001")

    assert code == 2
    assert not fake_graph.calls


def test_post_delete_of_a_post_already_gone_is_success(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{TH}/{POST}", meta_error(100, "Unsupported get request.", subcode=33))

    code, result = run(capsys, "th", "post", "delete", POST, "--confirm", POST)

    assert code == 0
    assert result["already_gone"] is True
    assert not deletes(fake_graph)


def test_post_delete_meta_answers_it_did_not_do_is_an_error_saying_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}", th_post(POST))
    fake_graph.on("DELETE", f"{TH}/{POST}", {"success": False})

    code, envelope = run(capsys, "th", "post", "delete", POST, "--confirm", POST)

    assert code == 1
    assert envelope["error"]["details"]["check"] == f"skit th post delete {POST} --as {TH_ID}"


QUOTA = f"{TH}/{TH_ID}/threads_publishing_limit"
DAY = {"quota_duration": 86400}


def test_post_quota_shows_posts_replies_and_deletes_used_and_left(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        QUOTA,
        {
            "data": [
                {
                    "quota_usage": 4,
                    "config": {"quota_total": 250, **DAY},
                    "reply_quota_usage": 1000,
                    "reply_config": {"quota_total": 1000, **DAY},
                    "delete_quota_usage": 3,
                    "delete_config": {"quota_total": 100, **DAY},
                }
            ]
        },
    )

    code, result = run(capsys, "th", "post", "quota")

    assert code == 0
    assert result == {
        "posts": {"quota_usage": 4, "quota_total": 250, "left": 246, "quota_duration": 86400},
        "replies": {"quota_usage": 1000, "quota_total": 1000, "left": 0, "quota_duration": 86400},
        "deletes": {"quota_usage": 3, "quota_total": 100, "left": 97, "quota_duration": 86400},
        "asset": ASSET,
    }
    assert fake_graph.params["fields"] == (
        "quota_usage,config,reply_quota_usage,reply_config,delete_quota_usage,delete_config"
    )


def test_post_quota_asks_only_for_what_the_logins_scopes_cover(capsys, config_dir, fake_graph):
    write_threads_login(config_dir, scopes=["threads_basic", "threads_content_publish"])
    fake_graph.on("GET", QUOTA, {"data": [{"quota_usage": 0, "config": {"quota_total": 250, **DAY}}]})

    code, result = run(capsys, "th", "post", "quota")

    assert code == 0
    assert fake_graph.params["fields"] == "quota_usage,config"
    assert result["posts"]["left"] == 250
    assert ("replies" in result, "deletes" in result) == (False, False)
    assert "threads_manage_replies" in result["note"]
    assert "threads_delete" in result["note"]
