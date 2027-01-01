from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from ownerclan_API.config import load_config
from ownerclan_API.persistence.storage import load_state
from ownerclan_API.workflows import bootstrap as bs, history_sync as hs
from tests.unit.ownerclan.test_history_workflows import Client, history, page
from tests.unit.ownerclan.test_ownerclan_workflow import _config, _item


def test_shipped_config_and_explicit_disable(tmp_path):
    cfg = load_config(Path("ownerclan_API/config/config.yaml"))
    assert cfg.incremental.prefetch_pages and cfg.incremental.batch_detail_writes
    path = tmp_path / "test.yaml"
    path.write_text("incremental: {prefetch_pages: false, batch_detail_writes: false}")
    cfg = load_config(path)
    assert not cfg.incremental.prefetch_pages and not cfg.incremental.batch_detail_writes
    path.write_text('incremental: {prefetch_pages: "false"}')
    with pytest.raises(ValueError, match="prefetch_pages"):
        load_config(path)


@pytest.fixture(params=["bootstrap", "daily"])
def scan(request, tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    cfg = replace(cfg, incremental=replace(cfg.incremental, prefetch_pages=True))
    catalogue = request.param == "bootstrap"
    checkpoint = cfg.output.state_dir / ("bootstrap-state.json" if catalogue else "incremental-state.json")
    monkeypatch.setattr(bs, "collect_history", lambda *a, **kw:
                        {"status": "completed", "eventCollectionComplete": True})
    monkeypatch.setattr(hs, "request_refreshes", lambda *a, **kw: None)
    root = "allItems" if catalogue else "itemHistories"
    first = page([_item("A") if catalogue else history(key="A")], more=True, cursor="next", root=root)
    last = page([_item("B") if catalogue else history(key="B")], root=root)

    def run(*, fail=None, limit=None, resume=False):
        reading, saving = Event(), Event()
        class Source(Client):
            def graphql(self, query):
                if 'after: "next"' in query and not resume:
                    reading.set()
                    assert saving.wait(3)
                return super().graphql(query)

        client = Source(last) if resume else Source(first, TimeoutError() if fail == "read" else last)

        def write(*args, **kwargs):
            if not resume and limit is None:
                saving.set()
                assert reading.wait(3)
            if fail == "write":
                raise RuntimeError("save failure")
            return {"snapshotCount": 1, "confirmed_count": 1}

        monkeypatch.setattr(bs, "save_products_with_raw_samples_if_enabled", write)
        monkeypatch.setattr(hs, "save_events", write)
        if catalogue:
            result = bs.bootstrap(tmp_path, cfg, client=client, page_limit=limit)
        else:
            result = hs.collect_history(tmp_path, cfg, connection=object(), client=client, page_limit=limit)
        state = load_state(checkpoint)
        return result, client.queries, state.get("pendingHistory", state)
    return run


def test_read_overlaps_write_without_extra_calls(scan):
    result, queries, _ = scan()
    assert result["status"] == "completed"
    assert len(queries) == 2 and 'after: "next"' in queries[1]


def test_no_read_beyond_page_limit(scan):
    result, queries, state = scan(limit=1)
    assert result["status"] == "paused" and state["after"] == "next"
    assert len(queries) == 1


def test_partial_history_limit_does_not_issue_speculative_request(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    cfg = replace(cfg, incremental=replace(cfg.incremental, prefetch_pages=True))
    client = Client(page([history(key="A"), history(key="B")], more=True, cursor="next"))
    monkeypatch.setattr(hs, "save_events", lambda *a, **kw: {"confirmed_count": 1})
    monkeypatch.setattr(hs, "request_refreshes", lambda *a, **kw: None)
    result = hs.collect_history(tmp_path, cfg, connection=object(), client=client, item_limit=1)
    assert result["reason"] == "item_limit_reached" and len(client.queries) == 1
    state = load_state(cfg.output.state_dir / "incremental-state.json")
    assert state["pendingHistory"]["after"] == "0"


@pytest.mark.parametrize("fail", ["read", "write"])
def test_resume_uses_last_confirmed_cursor(scan, fail):
    result, _, state = scan(fail=fail)
    assert result["status"] == "failed"
    assert state["after"] == ("next" if fail == "read" else None)
    result, queries, _ = scan(resume=fail == "read")
    assert result["status"] == "completed"
    assert ('after: "next"' in queries[0]) == (fail == "read")
