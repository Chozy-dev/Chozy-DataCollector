"""Run or resume an initial or incremental supplier measurement."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import signal
from threading import Event, Lock, Timer
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import requests
import yaml

from domeggook_API.persistence.storage import FileLock, load_state, save_state
from .adapters import execution_fingerprint, handlers
from .nightly_report import RPM, Report, now, parse_time, retry_decision
from .runner import Runner

HOME = {"domeggook": "DOMEME", "ownerclan": "OWNERCLAN"}
RETRIES = 64
REPORT_ROOT = Path("artifacts/measurements/supplier-nightly")


def verify_home(connect, source, job_id, home_url):
    with connect() as conn:
        expected = conn.execute("SELECT public.read_supply_home(%s,10) AS result", (HOME[source],)).fetchone()["result"]
    if not expected or expected.get("batchId") != job_id + ":score":
        raise ValueError("latest publication does not match this run")
    if home_url:
        response = requests.get(home_url.rstrip("/") + "/home/products/recommended",
                                params={"source": HOME[source], "size": 10}, timeout=(5, 15))
        response.raise_for_status()
        actual = response.json()["data"]
        def ranks(items):
            return [(item["rank"], item["productId"]) for item in items]
        if parse_time(actual["updatedAt"]) != parse_time(expected["updatedAt"]) or ranks(actual["items"]) != ranks(expected["items"]):
            raise ValueError("Spring home differs from the published batch")
    return {"batchId": expected["batchId"], "topCount": len(expected["items"]),
            "updatedAt": expected["updatedAt"], "springChecked": bool(home_url)}


def run_source(source, directory, args, config, connect, at, stop, score_lock):
    path = directory / (source + ".json")
    report = Report(path, source, stop)
    if report.state.get("status") == "completed" and (
        not args.home_url or report.state.get("home", {}).get("springChecked")
    ):
        return True
    tasks = [source + "-bootstrap", source] if args.mode == "initial" else [source]
    source_handlers = handlers(config, connect, stop.is_set, observer=report)
    score = source_handlers[source][1]

    def serial_score(conn, job):
        while not stop.is_set():
            if score_lock.acquire(timeout=1):
                try:
                    return score(conn, job)
                finally:
                    score_lock.release()
        return {"status": "paused", "reason": "shutdown"}

    source_handlers[source][1] = serial_score
    runner = Runner(connect, source_handlers, max_attempts=RETRIES, retry_seconds=0, stop=stop.is_set)
    try:
        if not report.resume_wait():
            report.state.update(status="paused", reason="shutdown")
            report.flush()
            return False
        for task in tasks:
            job_id = f"nightly:{args.run_id}:{task}"
            report.state.update(task=task, jobId=job_id)
            scope = {"scoring_mode": config["scoring_mode"], "config_hash": execution_fingerprint(config, task),
                     "nightly": True}
            while not stop.is_set():
                report.reset_attempt()
                report.state.update(status="running", reason=None)
                report.flush()
                if source == "domeggook":
                    report.enter("catalogue" if task.endswith("-bootstrap") else "sync")
                result = runner.run(task, at, scope, job_id)
                report.finish_attempt()
                if result == "completed":
                    report.state.pop("transientStreak", None)
                    break
                if stop.is_set():
                    break
                with connect() as conn:
                    job = conn.execute("SELECT status,attempts,error,metrics FROM ops_jobs WHERE job_id=%s",
                                       (job_id,)).fetchone() or {}
                # Runner metrics retain finished steps across retries, including old retry hints.
                # Exhaustion and scope conflicts must take precedence over those hints.
                if not job or job.get("status") == "running":
                    retry_at, reason = now() + timedelta(seconds=90), "job_lock_busy"
                elif job.get("attempts", 0) >= RETRIES or job.get("error") in {"ValueError", "attempts_exhausted"}:
                    retry_at, reason = None, job.get("error") or "attempts_exhausted"
                else:
                    retry_at, reason = retry_decision(report, job)
                if not retry_at:
                    report.state.update(status="paused", reason=reason)
                    report.flush()
                    return False
                if not report.wait_until(retry_at, report.state.get("phase"), reason):
                    break
            if stop.is_set():
                report.state.update(status="paused", reason="shutdown")
                report.flush()
                return False
        report.enter("home")
        report.state["home"] = verify_home(connect, source, job_id, args.home_url)
        report.state.update(status="completed", reason=None, elapsedToHomeSeconds=(
            now() - parse_time(report.state["startedAt"])).total_seconds())
        report.finish_attempt()
        return True
    except Exception as exc:
        report.state.update(status="failed", reason=type(exc).__name__)
        report.finish_attempt()
        return False


def run(args, config, connect, directory):
    stop = Event()
    score_lock = Lock()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    deadline = Timer(args.hours * 3600, stop.set)
    deadline.daemon = True

    with FileLock(directory / "nightly.lock"):
        manifest_path = directory / "run.json"
        manifest = load_state(manifest_path)
        with connect() as conn:
            for name in ("ops_jobs", "scoring_runs", "api_budget_policy"):
                if not conn.execute("SELECT to_regclass(%s) AS name", (name,)).fetchone()["name"]:
                    raise ValueError("Collector migrations are required")
            row = conn.execute("SELECT to_regprocedure('public.read_supply_home(text,integer)') AS name").fetchone()
            if not row["name"]:
                raise ValueError("Collector home reader migration is required")
            target = [conn.info.host, conn.info.port, conn.info.dbname, conn.info.user]
            if args.mode == "initial" and "ownerclan" in args.sources:
                from product_data_collector.persistence.postgres_connection import load_postgres_config, postgres_enabled
                legacy = load_postgres_config(Path.cwd())
                if not postgres_enabled() or target != [legacy.host, legacy.port, legacy.database, legacy.user]:
                    raise ValueError("Ownerclan bootstrap PostgreSQL settings must match the execution DSN")
            for source in args.sources:
                account = config["sources"][source]["account"]
                for api in (("private",) if source == "domeggook" else ("default", "auth")):
                    row = conn.execute("SELECT platform_integrated FROM api_budget_policy WHERE account=%s AND api=%s",
                                       (account, api)).fetchone()
                    if not row or not row["platform_integrated"]:
                        raise ValueError(f"Missing shared budget policy for {source}/{api}")
                if args.mode == "incremental" and not conn.execute(
                    "SELECT 1 FROM supply_home_published WHERE platform=%s", (source,)
                ).fetchone():
                    raise ValueError(f"Complete and publish initial scoring before incremental: {source}")
        identity = {"mode": args.mode, "sources": args.sources, "db": target,
                    "config": {source: execution_fingerprint(config, source) for source in args.sources}}
        if manifest and manifest["identity"] != identity:
            raise ValueError("Run identity changed. Restore its config or choose a new run id.")
        at = parse_time(manifest.get("at")) or now()
        save_state(manifest_path, {"identity": identity, "at": at.isoformat()})
        deadline.start()
        try:
            with ThreadPoolExecutor(max_workers=len(args.sources)) as pool:
                futures = [pool.submit(run_source, source, directory, args, config, connect, at, stop, score_lock)
                           for source in args.sources]
                return all([future.result() for future in futures])
        finally:
            deadline.cancel()


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("initial", "incremental"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--config", type=Path, default=Path("operations.reviewed.yaml"))
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--dsn-env")
    target.add_argument("--local-db", action="store_true", help="Use loopback POSTGRES_* from the local .env")
    parser.add_argument("--source", choices=tuple(RPM), action="append")
    parser.add_argument("--hours", type=float, default=12)
    parser.add_argument("--home-url", help="Spring base URL, for example http://localhost:8080")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--full-catalogue", action="store_true", help="Explicitly authorize an unbounded catalogue collection")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", args.run_id):
        parser.error("run-id must use 1–64 letters, digits, periods, underscores or hyphens")
    if not math.isfinite(args.hours) or not 0 < args.hours <= 168:
        parser.error("hours must be above 0 and at most 168")
    directory = REPORT_ROOT / args.run_id
    if args.status:
        print(json.dumps({p.stem: load_state(p) for p in directory.glob("*.json") if p.stem in RPM},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.mode:
        parser.error("--mode is required")
    if args.execute and not args.full_catalogue:
        parser.error("For a bounded measurement use product_data_collector.operations.sample. "
                     "Full collection requires explicit --full-catalogue.")
    args.sources = sorted(set(args.source or RPM))
    try:
        config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        parser.error("Cannot read the reviewed operations YAML")
    if not isinstance(config, dict) or not isinstance(config.get("sources"), dict):
        parser.error("Operations config requires a sources mapping")
    config.update(scoring_mode=args.mode, require_platform_budget=True)
    specs = config["sources"]
    for source in args.sources:
        if not specs.get(source, {}).get("account") or not Path(specs[source].get("config", "")).is_file():
            parser.error(f"Set the actual shared account alias and supplier config for {source}")
    if "domeggook" in args.sources:
        if not specs["domeggook"].get("state_dir"):
            parser.error("Set sources.domeggook.state_dir to the existing checkpoint directory")
        try:
            ZoneInfo(specs["domeggook"].get("provider_timezone") or "")
        except (ZoneInfoNotFoundError, ValueError):
            parser.error("Set sources.domeggook.provider_timezone, for example Asia/Seoul")
        baseline = specs["domeggook"].get("initial_start")
        if isinstance(baseline, datetime):
            specs["domeggook"]["initial_start"] = baseline.isoformat()
        specs["domeggook"]["private_rpm"] = RPM["domeggook"]
    if not args.execute:
        print(json.dumps({"execute": False, "mode": args.mode, "rpm": {s: RPM[s] for s in args.sources},
                          "maxHours": args.hours, "report": str(directory)}, ensure_ascii=False))
        return 0
    load_dotenv(override=False)
    if args.local_db:
        from product_data_collector.persistence.postgres_connection import load_postgres_config
        try:
            settings = load_postgres_config(Path.cwd())
        except (RuntimeError, ValueError) as exc:
            parser.error(str(exc))
        if settings.host not in {"localhost", "127.0.0.1", "::1"}:
            parser.error("--local-db requires a loopback POSTGRES_HOST")
        dsn = make_conninfo(host=settings.host, port=settings.port, dbname=settings.database,
                            user=settings.user, password=settings.password)
    else:
        dsn_env = args.dsn_env or "NIGHTLY_COLLECTOR_DSN"
        dsn = os.environ.get(dsn_env)
        if not dsn:
            parser.error(f"Set the reviewed Collector DSN in {dsn_env}")
    def connect():
        return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5)

    try:
        completed = run(args, config, connect, directory)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    except psycopg.Error as exc:
        parser.error(f"Database preflight failed: {type(exc).__name__}")
    print(f"{'completed' if completed else 'incomplete'}: {directory}")
    return 0 if completed else 2


if __name__ == "__main__":
    raise SystemExit(main())
