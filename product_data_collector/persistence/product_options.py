"""Option latest state, inside the parent product lock and transaction."""
from psycopg.types.json import Jsonb

from product_data_collector.domain.current_state import option_states

from .storage_values import json_safe


_OPTION_COLUMNS = (
    ("product_id", "bigint"),
    ("option_identity", "text"),
    ("source_option_id", "text"),
    ("identity_status", "text"),
    ("option_name", "text"),
    ("attributes", "jsonb"),
    ("price", "numeric"),
    ("price_meaning", "text"),
    ("price_confidence", "text"),
    ("stock_quantity", "numeric"),
    ("stock_is_infinite", "boolean"),
    ("status", "text"),
    ("status_basis", "text"),
    ("raw_option", "jsonb"),
    ("last_observed_at", "timestamptz"),
)
_OPTION_NAMES = ", ".join(name for name, _ in _OPTION_COLUMNS)
_OPTION_ARRAYS = ", ".join(f"%s::{kind}[]" for _, kind in _OPTION_COLUMNS)
_OPTION_FIELDS = ", ".join(f"{name}=EXCLUDED.{name}" for name, _ in _OPTION_COLUMNS[2:])
_UPSERT_OPTIONS = f"""
    INSERT INTO product_options ({_OPTION_NAMES}, membership_observed_at)
    SELECT {_OPTION_NAMES}, last_observed_at
    FROM unnest({_OPTION_ARRAYS}) AS incoming({_OPTION_NAMES})
    ON CONFLICT (product_id, option_identity) DO UPDATE SET
        {_OPTION_FIELDS}, membership_status='present',
        membership_observed_at=EXCLUDED.membership_observed_at
    WHERE EXCLUDED.last_observed_at > product_options.last_observed_at
      AND EXCLUDED.last_observed_at > product_options.membership_observed_at
"""
_MARK_MISSING = """
    UPDATE product_options AS o
    SET membership_status='missing', membership_observed_at=incoming.observed_at
    FROM jsonb_to_recordset(%s) AS incoming(product_id bigint, observed_at timestamptz, identities text[])
    WHERE o.product_id=incoming.product_id
      AND NOT (o.option_identity=ANY(incoming.identities))
      AND o.membership_observed_at < incoming.observed_at
      AND o.membership_status <> 'deleted'
"""


def save_options(connection, product_id, row):
    save_options_batch(connection, [(product_id, row)])


def save_options_batch(connection, product_rows):
    """Save options for distinct, already locked parent products in one transaction."""
    option_rows = []
    complete = []
    for product_id, row in product_rows:
        observed_at = row["collected_at"]
        options = option_states(row["platform"], row.get("options_payload", []), row.get("prices_payload"))
        for option in options:
            values = (
                Jsonb(json_safe(option[name])) if kind == "jsonb" else option[name]
                for name, kind in _OPTION_COLUMNS[1:-1]
            )
            option_rows.append((product_id, *values, observed_at))
        if row.get("options_complete"):
            complete.append({
                "product_id": product_id,
                "observed_at": observed_at.isoformat(),
                "identities": [option["option_identity"] for option in options],
            })
    if option_rows:
        connection.execute(_UPSERT_OPTIONS, [list(column) for column in zip(*option_rows)])
    if complete:
        connection.execute(_MARK_MISSING, (Jsonb(complete),))


def link_event_option(connection, event_id, option_id, *, evidence):
    """Explicitly verified mapping only. Never infer a mapping from a title/hash."""
    if not isinstance(evidence, dict) or not evidence:
        raise ValueError("Verified option mapping evidence is required")
    result = connection.execute(
        "UPDATE product_events e SET option_id=o.id, option_link_status='verified', "
        "option_link_evidence=%s "
        "FROM product_options o JOIN products p ON p.id=o.product_id "
        "WHERE e.id=%s AND o.id=%s AND e.event_scope='option' "
        "AND e.platform=p.platform AND e.external_product_id=p.external_product_id RETURNING e.id",
        (Jsonb({"option_mapping": evidence}), event_id, option_id),
    ).fetchone()
    if not result:
        raise ValueError("Option does not belong to event's natural product key")
    return result["id"]
