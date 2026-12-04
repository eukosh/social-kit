"""Where skit keeps its files, and the user's app credentials per provider.

Per ADR 0001: the directory is 0700 and files 0600, written atomically, and neither the config dir, its
subdirectories nor a file is ever followed through a symlink. `locked()` serialises read-modify-write
sequences between CLI and MCP processes; plain reads need no lock because writes are atomic.
"""

import json
import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from platformdirs import user_config_path

from .errors import NotAuthorized, SkitError

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_LOCK = ".lock"


def config_dir() -> Path:
    if value := os.environ.get("SKIT_CONFIG_DIR"):
        return Path(value).expanduser()
    return user_config_path("social-kit")


def app_credential(provider: str, key: str) -> str | None:
    """One app credential, e.g. ("meta", "app_secret"); `SKIT_META_APP_SECRET` overrides `app.json`."""
    if value := os.environ.get(f"SKIT_{provider}_{key}".upper()):
        return value
    return read_json(config_dir() / "app.json").get(provider, {}).get(key)


def save_app_credentials(provider: str, values: dict[str, str]) -> None:
    """Merge `values` into the provider's entry in `app.json`."""
    path = config_dir() / "app.json"
    with locked():
        stored = read_json(path)
        write_json(path, {**stored, provider: {**stored.get(provider, {}), **values}})


def read_json(path: Path) -> dict:
    """The file's JSON object, or {} when it doesn't exist."""
    _refuse_linked_dirs(path)
    try:
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError as e:
        if path.is_symlink():
            raise _symlink(path) from e
        raise
    with os.fdopen(fd) as file:
        text = file.read()
    try:
        data = json.loads(text)
    except ValueError as e:
        raise NotAuthorized(f"{path} is not valid JSON ({e}). Fix or delete it, then run `skit auth login`.") from e
    if not isinstance(data, dict):
        raise NotAuthorized(f"{path} does not hold a JSON object. Fix or delete it, then run `skit auth login`.")
    return data


def write_json(path: Path, data: dict) -> None:
    """Replace the file atomically, creating private directories on the way."""
    _private_dirs(path.parent)
    if path.is_symlink():
        raise _symlink(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as file:
            if hasattr(os, "fchmod"):
                os.fchmod(file.fileno(), 0o600)
            file.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def remove(path: Path) -> None:
    _refuse_linked_dirs(path)
    path.unlink(missing_ok=True)


@contextmanager
def locked() -> Generator[None]:
    """Hold the config dir's lock for the block; another process waits until it is released."""
    path = config_dir() / _LOCK
    _private_dirs(path.parent)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o600)
    try:
        if sys.platform == "win32":
            import msvcrt

            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError:  # LK_LOCK gives up after ten seconds
                    continue
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _private_dirs(directory: Path) -> None:
    """Create the config dir and `directory` below it as 0700, refusing any symlink among them."""
    for each in _dirs_from_root(directory):
        if each.is_symlink():
            raise _symlink(each)
        if not each.exists():
            each.mkdir(mode=0o700, parents=True)
        each.chmod(0o700)


def _refuse_linked_dirs(path: Path) -> None:
    for each in _dirs_from_root(path.parent):
        if each.is_symlink():
            raise _symlink(each)


def _dirs_from_root(directory: Path) -> list[Path]:
    """The config dir, then each directory down to `directory`; only `directory` when it lies outside."""
    root = config_dir()
    try:
        parts = directory.relative_to(root).parts
    except ValueError:
        return [directory]
    return [root, *(root.joinpath(*parts[: i + 1]) for i in range(len(parts)))]


def _symlink(path: Path) -> SkitError:
    return SkitError(
        f"{path} is a symlink, and skit never reads or writes its files through one. "
        "Replace it with the real file or directory, or point SKIT_CONFIG_DIR at the real directory."
    )
