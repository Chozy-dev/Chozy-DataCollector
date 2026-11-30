"""Measure bounded supplier samples in a separate local database."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from hashlib import sha256
from pathlib import Path
import re
import signal
from threading import Event, Lock, Timer

from dotenv import load_dotenv
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
import yaml

from domeggook_API.api.client import PrivateDetailClient
from domeggook_API.api.private_sync import PrivateSyncClient, private_api_key
from domeggook_API.api.rate_limiter import RateLimiter
from domeggook_API.persistence.storage import FileLock, load_state, save_state
from domeggook_API.workflows.product_sync import catalogue, incremental
from ownerclan_API.api.client import BULK_DETAIL_MIN_READ_TIMEOUT
from ownerclan_API.api.factory import make_client
from ownerclan_API.api.queries import all_items_query
from ownerclan_API.config import load_config
from ownerclan_API.services.normalization import extract_connection_items, normalize_item
from ownerclan_API.workflows.history_sync import collect_history, refresh_details
from product_data_collector.common.collection_state import next_page_cursor
from product_data_collector.persistence import product_snapshot_batch
from product_data_collector.persistence.migrations import apply_migration
from product_data_collector.persistence.postgres_connection import init_schema, load_postgres_config, open_connection
from product_data_collector.persistence.scoring import run_scoring
from product_data_collector.persistence.snapshot_payload import snapshot_row
from .budget import BudgetSession
from .fence import certify_collection
from .nightly_report import OWNERCLAN_OPERATION_RPM, RPM, Report, now, parse_time, retry_decision

SAMPLE_DB = "collector_nightly_sample"
ROOT = Path("artifacts/measurements/supplier-sample")
MIGRATIONS = ("stage7_supply_scoring", "stage8_operations", "stage7_history_policy_v2",
              "stage10_scoring_performance")


def initialize(settings, schema):
    if settings.host not in {"localhost", "127.0.0.1", "::1"} or settings.database == SAMPLE_DB:
        raise ValueError("Use the existing loopback Collector DB for shared API budgets")

    def budget_connect():
        return open_connection(settings)

    with budget_connect() as conn:
        if not conn.execute("SELECT to_regprocedure('block_api_account(text,text)') AS f").fetchone()["f"]:
            raise ValueError("The local Collector shared budget has not been prepared")
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (SAMPLE_DB,)).fetchone()
        conn.commit()
        if not exists:
            conn.autocommit = True
            try:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(SAMPLE_DB)))
            except psycopg.errors.DuplicateDatabase:
                pass

    sample_settings = replace(settings, database=SAMPLE_DB)

    def sample_connect():
        conn = open_connection(sample_settings)
        try:
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            conn.commit()
        except BaseException:
            conn.close()
            raise
        return conn

    with sample_connect() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        conn.commit()
        init_schema(conn)
        for migration in MIGRATIONS:
            apply_migration(conn, migration)
    return budget_connect, sample_connect


def owner_catalogue(conn, client, page_size, pages, report, stop):
    seen = set()
    cursor = None
    processed = 0
    report.progress("initial_collection", 0, page_size * pages)
    for _ in range(pages):
        if stop.is_set():
            return False
        query = all_items_query(first=page_size, after=cursor)
        for attempt in range(3):
            try:
                data = client.graphql(query)
                report.state.pop("transientStreak", None)
                break
            except Exception:
                if attempt == 2 or not wait_owner_retry(report):
                    raise
        items, info = extract_connection_items(data, "allItems")
        cursor = next_page_cursor(info, cursor, seen)
        if len(items) > page_size or cursor and not items or any(not item.get("key") for item in items):
            raise ValueError("Invalid Ownerclan catalogue page")
        observed = now().isoformat()
        rows = [snapshot_row("ownerclan", observed, normalize_item(item, observed)) for item in items]
        product_snapshot_batch.save_product_batch(conn, rows)
        conn.commit()
        processed += len(rows)
        report.progress("initial_collection", processed, page_size * pages)
        if cursor is None:
            break
        seen.add(cursor)
    return True


def wait_owner_retry(report):
    if report.stop.is_set() or report.budget_reason or not report.transient:
        return False
    at, reason = retry_decision(report, {})
    if not at:
        return False
    phase = report.stage
    report.finish_attempt()
    if not report.wait_until(at, phase, reason):
        return False
    report.reset_attempt()
    report.enter(phase)
    return True


def source_clients(source, spec, directory, pages, budget_connect, report, stop, *,
                   ownerclan_timeout=None, ownerclan_window_end=None):
    def wrap(session, api):
        return BudgetSession(session, budget_connect, spec["account"], api, observer=report)

    if source == "domeggook":
        limiter = RateLimiter(RPM[source])
        private = PrivateSyncClient(private_api_key(), rate_limiter=limiter, request_budget=None, max_retries=0)
        private.session = wrap(private.session, "private")
        details = PrivateDetailClient(private_api_key(), limiter, max_retries=0)
        details._session = wrap(details._session, "private")
        def collect(conn, phase):
            report.enter(phase + "_collection")
            def progress(_name, count, total):
                report.progress(phase + "_collection", count, min(total, pages * 100) if total is not None else pages * 100)
                if total is not None:
                    stage = report.state["stages"][phase + "_collection"]
                    stage["apiReportedTotal"] = total
                    if count:
                        stage["estimatedFullCollectionSeconds"] = round(stage["activeSeconds"] * total / count)
                    report.flush()
            options = dict(page_limit=pages, stop=stop.is_set, retry_missing=True, progress=progress)
            if phase == "initial":
                result = catalogue(conn, private, details, directory / "domeggook-catalogue.json", **options)
            else:
                end = now()
                start = end - timedelta(days=1)
                report.state["requestedChangeWindow"] = {"from": start.isoformat(), "to": end.isoformat()}
                result = incremental(conn, private, details, directory / "domeggook-changes.json",
                                     start=start.isoformat(), end=end.isoformat(),
                                     provider_timezone=spec["provider_timezone"], **options)
            report.state["collectionResults"][phase] = result
            return result["status"] == "completed" or result.get("reason") == "page_limit"
        return collect

    root = Path.cwd()
    config = load_config(Path(spec["config"]), root)
    timeout = config.request.timeout_seconds if ownerclan_timeout is None else ownerclan_timeout
    config = replace(config, request=replace(config.request, interval_seconds=0, max_retries=0,
                                             timeout_seconds=timeout),
                     output=replace(config.output, state_dir=directory / "ownerclan-state"))
    report.state.update(pageSize=config.incremental.page_size, timeoutSeconds=timeout,
                        detailReadTimeoutSeconds=max(timeout, BULK_DETAIL_MIN_READ_TIMEOUT))
    report.flush()
    client = make_client(root, config)
    client._session = wrap(client._session, "default")
    client._jwt_provider._session = wrap(client._jwt_provider._session, "auth")

    def collect(conn, phase):
        if phase == "initial":
            return owner_catalogue(conn, client, config.incremental.page_size, pages, report, stop)
        report.enter("incremental_history")
        end = ownerclan_window_end or now()
        start = end - timedelta(days=1)
        report.state["requestedChangeWindow"] = {"from": start.isoformat(), "to": end.isoformat()}
        for attempt in range(3):
            state = load_state(config.output.state_dir / "incremental-state.json")
            collected_pages = state.get("pendingHistory", {}).get("pageCount", 0)
            result = collect_history(
                root, config, client=client, connection=conn, page_limit=pages-collected_pages,
                stop=stop.is_set, date_from=start.isoformat(), date_to=end.isoformat(),
                progress=lambda _name, count, _total: report.progress(
                    "incremental_history", count, pages * config.incremental.page_size))
            report.state["collectionResults"]["incremental_history"] = result
            if result["status"] == "failed":
                failure = load_state(config.output.state_dir / "incremental-state.json").get("lastFailure", {})
                report.note_error(failure.get("type", "history_collection_failed"))
            if result["status"] == "completed" or result.get("reason") == "page_limit_reached":
                report.state.pop("transientStreak", None)
                break
            if attempt == 2 or not wait_owner_retry(report):
                return False
        report.enter("incremental_details")
        detail = measure_owner_details(conn, root, config, client, report, stop)
        return detail["status"] == "completed"
    return collect


def measure_owner_details(conn, root, config, client, report, stop):
    phase = "incremental_details"
    while True:
        detail = refresh_details(root, config, client=client, connection=conn,
                                 stop=stop.is_set, defer_transient=True,
                                 progress=report.detail_progress(phase))
        report.state["collectionResults"][phase] = detail
        # End the read transaction before waiting so PostgreSQL's now() advances at the next claim.
        conn.commit()
        if stop.is_set() or not detail.get("nextRetryAt") or report.budget_reason:
            return detail
        at, reason = retry_decision(report, {"metrics": detail})
        if not at:
            return detail
        report.finish_attempt()
        if not report.wait_until(at, phase, reason):
            return detail
        report.reset_attempt()
        report.enter(phase)


def measure(source, args, spec, directory, budget_connect, sample_connect, score_lock, stop):
    ownerclan_rpm = getattr(args, "ownerclan_rpm", None) if source == "ownerclan" else None
    report = Report(directory / (source + ".json"), source, stop, account_rpm=ownerclan_rpm)
    report.state.update(status="running", samplePages=args.pages, sampleDatabase=SAMPLE_DB,
                        maxMinutes=args.minutes, collectionResults={})
    report.flush()
    outcomes = {}
    try:
        collect = source_clients(source, spec, directory, args.pages, budget_connect, report, stop,
                                 ownerclan_timeout=getattr(args, "ownerclan_timeout", None),
                                 ownerclan_window_end=getattr(args, "ownerclan_window_end", None))
        with sample_connect() as conn:
            for phase in ("initial", "incremental"):
                if stop.is_set() or report.budget_reason:
                    break
                report.reset_attempt()
                report.state.pop("transientStreak", None)
                run_id = source + ":" + phase
                try:
                    if not collect(conn, phase):
                        outcomes[phase] = report.budget_reason or ("shutdown" if stop.is_set() else "sample_incomplete")
                        continue
                    with score_lock:
                        certify_collection(conn, source, run_id)
                        report.enter(phase + "_scoring")
                        result = run_scoring(conn, run_id=run_id, mode=phase, platform=source, as_of=now(),
                                             stop_requested=stop.is_set, progress=lambda name, count, total:
                                             report.progress(phase + "_" + name, count, total))
                    outcomes[phase] = result["status"]
                except Exception as exc:
                    conn.rollback()
                    outcomes[phase] = report.budget_reason or type(exc).__name__
                    report.note_error(outcomes[phase])
                finally:
                    report.state["outcomes"] = outcomes
                    report.finish_attempt()
    except Exception as exc:
        outcomes["setup"] = type(exc).__name__
    completed = all(outcomes.get(phase) == "completed" for phase in ("initial", "incremental"))
    report.state.update(status="completed" if completed else "incomplete", outcomes=outcomes)
    report.flush()
    return completed


def sample_status(directory):
    run = load_state(directory / "run.json")
    sources = {source: load_state(directory / (source + ".json")) for source in run.get("sources", RPM)}
    if run:
        end = run.get("finishedAt") or max(
            (state["updatedAt"] for state in sources.values() if state.get("updatedAt")),
            default=run["startedAt"],
        )
        seconds = max(0, round((parse_time(end) - parse_time(run["startedAt"])).total_seconds()))
        run.update(elapsedSeconds=seconds, elapsed=str(timedelta(seconds=seconds)))
    for state in sources.values():
        if "wallSeconds" in state:
            state["elapsed"] = str(timedelta(seconds=max(0, round(state["wallSeconds"]))))
    return {"run": run, **sources}


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source", choices=tuple(RPM), help="Measure one supplier. By default, measure both.")
    parser.add_argument("--pages", type=int, default=100)
    parser.add_argument("--minutes", type=int, default=360)
    parser.add_argument("--ownerclan-rpm", type=int, help="Override the Ownerclan sample's local request ceiling.")
    parser.add_argument("--ownerclan-timeout", type=int, help="Override the Ownerclan request timeout in seconds.")
    parser.add_argument("--ownerclan-window-end", type=parse_time,
                        help="Reuse a 24-hour Ownerclan change window ending at this ISO timestamp with offset.")
    parser.add_argument("--config", type=Path, default=Path("operations.reviewed.yaml"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--execute", action="store_true")
    action.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", args.run_id):
        parser.error("Invalid run ID")
    if not 1 <= args.pages <= 100 or not 1 <= args.minutes <= 360:
        parser.error("Use 1–100 pages and 1–360 minutes")
    if args.ownerclan_rpm is not None and not 1 <= args.ownerclan_rpm <= RPM["ownerclan"]:
        parser.error(f"Use 1–{RPM['ownerclan']} Ownerclan RPM")
    if args.ownerclan_timeout is not None and not 1 <= args.ownerclan_timeout <= 60:
        parser.error("Use 1–60 seconds for the Ownerclan timeout")
    if args.ownerclan_window_end is not None and args.ownerclan_window_end.utcoffset() is None:
        parser.error("Use a timezone offset in the Ownerclan window end")
    directory = ROOT / args.run_id
    if args.status:
        print(json.dumps(sample_status(directory), ensure_ascii=False, indent=2))
        return 0
    sources = [args.source] if args.source else list(RPM)
    account_rpm = {source: RPM[source] for source in sources}
    if "ownerclan" in sources and args.ownerclan_rpm is not None:
        account_rpm["ownerclan"] = args.ownerclan_rpm
    if not args.execute:
        plan = {"execute": False, "sources": sources, "maxPagesPerSupplierPerPhase": args.pages,
                "maxMinutes": args.minutes, "accountRpm": account_rpm,
                "database": SAMPLE_DB, "reports": str(directory)}
        if "ownerclan" in sources:
            plan["ownerclanOperationRpm"] = {
                name: min(rate, account_rpm["ownerclan"]) for name, rate in OWNERCLAN_OPERATION_RPM.items()
            }
            if args.ownerclan_timeout is not None:
                plan["ownerclanTimeoutSeconds"] = args.ownerclan_timeout
                plan["ownerclanDetailReadTimeoutSeconds"] = max(args.ownerclan_timeout, BULK_DETAIL_MIN_READ_TIMEOUT)
            if args.ownerclan_window_end is not None:
                end = args.ownerclan_window_end
                plan["ownerclanChangeWindow"] = {"from": (end - timedelta(days=1)).isoformat(), "to": end.isoformat()}
        print(json.dumps(plan))
        return 0

    stop, score_lock = Event(), Lock()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    timer = Timer(args.minutes * 60, stop.set)
    timer.daemon = True
    with FileLock(directory / "sample.lock"):
        run_path = directory / "run.json"
        if run_path.exists() or any((directory / (source + ".json")).exists() for source in RPM):
            parser.error("This sample ID already exists. Use --status or a new sample ID.")
        run = {"runId": args.run_id, "startedAt": now().isoformat(), "status": "initializing",
               "sources": sources, "pages": args.pages, "maxMinutes": args.minutes, "accountRpm": account_rpm}
        save_state(run_path, run)
        completed = False
        try:
            load_dotenv(Path.cwd() / ".env", override=False)
            specs = yaml.safe_load(args.config.read_text(encoding="utf-8"))["sources"]
            schema = "sample_" + sha256(args.run_id.encode()).hexdigest()[:24]
            budget_connect, sample_connect = initialize(load_postgres_config(Path.cwd()), schema)
            timer.start()
            run["status"] = "running"
            save_state(run_path, run)
            with ThreadPoolExecutor(max_workers=len(sources)) as pool:
                jobs = [pool.submit(measure, source, args, specs[source], directory, budget_connect,
                                    sample_connect, score_lock, stop) for source in sources]
                completed = all([job.result() for job in jobs])
        except Exception as exc:
            run["error"] = {"stage": "setup" if run["status"] == "initializing" else "execution",
                            "reason": type(exc).__name__}
        finally:
            run.update(status="completed" if completed else "incomplete", finishedAt=now().isoformat(),
                       stopRequested=stop.is_set())
            timer.cancel()
            save_state(run_path, run)
    print(directory)
    return 0 if completed else 2


if __name__ == "__main__":
    raise SystemExit(main())
