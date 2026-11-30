from __future__ import annotations

import logging
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from product_data_collector.domain.current_state import CURRENT_COLUMNS, project_current
from product_data_collector.domain.product_history import canonicalize, changed_leaf_paths, flatten_paths

from .product_storage_schema import uses_current_storage
from .snapshot_payload import _has_inventory_snapshot, _has_shipping_snapshot
from .storage_values import advisory_lock_key, json_safe


LOGGER = logging.getLogger(__name__)

class ProductSaveError(RuntimeError):
    """Confirmed commits and the unconfirmed suffix of a failed save call.

    A commit acknowledgement may be lost. Pending IDs must be replayed, not
    assumed absent from the DB. Previously confirmed batches remain committed.
    """

    def __init__(self, platform, committed_ids, pending_ids, *, raw_sample_count=0):
        self.platform = platform
        self.committed_ids = tuple(committed_ids)
        self.pending_ids = tuple(pending_ids)
        self.raw_sample_count = raw_sample_count
        super().__init__(
            f"PostgreSQL save incomplete platform={platform} committed={len(self.committed_ids)} "
            f"pending={len(self.pending_ids)} firstPending={next(iter(self.pending_ids), '')}"
        )


def save_product_batches(connection, rows, batch_size, *, raw_sample_count=0):
    rows = _dedupe_product_rows(rows)
    committed_ids: list[str] = []
    for offset in range(0, len(rows), batch_size):
        batch = rows[offset:offset + batch_size]
        try:
            save_product_batch_with_retry(connection, batch)
        except Exception as exc:
            raise ProductSaveError(
                batch[0]["platform"], committed_ids,
                [row["external_product_id"] for row in rows[offset:]],
                raw_sample_count=raw_sample_count,
            ) from exc
        committed_ids.extend(row["external_product_id"] for row in batch)
    return len(committed_ids)


def save_product_batch_with_retry(connection: Connection[Any], rows: list[dict[str, Any]]) -> int:
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            saved_count = save_product_batch(connection, rows)
            connection.commit()
            return saved_count
        except Exception as exc:
            last_error = exc
            connection.rollback()
            if attempt == 0:
                LOGGER.warning("retrying PostgreSQL product batch count=%d after failure: %s", len(rows), exc)
    assert last_error is not None
    raise last_error


def save_product_batch(connection: Connection[Any], rows: list[dict[str, Any]]) -> int:
    """Write a product batch within the caller?s transaction."""
    if len({row["platform"] for row in rows}) > 1:
        raise ValueError("A product batch must contain exactly one platform")
    unique_rows = _dedupe_product_rows(rows)
    if not unique_rows:
        return 0
    # Lock even absent products, in deterministic order, before reading history.
    # This serializes concurrent first inserts as well as updates and replays.
    lock_keys = sorted({advisory_lock_key(row["platform"], row["external_product_id"]) for row in unique_rows})
    with connection.cursor() as cursor:
        cursor.executemany("SELECT pg_advisory_xact_lock(%s)", [(key,) for key in lock_keys])
    external_ids = [row["external_product_id"] for row in unique_rows]
    existing_states = _existing_product_states(connection, unique_rows[0]["platform"], external_ids)
    fresh_rows = [row for row in unique_rows if (
        row["external_product_id"] not in existing_states
        or row["collected_at"] > existing_states[row["external_product_id"]]["last_collected_at"]
    )]
    history_plans = _history_insert_plans(fresh_rows, existing_states)
    if fresh_rows:
        _bulk_upsert_products(connection, fresh_rows, existing_states)
    product_ids = {
        external_id: int(state["id"])
        for external_id, state in existing_states.items()
        if state.get("id") is not None
    }
    missing_external_ids = [external_id for external_id in external_ids if external_id not in product_ids]
    if missing_external_ids:
        product_ids.update(_product_ids(connection, unique_rows[0]["platform"], missing_external_ids))
    _bulk_insert_history(connection, history_plans, product_ids)
    if uses_current_storage():
        from .product_options import save_options_batch
        save_options_batch(connection, ((product_ids[row["external_product_id"]], row) for row in fresh_rows))
        # Even a stale replay can resolve events left unlinked by an earlier writer.
        connection.execute(
            "UPDATE product_events e SET product_id=p.id FROM products p "
            "WHERE e.product_id IS NULL AND e.platform=p.platform "
            "AND e.external_product_id=p.external_product_id AND p.platform=%s "
            "AND p.external_product_id=ANY(%s)", (unique_rows[0]["platform"], external_ids),
        )
    return len(unique_rows)


def _dedupe_product_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: dict[str, dict[str, Any]] = {}
    for row in rows:
        previous = deduped.get(row["external_product_id"])
        if previous is None or row["collected_at"] > previous["collected_at"]:
            deduped[row["external_product_id"]] = row
    return list(deduped.values())


def _existing_product_states(
    connection: Connection[Any],
    platform: str,
    external_ids: list[str],
) -> dict[str, dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT
            p.id,
            p.external_product_id,
            p.first_seen_at,
            p.last_collected_at,
            h.prices,
            h.inventory,
            h.shipping,
            h.status
        FROM products p
        LEFT JOIN LATERAL (
            SELECT prices, inventory, shipping, status
            FROM product_history
            WHERE product_id = p.id
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        ) h ON true
        WHERE p.platform = %s
          AND p.external_product_id = ANY(%s)
        """,
        (platform, external_ids),
    ).fetchall()
    return {str(row["external_product_id"]): row for row in rows}


def _product_ids(connection: Connection[Any], platform: str, external_ids: list[str]) -> dict[str, int]:
    rows = connection.execute(
        """
        SELECT id, external_product_id
        FROM products
        WHERE platform = %s
          AND external_product_id = ANY(%s)
        """,
        (platform, external_ids),
    ).fetchall()
    return {str(row["external_product_id"]): int(row["id"]) for row in rows}


def _history_insert_plans(
    rows: list[dict[str, Any]],
    existing_states: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    for row in rows:
        current_state = _history_state(row)
        existing = existing_states.get(row["external_product_id"])
        if existing is None or existing.get("prices") is None:
            changed_fields = sorted(flatten_paths(current_state))
            change_type = "initial"
        else:
            previous_state = {
                "prices": existing.get("prices") or {},
                "inventory": existing.get("inventory") or {},
                "shipping": existing.get("shipping") or {},
                "status": existing.get("status"),
            }
            changed_fields = changed_leaf_paths(canonicalize(previous_state), canonicalize(current_state))
            change_type = "update"
        if not changed_fields:
            continue
        plans.append(
            {
                "external_product_id": row["external_product_id"],
                "observed_at": row["collected_at"],
                "change_type": change_type,
                "changed_fields": changed_fields,
                **current_state,
            }
        )
    return plans


def _history_state(row: dict[str, Any]) -> dict[str, Any]:
    shipping_rows = [
        {
            "market": shipping["market"],
            "fee": shipping["fee"],
            "shippingType": shipping["shipping_type"],
            "isFreeShipping": row["is_free_shipping"],
            "payload": shipping.get("payload", row["shipping_payload"]),
        }
        for shipping in row["shipping_rows"]
        if _has_shipping_snapshot(shipping, row)
    ]
    return json_safe(
        {
            "prices": {
                "rows": row["price_rows"],
                "payload": row["prices_payload"],
            },
            "inventory": {
                "stockQuantity": row["stock_quantity"],
                "payload": row["inventory_payload"] if _has_inventory_snapshot(row) else {},
                "options": row["options_payload"],
                "optionsComplete": row.get("options_complete", False),
            },
            "shipping": {
                "rows": shipping_rows,
                "payload": row["shipping_payload"] if shipping_rows else {},
            },
            "status": row["status"],
        }
    )


def _bulk_upsert_products(
    connection: Connection[Any],
    rows: list[dict[str, Any]],
    existing_states: dict[str, dict[str, Any]],
) -> None:
    columns = [
        "platform", "external_product_id", "product_name", "product_url", "image_url",
        "backup_image_url", "source_specific", "status", "seller_external_id", "seller_nickname",
        "seller_type", "seller_grade", "seller_excellent_seller", "seller_average_satisfaction",
        "seller_review_count", "first_seen_at", "last_collected_at",
    ]
    params = [_product_upsert_params(row, existing_states.get(row["external_product_id"])) for row in rows]
    if uses_current_storage():
        columns.extend(CURRENT_COLUMNS)
        params = [base + current_params(project_current(row)) for row, base in zip(rows, params)]
    updates = [c for c in columns if c not in {"platform", "external_product_id", "first_seen_at"}]
    with connection.cursor() as cursor:
        cursor.executemany(
            f"INSERT INTO products ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))}) "
            "ON CONFLICT (platform, external_product_id) DO UPDATE SET "
            + ','.join(f"{c}=EXCLUDED.{c}" for c in updates)
            + " WHERE EXCLUDED.last_collected_at > products.last_collected_at", params,
        )


def current_params(current):
    return tuple(Jsonb(json_safe(current[c])) if c in {"price_info", "shipping_info"} else current[c]
                 for c in CURRENT_COLUMNS)


def _product_upsert_params(row: dict[str, Any], existing: dict[str, Any] | None) -> tuple[Any, ...]:
    seller = row["seller"]
    first_seen_at = existing.get("first_seen_at") if existing else row["collected_at"]
    return (
        row["platform"],
        row["external_product_id"],
        row["product_name"],
        row["product_url"],
        row["image_url"],
        row["backup_image_url"],
        Jsonb(json_safe(row["source_specific"])),
        row["status"],
        seller["id"],
        seller["nickname"],
        seller["type"],
        seller["grade"],
        seller["excellent_seller"],
        seller["average_satisfaction"],
        seller["review_count"],
        first_seen_at,
        row["collected_at"],
    )


def _bulk_insert_history(
    connection: Connection[Any],
    history_plans: list[dict[str, Any]],
    product_ids: dict[str, int],
) -> None:
    rows = [
        (
            product_ids[plan["external_product_id"]],
            plan["observed_at"],
            plan["change_type"],
            plan["changed_fields"],
            Jsonb(plan["prices"]),
            Jsonb(plan["inventory"]),
            Jsonb(plan["shipping"]),
            plan["status"],
        )
        for plan in history_plans
    ]
    if not rows:
        return
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO product_history (
                product_id,
                observed_at,
                change_type,
                changed_fields,
                prices,
                inventory,
                shipping,
                status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            rows,
        )
