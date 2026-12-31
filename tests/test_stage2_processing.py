import datetime as dt
import json
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from analyzer.qualification.verification import VacancyVerifier
from analyzer.stage2.processing import process_candidate
from database.candidate_job_repository import CandidateJobRepository
from database.qualification_repository import QualificationRepository


class Stage2ProcessingTests(unittest.TestCase):
    @patch('analyzer.qualification.verification.time.monotonic', return_value=100)
    @patch('analyzer.qualification.verification.time.sleep')
    @patch('analyzer.qualification.verification.urlopen')
    def test_detail_requests_are_paced_per_host(self, fetch, sleep, monotonic):
        url='https://www.arbeitnow.com/jobs/qa-at-cb-1'
        response=fetch.return_value.__enter__.return_value
        response.geturl.return_value=url
        response.read.return_value=b'full details'
        verifier=VacancyVerifier(budget=2,min_interval_seconds=1.5)
        verifier._get(url)
        verifier._get(url)
        sleep.assert_called_once_with(1.5)
        self.assertEqual(verifier.remaining,0)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'jobs.db'
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.executescript((Path(__file__).resolve().parents[1] / 'database/schema.sql').read_text())
            connection.execute("INSERT INTO jobs(id,source,source_job_id,title,company,location,url,description) VALUES(1,'arbeitnow','qa-at-cb-1','QA Engineer','CB','Netherlands','https://www.arbeitnow.com/jobs/qa-at-cb-1','Search snippet')")
        self.job = {'id':1,'source':'arbeitnow','source_job_id':'qa-at-cb-1','title':'QA Engineer','company':'CB','location':'Netherlands','url':'https://www.arbeitnow.com/jobs/qa-at-cb-1','description':'Search snippet'}
        self.profile = {'qualification_profile': {'target_countries':['Netherlands'], 'languages':{'english':{'level':'C1','can_work':True}}, 'work_authorization':{'Netherlands':{'authorized':True}},'seniority':{'excluded_title_patterns':[r'\bsenior\b']}}}
        self.details = {'status':'verified','full_description':True,'description':'Python testing is required. English is the working language.','employer':'Verified CB','location':'Netherlands','verified_at':dt.datetime.now(dt.timezone.utc).isoformat(),'source_url':'https://www.arbeitnow.com/jobs/qa-at-cb-1','language_requirements':[{'any_of':[{'language':'English'}]}]}
        self.repo = CandidateJobRepository(self.db)
        self.q = QualificationRepository(self.db)
        self.addCleanup(self.repo.close)
        self.addCleanup(self.q.close)

    @patch.object(VacancyVerifier, '_get')
    def test_unrelated_host_is_rejected_before_request(self, fetch):
        for host in ['arbeitnow.com.evil.example','evil-arbeitnow.com']:
            details=VacancyVerifier().verify(dict(self.job,url='https://'+host+'/jobs/view/qa-at-cb-1'))
            self.assertEqual(details['error_reason'],'Unsupported source URL')
        fetch.assert_not_called()

    def test_verified_full_job_reaches_model_and_is_saved(self):
        verifier=MagicMock(remaining=20)
        verifier.verify.return_value=self.details
        analyze=MagicMock(return_value={'job_id':1,'match_score':90,'model':'test-model'})
        outcome=process_candidate(self.job,self.profile,verifier,self.q,self.repo,analyze)
        self.assertEqual(outcome['outcome'],'evaluated')
        analyzed=analyze.call_args.kwargs['job']
        self.assertEqual(analyzed['description'],self.details['description'])
        self.assertEqual(analyzed['company'],'Verified CB')
        self.assertEqual(self.repo.connection.execute('SELECT COUNT(*) FROM candidate_job_analysis').fetchone()[0],1)

    def test_unverified_job_stays_pending_without_model_request(self):
        verifier=MagicMock(remaining=20)
        verifier.verify.return_value={'status':'unverified','error':'Source HTTP 429'}
        analyze=MagicMock()
        result=process_candidate(self.job,self.profile,verifier,self.q,self.repo,analyze)
        self.assertEqual(result['outcome'],'pending_verification')
        self.assertIn('429',result['reason'])
        analyze.assert_not_called()
        self.assertEqual(self.q.get(1)['status'],'needs_verification')

    def test_stale_verification_cannot_reach_model_when_budget_empty(self):
        self.q.save_verification(1,dict(self.details,verified_at='2020-01-01T00:00:00+00:00'))
        analyze=MagicMock()
        outcome=process_candidate(self.job,self.profile,MagicMock(remaining=0),self.q,self.repo,analyze)
        self.assertEqual(outcome['outcome'],'pending_verification')
        analyze.assert_not_called()

    def test_stale_language_rejection_is_refreshed_before_rejecting_again(self):
        old=dict(self.details,verified_at='2020-01-01T00:00:00+00:00',language_requirements=[{'any_of':[{'language':'Dutch'}]}])
        self.q.save_verification(1,old)
        verifier=MagicMock(remaining=20)
        verifier.verify.return_value=self.details
        analyze=MagicMock(return_value={'job_id':1,'match_score':90,'model':'test-model'})
        outcome=process_candidate(self.job,self.profile,verifier,self.q,self.repo,analyze)
        self.assertEqual(outcome['outcome'],'evaluated')
        verifier.verify.assert_called_once()

    def test_analysis_failure_is_retryable_and_never_saved_as_match(self):
        verifier=MagicMock(remaining=20)
        verifier.verify.return_value=self.details
        analyze=MagicMock(side_effect=RuntimeError('Model failed'))
        result=process_candidate(self.job,self.profile,verifier,self.q,self.repo,analyze)
        analyze.assert_called_once()
        self.assertEqual(result['outcome'],'analysis_failed')
        self.assertEqual(self.repo.connection.execute('SELECT COUNT(*) FROM candidate_job_analysis').fetchone()[0],0)

    def test_senior_job_rejected_without_model_or_source_requests(self):
        verifier=MagicMock(remaining=20)
        analyze=MagicMock()
        result=process_candidate(dict(self.job,title='Senior QA Engineer'),self.profile,verifier,self.q,self.repo,analyze)
        self.assertEqual(result['outcome'],'rejected')
        verifier.verify.assert_not_called()
        analyze.assert_not_called()

    @patch.object(VacancyVerifier, '_get')
    def test_eures_truncated_text_stays_incomplete_after_language_metadata(self, fetch):
        fetch.return_value=json.dumps({'jvProfiles':{'en':{'description':'Python testing requirements...','workingLanguageCodes':['en']}}})
        details=VacancyVerifier().verify(dict(self.job,source='eures'))
        self.assertFalse(details['full_description'])

    def test_get_eligible_stage2_jobs_excludes_rejected_qualifications(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO job_ai_analysis(job_id, recommendation, relevance_score, language_status) VALUES(1, 'send_to_stage_2', 80, 'compatible')"
            )
            conn.execute(
                "INSERT INTO jobs(id,source,source_job_id,title,company,location,url,description) VALUES(2,'arbeitnow','arb-2','Test Automation Engineer','Optics11','Netherlands','https://www.arbeitnow.nl/jobs/2','desc')"
            )
            conn.execute(
                "INSERT INTO job_ai_analysis(job_id, recommendation, relevance_score, language_status) VALUES(2, 'send_to_stage_2', 85, 'compatible')"
            )
            conn.execute(
                "INSERT INTO job_qualifications(job_id, status, profile_fingerprint, evaluated_at, checks_json) VALUES(1, 'rejected', 'fp1', '2026-10-16T12:00:00Z', '[]')"
            )
            conn.execute(
                "INSERT INTO job_qualifications(job_id, status, profile_fingerprint, evaluated_at, checks_json) VALUES(2, 'needs_verification', 'fp1', '2026-10-16T12:00:00Z', '[]')"
            )
            conn.commit()

        eligible = self.repo.get_eligible_stage2_jobs()
        eligible_ids = [j['id'] for j in eligible]
        self.assertNotIn(1, eligible_ids, "Rejected job should NOT be returned by get_eligible_stage2_jobs")
        self.assertIn(2, eligible_ids, "Pending verification job SHOULD be returned by get_eligible_stage2_jobs")

    @patch.object(VacancyVerifier, '_get')
    def test_arbeitnow_nl_domain_and_db_fallback(self, fetch):
        fetch.return_value = '<html><body><h3>Career Page</h3><p>No json ld here</p></body></html>'
        arb_job = {
            'id': 10,
            'source': 'arbeitnow',
            'url': 'https://www.arbeitnow.nl/jobs/qa-engineer-10',
            'title': 'QA Engineer',
            'company': 'Tech Corp',
            'description': '<p>' + 'Detailed test automation responsibilities and requirements for QA engineer. ' * 5 + '</p>'
        }
        details = VacancyVerifier().verify(arb_job)
        self.assertEqual(details['status'], 'verified')
        self.assertTrue(details['full_description'])
        self.assertIn('Detailed test automation responsibilities', details['description'])
        self.assertEqual(details['employer'], 'Tech Corp')

