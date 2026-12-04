"""Model pieces every platform uses."""

from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, Field

from .assets import Asset

Time = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]
"""A time, always serialised as RFC 3339 UTC with Z."""


class ActingAsset(BaseModel):
    """The asset that acted."""

    id: str
    username: str | None = None

    @classmethod
    def of(cls, asset: Asset) -> Self:
        return cls(id=asset.id, username=asset.username)


class Pacing(BaseModel):
    """How fast this asset was being written to before this write, from every skit process on this machine."""

    writes_last_hour: int = Field(description="Earlier writes on this asset in the past hour.")
    last_write: Time | None = Field(None, description="When the latest of them was.")
    limit: str | None = Field(None, description="Meta's block or limit on this asset still in effect, as its reason.")
    limit_until: Time | None = Field(None, description="When that limit should end.")


class WriteDetails(BaseModel):
    pacing: Pacing | None = None


class Written(BaseModel):
    """A write's result; the operation decorator fills `details`."""

    details: WriteDetails | None = None
