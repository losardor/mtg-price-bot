import pytest

from conditions import meets, parse_condition, short


def test_parse_condition_codes_and_aliases():
    assert parse_condition("nm") == "NM"
    assert parse_condition(" SP ") == "SP"
    assert parse_condition("ex") == "SP"
    assert parse_condition("played") == "PL"
    assert parse_condition("poor") == "PO"


def test_parse_condition_unknown():
    with pytest.raises(ValueError):
        parse_condition("shiny")


def test_short():
    assert short("Near Mint") == "NM"
    assert short("Heavily Played") == "HP"
    assert short(None) == "?"
    assert short("Something new") == "Something new"


def test_meets_ordering():
    assert meets("Mint", "NM")
    assert meets("Near Mint", "NM")
    assert not meets("Slightly Played", "NM")
    assert meets("Slightly Played", "SP")
    assert not meets(None, "PO")
