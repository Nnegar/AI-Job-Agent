import copy
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from analyzer.candidate_profile import build_candidate_profile
from analyzer.qualification.engine import evaluate, vacancy_fingerprint
from analyzer.qualification.verification import language_clauses, VacancyVerifier
from database.qualification_repository import QualificationRepository
from database.candidate_job_repository import CandidateJobRepository
from analyzer.qualification.service import requalify

class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.root/'cv.md').write_text('## Professional Experience\n\nBuilt and maintained Python network diagnostics in a production engineering team.\n\n## Selected Technical Projects\n\nImplemented academic MQTT protocol analysis using Python and packet captures.\n',encoding='utf8')
        self.profile={'qualification_profile':{'resume_files':['cv.md'],'languages':{'english':{'level':'C1','can_work':True}},'target_countries':['Netherlands'],
            'work_authorization':{'Netherlands':{'authorized':True}},'professional_years_confirmed':2,
            'seniority':{'allow_stretch':False,'accepted_assessments':['early_career','good_fit'],'excluded_title_patterns':[r'\bsenior\b'], 'excluded_responsibility_patterns':[r'lead the engineering department']}},
            'qualification_policy':{'minimum_match_score':85,'minimum_technical_fit':80,'verification_max_age_hours':72}}
        self.candidate=build_candidate_profile(self.profile,self.root)
        self.evidence=self.candidate['evidence'][0]['id']
        self.description='Python programming is required. English is the working language.'
        self.verification={'status':'verified','source_url':'https://example.org/job/1','verified_at':dt.datetime.now(dt.timezone.utc).isoformat(),
            'description':self.description,'full_description':True,'employer':'Real Company','location':'Netherlands',
            'language_requirements':[{'any_of':[{'language':'English','minimum_level':'B2'}],'source_quote':'English is the working language'}]}
        self.job={'id':1,'title':'Network Engineer','company':'Real Company','description':self.description,'location':'Netherlands','source':'test','source_job_id':'1',
            'url':'https://example.org/job/1','seniority_fit':'good_fit','match_score':90,'technical_fit_score':90,'stage2_model':'test-model',
            'requirements_complete':True,'mandatory_requirements':[{'category':'technical','source_quote':'Python programming is required.','outcome':'met','candidate_evidence_ids':[self.evidence],'explanation':'Professional Python evidence.'}],
            'analysis_profile_fingerprint':self.candidate['fingerprint'],'analysis_vacancy_fingerprint':vacancy_fingerprint(self.verification)}
    def result(self,job=None,profile=None,candidate=None,verification=None):
        selected=dict(job or self.job)
        v=self.verification if verification is None else verification
        selected['analysis_vacancy_fingerprint']=vacancy_fingerprint(v)
        return evaluate(selected,profile or self.profile,candidate or self.candidate,v)
    def test_supported_candidate_is_qualified(self):self.assertEqual(self.result()['status'],'qualified')
    def test_arbitrary_candidate_without_profile_does_not_inherit_preferences(self):
        result=evaluate(self.job,{},candidate={'fingerprint':'empty','evidence':[]})
        self.assertNotEqual(result['status'],'qualified')
    def test_mandatory_dutch_overrides_high_score(self):
        v=copy.deepcopy(self.verification);v['language_requirements'][0]['any_of'][0]['language']='Dutch'
        self.assertEqual(self.result(verification=v)['status'],'rejected')
    def test_language_or_and_semantics(self):
        v=copy.deepcopy(self.verification);v['language_requirements']=[{'any_of':[{'language':'Dutch'},{'language':'English'}]}]
        self.assertEqual(self.result(verification=v)['status'],'qualified')
        v['language_requirements'].append({'any_of':[{'language':'Dutch'}]})
        self.assertEqual(self.result(verification=v)['status'],'rejected')
    def test_unknown_language_is_review_not_pass(self):
        self.assertEqual(self.result(verification=dict(self.verification,language_requirements=[]))['status'],'needs_verification')
    def test_b1_does_not_meet_c1_by_default(self):
        c=copy.deepcopy(self.candidate);c['languages']={'italian':{'level':'B1','can_work':True}}
        v=copy.deepcopy(self.verification);v['language_requirements']=[{'any_of':[{'language':'Italian','minimum_level':'C1','fluency_requested':True}]}]
        self.assertEqual(self.result(candidate=c,verification=v)['status'],'rejected')
        c['languages']['italian']['consider_fluency_gap']=True
        r=self.result(candidate=c,verification=v);self.assertEqual(r['status'],'qualified')
        self.assertTrue(any(x['condition']=='language_exception' for x in r['checks']))
    def test_explicit_c1_not_relaxed_by_fluency_preference(self):
        c=copy.deepcopy(self.candidate);c['languages']={'italian':{'level':'B1','can_work':True,'consider_fluency_gap':True}}
        v=copy.deepcopy(self.verification);v['language_requirements']=[{'any_of':[{'language':'Italian','minimum_level':'C1','fluency_requested':False}]}]
        self.assertEqual(self.result(candidate=c,verification=v)['status'],'rejected')
    def test_authorization_unknown_is_review(self):
        c=copy.deepcopy(self.candidate);c['work_authorization']={}
        self.assertEqual(self.result(candidate=c)['status'],'needs_verification')
    def test_planned_visa_is_labeled_not_asserted_current(self):
        c=copy.deepcopy(self.candidate);c['work_authorization']={'Netherlands':{'status':'planned','consider_planned':True,'authorized':False}}
        r=self.result(candidate=c);self.assertEqual(r['status'],'qualified');self.assertIn('PLANNED',str(r))
    def test_seniority_blocks_even_perfect_scores(self):
        self.assertEqual(self.result(job=dict(self.job,title='Senior Network Engineer',match_score=100))['status'],'rejected')
        self.assertEqual(self.result(job=dict(self.job,seniority_fit='stretch',match_score=100))['status'],'rejected')
    def test_mandatory_years_use_confirmed_professional_duration(self):
        v=dict(self.verification,description=self.description+' Must have 5 years experience.')
        self.assertEqual(self.result(verification=v)['status'],'rejected')
        c=dict(self.candidate,professional_years_confirmed=None)
        self.assertEqual(self.result(candidate=c,verification=v)['status'],'needs_verification')
    def test_unknown_or_missing_employer_is_review(self):
        self.assertEqual(self.result(job=dict(self.job,company='Unknown Employer'),verification=dict(self.verification,employer='Unknown Employer'))['status'],'needs_verification')
    def test_stale_closed_and_incomplete_source(self):
        v=dict(self.verification,verified_at='2020-01-01T00:00:00+00:00')
        self.assertEqual(self.result(verification=v)['status'],'needs_verification')
        self.assertEqual(self.result(verification=dict(self.verification,status='closed'))['status'],'rejected')
        self.assertEqual(self.result(verification=dict(self.verification,full_description=False))['status'],'needs_verification')
    def test_legacy_and_fallback_never_qualify(self):
        self.assertEqual(self.result(job=dict(self.job,mandatory_requirements=[],requirements_complete=False))['status'],'needs_verification')
        self.assertEqual(self.result(job=dict(self.job,stage2_model='heuristic-fallback'))['status'],'needs_verification')
    def test_hallucinated_quote_or_evidence_is_review(self):
        for field,value in [('source_quote','Invented requirement'),('candidate_evidence_ids',['fake'])]:
            job=copy.deepcopy(self.job);job['mandatory_requirements'][0][field]=value
            self.assertEqual(self.result(job=job)['status'],'needs_verification')
    def test_project_does_not_establish_professional_experience(self):
        job=copy.deepcopy(self.job);job['mandatory_requirements'][0]['category']='experience'
        job['mandatory_requirements'][0]['candidate_evidence_ids']=[next(e['id'] for e in self.candidate['evidence'] if e['kind']=='project')]
        self.assertEqual(self.result(job=job)['status'],'needs_verification')
    def test_profile_revision_invalidates_old_analysis(self):self.assertEqual(self.result(job=dict(self.job,analysis_profile_fingerprint='old'))['status'],'needs_verification')
    def test_duplicate_cv_text_not_duplicate_experience(self):
        p=copy.deepcopy(self.profile);p['qualification_profile']['resume_files']=['cv.md','cv.md']
        c=build_candidate_profile(p,self.root)
        self.assertEqual(len(c['evidence']),len(self.candidate['evidence']));self.assertEqual(c['professional_years_confirmed'],2)
    def test_language_parser_does_not_equate_english_ad_with_eligibility(self):
        self.assertEqual(language_clauses('We build excellent software. Dutch preferred.'),[])
        self.assertEqual(language_clauses('Fluent Italian is required.')[0]['any_of'][0]['minimum_level'],'C1')
    def test_queue_admission_and_history_preservation(self):
        from database.application_repository import ApplicationRepository
        db=self.root/'test.db';conn=sqlite3.connect(db)
        conn.executescript((Path(__file__).resolve().parents[1]/'database/schema.sql').read_text(encoding='utf8'))
        conn.execute("INSERT INTO jobs(id,source,source_job_id,company,title,url,description,location) VALUES (1,'test','1','Real Company','Network Engineer','https://example.org/job/1',?,'Netherlands')",(self.description,))
        conn.execute("INSERT INTO job_stage3_analysis(job_id,decision,priority,final_score,application_method,readiness,decision_reasons) VALUES(1,'apply','high',99,'manual','ready','[]')")
        conn.execute("INSERT INTO applications(job_id,status,notes) VALUES(1,'prepared','KEEP')")
        conn.commit();conn.close()
        c=CandidateJobRepository(db);c.save_analysis(dict(self.job,job_id=1,model='test-model'));c.close()
        repo=ApplicationRepository(str(db))
        try:
            self.assertEqual(len(repo.get_action_queue()),1)
            qr=QualificationRepository(db);qr.save_verification(1,self.verification);qr.save(self.result());qr.close()
            with patch('analyzer.profile_loader.load_career_profile',return_value=self.profile),patch('analyzer.candidate_profile.build_candidate_profile',return_value=self.candidate):
                self.assertEqual(len(repo.get_action_queue()),1)
                self.assertEqual(repo.get_action_queue_summary()['total'],1)
                qr=QualificationRepository(db);qr.save_verification(1,dict(self.verification,status='unverified'));qr.close()
                self.assertEqual(len(repo.get_action_queue()),1)
                self.assertEqual(repo.get_action_queue_summary()['total'],1)
            self.assertEqual(repo.connection.execute('select notes from applications').fetchone()[0],'KEEP')
        finally:repo.close()

    def test_changed_source_requires_reanalysis(self):
        updated=dict(self.verification,description=self.description+' Certification required.')
        self.assertEqual(evaluate(self.job,self.profile,self.candidate,updated)['status'],'needs_verification')


    @patch('analyzer.qualification.verification.urlopen')
    def test_source_rate_limit_stops_requests(self, fetch):
        from urllib.error import HTTPError
        fetch.side_effect=HTTPError('https://www.arbeitnow.com',429,'Too many requests',{},None)
        verifier=VacancyVerifier(budget=5)
        job=dict(self.job,source='arbeitnow',source_job_id='1234567890',url='https://www.arbeitnow.com/jobs/1234567890')
        self.assertEqual(verifier.verify(job)['status'],'unverified')
        verifier.verify(job)
        self.assertEqual(fetch.call_count,1)

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_eures_metadata_stored_separately_not_rejecting_english_job(self, fetch):
        fetch.return_value=json.dumps({'jvProfiles':{'en':{'description':'We are seeking a Network Engineer. Experience with routers, switches, and firewalls in our cloud platform team.', 'workingLanguageCodes':['nl'], 'locations':[{'countryCode':'nl','cityName':'Amsterdam'}]}}})
        details=VacancyVerifier().verify(dict(self.job,source='eures'))
        self.assertEqual(details['source_metadata']['working_language_codes'],['nl'])
        self.assertEqual(details['language_requirements'][0]['any_of'][0]['language'],'english')
        self.assertNotEqual(self.result(verification=details)['status'],'rejected')

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_eures_explicit_dutch_requirement_is_rejected(self, fetch):
        fetch.return_value=json.dumps({'jvProfiles':{'nl':{'description':'Netwerk Engineer gezocht. Uitstekende beheersing van de Nederlandse taal is een vereiste.', 'workingLanguageCodes':['nl'], 'locations':[{'countryCode':'nl','cityName':'Amsterdam'}]}}})
        details=VacancyVerifier().verify(dict(self.job,source='eures'))
        self.assertEqual(details['language_requirements'][0]['any_of'][0]['language'],'dutch')
        self.assertEqual(self.result(verification=details)['status'],'rejected')


    def test_existing_history_preserved_new_jobs_use_pipeline(self):
        from database.job_repository import JobRepository
        from database.application_repository import ApplicationRepository
        db=self.root/'scope.db'
        conn=sqlite3.connect(db)
        conn.executescript((Path(__file__).resolve().parents[1]/'database/schema.sql').read_text(encoding='utf8'))
        for identity in (1,2):
            conn.execute("INSERT INTO jobs(id,source,source_job_id,company,title,url,description,location) VALUES (?,'test',?,'Real Company','Network Engineer',?,'Python programming is required.','Netherlands')",(identity,str(identity),'https://example.org/'+str(identity)))
        conn.execute("INSERT INTO job_stage3_analysis(job_id,decision,priority,final_score,application_method,readiness,decision_reasons) VALUES(1,'apply','high',99,'manual','ready','[]')")
        conn.execute("INSERT INTO applications(job_id,status,notes) VALUES(1,'prepared','KEEP')")
        conn.executescript('CREATE TABLE pipeline_scope(id INTEGER PRIMARY KEY,preserve_through_job_id INTEGER NOT NULL); INSERT INTO pipeline_scope VALUES(1,1);')
        conn.commit();conn.close()
        repo=JobRepository(db)
        self.assertEqual([r['id'] for r in repo.get_unanalyzed_jobs()],[2]);repo.close()
        candidate=CandidateJobRepository(db)
        for identity in (1,2):candidate.save_analysis(dict(self.job,job_id=identity,model='test-model'))
        candidate.close()
        result=requalify(db,self.profile)
        self.assertEqual([r['job_id'] for r in result['results']],[2])
        conn=sqlite3.connect(db)
        self.assertEqual(conn.execute('SELECT job_id FROM job_qualifications').fetchall(),[(2,)])
        self.assertEqual(conn.execute('SELECT decision FROM job_stage3_analysis WHERE job_id=1').fetchone()[0],'apply')
        self.assertEqual(conn.execute('SELECT notes FROM applications WHERE job_id=1').fetchone()[0],'KEEP')
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],2)
        conn.close()
        app=ApplicationRepository(str(db));self.assertEqual([r['id'] for r in app.get_action_queue()],[1]);app.close()

    def test_frontend_is_not_a_qualification_report(self):
        source=(Path(__file__).resolve().parents[1]/'reports/templates/dashboard.html').read_text(encoding='utf8')
        self.assertNotIn('Qualification review',source)
        self.assertNotIn('review_html',source)
        self.assertIn('Action Queue: Prepared Applications Ready to Submit',source)


class PipelineFailureTests(unittest.TestCase):
    def test_no_synthetic_success_or_default_quota(self):
        source=(Path(__file__).resolve().parents[1]/'analyzer/pipeline_runner.py').read_text(encoding='utf8')
        self.assertNotIn('"match_score": 80',source)
        self.assertNotIn('run_personalization(limit=10)',source)
        self.assertNotIn('"relevance_score": 75 if',source)

    def test_model_failure_remains_pending_without_invented_fit(self):
        import analyzer.pipeline_runner as pr
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'jobs.db'
            conn=sqlite3.connect(db)
            conn.executescript((Path(__file__).resolve().parents[1]/'database/schema.sql').read_text(encoding='utf8'))
            conn.execute("INSERT INTO jobs(source,source_job_id,company,title,description,location,url) VALUES('test','1','Real Company','QA Engineer','Testing work','Netherlands','https://example.org/1')")
            conn.commit();conn.close()
            collector=MagicMock()
            collector.collect_from_all_sources.return_value={'total_fetched':0,'duplicates_skipped':0,'new_jobs_saved':0,'sources_summary':{}}
            runner=pr.PipelineRunner(db)
            try:
                with patch.object(pr,'UnifiedCollector',return_value=collector),patch.object(pr,'analyze_job_intelligence',return_value={'recommendation':'send_to_stage_2','relevance_score':90,'career_tracks':['quality_engineering']}),patch.object(pr,'analyze_candidate_job',side_effect=RuntimeError('model unavailable')) as model,patch('analyzer.qualification.verification.VacancyVerifier.verify',return_value={'status':'verified','full_description':True,'employer':'Real Company','location':'Netherlands','description':'Testing work','source_url':'https://example.org/1','verified_at':dt.datetime.now(dt.timezone.utc).isoformat(),'language_requirements':[{'any_of':[{'language':'English'}]}]}),patch.object(pr,'generate_daily_reports'):
                    summary=runner.run_full_pipeline(enable_layer2=False)
                model.assert_called_once()
                self.assertEqual(summary['stage2_failed'],1)
                conn=sqlite3.connect(db)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM candidate_job_analysis').fetchone()[0],0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM job_qualifications WHERE status='qualified'").fetchone()[0],0)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
                conn.close()
            finally:
                runner.close()
