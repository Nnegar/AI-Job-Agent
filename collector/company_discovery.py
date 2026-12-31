"""Layer 2 Evidence-Based Company Discovery Engine.

Evaluates vacancies from Layer 1 and historical pipeline stages to qualify
and register promising employers into the Company Registry for monitoring.

Principle: "A rejected job must not automatically mean a rejected company."
"""

import logging
from typing import Any, Dict, Optional, Tuple

from collector.ats_detector import ATSDetector
from collector.company_normalizer import CompanyNormalizer
from database.company_repository import CompanyRepository

logger = logging.getLogger(__name__)

TARGET_COUNTRIES = {"Netherlands", "Germany"}
MAX_ACTIVE_COMPANIES_DEFAULT = 40


class CompanyDiscoveryEngine:
    def __init__(self, company_repo: CompanyRepository, max_active: int = MAX_ACTIVE_COMPANIES_DEFAULT):
        self.repo = company_repo
        self.max_active = max_active

    def evaluate_job(
        self,
        job: Dict[str, Any],
        stage1_data: Optional[Dict[str, Any]] = None,
        stage2_data: Optional[Dict[str, Any]] = None,
        stage3_data: Optional[Dict[str, Any]] = None,
        auto_probe_ats: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Evaluates a job and its pipeline analyses to qualify the employer.
        
        Returns a dict summarizing the company qualification, or None if raw company is missing.
        """
        raw_company = (job.get("company") or "").strip()
        if not raw_company or raw_company.lower() in {"unknown", "unknown employer", "n/a", "confidential"}:
            return None

        # 1. Agency detection
        is_ag, agency_reason = CompanyNormalizer.is_agency(raw_company)
        normalized_name = CompanyNormalizer.normalize_name(raw_company)
        slug = CompanyNormalizer.to_slug(raw_company)

        # Infer country
        country = (job.get("country") or "").strip()
        if not country:
            loc = (job.get("location") or "").lower()
            if any(k in loc for k in ["netherlands", "nederland", "amsterdam", "rotterdam", "utrecht", "eindhoven", "hague"]):
                country = "Netherlands"
            elif any(k in loc for k in ["germany", "deutschland", "berlin", "munich", "frankfurt", "hamburg", "cologne"]):
                country = "Germany"
            else:
                country = "Unknown"

        if is_ag:
            cid = self.repo.upsert_company(
                name=raw_company,
                normalized_name=normalized_name,
                slug=slug,
                primary_country=country if country in TARGET_COUNTRIES else "Netherlands",
                monitoring_status="rejected",
                qualification_category="C",
                qualification_reason=agency_reason,
                monitoring_priority=0,
                is_agency=True,
            )
            self.repo.add_evidence(
                company_id=cid,
                job_id=job.get("id"),
                trigger_type="agency_blacklisted",
                job_title=job.get("title"),
                job_country=country,
                rejection_reason=agency_reason,
            )
            return {
                "company_id": cid,
                "name": raw_company,
                "category": "C",
                "status": "rejected",
                "reason": agency_reason,
            }

        # 2. Scope check: Country must be in target countries
        if country not in TARGET_COUNTRIES:
            existing = self.repo.get_company_by_slug(slug)
            if existing and existing.get("primary_country") in TARGET_COUNTRIES:
                reason = f"Vacancy location '{country}' outside target scope, but employer has confirmed target market presence"
                self.repo.add_evidence(
                    company_id=existing["id"],
                    job_id=job.get("id"),
                    trigger_type="out_of_scope_vacancy",
                    job_title=job.get("title"),
                    job_country=country,
                    rejection_reason=reason,
                )
                return {
                    "company_id": existing["id"],
                    "name": raw_company,
                    "category": existing["qualification_category"],
                    "status": existing["monitoring_status"],
                    "reason": reason,
                }
            else:
                reason = f"Country '{country}' outside initial Layer 2 scope (Netherlands, Germany)"
                cid = self.repo.upsert_company(
                    name=raw_company,
                    normalized_name=normalized_name,
                    slug=slug,
                    primary_country=country,
                    monitoring_status="rejected",
                    qualification_category="C",
                    qualification_reason=reason,
                    monitoring_priority=0,
                )
                self.repo.add_evidence(
                    company_id=cid,
                    job_id=job.get("id"),
                    trigger_type="out_of_scope_country",
                    job_title=job.get("title"),
                    job_country=country,
                    rejection_reason=reason,
                )
                return {
                    "company_id": cid,
                    "name": raw_company,
                    "category": "C",
                    "status": "rejected",
                    "reason": reason,
                }

        # 3. Extract pipeline evidence
        relevance_score = None
        language_status = None
        if stage1_data:
            relevance_score = stage1_data.get("relevance_score")
            language_status = stage1_data.get("language_status")

        s3_decision = None
        if stage3_data:
            s3_decision = stage3_data.get("decision")

        # 4. Determine Qualification Category & Priority
        category, status, priority, reason, trigger_type = self._classify_company(
            country=country,
            relevance_score=relevance_score,
            language_status=language_status,
            s3_decision=s3_decision,
            stage2_data=stage2_data,
        )

        # 5. Detect / verify ATS
        job_url = job.get("url") or ""
        ats_info = ATSDetector.detect_from_url(job_url)
        ats_provider = None
        ats_identifier = None
        if ats_info:
            ats_provider, ats_identifier = ats_info
        elif auto_probe_ats and category in ("A", "B"):
            # Probe known public ATS endpoints using company slug
            probed = ATSDetector.probe_ats_endpoints(slug)
            if probed:
                ats_provider, ats_identifier = probed

        # Check prior state for activation tracking
        existing = self.repo.get_company_by_slug(slug)
        was_active = bool(existing and existing["monitoring_status"] == "active_monitoring")
        is_new_company = bool(existing is None)

        # Determine status: Agencies are rejected; Category A gets active monitoring if under cap;
        # Category B gets candidate/review; Category C gets discovered (a rejected job does not reject the company)
        if is_ag:
            status = "rejected"
        elif category == "A":
            if was_active:
                status = "active_monitoring"
            else:
                current_active = self.repo.count_active_companies()
                if current_active < self.max_active:
                    status = "active_monitoring"
                else:
                    status = "monitoring_candidate"  # eligible, but active pool is full (40/40)
        elif category == "B":
            if was_active:
                status = "active_monitoring"
            else:
                status = "manual_review"
        else:
            if was_active:
                status = "active_monitoring"
            else:
                status = "discovered"

        newly_activated = bool(not was_active and status == "active_monitoring")

        cid = self.repo.upsert_company(
            name=raw_company,
            normalized_name=normalized_name,
            slug=slug,
            primary_country=country,
            career_page_url=job_url if "careers" in job_url or "jobs" in job_url else None,
            ats_provider=ats_provider,
            ats_identifier=ats_identifier,
            monitoring_status=status,
            qualification_category=category,
            qualification_reason=reason,
            monitoring_priority=priority,
            discovery_source="layer1",
        )

        self.repo.add_evidence(
            company_id=cid,
            job_id=job.get("id"),
            trigger_type=trigger_type,
            job_title=job.get("title"),
            job_country=country,
            language_status=language_status,
            relevance_score=relevance_score,
            rejection_reason=stage2_data.get("reasoning") if stage2_data else None,
        )

        return {
            "company_id": cid,
            "name": raw_company,
            "category": category,
            "status": status,
            "priority": priority,
            "ats_provider": ats_provider,
            "ats_identifier": ats_identifier,
            "reason": reason,
            "is_new_company": is_new_company,
            "newly_activated": newly_activated,
        }

    def _classify_company(
        self,
        country: str,
        relevance_score: Optional[float],
        language_status: Optional[str],
        s3_decision: Optional[str],
        stage2_data: Optional[Dict[str, Any]],
    ) -> Tuple[str, str, int, str, str]:
        """Classifies vacancy evidence into Category A, B, or C and assigns monitoring priority."""
        is_nl = (country == "Netherlands")
        base_priority = 60 if is_nl else 50

        # Incompatible language: vacancy-level mismatch, employer remains eligible
        if language_status == "incompatible":
            return (
                "C",
                "discovered",
                0,
                f"Vacancy has mandatory non-English language requirement; vacancy rejected, employer remains eligible ({country})",
                "language_incompatible",
            )

        # Condition 1: Actionable vacancy
        if s3_decision == "apply":
            priority = base_priority + 30  # NL: 90, DE: 80
            return (
                "A",
                "monitoring_candidate",
                priority,
                f"Employer posted actionable vacancy reaching application shortlist ({country})",
                "actionable_vacancy",
            )

        # Condition 2: Language-compatible but unsuitable vacancy
        # Must be strictly 'compatible'. 'unknown' is NEVER treated as compatible.
        if language_status == "compatible" and relevance_score is not None and relevance_score >= 60:
            boost = 20 if relevance_score >= 75 else 10
            priority = base_priority + boost  # NL: 70-80, DE: 60-70
            mismatch_detail = ""
            if stage2_data and stage2_data.get("reasoning"):
                mismatch_detail = f": {stage2_data['reasoning'][:80]}..."
            return (
                "A",
                "monitoring_candidate",
                priority,
                f"Employer hires English-speaking roles in target domain; candidate-level mismatch on specific role{mismatch_detail}",
                "language_compatible_unsuitable",
            )

        # Category B: Manual Review
        # Vacancy is technically relevant but language requirement is unknown / unverified
        if language_status == "unknown" and relevance_score is not None and relevance_score >= 60:
            priority = base_priority - 10  # NL: 50, DE: 40
            return (
                "B",
                "manual_review",
                priority,
                f"Technically relevant role but language requirement is unverified ({country})",
                "manual_candidate",
            )

        # Low relevance or insufficient evidence (vacancy-level mismatch, employer remains eligible)
        return (
            "C",
            "discovered",
            0,
            f"Vacancy lacks sufficient technical alignment (relevance: {relevance_score}); vacancy rejected, employer remains eligible",
            "low_relevance",
        )
