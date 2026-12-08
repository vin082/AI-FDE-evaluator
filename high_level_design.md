# High-Level Design (HLD): AI FDE Agentic Interview Assistant

## 1. Design Philosophy & Core Principles

1. **Experience-Anchored, Not Trivia-Based:** Generic questions invite memorized or LLM-generated answers. Every interview session is dynamically personalized around a **Candidate Experience Graph** extracted from the candidate's resume, portfolio, and stated claims.
2. **Separation of Concerns Between Interviewing and Grading:** The **Interviewer Agent** optimizes for natural conversation, curiosity, and adaptive probing, while a decoupled **Evaluator Agent** independently scores the complete transcript against a strict, versioned rubric with verbatim citations.
3. **Stateful Multi-Agent Orchestration:** Rather than a single monolithic prompt, the interview is governed by an explicit **state machine** built with **Google Agent Development Kit (ADK)** on Cloud Run (see [ADR-001](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/adr_001_google_adk_orchestration.md)) that tracks competency coverage, depth reached per claim, contradictions, and remaining time budget.
4. **Serverless, Elastic, Zero-Trust GCP Native:** Built on **Cloud Run** microservices fronted by **Cloud Load Balancing + Cloud Armor**, with container provenance in **Artifact Registry**, secrets in **Secret Manager**, and automated **CI/CD Pipelines**.
5. **Human-in-the-Loop Governance:** The assistant accelerates screening and structures signal, while human hiring managers retain final hiring authority with full transcript and rubric transparency.

---

## 2. Logical System Overview

```mermaid
flowchart TB
    subgraph Clients["External & Internal Users"]
        Cand["Candidate Browser (Web Chat UI)"]
        HM["Hiring Manager / Recruiter Portal"]
        ATS["External ATS (Webhook / API)"]
    end

    subgraph Edge["Edge Security & Routing (GCP)"]
        GLB["Global External HTTPS Load Balancer"]
        Armor["Cloud Armor (WAF, Rate Limit, Bot Defense)"]
        IAP["Identity-Aware Proxy / Auth"]
    end

    subgraph AppTier["Cloud Run Services"]
        WebUI["Web Frontend / BFF Service"]
        Orchestrator["Interview Orchestrator & Agent Runtime"]
        Ingestion["Resume & Experience Ingestion Service"]
        Evaluator["Post-Interview Evaluator & Scorecard Worker"]
    end

    subgraph AI["AI & Guardrails Layer"]
        VertexLLM["Vertex AI (Gemini Reasoning & Streaming)"]
        Guard["Prompt-Injection & Output Guardrails"]
    end

    subgraph Data["Persistence & Messaging"]
        GCS["Cloud Storage (Resumes, Exports)"]
        SQL["Cloud SQL PostgreSQL + pgvector (Sessions, Turns, Rubrics)"]
        PubSub["Pub/Sub (Async Events: Ingest, Evaluate, Notify)"]
        Secrets["Secret Manager (Keys, JWT, DB Creds)"]
    end

    Cand --> GLB --> Armor --> WebUI
    HM --> GLB --> Armor --> IAP --> WebUI
    ATS <--> GLB

    WebUI <--> Orchestrator
    WebUI --> Ingestion
    Orchestrator <--> Guard <--> VertexLLM
    Orchestrator <--> SQL
    Ingestion --> GCS
    Ingestion --> VertexLLM
    Ingestion --> SQL

    Orchestrator --> PubSub --> Evaluator
    Evaluator <--> VertexLLM
    Evaluator <--> SQL
    Evaluator --> ATS

    Orchestrator -.-> Secrets
    Ingestion -.-> Secrets
    Evaluator -.-> Secrets
```

---

## 3. Core Subsystems & Component Design

### 3.1 Web Frontend & BFF (`web-bff` on Cloud Run)
- **Candidate Chat Interface:** Real-time Server-Sent Events (SSE) or WebSocket streaming chat UI with consent banner, session timer, markdown/diagram-friendly code blocks, and non-invasive integrity telemetry hooks (paste-size metadata, turn latency).
- **Hiring Manager / Recruiter Console:** Displays candidate pipeline status, extracted experience dossier, competency radar/scores, verbatim evidence links, integrity advisories, and human override controls.
- **BFF Responsibilities:** Validates candidate session JWTs (or corporate OIDC tokens via IAP for staff), strips sensitive internal fields (rubric weights, hidden probe plans) from candidate responses, and proxies chat turns to the Orchestrator.

### 3.2 Experience Ingestion & Dossier Builder (`ingestion-service` on Cloud Run)
Executed asynchronously when a recruiter invites a candidate (or upon resume upload), *before* the candidate starts the chat:
1. **Document Parsing:** Extracts clean text from PDF/DOCX resumes stored in Cloud Storage.
2. **Experience Graph Extraction (LLM Structured Output):** Produces a structured JSON **Candidate Experience Dossier**:
   - **Projects & Roles:** Organization, role title, timeframe, team context.
   - **Technical Claims:** Frameworks, models, retrieval architectures, infra/cloud services, data volume, latency/accuracy claims.
   - **Ambiguities & Verification Targets:** Unclear ownership ("we built" vs. "I owned"), missing metrics, or buzzword-heavy bullets needing deep probing.
   - **Seeded Client Scenario Hooks:** 2–3 realistic FDE-style pivot scenarios anchored directly in the candidate's past project domains (e.g., healthcare RAG compliance pivot, e-commerce latency/cost spike).

### 3.3 Agentic Interview Orchestrator (`orchestrator-service` on Cloud Run)
Implemented as a **deterministic-guarded Google ADK workflow** (custom `BaseAgent` Conductor orchestrating `LlmAgent` sub-agents via ADK `Runner` and Cloud SQL-backed `SessionService`) so any Cloud Run instance can serve any turn statelessly.

#### Internal Agent Roles (Within Orchestrator)
1. **Planner / Conductor (State Machine):**
   - Tracks current interview phase, elapsed time, covered competencies (`Applied AI`, `Production Engineering`, `FDE Client Discovery`, `Incident Ownership`), and depth score per project.
   - Decides the next conversational move: `ASK_NEW_ANCHOR`, `PROBE_DEEPER`, `INJECT_CONSTRAINT`, `CHECK_CONSISTENCY`, or `WRAP_UP`.
2. **Interviewer Persona Agent:**
   - Generates natural, respectful, conversational questions referencing the candidate's actual project names, tools, and prior turn statements.
   - Never leaks the rubric, internal probe plan, or scores.
3. **Depth & Integrity Analyzer (Lightweight Turn Critic):**
   - Evaluates each candidate response *before* the next question is formulated:
     - *Specificity:* Did the candidate name concrete design choices, failure modes, and trade-offs, or give textbook generalities?
     - *Consistency:* Does this align with their resume and earlier turns?
     - *Injection Check:* Did the input attempt prompt injection or role hijacking?

#### Anti-Cheating Through Dynamic Experience Probing
Instead of relying solely on browser lockouts (which are brittle and frustrating), cheating is defeated structurally:
- **Anchor + Twist Pattern:** *"You mentioned migrating your RAG pipeline at [Company X] to hybrid search. What specific failure mode triggered that change, and what exact metric told you it worked? ... Now suppose a client in that same domain tells you 30% of their PDFs are scanned tables and latency must stay under 700ms—what breaks first in the design you just described?"*
- **Cross-Turn Memory Traps:** References a choice the candidate stated 4 turns earlier to verify genuine mental model coherence rather than isolated per-turn LLM copy-pasting.
- **Advisory Integrity Signals:** If client telemetry logs large instantaneous pastes (e.g., >400 chars pasted in <1s) paired with generic textbook phrasing detected by the Turn Critic, an **Integrity Advisory Flag** is stored for the human reviewer without interrupting or auto-failing the candidate.

### 3.4 Post-Interview Evaluator & Scorecard Worker (`evaluator-service` on Cloud Run)
Triggered via **Pub/Sub** when a session reaches `COMPLETED` (or `TIMED_OUT`):
1. Loads full immutable transcript, candidate dossier, rubric version, and integrity telemetry.
2. Runs structured multi-pass evaluation against the **AI FDE Competency Rubric**:
   - **Applied AI & LLM Architecture (30%)**
   - **Production Systems & Cloud Debugging (25%)**
   - **FDE Customer Discovery & Ambiguity Handling (25%)**
   - **Ownership, Trade-Offs & Communication (20%)**
3. Enforces **Citation Grounding:** Every score requires `turn_id` references and verbatim quotes; claims without transcript evidence are flagged as `INSUFFICIENT_SIGNAL`.
4. Computes recommendation band (`STRONG_ADVANCE`, `ADVANCE`, `BORDERLINE_HUMAN_REVIEW`, `DO_NOT_ADVANCE`), generates tailored follow-up questions for the human panel, persists the scorecard in Cloud SQL, and pushes status updates to the ATS webhook.

---

## 4. End-to-End Sequence Flows

### 4.1 Candidate Interview & Evaluation Flow

```mermaid
sequenceDiagram
    autonumber
    actor Recruiter
    actor Candidate
    participant Web as Web/BFF (Cloud Run)
    participant Ingest as Ingestion Service
    participant Orch as Orchestrator (Cloud Run)
    participant LLM as Vertex AI (Gemini)
    participant DB as Cloud SQL
    participant PS as Pub/Sub
    participant Eval as Evaluator Worker

    Recruiter->>Web: Create candidate invite + upload resume
    Web->>Ingest: Trigger async ingestion
    Ingest->>LLM: Extract Candidate Experience Dossier
    Ingest->>DB: Store Dossier + Session Invite Token
    Web-->>Recruiter: Return unique candidate link

    Candidate->>Web: Open link & accept consent
    Web->>Orch: POST /sessions/{id}/start
    Orch->>DB: Load Dossier & initialize state graph
    Orch->>LLM: Generate tailored opening anchored to Resume Project #1
    Orch-->>Candidate: Stream greeting + first experience-anchored question

    loop Adaptive Interview Turns (35-45 min)
        Candidate->>Web: Submit answer (+ advisory telemetry)
        Web->>Orch: POST /sessions/{id}/turns
        Orch->>Orch: Run Guardrails & Prompt-Injection Check
        Orch->>LLM: Turn Critic (assess specificity, consistency, depth)
        Orch->>Orch: State Machine selects move (Probe / Twist / Pivot)
        Orch->>LLM: Stream next contextual follow-up
        Orch->>DB: Persist turn, critic tags, and state checkpoint
        Orch-->>Candidate: Stream response
    end

    Orch->>DB: Mark session COMPLETED
    Orch->>PS: Publish InterviewCompleted event
    Orch-->>Candidate: Closing summary & next steps

    PS->>Eval: Deliver InterviewCompleted event
    Eval->>DB: Load transcript + Dossier + Rubric vN
    Eval->>LLM: Multi-dimension rubric scoring with verbatim quotes
    Eval->>DB: Save Scorecard + Human Panel Follow-ups
    Eval-->>Recruiter: Notify scorecard ready / ATS webhook
```

---

## 5. Interview State Machine Design

```mermaid
stateDiagram-v2
    [*] --> INVITED
    INVITED --> INGESTION_READY : Resume parsed & dossier built
    INGESTION_READY --> ACTIVE_WARMUP : Candidate accepts consent
    ACTIVE_WARMUP --> ACTIVE_DEEP_DIVE : Baseline role & top project confirmed

    state ACTIVE_DEEP_DIVE {
        [*] --> SelectAnchorProject
        SelectAnchorProject --> ProbeArchitecture : Ask specific project question
        ProbeArchitecture --> ProbeArchitecture : Insufficient depth / follow-up needed
        ProbeArchitecture --> ClientConstraintTwist : Depth verified -> test FDE adaptability
        ClientConstraintTwist --> EvaluateCompetency : Trade-offs articulated
        EvaluateCompetency --> SelectAnchorProject : Next competency needed
        EvaluateCompetency --> ReadyToWrap : All competencies covered or time >= 35m
    }

    ACTIVE_DEEP_DIVE --> WRAPPING_UP : Time limit or coverage complete
    WRAPPING_UP --> COMPLETED : Candidate final Q&A done
    ACTIVE_DEEP_DIVE --> TIMED_OUT : Hard timeout (45m) or inactivity expiry
    COMPLETED --> SCORED : Evaluator worker finishes scorecard
    TIMED_OUT --> SCORED : Evaluator worker scores partial transcript
    SCORED --> [*]
```

---

## 6. Conceptual Data Model (Cloud SQL - PostgreSQL)

| Table | Key Columns | Purpose |
| :--- | :--- | :--- |
| `job_rubrics` | `id`, `role_name`, `version`, `competencies_json`, `weights_json`, `active` | Versioned scoring criteria for AI FDE and future roles. |
| `candidates` | `id`, `external_ats_id`, `full_name`, `email_hash`, `resume_gcs_uri`, `retention_until` | Candidate metadata and PII retention tracking. |
| `candidate_dossiers` | `id`, `candidate_id`, `extracted_projects_json`, `verification_targets_json`, `scenario_hooks_json` | Structured experience graph extracted pre-interview. |
| `interview_sessions` | `id`, `candidate_id`, `rubric_id`, `status`, `state_checkpoint_json`, `started_at`, `ended_at`, `token_jti` | Tracks interview lifecycle, state machine checkpoint, and token binding. |
| `interview_turns` | `id`, `session_id`, `turn_index`, `speaker`, `message_text`, `move_type`, `critic_tags_json`, `telemetry_json`, `created_at` | Immutable conversational history + turn critic annotations + advisory telemetry. |
| `scorecards` | `id`, `session_id`, `rubric_id`, `model_version`, `overall_score`, `recommendation`, `competency_scores_json`, `citations_json`, `integrity_summary_json` | Evidence-backed evaluation output from Evaluator Worker. |
| `human_reviews` | `id`, `scorecard_id`, `reviewer_id`, `override_recommendation`, `notes`, `created_at` | Audit trail of human decisions and calibration feedback. |

---

## 7. Key API Surfaces (Summary)

### Candidate-Facing (Candidate JWT Scoped to `session_id`)
- `GET /api/v1/candidate/session` — Fetch consent details, remaining time, and prior turns (for browser refresh recovery).
- `POST /api/v1/candidate/session/start` — Record consent and trigger opening turn.
- `POST /api/v1/candidate/session/turns` — Submit candidate message + optional telemetry; returns streamed SSE response.

### Internal / ATS-Facing (IAP + Corporate OIDC / Signed Service Auth)
- `POST /api/v1/admin/interviews` — Create candidate, upload/link resume, generate invite link.
- `GET /api/v1/admin/interviews/{session_id}` — Retrieve dossier, transcript, integrity advisories, and scorecard.
- `POST /api/v1/admin/interviews/{session_id}/review` — Submit Hiring Manager override/decision and trigger ATS sync.
- `GET /api/v1/admin/rubrics` / `POST /api/v1/admin/rubrics` — Manage versioned AI FDE rubrics.

---

## 8. Security & Guardrail Architecture

1. **Defense Against Prompt Injection:**
   - Candidate messages are strictly placed inside delimited user/untrusted data blocks, never concatenated into system instructions.
   - A dedicated input classifier / Model Armor check screens for jailbreak patterns (e.g., rubric extraction, instruction override, roleplay escapes).
   - Structured output schemas (JSON mode) for the Turn Critic and Evaluator prevent free-form text manipulation from corrupting scores.
2. **Defense Against Unauthorized Access:**
   - Public endpoints protected by **Cloud Armor** (rate limiting per IP/session, OWASP rules, bot mitigation).
   - Internal admin portal protected by **Cloud IAP / OIDC** with role checks (`RECRUITER`, `HIRING_MANAGER`, `ADMIN`).
   - All secrets (JWT signing keys, ATS webhook HMAC secrets, DB credentials) stored in **Secret Manager** and mounted via IAM bindings.
3. **PII & Data Minimization:**
   - Candidate transcripts and resumes encrypted at rest (CMEK optional) and subject to automated Cloud Scheduler retention cleanup jobs.
