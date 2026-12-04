"""The write ledger: every paced write and every Meta limit lands in state/writes.json, and writes only warn."""

import json
import stat
import threading
from datetime import UTC, datetime, timedelta

import pytest

from social_kit.cli import main
from social_kit.core.operation import operation
from social_kit.instagram import PLATFORM

from .fakes import IG_ID, PAGE_TOKEN, ig_comment, meta_error, write_login

POST = "17900000000000001"
GRAPH = "graph.facebook.com/v26.0"


@pytest.fixture
def logged_in(config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("POST", f"{GRAPH}/{POST}/comments", {"id": "4"})
    fake_graph.on("GET", f"{GRAPH}/4", ig_comment("4"))
    return config_dir


def comment(capsys) -> tuple[int, dict, list[dict]]:
    """Exit code, the printed result (or error), and the stderr warnings."""
    code = main(["ig", "comment", "create", POST, "Thanks for the kind words!"])
    out, err = capsys.readouterr()
    lines = [json.loads(line) for line in err.splitlines()]
    warnings = [line["warning"] for line in lines if "warning" in line]
    return code, json.loads(out) if out else lines[-1], warnings


def ago(**span) -> str:
    return (datetime.now(UTC) - timedelta(**span)).isoformat().replace("+00:00", "Z")


def seed(config_dir, *, writes=(), limits=()) -> None:
    path = config_dir / "state" / "writes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"writes": list(writes), "limits": list(limits)}))


def ledger(config_dir) -> dict:
    return json.loads((config_dir / "state" / "writes.json").read_text())


def write(at: str, kind: str = "reply", asset: str = IG_ID) -> dict:
    return {"asset": asset, "kind": kind, "at": at}


def test_a_write_is_recorded_without_content_or_tokens(capsys, logged_in):
    code, _, warnings = comment(capsys)

    assert (code, warnings) == (0, [])
    [entry] = ledger(logged_in)["writes"]
    assert (entry["asset"], entry["kind"]) == (IG_ID, "reply")
    assert datetime.now(UTC) - datetime.fromisoformat(entry["at"]) < timedelta(seconds=5)
    text = (logged_in / "state" / "writes.json").read_text()
    assert "kind words" not in text
    assert PAGE_TOKEN not in text
    assert stat.S_IMODE((logged_in / "state" / "writes.json").stat().st_mode) == 0o600


def test_reads_are_not_recorded(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}/comments", {"data": []})

    assert main(["ig", "comment", "list", POST]) == 0
    assert not (logged_in / "state" / "writes.json").exists()


def test_the_result_carries_the_pace_before_it(capsys, logged_in):
    seed(logged_in, writes=[write(ago(minutes=50)), write(ago(minutes=10), "publish"), write(ago(hours=2))])

    _, result, _ = comment(capsys)

    pacing = result["details"]["pacing"]
    assert pacing["writes_last_hour"] == 2
    assert datetime.now(UTC) - datetime.fromisoformat(pacing["last_write"]) == pytest.approx(
        timedelta(minutes=10), abs=timedelta(seconds=5)
    )
    assert "limit" not in pacing


def test_the_fourth_quick_write_in_a_row_warns_but_still_goes_out(capsys, logged_in, fake_graph):
    seed(logged_in, writes=[write(ago(seconds=50)), write(ago(seconds=25)), write(ago(seconds=5))])

    code, result, warnings = comment(capsys)

    assert code == 0
    assert fake_graph.calls[0].method == "POST"
    [warning] = warnings
    assert warning["reason"] == "recent_writes"
    assert "@language_ranch" in warning["message"]
    assert warning["details"]["writes_last_hour"] == 3
    assert result["details"]["pacing"]["writes_last_hour"] == 3
    assert len(ledger(logged_in)["writes"]) == 4


@pytest.mark.parametrize(
    "writes",
    [
        [write(ago(seconds=95)), write(ago(seconds=60)), write(ago(seconds=31))],
        [write(ago(seconds=90)), write(ago(seconds=20)), write(ago(seconds=5))],
        [write(ago(seconds=20), "publish"), write(ago(seconds=10), "dm"), write(ago(seconds=5))],
        [write(ago(seconds=20), asset="1"), write(ago(seconds=10), asset="1"), write(ago(seconds=5), asset="1")],
    ],
    ids=["spaced", "a-gap-breaks-the-run", "other-kinds", "other-asset"],
)
def test_writes_spaced_out_or_of_another_kind_or_asset_stay_quiet(capsys, logged_in, writes):
    seed(logged_in, writes=writes)

    _, _, warnings = comment(capsys)

    assert warnings == []


def limit(until: str, reason: str = "rate_limit", asset: str = IG_ID) -> dict:
    return {"asset": asset, "kind": "reply", "reason": reason, "at": ago(minutes=5), "until": until}


def test_a_limit_still_in_effect_warns_once_and_the_write_still_goes_out(capsys, logged_in, fake_graph):
    until = ago(minutes=-20)
    seed(
        logged_in,
        writes=[write(ago(seconds=15)), write(ago(seconds=10)), write(ago(seconds=5))],
        limits=[limit(until, "blocked_by_meta")],
    )

    code, result, warnings = comment(capsys)

    assert code == 0
    assert fake_graph.calls
    [warning] = warnings
    assert warning["reason"] == "limit_in_effect"
    assert "blocked_by_meta" in warning["message"]
    pacing = result["details"]["pacing"]
    assert pacing["limit"] == "blocked_by_meta"
    assert datetime.fromisoformat(pacing["limit_until"]) == datetime.fromisoformat(until)


@pytest.mark.parametrize(
    "limits", [[limit(ago(minutes=1))], [limit(ago(minutes=-20), asset="1")]], ids=["ended", "other-asset"]
)
def test_a_limit_that_ended_or_is_on_another_asset_is_quiet(capsys, logged_in, limits):
    seed(logged_in, limits=limits)

    _, result, warnings = comment(capsys)

    assert warnings == []
    assert "limit" not in result["details"]["pacing"]


def test_a_rate_limit_is_recorded_with_metas_wait(capsys, logged_in, fake_graph):
    usage = {"1": [{"type": "instagram", "call_count": 100, "estimated_time_to_regain_access": 5}]}
    headers = {"X-Business-Use-Case-Usage": json.dumps(usage)}
    fake_graph.respond("POST", f"{GRAPH}/{POST}/comments", meta_error(80002, "Too many calls.", headers=headers))

    code, _, _ = comment(capsys)

    assert code == 5
    [entry] = ledger(logged_in)["limits"]
    assert (entry["asset"], entry["reason"], entry["retry_after"]) == (IG_ID, "rate_limit", 300)
    end = datetime.fromisoformat(entry["until"]) - datetime.fromisoformat(entry["at"])
    assert end == timedelta(seconds=300)
    assert ledger(logged_in)["writes"] == []


@pytest.mark.parametrize(("code", "subcode", "reason"), [(368, None, "blocked_by_meta"), (9, 2207042, "publish_limit")])
def test_blocks_and_publish_limits_without_a_wait_count_for_an_hour(
    capsys, logged_in, fake_graph, code, subcode, reason
):
    fake_graph.respond("POST", f"{GRAPH}/{POST}/comments", meta_error(code, subcode=subcode))

    comment(capsys)

    [entry] = ledger(logged_in)["limits"]
    assert (entry["reason"], entry["retry_after"]) == (reason, 3600)


def test_a_rate_limit_on_a_read_is_recorded_too(capsys, logged_in, fake_graph):
    fake_graph.error("GET", f"{GRAPH}/{POST}/comments", code=4)

    assert main(["ig", "comment", "list", POST]) == 5
    assert ledger(logged_in)["limits"][0]["reason"] == "rate_limit"


def test_other_failures_record_nothing(capsys, logged_in, fake_graph):
    fake_graph.error("POST", f"{GRAPH}/{POST}/comments", code=100)

    code, _, _ = comment(capsys)

    assert code == 2
    assert not (logged_in / "state" / "writes.json").exists()


def test_entries_older_than_a_day_are_dropped(capsys, logged_in):
    seed(logged_in, writes=[write(ago(hours=25)), write(ago(hours=23))], limits=[limit(ago(hours=24, minutes=5))])

    comment(capsys)

    assert len(ledger(logged_in)["writes"]) == 2
    assert ledger(logged_in)["limits"] == []


def test_a_damaged_ledger_starts_over(capsys, logged_in):
    (logged_in / "state").mkdir()
    (logged_in / "state" / "writes.json").write_text("{not json")

    code, _, _ = comment(capsys)

    assert code == 0
    assert len(ledger(logged_in)["writes"]) == 1


def test_a_symlinked_ledger_is_never_followed_and_only_warned_about(capsys, logged_in, fake_graph, tmp_path):
    (tmp_path / "elsewhere.json").write_text("{}")
    (logged_in / "state").mkdir()
    (logged_in / "state" / "writes.json").symlink_to(tmp_path / "elsewhere.json")

    code, _, warnings = comment(capsys)

    assert code == 0
    assert [warning["reason"] for warning in warnings] == ["ledger_unusable", "ledger_unwritable"]
    assert "symlink" in warnings[0]["message"]
    assert fake_graph.calls
    assert (tmp_path / "elsewhere.json").read_text() == "{}"


def test_an_unreadable_ledger_only_warns(capsys, logged_in, fake_graph):
    seed(logged_in)
    (logged_in / "state" / "writes.json").chmod(0)

    code, _, warnings = comment(capsys)

    assert code == 0
    assert warnings[0]["reason"] == "ledger_unusable"
    assert fake_graph.calls


def test_parallel_writers_lose_no_entry(logged_in, registry):
    @operation(platform=PLATFORM, noun="test", verb="write", safety="write", pacing="dm")
    def send() -> None:
        """Send nothing."""

    threads = [threading.Thread(target=send) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(ledger(logged_in)["writes"]) == 20
