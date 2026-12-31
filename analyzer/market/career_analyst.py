"""
AI Career & Application Strategy Analyst.

Analyzes aggregated empirical market intelligence across analyzed opportunities
against the candidate's verified background (from career_profile.yaml) to determine:
- Primary and secondary target career tracks with detailed rationales
- Comparative evaluation across canonical tracks (scores, shortlist conversion, gaps)
- Recommended application volume distribution
- High-ROI technical skills to prioritize
- Longitudinal tracking of strategy shifts (what changed since previous analysis)
- Methodological boundaries, sample size context, and analytical limitations
"""

import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Union

from analyzer.llm.openrouter_client import OpenRouterClient
from analyzer.profile_loader import load_career_profile
from database.application_repository import ApplicationRepository
from database.career_strategy_repository import CareerStrategyRepository
from database.market_intelligence_repository import MarketIntelligenceRepository

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "jobs.db"

CANONICAL_TRACKS = [
    "telecom_ai",
    "cybersecurity",
    "quality_engineering",
    "applied_ai",
    "embedded_iot",
]

TRACK_DISPLAY_NAMES = {
    "telecom_ai": "Telecom AI / Network Intelligence",
    "cybersecurity": "Cybersecurity / Network Security",
    "quality_engineering": "Quality Engineering & Automation",
    "applied_ai": "Applied AI & Data",
    "embedded_iot": "Embedded Systems & IoT",
}

CAREER_STRATEGY_SCHEMA = {
    "type": "object",
    "properties": {
        "recommendation": {
            "type": "object",
            "properties": {
                "primary_track": {
                    "type": "string",
                    "enum": CANONICAL_TRACKS,
                },
                "secondary_track": {
                    "type": "string",
                    "enum": CANONICAL_TRACKS,
                },
                "confidence": {
                    "type": "string",
                    "enum": ["high", "medium", "low"],
                },
                "primary_track_rationale": {"type": "string"},
                "secondary_track_rationale": {"type": "string"},
                "tracks_to_maintain": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "tracks_to_deprioritize": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "deprioritize_rationale": {"type": "string"},
            },
            "required": [
                "primary_track",
                "secondary_track",
                "confidence",
                "primary_track_rationale",
                "secondary_track_rationale",
                "tracks_to_maintain",
                "tracks_to_deprioritize",
                "deprioritize_rationale",
            ],
            "additionalProperties": False,
        },
        "track_comparison": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "track": {
                        "type": "string",
                        "enum": CANONICAL_TRACKS,
                    },
                    "display_name": {"type": "string"},
                    "market_opportunity": {"type": "string"},
                    "current_fit": {"type": "string"},
                    "avg_match_score": {"type": "number"},
                    "shortlist_rate": {"type": "string"},
                    "skill_gaps": {"type": "string"},
                    "transition_difficulty": {"type": "string"},
                    "strategic_recommendation": {"type": "string"},
                },
                "required": [
                    "track",
                    "display_name",
                    "market_opportunity",
                    "current_fit",
                    "avg_match_score",
                    "shortlist_rate",
                    "skill_gaps",
                    "transition_difficulty",
                    "strategic_recommendation",
                ],
                "additionalProperties": False,
            },
        },
        "application_strategy": {
            "type": "object",
            "properties": {
                "allocation": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "track": {
                                "type": "string",
                                "enum": CANONICAL_TRACKS,
                            },
                            "recommended_percentage": {"type": "integer"},
                            "focus": {"type": "string"},
                        },
                        "required": ["track", "recommended_percentage", "focus"],
                        "additionalProperties": False,
                    },
                },
                "guidance": {"type": "string"},
            },
            "required": ["allocation", "guidance"],
            "additionalProperties": False,
        },
        "skill_strategy": {
            "type": "object",
            "properties": {
                "highest_impact_skills": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "skill": {"type": "string"},
                            "market_demand": {"type": "string"},
                            "candidate_status": {"type": "string"},
                            "tracks_helped": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "strategic_value": {"type": "string"},
                            "why_it_matters": {"type": "string"},
                        },
                        "required": [
                            "skill",
                            "market_demand",
                            "candidate_status",
                            "tracks_helped",
                            "strategic_value",
                            "why_it_matters",
                        ],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["highest_impact_skills"],
            "additionalProperties": False,
        },
        "what_changed": {
            "type": "object",
            "properties": {
                "has_previous_analysis": {"type": "boolean"},
                "summary": {"type": "string"},
                "track_changes": {"type": "string"},
                "market_changes": {"type": "string"},
                "skill_priority_changes": {"type": "string"},
            },
            "required": [
                "has_previous_analysis",
                "summary",
                "track_changes",
                "market_changes",
                "skill_priority_changes",
            ],
            "additionalProperties": False,
        },
        "confidence_and_limitations": {
            "type": "object",
            "properties": {
                "confidence_level": {"type": "string", "enum": ["high", "medium", "low"]},
                "sample_size_notes": {"type": "string"},
                "limitations": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": ["confidence_level", "sample_size_notes", "limitations"],
            "additionalProperties": False,
        },
    },
    "required": [
        "recommendation",
        "track_comparison",
        "application_strategy",
        "skill_strategy",
        "what_changed",
        "confidence_and_limitations",
    ],
    "additionalProperties": False,
}


class AICareerAnalyst:
    """
    Layer 2 AI Career & Application Strategy Analyst.

    Connects empirical market intelligence aggregated from jobs.db with the verified
    candidate engineering background to produce high-level career positioning, track
    prioritization, application volume allocation, and high-ROI technical skill advice.
    """

    def __init__(
        self,
        db_path: Optional[Union[Path, str]] = None,
        client: Optional[OpenRouterClient] = None,
    ):
        self.db_path = Path(db_path or DEFAULT_DB_PATH)
        self._client = client
        self.strat_repo = CareerStrategyRepository(str(self.db_path))
        self.market_repo = MarketIntelligenceRepository(str(self.db_path))
        self.app_repo = ApplicationRepository(str(self.db_path))

    @property
    def client(self) -> OpenRouterClient:
        if self._client is None:
            self._client = OpenRouterClient()
        return self._client

    def compile_market_context(self) -> Dict[str, Any]:
        """
        Compiles deterministic market facts from SQLite tables:
        - Total analyzed roles count
        - Canonical track metrics (volume, conversion rate, match scores, top employers)
        - Top in-demand technologies overall
        - Top candidate skill gaps
        - Application pipeline status counts
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # 1. Total analyzed roles in candidate_job_analysis
        cursor.execute("SELECT COUNT(*) FROM candidate_job_analysis")
        total_analyzed = cursor.fetchone()[0]

        # 2. Track metrics
        cursor.execute(
            """
            SELECT
                c.primary_track,
                COUNT(c.job_id) as volume,
                SUM(CASE WHEN s3.decision = 'apply' THEN 1 ELSE 0 END) as shortlisted_to_apply,
                SUM(CASE WHEN s3.decision IN ('review', 'manual_review', 'needs_review') THEN 1 ELSE 0 END) as manual_review_count,
                AVG(c.match_score) as avg_match_score,
                AVG(c.technical_fit_score) as avg_technical_fit,
                AVG(c.career_growth_score) as avg_career_growth
            FROM candidate_job_analysis c
            LEFT JOIN job_stage3_analysis s3 ON c.job_id = s3.job_id
            WHERE c.primary_track IS NOT NULL
            GROUP BY c.primary_track
            """
        )
        track_rows = {r["primary_track"]: dict(r) for r in cursor.fetchall()}

        # Employers per track
        top_employers_by_track: Dict[str, List[str]] = {}
        for track in CANONICAL_TRACKS:
            cursor.execute(
                """
                SELECT j.company, COUNT(*) as cnt
                FROM candidate_job_analysis c
                JOIN jobs j ON c.job_id = j.id
                WHERE c.primary_track = ? AND j.company IS NOT NULL AND TRIM(j.company) != ''
                GROUP BY j.company
                ORDER BY cnt DESC
                LIMIT 4
                """,
                (track,),
            )
            top_employers_by_track[track] = [f"{r['company']} ({r['cnt']})" for r in cursor.fetchall()]

        conn.close()

        track_metrics = []
        for track in CANONICAL_TRACKS:
            row = track_rows.get(track, {})
            vol = row.get("volume", 0)
            share_pct = round((vol / total_analyzed) * 100, 1) if total_analyzed > 0 else 0.0
            shortlisted = row.get("shortlisted_to_apply", 0)
            conversion_pct = round((shortlisted / vol) * 100, 1) if vol > 0 else 0.0
            manual_reviews = row.get("manual_review_count", 0)

            avg_match = round(row.get("avg_match_score") or 0.0, 1)
            avg_tech = round(row.get("avg_technical_fit") or 0.0, 1)
            avg_growth = round(row.get("avg_career_growth") or 0.0, 1)

            track_metrics.append({
                "track": track,
                "display_name": TRACK_DISPLAY_NAMES.get(track, track.replace("_", " ").title()),
                "volume": vol,
                "share_of_analyzed_roles_pct": share_pct,
                "shortlisted_to_apply": shortlisted,
                "shortlist_conversion_rate_pct": conversion_pct,
                "manual_review_count": manual_reviews,
                "avg_match_score": avg_match,
                "avg_technical_fit": avg_tech,
                "avg_career_growth": avg_growth,
                "top_employers": top_employers_by_track.get(track, []),
            })

        # 3. Top skills and candidate gaps from MarketIntelligenceRepository
        try:
            top_skills = self.market_repo.get_top_market_skills(limit=15)
        except Exception:
            top_skills = []

        try:
            top_gaps = self.market_repo.get_top_candidate_gaps(limit=10, shortlisted_only=False)
        except Exception:
            top_gaps = []

        try:
            track_skill_breakdown = self.market_repo.get_track_skills_breakdown()
        except Exception:
            track_skill_breakdown = {}

        # 4. Application pipeline status
        try:
            pipeline_summary = self.app_repo.get_pipeline_summary()
            status_counts = self.app_repo.get_status_counts()
            application_pipeline = {
                "active_applications": pipeline_summary.get("all_active", 0),
                "applied": status_counts.get("applied", 0),
                "screening": status_counts.get("screening", 0),
                "interview": status_counts.get("interview", 0),
                "offered": status_counts.get("offered", 0),
                "rejected": status_counts.get("rejected", 0),
                "withdrawn": status_counts.get("withdrawn", 0),
                "action_queue_prepared": pipeline_summary.get("prepared", 0),
            }
        except Exception:
            application_pipeline = {}

        return {
            "total_analyzed_roles": total_analyzed,
            "track_metrics": track_metrics,
            "top_market_skills": top_skills,
            "top_candidate_gaps": top_gaps,
            "track_skill_breakdown": track_skill_breakdown,
            "application_pipeline": application_pipeline,
        }

    def build_analysis_prompt(
        self,
        candidate_profile: Dict[str, Any],
        market_context: Dict[str, Any],
        previous_strategy: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Builds the prompt instructing the AI Strategic Advisor to synthesize
        empirical market intelligence against the verified candidate profile.
        """
        # Profile summary
        profile_json = json.dumps(candidate_profile, indent=2, ensure_ascii=False)
        market_context_json = json.dumps(market_context, indent=2, ensure_ascii=False)

        prev_section = "None (This is the baseline initial strategic analysis)."
        if previous_strategy and previous_strategy.get("analysis"):
            prev_strat = previous_strategy["analysis"]
            prev_rec = prev_strat.get("recommendation", {})
            prev_section = json.dumps({
                "generated_at": previous_strategy.get("generated_at"),
                "primary_track": prev_rec.get("primary_track"),
                "secondary_track": prev_rec.get("secondary_track"),
                "confidence": prev_rec.get("confidence"),
                "allocation": prev_strat.get("application_strategy", {}).get("allocation"),
            }, indent=2)

        return f"""You are the AI Career & Application Strategy Analyst for an engineering job search pipeline.

Your objective is to provide a rigorous, empirical strategic evaluation comparing the candidate's verified background against market demand across European tech markets.

### CANDIDATE VERIFIED PROFILE (career_profile.yaml):
{profile_json}

### AGGREGATED EMPIRICAL MARKET CONTEXT (jobs.db facts across {market_context.get('total_analyzed_roles', 0)} analyzed roles):
{market_context_json}

### PREVIOUS STRATEGIC ANALYSIS (Baseline comparison):
{prev_section}

### ANALYTICAL INSTRUCTIONS:
1. CANONICAL TRACKS:
   Evaluate all 5 canonical tracks:
   - telecom_ai: "Telecom AI / Network Intelligence"
   - cybersecurity: "Cybersecurity / Network Security"
   - quality_engineering: "Quality Engineering & Automation"
   - applied_ai: "Applied AI & Data"
   - embedded_iot: "Embedded Systems & IoT"

2. RECOMMENDATION:
   - Identify the single highest-leverage `primary_track` for immediate conversion.
   - Identify a complementary `secondary_track` for parallel pursuit or strategic growth.
   - Assess confidence level ("high", "medium", "low").
   - State clear, data-driven rationales for primary and secondary selections.
   - List tracks to maintain opportunistically and tracks to deprioritize, with reasoning.

3. TRACK COMPARISON:
   - Provide a row for each of the 5 canonical tracks with exact keys matching the schema.
   - Compare market opportunity, candidate fit, average match score, shortlist conversion rate, skill gaps, transition difficulty, and strategic action.

4. APPLICATION STRATEGY:
   - Recommend volume allocation across tracks (percentages MUST sum exactly to 100).
   - Provide tactical application guidance (tailoring, timing, interview prep).

5. SKILL STRATEGY:
   - Select 4 to 6 highest-impact technical skills bridging verified background with employer demand.
   - Note market demand, candidate status, tracks helped, strategic value, and why it matters.

6. WHAT CHANGED (Historical Continuity):
   - If previous analysis exists, summarize shifts in recommendation, tracks, market demand, or skill priorities.
   - If this is the initial run, set has_previous_analysis=false and record baseline established.

7. CONFIDENCE & LIMITATIONS:
   - Explicitly cite the sample size ({market_context.get('total_analyzed_roles', 0)} roles).
   - Document methodological boundaries and limitations (e.g. pipeline stage, regional distribution).

Respond with valid JSON strictly conforming to the requested schema.
"""

    def generate_strategic_analysis(self, force: bool = True) -> Dict[str, Any]:
        """
        Executes the AI Career Strategy Analysis:
        1. Compiles empirical market context from SQLite.
        2. Loads canonical career_profile.yaml.
        3. Retrieves previous strategic analysis baseline.
        4. Invokes OpenRouter LLM via Stage 2 model pool.
        5. Validates structured JSON schema.
        6. Persists analysis into career_strategy_analysis table.
        7. Returns the saved analysis record dict.
        """
        market_context = self.compile_market_context()

        # Load profile
        try:
            profile = load_career_profile()
        except Exception:
            profile = {"version": "1.1", "name": "Candidate"}

        profile_version = str(profile.get("version", "1.1"))

        # Retrieve previous analysis for continuity
        previous_analysis = self.strat_repo.get_latest_analysis()

        # Build prompt
        prompt = self.build_analysis_prompt(
            candidate_profile=profile,
            market_context=market_context,
            previous_strategy=previous_analysis,
        )

        # Call LLM via OpenRouter Stage 2 client
        result, used_model = self.client.generate_json(
            prompt=prompt,
            schema=CAREER_STRATEGY_SCHEMA,
            schema_name="career_strategy_analysis",
            stage="stage2",
        )

        # Basic integrity check
        if not isinstance(result, dict) or "recommendation" not in result:
            raise ValueError("LLM returned invalid career strategy structure.")

        # Persist to database
        row_id = self.strat_repo.save_analysis(
            analysis_data=result,
            model=used_model,
            market_context=market_context,
            profile_version=profile_version,
            status="completed",
        )

        saved = self.strat_repo.get_analysis_by_id(row_id)
        if not saved:
            raise RuntimeError(f"Failed to retrieve persisted analysis #{row_id}")

        return saved

    def close(self):
        """Closes all underlying repository connections."""
        self.strat_repo.close()
        self.market_repo.close()
        self.app_repo.close()
