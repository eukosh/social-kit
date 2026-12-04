"""FakeGraph and on-disk fixtures: logins, defaults and app credentials as skit stores them."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

Answer = httpx.Response | BaseException | Callable[[httpx.Request], httpx.Response]
IG_ID = "17841400000000001"
PAGE_ID = "100000000000001"
USER_TOKEN = "user-token"
PAGE_TOKEN = "page-token"
APP_SECRET = "app-secret"


@dataclass
class FakeGraph:
    """Answers Graph calls from responses keyed by (method, host, path) and records every request.

    A key holding several responses answers them in turn, repeating the last; an exception is raised, and
    a function is called with the request for the response.
    """

    responses: dict[tuple[str, str, str], list[Answer]] = field(default_factory=dict)
    calls: list[httpx.Request] = field(default_factory=list)

    def on(self, method: str, url: str, json_body: dict | None = None, *, status: int = 200, headers=None) -> None:
        """`url` is host plus path, e.g. "graph.facebook.com/v26.0/123"."""
        self.respond(method, url, httpx.Response(status, json=json_body or {}, headers=headers))

    def pages(self, method: str, url: str, *bodies: dict) -> None:
        """Answer successive calls with `bodies`, e.g. the pages of a listing."""
        self.respond(method, url, *(httpx.Response(200, json=body) for body in bodies))

    def respond(self, method: str, url: str, *responses: Answer) -> None:
        host, _, path = url.partition("/")
        self.responses[(method, host, f"/{path}")] = list(responses)

    def error(self, method: str, url: str, *, code: int, message: str = "Meta says no.", subcode=None, status=400):
        self.respond(method, url, meta_error(code, message, subcode=subcode, status=status))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, request.url.host, request.url.path)
        if key not in self.responses:
            return httpx.Response(404, json={"error": {"message": f"FakeGraph has no {key}", "code": 803}})
        queued = self.responses[key]
        response = queued.pop(0) if len(queued) > 1 else queued[0]
        if isinstance(response, BaseException):
            raise response
        return response if isinstance(response, httpx.Response) else response(request)

    @property
    def params(self) -> dict[str, str]:
        """Query parameters of the last call."""
        return dict(self.calls[-1].url.params)


def meta_error(
    code: int, message: str = "Meta says no.", *, subcode=None, status: int = 400, headers=None, **extra
) -> httpx.Response:
    """An error response as Graph sends it."""
    body = {"message": message, "type": "OAuthException", "code": code, "fbtrace_id": "trace", **extra}
    if subcode is not None:
        body["error_subcode"] = subcode
    return httpx.Response(status, json={"error": body}, headers=headers)


def write_app(config_dir: Path, **meta) -> None:
    write_json(config_dir / "app.json", {"meta": {"app_id": "1", "app_secret": APP_SECRET, **meta}})


def write_login(config_dir: Path, *assets: dict, login_id: str = "facebook-1", **overrides) -> None:
    """A Facebook login exposing `assets` (default: one Page with its linked Instagram account)."""
    login = {
        "kind": "oauth",
        "app_id": "1",
        "user_id": login_id.rpartition("-")[2],
        "token": USER_TOKEN,
        "issued_at": 1793103247,
        "expires_at": 0,
        "data_access_expires_at": 1800879246,
        "scopes": ["instagram_basic", "pages_show_list"],
        "assets": list(assets) or [page(), instagram()],
        **overrides,
    }
    write_json(config_dir / "logins" / f"{login_id}.json", login)


def page(page_id: str = PAGE_ID, name: str = "Language Ranch", username: str = "languageranch") -> dict:
    return {"platform": "facebook", "id": page_id, "name": name, "username": username, "token": PAGE_TOKEN}


def instagram(
    ig_id: str = IG_ID, username: str = "language_ranch", name: str = "Language Ranch", via: str = PAGE_ID
) -> dict:
    return {
        "platform": "instagram",
        "id": ig_id,
        "username": username,
        "name": name,
        "via": via,
    }


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def ig_user(**overrides) -> dict:
    """Instagram profile as Graph returns it."""
    return {
        "id": IG_ID,
        "username": "language_ranch",
        "name": "Language Ranch",
        "biography": "Learn languages on the ranch.",
        "website": "https://languageranch.example",
        "profile_picture_url": "https://scontent.example/pic.jpg",
        "followers_count": 120,
        "follows_count": 15,
        "media_count": 42,
        **overrides,
    }


def ig_media(media_id: str = "17900000000000001", shortcode: str = "DA1bC2dE3fG", **overrides) -> dict:
    """One Instagram post as Graph returns it: a photo on the grid unless overridden."""
    return {
        "id": media_id,
        "caption": "Ranch day",
        "media_type": "IMAGE",
        "media_product_type": "FEED",
        "media_url": "https://scontent.example/1.jpg",
        "permalink": f"https://www.instagram.com/p/{shortcode}/",
        "shortcode": shortcode,
        "timestamp": "2026-11-30T10:00:00+0000",
        "like_count": 7,
        "comments_count": 2,
        "is_comment_enabled": True,
        **overrides,
    }


def ig_story(story_id: str = "17900000000000077", **overrides) -> dict:
    """One Instagram story as Graph returns it: a photo unless overridden."""
    return {
        "id": story_id,
        "media_type": "IMAGE",
        "media_product_type": "STORY",
        "media_url": f"https://scontent.example/{story_id}.jpg",
        "permalink": f"https://www.instagram.com/stories/language_ranch/{story_id}/",
        "timestamp": "2026-12-01T08:00:00+0000",
        **overrides,
    }


def graph_page(items: list[dict], after: str | None = None, *, edge: str = f"{IG_ID}/media") -> dict:
    """One page of a Graph edge; with `after`, Meta says there is more (`paging.next`)."""
    paging: dict = {"cursors": {"before": "QVFIUbefore", "after": after or "QVFIUlast"}}
    if after:
        paging["next"] = f"https://graph.facebook.com/v26.0/{edge}?access_token=t&limit=25&fields=id&after={after}"
    return {"data": items, "paging": paging}


def account_insight(name: str, value: int, *breakdowns: tuple[list[str], list[tuple[list[str], int]]]) -> dict:
    """One `metric_type=total_value` entry of `/{ig-user-id}/insights`; each breakdown is (keys, [(values, n)])."""
    total: dict = {"value": value}
    if breakdowns:
        total["breakdowns"] = [
            {
                "dimension_keys": keys,
                "results": [{"dimension_values": values, "value": count} for values, count in rows],
            }
            for keys, rows in breakdowns
        ]
    return {
        "name": name,
        "period": "day",
        "title": name.title(),
        "description": f"About {name}.",
        "total_value": total,
        "id": f"{IG_ID}/insights/{name}/day",
    }


def series_insight(name: str, *points: tuple[str, int]) -> dict:
    """One `metric_type=time_series` entry: (end_time, value) per day."""
    return {
        "name": name,
        "period": "day",
        "title": name.title(),
        "description": f"About {name}.",
        "values": [{"value": value, "end_time": end_time} for end_time, value in points],
        "id": f"{IG_ID}/insights/{name}/day",
    }


def media_insight(media_id: str, name: str, value: int) -> dict:
    """One lifetime entry of a post's or story's insights."""
    return {
        "name": name,
        "period": "lifetime",
        "values": [{"value": value}],
        "title": name.title(),
        "description": f"About {name}.",
        "id": f"{media_id}/insights/{name}/lifetime",
    }


def fb_insight(name: str, value, *, period: str = "day", end_time: str | None = None) -> dict:
    """One insights entry with a `values` list, as Facebook (and Threads for lifetime and daily metrics) gives it."""
    point = {"value": value} if end_time is None else {"value": value, "end_time": end_time}
    return {"name": name, "period": period, "values": [point], "title": name.title(), "id": f"x/insights/{name}"}


def ig_comment(comment_id: str = "17950000000000001", **overrides) -> dict:
    """One Instagram comment as Graph returns it, on the default post."""
    return {
        "id": comment_id,
        "text": "Love it",
        "timestamp": "2026-12-01T09:00:00+0000",
        "username": "visitor",
        "from": {"id": "9000000000000001", "username": "visitor"},
        "hidden": False,
        "like_count": 1,
        "media": {"id": "17900000000000001", "permalink": "https://www.instagram.com/p/DA1bC2dE3fG/"},
        **overrides,
    }


FB_POST = f"{PAGE_ID}_200000000000001"


def fb_post(post_id: str = FB_POST, created: str = "2026-11-30T10:00:00+0000", **overrides) -> dict:
    """One Page post as Graph returns it: a text post unless overridden."""
    return {
        "id": post_id,
        "message": "Ranch day",
        "created_time": created,
        "permalink_url": f"https://www.facebook.com/{PAGE_ID}/posts/{post_id.rpartition('_')[2]}",
        "status_type": "mobile_status_update",
        "is_published": True,
        **overrides,
    }


def fb_reel(video_id: str = "300000000000001", created: str = "2026-11-29T10:00:00+0000", **overrides) -> dict:
    """One Page reel as `video_reels` returns it: a video node."""
    return {
        "id": video_id,
        "description": "Reel day",
        "created_time": created,
        "permalink_url": f"/reel/{video_id}/",
        "picture": "https://scontent.example/reel.jpg",
        "length": 12.5,
        **overrides,
    }


FB_VIDEO = "300000000000009"
FB_STORY = f"{PAGE_ID}_700000000000001"


def fb_story(post_id: str = FB_STORY, media_id: str = FB_VIDEO, media_type: str = "video", **overrides) -> dict:
    """One Page story as the stories edge returns it."""
    return {
        "post_id": post_id,
        "status": "PUBLISHED",
        "creation_time": "1796000000",
        "media_type": media_type,
        "media_id": media_id,
        "url": f"https://www.facebook.com/stories/{PAGE_ID}/{post_id}/",
        **overrides,
    }


FB_COMMENT = "200000000000001_400000000000001"


def fb_comment(comment_id: str = FB_COMMENT, **overrides) -> dict:
    """One comment on a Page post as Graph returns it."""
    return {
        "id": comment_id,
        "message": "Love it",
        "created_time": "2026-12-01T09:00:00+0000",
        "from": {"id": "9000000000000001", "name": "Visitor"},
        "is_hidden": False,
        "like_count": 1,
        "comment_count": 0,
        "permalink_url": f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001?comment_id=400000000000001",
        **overrides,
    }


TH_ID = "25000000000001"
TH_TOKEN = "THAAtoken"
TH_SCOPES = ["threads_basic", "threads_content_publish", "threads_delete", "threads_manage_replies"]


def write_threads_login(config_dir: Path, *, scopes: list[str] | None = None) -> None:
    """A fresh Threads login (no refresh due), and the Threads app credentials its calls are signed with."""
    write_app(config_dir, threads_app_id="9", threads_app_secret="th-secret")
    issued = int(time.time())
    write_json(
        config_dir / "logins" / f"threads-{TH_ID}.json",
        {
            "kind": "threads",
            "app_id": "9",
            "user_id": TH_ID,
            "username": "language_ranch",
            "token": TH_TOKEN,
            "issued_at": issued,
            "expires_at": issued + 60 * 86400,
            "data_access_expires_at": 0,
            "scopes": TH_SCOPES if scopes is None else scopes,
            "assets": [{"platform": "threads", "id": TH_ID, "username": "language_ranch", "token": TH_TOKEN}],
        },
    )


def th_post(post_id: str = "18000000000000001", shortcode: str = "DTh1bC2dE3f", **overrides) -> dict:
    """One Threads post as Graph returns it: a text post unless overridden."""
    return {
        "id": post_id,
        "media_product_type": "THREADS",
        "media_type": "TEXT_POST",
        "permalink": f"https://www.threads.com/@language_ranch/post/{shortcode}",
        "shortcode": shortcode,
        "text": "Ranch day",
        "timestamp": "2026-11-30T10:00:00+0000",
        "username": "language_ranch",
        "is_quote_post": False,
        **overrides,
    }


def th_reply(reply_id: str = "18000000000000101", shortcode: str = "DTr1pL2yA3b", **overrides) -> dict:
    """One Threads reply as Graph returns it: someone's text reply to your post unless overridden."""
    return th_post(
        reply_id,
        shortcode,
        **{
            "permalink": f"https://www.threads.com/@justadev.show/post/{shortcode}",
            "text": "Love the ranch",
            "username": "justadev.show",
            "is_reply": True,
            "is_reply_owned_by_me": False,
            "root_post": {"id": "18000000000000009"},
            "replied_to": {"id": "18000000000000009"},
            "hide_status": "NOT_HUSHED",
            "has_replies": False,
            **overrides,
        },
    )
