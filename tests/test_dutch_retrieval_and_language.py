import unittest
import json
from unittest.mock import patch, MagicMock
from analyzer.qualification.verification import VacancyVerifier, language_clauses, detect_posting_language
from analyzer.qualification.engine import evaluate
from analyzer.stage2.processing import process_candidate


class TestDutchRetrievalAndLanguage(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            'fingerprint': 'test-candidate-fp',
            'resume_files': ['cv.md'],
            'evidence': [{'id': 'ev1', 'kind': 'professional', 'text': 'Python 5 years'}],
            'target_countries': ['Netherlands'],
            'work_authorization': {'Netherlands': {'authorized': True}},
            'languages': {
                'english': {'can_work': True, 'level': 'C2', 'fluency_requested': True},
                'dutch': {'can_work': False, 'level': 'A2', 'fluency_requested': False},
                'italian': {'can_work': True, 'level': 'C2', 'fluency_requested': True},
            },
            'seniority': {
                'excluded_title_patterns': [],
                'excluded_responsibility_patterns': [],
            },
        }
        self.profile = {
            'qualification_policy': {
                'fluent_language_minimum_level': 'C1',
                'verification_max_age_hours': 72,
            },
            'qualification_profile': self.candidate,
        }

    # -------------------------------------------------------------------------
    # 5 Key Requirements from Problem Statement
    # -------------------------------------------------------------------------

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_case_a_english_posting_with_eures_nl_metadata(self, mock_get):
        """Case A: English job + EURES nl metadata -> Do NOT reject for Dutch."""
        body = (
            "We are seeking a Cloud Infrastructure Engineer to join our platform team in Amsterdam. "
            "You will design, build, and maintain high-scale Kubernetes clusters and AWS infrastructure. "
            "Strong experience with Python, Terraform, and distributed systems is required."
        )
        mock_get.return_value = json.dumps({
            'jvProfiles': {
                'en': {
                    'description': body,
                    'workingLanguageCodes': ['nl'],  # Regional UWV metadata
                    'locations': [{'cityName': 'Amsterdam', 'countryCode': 'NL'}],
                }
            },
            'employer': {'name': 'Global Tech B.V.'},
        })
        verifier = VacancyVerifier(budget=10)
        job = {
            'id': 9001,
            'source': 'layer2_eures',
            'source_job_id': 'eures-9001',
            'company': 'Global Tech B.V.',
            'title': 'Cloud Infrastructure Engineer',
            'url': 'https://europa.eu/eures/portal/jv-se/jv-details/9001',
            'description': body,
            'location': 'Amsterdam, Netherlands',
        }
        res = verifier.verify(job)
        self.assertEqual(res['status'], 'verified')
        self.assertEqual(res['posting_language'], 'english')
        self.assertEqual(res.get('source_metadata', {}).get('working_language_codes'), ['nl'])

        checks = evaluate(job, self.profile, candidate=self.candidate, verification=res)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'pass')
        self.assertNotEqual(checks['status'], 'rejected')

    def test_case_b_dutch_posting_explicit_dutch_required(self):
        """Case B: Dutch job + explicit Dutch required -> Dutch required (rejected under policy)."""
        text = (
            "Als Senior Consultant Digital Identity help je onze klanten met complexe vraagstukken. "
            "Wat breng je mee:\n"
            "- Minimaal 4 jaar relevante werkervaring;\n"
            "- Uitstekende beheersing van de Nederlandse en Engelse taal is een vereiste."
        )
        clauses = language_clauses(text)
        dutch_present = any(any(opt['language'] == 'dutch' for opt in c['any_of']) for c in clauses)
        self.assertTrue(dutch_present)

        verification = {
            'status': 'verified',
            'source_url': 'https://example.com/job',
            'verified_at': '2026-10-24T12:00:00+00:00',
            'description': text,
            'full_description': True,
            'employer': 'Consultancy B.V.',
            'location': 'Utrecht, Netherlands',
            'language_requirements': clauses,
            'posting_language': 'dutch',
        }
        checks = evaluate({'id': 9002, 'company': 'Consultancy B.V.', 'title': 'Senior Consultant'}, self.profile, candidate=self.candidate, verification=verification)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'fail')
        self.assertEqual(checks['status'], 'rejected')

    def test_case_c_dutch_posting_explicit_english_required(self):
        """Case C: Dutch job + explicit English required -> English-compatible."""
        text = (
            "Over de functie: Als Software Engineer werk je aan high-tech apparatuur in Almelo. "
            "Wat breng je mee:\n"
            "- Goede beheersing van de Engelse taal op alle vlakken;\n"
            "- Ervaring met C++ en Linux kernels."
        )
        clauses = language_clauses(text)
        self.assertTrue(any(any(opt['language'] == 'english' for opt in c['any_of']) for c in clauses))
        dutch_mandatory = any(all(opt['language'] == 'dutch' for opt in c['any_of']) for c in clauses)
        self.assertFalse(dutch_mandatory)

        verification = {
            'status': 'verified',
            'source_url': 'https://example.com/job',
            'verified_at': '2026-10-24T12:00:00+00:00',
            'description': text,
            'full_description': True,
            'employer': 'HighTech NL',
            'location': 'Almelo, Netherlands',
            'language_requirements': clauses,
            'posting_language': 'dutch',
        }
        checks = evaluate({'id': 9003, 'company': 'HighTech NL', 'title': 'Software Engineer'}, self.profile, candidate=self.candidate, verification=verification)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'pass')

    def test_case_d_dutch_posting_explicit_dutch_or_english(self):
        """Case D: Dutch job + explicit 'Dutch OR English' -> English-compatible."""
        text = "Vereisten: Vloeiende beheersing van Nederlands of Engels in woord en geschrift."
        clauses = language_clauses(text)
        self.assertEqual(len(clauses), 1)
        langs = {opt['language'] for opt in clauses[0]['any_of']}
        self.assertEqual(langs, {'dutch', 'english'})

        verification = {
            'status': 'verified',
            'source_url': 'https://example.com/job',
            'verified_at': '2026-10-24T12:00:00+00:00',
            'description': text,
            'full_description': True,
            'employer': 'Enterprise NL',
            'location': 'Rotterdam, Netherlands',
            'language_requirements': clauses,
            'posting_language': 'dutch',
        }
        checks = evaluate({'id': 9004, 'company': 'Enterprise NL', 'title': 'Systems Engineer'}, self.profile, candidate=self.candidate, verification=verification)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'pass')

    def test_case_e_dutch_posting_no_explicit_language_requirement(self):
        """Case E: Dutch posting + no explicit language requirement -> unknown (uncertain), NOT automatically English-compatible."""
        text = (
            "Wij zijn op zoek naar een enthousiaste stagiair voor ons team in Utrecht. "
            "In deze rol ondersteun je de afdeling met dataverwerking en rapportages. "
            "Voor deze vacature is de enige vereiste dat je een mbo-, hbo- of wo-student bent."
        )
        self.assertEqual(detect_posting_language(text), 'dutch')
        clauses = language_clauses(text)
        # Must NOT infer 'any_of: [dutch, english]'; must be empty / unknown
        self.assertEqual(clauses, [])

        verification = {
            'status': 'verified',
            'source_url': 'https://example.com/job',
            'verified_at': '2026-10-24T12:00:00+00:00',
            'description': text,
            'full_description': True,
            'employer': 'Company NL',
            'location': 'Utrecht, Netherlands',
            'language_requirements': clauses,
            'posting_language': 'dutch',
        }
        checks = evaluate({'id': 9005, 'company': 'Company NL', 'title': 'Stagiair'}, self.profile, candidate=self.candidate, verification=verification)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'uncertain')
        self.assertEqual(lang_check['reason'], 'No verified evidence establishes a suitable working language.')
        self.assertNotEqual(checks['status'], 'rejected')  # Not rejected, but uncertain

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_atos_false_rejection_reproduction(self, mock_get):
        """Reproduce and verify fix for Atos #1785 / #1786 false rejection."""
        atos_description = (
            "Test Engineeren GB Cybersecurity  Atos Nederland  Zoekwoorden: ISTQB, Testing  "
            "Locatie: Groningen  Opleidingsniveau: Bachelor  Gepubliceerd op: 17/09/2026  "
            "Choose your future. Choose Atos. About Atos Group: Atos Group is a global leader "
            "in digital transformation with c. 67,000 employees. We are currently seeking a Test Engineer "
            "with expertise in testing lifecycle activities, automation frameworks, and tools. "
            "This role is perfect for individuals who thrive in Agile and Scrum environments. "
            "Tasks and Responsibilities: Plan, design, and execute test strategies, including creating "
            "and maintaining test scripts. Perform testing across web applications and REST APIs."
        )
        mock_get.return_value = json.dumps({
            'jvProfiles': {
                'nl': {
                    'description': atos_description,
                    'workingLanguageCodes': ['nl'],
                    'locations': [{'cityName': 'Groningen', 'countryCode': 'NL'}],
                }
            },
            'employer': {'name': 'Atos Nederland'},
        })
        verifier = VacancyVerifier(budget=10)
        job = {
            'id': 1785,
            'source': 'layer2_eures',
            'source_job_id': 'atos-1785',
            'company': 'Atos',
            'title': 'Test Engineer',
            'url': 'https://europa.eu/eures/portal/jv-se/jv-details/atos-1785',
            'description': atos_description,
            'location': 'Groningen, Netherlands',
        }
        res = verifier.verify(job)
        self.assertEqual(res['status'], 'verified')
        self.assertEqual(res['posting_language'], 'english')
        self.assertEqual(res['source_metadata']['working_language_codes'], ['nl'])
        # The language requirement must be English, NOT Dutch
        self.assertEqual(len(res['language_requirements']), 1)
        self.assertEqual(res['language_requirements'][0]['any_of'][0]['language'], 'english')

        # Run qualification engine
        checks = evaluate(job, self.profile, candidate=self.candidate, verification=res)
        lang_check = next(c for c in checks['checks'] if c['condition'] == 'language')
        self.assertEqual(lang_check['status'], 'pass')
        self.assertNotEqual(checks['status'], 'rejected')

    # -------------------------------------------------------------------------
    # Auxiliary Dutch & Retrieval Tests
    # -------------------------------------------------------------------------

    def test_dutch_unicode_and_accents(self):
        text = "Functie-eisen: Uitstekende beheersing van het Nederlands (C1) én Engels. Kennis van netwerken is een pré."
        clauses = language_clauses(text)
        langs = [opt['language'] for clause in clauses for opt in clause['any_of']]
        self.assertIn('dutch', langs)
        self.assertIn('english', langs)

    def test_dutch_preferred_pre_is_not_mandatory(self):
        text = (
            "Vereisten: Minimaal 3 jaar ervaring met cloud infrastructuren. "
            "Kennis van de Nederlandse taal is een pré / pluspunt."
        )
        clauses = language_clauses(text)
        dutch_mandatory = any(
            all(opt['language'] == 'dutch' for opt in c['any_of'])
            for c in clauses
        )
        self.assertFalse(dutch_mandatory)

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_layer2_arbeitnow_enrichment(self, mock_get):
        posting = {
            '@type': 'JobPosting',
            'hiringOrganization': {'name': 'Tech Corp NL'},
            'description': (
                '<p>Wij zoeken een Cloud Infrastructure Engineer voor ons platform team.</p>'
                '<p>Je hebt ruime ervaring met AWS, Kubernetes en Terraform. '
                'Goede beheersing van de Engelse taal is vereist.</p>'
            ),
        }
        mock_get.return_value = (
            '<script type="application/ld+json">' + json.dumps(posting) + '</script>'
        )
        job = {
            'id': 9991,
            'source': 'layer2_arbeitnow',
            'source_job_id': 'cloud-engineer-1',
            'company': 'Tech Corp NL',
            'title': 'Cloud Infrastructure Engineer',
            'url': 'https://www.arbeitnow.com/jobs/cloud-engineer-1',
            'description': 'Short stub',
            'location': 'Amsterdam, Netherlands',
        }
        res = VacancyVerifier(budget=10).verify(job)
        self.assertEqual(res['status'], 'verified')
        self.assertTrue(res['full_description'])
        self.assertIn('Kubernetes', res['description'])

    @patch('analyzer.qualification.verification.VacancyVerifier._get')
    def test_layer2_eures_substantial_description(self, mock_get):
        eures_text = "Detailed job posting content about network operations. " * 25 + "..."
        mock_get.return_value = json.dumps({
            'jvProfiles': {
                'en': {
                    'description': eures_text,
                    'workingLanguageCodes': ['en'],
                }
            },
            'employer': 'Eures Co',
        })
        verifier = VacancyVerifier(budget=10)
        job = {
            'id': 9993,
            'source': 'layer2_eures',
            'source_job_id': 'eures-12345',
            'company': 'Eures Co',
            'title': 'Network Operator',
            'url': 'https://europa.eu/eures/portal/jv-se/jv-details/12345',
            'description': 'Short stub',
            'location': 'Netherlands',
        }
        res = verifier.verify(job)
        self.assertEqual(res['status'], 'verified')
        self.assertTrue(res['full_description'])
        self.assertFalse(res.get('error'))

    def test_stub_without_enrichment_routes_to_pending_verification(self):
        stub_job = {
            'id': 9994,
            'source': 'layer2_adzuna',
            'company': 'Unknown Inc',
            'title': 'Engineer',
            'url': 'https://example.com/invalid',
            'description': 'Short stub 50 chars',
            'location': 'Netherlands',
        }
        mock_verifier = MagicMock()
        mock_verifier.remaining = 0
        mock_v_repo = MagicMock()
        mock_v_repo.verification.return_value = {}
        mock_c_repo = MagicMock()

        outcome = process_candidate(
            stub_job,
            self.profile,
            mock_verifier,
            mock_v_repo,
            mock_c_repo,
            analyze=MagicMock(),
        )
        self.assertEqual(outcome['outcome'], 'pending_verification')
        self.assertNotEqual(outcome['outcome'], 'rejected')


if __name__ == '__main__':
    unittest.main()
