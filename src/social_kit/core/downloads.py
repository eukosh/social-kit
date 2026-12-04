"""Files fetched from a provider's CDN onto this machine (`--save`)."""

import mimetypes
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .errors import InvalidRequest, NetworkError

_TIMEOUT = httpx.Timeout(30.0, read=120.0)
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")


def save(url: str, directory: str | Path, stem: str) -> Path:
    """`url` saved in `directory` (made if missing) as `stem` plus the extension its Content-Type names."""
    folder = Path(directory).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise InvalidRequest(f"Can't save into {folder} ({e.strerror}). Pass a directory you can write to.") from e
    stem = _UNSAFE.sub("_", stem)[:120]
    try:
        with _client() as client, client.stream("GET", url) as response:
            response.raise_for_status()
            path = folder / f"{stem}{_extension(response.headers.get('content-type'), url)}"
            part = path.with_name(f"{path.name}.part")
            with part.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
            part.replace(path)
    except httpx.HTTPError as e:
        raise NetworkError(f"Could not download {url} ({type(e).__name__}). Retry later.") from e
    except OSError as e:
        raise InvalidRequest(f"Can't write into {folder} ({e.strerror}). Pass a directory you can write to.") from e
    return path


def _extension(content_type: str | None, url: str) -> str:
    found = mimetypes.guess_extension((content_type or "").split(";")[0].strip().lower())
    return found or Path(urlsplit(url).path).suffix.lower()


def _client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT, follow_redirects=True)
