"""
Layer 1 Broad-Market Discovery Orchestrator.

Executes the prioritized (Country Ã— Career Track Ã— Provider) search matrix.
Operates strictly without company requirements.
Applies:
1. Strict 6-Country Filtering & Location Normalization (NL > DE > BE > DK > SE > IT)
2. Ambiguous Remote Rejection
3. Hybrid Technical Relevance Pre-filtering
4. Cross-Source Deduplication (preserving source provenance)
5. Direct Persistence into jobs.db
"""

from collections import Counter
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from collector.base_provider import Layer1Job, Layer1Provider
from collector.deduplicator import JobDeduplicator
from collector.hybrid_filter import filter_jobs_for_ai
from collector.location_normalizer import normalize_location
from collector.providers.adzuna_provider import AdzunaProvider
from collector.providers.arbeitnow_provider import ArbeitnowProvider
from collector.providers.eures_provider import EURESProvider
from collector.providers.jsearch_provider import JSearchProvider
from collector.providers.theirstack_provider import TheirStackProvider
from collector.search_matrix import DiscoveryQuery, SearchMatrix
from collector.target_markets import (
    TARGET_COUNTRY_PRIORITIES,
    get_target_countries_in_priority_order,
    is_target_country,
)
from database.job_repository import JobRepository
from database.sync_repository import SyncRepository

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "jobs.db"


class Layer1Orchestrator:
    """
    Coordinates Layer 1 market-wide discovery across multiple providers.
    """

    def __init__(
        self,
        db_path: Optional[Path] = None,
        providers: Optional[List[Layer1Provider]] = None,
        search_matrix: Optional[SearchMatrix] = None,
    ):
        self.db_path = Path(db_path or DEFAULT_DB_PATH)
        self.job_repo = JobRepository(str(self.db_path))
        self.sync_repo = SyncRepository(str(self.db_path))
        self.deduplicator = JobDeduplicator(self.db_path)

        # Initialize default providers: 2 active keyless + 3 optional commercial
        if providers is not None:
            self.providers = providers
        else:
            from dotenv import load_dotenv
            load_dotenv(PROJECT_ROOT / ".env", override=False)
            self.providers = [
                EURESProvider(enabled=True),
                ArbeitnowProvider(enabled=True),
                AdzunaProvider(enabled=True),
                TheirStackProvider(enabled=True),
                JSearchProvider(enabled=True),
            ]

        self.search_matrix = search_matrix or SearchMatrix()

    def run_discovery(
        self,
        max_queries: Optional[int] = None,
        max_results_per_query: int = 15,
        netherlands_first: bool = True,
        target_countries_subset: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Executes broad-market discovery queries across enabled Layer 1 providers.
        """
        matrix = self.search_matrix
        if target_countries_subset is not None:
            matrix = SearchMatrix(countries=target_countries_subset, clusters=matrix.clusters)

        queries = matrix.generate_queries(
            max_total_queries=max_queries,
            netherlands_first=netherlands_first,
        )

        stats: Dict[str, Any] = {
            "queries_executed": 0,
            "total_fetched": 0,
            "out_of_scope_rejected": 0,
            "ambiguous_remote_rejected": 0,
            "pre_ai_weak_signal": 0,
            "pre_ai_strong_signal": 0,
            "passed_hybrid_filter": 0,
            "duplicates_skipped": 0,
            "new_jobs_saved": 0,
            "by_provider": {p.name: 0 for p in self.providers},
            "by_country": {c: 0 for c in get_target_countries_in_priority_order()},
            "by_cluster": Counter(),
            "errors": 0,
        }

        # Detailed per-provider summary for dashboard and SSE tracking
        provider_summaries: Dict[str, Dict[str, Any]] = {}
        for p in self.providers:
            if not p.enabled:
                reason = "API key not configured" if p.name in ("Adzuna", "TheirStack", "JSearch") else "not configured"
                provider_summaries[p.name] = {
                    "fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 0,
                    "status": f"disabled — {reason}",
                }
            else:
                provider_summaries[p.name] = {
                    "fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 0,
                    "status": "active",
                }

        enabled_providers = [p for p in self.providers if p.enabled]
        if not enabled_providers:
            logger.warning("[Layer 1] No Layer 1 providers are enabled.")
            stats["provider_summaries"] = provider_summaries
            stats["fetched"] = 0
            stats["saved"] = 0
            stats["duplicates"] = 0
            return stats

        for q in queries:
            stats["queries_executed"] += 1
            logger.info(f"[Layer 1] Running query: {q.display_str}")

            for provider in enabled_providers:
                if not provider.enabled or not provider.is_available_for_country(q.country):
                    continue

                previous_errors = getattr(provider, "errors", 0)
                if not isinstance(previous_errors, int):
                    previous_errors = 0
                raised_errors = 0
                try:
                    raw_jobs = provider.safe_search(
                        keywords=q.query_term,
                        country=q.country,
                        max_results=max_results_per_query,
                    )
                except Exception:
                    logger.warning("[%s] Provider search failed", provider.name)
                    raw_jobs = []
                    raised_errors = 1
                current_errors = getattr(provider, "errors", previous_errors)
                if not isinstance(current_errors, int):
                    current_errors = previous_errors
                errors = max(raised_errors, current_errors - previous_errors)
                stats["errors"] += errors
                provider_summaries[provider.name]["errors"] += errors
                status = getattr(provider, "status_message", "active")
                provider_summaries[provider.name]["status"] = status if isinstance(status, str) else "active"
                if raised_errors:
                    provider_summaries[provider.name]["status"] = "unavailable (provider error)"

                stats["total_fetched"] += len(raw_jobs)
                stats["by_provider"][provider.name] += len(raw_jobs)

                # Process, normalize, filter, and deduplicate
                saved, dupes, filtered, out_of_scope, amb_remote = self._process_and_save_jobs(
                    raw_jobs=raw_jobs,
                    expected_country=q.country,
                    cluster_id=q.cluster_id,
                )

                weak_signals = getattr(self, "_last_signal_stats", {}).get("weak", 0)
                strong_signals = getattr(self, "_last_signal_stats", {}).get("strong", 0)
                stats["pre_ai_weak_signal"] += weak_signals
                stats["pre_ai_strong_signal"] += strong_signals
                stats["new_jobs_saved"] += saved
                stats["duplicates_skipped"] += dupes
                stats["passed_hybrid_filter"] += (len(raw_jobs) - filtered)
                stats["out_of_scope_rejected"] += out_of_scope
                stats["ambiguous_remote_rejected"] += amb_remote
                stats["by_country"][q.country] = stats["by_country"].get(q.country, 0) + saved
                if saved > 0:
                    stats["by_cluster"][q.cluster_id] += saved

                if getattr(provider, "rate_limited", False):
                    provider_summaries[provider.name]["status"] = getattr(provider, "status_message", "rate-limited")

                provider_summaries[provider.name]["fetched"] += len(raw_jobs)
                provider_summaries[provider.name]["saved"] += saved
                provider_summaries[provider.name]["duplicates"] += dupes
                provider_summaries[provider.name]["filtered"] += filtered

                if progress_callback:
                    try:
                        progress_callback({
                            "source": provider.name,
                            "fetched": len(raw_jobs),
                            "saved": saved,
                            "duplicates": dupes,
                            "filtered": filtered,
                            "errors": errors,
                            "status": provider_summaries[provider.name]["status"],
                            "total_fetched": stats["total_fetched"],
                            "total_saved": stats["new_jobs_saved"],
                            "sources_summary": provider_summaries,
                        })
                    except Exception as cb_err:
                        logger.debug(f"[Layer 1] Progress callback error: {cb_err}")

        # Sync final provider statuses
        for p in self.providers:
            if p.name in provider_summaries and hasattr(p, "status_message"):
                if getattr(p, "rate_limited", False):
                    provider_summaries[p.name]["status"] = getattr(p, "status_message")

        # Convert Counter to dict for JSON serialization
        stats["by_cluster"] = dict(stats["by_cluster"])
        stats["provider_summaries"] = provider_summaries
        # Backwards compatible alias keys matching standard collector schema
        stats["fetched"] = stats["total_fetched"]
        stats["saved"] = stats["new_jobs_saved"]
        stats["duplicates"] = stats["duplicates_skipped"]
        return stats

    def _process_and_save_jobs(
        self,
        raw_jobs: List[Layer1Job],
        expected_country: str,
        cluster_id: str,
    ) -> (int, int, int, int, int):
        """
        Validates 6-country requirement, runs hybrid filter, deduplicates, and persists.
        Returns: (saved_count, dupes_count, filtered_count, out_of_scope_count, ambiguous_remote_count)
        """
        saved_count = 0
        dupes_count = 0
        filtered_count = 0
        out_of_scope_count = 0
        ambiguous_remote_count = 0

        # Step 1: Strict location normalization and country validation
        valid_candidates: List[Dict[str, Any]] = []
        for job in raw_jobs:
            loc_info = normalize_location(
                location_raw=job.location_raw or job.city,
                country_hint=job.country,
            )

            if loc_info.is_ambiguous_remote:
                ambiguous_remote_count += 1
                continue

            if not loc_info.is_valid_target or not is_target_country(loc_info.country):
                out_of_scope_count += 1
                continue

            # Update job with canonical country and city
            job.country = loc_info.country
            job.city = loc_info.city or job.city
            if loc_info.remote_type != "unknown":
                job.remote_type = loc_info.remote_type
            if not job.metadata:
                job.metadata = {}
            job.metadata["cluster_id"] = cluster_id

            job_dict = job.to_dict()
            valid_candidates.append(job_dict)

        if not valid_candidates:
            return 0, 0, out_of_scope_count + ambiguous_remote_count, out_of_scope_count, ambiguous_remote_count

        # Step 2: Technical/Hybrid Relevance Pre-filter
        passed_jobs, _ = filter_jobs_for_ai(valid_candidates)
        filtered_count = len(raw_jobs) - len(passed_jobs)
        weak_count = sum(1 for j in passed_jobs if j.get("pre_ai_classification") == "weak_match")
        strong_count = sum(1 for j in passed_jobs if j.get("pre_ai_classification") == "strong_match")
        self._last_signal_stats = {"weak": weak_count, "strong": strong_count}

        # Step 3: Deduplication and Persistence
        for job_dict in passed_jobs:
            is_dup, reason = self.deduplicator.is_duplicate(job_dict)
            if is_dup:
                dupes_count += 1
                continue

            # Save unique job into jobs.db
            inserted = self.job_repo.save_job(job_dict)
            if inserted is False:
                dupes_count += 1
                continue
            self.deduplicator.register_job(job_dict)
            saved_count += 1

        return saved_count, dupes_count, filtered_count, out_of_scope_count, ambiguous_remote_count

    def close(self):
        self.job_repo.close()
        self.sync_repo.close()
