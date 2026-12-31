"""
Layer 1 Provider Base Interface and Normalized Job Contract.

Establishes a uniform contract for broad-market discovery providers
(EURES, Adzuna, TheirStack, JSearch) without requiring company input.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import datetime
import logging
from typing import Any, Dict, List, Optional

from collector.target_markets import get_target_countries_in_priority_order

logger = logging.getLogger(__name__)


@dataclass
class Layer1Job:
    title: str
    company: str
    description: str
    country: Optional[str]
    city: Optional[str]
    location_raw: str
    remote_type: str  # "on-site", "hybrid", "remote", "unknown"
    source: str
    source_job_id: str
    url: str
    published_at: Optional[str] = None
    requirements: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """
        Converts to dictionary matching the SQLite jobs table schema
        and JobRepository.save_job requirements.
        """
        city_str = self.city or ""
        country_str = self.country or ""
        canonical_loc = f"{city_str}, {country_str}".strip(", ")
        display_loc = canonical_loc if canonical_loc else (self.location_raw or country_str)

        return {
            "source": self.source,
            "source_job_id": str(self.source_job_id),
            "company": self.company or "Unknown Employer",
            "title": self.title,
            "location": display_loc,
            "country": country_str,
            "city": city_str,
            "location_raw": self.location_raw,
            "remote_type": self.remote_type,
            "url": self.url,
            "description": self.description,
            "requirements": self.requirements or "",
            "posted_at": self.published_at,
            "posting_locations": [display_loc],
            "metadata": self.metadata,
        }


class Layer1Provider(ABC):
    """
    Abstract Base Class for Layer 1 Broad-Market Discovery Providers.
    """

    def __init__(
        self,
        name: str,
        enabled: bool = True,
        timeout: int = 20,
        supported_countries: Optional[List[str]] = None,
    ):
        self.name = name
        self.enabled = enabled
        self.timeout = timeout
        self.errors = 0
        self.status_message = "active" if enabled else "disabled — not configured"
        self.raw_results = 0
        self.requests = 0
        self.supported_countries = supported_countries if supported_countries is not None else get_target_countries_in_priority_order()

    def record_error(self, error):
        """Record sanitized failure metadata without logging credential-bearing URLs."""
        self.errors += 1
        code = getattr(error, "code", None)
        self.status_message = f"unavailable (HTTP {code})" if code else "unavailable (request error)"
        logger.warning("[%s] %s", self.name, self.status_message)

    def is_available_for_country(self, country: str) -> bool:
        """Checks if provider supports querying the given country."""
        return country.strip().title() in self.supported_countries

    def safe_search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
    ) -> List[Layer1Job]:
        """
        Executes search with graceful exception handling and logging.
        Returns empty list on failure without crashing the pipeline.
        """
        if not self.enabled:
            return []

        if not self.is_available_for_country(country):
            logger.debug(f"[{self.name}] Country '{country}' not supported. Skipping.")
            return []

        try:
            return self.search(keywords=keywords, country=country, max_results=max_results)
        except Exception as err:
            self.record_error(err)
            return []

    @abstractmethod
    def search(
        self,
        keywords: str,
        country: str,
        max_results: int = 20,
    ) -> List[Layer1Job]:
        """
        Execute broad-market discovery search for keywords in target country.
        Must NOT require a company name.
        """
        pass
