import re
from collections import Counter
from typing import Any, Dict, List, Tuple

from collector.description_filter import analyze_description
from collector.job_filter import is_relevant_title
from collector.job_priority import assess_priority


# Clearly non-target corporate/administrative business functions to deterministically exclude.
# Borderline roles (Product Manager, Customer Success, etc.) are left to Stage 1 AI evaluation.
NON_TARGET_TITLE = re.compile(
    r"\b(?:"
    r"account executive|"
    r"business development|"
    r"marketing|"
    r"recruiter|"
    r"recruitment|"
    r"talent acquisition|"
    r"human resources|"
    r"payroll|"
    r"legal|"
    r"counsel|"
    r"finance|"
    r"accounting|"
    r"revenue operations|"
    r"sales"
    r")\b",
    re.IGNORECASE,
)

# Technical / engineering qualifiers that preserve technical roles even if they contain broad business terms
TECHNICAL_ROLE_QUALIFIERS = re.compile(
    r"\b(?:"
    r"engineer|engineering|developer|architect|technical|technology|technician|"
    r"automation|systems|software|security|cyber|network|qa|test|testing|data|devops|"
    r"infrastructure|platform|cloud|sdet|soc|ai|ml|firmware|hardware|integration|"
    r"solutions|telecom"
    r")\b",
    re.IGNORECASE,
)


def is_non_target_title(title: str) -> bool:
    """
    Identifies pure corporate/business non-target functions
    (Sales, Marketing, HR, Finance, Legal, etc.) while preserving
    technical and engineering roles (e.g. Sales Engineer, Solutions Engineer).
    """
    if not title:
        return False
    title_clean = str(title).strip()
    if TECHNICAL_ROLE_QUALIFIERS.search(title_clean):
        return False
    return bool(NON_TARGET_TITLE.search(title_clean))


def get_locations(job: Dict[str, Any]) -> List[str]:
    locations = job.get("posting_locations") or []
    if locations:
        return locations

    location = job.get("location", "")
    if location and location.lower() not in {
        "hybrid",
        "remote",
        "in-office",
    }:
        return [location]

    return []


def classify_job(job: Dict[str, Any]) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    title = (job.get("title") or "").strip()

    # 1. Structural validity check: title must not be empty
    if not title:
        return (
            "missing_title",
            {},
            {"location_priority": "unknown", "experience": "unspecified"},
        )

    description = job.get("description", "") or ""
    locations = get_locations(job)

    priority = assess_priority(
        {
            **job,
            "title": title,
            "posting_locations": locations,
        }
    )

    # 2. Hard deterministic geographical boundary
    if priority["location_priority"] == "outside":
        return (
            "outside_region",
            {},
            priority,
        )

    # 3. Hard deterministic corporate function gate
    if is_non_target_title(title):
        return (
            "non_target_function",
            {},
            priority,
        )

    # 4. Technical Relevance Signals (INFORMATIONAL, not a hard rejection)
    # Stage 1 AI is the ultimate relevance gate; pre-AI signals are preserved as metadata.
    title_match = is_relevant_title(title)
    description_evidence = analyze_description(description)
    description_match = bool(description_evidence)

    if title_match or description_match:
        decision = "strong_match"
    else:
        decision = "weak_match"

    return (
        decision,
        description_evidence,
        priority,
    )


def filter_jobs_for_ai(jobs: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Counter]:
    candidates = []
    stats = Counter()

    for job in jobs:
        decision, evidence, priority = classify_job(job)
        stats[decision] += 1

        # Only hard deterministic gates (out-of-scope geography, non-target corporate functions, missing title)
        # cause a vacancy to be discarded before AI evaluation.
        if decision in ("outside_region", "non_target_function", "missing_title"):
            continue

        candidate = dict(job)

        title = (candidate.get("title") or "").strip()
        description = candidate.get("description") or ""
        title_match = is_relevant_title(title)
        description_match = bool(evidence)

        # Informational pre-AI metadata signals (for auditing and Stage 1 inspection)
        candidate["title_match"] = bool(title_match)
        candidate["description_match"] = bool(description_match)
        candidate["pre_ai_classification"] = decision  # "strong_match" or "weak_match"
        candidate["pre_ai_relevance_signal"] = (
            "high" if (title_match and description_match)
            else ("medium" if (title_match or description_match) else "weak")
        )

        candidate["filter_categories"] = list(evidence.keys())
        candidate["filter_location_priority"] = priority["location_priority"]
        candidate["filter_experience_level"] = priority["experience"]

        candidates.append(candidate)

    # Backward compatibility: ensure 'ai_queue' counter reflects all accepted candidates
    stats["ai_queue"] = len(candidates)

    return candidates, stats
