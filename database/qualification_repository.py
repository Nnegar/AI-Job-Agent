"""Additive, reversible qualification records; never alter application history."""
import json
import sqlite3

SCHEMA = '''
CREATE TABLE IF NOT EXISTS job_verifications (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id), details_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_qualifications (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id), status TEXT NOT NULL,
 profile_fingerprint TEXT NOT NULL, evaluated_at TEXT NOT NULL, checks_json TEXT NOT NULL
);
'''

class QualificationRepository:
    def __init__(self, db_path):
        self.connection=sqlite3.connect(str(db_path))
        self.connection.row_factory=sqlite3.Row
        self.connection.executescript(SCHEMA)
    def verification(self, job_id):
        row=self.connection.execute('SELECT details_json FROM job_verifications WHERE job_id=?',(job_id,)).fetchone()
        return json.loads(row[0]) if row else {}
    def save_verification(self, job_id, details):
        self.connection.execute('INSERT INTO job_verifications VALUES (?,?) ON CONFLICT(job_id) DO UPDATE SET details_json=excluded.details_json',(job_id,json.dumps(details,ensure_ascii=False)))
        self.connection.commit()
    def save(self, result):
        self.connection.execute('INSERT INTO job_qualifications VALUES (?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET status=excluded.status,profile_fingerprint=excluded.profile_fingerprint,evaluated_at=excluded.evaluated_at,checks_json=excluded.checks_json',
            (result['job_id'], result['status'], result['profile_fingerprint'], result['evaluated_at'], json.dumps(result['checks'],ensure_ascii=False)))
        self.connection.commit()
    def get(self, job_id):
        row=self.connection.execute('SELECT * FROM job_qualifications WHERE job_id=?',(job_id,)).fetchone()
        if not row:return None
        result=dict(row);result['checks']=json.loads(result.pop('checks_json'));return result
    def close(self):self.connection.close()


def current_qualified_ids(connection, profile):
    """Recheck read boundaries against current profile, source and analysis revisions."""
    from analyzer.candidate_profile import build_candidate_profile
    from analyzer.qualification.engine import evaluate
    candidate=build_candidate_profile(profile)
    ids=[row[0] for row in connection.execute("SELECT job_id FROM job_qualifications WHERE status='qualified' AND profile_fingerprint=?",(candidate['fingerprint'],))]
    qualified=set()
    for identity in ids:
        row=connection.execute("""SELECT j.*,c.match_score,c.technical_fit_score,c.seniority_fit,c.model AS stage2_model,
          c.mandatory_requirements,c.requirements_complete,c.analysis_profile_fingerprint,c.analysis_vacancy_fingerprint
          FROM jobs j JOIN candidate_job_analysis c ON c.job_id=j.id WHERE j.id=?""",(identity,)).fetchone()
        source=connection.execute('SELECT details_json FROM job_verifications WHERE job_id=?',(identity,)).fetchone()
        if row and source and evaluate(dict(row),profile,candidate,json.loads(source[0]))['status']=='qualified':qualified.add(identity)
    return qualified
