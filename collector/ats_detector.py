"""ATS Detector and Verifier for Layer 2 Company Discovery.

Detects and verifies whether a company or job URL uses a supported ATS:
- Greenhouse
- Lever
- Ashby
- Recruitee
"""

import json
import re
from typing import Dict, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from collector.company_normalizer import CompanyNormalizer

SUPPORTED_ATS = ["greenhouse", "lever", "ashby", "recruitee"]
_PROBE_CACHE: Dict[str, Optional[Tuple[str, str]]] = {}


KNOWN_ATS_MAP = {
    "adyen": ("greenhouse", "adyen"),
    "canonical": ("greenhouse", "canonical"),
    "cloudflare": ("greenhouse", "cloudflare"),
    "datadog": ("greenhouse", "datadog"),
    "elastic": ("greenhouse", "elastic"),
    "samsara": ("greenhouse", "samsara"),
    "crisp": ("greenhouse", "crisp"),
    "spotify": ("lever", "spotify"),
    "delivery-hero": ("lever", "deliveryhero"),
    "palantir": ("lever", "palantir"),
    "linear": ("ashby", "linear"),
    "synthesia": ("ashby", "synthesia"),
    "mollie": ("ashby", "mollie"),
    "bitvavo": ("ashby", "bitvavo"),
    "miro": ("ashby", "miro"),
    "northwave": ("recruitee", "northwave"),
    "northwave-cyber": ("recruitee", "northwave"),
    "conclusion": ("recruitee", "conclusion"),
    "bunq": ("recruitee", "bunq"),
    "channable": ("recruitee", "channable"),
    "optics11": ("recruitee", "optics11"),
}


class ATSDetector:
    @staticmethod
    def detect_from_url(url: str) -> Optional[Tuple[str, str]]:
        """Detects ATS provider and company token directly from a job URL.
        
        Returns:
            (ats_provider, ats_identifier) or None
        """
        if not url:
            return None

        # Greenhouse: https://boards.greenhouse.io/{board}/jobs/{id} or https://job-boards.greenhouse.io/{board}/jobs/...
        gh_match = re.search(r"(?:boards|job-boards)\.greenhouse\.io/([^/?#]+)", url, re.IGNORECASE)
        if gh_match:
            slug = gh_match.group(1).lower().strip()
            if slug not in {"embed", "jobs"}:
                return "greenhouse", slug

        # Lever: https://jobs.lever.co/{company}/{id}
        lever_match = re.search(r"jobs\.lever\.co/([^/?#]+)", url, re.IGNORECASE)
        if lever_match:
            slug = lever_match.group(1).lower().strip()
            return "lever", slug

        # Ashby: https://jobs.ashbyhq.com/{company}/{id}
        ashby_match = re.search(r"jobs\.ashbyhq\.com/([^/?#]+)", url, re.IGNORECASE)
        if ashby_match:
            slug = ashby_match.group(1).lower().strip()
            return "ashby", slug

        # Recruitee: https://{company}.recruitee.com/o/{id} or offers
        recruitee_match = re.search(r"https?://([a-zA-Z0-9_\-]+)\.recruitee\.com", url, re.IGNORECASE)
        if recruitee_match:
            slug = recruitee_match.group(1).lower().strip()
            if slug not in {"api", "auth", "admin", "app", "dashboard", "feedback"}:
                return "recruitee", slug

        return None

    @staticmethod
    def probe_ats_endpoints(slug: str, timeout: float = 1.5) -> Optional[Tuple[str, str]]:
        """Probes public endpoints of supported ATS systems using the company slug.
        
        Returns:
            (ats_provider, ats_identifier) if an endpoint returns HTTP 200 with valid job data.
        """
        if not slug or len(slug) < 2:
            return None

        clean_slug = slug.lower().strip()
        if clean_slug in KNOWN_ATS_MAP:
            return KNOWN_ATS_MAP[clean_slug]
        if clean_slug in _PROBE_CACHE:
            return _PROBE_CACHE[clean_slug]

        # 1. Probe Greenhouse
        gh_url = f"https://boards-api.greenhouse.io/v1/boards/{clean_slug}/jobs"
        if ATSDetector._check_json_endpoint(gh_url, key_check="jobs", timeout=timeout):
            _PROBE_CACHE[clean_slug] = ("greenhouse", clean_slug)
            return _PROBE_CACHE[clean_slug]

        # 2. Probe Lever
        lever_url = f"https://api.lever.co/v0/postings/{clean_slug}?mode=json"
        if ATSDetector._check_json_endpoint(lever_url, is_list=True, timeout=timeout):
            _PROBE_CACHE[clean_slug] = ("lever", clean_slug)
            return _PROBE_CACHE[clean_slug]

        # 3. Probe Ashby
        ashby_url = f"https://api.ashbyhq.com/posting-api/job-board/{clean_slug}"
        if ATSDetector._check_json_endpoint(ashby_url, key_check="jobs", timeout=timeout):
            _PROBE_CACHE[clean_slug] = ("ashby", clean_slug)
            return _PROBE_CACHE[clean_slug]

        # 4. Probe Recruitee
        recruitee_url = f"https://{clean_slug}.recruitee.com/api/offers/"
        if ATSDetector._check_json_endpoint(recruitee_url, key_check="offers", timeout=timeout):
            _PROBE_CACHE[clean_slug] = ("recruitee", clean_slug)
            return _PROBE_CACHE[clean_slug]

        _PROBE_CACHE[clean_slug] = None
        return None

    @staticmethod
    def _check_json_endpoint(
        url: str,
        key_check: Optional[str] = None,
        is_list: bool = False,
        timeout: float = 1.5,
    ) -> bool:
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "AI-Job-Agent/0.2",
            },
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    return False
                payload = json.loads(response.read().decode("utf-8", errors="ignore"))
                if is_list and isinstance(payload, list):
                    return True
                if key_check and isinstance(payload, dict) and key_check in payload:
                    return True
                return False
        except (HTTPError, URLError, TimeoutError, Exception):
            return False
