"""Markup in a post's texts: `||spoilers||` in the main text, styling markers in the long text.

skit strips the markers and sends ranges over what is left. Ranges count UTF-8 bytes: live, styled long text
renders on the intended words only so (a range starting inside an emoji fails); spoilers assume the same.
A backslash before a marker character makes it plain text.
"""

from dataclasses import dataclass
from itertools import pairwise

from ..core.errors import InvalidRequest

SPOILERS = {"||": ("spoiler",)}
STYLES = {
    "***": ("bold", "italic"),
    "**": ("bold",),
    "*": ("italic",),
    "==": ("highlight",),
    "++": ("underline",),
    "~~": ("strikethrough",),
}
STYLE_ORDER = ("bold", "italic", "highlight", "underline", "strikethrough")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    style: str


def spoilers(text: str) -> tuple[str, list[dict]]:
    """The text without `||` markers, and Meta's `text_entities` for the spoilers they enclosed."""
    plain, spans = _parse(text, SPOILERS)
    return plain, [{"entity_type": "SPOILER", "offset": s.start, "length": s.end - s.start} for s in spans]


def styled(text: str) -> tuple[str, list[dict]]:
    """The long text without styling markers, and Meta's `text_with_styling_info`.

    Meta takes no overlapping ranges, so nested styling becomes consecutive ranges, each with every style on it.
    """
    plain, spans = _parse(text, STYLES)
    cuts = sorted({s.start for s in spans} | {s.end for s in spans})
    ranges = []
    for start, end in pairwise(cuts):
        on = {s.style for s in spans if s.start <= start and end <= s.end}
        if on:
            ranges.append({"offset": start, "length": end - start, "styling_info": [s for s in STYLE_ORDER if s in on]})
    return plain, ranges


def _parse(text: str, markers: dict[str, tuple[str, ...]]) -> tuple[str, list[Span]]:
    tokens = _tokens(text, markers)
    roles = _match(tokens, markers)
    marker_of = {styles[0]: marker for marker, styles in markers.items() if len(styles) == 1}
    out: list[str] = []
    at = 0
    opened: dict[str, int] = {}
    spans = []
    for index, token in enumerate(tokens):
        if not isinstance(token, _Mark):
            out.append(token)
            at += len(token.encode())
            continue
        styles = markers[token.marker]
        for style in styles:
            if roles.get((index, style)) == "close":
                start = opened.pop(style)
                if at > start:
                    spans.append(Span(start, at, style))
        literal = "".join(marker_of[style] for style in styles if (index, style) not in roles)
        out.append(literal)
        at += len(literal.encode())
        for style in styles:
            if roles.get((index, style)) == "open":
                opened[style] = at
    return "".join(out), sorted(spans, key=lambda s: (s.start, s.end))


@dataclass(frozen=True)
class _Mark:
    marker: str


def _tokens(text: str, markers: dict[str, tuple[str, ...]]) -> list[str | _Mark]:
    escapable = {char for marker in markers for char in marker} | {"\\"}
    longest_first = sorted(markers, key=len, reverse=True)
    tokens: list[str | _Mark] = []
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text) and text[i + 1] in escapable:
            tokens.append(text[i + 1])
            i += 2
            continue
        marker = next((m for m in longest_first if text.startswith(m, i)), None)
        if marker is None:
            tokens.append(text[i])
            i += 1
        else:
            tokens.append(_Mark(marker))
            i += len(marker)
    return tokens


def _match(tokens: list[str | _Mark], markers: dict[str, tuple[str, ...]]) -> dict[tuple[int, str], str]:
    """Which marker opens or closes which style; one that matches nothing is left out and stays plain text."""
    stack: list[tuple[str, int, int]] = []  # style, opening token, group: styles opened by one *** share it
    roles: dict[tuple[int, str], str] = {}
    for index, token in enumerate(tokens):
        if not isinstance(token, _Mark):
            continue
        styles = markers[token.marker]
        closing = [style for style in styles if any(open_style == style for open_style, _, _ in stack)]
        if closing:
            deepest = min(i for i, (style, _, _) in enumerate(stack) if style in closing)
            for entry in [e for e in stack[deepest:] if e[0] not in closing]:
                if not any(isinstance(t, _Mark) and entry[0] in markers[t.marker] for t in tokens[index + 1 :]):
                    stack.remove(entry)  # opened inside, and nothing later closes it: plain text, not overlap
                    del roles[(entry[1], entry[0])]
            top = stack[-len(closing) :]
            if {style for style, _, _ in top} == set(closing):
                del stack[-len(closing) :]
            elif len(closing) == 1 and len(stack) >= 2 and stack[-2][0] == closing[0] and stack[-2][2] == stack[-1][2]:
                del stack[-2]  # ***a** b*: the two styles *** opened close in either order
            else:
                inner = stack[-1][0]
                raise InvalidRequest(
                    f"The styling overlaps: {closing[0]} closes while {inner} opened inside it is still open. "
                    r"Close the inner one first, escape a marker with a backslash (\*), or pass raw to send "
                    "the text as written."
                )
            for style in closing:
                roles[(index, style)] = "close"
        for style in styles:
            if style not in closing:
                stack.append((style, index, index))
                roles[(index, style)] = "open"
    for style, opener, _ in stack:
        del roles[(opener, style)]
    return roles
