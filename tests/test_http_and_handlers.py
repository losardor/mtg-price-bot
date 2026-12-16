"""Regression tests for 2026-11-27 on makerfaire-nuc.

1. Scryfall answered 400 (rule generic_user_agent) because requests went out
   without User-Agent and Accept headers: every Scryfall and CardTrader call
   must carry both.
2. An edited /add was handled again, with update.message None: command
   handlers must ignore edited messages.
3. /marketplace/products returns {"<blueprint_id>": [products]}; the products
   were dropped, so /check and the hourly check never found an offer.
"""
from datetime import datetime, timezone

import responses
from telegram import Chat, Message, Update, User
from telegram.ext import ApplicationBuilder, CommandHandler

import bot
import cardtrader
import scryfall

SEARCH = "https://api.scryfall.com/cards/search"


@responses.activate
def test_scryfall_sends_user_agent_and_accept():
    responses.add(responses.GET, SEARCH, json={"data": [{"id": "x", "set": "c21"}], "has_more": False})
    scryfall.search_card("Sol Ring")
    sent = responses.calls[0].request.headers
    assert sent["Accept"] == "application/json"
    assert sent["User-Agent"].startswith("mtg-price-bot/")
    assert "python-requests" not in sent["User-Agent"]


@responses.activate
def test_scryfall_headers_on_every_page():
    responses.add(responses.GET, SEARCH,
                  json={"data": [{"id": "a"}], "has_more": True, "next_page": SEARCH + "?page=2"})
    responses.add(responses.GET, SEARCH + "?page=2", json={"data": [{"id": "b"}], "has_more": False})
    assert len(scryfall.search_card("Sol Ring")) == 2
    assert all(c.request.headers["Accept"] == "application/json" for c in responses.calls)


@responses.activate
def test_cardtrader_sends_user_agent_and_accept():
    url = "https://api.cardtrader.com/api/v2/expansions"
    responses.add(responses.GET, url, json=[])
    cardtrader._request_with_retry("GET", url)
    sent = responses.calls[0].request.headers
    assert sent["Accept"] == "application/json"
    assert sent["User-Agent"].startswith("mtg-price-bot/")
    assert sent["Authorization"].startswith("Bearer ")


def _update(edited: bool) -> Update:
    msg = Message(message_id=1, date=datetime.now(timezone.utc),
                  chat=Chat(id=1, type="private"), from_user=User(id=1, first_name="T", is_bot=False),
                  text="/add Sol Ring 1")
    return Update(update_id=1, edited_message=msg) if edited else Update(update_id=1, message=msg)


def test_command_handlers_ignore_edited_messages():
    app = ApplicationBuilder().token("123456:TEST").build()
    bot.register_handlers(app)
    handlers = [h for h in app.handlers[0] if isinstance(h, CommandHandler)]
    assert {c for h in handlers for c in h.commands} == set(bot.COMMANDS)
    for h in handlers:
        assert h.filters.check_update(_update(edited=False))
        assert not h.filters.check_update(_update(edited=True))


@responses.activate
def test_marketplace_products_keyed_by_blueprint():
    """Live shape: {"<blueprint_id>": [products]}; before the fix only the key was kept."""
    url = "https://api.cardtrader.com/api/v2/marketplace/products"
    responses.add(responses.GET, url, json={"4459": [{"id": 1, "price": {"cents": 131}},
                                                    {"id": 2, "price": {"cents": 150}}]})
    responses.add(responses.GET, url, json={"4459": [{"id": 3, "price": {"cents": 99}}]})
    products = cardtrader.get_marketplace_products(4459)
    assert [p["id"] for p in products] == [1, 2, 3]


def test_check_finds_offer_from_keyed_payload(monkeypatch):
    import price_checker
    payload = {"4459": [{"id": 7, "price": {"cents": 131, "currency": "EUR"},
                         "properties_hash": {"condition": "Near Mint", "mtg_language": "en",
                                             "mtg_foil": False}}]}
    monkeypatch.setattr(price_checker, "get_marketplace_products",
                        lambda bp: cardtrader._products_from_payload(payload))
    cheapest = price_checker.check_card_price({"blueprint_ids": [4459], "foil": False})
    assert cheapest["id"] == 7


# ---------------------------------------------------------------------------
# Edition and condition through the handlers
# ---------------------------------------------------------------------------

import asyncio
from unittest.mock import AsyncMock, MagicMock

import watchlist


def _msg_update(text):
    update = MagicMock()
    update.message.text = text
    update.message.reply_text = AsyncMock()
    update.message.from_user.username = "tester"
    return update


def _replies(update):
    return [c.args[0] for c in update.message.reply_text.call_args_list]


PRINTINGS = [{"id": "aaa", "set": "mh2", "name": "Ragavan, Nimble Pilferer"},
             {"id": "bbb", "set": "2x2", "name": "Ragavan, Nimble Pilferer"}]


def test_add_with_set_and_condition(tmp_watchlist, monkeypatch):
    monkeypatch.setattr(scryfall, "search_card", lambda name: PRINTINGS)
    seen = {}

    def resolve(name, printings, sets=None):
        seen["sets"] = sets
        return [1001]
    monkeypatch.setattr(cardtrader, "resolve_blueprint_ids", resolve)

    update = _msg_update("/add Ragavan 50 set:mh2 cond:nm")
    asyncio.run(bot.cmd_add(update, None))
    assert seen["sets"] == ["mh2"]
    [entry] = watchlist.get_all()
    assert entry["sets"] == ["mh2"] and entry["min_condition"] == "NM"
    assert "MH2" in _replies(update)[-1] and "NM+" in _replies(update)[-1]


def test_add_with_unknown_set_is_refused(tmp_watchlist, monkeypatch):
    monkeypatch.setattr(scryfall, "search_card", lambda name: PRINTINGS)
    monkeypatch.setattr(cardtrader, "resolve_blueprint_ids",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("not called")))
    update = _msg_update("/add Ragavan 50 set:lea")
    asyncio.run(bot.cmd_add(update, None))
    assert watchlist.get_all() == []
    assert "not printed in: LEA" in _replies(update)[-1]
    assert "2X2, MH2" in _replies(update)[-1]


def test_remove_by_number(tmp_watchlist):
    watchlist.add_card("A", False, 1.0, [1])
    update = _msg_update("/remove 1")
    asyncio.run(bot.cmd_remove(update, None))
    assert watchlist.get_all() == []
    assert "Removed #1 A" in _replies(update)[-1]


def test_list_is_sent_as_html(tmp_watchlist):
    watchlist.add_card("A & B", False, 1.0, [1])
    update = _msg_update("/list")
    asyncio.run(bot.cmd_list(update, None))
    call = update.message.reply_text.call_args
    assert call.kwargs["parse_mode"] == "HTML"
    assert "A &amp; B" in call.args[0]


def test_check_by_number_uses_watch_filters(tmp_watchlist, monkeypatch):
    import price_checker
    watchlist.add_card("Ragavan", False, 50.0, [1], sets=["mh2"], min_condition="NM")
    offers = [{"blueprint_id": 1, "price": {"cents": c, "currency": "EUR"},
               "properties_hash": {"condition": cond, "mtg_language": "en", "mtg_foil": False},
               "user": {"username": "s", "country_code": "IT"},
               "expansion": {"code": code, "name_en": "x"}}
              for c, cond, code in [(3000, "Slightly Played", "mh2"),   # below NM
                                    (3500, "Near Mint", "2x2"),         # other set
                                    (4500, "Near Mint", "mh2")]]        # the match
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: offers)
    update = _msg_update("/check 1")
    asyncio.run(bot.cmd_check(update, None))
    text = _replies(update)[-1]
    assert "45.00" in text and "30.00" not in text and "35.00" not in text
    assert watchlist.get_all()[0]["last_price_cents"] == 4500


def test_sets_command(monkeypatch):
    import price_checker
    monkeypatch.setattr(scryfall, "search_card", lambda name: PRINTINGS)
    monkeypatch.setattr(cardtrader, "resolve_printings", lambda name, p: {
        "mh2": {"name": "Modern Horizons 2", "blueprint_ids": [1]},
        "2x2": {"name": "Double Masters 2022", "blueprint_ids": [2]}})
    prices = {1: 4500, 2: 3900}
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: [
        {"blueprint_id": bp, "price": {"cents": prices[bp]},
         "properties_hash": {"condition": "Near Mint", "mtg_language": "en", "mtg_foil": False}}])
    update = _msg_update("/sets Ragavan")
    asyncio.run(bot.cmd_sets(update, None))
    text = _replies(update)[-1]
    assert text.index("2X2") < text.index("MH2")  # cheapest first
    assert "39.00" in text and "45.00" in text
    assert "Not on CardTrader" not in text


def test_sets_names_printings_missing_on_cardtrader(monkeypatch):
    import price_checker
    printings = PRINTINGS + [{"id": "ccc", "set": "sld", "set_name": "Secret Lair Drop",
                              "name": "Ragavan, Nimble Pilferer"}]
    monkeypatch.setattr(scryfall, "search_card", lambda name: printings)
    monkeypatch.setattr(cardtrader, "resolve_printings", lambda name, p: {
        "mh2": {"name": "Modern Horizons 2", "blueprint_ids": [1]}})
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: [])
    update = _msg_update("/sets Ragavan")
    asyncio.run(bot.cmd_sets(update, None))
    replies = _replies(update)
    assert "Checking 3 printings" in replies[0]
    assert "1 of 3 printings on CardTrader" in replies[-1]
    assert "2X2" in replies[-1].split("Not on CardTrader:")[1]
    assert "SLD (Secret Lair Drop)" in replies[-1]


def test_check_by_number_says_checking_first(tmp_watchlist, monkeypatch):
    import price_checker
    watchlist.add_card("Shahrazad", False, 350.0, [1])
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: [])
    update = _msg_update("/check 1")
    asyncio.run(bot.cmd_check(update, None))
    replies = _replies(update)
    assert replies[0] == "Checking #1 Shahrazad..."
    assert "No matching offers" in replies[-1]


def test_failed_command_is_reported_in_chat():
    update = MagicMock()
    update.effective_message.reply_text = AsyncMock()
    context = MagicMock()
    context.error = RuntimeError("boom")
    asyncio.run(bot.on_error(update, context))
    assert "failed" in update.effective_message.reply_text.call_args.args[0]


def test_error_handler_registered():
    app = ApplicationBuilder().token("123456:TEST").build()
    bot.register_handlers(app)
    assert bot.on_error in app.error_handlers


def test_scheduled_alert_is_html_and_marks_the_watch(tmp_watchlist, monkeypatch):
    import price_checker
    watchlist.add_card("Ragavan", False, 50.0, [1], sets=["mh2"], min_condition="NM")
    watchlist.add_card("Ragavan", False, 10.0, [1])  # same card, not met
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: [
        {"blueprint_id": 1, "price": {"cents": 4500, "currency": "EUR"},
         "properties_hash": {"condition": "Near Mint", "mtg_language": "en", "mtg_foil": False},
         "user": {"username": "s", "country_code": "IT"}, "expansion": {"code": "mh2", "name_en": "MH2"}}])
    monkeypatch.setattr(price_checker.time, "sleep", lambda s: None)
    app = MagicMock()
    app.bot.send_message = AsyncMock()
    asyncio.run(bot.scheduled_price_check(app))
    assert app.bot.send_message.await_count == 1
    assert app.bot.send_message.call_args.kwargs["parse_mode"] == "HTML"
    first, second = watchlist.get_all()
    assert first["last_alerted"] is not None and second["last_alerted"] is None


# ---------------------------------------------------------------------------
# 2026-12-16 on makerfaire-nuc: the /check 1 reply was lost to
# telegram.error.NetworkError (httpx.ConnectError during TLS to Telegram).
# ---------------------------------------------------------------------------

from telegram.error import BadRequest, NetworkError


def _no_sleep(monkeypatch):
    async def instant(_):
        return None
    monkeypatch.setattr(bot.asyncio, "sleep", instant)


def test_send_retries_network_errors(monkeypatch):
    _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=[NetworkError("httpx.ConnectError: "), "sent"])
    assert asyncio.run(bot.send_with_retry(send, "hi")) == "sent"
    assert send.await_count == 2


def test_send_gives_up_after_three_attempts(monkeypatch):
    _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=NetworkError("down"))
    try:
        asyncio.run(bot.send_with_retry(send, "hi"))
    except NetworkError:
        pass
    else:
        raise AssertionError("should raise")
    assert send.await_count == 3


def test_send_does_not_retry_bad_request(monkeypatch):
    _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=BadRequest("can't parse entities"))
    try:
        asyncio.run(bot.send_with_retry(send, "hi"))
    except BadRequest:
        pass
    assert send.await_count == 1


def test_check_reply_survives_one_dropped_connection(tmp_watchlist, monkeypatch):
    import price_checker
    _no_sleep(monkeypatch)
    watchlist.add_card("Shahrazad", False, 350.0, [1])
    monkeypatch.setattr(price_checker, "get_marketplace_products", lambda bp: [])
    update = _msg_update("/check 1")
    update.message.reply_text = AsyncMock(side_effect=[None, NetworkError("httpx.ConnectError: "), None])
    asyncio.run(bot.cmd_check(update, None))
    assert update.message.reply_text.await_count == 3
    assert "No matching offers" in update.message.reply_text.call_args.args[0]
