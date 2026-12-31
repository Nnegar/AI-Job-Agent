"""
EURES Layer 1 Broad-Market Provider.

Queries the official European Employment Services (EURES) public REST API
across all 6 target countries (Netherlands, Germany, Belgium, Denmark, Sweden, Italy).
Requires NO company name and NO authentication.
"""

import datetime
import json
import logging
import re
from typing import Any, Dict, List, Optional, Set
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collector.base_provider import Layer1Job, Layer1Provider
from collector.location_normalizer import normalize_location
from collector.target_markets import COUNTRY_TO_ISO2, ISO2_TO_COUNTRY

logger = logging.getLogger(__name__)

EURES_SEARCH_URL = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"


class EURESProvider(Layer1Provider):
    """
    EURES Public Employment Service Provider.
    """

    def __init__(
        self,
        enabled: bool = True,
        timeout: int = 25,
        search_url: str = EURES_SEARCH_URL,
        max_pages: int = 2,
    ):
        super().__init__(
            name="EURES",
            enabled=enabled,
            timeout=timeout,
        )
        self.search_url = search_url
        self.max_pages = min(10, max(1, max_pages))
        self._seen_pages = {}
        self._page_sizes = {}
        self._page_cursors: Dict[str, int] = {}

    def search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
        page: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Layer1Job]:
        if max_results <= 0:
            return []
        iso_code = COUNTRY_TO_ISO2.get(country.strip().title())
        if not iso_code:
            logger.warning(f"[EURES] No ISO-2 code mapping for '{country}'")
            return []

        cursor_key = f"{country.strip().title()}:{keywords.strip().lower()}"
        if page is None and self._page_cursors.get(cursor_key) == 0:
            return []
        if page is not None:
            pages_to_query = [max(1, page)]
        else:
            start_pg = self._page_cursors.get(cursor_key, 1)
            num_pg = min(10, max(1, max_pages or self.max_pages))
            pages_to_query = list(range(start_pg, min(11, start_pg + num_pg)))

        # Split the result budget across bounded pages, including normal 15-job runs.
        results_per_page = min(25, max(1, max_results // (1 if page is not None else num_pg)))
        if page is None and self._page_sizes.get(cursor_key, results_per_page) != results_per_page:
            self._page_cursors[cursor_key] = 1
            pages_to_query = list(range(1, num_pg + 1))
            self._seen_pages[cursor_key] = set()
        self._page_sizes[cursor_key] = results_per_page
        seen_page_fingerprints = self._seen_pages.setdefault(cursor_key, set())
        jobs: List[Layer1Job] = []
        seen_job_ids: Set[str] = set()
        last_pg = pages_to_query[0] - 1

        for pg in pages_to_query:
            payload = {
                "resultsPerPage": results_per_page,
                "page": pg,
                "sortSearch": "BEST_MATCH",
                "keywords": [
                    {"keyword": keywords, "specificSearchCode": "EVERYWHERE"}
                ],
                "locationCodes": [iso_code.lower()],
                "requestLanguage": "en",
            }

            req = Request(
                self.search_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "AI-Job-Agent/1.0",
                },
            )

            try:
                self.requests += 1
                with urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (HTTPError, URLError) as err:
                self.record_error(err)
                break
            except Exception as ex:
                self.record_error(ex)
                break

            self.status_message = "active" if not self.errors else "partial (request errors)"
            raw_items = data.get("jvs") or data.get("items") or []
            self.raw_results += len(raw_items)
            last_pg = pg
            fingerprint = tuple(sorted(str(item.get("id")) for item in raw_items))
            if fingerprint and fingerprint in seen_page_fingerprints:
                # A server repeating the same page must not trigger more identical requests.
                self.status_message = "partial (repeated results; pagination stopped)"
                self._page_cursors[cursor_key] = 0
                break
            if fingerprint:
                seen_page_fingerprints.add(fingerprint)
            if not raw_items:
                # Exhausted for this provider instance; a fresh run starts again.
                self._page_cursors[cursor_key] = 0
                break

            last_pg = pg
            for item in raw_items:
                job_id = str(item.get("id") or "")
                if not job_id:
                    continue
                if job_id in seen_job_ids:
                    continue
                seen_job_ids.add(job_id)

                title = (item.get("title") or "").strip()
                if not title:
                    continue

                # Extract employer name
                employer_field = item.get("employer")
                company_name = "Unknown Employer"
                if isinstance(employer_field, dict):
                    company_name = employer_field.get("name") or "Unknown Employer"
                elif isinstance(employer_field, str) and employer_field.strip():
                    company_name = employer_field.strip()

                # Description
                description = item.get("description") or ""

                # Creation date
                created_ms = item.get("creationDate")
                published_at = None
                if created_ms and isinstance(created_ms, (int, float)):
                    try:
                        dt = datetime.datetime.fromtimestamp(
                            created_ms / 1000.0, tz=datetime.timezone.utc
                        )
                        published_at = dt.isoformat()
                    except Exception:
                        published_at = None

                # Canonical EURES URL
                canonical_url = f"https://europa.eu/eures/portal/jv-se/jv-details/{job_id}"

                # Location normalization
                # Validate actual source location, never substitute the search country.
                location_map = item.get("locationMap") or {}
                source_countries = [ISO2_TO_COUNTRY.get(str(code).lower()) for code in location_map]
                if location_map and country not in source_countries:
                    continue
                source_country = country if country in source_countries else None
                raw_loc = item.get("location") or item.get("city") or source_country or ""
                if not isinstance(raw_loc, str):
                    raw_loc = source_country or ""
                loc_info = normalize_location(location_raw=raw_loc, country_hint=source_country)
                if not loc_info.is_valid_target or loc_info.country != country:
                    continue

                jobs.append(
                    Layer1Job(
                        title=title,
                        company=company_name,
                        description=description,
                        country=loc_info.country or country,
                        city=loc_info.city,
                        location_raw=loc_info.location_raw,
                        remote_type=loc_info.remote_type,
                        source="eures",
                        source_job_id=job_id,
                        url=canonical_url,
                        published_at=published_at,
                        metadata={"eures_flag": item.get("euresFlag", False)},
                    )
                )
                if len(jobs) >= max_results:
                    break

            if len(jobs) >= max_results:
                break

        # Advance only after successful responses, with a ten-page ceiling.
        if self._page_cursors.get(cursor_key) != 0:
            self._page_cursors[cursor_key] = last_pg + 1 if last_pg < 10 else 0
        return jobs
