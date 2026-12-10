import json
import logging
import os
import threading
from datetime import datetime, timezone

from conditions import DEFAULT_MIN_CONDITION

logger = logging.getLogger(__name__)

WATCHLIST_PATH = os.path.join("data", "watchlist.json")
_lock = threading.Lock()


def _ensure_data_dir():
    os.makedirs("data", exist_ok=True)


def _norm_sets(sets) -> list[str]:
    return sorted({s.strip().lower() for s in (sets or []) if s and s.strip()})


def _new_entry(
    name: str,
    foil: bool,
    threshold_eur: float,
    blueprint_ids: list[int],
    added_by: str | None = None,
    sets: list[str] | None = None,
    min_condition: str = DEFAULT_MIN_CONDITION,
    watch_id: int = 1,
) -> dict:
    return {
        "id": watch_id,
        "name": name,
        "foil": foil,
        "sets": _norm_sets(sets),  # set codes, lowercase; [] = any printing
        "min_condition": min_condition,  # short code, this grade or better
        "threshold_eur": threshold_eur,
        "blueprint_ids": blueprint_ids,
        "last_price_cents": None,
        "last_price_currency": None,
        "last_condition": None,
        "last_language": None,
        "last_seller": None,
        "last_seller_country": None,
        "last_set": None,
        "last_set_code": None,
        "last_blueprint_id": None,
        "last_checked": None,
        "last_alerted": None,
        "added_by": added_by,
    }


def _migrate(entries: list[dict]) -> list[dict]:
    """Give entries saved before edition/condition support their new fields.

    Old watches become "any printing, SP or better", which is what the bot
    checked before, and get ids in list order after the highest existing id.
    """
    next_id = max((e["id"] for e in entries if isinstance(e.get("id"), int)), default=0) + 1
    for e in entries:
        if not isinstance(e.get("id"), int):
            e["id"] = next_id
            next_id += 1
        e.setdefault("sets", [])
        e.setdefault("min_condition", DEFAULT_MIN_CONDITION)
        e.setdefault("last_set_code", None)
        e.setdefault("last_blueprint_id", None)
    return entries


def _next_id(entries: list[dict]) -> int:
    return max((e["id"] for e in entries), default=0) + 1


def load() -> list[dict]:
    with _lock:
        _ensure_data_dir()
        if not os.path.exists(WATCHLIST_PATH):
            return []
        try:
            with open(WATCHLIST_PATH, "r") as f:
                return _migrate(json.load(f))
        except (json.JSONDecodeError, IOError):
            logger.exception("Failed to load watchlist")
            return []


def save(entries: list[dict]) -> None:
    with _lock:
        _ensure_data_dir()
        with open(WATCHLIST_PATH, "w") as f:
            json.dump(entries, f, indent=2)
        logger.info("Saved watchlist with %d entries", len(entries))


def add_card(
    name: str,
    foil: bool,
    threshold_eur: float,
    blueprint_ids: list[int],
    added_by: str | None = None,
    sets: list[str] | None = None,
    min_condition: str = DEFAULT_MIN_CONDITION,
) -> dict:
    """Add a watch, or update the threshold of the identical one.

    A watch is identified by name, foil, sets and minimum condition, so the
    same card can be watched e.g. as "MH2, NM" and as "any printing, SP".
    """
    entries = load()
    norm_sets = _norm_sets(sets)
    existing = _find_exact(entries, name, foil, norm_sets, min_condition)
    if existing is not None:
        existing["threshold_eur"] = threshold_eur
        existing["blueprint_ids"] = blueprint_ids
        save(entries)
        return existing

    entry = _new_entry(name, foil, threshold_eur, blueprint_ids, added_by,
                       norm_sets, min_condition, _next_id(entries))
    entries.append(entry)
    save(entries)
    return entry


def _find_exact(entries, name, foil, sets, min_condition):
    lower_name = name.lower()
    for e in entries:
        if (e["name"].lower() == lower_name and e["foil"] == foil
                and e.get("sets", []) == sets
                and e.get("min_condition", DEFAULT_MIN_CONDITION) == min_condition):
            return e
    return None


def remove_card(name: str, foil: bool) -> bool:
    """Remove every watch of this card name and foil flag."""
    entries = load()
    lower_name = name.lower()
    new_entries = [
        e for e in entries
        if not (e["name"].lower() == lower_name and e["foil"] == foil)
    ]
    if len(new_entries) == len(entries):
        return False
    save(new_entries)
    return True


def remove_by_id(watch_id: int) -> dict | None:
    """Remove one watch by its number. Returns the removed entry, or None."""
    entries = load()
    for i, e in enumerate(entries):
        if e["id"] == watch_id:
            removed = entries.pop(i)
            save(entries)
            return removed
    return None


def get_all() -> list[dict]:
    return load()


def find_card(name: str, foil: bool) -> dict | None:
    return find_card_in(load(), name, foil)


def find_card_in(entries: list[dict], name: str, foil: bool) -> dict | None:
    lower_name = name.lower()
    for e in entries:
        if e["name"].lower() == lower_name and e["foil"] == foil:
            return e
    return None


def find_by_id(watch_id: int) -> dict | None:
    for e in load():
        if e["id"] == watch_id:
            return e
    return None


def update_card_price(
    watch_id: int,
    price_cents: int,
    currency: str,
    condition: str,
    language: str,
    seller: str,
    seller_country: str,
    set_name: str,
    set_code: str | None = None,
    blueprint_id: int | None = None,
) -> None:
    entries = load()
    entry = next((e for e in entries if e["id"] == watch_id), None)
    if entry is None:
        return
    entry["last_price_cents"] = price_cents
    entry["last_price_currency"] = currency
    entry["last_condition"] = condition
    entry["last_language"] = language
    entry["last_seller"] = seller
    entry["last_seller_country"] = seller_country
    entry["last_set"] = set_name
    entry["last_set_code"] = set_code
    entry["last_blueprint_id"] = blueprint_id
    entry["last_checked"] = datetime.now(timezone.utc).isoformat()
    save(entries)


def mark_alerted(watch_id: int) -> None:
    entries = load()
    entry = next((e for e in entries if e["id"] == watch_id), None)
    if entry is None:
        return
    entry["last_alerted"] = datetime.now(timezone.utc).isoformat()
    save(entries)
