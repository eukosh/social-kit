"""Errors carrying the CLI exit code, a `type` fixed per exit code and an optional stable `reason`."""

from typing import Any, ClassVar

from .redact import redact


class SkitError(Exception):
    """Anything skit recognises. The message is written as the next step to take; message and details are redacted."""

    type: ClassVar[str] = "error"
    exit_code: ClassVar[int] = 1

    def __init__(self, message: str, *, reason: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(redact(message))
        self.details = redact({"reason": reason, **(details or {})} if reason else details or {})

    @property
    def reason(self) -> str | None:
        return self.details.get("reason")

    def envelope(self) -> dict[str, Any]:
        return {"type": self.type, "message": str(self), "details": self.details}


class InvalidRequest(SkitError):
    type = "invalid_request"
    exit_code = 2


class NotFound(SkitError):
    type = "not_found"
    exit_code = 3


class NotAuthorized(SkitError):
    type = "not_authorized"
    exit_code = 4


class RateLimited(SkitError):
    type = "rate_limited"
    exit_code = 5


class Forbidden(SkitError):
    type = "forbidden"
    exit_code = 6


class NetworkError(SkitError):
    type = "network"
    exit_code = 7


class ConfirmationRequired(SkitError):
    type = "confirmation_required"
    exit_code = 8


class TimedOut(SkitError):
    type = "timeout"
    exit_code = 10
