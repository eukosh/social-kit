"""Every read operation, once per platform, as your test assets. Writes nothing."""

import pytest

from .harness import run_step, settle
from .plan import READS


@pytest.mark.parametrize("step", READS, ids=[step.id for step in READS])
def test_read(step, ctx, run):
    settle([run_step(step, ctx, run)])
