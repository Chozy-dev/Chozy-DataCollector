from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from product_data_collector.domain.product_history import external_product_id

from .storage_values import advisory_lock_key, json_safe, parse_datetime


MAX_RAW_SAMPLE_RETENTION = 100


def raw_sample_rows(
    platform: str,
    collected_at: str,
    products: Iterable[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    retention_limit = min(max(limit, 0), MAX_RAW_SAMPLE_RETENTION)
    for product in products:
        if len(rows) >= retention_limit:
            break
        raw = product.get("raw")
        external_id = external_product_id(product)
        if raw is None or not external_id:
            continue
        rows.append(
            {
                "platform": platform,
                "external_product_id": external_id,
                "collected_at": parse_datetime(str(product.get("collectedAt") or collected_at)),
                "payload": raw,
            }
        )
    return rows


def _lock_raw_samples(connection: Connection[Any], platform: str) -> None:
    # A platform lock keeps concurrent insert + prune transactions within 100.
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_lock_key("raw", platform),))


def _insert_raw_sample_rows(connection: Connection[Any], rows: list[dict[str, Any]]) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO product_raw_samples (platform, external_product_id, collected_at, payload)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (platform, collected_at, external_product_id) DO UPDATE SET
                payload = EXCLUDED.payload
            """,
            [
                (
                    row["platform"],
                    row["external_product_id"],
                    row["collected_at"],
                    Jsonb(json_safe(row["payload"])),
                )
                for row in rows
            ],
        )


def _prune_raw_sample_rows(connection: Connection[Any], platform: str, retention_limit: int) -> None:
    if retention_limit <= 0:
        raise ValueError("retention_limit must be positive; insertion budget is separate")
    connection.execute(
        """
        DELETE FROM product_raw_samples
        WHERE platform = %s
          AND id NOT IN (
              SELECT id
              FROM product_raw_samples
              WHERE platform = %s
              ORDER BY collected_at DESC, id DESC
              LIMIT %s
          )
        """,
        (platform, platform, retention_limit),
    )


def write_raw_samples(connection: Connection[Any], platform: str, rows: list[dict[str, Any]]) -> None:
    """Insert and prune samples within the caller?s transaction."""
    _lock_raw_samples(connection, platform)
    _insert_raw_sample_rows(connection, rows)
    _prune_raw_sample_rows(connection, platform, MAX_RAW_SAMPLE_RETENTION)
