"""Company Repository for Layer 2 Company Discovery and Monitoring.

Manages companies and company_discovery_evidence in SQLite database.
"""

import datetime
import sqlite3
from typing import Any, Dict, List, Optional, Tuple


COMPANY_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    primary_country TEXT NOT NULL,
    website_url TEXT,
    career_page_url TEXT,
    ats_provider TEXT,
    ats_identifier TEXT,
    monitoring_status TEXT NOT NULL DEFAULT 'discovered',
    qualification_category TEXT NOT NULL DEFAULT 'B',
    qualification_reason TEXT,
    monitoring_priority INTEGER NOT NULL DEFAULT 50,
    discovery_source TEXT NOT NULL DEFAULT 'layer1',
    is_agency INTEGER NOT NULL DEFAULT 0,
    total_vacancies_found INTEGER NOT NULL DEFAULT 0,
    monitoring_capability TEXT DEFAULT 'not_monitorable',
    last_monitored_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_companies_status ON companies(monitoring_status);
CREATE INDEX IF NOT EXISTS idx_companies_priority ON companies(monitoring_priority);
CREATE INDEX IF NOT EXISTS idx_companies_country ON companies(primary_country);
CREATE INDEX IF NOT EXISTS idx_companies_ats ON companies(ats_provider, ats_identifier);

CREATE TABLE IF NOT EXISTS company_discovery_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    trigger_type TEXT NOT NULL,
    job_title TEXT,
    job_country TEXT,
    language_status TEXT,
    relevance_score REAL,
    rejection_reason TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_evidence_company ON company_discovery_evidence(company_id);
CREATE INDEX IF NOT EXISTS idx_evidence_trigger ON company_discovery_evidence(trigger_type);
"""


# Pool limit constants
MAX_ACTIVE_COMPANIES = 40

MONITORING_CAPABILITY_DIRECT_ATS = "direct_ats_monitorable"
MONITORING_CAPABILITY_PUBLIC_SOURCE = "public_source_monitorable"
MONITORING_CAPABILITY_BOTH = "both"
MONITORING_CAPABILITY_NOT_MONITORABLE = "not_monitorable"


class CompanyRepository:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        self.connection = sqlite3.connect(db_path)
        self.connection.row_factory = sqlite3.Row
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        with self.connection:
            self.connection.executescript(COMPANY_SCHEMA)
            cursor = self.connection.cursor()
            cols = {row[1] for row in cursor.execute("PRAGMA table_info(companies)")}
            if "monitoring_capability" not in cols:
                cursor.execute("ALTER TABLE companies ADD COLUMN monitoring_capability TEXT DEFAULT 'not_monitorable'")

    def update_monitoring_capability(self, company_id: int, capability: str) -> None:
        """Persists the verified monitoring capability to the company registry."""
        with self.connection:
            self.connection.execute(
                "UPDATE companies SET monitoring_capability = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (capability, company_id),
            )

    @staticmethod
    def determine_monitoring_capability(comp: Dict[str, Any], has_public_vacancies: bool = False) -> str:
        """Determines the monitoring capability for a company based on ATS and public availability."""
        raw_ats = comp.get("ats_provider")
        raw_id = comp.get("ats_identifier")
        ats = (raw_ats or "").strip().lower()
        token = (raw_id or "").strip()
        supported_ats = {"greenhouse", "lever", "ashby", "recruitee"}
        has_ats = bool(ats in supported_ats and token)

        name = comp.get("name") or ""
        is_agency = bool(comp.get("is_agency"))
        has_public = bool(name and not is_agency)

        if has_ats and (has_public_vacancies or comp.get("total_vacancies_found", 0) > 0):
            return MONITORING_CAPABILITY_BOTH
        elif has_ats:
            return MONITORING_CAPABILITY_DIRECT_ATS
        elif has_public:
            return MONITORING_CAPABILITY_PUBLIC_SOURCE
        else:
            return MONITORING_CAPABILITY_NOT_MONITORABLE

    def close(self) -> None:
        if self.connection:
            self.connection.close()
            self.connection = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def upsert_company(
        self,
        name: str,
        normalized_name: str,
        slug: str,
        primary_country: str,
        website_url: Optional[str] = None,
        career_page_url: Optional[str] = None,
        ats_provider: Optional[str] = None,
        ats_identifier: Optional[str] = None,
        monitoring_status: str = "discovered",
        qualification_category: str = "B",
        qualification_reason: Optional[str] = None,
        monitoring_priority: int = 50,
        discovery_source: str = "layer1",
        is_agency: bool = False,
    ) -> int:
        """Inserts or updates a company record."""
        cursor = self.connection.cursor()
        with self.connection:
            # Check existing by normalized_name or slug
            existing = cursor.execute(
                "SELECT id, qualification_category, qualification_reason, monitoring_status, monitoring_priority, is_agency, ats_provider, ats_identifier, primary_country FROM companies WHERE normalized_name = ? OR slug = ?",
                (normalized_name, slug),
            ).fetchone()

            if existing:
                company_id = existing["id"]
                current_cat = existing["qualification_category"]
                current_status = existing["monitoring_status"]
                new_cat = qualification_category

                cat_rank = {"A": 3, "B": 2, "C": 1}
                status_rank = {
                    "active_monitoring": 5,
                    "paused": 4,
                    "monitoring_candidate": 3,
                    "manual_review": 2,
                    "discovered": 1,
                    "rejected": 0,
                }

                if existing["is_agency"] or is_agency:
                    final_cat = "C"
                    final_status = "rejected"
                    agency_flag = 1
                    final_priority = 0
                    final_reason = qualification_reason or existing["qualification_reason"]
                else:
                    agency_flag = 0

                    # 1. Category hierarchy: preserve higher category (A > B > C)
                    if cat_rank.get(new_cat, 0) > cat_rank.get(current_cat, 0):
                        final_cat = new_cat
                        final_reason = qualification_reason
                    else:
                        final_cat = current_cat
                        final_reason = existing["qualification_reason"]

                    # 2. Status hierarchy:
                    # Non-agency jobs must NEVER demote eligible companies or set them to rejected
                    if current_status in ("active_monitoring", "paused"):
                        final_status = current_status
                    elif current_status == "rejected":
                        # If previously rejected, only un-reject if incoming is an eligible non-rejected status
                        if monitoring_status != "rejected":
                            final_status = monitoring_status
                        else:
                            final_status = "rejected"
                    else:
                        current_s_rank = status_rank.get(current_status, 1)
                        new_s_rank = status_rank.get(monitoring_status, 1)
                        if new_s_rank > current_s_rank and monitoring_status != "rejected":
                            final_status = monitoring_status
                        else:
                            final_status = current_status

                    final_priority = max(existing["monitoring_priority"], monitoring_priority)

                # Keep or update ATS
                final_ats = ats_provider or existing["ats_provider"]
                final_ats_id = ats_identifier or existing["ats_identifier"]

                cursor.execute(
                    """
                    UPDATE companies
                    SET
                        qualification_category = ?,
                        qualification_reason = COALESCE(?, qualification_reason),
                        monitoring_status = ?,
                        monitoring_priority = ?,
                        ats_provider = ?,
                        ats_identifier = ?,
                        website_url = COALESCE(?, website_url),
                        career_page_url = COALESCE(?, career_page_url),
                        primary_country = CASE
                            WHEN primary_country IN ('Netherlands', 'Germany') THEN primary_country
                            WHEN ? IN ('Netherlands', 'Germany') THEN ?
                            ELSE primary_country
                        END,
                        is_agency = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        final_cat,
                        final_reason,
                        final_status,
                        final_priority,
                        final_ats,
                        final_ats_id,
                        website_url,
                        career_page_url,
                        primary_country,
                        primary_country,
                        agency_flag,
                        company_id,
                    ),
                )
                return company_id

            # Insert new company
            cursor.execute(
                """
                INSERT INTO companies (
                    name, normalized_name, slug, primary_country,
                    website_url, career_page_url, ats_provider, ats_identifier,
                    monitoring_status, qualification_category, qualification_reason,
                    monitoring_priority, discovery_source, is_agency
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    normalized_name,
                    slug,
                    primary_country,
                    website_url,
                    career_page_url,
                    ats_provider,
                    ats_identifier,
                    "rejected" if is_agency else monitoring_status,
                    "C" if is_agency else qualification_category,
                    qualification_reason,
                    monitoring_priority,
                    discovery_source,
                    1 if is_agency else 0,
                ),
            )
            return cursor.lastrowid

    def add_evidence(
        self,
        company_id: int,
        job_id: Optional[int] = None,
        trigger_type: str = "manual_candidate",
        job_title: Optional[str] = None,
        job_country: Optional[str] = None,
        language_status: Optional[str] = None,
        relevance_score: Optional[float] = None,
        rejection_reason: Optional[str] = None,
    ) -> int:
        """Adds a piece of discovery evidence linking a job to a company."""
        cursor = self.connection.cursor()
        with self.connection:
            if job_id:
                existing = cursor.execute(
                    "SELECT id, trigger_type, relevance_score FROM company_discovery_evidence WHERE company_id = ? AND job_id = ?",
                    (company_id, job_id),
                ).fetchone()
                if existing:
                    trigger_rank = {
                        "actionable_vacancy": 6,
                        "language_compatible_unsuitable": 5,
                        "manual_candidate": 4,
                        "language_incompatible": 3,
                        "low_relevance": 2,
                        "out_of_scope_country": 1,
                        "agency_blacklisted": 1,
                    }
                    old_rank = trigger_rank.get(existing["trigger_type"], 0)
                    new_rank = trigger_rank.get(trigger_type, 0)
                    if new_rank >= old_rank or (existing["relevance_score"] is None and relevance_score is not None):
                        cursor.execute(
                            """
                            UPDATE company_discovery_evidence
                            SET trigger_type = ?,
                                job_title = COALESCE(?, job_title),
                                job_country = COALESCE(?, job_country),
                                language_status = COALESCE(?, language_status),
                                relevance_score = COALESCE(?, relevance_score),
                                rejection_reason = COALESCE(?, rejection_reason)
                            WHERE id = ?
                            """,
                            (
                                trigger_type,
                                job_title,
                                job_country,
                                language_status,
                                relevance_score,
                                rejection_reason,
                                existing["id"],
                            ),
                        )
                    return existing["id"]

            cursor.execute(
                """
                INSERT INTO company_discovery_evidence (
                    company_id, job_id, trigger_type, job_title,
                    job_country, language_status, relevance_score, rejection_reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    job_id,
                    trigger_type,
                    job_title,
                    job_country,
                    language_status,
                    relevance_score,
                    rejection_reason,
                ),
            )
            return cursor.lastrowid

    def get_company_by_id(self, company_id: int) -> Optional[Dict[str, Any]]:
        cursor = self.connection.cursor()
        row = cursor.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        return dict(row) if row else None

    def get_company_by_normalized_name(self, normalized_name: str) -> Optional[Dict[str, Any]]:
        cursor = self.connection.cursor()
        row = cursor.execute("SELECT * FROM companies WHERE normalized_name = ?", (normalized_name,)).fetchone()
        return dict(row) if row else None

    def get_company_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        cursor = self.connection.cursor()
        row = cursor.execute("SELECT * FROM companies WHERE slug = ?", (slug,)).fetchone()
        return dict(row) if row else None

    def count_active_companies(self) -> int:
        cursor = self.connection.cursor()
        row = cursor.execute("SELECT COUNT(*) as cnt FROM companies WHERE monitoring_status = 'active_monitoring'").fetchone()
        return row["cnt"] if row else 0

    def get_active_companies(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Returns companies in 'active_monitoring' status, ordered by priority."""
        cursor = self.connection.cursor()
        query = """
            SELECT * FROM companies
            WHERE monitoring_status = 'active_monitoring'
            ORDER BY monitoring_priority DESC, id ASC
        """
        if limit is not None:
            query += f" LIMIT {int(limit)}"
        rows = cursor.execute(query).fetchall()
        return [dict(r) for r in rows]

    def get_monitoring_status_summary(self, max_active_pool: int = MAX_ACTIVE_COMPANIES, batch_size: Optional[int] = None) -> Dict[str, Any]:
        """
        Provides a comprehensive breakdown of the 40-company active monitoring pool:
        - active_count: Total companies in 'active_monitoring'
        - max_active_pool: Maximum capacity of the active monitoring pool (default 40)
        - eligible_count / monitorable_count: Active companies with usable monitoring (ATS or Public search)
        - selected_count / monitoring_this_run_count: All monitorable active companies (no per-run batch restriction)
        - deferred_count: Always 0 (no deferred companies for active monitoring)
        - unmonitorable_count / blocked_count: Active companies missing usable monitoring methods
        - pending_activation_count: Companies in registry waiting for an active slot
        - total_registry_count: Total companies in persistent registry
        """
        cursor = self.connection.cursor()
        rows = cursor.execute(
            """
            SELECT * FROM companies
            WHERE monitoring_status = 'active_monitoring'
            ORDER BY monitoring_priority DESC, id ASC
            """
        ).fetchall()
        all_active = [dict(r) for r in rows]

        supported_ats = {"greenhouse", "lever", "ashby", "recruitee"}
        eligible = []
        blocked = []

        direct_ats_count = 0
        public_source_count = 0
        both_count = 0
        not_monitorable_count = 0

        for comp in all_active:
            name = comp.get("name") or ""
            is_agency = bool(comp.get("is_agency"))
            raw_ats = comp.get("ats_provider")
            raw_id = comp.get("ats_identifier")
            ats = (raw_ats or "").strip().lower()
            token = (raw_id or "").strip()
            has_ats = bool(raw_ats and ats in supported_ats and raw_id and token)
            has_public = bool(name and not is_agency)

            capability = comp.get("monitoring_capability")
            if not capability or capability == MONITORING_CAPABILITY_NOT_MONITORABLE:
                capability = self.determine_monitoring_capability(comp)

            comp["monitoring_capability"] = capability

            if has_ats and has_public and (comp.get("total_vacancies_found", 0) > 0 or capability == MONITORING_CAPABILITY_BOTH):
                both_count += 1
                comp["monitoring_method"] = "direct_ats"
                eligible.append(comp)
            elif has_ats:
                direct_ats_count += 1
                comp["monitoring_method"] = "direct_ats"
                eligible.append(comp)
            elif has_public:
                public_source_count += 1
                comp["monitoring_method"] = "public_company_search"
                eligible.append(comp)
            else:
                not_monitorable_count += 1
                blocked.append({
                    "id": comp["id"],
                    "name": comp["name"],
                    "ats_provider": ats or None,
                    "ats_identifier": token or None,
                    "reason": "Recruitment agency or unmonitorable entity",
                    "company": comp,
                })

        # Order eligible companies using priority, country weight, and staleness for clean sequential progress
        now = datetime.datetime.now(datetime.timezone.utc)
        scored = []

        for comp in eligible:
            score = float(comp.get("monitoring_priority") or 50)

            # 1. Country strategic weight
            country = comp.get("primary_country") or ""
            if country == "Netherlands":
                score += 15.0
            elif country == "Germany":
                score += 10.0
            else:
                score += 5.0

            # 2. Newly activated / unmonitored vs. Staleness
            last_mon = comp.get("last_monitored_at")
            if not last_mon:
                score += 100.0
            else:
                try:
                    if isinstance(last_mon, str):
                        dt_mon = datetime.datetime.fromisoformat(last_mon.replace("Z", "+00:00"))
                        if dt_mon.tzinfo is None:
                            dt_mon = dt_mon.replace(tzinfo=datetime.timezone.utc)
                        hours = max(0.0, (now - dt_mon).total_seconds() / 3600.0)
                    elif isinstance(last_mon, datetime.datetime):
                        dt_mon = last_mon if last_mon.tzinfo else last_mon.replace(tzinfo=datetime.timezone.utc)
                        hours = max(0.0, (now - dt_mon).total_seconds() / 3600.0)
                    else:
                        hours = 24.0
                except Exception:
                    hours = 24.0
                score += min(50.0, hours / 4.0)

            # 3. Historical usefulness (has produced vacancies before)
            vacs = comp.get("total_vacancies_found") or 0
            if vacs > 0:
                score += min(15.0, float(vacs))

            scored.append((score, comp["id"], comp))

        # Sort descending by calculated score, then by id for determinism
        scored.sort(key=lambda x: (x[0], -x[1]), reverse=True)
        prioritized = [item[2] for item in scored]

        # ALL eligible active companies are monitored by default: no deferred batch rotation!
        # If an explicit batch_size is requested (e.g. for testing subset prioritization), respect it.
        if batch_size is not None:
            selected = prioritized[:batch_size]
            deferred = prioritized[batch_size:]
        else:
            selected = prioritized
            deferred = []

        # Query pending companies in registry waiting for an active slot
        pending_rows = cursor.execute(
            """
            SELECT * FROM companies
            WHERE monitoring_status IN ('monitoring_candidate', 'discovered', 'pending_activation')
              AND is_agency = 0
            ORDER BY monitoring_priority DESC, id ASC
            """
        ).fetchall()
        pending_companies = [dict(r) for r in pending_rows]

        total_row = cursor.execute("SELECT COUNT(*) as cnt FROM companies").fetchone()
        total_registry = total_row["cnt"] if total_row else 0

        return {
            "active_count": len(all_active),
            "max_active_pool": max_active_pool,
            "eligible_count": len(eligible),
            "monitorable_count": len(eligible),
            "monitoring_this_run_count": len(selected),
            "unmonitorable_count": len(blocked),
            "pending_activation_count": len(pending_companies),
            "total_registry_count": total_registry,
            "direct_ats_count": direct_ats_count,
            "public_source_count": public_source_count,
            "both_count": both_count,
            "not_monitorable_count": not_monitorable_count,
            "selected_count": len(selected),
            "deferred_count": len(deferred),
            "blocked_count": len(blocked),
            "selected_companies": selected,
            "deferred_companies": deferred,
            "blocked_companies": blocked,
            "unmonitorable_companies": blocked,
            "pending_companies": pending_companies,
        }

    def get_prioritized_monitoring_batch(self, max_companies: int = MAX_ACTIVE_COMPANIES, batch_size: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Returns all eligible active companies for Layer 2 monitoring.
        Every active company is monitored on every run — no per-run batch restriction.
        """
        summary = self.get_monitoring_status_summary(max_active_pool=max_companies, batch_size=batch_size)
        return summary["selected_companies"]

    def promote_pending_to_active(self, max_active: int = MAX_ACTIVE_COMPANIES) -> List[Dict[str, Any]]:
        """
        Promotes eligible pending companies into the active monitoring pool if active_count < max_active.
        Prioritizes by monitoring_priority DESC, id ASC.
        """
        current_active = self.count_active_companies()
        available_slots = max(0, max_active - current_active)
        if available_slots <= 0:
            return []

        cursor = self.connection.cursor()
        pending_rows = cursor.execute(
            """
            SELECT id, name, monitoring_priority, primary_country
            FROM companies
            WHERE monitoring_status IN ('monitoring_candidate', 'discovered', 'pending_activation')
              AND is_agency = 0
              AND qualification_category IN ('A', 'B')
            ORDER BY monitoring_priority DESC, id ASC
            LIMIT ?
            """,
            (available_slots,),
        ).fetchall()

        promoted = []
        with self.connection:
            for row in pending_rows:
                cid = row["id"]
                cursor.execute(
                    """
                    UPDATE companies
                    SET monitoring_status = 'active_monitoring',
                        qualification_reason = COALESCE(qualification_reason, 'Promoted to active monitoring pool (slot available)'),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (cid,),
                )
                promoted.append(dict(row))

        return promoted


    def get_companies(
        self,
        status: Optional[str] = None,
        category: Optional[str] = None,
        country: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 40,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieves paginated companies with optional filters, stably sorted by ID."""
        cursor = self.connection.cursor()
        conditions = []
        params = []

        if status:
            conditions.append("monitoring_status = ?")
            params.append(status)
        if category:
            conditions.append("qualification_category = ?")
            params.append(category)
        if country:
            conditions.append("primary_country = ?")
            params.append(country)
        if search:
            conditions.append("(name LIKE ? OR normalized_name LIKE ? OR slug LIKE ?)")
            term = f"%{search.strip()}%"
            params.extend([term, term, term])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        # Total count
        count_row = cursor.execute(f"SELECT COUNT(*) as cnt FROM companies {where_clause}", params).fetchone()
        total = count_row["cnt"] if count_row else 0

        # Query items with stable ordering by ID (ensures page 1 is 1-40, page 2 is 41-80, no unexpected row hopping)
        query = f"""
            SELECT * FROM companies
            {where_clause}
            ORDER BY id ASC
            LIMIT ? OFFSET ?
        """
        rows = cursor.execute(query, params + [limit, offset]).fetchall()
        return [dict(r) for r in rows], total

    def get_company_evidence(self, company_id: int) -> List[Dict[str, Any]]:
        cursor = self.connection.cursor()
        rows = cursor.execute(
            """
            SELECT * FROM company_discovery_evidence
            WHERE company_id = ?
            ORDER BY created_at DESC
            """,
            (company_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_monitoring_status(
        self,
        company_id: int,
        new_status: str,
        reason: Optional[str] = None,
        ats_provider: Optional[str] = None,
        ats_identifier: Optional[str] = None,
        max_active: int = 40,
    ) -> bool:
        """Updates monitoring status with strict max 40 active monitoring enforcement."""
        valid_statuses = {"discovered", "monitoring_candidate", "active_monitoring", "manual_review", "paused", "rejected"}
        if new_status not in valid_statuses:
            raise ValueError(f"Invalid monitoring status: {new_status}")

        cursor = self.connection.cursor()
        current_comp = cursor.execute("SELECT id, name, monitoring_status FROM companies WHERE id = ?", (company_id,)).fetchone()
        if not current_comp:
            return False

        # If activating a company that is not currently active, enforce the max_active capacity limit
        if new_status == "active_monitoring" and current_comp["monitoring_status"] != "active_monitoring":
            active_count = self.count_active_companies()
            if active_count >= max_active:
                raise ValueError(
                    f"Cannot activate employer '{current_comp['name']}': maximum active monitoring capacity ({max_active}) reached. "
                    f"Currently {active_count} companies are active. Please deactivate another employer first."
                )

        with self.connection:
            cursor.execute(
                """
                UPDATE companies
                SET
                    monitoring_status = ?,
                    qualification_reason = COALESCE(?, qualification_reason),
                    ats_provider = COALESCE(?, ats_provider),
                    ats_identifier = COALESCE(?, ats_identifier),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (new_status, reason, ats_provider, ats_identifier, company_id),
            )
            return cursor.rowcount > 0

    def update_bulk_monitoring_status(
        self,
        company_ids: List[int],
        new_status: str,
        max_active: int = 40,
    ) -> Dict[str, Any]:
        """
        Updates monitoring status for a list of company IDs using stable database IDs.
        Guarantees that the active monitoring pool never exceeds max_active (40).
        """
        valid_statuses = {"discovered", "monitoring_candidate", "active_monitoring", "manual_review", "paused", "rejected"}
        if new_status not in valid_statuses:
            raise ValueError(f"Invalid monitoring status: {new_status}")

        if not company_ids:
            return {
                "success": True,
                "action": "none",
                "activated_count": 0,
                "activated_ids": [],
                "pending_count": 0,
                "pending_ids": [],
                "updated_count": 0,
                "updated_ids": [],
                "message": "No companies selected.",
            }

        cursor = self.connection.cursor()
        # Clean and deduplicate IDs preserving order
        unique_ids = list(dict.fromkeys(int(cid) for cid in company_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        rows = cursor.execute(
            f"SELECT id, name, monitoring_status FROM companies WHERE id IN ({placeholders}) ORDER BY id ASC",
            unique_ids,
        ).fetchall()
        companies_map = {r["id"]: dict(r) for r in rows}

        if new_status != "active_monitoring":
            # Deactivation or transition to paused/candidate/rejected
            with self.connection:
                cursor.execute(
                    f"""
                    UPDATE companies
                    SET monitoring_status = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id IN ({placeholders})
                    """,
                    [new_status] + unique_ids,
                )
            updated_ids = [cid for cid in unique_ids if cid in companies_map]
            return {
                "success": True,
                "action": "deactivate",
                "status": new_status,
                "updated_count": len(updated_ids),
                "updated_ids": updated_ids,
                "deactivated_count": len(updated_ids),
                "deactivated_ids": updated_ids,
                "message": f"Successfully updated {len(updated_ids)} employer(s) to '{new_status}'.",
            }

        # Activation to active_monitoring: enforce max 40 active limit
        current_active = self.count_active_companies()
        available_slots = max(0, max_active - current_active)

        to_activate = [cid for cid in unique_ids if cid in companies_map and companies_map[cid]["monitoring_status"] != "active_monitoring"]
        already_active = [cid for cid in unique_ids if cid in companies_map and companies_map[cid]["monitoring_status"] == "active_monitoring"]

        can_activate = to_activate[:available_slots]
        remain_pending = to_activate[available_slots:]

        if can_activate:
            act_placeholders = ",".join("?" for _ in can_activate)
            with self.connection:
                cursor.execute(
                    f"""
                    UPDATE companies
                    SET monitoring_status = 'active_monitoring', updated_at = CURRENT_TIMESTAMP
                    WHERE id IN ({act_placeholders})
                    """,
                    can_activate,
                )

        new_total_active = self.count_active_companies()
        msg_parts = []
        if can_activate:
            msg_parts.append(f"{len(can_activate)} activated")
        if remain_pending:
            msg_parts.append(f"{len(remain_pending)} remain pending (active cap of {max_active} reached)")
        if already_active:
            msg_parts.append(f"{len(already_active)} already active")
        if not msg_parts:
            msg_parts.append("No changes needed")

        success = bool(can_activate) or not bool(to_activate)
        return {
            "success": success,
            "action": "activate",
            "status": "active_monitoring",
            "activated_count": len(can_activate),
            "activated_ids": can_activate,
            "pending_count": len(remain_pending),
            "pending_ids": remain_pending,
            "already_active_count": len(already_active),
            "already_active_ids": already_active,
            "active_total": new_total_active,
            "max_active": max_active,
            "message": ", ".join(msg_parts) + f". Current active: {new_total_active}/{max_active}.",
        }

    def record_monitoring_run(self, company_id: int, new_vacancies_found_count: int = 0) -> None:
        """Updates timestamp and vacancy count after a Layer 2 collector check."""
        cursor = self.connection.cursor()
        with self.connection:
            cursor.execute(
                """
                UPDATE companies
                SET
                    last_monitored_at = CURRENT_TIMESTAMP,
                    total_vacancies_found = total_vacancies_found + ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (new_vacancies_found_count, company_id),
            )

    def get_stats(self) -> Dict[str, Any]:
        """Returns summary metrics for company discovery dashboard."""
        cursor = self.connection.cursor()
        total_row = cursor.execute("SELECT COUNT(*) as cnt, SUM(total_vacancies_found) as vacs FROM companies").fetchone()
        total_companies = total_row["cnt"] or 0
        total_vacancies = total_row["vacs"] or 0

        status_rows = cursor.execute("SELECT monitoring_status, COUNT(*) as cnt FROM companies GROUP BY monitoring_status").fetchall()
        by_status = {r["monitoring_status"]: r["cnt"] for r in status_rows}

        cat_rows = cursor.execute("SELECT qualification_category, COUNT(*) as cnt FROM companies GROUP BY qualification_category").fetchall()
        by_cat = {r["qualification_category"]: r["cnt"] for r in cat_rows}

        country_rows = cursor.execute("SELECT primary_country, COUNT(*) as cnt FROM companies GROUP BY primary_country").fetchall()
        by_country = {r["primary_country"]: r["cnt"] for r in country_rows}

        ats_rows = cursor.execute("SELECT ats_provider, COUNT(*) as cnt FROM companies WHERE ats_provider IS NOT NULL GROUP BY ats_provider").fetchall()
        by_ats = {r["ats_provider"]: r["cnt"] for r in ats_rows}

        evidence_count = cursor.execute("SELECT COUNT(*) as cnt FROM company_discovery_evidence").fetchone()["cnt"]

        active_count = by_status.get("active_monitoring", 0)
        pending_count = by_status.get("monitoring_candidate", 0) + by_status.get("pending_activation", 0)
        review_count = by_status.get("manual_review", 0)

        return {
            "total_companies": total_companies,
            "total_vacancies_found": total_vacancies,
            "total_evidence_records": evidence_count,
            "by_status": by_status,
            "by_category": by_cat,
            "by_country": by_country,
            "by_ats": by_ats,
            "active_monitoring_count": active_count,
            "max_active_pool": 40,
            "active_pool_inconsistency": active_count > 40,
            "active_pool_inconsistency_count": max(0, active_count - 40),
            "active_pool_message": f"Active companies pool ({active_count}) exceeds maximum capacity of 40. Please deactivate at least {active_count - 40} employer(s)." if active_count > 40 else None,
            "candidates_count": by_status.get("monitoring_candidate", 0),
            "pending_activation_count": pending_count,
            "manual_review_count": review_count,
            "paused_count": by_status.get("paused", 0),
            "rejected_count": by_status.get("rejected", 0),
        }
