"""Platforms register themselves here; core knows none of them by name."""

from dataclasses import dataclass

from .errors import InvalidRequest


@dataclass(frozen=True)
class Platform:
    name: str
    """The CLI namespace and the key of every default, e.g. "instagram"."""
    alias: str
    """Equivalent short CLI namespace, e.g. "ig"."""
    tool_prefix: str
    """MCP tool names start with it and an underscore."""
    title: str
    asset_kind: str
    """What one asset is called in messages, e.g. "Instagram account"."""
    provider: str
    """Key of the provider's app credentials, e.g. "meta"."""
    app_id_key: str
    """The credential holding the id of the app that issues this platform's logins, e.g. "app_id"."""
    optional_scopes: frozenset[str] = frozenset()
    """Permissions sign-in asks for only on request; a login without them isn't missing anything."""
    data_access_note: str | None = None
    """What the end of a login's data access means here, with `{date}` for that day; None when nothing to say."""


PLATFORMS: dict[str, Platform] = {}


def register(platform: Platform) -> Platform:
    PLATFORMS[platform.name] = platform
    return platform


def named(name: str) -> Platform:
    """A platform by name or alias."""
    for platform in PLATFORMS.values():
        if name.strip().lower() in (platform.name, platform.alias):
            return platform
    known = ", ".join(f"{p.name} ({p.alias})" for p in PLATFORMS.values())
    raise InvalidRequest(f"No platform {name!r}. Platforms: {known}.")
