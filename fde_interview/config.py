"""Application configuration loaded from environment variables (.env locally, Cloud Run / Secret Manager in GCP)."""

import os
from dotenv import load_dotenv

load_dotenv()

# GCP & Vertex AI
PROJECT_ID = os.getenv("PROJECT_ID", "")
LOCATION = os.getenv("LOCATION", "global")
GCS_BUCKET_NAME = os.getenv("GCS_BUCKET_NAME", "")
LOCAL_ARTIFACT_DIR = os.getenv("LOCAL_ARTIFACT_DIR", "./local_artifacts")

# Database (SQLite locally; Cloud SQL PostgreSQL URI in Cloud Run)
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./fde_interview_local.db")

# Models (Vertex AI Gemini via Google ADK / google-genai)
LLM_MODEL_NAME = os.getenv("LLM_MODEL_NAME", "gemini-3-flash-preview")
PRO_MODEL_NAME = os.getenv("PRO_MODEL_NAME", "gemini-3.1-pro-preview")
USE_MOCK_LLM = os.getenv("USE_MOCK_LLM", "true").strip().lower() == "true"

# Guardrails (model_armor | heuristic | none)
GUARDRAIL_PROVIDER = os.getenv("GUARDRAIL_PROVIDER", "heuristic")
MODEL_ARMOR_LOCATION = os.getenv("MODEL_ARMOR_LOCATION", "us")
MODEL_ARMOR_TEMPLATE_ID = os.getenv("MODEL_ARMOR_TEMPLATE_ID", "fde-interview-guardrail")
GUARDRAIL_FAIL_OPEN_INPUT = os.getenv("GUARDRAIL_FAIL_OPEN_INPUT", "false").strip().lower() == "true"
GUARDRAIL_FAIL_OPEN_OUTPUT = os.getenv("GUARDRAIL_FAIL_OPEN_OUTPUT", "true").strip().lower() == "true"

# Security & Auth (JWT_SECRET & ADMIN_ACCESS_TOKEN mounted from Secret Manager in Cloud Run)
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-change-in-secret-manager").strip()
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
CANDIDATE_TOKEN_TTL_HOURS = int(os.getenv("CANDIDATE_TOKEN_TTL_HOURS", "72"))
ADMIN_ACCESS_TOKEN = os.getenv("ADMIN_ACCESS_TOKEN", "").strip()
ADMIN_BYPASS_DEV_AUTH = os.getenv("ADMIN_BYPASS_DEV_AUTH", "true").strip().lower() == "true"
ALLOWED_STAFF_EMAILS = {
    e.strip().lower() for e in os.getenv("ALLOWED_STAFF_EMAILS", "").split(",") if e.strip()
}

# Interview Timeboxing (seconds)
SOFT_WRAP_SECONDS = int(os.getenv("SOFT_WRAP_SECONDS", str(35 * 60)))
HARD_STOP_SECONDS = int(os.getenv("HARD_STOP_SECONDS", str(45 * 60)))
MAX_PROBES_PER_PROJECT = int(os.getenv("MAX_PROBES_PER_PROJECT", "3"))

# Pub/Sub & Inter-service URLs (empty => in-process routing for local MVP)
PUBSUB_EVAL_TOPIC = os.getenv("PUBSUB_EVAL_TOPIC", "interview-evaluation-jobs")
ORCHESTRATOR_URL = os.getenv("ORCHESTRATOR_URL", "").rstrip("/")
INGESTION_URL = os.getenv("INGESTION_URL", "").rstrip("/")
EVALUATOR_URL = os.getenv("EVALUATOR_URL", "").rstrip("/")

# Enterprise ATS Webhooks & PII Governance (Phase 2)
ATS_WEBHOOK_URL = os.getenv("ATS_WEBHOOK_URL", "").strip()
ATS_WEBHOOK_HMAC_SECRET = os.getenv("ATS_WEBHOOK_HMAC_SECRET", "").strip()
PII_RETENTION_DAYS = int(os.getenv("PII_RETENTION_DAYS", "90"))


def check_gcp_config() -> None:
    """Validate mandatory GCP settings when running in non-mock cloud mode."""
    if USE_MOCK_LLM:
        return
    missing = [
        name
        for name, val in [
            ("PROJECT_ID", PROJECT_ID),
            ("LOCATION", LOCATION),
        ]
        if not val
    ]
    if missing:
        raise ValueError(f"Missing required GCP configuration: {', '.join(missing)}")
