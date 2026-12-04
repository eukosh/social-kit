"""The one parser for links and handles people paste: no scheme needed, `www.`/`m.`/`web.` hosts,
query strings and fragments ignored. Each platform passes its own sites and post path words.
"""

import itertools
import re
from collections.abc import Collection
from urllib.parse import parse_qsl, urlsplit

from .errors import InvalidRequest

_PREFIXES = ("www.", "m.", "web.")
_USERNAME = re.compile(r"[A-Za-z0-9._]+")
_CODE = re.compile(r"[A-Za-z0-9_-]+")


def post_code(text: str, *, sites: Collection[str], kinds: Collection[str]) -> str | None:
    """The code in a post link on `sites` (`/p/CODE`, `/reel/CODE`...: `kinds` are those path words), else None.

    A username before the kind (`/user/p/CODE`) is allowed.
    """
    segments = _segments(text, sites)
    if segments is None:
        return None
    for kind, code in itertools.pairwise(segments):
        if kind.lower() in kinds and _CODE.fullmatch(code):
            return code
    return None


def username(text: str, *, sites: Collection[str]) -> str:
    """The username in `@name`, `name` or a profile link on `sites`, casefolded."""
    given = text.strip()
    segments = _segments(given, sites)
    if segments is not None:
        given = segments[0] if len(segments) == 1 else ""
    name = given.removeprefix("@")
    if not _USERNAME.fullmatch(name):
        raise InvalidRequest(f"{text.strip()!r} is not a username or profile link. Pass @username or its profile URL.")
    return name.casefold()


def parts(text: str, *, sites: Collection[str]) -> tuple[list[str], dict[str, str]] | None:
    """The path segments and query parameters (the first of each name) of a link on one of `sites`;
    None when `text` isn't such a link."""
    given = text.strip()
    try:
        split = urlsplit(given if "://" in given else f"https://{given}")
        host = (split.hostname or "").lower()
    except ValueError:  # e.g. an unclosed IPv6 bracket
        return None
    for prefix in _PREFIXES:
        host = host.removeprefix(prefix)
    if host not in sites:
        return None
    query = {name: value for name, value in reversed(parse_qsl(split.query))}
    return [segment for segment in split.path.split("/") if segment], query


def _segments(text: str, sites: Collection[str]) -> list[str] | None:
    found = parts(text, sites=sites)
    return None if found is None else found[0]
