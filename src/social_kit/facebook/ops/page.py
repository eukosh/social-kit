import json
import re
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from ...core import assets, audience, insights, pages
from ...core import media as media_slot
from ...core.audience import Audience, By
from ...core.errors import Forbidden, InvalidRequest, SkitError
from ...core.insights import Insights, Point, unix
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import insights as meta_insights
from ...meta.pages import edge
from .. import PLATFORM, blocking, graph
from .. import insights as fb_insights
from ..models import Block, Blocked, Page, Setting, SettingChanged, Settings, WrittenPage
from .post import upload_photo

FIELDS = "id,name,username,about,category,followers_count,link"
UPDATE_FIELDS = f"{FIELDS},description,website,phone,emails,hours,picture{{url}},cover{{source}}"
UPDATE_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_metadata")
PAGE_CAP = 100
BLOCK_SCOPES = ("pages_read_engagement", "pages_manage_metadata")
SETTINGS_SCOPES = ("pages_read_engagement", "pages_manage_metadata")
SETTING = re.compile(r"[A-Z][A-Z0-9_]*")


@operation(
    platform=PLATFORM, noun="page", verb="get", safety="read", scopes=("pages_show_list", "pages_read_engagement")
)
def get_page() -> Page:
    """Your Page: name, about, category, followers and link."""
    asset = assets.current()
    data = graph.get(f"/{asset.id}", fields=FIELDS)
    url = data.get("link") or f"https://www.facebook.com/{asset.id}"
    return Page.model_validate({**data, "url": url, "asset": ActingAsset.of(asset)})


@operation(platform=PLATFORM, noun="page", verb="update", safety="write", pacing="publish", scopes=UPDATE_SCOPES)
def update_page(
    *,
    about: str | None = None,
    description: str | None = None,
    website: str | None = None,
    phone: str | None = None,
    email: list[str] | None = None,
    hours: str | None = None,
    picture: str | None = None,
    cover: str | None = None,
) -> WrittenPage:
    """Edit your Page's details, profile picture or cover photo; what you leave out stays as it is.

    Needs full control of the Page (Meta's MANAGE task), which a system user's Page token lacks.

    Args:
        about: The short description.
        description: The long description.
        website: The Page's website.
        phone: The Page's phone number.
        email: The Page's email address; repeat for several. Replaces the ones set.
        hours: Opening hours as a JSON object in Meta's keys, e.g. {"mon_1_open": "09:00", "mon_1_close": "17:00"}.
        picture: A new profile picture: a local image file, or a public URL starting with http:// or https://.
        cover: A new cover photo, in the same forms as picture.
    """
    asset = assets.current()
    fields = _given(
        about=about,
        description=description,
        website=website,
        phone=phone,
        emails=json.dumps(email) if email else None,
        hours=_hours(hours),
    )
    images = {name: media_slot.item(value) for name, value in (("picture", picture), ("cover", cover)) if value}
    if not fields and not images:
        raise InvalidRequest(
            "Give at least one thing to change: about, description, website, phone, email, hours, picture or cover."
        )
    if any(item.kind != "image" for item in images.values()):
        raise InvalidRequest("picture and cover take an image (JPEG or PNG), not a video.")
    with _manage_task():
        uploaded = {name: str(upload_photo(asset.id, item, published="false")["id"]) for name, item in images.items()}
        if "cover" in uploaded:
            fields["cover"] = uploaded["cover"]
        if fields:
            graph.post(f"/{asset.id}", **fields)
        if "picture" in uploaded:
            graph.post(f"/{asset.id}/picture", photo=uploaded["picture"])
    try:
        data = graph.get(f"/{asset.id}", fields=UPDATE_FIELDS)
    except SkitError:
        data = {
            "id": asset.id,
            "note": "Updated, but reading the Page back failed. `skit fb page get` shows it.",
        }
    return WrittenPage.model_validate(
        {
            **data,
            "picture": ((data.get("picture") or {}).get("data") or {}).get("url"),
            "cover": (data.get("cover") or {}).get("source"),
            "url": data.get("link") or f"https://www.facebook.com/{asset.id}",
            "asset": ActingAsset.of(asset),
        }
    )


def _hours(text: str | None) -> str | None:
    if text is None:
        return None
    try:
        hours = json.loads(text)
    except ValueError:
        hours = None
    if not isinstance(hours, dict):
        raise InvalidRequest(
            'hours takes a JSON object in Meta\'s keys, e.g. {"mon_1_open": "09:00", "mon_1_close": "17:00"}.'
        )
    return json.dumps(hours)


@contextmanager
def _manage_task() -> Generator[None]:
    """Meta's refusal of a Page edit, with what it most likely lacks."""
    try:
        yield
    except Forbidden as e:
        raise Forbidden(
            f"{e} Editing the Page needs full control of it (Meta's MANAGE task). A system user's Page token lacks it: "
            "sign in as a person with full control of the Page with `skit auth login facebook`.",
            reason=e.reason or "manage_task_missing",
            details=e.details,
        ) from e


def _given(**params: object) -> dict:
    return {key: value for key, value in params.items() if value is not None}


@operation(platform=PLATFORM, noun="page", verb="settings", safety="read", scopes=("pages_read_engagement",))
def get_settings() -> Settings:
    """Your Page's settings, each with its value. `page settings set` changes one."""
    asset = assets.current()
    data = graph.get(f"/{asset.id}/settings")
    return Settings(
        settings=[Setting.model_validate(item) for item in data.get("data") or []], asset=ActingAsset.of(asset)
    )


@operation(
    platform=PLATFORM, noun="page", verb="settings set", safety="write", pacing="publish", scopes=SETTINGS_SCOPES
)
def set_setting(name: str, value: str) -> SettingChanged:
    """Change one of your Page's settings, as `page settings` names them.

    Args:
        name: The setting, e.g. USERS_CAN_MESSAGE (any case).
        value: Its new value: true or false for most; a word or number for the rest.
    """
    asset = assets.current()
    setting = name.strip().upper()
    if not SETTING.fullmatch(setting):
        raise InvalidRequest(f"{name!r} is not a setting name. Run `skit fb page settings` for the names.")
    parsed = _value(value)
    graph.post(f"/{asset.id}/settings", option=json.dumps({setting: parsed}))
    try:
        found = {
            item.get("setting"): item.get("value") for item in graph.get(f"/{asset.id}/settings").get("data") or []
        }
    except SkitError:
        found = {}
    note = None if setting in found else "Changed, but reading it back failed. `skit fb page settings` shows it."
    return SettingChanged(setting=setting, value=found.get(setting, parsed), note=note, asset=ActingAsset.of(asset))


def _value(text: str) -> Any:
    """true and false in any case, numbers and JSON as such; anything else as the word given."""
    if (word := text.strip().lower()) in ("true", "false"):
        return word == "true"
    try:
        return json.loads(text)
    except ValueError:
        return text


@operation(platform=PLATFORM, noun="page", verb="blocked", safety="read", scopes=BLOCK_SCOPES, paginated=True)
def list_blocked(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[Blocked]:
    """The people and Pages blocked from your Page.

    Args:
        limit: How many, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/blocked", fields="id,name")
    read = pages.read(fetch, listing="facebook page blocked", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[Blocked.model_validate(item) for item in read.items], next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="page", verb="unblock", safety="write", pacing="reply", scopes=BLOCK_SCOPES)
def unblock(user: str) -> Block:
    """Let someone blocked from your Page back: they can comment on, like and message it again.

    Args:
        user: Their id, as `page blocked` lists it.
    """
    return blocking.unblock(user)


@operation(platform=PLATFORM, noun="page", verb="insights", safety="read", scopes=fb_insights.SCOPES)
@insights.documented(fb_insights.PAGE)
def page_insights(
    *,
    metric: list[str] | None = None,
    breakdown: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    daily: bool = False,
) -> Insights:
    """Your Page's insights, totalled over the last 30 days unless since and until say otherwise.

    Meta totals over at most 93 days. page_follows is the follower count on the last day. Daily values are
    read in 93-day windows and stitched. Earnings metrics (content_monetization_earnings,
    monetization_approximate_earnings) pass through metric as Meta gives them, for Page admins.

    Args:
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
        breakdown: Split each total by this; repeat for several. With the default set, only the metrics that take it are read. Known: {breakdowns}.
        since: Start of the range: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w. Default: 30d.
        until: End of the range, in the same forms as since. Default: now.
        daily: One value per day instead of totals; metrics Meta has no daily series of stay totals, named in the note.
    """
    asset = assets.current()
    breakdowns = list(breakdown or ())
    if daily and breakdowns:
        raise InvalidRequest("Breakdowns apply to totals only. Leave out daily or breakdown.")
    names = insights.choose(metric, fb_insights.PAGE_DEFAULT, breakdowns, fb_insights.PAGE)
    start, end = insights.span(since, until)
    metrics: dict = {}
    spans = []
    notes = []
    if daily:
        in_series = [name for name in names if name in fb_insights.PAGE and fb_insights.PAGE[name].daily]
        parts: dict[str, list[list[Point]]] = {}
        for first, last in insights.windows(start, end, fb_insights.RANGE_CAP) if in_series else ():
            data = _read(asset.id, in_series, first, last, "day", ())
            for name, points in meta_insights.series(data.get("data") or []).items():
                parts.setdefault(name, []).append(points)
            spans.append(meta_insights.bounds(data))
        metrics = {name: insights.stitch(found) for name, found in parts.items()}
        if as_totals := [name for name in names if name not in in_series]:
            if end - start > fb_insights.RANGE_CAP:
                notes.append(
                    f"Meta has no daily series of {', '.join(as_totals)} and totals them over at most"
                    f" {fb_insights.RANGE_CAP.days} days, so they are left out; narrow since/until to read them."
                )
            else:
                data = _read(asset.id, as_totals, start, end, "total_over_range", ())
                metrics.update(fb_insights.read(data.get("data") or []))
                spans.append(meta_insights.bounds(data))
                notes.append(f"Meta has no daily series of {', '.join(as_totals)}; they are totals over the range.")
    else:
        summed = [name for name in names if name not in fb_insights.RUNNING]
        running = [name for name in names if name in fb_insights.RUNNING]
        for group, period, split in ((summed, "total_over_range", breakdowns), (running, "day", ())):
            if group:
                data = _read(asset.id, group, start, end, period, split)
                metrics.update(fb_insights.read(data.get("data") or [], split))
                spans.append(meta_insights.bounds(data))
    missing = [name for name in names if name not in metrics]
    if missing:
        notes.append("Meta left out metrics it has no value for.")
    return Insights(
        asset=ActingAsset.of(asset),
        since=(spans[0][0] if spans else None) or start,
        until=(spans[-1][1] if spans else None) or end,
        metrics={name: metrics[name] for name in names if name in metrics},
        missing=missing or None,
        note=" ".join(notes) or None,
    )


@operation(platform=PLATFORM, noun="page", verb="audience", safety="read", scopes=fb_insights.SCOPES)
def page_audience(*, by: list[By] | None = None) -> Audience:
    """Who follows your Page, by country and city, as of the latest day Meta has.

    One request per breakdown. Meta gives only the top 45 values of each, nothing below 100 followers,
    and no age or gender for Pages since 2024.

    Args:
        by: A breakdown to read: country or city; repeat for both. Default: both.
    """
    asset = assets.current()
    keys = audience.chosen(by, ("country", "city"))
    if gone := [key for key in keys if key in ("age", "gender")]:
        raise InvalidRequest(
            f"Meta removed Page age and gender data in 2024. Leave out {' and '.join(gone)}; country and city remain."
        )
    found = {}
    for key in keys:
        metric = f"page_follows_{key}"
        with meta_insights.refusals([metric], fb_insights.PAGE, "fb page audience"):
            data = graph.get(f"/{asset.id}/insights", metric=metric, period="day")
        value = fb_insights.read(data.get("data") or []).get(metric)
        found[key] = value if isinstance(value, dict) else {}
    threshold = "Meta shows a Page's audience from 100 followers."
    return audience.audience(ActingAsset.of(asset), found, "followers", threshold)


def _read(page: str, names: list[str], first: datetime, last: datetime, period: str, breakdowns: list) -> dict:
    with meta_insights.refusals(names, fb_insights.PAGE, "fb page insights", fb_insights.RANGE_CAP.days):
        return graph.get(
            f"/{page}/insights",
            metric=",".join(names),
            period=period,
            since=unix(first),
            until=unix(last),
            **({"breakdown": ",".join(breakdowns)} if breakdowns else {}),
        )
