"""CardTrader condition grades, best first, and the short codes the bot uses."""

# (short code, CardTrader properties_hash["condition"])
GRADES = [
    ("MT", "Mint"),
    ("NM", "Near Mint"),
    ("SP", "Slightly Played"),
    ("MP", "Moderately Played"),
    ("PL", "Played"),
    ("HP", "Heavily Played"),
    ("PO", "Poor"),
]

DEFAULT_MIN_CONDITION = "SP"  # what the bot accepted before conditions were configurable

_RANK = {code: i for i, (code, _) in enumerate(GRADES)}
_CODE_BY_NAME = {name.lower(): code for code, name in GRADES}

# What people type for each grade (Cardmarket and TCGplayer names included).
_ALIASES = {
    "mt": "MT", "m": "MT", "mint": "MT",
    "nm": "NM",
    "sp": "SP", "ex": "SP", "lp": "SP",
    "mp": "MP", "gd": "MP",
    "pl": "PL", "played": "PL", "lp-": "PL",
    "hp": "HP",
    "po": "PO", "poor": "PO", "dmg": "PO",
}


def parse_condition(text: str) -> str:
    """Short code for what the user typed, e.g. 'nm' -> 'NM'. Raises ValueError."""
    code = _ALIASES.get(text.strip().lower())
    if code is None:
        valid = ", ".join(c for c, _ in GRADES)
        raise ValueError(f"Unknown condition \"{text}\". Use one of: {valid}.")
    return code


def short(condition_name: str | None) -> str:
    """'Near Mint' -> 'NM'; unknown values are returned unchanged (or '?')."""
    if not condition_name:
        return "?"
    return _CODE_BY_NAME.get(condition_name.lower(), condition_name)


def meets(condition_name: str | None, min_code: str) -> bool:
    """True when a CardTrader condition is min_code or better."""
    if not condition_name:
        return False
    code = _CODE_BY_NAME.get(condition_name.lower())
    if code is None:
        return False
    return _RANK[code] <= _RANK.get(min_code, _RANK[DEFAULT_MIN_CONDITION])
