"""Company Normalizer & Agency Filter for Layer 2 Company Discovery.

Handles:
- Legal entity suffix removal (B.V., GmbH, AG, SE, LLC, Ltd, Inc, etc.)
- Slug generation for unique identity matching
- Known recruitment / staffing agency detection to protect Layer 2 quality
"""

import re
from typing import Optional, Tuple
from urllib.parse import urlparse

# Suffixes common in Netherlands, Germany, UK, US, etc.
LEGAL_SUFFIXES = [
    r"\bb\.?v\.?\b",
    r"\bn\.?v\.?\b",
    r"\bgmbh\s*(&\s*co\.?\s*kg)?\b",
    r"\bag\b",
    r"\bse\b",
    r"\bllc\b",
    r"\bltd\.?\b",
    r"\blimited\b",
    r"\binc\.?\b",
    r"\bcorp(\.|oration)?\b",
    r"\bco\.?\b",
    r"\bpte\.?\s*ltd\.?\b",
    r"\bs\.?a\.?\b",
    r"\bholding(s)?\b",
    r"\bgroup\b",
    r"\bdeutschland\b",
    r"\bnederland\b",
    r"\bgermany\b",
    r"\bnetherlands\b",
]

# Known recruitment & staffing agencies to exclude from direct employer monitoring
KNOWN_AGENCIES = {
    "hays",
    "michael page",
    "page personnel",
    "randstad",
    "wr.nl",
    "continu",
    "adecco",
    "brunel",
    "undutchables",
    "yacht",
    "robert half",
    "morgan mckinley",
    "computer futures",
    "darwin recruitment",
    "optimus search",
    "kelly services",
    "manpower",
    "experis",
    "austin fraser",
    "harvey nash",
    "vivid resourcing",
    "jefferson frank",
    "nigel frank",
    "oliver james",
    "sthree",
    "progressive recruitment",
    "modis",
    "allegis group",
    "adecco group",
    "tempo-team",
    "headfirst",
    "youngcapital",
    "timing",
    "start people",
    "olympia",
    "dosign",
    "checkmark",
    "projob",
    "adamas recruitment",
    "blue lynx",
    "adams multilingual recruitment",
    "octopus recruitment",
}

AGENCY_KEYWORDS = [
    r"\brecruitment\b",
    r"\brecruiting\b",
    r"\bstaffing\b",
    r"\bheadhunter(s)?\b",
    r"\bsearch\s*&\s*selection\b",
    r"\bexecutive\s*search\b",
    r"\btalent\s*solutions\b",
    r"\btalent\s*acquisition\s*partners\b",
    r"\bpersonaldienstleist(er|ung|ungen)\b",
    r"\bzeitarbeit\b",
    r"\buitzendbureau\b",
    r"\bdetachering\b",
    r"\bwerving\s*&\s*selectie\b",
]


class CompanyNormalizer:
    @staticmethod
    def normalize_name(raw_name: str) -> str:
        """Cleans and standardizes a company name.
        
        Example:
            'Adyen B.V.' -> 'Adyen'
            'Delivery Hero SE' -> 'Delivery Hero'
            'ASML Netherlands B.V.' -> 'ASML'
        """
        if not raw_name:
            return ""

        clean = raw_name.strip()
        
        # Split on common location qualifiers (e.g., 'Company - Netherlands', 'Company (Germany)')
        clean = re.sub(r"\s*[\(\[\{](Netherlands|Germany|Deutschland|Nederland|Europe|EMEA)[\)\]\}]", "", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\s*[-–/|]\s*(Netherlands|Germany|Deutschland|Nederland|Europe|EMEA)\s*$", "", clean, flags=re.IGNORECASE)

        # Remove legal entity suffixes iteratively
        for suffix_pat in LEGAL_SUFFIXES:
            clean = re.sub(suffix_pat, "", clean, flags=re.IGNORECASE).strip()

        # Clean trailing commas, hyphens, periods
        clean = re.sub(r"[\s,\.\-_]+$", "", clean).strip()
        clean = re.sub(r"^[\s,\.\-_]+", "", clean).strip()
        
        # Multiple spaces into single space
        clean = re.sub(r"\s+", " ", clean)

        return clean.strip()

    @staticmethod
    def to_slug(raw_name: str) -> str:
        """Converts company name to a normalized URL/ATS-safe slug.
        
        Example:
            'Adyen B.V.' -> 'adyen'
            'Delivery Hero' -> 'delivery-hero'
        """
        norm = CompanyNormalizer.normalize_name(raw_name).lower()
        # Replace non-alphanumeric with hyphens
        slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
        return slug

    @staticmethod
    def is_agency(raw_name: str) -> Tuple[bool, Optional[str]]:
        """Determines if the company is a recruitment or staffing agency.
        
        Returns:
            (is_agency, matched_reason)
        """
        if not raw_name:
            return False, None

        normalized = CompanyNormalizer.normalize_name(raw_name).lower()
        raw_lower = raw_name.lower()

        # Check known agencies
        for agency in KNOWN_AGENCIES:
            if agency == normalized or agency in raw_lower:
                return True, f"Known recruitment agency: {agency}"

        # Check agency keywords
        for kw_pat in AGENCY_KEYWORDS:
            if re.search(kw_pat, raw_lower):
                return True, f"Agency keyword match: {kw_pat}"

        return False, None

    @staticmethod
    def clean_domain(url_or_domain: str) -> Optional[str]:
        """Extracts base domain from a URL or raw domain string."""
        if not url_or_domain:
            return None
        clean = url_or_domain.strip().lower()
        if not clean.startswith("http://") and not clean.startswith("https://"):
            clean = "https://" + clean
        try:
            parsed = urlparse(clean)
            domain = parsed.netloc or parsed.path
            domain = re.sub(r"^www\.", "", domain)
            domain = domain.split(":")[0]  # remove port if present
            return domain if domain else None
        except Exception:
            return None
