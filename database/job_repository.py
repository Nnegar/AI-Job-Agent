import sqlite3
from typing import Any, Dict, List, Optional


class JobRepository:

    def __init__(self, db_path):

        self.db_path = str(db_path)
        self.connection = sqlite3.connect(db_path)

        self.connection.row_factory = sqlite3.Row
        self._ensure_columns()

    def _ensure_columns(self):
        cursor = self.connection.cursor()
        columns = {row[1] for row in cursor.execute("PRAGMA table_info(jobs)")}
        if not columns:
            return
        for column in ("country", "city", "location_raw", "remote_type", "source_layer", "monitoring_method", "provider", "pre_ai_classification", "pre_ai_relevance_signal"):
            if column not in columns:
                cursor.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
        if "company_id" not in columns:
            cursor.execute("ALTER TABLE jobs ADD COLUMN company_id INTEGER")
        self.connection.commit()

    def save_job(self, job):

        cursor = self.connection.cursor()
        self._ensure_columns()

        location = ", ".join(
            job.get("posting_locations") or []
        )

        if not location:
            location = job.get("location", "")

        source_job_id = (
            job.get("source_job_id")
            or job.get("external_id")
            or job.get("id")
        )

        cursor.execute(
            """
            INSERT OR IGNORE INTO jobs
            (
                source,
                source_job_id,
                company,
                title,
                location,
                url,
                description,
                requirements,
                posted_at,
                country, city, location_raw, remote_type,
                source_layer, monitoring_method, provider, company_id,
                pre_ai_classification, pre_ai_relevance_signal
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job["source"],
                str(source_job_id),
                job.get("company"),
                job.get("title"),
                location,
                job.get("url"),
                job.get("description"),
                job.get("requirements"),
                job.get("posted_at"),
                job.get("country"), job.get("city"),
                job.get("location_raw"), job.get("remote_type"),
                job.get("source_layer"),
                job.get("monitoring_method"),
                job.get("provider"),
                job.get("company_id"),
                job.get("pre_ai_classification"),
                job.get("pre_ai_relevance_signal"),
            )
        )

        self.connection.commit()
        return cursor.rowcount == 1


    def get_unanalyzed_jobs(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:

        cursor = self.connection.cursor()

        cursor.execute("PRAGMA table_info(applications)")
        app_cols = {row["name"] if isinstance(row, sqlite3.Row) else row[1] for row in cursor.fetchall()}

        if "origin" in app_cols:
            query = """
                SELECT jobs.*
                FROM jobs

                LEFT JOIN job_ai_analysis
                    ON jobs.id = job_ai_analysis.job_id

                LEFT JOIN applications
                    ON jobs.id = applications.job_id

                WHERE job_ai_analysis.id IS NULL
                  AND (jobs.source IS NULL OR jobs.source != 'manual')
                  AND (applications.origin IS NULL OR applications.origin != 'manual_entry')

                ORDER BY jobs.id
            """
        else:
            query = """
                SELECT jobs.*
                FROM jobs

                LEFT JOIN job_ai_analysis
                    ON jobs.id = job_ai_analysis.job_id

                WHERE job_ai_analysis.id IS NULL
                  AND (jobs.source IS NULL OR jobs.source != 'manual')

                ORDER BY jobs.id
            """

        if limit is not None and limit > 0:
            query += f" LIMIT {int(limit)}"

        from database.pipeline_scope import preserved_through
        boundary=preserved_through(self.connection)
        query=query.replace("ORDER BY jobs.id", "AND jobs.id > ? ORDER BY jobs.id")
        cursor.execute(query,(boundary,))

        return [
            dict(row)
            for row in cursor.fetchall()
        ]


    def get_job_by_id(self, job_id):

        cursor = self.connection.cursor()

        cursor.execute(
            """
            SELECT *
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        )

        row = cursor.fetchone()

        if row is None:
            return None

        return dict(row)


    def get_job_by_url(self, url: str) -> Optional[Dict[str, Any]]:

        cursor = self.connection.cursor()

        cursor.execute(
            """
            SELECT *
            FROM jobs
            WHERE url = ?
            """,
            (url,),
        )

        row = cursor.fetchone()

        if row is None:
            return None

        return dict(row)

    def delete_job(self, job_id: int, force_delete_applied: bool = False) -> Dict[str, Any]:
        """
        Atomically delete a job and all its derived records.
        Delegates to ApplicationRepository.delete_job.
        """
        from database.application_repository import ApplicationRepository
        app_repo = ApplicationRepository(db_path=self.db_path)
        try:
            return app_repo.delete_job(job_id=job_id, force_delete_applied=force_delete_applied)
        finally:
            app_repo.close()

    def get_all_jobs(self) -> List[Any]:
        cursor = self.connection.cursor()
        cursor.execute("SELECT * FROM jobs ORDER BY id")
        
        class JobRecord(dict):
            def __getattr__(self, name):
                try:
                    return self[name]
                except KeyError:
                    raise AttributeError(name)

        return [JobRecord(dict(row)) for row in cursor.fetchall()]

    def close(self):

        self.connection.close()
