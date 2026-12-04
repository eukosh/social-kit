"""Audience: who follows an asset (or engaged with it), counted per value of one breakdown at a time."""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, Field

from .models import ActingAsset

By = Literal["age", "gender", "country", "city"]
EVERY: tuple[By, ...] = ("age", "gender", "country", "city")
TOP = "Meta gives only the top 45 values of each breakdown."


class Audience(BaseModel):
    audience: dict[str, dict[str, int]] = Field(
        description="Per breakdown, each value's count, e.g. {age: {'18-24': 120}}. Empty below Meta's threshold."
    )
    kind: Literal["followers", "engaged"]
    note: str | None = None
    asset: ActingAsset


def chosen(by: Sequence[By] | None, every: Sequence[By] = EVERY) -> list[By]:
    """The breakdowns asked for, each once; all the platform has by default."""
    return list(dict.fromkeys(by or every))


def audience(
    asset: ActingAsset, found: Mapping[str, dict[str, int]], kind: Literal["followers", "engaged"], threshold: str
) -> Audience:
    """`found` with the top-45 note, or, when Meta gave nothing at all, an empty audience saying why."""
    if not any(found.values()):
        return Audience(audience={}, kind=kind, note=threshold, asset=asset)
    return Audience(audience=dict(found), kind=kind, note=TOP, asset=asset)
