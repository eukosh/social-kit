"""Inputs an operation takes in more than one form."""

import sys
from pathlib import Path

from .errors import InvalidRequest


def text(value: str | None, text_file: str | None) -> str:
    """The text given inline or by `text_file` (a path, or - for stdin), exactly one of them; never blank.

    Trailing line breaks are dropped, as files and pipes end with one.
    """
    if (value is None) == (text_file is None):
        raise InvalidRequest("Give the text, or --text-file PATH (- for stdin), not both.")
    if text_file is None:
        found = value or ""
    elif text_file == "-":
        found = sys.stdin.read()
    else:
        try:
            found = Path(text_file).expanduser().read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise InvalidRequest(f"Could not read the text from {text_file} ({e}). Pass a UTF-8 text file.") from e
    found = found.rstrip("\r\n")
    if not found.strip():
        raise InvalidRequest("The text is blank. Give something to say.")
    return found


def optional_text(value: str | None, text_file: str | None) -> str | None:
    """As `text`, but None when neither is given."""
    return None if value is None and text_file is None else text(value, text_file)
