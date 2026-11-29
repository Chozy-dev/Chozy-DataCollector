from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock

from domeggook_API.persistence.storage import load_state
from product_data_collector.operations import sample
from product_data_collector.persistence.migrations import apply_migration
from tests.integration.test_domeggook import Details, page, signal


def test_sample_caps_both_domeggook_phases_and_scores_partial_pages(db, db_factory, tmp_path, monkeypatch):
    for migration in sample.MIGRATIONS:
        apply_migration(db, migration)
    result = page([signal("30")], [30])
    result["data"]["totalCount"] = 10000
    search = Mock(return_value=result)
    private = SimpleNamespace(session=object(), search=search)
    details = Details()
    details._session = object()
    monkeypatch.setattr(sample, "private_api_key", lambda: "fixture")
    monkeypatch.setattr(sample, "PrivateSyncClient", lambda *_args, **_kwargs: private)
    monkeypatch.setattr(sample, "PrivateDetailClient", lambda *_args, **_kwargs: details)
    spec = {"account": "fixture", "provider_timezone": "Asia/Seoul"}
    assert sample.measure("domeggook", SimpleNamespace(pages=1, minutes=60), spec, tmp_path, db_factory,
                          db_factory, Lock(), Event())
    report = load_state(tmp_path / "domeggook.json")
    assert search.call_count == 2
    assert report["stages"]["initial_collection"]["processed"] == 1
    assert report["stages"]["incremental_collection"]["processed"] == 1
    assert report["stages"]["initial_collection"]["apiReportedTotal"] == 10000
    assert report["stages"]["incremental_publication"]["processed"] == 1
    assert report["maxMinutes"] == 60
    assert report["collectionResults"]["incremental"]["reason"] == "page_limit"
    assert set(report["requestedChangeWindow"]) == {"from", "to"}
