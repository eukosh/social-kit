"""`.github/live-acceptance.json`: each operation's last live result, and the release gate that reads it.

The live suite writes the file. `python -m tests.live.acceptance [FILE]` is the gate: it exits 1 unless every
operation passed live on the current source tree or is waived with a reason.
"""

import hashlib
import json
import platform
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from social_kit.core.errors import SkitError
from social_kit.core.operation import OperationInfo, info
from social_kit.core.redact import redact

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / ".github" / "live-acceptance.json"
SOURCE = ROOT / "src" / "social_kit"


def source_hash(root: Path = SOURCE) -> str:
    """sha256 over every .py file's path and content under `root`, line endings normalised."""
    digest = hashlib.sha256()
    files = sorted(
        (file for file in root.rglob("*.py") if "__pycache__" not in file.parts),
        key=lambda file: file.relative_to(root).as_posix(),
    )
    for file in files:
        content = file.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{file.relative_to(root).as_posix()}\0{len(content)}\0".encode())
        digest.update(content)
    return digest.hexdigest()


def operation_name(fn: Callable) -> str:
    """The operation as its CLI command, e.g. "instagram post list"."""
    meta = info(fn)
    return f"{meta.platform.name} {meta.noun} {meta.verb}"


def every_operation() -> dict[str, OperationInfo]:
    from social_kit.surface import OPERATIONS

    return {operation_name(fn): info(fn) for fn in OPERATIONS}


def error_of(error: BaseException) -> dict[str, Any]:
    """What the file keeps of a failure: never a token, never Meta's trace id."""
    if not isinstance(error, SkitError):
        return {"type": type(error).__name__, "message": redact(str(error))[:500]}
    meta = error.details.get("meta") or {}
    found = {"code": meta.get("code"), "subcode": meta.get("error_subcode")}
    return {
        "type": error.type,
        "reason": error.reason,
        **{key: value for key, value in found.items() if value is not None},
        "message": str(error),
    }


@dataclass
class Run:
    """One live run's outcomes, per operation. A failed variant fails the operation however many passed."""

    os: str = field(default_factory=lambda: platform.platform(terse=True))
    source: str = field(default_factory=source_hash)
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    waivers: dict[str, str] = field(default_factory=dict)
    """Operations this run could not cover, with why."""

    def passed(self, name: str) -> None:
        self.results.setdefault(name, {"result": "passed", "error": None, "time": self._now()})

    def failed(self, name: str, error: BaseException) -> None:
        if self.results.get(name, {}).get("result") != "failed":
            self.results[name] = {"result": "failed", "error": error_of(error), "time": self._now()}

    def waive(self, name: str, reason: str) -> None:
        self.waivers.setdefault(name, reason)

    def _now(self) -> str:
        return self.clock().astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def merged(
    previous: Mapping[str, Any], run: Run, *, operations: Mapping[str, OperationInfo], waived: Mapping[str, str]
) -> dict[str, Any]:
    """`previous` updated with `run`: rows of operations it didn't reach stay, `waived` (fixed waivers) is added,
    and operations that no longer exist drop out."""
    rows = {row["operation"]: row for row in previous.get("operations") or []}
    waivers = {entry["operation"]: entry["reason"] for entry in previous.get("waived") or []}
    for name, outcome in run.results.items():
        meta = operations[name]
        rows[name] = {
            "operation": name,
            "platform": meta.platform.name,
            "asset_kind": meta.platform.asset_kind,
            **outcome,
            "os": run.os,
            "source_hash": run.source,
        }
        if outcome["result"] == "passed":
            waivers.pop(name, None)
    waivers.update({name: reason for name, reason in run.waivers.items() if name not in run.results})
    waivers.update(waived)
    return {
        "operations": [rows[name] for name in sorted(rows) if name in operations],
        "waived": [
            {"operation": name, "platform": operations[name].platform.name, "reason": waivers[name]}
            for name in sorted(waivers)
            if name in operations
        ],
    }


def load(file: Path) -> dict[str, Any]:
    """The file's content; {} when there is none. Not JSON: ValueError."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save(file: Path, data: Mapping[str, Any]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def problems(data: Mapping[str, Any], *, operations: Mapping[str, OperationInfo], current: str) -> list[str]:
    """Each operation neither passed on the `current` source hash nor waived with a reason, and why."""
    rows = {row["operation"]: row for row in data.get("operations") or []}
    waived = {entry["operation"] for entry in data.get("waived") or [] if str(entry.get("reason") or "").strip()}
    found = []
    for name in sorted(operations):
        row = rows.get(name)
        if name in waived or (row and row["result"] == "passed" and row["source_hash"] == current):
            continue
        if row is None:
            found.append(f"{name}: never run live")
            continue
        source = (
            "this source tree" if row["source_hash"] == current else f"another source tree ({row['source_hash'][:12]})"
        )
        if row["result"] == "passed":
            found.append(f"{name}: passed on {source}, not this one ({current[:12]})")
        else:
            found.append(f"{name}: failed on {source}: {_spoken(row.get('error') or {})}")
    return found


def _spoken(error: Mapping[str, Any]) -> str:
    codes = "/".join(str(error[key]) for key in ("code", "subcode") if error.get(key) is not None)
    kind = f"{error.get('type', 'error')} (Meta code {codes})" if codes else error.get("type", "error")
    return f"{kind}: {error.get('message', '')}"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    file = Path(args[0]) if args else FILE
    try:
        data = load(file)
    except ValueError as e:
        print(f"{file} is not valid JSON ({e}). Run the live suite again to rewrite it.", file=sys.stderr)
        return 1
    if not data:
        print(f"There is no live acceptance file at {file}. Run the live suite (CONTRIBUTING.md).", file=sys.stderr)
        return 1
    operations = every_operation()
    found = problems(data, operations=operations, current=source_hash())
    if found:
        print(
            f"{len(found)} of {len(operations)} operations are neither passed on this source tree nor waived:",
            *(f"  {line}" for line in found),
            "Run the live suite (CONTRIBUTING.md) and commit .github/live-acceptance.json, or waive them with a reason.",
            sep="\n",
            file=sys.stderr,
        )
        return 1
    waived = sum(1 for entry in data.get("waived") or [] if entry["operation"] in operations)
    print(f"{len(operations) - waived} operations passed on this source tree, {waived} waived.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
