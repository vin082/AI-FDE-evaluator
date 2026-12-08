terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# 1. Google Cloud Artifact Registry (Docker)
resource "google_artifact_registry_repository" "fde_repo" {
  location      = var.region
  repository_id = "fde-assistant"
  description   = "Container images for AI FDE Agentic Interview Assistant"
  format        = "DOCKER"
}

# 2. Secret Manager Secrets (values populated out-of-band / via CI)
resource "google_secret_manager_secret" "candidate_jwt_key" {
  secret_id = "candidate-jwt-signing-key"
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "cloudsql_app_dsn" {
  secret_id = "cloudsql-app-dsn"
  replication {
    auto {}
  }
}

# 3. Dedicated Least-Privilege Service Accounts
locals {
  services = ["web-bff", "orchestrator", "ingestion", "evaluator"]
}

resource "google_service_account" "svc_accounts" {
  for_each     = toset(local.services)
  account_id   = "sa-${each.key}-${var.environment}"
  display_name = "AI FDE ${each.key} (${var.environment})"
}

resource "google_project_iam_member" "vertex_user" {
  for_each = toset(["orchestrator", "ingestion", "evaluator"])
  project  = var.project_id
  role     = "roles/aiplatform.user"
  member   = "serviceAccount:${google_service_account.svc_accounts[each.key].email}"
}

# 4. GCS Bucket for Resumes & Scorecard Exports (Public Access Prevention + Uniform Access)
resource "google_storage_bucket" "artifacts" {
  name                        = "fde-interview-artifacts-${var.project_id}-${var.environment}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    condition {
      age = 180
    }
    action {
      type = "Delete"
    }
  }
}

# 5. Pub/Sub Evaluation Topic + Dead Letter Topic
resource "google_pubsub_topic" "eval_dlq" {
  name = "interview-evaluation-dlq-${var.environment}"
}

resource "google_pubsub_topic" "eval_jobs" {
  name = "interview-evaluation-jobs-${var.environment}"
}

# 6. Cloud Armor Security Policy (WAF + Rate Limiting)
resource "google_compute_security_policy" "fde_armor" {
  name        = "fde-interview-armor-${var.environment}"
  description = "OWASP WAF and rate-limiting policy protecting web-bff"

  rule {
    action   = "deny(403)"
    priority = 1000
    match {
      expr {
        expression = "evaluatePreconfiguredWaf('sqli-v33-stable') || evaluatePreconfiguredWaf('xss-v33-stable')"
      }
    }
    description = "Block SQLi and XSS payloads"
  }

  rule {
    action   = "throttle"
    priority = 2000
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      rate_limit_threshold {
        count        = 60
        interval_sec = 60
      }
    }
    description = "Rate-limit candidate chat bursts per IP"
  }

  rule {
    action   = "allow"
    priority = 2147483647
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    description = "Default allow"
  }
}
