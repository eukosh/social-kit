"""The live suite's plumbing, offline: nothing here reaches Meta or runs a live test."""

import contextlib
from datetime import UTC, datetime
from types import SimpleNamespace

from social_kit.core.errors import Forbidden
from social_kit.core.operation import OperationInfo, info
from social_kit.core.platforms import PLATFORMS
from social_kit.surface import OPERATIONS

from .live import acceptance, harness, plan
from .live.acceptance import Run
from .live.harness import Context, Step
from .live.plan import READS, WAIVED, WRITES

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
IG_LIST = "instagram post list"
IG_GET = "instagram post get"
FB_PAGE = "facebook page get"
IG_PROFILE = "instagram profile get"
SMALL = {name: acceptance.every_operation()[name] for name in (IG_LIST, IG_GET, FB_PAGE, IG_PROFILE)}


def a_run(**kwargs) -> Run:
    return Run(os="TestOS-1", source="HASH", clock=lambda: NOW, **kwargs)


# The source-tree hash


def test_source_hash_changes_with_any_python_file_and_ignores_bytecode(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("A = 1\n")
    (tmp_path / "b.py").write_text("B = 2\n")
    first = acceptance.source_hash(tmp_path)

    (tmp_path / "pkg" / "__pycache__").mkdir()
    (tmp_path / "pkg" / "__pycache__" / "a.cpython-314.pyc").write_bytes(b"\0\1")
    (tmp_path / "notes.txt").write_text("not source")
    assert acceptance.source_hash(tmp_path) == first

    (tmp_path / "pkg" / "a.py").write_text("A = 3\n")
    assert acceptance.source_hash(tmp_path) != first


def test_source_hash_is_the_same_on_windows_line_endings(tmp_path):
    (tmp_path / "a.py").write_bytes(b"A = 1\nB = 2\n")
    unix = acceptance.source_hash(tmp_path)
    (tmp_path / "a.py").write_bytes(b"A = 1\r\nB = 2\r\n")
    assert acceptance.source_hash(tmp_path) == unix


def test_source_hash_tells_a_moved_file_apart(tmp_path):
    (tmp_path / "a.py").write_text("X = 1\n")
    before = acceptance.source_hash(tmp_path)
    (tmp_path / "a.py").rename(tmp_path / "b.py")
    assert acceptance.source_hash(tmp_path) != before


def test_every_operation_is_named_as_its_cli_command():
    names = acceptance.every_operation()
    assert len(names) == len(OPERATIONS)
    assert {IG_LIST, "facebook page settings set", "threads reply pending"} <= set(names)


# Writing the file


def test_a_run_writes_one_row_per_operation_with_the_columns_the_gate_reads():
    run = a_run()
    run.passed(IG_LIST)
    run.passed(IG_LIST)
    run.failed(FB_PAGE, Forbidden("Meta says no.", details={"meta": {"code": 10, "fbtrace_id": "T"}}))

    data = acceptance.merged({}, run, operations=SMALL, waived={})

    assert data["operations"] == [
        {
            "operation": FB_PAGE,
            "platform": "facebook",
            "asset_kind": "Facebook Page",
            "result": "failed",
            "error": {"type": "forbidden", "reason": None, "code": 10, "message": "Meta says no."},
            "time": "2026-12-04T12:00:00Z",
            "os": "TestOS-1",
            "source_hash": "HASH",
        },
        {
            "operation": IG_LIST,
            "platform": "instagram",
            "asset_kind": "Instagram account",
            "result": "passed",
            "error": None,
            "time": "2026-12-04T12:00:00Z",
            "os": "TestOS-1",
            "source_hash": "HASH",
        },
    ]
    assert data["waived"] == []


def test_one_failed_variant_fails_the_operation_however_many_passed():
    run = a_run()
    run.passed(IG_LIST)
    run.failed(IG_LIST, ValueError("items[0].kind: input should be 'photo'"))
    run.passed(IG_LIST)

    (row,) = acceptance.merged({}, run, operations=SMALL, waived={})["operations"]
    assert row["result"] == "failed"
    assert row["error"] == {"type": "ValueError", "message": "items[0].kind: input should be 'photo'"}


def test_an_operation_the_run_could_not_cover_is_waived_with_the_reason():
    run = a_run()
    run.waive(IG_GET, "the test Instagram account has no post")
    run.waive(IG_LIST, "no reel")
    run.passed(IG_LIST)

    data = acceptance.merged({}, run, operations=SMALL, waived={FB_PAGE: "changes the Page"})

    assert data["waived"] == [
        {"operation": FB_PAGE, "platform": "facebook", "reason": "changes the Page"},
        {"operation": IG_GET, "platform": "instagram", "reason": "the test Instagram account has no post"},
    ]
    assert [row["operation"] for row in data["operations"]] == [IG_LIST]


def test_a_new_run_keeps_earlier_rows_and_waivers_and_drops_operations_that_are_gone():
    earlier = a_run()
    earlier.passed(FB_PAGE)
    earlier.failed(IG_GET, ValueError("bad"))
    previous = acceptance.merged({}, earlier, operations=SMALL, waived={})
    previous["waived"] = [
        {"operation": IG_PROFILE, "platform": "instagram", "reason": "waived by hand"},
        {"operation": IG_LIST, "platform": "instagram", "reason": "no posts last time"},
        {"operation": "instagram post teleport", "platform": "instagram", "reason": "removed"},
    ]
    previous["operations"].append({**previous["operations"][0], "operation": "facebook page teleport"})

    later = Run(os="TestOS-2", source="NEWHASH", clock=lambda: NOW)
    later.passed(IG_GET)
    later.passed(IG_LIST)
    data = acceptance.merged(previous, later, operations=SMALL, waived={})

    rows = {row["operation"]: row for row in data["operations"]}
    assert set(rows) == {FB_PAGE, IG_GET, IG_LIST}
    assert rows[FB_PAGE]["source_hash"] == "HASH"
    assert rows[IG_GET] | {"time": None} == rows[IG_GET] | {
        "result": "passed",
        "error": None,
        "os": "TestOS-2",
        "source_hash": "NEWHASH",
        "time": None,
    }
    assert data["waived"] == [{"operation": IG_PROFILE, "platform": "instagram", "reason": "waived by hand"}]


def test_the_file_round_trips_and_a_missing_file_is_empty(tmp_path):
    file = tmp_path / ".github" / "live-acceptance.json"
    assert acceptance.load(file) == {}
    run = a_run()
    run.passed(IG_LIST)
    data = acceptance.merged({}, run, operations=SMALL, waived={})
    acceptance.save(file, data)
    assert acceptance.load(file) == data
    assert file.read_text().endswith("}\n")


# The release gate


def gate(data: dict, current: str = "HASH") -> list[str]:
    return acceptance.problems(data, operations=SMALL, current=current)


def test_the_gate_passes_when_every_operation_passed_on_this_source_or_is_waived():
    run = a_run()
    for name in (IG_LIST, IG_GET, FB_PAGE):
        run.passed(name)
    data = acceptance.merged({}, run, operations=SMALL, waived={IG_PROFILE: "needs a human"})
    assert gate(data) == []


def test_the_gate_names_each_operation_that_is_failed_stale_or_untested():
    run = a_run()
    run.passed(IG_LIST)
    run.failed(IG_GET, Forbidden("Meta says no.", details={"meta": {"code": 10}}))
    data = acceptance.merged({}, run, operations=SMALL, waived={})
    data["operations"].append({**data["operations"][1], "operation": FB_PAGE, "source_hash": "OLD"})

    assert gate(data) == [
        "facebook page get: passed on another source tree (OLD), not this one (HASH)",
        "instagram post get: failed on this source tree: forbidden (Meta code 10): Meta says no.",
        "instagram profile get: never run live",
    ]


def test_the_gate_takes_a_pass_on_an_older_source_as_untested():
    run = a_run()
    for name in SMALL:
        run.passed(name)
    data = acceptance.merged({}, run, operations=SMALL, waived={})
    assert len(gate(data, current="CHANGED")) == len(SMALL)


def test_a_waiver_needs_a_reason():
    run = a_run()
    for name in (IG_LIST, IG_GET, FB_PAGE):
        run.passed(name)
    data = acceptance.merged({}, run, operations=SMALL, waived={})
    data["waived"] = [{"operation": IG_PROFILE, "platform": "instagram", "reason": " "}]
    assert gate(data) == ["instagram profile get: never run live"]


def test_the_gate_script_exits_1_with_the_problems_and_0_when_clean(tmp_path, capsys, monkeypatch):
    file = tmp_path / "live-acceptance.json"
    monkeypatch.setattr(acceptance, "every_operation", lambda: SMALL)
    monkeypatch.setattr(acceptance, "source_hash", lambda root=None: "HASH")

    assert acceptance.main([str(file)]) == 1
    assert "no live acceptance file" in capsys.readouterr().err

    run = a_run()
    run.passed(IG_LIST)
    acceptance.save(file, acceptance.merged({}, run, operations=SMALL, waived={}))
    assert acceptance.main([str(file)]) == 1
    err = capsys.readouterr().err
    assert "3 of 4 operations are neither passed on this source tree nor waived" in err
    assert "instagram post get: never run live" in err

    for name in (IG_GET, FB_PAGE, IG_PROFILE):
        run.passed(name)
    acceptance.save(file, acceptance.merged({}, run, operations=SMALL, waived={}))
    assert acceptance.main([str(file)]) == 0
    assert "4 operations passed on this source tree, 0 waived" in capsys.readouterr().out


def test_a_damaged_file_fails_the_gate(tmp_path, capsys):
    file = tmp_path / "live-acceptance.json"
    file.write_text("{not json")
    assert acceptance.main([str(file)]) == 1
    assert "not valid JSON" in capsys.readouterr().err


def test_the_release_workflow_runs_the_gate_before_building():
    workflow = (acceptance.ROOT / ".github" / "workflows" / "release.yml").read_text()
    build = workflow.split("\n  build:\n", 1)[1].split("\n  publish:\n", 1)[0]
    assert "python -m tests.live.acceptance" in build
    assert build.index("python -m tests.live.acceptance") < build.index("uv build")


def test_ci_never_runs_the_live_suite():
    ci = (acceptance.ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "SKIT_LIVE" not in ci


# Opting in


def test_the_suite_runs_only_with_skit_live_and_never_in_ci():
    assert not harness.enabled({})
    assert not harness.enabled({"SKIT_LIVE": "0"})
    assert not harness.enabled({"SKIT_LIVE": "1", "CI": "true"})
    assert harness.enabled({"SKIT_LIVE": "1"})


def test_writes_need_their_own_opt_in():
    assert not harness.writes_enabled({"SKIT_LIVE": "1"})
    assert harness.writes_enabled({"SKIT_LIVE": "1", "SKIT_LIVE_WRITES": "1"})


def test_without_skit_live_pytest_collects_nothing_from_the_live_suite():
    # The conftest decides once, at import, from the environment pytest started with (this run has no SKIT_LIVE).
    from .live import conftest

    assert conftest.collect_ignore_glob == ["test_*.py"]


# Steps


def fake_op(platform: str, noun: str, verb: str, safety: str = "read", pacing=None, body=None):
    def op(asset=None, **kwargs):
        op.calls.append({**kwargs, "asset": asset})
        return body(**kwargs) if body else SimpleNamespace(id="R1")

    op.calls = []
    op.__operation__ = OperationInfo(PLATFORMS[platform], noun, verb, safety, pacing, (), False)
    return op


def refusing(error: Exception):
    def body(**kwargs):
        raise error

    return body


def a_context(**assets) -> Context:
    return Context(assets={"instagram": "@test", **assets}, settings={})


def test_a_step_calls_its_operation_as_the_test_asset_and_records_the_pass():
    op = fake_op("instagram", "post", "get")
    ctx, run = a_context(), a_run()
    ctx.found[("instagram", "post")] = "P1"

    outcome = harness.run_step(Step(op, lambda c: {"post": c.find("instagram", "post")}), ctx, run)

    assert outcome.status == "passed"
    assert op.calls == [{"post": "P1", "asset": "@test"}]
    assert run.results[IG_GET]["result"] == "passed"


def test_what_a_step_keeps_feeds_later_steps():
    listing = SimpleNamespace(items=[SimpleNamespace(id="P1", kind="photo"), SimpleNamespace(id="P2", kind="reel")])
    op = fake_op("instagram", "post", "list", body=lambda **kwargs: listing)
    ctx = a_context()
    keep = {"post": lambda r: r.items[0].id, "reel": lambda r: next((i.id for i in r.items if i.kind == "reel"), None)}

    harness.run_step(Step(op, keep=keep), ctx, a_run())

    assert ctx.found == {("instagram", "post"): "P1", ("instagram", "reel"): "P2"}


def test_a_step_whose_target_the_account_lacks_waives_the_operation_and_calls_nothing():
    op = fake_op("instagram", "post", "get")
    run = a_run()

    outcome = harness.run_step(Step(op, lambda c: {"post": c.find("instagram", "post")}), a_context(), run)

    assert (outcome.status, outcome.message) == ("waived", "the test Instagram account has no post")
    assert op.calls == []
    assert run.waivers == {IG_GET: "the test Instagram account has no post"}


def test_a_step_after_a_failed_one_is_skipped_not_waived():
    failing = fake_op("instagram", "post", "list", body=refusing(Forbidden("No.")))
    getting = fake_op("instagram", "post", "get")
    ctx, run = a_context(), a_run()

    assert harness.run_step(Step(failing, keep={"post": lambda r: "P1"}), ctx, run).status == "failed"
    outcome = harness.run_step(Step(getting, lambda c: {"post": c.find("instagram", "post")}), ctx, run)

    assert outcome.status == "skipped"
    assert getting.calls == []
    assert run.waivers == {}


def test_a_platform_without_a_named_test_asset_is_skipped_and_left_unrecorded():
    op = fake_op("threads", "profile", "get")
    run = a_run()
    outcome = harness.run_step(Step(op), a_context(), run)
    assert outcome.status == "skipped"
    assert "SKIT_LIVE_TH" in outcome.message
    assert (run.results, run.waivers, op.calls) == ({}, {}, [])


def test_a_missing_setting_skips_the_step():
    op = fake_op("instagram", "story", "create", "write", "publish")
    outcome = harness.run_step(Step(op, lambda c: {"media": c.setting("SKIT_LIVE_IMAGE")}), a_context(), a_run())
    assert (outcome.status, outcome.message) == ("skipped", "set SKIT_LIVE_IMAGE to run it")


def test_a_result_that_fails_its_check_fails_the_operation():
    op = fake_op("instagram", "audio", "search", body=lambda **kwargs: SimpleNamespace(items=[]))
    run = a_run()
    outcome = harness.run_step(Step(op, check=lambda r: None if r.items else "no audio found"), a_context(), run)
    assert outcome.status == "failed"
    assert run.results["instagram audio search"]["error"] == {"type": "Unexpected", "message": "no audio found"}


def test_a_meta_refusal_fails_the_step_with_meta_s_error():
    op = fake_op("instagram", "post", "get", body=refusing(Forbidden("Meta says no.", details={"meta": {"code": 200}})))
    run = a_run()
    outcome = harness.run_step(Step(op, lambda c: {"post": "P1"}), a_context(), run)
    assert outcome.status == "failed"
    assert "Meta says no." in outcome.message
    assert run.results[IG_GET]["error"]["code"] == 200


def test_what_a_write_makes_is_deleted_at_the_end_unless_a_step_deleted_it():
    made = iter(["N1", "N2"])
    create = fake_op(
        "instagram", "post", "create", "write", "publish", body=lambda **kw: SimpleNamespace(id=next(made))
    )

    def delete(post, *, confirm=None, asset=None):
        delete.calls.append({"post": post, "confirm": confirm, "asset": asset})

    delete.calls = []
    delete.__operation__ = OperationInfo(PLATFORMS["instagram"], "post", "delete", "delete", None, (), False)
    ctx, run = a_context(), a_run()

    harness.run_step(Step(create, makes="test post", undo=delete), ctx, run)
    harness.run_step(Step(create, makes="other post", undo=delete), ctx, run)
    assert ctx.take("instagram", "test post") == "N1"
    harness.run_step(Step(delete, lambda c: {"post": "N1", "confirm": "N1"}), ctx, run)
    assert [leftover.id for leftover in ctx.leftovers] == ["N2"]

    harness.clean_up(ctx, run)

    assert delete.calls[-1] == {"post": "N2", "confirm": "N2", "asset": "@test"}
    assert ctx.leftovers == []


def test_a_write_step_after_a_failed_create_is_skipped():
    comment = fake_op("instagram", "comment", "create", "write", "reply")
    outcome = harness.run_step(Step(comment, lambda c: {"post": c.take("instagram", "p")}), a_context(), a_run())
    assert outcome.status == "skipped"
    assert comment.calls == []


# Pacing


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_writes_of_a_kind_on_one_asset_are_spaced_by_the_skill_s_defaults():
    clock = Clock()
    notes: list[str] = []
    pacer = harness.Pacer(clock=clock, sleep=clock.sleep, notify=notes.append)

    with pacer.write("instagram @test", "publish"):
        pass
    with pacer.write("instagram @test", "reply"):
        pass
    clock.now += 10
    with pacer.write("instagram @test", "reply"):
        pass
    with pacer.write("threads @test", "publish"):
        pass
    clock.now += 60
    with pacer.write("instagram @test", "publish"):
        pass

    assert clock.slept == [20.0, 15 * 60 - 20 - 10 - 60]
    assert notes[-1] == "Waiting 14 min before the next publish on instagram @test."


def test_a_failed_write_still_counts_for_the_spacing():
    clock = Clock()
    pacer = harness.Pacer(clock=clock, sleep=clock.sleep)
    with contextlib.suppress(RuntimeError), pacer.write("a", "reply"):
        raise RuntimeError
    with pacer.write("a", "reply"):
        pass
    assert clock.slept == [30.0]


def test_the_plan_statement_counts_the_writes_and_states_the_spacing():
    publish = fake_op("instagram", "post", "create", "write", "publish")
    reply = fake_op("instagram", "comment", "create", "write", "reply")
    delete = fake_op("instagram", "post", "delete", "delete")
    th_publish = fake_op("threads", "post", "create", "write", "publish")
    plan = {
        "instagram": [[Step(publish), Step(reply), Step(reply), Step(delete)], [Step(publish), Step(delete)]],
        "threads": [[Step(th_publish)]],
    }

    text = harness.statement(plan, a_context())

    assert text == (
        "The live writes act as your test accounts and delete what they make:\n"
        "  instagram as @test: up to 2 posts, 2 comments or replies, 2 deletes\n"
        "Posts go about 15 min apart per account, everything else about 30 s apart: about 17 min in all."
    )


def test_the_conftest_asks_with_the_plan_s_own_statement():
    text = harness.statement(WRITES, Context(assets={IG: "@a", "facebook": "Page", "threads": "@t"}, settings={}))
    assert "  instagram as @a: up to 3 posts" in text
    assert "  facebook as Page: up to 3 posts" in text
    assert "  threads as @t: up to 3 posts" in text
    assert "Posts go about 15 min apart per account, everything else about 30 s apart" in text


# The plan


IG = "instagram"


def write_steps(platform: str) -> list[Step]:
    return [step for steps in WRITES[platform] for step in steps]


def test_every_operation_is_called_live_or_waived_with_a_reason_and_never_both():
    every = set(acceptance.every_operation())
    called = plan.covered()
    assert called | set(WAIVED) == every
    assert called & set(WAIVED) == set()
    assert all(reason.strip() for reason in WAIVED.values())


def test_the_default_run_only_reads():
    assert {info(step.op).safety for step in READS} == {"read"}
    assert {step.kind for step in READS} == {None}


def test_every_read_operation_runs_at_least_once_per_platform_without_writes():
    reads = {name for name, meta in acceptance.every_operation().items() if meta.safety == "read"}
    assert {step.name for step in READS} == reads


def test_the_writes_stay_within_the_publish_budget_per_platform():
    assert set(WRITES) == {"instagram", "facebook", "threads"}
    for platform in WRITES:
        kinds = [step.kind for step in write_steps(platform)]
        assert 0 < kinds.count("publish") <= harness.BUDGET, platform
        assert None not in kinds
        assert {step.platform for step in write_steps(platform)} == {platform}


def test_everything_a_write_makes_is_deleted_by_a_later_step_and_otherwise_at_the_end():
    for platform in WRITES:
        steps = write_steps(platform)
        for index, step in enumerate(steps):
            if step.makes:
                assert step.undo is not None, step.id
                deletes = [s for s in steps[index + 1 :] if s.op is step.undo and s.label == step.makes]
                assert deletes, f"{step.id} makes a {step.makes} no later step deletes"


def test_the_reads_reach_the_shapes_earlier_tickets_guessed():
    variants = {step.id for step in READS}
    assert {
        "instagram post list [past one page of 100]",
        "instagram post list [cursor]",
        "instagram post list [since and until]",
        "instagram post list [business discovery]",
        "instagram post list [insights]",
        "instagram profile get [business discovery]",
        "instagram hashtag searched",
        "instagram audio search",
        "instagram post live",
        "instagram post insights [reel]",
        "instagram story insights",
        "instagram comment list",
        "facebook post get",
        "facebook post list [since and until]",
        "facebook page insights [breakdown]",
        "facebook post insights [video or reel]",
        "facebook comment list",
        "threads post list [ghost posts]",
        "threads post search",
        "threads reply pending",
        "threads reply list [whole conversation]",
    } <= variants


def test_writes_start_only_on_a_yes():
    asked: list[str] = []
    assert harness.ask("Plan.", lambda prompt: asked.append(prompt) or "y")
    assert harness.ask("Plan.", lambda prompt: " Yes ")
    assert not harness.ask("Plan.", lambda prompt: "")
    assert not harness.ask("Plan.", lambda prompt: "sure, later")
    assert asked == ["Plan.\nStart? [y/N] "]
