from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Iterator

from dotenv import load_dotenv
from psycopg import Connection

from product_data_collector.domain.product_history import external_product_id

from .discovery_storage import (
    discovered_product_ids as discovered_product_ids,
    save_discovered_product_ids_if_enabled as save_discovered_product_ids_if_enabled,
    save_discovery_targets_and_search_ranks_if_enabled as save_discovery_targets_and_search_ranks_if_enabled,
    save_search_ranks_if_enabled as save_search_ranks_if_enabled,
)
from .postgres_connection import (
    PostgresConfig,
    connect as connect,
    ensure_schema_initialized,
    init_schema as init_schema,
    load_postgres_config as load_postgres_config,
    open_connection,
    postgres_enabled as postgres_enabled,
    test_connection as test_connection,
)
from .product_snapshot_batch import ProductSaveError as ProductSaveError, save_product_batches
from .raw_sample_storage import (
    MAX_RAW_SAMPLE_RETENTION as MAX_RAW_SAMPLE_RETENTION,
    raw_sample_rows,
    write_raw_samples,
)
from .snapshot_payload import snapshot_row as _snapshot_row


DEFAULT_PRODUCT_BATCH_SIZE = 1000
PRODUCT_BATCH_SIZE_ENV = "POSTGRES_PRODUCT_BATCH_SIZE"
LOGGER = logging.getLogger(__name__)


def require_product_save(result: dict[str, int], products: Iterable[dict[str, Any]]) -> None:
    """A disabled or incomplete DB write cannot advance a workflow checkpoint."""
    expected = len({external_product_id(p) for p in products})
    if result["snapshotCount"] != expected:
        raise RuntimeError(f"Product save not confirmed: expected={expected}, result={result}")


def require_database_enabled(project_root: Path) -> None:
    if not postgres_enabled(project_root):
        raise RuntimeError("PostgreSQL is disabled; a collection checkpoint cannot be advanced")


def product_counts(project_root: Path | None = None) -> dict[str, int]:
    config = load_postgres_config(project_root)
    with connect(config) as connection:
        ensure_schema_initialized(config, connection)
        rows = connection.execute(
            """
            SELECT platform, count(*) AS count
            FROM products
            GROUP BY platform
            ORDER BY platform
            """
        ).fetchall()
    return {str(row["platform"]): int(row["count"]) for row in rows}


def save_product_snapshots(
    *,
    project_root: Path,
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
) -> int:
    rows = [_snapshot_row(platform, collected_at, product) for product in products]
    rows = [row for row in rows if row is not None]
    if not rows:
        return 0

    config = load_postgres_config(project_root)
    batch_size = _product_batch_size(project_root)
    with connect(config) as connection:
        ensure_schema_initialized(config, connection)
        return save_product_batches(connection, rows, batch_size)


def save_products_with_raw_samples_if_enabled(
    *,
    project_root: Path,
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
    raw_sample_limit: int,
    logger: logging.Logger | None = None,
) -> dict[str, int]:
    if raw_sample_limit < 0:
        raise ValueError("raw_sample_limit must be zero or greater")
    product_list = list(products)
    if not product_list:
        return {"rawSampleCount": 0, "snapshotCount": 0}
    if not postgres_enabled(project_root):
        return {"rawSampleCount": 0, "snapshotCount": 0}

    config = load_postgres_config(project_root)
    batch_size = _product_batch_size(project_root)
    with connect(config) as connection:
        ensure_schema_initialized(config, connection)
        result = _save_products_with_raw_samples(
            connection=connection,
            batch_size=batch_size,
            platform=platform,
            collected_at=collected_at,
            products=product_list,
            raw_sample_limit=raw_sample_limit,
        )
    if logger is not None:
        logger.info(
            "saved PostgreSQL products rawSampleCount=%d snapshotCount=%d",
            result["rawSampleCount"],
            result["snapshotCount"],
        )
    return result


class ProductSnapshotSaver:
    def __init__(
        self,
        *,
        project_root: Path,
        platform: str,
        raw_sample_limit: int,
        logger: logging.Logger | None = None,
    ) -> None:
        if raw_sample_limit < 0:
            raise ValueError("raw_sample_limit must be zero or greater")
        self.project_root = project_root
        self.platform = platform
        self.raw_sample_limit = raw_sample_limit
        self.logger = logger
        self._enabled = postgres_enabled(project_root)
        self._config: PostgresConfig | None = None
        self._connection: Connection[Any] | None = None
        self._batch_size = DEFAULT_PRODUCT_BATCH_SIZE

    def save(self, *, collected_at: str, products: Iterable[dict[str, Any]]) -> dict[str, int]:
        product_list = list(products)
        if not product_list:
            return {"rawSampleCount": 0, "snapshotCount": 0}
        if not self._enabled:
            return {"rawSampleCount": 0, "snapshotCount": 0}
        connection = self._get_connection()
        result = _save_products_with_raw_samples(
            connection=connection,
            batch_size=self._batch_size,
            platform=self.platform,
            collected_at=collected_at,
            products=product_list,
            raw_sample_limit=self.raw_sample_limit,
        )
        if self.logger is not None:
            self.logger.info(
                "saved PostgreSQL products rawSampleCount=%d snapshotCount=%d",
                result["rawSampleCount"],
                result["snapshotCount"],
            )
        return result

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _get_connection(self) -> Connection[Any]:
        if self._connection is not None:
            return self._connection
        self._config = load_postgres_config(self.project_root)
        self._batch_size = _product_batch_size(self.project_root)
        self._connection = open_connection(self._config)
        try:
            ensure_schema_initialized(self._config, self._connection)
        except Exception:
            self.close()
            raise
        return self._connection


def _save_products_with_raw_samples(
    *,
    connection: Connection[Any],
    batch_size: int,
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
    raw_sample_limit: int,
) -> dict[str, int]:
    product_list = list(products)
    raw_rows = raw_sample_rows(platform, collected_at, product_list, raw_sample_limit)
    snapshot_rows = [_snapshot_row(platform, collected_at, product) for product in _products_without_raw(product_list)]
    if raw_rows:
        try:
            write_raw_samples(connection, platform, raw_rows)
            connection.commit()
        except Exception as exc:
            connection.rollback()
            raise ProductSaveError(platform, [], [row["external_product_id"] for row in snapshot_rows]) from exc
    snapshot_count = save_product_batches(connection, snapshot_rows, batch_size, raw_sample_count=len(raw_rows))
    return {"rawSampleCount": len(raw_rows), "snapshotCount": snapshot_count}


def save_product_snapshots_if_enabled(
    *,
    project_root: Path,
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
    logger: logging.Logger | None = None,
) -> int:
    if not postgres_enabled(project_root):
        return 0

    saved_count = save_product_snapshots(
        project_root=project_root,
        platform=platform,
        collected_at=collected_at,
        products=products,
    )
    if logger is not None:
        logger.info("saved PostgreSQL product snapshots count=%d", saved_count)
    return saved_count


def save_product_raw_samples_if_enabled(
    *,
    project_root: Path,
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
    limit: int,
    logger: logging.Logger | None = None,
) -> int:
    if not postgres_enabled(project_root):
        return 0
    if limit < 0:
        raise ValueError("limit must be zero or greater")

    rows = raw_sample_rows(platform, collected_at, products, limit)
    if not rows:
        return 0

    config = load_postgres_config(project_root)
    with connect(config) as connection:
        ensure_schema_initialized(config, connection)
        write_raw_samples(connection, platform, rows)
        connection.commit()
    if logger is not None:
        logger.info("saved PostgreSQL raw samples count=%d", len(rows))
    return len(rows)


def _product_batch_size(project_root: Path | None = None) -> int:
    if project_root is not None:
        load_dotenv(project_root / ".env", override=False)
    else:
        load_dotenv(override=False)
    raw = os.getenv(PRODUCT_BATCH_SIZE_ENV)
    if raw in (None, ""):
        return DEFAULT_PRODUCT_BATCH_SIZE
    try:
        parsed = int(str(raw))
    except ValueError:
        LOGGER.warning("invalid %s=%r; using default %d", PRODUCT_BATCH_SIZE_ENV, raw, DEFAULT_PRODUCT_BATCH_SIZE)
        return DEFAULT_PRODUCT_BATCH_SIZE
    if parsed <= 0:
        LOGGER.warning("invalid %s=%r; using default %d", PRODUCT_BATCH_SIZE_ENV, raw, DEFAULT_PRODUCT_BATCH_SIZE)
        return DEFAULT_PRODUCT_BATCH_SIZE
    return parsed


def _products_without_raw(products: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for product in products:
        result = dict(product)
        result.pop("raw", None)
        yield result
