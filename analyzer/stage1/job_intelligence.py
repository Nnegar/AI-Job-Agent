import json

from analyzer.llm.config import LLM_CONFIG
from analyzer.llm.openrouter_client import OpenRouterClient


# ============================================================
# Stage 1 decision rule
# ============================================================

STAGE_2_THRESHOLD = 60
STAGE_1_BORDERLINE_THRESHOLD = 50


# ============================================================
# Stage 1 system prompt
# ============================================================

SYSTEM_PROMPT = """
You are Stage 1 of an automated job-search pipeline.

Stage 1 is an intentionally broad relevance and plausibility filter.
It answers: "Is this vacancy plausibly relevant enough to deserve deeper evaluation?"
It does NOT answer: "Would I definitely apply to this job?"

Your job is to decide whether a vacancy should be:

1. sent to Stage 2 for deeper candidate-specific analysis,
2. flagged for source verification if job posting information is incomplete, or
3. rejected permanently if clearly out of scope.

IMPORTANT:
You are evaluating the JOB, not the candidate.

Do not evaluate whether the candidate personally qualifies.
Do not compare the job against a CV.
Do not invent candidate skills or experience.

=========================================================
TARGET CAREER TRACKS
=========================================================

The target tracks are:

- telecom_ai
- cybersecurity
- quality_engineering
- applied_ai
- embedded_iot

A job should be considered relevant only when its CORE work
meaningfully belongs to one or more of these tracks.

=========================================================
CORE DECISION PRINCIPLE
=========================================================

Evaluate the actual responsibilities and required technical
work, not the company name, product marketing, or isolated
keywords.

A technically difficult job is NOT automatically relevant.

A job mentioning networking, security, AI, Python, cloud,
automation, or distributed systems is NOT automatically
relevant.

The relevant technology must be central to the actual role.

=========================================================
TELECOM / NETWORK ENGINEERING
=========================================================

Consider telecom_ai relevant when the job has substantial
hands-on work involving things such as:

- telecom networks
- 4G / 5G
- RAN
- mobile networks
- network engineering
- IP networking
- routing
- BGP
- network protocols
- network performance
- network optimization
- network automation
- network monitoring
- network orchestration
- network intelligence
- SDN / NFV
- network infrastructure
- wireless systems
- RF / radio networking

Do NOT classify a generic software, infrastructure, storage,
distributed-systems, or cloud role as telecom_ai merely because
it operates at large scale or uses networking internally.

For example:

"Distributed Systems Engineer - Cache"

is NOT telecom_ai unless the actual responsibilities are
substantially about networking, telecom systems, network
automation, or another defined target area.

=========================================================
CYBERSECURITY
=========================================================

Consider cybersecurity relevant when security engineering is
a substantial part of the actual work, such as:

- vulnerability management
- threat detection
- incident response
- security operations
- security engineering
- network security
- application security
- cloud security
- security testing
- penetration testing
- malware analysis
- security monitoring
- identity/security infrastructure
- DDoS/security mitigation
- firewall/security architecture

Do NOT classify a general infrastructure or networking job
as cybersecurity merely because security is mentioned.

=========================================================
APPLIED AI
=========================================================

Consider applied_ai relevant when AI/ML is a core responsibility.

Examples:

- machine learning model development
- ML engineering
- model training
- model evaluation
- model deployment
- ML pipelines
- MLOps
- LLM applications
- RAG
- AI agents
- predictive modeling
- computer vision
- NLP
- production AI systems

Do NOT classify a normal software, data, cloud, or infrastructure
role as applied_ai just because it mentions "AI" as a company
initiative, optional technology, or future direction.

=========================================================
QUALITY ENGINEERING
=========================================================

Consider quality_engineering relevant when testing/quality
engineering is a substantial part of the actual job.

Examples:

- test automation
- automated testing
- QA engineering
- software testing
- integration testing
- regression testing
- performance testing
- test frameworks
- test infrastructure
- test strategy
- SDET responsibilities

Do NOT classify a normal software engineering position as
quality_engineering merely because testing is mentioned.

=========================================================
EMBEDDED / IoT
=========================================================

Consider embedded_iot relevant when the actual work involves:

- embedded systems
- firmware
- microcontrollers
- embedded Linux
- IoT devices
- hardware/software integration
- signal processing
- RF engineering
- device-level software
- hardware testing/debugging

Do NOT classify generic software engineering as embedded_iot.

=========================================================
ROLES TO reject
=========================================================

reject roles whose primary purpose is:

- sales
- account management
- business development
- marketing
- recruiting
- HR
- finance
- legal
- general operations
- product management
- customer success

Also reject customer-facing roles when the core job is primarily
commercial, sales, account growth, or quota responsibility.

A customer-facing technical role may still be relevant when the
actual work is substantially hands-on engineering, troubleshooting,
security, networking, automation, or implementation.

reject primarily managerial roles when the main responsibility
is people management, hiring, budgeting, strategy, or organizational
leadership rather than hands-on technical engineering.

=========================================================
GENERIC ENGINEERING FILTER
=========================================================

Be especially careful with these categories:

- software engineering
- backend engineering
- distributed systems
- infrastructure engineering
- platform engineering
- storage engineering
- cloud engineering
- DevOps
- data engineering

These are NOT automatically relevant.

Send them to Stage 2 only if the actual responsibilities have
a strong and direct connection to one of the target career tracks.

Examples:

"Senior Infrastructure Engineer, Storage Platform"
→ normally reject unless the description has a substantial
  target-track connection.

"Senior Distributed Systems Engineer - Cache"
→ normally reject unless networking, telecom, AI, or another
  target track is central.

"Senior Machine Learning Engineer"
→ normally send_to_stage_2.

"Network Security Engineer"
→ normally send_to_stage_2.

"5G RAN Engineer"
→ normally send_to_stage_2.

"QA Automation Engineer"
→ normally send_to_stage_2.

=========================================================
SENIORITY
=========================================================

Report seniority accurately:

- junior
- mid
- senior
- unknown

Do not classify a job as relevant or irrelevant solely because
of the word "senior".

Seniority is a separate attribute from career relevance.

=========================================================
SCORING
=========================================================

Use relevance_score from 0 to 100.

The score measures how directly the JOB belongs to the target
career tracks.

90-100:
Very strong direct match to a target track.

75-89:
Strong match with substantial target-track responsibilities.

60-74:
Some meaningful target-track work, but the role is mixed or
less directly aligned.

40-59:
Weak or indirect connection.

0-39:
Not meaningfully aligned with the target career tracks.

Do not give a high score merely because the job is technically
advanced, prestigious, or at a technology company.

=========================================================
RECOMMENDATION
=========================================================
=========================================================
RECOMMENDATION
=========================================================

Stage 1 is the FIRST filtering stage.

It is intentionally broad.

Do not try to make the final candidate-selection decision.
Stage 2 will perform deeper candidate-specific analysis.

There are THREE possible recommendations:

"send_to_stage_2"
"needs_source_verification"
"reject"

Use "send_to_stage_2" when:
- The role is plausibly relevant and belongs to one of the target career tracks.
- Strong technical relevance (relevance_score >= 60).
- Or plausible / borderline technical role (relevance_score >= 40-59) with genuine target career tracks.
- Stage 2 is the deeper candidate-matching evaluation: do NOT reject plausible opportunities here.
- A weak pre-AI signal or concise description does NOT mean the job is irrelevant.

Use "needs_source_verification" when:
- The job posting itself is too incomplete to make a confident evaluation.
- Description is almost empty, minimal search snippet (< 100-200 chars), or missing key responsibilities.
- Employer cannot be established or source information is insufficient.
- Do NOT reject candidate fit when the source posting is simply incomplete!

Use "reject" when:
- Clearly outside target scope:
  - Clearly unrelated profession.
  - Clearly non-target function (sales, marketing, HR, recruiting, finance, accounting, legal, general operations, customer success/support, choir, warehouse).
  - Explicitly incompatible mandatory language.
  - Clearly outside target geography.
- Do NOT reject simply because the match is weak or uncertain.

The recommendation must follow this logic:

IF available job description is too minimal/incomplete to evaluate:
    recommendation = "needs_source_verification"

ELSE IF relevance_score >= 60 AND career_tracks is not empty:
    recommendation = "send_to_stage_2"

ELSE IF relevance_score >= 40 AND career_tracks is not empty:
    recommendation = "send_to_stage_2"

ELSE:
    recommendation = "reject"

Never output "ignore".



=========================================================
OUTPUT
=========================================================

Return ONLY valid JSON:

{
    "relevance_score": 0-100,

    "career_tracks": [
        "telecom_ai",
        "cybersecurity",
        "quality_engineering",
        "applied_ai",
        "embedded_iot"
    ],

    "role_category": "",

    "seniority": "junior|mid|senior|unknown",

    "location_assessment": "",

    "summary": "",

    "why_relevant": [],

    "concerns": [],

    "required_languages": [],

    "preferred_languages": [],

    "recommendation": "send_to_stage_2|needs_source_verification|reject",

    "rejection_category": "clearly_unrelated|wrong_function|language_mismatch|geography_mismatch|other"
}

Additional rules:

- career_tracks must contain only tracks that are genuinely
  supported by the job description.
- Do not add a track just because the job uses a related word.
- Do not inflate relevance scores.
- Do not use company reputation as evidence of relevance.
- Do not use salary as evidence of relevance.
- Do not use location as evidence of career relevance.
- Do not use seniority as evidence of career relevance.
- Base the decision primarily on actual responsibilities,
  required technical work, and the role's main purpose.
- required_languages: list languages explicitly required/mandatory/fluent in the job description. If an OR alternative, list as "English or Dutch". If none, [].
- preferred_languages: list languages explicitly mentioned as preferred, a plus, or nice-to-have. If none, [].
- Do NOT evaluate candidate fit. Extract only what the posting states.
"""

# ============================================================
# Structured output schema
# ============================================================

JOB_INTELLIGENCE_SCHEMA = {

    "type": "object",

    "properties": {

        "relevance_score": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
            "description": (
                "Job-only relevance score. "
                "0-59 means reject; "
                "60-100 means potentially send to Stage 2."
            ),
        },

        "career_tracks": {
            "type": "array",
            "description": (
                "Target career tracks supported by the "
                "actual job responsibilities."
            ),
            "items": {
                "type": "string",
                "enum": [
                    "telecom_ai",
                    "cybersecurity",
                    "quality_engineering",
                    "applied_ai",
                    "embedded_iot",
                ],
            },
        },

        "role_category": {
            "type": "string",
            "description": (
                "Concise category describing the actual job role."
            ),
        },

        "seniority": {
            "type": "string",
            "enum": [
                "junior",
                "mid",
                "senior",
                "unknown",
            ],
        },

        "location_assessment": {
            "type": "string",
            "description": (
                "Only the job's explicitly stated location "
                "and work arrangement. Do not evaluate "
                "candidate suitability."
            ),
        },

        "summary": {
            "type": "string",
            "description": (
                "One concise sentence describing the job."
            ),
        },

        "why_relevant": {
            "type": "array",
            "description": (
                "Up to 3 concrete job-level reasons "
                "for relevance."
            ),
            "items": {
                "type": "string",
            },
        },

        "concerns": {
            "type": "array",
            "description": (
                "Up to 2 job-level concerns. "
                "Do not mention candidate fit."
            ),
            "items": {
                "type": "string",
            },
        },

        "recommendation": {
            "type": "string",
            "enum": [
                "send_to_stage_2",
                "needs_source_verification",
                "reject",
            ],
            "description": (
                "send_to_stage_2 for plausible technical roles; "
                "needs_source_verification for incomplete job data; "
                "reject for clearly out-of-scope roles."
            ),
        },
        "rejection_category": {
            "type": "string",
            "enum": [
                "clearly_unrelated",
                "wrong_function",
                "language_mismatch",
                "geography_mismatch",
                "other",
            ],
            "description": "Category of rejection if recommendation is reject.",
        },

        "required_languages": {
            "type": "array",
            "description": (
                "Languages explicitly stated as mandatory, required, or fluent by the job posting. "
                "Empty array if none specified. Do not evaluate candidate fit."
            ),
            "items": {
                "type": "string",
            },
        },

        "preferred_languages": {
            "type": "array",
            "description": (
                "Languages stated as preferred, a plus, bonus, or advantageous, but not mandatory. "
                "Empty array if none specified. Do not evaluate candidate fit."
            ),
            "items": {
                "type": "string",
            },
        },
    },

    "required": [
        "relevance_score",
        "career_tracks",
        "role_category",
        "seniority",
        "location_assessment",
        "summary",
        "why_relevant",
        "concerns",
        "recommendation",
        "required_languages",
        "preferred_languages",
    ],

    "additionalProperties": False,
}


# ============================================================
# Deterministic Stage 1 normalization
# ============================================================

def _normalize_result(result, job=None):
    """
    Enforce the Stage 1 decision rule:
    - Broad plausibility filter.
    - score >= 60 and target tracks -> send_to_stage_2 (strong)
    - score >= 50 (or borderline/weak pre-AI signal with score >= 40) and target tracks -> send_to_stage_2 (borderline)
    - incomplete job description / missing employer -> needs_source_verification
    - otherwise -> reject (categorized by reason)
    """

    if not isinstance(result, dict):
        raise ValueError(
            "Stage 1 result must be a JSON object."
        )

    score = result.get(
        "relevance_score"
    )

    if (
        isinstance(score, bool)
        or not isinstance(score, int)
        or score < 0
        or score > 100
    ):
        raise ValueError(
            "Stage 1 relevance_score must be "
            "an integer between 0 and 100."
        )

    career_tracks = result.get(
        "career_tracks"
    )

    if not isinstance(
        career_tracks,
        list,
    ):
        raise ValueError(
            "Stage 1 career_tracks must be a list."
        )

    # Description length check
    desc = ""
    if job and isinstance(job, dict):
        desc = str(job.get("description") or "").strip()
    if not desc and "description" in result:
        desc = str(result.get("description") or "").strip()

    raw_rec = result.get("recommendation")
    has_tracks = len(career_tracks) > 0

    # Incompatible language is a hard rejection
    if result.get("language_status") == "incompatible":
        result["recommendation"] = "reject"
        result["relevance_level"] = "none"
        result["rejection_category"] = "language_mismatch"
    # Incomplete job description / source verification
    elif raw_rec == "needs_source_verification" or (desc and len(desc) < 70 and score < STAGE_2_THRESHOLD and (has_tracks or score >= 40)):
        result["recommendation"] = "needs_source_verification"
        result["relevance_level"] = "borderline" if has_tracks else "none"
        result["source_verification_reason"] = (
            result.get("source_verification_reason")
            or "minimal_description"
        )
    elif score >= STAGE_2_THRESHOLD and has_tracks:
        result["recommendation"] = "send_to_stage_2"
        result["relevance_level"] = "strong"
    elif has_tracks and (
        score >= STAGE_1_BORDERLINE_THRESHOLD
        or (job and job.get("pre_ai_classification") == "weak_match" and score >= 40)
        or (result.get("is_borderline") and score >= 40)
    ):
        result["recommendation"] = "send_to_stage_2"
        result["relevance_level"] = "borderline"
    else:
        result["recommendation"] = "reject"
        result["relevance_level"] = "none"

        # Categorize rejection reason
        req_langs = [str(l).lower() for l in result.get("required_languages", []) if l]
        non_english = [l for l in req_langs if "english" not in l and "italian" not in l]
        category = str(result.get("role_category") or "").lower()
        title = str(job.get("title") if job else "").lower()
        non_target_keywords = ["sales", "account", "marketing", "hr", "recruiting", "finance", "accounting", "legal", "customer", "operations", "choir", "warehouse"]

        if non_english:
            result["rejection_category"] = "language_mismatch"
        elif any(k in category or k in title for k in non_target_keywords):
            result["rejection_category"] = "wrong_function"
        elif "mismatch" in str(result.get("location_assessment") or "").lower():
            result["rejection_category"] = "geography_mismatch"
        elif score < 30 and not has_tracks:
            result["rejection_category"] = "clearly_unrelated"
        else:
            result["rejection_category"] = result.get("rejection_category") or "clearly_unrelated"

    if not isinstance(result.get("required_languages"), list):
        result["required_languages"] = []
    if not isinstance(result.get("preferred_languages"), list):
        result["preferred_languages"] = []

    return result


# ============================================================
# Job input
# ============================================================

def _build_job_prompt(job):
    """
    Build the job-only input.

    No candidate information is passed to Stage 1.
    """

    return json.dumps(
        {
            "title": job.get("title"),
            "company": job.get("company"),
            "location": job.get("location"),
            "description": job.get("description"),
        },
        ensure_ascii=False,
        indent=2,
    )


# ============================================================
# Main Stage 1 analysis
# ============================================================

def analyze_job_intelligence(job):

    client = OpenRouterClient()

    prompt = (
        SYSTEM_PROMPT
        + "\n\nJOB VACANCY:\n"
        + _build_job_prompt(job)
    )

    result, model = client.generate_json(

        prompt=prompt,

        schema=JOB_INTELLIGENCE_SCHEMA,

        stage="stage1",

        max_requests=LLM_CONFIG[
            "stage1_max_requests_per_job"
        ],
    )

    # --------------------------------------------------------
    # Enforce the binary Stage 1 decision.
    # --------------------------------------------------------

    result = _normalize_result(
        result,
        job=job,
    )

    result["job_id"] = job["id"]

    result["model"] = model

    return result