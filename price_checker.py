import logging
import time

from cardtrader import get_marketplace_products
from conditions import DEFAULT_MIN_CONDITION, meets

logger = logging.getLogger(__name__)

LANGUAGES = ("en", "it")


def is_acceptable(
    product: dict,
    want_foil: bool,
    min_condition: str = DEFAULT_MIN_CONDITION,
    sets: list[str] | None = None,
) -> bool:
    props = product.get("properties_hash", {})
    condition_ok = meets(props.get("condition"), min_condition)
    language_ok = props.get("mtg_language") in LANGUAGES
    foil_ok = props.get("mtg_foil", False) == want_foil
    available = not product.get("on_vacation", False)
    set_ok = True
    if sets:
        code = (product.get("expansion") or {}).get("code")
        # Blueprints are already limited to the chosen sets; this only drops
        # an offer whose expansion is known and is another one.
        set_ok = code is None or code.lower() in sets
    return condition_ok and language_ok and foil_ok and available and set_ok


def get_offers(card_entry: dict) -> list[dict]:
    """All acceptable offers for a watch, cheapest first."""
    blueprint_ids = card_entry.get("blueprint_ids", [])
    want_foil = card_entry.get("foil", False)
    min_condition = card_entry.get("min_condition", DEFAULT_MIN_CONDITION)
    sets = card_entry.get("sets") or None
    acceptable = []

    for bp_id in blueprint_ids:
        try:
            products = get_marketplace_products(bp_id)
        except Exception:
            logger.exception("Failed to fetch products for blueprint %d", bp_id)
            continue

        for p in products:
            if not isinstance(p, dict):
                continue
            if is_acceptable(p, want_foil, min_condition, sets):
                acceptable.append(p)

    acceptable.sort(key=lambda p: p.get("price", {}).get("cents", float("inf")))
    return acceptable


def check_card_price(card_entry: dict) -> dict | None:
    """The cheapest acceptable offer for a watch, or None."""
    offers = get_offers(card_entry)
    return offers[0] if offers else None


def check_all_prices(entries: list[dict]) -> list[tuple[dict, dict | None]]:
    """Check prices for all watchlist entries.

    Returns list of (entry, cheapest_product) tuples.
    """
    results = []
    for entry in entries:
        logger.info("Checking price for '%s'%s", entry["name"], " (foil)" if entry["foil"] else "")
        cheapest = check_card_price(entry)
        results.append((entry, cheapest))
        time.sleep(0.15)
    return results


def cheapest_by_set(by_set: dict[str, dict], want_foil: bool) -> list[tuple[str, str, int | None]]:
    """For /sets: (set code, set name, cheapest acceptable cents or None) per set.

    Uses the default filter (SP or better, EN/IT) so that the numbers match
    what a new watch without cond: would see.
    """
    rows = []
    for code, info in by_set.items():
        entry = {"foil": want_foil, "blueprint_ids": info["blueprint_ids"]}
        best = check_card_price(entry)
        cents = best.get("price", {}).get("cents") if best else None
        rows.append((code, info["name"], cents))
    return rows
