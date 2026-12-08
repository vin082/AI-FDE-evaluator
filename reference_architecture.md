# GCP Reference Architecture: AI FDE Agentic Interview Assistant

## 1. Architecture Overview

This reference architecture specifies the production Google Cloud Platform (GCP) topology for hosting, securing, building, and operating the **AI FDE Agentic Interview Assistant**. It centers on serverless compute (**Cloud Run**), edge security (**Cloud Armor** + **Global External Application Load Balancer**), software supply-chain security (**Artifact Registry** + **CI/CD Pipelines**), centralized credential governance (**Secret Manager**), and managed AI/data services (**Vertex AI**, **Cloud SQL**, **Cloud Storage**, **Pub/Sub**).

---

## 2. GCP Production Topology Diagram

```mermaid
flowchart TB
    subgraph Internet["Public Internet & Enterprise IdP"]
        Cand["Candidate Browser"]
        Staff["Hiring Manager / Recruiter (Corporate OIDC)"]
        GH["Git Repository (GitHub / Cloud Source)"]
    end

    subgraph Edge["Perimeter & Ingress Security"]
        DNS["Cloud DNS + Managed TLS Certs"]
        GLB["Global External Application Load Balancer"]
        Armor["Cloud Armor Security Policy (WAF, Rate Limit, Adaptive DDoS)"]
        IAP["Identity-Aware Proxy (Admin Routes)"]
    end

    subgraph VPC["Custom VPC (Private Networking)"]
        subgraph RunTier["Cloud Run Services (Serverless)"]
            BFF["web-bff (Ingress: Internal & Load Balancer)"]
            Orch["orchestrator-service (Ingress: Internal)"]
            Ingest["ingestion-service (Ingress: Internal)"]
            Eval["evaluator-service (Ingress: Internal)"]
        end

        VPCEgress["Direct VPC Egress + Private Service Connect"]

        subgraph DataTier["Private Data & Messaging Plane"]
            SQL[("Cloud SQL PostgreSQL + pgvector (Private IP)")]
            GCS[("Cloud Storage (Resumes, Audit Exports)")]
            PS["Pub/Sub (Topics & Dead-Letter Queues)"]
        end
    end

    subgraph SecurityGov["Security, Secrets & Supply Chain"]
        Secrets["Secret Manager (JWT Keys, DB Creds, Webhook HMAC)"]
        KMS["Cloud KMS (CMEK Keys)"]
        IAM["IAM Least-Privilege Service Accounts"]
    end

    subgraph CICD["CI/CD & Evaluation Pipelines"]
        CB["Cloud Build (Build, Test, Trivy/Vuln Scan, Prompt Eval)"]
        AR["Google Cloud Artifact Registry (Docker + Python/Node)"]
        CD["Cloud Deploy (Staging -> Canary -> Prod Cloud Run)"]
    end

    subgraph AI["Vertex AI Platform"]
        Gemini["Vertex AI Gemini API (Streaming + Structured Output)"]
        ModelArmor["Vertex AI Model Armor / Safety Filters"]
    end

    subgraph Obs["Observability & Governance"]
        Logging["Cloud Logging"]
        Monitoring["Cloud Monitoring & Alerts"]
        Trace["Cloud Trace"]
    end

    Cand --> DNS --> GLB --> Armor --> BFF
    Staff --> DNS --> GLB --> Armor --> IAP --> BFF

    BFF --> Orch
    BFF --> Ingest
    Orch --> VPCEgress
    Ingest --> VPCEgress
    Eval --> VPCEgress

    VPCEgress --> SQL
    VPCEgress --> GCS
    Orch --> PS --> Eval

    Orch --> ModelArmor --> Gemini
    Ingest --> Gemini
    Eval --> Gemini

    BFF -.-> Secrets
    Orch -.-> Secrets
    Ingest -.-> Secrets
    Eval -.-> Secrets

    SQL -.-> KMS
    GCS -.-> KMS

    GH --> CB --> AR --> CD --> RunTier
    RunTier -.-> Logging
    RunTier -.-> Monitoring
    RunTier -.-> Trace
```

---

## 3. Core GCP Services & Configuration Blueprint

### 3.1 Perimeter & Ingress: Global Load Balancer + Cloud Armor
- **Global External Application Load Balancer (HTTPS):**
  - Terminates TLS 1.2/1.3 using Google-managed SSL certificates.
  - Routes `/api/v1/candidate/*` and `/` to `web-bff` via Serverless NEG (Network Endpoint Group).
  - Routes `/admin/*` and `/api/v1/admin/*` through **Identity-Aware Proxy (IAP)** enforcing corporate OIDC authentication before reaching `web-bff`.
- **Google Cloud Armor Policy:**
  - **Preconfigured WAF Rules:** Enforce OWASP ModSecurity Core Rule Set (`xss-v33-stable`, `sqli-v33-stable`, `rce-v33-stable`, `protocolattack-v33-stable`).
  - **Rate Limiting / Throttling:** Per-IP rate limits on `/api/v1/candidate/session/turns` (e.g., max 30 requests/min per IP, ban/throttle on burst) to block automated scraping or LLM-cost exhaustion attacks.
  - **Adaptive Protection:** Enable Cloud Armor Adaptive Protection for ML-based Layer 7 DDoS detection.
  - **Geo / Bot Controls:** Optional geo-fencing or reCAPTCHA Enterprise integration on session start if suspicious bot traffic spikes.

### 3.2 Serverless Compute: Google Cloud Run
All application services run as stateless, containerized services on **Cloud Run (2nd gen execution environment)** with **Direct VPC Egress** and **no public unauthenticated access** (`--ingress=internal-and-cloud-load-balancing` for `web-bff`, and `--ingress=internal` for backend services).

| Cloud Run Service | Responsibility | Min / Max Instances | Concurrency & Timeout | Dedicated Service Account |
| :--- | :--- | :--- | :--- | :--- |
| `web-bff` | Next.js / React frontend + BFF proxy, SSE streaming | `min=1` (prod), `max=50` | Concurrency `80`, Timeout `300s` | `sa-web-bff@...` |
| `orchestrator-service` | Google ADK agent runtime, Turn Critic, Vertex AI streaming | `min=1` (prod), `max=100` | Concurrency `20`, Timeout `300s` | `sa-orchestrator@...` |
| `ingestion-service` | Resume parsing (PDF/DOCX), Experience Dossier extraction | `min=0`, `max=20` | Concurrency `10`, Timeout `180s` | `sa-ingestion@...` |
| `evaluator-service` | Pub/Sub push subscriber, rubric scoring, ATS webhook dispatch | `min=0`, `max=20` | Concurrency `5`, Timeout `300s` | `sa-evaluator@...` |

- **Service-to-Service Auth:** Internal calls (`web-bff` -> `orchestrator-service`, Pub/Sub -> `evaluator-service`) use Cloud Run IAM (`roles/run.invoker`) with OIDC identity tokens—zero open internal ports.
- **CPU Allocation:** `orchestrator-service` and `web-bff` keep CPU allocated during active SSE streaming; background workers use request-based billing to scale cleanly to zero.

### 3.3 Artifact Management: Google Cloud Artifact Registry
- **Repository Structure (Regional, e.g., `us-central1-docker.pkg.dev/<project>/fde-assistant`):**
  - `Docker` repository for immutable, SHA256-pinned container images (`web-bff`, `orchestrator-service`, `ingestion-service`, `evaluator-service`).
  - Optional `Python` / `npm` virtual repositories to cache upstream dependencies and prevent supply-chain dependency confusion attacks.
- **Vulnerability Scanning & Binary Authorization:**
  - Enable **Artifact Analysis** (on-push container vulnerability scanning) to fail pipelines on `CRITICAL`/`HIGH` CVEs.
  - Enforce **Binary Authorization** in production so Cloud Run only deploys images signed by the trusted Cloud Build pipeline.
- **Cleanup Policies:** Retain last 10 tagged release versions and purge untagged digest layers older than 14 days to control storage costs.

### 3.4 Secrets & Key Governance: Google Cloud Secret Manager
Zero secrets are baked into container images, Terraform state literals, or Git repositories.

| Secret Name | Consumed By | Rotation / Policy |
| :--- | :--- | :--- |
| `candidate-jwt-signing-key` | `web-bff`, `orchestrator-service` | Asymmetric ES256 keypair; rotate every 90 days with dual-key grace window |
| `cloudsql-app-credentials` | `orchestrator`, `ingestion`, `evaluator` | IAM DB Auth preferred; fallback DB user password rotated every 30 days |
| `ats-webhook-hmac-secret` | `evaluator-service`, `web-bff` | HMAC-SHA256 signing secret for ATS webhook verification |
| `internal-pii-hash-salt` | `ingestion-service` | Used for pseudonymized analytics/email hashing |

- **Access Pattern:** Secrets are mounted via Cloud Run native Secret Manager volume/env bindings or fetched at runtime with `roles/secretmanager.secretAccessor` scoped **per-secret** to each service's dedicated Service Account.

### 3.5 AI & Guardrails: Vertex AI
- **Model Access via IAM (No Static API Keys):** Cloud Run services authenticate to **Vertex AI** endpoints using their attached IAM Service Account (`roles/aiplatform.user`) over Private Service Connect / Google Private Access.
- **Model Tiering for Cost & Latency Optimization:**
  - *Turn Critic / Prompt-Injection Classifier / Ingestion Extraction:* Fast, low-latency model tier (e.g., Gemini Flash).
  - *Interviewer Persona & Deep Post-Interview Evaluator:* High-reasoning model tier (e.g., Gemini Pro) for nuanced architectural probing and rubric citation accuracy.
- **Safety & Model Armor:** Enforce prompt-injection detection, PII redaction filters on logs, and strict structured JSON schemas for scoring outputs.

### 3.6 Data, Storage & Eventing
- **Cloud SQL (PostgreSQL 16 + `pgvector`):**
  - Private IP only (accessed via Direct VPC Egress + Cloud SQL Auth Proxy / Private Service Connect).
  - Regional High Availability (HA) enabled in production with automated daily backups and Point-in-Time Recovery (PITR).
  - Stores sessions, turn checkpoints, versioned rubrics, dossiers, and scorecards.
- **Cloud Storage (GCS):**
  - Bucket `fde-resumes-<env>` (Uniform bucket-level access, Public Access Prevention enforced, CMEK encrypted, lifecycle auto-delete after retention window).
  - Bucket `fde-scorecard-exports-<env>` for generated PDF/JSON reports.
- **Cloud Pub/Sub:**
  - Topic `interview-ingestion-jobs` -> push subscription to `ingestion-service`.
  - Topic `interview-evaluation-jobs` -> push subscription to `evaluator-service` with exponential backoff retry and a **Dead-Letter Queue (DLQ)** topic + Cloud Monitoring alert.
- **Cloud Scheduler:**
  - Daily retention enforcement job triggering cleanup of expired candidate PII per policy.

---

## 4. CI/CD & Agent Evaluation Pipelines

```mermaid
flowchart LR
    Commit["PR / Merge to Main"] --> UnitTests["Cloud Build: Lint, Unit Tests & Static Analysis"]
    UnitTests --> AgentEval["Golden Dataset Agent & Rubric Eval Gate"]
    AgentEval --> BuildScan["Build Distroless Images & Artifact Analysis Scan"]
    BuildScan --> PushAR["Push Signed Images to Artifact Registry"]
    PushAR --> DeployStage["Cloud Deploy: Deploy to Staging Cloud Run"]
    DeployStage --> SmokeTest["Automated E2E & Prompt-Injection Smoke Tests"]
    SmokeTest --> Approval["Manual / Policy Gate"]
    Approval --> CanaryProd["Cloud Deploy: Prod Canary (10% -> 100% Traffic)"]
```

### 4.1 Pipeline Stages (Cloud Build + Cloud Deploy)
1. **CI Validation Pipeline (On PR & Merge):**
   - Python/TypeScript linting, type checking, unit tests, and Terraform `plan` / `tfsec` checks.
   - **LLM / Agent Regression Evaluation Gate:** Runs deterministic simulation harness against synthetic candidate personas (e.g., *Strong FDE*, *Surface-Level Buzzword Candidate*, *Prompt-Injector*, *Cheater Giving Generic LLM Answers*) to verify that:
     - Questions stay anchored to the mock resume.
     - Prompt injection attempts fail safely.
     - Evaluator outputs valid cited JSON within rubric variance bounds.
2. **Container Build & Supply Chain Pipeline:**
   - Multi-stage distroless/slim Docker builds triggered in **Cloud Build**.
   - Images pushed to **Artifact Registry**; **Artifact Analysis** checks for critical CVEs; **Binary Authorization** attestation signed.
3. **CD Promotion Pipeline (Cloud Deploy):**
   - **Dev -> Staging:** Automatic rollout to Staging Cloud Run revisions, followed by integration + smoke tests.
   - **Staging -> Production:** Approval gate + **Cloud Run traffic-split canary** (route 10% traffic to new revision, monitor p95 latency/5xx/eval error rate for 15 minutes, then promote to 100% or auto-rollback).

---

## 5. Networking & IAM Isolation

| Boundary | Control Mechanism |
| :--- | :--- |
| **Internet -> App** | Only Global HTTPS LB IP reaches `web-bff`; Cloud Armor filters malicious payloads and rate-limits IPs. |
| **Service -> Service** | `orchestrator`, `ingestion`, and `evaluator` set to `ingress=internal`; require OIDC IAM `run.invoker`. |
| **App -> Database/GCS** | Cloud SQL has no public IP; reachable only via Direct VPC Egress inside private subnet. |
| **App -> Secrets** | Per-secret IAM bindings (`roles/secretmanager.secretAccessor`); no wildcard project-level secret access. |
| **Environment Isolation** | Separate GCP Projects (`fde-assistant-dev`, `fde-assistant-staging`, `fde-assistant-prod`) managed via Terraform. |

---

## 6. Observability, FinOps & Reliability

- **Structured Telemetry (Cloud Logging & Cloud Trace):**
  - Propagate `session_id`, `turn_index`, `rubric_version`, and `model_version` across every log entry and OpenTelemetry span from `web-bff` -> `orchestrator` -> `Vertex AI`.
  - Redact raw PII (candidate email/phone) before writing application logs.
- **Key SLOs & Cloud Monitoring Alerts:**
  - *Conversational Latency:* Alert if `orchestrator-service` p95 first-token latency > `4.5s` for 5 minutes.
  - *Error Budget:* Alert if HTTP 5xx rate > `1%` or Pub/Sub DLQ message count > `0`.
  - *Security Anomaly:* Alert on spike in Cloud Armor `403`/`429` blocks or elevated prompt-injection critic triggers.
  - *Cost Guardrail (FinOps):* Track token consumption per `session_id`; enforce max turn/token ceiling per interview and GCP Billing budget alerts at 50%, 80%, and 100%.

---

## 7. Recommended Repository & IaC Layout

```text
.
├── docs/
│   ├── requirements.md
│   ├── high_level_design.md
│   └── reference_architecture.md
├── infra/terraform/
│   ├── modules/
│   │   ├── networking/          # VPC, Private Service Connect, Cloud DNS
│   │   ├── security/            # Cloud Armor, IAP, KMS, Secret Manager, IAM
│   │   ├── data/                # Cloud SQL (pgvector), GCS, Pub/Sub
│   │   ├── compute/             # Cloud Run services + Serverless NEGs + GLB
│   │   └── cicd/                # Artifact Registry, Cloud Build triggers, Cloud Deploy
│   └── environments/
│       ├── dev/
│       ├── staging/
│       └── prod/
├── services/
│   ├── web-bff/                 # Candidate chat UI + Hiring Manager console + BFF
│   ├── orchestrator/            # Stateful Google ADK interviewer + Turn Critic
│   ├── ingestion/               # Resume parser + Candidate Experience Dossier builder
│   └── evaluator/               # Async rubric scorer + evidence citation generator
└── evals/
    ├── personas/                # Synthetic candidate profiles (strong, weak, adversarial)
    └── run_evals.py             # CI regression gate for prompts & rubrics
```
