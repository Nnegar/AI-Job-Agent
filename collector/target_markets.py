"""
Centralized Target Market Configuration & Priority Management.

Defines the strictly allowed six target countries, their exact priority ranks,
ISO-2 country codes, and filtering helpers for Layer 1 discovery.
"""

from typing import Dict, List, Optional, Set, Tuple

# Strict Target Countries with exact strategic priority (1 = highest)
TARGET_COUNTRY_PRIORITIES: Dict[str, int] = {
    "Netherlands": 1,
    "Germany": 2,
    "Belgium": 3,
    "Denmark": 4,
    "Sweden": 5,
    "Italy": 6,
}

# ISO-2 Country Code Mappings (bidirectional)
COUNTRY_TO_ISO2: Dict[str, str] = {
    "Netherlands": "nl",
    "Germany": "de",
    "Belgium": "be",
    "Denmark": "dk",
    "Sweden": "se",
    "Italy": "it",
}

ISO2_TO_COUNTRY: Dict[str, str] = {
    iso.lower(): country for country, iso in COUNTRY_TO_ISO2.items()
}

# Explicitly excluded / out-of-scope countries
EXCLUDED_COUNTRIES: Set[str] = {
    "United Kingdom", "UK", "Great Britain", "England", "Scotland", "Wales",
    "Switzerland", "Canada", "France", "Austria", "Finland", "Ireland",
    "United States", "USA", "US", "Spain", "Portugal", "Poland", "Norway",
    "India", "Australia", "Singapore", "Japan", "China", "Brazil"
}


def get_target_countries_in_priority_order() -> List[str]:
    """Returns the 6 target countries sorted by priority rank (Netherlands first)."""
    return sorted(TARGET_COUNTRY_PRIORITIES.keys(), key=lambda c: TARGET_COUNTRY_PRIORITIES[c])


def is_target_country(country: Optional[str]) -> bool:
    """Returns True if the country is one of the 6 canonical target countries."""
    if not country:
        return False
    return country.strip().title() in TARGET_COUNTRY_PRIORITIES


def get_country_priority(country: Optional[str]) -> Optional[int]:
    """Returns priority rank (1-6) or None if country is out of scope."""
    if not country:
        return None
    return TARGET_COUNTRY_PRIORITIES.get(country.strip().title())


def get_iso2_for_country(country: str) -> Optional[str]:
    """Returns lowercase ISO-2 code (e.g. 'nl', 'de') for target country."""
    canonical = country.strip().title()
    return COUNTRY_TO_ISO2.get(canonical)


def get_country_from_iso2(iso_code: str) -> Optional[str]:
    """Returns canonical country name from ISO-2 code or None."""
    return ISO2_TO_COUNTRY.get(iso_code.strip().lower())
