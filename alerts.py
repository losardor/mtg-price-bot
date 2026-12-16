"""Message formatting (Telegram HTML parse mode) and alert decisions.

Tables are monospace <pre> blocks kept within TABLE_WIDTH characters so they
do not wrap on a phone; the card-name column is the one that gets truncated.
"""
import html
import logging
from datetime import datetime, timedelta, timezone

from conditions import DEFAULT_MIN_CONDITION, short
from config import ALERT_COOLDOWN_HOURS

logger = logging.getLogger(__name__)

PARSE_MODE = "HTML"
TABLE_WIDTH = 32
CARDTRADER_CARD_URL = "https://www.cardtrader.com/cards/{blueprint_id}"
FOIL_MARK = "★"   # ★
OK_MARK = "✓"     # ✓
NONE_MARK = "—"   # —


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _esc(text: str) -> str:
    """Escape for Telegram HTML, which knows &lt; &gt; &amp; (and numeric entities)."""
    return html.escape(str(text), quote=False)


def _cents_to_eur(cents: int) -> str:
    return f"€{cents / 100:.2f}"


def _amount(cents: int) -> str:
    """46.20 (no currency sign, for table cells)."""
    return f"{cents / 100:.2f}"


def _threshold_cell(threshold_eur: float) -> str:
    return f"{threshold_eur:g}" if float(threshold_eur).is_integer() else f"{threshold_eur:.2f}"


def _threshold_cents(entry: dict) -> int:
    return int(round(entry["threshold_eur"] * 100))


def _language_display(lang_code: str) -> str:
    mapping = {"en": "English", "it": "Italian"}
    return mapping.get(lang_code, lang_code)


def _truncate(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    return text[: max(width - 1, 0)] + "…"


def _sets_cell(entry: dict) -> str:
    sets = entry.get("sets") or []
    if not sets:
        return "any"
    return sets[0].upper() + ("+" if len(sets) > 1 else "")


def _condition_cell(entry: dict) -> str:
    code = entry.get("min_condition", DEFAULT_MIN_CONDITION)
    return code if code == "MT" else code + "+"


def watch_label(entry: dict, number: bool = True) -> str:
    """Plain-text one-liner: '#3 Ragavan, Nimble Pilferer ★ foil · MH2 · NM+ · max €50.00'."""
    parts = []
    head = entry["name"]
    if number and entry.get("id") is not None:
        head = f"#{entry['id']} {head}"
    if entry.get("foil"):
        head += f" {FOIL_MARK} foil"
    parts.append(head)
    sets = entry.get("sets") or []
    parts.append(", ".join(s.upper() for s in sets) if sets else "any printing")
    parts.append(_condition_cell(entry))
    parts.append(f"max {_cents_to_eur(_threshold_cents(entry))}")
    return " · ".join(parts)


def _title(entry: dict) -> str:
    """HTML title line: bold card name, then the watch's filters."""
    rest = watch_label(entry, number=False)[len(entry["name"]):]
    num = f"#{entry['id']} " if entry.get("id") is not None else ""
    return f"{_esc(num)}<b>{_esc(entry['name'])}</b>{_esc(rest)}"


def table(headers: list[str], rows: list[list[str]], right: set[int] = frozenset(),
          flex: int | None = None, width: int = TABLE_WIDTH) -> str:
    """A <pre> block with aligned columns.

    `right` holds the indexes of right-aligned columns. The `flex` column is
    truncated so that every line fits in `width` characters.
    """
    ncol = len(headers)
    widths = [max(len(str(r[i])) for r in [headers] + rows) for i in range(ncol)]
    if flex is not None:
        others = sum(w for i, w in enumerate(widths) if i != flex) + (ncol - 1)
        widths[flex] = max(min(widths[flex], width - others), 4)

    def line(cells):
        out = []
        for i, c in enumerate(cells):
            c = _truncate(str(c), widths[i])
            out.append(c.rjust(widths[i]) if i in right else c.ljust(widths[i]))
        return " ".join(out).rstrip()

    body = "\n".join(line(r) for r in [headers] + rows)
    return f"<pre>{_esc(body)}</pre>"


def stacked_table(headers: list[str], items: list[tuple[str, list[str]]],
                  right: set[int] = frozenset(), width: int = TABLE_WIDTH) -> str:
    """A <pre> block where each item takes two lines: a title (the card), then
    its aligned columns, indented. Card names stay readable on a phone instead
    of being cut to a few letters to make room for the columns.
    """
    ncol = len(headers)
    rows = [cells for _, cells in items]
    widths = [max(len(str(r[i])) for r in [headers] + rows) for i in range(ncol)]

    def line(cells):
        out = []
        for i, c in enumerate(cells):
            c = str(c)
            out.append(c.rjust(widths[i]) if i in right else c.ljust(widths[i]))
        return ("  " + " ".join(out)).rstrip()

    lines = [line(headers)]
    for title, cells in items:
        lines.append(_truncate(title, width))
        lines.append(line(cells))
    return f"<pre>{_esc(chr(10).join(lines))}</pre>"


def _set_code(product: dict) -> str:
    exp = product.get("expansion") or {}
    return (exp.get("code") or "?").upper()


def _offer_link(product: dict) -> str | None:
    bp = product.get("blueprint_id")
    return CARDTRADER_CARD_URL.format(blueprint_id=bp) if bp else None


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def format_alert(card_entry: dict, product: dict) -> str:
    props = product.get("properties_hash", {})
    price = product.get("price", {})
    user = product.get("user", {})
    expansion = product.get("expansion", {}) or {}

    name = _esc(card_entry["name"])
    if card_entry.get("foil"):
        name += f" {FOIL_MARK} foil"

    price_str = _cents_to_eur(price.get("cents", 0))
    threshold_str = _cents_to_eur(_threshold_cents(card_entry))
    condition = short(props.get("condition"))
    language = (props.get("mtg_language") or "?").upper()
    seller = _esc(user.get("username", "Unknown"))
    country = _esc(user.get("country_code", ""))
    set_name = _esc(expansion.get("name_en", "Unknown"))

    lines = [
        f"\U0001f6a8 <b>{name}</b>",
        f"<b>{price_str}</b> (max {threshold_str}) · {condition} · {language} · {_set_code(product)}",
        f"{set_name}",
        f"Seller {seller} ({country})" if country else f"Seller {seller}",
    ]
    link = _offer_link(product)
    if link:
        lines.append(f'<a href="{link}">Open on CardTrader</a>')
    return "\n".join(lines)


def format_offers(card_entry: dict, offers: list[dict], top: int = 3) -> str:
    """Title line for the watch, then a table of the cheapest offers."""
    title = _title(card_entry)
    if not offers:
        return f"{title}\nNo matching offers."

    rows = []
    for p in offers[:top]:
        props = p.get("properties_hash", {})
        user = p.get("user", {})
        seller = user.get("username", "?")
        country = user.get("country_code", "")
        rows.append([
            _amount(p.get("price", {}).get("cents", 0)),
            short(props.get("condition")),
            (props.get("mtg_language") or "?").upper(),
            _set_code(p),
            f"{seller} {country}".strip(),
        ])
    # Keep the country visible when the seller name is cut.
    others = sum(max(len(r[i]) for r in rows + [["€", "Cnd", "Lng", "Set"]]) for i in range(4)) + 4
    room = TABLE_WIDTH - others
    for r in rows:
        seller, _, country = r[4].rpartition(" ")
        if seller and len(r[4]) > room:
            r[4] = _truncate(seller, max(room - len(country) - 1, 3)) + " " + country

    out = [title, table(["€", "Cnd", "Lng", "Set", "Seller"], rows, right={0}, flex=4)]
    below = offers[0].get("price", {}).get("cents", 0) <= _threshold_cents(card_entry)
    link = _offer_link(offers[0])
    footer = f"{OK_MARK} at or below max" if below else ""
    if link:
        footer = (footer + " · " if footer else "") + f'<a href="{link}">cheapest on CardTrader</a>'
    if footer:
        out.append(footer)
    return "\n".join(out)


def _item_title(entry: dict) -> str:
    title = f"{entry.get('id', '')} {entry['name']}".strip()
    return title + (f" {FOIL_MARK}" if entry.get("foil") else "")


def format_check_summary(results: list[tuple[dict, dict | None]]) -> str:
    """One table for /check: the cheapest offer of every watch."""
    if not results:
        return "\U0001f4cb Watchlist is empty."
    items = []
    hits = 0
    for entry, product in results:
        max_cell = _threshold_cell(entry["threshold_eur"])
        if product is None:
            items.append((_item_title(entry), [NONE_MARK, "", "", max_cell, "none "]))
            continue
        cents = product.get("price", {}).get("cents", 0)
        ok = cents <= _threshold_cents(entry)
        hits += ok
        props = product.get("properties_hash", {})
        items.append((_item_title(entry), [
            _set_code(product),
            short(props.get("condition")),
            (props.get("mtg_language") or "?").upper(),
            max_cell,
            _amount(cents) + (OK_MARK if ok else " "),
        ]))
    n = len(results)
    head = f"\U0001f50e <b>Prices now</b> ({n} watch{'es' if n != 1 else ''}, {hits} at or below max)"
    tbl = stacked_table(["Set", "Cnd", "Lng", "Max", "Now"], items, right={3, 4})
    return f"{head}\n{tbl}\n{OK_MARK} at or below max \u00b7 /check &lt;#&gt; for offers"


def format_watchlist(entries: list[dict]) -> str:
    if not entries:
        return "\U0001f4cb Watchlist is empty."

    items = []
    for entry in entries:
        last = entry.get("last_price_cents")
        if last is None:
            now = NONE_MARK + " "
        else:
            now = _amount(last) + (OK_MARK if last <= _threshold_cents(entry) else " ")
        items.append((_item_title(entry), [
            _sets_cell(entry),
            _condition_cell(entry),
            _threshold_cell(entry["threshold_eur"]),
            now,
        ]))

    n = len(entries)
    head = f"\U0001f4cb <b>Watchlist</b> ({n} watch{'es' if n != 1 else ''})"
    tbl = stacked_table(["Set", "Cnd", "Max", "Last"], items, right={2, 3})
    return (f"{head}\n{tbl}\n"
            f"{FOIL_MARK} foil \u00b7 {OK_MARK} at or below max \u00b7 /check &lt;#&gt; \u00b7 /remove &lt;#&gt;")


def format_sets(card_name: str, foil: bool, rows: list[tuple[str, str, int | None]],
                missing: list[tuple[str, str]] = ()) -> str:
    """/sets: one item per printing, (code, set name, cheapest cents or None), cheapest first.

    Each edition name gets its own line, so long names are not cut to fit the
    columns. `missing` lists the Scryfall printings CardTrader has no blueprint for.
    """
    label = _esc(card_name) + (f" {FOIL_MARK} foil" if foil else "")
    total = len(rows) + len(missing)
    out = []
    if rows:
        ordered = sorted(rows, key=lambda r: (r[2] is None, r[2] or 0, r[0]))
        items = [(name, [code.upper(), NONE_MARK if c is None else _amount(c)]) for code, name, c in ordered]
        out.append(f"<b>{label}</b>: {len(rows)} of {total} printing{'s' if total != 1 else ''} on CardTrader")
        out.append(stacked_table(["Set", "From"], items, right={1}))
        out.append(f"From = cheapest {DEFAULT_MIN_CONDITION}+ EN/IT offer \u00b7 use the code with set:")
    else:
        out.append(f"<b>{label}</b>\nNo printings found on CardTrader.")
    if missing:
        names = ", ".join(f"{code.upper()} ({name})" for code, name in sorted(missing))
        out.append(f"Not on CardTrader: {_esc(names)}")
    return "\n".join(out)


def should_alert(card_entry: dict, new_price_cents: int) -> bool:
    threshold_cents = _threshold_cents(card_entry)
    if new_price_cents > threshold_cents:
        return False

    last_alerted = card_entry.get("last_alerted")
    if last_alerted is None:
        return True

    try:
        alerted_dt = datetime.fromisoformat(last_alerted)
    except (ValueError, TypeError):
        return True

    now = datetime.now(timezone.utc)
    if now - alerted_dt > timedelta(hours=ALERT_COOLDOWN_HOURS):
        return True

    last_price = card_entry.get("last_price_cents")
    if last_price is not None and new_price_cents < last_price:
        return True

    return False
