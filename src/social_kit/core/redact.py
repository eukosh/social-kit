"""The one function every error message, error detail and stderr line passes through before it leaves skit."""

import re

BLANK = "***"
_LISTED = r"(?:access_token|appsecret_proof|client_secret|code|token|key|signature|secret)"
# Also any *_token or *_secret, such as fb_exchange_token or app_secret; country_code or error_code stay.
_SECRET = rf"(?:{_LISTED}|\w*_(?:token|secret))"
_NAME = rf"(?<![\w-]){_SECRET}"
_FLAG = rf"(?:{_LISTED.replace('_', '-')}|[\w-]*-(?:token|secret))"
_PATTERNS = [
    (re.compile(rf"({_NAME}=)[^&\s\"'<>#]+"), rf"\g<1>{BLANK}"),
    (re.compile(rf"""(["']{_NAME}["']\s*:\s*["'])[^"']*"""), rf"\g<1>{BLANK}"),
    (re.compile(rf"(--{_FLAG}(?:=|\s+))(?!--)\S+"), rf"\g<1>{BLANK}"),
    (re.compile(r"(://)[^/\s@?#]+@"), rf"\g<1>{BLANK}@"),
]
_SECRET_KEY = re.compile(rf"{_NAME}$")


def redact[T](value: T) -> T:
    """`value` with secrets blanked: in strings, and under secret-named keys when the value is a string.

    Numbers under such keys stay, so Meta's error `code` survives.
    """
    if isinstance(value, str):
        for pattern, replacement in _PATTERNS:
            value = pattern.sub(replacement, value)  # type: ignore[assignment]
        return value
    if isinstance(value, dict):
        return {  # type: ignore[return-value]
            key: BLANK if isinstance(item, str) and _SECRET_KEY.match(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return type(value)(redact(item) for item in value)  # type: ignore[return-value]
    return value
