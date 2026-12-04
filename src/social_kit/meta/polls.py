"""Meta's `poll_attachment`, the same on Instagram and Threads."""

from ..core.errors import InvalidRequest

LETTERS = "abcd"
OPTION_CHARS = 25


def attachment(text: str) -> dict[str, str]:
    """2 to 4 options split by |, each 1 to 25 characters."""
    options = [option.strip() for option in text.split("|")]
    if not 2 <= len(options) <= len(LETTERS):
        raise InvalidRequest(f"A poll takes 2 to 4 options, split by |: {text!r} has {len(options)}.")
    if bad := [option for option in options if not 1 <= len(option) <= OPTION_CHARS]:
        raise InvalidRequest(f"Each poll option is 1 to {OPTION_CHARS} characters: {bad[0]!r} is not.")
    return {f"option_{letter}": option for letter, option in zip(LETTERS, options, strict=False)}
