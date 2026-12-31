from pathlib import Path
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from database.initialize import initialize_database
from database.job_repository import JobRepository


class EntrypointConsistencyTests(unittest.TestCase):
    def test_ignored_insert_is_not_counted_as_new_discovery(self):
        from collector.layer1_orchestrator import Layer1Orchestrator
        from collector.base_provider import Layer1Job
        with tempfile.TemporaryDirectory() as directory:
            db=Path(directory)/'jobs.db'
            initialize_database(db)
            collector=Layer1Orchestrator(db,providers=[])
            job=Layer1Job('QA Engineer','Real Co','Python testing required','Netherlands','Amsterdam','Amsterdam, Netherlands','on-site','test','1','https://example.org/1')
            collector.job_repo.save_job(job.to_dict())
            # Another writer can insert after the in-memory deduplicator was loaded.
            with patch.object(collector.deduplicator,'is_duplicate',return_value=(False,'')):
                result=collector._process_and_save_jobs([job],'Netherlands','quality_engineering')
            self.assertEqual(result[:3],(0,1,0))
            collector.close()

    def test_new_database_uses_canonical_schema_and_can_be_initialized_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            db=Path(directory)/'jobs.db'
            initialize_database(db)
            initialize_database(db)
            with closing(sqlite3.connect(db)) as connection, connection:
                tables={x[0] for x in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({'jobs','applications','job_ai_analysis','candidate_job_analysis','job_stage3_analysis','job_verifications','job_qualifications'}.issubset(tables))
            repo=JobRepository(db)
            job={'source':'test','source_job_id':'1','title':'QA Engineer','url':'https://example.org/job'}
            self.assertTrue(repo.save_job(job))
            self.assertFalse(repo.save_job(job))
            self.assertEqual(repo.connection.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
            repo.close()

    def test_old_incompatible_schema_is_reported_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            db=Path(directory)/'legacy.db'
            with closing(sqlite3.connect(db)) as connection, connection:
                connection.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT)')
                connection.execute("INSERT INTO jobs VALUES(1,'KEEP')")
            with self.assertRaisesRegex(RuntimeError,'Legacy jobs schema'):
                initialize_database(db)
            with closing(sqlite3.connect(db)) as connection, connection:
                self.assertEqual(connection.execute('SELECT * FROM jobs').fetchall(),[(1,'KEEP')])

    @patch('analyzer.pipeline_runner.PipelineRunner')
    def test_daily_command_runs_all_stages_through_shared_runner(self, runner):
        from scripts.run_daily_pipeline import main
        runner.return_value.run_full_pipeline.return_value={'new_jobs':0}
        with patch.object(sys,'argv',['run_daily_pipeline.py','--collect','--stage2-limit','3']):
            main()
        args=runner.return_value.run_full_pipeline.call_args.kwargs
        self.assertTrue(args['collect_jobs'])
        self.assertEqual(args['max_stage2_batch'],3)
        runner.return_value.close.assert_called_once()

    def test_cover_letter_prompt_uses_confirmed_profile_corrections(self):
        from analyzer.prompts.cover_letter_prompt import build_cover_letter_prompt
        profile={'confirmed_facts':{'start':'April'},'languages':{'italian':{'level':'B1'}},'unresolved_facts':['Unconfirmed end date']}
        prompt=build_cover_letter_prompt({},'Conflicting resume','Story','Candidate',candidate_profile=profile)
        self.assertIn('override conflicting CV/story details',prompt)
        self.assertIn('April',prompt)
        self.assertIn('B1',prompt)
        self.assertIn('Do not invent resolutions',prompt)
