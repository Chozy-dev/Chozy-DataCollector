import json
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
import pytest

from domeggook_API.persistence.storage import save_state
from product_data_collector.operations import sample


def test_default_sample_plan_has_no_side_effects(capsys, monkeypatch):
    initialize = Mock()
    monkeypatch.setattr(sample, "initialize", initialize)
    assert sample.main(["--run-id", "bedtime"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["maxPagesPerSupplierPerPhase"] == 100
    assert output["maxMinutes"] == 360
    initialize.assert_not_called()


def test_sample_rejects_more_than_six_hours(capsys):
    with pytest.raises(SystemExit) as exc:
        sample.main(["--run-id", "too-long", "--minutes", "361", "--execute"])
    assert exc.value.code == 2
    assert "1–360 minutes" in capsys.readouterr().err


def test_ownerclan_plan_shows_reduced_request_limits(capsys):
    assert sample.main(["--run-id", "owner-baseline", "--source", "ownerclan",
                        "--ownerclan-rpm", "12", "--ownerclan-timeout", "30",
                        "--ownerclan-window-end", "2026-11-29T09:49:22.751483+00:00"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["accountRpm"] == {"ownerclan": 12}
    assert set(plan["ownerclanOperationRpm"].values()) == {12}
    assert plan["ownerclanTimeoutSeconds"] == 30
    assert plan["ownerclanDetailReadTimeoutSeconds"] == 45
    assert plan["ownerclanChangeWindow"]["from"] == "2026-11-28T09:49:22.751483+00:00"


def test_ownerclan_only_run_starts_only_requested_supplier(tmp_path, monkeypatch):
    config = tmp_path / "operations.yaml"
    config.write_text("sources:\n  ownerclan: {}\n", encoding="utf8")
    monkeypatch.setattr(sample, "ROOT", tmp_path)
    monkeypatch.setattr(sample, "load_postgres_config", Mock())
    monkeypatch.setattr(sample, "initialize", Mock(return_value=(None, None)))
    measure = Mock(return_value=True)
    monkeypatch.setattr(sample, "measure", measure)

    assert sample.main(["--run-id", "owner-retry", "--source", "ownerclan",
                        "--config", str(config), "--execute"]) == 0
    assert [call.args[0] for call in measure.call_args_list] == ["ownerclan"]
    report = sample.sample_status(tmp_path / "owner-retry")
    assert set(report) == {"run", "ownerclan"}
    assert report["run"]["accountRpm"] == {"ownerclan": 80}


def test_incremental_ownerclan_timeout_can_retry_after_initial_exhaustion(tmp_path, monkeypatch):
    def source_clients(_source, _spec, _directory, _pages, _budget, report, _stop, *,
                       ownerclan_timeout, ownerclan_window_end):
        assert ownerclan_timeout == 30
        assert ownerclan_window_end is None
        assert report.interval == 5
        assert report.state["configuredRpm"] == 12
        def collect(_conn, phase):
            report.enter(phase + "_collection")
            if phase == "initial":
                report.state["transientStreak"] = 2
                return False
            report.transient = True
            report.wait_until = Mock(return_value=True)
            assert sample.wait_owner_retry(report)
            report.wait_until.assert_called_once()
            return False
        return collect

    monkeypatch.setattr(sample, "source_clients", source_clients)
    args = SimpleNamespace(pages=1, minutes=60, ownerclan_rpm=12, ownerclan_timeout=30)
    assert not sample.measure("ownerclan", args, {}, tmp_path, None, MagicMock(), Lock(), Event())
    report = sample.sample_status(tmp_path)["ownerclan"]
    assert report["transientStreak"] == 1
    assert set(report["outcomes"]) == {"initial", "incremental"}


def test_sample_status_formats_total_time_and_keeps_stage_errors(tmp_path):
    save_state(tmp_path / "run.json", {
        "startedAt": "2026-11-28T00:00:00+00:00",
        "finishedAt": "2026-11-28T02:15:03+00:00",
        "status": "incomplete",
    })
    save_state(tmp_path / "ownerclan.json", {"wallSeconds": 8100, "stages": {
        "incremental_details": {"errorsByReason": {"ReadTimeout": 2}}
    }})
    report = sample.sample_status(tmp_path)
    assert report["run"]["elapsed"] == "2:15:03"
    assert report["ownerclan"]["elapsed"] == "2:15:00"
    assert report["ownerclan"]["stages"]["incremental_details"]["errorsByReason"] == {"ReadTimeout": 2}


def test_ownerclan_sample_keeps_retrying_due_details(tmp_path, monkeypatch):
    stop = Event()
    report = sample.Report(tmp_path / "ownerclan.json", "ownerclan", stop)
    report.state["collectionResults"] = {}
    report.enter("incremental_details")
    report.wait_until = Mock(return_value=True)
    conn = Mock()
    pending = {"status": "paused", "reason": "refresh_pending", "nextRetryAt": sample.now().isoformat()}
    complete = {"status": "completed"}
    refresh = Mock(side_effect=[pending, pending, pending, complete])
    monkeypatch.setattr(sample, "refresh_details", refresh)

    assert sample.measure_owner_details(conn, tmp_path, None, None, report, stop) == complete
    assert conn.commit.call_count == refresh.call_count == 4
    assert report.wait_until.call_count == 3


def test_owner_catalogue_stops_even_if_provider_has_more_pages(monkeypatch):
    class Client:
        calls = 0

        def graphql(self, _query):
            self.calls += 1
            return {"allItems": {
                "edges": [{"node": {"key": f"sample-{self.calls}"}, "cursor": str(self.calls)}],
                "pageInfo": {"hasNextPage": True, "endCursor": str(self.calls)},
            }}

    client, conn, report = Client(), Mock(), Mock()
    monkeypatch.setattr(sample, "normalize_item", lambda item, _now: item)
    monkeypatch.setattr(sample, "snapshot_row", lambda _source, _now, item: item)
    persist = Mock()
    monkeypatch.setattr(sample.product_snapshot_batch, "save_product_batch", persist)
    assert sample.owner_catalogue(conn, client, 500, 2, report, Event())
    assert client.calls == persist.call_count == 2
    assert conn.commit.call_count == 2
