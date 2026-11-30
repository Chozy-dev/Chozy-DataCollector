"""Checkpoint files for the fixed-category discovery and detail workflow."""
from pathlib import Path

from ..persistence.storage import clear_state, save_state
from ..services.categories import Category


def start_index(positions: list[tuple[Category, str]], state: dict[str, object]) -> int:
    category_code = state.get("categoryCode")
    market = state.get("market")
    if not category_code or not market:
        return 0
    for index, (category, candidate_market) in enumerate(positions):
        if category.code == category_code and candidate_market == market:
            return index
    return 0


def state_page(state: dict[str, object]) -> int:
    try:
        return max(int(state.get("nextPage", 1)), 1)
    except (TypeError, ValueError):
        return 1


def state_product_ids(state: dict[str, object]) -> list[str]:
    raw_product_ids = state.get("productIds")
    if not isinstance(raw_product_ids, list):
        return []
    return [str(product_id) for product_id in raw_product_ids if product_id not in (None, "")]


def state_category_product_ids(state: dict[str, object]) -> dict[str, dict[str, None]]:
    raw_category_product_ids = state.get("categoryProductIds")
    if not isinstance(raw_category_product_ids, dict):
        return {}
    result: dict[str, dict[str, None]] = {}
    for category_code, raw_product_ids in raw_category_product_ids.items():
        if not isinstance(raw_product_ids, list):
            continue
        result[str(category_code)] = {
            str(product_id): None for product_id in raw_product_ids if product_id not in (None, "")
        }
    return result


def discovery_state_filename(sort_code: str, per_category_product_limit: int | None) -> str:
    safe_sort = _safe_state_part(sort_code)
    if per_category_product_limit is None:
        return f"fixed-category-discovery-{safe_sort}-state.json"
    return f"fixed-category-discovery-{safe_sort}-limit-{per_category_product_limit}-state.json"


def detail_state_filename(sort_code: str, per_category_product_limit: int | None) -> str:
    safe_sort = _safe_state_part(sort_code)
    if per_category_product_limit is None:
        return f"fixed-category-detail-{safe_sort}-state.json"
    return f"fixed-category-detail-{safe_sort}-limit-{per_category_product_limit}-state.json"


def _safe_state_part(value: str) -> str:
    safe = "".join(ch for ch in value.lower() if ch.isalnum() or ch in ("-", "_"))
    return safe or "default"


def save_next_state(
    state_path: Path,
    collected_at: str,
    positions: list[tuple[Category, str]],
    index: int,
    next_page: int | None,
    *,
    product_ids: list[str],
    category_product_ids: dict[str, dict[str, None]],
) -> None:
    if next_page is None:
        if index + 1 >= len(positions):
            clear_state(state_path)
            return
        index += 1
        next_page = 1
    category, market = positions[index]
    save_state(
        state_path,
        {
            "runCollectedAt": collected_at,
            "categoryCode": category.code,
            "market": market,
            "nextPage": next_page,
            "productIds": product_ids,
            "categoryProductIds": {
                category_code: list(ids)
                for category_code, ids in sorted(category_product_ids.items())
            },
        },
    )
