"""Compact player labels for statistical tables and bowler selection."""

from collections import Counter
from collections.abc import Iterable, Mapping
import re
from unicodedata import normalize


_SURNAME_PARTICLES = frozenset({
    "af", "al", "ap", "ben", "bin", "bint", "da", "das", "de", "del", "della",
    "den", "der", "des", "di", "do", "dos", "du", "el", "ibn", "la", "las",
    "le", "los", "saint", "sainte", "san", "santa", "st", "te", "ten", "ter",
    "van", "von", "zu", "zum", "zur",
})
_GIVEN_NAME_SEPARATOR = re.compile(r"[.\-‐‑]")

# Use the exact source spelling for exceptions to the given-name/surname order.
DISPLAY_NAME_OVERRIDES = {
    "R Sai Kishore": "R Sai Kishore",
}


def compact_player_name(name: str, *, overrides: Mapping[str, str] | None = None) -> str:
    """Keep the surname intact and combine the given names' initials."""
    override = (overrides or {}).get(name) or DISPLAY_NAME_OVERRIDES.get(name)
    if override:
        return override

    words = name.split()
    if len(words) < 2:
        return name

    surname_start = len(words) - 1
    while surname_start and words[surname_start - 1].casefold().rstrip(".") in _SURNAME_PARTICLES:
        surname_start -= 1
    if not surname_start:
        return name

    initials = []
    for word in words[:surname_start]:
        for part in _GIVEN_NAME_SEPARATOR.split(normalize("NFC", word)):
            # Cricket rosters commonly carry bare initials such as AB, KL and AVR.
            if len(part) <= 3 and part.isalpha() and part.isupper():
                initials.append(part)
            else:
                initials.append(next((letter.upper() for letter in part if letter.isalpha()), ""))
    surname = " ".join(words[surname_start:])
    prefix = "".join(initials)
    return f"{prefix} {surname}" if prefix else name


def _name_key(name: str) -> str:
    return " ".join(normalize("NFKC", name).casefold().replace(".", "").split())


def compact_player_names(
    names: Iterable[str], *, overrides: Mapping[str, str] | None = None
) -> list[str]:
    """Format one group of players in order, expanding colliding abbreviations.

    Pass each distinct player once. Full names are reserved so expanding a
    collision cannot create another one. Identical full names get row numbers.
    """
    names = list(names)
    compact = [compact_player_name(name, overrides=overrides) for name in names]
    full_keys = [_name_key(name) for name in names]
    reserved = set(full_keys)
    compact_keys = [_name_key(name) for name in compact]
    counts = Counter(compact_keys)
    labels = [
        full_name if short_key != full_key and (counts[short_key] > 1 or short_key in reserved)
        else short_name
        for full_name, short_name, full_key, short_key in zip(names, compact, full_keys, compact_keys)
    ]

    keys = [_name_key(label) for label in labels]
    counts = Counter(keys)
    used = set(keys)
    next_number = Counter()
    for index, (label, key) in enumerate(zip(labels, keys)):
        if counts[key] > 1:
            number = next_number[key] + 1
            while _name_key(f"{label} #{number}") in used:
                number += 1
            labels[index] = f"{label} #{number}"
            used.add(_name_key(labels[index]))
            next_number[key] = number
    return labels


def compact_match_player_names(names: Iterable[str]) -> list[str]:
    """Use one visible label per name, not per roster entry, during matches.

    Opposing teams or different card versions may share a player name. Their
    roster IDs distinguish the entries; a display-only #1/#2 is unnecessary.
    Still expand abbreviations shared by genuinely different names.
    """
    names = list(names)
    unique_names = {}
    for name in names:
        unique_names.setdefault(_name_key(name), name)
    labels = dict(zip(unique_names, compact_player_names(unique_names.values())))
    return [labels[_name_key(name)] for name in names]
