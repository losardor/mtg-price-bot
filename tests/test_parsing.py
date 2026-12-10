import pytest
from bot import parse_add_args, parse_check_args, parse_remove_args, parse_sets_args


# ---------------------------------------------------------------------------
# parse_add_args
# ---------------------------------------------------------------------------

class TestParseAddArgs:
    def test_simple_card(self):
        a = parse_add_args("/add Ragavan, Nimble Pilferer 45"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Ragavan, Nimble Pilferer"
        assert threshold == 45.0
        assert foil is False

    def test_foil_card(self):
        a = parse_add_args("/add Ragavan, Nimble Pilferer 120 foil"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Ragavan, Nimble Pilferer"
        assert threshold == 120.0
        assert foil is True

    def test_foil_case_insensitive(self):
        a = parse_add_args("/add Lightning Bolt 5 FOIL"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Lightning Bolt"
        assert threshold == 5.0
        assert foil is True

    def test_decimal_threshold(self):
        a = parse_add_args("/add Sol Ring 2.50"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Sol Ring"
        assert threshold == 2.50
        assert foil is False

    def test_card_name_with_commas(self):
        a = parse_add_args("/add Jace, the Mind Sculptor 30"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Jace, the Mind Sculptor"
        assert threshold == 30.0

    def test_card_name_with_special_chars(self):
        a = parse_add_args("/add Uro, Titan of Nature's Wrath 15"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Uro, Titan of Nature's Wrath"
        assert threshold == 15.0

    def test_without_command_prefix(self):
        a = parse_add_args("Lightning Bolt 5"); name, threshold, foil = a.name, a.threshold, a.foil
        assert name == "Lightning Bolt"
        assert threshold == 5.0

    def test_empty_string_raises(self):
        with pytest.raises(ValueError):
            parse_add_args("")

    def test_only_command_raises(self):
        with pytest.raises(ValueError):
            parse_add_args("/add")

    def test_missing_threshold_raises(self):
        with pytest.raises(ValueError):
            parse_add_args("/add Lightning Bolt")

    def test_only_foil_no_threshold_raises(self):
        with pytest.raises(ValueError):
            parse_add_args("/add Lightning Bolt foil")


    def test_defaults_any_set_sp(self):
        a = parse_add_args("/add Sol Ring 3")
        assert a.sets == []
        assert a.min_condition == "SP"

    def test_set_and_condition_options(self):
        a = parse_add_args("/add Ragavan, Nimble Pilferer 50 set:mh2 cond:nm foil")
        assert a.name == "Ragavan, Nimble Pilferer"
        assert a.threshold == 50.0
        assert a.foil is True
        assert a.sets == ["mh2"]
        assert a.min_condition == "NM"

    def test_options_anywhere_and_multiple_sets(self):
        a = parse_add_args("/add cond:MP Sol Ring set:CMM,c21 set:2x2 3")
        assert a.name == "Sol Ring"
        assert a.sets == ["2x2", "c21", "cmm"]
        assert a.min_condition == "MP"

    def test_condition_aliases(self):
        assert parse_add_args("/add Sol Ring 3 condition:ex").min_condition == "SP"
        assert parse_add_args("/add Sol Ring 3 cond:mint").min_condition == "MT"

    def test_unknown_condition_raises(self):
        with pytest.raises(ValueError, match="Unknown condition"):
            parse_add_args("/add Sol Ring 3 cond:great")

    def test_empty_set_raises(self):
        with pytest.raises(ValueError):
            parse_add_args("/add Sol Ring 3 set:")

    def test_comma_decimal_threshold(self):
        assert parse_add_args("/add Sol Ring 2,50").threshold == 2.5


# ---------------------------------------------------------------------------
# parse_check_args
# ---------------------------------------------------------------------------

class TestParseCheckArgs:
    def test_no_args_returns_none(self):
        assert parse_check_args("/check") is None

    def test_no_args_with_space_returns_none(self):
        assert parse_check_args("/check  ") is None

    def test_with_card_name(self):
        assert parse_check_args("/check Lightning Bolt") == "Lightning Bolt"

    def test_without_command_prefix(self):
        assert parse_check_args("Lightning Bolt") == "Lightning Bolt"

    def test_empty_string_returns_none(self):
        assert parse_check_args("") is None

    def test_watch_number(self):
        assert parse_check_args("/check 3") == 3
        assert parse_check_args("/check #12") == 12

    def test_name_with_digits_is_a_name(self):
        assert parse_check_args("/check Urza's Saga 2") == "Urza's Saga 2"


# ---------------------------------------------------------------------------
# parse_remove_args
# ---------------------------------------------------------------------------

class TestParseRemoveArgs:
    def test_simple_remove(self):
        name, foil = parse_remove_args("/remove The One Ring")
        assert name == "The One Ring"
        assert foil is False

    def test_remove_foil(self):
        name, foil = parse_remove_args("/remove The One Ring foil")
        assert name == "The One Ring"
        assert foil is True

    def test_remove_foil_case_insensitive(self):
        name, foil = parse_remove_args("/remove Lightning Bolt Foil")
        assert name == "Lightning Bolt"
        assert foil is True

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            parse_remove_args("")

    def test_only_command_raises(self):
        with pytest.raises(ValueError):
            parse_remove_args("/remove")

    def test_only_foil_raises(self):
        with pytest.raises(ValueError):
            parse_remove_args("/remove foil")

    def test_remove_by_number(self):
        assert parse_remove_args("/remove 4") == 4
        assert parse_remove_args("/remove #4") == 4


class TestParseSetsArgs:
    def test_name(self):
        assert parse_sets_args("/sets Sol Ring") == ("Sol Ring", False)

    def test_foil(self):
        assert parse_sets_args("/sets Sol Ring foil") == ("Sol Ring", True)

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            parse_sets_args("/sets")
