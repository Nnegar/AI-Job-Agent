"""
JSearch Layer 1 Broad-Market Provider (RapidAPI).

Secondary aggregation provider querying Google Jobs index across all 6 target countries.
Requires NO company name. Configurable and auto-disables if JSEARCH_API_KEY is unset or quota fails.
"""

import json
import logging
import os
import urllib.parse
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collector.base_provider import Layer1Job, Layer1Provider
from collector.location_normalizer import normalize_location
from collector.target_markets import COUNTRY_TO_ISO2, ISO2_TO_COUNTRY

logger = logging.getLogger(__name__)

JSEARCH_API_HOST = "jsearch.p.rapidapi.com"
JSEARCH_API_URL = f"https://{JSEARCH_API_HOST}/search"


class JSearchProvider(Layer1Provider):
    """
    JSearch / Google Jobs Aggregator Provider via RapidAPI.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        enabled: bool = True,
        timeout: int = 20,
    ):
        self.api_key = api_key or os.environ.get("JSEARCH_API_KEY")
        is_configured = bool(self.api_key)
        super().__init__(
            name="JSearch",
            enabled=enabled and is_configured,
            timeout=timeout,
            supported_countries=[
                "Netherlands", "Germany", "Belgium", "Denmark", "Sweden", "Italy"
            ],
        )
        if not is_configured and enabled:
            logger.info("[JSearch] JSEARCH_API_KEY not set. Provider disabled.")

    def search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
    ) -> List[Layer1Job]:
        if not self.api_key:
            return []

        iso_code = COUNTRY_TO_ISO2.get(country.strip().title())
        if not iso_code:
            return []

        query_str = f"{keywords} in {country}"
        params = {
            "query": query_str,
            "country": iso_code.lower(),
            "page": "1",
            "num_pages": "1",
        }
        encoded_query = urllib.parse.urlencode(params)
        url = f"{JSEARCH_API_URL}?{encoded_query}"

        req = Request(
            url,
            headers={
                "x-rapidapi-key": self.api_key,
                "x-rapidapi-host": JSEARCH_API_HOST,
                "Accept": "application/json",
                "User-Agent": "AI-Job-Agent/1.0",
            },
        )

        try:
            with urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as err:
            self.record_error(err)
            if getattr(err, "code", None) in (401, 402, 403, 429):
                self.enabled = False
            return []

        items = data.get("data") or []
        jobs: List[Layer1Job] = []

        for item in items[:max_results]:
            job_id = str(item.get("job_id") or "")
            title = (item.get("job_title") or "").strip()
            if not job_id or not title:
                continue

            company_name = item.get("employer_name") or "Unknown Employer"
            city = item.get("job_city")
            source_country = ISO2_TO_COUNTRY.get(str(item.get("job_country") or "").lower())
            if item.get("job_country") and not source_country:
                continue
            raw_loc = f"{city or ''}, {source_country or ''}".strip(", ")
            is_remote = bool(item.get("job_is_remote"))

            loc_info = normalize_location(
                location_raw=raw_loc,
                country_hint=source_country,
                is_remote_hint=is_remote,
            )
            if not loc_info.is_valid_target:
                continue

            url = item.get("job_apply_link") or item.get("job_google_link") or f"https://google.com/search?q={query_str}"
            description = item.get("job_description") or ""
            published_at = item.get("job_posted_at_datetime_utc")

            jobs.append(
                Layer1Job(
                    title=title,
                    company=company_name,
                    description=description,
                    country=loc_info.country or country,
                    city=loc_info.city,
                    location_raw=loc_info.location_raw,
                    remote_type=loc_info.remote_type,
                    source="jsearch",
                    source_job_id=job_id,
                    url=url,
                    published_at=published_at,
                    metadata={"publisher": item.get("job_publisher")},
                )
            )

        return jobs
