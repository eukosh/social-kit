"""Sample calls per MCP tool method (at least one each), with the Graph responses they need.

The surface test runs each one and validates the output against the tool's published schema,
so every new method needs an entry here. A third key part names another sample of the same method.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from .fakes import (
    FB_COMMENT,
    FB_POST,
    FB_STORY,
    FB_VIDEO,
    IG_ID,
    PAGE_ID,
    TH_ID,
    FakeGraph,
    account_insight,
    fb_comment,
    fb_insight,
    fb_post,
    fb_reel,
    fb_story,
    graph_page,
    ig_comment,
    ig_media,
    ig_story,
    ig_user,
    media_insight,
    meta_error,
    series_insight,
    th_post,
    th_reply,
)

GRAPH = "graph.facebook.com/v26.0"
MEDIA = f"{GRAPH}/{IG_ID}/media"
COMMENT = "17950000000000001"
HASHTAG_ID = "17843853986012965"
POST = "17900000000000009"
STORY = "17900000000000077"
IG_CONVERSATION = "aWdfZAG06MTpJR01lc3NhZA2VUaHJlYWQ6MTc4NDE0MDAwMDAwMDAwMToz"
FB_CONVERSATION = "t_10223000000000001"
THREADS = "graph.threads.net/v1.0"
TH_POST = "18000000000000009"
TH_REPLY = "18000000000000101"


@dataclass(frozen=True)
class Sample:
    answer: Callable[[FakeGraph], None]
    arguments: dict = field(default_factory=dict)


def _hashtag(graph: FakeGraph) -> None:
    graph.on("GET", f"{GRAPH}/ig_hashtag_search", {"data": [{"id": HASHTAG_ID}]})
    edge = f"{HASHTAG_ID}/recent_media"
    other = ig_media("2", "B", media_type="VIDEO")
    del other["shortcode"]
    graph.on("GET", f"{GRAPH}/{edge}", graph_page([ig_media(), other], after="A", edge=edge))


SAMPLES: dict[tuple[str, ...], Sample] = {
    # Tools without parameters read local files only; "" stands for their one method.
    ("setup_guide", ""): Sample(lambda graph: None),
    ("auth_status", ""): Sample(lambda graph: None),
    ("ig_profile_read", "get"): Sample(lambda graph: graph.on("GET", f"{GRAPH}/{IG_ID}", ig_user())),
    ("ig_post_read", "list"): Sample(
        lambda graph: graph.on("GET", MEDIA, graph_page([ig_media(), ig_media("2", "B", caption=None)], after="A")),
        {"limit": 2},
    ),
    ("ig_post_read", "get"): Sample(
        lambda graph: graph.on("GET", MEDIA, graph_page([ig_media(media_type="CAROUSEL_ALBUM")])),
        {"post": "https://www.instagram.com/p/DA1bC2dE3fG/"},
    ),
    ("ig_profile_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{IG_ID}/insights",
            {
                "data": [
                    account_insight("reach", 12),
                    account_insight("views", 30, (["follow_type"], [(["FOLLOWER"], 9)])),
                ]
            },
        ),
        {"metric": ["reach", "views", "follows_and_unfollows"], "breakdown": ["follow_type"]},
    ),
    ("ig_profile_read", "insights", "daily"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/{IG_ID}/insights", {"data": [series_insight("reach", ("2026-11-03T08:00:00+0000", 4))]}
        ),
        {"metric": ["reach"], "daily": True, "since": "3d"},
    ),
    ("ig_profile_read", "audience"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{IG_ID}/insights", _demographics("engaged_audience_demographics")),
        {"by": ["country"], "engaged": True, "timeframe": "this_week"},
    ),
    ("ig_profile_read", "audience", "below threshold"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{IG_ID}/insights", {"data": []}),
    ),
    ("ig_post_read", "list", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            MEDIA,
            graph_page([{**ig_media(), "insights": {"data": [media_insight("1", "reach", 7)]}}]),
        ),
        {"insights": True, "since": "30d"},
    ),
    ("ig_post_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{POST}",
            {
                "media_product_type": "REELS",
                "media_type": "VIDEO",
                "insights": {"data": [media_insight(POST, "reach", 7)]},
            },
        ),
        {"post": POST},
    ),
    ("ig_story_read", "insights"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{STORY}/insights", {"data": [media_insight(STORY, "views", 3)]}),
        {"story": STORY},
    ),
    ("ig_post_read", "tagged"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/{IG_ID}/tags", {"data": [ig_media(username="fan")], "paging": {"cursors": {}}}
        )
    ),
    ("ig_post_read", "live"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{IG_ID}/live_media", {"data": [{"id": "9", "username": "x"}]})
    ),
    ("ig_hashtag_read", "search"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/ig_hashtag_search", {"data": [{"id": HASHTAG_ID}]}), {"tag": "#ranch"}
    ),
    ("ig_hashtag_read", "posts"): Sample(_hashtag, {"tag": "ranch", "recent": True, "limit": 2}),
    ("ig_hashtag_read", "searched"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{IG_ID}/recently_searched_hashtags",
            {"data": [{"id": HASHTAG_ID, "name": "ranch"}, {"id": "2"}]},
        )
    ),
    ("ig_collab_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{IG_ID}/collaboration_invites",
            {"data": [{"media_id": "1", "media_owner_username": "friend"}], "paging": {"cursors": {"after": "A"}}},
        ),
        {"limit": 1},
    ),
    ("ig_collab_write", "accept"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/{IG_ID}/collaboration_invites", {"success": True}),
        {"invite": POST},
    ),
    ("ig_collab_write", "decline"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/{IG_ID}/collaboration_invites", {"success": True}),
        {"invite": POST},
    ),
    ("ig_post_write", "like"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/{IG_ID}/likes", {"success": True}),
        {"post": POST},
    ),
    ("ig_post_write", "unlike"): Sample(
        lambda graph: graph.on("DELETE", f"{GRAPH}/{IG_ID}/likes", {"success": True}),
        {"post": POST},
    ),
    ("ig_mention_read", "get"): Sample(
        lambda graph: graph.respond("GET", f"{GRAPH}/{IG_ID}", _mention_node),
        {"link": "https://www.instagram.com/p/DfARgC_sXEI/", "from_": "@uncle_sams_donuts"},
    ),
    ("ig_mention_write", "reply"): Sample(
        lambda graph: (
            graph.respond("GET", f"{GRAPH}/{IG_ID}", _mention_node),
            graph.on("POST", f"{GRAPH}/{IG_ID}/mentions", {"id": COMMENT}),
        ),
        {"link": "DfARgC_sXEI", "text": "Thanks!", "from_": "uncle_sams_donuts", "comment": COMMENT},
    ),
    ("ig_audio_read", "search"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/ig_audio",
            {"audio": [{"audio_id": "1", "audio_type": "music", "title": "Song", "download_url": None}]},
        ),
        {"query": "song"},
    ),
    ("ig_comment_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/1/ordered_comments",
            graph_page([{"id": "5", "text": "Hi", "timestamp": "2026-11-30T11:00:00+0000"}], edge="1/ordered_comments"),
        ),
        {"post": "1", "order": "top"},
    ),
    ("ig_comment_read", "replies"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{COMMENT}/replies", graph_page([ig_comment("2", parent_id=COMMENT)])),
        {"comment": COMMENT},
    ),
    ("ig_comment_write", "create"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{POST}/comments", {"id": "3"}),
            graph.on("GET", f"{GRAPH}/3", ig_comment("3")),
        ),
        {"post": POST, "text": "Thanks!"},
    ),
    ("ig_comment_write", "reply"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{COMMENT}/replies", {"id": "4"}),
            graph.on("GET", f"{GRAPH}/4", {}, status=400),
        ),
        {"comment": COMMENT, "text": "Thank you"},
    ),
    ("ig_comment_write", "hide"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{COMMENT}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment(hidden=True)),
        ),
        {"comment": COMMENT},
    ),
    ("ig_delete", "post"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST)),
            graph.on("DELETE", f"{GRAPH}/{POST}", {"success": True, "deleted_id": POST}),
        ),
        {"id": POST, "confirm": POST},
    ),
    ("ig_delete", "post", "already_gone"): Sample(
        lambda graph: graph.respond("GET", f"{GRAPH}/{POST}", meta_error(100, "Unsupported get request.", subcode=33)),
        {"id": POST},
    ),
    ("ig_delete", "comment"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment(parent_id="17950000000000000")),
            graph.on("DELETE", f"{GRAPH}/{COMMENT}", {"success": True}),
        ),
        {"id": COMMENT, "confirm": COMMENT},
    ),
    ("ig_comment_write", "unhide"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{COMMENT}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment()),
        ),
        {"comment": COMMENT},
    ),
    ("fb_page_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{PAGE_ID}", {"id": PAGE_ID, "name": "Language Ranch", "link": None})
    ),
    ("fb_page_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{PAGE_ID}/insights",
            {"data": [fb_insight("page_media_view", {"0": 9, "1": 1}, end_time="2026-12-02T08:00:00+0000")]},
        ),
        {"metric": ["page_media_view", "page_views_total"], "breakdown": ["is_from_ads"]},
    ),
    ("fb_page_read", "audience"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{PAGE_ID}/insights",
            {"data": [fb_insight("page_follows_country", {"DE": 3}, end_time="2026-12-02T08:00:00+0000")]},
        ),
        {"by": ["country"]},
    ),
    ("fb_post_read", "list", "metric"): Sample(
        lambda graph: (
            graph.on(
                "GET",
                f"{GRAPH}/{PAGE_ID}/published_posts",
                graph_page([{**fb_post(), "insights": {"data": [fb_insight("post_clicks", 2, period="lifetime")]}}]),
            ),
            graph.on("GET", f"{GRAPH}/{PAGE_ID}/video_reels", graph_page([fb_reel()])),
        ),
        {"metric": ["post_clicks"]},
    ),
    ("fb_page_read", "insights", "daily"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{PAGE_ID}/insights",
            {"data": [fb_insight("page_follows", 42, end_time="2026-12-02T08:00:00+0000")]},
        ),
        {"metric": ["page_follows"], "daily": True, "since": "3d"},
    ),
    ("fb_post_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{FB_POST}",
            {
                "id": FB_POST,
                "status_type": "added_photos",
                "insights": {"data": [fb_insight("post_reactions_by_type_total", {"like": 3}, period="lifetime")]},
            },
        ),
        {"post": FB_POST},
    ),
    ("fb_post_read", "list"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{PAGE_ID}/published_posts", graph_page([fb_post()], after="A")),
            graph.on("GET", f"{GRAPH}/{PAGE_ID}/video_reels", graph_page([fb_reel(permalink_url=None)])),
        ),
        {"limit": 1},
    ),
    ("fb_post_read", "list", "scheduled"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{PAGE_ID}/scheduled_posts",
            graph_page([fb_post(is_published=False, scheduled_publish_time=1796000000)]),
        ),
        {"scheduled": True},
    ),
    ("fb_post_read", "get"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{FB_POST}",
            {**fb_post(), "reactions_like": {"data": [], "summary": {"total_count": 2}}},
        ),
        {"post": FB_POST},
    ),
    ("fb_comment_read", "list"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{FB_POST}/comments", graph_page([fb_comment()], after="A")),
        {"post": FB_POST, "limit": 1},
    ),
    ("fb_comment_read", "replies"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/{FB_COMMENT}/comments", graph_page([fb_comment("2_3", parent={"id": FB_COMMENT})])
        ),
        {"comment": FB_COMMENT},
    ),
    ("fb_comment_write", "create"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_POST}/comments", {"id": "2_4"}),
            graph.on("GET", f"{GRAPH}/2_4", fb_comment("2_4")),
        ),
        {"post": FB_POST, "text": "Thanks!"},
    ),
    ("fb_comment_write", "reply"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_COMMENT}/comments", {"id": "2_5"}),
            graph.on("GET", f"{GRAPH}/2_5", {}, status=400),
        ),
        {"comment": FB_COMMENT, "text": "Thank you"},
    ),
    ("fb_comment_write", "hide"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_COMMENT}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment(is_hidden=True)),
        ),
        {"comment": FB_COMMENT},
    ),
    ("fb_comment_write", "unhide"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_COMMENT}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment()),
        ),
        {"comment": FB_COMMENT},
    ),
    ("fb_delete", "comment"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment()),
            graph.on("DELETE", f"{GRAPH}/{FB_COMMENT}", {"success": True}),
        ),
        {"id": FB_COMMENT, "confirm": FB_COMMENT},
    ),
    ("fb_delete", "comment", "already gone"): Sample(
        lambda graph: graph.respond("GET", f"{GRAPH}/2_9", meta_error(100, subcode=33)),
        {"id": "2_9", "confirm": "2_9"},
    ),
    ("fb_post_write", "create"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/photos", {"id": "501", "post_id": FB_POST}),
            graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(status_type="added_photos")),
        ),
        {"media": ["https://cdn.example/photo.jpg"], "text": "Ranch day", "alt_text": ["A red barn"]},
    ),
    ("fb_post_write", "create", "read-back-failed"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/feed", {"id": FB_POST}),
            graph.on("GET", f"{GRAPH}/{FB_POST}", {}, status=500),
        ),
        {"text": "Ranch day"},
    ),
    ("fb_post_write", "update"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_POST}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(message="Edited")),
        ),
        {"post": FB_POST, "text": "Edited"},
    ),
    ("fb_post_write", "update", "read-back-failed"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_POST}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{FB_POST}", {}, status=500),
        ),
        {"post": FB_POST, "text": "Edited"},
    ),
    ("fb_delete", "post"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(is_published=False, scheduled_publish_time=1796000000)),
            graph.on("DELETE", f"{GRAPH}/{FB_POST}", {"success": True}),
        ),
        {"id": FB_POST, "confirm": FB_POST},
    ),
    ("fb_post_write", "create", "reel"): Sample(
        lambda graph: (
            graph.respond(
                "POST",
                f"{GRAPH}/{PAGE_ID}/video_reels",
                httpx.Response(200, json={"video_id": FB_VIDEO}),
                httpx.Response(200, json={"success": True}),
            ),
            graph.on("POST", f"rupload.facebook.com/video-upload/v26.0/{FB_VIDEO}", {"success": True}),
            graph.respond(
                "GET",
                f"{GRAPH}/{FB_VIDEO}",
                httpx.Response(200, json={"status": {"video_status": "ready"}}),
                httpx.Response(200, json=fb_reel(FB_VIDEO)),
            ),
        ),
        {"media": ["https://cdn.example/clip.mp4"], "reel": True, "title": "Day one", "ai_generated": True},
    ),
    ("fb_story_read", "list"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{PAGE_ID}/stories", graph_page([fb_story()], after="A")),
        {"limit": 1},
    ),
    ("fb_story_write", "create"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/photos", {"id": "501"}),
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/photo_stories", {"success": True, "post_id": FB_STORY}),
            graph.on("GET", f"{GRAPH}/{PAGE_ID}/stories", graph_page([])),
        ),
        {"media": "https://cdn.example/photo.jpg"},
    ),
    ("fb_delete", "story"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{PAGE_ID}/stories", graph_page([fb_story()])),
            graph.on("GET", f"{GRAPH}/{FB_VIDEO}", fb_reel(FB_VIDEO)),
            graph.on("DELETE", f"{GRAPH}/{FB_VIDEO}", {"success": True}),
        ),
        {"id": FB_STORY, "confirm": FB_STORY},
    ),
    ("ig_post_write", "create"): Sample(
        lambda graph: _published(graph, ig_media(POST, caption="Ranch day")),
        {"media": ["https://cdn.example/photo.jpg"], "caption": "Ranch day", "ai_generated": True},
    ),
    ("ig_post_write", "create", "read-back-failed"): Sample(
        lambda graph: _published(graph, None),
        {"media": ["https://cdn.example/photo.jpg"]},
    ),
    ("ig_dm_read", "list"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/me/conversations", {"data": [_conversation(IG_CONVERSATION)]}),
        {"waiting": True, "since": "2026-01-01"},
    ),
    ("ig_dm_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", _conversation(IG_CONVERSATION, more=True)),
        {"conversation": IG_CONVERSATION},
    ),
    ("ig_dm_write", "send"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", _conversation(IG_CONVERSATION)),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9", "message_id": "m_9"}),
        ),
        {"target": IG_CONVERSATION, "text": "Hello", "media": ["https://cdn.example/photo.jpg"]},
    ),
    ("ig_comment_write", "dm"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9", "message_id": "m_9"}),
        {"comment": COMMENT, "text": "Sent you the link"},
    ),
    ("ig_comment_write", "dm", "already replied"): Sample(
        lambda graph: graph.respond("POST", f"{GRAPH}/me/messages", meta_error(10900, "Activity already replied to")),
        {"comment": COMMENT, "text": "Again"},
    ),
    ("fb_dm_read", "list"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/me/conversations", {"data": [_conversation(FB_CONVERSATION, unread_count=1)]}
        ),
        {"unread": True},
    ),
    ("fb_dm_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{FB_CONVERSATION}", _conversation(FB_CONVERSATION)),
        {"conversation": FB_CONVERSATION},
    ),
    ("ig_dm_write", "send", "reply as a human agent"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9", "message_id": "m_9"}),
        {"target": "9", "text": "Sorry for the wait", "reply_to": "m_1", "human_agent": True},
    ),
    ("ig_dm_write", "react"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/m_1", {"id": "m_1", "from": {"username": "visitor", "id": "9"}}),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        ),
        {"message": "m_1"},
    ),
    ("ig_dm_write", "unreact"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/m_1", {"id": "m_1", "from": {"username": "visitor", "id": "9"}}),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        ),
        {"message": "m_1"},
    ),
    ("ig_dm_write", "seen"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{IG_CONVERSATION}", _conversation(IG_CONVERSATION)),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        ),
        {"target": IG_CONVERSATION},
    ),
    ("ig_dm_write", "block"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True}),
        {"target": "9"},
    ),
    ("ig_dm_write", "unblock"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True}),
        {"target": "9"},
    ),
    ("ig_dm_write", "spam"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": "true"}),
        {"target": "9"},
    ),
    ("fb_dm_write", "send"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9", "message_id": "m_9"}),
        {"target": "9", "text": "Hello"},
    ),
    ("fb_dm_write", "react"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/m_1", {"id": "m_1", "from": {"name": "Ann Visitor", "id": "9"}}),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        ),
        {"message": "m_1", "reaction": "😍"},
    ),
    ("fb_dm_write", "unreact"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/m_1", {"id": "m_1", "from": {"name": "Ann Visitor", "id": "9"}}),
            graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        ),
        {"message": "m_1"},
    ),
    ("fb_dm_write", "seen"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9"}),
        {"target": "9"},
    ),
    ("fb_dm_write", "block"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True}),
        {"target": "9"},
    ),
    ("fb_dm_write", "unblock"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True}),
        {"target": "9"},
    ),
    ("fb_dm_write", "spam"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/moderate_conversations", {"success": True}),
        {"target": "9"},
    ),
    ("fb_comment_write", "dm"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/me/messages", {"recipient_id": "9", "message_id": "m_9"}),
        {"comment": FB_COMMENT, "text": "Check your inbox"},
    ),
    ("fb_post_write", "like"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/{FB_POST}/likes", {"success": True}), {"post": FB_POST}
    ),
    ("fb_post_write", "unlike"): Sample(
        lambda graph: graph.on("DELETE", f"{GRAPH}/{FB_POST}/likes", {"success": True}), {"post": FB_POST}
    ),
    ("fb_post_write", "create", "link extras"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/feed", {"id": FB_POST}),
            graph.on("GET", f"{GRAPH}/{FB_POST}", fb_post(status_type="shared_story")),
        ),
        {"link": "https://x.example", "button": "LEARN_MORE", "place": "1", "link_title": "X"},
    ),
    ("fb_post_read", "tagged"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{PAGE_ID}/tagged",
            graph_page([{"id": "9_1", "message": "Hi", "from": {"id": "9", "name": "Visitor"}}]),
        )
    ),
    ("fb_comment_write", "like"): Sample(
        lambda graph: graph.on("POST", f"{GRAPH}/{FB_COMMENT}/likes", {"success": True}), {"comment": FB_COMMENT}
    ),
    ("fb_comment_write", "unlike"): Sample(
        lambda graph: graph.on("DELETE", f"{GRAPH}/{FB_COMMENT}/likes", {"success": True}), {"comment": FB_COMMENT}
    ),
    ("fb_comment_write", "update"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{FB_COMMENT}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment(message="Edited")),
        ),
        {"comment": FB_COMMENT, "text": "Edited"},
    ),
    ("fb_comment_write", "block"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment()),
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/blocked", {"9000000000000001": True}),
        ),
        {"comment": FB_COMMENT},
    ),
    ("fb_page_read", "settings"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/{PAGE_ID}/settings", {"data": [{"setting": "USERS_CAN_MESSAGE", "value": True}]}
        )
    ),
    ("fb_page_read", "blocked"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/{PAGE_ID}/blocked", graph_page([{"id": "9", "name": "Visitor"}]))
    ),
    ("fb_page_write", "update"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}", {"success": True}),
            graph.on(
                "GET",
                f"{GRAPH}/{PAGE_ID}",
                {"id": PAGE_ID, "about": "Hi", "emails": ["a@b.example"], "hours": {"mon_1_open": "09:00"}},
            ),
        ),
        {"about": "Hi", "email": ["a@b.example"], "hours": '{"mon_1_open": "09:00"}'},
    ),
    ("fb_page_write", "update", "read-back-failed"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{PAGE_ID}", {}, status=400),
        ),
        {"website": "x.example"},
    ),
    ("fb_page_write", "settings set"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{PAGE_ID}/settings", {"success": True}),
            graph.on(
                "GET", f"{GRAPH}/{PAGE_ID}/settings", {"data": [{"setting": "USERS_CAN_MESSAGE", "value": False}]}
            ),
        ),
        {"name": "USERS_CAN_MESSAGE", "value": "false"},
    ),
    ("fb_page_write", "unblock"): Sample(
        lambda graph: graph.on("DELETE", f"{GRAPH}/{PAGE_ID}/blocked", {"success": True}), {"user": "9"}
    ),
    ("fb_lead_read", "forms"): Sample(
        lambda graph: graph.on(
            "GET", f"{GRAPH}/{PAGE_ID}/leadgen_forms", graph_page([{"id": "13", "name": "Camp"}], after="A")
        ),
        {"limit": 1},
    ),
    ("fb_lead_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/13/leads",
            graph_page([{"id": "14", "field_data": [{"name": "email", "values": ["a@b.example"]}]}]),
        ),
        {"form": "13", "since": "3d"},
    ),
    ("fb_lead_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{GRAPH}/14", {"id": "14", "created_time": "2026-12-01T09:00:00+0000"}),
        {"lead": "14"},
    ),
    ("threads_profile_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{THREADS}/{TH_ID}", {"id": TH_ID, "username": "language_ranch"})
    ),
    ("threads_post_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/threads",
            graph_page([th_post(), th_post("2", "B", media_type="REPOST_FACADE")], after="A", edge=f"{TH_ID}/threads"),
        ),
        {"limit": 2},
    ),
    ("threads_post_read", "list", "ghost"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/ghost_posts",
            graph_page(
                [th_post(ghost_post_status="ACTIVE", ghost_post_expiration_timestamp="2026-12-02T10:00:00+0000")],
                edge=f"{TH_ID}/ghost_posts",
            ),
        ),
        {"ghost": True},
    ),
    ("threads_post_read", "search"): Sample(
        lambda graph: graph.on("GET", f"{THREADS}/keyword_search", graph_page([th_post()], edge="keyword_search")),
        {"query": "ranch", "recent": True, "type": "text"},
    ),
    ("threads_post_read", "search", "history"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}",
            {"id": TH_ID, "recently_searched_keywords": [{"query": "ranch", "timestamp": 1796000000}]},
        ),
        {"history": True},
    ),
    ("threads_post_write", "repost"): Sample(
        lambda graph: (
            graph.on("POST", f"{THREADS}/{TH_POST}/repost", {"id": "18000000000000555"}),
            graph.on(
                "GET",
                f"{THREADS}/18000000000000555",
                th_post("18000000000000555", media_type="REPOST_FACADE", reposted_post={"id": TH_POST}),
            ),
        ),
        {"post": TH_POST},
    ),
    ("threads_post_write", "unrepost"): Sample(
        lambda graph: (
            graph.on(
                "GET",
                f"{THREADS}/{TH_ID}/threads",
                graph_page(
                    [th_post("18000000000000555", media_type="REPOST_FACADE", reposted_post={"id": TH_POST})],
                    edge=f"{TH_ID}/threads",
                ),
            ),
            graph.on("DELETE", f"{THREADS}/18000000000000555", {"success": True}),
        ),
        {"post": TH_POST},
    ),
    ("threads_post_write", "unrepost", "none"): Sample(
        lambda graph: graph.on("GET", f"{THREADS}/{TH_ID}/threads", graph_page([], edge=f"{TH_ID}/threads")),
        {"post": TH_POST},
    ),
    ("threads_profile_read", "get", "discovery"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/profile_lookup",
            {"username": "threads", "name": "Threads", "biography": "Say more.", "follower_count": 1200},
        ),
        {"user": "@threads"},
    ),
    ("threads_profile_read", "follow"): Sample(lambda graph: None, {"user": "@threads"}),
    ("threads_mention_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/mentions",
            graph_page([th_post(username="tester")], after="A", edge=f"{TH_ID}/mentions"),
        ),
        {"limit": 1},
    ),
    ("threads_reply_read", "pending"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_POST}/pending_replies",
            graph_page([th_reply(reply_approval_status="pending")], edge=f"{TH_POST}/pending_replies"),
        ),
        {"post": TH_POST},
    ),
    ("threads_reply_write", "approve"): Sample(
        lambda graph: (
            graph.on("POST", f"{THREADS}/{TH_REPLY}/manage_pending_reply", {"success": True}),
            graph.on("GET", f"{THREADS}/{TH_REPLY}", th_reply(TH_REPLY)),
        ),
        {"reply": TH_REPLY},
    ),
    ("threads_reply_write", "ignore"): Sample(
        lambda graph: (
            graph.on("POST", f"{THREADS}/{TH_REPLY}/manage_pending_reply", {"success": True}),
            graph.on("GET", f"{THREADS}/{TH_REPLY}", {}, status=500),
        ),
        {"reply": TH_REPLY},
    ),
    ("threads_post_read", "get"): Sample(
        lambda graph: graph.on("GET", f"{THREADS}/{TH_POST}", th_post(TH_POST, media_type="CAROUSEL_ALBUM")),
        {"post": TH_POST},
    ),
    ("threads_profile_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/threads_insights",
            {
                "data": [
                    fb_insight("views", 4, end_time="2026-12-01T08:00:00+0000"),
                    {"name": "likes", "period": "day", "total_value": {"value": 2}},
                    {"name": "clicks", "period": "day", "link_total_values": [{"value": 1, "link_url": "https://x"}]},
                ]
            },
        ),
        {"daily": True},
    ),
    ("threads_profile_read", "audience"): Sample(
        lambda graph: graph.on("GET", f"{THREADS}/{TH_ID}/threads_insights", _demographics("follower_demographics")),
        {"by": ["age"]},
    ),
    ("threads_profile_read", "audience", "below threshold"): Sample(
        lambda graph: graph.respond(
            "GET", f"{THREADS}/{TH_ID}/threads_insights", meta_error(801, "Invalid parameter", subcode=4279032)
        ),
    ),
    ("threads_post_read", "list", "insights"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/threads",
            graph_page(
                [{**th_post(), "insights": {"data": [fb_insight("views", 9, period="lifetime")]}}],
                edge=f"{TH_ID}/threads",
            ),
        ),
        {"metric": ["views"]},
    ),
    ("threads_post_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET", f"{THREADS}/{TH_POST}/insights", {"data": [fb_insight("likes", 3, period="lifetime")]}
        ),
        {"post": TH_POST},
    ),
    ("threads_reply_read", "insights"): Sample(
        lambda graph: graph.on(
            "GET", f"{THREADS}/{TH_REPLY}/insights", {"data": [fb_insight("views", 5, period="lifetime")]}
        ),
        {"reply": TH_REPLY, "metric": ["views"]},
    ),
    ("threads_post_read", "quota"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_ID}/threads_publishing_limit",
            {"data": [{"quota_usage": 2, "config": {"quota_total": 250, "quota_duration": 86400}}]},
        )
    ),
    ("threads_post_write", "create"): Sample(
        lambda graph: _threads_published(graph, th_post(TH_POST, media_type="IMAGE")),
        {"media": ["https://cdn.example/photo.jpg"], "text": "Ranch day", "alt_text": ["A horse"]},
    ),
    ("threads_post_write", "create", "read-back-failed"): Sample(
        lambda graph: _threads_published(graph, None), {"text": "Ranch day", "who_can_reply": "followers"}
    ),
    ("threads_delete", "post"): Sample(
        lambda graph: (
            graph.on("GET", f"{THREADS}/{TH_POST}", th_post(TH_POST)),
            graph.on("DELETE", f"{THREADS}/{TH_POST}", {"success": True, "deleted_id": TH_POST}),
        ),
        {"id": TH_POST, "confirm": TH_POST},
    ),
    ("threads_reply_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{THREADS}/{TH_POST}/conversation",
            graph_page([th_reply(), th_reply("2", "B", replied_to={"id": TH_REPLY})], edge=f"{TH_POST}/conversation"),
        ),
        {"target": TH_POST, "all": True},
    ),
    ("threads_reply_write", "create"): Sample(
        lambda graph: _threads_published(graph, th_reply(TH_POST, media_type="IMAGE", is_reply_owned_by_me=True)),
        {"target": TH_REPLY, "media": ["https://cdn.example/photo.jpg"], "text": "Thanks!"},
    ),
    ("threads_reply_write", "create", "read-back-failed"): Sample(
        lambda graph: _threads_published(graph, None), {"target": TH_REPLY, "text": "Thanks!"}
    ),
    ("threads_reply_write", "hide"): Sample(
        lambda graph: (
            graph.on("POST", f"{THREADS}/{TH_REPLY}/manage_reply", {"success": True}),
            graph.on("GET", f"{THREADS}/{TH_REPLY}", th_reply(TH_REPLY, hide_status="HIDDEN")),
        ),
        {"reply": TH_REPLY},
    ),
    ("threads_reply_write", "unhide"): Sample(
        lambda graph: (
            graph.on("POST", f"{THREADS}/{TH_REPLY}/manage_reply", {"success": True}),
            graph.on("GET", f"{THREADS}/{TH_REPLY}", {}, status=500),
        ),
        {"reply": TH_REPLY},
    ),
    ("threads_delete", "reply"): Sample(
        lambda graph: (
            graph.on("GET", f"{THREADS}/{TH_REPLY}", th_reply(TH_REPLY, is_reply_owned_by_me=True)),
            graph.on("DELETE", f"{THREADS}/{TH_REPLY}", {"success": True, "deleted_id": TH_REPLY}),
        ),
        {"id": TH_REPLY, "confirm": TH_REPLY},
    ),
    ("ig_post_write", "create", "reel"): Sample(
        lambda graph: _published(graph, ig_media(POST, media_type="VIDEO", media_product_type="REELS")),
        {"media": ["https://cdn.example/clip.mp4"], "cover": "https://cdn.example/cover.jpg", "no_feed": True},
    ),
    ("ig_post_write", "create", "extras"): Sample(
        lambda graph: _published(graph, ig_media(POST, media_type="VIDEO", media_product_type="REELS")),
        {
            "media": ["https://cdn.example/clip.mp4"],
            "caption": "Which?",
            "collaborator": ["@friend"],
            "tag": ["@rider:0.2,0.3"],
            "location": "110843418940484",
            "audio": "587784541076604",
            "trial": "auto",
            "poll": "A|B",
        },
    ),
    ("ig_post_write", "create", "carousel"): Sample(
        lambda graph: _published(graph, ig_media(POST, media_type="CAROUSEL_ALBUM")),
        {"media": ["https://cdn.example/photo.jpg", "https://cdn.example/clip.mp4"]},
    ),
    ("ig_post_write", "update"): Sample(
        lambda graph: (
            graph.on("POST", f"{GRAPH}/{POST}", {"success": True}),
            graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, is_comment_enabled=False)),
        ),
        {"post": POST, "comments": "off"},
    ),
    ("ig_post_read", "quota"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{IG_ID}/content_publishing_limit",
            {"data": [{"quota_usage": 3, "config": {"quota_total": 50, "quota_duration": 86400}}]},
        ),
    ),
    ("ig_story_read", "list"): Sample(
        lambda graph: graph.on(
            "GET",
            f"{GRAPH}/{IG_ID}/stories",
            graph_page([ig_story(STORY), ig_story("2", media_type="VIDEO")], after="A", edge=f"{IG_ID}/stories"),
        ),
        {"limit": 2},
    ),
    ("ig_story_write", "create"): Sample(
        lambda graph: _published(graph, ig_story(POST)),
        {"media": "https://cdn.example/photo.jpg"},
    ),
    ("ig_delete", "story"): Sample(
        lambda graph: (
            graph.on("GET", f"{GRAPH}/{STORY}", ig_story(STORY)),
            graph.on("DELETE", f"{GRAPH}/{STORY}", {"success": True, "deleted_id": STORY}),
        ),
        {"id": STORY, "confirm": STORY},
    ),
}


def _conversation(conversation_id: str, *, more: bool = False, **extra) -> dict:
    """A conversation with a message of each sort the schema has to carry, newest first."""
    them = {"username": "visitor", "name": "Visitor", "id": "9"}
    messages: dict = {
        "data": [
            {"id": "m_3", "created_time": "2026-12-01T10:00:00+0000", "from": them, "is_unsupported": True},
            {
                "id": "m_2",
                "created_time": "2026-12-01T09:30:00+0000",
                "from": them,
                "message": "Look",
                "attachments": {"data": [{"id": "a", "mime_type": "audio/mpeg", "file_url": "https://cdn.example/a"}]},
                "reactions": {"data": [{"reaction": "love", "users": [{"id": IG_ID}]}]},
                "reply_to": {"mid": "m_1"},
                "story": {"reply_to": {"link": "https://instagram.com/stories/x/1", "id": "1"}},
            },
            {"id": "m_1", "created_time": "2026-12-01T09:00:00+0000", "from": {"id": IG_ID}, "message": "Hi"},
        ]
    }
    if more:
        messages["paging"] = {"next": f"https://graph.facebook.com/v26.0/{conversation_id}/messages?after=X"}
    return {
        "id": conversation_id,
        "updated_time": "2026-12-01T10:00:00+0000",
        "participants": {"data": [them, {"id": IG_ID}]},
        "messages": messages,
        **extra,
    }


def _mention_node(request: httpx.Request) -> httpx.Response:
    """GET /{ig-user-id}: the author's posts through business discovery, or the mentioned post."""
    if request.url.params["fields"].startswith("mentioned_media"):
        comment = ig_comment(COMMENT)
        mention = {**ig_media(POST, username="uncle_sams_donuts"), "comments": {"data": [comment]}}
        for key in ("permalink", "shortcode", "is_comment_enabled", "media_product_type"):
            mention.pop(key)
        return httpx.Response(200, json={"mentioned_media": mention, "id": IG_ID})
    media = {"data": [{"id": POST, "permalink": "https://www.instagram.com/p/DfARgC_sXEI/"}], "paging": {}}
    return httpx.Response(200, json={"business_discovery": {"media": media}, "id": IG_ID})


def _demographics(name: str) -> dict:
    """A demographics answer: one breakdown of a `total_value` entry (Instagram and Threads)."""
    return {"data": [account_insight(name, 0, (["country"], [(["DE"], 9), (["US"], 4)]))]}


def _threads_published(graph: FakeGraph, post: dict | None) -> None:
    graph.on("POST", f"{THREADS}/{TH_ID}/threads", {"id": "TC1"})
    graph.on("GET", f"{THREADS}/TC1", {"status": "FINISHED"})
    graph.on("POST", f"{THREADS}/{TH_ID}/threads_publish", {"id": TH_POST})
    graph.on("GET", f"{THREADS}/{TH_POST}", post or {}, status=200 if post else 500)


def _published(graph: FakeGraph, post: dict | None) -> None:
    graph.on("POST", MEDIA, {"id": "C1"})
    graph.on("GET", f"{GRAPH}/C1", {"status_code": "FINISHED"})
    graph.on("POST", f"{MEDIA}_publish", {"id": POST})
    graph.on("GET", f"{GRAPH}/{POST}", post or {}, status=200 if post else 500)
