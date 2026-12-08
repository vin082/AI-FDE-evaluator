# ADR-001: Use Google Agent Development Kit (ADK) for Interview Agent Orchestration

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Engineering / AI Architecture Team
- **Related Documents:**
  - [requirements.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/requirements.md)
  - [high_level_design.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/high_level_design.md)
  - [reference_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/reference_architecture.md)
  - [c4_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/c4_architecture.md)
  - [implementation_plan.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/implementation_plan.md)

---

## 1. Context

The **AI FDE Agentic Interview Assistant** requires an orchestration runtime inside `orchestrator-service` (deployed on **Google Cloud Run**) to execute a 35–45 minute, multi-turn, experience-anchored technical interview.

Key architectural constraints driving the orchestration choice:
1. **Stateful Turns on Stateless Compute:** Cloud Run containers scale horizontally and can recycle between candidate turns; session state, competency coverage, and turn checkpoints must be persisted cleanly in **Cloud SQL (PostgreSQL)**.
2. **Deterministic Guardrails Around LLM Generation:** The interviewer must follow an explicit, prompt-injection-resistant flow (`Safety Guard -> Turn Critic -> Conductor Move Selection -> Experience-Anchored Response`) rather than letting an unconstrained LLM decide when to end the interview or bypass competencies.
3. **GCP & Vertex AI Alignment:** The platform already standardizes on **Vertex AI (Gemini models + Model Armor)**, **Cloud Run**, **Secret Manager**, **Artifact Registry**, and **Cloud Trace / Cloud Logging**.
4. **Low Latency & Streaming:** Candidate responses require SSE token streaming (`< 2.5s` p50 first-token latency).
5. **Future Multimodal Readiness:** Phase 4 contemplates optional voice/live streaming support.

---

## 2. Decision

We will standardize on **Google Agent Development Kit (ADK)** (`google-adk`) running inside FastAPI containers on **Cloud Run** as the agent orchestration framework for `orchestrator-service` (as well as `ingestion-service` and `evaluator-service` agent workflows where appropriate).

Specifically:
- Implement the **Conductor** as a custom deterministic ADK agent (`BaseAgent` subclass, e.g., `InterviewConductorAgent`) managing phase transitions, time budget, and move selection (`PROBE_DEEPER`, `INJECT_CONSTRAINT`, `CHECK_CONSISTENCY`, `ASK_NEW_ANCHOR`, `WRAP_UP`) in Python code.
- Implement the **Turn Critic** and **Interviewer Persona** as specialized ADK `LlmAgent` instances backed by **Vertex AI Gemini** (Flash for Turn Critic; Pro for Persona & Evaluator).
- Persist ADK `Session` state (`session.state`) via a **Cloud SQL PostgreSQL-backed `SessionService`** (using ADK's `DatabaseSessionService` or custom SQLAlchemy/asyncpg adapter) so any Cloud Run instance can resume any interview turn statelessly.
- Emit OpenTelemetry spans from ADK directly into **Cloud Trace** and **Cloud Logging**.

---

## 3. Options Considered

| Option | Summary | Assessment |
| :--- | :--- | :--- |
| **Google ADK (Chosen)** | GCP-native Python agent framework with `BaseAgent`, `LlmAgent`, `SequentialAgent`/`LoopAgent`, `SessionService`, streaming, and Vertex AI integration. | Best alignment with GCP/Vertex AI stack, built-in session abstraction backed by PostgreSQL, native Gemini streaming/multimodal path, minimal third-party lock-in. |
| **LangGraph** | Graph-based Python state machine with Postgres checkpointer. | Strong cyclic graph primitives, but introduces non-Google framework abstractions, extra LangChain transitive dependencies (larger container/CVE surface in Artifact Registry), and separate telemetry conventions. |
| **Custom Python State Machine (`google-genai` + Pydantic)** | Hand-rolled FastAPI + Pydantic state machine calling Vertex AI SDK directly. | Lowest overhead and zero framework risk, but requires building session serialization, multi-agent event streaming, tool/callback hooks, and OpenTelemetry instrumentation from scratch. |
| **LlamaIndex Workflows** | Event-driven async `@step` Python orchestration. | Strong for heavy RAG pipelines, less aligned with Vertex AI session/guardrail primitives and Cloud SQL turn checkpointing. |
| **Temporal.io + Python SDK** | Durable workflow engine managing timers and retries. | Overkill operational footprint for a synchronous chat turn loop when Cloud SQL + Pub/Sub already cover state and async evaluation. |

---

## 4. Architecture Mapping with Google ADK

```text
orchestrator-service (Cloud Run)
└── FastAPI SSE Endpoint (/api/v1/candidate/session/turns)
    └── ADK Runner + Postgres SessionService (Cloud SQL)
        └── InterviewConductorAgent (ADK BaseAgent - deterministic routing)
            ├── 1. PromptGuard (Model Armor + untrusted input delimiting)
            ├── 2. TurnCriticAgent (ADK LlmAgent - Gemini Flash, structured JSON)
            ├── 3. Deterministic Policy Engine (Python - selects NextMove & checks time/competency)
            └── 4. InterviewerPersonaAgent (ADK LlmAgent - Gemini Pro, SSE token stream)
```

---

## 5. Consequences

### Positive
- **Unified GCP Stack:** Native compatibility with Vertex AI Gemini models, IAM auth (no static API keys), Model Armor guardrails, and OpenTelemetry -> Cloud Trace.
- **Clean Separation of Control & Generation:** Subclassing ADK `BaseAgent` keeps interview progression, timeboxing, and anti-cheat move selection deterministic in Python while leveraging `LlmAgent` for structured critique and natural streaming responses.
- **Built-in Session & State Abstraction:** ADK's `SessionService` maps directly to Cloud SQL PostgreSQL, preserving Cloud Run horizontal scalability and browser-refresh resilience.
- **Smaller Supply Chain Footprint:** Avoids heavy multi-package LangChain dependency trees in **Artifact Registry** vulnerability scans.
- **Clear Path to Phase 4:** ADK natively supports Gemini Live / bidirectional audio streaming when optional voice interviews are introduced later.

### Negative / Risks & Mitigations
- **Framework Maturity:** Google ADK evolves rapidly compared to older frameworks.
  - *Mitigation:* Keep core domain types (`SessionState`, `CandidateDossier`, `TurnCriticResult`, `Scorecard`) and deterministic routing logic in framework-agnostic Python dataclasses/Pydantic models, isolating ADK runner/agent wrappers behind clean service interfaces.
- **Team Ramp-Up:** Engineers familiar with LangGraph must learn ADK's `BaseAgent` / `InvocationContext` / `Event` lifecycle.
  - *Mitigation:* Establish a canonical template in `services/orchestrator/` during Phase 0/1 with golden evaluation tests in `evals/`.

---

## 6. Reversibility & Review Trigger

This decision is **moderately easy to reverse** before Phase 2 production launch because the domain state (`SessionState`), Cloud SQL schema, and `PromptGuard` / `RubricEvaluator` logic are independent of ADK. We will revisit this decision at the end of **Phase 1 (MVP Shadow Pilot)** if ADK introduces blocking bugs in SSE streaming or PostgreSQL session persistence.
