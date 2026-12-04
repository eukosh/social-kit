"""What a Threads app in development mode can reach, for Meta's refusals of anything beyond it."""

from ..core.errors import SkitError

DEV_MODE = (
    "In development mode Threads reaches only your own posts, the replies under them and Threads Testers' posts; "
    "another account's root post stays out of reach until the app passes App Review."
)
DISCOVERY = (
    "Discovery reads only public profiles with 100 or more followers, 1,000 lookups a day; until the app passes "
    "App Review, only @threads, @meta, @instagram and @facebook."
)


def beyond(error: SkitError) -> SkitError:
    """Meta's refusal, saying that development mode may be why; one skit knows the reason for stays as it is."""
    return _with(error, DEV_MODE)


def discovery(error: SkitError) -> SkitError:
    """Meta's refusal of a profile lookup, saying whom discovery reaches."""
    return _with(error, DISCOVERY)


def _with(error: SkitError, why: str) -> SkitError:
    if error.reason:
        return error
    return type(error)(f"{error} {why}", details=error.details)
