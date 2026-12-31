"""Public-Source Company Searcher and Validator for Layer 2.

Queries public job sources (Arbeitnow, EURES, Adzuna, JSearch, TheirStack)
using company + location queries when direct ATS is unavailable or as a complementary path.
Validates employer identity, filters agencies, and preserves strict provenance.
"""

import datetime
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from collector.base_provider import Layer1Job, Layer1Provider
from collector.company_normalizer import CompanyNormalizer
from collector.location_normalizer import normalize_location
from collector.target_markets import is_target_country

from collector.providers.adzuna_provider import AdzunaProvider
from collector.providers.arbeitnow_provider import ArbeitnowProvider
from collector.providers.eures_provider import EURESProvider
from collector.providers.jsearch_provider import JSearchProvider
from collector.providers.theirstack_provider import TheirStackProvider

logger = logging.getLogger(__name__)


def validate_company_job(job: Layer1Job, target_company: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Validates whether a public search result belongs to the target company.
    
    Verifies:
    1. Geographic alignment with company primary country / target market.
    2. Exclusion of recruitment and staffing agencies.
    3. Strict company identity matching (normalized name, slug, domain, or verified text).
    4. Rejection of unrelated companies that merely mention the target name in title/requirements.
    """
    comp_name = target_company.get("name", "").strip()
    target_country = target_company.get("primary_country", "Netherlands")
    norm_target = CompanyNormalizer.normalize_name(comp_name).lower()
    slug_target = CompanyNormalizer.to_slug(comp_name)

    # 1. Location verification
    raw_loc = job.location_raw or job.city or job.country or ""
    loc_info = normalize_location(raw_loc, country_hint=target_country)
    
    job_country = loc_info.country or job.country
    if not job_country and loc_info.is_valid_target:
        job_country = target_country

    if not job_country:
        return False, f"Location could not be verified for '{raw_loc}'"

    # Enforce target country alignment: if company is registered in Netherlands,
    # reject explicit postings located in other non-target countries
    if target_country and job_country.lower() != target_country.lower():
        # Allow cross-border if job explicitly mentions target country or remote target
        if not loc_info.is_valid_target or target_country.lower() not in (job.location_raw or "").lower():
            return False, f"Location mismatch: job_country={job_country} vs target={target_country}"

    # 2. Recruitment / staffing agency check
    job_comp = (job.company or "").strip()
    is_ag, ag_reason = CompanyNormalizer.is_agency(job_comp)
    if is_ag:
        return False, f"Job employer is an agency: {ag_reason}"

    # 3. Company identity verification
    norm_job_comp = CompanyNormalizer.normalize_name(job_comp).lower()
    slug_job_comp = CompanyNormalizer.to_slug(job_comp)

    # Direct employer name match
    if norm_job_comp and norm_job_comp != "unknown employer":
        # Case A: Exact normalized or slug match
        if norm_job_comp == norm_target or slug_job_comp == slug_target:
            return True, f"Employer matched: '{job_comp}' == '{comp_name}'"

        # Case B: Significant prefix / substring match (e.g. 'Axians' vs 'Axians NL', 'ABN AMRO' vs 'ABN AMRO Bank')
        if len(norm_target) >= 4 and len(norm_job_comp) >= 4:
            if norm_target in norm_job_comp or norm_job_comp in norm_target:
                return True, f"Employer matched by token/substring: '{job_comp}' ~ '{comp_name}'"

        return False, f"Employer mismatch: job employer '{job_comp}' does not match target '{comp_name}'"

    # Case C: Unknown employer (common in public aggregators and EURES)
    if norm_job_comp in ("", "unknown employer"):
        desc = (job.description or "").lower()
        title = (job.title or "").lower()
        url = (job.url or "").lower()

        # Domain verification: does the job URL belong to target company's domain?
        website_domain = CompanyNormalizer.clean_domain(target_company.get("website_url") or "")
        if website_domain and website_domain in url:
            return True, f"Domain matched in URL: {website_domain}"

        # Text verification: company name must appear as a distinct word in description
        if len(norm_target) >= 4 and re.search(rf"\b{re.escape(norm_target)}\b", desc):
            return True, f"Target company '{norm_target}' verified in job description"

        return False, f"Unknown employer and company '{norm_target}' not verified in description or URL"

    return False, "Validation criteria not satisfied"


class CompanyPublicSearcher:
    """
    Public-source company searcher for Layer 2.
    Queries public providers using company + location parameters.
    """

    def __init__(
        self,
        providers: Optional[List[Layer1Provider]] = None,
        timeout: int = 20,
    ):
        if providers is not None:
            self.providers = providers
        else:
            self.providers = [
                ArbeitnowProvider(timeout=timeout),
                EURESProvider(timeout=timeout),
                AdzunaProvider(timeout=timeout),
                JSearchProvider(timeout=timeout),
                TheirStackProvider(timeout=timeout),
            ]

    def search_company(
        self,
        company: Dict[str, Any],
        lookback_days: int = 30,
        max_results_per_provider: int = 15,
    ) -> Dict[str, Any]:
        """
        Executes public-source company search across all configured public providers.
        
        Returns a structured summary containing:
        - raw_jobs: all raw Layer1Job objects
        - validated_jobs: list of dicts with full provenance ready for deduplication & saving
        - provider_stats: per-provider breakdown (status, raw, validated)
        """
        comp_id = company.get("id")
        comp_name = company.get("name", "").strip()
        country = company.get("primary_country") or "Netherlands"
        norm_name = CompanyNormalizer.normalize_name(comp_name)

        provider_stats: Dict[str, Dict[str, Any]] = {}
        all_raw_jobs: List[Layer1Job] = []
        validated_job_dicts: List[Dict[str, Any]] = []

        # Determine clean query terms
        query_terms = [comp_name]
        if norm_name and norm_name.lower() != comp_name.lower():
            query_terms.append(norm_name)

        primary_query = query_terms[0]

        for provider in self.providers:
            p_name = provider.name.lower()

            if not getattr(provider, "enabled", True) or getattr(provider, "rate_limited", False):
                provider_stats[p_name] = {
                    "provider": provider.name,
                    "status": "rate-limited / temporarily unavailable" if getattr(provider, "rate_limited", False) else "unconfigured / disabled",
                    "raw_count": 0,
                    "validated_count": 0,
                }
                continue

            # Check if provider is available for this country
            if hasattr(provider, "is_available_for_country") and not provider.is_available_for_country(country):
                provider_stats[p_name] = {
                    "provider": provider.name,
                    "status": f"not available for {country}",
                    "raw_count": 0,
                    "validated_count": 0,
                }
                continue

            try:
                raw_results = provider.search(
                    keywords=primary_query,
                    country=country,
                    max_results=max_results_per_provider,
                )

                # Special case for Arbeitnow: if search by company name yielded 0,
                # check feed items where company_name normalized matches target company
                if p_name == "arbeitnow" and not raw_results and hasattr(provider, "_fetch_feed"):
                    feed_items = provider._fetch_feed()
                    norm_target = norm_name.lower()
                    for item in feed_items:
                        item_comp = CompanyNormalizer.normalize_name(item.get("company_name") or "").lower()
                        if item_comp == norm_target or (len(norm_target) >= 4 and norm_target in item_comp):
                            loc_info = normalize_location(location_raw=item.get("location") or "")
                            if loc_info.is_valid_target and loc_info.country == country:
                                raw_results.append(
                                    Layer1Job(
                                        title=item.get("title", ""),
                                        company=item.get("company_name", ""),
                                        description=item.get("description", ""),
                                        country=loc_info.country,
                                        city=loc_info.city,
                                        location_raw=item.get("location", ""),
                                        remote_type="remote" if item.get("remote") else "on-site",
                                        source="layer2_arbeitnow",
                                        source_job_id=str(item.get("slug") or item.get("url") or ""),
                                        url=item.get("url", ""),
                                        published_at=item.get("created_at"),
                                    )
                                )

                raw_count = len(raw_results)
                all_raw_jobs.extend(raw_results)

                # Validate identity
                valid_for_provider: List[Dict[str, Any]] = []
                for job in raw_results:
                    is_valid, reason = validate_company_job(job, company)
                    if is_valid:
                        job_dict = job.to_dict()
                        # Attach strict Layer 2 provenance
                        job_dict["source"] = f"layer2_{p_name}"
                        job_dict["source_layer"] = "layer2"
                        job_dict["monitoring_method"] = "public_company_search"
                        job_dict["provider"] = p_name
                        job_dict["company_id"] = comp_id
                        job_dict["company"] = comp_name
                        valid_for_provider.append(job_dict)
                    else:
                        logger.debug(f"[CompanySearcher] Validation rejected job '{job.title}' from {provider.name}: {reason}")

                provider_stats[p_name] = {
                    "provider": provider.name,
                    "status": "active" if not getattr(provider, "rate_limited", False) else "rate_limited",
                    "raw_count": raw_count,
                    "validated_count": len(valid_for_provider),
                }
                validated_job_dicts.extend(valid_for_provider)

            except Exception as err:
                err_str = str(err).lower()
                is_rate_limit = "429" in err_str or "rate limit" in err_str or getattr(err, "code", None) == 429
                if is_rate_limit:
                    setattr(provider, "rate_limited", True)
                    logger.warning(f"[CompanySearcher] Rate limit (HTTP 429) on {provider.name} for '{comp_name}'. Disabling provider for remainder of run.")
                else:
                    logger.warning(f"[CompanySearcher] Error searching {provider.name} for '{comp_name}': {err}")
                provider_stats[p_name] = {
                    "provider": provider.name,
                    "status": "rate-limited / temporarily unavailable" if is_rate_limit else f"error: {err}",
                    "raw_count": 0,
                    "validated_count": 0,
                }

        return {
            "company_id": comp_id,
            "company_name": comp_name,
            "primary_country": country,
            "provider_stats": provider_stats,
            "raw_jobs": all_raw_jobs,
            "validated_jobs": validated_job_dicts,
            "total_raw": len(all_raw_jobs),
            "total_validated": len(validated_job_dicts),
        }
