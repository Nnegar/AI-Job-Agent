"""
Unified Multi-Source Job Collector.
Orchestrates collection across Greenhouse, Lever, Ashby, Recruitee and Arbeitnow.
Applies:
1. 7-Day Capped Lookback Window (via SyncRepository).
2. Hybrid Job Relevance Filter.
3. Cross-Source Deduplication (via JobDeduplicator).
4. Direct persistence into jobs.db.
"""

import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from collector.arbeitnow import fetch_arbeitnow_jobs
from collector.ashby import fetch_ashby_jobs, DEFAULT_ASHBY_COMPANIES
from collector.deduplicator import JobDeduplicator
from collector.greenhouse import fetch_greenhouse_jobs
from collector.hybrid_filter import filter_jobs_for_ai
from collector.layer1_orchestrator import Layer1Orchestrator
from collector.layer2_monitor import Layer2Monitor
from collector.lever import fetch_lever_jobs, DEFAULT_LEVER_COMPANIES
from collector.recruitee import fetch_recruitee_jobs, DEFAULT_RECRUITEE_COMPANIES
from database.job_repository import JobRepository
from database.sync_repository import SyncRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "jobs.db"

# Layer 2: Starter company monitoring roster (strictly target-market aligned)
DEFAULT_GREENHOUSE_COMPANIES = {
    "Adyen": "adyen",              # Netherlands fintech / payments infrastructure
    "Elastic": "elastic",          # Netherlands origin search / distributed systems
    "Canonical": "canonical",      # Ubuntu / Telecom / Cloud
    "Cloudflare": "cloudflare",
    "Datadog": "datadog",
}


class UnifiedCollector:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or DEFAULT_DB_PATH)
        self.job_repo = JobRepository(str(self.db_path))
        self.sync_repo = SyncRepository(str(self.db_path))
        self.deduplicator = JobDeduplicator(self.db_path)
        self.layer1 = Layer1Orchestrator(db_path=self.db_path)

    def collect_layer1(
        self,
        max_queries: Optional[int] = None,
        max_results_per_query: int = 15,
        target_countries: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Layer 1 Broad Market Discovery (Location + Role, NO company required).
        """
        return self.layer1.run_discovery(
            max_queries=max_queries,
            max_results_per_query=max_results_per_query,
            netherlands_first=True,
            target_countries_subset=target_countries,
            progress_callback=progress_callback,
        )

    def collect_from_all_sources(
        self,
        enable_layer1: bool = True,
        layer1_max_queries: Optional[int] = 8,
        enable_layer2: bool = True,
        layer2_max_companies: int = 40,
        enable_greenhouse: bool = False,
        enable_lever: bool = False,
        enable_ashby: bool = False,
        enable_recruitee: bool = False,
        enable_arbeitnow: bool = False,
        max_lookback_days: int = 7,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Runs Layer 1 Broad Market Discovery followed by Layer 2 Company Monitoring.
        """
        stats = {
            "total_fetched": 0,
            "passed_hybrid_filter": 0,
            "duplicates_skipped": 0,
            "new_jobs_saved": 0,
            "sources_summary": {},
        }

        def report(src_name: str, fetched_cnt: int, saved_cnt: int, dupes_cnt: int, filtered_cnt: int = 0, errors_cnt: int = 0):
            if progress_callback:
                try:
                    progress_callback({
                        "source": src_name,
                        "fetched": fetched_cnt,
                        "saved": saved_cnt,
                        "duplicates": dupes_cnt,
                        "filtered": filtered_cnt,
                        "errors": errors_cnt,
                        "total_fetched": stats["total_fetched"],
                        "total_saved": stats["new_jobs_saved"],
                        "sources_summary": stats["sources_summary"],
                    })
                except Exception as cb_err:
                    print(f"[Collector] Progress callback error: {cb_err}")

        # --- LAYER 1: Broad Market Discovery (Location + Role, NO company required) ---
        if enable_layer1:
            print("[Collector] Starting Layer 1 Broad Market Discovery (Search Matrix)...")
            try:
                l1_stats = self.collect_layer1(
                    max_queries=layer1_max_queries,
                    progress_callback=progress_callback,
                )
                stats["total_fetched"] += l1_stats.get("total_fetched", 0)
                stats["duplicates_skipped"] += l1_stats.get("duplicates_skipped", 0)
                stats["new_jobs_saved"] += l1_stats.get("new_jobs_saved", 0)
                stats["passed_hybrid_filter"] += l1_stats.get("passed_hybrid_filter", 0)

                # Expose each Layer 1 provider in sources_summary directly for dashboard & reporting
                prov_summaries = l1_stats.get("provider_summaries", {})
                for prov_name, prov_stat in prov_summaries.items():
                    stats["sources_summary"][prov_name] = prov_stat

                # Also provide layer1_broad_market aggregate for backwards compatibility
                stats["sources_summary"]["layer1_broad_market"] = {
                    "fetched": l1_stats.get("total_fetched", 0),
                    "saved": l1_stats.get("new_jobs_saved", 0),
                    "duplicates": l1_stats.get("duplicates_skipped", 0),
                    "filtered": max(0, l1_stats.get("total_fetched", 0) - l1_stats.get("passed_hybrid_filter", 0)),
                    "errors": l1_stats.get("errors", 0),
                    "status": "active",
                }

                report(
                    "Layer 1 Broad Market",
                    l1_stats.get("total_fetched", 0),
                    l1_stats.get("new_jobs_saved", 0),
                    l1_stats.get("duplicates_skipped", 0),
                    filtered_cnt=max(0, l1_stats.get("total_fetched", 0) - l1_stats.get("passed_hybrid_filter", 0)),
                    errors_cnt=l1_stats.get("errors", 0),
                )
            except Exception as l1_err:
                print(f"[Collector] Layer 1 Broad Market error: {l1_err}")
                stats["sources_summary"]["layer1_broad_market"] = {
                    "fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 1,
                    "status": "error",
                    "error": str(l1_err),
                }

        # --- LAYER 2: Evidence-Based Company Discovery & Monitoring ---
        if enable_layer2:
            try:
                l2_monitor = Layer2Monitor(self.db_path)
                l2_stats = l2_monitor.run_monitoring(
                    max_companies=layer2_max_companies,
                    max_lookback_days=max_lookback_days,
                    progress_callback=progress_callback,
                )
                stats["total_fetched"] += l2_stats.get("total_fetched", 0)
                stats["duplicates_skipped"] += l2_stats.get("duplicates_skipped", 0)
                stats["new_jobs_saved"] += l2_stats.get("new_jobs_saved", 0)
                stats["passed_hybrid_filter"] += l2_stats.get("passed_hybrid_filter", 0)
                for c_name, c_stat in l2_stats.get("companies_summary", {}).items():
                    stats["sources_summary"][f"layer2:{c_name}"] = c_stat
                l2_monitor.close()
            except Exception as l2_err:
                print(f"[Collector] Layer 2 Monitoring error: {l2_err}")

        # Legacy direct adapters if explicitly requested
        if enable_greenhouse:
            for company, token in DEFAULT_GREENHOUSE_COMPANIES.items():
                since = self.sync_repo.get_since_date("greenhouse", token, max_lookback_days)
                print(f"[Collector] Fetching Greenhouse: {company} (Since: {since.strftime('%Y-%m-%d')})...")
                try:
                    fetched = fetch_greenhouse_jobs(token, company)
                    saved, dupes, filtered = self._process_and_save_jobs(fetched, "greenhouse", token)
                    stats["total_fetched"] += len(fetched)
                    stats["duplicates_skipped"] += dupes
                    stats["new_jobs_saved"] += saved
                    stats["passed_hybrid_filter"] += (len(fetched) - filtered)
                    stats["sources_summary"][f"greenhouse:{company}"] = {
                        "fetched": len(fetched),
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": 0,
                    }
                    report(f"Greenhouse ({company})", len(fetched), saved, dupes, filtered, 0)
                except Exception as err:
                    print(f"[Collector] Greenhouse error for {company}: {err}")
                    stats["sources_summary"][f"greenhouse:{company}"] = {
                        "fetched": 0,
                        "saved": 0,
                        "duplicates": 0,
                        "filtered": 0,
                        "errors": 1,
                    }
                    report(f"Greenhouse ({company})", 0, 0, 0, 0, 1)

        # 2. Lever Companies
        if enable_lever:
            for company, slug in DEFAULT_LEVER_COMPANIES.items():
                since = self.sync_repo.get_since_date("lever", slug, max_lookback_days)
                print(f"[Collector] Fetching Lever: {company} (Since: {since.strftime('%Y-%m-%d')})...")
                try:
                    fetched = fetch_lever_jobs(slug, company, since_date=since, filter_europe=True)
                    saved, dupes, filtered = self._process_and_save_jobs(fetched, "lever", slug)
                    stats["total_fetched"] += len(fetched)
                    stats["duplicates_skipped"] += dupes
                    stats["new_jobs_saved"] += saved
                    stats["passed_hybrid_filter"] += (len(fetched) - filtered)
                    stats["sources_summary"][f"lever:{company}"] = {
                        "fetched": len(fetched),
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": 0,
                    }
                    report(f"Lever ({company})", len(fetched), saved, dupes, filtered, 0)
                except Exception as err:
                    print(f"[Collector] Lever error for {company}: {err}")
                    stats["sources_summary"][f"lever:{company}"] = {
                        "fetched": 0,
                        "saved": 0,
                        "duplicates": 0,
                        "filtered": 0,
                        "errors": 1,
                    }
                    report(f"Lever ({company})", 0, 0, 0, 0, 1)

        # 3. Ashby Companies
        if enable_ashby:
            for company, slug in DEFAULT_ASHBY_COMPANIES.items():
                since = self.sync_repo.get_since_date("ashby", slug, max_lookback_days)
                print(f"[Collector] Fetching Ashby: {company} (Since: {since.strftime('%Y-%m-%d')})...")
                try:
                    fetched = fetch_ashby_jobs(slug, company, since_date=since, filter_europe=True)
                    saved, dupes, filtered = self._process_and_save_jobs(fetched, "ashby", slug)
                    stats["total_fetched"] += len(fetched)
                    stats["duplicates_skipped"] += dupes
                    stats["new_jobs_saved"] += saved
                    stats["passed_hybrid_filter"] += (len(fetched) - filtered)
                    stats["sources_summary"][f"ashby:{company}"] = {
                        "fetched": len(fetched),
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": 0,
                    }
                    report(f"Ashby ({company})", len(fetched), saved, dupes, filtered, 0)
                except Exception as err:
                    print(f"[Collector] Ashby error for {company}: {err}")
                    stats["sources_summary"][f"ashby:{company}"] = {
                        "fetched": 0,
                        "saved": 0,
                        "duplicates": 0,
                        "filtered": 0,
                        "errors": 1,
                    }
                    report(f"Ashby ({company})", 0, 0, 0, 0, 1)

        # 4. Recruitee Netherlands Companies
        if enable_recruitee:
            for company, slug in DEFAULT_RECRUITEE_COMPANIES.items():
                since = self.sync_repo.get_since_date("recruitee", slug, max_lookback_days)
                print(f"[Collector] Fetching Recruitee: {company} (Since: {since.strftime('%Y-%m-%d')})...")
                try:
                    fetched = fetch_recruitee_jobs(slug, company, since_date=since, filter_europe=True)
                    saved, dupes, filtered = self._process_and_save_jobs(fetched, "recruitee", slug)
                    stats["total_fetched"] += len(fetched)
                    stats["duplicates_skipped"] += dupes
                    stats["new_jobs_saved"] += saved
                    stats["passed_hybrid_filter"] += (len(fetched) - filtered)
                    stats["sources_summary"][f"recruitee:{company}"] = {
                        "fetched": len(fetched),
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": 0,
                    }
                    report(f"Recruitee ({company})", len(fetched), saved, dupes, filtered, 0)
                except Exception as err:
                    print(f"[Collector] Recruitee error for {company}: {err}")
                    stats["sources_summary"][f"recruitee:{company}"] = {
                        "fetched": 0,
                        "saved": 0,
                        "duplicates": 0,
                        "filtered": 0,
                        "errors": 1,
                    }
                    report(f"Recruitee ({company})", 0, 0, 0, 0, 1)

        # 5. Arbeitnow European Tech Board
        if enable_arbeitnow:
            since = self.sync_repo.get_since_date("arbeitnow", "all_tech", max_lookback_days)
            print(f"[Collector] Fetching Arbeitnow EU (Since: {since.strftime('%Y-%m-%d')})...")
            try:
                fetched = fetch_arbeitnow_jobs(since_date=since, max_pages=5, filter_europe=True)
                saved, dupes, filtered = self._process_and_save_jobs(fetched, "arbeitnow", "all_tech")
                stats["total_fetched"] += len(fetched)
                stats["duplicates_skipped"] += dupes
                stats["new_jobs_saved"] += saved
                stats["passed_hybrid_filter"] += (len(fetched) - filtered)
                stats["sources_summary"]["arbeitnow"] = {
                    "fetched": len(fetched),
                    "saved": saved,
                    "duplicates": dupes,
                    "filtered": filtered,
                    "errors": 0,
                }
                report("Arbeitnow EU", len(fetched), saved, dupes, filtered, 0)
            except Exception as err:
                print(f"[Collector] Arbeitnow error: {err}")
                stats["sources_summary"]["arbeitnow"] = {
                    "fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 1,
                }
                report("Arbeitnow EU", 0, 0, 0, 0, 1)

        return stats


    def _process_and_save_jobs(
        self, raw_jobs: List[Dict[str, Any]], source: str, target: str
    ) -> (int, int, int):
        if not raw_jobs:
            self.sync_repo.update_sync_state(source, target, jobs_collected=0)
            return 0, 0, 0

        # Filter for AI/technical relevance
        candidates, _ = filter_jobs_for_ai(raw_jobs)
        filtered_count = max(0, len(raw_jobs) - len(candidates))
        saved_count = 0
        dupes_count = 0

        for job in candidates:
            is_dup, reason = self.deduplicator.is_duplicate(job)
            if is_dup:
                dupes_count += 1
                continue

            # Save unique job
            inserted = self.job_repo.save_job(job)
            if inserted is False:
                dupes_count += 1
                continue
            self.deduplicator.register_job(job)
            saved_count += 1

        self.sync_repo.update_sync_state(source, target, jobs_collected=saved_count)
        return saved_count, dupes_count, filtered_count

    def close(self):
        self.job_repo.close()
        self.sync_repo.close()
        self.layer1.close()
