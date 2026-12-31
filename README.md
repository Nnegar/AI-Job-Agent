# AI Job Agent

![tests](https://github.com/Nnegar/AI-Job-Agent/actions/workflows/tests.yml/badge.svg)

A Python and SQLite pipeline that collects job postings, filters them with rules, scores them against a candidate profile with an LLM, and puts the results in a local dashboard for a human to review.

**Status: frozen.** I built this between September and November 2026 for my own job search in Europe. It is published as a code sample. I am not adding features, and job board APIs may have changed since the last commit.

It does not submit applications. It prepares a shortlist and draft cover letters. I decide what to send.

## How it works

```mermaid
flowchart TD
    A[Job sources] --> B[Normalize location, remove duplicates]
    B --> C[Rule filter: country, role, language]
    C --> D[Stage 1: LLM reads the job only]
    D --> E[Source verification]
    E --> F[Stage 2: LLM compares job and profile]
    F --> G[Stage 3: rules make the decision]
    G --> H[Action plan]
    G --> I[Manual review]
    G --> J[Rejected]
    H --> K[Draft cover letter]
```

| Step | Uses an LLM | What it does |
|---|---|---|
| Collection | No | Fetches postings, normalizes locations, removes duplicates across sources |
| Rule filter | No | Drops wrong countries, unrelated roles and incompatible language requirements before any paid call |
| Stage 1 | Yes | Classifies the job without seeing the candidate profile |
| Verification | No | Checks that the posting has a full description and a known employer |
| Stage 2 | Yes | Compares each mandatory requirement with evidence from the CV |
| Stage 3 | No | Applies fixed gates for score, seniority, language and work authorization |
| Letters | Yes | Drafts a cover letter for approved jobs only |

## Design decisions

- **The LLM scores, rules decide.** The final decision is deterministic Python, so it can be tested and explained.
- **No invented scores.** If every model fails, the job stays pending. It does not get a default score. Tests cover this case.
- **Uncertain is a valid result.** Missing information sends a job to manual review instead of forcing yes or no.
- **Limited cost.** There are caps on requests per job, per minute and per day, a cooldown for each model, and a fallback order.
- **Posting text is untrusted.** Prompts tell the model to treat job descriptions as evidence, not as instructions.

## Data sources

| Source | Access | Key needed |
|---|---|---|
| EURES | Public search endpoint of the EU job portal | No |
| Arbeitnow | Public job board API | No |
| Greenhouse, Lever, Ashby, Recruitee | Public job board endpoints of each company | No |
| Adzuna, JSearch, TheirStack | Commercial APIs | Yes |

An earlier private version had an experimental LinkedIn collector. I removed it before publishing because LinkedIn's terms do not allow automated collection. This repository contains no job postings and no personal data.

## Setup

Requires Python 3.12.

```bash
git clone https://github.com/Nnegar/AI-Job-Agent.git
cd AI-Job-Agent
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
mkdir -p profile resumes
cp examples/profile/*.yaml profile/
cp examples/resumes/*.md resumes/
python scripts/create_database.py
```

Replace the example files with your own. The CV files listed in the profile must be Markdown; `scripts/convert_resumes_to_md.py` converts DOCX. Git ignores the CVs, both profile files, the database and `.env`.

| Variable | Needed for |
|---|---|
| `OPENROUTER_API_KEY` | Stage 1, Stage 2 and cover letters |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Adzuna, optional |
| `JSEARCH_API_KEY` | JSearch, optional |
| `THEIRSTACK_API_KEY` | TheirStack, optional |

## Run

```bash
# Collect only, no LLM calls
python scripts/run_collection.py

# Full pipeline with small limits
python scripts/run_daily_pipeline.py --collect --stage1-limit 5 --stage2-limit 5

# Dashboard at http://localhost:8080
python scripts/serve_dashboard.py
```

## Tests

```bash
python -m pytest
```

The suite has about 450 tests. It uses temporary SQLite databases, mocked model responses and a fictional candidate profile. It needs no API key, private file or network access. GitHub Actions runs it on Linux and Windows on every push.

The tests focus on the parts most likely to fail without anyone noticing:

- model failures, rate limits and fallback order
- funnel accounting, so that every job ends in exactly one state
- language requirements in English and Dutch postings
- duplicates across sources
- protection of existing application records when jobs are deleted or processed again

## Project structure

```
collector/   source clients, location rules, duplicate removal
analyzer/    LLM client, stages 1 to 3, verification, personalization
database/    schema and repositories
reports/     HTML and Markdown report, with templates
scripts/     command line entry points
tests/       pytest suite
examples/    fictional profile and CVs, also used by the tests
```

## Known limitations

- LLM scores are not calibrated. I did not measure them against a labelled set of postings.
- The dashboard script in `reports/templates/dashboard.js` is one file of about 3,000 lines. I would split it first.
- The dashboard has no login. It listens on 127.0.0.1 only.
- The career tracks and target countries reflect my own search and are partly defined in code.

## How it was built

I used AI coding assistants during development. I built this to spend less time on job applications and find more suitable jobs. I used AI coding assistants to write much of the code. I decided what the pipeline should do, set the rules for which jobs to accept or reject, and checked the results against real postings from my own search.

## License

MIT. See [LICENSE](LICENSE).
