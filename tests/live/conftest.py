"""The live suite: real calls to Meta as your own test assets. Never in CI; see CONTRIBUTING.md to run it.

Without SKIT_LIVE=1 (or with CI set) pytest doesn't even collect it.
"""

import os
import sys

import pytest

from . import acceptance, harness
from .plan import WAIVED, WRITES

collect_ignore_glob = [] if harness.enabled(os.environ) else ["test_*.py"]


@pytest.fixture(autouse=True)
def isolated_env():
    """The live suite uses your real logins, unlike the offline suite's throwaway config."""


@pytest.fixture(autouse=True)
def fake_graph():
    """Calls go to Meta."""


@pytest.fixture(scope="session")
def run():
    """This run's outcomes, merged into .github/live-acceptance.json at the end."""
    outcomes = acceptance.Run()
    yield outcomes
    if outcomes.results or outcomes.waivers:
        operations = acceptance.every_operation()
        previous = acceptance.load(acceptance.FILE)
        acceptance.save(acceptance.FILE, acceptance.merged(previous, outcomes, operations=operations, waived=WAIVED))


@pytest.fixture(scope="session")
def ctx() -> harness.Context:
    return harness.Context.from_env(os.environ)


@pytest.fixture(scope="session")
def pacer() -> harness.Pacer:
    return harness.Pacer(notify=lambda text: print(text, file=sys.__stderr__, flush=True))


@pytest.fixture(scope="session")
def writes(request, ctx, run, pacer):
    """Asks before the first write, and deletes what the writes left behind at the end."""
    if not harness.writes_enabled(os.environ):
        pytest.skip("reads only: set SKIT_LIVE_WRITES=1 for the paced writes")
    capture = request.config.pluginmanager.getplugin("capturemanager")
    capture.suspend_global_capture(in_=True)
    try:
        agreed = sys.stdin.isatty() and harness.ask(harness.statement(WRITES, ctx), input)
    finally:
        capture.resume_global_capture()
    if not agreed:
        pytest.skip("the writes need a yes at a terminal; nothing was written")
    yield
    harness.clean_up(ctx, run, pacer=pacer)
