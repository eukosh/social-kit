"""The Graph API transport: one pinned version per host, the bound asset's token, `appsecret_proof` on every call.

Reads (GET) retry Meta being unavailable up to twice; writes never retry. Every response's usage headers
are checked, with one warning per operation call when a bucket passes 75 %.
"""

import contextlib
import functools
import hashlib
import hmac
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ..core import assets, config, notices
from ..core.errors import NetworkError, NotAuthorized
from ..core.operation import running
from . import errors, usage

FACEBOOK_HOST = "graph.facebook.com"
THREADS_HOST = errors.THREADS_HOST
RUPLOAD_HOST = "rupload.facebook.com"
"""Takes Facebook reel and story videos as bytes."""
# Bumped only in a release that passed the live suite.
VERSIONS = {FACEBOOK_HOST: "v26.0", THREADS_HOST: "v1.0"}
RETRY_DELAYS = (1.0, 3.0)
"""Seconds to wait before each retry of a read."""
TIMEOUT = httpx.Timeout(30.0)
CREATE_TIMEOUT = httpx.Timeout(30.0, read=120.0)
"""Meta fetches the media while a container create call waits."""


def upload_timeout(size: int) -> httpx.Timeout:
    """A byte upload's: a minute plus ten seconds per MB sent."""
    return httpx.Timeout(60.0 + 10.0 * size / 1_000_000, connect=30.0)


@functools.cache
def _client() -> httpx.Client:
    """Built on the first call, so proxy or certificate settings fail inside a command, not at import."""
    return httpx.Client(timeout=TIMEOUT)


class Graph:
    """Calls one Graph host with the token of the asset the running operation acts as."""

    def __init__(
        self, host: str, *, secret: str = "app_secret", renew: Callable[[assets.Asset], str] | None = None
    ) -> None:
        self.host = host
        self.base = f"https://{host}/{VERSIONS[host]}"
        self.secret = secret
        """Which of the Meta app credentials signs the calls."""
        self.renew = renew
        """Gives the token to call with, renewing it first when due; without it, the asset's token as it is."""

    def get(self, path: str, **params: Any) -> dict:
        return self._call("GET", path, params)

    def post(self, path: str, **data: Any) -> dict:
        return self._call("POST", path, data)

    def create(self, path: str, **data: Any) -> dict:
        """Create a media container: the one write retried like a read, as nothing is public until it is published."""
        return self._call("POST", path, data, retry=True, timeout=CREATE_TIMEOUT)

    def upload(self, path: str, files: dict[str, tuple[str, Path | bytes, str]], **data: Any) -> dict:
        """A write sending `files` as multipart bytes, each (filename, local file or bytes, content type)."""
        with contextlib.ExitStack() as stack:
            opened = {
                name: (filename, stack.enter_context(file.open("rb")) if isinstance(file, Path) else file, kind)
                for name, (filename, file, kind) in files.items()
            }
            size = sum(_size(file) for _, file, _ in files.values())
            return self._call("POST", path, data, files=opened, timeout=upload_timeout(size))

    def rupload(self, video: str, *, file: Path | None = None, url: str | None = None) -> dict:
        """Send a video to Meta's upload host: a local file's bytes, or a public URL Meta fetches itself."""
        asset = assets.current()
        token = self.renew(asset) if self.renew else asset.token
        address = f"https://{RUPLOAD_HOST}/video-upload/{VERSIONS[FACEBOOK_HOST]}/{video}"
        headers = {"Authorization": f"OAuth {token}"}
        if file is None:
            request = {"headers": {**headers, "file_url": url}, "timeout": CREATE_TIMEOUT}
            return _send("POST", address, request, asset)
        size = file.stat().st_size
        headers |= {"offset": "0", "file_size": str(size), "Content-Type": "application/octet-stream"}
        with file.open("rb") as body:
            return _send("POST", address, {"headers": headers, "content": body, "timeout": upload_timeout(size)}, asset)

    def delete(self, path: str, **params: Any) -> dict:
        return self._call("DELETE", path, params)

    def _call(
        self,
        method: str,
        path: str,
        params: dict[str, Any],
        *,
        retry: bool = False,
        timeout: httpx.Timeout = TIMEOUT,
        files: dict | None = None,
    ) -> dict:
        asset = assets.current()
        secret = config.app_credential("meta", self.secret)
        if not secret:
            raise NotAuthorized("No Meta app credentials are set up. Run `skit auth login`.")
        token = self.renew(asset) if self.renew else asset.token
        auth = {"access_token": token, "appsecret_proof": appsecret_proof(secret, token)}
        request = {"params": {**params, **auth}} if method != "POST" else {"params": auth, "data": params}
        request["timeout"] = timeout
        if files:
            request["files"] = files
        delays = RETRY_DELAYS if method == "GET" or retry else ()
        for attempt in range(len(delays) + 1):
            try:
                return _send(method, f"{self.base}{path}", request, asset)
            except NetworkError:
                if attempt == len(delays):
                    raise
                time.sleep(delays[attempt])
        raise AssertionError("unreachable")


def send(method: str, url: str, params: dict[str, Any]) -> dict:
    """One request outside any operation (logins, their checks), sent as given: no token or proof added.

    A POST sends `params` as a form."""
    return _send(method, url, {"data" if method == "POST" else "params": params}, None)


def _send(method: str, url: str, request: dict, asset: assets.Asset | None) -> dict:
    try:
        response = _client().request(method, url, **request)
    except httpx.TransportError as e:
        raise NetworkError(f"Could not reach Meta ({type(e).__name__}). Retry later.", reason="meta_unavailable") from e
    _check_usage(response)
    if response.is_error:
        raise errors.from_response(response, asset=asset, operation=running())
    return response.json()


def _check_usage(response: httpx.Response) -> None:
    seen = usage.parse(response.headers)
    if (peak := usage.peak(seen)) <= usage.WARN_ABOVE:
        return
    details: dict[str, Any] = {"usage": seen}
    if (seconds := usage.retry_after(seen)) is not None:
        details["retry_after"] = seconds
    notices.warn(
        "rate_limit_near",
        f"Meta's rate limit is {peak:g} % used. Slow down: past 100 % Meta refuses calls for a while.",
        **details,
    )


def appsecret_proof(secret: str, token: str) -> str:
    return hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def _size(file: Path | bytes) -> int:
    return file.stat().st_size if isinstance(file, Path) else len(file)
