"""
Stage 3 Decision Engine: Final Application Filter & Priority Shortlisting.

A deterministic, explainable policy engine that combines Stage 1 intelligence,
Stage 2 candidate-to-job matching, and candidate mobility/career constraints
from profile/career_profile.yaml to make final application decisions.
"""

from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import yaml
from analyzer.profile_loader import COUNTRY_ALIASES, get_market_priority

from analyzer.paths import CAREER_PROFILE_PATH


def load_profile_rules() -> Dict[str, Any]:
    with open(CAREER_PROFILE_PATH, "r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict):
        raise ValueError("Invalid career profile YAML.")
    return data


def detect_country(location_text: Optional[str]) -> str:
    """
    Detect country name from location string.
    """
    if not location_text:
        return "Unknown"

    text = location_text.lower()

    # Look for known aliases/countries
    for pattern, canonical in COUNTRY_ALIASES.items():
        if re.search(rf"\b{re.escape(pattern)}\b", text):
            return canonical

    return "Other"


def build_manual_check_record(
    job_record: Dict[str, Any],
    decision_data: Dict[str, Any],
    checks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Constructs the complete Section 14 Manual Check Record.
    """
    uncertain_checks = [c for c in checks if c.get("status") == "uncertain"]
    reasons = [c.get("reason", "") for c in uncertain_checks if c.get("reason")]
    score = float(job_record.get("match_score") or 0)

    # Requirement causing uncertainty
    uncertain_reqs = []
    for c in uncertain_checks:
        cond = c.get("condition", "")
        ev = c.get("evidence", [])
        if ev and isinstance(ev, list) and isinstance(ev[0], str):
            uncertain_reqs.append(ev[0])
        else:
            uncertain_reqs.append(c.get("reason", cond))
    requirement_causing_uncertainty = "; ".join(uncertain_reqs[:3]) if uncertain_reqs else "Candidate qualification details need confirmation"

    # Missing evidence
    missing_items = []
    for r in reasons:
        if any(w in r.lower() for w in ("missing", "not confirmed", "unconfirmed", "no evidence", "does not mention", "not mentioned", "profile does not")):
            missing_items.append(r)
    missing_evidence = "; ".join(missing_items[:2]) if missing_items else "Specific requirement not explicitly proven in profile"

    # Candidate evidence available
    strengths = job_record.get("strengths") or []
    if isinstance(strengths, list) and strengths:
        candidate_evidence_available = "; ".join(str(s) for s in strengths[:2])
    else:
        candidate_evidence_available = "Technical experience in engineering and relevant target track capabilities"

    # Suggested human verification question
    all_text = " ".join(reasons + uncertain_reqs).lower()
    if any(k in all_text for k in ("ccna", "cisco", "certification", "certificate")):
        human_q = "Determine whether candidate holds a CCNA or equivalent Cisco certification, or if adjacent networking experience is acceptable."
    elif any(k in all_text for k in ("license", "driver", "driving")):
        human_q = "Confirm whether candidate has a valid EU driver's license."
    elif any(k in all_text for k in ("shift", "shifts")):
        human_q = "Confirm candidate availability and willingness for rotating shift work."
    elif any(k in all_text for k in ("authorization", "visa", "sponsorship")):
        human_q = "Confirm candidate work authorization timing and sponsorship eligibility."
    elif score < 85:
        human_q = f"Determine whether previous technical experience is sufficiently transferable for this role (match score {score:.0f})."
    else:
        human_q = "Determine whether candidate's experience satisfies this requirement."

    review_reason = (
        f"Role is technically relevant (score {score:.0f}), but has {len(uncertain_checks)} uncertain requirement(s)."
        if uncertain_checks
        else f"Candidate match is borderline (score {score:.0f}); transferable background requires human assessment."
    )

    return {
        "job_id": job_record.get("id"),
        "company": job_record.get("company"),
        "title": job_record.get("title"),
        "source": job_record.get("source"),
        "country": job_record.get("country") or detect_country(job_record.get("location")),
        "job_url": job_record.get("url"),
        "stage1_result": {
            "relevance_score": job_record.get("relevance_score"),
            "career_tracks": job_record.get("career_tracks"),
            "role_category": job_record.get("role_category"),
            "summary": job_record.get("summary"),
            "why_relevant": job_record.get("why_relevant"),
            "concerns": job_record.get("concerns"),
        },
        "stage2_result": {
            "match_score": job_record.get("match_score"),
            "technical_fit_score": job_record.get("technical_fit_score"),
            "seniority_fit": job_record.get("seniority_fit"),
            "location_fit": job_record.get("location_fit"),
            "primary_track": job_record.get("primary_track"),
            "strengths": job_record.get("strengths"),
            "skill_gaps": job_record.get("skill_gaps"),
            "reasoning": job_record.get("reasoning"),
        },
        "stage3_result": {
            "decision": decision_data.get("decision"),
            "priority": decision_data.get("priority"),
            "final_score": decision_data.get("final_score"),
            "readiness": decision_data.get("readiness"),
            "decision_reasons": decision_data.get("decision_reasons"),
        },
        "reason_for_manual_review": review_reason,
        "requirement_causing_uncertainty": requirement_causing_uncertainty,
        "candidate_evidence_available": candidate_evidence_available,
        "missing_evidence": missing_evidence,
        "suggested_human_verification_question": human_q,
    }


def evaluate_stage3_decision(
    job_record: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    candidate: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Evaluate final application decision, priority, and readiness for a job
    that has completed Stage 2 candidate matching.

    Args:
        job_record: Dictionary containing combined fields from jobs,
                    job_ai_analysis, and candidate_job_analysis.
        profile: Optional pre-loaded career profile dict.
        candidate: Optional pre-loaded candidate profile dict.

    Returns:
        Dictionary with Stage 3 attributes:
        - job_id
        - decision ('apply', 'manual_review', 'skip')
        - priority ('high', 'medium', 'low', 'none')
        - final_score (float 0-100)
        - application_method ('manual', 'auto_eligible')
        - readiness ('ready', 'needs_preparation')
        - decision_reasons (list of strings)
    """
    if profile is None:
        profile = load_profile_rules()

    from analyzer.qualification.engine import evaluate
    if job_record.get("qualification"):
        result = job_record["qualification"]
    else:
        result = evaluate(job_record, profile, candidate=candidate or job_record.get("candidate"), verification=job_record.get("verification"))
    status = result.get('status')
    checks = result.get('checks', [])

    core_conditions = {'profile', 'location', 'authorization', 'experience', 'vacancy', 'language', 'analysis', 'mandatory_requirement'}
    core_passes = all(c['status'] == 'pass' for c in checks if c['condition'] in core_conditions)
    has_fails = any(c['status'] == 'fail' for c in checks) or status == 'rejected'
    has_uncertain = any(c['status'] == 'uncertain' for c in checks if c['condition'] in ('mandatory_requirement', 'authorization', 'analysis'))

    score = float(job_record.get('match_score') or 0)
    tech_score = float(job_record.get('technical_fit_score') or 0)
    policy = profile.get('qualification_policy', {})
    min_match = policy.get('minimum_match_score', 85)
    min_tech = policy.get('minimum_technical_fit', 80)

    is_qualified = (status == 'qualified')
    is_strong_candidate = (
        not has_fails
        and not has_uncertain
        and core_passes
        and score >= min_match
        and tech_score >= min_tech
    )

    if is_qualified or is_strong_candidate:
        decision = "apply"
        priority = "high" if score >= 85 else "medium"
        readiness = "ready" if is_qualified else "needs_preparation"
    elif has_fails:
        decision = "skip"
        priority = "none"
        readiness = "needs_preparation"
    else:
        decision = "manual_review"
        priority = "none"
        readiness = "needs_preparation"

    ret = {
        "job_id": job_record["id"],
        "decision": decision,
        "priority": priority,
        "final_score": score,
        "application_method": "manual",
        "readiness": readiness,
        "decision_reasons": [c['reason'] for c in checks if c['status'] != 'pass'] or ['All admission gates passed; score ranks fit and is not an interview probability.'],
        "qualification": result,
        "market_priority": get_market_priority(job_record.get('location')),
    }
    if decision == "manual_review":
        ret["manual_check_record"] = build_manual_check_record(job_record, ret, checks)
    return ret
