"""Leads from lead ad forms. Unverified live (it needs a lead form and a test lead); fixed if refused."""

import json
import re
from collections.abc import Generator
from contextlib import contextmanager

from ...core import assets, pages, times
from ...core.errors import Forbidden, InvalidRequest
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta.pages import edge
from ...meta.setup import LEAD_SCOPES
from .. import PLATFORM, graph
from ..models import Lead, LeadForm

FORM_FIELDS = "id,name,status,locale,leads_count,created_time"
LEAD_FIELDS = "id,created_time,form_id,ad_id,is_organic,field_data"
PAGE_CAP = 100
SCOPES = ("pages_show_list", "pages_read_engagement", *LEAD_SCOPES)
ID = re.compile(r"\d+")
LEADS_ACCESS = (
    "If this login has every permission, Leads Access Manager may keep this person from the leads: in Meta Business "
    "Suite, Settings → Integrations → Leads access, give them access to this Page's leads."
)


@operation(platform=PLATFORM, noun="lead", verb="forms", safety="read", scopes=SCOPES, paginated=True)
def list_forms(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[LeadForm]:
    """Your Page's lead ad forms. Leads need the ads permissions: `skit auth login facebook --leads` asks for them.

    Args:
        limit: How many forms, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/leadgen_forms", fields=FORM_FIELDS)
    with _leads_access():
        read = pages.read(fetch, listing="facebook lead forms", limit=limit, cursor=cursor, cap=PAGE_CAP)
    items = [LeadForm.model_validate({**item, "asset": ActingAsset.of(asset)}) for item in read.items]
    return pages.Listing(items=items, next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="lead", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_leads(
    form: str, *, since: str | None = None, limit: int = 25, cursor: str | None = None
) -> pages.Listing[Lead]:
    """The leads one of your forms collected.

    Args:
        form: The form's id, as `lead forms` lists it.
        since: Only leads from then: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w.
        limit: How many leads, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    target = _id(form, "form", "lead forms")
    filtering = None
    if since is not None:
        start = int(times.parse(since).timestamp())
        filtering = json.dumps([{"field": "time_created", "operator": "GREATER_THAN_OR_EQUAL", "value": start}])
    fetch = edge(graph, f"/{target}/leads", fields=LEAD_FIELDS, filtering=filtering)
    with _leads_access():
        read = pages.read(
            fetch, listing=f"facebook lead list {target} {since}", limit=limit, cursor=cursor, cap=PAGE_CAP
        )
    items = [Lead.model_validate({**item, "asset": ActingAsset.of(asset)}) for item in read.items]
    return pages.Listing(items=items, next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="lead", verb="get", safety="read", scopes=SCOPES)
def get_lead(lead: str) -> Lead:
    """One lead, with its answers.

    Args:
        lead: The lead's id, as `lead list` gives it.
    """
    target = _id(lead, "lead", "lead list FORM")
    with _leads_access():
        data = graph.get(f"/{target}", fields=LEAD_FIELDS)
    return Lead.model_validate({**data, "asset": ActingAsset.of(assets.current())})


def _id(given: str, what: str, command: str) -> str:
    found = given.strip()
    if not ID.fullmatch(found):
        raise InvalidRequest(f"{found!r} is not a {what} id. Take it from `skit fb {command}`.")
    return found


@contextmanager
def _leads_access() -> Generator[None]:
    """A refusal with no permission missing is most likely Leads Access Manager."""
    try:
        yield
    except Forbidden as e:
        if e.reason is not None:
            raise
        raise Forbidden(f"{e} {LEADS_ACCESS}", reason="leads_access", details=e.details) from e
