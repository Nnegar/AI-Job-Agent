"""
Stage 2 Candidate Analysis Module.

Evaluates fit between the candidate's actual career profile and a job listing.
"""

from pathlib import Path
from typing import Any, Dict, Optional
import yaml

from analyzer.llm.openrouter_client import OpenRouterClient
from analyzer.prompts.stage2_candidate_analysis_prompt import build_stage2_prompt
from analyzer.stage2.schema import STAGE2_ANALYSIS_SCHEMA, normalize_stage2_result

from analyzer.paths import CAREER_PROFILE_PATH


def load_career_profile() -> Dict[str, Any]:
    with open(CAREER_PROFILE_PATH, "r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict):
        raise ValueError("Invalid career profile YAML format.")
    return data


def format_candidate_summary(profile: Dict[str, Any]) -> str:
    """
    Format a factual, concise profile summary from career_profile.yaml.
    Omits personal private stories (which belong only to cover letters).
    """
    import json
    from analyzer.candidate_profile import build_candidate_profile
    bundle=build_candidate_profile(profile)
    return json.dumps({"candidate_evidence":bundle,"target_roles":profile.get("target_roles",{}),
        "career_objective":profile.get("career_objective",{}),"qualification_policy":profile.get("qualification_policy",{})},ensure_ascii=False)



def analyze_candidate_job(
    job: Dict[str, Any],
    stage1_analysis: Optional[Dict[str, Any]] = None,
    career_profile: Optional[Dict[str, Any]] = None,
    client: Optional[OpenRouterClient] = None,
) -> Dict[str, Any]:
    """
    Run Stage 2 candidate-to-job fit analysis.

    Args:
        job: Dictionary containing job fields (id, title, company, location, description).
        stage1_analysis: Dictionary containing Stage 1 analysis fields.
        career_profile: Optional pre-loaded career profile dict.
        client: Optional OpenRouterClient instance.

    Returns:
        Validated dictionary containing Stage 2 fit scores, category assessments,
        strengths, skill gaps, concerns, reasoning, and model metadata.
    """
    # If caller passed (job, career_profile) positionally:
    if stage1_analysis is not None and "relevance_score" not in stage1_analysis and ("professional_summary" in stage1_analysis or "core_skills" in stage1_analysis):
        career_profile = stage1_analysis
        stage1_analysis = job
    elif stage1_analysis is None:
        stage1_analysis = job

    if career_profile is None:
        career_profile = load_career_profile()

    if client is None:
        client = OpenRouterClient()

    candidate_summary = format_candidate_summary(career_profile)

    prompt = build_stage2_prompt(
        job=job,
        stage1_analysis=stage1_analysis,
        career_profile_summary=candidate_summary,
    )

    result, model_name = client.generate_json(
        prompt=prompt,
        schema=STAGE2_ANALYSIS_SCHEMA,
        schema_name="candidate_job_analysis",
        stage="stage2",
    )

    normalized = normalize_stage2_result(result)
    normalized["job_id"] = job["id"]
    normalized["model"] = model_name
    from analyzer.candidate_profile import build_candidate_profile
    normalized['analysis_profile_fingerprint']=build_candidate_profile(career_profile)['fingerprint']
    from analyzer.qualification.engine import vacancy_fingerprint
    normalized['analysis_vacancy_fingerprint']=vacancy_fingerprint(job.get('verification',{}))

    return normalized
