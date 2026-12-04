"""`skit fb ...` tier 2: likes, comment edits and images, blocking, tagged posts, Page settings and updates, leads."""

import json
from pathlib import Path

import httpx
import pytest

from social_kit.cli import main

from .fakes import FB_COMMENT, FB_POST, PAGE_ID, fb_comment, fb_post, graph_page, write_login
from .test_fb_video import VIDEO, reel_flow

GRAPH = "graph.facebook.com/v26.0"
ASSET = {"id": PAGE_ID, "username": "languageranch"}
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x01" * 200


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


@pytest.fixture
def photo(tmp_path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(JPEG)
    return path


@pytest.mark.parametrize(("verb", "method", "liked"), [("like", "POST", True), ("unlike", "DELETE", False)])
def test_post_like_and_unlike_act_as_the_page(capsys, logged_in, fake_graph, verb, method, liked):
    fake_graph.on(method, f"{GRAPH}/{FB_POST}/likes", {"success": True})

    code, result = run(capsys, "fb", "post", verb, FB_POST)

    assert code == 0
    assert result == {
        "id": FB_POST,
        "kind": "post",
        "liked": liked,
        "asset": ASSET,
        "details": {"pacing": {"writes_last_hour": 0}},
    }
    assert [(call.method, call.url.path) for call in fake_graph.calls] == [(method, f"/v26.0/{FB_POST}/likes")]


@pytest.mark.parametrize(("verb", "method", "liked"), [("like", "POST", True), ("unlike", "DELETE", False)])
def test_comment_like_and_unlike_act_as_the_page(capsys, logged_in, fake_graph, verb, method, liked):
    fake_graph.on(method, f"{GRAPH}/{FB_COMMENT}/likes", {"success": True})

    code, result = run(capsys, "fb", "comment", verb, FB_COMMENT)

    assert code == 0
    assert (result["id"], result["kind"], result["liked"]) == (FB_COMMENT, "comment", liked)


def test_a_like_meta_declines_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_POST}/likes", {"success": False})

    code, result = run(capsys, "fb", "post", "like", FB_POST)

    assert (code, result["error"]["type"]) == (1, "error")


def test_comment_update_edits_the_pages_own_comment(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_COMMENT}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment(message="Edited"))

    code, result = run(capsys, "fb", "comment", "update", FB_COMMENT, "Edited")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Edited"}
    assert (result["id"], result["message"]) == (FB_COMMENT, "Edited")


def test_comment_list_all_reads_every_reply_flat_in_the_order_asked(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}/comments", graph_page([fb_comment()]))

    code, _ = run(capsys, "fb", "comment", "list", FB_POST, "--all", "--order", "reverse")

    assert code == 0
    assert (fake_graph.params["filter"], fake_graph.params["order"]) == ("stream", "reverse_chronological")


def test_comment_list_by_default_asks_for_top_level_comments_in_metas_order(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}/comments", graph_page([fb_comment()]))

    run(capsys, "fb", "comment", "list", FB_POST)

    assert "filter" not in fake_graph.params
    assert "order" not in fake_graph.params


def test_comment_create_with_an_image_url_attaches_it(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_POST}/comments", {"id": "2_6"})
    fake_graph.on("GET", f"{GRAPH}/2_6", fb_comment("2_6"))

    code, _ = run(capsys, "fb", "comment", "create", FB_POST, "--image", "https://example.com/a.jpg")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"attachment_url": "https://example.com/a.jpg"}


def test_comment_reply_with_a_local_image_sends_its_bytes(capsys, logged_in, fake_graph, photo):
    fake_graph.on("POST", f"{GRAPH}/{FB_COMMENT}/comments", {"id": "2_7"})
    fake_graph.on("GET", f"{GRAPH}/2_7", fb_comment("2_7"))

    code, _ = run(capsys, "fb", "comment", "reply", FB_COMMENT, "Look", "--image", str(photo))

    assert code == 0
    body = fake_graph.calls[0].content
    assert b'name="source"; filename="photo.jpg"' in body
    assert b'name="message"' in body and b"Look" in body
    assert JPEG in body


def test_a_comment_needs_text_or_an_image(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "comment", "create", FB_POST)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


BLOCKED = f"{GRAPH}/{PAGE_ID}/blocked"
VISITOR = "9000000000000001"


def test_comment_block_blocks_the_comments_author_from_the_page(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment())
    fake_graph.on("POST", BLOCKED, {VISITOR: True})

    code, result = run(capsys, "fb", "comment", "block", FB_COMMENT)

    assert code == 0
    assert form(fake_graph.calls[1]) == {"user": VISITOR}
    assert result == {
        "user_id": VISITOR,
        "user_name": "Visitor",
        "blocked": True,
        "comment_id": FB_COMMENT,
        "asset": ASSET,
        "details": {"pacing": {"writes_last_hour": 0}},
    }


def test_comment_block_without_an_author_says_meta_hid_who_wrote_it(capsys, logged_in, fake_graph):
    comment = fb_comment()
    del comment["from"]
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}", comment)

    code, result = run(capsys, "fb", "comment", "block", FB_COMMENT)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert [call.method for call in fake_graph.calls] == ["GET"]


def test_a_block_meta_declines_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment())
    fake_graph.on("POST", BLOCKED, {VISITOR: False})

    code, result = run(capsys, "fb", "comment", "block", FB_COMMENT)

    assert (code, result["error"]["type"]) == (1, "error")
    assert result["error"]["details"]["check"] == f"skit fb page blocked --as {PAGE_ID}"


def test_page_blocked_lists_the_people_blocked(capsys, logged_in, fake_graph):
    fake_graph.on("GET", BLOCKED, graph_page([{"id": VISITOR, "name": "Visitor"}], edge=f"{PAGE_ID}/blocked"))

    code, result = run(capsys, "fb", "page", "blocked")

    assert code == 0
    assert result == {"items": [{"id": VISITOR, "name": "Visitor"}]}
    assert fake_graph.params["fields"] == "id,name"


def test_page_unblock_lets_them_back(capsys, logged_in, fake_graph):
    fake_graph.on("DELETE", BLOCKED, {"success": True})

    code, result = run(capsys, "fb", "page", "unblock", VISITOR)

    assert code == 0
    assert fake_graph.params["user"] == VISITOR
    assert (result["user_id"], result["blocked"]) == (VISITOR, False)


def test_post_tagged_lists_others_posts_tagging_the_page(capsys, logged_in, fake_graph):
    tagged = {
        "id": f"{VISITOR}_5",
        "message": "With @Language Ranch",
        "created_time": "2026-12-01T09:00:00+0000",
        "permalink_url": f"https://www.facebook.com/{VISITOR}/posts/5",
        "from": {"id": VISITOR, "name": "Visitor"},
    }
    fake_graph.on("GET", f"{GRAPH}/{PAGE_ID}/tagged", graph_page([tagged], after="A", edge=f"{PAGE_ID}/tagged"))

    code, result = run(capsys, "fb", "post", "tagged", "--limit", "1")

    assert code == 0
    assert result["items"] == [
        {
            "id": f"{VISITOR}_5",
            "message": "With @Language Ranch",
            "created_time": "2026-12-01T09:00:00Z",
            "user_id": VISITOR,
            "user_name": "Visitor",
            "permalink_url": f"https://www.facebook.com/{VISITOR}/posts/5",
            "url": f"https://www.facebook.com/{VISITOR}/posts/5",
            "asset": ASSET,
        }
    ]
    assert result["next_cursor"]


PAGE_URL = f"{GRAPH}/{PAGE_ID}"
PHOTOS = f"{GRAPH}/{PAGE_ID}/photos"


def page_now(**overrides) -> dict:
    return {
        "id": PAGE_ID,
        "name": "Language Ranch",
        "about": "Learn languages on the ranch.",
        "website": "https://languageranch.example",
        "emails": ["hi@languageranch.example"],
        "link": "https://www.facebook.com/languageranch",
        **overrides,
    }


def test_page_update_sets_the_fields_given_and_reads_the_page_back(capsys, logged_in, fake_graph):
    fake_graph.on("POST", PAGE_URL, {"success": True})
    fake_graph.on("GET", PAGE_URL, page_now(hours={"mon_1_open": "09:00"}))

    code, result = run(
        capsys,
        "fb",
        "page",
        "update",
        "--about",
        "Learn languages on the ranch.",
        "--website",
        "languageranch.example",
        "--email",
        "hi@languageranch.example",
        "--hours",
        '{"mon_1_open": "09:00"}',
    )

    assert code == 0
    sent = form(fake_graph.calls[0])
    assert (sent["about"], sent["website"]) == ("Learn languages on the ranch.", "languageranch.example")
    assert json.loads(sent["emails"]) == ["hi@languageranch.example"]
    assert json.loads(sent["hours"]) == {"mon_1_open": "09:00"}
    assert result["emails"] == ["hi@languageranch.example"]
    assert result["hours"] == {"mon_1_open": "09:00"}
    assert result["url"] == "https://www.facebook.com/languageranch"
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_page_update_uploads_the_cover_and_picture_unpublished_then_sets_them(capsys, logged_in, fake_graph, photo):
    fake_graph.pages("POST", PHOTOS, {"id": "11"}, {"id": "12"})
    fake_graph.on("POST", PAGE_URL, {"success": True})
    fake_graph.on("POST", f"{PAGE_URL}/picture", {"success": True})
    fake_graph.on(
        "GET", PAGE_URL, page_now(cover={"source": "https://x/cover.jpg"}, picture={"data": {"url": "https://x/p.jpg"}})
    )

    code, result = run(capsys, "fb", "page", "update", "--picture", "https://example.com/me.jpg", "--cover", str(photo))

    assert code == 0
    calls = [(call.method, call.url.path.removeprefix("/v26.0")) for call in fake_graph.calls]
    assert calls == [
        ("POST", f"/{PAGE_ID}/photos"),
        ("POST", f"/{PAGE_ID}/photos"),
        ("POST", f"/{PAGE_ID}"),
        ("POST", f"/{PAGE_ID}/picture"),
        ("GET", f"/{PAGE_ID}"),
    ]
    assert form(fake_graph.calls[0]) == {"url": "https://example.com/me.jpg", "published": "false"}
    assert b'name="source"; filename="photo.jpg"' in fake_graph.calls[1].content
    assert form(fake_graph.calls[2]) == {"cover": "12"}
    assert form(fake_graph.calls[3]) == {"photo": "11"}
    assert (result["picture"], result["cover"]) == ("https://x/p.jpg", "https://x/cover.jpg")


def test_page_update_without_the_manage_task_says_who_can_edit_the_page(capsys, config_dir, fake_graph):
    write_login(config_dir, scopes=["pages_show_list", "pages_read_engagement", "pages_manage_metadata"])
    fake_graph.error("POST", PAGE_URL, code=200, message="(#200) The user does not have permission.")

    code, result = run(capsys, "fb", "page", "update", "--about", "Hi")

    assert (code, result["error"]["type"]) == (6, "forbidden")
    assert "MANAGE" in result["error"]["message"]
    assert result["error"]["details"]["reason"] == "manage_task_missing"


@pytest.mark.parametrize(
    "argv",
    [[], ["--hours", "9 to 5"], ["--hours", "[1]"], ["--picture", "https://example.com/v.mp4"]],
    ids=["nothing", "hours-not-json", "hours-not-object", "picture-video"],
)
def test_page_update_refuses_before_any_call(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, "fb", "page", "update", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


SETTINGS = f"{GRAPH}/{PAGE_ID}/settings"


def test_page_settings_lists_each_setting_and_its_value(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        SETTINGS,
        {"data": [{"setting": "USERS_CAN_MESSAGE", "value": True}, {"setting": "PROFANITY_FILTER", "value": "OFF"}]},
    )

    code, result = run(capsys, "fb", "page", "settings")

    assert code == 0
    assert result == {
        "settings": [
            {"setting": "USERS_CAN_MESSAGE", "value": True},
            {"setting": "PROFANITY_FILTER", "value": "OFF"},
        ],
        "asset": ASSET,
    }


@pytest.mark.parametrize(("given", "sent"), [("false", False), ("STRONG", "STRONG"), ("3", 3)])
def test_page_settings_set_changes_one_setting(capsys, logged_in, fake_graph, given, sent):
    fake_graph.on("POST", SETTINGS, {"success": True})
    fake_graph.on("GET", SETTINGS, {"data": [{"setting": "USERS_CAN_MESSAGE", "value": sent}]})

    code, result = run(capsys, "fb", "page", "settings", "set", "users_can_message", given)

    assert code == 0
    assert json.loads(form(fake_graph.calls[0])["option"]) == {"USERS_CAN_MESSAGE": sent}
    assert (result["setting"], result["value"]) == ("USERS_CAN_MESSAGE", sent)


def test_page_unblock_takes_ids_only(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "page", "unblock", "../me")

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


FEED = f"{GRAPH}/{PAGE_ID}/feed"
PLACE = "110000000000001"
FRIEND = "120000000000001"


def test_a_link_post_takes_a_button_place_and_its_own_preview(capsys, logged_in, fake_graph):
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(status_type="shared_story"))

    code, result = run(
        capsys,
        "fb",
        "post",
        "create",
        "--link",
        "https://languageranch.example/camp",
        "--button",
        "sign_up",
        "--place",
        PLACE,
        "--link-title",
        "Camp",
        "--link-description",
        "A week on the ranch",
        "--link-image",
        "https://languageranch.example/camp.jpg",
    )

    assert code == 0
    sent = form(fake_graph.calls[0])
    assert json.loads(sent.pop("call_to_action")) == {
        "type": "SIGN_UP",
        "value": {"link": "https://languageranch.example/camp"},
    }
    assert sent == {
        "link": "https://languageranch.example/camp",
        "place": PLACE,
        "name": "Camp",
        "description": "A week on the ranch",
        "picture": "https://languageranch.example/camp.jpg",
    }
    assert result["kind"] == "link"


def test_a_photo_post_takes_a_place(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{PAGE_ID}/photos", {"id": "5", "post_id": FB_POST})
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(status_type="added_photos"))

    code, _ = run(capsys, "fb", "post", "create", "https://example.com/a.jpg", "--place", PLACE)

    assert code == 0
    assert form(fake_graph.calls[0])["place"] == PLACE


def test_a_reel_invites_its_collaborators_once_published(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph)
    fake_graph.on("POST", f"{GRAPH}/{VIDEO}/collaborators", {"success": True, "collaborator_id": FRIEND})

    code, result = run(
        capsys, "fb", "post", "create", "https://cdn.example/clip.mp4", "--reel", "--collaborator", FRIEND
    )

    assert code == 0
    (invite,) = [call for call in fake_graph.calls if call.url.path.endswith("/collaborators")]
    assert form(invite) == {"target_id": FRIEND}
    assert result["invited"] == [FRIEND]


def test_a_collaborator_invite_meta_refuses_leaves_the_reel_up_with_a_note(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph)
    fake_graph.error("POST", f"{GRAPH}/{VIDEO}/collaborators", code=100, message="Invalid target.")

    code, result = run(
        capsys, "fb", "post", "create", "https://cdn.example/clip.mp4", "--reel", "--collaborator", FRIEND
    )

    assert code == 0
    assert result["id"] == VIDEO
    assert "invited" not in result
    assert FRIEND in result["note"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--text", "Hi", "--button", "LEARN_MORE"],
        ["--text", "Hi", "--link-title", "Camp"],
        ["--link", "https://x.example", "--link-image", "/tmp/a.jpg"],
        ["--link", "https://x.example", "--button", "learn more"],
        ["--text", "Hi", "--collaborator", FRIEND],
        ["--text", "Hi", "--place", "Ranch"],
        ["--text", "Hi", "--collaborator", "@friend"],
    ],
    ids=[
        "button-no-link",
        "title-no-link",
        "image-not-url",
        "button-not-type",
        "collab-not-reel",
        "place-not-id",
        "collab-not-id",
    ],
)
def test_post_create_extras_are_refused_where_meta_takes_none(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, "fb", "post", "create", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


FORM = "130000000000001"
LEAD = "140000000000001"
LEAD_SCOPES = ["pages_show_list", "pages_read_engagement", "leads_retrieval", "pages_manage_ads", "ads_management"]


def lead(lead_id: str = LEAD) -> dict:
    return {
        "id": lead_id,
        "created_time": "2026-12-01T09:00:00+0000",
        "form_id": FORM,
        "ad_id": "150000000000001",
        "is_organic": False,
        "field_data": [{"name": "email", "values": ["joe@example.com"]}],
    }


def test_lead_forms_lists_the_pages_lead_forms(capsys, logged_in, fake_graph):
    form_data = {"id": FORM, "name": "Camp sign-up", "status": "ACTIVE", "leads_count": 3}
    fake_graph.on("GET", f"{GRAPH}/{PAGE_ID}/leadgen_forms", graph_page([form_data]))

    code, result = run(capsys, "fb", "lead", "forms")

    assert code == 0
    assert result["items"] == [{**form_data, "asset": ASSET}]


def test_lead_list_reads_a_forms_leads_since_a_time(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FORM}/leads", graph_page([lead()]))

    code, result = run(capsys, "fb", "lead", "list", FORM, "--since", "2026-12-01T00:00Z")

    assert code == 0
    assert json.loads(fake_graph.params["filtering"]) == [
        {"field": "time_created", "operator": "GREATER_THAN_OR_EQUAL", "value": 1796083200}
    ]
    assert result["items"] == [
        {
            "id": LEAD,
            "created_time": "2026-12-01T09:00:00Z",
            "form_id": FORM,
            "ad_id": "150000000000001",
            "is_organic": False,
            "field_data": [{"name": "email", "values": ["joe@example.com"]}],
            "asset": ASSET,
        }
    ]


def test_lead_get_reads_one_lead(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{LEAD}", lead())

    code, result = run(capsys, "fb", "lead", "get", LEAD)

    assert code == 0
    assert result["field_data"] == [{"name": "email", "values": ["joe@example.com"]}]


@pytest.mark.parametrize("argv", [["list", "1/x"], ["get", "abc"]])
def test_forms_and_leads_are_named_by_id(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, "fb", "lead", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_a_login_without_the_lead_permissions_is_told_to_sign_in_for_leads(capsys, logged_in, fake_graph):
    fake_graph.error("GET", f"{GRAPH}/{PAGE_ID}/leadgen_forms", code=200, message="Requires pages_manage_ads.")

    code, result = run(capsys, "fb", "lead", "forms")

    assert (code, result["error"]["details"]["reason"]) == (6, "permission_missing")
    assert "skit auth login facebook --leads" in result["error"]["message"]


def test_a_refusal_with_every_permission_points_at_leads_access_manager(capsys, config_dir, fake_graph):
    write_login(config_dir, scopes=LEAD_SCOPES)
    fake_graph.error("GET", f"{GRAPH}/{FORM}/leads", code=200, message="No leads access.")

    code, result = run(capsys, "fb", "lead", "list", FORM)

    assert code == 6
    assert "Leads Access Manager" in result["error"]["message"]
    assert result["error"]["details"]["reason"] == "leads_access"
