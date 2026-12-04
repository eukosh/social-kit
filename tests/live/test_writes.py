"""The paced writes, with SKIT_LIVE_WRITES=1 and a yes: round by round, each platform's round in turn, so one
account's publishes fall about 15 minutes apart while the others run. Each round deletes what it made."""

import pytest

from .harness import run_step, settle
from .plan import WRITES

ROUNDS = [
    (number, platform, rounds[number])
    for number in range(max(len(rounds) for rounds in WRITES.values()))
    for platform, rounds in WRITES.items()
    if number < len(rounds)
]


@pytest.mark.parametrize(("number", "platform", "steps"), ROUNDS, ids=[f"{p} round {n + 1}" for n, p, _ in ROUNDS])
def test_write_round(number, platform, steps, ctx, run, pacer, writes):
    settle([run_step(step, ctx, run, pacer=pacer) for step in steps])
