-- =====================================================
-- Jobs collected from job sources
-- =====================================================

CREATE TABLE IF NOT EXISTS jobs (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    source TEXT NOT NULL,

    source_job_id TEXT NOT NULL,

    company TEXT,

    title TEXT,

    location TEXT,

    country TEXT,
    city TEXT,
    location_raw TEXT,
    remote_type TEXT,
    source_layer TEXT,
    monitoring_method TEXT,
    provider TEXT,
    company_id INTEGER,
    pre_ai_classification TEXT,
    pre_ai_relevance_signal TEXT,

    url TEXT UNIQUE,

    description TEXT,

    requirements TEXT,

    posted_at TEXT,

    collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(source, source_job_id)
);



-- =====================================================
-- Stage 1 AI Job Intelligence Analysis
-- Understands the job itself, without candidate profile
-- =====================================================

CREATE TABLE IF NOT EXISTS job_ai_analysis (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    relevance_score INTEGER,

    career_tracks TEXT,

    role_category TEXT,

    seniority TEXT,

    location_assessment TEXT,

    summary TEXT,

    why_relevant TEXT,

    concerns TEXT,

    recommendation TEXT,

    model TEXT,

    required_languages TEXT DEFAULT '[]',

    preferred_languages TEXT DEFAULT '[]',

    language_status TEXT DEFAULT 'compatible',

    language_reason TEXT,

    rejection_category TEXT,

    source_verification_reason TEXT,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id)
);



-- =====================================================
-- Stage 2 Candidate-to-Job Fit Analysis
-- Evaluates candidate profile against job intelligence
-- =====================================================

CREATE TABLE IF NOT EXISTS candidate_job_analysis (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    match_score INTEGER,

    technical_fit_score INTEGER,

    career_track_fit_score INTEGER,

    career_growth_score INTEGER,

    ai_resilience_score INTEGER,

    mandatory_requirements TEXT,
    requirements_complete INTEGER,
    analysis_profile_fingerprint TEXT,
    analysis_vacancy_fingerprint TEXT,

    seniority_fit TEXT,

    location_fit TEXT,

    primary_track TEXT,

    strengths TEXT,

    skill_gaps TEXT,

    concerns TEXT,

    reasoning TEXT,

    model TEXT,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id)
);

-- =====================================================
-- Stage 3 Final Application Filter & Priority Decisions
-- =====================================================

CREATE TABLE IF NOT EXISTS job_stage3_analysis (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    decision TEXT NOT NULL,

    priority TEXT NOT NULL,

    final_score REAL NOT NULL,

    application_method TEXT NOT NULL,

    readiness TEXT NOT NULL,

    decision_reasons TEXT NOT NULL,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id)
);




-- =====================================================
-- Application tracking
-- =====================================================

CREATE TABLE IF NOT EXISTS applications (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    status TEXT DEFAULT 'discovered',

    origin TEXT DEFAULT 'pipeline',

    manual_track TEXT,

    cv_used TEXT,

    application_url TEXT,

    applied_date TIMESTAMP,

    notes TEXT,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id)
);



-- =====================================================
-- Cover Letter Drafts & Personalization
-- =====================================================

CREATE TABLE IF NOT EXISTS cover_letter_drafts (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    recommended_cv TEXT NOT NULL,

    letter_text TEXT NOT NULL,

    review_status TEXT NOT NULL
        DEFAULT 'draft'
        CHECK (
            review_status IN (
                'draft',
                'needs_revision',
                'approved'
            )
        ),

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id)
);



-- =====================================================
-- Market Intelligence & Skill Demand Tracking
-- =====================================================

CREATE TABLE IF NOT EXISTS job_market_skills (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id INTEGER NOT NULL,

    skill_name TEXT NOT NULL,

    category TEXT NOT NULL,

    is_gap INTEGER NOT NULL DEFAULT 0,

    context TEXT,

    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY(job_id)
        REFERENCES jobs(id),

    UNIQUE(job_id, skill_name, is_gap)
);

CREATE INDEX IF NOT EXISTS idx_market_skills_name ON job_market_skills(skill_name);
CREATE INDEX IF NOT EXISTS idx_market_skills_gap ON job_market_skills(is_gap);
CREATE INDEX IF NOT EXISTS idx_market_skills_category ON job_market_skills(category);



-- =====================================================
-- Source Synchronization & Capped Lookback State
-- =====================================================

CREATE TABLE IF NOT EXISTS source_sync_state (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    source TEXT NOT NULL,

    target TEXT NOT NULL,

    last_pull_at TIMESTAMP NOT NULL,

    jobs_collected INTEGER DEFAULT 0,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(source, target)
);

CREATE TABLE IF NOT EXISTS job_verifications (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id), details_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_qualifications (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id), status TEXT NOT NULL,
 profile_fingerprint TEXT NOT NULL, evaluated_at TEXT NOT NULL, checks_json TEXT NOT NULL
);

-- =====================================================
-- Layer 2 Evidence-Based Company Discovery & Monitoring
-- =====================================================

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    primary_country TEXT NOT NULL,
    website_url TEXT,
    career_page_url TEXT,
    ats_provider TEXT,
    ats_identifier TEXT,
    monitoring_status TEXT NOT NULL DEFAULT 'discovered',
    qualification_category TEXT NOT NULL DEFAULT 'B',
    qualification_reason TEXT,
    monitoring_priority INTEGER NOT NULL DEFAULT 50,
    discovery_source TEXT NOT NULL DEFAULT 'layer1',
    is_agency INTEGER NOT NULL DEFAULT 0,
    total_vacancies_found INTEGER NOT NULL DEFAULT 0,
    last_monitored_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_companies_status ON companies(monitoring_status);
CREATE INDEX IF NOT EXISTS idx_companies_priority ON companies(monitoring_priority);
CREATE INDEX IF NOT EXISTS idx_companies_country ON companies(primary_country);
CREATE INDEX IF NOT EXISTS idx_companies_ats ON companies(ats_provider, ats_identifier);

CREATE TABLE IF NOT EXISTS company_discovery_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    trigger_type TEXT NOT NULL,
    job_title TEXT,
    job_country TEXT,
    language_status TEXT,
    relevance_score REAL,
    rejection_reason TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_evidence_company ON company_discovery_evidence(company_id);
CREATE INDEX IF NOT EXISTS idx_evidence_trigger ON company_discovery_evidence(trigger_type);

