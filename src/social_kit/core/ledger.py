"""The write ledger, `state/writes.json`: recent writes and Meta's limits per asset, shared by every skit process.

It keeps a day of asset ids, kinds and times, never tokens or content. It only warns, never refuses (ADR 0005):
before a write, one warning when a limit Meta set on the asset is still in effect, or when the write would be the
4th of its kind in a row on the asset, each sooner after the last than the skill's soft spacing.
"""

import contextlib
import json
import os
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from . import config, notices
from .assets import Asset
from .errors import SkitError
from .models import Pacing
from .output import jsonable

Kind = Literal["publish", "reply", "dm"]

SPACING: dict[str, timedelta] = {
    "publish": timedelta(minutes=15),
    "reply": timedelta(seconds=30),
    "dm": timedelta(seconds=30),
}
"""The skill's soft spacing per kind of write."""
IN_A_ROW = 3
"""Quick writes in a row that pass without a warning."""
LIMITS = ("rate_limit", "publish_limit", "blocked_by_meta")
DEFAULT_WAIT = 3600
"""Seconds a limit is taken to last when Meta gives no wait."""
KEEP = timedelta(hours=24)
NOUNS = {"publish": "posts", "reply": "comments or replies", "dm": "messages"}
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def path() -> Path:
    return config.config_dir() / "state" / "writes.json"


def before(asset: Asset, kind: Kind) -> Pacing:
    """The pace on `asset` so far, warning once on stderr when it calls for care, or when the ledger is unusable."""
    now = _now()
    try:
        state = _read()
    except SkitError as e:
        notices.warn("ledger_unusable", f"Could not read the write ledger, so pacing is unknown: {e}")
        state = {"writes": [], "limits": []}
    writes = [entry for entry in state["writes"] if entry["asset"] == asset.id]
    times = sorted((_time(entry["at"]) for entry in writes), reverse=True)
    limit = max(
        (entry for entry in state["limits"] if entry["asset"] == asset.id and _time(entry["until"]) > now),
        key=lambda entry: _time(entry["until"]),
        default=None,
    )
    pacing = Pacing(
        writes_last_hour=sum(1 for at in times if now - at <= timedelta(hours=1)),
        last_write=times[0] if times else None,
        limit=limit and limit["reason"],
        limit_until=limit and _time(limit["until"]),
    )
    details = {"kind": kind, **jsonable(pacing)}
    if limit:
        minutes = max(1, round((_time(limit["until"]) - now).total_seconds() / 60))
        notices.warn(
            "limit_in_effect",
            f"Meta refused {asset.label()} with {limit['reason']} and that should last about {minutes} more min."
            " This write will likely be refused too; wait, then go slower.",
            **details,
        )
    elif (run := _quick_run(state["writes"], asset, kind, now)) >= IN_A_ROW:
        spacing = _spoken(SPACING[kind])
        notices.warn(
            "recent_writes",
            f"This makes {run + 1} {NOUNS[kind]} in a row on {asset.label()}, each less than {spacing} after the last."
            f" Space them about {spacing} apart: Meta suspends accounts that write in bursts.",
            in_a_row=run + 1,
            **details,
        )
    return pacing


def wrote(asset: Asset, kind: Kind) -> None:
    """Record a write that went out. Never raises: the write is done, so a failure here is only a warning."""
    _record("writes", {"asset": asset.id, "kind": kind, "at": _stamp(_now())})


def limited(asset: Asset, kind: Kind | None, error: SkitError) -> None:
    """Record Meta's limit or block on `asset`, if `error` is one. Never raises."""
    if error.reason not in LIMITS:
        return
    wait = error.details.get("retry_after")
    wait = wait if isinstance(wait, int) and wait > 0 else DEFAULT_WAIT
    now = _now()
    entry = {
        "asset": asset.id,
        "kind": kind,
        "reason": error.reason,
        "at": _stamp(now),
        "until": _stamp(now + timedelta(seconds=wait)),
        "retry_after": wait,
    }
    _record("limits", entry)


def _quick_run(writes: list[dict], asset: Asset, kind: Kind, now: datetime) -> int:
    """How many writes of `kind` on `asset` came just before now, each within the spacing of the next."""
    times = sorted((_time(e["at"]) for e in writes if e["asset"] == asset.id and e["kind"] == kind), reverse=True)
    run, after = 0, now
    for at in times:
        if after - at >= SPACING[kind]:
            break
        run, after = run + 1, at
    return run


def _record(key: str, entry: dict) -> None:
    try:
        with _locked():
            state = _read()
            state[key].append(entry)
            _write(_pruned(state))
    except SkitError as e:
        notices.warn("ledger_unwritable", f"Could not record this in the write ledger: {e}")


def _pruned(state: dict) -> dict:
    oldest = _now() - KEEP
    return {
        "writes": [entry for entry in state["writes"] if _time(entry["at"]) > oldest],
        "limits": [entry for entry in state["limits"] if _time(entry["until"]) > oldest],
    }


def _read() -> dict[str, list[dict]]:
    """The ledger's entries; a missing or damaged file is an empty ledger, damaged entries are skipped."""
    file = _checked(path())
    try:
        descriptor = os.open(file, os.O_RDONLY | _NOFOLLOW)
    except FileNotFoundError:
        return {"writes": [], "limits": []}
    except OSError as e:
        raise _unusable(file, e) from e
    with os.fdopen(descriptor, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    try:
        data = json.loads(text)
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    return {
        "writes": [entry for entry in _list(data, "writes") if _valid(entry, "at", text=("kind",))],
        "limits": [entry for entry in _list(data, "limits") if _valid(entry, "at", "until", text=("reason",))],
    }


def _write(state: dict) -> None:
    file = path()
    temporary = file.with_name(f"{file.name}.{os.getpid()}")
    try:
        temporary.unlink(missing_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(temporary, file)
    except OSError as e:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise _unusable(file, e) from e


@contextlib.contextmanager
def _locked() -> Generator[None]:
    """Held across read and write, so concurrent CLI and MCP processes don't lose each other's entries."""
    lock = _checked(path().with_name("writes.lock"))
    try:
        lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o600)
    except OSError as e:
        raise _unusable(lock, e) from e
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def _checked(file: Path) -> Path:
    for candidate in (file.parent, file):
        if candidate.is_symlink():
            raise SkitError(
                f"{candidate} is a symlink, which skit doesn't follow. Replace it with a plain file or folder.",
                reason="ledger_unusable",
            )
    return file


def _unusable(file: Path, error: OSError) -> SkitError:
    return SkitError(
        f"Could not use the write ledger {file} ({error.strerror or error}). Check the folder's permissions.",
        reason="ledger_unusable",
    )


def _list(data: dict, key: str) -> list:
    value = data.get(key)
    return value if isinstance(value, list) else []


def _valid(entry: Any, *times: str, text: tuple[str, ...] = ()) -> bool:
    if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in ("asset", *times, *text)):
        return False
    try:
        for key in times:
            _time(entry[key])
    except ValueError:
        return False
    return True


def _time(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _stamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _spoken(span: timedelta) -> str:
    seconds = int(span.total_seconds())
    return f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"


def _now() -> datetime:
    return datetime.now(UTC)
