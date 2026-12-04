"""Instagram professional accounts, through Facebook Login on the linked Page's token."""

from ..core.platforms import Platform, register
from ..meta.graph import FACEBOOK_HOST, Graph

PLATFORM = register(
    Platform(
        name="instagram",
        alias="ig",
        tool_prefix="ig",
        title="Instagram",
        asset_kind="Instagram account",
        provider="meta",
        app_id_key="app_id",
    )
)

graph = Graph(FACEBOOK_HOST)
SITES = ("instagram.com",)
"""Hosts of Instagram links."""
