"""
Location Normalization for Layer 1 Discovery.

Normalizes raw location strings into structured LocationInfo:
- Canonical country (restricted strictly to the 6 target markets)
- Canonical city
- Raw location preservation
- Remote type classification (remote, hybrid, on-site, unknown)
- Validation flag (True only if inside the 6 target countries)
- Ambiguous remote detection (rejects generic EMEA/Europe/Worldwide remote)
"""

from dataclasses import dataclass
import re
from typing import Dict, List, Optional, Set, Tuple

from collector.target_markets import (
    COUNTRY_TO_ISO2,
    EXCLUDED_COUNTRIES,
    ISO2_TO_COUNTRY,
    TARGET_COUNTRY_PRIORITIES,
    is_target_country,
)

# Canonical Cities per Target Country
TARGET_CITIES_MAP: Dict[str, Dict[str, str]] = {
    "Netherlands": {
        "amsterdam": "Amsterdam",
        "rotterdam": "Rotterdam",
        "utrecht": "Utrecht",
        "eindhoven": "Eindhoven",
        "the hague": "The Hague",
        "hague": "The Hague",
        "den haag": "The Hague",
        "'s-gravenhage": "The Hague",
        "delft": "Delft",
        "groningen": "Groningen",
        "tilburg": "Tilburg",
        "leiden": "Leiden",
        "amersfoort": "Amersfoort",
        "breda": "Breda",
        "nijmegen": "Nijmegen",
        "arnhem": "Arnhem",
        "enschede": "Enschede",
        "haarlem": "Haarlem",
        "den bosch": "'s-Hertogenbosch",
        "'s-hertogenbosch": "'s-Hertogenbosch",
        "zwolle": "Zwolle",
        "maastricht": "Maastricht",
        "oosterbierum": "Oosterbierum",
    },
    "Germany": {
        "berlin": "Berlin",
        "munich": "Munich",
        "mÃ¼nchen": "Munich",
        "muenchen": "Munich",
        "hamburg": "Hamburg",
        "frankfurt": "Frankfurt",
        "frankfurt am main": "Frankfurt",
        "cologne": "Cologne",
        "kÃ¶ln": "Cologne",
        "koeln": "Cologne",
        "dÃ¼sseldorf": "DÃ¼sseldorf",
        "duesseldorf": "DÃ¼sseldorf",
        "stuttgart": "Stuttgart",
        "dresden": "Dresden",
        "leipzig": "Leipzig",
        "nuremberg": "Nuremberg",
        "nÃ¼rnberg": "Nuremberg",
        "nuernberg": "Nuremberg",
        "bonn": "Bonn",
        "hannover": "Hannover",
        "dortmund": "Dortmund",
        "essen": "Essen",
        "bremen": "Bremen",
        "karlsruhe": "Karlsruhe",
        "mannheim": "Mannheim",
    },
    "Belgium": {
        "brussels": "Brussels",
        "bruxelles": "Brussels",
        "brussel": "Brussels",
        "antwerp": "Antwerp",
        "antwerpen": "Antwerp",
        "anvers": "Antwerp",
        "ghent": "Ghent",
        "gent": "Ghent",
        "leuven": "Leuven",
        "louvain": "Leuven",
        "liÃ¨ge": "LiÃ¨ge",
        "liege": "LiÃ¨ge",
        "luik": "LiÃ¨ge",
        "charleroi": "Charleroi",
        "bruges": "Bruges",
        "brugge": "Bruges",
        "namur": "Namur",
        "namen": "Namur",
        "mons": "Mons",
        "hasselt": "Hasselt",
    },
    "Denmark": {
        "copenhagen": "Copenhagen",
        "kÃ¸benhavn": "Copenhagen",
        "koebenhavn": "Copenhagen",
        "aarhus": "Aarhus",
        "Ã¥rhus": "Aarhus",
        "odense": "Odense",
        "aalborg": "Aalborg",
        "Ã¥lborg": "Aalborg",
        "esbjerg": "Esbjerg",
        "randers": "Randers",
        "kolding": "Kolding",
        "horsens": "Horsens",
        "vejle": "Vejle",
        "roskilde": "Roskilde",
    },
    "Sweden": {
        "stockholm": "Stockholm",
        "gothenburg": "Gothenburg",
        "gÃ¶teborg": "Gothenburg",
        "goeteborg": "Gothenburg",
        "malmÃ¶": "MalmÃ¶",
        "malmo": "MalmÃ¶",
        "lund": "Lund",
        "linkÃ¶ping": "LinkÃ¶ping",
        "linkoping": "LinkÃ¶ping",
        "uppsala": "Uppsala",
        "vÃ¤sterÃ¥s": "VÃ¤sterÃ¥s",
        "vasteras": "VÃ¤sterÃ¥s",
        "Ã¶rebro": "Ã–rebro",
        "orebro": "Ã–rebro",
        "helsingborg": "Helsingborg",
        "jÃ¶nkÃ¶ping": "JÃ¶nkÃ¶ping",
        "jonkoping": "JÃ¶nkÃ¶ping",
        "norrkoping": "NorrkÃ¶ping",
        "norrkÃ¶ping": "NorrkÃ¶ping",
        "umeÃ¥": "UmeÃ¥",
        "umea": "UmeÃ¥",
    },
    "Italy": {
        "milan": "Milan",
        "milano": "Milan",
        "rome": "Rome",
        "roma": "Rome",
        "turin": "Turin",
        "torino": "Turin",
        "bologna": "Bologna",
        "naples": "Naples",
        "napoli": "Naples",
        "genoa": "Genoa",
        "genova": "Genoa",
        "florence": "Florence",
        "firenze": "Florence",
        "venice": "Venice",
        "venezia": "Venice",
        "verona": "Verona",
        "padua": "Padua",
        "padova": "Padua",
        "trieste": "Trieste",
        "bari": "Bari",
        "palermo": "Palermo",
        "pisa": "Pisa",
        "trento": "Trento",
    },
}

# Country Name Aliases (Mapping text to canonical country name)
COUNTRY_NAME_ALIASES: Dict[str, str] = {
    # Netherlands
    "netherlands": "Netherlands",
    "the netherlands": "Netherlands",
    "nederland": "Netherlands",
    "holland": "Netherlands",
    "nl": "Netherlands",
    # Germany
    "germany": "Germany",
    "deutschland": "Germany",
    "de": "Germany",
    # Belgium
    "belgium": "Belgium",
    "belgique": "Belgium",
    "belgiÃ«": "Belgium",
    "belgie": "Belgium",
    "be": "Belgium",
    # Denmark
    "denmark": "Denmark",
    "danmark": "Denmark",
    "dk": "Denmark",
    # Sweden
    "sweden": "Sweden",
    "sverige": "Sweden",
    "se": "Sweden",
    # Italy
    "italy": "Italy",
    "italia": "Italy",
    "it": "Italy",
}

# Generic / Ambiguous Remote Patterns that MUST NOT be assigned to target countries
AMBIGUOUS_REMOTE_PATTERNS = [
    re.compile(r"\b(?:remote\s*(?:-|in|across)?\s*(?:europe|emea|worldwide|global|anywhere))\b", re.I),
    re.compile(r"\b(?:work\s*from\s*anywhere)\b", re.I),
    re.compile(r"\b(?:europe\s*remote)\b", re.I),
    re.compile(r"\b(?:emea\s*remote)\b", re.I),
    re.compile(r"\b(?:global\s*remote)\b", re.I),
    re.compile(r"^\s*remote\s*$", re.I),
]

# Explicit Out-of-Scope Country & City Signals
OUT_OF_SCOPE_SIGNALS = [
    re.compile(r"\b(?:united\s*kingdom|uk|great\s*britain|england|london|manchester|edinburgh|cambridge|birmingham)\b", re.I),
    re.compile(r"\b(?:switzerland|schweiz|suisse|zurich|zÃ¼rich|geneva|genÃ¨ve|lausanne|basel|bern)\b", re.I),
    re.compile(r"\b(?:united\s*states|usa|us|new\s*york|san\s*francisco|california|austin|seattle)\b", re.I),
    re.compile(r"\b(?:canada|toronto|vancouver|montreal|ottawa)\b", re.I),
    re.compile(r"\b(?:france|paris|lyon|marseille|toulouse)\b", re.I),
    re.compile(r"\b(?:austria|Ã¶sterreich|vienna|wien|salzburg|graz)\b", re.I),
    re.compile(r"\b(?:finland|helsinki|espoo|tampere)\b", re.I),
    re.compile(r"\b(?:ireland|dublin|cork|galway)\b", re.I),
    re.compile(r"\b(?:spain|espaÃ±a|madrid|barcelona|valencia)\b", re.I),
    re.compile(r"\b(?:portugal|lisbon|lisboa|porto)\b", re.I),
    re.compile(r"\b(?:poland|polska|warsaw|krakow)\b", re.I),
    re.compile(r"\b(?:norway|norge|oslo|bergen)\b", re.I),
    re.compile(r"\b(?:india|australia|singapore|japan|china|brazil)\b", re.I),
]


@dataclass
class LocationInfo:
    country: Optional[str]
    city: Optional[str]
    location_raw: str
    remote_type: str  # "on-site", "hybrid", "remote", "unknown"
    is_valid_target: bool
    is_ambiguous_remote: bool = False


def detect_remote_type(text: str) -> str:
    """Classifies workplace arrangement as remote, hybrid, on-site, or unknown."""
    lower = text.lower()
    if "hybrid" in lower:
        return "hybrid"
    if "remote" in lower or "telecommute" in lower or "work from home" in lower:
        return "remote"
    if "on-site" in lower or "onsite" in lower or "in-office" in lower or "in office" in lower:
        return "on-site"
    return "unknown"


def is_ambiguous_remote(text: str) -> bool:
    """Detects if location is generic remote (Europe/EMEA/Worldwide) without country specificity."""
    if not text:
        return False
    return any(p.search(text) for p in AMBIGUOUS_REMOTE_PATTERNS)


def normalize_location(
    location_raw: Optional[str],
    country_hint: Optional[str] = None,
    is_remote_hint: Optional[bool] = None,
) -> LocationInfo:
    """
    Normalizes location text into validated LocationInfo.

    1. Checks for explicit out-of-scope countries/cities (e.g. UK, Switzerland, France, USA).
       If found without any target country qualification, rejects immediately.
    2. Checks for ambiguous remote strings ('Remote Europe', 'EMEA', 'Worldwide').
       If ambiguous and no valid target country hint is supplied, rejects.
    3. Resolves canonical country and canonical city against the 6 target markets.
    """
    raw_str = (location_raw or "").strip()
    remote_type = detect_remote_type(raw_str)
    if is_remote_hint and remote_type == "unknown":
        remote_type = "remote"

    # Step 1: Detect ambiguous generic remote
    if is_ambiguous_remote(raw_str):
        # Only accept if explicit target country is verified
        if not country_hint or not is_target_country(country_hint):
            return LocationInfo(
                country=None,
                city=None,
                location_raw=raw_str,
                remote_type="remote",
                is_valid_target=False,
                is_ambiguous_remote=True,
            )

    # Step 2: Check for explicit out-of-scope locations
    for pattern in OUT_OF_SCOPE_SIGNALS:
        if pattern.search(raw_str):
            # Check if a target country is also explicitly mentioned (e.g. "relocation from UK to Netherlands")
            has_target = False
            for target in TARGET_COUNTRY_PRIORITIES.keys():
                if re.search(rf"\b{re.escape(target)}\b", raw_str, re.I):
                    has_target = True
                    break
            if not has_target:
                return LocationInfo(
                    country=None,
                    city=None,
                    location_raw=raw_str,
                    remote_type=remote_type,
                    is_valid_target=False,
                    is_ambiguous_remote=False,
                )

    resolved_country: Optional[str] = None
    resolved_city: Optional[str] = None

    # Step 3: Match City from known dictionaries
    lower_raw = raw_str.lower()
    for country_name, cities in TARGET_CITIES_MAP.items():
        for city_alias, canonical_city in cities.items():
            pattern = rf"\b{re.escape(city_alias)}\b"
            if re.search(pattern, lower_raw):
                resolved_city = canonical_city
                resolved_country = country_name
                break
        if resolved_country:
            break

    # Step 4: If country not resolved via city, match Country Aliases
    if not resolved_country:
        for alias, canonical_country in COUNTRY_NAME_ALIASES.items():
            pattern = rf"\b{re.escape(alias)}\b"
            if re.search(pattern, lower_raw):
                resolved_country = canonical_country
                break

    # Step 5: Fall back to country_hint if provided and valid
    if not resolved_country and country_hint:
        hint_clean = country_hint.strip()
        if is_target_country(hint_clean):
            resolved_country = hint_clean.title()
        elif hint_clean.lower() in COUNTRY_NAME_ALIASES:
            resolved_country = COUNTRY_NAME_ALIASES[hint_clean.lower()]

    # If city still not resolved, check city dictionary for the resolved country
    if resolved_country and not resolved_city:
        cities = TARGET_CITIES_MAP.get(resolved_country, {})
        for city_alias, canonical_city in cities.items():
            if re.search(rf"\b{re.escape(city_alias)}\b", lower_raw):
                resolved_city = canonical_city
                break

    # Preserve cities outside the small alias dictionary when the provider supplies
    # a country-qualified location, e.g. "Son en Breugel, Netherlands".
    if resolved_country and not resolved_city and "," in raw_str:
        first_part = raw_str.split(",", 1)[0].strip()
        if first_part.lower() not in COUNTRY_NAME_ALIASES and not re.search(r"remote|hybrid|europe|emea|worldwide", first_part, re.I):
            resolved_city = first_part

    is_valid = bool(resolved_country and is_target_country(resolved_country))

    return LocationInfo(
        country=resolved_country if is_valid else None,
        city=resolved_city,
        location_raw=raw_str or (resolved_country or "Unknown"),
        remote_type=remote_type,
        is_valid_target=is_valid,
        is_ambiguous_remote=False,
    )
