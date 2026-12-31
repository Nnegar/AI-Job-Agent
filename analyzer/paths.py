"""Locations of the private candidate files.

JOB_AGENT_DATA_DIR points to a folder that contains profile/ and resumes/.
It defaults to the project root. The test suite points it at tests/fixtures.
"""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("JOB_AGENT_DATA_DIR") or PROJECT_ROOT).resolve()

CAREER_PROFILE_PATH = DATA_DIR / "profile" / "career_profile.yaml"
PERSONAL_PROFILE_PATH = DATA_DIR / "profile" / "personal_profile.yaml"
RESUMES_DIR = DATA_DIR / "resumes"
