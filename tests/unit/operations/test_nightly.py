from datetime import datetime, timedelta, timezone
from threading import Event

from domeggook_API.persistence.storage import load_state
from product_data_collector.operations import nightly_report as nightly


def test_retry_wait_survives_shutdown_and_uses_longer_provider_delay(tmp_path, monkeypatch):
    current = datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(nightly, "now", lambda: current)
    stop = Event()
    path = tmp_path / "source.json"
    report = nightly.Report(path, "ownerclan", stop)
    report.enter("history")
    report.http(status=503, retry_after="180")
    at, reason = nightly.retry_decision(report, {})
    assert at == current + timedelta(seconds=180)
    report.finish_attempt()
    stop.set()
    assert not report.wait_until(at, "history", reason)
    assert load_state(path)["retryAt"] == at.isoformat()

    monkeypatch.setattr(nightly, "now", lambda: at)
    resumed = nightly.Report(path, "ownerclan", Event())
    assert resumed.resume_wait()
    assert resumed.state["stages"]["history"]["retryWaitSeconds"] == 180
    assert "retryAt" not in load_state(path)


def test_quota_block_is_not_treated_as_a_transient_retry(tmp_path):
    report = nightly.Report(tmp_path / "source.json", "domeggook", Event())
    report.enter("catalogue")
    report.http(status=429, retry_after="120")
    report.budget_stopped("provider_restricted")
    assert nightly.retry_decision(report, {}) == (None, "provider_restricted")
    assert report.state["stages"]["catalogue"]["restrictionSignals"] == 1
    assert nightly.budget_reset("exhausted:minute", datetime(2026, 11, 28, 0, 0, 12, tzinfo=timezone.utc)) == (
        datetime(2026, 11, 28, 0, 1, tzinfo=timezone.utc)
    )


def test_ownerclan_both_transient_checks_wait_one_minute(tmp_path, monkeypatch):
    current = datetime(2026, 11, 28, tzinfo=timezone.utc)
    monkeypatch.setattr(nightly, "now", lambda: current)
    report = nightly.Report(tmp_path / "source.json", "ownerclan", Event())
    report.http(transient=True)
    for _ in range(2):
        at, reason = nightly.retry_decision(report, {})
        assert (at, reason) == (current + timedelta(seconds=60), "transient_http")
    assert nightly.retry_decision(report, {}) == (None, "repeated_transient_failure")


def test_ownerclan_paces_each_operation_under_one_account_cap(tmp_path, monkeypatch):
    class Clock:
        tick = 10.0
        waits = []

        def is_set(self):
            return False

        def wait(self, seconds):
            self.waits.append(seconds)
            self.tick += seconds

    clock = Clock()
    monkeypatch.setattr(nightly.time, "monotonic", lambda: clock.tick)
    report = nightly.Report(tmp_path / "source.json", "ownerclan", clock)
    report.interval = 1.5
    report.operation_rates = {"itemsbykeys": 20, "itemhistories": 40}
    for query in ("itemsByKeys(keys: [])", "itemsByKeys(keys: [])", "itemHistories(first: 500)"):
        report.wait_for_slot({"query": f"query {{ {query} }}"})
        report.before_request()
    assert clock.waits == [0, 3, 1.5]


def test_ownerclan_collection_starts_at_fixed_80_rpm(tmp_path):
    report = nightly.Report(tmp_path / "source.json", "ownerclan", Event())
    for query in ("itemHistories(first: 500)", "allItems(first: 500)", "itemsByKeys(keys: [])"):
        report.wait_for_slot({"query": f"query {{ {query} }}"})
        assert report.state["currentOperationRpm"] == 80
    report.wait_for_slot({})
    assert report.state["currentOperationRpm"] == 20
    assert report.state["configuredRpm"] == 80
