from datetime import datetime, timedelta, timezone

import pytest
from alerts import format_alert, format_watchlist, should_alert


import html
import re

from alerts import (
    TABLE_WIDTH, format_check_summary, format_offers, format_sets, table, watch_label,
)


def _pre_lines(text):
    """Lines inside the <pre> block, unescaped, as a phone would show them."""
    m = re.search(r"<pre>(.*?)</pre>", text, re.S)
    assert m, text
    return html.unescape(m.group(1)).split("\n")


def _offer(cents, cond="Near Mint", lang="en", code="mh2", seller="seller_a", country="IT", bp=500):
    return {"blueprint_id": bp, "price": {"cents": cents, "currency": "EUR"},
            "properties_hash": {"condition": cond, "mtg_language": lang, "mtg_foil": False},
            "user": {"username": seller, "country_code": country},
            "expansion": {"code": code, "name_en": "Modern Horizons 2"}}


class TestFormatAlert:
    def test_basic_alert(self, watchlist_entry_basic, product_nm_en):
        result = format_alert(watchlist_entry_basic, product_nm_en)
        assert "<b>Ragavan, Nimble Pilferer</b>" in result
        assert "\u20ac12.00" in result  # price
        assert "\u20ac45.00" in result  # threshold
        assert "NM" in result
        assert "seller_a" in result
        assert "Modern Horizons 2" in result
        assert 'href="https://www.cardtrader.com/cards/500"' in result

    def test_foil_alert(self, watchlist_entry_foil, product_foil):
        result = format_alert(watchlist_entry_foil, product_foil)
        assert "\u2605 foil" in result
        assert "The One Ring" in result
        assert "\u20ac35.00" in result
        assert "The Lord of the Rings" in result

    def test_html_escaped(self, watchlist_entry_basic, product_nm_en):
        product_nm_en["user"]["username"] = "<b>evil&co</b>"
        result = format_alert(watchlist_entry_basic, product_nm_en)
        assert "&lt;b&gt;evil&amp;co&lt;/b&gt;" in result


class TestTable:
    def test_columns_aligned_and_fit(self):
        out = table(["#", "Card", "Max"],
                    [["1", "Ragavan, Nimble Pilferer the very long", "50"], ["12", "Sol Ring", "3"]],
                    right={0, 2}, flex=1)
        lines = _pre_lines(out)
        assert all(len(l) <= TABLE_WIDTH for l in lines)
        assert "\u2026" in lines[1]
        assert lines[2].startswith("12 Sol Ring")
        # right-aligned last column ends at the same place
        assert len(lines[1]) == len(lines[2])

    def test_escapes(self):
        assert "&lt;x&gt;" in table(["a"], [["<x>"]])


class TestFormatOffers:
    def test_top_three_cheapest(self, watchlist_entry_basic):
        offers = [_offer(c, seller=f"s{c}") for c in (1000, 1100, 1200, 1300)]
        out = format_offers(watchlist_entry_basic, offers)
        lines = _pre_lines(out)
        assert len(lines) == 4  # header + 3
        assert lines[1].lstrip().startswith("10.00")
        assert "s1300" not in out
        assert all(len(l) <= TABLE_WIDTH for l in lines)
        assert "at or below max" in out  # 10 <= 45

    def test_long_seller_keeps_country(self, watchlist_entry_basic):
        out = format_offers(watchlist_entry_basic, [_offer(4620, seller="averyveryverylongsellername", country="DE")])
        line = _pre_lines(out)[1]
        assert line.endswith(" DE")
        assert len(line) <= TABLE_WIDTH

    def test_no_offers(self, watchlist_entry_basic):
        assert "No matching offers" in format_offers(watchlist_entry_basic, [])

    def test_title_shows_filters(self):
        entry = {"id": 3, "name": "Ragavan", "foil": True, "sets": ["mh2"], "min_condition": "NM",
                 "threshold_eur": 50.0}
        out = format_offers(entry, [])
        assert out.startswith("#3 <b>Ragavan</b> \u2605 foil \u00b7 MH2 \u00b7 NM+ \u00b7 max \u20ac50.00")


class TestCheckSummary:
    def test_one_table_for_all(self, watchlist_entry_basic, watchlist_entry_foil):
        watchlist_entry_basic["id"], watchlist_entry_foil["id"] = 1, 2
        out = format_check_summary([(watchlist_entry_basic, _offer(4000)),
                                    (watchlist_entry_foil, None)])
        lines = _pre_lines(out)
        assert len(lines) == 5  # header + two lines per watch
        assert lines[1] == "1 Ragavan, Nimble Pilferer"
        assert lines[2].endswith("40.00\u2713")
        assert lines[3] == "2 The One Ring \u2605"
        assert lines[4].lstrip().startswith("\u2014")
        assert "1 at or below max" in out
        assert all(len(l) <= TABLE_WIDTH for l in lines)


class TestFormatWatchlist:
    def test_empty_list(self):
        result = format_watchlist([])
        assert "empty" in result.lower()

    def test_multiple_entries(self, watchlist_entry_basic, watchlist_entry_foil):
        watchlist_entry_basic["id"], watchlist_entry_foil["id"] = 1, 2
        result = format_watchlist([watchlist_entry_basic, watchlist_entry_foil])
        assert "2 watches" in result
        lines = _pre_lines(result)
        assert lines[1] == "1 Ragavan, Nimble Pilferer"
        assert lines[3] == "2 The One Ring \u2605"
        assert all(len(l) <= TABLE_WIDTH for l in lines)

    def test_entry_without_last_price(self, watchlist_entry_basic):
        result = format_watchlist([watchlist_entry_basic])
        assert "1 watch)" in result
        assert _pre_lines(result)[2].endswith("\u2014")

    def test_entry_with_last_price(self, watchlist_entry_foil):
        result = format_watchlist([watchlist_entry_foil])
        assert "110.00" in result  # 11000 cents

    def test_sets_and_condition_columns(self):
        entry = {"id": 7, "name": "Sol Ring", "foil": False, "sets": ["c21", "cmm"],
                 "min_condition": "NM", "threshold_eur": 2.5, "last_price_cents": 200}
        line = _pre_lines(format_watchlist([entry]))[2]
        assert "C21+" in line and "NM+" in line and "2.50" in line
        assert line.endswith("2.00\u2713")

    def test_old_entry_defaults(self):
        entry = {"name": "Test Card", "foil": False, "threshold_eur": 50.0, "last_price_cents": 4000}
        line = _pre_lines(format_watchlist([entry]))[2]
        assert "any" in line and "SP+" in line and "\u2713" in line


class TestFormatWatchlistAlignment:
    def test_numbers_line_up_with_and_without_mark(self):
        a = {"id": 1, "name": "A", "foil": False, "threshold_eur": 50.0, "last_price_cents": 4000}
        b = {"id": 2, "name": "B", "foil": False, "threshold_eur": 50.0, "last_price_cents": 12500}
        lines = _pre_lines(format_watchlist([a, b]))
        assert lines[2].index("40.00") + 5 == lines[4].index("125.00") + 6


class TestFormatSetsLayout:
    def test_cheapest_first_and_missing_last(self):
        out = format_sets("Sol Ring", False, [("c21", "Commander 2021", 150), ("lea", "Limited Edition Alpha", None),
                                              ("cmm", "Commander Masters", 90)])
        lines = _pre_lines(out)
        assert lines[1] == "Commander Masters" and lines[2].split() == ["CMM", "0.90"]
        assert lines[3] == "Commander 2021" and lines[5] == "Limited Edition Alpha"
        assert all(len(l) <= TABLE_WIDTH for l in lines)
        assert "3 of 3 printings on CardTrader" in out

    def test_long_edition_names_are_not_cut(self):
        out = format_sets("Plateau", False, [("lea", "Limited Edition Alpha", 335063)])
        assert "Limited Edition Alpha\n" in html.unescape(out)
        assert "\u2026" not in out

    def test_missing_printings_are_named(self):
        out = format_sets("Plateau", False, [("3ed", "Revised Edition", 37464)],
                          missing=[("ced", "Collectors' Edition"), ("30a", "30th Anniversary Edition")])
        assert "1 of 3 printings on CardTrader" in out
        assert "Not on CardTrader: 30A (30th Anniversary Edition), CED (Collectors' Edition)" in out

    def test_none(self):
        assert "No printings" in format_sets("X", False, [])


class TestWatchLabel:
    def test_any_printing(self, watchlist_entry_basic):
        assert watch_label(watchlist_entry_basic, number=False) == (
            "Ragavan, Nimble Pilferer \u00b7 any printing \u00b7 SP+ \u00b7 max \u20ac45.00")


class TestShouldAlert:
    def test_price_above_threshold(self, watchlist_entry_basic):
        # threshold is 45 EUR = 4500 cents; price 5000 cents > threshold
        assert should_alert(watchlist_entry_basic, 5000) is False

    def test_price_below_threshold_never_alerted(self, watchlist_entry_basic):
        # last_alerted is None, price 3000 < 4500
        assert should_alert(watchlist_entry_basic, 3000) is True

    def test_price_below_threshold_alerted_long_ago(self):
        old_time = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        entry = {
            "name": "Test",
            "foil": False,
            "threshold_eur": 50.0,
            "last_alerted": old_time,
            "last_price_cents": 4500,
        }
        assert should_alert(entry, 4000) is True

    def test_price_below_threshold_alerted_recently_same_price(self):
        recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        entry = {
            "name": "Test",
            "foil": False,
            "threshold_eur": 50.0,
            "last_alerted": recent,
            "last_price_cents": 4000,
        }
        # Same price as last_price_cents
        assert should_alert(entry, 4000) is False

    def test_price_below_threshold_alerted_recently_price_dropped(self):
        recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        entry = {
            "name": "Test",
            "foil": False,
            "threshold_eur": 50.0,
            "last_alerted": recent,
            "last_price_cents": 4000,
        }
        # Price dropped further: 3500 < 4000
        assert should_alert(entry, 3500) is True

    def test_last_alerted_none(self, watchlist_entry_basic):
        assert watchlist_entry_basic["last_alerted"] is None
        assert should_alert(watchlist_entry_basic, 3000) is True

    def test_last_alerted_malformed_string(self):
        entry = {
            "name": "Test",
            "foil": False,
            "threshold_eur": 50.0,
            "last_alerted": "not-a-date",
            "last_price_cents": None,
        }
        assert should_alert(entry, 4000) is True
