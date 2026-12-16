import asyncio
import logging
import os
from dataclasses import dataclass, field

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import Update
from telegram.error import BadRequest, NetworkError
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, filters

import cardtrader
import scryfall
import watchlist
from alerts import (
    PARSE_MODE,
    format_alert,
    format_check_summary,
    format_offers,
    format_sets,
    format_watchlist,
    should_alert,
    watch_label,
)
from conditions import DEFAULT_MIN_CONDITION, parse_condition
from config import CHECK_INTERVAL_HOURS, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from price_checker import check_all_prices, cheapest_by_set, get_offers

try:
    # tgkit: token redaction in every record, httpx (which logs token URLs) at WARNING
    from tgkit import setup_logging
    setup_logging("mtg-price-bot")
except ImportError:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Command parsing helpers
# ---------------------------------------------------------------------------

ADD_USAGE = (
    "Usage: /add <card name> <max price> [foil] [set:<codes>] [cond:<grade>]\n"
    "e.g. /add Ragavan, Nimble Pilferer 50 set:mh2 cond:nm"
)


@dataclass
class AddArgs:
    name: str
    threshold: float
    foil: bool = False
    sets: list[str] = field(default_factory=list)
    min_condition: str = DEFAULT_MIN_CONDITION


def _strip_command(parts: list[str], command: str) -> list[str]:
    if parts and parts[0].lower().startswith(f"/{command}"):
        return parts[1:]
    return parts


def _pop_options(parts: list[str]) -> tuple[list[str], list[str], str | None]:
    """Remove set:/cond: words from anywhere. Returns (rest, sets, condition code)."""
    rest, sets, condition = [], [], None
    for word in parts:
        key, sep, value = word.partition(":")
        key = key.lower()
        if sep and key in ("set", "sets", "edition", "ed"):
            codes = [c.strip().lower() for c in value.split(",") if c.strip()]
            if not codes:
                raise ValueError("set: needs at least one set code, e.g. set:mh2 or set:mh2,2x2")
            sets.extend(codes)
        elif sep and key in ("cond", "condition", "c"):
            condition = parse_condition(value)
        else:
            rest.append(word)
    return rest, sorted(set(sets)), condition


def parse_add_args(text: str) -> AddArgs:
    """Parse `/add <card name> <threshold> [foil] [set:<codes>] [cond:<grade>]`."""
    parts = _strip_command(text.strip().split(), "add")
    if not parts:
        raise ValueError(ADD_USAGE)

    parts, sets, condition = _pop_options(parts)

    foil = False
    if parts and parts[-1].lower() == "foil":
        foil = True
        parts = parts[:-1]

    if not parts:
        raise ValueError(ADD_USAGE)

    # Last remaining token should be the numeric threshold
    try:
        threshold = float(parts[-1].replace(",", ".").lstrip("\u20ac"))
    except ValueError:
        raise ValueError("Could not parse the max price.\n" + ADD_USAGE)

    name_parts = parts[:-1]
    if not name_parts:
        raise ValueError("Card name is missing.\n" + ADD_USAGE)

    card_name = " ".join(name_parts).strip().rstrip(",").strip()
    return AddArgs(card_name, threshold, foil, sets, condition or DEFAULT_MIN_CONDITION)


def _watch_number(parts: list[str]) -> int | None:
    """3 or #3 as the only argument -> 3."""
    if len(parts) == 1 and parts[0].lstrip("#").isdigit():
        return int(parts[0].lstrip("#"))
    return None


def parse_check_args(text: str) -> str | int | None:
    """Parse `/check [card name | #]`. None means all watches."""
    parts = _strip_command(text.strip().split(), "check")
    if not parts:
        return None
    number = _watch_number(parts)
    if number is not None:
        return number
    return " ".join(parts).strip()


def parse_remove_args(text: str) -> int | tuple[str, bool]:
    """Parse `/remove <#>` or `/remove <card name> [foil]`."""
    parts = _strip_command(text.strip().split(), "remove")
    if not parts:
        raise ValueError("Usage: /remove <#> (number from /list) or /remove <card name> [foil]")

    number = _watch_number(parts)
    if number is not None:
        return number

    foil = False
    if parts[-1].lower() == "foil":
        foil = True
        parts = parts[:-1]

    if not parts:
        raise ValueError("Card name is missing. Usage: /remove <#> or /remove <card name> [foil]")

    card_name = " ".join(parts).strip().rstrip(",").strip()
    return card_name, foil


def parse_sets_args(text: str) -> tuple[str, bool]:
    """Parse `/sets <card name> [foil]`."""
    parts = _strip_command(text.strip().split(), "sets")
    foil = False
    if parts and parts[-1].lower() == "foil":
        foil = True
        parts = parts[:-1]
    if not parts:
        raise ValueError("Usage: /sets <card name> [foil]")
    return " ".join(parts).strip().rstrip(",").strip(), foil


# ---------------------------------------------------------------------------
# Telegram command handlers
# ---------------------------------------------------------------------------

HELP_TEXT = (
    "<b>Scrollrack</b> \U0001f0cf CardTrader price alerts\n"
    "\n"
    "<b>/add</b> &lt;card&gt; &lt;max \u20ac&gt; [foil] [set:&lt;codes&gt;] [cond:&lt;grade&gt;]\n"
    "  /add Ragavan, Nimble Pilferer 50 set:mh2 cond:nm\n"
    "  /add Sol Ring 3 set:cmm,c21\n"
    "  set: limits to those printings (default: any)\n"
    "  cond: minimum grade MT &gt; NM &gt; SP &gt; MP &gt; PL &gt; HP &gt; PO (default: SP)\n"
    "<b>/sets</b> &lt;card&gt; [foil] \u2014 printings, set codes, cheapest offers\n"
    "<b>/list</b> \u2014 watchlist\n"
    "<b>/check</b> \u2014 all prices now \u00b7 <b>/check</b> &lt;card or #&gt; \u2014 cheapest offers\n"
    "<b>/remove</b> &lt;#&gt; or &lt;card&gt; [foil]\n"
    "<b>/help</b> \u2014 this message\n"
    "\n"
    "Offers count when in English or Italian and the seller is not on vacation."
)


SEND_ATTEMPTS = 3


async def send_with_retry(send, *args, **kwargs):
    """Call a Telegram send method, retrying network failures.

    A dropped connection to Telegram (seen on the NUC as httpx.ConnectError
    during TLS) lost a /check reply. BadRequest is a NetworkError subclass in
    python-telegram-bot but means the message itself was refused, so it is
    not retried.
    """
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            return await send(*args, **kwargs)
        except BadRequest:
            raise
        except NetworkError as e:
            if attempt == SEND_ATTEMPTS:
                raise
            wait = 2 ** (attempt - 1)
            logger.warning("Telegram send failed (%s), retry %d/%d in %ds",
                           e, attempt, SEND_ATTEMPTS - 1, wait)
            await asyncio.sleep(wait)


async def _reply(update: Update, text: str, **kwargs) -> None:
    await send_with_retry(update.message.reply_text, text, **kwargs)


async def _reply_html(update: Update, text: str) -> None:
    await _reply(update, text, parse_mode=PARSE_MODE, disable_web_page_preview=True)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply_html(update, HELP_TEXT)


async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_add_args(update.message.text)
    except ValueError as e:
        await _reply(update, str(e))
        return

    foil_label = " (foil)" if args.foil else ""
    await _reply(update, f"Searching for \"{args.name}\"{foil_label}...")

    # Resolve via Scryfall -> CardTrader
    try:
        printings = await asyncio.to_thread(scryfall.search_card, args.name)
    except Exception:
        logger.exception("Scryfall search failed for '%s'", args.name)
        await _reply(update, f"Error searching Scryfall for \"{args.name}\".")
        return

    if not printings:
        await _reply(update, f"Card \"{args.name}\" not found on Scryfall.")
        return

    # Use the canonical name from Scryfall
    canonical_name = printings[0].get("name", args.name)

    if args.sets:
        known = {p["set"].lower() for p in printings}
        unknown = [s for s in args.sets if s not in known]
        if unknown:
            codes = ", ".join(sorted(c.upper() for c in known))
            if len(codes) > 300:
                codes = codes[:300] + "\u2026"
            await _reply(update, 
                f"\"{canonical_name}\" was not printed in: {', '.join(u.upper() for u in unknown)}.\n"
                f"Printings: {codes}\n"
                f"/sets {canonical_name} shows them with prices."
            )
            return

    try:
        blueprint_ids = await asyncio.to_thread(
            cardtrader.resolve_blueprint_ids, canonical_name, printings, args.sets or None)
    except Exception:
        logger.exception("Blueprint resolution failed for '%s'", canonical_name)
        await _reply(update, 
            f"Error resolving CardTrader blueprints for \"{canonical_name}\"."
        )
        return

    if not blueprint_ids:
        await _reply(update, 
            f"Warning: No CardTrader blueprints found for \"{canonical_name}\". "
            f"Adding to watchlist anyway \u2014 price checks will return no results."
        )

    added_by = None
    if update.message.from_user:
        added_by = update.message.from_user.username or update.message.from_user.first_name

    entry = watchlist.add_card(
        name=canonical_name,
        foil=args.foil,
        threshold_eur=args.threshold,
        blueprint_ids=blueprint_ids,
        added_by=added_by,
        sets=args.sets,
        min_condition=args.min_condition,
    )

    bp_count = len(blueprint_ids)
    await _reply(update, 
        f"\u2705 Watching {watch_label(entry)} "
        f"({bp_count} CardTrader blueprint{'s' if bp_count != 1 else ''})"
    )


async def cmd_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        target = parse_remove_args(update.message.text)
    except ValueError as e:
        await _reply(update, str(e))
        return

    if isinstance(target, int):
        removed = watchlist.remove_by_id(target)
        if removed:
            await _reply(update, f"\u2705 Removed {watch_label(removed)}.")
        else:
            await _reply(update, f"No watch #{target}. /list shows the numbers.")
        return

    card_name, foil = target
    foil_label = " (foil)" if foil else ""
    if watchlist.remove_card(card_name, foil):
        await _reply(update, f"\u2705 Removed \"{card_name}\"{foil_label} from watchlist.")
    else:
        await _reply(update, f"\"{card_name}\"{foil_label} not found in watchlist.")


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply_html(update, format_watchlist(watchlist.get_all()))


async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = parse_check_args(update.message.text)
    entries = watchlist.get_all()

    if target is None:
        if not entries:
            await _reply(update, "Watchlist is empty.")
            return
        await _reply(update, f"Checking prices for {len(entries)} watch(es)...")
        results = await asyncio.to_thread(check_all_prices, entries)
        for entry, cheapest in results:
            if cheapest:
                _update_entry_from_product(entry, cheapest)
        await _reply_html(update, format_check_summary(results))
        return

    if isinstance(target, int):
        matches = [e for e in entries if e["id"] == target]
        missing = f"No watch #{target}. /list shows the numbers."
    else:
        matches = [e for e in entries if e["name"].lower() == target.lower()]
        missing = f"\"{target}\" not found in watchlist."
    if not matches:
        await _reply(update, missing)
        return

    if isinstance(target, int):
        await _reply(update, f"Checking #{target} {matches[0]['name']}...")
    else:
        await _reply(update, f"Checking \"{matches[0]['name']}\"...")
    for entry in matches:
        offers = await asyncio.to_thread(get_offers, entry)
        if offers:
            _update_entry_from_product(entry, offers[0])
        await _reply_html(update, format_offers(entry, offers))


async def cmd_sets(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        card_name, foil = parse_sets_args(update.message.text)
    except ValueError as e:
        await _reply(update, str(e))
        return

    try:
        printings = await asyncio.to_thread(scryfall.search_card, card_name)
    except Exception:
        logger.exception("Scryfall search failed for '%s'", card_name)
        await _reply(update, f"Error searching Scryfall for \"{card_name}\".")
        return
    if not printings:
        await _reply(update, f"Card \"{card_name}\" not found on Scryfall.")
        return

    canonical_name = printings[0].get("name", card_name)
    n_sets = len({p["set"] for p in printings})
    await _reply(update, 
        f"Checking {n_sets} printing{'s' if n_sets != 1 else ''} of \"{canonical_name}\" on CardTrader..."
    )
    try:
        by_set = await asyncio.to_thread(cardtrader.resolve_printings, canonical_name, printings)
        rows = await asyncio.to_thread(cheapest_by_set, by_set, foil)
    except Exception:
        logger.exception("/sets failed for '%s'", canonical_name)
        await _reply(update, f"Error reading CardTrader for \"{canonical_name}\".")
        return
    names = {}
    for p in printings:
        names.setdefault(p["set"].lower(), p.get("set_name") or p["set"].upper())
    missing = [(code, name) for code, name in names.items() if code not in by_set]
    await _reply_html(update, format_sets(canonical_name, foil, rows, missing))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _update_entry_from_product(entry: dict, product: dict) -> None:
    """Update watchlist entry with latest price info from a product."""
    props = product.get("properties_hash", {})
    price = product.get("price", {})
    user = product.get("user", {})
    expansion = product.get("expansion", {}) or {}

    watchlist.update_card_price(
        watch_id=entry["id"],
        price_cents=price.get("cents", 0),
        currency=price.get("currency", "EUR"),
        condition=props.get("condition", ""),
        language=props.get("mtg_language", ""),
        seller=user.get("username", ""),
        seller_country=user.get("country_code", ""),
        set_name=expansion.get("name_en", ""),
        set_code=(expansion.get("code") or "").lower() or None,
        blueprint_id=product.get("blueprint_id"),
    )


# ---------------------------------------------------------------------------
# Scheduled price check
# ---------------------------------------------------------------------------

async def scheduled_price_check(app) -> None:
    """Run by APScheduler every CHECK_INTERVAL_HOURS."""
    logger.info("Running scheduled price check...")
    try:
        entries = watchlist.get_all()
        if not entries:
            logger.info("Watchlist is empty, skipping scheduled check.")
            return

        results = await asyncio.to_thread(check_all_prices, entries)
        for entry, cheapest in results:
            if cheapest is None:
                continue

            _update_entry_from_product(entry, cheapest)
            price_cents = cheapest.get("price", {}).get("cents", 0)

            if should_alert(entry, price_cents):
                text = format_alert(entry, cheapest)
                try:
                    await send_with_retry(
                        app.bot.send_message,
                        chat_id=TELEGRAM_CHAT_ID, text=text,
                        parse_mode=PARSE_MODE, disable_web_page_preview=True,
                    )
                    watchlist.mark_alerted(entry["id"])
                    logger.info("Sent alert for '%s'", entry["name"])
                except Exception:
                    logger.exception("Failed to send alert for '%s'", entry["name"])

    except Exception:
        logger.exception("Scheduled price check failed")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

COMMANDS = {
    "help": cmd_help,
    "start": cmd_help,
    "add": cmd_add,
    "remove": cmd_remove,
    "list": cmd_list,
    "check": cmd_check,
    "sets": cmd_sets,
}

# New messages only. PTB's CommandHandler also matches edited messages by
# default; for those update.message is None, and an edited /add was re-run.
NEW_MESSAGES = filters.UpdateType.MESSAGE


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log a failed command and say so in the chat, instead of failing silently."""
    logger.error("Command failed", exc_info=context.error)
    message = getattr(update, "effective_message", None)
    if message is None:
        return
    try:
        await send_with_retry(
            message.reply_text,
            "\u26a0\ufe0f That command failed. The error is in the bot log "
            "(journalctl --user -u mtg-price-bot)."
        )
    except Exception:
        logger.exception("Could not report the error in the chat")


def register_handlers(app) -> None:
    for name, handler in COMMANDS.items():
        app.add_handler(CommandHandler(name, handler, filters=NEW_MESSAGES))
    app.add_error_handler(on_error)


def main() -> None:
    # Ensure data directory exists
    os.makedirs("data", exist_ok=True)

    # Load watchlist
    entries = watchlist.get_all()
    logger.info("Loaded watchlist with %d entries", len(entries))

    # Pre-cache CardTrader expansions
    try:
        expansions = cardtrader.get_expansions()
        logger.info("Cached %d CardTrader expansions", len(expansions))
    except Exception:
        logger.exception("Failed to fetch CardTrader expansions on startup")

    # Build Telegram application
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    register_handlers(app)

    # Start APScheduler inside the event loop via post_init
    async def start_scheduler(application):
        scheduler = AsyncIOScheduler()
        scheduler.add_job(
            scheduled_price_check,
            "interval",
            hours=CHECK_INTERVAL_HOURS,
            args=[application],
            id="price_check",
            name="Hourly price check",
        )
        scheduler.start()
        logger.info("Scheduler started (interval: %d hour(s))", CHECK_INTERVAL_HOURS)

    app.post_init = start_scheduler

    # Start polling
    logger.info("Starting Telegram bot polling...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
