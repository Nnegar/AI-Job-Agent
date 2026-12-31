"""
Adzuna Layer 1 Broad-Market Provider.

Queries the official Adzuna Developer REST API across supported target markets
(Netherlands, Germany, Belgium, Italy).
Requires NO company name. Credentials loaded from environment or config.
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
from collector.target_markets import COUNTRY_TO_ISO2

logger = logging.getLogger(__name__)


class AdzunaProvider(Layer1Provider):
    """
    Adzuna Commercial Job Aggregator Provider.
    """

    def __init__(
        self,
        app_id: Optional[str] = None,
        app_key: Optional[str] = None,
        enabled: bool = True,
        timeout: int = 20,
    ):
        self.app_id = app_id or os.environ.get("ADZUNA_APP_ID")
        self.app_key = app_key or os.environ.get("ADZUNA_APP_KEY")
        # Auto-disable if credentials missing
        is_configured = bool(self.app_id and self.app_key)
        super().__init__(
            name="Adzuna",
            enabled=enabled and is_configured,
            timeout=timeout,
            supported_countries=["Netherlands", "Germany", "Belgium", "Italy"],
        )
        if not is_configured and enabled:
            logger.info("[Adzuna] ADZUNA_APP_ID or ADZUNA_APP_KEY not set. Provider disabled.")

    def search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
    ) -> List[Layer1Job]:
        if not self.app_id or not self.app_key:
            return []

        iso_code = COUNTRY_TO_ISO2.get(country.strip().title())
        if not iso_code or iso_code not in ("nl", "de", "be", "it"):
            logger.debug(f"[Adzuna] Country '{country}' ({iso_code}) not supported by Adzuna adapter.")
            return []

        params = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "what": keywords,
            "where": country,
            "results_per_page": min(max_results, 50),
            "content-type": "application/json",
        }
        encoded_query = urllib.parse.urlencode(params)
        url = f"https://api.adzuna.com/v1/api/jobs/{iso_code}/search/1?{encoded_query}"

        req = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "AI-Job-Agent/1.0",
            },
        )

        try:
            with urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError) as err:
            self.record_error(err)
            return []
        except Exception as ex:
            self.record_error(ex)
            return []

        raw_results = data.get("results") or []
        jobs: List[Layer1Job] = []

        for item in raw_results:
            job_id = str(item.get("id") or "")
            title = (item.get("title") or "").strip()
            if not job_id or not title:
                continue

            company_data = item.get("company") or {}
            company_name = company_data.get("display_name") if isinstance(company_data, dict) else str(company_data)
            company_name = company_name or "Unknown Employer"

            # Location handling
            loc_data = item.get("location") or {}
            raw_loc = loc_data.get("display_name") if isinstance(loc_data, dict) else str(loc_data)
            if not raw_loc:
                raw_loc = ""

            loc_info = normalize_location(location_raw=raw_loc, country_hint=None)
            if not loc_info.is_valid_target:
                continue

            redirect_url = item.get("redirect_url") or f"https://www.adzuna.{iso_code}/land/ad/{job_id}"
            description = item.get("description") or ""
            published_at = item.get("created")

            salary_min = item.get("salary_min")
            salary_max = item.get("salary_max")
            metadata = {
                "category": (item.get("category") or {}).get("label", ""),
                "salary_min": salary_min,
                "salary_max": salary_max,
            }

            jobs.append(
                Layer1Job(
                    title=title,
                    company=company_name,
                    description=description,
                    country=loc_info.country or country,
                    city=loc_info.city,
                    location_raw=loc_info.location_raw,
                    remote_type=loc_info.remote_type,
                    source="adzuna",
                    source_job_id=job_id,
                    url=redirect_url,
                    published_at=published_at,
                    metadata=metadata,
                )
            )

        return jobs
