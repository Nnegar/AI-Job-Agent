"""
Arbeitnow Layer 1 Broad-Market Provider.

Queries the public Arbeitnow European Job Board API:
https://www.arbeitnow.com/api/job-board-api
Requires NO authentication / API key.

Treats Arbeitnow as a broad European vacancy feed:
Fetches feed pages -> Location filtering (strict 6-country target) ->
Career-track relevance filtering -> Normalization -> Deduplication.
"""

import datetime
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Set
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collector.base_provider import Layer1Job, Layer1Provider
from collector.location_normalizer import normalize_location
from collector.target_markets import is_target_country

logger = logging.getLogger(__name__)

ARBEITNOW_API_URL = "https://www.arbeitnow.com/api/job-board-api"


class ArbeitnowProvider(Layer1Provider):
    """
    Arbeitnow European Broad-Market Vacancy Feed Provider (Zero Auth).
    """

    def __init__(
        self,
        enabled: bool = True,
        timeout: int = 25,
        api_url: str = ARBEITNOW_API_URL,
        max_feed_pages: int = 5,
    ):
        super().__init__(
            name="Arbeitnow",
            enabled=enabled,
            timeout=timeout,
        )
        self.api_url = api_url
        self.max_feed_pages = min(10, max(1, max_feed_pages))
        self.pages_fetched: int = 0
        self._feed_cache: List[Dict[str, Any]] = []
        self._cache_time: float = 0.0
        self._cache_ttl_seconds: float = 300.0  # Cache feed for 5 minutes

    def _fetch_feed(self) -> List[Dict[str, Any]]:
        """
        Fetches up to max_feed_pages of the Arbeitnow job board feed.
        Caches in-memory to avoid redundant HTTP requests during a discovery run.
        Stops early if an empty page or terminal page is returned.
        """
        now = time.time()
        if self._cache_time and (now - self._cache_time) < self._cache_ttl_seconds:
            return self._feed_cache

        all_postings: List[Dict[str, Any]] = []
        seen_slugs: Set[str] = set()
        self.pages_fetched = 0

        for page in range(1, self.max_feed_pages + 1):
            url = f"{self.api_url}?page={page}"
            req = Request(
                url,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "AI-Job-Agent/1.0",
                },
            )
            try:
                self.requests += 1
                with urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    data = payload.get("data", [])
                    self.raw_results += len(data)
                    if not data:
                        logger.info(f"[Arbeitnow] Page {page} returned 0 postings; stopping early.")
                        break
                    self.pages_fetched += 1
                    previous_count = len(all_postings)
                    for item in data:
                        slug = str(item.get("slug") or item.get("url") or "")
                        if slug and slug in seen_slugs:
                            continue
                        if slug:
                            seen_slugs.add(slug)
                        all_postings.append(item)
                    if len(all_postings) == previous_count or not (payload.get("links") or {}).get("next"):
                        break
            except (HTTPError, URLError) as err:
                self.record_error(err)
                break
            except Exception as ex:
                self.record_error(ex)
                break

        logger.info(f"[Arbeitnow] Feed fetch complete: {self.pages_fetched} pages fetched ({len(all_postings)} unique postings)")
        self._feed_cache = all_postings
        self._cache_time = now

        return self._feed_cache

    def _matches_keywords(self, posting: Dict[str, Any], keywords: str) -> bool:
        """
        Checks whether posting title, tags, or description align with requested keywords.
        """
        query_tokens = [
            t.lower()
            for t in re.findall(r"[a-zA-Z0-9]+", keywords)
            if len(t) > 1 and t.lower() not in {"and", "for", "with", "the", "in", "of", "engineer", "engineering", "senior", "junior"}
        ]
        if not query_tokens:
            return True

        title_lower = (posting.get("title") or "").lower()
        tags_lower = [t.lower() for t in posting.get("tags") or []]
        combined_tags = " ".join(tags_lower)

        # Check for title token matches
        for token in query_tokens:
            if re.search(rf"\b{re.escape(token)}\b", title_lower + " " + combined_tags):
                return True

        # Special semantic clusters
        kw_lower = keywords.lower()
        if any(w in kw_lower for w in ["qa", "test", "quality", "sdet"]):
            if any(w in title_lower for w in ["qa", "test", "quality", "sdet", "automation"]):
                return True
        if any(w in kw_lower for w in ["telecom", "5g", "ran", "network"]):
            if any(w in title_lower for w in ["network", "telecom", "5g", "infrastructure", "systems"]):
                return True
        if any(w in kw_lower for w in ["security", "cyber", "soc"]):
            if any(w in title_lower for w in ["security", "cyber", "infosec"]):
                return True

        return False

    def search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
        **kwargs: Any,
    ) -> List[Layer1Job]:
        """
        Filters broad Arbeitnow feed for target country and career track.
        """
        if max_results <= 0 or not self.is_available_for_country(country):
            return []
        postings = self._fetch_feed()
        if not postings:
            return []

        jobs: List[Layer1Job] = []
        for item in postings:
            raw_loc = item.get("location") or ""
            loc_info = normalize_location(location_raw=raw_loc)

            if not loc_info.is_valid_target or loc_info.country != country:
                continue

            if not self._matches_keywords(item, keywords):
                continue

            title = (item.get("title") or "").strip()
            if not title:
                continue

            company = (item.get("company_name") or "").strip() or "Unknown Employer"
            slug = item.get("slug") or ""
            created_sec = item.get("created_at")
            published_at = None
            if created_sec and isinstance(created_sec, (int, float)):
                try:
                    dt = datetime.datetime.fromtimestamp(created_sec, tz=datetime.timezone.utc)
                    published_at = dt.isoformat()
                except Exception:
                    published_at = None

            url = item.get("url") or (f"https://www.arbeitnow.com/jobs/{slug}" if slug else "")
            job_id = slug or str(created_sec) or str(hash(url))
            remote_type = "remote" if item.get("remote") else loc_info.remote_type

            jobs.append(
                Layer1Job(
                    title=title,
                    company=company,
                    description=item.get("description") or "",
                    country=loc_info.country or country,
                    city=loc_info.city,
                    location_raw=raw_loc,
                    remote_type=remote_type,
                    source="arbeitnow",
                    source_job_id=job_id,
                    url=url,
                    published_at=published_at,
                    metadata={
                        "tags": item.get("tags") or [],
                        "remote": item.get("remote", False),
                    },
                )
            )

            if len(jobs) >= max_results:
                break

        return jobs
