"""
TheirStack Layer 1 Broad-Market Provider.

Queries the TheirStack Job Search API for tech market recall.
Query is location- and role-based; requires NO company input.
Auto-disables gracefully if THEIRSTACK_API_KEY is not set or quota exceeded.
"""

import json
import logging
import os
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collector.base_provider import Layer1Job, Layer1Provider
from collector.location_normalizer import normalize_location
from collector.target_markets import COUNTRY_TO_ISO2

logger = logging.getLogger(__name__)

THEIRSTACK_API_URL = "https://api.theirstack.com/v1/jobs/search"


class TheirStackProvider(Layer1Provider):
    """
    TheirStack Broad Market Aggregation Provider.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        enabled: bool = True,
        timeout: int = 20,
    ):
        self.api_key = api_key or os.environ.get("THEIRSTACK_API_KEY")
        is_configured = bool(self.api_key)
        super().__init__(
            name="TheirStack",
            enabled=enabled and is_configured,
            timeout=timeout,
            supported_countries=[
                "Netherlands", "Germany", "Belgium", "Denmark", "Sweden", "Italy"
            ],
        )
        if not is_configured and enabled:
            logger.info("[TheirStack] THEIRSTACK_API_KEY not set. Provider disabled.")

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

        payload = {
            "page": 0,
            "limit": min(max_results, 30),
            "job_title_pattern_or": [keywords],
            "job_country_code_or": [iso_code.upper()],
        }

        req = Request(
            THEIRSTACK_API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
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

        for item in items:
            job_id = str(item.get("id") or "")
            title = (item.get("job_title") or item.get("title") or "").strip()
            if not job_id or not title:
                continue

            company_data = item.get("company_object") or {}
            company_name = company_data.get("name") if isinstance(company_data, dict) else None
            if not company_name:
                company_name = item.get("company") or "Unknown Employer"

            raw_loc = item.get("location") or ""
            loc_info = normalize_location(location_raw=raw_loc, country_hint=None)
            if not loc_info.is_valid_target:
                continue

            url = item.get("url") or item.get("job_url") or f"https://theirstack.com/jobs/{job_id}"
            description = item.get("description") or ""
            posted_at = item.get("date_posted")

            jobs.append(
                Layer1Job(
                    title=title,
                    company=company_name,
                    description=description,
                    country=loc_info.country or country,
                    city=loc_info.city,
                    location_raw=loc_info.location_raw,
                    remote_type=loc_info.remote_type,
                    source="theirstack",
                    source_job_id=job_id,
                    url=url,
                    published_at=posted_at,
                    metadata={"technologies": item.get("technologies", [])},
                )
            )

        return jobs
