"""Layer 2 Company Monitoring Orchestrator.

Monitors verified employers registered in the Company Registry using dual complementary paths:
1. Direct ATS Monitoring: Queries official ATS endpoints (Greenhouse, Lever, Ashby, Recruitee).
2. Public-Source Company Search: Queries public job sources (Arbeitnow, EURES, Adzuna,
   JSearch, TheirStack) using company + location parameters when direct ATS is unavailable or
   as a complementary discovery path.

Validates employer identity, normalizes locations, deduplicates, preserves strict provenance,
and feeds new vacancies into the existing pipeline.
"""

import datetime
import logging
from pathlib import Path
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from collector.ashby import fetch_ashby_jobs
from collector.company_searcher import CompanyPublicSearcher
from collector.deduplicator import JobDeduplicator
from collector.greenhouse import fetch_greenhouse_jobs
from collector.hybrid_filter import filter_jobs_for_ai
from collector.lever import fetch_lever_jobs
from collector.location_normalizer import normalize_location
from collector.recruitee import fetch_recruitee_jobs
from collector.target_markets import is_target_country
from database.company_repository import (
    CompanyRepository,
    MONITORING_CAPABILITY_BOTH,
    MONITORING_CAPABILITY_DIRECT_ATS,
    MONITORING_CAPABILITY_NOT_MONITORABLE,
    MONITORING_CAPABILITY_PUBLIC_SOURCE,
)
from database.job_repository import JobRepository
from database.sync_repository import SyncRepository

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "jobs.db"


class Layer2Monitor:
    def __init__(
        self,
        db_path: Optional[Path] = None,
        company_searcher: Optional[CompanyPublicSearcher] = None,
    ):
        self.db_path = Path(db_path or DEFAULT_DB_PATH)
        self.job_repo = JobRepository(str(self.db_path))
        self.company_repo = CompanyRepository(str(self.db_path))
        self.sync_repo = SyncRepository(str(self.db_path))
        self.deduplicator = JobDeduplicator(self.db_path)
        self.company_searcher = company_searcher or CompanyPublicSearcher()

    def get_lookback_days(self, company: Dict[str, Any], default_incremental: int = 30) -> int:
        """
        Determines the appropriate collection lookback window.
        - Newly activated company (last_monitored_at is None): 60-day deep initial scan
          to discover active vacancies not found by Layer 1.
        - Existing active company: default_incremental (30 days, or 7 days if specified).
        """
        if not company.get("last_monitored_at"):
            return 60
        return default_incremental

    def select_companies_for_monitoring(self, max_companies: int = 40, batch_size: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Selects all eligible active companies from the persistent registry (up to pool cap of 40).
        Reuses the persistent company repository scheduling model.
        """
        return self.company_repo.get_prioritized_monitoring_batch(max_companies=max_companies, batch_size=batch_size)

    def run_monitoring(
        self,
        max_companies: int = 40,
        max_lookback_days: int = 30,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Monitors all active companies in the active monitoring pool."""
        return self.run_monitoring_batch(
            max_companies=max_companies,
            progress_callback=progress_callback,
        )

    def run_monitoring_batch(
        self,
        companies: Optional[List[Dict[str, Any]]] = None,
        max_companies: int = 40,
        batch_size: Optional[int] = None,
        run_id: Optional[str] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        complementary_public_search: bool = False,
    ) -> Dict[str, Any]:
        """
        Monitors active companies from the persistent registry (up to 40-company pool cap).
        - If companies list is omitted, monitors ALL eligible active companies in the registry.
        - Newly activated companies receive a 60-day initial scan; existing companies receive 30/7 days.
        - Dual-path monitoring: Direct ATS when available; Public company search when ATS is unavailable.
        - Fully isolated per-company error handling (one failure never crashes the batch).
        - Saves new vacancies with strict provenance and updates monitoring timestamps & capability.
        - Emits structured terminal logs and live progress events.
        """
        if not run_id:
            run_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        blocked_companies = []
        deferred_companies = []
        active_count = 0
        eligible_count = 0
        direct_ats_count = 0
        public_source_count = 0
        both_count = 0
        pending_count = 0

        if companies is None:
            summary = self.company_repo.get_monitoring_status_summary(max_active_pool=max_companies)
            active_count = summary["active_count"]
            eligible_count = summary["eligible_count"]
            direct_ats_count = summary.get("direct_ats_count", 0)
            public_source_count = summary.get("public_source_count", 0)
            both_count = summary.get("both_count", 0)
            companies = summary["selected_companies"]
            deferred_companies = []
            blocked_companies = summary.get("blocked_companies", [])
            pending_count = summary.get("pending_activation_count", 0)

            print(f"[LAYER2][RUN {run_id}] Starting Layer 2 Company Monitoring", flush=True)
            print(
                f"[LAYER2][RUN {run_id}] Active companies in registry: {active_count} / {summary.get('max_active_pool', 40)} | Monitorable: {eligible_count} "
                f"(Direct ATS: {direct_ats_count}, Public Search: {public_source_count}, Both: {both_count}) | Unmonitorable: {len(blocked_companies)} | Pending activation: {pending_count}",
                flush=True,
            )
            if blocked_companies:
                print(f"[LAYER2][RUN {run_id}] Unmonitorable companies ({len(blocked_companies)}):", flush=True)
                for b in blocked_companies:
                    print(f"[LAYER2][RUN {run_id}]   • {b['name']}: {b['reason']}", flush=True)
            print(f"[LAYER2] Active companies: {active_count}", flush=True)
            print(f"[LAYER2] Monitoring all active companies: {len(companies)}", flush=True)
        else:
            active_count = len(companies)
            eligible_count = len(companies)
            print(f"[LAYER2][RUN {run_id}] Starting Layer 2 Company Monitoring for {len(companies)} specified companies", flush=True)
            print(f"[LAYER2] Active companies: {active_count}", flush=True)
            print(f"[LAYER2] Monitoring all active companies: {len(companies)}", flush=True)

        stats = {
            "pipeline_run_id": run_id,
            "active_count": active_count,
            "max_active_pool": 40,
            "eligible_count": eligible_count,
            "monitorable_count": eligible_count,
            "companies_selected": len(companies),
            "monitoring_this_run": len(companies),
            "pending_activation_count": pending_count,
            "direct_ats_monitored": 0,
            "public_source_monitored": 0,
            "both_monitored": 0,
            "companies_monitored": 0,
            "companies_failed": 0,
            "companies_skipped": len(blocked_companies),
            "unmonitorable_count": len(blocked_companies),
            "ats_fetched": 0,
            "public_fetched": 0,
            "total_fetched": 0,
            "target_market_jobs": 0,
            "pre_ai_weak_signal": 0,
            "pre_ai_strong_signal": 0,
            "passed_hybrid_filter": 0,
            "duplicates_skipped": 0,
            "new_jobs_saved": 0,
            "saved_job_ids": [],
            "companies_summary": {},
            "blocked_companies": blocked_companies,
            "deferred_companies": [],
            "deferred_count": 0,
        }

        # Populate blocked companies in summary
        for b in blocked_companies:
            stats["companies_summary"][b["name"]] = {
                "ats": b.get("ats_provider"),
                "status": "blocked",
                "reason": b["reason"],
                "fetched": 0,
                "total_fetched": 0,
                "saved": 0,
                "duplicates": 0,
                "filtered": 0,
                "errors": 0,
            }

        # Emit Phase 1: Company Selection event
        if progress_callback:
            progress_callback({
                "pipeline_run_id": run_id,
                "phase": "layer2",
                "stage": "company_selection",
                "status": "running",
                "source": "Layer 2 (Company Selection)",
                "fetched": 0,
                "saved": 0,
                "duplicates": 0,
                "filtered": 0,
                "errors": 0,
                "total_fetched": 0,
                "active_count": active_count,
                "max_active_pool": 40,
                "eligible_count": eligible_count,
                "monitorable_count": eligible_count,
                "direct_ats_count": direct_ats_count,
                "public_source_count": public_source_count,
                "both_count": both_count,
                "selected_count": len(companies),
                "monitoring_this_run": len(companies),
                "pending_activation_count": pending_count,
                "deferred_count": 0,
                "blocked_count": len(blocked_companies),
                "unmonitorable_count": len(blocked_companies),
                "selected_companies": [
                    {
                        "name": c["name"],
                        "ats": c.get("ats_provider"),
                        "country": c.get("primary_country"),
                        "method": c.get("monitoring_method", "direct_ats" if c.get("ats_provider") else "public_company_search"),
                    }
                    for c in companies
                ],
                "deferred_companies": [],
                "blocked_companies": [{"name": b["name"], "reason": b["reason"]} for b in blocked_companies],
            })

        if not companies:
            print(f"[LAYER2][RUN {run_id}] No eligible companies to monitor.", flush=True)
            return stats

        total_companies = len(companies)
        supported_ats = {"greenhouse", "lever", "ashby", "recruitee"}

        for idx, comp in enumerate(companies, start=1):
            comp_id = comp["id"]
            name = comp["name"]
            ats = (comp.get("ats_provider") or "").strip().lower()
            token = (comp.get("ats_identifier") or "").strip()
            country = comp.get("primary_country") or "Netherlands"
            last_mon_before = comp.get("last_monitored_at")
            lookback_days = self.get_lookback_days(comp)

            has_valid_ats = bool(ats in supported_ats and token)
            
            # Determine monitoring method
            if has_valid_ats and complementary_public_search:
                monitoring_method = "both"
            elif has_valid_ats:
                monitoring_method = "direct_ats"
            else:
                monitoring_method = "public_company_search"

            self._last_signal_stats = {"weak": 0, "strong": 0}

            # Check if completely unmonitorable (e.g. empty name)
            if not name:
                logger.warning(f"[Layer2] Skipping company ID {comp_id}: missing name")
                stats["companies_skipped"] += 1
                stats["companies_summary"][f"Company_{comp_id}"] = {
                    "status": "skipped",
                    "reason": "Missing company name",
                }
                print(f"[LAYER2][{idx}/{total_companies}] ID {comp_id}: SKIPPED (missing name)", flush=True)
                continue

            provider_display = f"{ats}:{token}" if has_valid_ats else "public job sources"
            print(
                f"\n[LAYER2][{idx}/{total_companies}] Company: {name} | Country: {country} | "
                f"Method: {monitoring_method} ({provider_display}) | Lookback: {lookback_days} days",
                flush=True,
            )
            print(f"[LAYER2][{idx}/{total_companies}] Request started...", flush=True)

            if progress_callback:
                progress_callback({
                    "pipeline_run_id": run_id,
                    "phase": "layer2",
                    "stage": "company_monitoring",
                    "substage": "fetching",
                    "status": "running",
                    "company": name,
                    "company_id": comp_id,
                    "company_index": idx,
                    "company_total": total_companies,
                    "country": country,
                    "monitoring_method": monitoring_method,
                    "ats_provider": ats or None,
                    "ats_identifier": token or None,
                    "lookback_days": lookback_days,
                    "source": f"Layer 2 ({name})",
                    "fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 0,
                    "total_saved": stats["new_jobs_saved"],
                })

            raw_ats_jobs: List[Dict[str, Any]] = []
            public_raw_count = 0
            public_valid_jobs: List[Dict[str, Any]] = []
            public_stats: Dict[str, Any] = {}

            try:
                # ----------------------------------------------------
                # PATH 1: DIRECT ATS MONITORING
                # ----------------------------------------------------
                if has_valid_ats:
                    sync_source = f"layer2_{ats}"
                    since = self.sync_repo.get_since_date(sync_source, token, lookback_days)

                    if ats == "greenhouse":
                        raw_ats_jobs = fetch_greenhouse_jobs(token, name, filter_europe=True)
                    elif ats == "lever":
                        raw_ats_jobs = fetch_lever_jobs(token, name, since_date=since, filter_europe=True)
                    elif ats == "ashby":
                        raw_ats_jobs = fetch_ashby_jobs(token, name, since_date=since, filter_europe=True)
                    elif ats == "recruitee":
                        raw_ats_jobs = fetch_recruitee_jobs(token, name, since_date=since, filter_europe=True)

                    # Tag direct ATS jobs with provenance
                    for j in raw_ats_jobs:
                        j["source"] = sync_source
                        j["source_layer"] = "layer2"
                        j["monitoring_method"] = "direct_ats"
                        j["provider"] = ats
                        j["company_id"] = comp_id
                        j["company"] = name

                # ----------------------------------------------------
                # PATH 2: PUBLIC-SOURCE COMPANY SEARCH
                # ----------------------------------------------------
                if not has_valid_ats or complementary_public_search:
                    search_res = self.company_searcher.search_company(
                        comp,
                        lookback_days=lookback_days,
                    )
                    public_raw_count = search_res.get("total_raw", 0)
                    public_valid_jobs = search_res.get("validated_jobs", [])
                    public_stats = search_res.get("provider_stats", {})

                # Combine collected jobs across both paths
                all_candidate_jobs: List[Dict[str, Any]] = []
                all_candidate_jobs.extend(raw_ats_jobs)
                all_candidate_jobs.extend(public_valid_jobs)

                ats_raw_count = len(raw_ats_jobs)
                total_raw_company = ats_raw_count + public_raw_count

                # Normalize location and enforce target market
                valid_country_jobs = []
                for j in all_candidate_jobs:
                    raw_loc = j.get("location") or j.get("location_raw") or ""
                    loc_info = normalize_location(raw_loc, country_hint=country)

                    if loc_info.country:
                        j["country"] = loc_info.country
                    elif loc_info.is_valid_target and is_target_country(country):
                        j["country"] = country
                    elif not j.get("country") and country in ("Netherlands", "Germany") and loc_info.is_valid_target:
                        j["country"] = country

                    if loc_info.city and not j.get("city"):
                        j["city"] = loc_info.city

                    # Discard if explicitly identified as out of scope
                    if not loc_info.is_valid_target and not loc_info.country:
                        continue

                    valid_country_jobs.append(j)

                # Process, filter, deduplicate, and persist
                sync_key = f"layer2_{ats}" if has_valid_ats else "layer2_public_search"
                sync_target = token if has_valid_ats else f"company_{comp_id}"
                saved, dupes, filtered, saved_ids = self._process_and_save_jobs(
                    valid_country_jobs, sync_key, sync_target
                )

                # Update registry: last_monitored_at, total_vacancies_found, and monitoring_capability
                self.company_repo.record_monitoring_run(comp_id, new_vacancies_found_count=saved)

                # Determine verified capability
                if has_valid_ats and (len(public_valid_jobs) > 0 or saved > 0):
                    verified_cap = MONITORING_CAPABILITY_BOTH
                elif has_valid_ats:
                    verified_cap = MONITORING_CAPABILITY_DIRECT_ATS
                elif len(public_valid_jobs) > 0 or saved > 0:
                    verified_cap = MONITORING_CAPABILITY_PUBLIC_SOURCE
                else:
                    verified_cap = comp.get("monitoring_capability") or MONITORING_CAPABILITY_PUBLIC_SOURCE

                self.company_repo.update_monitoring_capability(comp_id, verified_cap)

                # Update running counters
                stats["companies_monitored"] += 1
                if monitoring_method == "both":
                    stats["both_monitored"] += 1
                elif monitoring_method == "direct_ats":
                    stats["direct_ats_monitored"] += 1
                else:
                    stats["public_source_monitored"] += 1

                stats["ats_fetched"] += ats_raw_count
                stats["public_fetched"] += public_raw_count
                stats["total_fetched"] += total_raw_company
                stats["duplicates_skipped"] += dupes
                weak_signals = getattr(self, "_last_signal_stats", {}).get("weak", 0)
                strong_signals = getattr(self, "_last_signal_stats", {}).get("strong", 0)
                stats["target_market_jobs"] += len(valid_country_jobs)
                stats["pre_ai_weak_signal"] += weak_signals
                stats["pre_ai_strong_signal"] += strong_signals
                stats["new_jobs_saved"] += saved
                stats["saved_job_ids"].extend(saved_ids)
                stats["passed_hybrid_filter"] += (len(valid_country_jobs) - filtered)

                stats["companies_summary"][name] = {
                    "company_id": comp_id,
                    "primary_country": country,
                    "monitoring_method": monitoring_method,
                    "monitoring_capability": verified_cap,
                    "ats": ats or None,
                    "ats_identifier": token or None,
                    "lookback_days": lookback_days,
                    "last_monitored_before": last_mon_before,
                    "ats_fetched": ats_raw_count,
                    "public_fetched": public_raw_count,
                    "total_fetched": total_raw_company,
                    "fetched": total_raw_company,
                    "target_market": len(valid_country_jobs),
                    "pre_ai_strong": strong_signals,
                    "pre_ai_weak": weak_signals,
                    "saved": saved,
                    "duplicates": dupes,
                    "filtered": filtered,
                    "errors": 0,
                    "saved_job_ids": saved_ids,
                    "public_provider_stats": public_stats,
                    "status": "success",
                }

                print(
                    f"[LAYER2][{idx}/{total_companies}] Response: HTTP 200 | ats_raw={ats_raw_count} | "
                    f"public_raw={public_raw_count} | target_market={len(valid_country_jobs)} | "
                    f"pre_ai_strong={strong_signals} | pre_ai_weak={weak_signals} | "
                    f"new={saved} | duplicates={dupes} | filtered={filtered}",
                    flush=True,
                )
                print(f"[LAYER2][{idx}/{total_companies}] persisted={saved}", flush=True)

                if progress_callback:
                    progress_callback({
                        "pipeline_run_id": run_id,
                        "phase": "layer2",
                        "stage": "company_monitoring",
                        "substage": "completed",
                        "status": "running",
                        "company": name,
                        "company_id": comp_id,
                        "company_index": idx,
                        "company_total": total_companies,
                        "country": country,
                        "monitoring_method": monitoring_method,
                        "ats_provider": ats or None,
                        "ats_identifier": token or None,
                        "lookback_days": lookback_days,
                        "source": f"Layer 2 ({name})",
                        "fetched": total_raw_company,
                        "ats_fetched": ats_raw_count,
                        "public_fetched": public_raw_count,
                        "saved": saved,
                        "duplicates": dupes,
                        "filtered": filtered,
                        "errors": 0,
                        "total_saved": stats["new_jobs_saved"],
                    })

            except Exception as err:
                logger.error(f"[Layer2] Error monitoring {name} (method={monitoring_method}): {err}", exc_info=True)
                stats["companies_failed"] += 1
                stats["companies_summary"][name] = {
                    "company_id": comp_id,
                    "primary_country": country,
                    "monitoring_method": monitoring_method,
                    "ats": ats or None,
                    "ats_identifier": token or None,
                    "lookback_days": lookback_days,
                    "last_monitored_before": last_mon_before,
                    "fetched": 0,
                    "total_fetched": 0,
                    "ats_fetched": 0,
                    "public_fetched": 0,
                    "saved": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 1,
                    "saved_job_ids": [],
                    "status": "error",
                    "error": str(err),
                }
                print(f"[LAYER2][{idx}/{total_companies}] ERROR monitoring {name}: {err}", flush=True)

                if progress_callback:
                    progress_callback({
                        "pipeline_run_id": run_id,
                        "phase": "layer2",
                        "stage": "company_monitoring",
                        "substage": "error",
                        "status": "error",
                        "company": name,
                        "company_id": comp_id,
                        "company_index": idx,
                        "company_total": total_companies,
                        "country": country,
                        "monitoring_method": monitoring_method,
                        "ats_provider": ats or None,
                        "ats_identifier": token or None,
                        "lookback_days": lookback_days,
                        "source": f"Layer 2 ({name})",
                        "fetched": 0,
                        "saved": 0,
                        "duplicates": 0,
                        "filtered": 0,
                        "errors": 1,
                        "error": str(err),
                        "total_saved": stats["new_jobs_saved"],
                    })

        print(
            f"\n[LAYER2][RUN {run_id}] COMPLETE: selected={stats['companies_selected']} "
            f"monitored={stats['companies_monitored']} (Direct ATS: {stats['direct_ats_monitored']}, "
            f"Public: {stats['public_source_monitored']}, Both: {stats['both_monitored']}) "
            f"failed={stats['companies_failed']} skipped={stats['companies_skipped']} "
            f"raw_fetched={stats['total_fetched']} (ATS: {stats['ats_fetched']}, Public: {stats['public_fetched']}) "
            f"new_saved={stats['new_jobs_saved']} duplicates_skipped={stats['duplicates_skipped']}",
            flush=True,
        )
        return stats

    def _process_and_save_jobs(
        self, raw_jobs: List[Dict[str, Any]], source: str, target: str
    ) -> Tuple[int, int, int, List[int]]:
        if not raw_jobs:
            self._last_signal_stats = {"weak": 0, "strong": 0}
            self.sync_repo.update_sync_state(source, target, jobs_collected=0)
            return 0, 0, 0, []

        candidates, filter_stats = filter_jobs_for_ai(raw_jobs)
        filtered_count = max(0, len(raw_jobs) - len(candidates))
        weak_count = sum(1 for c in candidates if c.get("pre_ai_classification") == "weak_match")
        strong_count = sum(1 for c in candidates if c.get("pre_ai_classification") == "strong_match")
        self._last_signal_stats = {"weak": weak_count, "strong": strong_count}
        saved_count = 0
        dupes_count = 0
        saved_ids: List[int] = []

        for job in candidates:
            is_dup, reason = self.deduplicator.is_duplicate(job)
            if is_dup:
                dupes_count += 1
                continue

            inserted = self.job_repo.save_job(job)
            if inserted is False:
                dupes_count += 1
                continue

            self.deduplicator.register_job(job)
            saved_count += 1

            # Retrieve newly inserted ID
            source_job_id = str(job.get("source_job_id") or job.get("external_id") or job.get("id"))
            cursor = self.job_repo.connection.cursor()
            row = cursor.execute(
                "SELECT id FROM jobs WHERE source = ? AND source_job_id = ?",
                (job["source"], source_job_id),
            ).fetchone()
            if row:
                saved_ids.append(row["id"] if isinstance(row, sqlite3.Row) else row[0])

        self.sync_repo.update_sync_state(source, target, jobs_collected=saved_count)
        return saved_count, dupes_count, filtered_count, saved_ids

    def close(self):
        self.job_repo.close()
        self.company_repo.close()
        self.sync_repo.close()
