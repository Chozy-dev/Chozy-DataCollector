from datetime import datetime, timezone
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock

import requests

from domeggook_API.persistence.storage import load_state
from ownerclan_API.api.client import OwnerclanApiError
from ownerclan_API.workflows.history_sync import refresh_details
from product_data_collector.operations import nightly
from product_data_collector.persistence.detail_refresh import request_refreshes
from product_data_collector.persistence.migrations import apply_migration
from tests.integration.test_domeggook import Details, page, signal
from tests.unit.ownerclan.test_ownerclan_workflow import _config, _item


def test_nightly_initial_and_incremental_use_durable_jobs(db, db_factory, tmp_path, monkeypatch):
    for name in ("stage7_supply_scoring", "stage8_operations", "stage7_history_policy_v2",
                 "stage10_scoring_performance"):
        apply_migration(db, name)

    from domeggook_API.api import client, private_sync
    response = page([signal()])
    response["data"]["totalCount"] = 1
    search = Mock(return_value=response)
    private = SimpleNamespace(session=object(), search=search)
    details = Details()
    details._session = object()
    monkeypatch.setattr(private_sync, "private_api_key", lambda: "fixture")
    monkeypatch.setattr(private_sync, "PrivateSyncClient", lambda *_args, **_kwargs: private)
    monkeypatch.setattr(client, "PrivateDetailClient", lambda *_args, **_kwargs: details)

    def home(connect, _source, job_id, _url):
        with connect() as conn:
            batch = conn.execute("SELECT read_supply_home('DOMEME',10) AS result").fetchone()["result"]
        assert batch["batchId"] == job_id + ":score"
        return {"batchId": batch["batchId"], "springChecked": False}

    monkeypatch.setattr(nightly, "verify_home", home)
    config = {
        "sources": {"domeggook": {"state_dir": str(tmp_path / "state"), "private_rpm": 100,
                                 "provider_timezone": "Asia/Seoul", "account": "dome-fixture",
                                 "config": "domeggook_API/config/config.yaml"}},
        "scoring_mode": "initial",
    }
    at = datetime.now(timezone.utc)
    args = SimpleNamespace(mode="initial", run_id="first", home_url=None)
    directory = tmp_path / "first"
    assert nightly.run_source("domeggook", directory, args, config, db_factory, at, Event(), Lock())
    report = load_state(directory / "domeggook.json")
    assert report["status"] == "completed"
    assert report["stages"]["catalogue"]["processed"] == 1
    assert report["stages"]["catalogue"]["target"] == 1
    assert report["stages"]["publication"]["processed"] == 1
    assert search.call_count == 2
    assert nightly.run_source("domeggook", directory, args, config, db_factory, at, Event(), Lock())
    assert search.call_count == 2

    args.mode, args.run_id = "incremental", "second"
    config["scoring_mode"] = "incremental"
    details.price = 210
    assert nightly.run_source("domeggook", tmp_path / "second", args, config, db_factory, at, Event(), Lock())
    assert search.call_count == 3
    assert db.execute("SELECT mode FROM scoring_runs ORDER BY completed_at").fetchall() == [
        {"mode": "initial"}, {"mode": "incremental"},
    ]


def test_ownerclan_timeout_defers_batch_and_preserves_other_results(db, tmp_path):
    import json
    import re

    keys = [f"sample-{number:03}" for number in range(101)]
    at = datetime.now(timezone.utc)
    request_refreshes(db, "ownerclan", keys, observed_at=at, scope={"test": True})

    class Client:
        calls = 0

        def graphql(self, query):
            self.calls += 1
            if self.calls == 1:
                raise OwnerclanApiError("network error") from requests.Timeout()
            requested = json.loads(re.search(r"keys: (\[.*?\])", query)[1])
            return {"itemsByKeys": [_item(key) for key in requested]}

    client = Client()
    result = refresh_details(tmp_path, _config(tmp_path), client=client, connection=db, defer_transient=True)
    assert result["status"] == "paused"
    assert result["pendingCount"] == 100
    assert result["successCount"] == 1
    assert 59 <= (datetime.fromisoformat(result["nextRetryAt"]) - at).total_seconds() < 90

    db.execute("UPDATE product_discovery_targets SET next_retry_at=now() WHERE requested_version>completed_version")
    db.commit()
    result = refresh_details(tmp_path, _config(tmp_path), client=client, connection=db, defer_transient=True)
    assert result["status"] == "completed"
    assert result["successCount"] == 100
    assert db.execute("SELECT count(*) AS count FROM products").fetchone()["count"] == 101


def test_ownerclan_detail_stops_after_two_retries(db, tmp_path):
    request_refreshes(db, "ownerclan", ["sample-key"], observed_at=datetime.now(timezone.utc),
                      scope={"test": True})
    client = Mock()
    client.graphql.return_value = {"itemsByKeys": []}
    for _ in range(3):
        result = refresh_details(tmp_path, _config(tmp_path), client=client, connection=db,
                                 defer_transient=True)
        db.execute("UPDATE product_discovery_targets SET next_retry_at=clock_timestamp()")
        db.commit()
    assert result["reason"] == "detail_retries_exhausted"
    assert result["exhaustedCount"] == 1 and "nextRetryAt" not in result
    result = refresh_details(tmp_path, _config(tmp_path), client=client, connection=db,
                             defer_transient=True)
    assert result["reason"] == "detail_retries_exhausted"
    assert client.graphql.call_count == 3
