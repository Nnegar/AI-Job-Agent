"""Create the canonical schema without legacy columns or import-time writes."""
from pathlib import Path
from contextlib import closing
import sqlite3

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def initialize_database(db_path=None):
    path = Path(db_path or PROJECT_ROOT / 'database/jobs.db')
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        existing = connection.execute("SELECT 1 FROM sqlite_master WHERE name='jobs' AND type='table'").fetchone()
        if existing:
            columns = {row[1] for row in connection.execute('PRAGMA table_info(jobs)')}
            if not {'id','source','source_job_id','location','description'}.issubset(columns):
                raise RuntimeError('Legacy jobs schema detected. Back up and migrate it explicitly before running the current pipeline.')
        connection.executescript((PROJECT_ROOT / 'database/schema.sql').read_text(encoding='utf8'))
    return path
