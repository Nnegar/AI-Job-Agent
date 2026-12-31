"""
Centralized Configuration Loader for Profile, Target Markets, and Language Policies.

Serves as the single source of truth reading from profile/career_profile.yaml.
Used across collectors, Stage 1/2/3, repositories, and dashboards.
"""

import re
from typing import Any, Dict, List, Optional, Set
import yaml

from analyzer.paths import CAREER_PROFILE_PATH

COUNTRY_ALIASES = {
    "uk": "UK",
    "united kingdom": "UK",
    "great britain": "UK",
    "england": "UK",
    "london": "UK",
    "germany": "Germany",
    "deutschland": "Germany",
    "berlin": "Germany",
    "munich": "Germany",
    "frankfurt": "Germany",
    "netherlands": "Netherlands",
    "holland": "Netherlands",
    "amsterdam": "Netherlands",
    "rotterdam": "Netherlands",
    "utrecht": "Netherlands",
    "eindhoven": "Netherlands",
    "hague": "Netherlands",
    "the hague": "Netherlands",
    "switzerland": "Switzerland",
    "zurich": "Switzerland",
    "geneva": "Switzerland",
    "sweden": "Sweden",
    "stockholm": "Sweden",
    "denmark": "Denmark",
    "copenhagen": "Denmark",
    "finland": "Finland",
    "helsinki": "Finland",
    "ireland": "Ireland",
    "dublin": "Ireland",
    "canada": "Canada",
    "toronto": "Canada",
    "vancouver": "Canada",
    "italy": "Italy",
    "italia": "Italy",
    "milan": "Italy",
    "rome": "Italy",
    "portugal": "Portugal",
    "lisbon": "Portugal",
    "spain": "Spain",
    "madrid": "Spain",
    "barcelona": "Spain",
    "france": "France",
    "paris": "France",
    "austria": "Austria",
    "vienna": "Austria",
    "belgium": "Belgium",
    "brussels": "Belgium",
    "bruxelles": "Belgium",
    "brussel": "Belgium",
    "antwerp": "Belgium",
    "antwerpen": "Belgium",
    "ghent": "Belgium",
    "gent": "Belgium",
    "leuven": "Belgium",
    "liège": "Belgium",
    "liege": "Belgium",
    "charleroi": "Belgium",
    "københavn": "Denmark",
    "aarhus": "Denmark",
    "odense": "Denmark",
    "aalborg": "Denmark",
    "gothenburg": "Sweden",
    "göteborg": "Sweden",
    "malmö": "Sweden",
    "malmo": "Sweden",
    "lund": "Sweden",
    "linköping": "Sweden",
    "milano": "Italy",
    "turin": "Italy",
    "torino": "Italy",
    "bologna": "Italy",
    "naples": "Italy",
    "napoli": "Italy",
    "genoa": "Italy",
    "genova": "Italy",
    "delft": "Netherlands",
    "groningen": "Netherlands",
    "tilburg": "Netherlands",
    "leiden": "Netherlands",
    "amersfoort": "Netherlands",
    "breda": "Netherlands",
    "hamburg": "Germany",
    "cologne": "Germany",
    "köln": "Germany",
    "düsseldorf": "Germany",
    "stuttgart": "Germany",
    "dresden": "Germany",
    "poland": "Poland",
    "warsaw": "Poland",
    "usa": "USA",
    "united states": "USA",
    "us": "USA",
    "new york": "USA",
    "denver": "USA",
    "austin": "USA",
    "san francisco": "USA",
    "amer": "USA",
}


def load_career_profile() -> Dict[str, Any]:
    """Loads career_profile.yaml from canonical location."""
    with open(CAREER_PROFILE_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError("Invalid career profile YAML structure.")
    return data


def get_candidate_name() -> str:
    """Returns the candidate name, or a neutral label when no profile is configured."""
    try:
        profile = load_career_profile()
    except (OSError, ValueError):
        return "Candidate"
    return (profile.get("candidate") or {}).get("name") or "Candidate"


def get_target_market_config() -> Dict[str, Any]:
    """Returns the unified target_markets configuration."""
    profile = load_career_profile()
    return profile.get("target_markets", {})



def get_accepted_languages() -> List[str]:
    """Returns candidate's accepted working languages."""
    profile = load_career_profile()
    return [name.title() for name, value in profile.get("qualification_profile", {}).get("languages", {}).items() if value.get("can_work")]


def detect_country_from_text(location_text: Optional[str]) -> str:
    """Detects country from freeform location string using standard aliases."""
    if not location_text:
        return "Unknown"

    text = location_text.lower().strip()

    # Exact alias search
    for alias, country in COUNTRY_ALIASES.items():
        pattern = r"\b" + re.escape(alias) + r"\b"
        if re.search(pattern, text):
            return country

    return "Unknown"


def get_market_priority(location_or_country: Optional[str]) -> Dict[str, Any]:
    """
    Returns market priority metadata for a location or country string.
    Primary: Netherlands (Rank 1, Badge: '🇳🇱 PRIMARY MARKET')
    Secondary: Germany, Switzerland, UK, Sweden, Denmark, Finland, Ireland, Canada (Rank 2)
    Conditional: Italy (Rank 3)
    Other / Unknown: Rank 4
    """
    country = detect_country_from_text(location_or_country)
    if country == "Unknown" and location_or_country:
        # direct comparison
        country = location_or_country.strip()

    cfg = get_target_market_config()
    primary_country = cfg.get("primary", {}).get("country", "")
    secondary_countries = [c.lower() for c in cfg.get("secondary", {}).get("countries", [])]
    conditional_country = cfg.get("conditional", {}).get("country", "")

    country_lower = country.lower()
    country_norm = "united kingdom" if country_lower in ("uk", "united kingdom", "great britain", "england") else country_lower

    if country_lower == primary_country.lower():
        return {
            "tier": "primary",
            "rank": 1,
            "country": country,
            "badge": f"{country} PRIMARY MARKET",
            "is_primary": True,
        }

    # Match secondary
    if (
        country_lower in secondary_countries
        or country_norm in secondary_countries
        or any(sc in country_lower for sc in secondary_countries)
        or any(sc in country_norm for sc in secondary_countries)
        or (country_lower == "uk" and "united kingdom" in secondary_countries)
    ):
        return {
            "tier": "secondary",
            "rank": 2,
            "country": country,
            "badge": "",
            "is_primary": False,
        }

    if country_lower == conditional_country.lower():
        return {
            "tier": "conditional",
            "rank": 3,
            "country": country,
            "badge": "",
            "is_primary": False,
        }

    return {
        "tier": "other",
        "rank": 4,
        "country": country,
        "badge": "",
        "is_primary": False,
    }
