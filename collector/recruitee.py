"""
Recruitee Jobs Collector.
Fetches jobs from Recruitee's public JSON API: https://{company_slug}.recruitee.com/api/offers/
Filters by European/Netherlands locations and applies incremental lookback window.
"""

import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collector.lever import is_european_location

EUROPEAN_COUNTRY_CODES = {
    "NL", "DE", "CH", "IT", "GB", "UK", "IE", "SE", "DK", "FI",
    "BE", "FR", "ES", "PT", "AT", "NO", "PL", "CZ", "EE", "LV", "LT"
}

DEFAULT_RECRUITEE_COMPANIES = {
    "Northwave Cyber": "northwave",
    "Conclusion IT": "conclusion",
    "Bunq": "bunq",
    "Channable": "channable",
}


def _parse_recruitee_date(date_str: Optional[str]) -> Optional[datetime.datetime]:
    if not date_str:
        return None
    cleaned = date_str.strip()
    if cleaned.endswith(" UTC"):
        cleaned = cleaned[:-4].strip() + "+00:00"
    elif cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(cleaned, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt
        except Exception:
            continue
    return None


def _normalize_recruitee_location(
    loc_dict: Dict[str, Any],
    is_hybrid: bool = False,
    is_remote: bool = False
) -> str:
    city = (loc_dict.get("city") or loc_dict.get("name") or "").strip()
    country = (loc_dict.get("country") or "").strip()
    country_code = (loc_dict.get("country_code") or "").strip().upper()

    # Canonicalize Netherlands names
    if country_code == "NL" or country.lower() in ("nederland", "netherlands", "the netherlands"):
        country = "Netherlands"
    elif country_code == "DE" or country.lower() in ("deutschland", "germany"):
        country = "Germany"
    elif country_code == "CH" or country.lower() in ("schweiz", "switzerland", "suisse"):
        country = "Switzerland"
    elif country_code in ("GB", "UK") or country.lower() in ("united kingdom", "uk", "great britain"):
        country = "United Kingdom"
    elif country_code == "IT" or country.lower() in ("italia", "italy"):
        country = "Italy"

    parts = [p for p in (city, country) if p]
    base_loc = ", ".join(parts) if parts else "Europe / Remote"

    if is_remote and "remote" not in base_loc.lower():
        base_loc += " (Remote)"
    elif is_hybrid and "hybrid" not in base_loc.lower():
        base_loc += " (Hybrid)"

    return base_loc


def extract_recruitee_locations(offer: Dict[str, Any]) -> Tuple[str, List[str]]:
    locations_data = offer.get("locations") or []
    is_hybrid = bool(offer.get("hybrid"))
    is_remote = bool(offer.get("remote"))

    posting_locations: List[str] = []

    if locations_data and isinstance(locations_data, list):
        for loc in locations_data:
            if isinstance(loc, dict):
                norm = _normalize_recruitee_location(loc, is_hybrid, is_remote)
                if norm and norm not in posting_locations:
                    posting_locations.append(norm)

    # Fallback to top-level fields if locations array empty or unparsed
    if not posting_locations:
        top_loc = {
            "city": offer.get("city"),
            "country": offer.get("country"),
            "country_code": offer.get("country_code"),
            "name": offer.get("location"),
        }
        norm = _normalize_recruitee_location(top_loc, is_hybrid, is_remote)
        posting_locations.append(norm)

    primary_location = posting_locations[0] if posting_locations else "Netherlands"
    return primary_location, posting_locations


def is_recruitee_european_job(
    offer: Dict[str, Any],
    primary_loc: str,
    all_locs: List[str]
) -> bool:
    # 1. Check structured country_code
    cc = (offer.get("country_code") or "").strip().upper()
    if cc in EUROPEAN_COUNTRY_CODES:
        return True

    for loc in (offer.get("locations") or []):
        if isinstance(loc, dict):
            loc_cc = (loc.get("country_code") or "").strip().upper()
            if loc_cc in EUROPEAN_COUNTRY_CODES:
                return True

    # 2. Check structured country name
    c_name = (offer.get("country") or "").strip().lower()
    if any(nl_alias in c_name for nl_alias in ("netherlands", "nederland", "germany", "deutschland", "europe", "italy", "italia")):
        return True

    # 3. Textual fallback via lever.is_european_location
    return is_european_location(primary_loc, all_locs)


def fetch_recruitee_jobs(
    company_slug: str,
    company_name: str,
    since_date: Optional[datetime.datetime] = None,
    filter_europe: bool = True,
) -> List[Dict[str, Any]]:
    """
    Fetch and normalize jobs from Recruitee for a specific company slug.
    """
    url = f"https://{company_slug}.recruitee.com/api/offers/"
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "AI-Job-Agent/0.2",
        },
    )

    try:
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except (HTTPError, URLError) as error:
        print(f"[Recruitee] Could not fetch {company_name} ({company_slug}): {error}")
        return []
    except Exception as error:
        print(f"[Recruitee] Unexpected error fetching {company_name} ({company_slug}): {error}")
        return []

    if not isinstance(payload, dict):
        return []

    offers = payload.get("offers", [])
    if not isinstance(offers, list):
        return []

    collected_jobs: List[Dict[str, Any]] = []

    for item in offers:
        if not isinstance(item, dict):
            continue

        # Extract publication timestamp
        job_date = _parse_recruitee_date(item.get("published_at"))

        # Lookback filter
        if since_date and job_date and job_date < since_date:
            continue

        # Extract locations
        primary_loc, all_locs = extract_recruitee_locations(item)

        # European location filter
        if filter_europe and not is_recruitee_european_job(item, primary_loc, all_locs):
            continue

        title = (item.get("title") or "").strip()
        if not title:
            continue

        job_id = str(item.get("id") or item.get("guid") or item.get("slug") or "")
        if not job_id:
            continue

        # Full description construction
        desc_html = item.get("description") or ""
        reqs_html = item.get("requirements") or ""
        if reqs_html and reqs_html not in desc_html:
            full_desc = f"{desc_html}\n\n<h3>Requirements</h3>\n{reqs_html}".strip()
        else:
            full_desc = desc_html.strip()

        # Application URL
        url_link = (
            item.get("careers_url")
            or item.get("careers_apply_url")
            or f"https://{company_slug}.recruitee.com/o/{item.get('slug', job_id)}"
        )

        dept = item.get("department") or ""
        tags = item.get("tags") or []
        requirements_str = dept
        if tags and isinstance(tags, list):
            requirements_str = f"{dept} ({', '.join(str(t) for t in tags)})".strip()

        collected_jobs.append({
            "source": "recruitee",
            "source_job_id": job_id,
            "company": company_name,
            "title": title,
            "location": primary_loc,
            "url": url_link,
            "description": full_desc,
            "requirements": requirements_str,
            "posted_at": job_date.isoformat() if job_date else None,
            "posting_locations": all_locs,
        })

    return collected_jobs
