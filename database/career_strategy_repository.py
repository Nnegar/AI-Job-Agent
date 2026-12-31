"""
Career Strategy Repository.
Persists and retrieves AI Career/Market Strategy Analyses.
Tracks historical strategic analyses, version metadata, and market context.
"""

import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "jobs.db"


class CareerStrategyRepository:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = str(db_path or DEFAULT_DB_PATH)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self._ensure_table()

    def _ensure_table(self):
        cursor = self.connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS career_strategy_analysis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                generated_at TIMESTAMP NOT NULL,
                model TEXT NOT NULL,
                primary_track TEXT NOT NULL,
                secondary_track TEXT,
                confidence TEXT NOT NULL DEFAULT 'medium',
                summary_text TEXT,
                analysis_json TEXT NOT NULL,
                market_context_json TEXT,
                profile_version TEXT DEFAULT '1.1',
                status TEXT NOT NULL DEFAULT 'completed',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_generated_at ON career_strategy_analysis(generated_at DESC)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_primary_track ON career_strategy_analysis(primary_track)"
        )
        self.connection.commit()

    def save_analysis(
        self,
        analysis_data: Dict[str, Any],
        model: str,
        market_context: Optional[Dict[str, Any]] = None,
        profile_version: str = "1.1",
        status: str = "completed",
    ) -> int:
        """
        Saves a newly generated career strategy analysis record.
        """
        cursor = self.connection.cursor()
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()

        rec = analysis_data.get("recommendation", {})
        primary_track = rec.get("primary_track", "unspecified")
        secondary_track = rec.get("secondary_track")
        confidence = rec.get("confidence", "medium")
        summary_text = rec.get("primary_track_rationale") or rec.get("summary") or ""

        analysis_json_str = json.dumps(analysis_data, ensure_ascii=False)
        market_ctx_str = json.dumps(market_context, ensure_ascii=False) if market_context else "{}"

        cursor.execute(
            """
            INSERT INTO career_strategy_analysis (
                generated_at,
                model,
                primary_track,
                secondary_track,
                confidence,
                summary_text,
                analysis_json,
                market_context_json,
                profile_version,
                status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_str,
                model,
                primary_track,
                secondary_track,
                confidence,
                summary_text,
                analysis_json_str,
                market_ctx_str,
                profile_version,
                status,
            ),
        )
        self.connection.commit()
        return cursor.lastrowid

    def get_latest_analysis(self) -> Optional[Dict[str, Any]]:
        """
        Returns the most recent career strategy analysis record, parsed into a dict.
        """
        cursor = self.connection.cursor()
        cursor.execute(
            """
            SELECT * FROM career_strategy_analysis
            WHERE status = 'completed'
            ORDER BY id DESC
            LIMIT 1
            """
        )
        row = cursor.fetchone()
        if not row:
            return None
        return self._row_to_dict(row)

    def get_analysis_by_id(self, analysis_id: int) -> Optional[Dict[str, Any]]:
        """
        Returns a specific historical analysis record by ID.
        """
        cursor = self.connection.cursor()
        cursor.execute(
            "SELECT * FROM career_strategy_analysis WHERE id = ?",
            (analysis_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return self._row_to_dict(row)

    def get_history(self, limit: int = 20) -> List[Dict[str, Any]]:
        """
        Returns lightweight summaries of historical analyses for the history UI.
        """
        cursor = self.connection.cursor()
        cursor.execute(
            """
            SELECT id, generated_at, model, primary_track, secondary_track, confidence, summary_text
            FROM career_strategy_analysis
            WHERE status = 'completed'
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        )
        results = []
        for row in cursor.fetchall():
            results.append({
                "id": row["id"],
                "generated_at": row["generated_at"],
                "model": row["model"],
                "primary_track": row["primary_track"],
                "secondary_track": row["secondary_track"],
                "confidence": row["confidence"],
                "summary": row["summary_text"][:160] + "..." if row["summary_text"] and len(row["summary_text"]) > 160 else (row["summary_text"] or ""),
            })
        return results

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        try:
            data["analysis"] = json.loads(data["analysis_json"])
        except Exception:
            data["analysis"] = {}
        try:
            data["market_context"] = json.loads(data["market_context_json"])
        except Exception:
            data["market_context"] = {}
        return data

    def close(self):
        self.connection.close()
