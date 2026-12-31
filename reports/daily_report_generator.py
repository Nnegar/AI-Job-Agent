#!/usr/bin/env python3
"""
Daily Digest and Interactive Report Generator.
Generates:
1. reports/daily_digest_YYYY-MM-DD.html (Complete 4-tab interactive dashboard: Action Queue, Application Pipeline Tracker with Details Modal, Job Database Archive, Market Intelligence)
2. reports/daily_digest_YYYY-MM-DD.md (Clean markdown digest report)
3. reports/latest_report.html (Symlink/copy for convenient local opening)
"""

import datetime
import html
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analyzer.market.gap_classifier import classify_gaps
from analyzer.market.market_analyzer import MarketAnalyzer
from analyzer.profile_loader import get_candidate_name
from database.application_repository import ApplicationRepository, normalize_status
from database.career_strategy_repository import CareerStrategyRepository

DB_PATH = PROJECT_ROOT / "database" / "jobs.db"
REPORTS_DIR = PROJECT_ROOT / "reports"
TEMPLATES_DIR = PROJECT_ROOT / "reports" / "templates"

TRACK_DISPLAY_NAMES = {
    "telecom_ai": "Telecom AI / Network Intelligence",
    "cybersecurity": "Cybersecurity / Network Security",
    "quality_engineering": "Quality Engineering & Automation",
    "applied_ai": "Applied AI & Data",
    "embedded_iot": "Embedded Systems & IoT",
}


def format_freshness(
    posted_at: Optional[str],
    collected_at: Optional[str] = None,
    ref_date: Optional[datetime.date] = None,
) -> Dict[str, str]:
    """
    Computes a human-readable freshness badge based on posting date.
    Returns: {"badge": str, "label": str, "class": str}
    """
    if ref_date is None:
        ref_date = datetime.date.today()

    date_to_use = None
    if posted_at:
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", posted_at)
        if m:
            try:
                date_to_use = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass

        if not date_to_use:
            text = posted_at.lower()
            if "today" in text or "just" in text or "hour" in text:
                return {"badge": "🟢 Today", "label": "Today", "class": "fresh-today"}
            if "yesterday" in text:
                return {"badge": "🟢 1d ago", "label": "1d ago", "class": "fresh-recent"}
            m_days = re.search(r"(\d+)\s*(?:d|day|days)", text)
            if m_days:
                days = int(m_days.group(1))
                if days <= 3:
                    return {"badge": f"🟢 {days}d ago", "label": f"{days}d ago", "class": "fresh-recent"}
                elif days <= 7:
                    return {"badge": f"🔵 {days}d ago", "label": f"{days}d ago", "class": "fresh-week"}
                elif days <= 14:
                    return {"badge": f"🟡 {days}d ago", "label": f"{days}d ago", "class": "fresh-two-weeks"}
                else:
                    return {"badge": f"⚪ {days}d ago", "label": f"{days}d ago", "class": "fresh-older"}

    if not date_to_use and collected_at:
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", collected_at)
        if m:
            try:
                date_to_use = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass

    if date_to_use:
        diff = (ref_date - date_to_use).days
        if diff <= 0:
            return {"badge": "🟢 Today", "label": "Today", "class": "fresh-today"}
        elif diff == 1:
            return {"badge": "🟢 1d ago", "label": "1d ago", "class": "fresh-recent"}
        elif diff <= 3:
            return {"badge": f"🟢 {diff}d ago", "label": f"{diff}d ago", "class": "fresh-recent"}
        elif diff <= 7:
            return {"badge": f"🔵 {diff}d ago", "label": f"{diff}d ago", "class": "fresh-week"}
        elif diff <= 14:
            return {"badge": f"🟡 {diff}d ago", "label": f"{diff}d ago", "class": "fresh-two-weeks"}
        else:
            return {"badge": f"⚪ {diff}d ago", "label": f"{diff}d ago", "class": "fresh-older"}

    return {"badge": "🟢 Recent", "label": "Recent", "class": "fresh-recent"}


def get_pipeline_statistics(conn: sqlite3.Connection) -> Dict[str, Any]:
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM jobs")
    total_jobs = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM job_ai_analysis")
    stage1_total = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM job_ai_analysis WHERE recommendation = 'send_to_stage_2' AND relevance_score >= 60")
    stage1_passed = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM candidate_job_analysis")
    stage2_total = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM job_stage3_analysis WHERE decision = 'apply'")
    shortlist_total = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM cover_letter_drafts")
    drafts_total = cursor.fetchone()[0]

    cursor.execute("SELECT status, COUNT(*) FROM applications GROUP BY status")
    raw_statuses = dict(cursor.fetchall())
    app_statuses: Dict[str, int] = {}
    for st, count in raw_statuses.items():
        norm = normalize_status(st)
        app_statuses[norm] = app_statuses.get(norm, 0) + count

    return {
        "total_jobs": total_jobs,
        "stage1_total": stage1_total,
        "stage1_passed": stage1_passed,
        "stage2_total": stage2_total,
        "shortlist_total": shortlist_total,
        "drafts_total": drafts_total,
        "app_statuses": app_statuses,
    }


def get_actionable_jobs(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """
    Returns only jobs requiring candidate action (status is NULL or 'prepared').
    """
    app_repo = ApplicationRepository(conn.execute("PRAGMA database_list").fetchone()[2])
    rows = app_repo.get_action_queue()
    app_repo.close()

    for r in rows:
        try:
            r["strengths_list"] = json.loads(r["strengths"]) if r.get("strengths") else []
        except Exception:
            r["strengths_list"] = []

        try:
            raw_gaps = json.loads(r["skill_gaps"]) if r.get("skill_gaps") else []
        except Exception:
            raw_gaps = []

        r["skill_gaps_classified"] = classify_gaps(raw_gaps)
        r["freshness"] = format_freshness(r.get("posted_at"), r.get("collected_at"))

    return rows


def get_pipeline_jobs(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """
    Returns ONLY jobs active in the application tracker (applied, screening, interview, offered, rejected, withdrawn).
    """
    app_repo = ApplicationRepository(conn.execute("PRAGMA database_list").fetchone()[2])
    rows = app_repo.get_pipeline_jobs()
    app_repo.close()

    for r in rows:
        try:
            r["strengths_list"] = json.loads(r["strengths"]) if r.get("strengths") else []
        except Exception:
            r["strengths_list"] = []

        try:
            raw_gaps = json.loads(r["skill_gaps"]) if r.get("skill_gaps") else []
        except Exception:
            raw_gaps = []

        r["skill_gaps_classified"] = classify_gaps(raw_gaps)
        r["freshness"] = format_freshness(r.get("posted_at"), r.get("collected_at"))

    return rows


def get_all_database_jobs(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """
    Returns full database inventory for Tab 3 (Job Database Archive).
    """
    app_repo = ApplicationRepository(conn.execute("PRAGMA database_list").fetchone()[2])
    result = app_repo.get_database_jobs(limit=10000)
    app_repo.close()

    for r in result["items"]:
        r["freshness"] = format_freshness(r.get("posted_at"), r.get("collected_at"))

    return result["items"]


def generate_markdown_report(
    date_str: str,
    stats: Dict[str, Any],
    action_jobs: List[Dict[str, Any]],
    pipeline_jobs: List[Dict[str, Any]],
    pipeline_summary: Dict[str, int],
    market: Dict[str, Any],
    latest_strategy: Optional[Dict[str, Any]] = None,
) -> str:
    lines = []
    lines.append(f"# AI Job Agent — Daily Intelligence Report ({date_str})\n")
    lines.append("## 1. Application Pipeline Summary\n")
    lines.append(f"- **Action Queue (Prepared)**: **{len(action_jobs)} jobs awaiting application**")
    lines.append(f"- **Active Pipeline**: {pipeline_summary.get('all_active', 0)} Active | "
                 f"{pipeline_summary.get('applied', 0)} Applied | "
                 f"{pipeline_summary.get('screening', 0)} Screening | "
                 f"{pipeline_summary.get('interview', 0)} Interview | "
                 f"{pipeline_summary.get('offered', 0)} Offers | "
                 f"{pipeline_summary.get('rejected', 0)} Rejected | "
                 f"{pipeline_summary.get('withdrawn', 0)} Withdrawn")
    lines.append(f"- **Total Ingested Database**: {stats['total_jobs']} European opportunities\n")

    lines.append("## Layer 2: AI Career & Application Strategy Analysis\n")
    if latest_strategy and latest_strategy.get("analysis"):
        strat = latest_strategy["analysis"]
        rec = strat.get("recommendation", {})
        alloc = strat.get("application_strategy", {}).get("allocation", [])
        alloc_str = ", ".join(f"{TRACK_DISPLAY_NAMES.get(a.get('track', ''), a.get('track', ''))}: {a.get('recommended_percentage', 0)}%" for a in alloc)
        pri_track = TRACK_DISPLAY_NAMES.get(rec.get("primary_track", ""), rec.get("primary_track", ""))
        sec_track = TRACK_DISPLAY_NAMES.get(rec.get("secondary_track", ""), rec.get("secondary_track", "")) if rec.get("secondary_track") else "None"
        lines.append(f"- **Primary Focus Track**: **{pri_track}** ({rec.get('confidence', 'medium').upper()} confidence)")
        lines.append(f"- **Primary Rationale**: {rec.get('primary_track_rationale', '')}")
        lines.append(f"- **Secondary Focus Track**: {sec_track} ({rec.get('secondary_track_rationale', '')})")
        if alloc_str:
            lines.append(f"- **Recommended Application Allocation**: {alloc_str}")
        lines.append(f"- **Tracks to Maintain**: {', '.join(TRACK_DISPLAY_NAMES.get(t, t) for t in rec.get('tracks_to_maintain', []))}")
        lines.append(f"- **Tracks to Deprioritize**: {', '.join(TRACK_DISPLAY_NAMES.get(t, t) for t in rec.get('tracks_to_deprioritize', []))}\n")
    else:
        lines.append("- *No AI Career Strategy Analysis generated yet. Use the dashboard to evaluate current market facts against your profile.*\n")

    lines.append("## 2. Action Queue — Top Applications Ready to Submit\n")
    lines.append("| ID | Company | Role & Location | Freshness | Priority | Match | CV Variant | Action |")
    lines.append("|:---:|:---|:---|:---:|:---:|:---:|:---|:---|")

    for j in action_jobs:
        prio = j["priority"].upper()
        cv = j.get("recommended_cv") or "N/A"
        fresh = j["freshness"]["badge"]
        url = j.get("url", "#")
        lines.append(
            f"| **{j['id']}** | **{j['company']}** | [{j['title']}]({url})<br>*{j['location']}* | "
            f"`{fresh}` | **{prio}** | {j['final_score']:.1f}% | `{cv}` | [Apply ↗]({url}) |"
        )

    if pipeline_jobs:
        lines.append("\n## 3. Active Application Tracker\n")
        lines.append("| ID | Company | Role | Stage | Applied Date | CV Used |")
        lines.append("|:---:|:---|:---|:---:|:---:|:---|")
        for pj in pipeline_jobs:
            lines.append(
                f"| **{pj['id']}** | **{pj['company']}** | {pj['title']} | "
                f"`{pj['app_status'].upper()}` | {pj.get('applied_date') or 'N/A'} | `{pj.get('recommended_cv', 'N/A')}` |"
            )

    lines.append("\n## 4. Skill Demand in Indexed Jobs\n")
    lines.append("| Skill | Category | Jobs | Demand | Flagged as gap |")
    lines.append("|:---|:---|:---:|:---:|:---:|")
    for s in market.get("skill_demand", []):
        lines.append(f"| **{s['skill']}** | {s['category']} | {s['job_count']} | {s['demand_pct']}% | {s['gap_pct']}% |")

    lines.append("\n## 5. High-ROI Skills to Add to Your Profile\n")
    for g in market.get("high_roi_skills_to_learn", []):
        lines.append(f"### • **{g['skill']}** ({g['category']})")
        lines.append(f"- **Required in**: {g['shortlist_mentions']} shortlisted roles (e.g., {', '.join(g['companies'])})")
        lines.append(f"- **Actionable Project**: {g['action_recommendation']}\n")

    return "\n".join(lines)


def build_career_strategy_html(latest_strategy: Optional[Dict[str, Any]], total_roles: Optional[int] = None) -> str:
    roles_display = f"{total_roles} analyzed roles" if (total_roles is not None and total_roles > 0) else "the analyzed roles"
    if not latest_strategy or not latest_strategy.get("analysis"):
        return f"""
        <div class="strategy-empty-container">
            <div class="strategy-empty-card">
                <div style="font-size: 36px; margin-bottom: 12px;">🧠</div>
                <h3 style="font-size: 18px; font-weight: 700; color: var(--text-primary); margin-bottom: 8px;">
                    AI Career & Application Strategy Analyst
                </h3>
                <span class="badge-confidence conf-medium" style="display: inline-block; margin-bottom: 14px;">
                    LAYER 2 • STRATEGIC ADVISOR
                </span>
                <p style="font-size: 13px; color: var(--text-secondary); line-height: 1.6; max-width: 620px; margin: 0 auto 20px auto;">
                    No strategic analysis has been generated yet. Layer 2 connects {roles_display} across 5 canonical tracks with your verified engineering background (<code>career_profile.yaml</code>) to determine your primary focus tracks, calculate recommended application volume allocation, and prioritize high-ROI technical skills.
                </p>
                <div style="display: flex; justify-content: center; gap: 12px;">
                    <button id="btn-refresh-strategy" class="btn-refresh-strategy" onclick="refreshCareerStrategy()">
                        ✨ Run Initial AI Strategic Analysis
                    </button>
                </div>
            </div>
        </div>
        """

    strat = latest_strategy["analysis"]
    rec = strat.get("recommendation", {})
    track_comp = strat.get("track_comparison", [])
    app_strat = strat.get("application_strategy", {})
    skill_strat = strat.get("skill_strategy", {})
    what_changed = strat.get("what_changed", {})
    conf_limits = strat.get("confidence_and_limitations", {})

    strat_id = latest_strategy.get("id", 1)
    gen_at = latest_strategy.get("generated_at", "")
    try:
        gen_dt = datetime.datetime.fromisoformat(gen_at.replace("Z", "+00:00"))
        gen_display = gen_dt.strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        gen_display = gen_at[:16] if gen_at else "Recent"
    model_name = latest_strategy.get("model", "openai/gpt-4.1-mini")
    prof_ver = latest_strategy.get("profile_version", "1.1")

    primary_track = rec.get("primary_track", "unspecified")
    primary_name = TRACK_DISPLAY_NAMES.get(primary_track, primary_track.replace("_", " ").title())
    conf_level = rec.get("confidence", "medium").lower()
    conf_class = f"conf-{conf_level}"

    sec_track = rec.get("secondary_track")
    sec_name = TRACK_DISPLAY_NAMES.get(sec_track, sec_track.replace("_", " ").title()) if sec_track else "None Selected"

    maintain_tags = "".join(
        f'<span class="tag-maintain">✓ {html.escape(TRACK_DISPLAY_NAMES.get(t, t))}</span>'
        for t in rec.get("tracks_to_maintain", [])
    ) or '<span style="color: var(--text-muted); font-size: 12px;">None</span>'

    deprioritize_tags = "".join(
        f'<span class="tag-deprioritize">✕ {html.escape(TRACK_DISPLAY_NAMES.get(t, t))}</span>'
        for t in rec.get("tracks_to_deprioritize", [])
    ) or '<span style="color: var(--text-muted); font-size: 12px;">None</span>'

    track_rows = []
    for tc in track_comp:
        t_key = tc.get("track", "")
        t_name = tc.get("display_name") or TRACK_DISPLAY_NAMES.get(t_key, t_key)
        avg_score = tc.get("avg_match_score", 0.0)
        shortlist = tc.get("shortlist_rate", "0%")
        opp = tc.get("market_opportunity", "")
        fit = tc.get("current_fit", "")
        gaps = tc.get("skill_gaps", "")
        diff = tc.get("transition_difficulty", "")
        s_rec = tc.get("strategic_recommendation", "")

        is_primary = (t_key == primary_track)
        row_highlight = 'style="background: rgba(59, 130, 246, 0.08);"' if is_primary else ''

        track_rows.append(f"""
        <tr {row_highlight}>
            <td class="col-skill">
                <strong>{html.escape(t_name)}</strong>
                {' <span class="badge-confidence conf-high" style="font-size: 9px; padding: 1px 5px;">PRIMARY</span>' if is_primary else ''}
            </td>
            <td>{html.escape(str(opp))}</td>
            <td>{html.escape(str(fit))}</td>
            <td><strong style="color: var(--text-primary);">{avg_score:.1f}</strong></td>
            <td><strong style="color: var(--accent-green);">{html.escape(str(shortlist))}</strong></td>
            <td style="font-size: 12px; color: var(--text-secondary);">{html.escape(str(gaps))}</td>
            <td><span class="action-pill action-explore">{html.escape(str(diff))}</span></td>
            <td><strong>{html.escape(str(s_rec))}</strong></td>
        </tr>
        """)

    alloc_items = []
    for item in app_strat.get("allocation", []):
        t_k = item.get("track", "")
        t_n = TRACK_DISPLAY_NAMES.get(t_k, t_k.replace("_", " ").title())
        pct = item.get("recommended_percentage", 0)
        focus = item.get("focus", "")
        alloc_items.append(f"""
        <div class="alloc-item">
            <div class="alloc-header">
                <span style="color: var(--text-primary);">{html.escape(t_n)}</span>
                <span style="color: var(--accent-primary); font-weight: 700;">{pct}%</span>
            </div>
            <div class="alloc-bar-wrap">
                <div class="alloc-bar-fill" style="width: {pct}%;"></div>
            </div>
            <div class="alloc-focus-desc">{html.escape(focus)}</div>
        </div>
        """)

    skill_cards = []
    for sk in skill_strat.get("highest_impact_skills", []):
        name = sk.get("skill", "")
        demand = sk.get("market_demand", "")
        status = sk.get("candidate_status", "")
        tracks = ", ".join(TRACK_DISPLAY_NAMES.get(t, t) for t in sk.get("tracks_helped", []))
        strat_val = sk.get("strategic_value", "")
        why = sk.get("why_it_matters", "")
        skill_cards.append(f"""
        <div class="strat-skill-card">
            <div class="strat-skill-top">
                <span class="strat-skill-title">{html.escape(name)}</span>
                <span class="action-pill action-build" style="font-size: 10px;">{html.escape(status)}</span>
            </div>
            <div class="strat-skill-meta">
                <strong>Market Demand:</strong> {html.escape(demand)} • <strong>Helps:</strong> {html.escape(tracks)}
            </div>
            <div style="font-size: 12px; font-weight: 600; color: var(--accent-primary); margin-bottom: 4px;">
                {html.escape(strat_val)}
            </div>
            <div class="strat-skill-why">{html.escape(why)}</div>
        </div>
        """)

    sample_size_fallback = f"<li>Database sample size is limited to {total_roles} verified European opportunities.</li>" if total_roles else "<li>Database sample size is limited to verified European opportunities.</li>"
    limits_html = "".join(
        f"<li>{html.escape(lim)}</li>"
        for lim in conf_limits.get("limitations", [])
    ) or sample_size_fallback

    has_prev = what_changed.get("has_previous_analysis", False)
    changed_summary = what_changed.get("summary", "Baseline analysis established.")
    track_chg = what_changed.get("track_changes", "No previous comparison.")
    market_chg = what_changed.get("market_changes", "No previous comparison.")
    skill_chg = what_changed.get("skill_priority_changes", "No previous comparison.")

    return f"""
    <div class="strategy-header-box">
        <div class="strategy-header-row">
            <div class="strategy-title-group">
                <h2>
                    <span>🧠 AI Career & Application Strategy Analyst</span>
                    <span class="badge-confidence {conf_class}">LAYER 2 • {conf_level.upper()} CONFIDENCE</span>
                </h2>
                <p class="strategy-meta-sub">
                    Analysis #{strat_id} • Evaluated: <strong>{gen_display}</strong> • Model: <code>{html.escape(model_name)}</code> • Canonical Profile: <code>v{html.escape(prof_ver)}</code>
                </p>
            </div>
            <div class="strategy-actions-group">
                <button id="btn-refresh-strategy" class="btn-refresh-strategy" onclick="refreshCareerStrategy()">
                    🔄 Refresh AI Analysis
                </button>
                <button id="btn-view-strategy-history" class="btn-history-strategy" onclick="openStrategyHistoryModal()">
                    📜 View History
                </button>
            </div>
        </div>
    </div>

    <!-- 1. Top Recommendation Cards -->
    <div class="strategy-grid-top">
        <!-- Primary Focus -->
        <div class="strategy-card primary-highlight">
            <div class="strategy-card-header">
                <span class="strategy-card-title">🌟 Primary Focus Track</span>
                <span class="badge-confidence {conf_class}">{conf_level.upper()} FIT</span>
            </div>
            <div class="strategy-track-name">{html.escape(primary_name)}</div>
            <div class="strategy-rationale-text">{html.escape(rec.get("primary_track_rationale", ""))}</div>
        </div>

        <!-- Secondary Focus -->
        <div class="strategy-card secondary-highlight">
            <div class="strategy-card-header">
                <span class="strategy-card-title">🔄 Secondary Focus Track</span>
                <span class="action-pill action-explore" style="font-size: 10px;">PARALLEL</span>
            </div>
            <div class="strategy-track-name">{html.escape(sec_name)}</div>
            <div class="strategy-rationale-text">{html.escape(rec.get("secondary_track_rationale", ""))}</div>
        </div>

        <!-- Strategic Posture -->
        <div class="strategy-card">
            <div class="strategy-card-header">
                <span class="strategy-card-title">⚖️ Strategic Posture</span>
                <span class="action-pill action-maintain" style="font-size: 10px;">SELECTIVE</span>
            </div>
            <div style="margin-bottom: 10px;">
                <div style="font-size: 11px; font-weight: 700; color: var(--text-muted); text-transform: uppercase; margin-bottom: 4px;">Maintain Opportunistic</div>
                <div>{maintain_tags}</div>
            </div>
            <div style="margin-bottom: 8px;">
                <div style="font-size: 11px; font-weight: 700; color: var(--text-muted); text-transform: uppercase; margin-bottom: 4px;">Deprioritize For Now</div>
                <div>{deprioritize_tags}</div>
            </div>
            <div class="strategy-rationale-text" style="font-size: 12px; color: var(--text-muted);">
                <strong>Deprioritize Rationale:</strong> {html.escape(rec.get("deprioritize_rationale", ""))}
            </div>
        </div>
    </div>

    <!-- 2. Track Strategic Evaluation Table -->
    <div class="market-box" style="margin-bottom: 20px;">
        <h3>🎯 Target Track Strategic Evaluation</h3>
        <p class="market-box-sub">
            Comparative assessment across canonical tracks, evaluating market opportunity against verified experience and transition costs:
        </p>
        <div style="overflow-x: auto;">
            <table class="skill-pos-table">
                <thead>
                    <tr>
                        <th>Career Track</th>
                        <th>Market Opportunity</th>
                        <th>Candidate Fit</th>
                        <th>Avg Match</th>
                        <th>Shortlist Rate</th>
                        <th>Key Skill Gaps</th>
                        <th>Transition Cost</th>
                        <th>Strategic Action</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(track_rows)}
                </tbody>
            </table>
        </div>
    </div>

    <!-- 3. Split Grid: Application Allocation & High-Impact Skills -->
    <div class="market-split-grid" style="margin-bottom: 20px;">
        <!-- Left: Application Allocation -->
        <div class="market-box">
            <h3>🎯 Recommended Application Allocation</h3>
            <p class="market-box-sub">
                Target application volume distribution across canonical tracks (distinct from European market volume share):
            </p>
            <div class="alloc-list">
                {"".join(alloc_items)}
            </div>
            <div style="margin-top: 18px; padding: 12px 14px; background: var(--surface-card); border-radius: 8px; border-left: 3px solid var(--accent-primary); font-size: 12px; color: var(--text-secondary); line-height: 1.5;">
                <strong style="color: var(--text-primary); display: block; margin-bottom: 4px;">Tactical Guidance:</strong>
                {html.escape(app_strat.get("guidance", ""))}
            </div>
        </div>

        <!-- Right: High-Impact Technical Skills -->
        <div class="market-box">
            <h3>⚡ High-Impact Technical Skills to Prioritize</h3>
            <p class="market-box-sub">
                Highest-ROI skills to bridge the gap between verified background and analyzed market requirements:
            </p>
            <div class="strategy-skills-grid">
                {"".join(skill_cards)}
            </div>
        </div>
    </div>

    <!-- 4. What Changed (Historical Continuity) -->
    <div class="strategy-changed-box">
        <div class="strategy-changed-title">
            🔄 What Changed Since Previous Analysis? {'' if has_prev else '(Initial Baseline)'}
        </div>
        <p class="strategy-changed-text" style="margin-bottom: 10px;">
            {html.escape(changed_summary)}
        </p>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; font-size: 12px; color: var(--text-secondary);">
            <div><strong>Track Strategy:</strong> {html.escape(track_chg)}</div>
            <div><strong>Market Demand:</strong> {html.escape(market_chg)}</div>
            <div><strong>Skill Priorities:</strong> {html.escape(skill_chg)}</div>
        </div>
    </div>

    <!-- 5. Confidence & Analytical Limitations -->
    <div style="margin-top: 16px; padding: 14px 18px; background: rgba(15, 23, 42, 0.6); border: 1px solid var(--border-color); border-radius: 8px; font-size: 12px; color: var(--text-muted);">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; flex-wrap: wrap; gap: 8px;">
            <strong style="color: var(--text-secondary);">Analytical Boundaries & Methodology Notes:</strong>
            <span>Confidence: <strong style="color: var(--text-primary);">{conf_limits.get("confidence_level", conf_level).upper()}</strong></span>
        </div>
        <p style="margin-bottom: 6px;">{html.escape(conf_limits.get("sample_size_notes", ""))}</p>
        <ul style="padding-left: 18px; line-height: 1.5;">
            {limits_html}
        </ul>
    </div>
    """


def js_argument(value: Any) -> str:
    """Quotes text as a JavaScript string for use inside an HTML onclick attribute."""
    return html.escape(json.dumps(str(value)))


def json_for_script(data: Any) -> str:
    """Serializes data for a <script> block. Escapes "<" so job text cannot close the tag."""
    return json.dumps(data).replace("<", "\\u003c")


def render_dashboard(values: Dict[str, Any]) -> str:
    """
    Fills the %%NAME%% placeholders in the dashboard template.

    Substitution is a single pass, so placeholder-like text inside job data
    is never expanded. An unknown placeholder raises KeyError.
    """
    assets = {
        "DASHBOARD_CSS": (TEMPLATES_DIR / "dashboard.css").read_text(encoding="utf-8"),
        "DASHBOARD_JS": (TEMPLATES_DIR / "dashboard.js").read_text(encoding="utf-8"),
    }
    template = (TEMPLATES_DIR / "dashboard.html").read_text(encoding="utf-8")
    context = {**assets, **values}
    return re.sub(r"%%([A-Z_]+)%%", lambda m: str(context[m.group(1)]), template)


def render_action_card(j: Dict[str, Any]) -> str:
    """Renders one Action Queue card."""
    jid = j["id"]
    priority_class = "priority-high" if j["priority"] == "high" else "priority-medium"
    cv_name = j.get("recommended_cv") or "General_Technical_CV"
    letter_escaped = html.escape(j.get("letter_text") or "No cover letter generated yet.")
    url = j.get("url") or "#"
    fresh = j["freshness"]

    strengths_items = "".join(f"<li>{html.escape(s)}</li>" for s in j.get("strengths_list", [])[:3])

    # 3-Tier Skill Gap rendering
    gap_items_html = []
    for g in j.get("skill_gaps_classified", [])[:3]:
        tier = g["tier"]
        badge_cls = g["badge_class"]
        skill_name = html.escape(g["skill"])
        desc = html.escape(g["description"])
        gap_items_html.append(f"""
                <li class="gap-item">
                    <span class="gap-pill {badge_cls}">{tier}</span>
                    <strong class="gap-name">{skill_name}</strong>: {desc}
                </li>
            """)
    gaps_rendered = "".join(gap_items_html) if gap_items_html else "<li>No critical blockers identified</li>"

    mprio = j.get("market_priority") or {}
    loc_str = str(j.get("location") or "")
    is_nl = mprio.get("is_primary") or "netherlands" in loc_str.lower() or "amsterdam" in loc_str.lower() or "rotterdam" in loc_str.lower() or "utrecht" in loc_str.lower() or "eindhoven" in loc_str.lower()
    market_badge_html = '<span class="badge badge-market-primary">🇳🇱 PRIMARY MARKET</span>' if is_nl else ''

    card_html = f"""
        <div class="job-card" id="card-{jid}" data-priority="{j['priority']}" data-track="{j.get('primary_track') or ''}" data-company="{html.escape(j['company'].lower())}" data-title="{html.escape(j['title'].lower())}" data-location="{html.escape(loc_str.lower())}" data-is-nl="{'true' if is_nl else 'false'}">
            <div class="card-header">
                <div class="card-title-group">
                    <div class="company-badge-row">
                        <span class="company-badge">{html.escape(j['company'])}</span>
                        <span class="freshness-badge {fresh['class']}">{fresh['badge']}</span>
                    </div>
                    <h3 class="job-title">{html.escape(j['title'])}</h3>
                    <div class="job-location">📍 {html.escape(j['location'] or 'Europe / Hybrid')}</div>
                </div>
                <div class="card-badges">
                    {market_badge_html}
                    <span class="badge {priority_class}">{j['priority'].upper()} PRIORITY</span>
                    <span class="score-badge">{j['final_score']:.1f}% Match</span>
                    <span class="badge badge-prepared">PREPARED</span>
                </div>
            </div>

            <div class="card-meta-bar">
                <div class="meta-item"><strong>Track:</strong> <span class="track-tag">{html.escape(j.get('primary_track') or 'general')}</span></div>
                <div class="meta-item"><strong>CV Package:</strong> <span class="cv-tag">📄 {html.escape(cv_name)}</span></div>
                <div class="meta-item-actions">
                    <a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer" class="btn btn-apply-link">Apply on Company Site ↗</a>
                    <button class="btn btn-applied" id="btn-applied-{jid}" onclick="markAsApplied({jid}, {js_argument(j['company'])}, {js_argument(j['title'])})">
                        ✓ Mark as Applied
                    </button>
                    <button class="btn btn-delete-action" id="btn-delete-{jid}" onclick="promptDeleteJob({jid})" title="Delete this job from the database">
                        🗑️ Delete
                    </button>
                </div>
            </div>

            <div class="card-insights">
                <div class="insight-col">
                    <div class="insight-title">✓ Matching Strengths</div>
                    <ul class="insight-list strengths-list">
                        {strengths_items if strengths_items else "<li>Matches core technical background</li>"}
                    </ul>
                </div>
                <div class="insight-col">
                    <div class="insight-title">⚠️ Prep Points / Skill Gaps (3-Tier Classification)</div>
                    <ul class="insight-list gaps-list">
                        {gaps_rendered}
                    </ul>
                </div>
            </div>

            <div class="accordion-section">
                <div class="accordion-header" onclick="toggleAccordion('letter-{jid}')">
                    <span>✉ Tailored Cover Letter Package</span>
                    <span class="accordion-icon" id="icon-letter-{jid}">▼</span>
                </div>
                <div class="accordion-body" id="letter-{jid}">
                    <div class="letter-actions-bar">
                        <span class="letter-status">Status: <strong>{j.get('review_status', 'draft')}</strong></span>
                        <button class="btn btn-copy" onclick="copyLetter({jid})">📋 Copy Letter to Clipboard</button>
                    </div>
                    <textarea class="letter-textarea" id="textarea-letter-{jid}" readonly>{letter_escaped}</textarea>
                </div>
            </div>
        </div>
        """
    return card_html


def render_review_card(rj: Dict[str, Any]) -> str:
    """Renders one Needs Review card."""
    r_jid = rj["id"]
    r_loc = str(rj.get("location") or "")
    r_url = rj.get("url") or "#"
    r_score = float(rj.get("match_score") or rj.get("relevance_score") or 0.0)
    r_track = rj.get("primary_track") or "quality_engineering"

    flagged_list = rj.get("flagged_checks") or []
    passed_list = rj.get("passed_checks") or []

    flagged_rendered = []
    for c in flagged_list:
        c_status = c.get("status", "uncertain")
        cond = html.escape(str(c.get("condition", "requirement")).replace("_", " ").title())
        reason = html.escape(str(c.get("reason", "Flagged for manual review")))
        evidence_raw = c.get("evidence")
        evidence_text = ""
        if evidence_raw and isinstance(evidence_raw, list) and len(evidence_raw) > 0:
            first_ev = evidence_raw[0]
            if isinstance(first_ev, str):
                evidence_text = f'<div style="font-size:11px; color:var(--text-muted); margin-top:3px; font-style:italic;">Source Quote: "{html.escape(first_ev[:140])}"</div>'

        if c_status == "fail":
            flagged_rendered.append(f"""
                    <div style="background:rgba(239, 68, 68, 0.08); border-left:3px solid #ef4444; border-radius:6px; padding:10px 14px; margin-bottom:8px;">
                        <div style="display:flex; align-items:center; gap:8px; margin-bottom:4px;">
                            <span style="background:#ef4444; color:#fff; font-size:10px; font-weight:700; padding:2px 6px; border-radius:4px; text-transform:uppercase;">✕ Flagged Issue</span>
                            <strong style="color:var(--text-primary); font-size:13px;">{cond}</strong>
                        </div>
                        <div style="font-size:12px; color:var(--text-secondary); line-height:1.5;">{reason}</div>
                        {evidence_text}
                    </div>
                """)
        else:
            flagged_rendered.append(f"""
                    <div style="background:rgba(245, 158, 11, 0.08); border-left:3px solid #f59e0b; border-radius:6px; padding:10px 14px; margin-bottom:8px;">
                        <div style="display:flex; align-items:center; gap:8px; margin-bottom:4px;">
                            <span style="background:#f59e0b; color:#fff; font-size:10px; font-weight:700; padding:2px 6px; border-radius:4px; text-transform:uppercase;">⚠️ Requires Verification</span>
                            <strong style="color:var(--text-primary); font-size:13px;">{cond}</strong>
                        </div>
                        <div style="font-size:12px; color:var(--text-secondary); line-height:1.5;">{reason}</div>
                        {evidence_text}
                    </div>
                """)

    if not flagged_rendered:
        s3_reasons = rj.get("stage3_reasons")
        reason_text = html.escape(str(s3_reasons or rj.get("reasoning") or "Awaiting manual verification of candidate fit or source requirement."))
        flagged_rendered.append(f"""
                <div style="background:rgba(245, 158, 11, 0.08); border-left:3px solid #f59e0b; border-radius:6px; padding:10px 14px; margin-bottom:8px;">
                    <div style="font-size:12px; color:var(--text-secondary); line-height:1.5;">{reason_text}</div>
                </div>
            """)

    passed_html = ""
    if passed_list:
        passed_items = "".join(f'<li style="margin-bottom:4px;">✓ <strong style="color:var(--text-primary);">{html.escape(str(p.get("condition", "")).title())}:</strong> {html.escape(str(p.get("reason", "")))}</li>' for p in passed_list[:6])
        passed_html = f"""
                <details style="margin-top:10px; font-size:12px; color:var(--text-secondary); cursor:pointer;">
                    <summary style="font-weight:600; color:var(--text-muted); outline:none;">View {len(passed_list)} passed admission checks ✓</summary>
                    <ul style="list-style:none; padding-left:8px; margin-top:8px; line-height:1.5;">
                        {passed_items}
                    </ul>
                </details>
            """

    reasoning_html = ""
    if rj.get("reasoning"):
        reasoning_html = f"""
                <div style="margin-top:12px; padding:10px 14px; background:rgba(255,255,255,0.02); border-radius:6px; border:1px solid var(--border-color); font-size:12px; color:var(--text-secondary); line-height:1.6;">
                    <strong style="color:var(--text-primary);">Stage 2 Assessment:</strong> {html.escape(rj['reasoning'])}
                </div>
            """

    r_is_nl = "netherlands" in r_loc.lower() or "amsterdam" in r_loc.lower() or "rotterdam" in r_loc.lower() or "utrecht" in r_loc.lower() or "eindhoven" in r_loc.lower()
    r_market_badge = '<span class="badge badge-market-primary">🇳🇱 PRIMARY MARKET</span>' if r_is_nl else ''

    r_queue = rj.get("queue_type", "needs_source_verification")
    if r_queue == "needs_source_verification":
        queue_badge = '<span class="badge" style="background:#dc2626; color:#fff; font-weight:700;">SOURCE VERIFICATION</span>'
    elif r_queue == "language_review":
        queue_badge = '<span class="badge" style="background:#8b5cf6; color:#fff; font-weight:700;">LANGUAGE REVIEW</span>'
    else:
        queue_badge = '<span class="badge" style="background:#f59e0b; color:#fff; font-weight:700;">MANUAL CANDIDATE CHECK</span>'

    review_card_html = f"""
        <div class="job-card" id="card-review-{r_jid}" data-queue="{html.escape(r_queue)}" data-track="{html.escape(r_track)}" data-company="{html.escape(rj['company'].lower())}" data-title="{html.escape(rj['title'].lower())}" data-location="{html.escape(r_loc.lower())}">
            <div class="card-header">
                <div class="card-title-group">
                    <div class="company-badge-row">
                        <span class="company-badge">{html.escape(rj['company'])}</span>
                        <span class="freshness-badge fresh-now">NEEDS REVIEW</span>
                    </div>
                    <h3 class="job-title">{html.escape(rj['title'])}</h3>
                    <div class="job-location">📍 {html.escape(r_loc or 'Europe / Hybrid')}</div>
                </div>
                <div class="card-badges">
                    {r_market_badge}
                    {queue_badge}
                    <span class="score-badge">{r_score:.1f}% Fit</span>
                </div>
            </div>

            <div class="card-meta-bar">
                <div class="meta-item"><strong>Track:</strong> <span class="track-tag">{html.escape(r_track)}</span></div>
                <div class="meta-item"><strong>Source:</strong> <span class="badge" style="background:rgba(255,255,255,0.08);">{html.escape(rj.get('source', 'Unknown'))}</span></div>
            </div>

            <div style="margin-top:14px;">
                <div style="font-size:12px; font-weight:700; text-transform:uppercase; letter-spacing:0.5px; color:var(--text-muted); margin-bottom:8px;">
                    Stage 2 Evaluation & Flagged Checks
                </div>
                {"".join(flagged_rendered)}
                {passed_html}
                {reasoning_html}
            </div>

            <div class="card-meta-bar" style="margin-top:16px; border-top:1px solid var(--border-color); padding-top:14px;">
                <div class="meta-item-actions" style="margin-left:0; display:flex; gap:10px; width:100%; flex-wrap:wrap;">
                    <button class="btn btn-applied" id="btn-approve-{r_jid}" onclick="approveNeedsReviewJob({r_jid}, {js_argument(rj['company'])}, {js_argument(rj['title'])})">
                        ✓ Approve & Send to Action Plan
                    </button>
                    <button class="btn btn-delete-action" id="btn-reject-{r_jid}" onclick="rejectNeedsReviewJob({r_jid}, {js_argument(rj['company'])}, {js_argument(rj['title'])})">
                        ✕ Reject
                    </button>
                    <a href="{html.escape(r_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-apply-link">
                        View Posting ↗
                    </a>
                </div>
            </div>
        </div>
        """
    return review_card_html


def render_demand_bar(s: Dict[str, Any]) -> str:
    """Renders one bar: the share of indexed jobs that ask for a skill."""
    return f"""
        <div class="momentum-item">
            <div class="momentum-header">
                <span class="momentum-domain">{html.escape(s['skill'])}</span>
                <span class="trend-tag trend-stable">{s['demand_pct']}%</span>
            </div>
            <div class="momentum-bar-wrap">
                <div class="momentum-bar-fill trend-stable" style="width: {s['demand_pct']}%;"></div>
            </div>
            <p class="momentum-desc">Asked for in {s['job_count']} indexed jobs</p>
        </div>
        """


def render_skill_demand_row(s: Dict[str, Any]) -> str:
    """Renders one row of the skill demand table."""
    return f"""
        <tr>
            <td class="col-skill">
                <strong>{html.escape(s['skill'])}</strong>
                <span class="sub-domain">{html.escape(s['category'])}</span>
            </td>
            <td class="col-meter">
                <div class="meter-pair">
                    <div class="meter-bar-wrap">
                        <div class="meter-fill market-fill" style="width: {s['demand_pct']}%;"></div>
                    </div>
                    <span class="meter-pct">{s['demand_pct']}%</span>
                </div>
            </td>
            <td class="col-meter">
                <div class="meter-pair">
                    <div class="meter-bar-wrap">
                        <div class="meter-fill candidate-fill" style="width: {s['gap_pct']}%;"></div>
                    </div>
                    <span class="meter-pct">{s['gap_pct']}%</span>
                </div>
            </td>
            <td class="col-notes">{s['job_count']} jobs, flagged as a gap in {s['gap_count']}</td>
        </tr>
        """


def serialize_pipeline_jobs(pipeline_jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shapes application rows for the client-side pipeline table."""
    pipeline_jobs_data = []
    for pj in pipeline_jobs:
        is_manual = (pj.get("origin") == "manual_entry") or (pj.get("final_score") is None and pj.get("match_score") is None)
        raw_score = None if is_manual else (pj.get("final_score") if pj.get("final_score") is not None else pj.get("match_score"))
        score_val = float(raw_score) if raw_score is not None else None
        prio_val = None if is_manual else (pj.get("priority") or "medium")
        pipeline_jobs_data.append({
            "id": pj["id"],
            "company": pj.get("company") or "Unknown",
            "title": pj.get("title") or "Technical Role",
            "location": pj.get("location") or "Europe / Remote",
            "track": pj.get("primary_track") or "general",
            "priority": prio_val,
            "score": score_val,
            "stage": normalize_status(pj.get("app_status") or "applied"),
            "applied_date": pj.get("applied_date") or "",
            "url": pj.get("url") or "#",
            "cv": pj.get("recommended_cv") or "General_CV",
            "letter": pj.get("letter_text") or "",
            "notes": pj.get("notes") or "",
            "created_at": pj.get("application_created_at") or "",
            "origin": pj.get("origin") or "pipeline",
            "manual_track": pj.get("manual_track"),
            "cv_used": pj.get("cv_used"),
        })
    return pipeline_jobs_data


def serialize_database_jobs(all_db_jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shapes all stored jobs for the client-side archive table."""
    db_jobs_data = []
    for dj in all_db_jobs:
        score = dj.get("match_score") or 0
        lang_st = dj.get("language_status") or "compatible"
        lang_reason = dj.get("language_reason") or ""
        lang_tag = ""
        if lang_st == "incompatible":
            if " is explicitly required" in lang_reason:
                lang_tag = f"{lang_reason.split(' is explicitly required')[0]} Required"
            else:
                lang_tag = "Language Incompatible"

        db_jobs_data.append({
            "id": dj["id"],
            "company": dj.get("company") or "Unknown",
            "title": dj.get("title") or "Role",
            "location": dj.get("location") or "Europe",
            "source": dj.get("source") or "greenhouse",
            "track": dj.get("primary_track") or "general",
            "priority": dj.get("priority") or "none",
            "score": float(score),
            "status": dj.get("app_status") or "discovered",
            "freshness": dj["freshness"]["badge"],
            "url": dj.get("url") or "#",
            "language_status": lang_st,
            "language_reason": lang_reason,
            "language_tag": lang_tag,
        })
    return db_jobs_data


def generate_html_report(
    date_str: str,
    stats: Dict[str, Any],
    action_jobs: List[Dict[str, Any]],
    pipeline_jobs: List[Dict[str, Any]],
    all_db_jobs: List[Dict[str, Any]],
    pipeline_summary: Dict[str, int],
    market: Dict[str, Any],
    latest_strategy: Optional[Dict[str, Any]] = None,
) -> str:
    high_count = sum(1 for j in action_jobs if j["priority"] == "high")
    med_count = sum(1 for j in action_jobs if j["priority"] == "medium")
    action_count = len(action_jobs)
    total_db_count = len(all_db_jobs)
    active_pipe_count = pipeline_summary.get("all_active", 0)

    from database.pipeline_run_repository import PipelineRunRepository
    run_repo = PipelineRunRepository(stats.get("db_path") or DB_PATH)
    last_run_display = run_repo.get_last_run_display()
    run_repo.close()

    from database.company_repository import CompanyRepository
    try:
        comp_repo = CompanyRepository(stats.get("db_path") or DB_PATH)
        company_stats = comp_repo.get_stats()
        comp_repo.close()
    except Exception:
        company_stats = {
            "total_companies": 0,
            "active_monitoring_count": 0,
            "candidates_count": 0,
            "manual_review_count": 0,
        }
    active_companies_count = company_stats.get("active_monitoring_count", 0)
    total_companies_count = company_stats.get("total_companies", 0)
    candidates_count = company_stats.get("candidates_count", 0)
    manual_review_count = company_stats.get("manual_review_count", 0)
    company_pool_inconsistency = company_stats.get("active_pool_inconsistency", False) or (active_companies_count > 40)
    company_pool_diff = max(0, active_companies_count - 40)

    from database.application_repository import ApplicationRepository
    try:
        app_repo_inst = ApplicationRepository(stats.get("db_path") or DB_PATH)
        needs_review_jobs = app_repo_inst.get_needs_review_jobs()
        source_verif_jobs = app_repo_inst.get_source_verification_jobs()
        manual_check_jobs = app_repo_inst.get_manual_candidate_check_jobs()
        lang_review_jobs = app_repo_inst.get_language_review_jobs()
        app_repo_inst.close()
    except Exception:
        needs_review_jobs = []
        source_verif_jobs = []
        manual_check_jobs = []
        lang_review_jobs = []

    action_cards_html = [render_action_card(j) for j in action_jobs]
    needs_review_cards_html = [render_review_card(rj) for rj in needs_review_jobs]

    pipeline_jobs_data = serialize_pipeline_jobs(pipeline_jobs)
    pipeline_jobs_json = json_for_script(pipeline_jobs_data)
    db_jobs_json = json_for_script(serialize_database_jobs(all_db_jobs))

    # Distinct filters for dropdowns
    companies_db = sorted(list(set(j["company"] for j in all_db_jobs if j.get("company"))))
    tracks_db = sorted(list(set(j.get("primary_track", "general") for j in all_db_jobs if j.get("primary_track"))))
    sources_db = sorted(list(set(j.get("source", "greenhouse") for j in all_db_jobs if j.get("source"))))

    pipe_companies = sorted(list(set(j["company"] for j in pipeline_jobs_data if j.get("company"))))
    pipe_tracks = sorted(list(set(j.get("track", "general") for j in pipeline_jobs_data if j.get("track"))))

    # Skill demand, computed from indexed jobs (Tab 4)
    skill_demand = market.get("skill_demand", [])
    demand_bars = [render_demand_bar(s) for s in skill_demand[:6]]
    skill_demand_rows = [render_skill_demand_row(s) for s in skill_demand]

    # High ROI Skills Cards HTML (Tab 4)
    high_roi_cards = []
    for idx, g in enumerate(market.get("high_roi_skills_to_learn", []), start=1):
        companies_str = ", ".join(html.escape(c) for c in g["companies"])
        high_roi_cards.append(f"""
        <div class="roi-card">
            <div class="roi-card-header">
                <div class="roi-rank">#{idx}</div>
                <div>
                    <h4 class="roi-skill-name">{html.escape(g['skill'])}</h4>
                    <span class="skill-cat-pill">{g['category']}</span>
                </div>
                <div class="roi-impact-badge">{g['shortlist_mentions']} Shortlisted Roles</div>
            </div>
            <div class="roi-companies"><strong>Target Roles:</strong> {companies_str}</div>
            <div class="roi-recommendation">
                <strong>Demonstration Blueprint:</strong> {html.escape(g['action_recommendation'])}
            </div>
        </div>
        """)

    cand_analyzed_count = stats.get("stage2_total", 0)
    career_strategy_html = build_career_strategy_html(latest_strategy, total_roles=cand_analyzed_count)

    action_empty_state = f"""<div class="empty-state" style="text-align:center; padding:48px 24px; color:var(--text-secondary); background:rgba(255,255,255,0.02); border-radius:12px; border:1px dashed var(--border-color); max-width:640px; margin:32px auto;">
                    <div style="font-size:36px; margin-bottom:12px;">📋</div>
                    <h3 style="color:var(--text-primary); font-size:16px; font-weight:600; margin-bottom:8px;">No Pending Applications in Action Queue</h3>
                    <p style="font-size:13px; color:var(--text-secondary); line-height:1.6; margin-bottom:18px;">
                        The <strong>Action Queue</strong> displays vacancies that have passed Stage 3 automated shortlisting with generated, tailored cover letters ready for immediate submission.<br><br>
                        All ingested vacancies, including newly discovered opportunities and roles awaiting manual review or verification, are stored in the <strong>Job Database Archive</strong>.
                    </p>
                    <button class="btn btn-primary" onclick="switchNavTab(\'database\')" style="display:inline-flex; align-items:center; gap:8px; margin:0 auto; padding:8px 18px; font-size:13px;">
                        <span>Explore Job Database Archive ({total_db_count} Jobs) ➔</span>
                    </button>
                </div>"""

    review_empty_state = f"""<div class="empty-state" style="text-align:center; padding:48px 24px; color:var(--text-secondary); background:rgba(255,255,255,0.02); border-radius:12px; border:1px dashed var(--border-color); max-width:640px; margin:32px auto;">
                    <div style="font-size:36px; margin-bottom:12px;">✅</div>
                    <h3 style="color:var(--text-primary); font-size:16px; font-weight:600; margin-bottom:8px;">Needs Review Queue is Empty</h3>
                    <p style="font-size:13px; color:var(--text-secondary); line-height:1.6; margin-bottom:18px;">
                        All newly ingested opportunities have either been processed directly into the Action Queue or safely archived in the database.
                    </p>
                    <button class="btn btn-primary" onclick="switchNavTab(\'database\')" style="display:inline-flex; align-items:center; gap:8px; margin:0 auto; padding:8px 18px; font-size:13px;">
                        <span>Explore Job Database Archive ({total_db_count} Jobs) ➔</span>
                    </button>
                </div>"""

    return render_dashboard({
        "DATE_STR": date_str,
        "CANDIDATE_NAME": html.escape(get_candidate_name()),
        "LAST_RUN_DISPLAY": last_run_display,
        "ACTION_COUNT": action_count,
        "HIGH_COUNT": high_count,
        "MED_COUNT": med_count,
        "ACTIVE_PIPE_COUNT": active_pipe_count,
        "PIPE_APPLIED": pipeline_summary.get('applied', 0),
        "PIPE_SCREENING": pipeline_summary.get('screening', 0),
        "PIPE_INTERVIEW": pipeline_summary.get('interview', 0),
        "TOTAL_DB_COUNT": total_db_count,
        "COUNT_NEEDS_REVIEW_JOBS": len(needs_review_jobs),
        "COUNT_PIPELINE_JOBS": len(pipeline_jobs),
        "COUNT_SKILL_DEMAND": len(skill_demand),
        "ACTIVE_COMPANIES_COUNT": active_companies_count,
        "ACTION_CARDS": ''.join(action_cards_html) if action_cards_html else action_empty_state,
        "COUNT_SOURCE_VERIF_JOBS": len(source_verif_jobs),
        "COUNT_MANUAL_CHECK_JOBS": len(manual_check_jobs),
        "COUNT_LANG_REVIEW_JOBS": len(lang_review_jobs),
        "REVIEW_CARDS": ''.join(needs_review_cards_html) if needs_review_cards_html else review_empty_state,
        "PIPE_ALL_ACTIVE": pipeline_summary.get('all_active', 0),
        "PIPE_OFFERED": pipeline_summary.get('offered', 0),
        "PIPE_REJECTED": pipeline_summary.get('rejected', 0),
        "PIPE_WITHDRAWN": pipeline_summary.get('withdrawn', 0),
        "OPTIONS_PIPE_COMPANIES": "".join(f'<option value="{html.escape(c)}">{html.escape(c)}</option>' for c in pipe_companies),
        "OPTIONS_PIPE_TRACKS": "".join(f'<option value="{html.escape(t)}">{html.escape(t)}</option>' for t in pipe_tracks),
        "OPTIONS_COMPANIES_DB": "".join(f'<option value="{html.escape(c)}">{html.escape(c)}</option>' for c in companies_db),
        "OPTIONS_TRACKS_DB": "".join(f'<option value="{html.escape(t)}">{html.escape(t)}</option>' for t in tracks_db),
        "OPTIONS_SOURCES_DB": "".join(f'<option value="{html.escape(s)}">{html.escape(s)}</option>' for s in sources_db),
        "CAREER_STRATEGY_HTML": career_strategy_html,
        "CAND_ANALYZED_COUNT": cand_analyzed_count,
        "DEMAND_BARS": "".join(demand_bars) or "<p>No jobs indexed yet.</p>",
        "HIGH_ROI_CARDS": "".join(high_roi_cards),
        "SKILL_DEMAND_ROWS": "".join(skill_demand_rows),
        "CANDIDATES_COUNT": candidates_count,
        "MANUAL_REVIEW_COUNT": manual_review_count,
        "TOTAL_COMPANIES_COUNT": total_companies_count,
        "COMPANY_POOL_WARNING_DISPLAY": 'flex' if company_pool_inconsistency else 'none',
        "COMPANY_POOL_DIFF": company_pool_diff,
        "PIPELINE_JOBS_JSON": pipeline_jobs_json,
        "DB_JOBS_JSON": db_jobs_json,
    })


def generate_daily_reports(db_path: Path = DB_PATH, reports_dir: Path = REPORTS_DIR) -> Dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    today_str = datetime.date.today().isoformat()

    conn = sqlite3.connect(db_path)
    stats = get_pipeline_statistics(conn)
    stats["db_path"]=str(db_path)
    action_jobs = get_actionable_jobs(conn)
    pipeline_jobs = get_pipeline_jobs(conn)
    all_db_jobs = get_all_database_jobs(conn)
    conn.close()

    app_repo = ApplicationRepository(str(db_path))
    pipeline_summary = app_repo.get_pipeline_summary()
    app_repo.close()

    market_analyzer = MarketAnalyzer(db_path)
    market_report = market_analyzer.get_market_intelligence_report()
    market_analyzer.close()

    strat_repo = CareerStrategyRepository(str(db_path))
    latest_strategy = strat_repo.get_latest_analysis()
    strat_repo.close()

    md_content = generate_markdown_report(today_str, stats, action_jobs, pipeline_jobs, pipeline_summary, market_report, latest_strategy=latest_strategy)
    md_file = reports_dir / f"daily_digest_{today_str}.md"
    md_file.write_text(md_content, encoding="utf-8")

    html_content = generate_html_report(today_str, stats, action_jobs, pipeline_jobs, all_db_jobs, pipeline_summary, market_report, latest_strategy=latest_strategy)
    html_file = reports_dir / f"daily_digest_{today_str}.html"
    html_file.write_text(html_content, encoding="utf-8")

    latest_html = reports_dir / "latest_report.html"
    latest_html.write_text(html_content, encoding="utf-8")

    return {
        "md_path": md_file,
        "html_path": html_file,
        "latest_html": latest_html,
        "action_jobs_count": len(action_jobs),
        "jobs_count": len(action_jobs),
        "pipeline_jobs_count": len(pipeline_jobs),
        "all_db_jobs_count": len(all_db_jobs),
    }


if __name__ == "__main__":
    result = generate_daily_reports()
    print("==================================================")
    print("DAILY DIGEST & PIPELINE GENERATED SUCCESSFULLY")
    print(f"Action Queue (Prepared): {result['action_jobs_count']}")
    print(f"Pipeline Active:         {result['pipeline_jobs_count']}")
    print(f"Database Total:          {result['all_db_jobs_count']}")
    print(f"Markdown Report:         {result['md_path']}")
    print(f"HTML Report:             {result['html_path']}")
    print(f"Latest Link:             {result['latest_html']}")
    print("==================================================")
