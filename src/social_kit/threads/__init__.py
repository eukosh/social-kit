"""Threads accounts, on Threads' own host and app credentials."""

from ..core.platforms import Platform, register
from ..meta.auth import threads_token
from ..meta.graph import THREADS_HOST, Graph

PLATFORM = register(
    Platform(
        name="threads",
        alias="th",
        tool_prefix="threads",
        title="Threads",
        asset_kind="Threads account",
        provider="meta",
        app_id_key="threads_app_id",
    )
)

graph = Graph(THREADS_HOST, secret="threads_app_secret", renew=threads_token)
