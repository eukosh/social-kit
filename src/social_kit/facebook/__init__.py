"""Facebook Pages, on each Page's own token."""

from ..core.platforms import Platform, register
from ..meta.graph import FACEBOOK_HOST, Graph
from ..meta.setup import LEAD_SCOPES

PLATFORM = register(
    Platform(
        name="facebook",
        alias="fb",
        tool_prefix="fb",
        title="Facebook Pages",
        asset_kind="Facebook Page",
        provider="meta",
        app_id_key="app_id",
        optional_scopes=frozenset(LEAD_SCOPES),
        data_access_note="Page tokens never expire; Meta's data access through this login ends on {date}.",
    )
)

graph = Graph(FACEBOOK_HOST)
