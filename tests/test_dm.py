"""`skit ig|fb dm ...` and `comment dm`: the inbox read and answered by polling, as the Page."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, PAGE_ID, write_login

GRAPH = "graph.facebook.com/v26.0"
IG_CONVERSATION = "aWdfZAG06MTpJR01lc3NhZA2VUaHJlYWQ6MTc4NDE0MDAwMDAwMDAwMToz"
THEM = "9000000000000001"
IG_NOTE = "Unless your app passed App Review"


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def ago(**span) -> str:
    """A time `span` back from now, as Meta writes times."""
    return (datetime.now(UTC) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def ig_message(message_id: str, text: str | None = "Hi", *, mine: bool = False, at: str | None = None, **extra) -> dict:
    sender = {"username": "language_ranch", "id": IG_ID} if mine else {"username": "visitor", "id": THEM}
    return {"id": message_id, "created_time": at or ago(hours=1), "from": sender, "message": text, **extra}


def ig_conversation(conversation_id: str = IG_CONVERSATION, *messages: dict, more: bool = False) -> dict:
    messages = messages or (ig_message("m_1"),)
    nested: dict = {"data": list(messages)}
    if more:
        nested["paging"] = {"next": f"https://graph.facebook.com/v26.0/{conversation_id}/messages?after=X"}
    return {
        "id": conversation_id,
        "updated_time": messages[0]["created_time"],
        "participants": {"data": [{"username": "language_ranch", "id": IG_ID}, {"username": "visitor", "id": THEM}]},
        "messages": nested,
    }


def listing(*conversations: dict, after: str | None = None) -> dict:
    paging: dict = {"cursors": {"after": after or "END"}}
    if after:
        paging["next"] = f"https://graph.facebook.com/v26.0/me/conversations?after={after}"
    return {"data": list(conversations), "paging": paging}


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_ig_list_shows_each_conversation_with_its_last_message_from_one_call(capsys, logged_in, fake_graph):
    at = ago(hours=2)
    fake_graph.on(
        "GET", f"{GRAPH}/me/conversations", listing(ig_conversation(IG_CONVERSATION, ig_message("m_9", at=at)))
    )

    code, result = run(capsys, "ig", "dm", "list")

    assert code == 0
    [conversation] = result["items"]
    assert conversation["id"] == IG_CONVERSATION
    assert (conversation["user_id"], conversation["username"]) == (THEM, "visitor")
    assert conversation["updated_time"] == at.replace("+0000", "Z")
    assert conversation["last_message"]["id"] == "m_9"
    assert conversation["last_message"]["text"] == "Hi"
    assert conversation["last_message"]["mine"] is False
    assert conversation["waiting"] is True
    assert 21 * 3600 < conversation["reply_window_left"] <= 22 * 3600
    assert result["note"].startswith(IG_NOTE)
    assert len(fake_graph.calls) == 1
    params = fake_graph.params
    assert params["platform"] == "instagram"
    assert "messages.limit(" in params["fields"]


def test_ig_list_waiting_keeps_conversations_whose_last_message_is_theirs(capsys, logged_in, fake_graph):
    answered = ig_conversation("c" * 40, ig_message("m_2", mine=True), ig_message("m_1"))
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(answered, ig_conversation()))

    code, result = run(capsys, "ig", "dm", "list", "--waiting")

    assert code == 0
    assert [item["id"] for item in result["items"]] == [IG_CONVERSATION]
    assert answered["id"] not in json.dumps(result)


def test_ig_list_window_counts_from_their_last_message_and_closes_at_zero(capsys, logged_in, fake_graph):
    old = ig_conversation("c" * 40, ig_message("m_3", mine=True, at=ago(hours=1)), ig_message("m_2", at=ago(hours=30)))
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(old))

    code, result = run(capsys, "ig", "dm", "list")

    assert code == 0
    [conversation] = result["items"]
    assert (conversation["waiting"], conversation["reply_window_left"]) == (False, 0)
    assert conversation["last_message"]["mine"] is True


def test_ig_list_since_stops_at_the_first_older_conversation(capsys, logged_in, fake_graph):
    recent = ig_conversation(IG_CONVERSATION, ig_message("m_1", at=ago(hours=1)))
    older = ig_conversation("c" * 40, ig_message("m_2", at=ago(days=3)))
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(recent, older, after="MORE"))

    code, result = run(capsys, "ig", "dm", "list", "--since", "1d")

    assert code == 0
    assert [item["id"] for item in result["items"]] == [IG_CONVERSATION]
    assert "next_cursor" not in result
    assert len(fake_graph.calls) == 1


def test_ig_list_note_comes_even_when_empty(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing())

    code, result = run(capsys, "ig", "dm", "list")

    assert (code, result["items"]) == (0, [])
    assert result["note"].startswith(IG_NOTE)


FB_CONVERSATION = "t_10223000000000001"
PERSON = "7000000000000001"


def fb_message(message_id: str, text: str | None = "Hello", *, mine: bool = False, at: str | None = None, **extra):
    sender = (
        {"name": "Language Ranch", "email": f"{PAGE_ID}@facebook.com", "id": PAGE_ID}
        if mine
        else {"name": "Ann Visitor", "email": f"{PERSON}@facebook.com", "id": PERSON}
    )
    return {"id": message_id, "created_time": at or ago(hours=1), "from": sender, "message": text, **extra}


def fb_conversation(conversation_id: str = FB_CONVERSATION, *messages: dict, **extra) -> dict:
    messages = messages or (fb_message("m_1"),)
    return {
        "id": conversation_id,
        "updated_time": messages[0]["created_time"],
        "participants": {
            "data": [
                {"name": "Ann Visitor", "email": f"{PERSON}@facebook.com", "id": PERSON},
                {"name": "Language Ranch", "email": f"{PAGE_ID}@facebook.com", "id": PAGE_ID},
            ]
        },
        "messages": {"data": list(messages)},
        **extra,
    }


def test_fb_list_shows_the_person_and_metas_unread_count_without_a_note(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(fb_conversation(unread_count=2)))

    code, result = run(capsys, "fb", "dm", "list")

    assert code == 0
    [conversation] = result["items"]
    assert (conversation["user_id"], conversation["user_name"]) == (PERSON, "Ann Visitor")
    assert conversation["unread_count"] == 2
    assert conversation["last_message"]["text"] == "Hello"
    assert "note" not in result
    assert fake_graph.params["platform"] == "messenger"
    assert fake_graph.params["fields"].endswith(",unread_count")


def test_fb_list_unread_keeps_conversations_meta_counts_unread(capsys, logged_in, fake_graph):
    read = fb_conversation("t_2", fb_message("m_2"), unread_count=0)
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(read, fb_conversation(unread_count=1)))

    code, result = run(capsys, "fb", "dm", "list", "--unread")

    assert code == 0
    assert [item["id"] for item in result["items"]] == [FB_CONVERSATION]


def test_fb_list_falls_back_silently_when_meta_drops_unread_count(capsys, logged_in, fake_graph):
    def answer(request: httpx.Request) -> httpx.Response:
        if "unread_count" in request.url.params["fields"]:
            refusal = {"error": {"message": "(#100) Tried accessing nonexisting field (unread_count)", "code": 100}}
            return httpx.Response(400, json=refusal)
        answered = fb_conversation("t_2", fb_message("m_2", mine=True))
        return httpx.Response(200, json=listing(answered, fb_conversation()))

    fake_graph.respond("GET", f"{GRAPH}/me/conversations", answer)

    code, result = run(capsys, "fb", "dm", "list", "--unread")

    assert code == 0
    assert [item["id"] for item in result["items"]] == [FB_CONVERSATION]
    assert "unread_count" not in result["items"][0]


CDN = "https://lookaside.fbsbx.com/ig_messaging_cdn/?asset_id=1&signature=abc"


def ig_thread_messages() -> list[dict]:
    """A conversation's messages as Meta nests them, newest first: one of each kind skit tells apart."""
    return [
        ig_message("m_6", None, is_unsupported=True),
        ig_message("m_5", "Look", story={"mention": {"link": "https://instagram.com/stories/visitor/1", "id": "1"}}),
        ig_message("m_4", None, shares={"data": [{"link": "https://www.instagram.com/p/DA1bC2dE3fG/"}]}),
        ig_message(
            "m_3",
            None,
            attachments={"data": [{"id": "a1", "image_data": {"url": CDN, "preview_url": CDN}}]},
            reactions={"data": [{"reaction": "love", "users": [{"username": "language_ranch", "id": IG_ID}]}]},
        ),
        ig_message("m_2", "Thanks!", mine=True, reply_to={"mid": "m_1", "is_self_reply": False}),
        ig_message("m_1", "Hi there"),
    ]


def test_ig_get_shows_the_recent_messages_oldest_first_with_kinds(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation(IG_CONVERSATION, *ig_thread_messages()))

    code, result = run(capsys, "ig", "dm", "get", IG_CONVERSATION)

    assert code == 0
    assert result["id"] == IG_CONVERSATION
    assert result["username"] == "visitor"
    messages = result["messages"]
    assert [m["id"] for m in messages] == ["m_1", "m_2", "m_3", "m_4", "m_5", "m_6"]
    assert [m["kind"] for m in messages] == ["text", "text", "image", "share", "story_mention", "unsupported"]
    assert messages[1]["reply_to"] == "m_1"
    assert messages[1]["mine"] is True
    assert messages[2]["attachments"] == [{"kind": "image", "url": CDN, "preview_url": CDN}]
    assert messages[2]["reactions"] == [{"reaction": "love", "users": ["language_ranch"]}]
    assert messages[3]["link"] == "https://www.instagram.com/p/DA1bC2dE3fG/"
    assert messages[4]["link"] == "https://instagram.com/stories/visitor/1"
    assert "note" not in result
    assert "messages.limit(20)" in fake_graph.params["fields"]


def test_ig_get_says_when_older_messages_exist_and_all_reads_them(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation(IG_CONVERSATION, ig_message("m_21"), more=True))

    code, result = run(capsys, "ig", "dm", "get", IG_CONVERSATION)

    assert code == 0
    assert "--all" in result["note"]

    edge = f"{IG_CONVERSATION}/messages"
    fake_graph.pages(
        "GET",
        f"{GRAPH}/{edge}",
        {"data": [ig_message("m_3"), ig_message("m_2")], "paging": {"next": f"https://x/{edge}?after=B"}},
        {"data": [ig_message("m_1")], "paging": {}},
    )

    code, result = run(capsys, "ig", "dm", "get", IG_CONVERSATION, "--all")

    assert code == 0
    assert [m["id"] for m in result["messages"]] == ["m_1", "m_2", "m_3"]
    assert "note" not in result
    assert fake_graph.params["after"] == "B"


def test_ig_get_finds_a_conversation_by_username(capsys, logged_in, fake_graph):
    other = ig_conversation("c" * 40)
    other["participants"]["data"][1] = {"username": "someone", "id": "1"}
    fake_graph.pages(
        "GET",
        f"{GRAPH}/me/conversations",
        listing(other, after="MORE"),
        listing(ig_conversation()),
    )
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation())

    code, result = run(capsys, "ig", "dm", "get", "@Visitor")

    assert code == 0
    assert result["id"] == IG_CONVERSATION
    assert fake_graph.calls[-1].url.path.endswith(IG_CONVERSATION)


def test_ig_get_of_someone_not_listed_is_not_found_with_the_role_note(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(ig_conversation()))

    code, result = run(capsys, "ig", "dm", "get", "@stranger")

    assert (code, result["error"]["type"]) == (3, "not_found")
    assert result["error"]["details"]["note"].startswith(IG_NOTE)


def test_fb_get_finds_a_conversation_by_the_persons_name(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(fb_conversation()))
    fake_graph.on("GET", f"{GRAPH}/{FB_CONVERSATION}", fb_conversation(FB_CONVERSATION, fb_message("m_1", "Hi")))

    code, result = run(capsys, "fb", "dm", "get", "ann visitor")

    assert code == 0
    assert (result["id"], result["user_name"]) == (FB_CONVERSATION, "Ann Visitor")
    assert result["messages"][0]["text"] == "Hi"


def test_fb_get_refuses_a_name_two_people_share(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(fb_conversation(), fb_conversation("t_2")))

    code, result = run(capsys, "fb", "dm", "get", "Ann Visitor")

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert "t_2" in result["error"]["message"]


def test_get_save_downloads_the_attachments(capsys, logged_in, fake_graph, monkeypatch, tmp_path):
    from social_kit.core import downloads

    def cdn(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == CDN
        return httpx.Response(200, content=b"\xff\xd8\xffjpeg", headers={"content-type": "image/jpeg"})

    monkeypatch.setattr(downloads, "_client", lambda: httpx.Client(transport=httpx.MockTransport(cdn)))
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation(IG_CONVERSATION, *ig_thread_messages()))

    code, result = run(capsys, "ig", "dm", "get", IG_CONVERSATION, "--save", str(tmp_path / "inbox"))

    assert code == 0
    [attachment] = result["messages"][2]["attachments"]
    saved = tmp_path / "inbox" / "m_3-1.jpg"
    assert attachment["path"] == str(saved)
    assert saved.read_bytes() == b"\xff\xd8\xffjpeg"


def form(request: httpx.Request) -> dict:
    """A form-encoded POST's fields, JSON values decoded."""
    fields = dict(httpx.QueryParams(request.content.decode()))
    return {name: json.loads(value) if value[:1] in "{[" else value for name, value in fields.items()}


def sends(fake_graph) -> list[dict]:
    return [form(call) for call in fake_graph.calls if call.url.path.endswith("/me/messages")]


def test_ig_send_answers_a_conversation_by_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation())
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM, "message_id": "m_new"})

    code, result = run(capsys, "ig", "dm", "send", IG_CONVERSATION, "--text", "Hello!")

    assert code == 0
    assert sends(fake_graph) == [
        {"recipient": {"id": THEM}, "messaging_type": "RESPONSE", "message": {"text": "Hello!"}}
    ]
    assert (result["recipient_id"], result["conversation_id"]) == (THEM, IG_CONVERSATION)
    assert result["message_ids"] == ["m_new"]
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_send_to_a_raw_scoped_id_looks_nothing_up(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": PERSON, "message_id": "m_new"})

    code, result = run(capsys, "fb", "dm", "send", PERSON, "--text", "Hello!")

    assert code == 0
    assert len(fake_graph.calls) == 1
    assert sends(fake_graph)[0]["recipient"] == {"id": PERSON}
    assert "conversation_id" not in result


def test_ig_send_uploads_local_files_as_bytes_and_sends_images_together(capsys, logged_in, fake_graph, tmp_path):
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 64)
    fake_graph.pages("GET", f"{GRAPH}/me/conversations", listing(ig_conversation()))
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation())
    fake_graph.pages("POST", f"{GRAPH}/me/message_attachments", {"attachment_id": "att_1"}, {"attachment_id": "att_2"})
    fake_graph.pages(
        "POST",
        f"{GRAPH}/me/messages",
        {"recipient_id": THEM, "message_id": "m_1"},
        {"recipient_id": THEM, "message_id": "m_2"},
        {"recipient_id": THEM, "message_id": "m_3"},
    )

    code, result = run(
        capsys, "ig", "dm", "send", "@visitor", "--text", "Pictures", str(photo), "https://cdn.example/b.jpg", str(clip)
    )

    assert code == 0
    uploads = [call for call in fake_graph.calls if call.url.path.endswith("/message_attachments")]
    assert len(uploads) == 2
    body = uploads[0].content
    assert b'name="platform"\r\n\r\ninstagram' in body
    assert b'{"attachment": {"type": "image", "payload": {"is_reusable": true}}}' in body
    assert b"Content-Type: image/png" in body and b"\x89PNG" in body
    assert [send["message"] for send in sends(fake_graph)] == [
        {"text": "Pictures"},
        {
            "attachments": [
                {"type": "image", "payload": {"attachment_id": "att_1"}},
                {"type": "image", "payload": {"url": "https://cdn.example/b.jpg"}},
            ]
        },
        {"attachment": {"type": "video", "payload": {"attachment_id": "att_2"}}},
    ]
    assert result["message_ids"] == ["m_1", "m_2", "m_3"]


def test_send_needs_text_or_media(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "dm", "send", PERSON)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_send_after_the_reply_window_points_at_human_agent(capsys, logged_in, fake_graph):
    fake_graph.error("POST", f"{GRAPH}/me/messages", code=10, subcode=2534022, message="Outside of allowed window.")

    code, result = run(capsys, "fb", "dm", "send", PERSON, "--text", "Late")

    assert (code, result["error"]["details"]["reason"]) == (6, "reply_window_closed")
    assert "--human-agent" in result["error"]["message"]


def test_ig_send_refused_for_a_role_carries_the_note_but_fb_does_not(capsys, logged_in, fake_graph):
    fake_graph.error("POST", f"{GRAPH}/me/messages", code=200, subcode=2018028)

    code, result = run(capsys, "ig", "dm", "send", THEM, "--text", "Hi")

    assert (code, result["error"]["details"]["reason"]) == (6, "role_required")
    assert result["error"]["details"]["note"].startswith(IG_NOTE)

    code, result = run(capsys, "fb", "dm", "send", PERSON, "--text", "Hi")

    assert "note" not in result["error"]["details"]


def test_a_send_failing_halfway_says_what_went_out(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "POST",
        f"{GRAPH}/me/messages",
        httpx.Response(200, json={"recipient_id": PERSON, "message_id": "m_1"}),
        httpx.Response(400, json={"error": {"message": "Bad attachment", "code": 100}}),
    )

    code, result = run(capsys, "fb", "dm", "send", PERSON, "--text", "Look", "https://cdn.example/a.jpg")

    assert code == 2
    assert result["error"]["details"]["sent"] == ["m_1"]


def test_send_help_states_the_limits(capsys):
    main(["ig", "dm", "send", "--help"])
    out = " ".join(capsys.readouterr().out.split())

    assert "10 images a message" in out
    assert "8 MB" in out


IG_COMMENT = "17950000000000001"
FB_COMMENT = "200000000000001_400000000000001"


def test_ig_comment_dm_answers_privately_and_says_where_the_answer_lands(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM, "message_id": "m_new"})

    code, result = run(capsys, "ig", "comment", "dm", IG_COMMENT, "--text", "Sent you the link!")

    assert code == 0
    assert sends(fake_graph) == [{"recipient": {"comment_id": IG_COMMENT}, "message": {"text": "Sent you the link!"}}]
    assert (result["comment_id"], result["recipient_id"], result["message_id"]) == (IG_COMMENT, THEM, "m_new")
    assert "Instagram app" in result["note"]
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_ig_comment_dm_takes_a_comment_link(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM, "message_id": "m_new"})

    code, _ = run(
        capsys, "ig", "comment", "dm", f"https://www.instagram.com/p/DA1bC2dE3fG/c/{IG_COMMENT}/", "--text", "Hi"
    )

    assert code == 0
    assert sends(fake_graph)[0]["recipient"] == {"comment_id": IG_COMMENT}


@pytest.mark.parametrize("platform", ["ig", "fb"])
def test_a_repeated_private_reply_is_success(capsys, logged_in, fake_graph, platform):
    fake_graph.error("POST", f"{GRAPH}/me/messages", code=10900, message="Activity already replied to")
    comment = IG_COMMENT if platform == "ig" else FB_COMMENT

    code, result = run(capsys, platform, "comment", "dm", comment, "--text", "Hi again")

    assert code == 0
    assert (result["comment_id"], result["already_replied"]) == (comment, True)
    assert "message_id" not in result


def test_fb_comment_dm_takes_a_comment_link_and_points_at_dm_list(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": PERSON, "message_id": "m_new"})
    link = f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001?comment_id=400000000000001"

    code, result = run(capsys, "fb", "comment", "dm", link, "--text", "Check your inbox")

    assert code == 0
    assert sends(fake_graph)[0]["recipient"] == {"comment_id": FB_COMMENT}
    assert "fb dm list" in result["note"]


def test_send_reply_to_answers_a_message(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": PERSON, "message_id": "m_new"})

    code, _ = run(capsys, "fb", "dm", "send", PERSON, "--text", "Yes!", "--reply-to", "m_1")

    assert code == 0
    [send] = sends(fake_graph)
    assert (send["message"], send["reply_to"]) == ({"text": "Yes!"}, {"mid": "m_1"})


def test_send_human_agent_sends_under_the_tag(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM, "message_id": "m_new"})

    code, result = run(capsys, "ig", "dm", "send", THEM, "--text", "Sorry for the wait", "--human-agent")

    assert code == 0
    [send] = sends(fake_graph)
    assert (send["messaging_type"], send["tag"]) == ("MESSAGE_TAG", "HUMAN_AGENT")
    assert result["message_ids"] == ["m_new"]


def test_a_refused_human_agent_send_shows_metas_error_without_pointing_back(capsys, logged_in, fake_graph):
    fake_graph.error("POST", f"{GRAPH}/me/messages", code=10, subcode=2534022, message="Outside of allowed window.")

    code, result = run(capsys, "fb", "dm", "send", PERSON, "--text", "Late", "--human-agent")

    assert (code, result["error"]["details"]["reason"]) == (6, "reply_window_closed")
    assert result["error"]["message"] == "Outside of allowed window."


def test_ig_react_loves_a_message_sent_to_its_author(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/m_1", {"id": "m_1", "from": {"username": "visitor", "id": THEM}})
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM})

    code, result = run(capsys, "ig", "dm", "react", "m_1")

    assert code == 0
    assert sends(fake_graph) == [
        {"recipient": {"id": THEM}, "sender_action": "react", "payload": {"message_id": "m_1", "reaction": "love"}}
    ]
    assert (result["action"], result["message_id"], result["recipient_id"]) == ("react", "m_1", THEM)
    assert result["reaction"] == "love"


def test_fb_unreact_on_your_own_message_goes_to_the_other_person(capsys, logged_in, fake_graph):
    own = {
        "id": "m_2",
        "from": {"name": "Language Ranch", "id": PAGE_ID},
        "to": {"data": [{"name": "Ann Visitor", "id": PERSON}]},
    }
    fake_graph.on("GET", f"{GRAPH}/m_2", own)
    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": PERSON})

    code, result = run(capsys, "fb", "dm", "unreact", "m_2")

    assert code == 0
    assert sends(fake_graph) == [
        {"recipient": {"id": PERSON}, "sender_action": "unreact", "payload": {"message_id": "m_2"}}
    ]
    assert "reaction" not in result


def test_ig_seen_marks_a_conversation_seen_and_reads_alone_never_do(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation())
    run(capsys, "ig", "dm", "get", IG_CONVERSATION)
    assert not sends(fake_graph)

    fake_graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": THEM})

    code, result = run(capsys, "ig", "dm", "seen", IG_CONVERSATION)

    assert code == 0
    assert sends(fake_graph) == [{"recipient": {"id": THEM}, "sender_action": "mark_seen"}]
    assert (result["action"], result["recipient_id"], result["conversation_id"]) == ("seen", THEM, IG_CONVERSATION)


def moderations(fake_graph) -> list[dict]:
    return [form(call) for call in fake_graph.calls if call.url.path.endswith("/me/moderate_conversations")]


def test_ig_block_finds_the_person_and_blocks_them(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/me/conversations", listing(ig_conversation()))
    fake_graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", ig_conversation())
    fake_graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True})

    code, result = run(capsys, "ig", "dm", "block", "@visitor")

    assert code == 0
    assert moderations(fake_graph) == [{"user_ids": [{"id": THEM}], "actions": ["block_user"]}]
    assert (result["action"], result["recipient_id"], result["conversation_id"]) == ("block", THEM, IG_CONVERSATION)


@pytest.mark.parametrize(("verb", "action"), [("unblock", "unblock_user"), ("spam", "move_to_spam")])
def test_fb_unblock_and_spam_moderate_the_person(capsys, logged_in, fake_graph, verb, action):
    fake_graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": "true"})

    code, result = run(capsys, "fb", "dm", verb, PERSON)

    assert code == 0
    assert moderations(fake_graph) == [{"user_ids": [{"id": PERSON}], "actions": [action]}]
    assert (result["action"], result["recipient_id"]) == (verb, PERSON)


def test_moderation_meta_answers_unsuccessful_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": "false"})

    code, result = run(capsys, "fb", "dm", "block", PERSON)

    assert code == 1
    assert "block" in result["error"]["message"]
