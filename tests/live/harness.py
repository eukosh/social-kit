"""How the live suite runs an operation: as the named test asset, paced, recorded, and cleaned up after."""

import contextlib
import inspect
import math
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import pytest

from social_kit.core import ledger
from social_kit.core.operation import info
from social_kit.core.platforms import PLATFORMS

from .acceptance import Run, operation_name

ASSETS = {"instagram": "SKIT_LIVE_IG", "facebook": "SKIT_LIVE_FB", "threads": "SKIT_LIVE_TH"}
"""The variable naming each platform's test asset; a platform without one is not run."""
DEFAULTS = {
    "SKIT_LIVE_IG_OTHER": "instagram",
    "SKIT_LIVE_TH_OTHER": "threads",
    "SKIT_LIVE_IG_HASHTAG": "coffee",
    "SKIT_LIVE_IG_AUDIO": "piano",
}
SETTINGS = (*DEFAULTS, "SKIT_LIVE_IMAGE", "SKIT_LIVE_VIDEO", "SKIT_LIVE_IG_MENTION")
BUDGET = 3
"""Publishes per platform in one run."""
SPACING = ledger.SPACING
"""The skill's pacing defaults; a delete is spaced as a reply."""


def enabled(environ: Mapping[str, str]) -> bool:
    return environ.get("SKIT_LIVE") == "1" and not environ.get("CI")


def writes_enabled(environ: Mapping[str, str]) -> bool:
    return enabled(environ) and environ.get("SKIT_LIVE_WRITES") == "1"


class Missing(Exception):
    """The test asset has nothing the step can act on: the run can't cover the operation."""


class NotReady(Exception):
    """The run isn't set up for the step, or an earlier step didn't give it what it needs: skipped, unrecorded."""


class Unexpected(Exception):
    """The call succeeded but its result doesn't look like Meta answered as skit expects."""


class Leftover(NamedTuple):
    delete: Callable
    platform: str
    id: str


@dataclass
class Context:
    """What the run acts as, its settings, and what earlier steps found on the accounts or made."""

    assets: dict[str, str]
    settings: dict[str, str]
    found: dict[tuple[str, str], str] = field(default_factory=dict)
    broken: set[tuple[str, str]] = field(default_factory=set)
    made: dict[tuple[str, str], str] = field(default_factory=dict)
    leftovers: list[Leftover] = field(default_factory=list)
    stamp: str = field(default_factory=lambda: datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"))

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "Context":
        return cls(
            assets={platform: environ[name] for platform, name in ASSETS.items() if environ.get(name)},
            settings={**DEFAULTS, **{name: environ[name] for name in SETTINGS if environ.get(name)}},
        )

    def asset(self, platform: str) -> str:
        if platform not in self.assets:
            raise NotReady(f"set {ASSETS[platform]} to your test {PLATFORMS[platform].asset_kind} to run it")
        return self.assets[platform]

    def find(self, platform: str, what: str) -> str:
        """Something an earlier read found on the test asset."""
        key = (platform, what)
        if key in self.found:
            return self.found[key]
        if key in self.broken:
            raise NotReady(f"the step that finds a {what} didn't pass")
        raise Missing(f"the test {PLATFORMS[platform].asset_kind} has no {what}")

    def take(self, platform: str, what: str) -> str:
        """Something an earlier write of this run made."""
        if (platform, what) not in self.made:
            raise NotReady(f"the step that makes the {what} didn't pass")
        return self.made[(platform, what)]

    def setting(self, name: str) -> str:
        if name not in self.settings:
            raise NotReady(f"set {name} to run it")
        return self.settings[name]

    def text(self, what: str) -> str:
        """A test text, different for each write so no two in a row look alike."""
        return f"skit live check, {self.stamp}: {what}"


@dataclass(frozen=True)
class Step:
    """One call of an operation, built from what earlier steps found or made."""

    op: Callable
    args: Callable[[Context], dict[str, Any]] = lambda ctx: {}
    keep: Mapping[str, Callable[[Any], str | None]] = field(default_factory=dict)
    """What to remember from the result for later steps, by name."""
    check: Callable[[Any], str | None] | None = None
    """The problem with a successful result, if it shows Meta answered in a shape skit doesn't expect."""
    label: str | None = None
    makes: str | None = None
    """A write's name for what it made (result.id), for later steps."""
    undo: Callable | None = None
    """The delete that cleans up what it made, run at the end unless a step deleted it already."""

    @property
    def name(self) -> str:
        return operation_name(self.op)

    @property
    def platform(self) -> str:
        return info(self.op).platform.name

    @property
    def kind(self) -> str | None:
        """How the step is paced: None for a read."""
        meta = info(self.op)
        return "delete" if meta.safety == "delete" else meta.pacing

    @property
    def id(self) -> str:
        return f"{self.name} [{self.label}]" if self.label else self.name


class Outcome(NamedTuple):
    status: str
    """passed, failed, waived or skipped."""
    message: str = ""


def run_step(step: Step, ctx: Context, run: Run, *, pacer: "Pacer | None" = None) -> Outcome:
    try:
        asset = ctx.asset(step.platform)
        kwargs = step.args(ctx)
    except Missing as e:
        run.waive(step.name, str(e))
        return Outcome("waived", str(e))
    except NotReady as e:
        _broken(step, ctx)
        return Outcome("skipped", str(e))
    pace = pacer.write(f"{step.platform} {asset}", step.kind) if pacer and step.kind else contextlib.nullcontext()
    try:
        with pace:
            result = step.op(**kwargs, asset=asset)
    except Exception as e:  # noqa: BLE001  -- a model that can't read Meta's answer is a live finding too
        run.failed(step.name, e)
        _broken(step, ctx)
        return Outcome("failed", f"{step.id}: {type(e).__name__}: {e}")
    if step.kind == "delete":
        ctx.leftovers = [left for left in ctx.leftovers if left.id not in kwargs.values()]
    if step.makes:
        ctx.made[(step.platform, step.makes)] = result.id
        if step.undo:
            ctx.leftovers.append(Leftover(step.undo, step.platform, result.id))
    if step.check and (problem := step.check(result)):
        run.failed(step.name, Unexpected(problem))
        _broken(step, ctx)
        return Outcome("failed", f"{step.id}: {problem}")
    run.passed(step.name)
    for what, pick in step.keep.items():
        if (value := pick(result)) is not None:
            ctx.found[(step.platform, what)] = value
    return Outcome("passed")


def _broken(step: Step, ctx: Context) -> None:
    ctx.broken.update((step.platform, what) for what in step.keep)


def clean_up(ctx: Context, run: Run, *, pacer: "Pacer | None" = None) -> list[Outcome]:
    """Delete what the run made and no step deleted, newest first."""
    outcomes = []
    while ctx.leftovers:
        left = ctx.leftovers[-1]
        target = next(iter(inspect.signature(left.delete).parameters))
        step = Step(left.delete, lambda ctx, target=target, id=left.id: {target: id, "confirm": id})
        outcomes.append(run_step(step, ctx, run, pacer=pacer))
        if ctx.leftovers and ctx.leftovers[-1] == left:
            ctx.leftovers.pop()
    return outcomes


def settle(outcomes: Sequence[Outcome]) -> None:
    """Fail the pytest test on any failure; skip it when nothing ran."""
    if failed := [outcome.message for outcome in outcomes if outcome.status == "failed"]:
        pytest.fail("\n".join(failed), pytrace=False)
    if outcomes and all(outcome.status in ("waived", "skipped") for outcome in outcomes):
        pytest.skip("; ".join(dict.fromkeys(f"{outcome.status}: {outcome.message}" for outcome in outcomes)))


@dataclass
class Pacer:
    """Spaces writes of one kind on one asset by the skill's defaults, sleeping as long as it takes."""

    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    notify: Callable[[str], None] = lambda text: None
    last: dict[tuple[str, str], float] = field(default_factory=dict)

    @contextlib.contextmanager
    def write(self, asset: str, kind: str) -> Generator[None]:
        spacing = _spacing(kind).total_seconds()
        if (last := self.last.get((asset, kind))) is not None and (wait := spacing - (self.clock() - last)) > 0:
            if wait >= 60:
                self.notify(f"Waiting {round(wait / 60)} min before the next {kind} on {asset}.")
            self.sleep(wait)
        try:
            yield
        finally:
            self.last[(asset, kind)] = self.clock()


def _spacing(kind: str) -> timedelta:
    return SPACING["reply" if kind == "delete" else kind]


def statement(plan: Mapping[str, Sequence[Sequence[Step]]], ctx: Context) -> str:
    """What the writes will do, counted per platform, with their spacing and the time it all takes."""
    nouns = {**ledger.NOUNS, "delete": "deletes"}
    lines, rounds, others = [], 0, 0
    for platform, planned in plan.items():
        if platform not in ctx.assets:
            continue
        kinds = [step.kind for steps in planned for step in steps]
        counts = {kind: kinds.count(kind) for kind in nouns if kind in kinds}
        lines.append(
            f"  {platform} as {ctx.assets[platform]}: up to "
            + ", ".join(f"{count} {nouns[kind]}" for kind, count in counts.items())
        )
        rounds = max(rounds, len(planned))
        others += sum(count for kind, count in counts.items() if kind != "publish")
    publish, reply = SPACING["publish"], SPACING["reply"]
    minutes = math.ceil((max(rounds - 1, 0) * publish + others * reply).total_seconds() / 60)
    spacing = (
        f"Posts go about {_spoken(publish)} apart per account, everything else about {_spoken(reply)} apart:"
        f" about {minutes} min in all."
    )
    return "\n".join(["The live writes act as your test accounts and delete what they make:", *lines, spacing])


def _spoken(span: timedelta) -> str:
    seconds = int(span.total_seconds())
    return f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"


def ask(text: str, answer: Callable[[str], str]) -> bool:
    return answer(f"{text}\nStart? [y/N] ").strip().lower() in {"y", "yes"}
