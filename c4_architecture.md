# C4 Architecture Diagrams: AI FDE Agentic Interview Assistant

This document presents the **C4 Model** (Context, Containers, Components, and Code) architecture for the **AI Forward Deployed Engineer (AI FDE) Agentic Interview Assistant** deployed on Google Cloud Platform (GCP).

---

## Level 1: System Context Diagram

Shows how the AI FDE Agentic Interview Assistant interacts with people (candidates, recruiters, hiring managers) and external enterprise systems.

```mermaid
flowchart TB
    Cand["Candidate [Person] - Completes experience-grounded technical interview via web chat"]
    Recruiter["Recruiter / Talent Ops [Person] - Sends invites, uploads resumes, tracks pipeline"]
    HM["Hiring Manager / FDE Lead [Person] - Reviews scorecards, transcripts, and makes hiring decisions"]

    System["AI FDE Agentic Interview Assistant [Software System on GCP] - Conducts adaptive, anti-cheat, experience-anchored interviews and produces cited scorecards"]

    IdP["Corporate IdP [Software System] - Google Workspace / Okta OIDC authentication for internal staff"]
    ATS["Enterprise ATS [Software System] - Greenhouse / Lever / Ashby candidate & status sync"]
    Vertex["Vertex AI Platform [Software System] - Managed Gemini LLMs and Model Armor guardrails"]

    Cand -->|"Takes interview & views consent [HTTPS / SSE]"| System
    Recruiter -->|"Creates sessions & uploads CVs [HTTPS via IAP]"| System
    HM -->|"Reviews scorecards & overrides [HTTPS via IAP]"| System

    System -->|"Authenticates staff users [OIDC]"| IdP
    ATS -->|"Triggers candidate invite [REST API]"| System
    System -->|"Pushes scorecard & status [Signed Webhook]"| ATS
    System -->|"Streams prompts & runs evaluations [Private Google Access / IAM]"| Vertex
```

---

## Level 2: Container Diagram

Zooms inside the **AI FDE Agentic Interview Assistant** boundary on GCP to show deployable applications, serverless containers, data stores, and security/delivery infrastructure.

```mermaid
flowchart TB
    Cand["Candidate Browser [Person]"]
    Staff["Recruiter / Hiring Manager [Person]"]
    ATS["External ATS [External System]"]
    IdP["Corporate IdP [External System]"]
    Vertex["Vertex AI Gemini & Model Armor [External System]"]

    subgraph Edge["Edge Security & Routing Boundary (GCP)"]
        GLB["Global External HTTPS Load Balancer [Managed LB] - TLS termination & routing"]
        Armor["Cloud Armor [WAF & DDoS] - OWASP rules, IP rate limiting, bot protection"]
        IAP["Identity-Aware Proxy [Access Control] - Enforces OIDC on admin paths"]
    end

    subgraph App["Application & Agentic Runtime Boundary (Cloud Run)"]
        BFF["Web Frontend & BFF [Container: Next.js / TypeScript on Cloud Run] - Chat UI, Admin Console, JWT/IAP gateway"]
        Orch["Interview Orchestrator [Container: Python / FastAPI + Google ADK on Cloud Run] - Stateful adaptive interviewer & Turn Critic"]
        Ingest["Experience Ingestion Service [Container: Python / FastAPI on Cloud Run] - Resume parser & Dossier builder"]
        Eval["Evaluator & Scorecard Worker [Container: Python Worker on Cloud Run] - Async rubric scoring & ATS dispatcher"]
    end

    subgraph Data["Data, Messaging & Security Boundary (Private VPC)"]
        SQL[("Cloud SQL PostgreSQL + pgvector [Database] - Sessions, turns, checkpoints, dossiers, rubrics, scorecards")]
        GCS[("Cloud Storage [Object Store] - Encrypted resumes & exported reports")]
        PS["Cloud Pub/Sub [Event Bus] - Ingestion & evaluation topics + DLQ"]
        Secrets["Secret Manager [Vault] - JWT signing keys, DB creds, ATS HMAC secrets"]
    end

    subgraph Delivery["CI/CD & Supply Chain Boundary"]
        CB["Cloud Build & Cloud Deploy [Pipelines] - Tests, agent eval gate, canary deploy"]
        AR["Artifact Registry [Container Registry] - Signed images & CVE scanning"]
    end

    Cand -->|"Chat & telemetry [HTTPS / SSE]"| GLB
    Staff -->|"Portal access [HTTPS]"| GLB
    GLB --> Armor
    Armor -->|"Candidate routes"| BFF
    Armor -->|"Admin routes"| IAP -->|"Verify staff"| IdP
    IAP --> BFF

    BFF -->|"Proxies turns [Internal HTTP / IAM OIDC]"| Orch
    BFF -->|"Initiates invite [Internal HTTP / IAM OIDC]"| Ingest
    BFF -->|"Reads dossiers & scorecards [Direct VPC]"| SQL

    Orch -->|"Reads/writes checkpoints & turns [Direct VPC]"| SQL
    Orch -->|"Fetches JWT/config secrets [IAM]"| Secrets
    Orch -->|"Publishes InterviewCompleted [IAM]"| PS
    Orch -->|"Inference & safety checks [IAM]"| Vertex

    Ingest -->|"Reads CV & stores dossier [Direct VPC]"| GCS
    Ingest -->|"Persists dossier [Direct VPC]"| SQL
    Ingest -->|"Extracts experience graph [IAM]"| Vertex

    PS -->|"Push subscription [OIDC]"| Eval
    Eval -->|"Loads transcript & saves scorecard [Direct VPC]"| SQL
    Eval -->|"Exports report [Direct VPC]"| GCS
    Eval -->|"Reads HMAC secret [IAM]"| Secrets
    Eval -->|"Rubric scoring [IAM]"| Vertex
    Eval -->|"Posts signed status [HTTPS Webhook]"| ATS

    CB -->|"Builds, scans & pushes images"| AR
    AR -->|"Deploys verified revisions"| App
```

---

## Level 3: Component Diagram

Zooms into the two core intelligent containers: **Interview Orchestrator** (real-time anti-cheat conversational loop) and **Evaluator & Scorecard Worker** (asynchronous evidence-grounded grading).

### 3.1 Interview Orchestrator (`orchestrator-service` on Cloud Run)

```mermaid
flowchart TB
    BFF["Web Frontend & BFF [Cloud Run]"]
    SQL[("Cloud SQL PostgreSQL [Database]")]
    PS["Cloud Pub/Sub [Event Bus]"]
    Vertex["Vertex AI Gemini & Model Armor [AI Platform]"]
    Secrets["Secret Manager [Vault]"]

    subgraph Orch["Container: Interview Orchestrator (Python / FastAPI)"]
        API["Session API & SSE Streamer [Component] - Validates session JWT & streams responses"]
        Guard["Prompt-Injection & Safety Guard [Component] - Delimits user input & screens jailbreaks"]
        Critic["Turn Critic [Component] - Scores specificity, depth & cross-turn consistency"]
        Conductor["Conductor State Machine [Component: Google ADK BaseAgent] - Tracks competencies, time budget & selects next move"]
        Persona["Interviewer Persona Generator [Component] - Generates experience-anchored follow-ups & client twists"]
        Repo["Checkpoint & Telemetry Repository [Component] - Persists turns, critic tags & session state"]
    end

    BFF -->|"POST /turns [Internal HTTP + JWT]"| API
    API -->|"Fetches signing key"| Secrets
    API -->|"Hydrates session state"| Repo
    Repo <-->|"Reads/writes state & turns"| SQL

    API -->|"Validates candidate message"| Guard
    Guard <-->|"Screens input"| Vertex
    Guard -->|"Sanitized turn"| Critic
    Critic <-->|"Evaluates depth & contradictions"| Vertex
    Critic -->|"Turn assessment"| Conductor

    Conductor -->|"Next move: Probe / Twist / Pivot / Wrap"| Persona
    Persona <-->|"Streams contextual question"| Vertex
    Persona -->|"Streams tokens"| API
    API -->|"Updates state & advisory flags"| Repo
    Conductor -->|"On session end"| PS
```

### 3.2 Evaluator & Scorecard Worker (`evaluator-service` on Cloud Run)

```mermaid
flowchart TB
    PS["Cloud Pub/Sub [Event Bus]"]
    SQL[("Cloud SQL PostgreSQL [Database]")]
    GCS[("Cloud Storage [Object Store]")]
    Vertex["Vertex AI Gemini [AI Platform]"]
    Secrets["Secret Manager [Vault]"]
    ATS["External ATS [External System]"]

    subgraph Eval["Container: Evaluator & Scorecard Worker (Python Worker)"]
        Consumer["Pub/Sub Event Consumer [Component] - Verifies OIDC push & ensures idempotency"]
        Scorer["Rubric Scoring Engine [Component] - Evaluates transcript across 4 AI FDE competencies"]
        Citations["Citation Grounding Verifier [Component] - Enforces turn_id & verbatim quote backing"]
        Integrity["Integrity Signal Synthesizer [Component] - Combines telemetry & critic flags into advisories"]
        Exporter["Report & ATS Dispatcher [Component] - Saves JSON/PDF & dispatches signed webhooks"]
    end

    PS -->|"InterviewCompleted [OIDC Push]"| Consumer
    Consumer -->|"Loads transcript, dossier & rubric"| SQL
    Consumer --> Scorer
    Scorer <-->|"Structured rubric evaluation"| Vertex
    Scorer --> Citations
    Citations -->|"Cross-checks turn_ids"| SQL
    Consumer --> Integrity
    Integrity -->|"Reads turn telemetry"| SQL

    Citations --> Exporter
    Integrity --> Exporter
    Exporter -->|"Persists scorecard"| SQL
    Exporter -->|"Uploads report PDF/JSON"| GCS
    Exporter -->|"Reads HMAC key"| Secrets
    Exporter -->|"Signed webhook"| ATS
```

---

## Level 4: Code Diagram (Core Domain Model & Orchestration Interfaces)

Zooms down to the core Python domain classes and interfaces inside the **Interview Orchestrator** and **Evaluator** services.

```mermaid
classDiagram
    class SessionState {
        +UUID session_id
        +UUID candidate_id
        +String phase
        +Int elapsed_seconds
        +Map~String, Int~ competency_coverage
        +Map~String, Int~ project_depth_scores
        +List~String~ open_contradictions
        +NextMove last_move
    }

    class CandidateDossier {
        +UUID candidate_id
        +List~ProjectClaim~ projects
        +List~String~ verification_targets
        +List~ScenarioHook~ client_twists
    }

    class TurnCriticResult {
        +Int specificity_score
        +Boolean consistency_ok
        +Boolean injection_detected
        +List~String~ detected_gaps
        +RecommendedAction action
    }

    class ADKBaseAgent {
        <<framework>>
        +run_async(InvocationContext) AsyncIterator~Event~
    }

    class InterviewConductorAgent {
        -LlmAgent turn_critic_agent
        -LlmAgent persona_agent
        -SessionService session_service
        +run_async(InvocationContext) AsyncIterator~Event~
        +select_next_move(state, critic_result) NextMove
        -build_anchored_prompt(state, dossier, move) PromptContext
    }

    class PromptGuard {
        +screen_input(raw_text) GuardResult
        +wrap_untrusted_input(raw_text) String
    }

    class RubricEvaluator {
        -LLMClient llm
        -CitationVerifier verifier
        +evaluate_session(session_id) Scorecard
    }

    class Scorecard {
        +UUID session_id
        +String rubric_version
        +Float overall_score
        +String recommendation
        +List~CompetencyScore~ competencies
        +List~String~ integrity_advisories
        +List~String~ panel_followup_questions
    }

    class CompetencyScore {
        +String competency_name
        +Int rating
        +Float confidence
        +List~Citation~ evidence
    }

    class LLMClient {
        <<interface>>
        +stream_chat(messages, system_prompt) AsyncIterator~String~
        +generate_structured(prompt, schema) BaseModel
    }

    class VertexGeminiClient {
        -String project_id
        -String location
        +stream_chat(messages, system_prompt) AsyncIterator~String~
        +generate_structured(prompt, schema) BaseModel
    }

    InterviewConductorAgent --|> ADKBaseAgent : extends
    InterviewConductorAgent --> SessionState : updates via ADK SessionService
    InterviewConductorAgent --> CandidateDossier : grounds questions in
    InterviewConductorAgent --> PromptGuard : validates input with
    InterviewConductorAgent --> TurnCriticResult : branches on
    InterviewConductorAgent --> LLMClient : invokes via LlmAgent
    RubricEvaluator --> LLMClient : invokes
    RubricEvaluator --> Scorecard : produces
    Scorecard *-- CompetencyScore : contains
    VertexGeminiClient ..|> LLMClient : implements
```

---

## Diagram Legend & Mapping to Implementation

| C4 Level | Audience | Primary Focus | Corresponding Docs |
| :--- | :--- | :--- | :--- |
| **Level 1: System Context** | Executives, Product, Security | Actors, system purpose, external dependencies | [requirements.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/requirements.md) |
| **Level 2: Containers** | Cloud Architects, DevOps | GCP services (Cloud Armor, Cloud Run, Artifact Registry, Secret Manager, Pipelines) | [reference_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/reference_architecture.md) |
| **Level 3: Components** | Backend & AI Engineers | Agentic state machine, Turn Critic, Guardrails, Evaluator pipeline | [high_level_design.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/high_level_design.md) |
| **Level 4: Code** | Developers | Python domain objects, interfaces, and Vertex AI integration boundaries | Ready for `services/` implementation |
