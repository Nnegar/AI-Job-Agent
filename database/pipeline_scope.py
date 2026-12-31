"""Prospective pipeline boundary: existing job/application history stays untouched."""

def preserved_through(connection):
    table=connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_scope'").fetchone()
    if not table:return 0
    row=connection.execute("SELECT preserve_through_job_id FROM pipeline_scope WHERE id=1").fetchone()
    return int(row[0]) if row else 0
