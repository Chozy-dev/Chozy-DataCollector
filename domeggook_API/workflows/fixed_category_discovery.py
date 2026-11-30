"""Discover product IDs and persist search ranks for a fixed category list."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from product_data_collector.persistence.discovery_storage import (
    save_discovered_product_ids_if_enabled,
    save_search_ranks_if_enabled,
)
from product_data_collector.persistence.postgres_storage import require_database_enabled

from ..api.client import DomeggookApiError, DomeggookClient, ListRequest
from ..config import DomeggookConfig
from ..persistence.storage import clear_state, load_state
from ..services.categories import Category
from ..services.parsing import parse_list_header, parse_list_items, parse_product_id
from ..services.time_utils import now_iso
from .fixed_category_state import (
    discovery_state_filename,
    save_next_state,
    start_index as checkpoint_start_index,
    state_category_product_ids,
    state_page,
    state_product_ids,
)
from .run_budget import RunBudget


LOGGER = logging.getLogger("domeggook_API.workflows.fixed_categories")
RANKED_SORTS = {"ha", "rd"}


def discover_fixed_category_product_ids(
    project_root: Path,
    config: DomeggookConfig,
    *,
    categories: list[Category],
    markets: tuple[str, ...],
    sort_code: str,
    per_category_product_limit: int | None,
    page_limit: int | None,
    deadline_monotonic: float | None,
    run_budget: RunBudget,
    dry_run: bool,
    client: DomeggookClient,
) -> dict[str, Any]:
    data_dir = project_root / "domeggook_API" / "data"
    state_path = data_dir / "state" / discovery_state_filename(sort_code, per_category_product_limit)
    state = load_state(state_path)
    collected_at = str(state.get("runCollectedAt") or now_iso(config.timezone))
    positions = [(category, market) for category in categories for market in markets]
    start_index = checkpoint_start_index(positions, state)

    discovered = 0
    inserted_target_count = 0
    page_count = 0
    failures = 0
    stopped_on_runtime_limit = False
    stopped_on_daily_request_limit = False
    stopped_on_page_limit = False
    product_ids: dict[str, None] = {str(product_id): None for product_id in state_product_ids(state)}
    category_product_ids = state_category_product_ids(state)
    if not dry_run and positions:
        save_next_state(state_path, collected_at, positions, start_index, state_page(state),
                         product_ids=list(product_ids), category_product_ids=category_product_ids)

    for position_index, (category, market) in enumerate(positions[start_index:], start=start_index):
        category_ids = category_product_ids.setdefault(category.code, {})
        if _category_limit_reached(category_ids, per_category_product_limit):
            if not dry_run:
                save_next_state(
                    state_path,
                    collected_at,
                    positions,
                    position_index,
                    None,
                    product_ids=list(product_ids),
                    category_product_ids=category_product_ids,
                )
            continue
        page = state_page(state) if position_index == start_index else 1
        while True:
            if _deadline_reached(deadline_monotonic):
                stopped_on_runtime_limit = True
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        page,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break
            if not run_budget.can_call():
                stopped_on_daily_request_limit = True
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        page,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break
            try:
                payload = client.get_item_list(
                    ListRequest(
                        market=market,
                        sort=sort_code,
                        size=config.discovery.list_page_size,
                        page=page,
                        category_code=category.code,
                    )
                )
                run_budget.record_call()
            except DomeggookApiError as exc:
                failures += 1
                LOGGER.error(
                    "failed fixed list category=%s category_name=%r market=%s sort=%s page=%d error=%s",
                    category.code,
                    category.name,
                    market,
                    sort_code,
                    page,
                    exc,
                )
                break

            items = parse_list_items(payload)
            header = parse_list_header(payload)
            page_count += 1
            if not items:
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        None,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break

            current_page = _positive_int(header.get("currentPage")) or page
            items_per_page = _positive_int(header.get("itemsPerPage")) or config.discovery.list_page_size
            effective_sort = str(header.get("sort") or sort_code)
            discovery_target_records: list[dict[str, object]] = []
            search_rank_records: list[dict[str, object]] = []

            for index, item in enumerate(items, start=1):
                if _category_limit_reached(category_ids, per_category_product_limit):
                    break
                product_id = parse_product_id(item)
                if not product_id:
                    continue
                discovered += 1
                product_ids.setdefault(str(product_id), None)
                category_ids.setdefault(str(product_id), None)
                rank = (current_page - 1) * items_per_page + index
                record = {
                    "collectedAt": collected_at,
                    "keyword": category.name,
                    "categoryCode": category.code,
                    "categoryName": category.name,
                    "categoryPath": list(category.path),
                    "market": market,
                    "sort": effective_sort,
                    "requestedSort": sort_code,
                    "reason": _discovery_reason(per_category_product_limit),
                    "productId": product_id,
                    "rank": rank,
                }
                discovery_target_records.append(record)
                if effective_sort in RANKED_SORTS:
                    search_rank_records.append(record)

            if not dry_run:
                require_database_enabled(project_root)
                inserted_target_count += save_discovered_product_ids_if_enabled(
                    project_root=project_root,
                    platform="domeggook",
                    records=discovery_target_records,
                    logger=LOGGER,
                )
                save_search_ranks_if_enabled(
                    project_root=project_root,
                    platform="domeggook",
                    records=search_rank_records,
                    logger=LOGGER,
                )

            if _category_limit_reached(category_ids, per_category_product_limit):
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        None,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break
            if len(items) < items_per_page:
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        None,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break
            if page_limit is not None and page_count >= page_limit:
                stopped_on_page_limit = True
                if not dry_run:
                    save_next_state(
                        state_path,
                        collected_at,
                        positions,
                        position_index,
                        page + 1,
                        product_ids=list(product_ids),
                        category_product_ids=category_product_ids,
                    )
                break
            page += 1
            if not dry_run:
                save_next_state(
                    state_path,
                    collected_at,
                    positions,
                    position_index,
                    page,
                    product_ids=list(product_ids),
                    category_product_ids=category_product_ids,
                )
        if failures or stopped_on_runtime_limit or stopped_on_daily_request_limit or stopped_on_page_limit:
            break

    if not dry_run and not failures and not stopped_on_runtime_limit and not stopped_on_daily_request_limit and not stopped_on_page_limit:
        clear_state(state_path)

    return {
        "status": "failed" if failures else "paused" if stopped_on_page_limit or stopped_on_runtime_limit or stopped_on_daily_request_limit else "completed",
        "reason": "page_limit_reached" if stopped_on_page_limit else "runtime_limit_reached" if stopped_on_runtime_limit else "daily_request_limit_reached" if stopped_on_daily_request_limit else "range_finished",
        "categoryCount": len(categories),
        "marketCount": len(markets),
        "pageCount": page_count,
        "discoveredCount": discovered,
        "uniqueProductCount": len(product_ids),
        "perCategoryProductLimit": per_category_product_limit or 0,
        "insertedTargetCount": inserted_target_count,
        "failureCount": failures,
        "runtimeLimitReached": int(stopped_on_runtime_limit),
        "dailyRequestLimitReached": int(stopped_on_daily_request_limit),
        "pageLimitReached": int(stopped_on_page_limit),
        "_productIds": list(product_ids),
    }


def _category_limit_reached(product_ids: dict[str, None], limit: int | None) -> bool:
    return limit is not None and len(product_ids) >= limit


def _discovery_reason(per_category_product_limit: int | None) -> str:
    if per_category_product_limit is None:
        return "fixed_category_full"
    return "fixed_category_sample"


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _deadline_reached(deadline_monotonic: float | None) -> bool:
    return deadline_monotonic is not None and time.monotonic() >= deadline_monotonic
