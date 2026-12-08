# Phased Implementation Plan: AI FDE Agentic Interview Assistant

## 1. Delivery Strategy & Guiding Principles

1. **Validate Signal Quality Before Full Autonomy:** Before replacing any live human screens, validate the experience-anchored Interviewer and Evaluator against historical/shadow interviews so Hiring Managers trust the signal.
2. **Thin End-to-End MVP First:** Deliver a working, secure GCP-deployed MVP on **Cloud Run** with **Secret Manager**, **Artifact Registry**, and **Cloud Build** early—using manual/UI invite triggers before building full ATS bi-directional integrations.
3. **Outcome-Driven Phases:** Every phase is gated by measurable **Business Outcomes** and **Exit Criteria**, ensuring engineering effort directly addresses the core bottleneck: *reducing hiring delays and interviewer burnout while preserving high hiring bar quality*.

---

## 2. Roadmap Overview

```mermaid
flowchart LR
    P0["Phase 0: Foundation & GCP Landing Zone (Weeks 1-2)"] --> P1["Phase 1 / MVP: Core Experience-Grounded Screening & Shadow Pilot (Weeks 3-6)"]
    P1 --> P2["Phase 2: Anti-Cheat Hardening, Cloud Armor & ATS Automation (Weeks 7-10)"]
    P2 --> P3["Phase 3: Calibration Loop, Scale & Analytics (Weeks 11-14)"]
    P3 --> P4["Phase 4: Multimodal / Live Architecture Canvas & Role Expansion (Weeks 15+)"]
```

---

## 3. Detailed Phase Breakdown

---

### Phase 0: GCP Foundation, Security Baseline & CI/CD Skeleton (Weeks 1–2)

**Objective:** Establish the secure, compliant GCP infrastructure, secret governance, container supply chain, and automated pipelines required so application teams can ship safely from day one.

#### Key Deliverables
- **IaC / Terraform Environments:** Provision isolated `dev`, `staging`, and `prod` GCP projects with Custom VPC, Private Service Connect / Direct VPC Egress, and Cloud SQL (PostgreSQL 16 + `pgvector`).
- **Artifact Registry & CI/CD Pipelines:** Configure regional **Google Cloud Artifact Registry** (Docker + Python/npm repositories), Artifact Analysis CVE scanning, and **Cloud Build** triggers for lint, test, container build, and **Cloud Deploy** promotion.
- **Secret Manager & IAM Baseline:** Configure **Secret Manager** entries (`candidate-jwt-signing-key`, DB credentials), dedicated least-privilege Service Accounts per service, and Workload Identity / IAM bindings for Vertex AI.
- **Evaluation Harness Skeleton:** Create initial synthetic candidate personas (strong FDE, shallow buzzword candidate, prompt-injector) in `evals/`.

#### Business Outcomes to Achieve
- Zero-trust infrastructure foundation ready for PII (resumes/transcripts) before any candidate data enters the system.
- Automated, repeatable deployments eliminating manual environment drift and credential sprawl.

#### Measures of Success (Exit Criteria)
| Measure | Target | Verification Method |
| :--- | :--- | :--- |
| **IaC Reproducibility** | 100% of core infra provisioned via Terraform across `dev` & `staging` | Clean `terraform plan` with zero manual console resources |
| **Supply Chain Security** | 0 `CRITICAL` CVEs in base images pushed to **Artifact Registry** | Cloud Build + Artifact Analysis scan gate passes |
| **Secret Hygiene** | 0 plaintext secrets in Git, Dockerfiles, or Cloud Run env literals | Automated secret scanning + **Secret Manager** mount audit |
| **Deployment Lead Time** | Commit-to-staging Cloud Run deployment `< 10 minutes` | Cloud Build / Cloud Deploy pipeline run logs |

---

### Phase 1 (MVP): Experience-Grounded Interviewer, Async Evaluator & Shadow Pilot (Weeks 3–6)

**Objective:** Launch the minimal viable **AI FDE Agentic Chat Assistant** capable of ingesting a candidate's resume, conducting a 35–45 minute experience-anchored interview, and generating a cited scorecard—validated through an internal + shadow candidate pilot.

#### Key Deliverables
- **Experience Ingestion Service (`ingestion-service` on Cloud Run):** PDF/DOCX resume upload to GCS, structured extraction of **Candidate Experience Dossier** (projects, claimed architectures, ambiguities, seeded client constraint twists).
- **Stateful Interview Orchestrator (`orchestrator-service` on Cloud Run):**
  - Google ADK (`BaseAgent` + `LlmAgent`) state machine with Cloud SQL-backed `SessionService` covering the 4 core AI FDE competencies (`Applied AI`, `Production Cloud Engineering`, `FDE Client Discovery`, `Ownership`) per [ADR-001](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/adr_001_google_adk_orchestration.md).
  - Turn Critic checking response specificity and generating adaptive `PROBE_DEEPER` or `INJECT_CONSTRAINT` moves anchored to the candidate's actual resume.
  - Basic prompt-injection delimiter isolation and input screening.
- **Candidate Web Chat & Internal Review UI (`web-bff` on Cloud Run):**
  - Scoped magic-link JWT session access, consent notice, streaming SSE chat, session timer, and browser-refresh recovery.
  - Internal Hiring Manager scorecard view showing transcript + cited competency ratings (protected via **IAP** / corporate OIDC).
- **Async Evaluator Worker (`evaluator-service` on Cloud Run + Pub/Sub):** Post-interview rubric scoring requiring verbatim `turn_id` citations.
- **Shadow Pilot Program:** Run 15–20 mock/internal FDE engineers and consenting real candidates through the MVP alongside standard human screens (human interviewers blinded to AI score initially).

#### Business Outcomes to Achieve
- **Prove Technical & Evaluation Viability:** Demonstrate that experience-anchored AI interviews extract genuine architectural depth rather than generic textbook answers.
- **Initial Capacity Relief Readiness:** Validate end-to-end automated candidate flow (invite -> interview -> scorecard) without manual engineer scheduling.

#### Measures of Success (MVP Exit Criteria)
| Measure | Target | Verification Method |
| :--- | :--- | :--- |
| **Experience Grounding Rate** | `100%` of primary interview questions reference candidate-specific projects/claims | Automated eval + human transcript audit of pilot sessions |
| **Shadow Alignment (Signal Quality)** | `>= 75%` agreement between AI recommendation band and blinded human panel decision | Pilot calibration confusion matrix (`n >= 15` sessions) |
| **Citation Accuracy** | `>= 95%` of scorecard ratings backed by valid, non-hallucinated transcript quotes | Evaluator citation verification check + human audit |
| **Conversational Latency** | First-token response `< 3.0s` p50, `< 5.5s` p95 | Cloud Monitoring & OpenTelemetry trace metrics |
| **Candidate Pilot CSAT** | `>= 3.8 / 5.0` rating for fairness and question relevance; `>= 80%` completion | Post-interview 2-question feedback prompt |

---

### Phase 2: Anti-Cheat Hardening, Cloud Armor Edge Security & ATS Automation (Weeks 7–10)

**Objective:** Transition from controlled pilot to **live production first-round screening** by hardening edge security, strengthening anti-cheating controls, and automating ATS workflows to eliminate recruiter manual overhead.

#### Key Deliverables
- **Perimeter & Edge Hardening:**
  - Deploy **Global External HTTPS Load Balancer** with **Google Cloud Armor** enforcing OWASP CRS WAF rules, per-IP/session rate limiting, Adaptive DDoS protection, and bot controls.
  - Enforce **Binary Authorization** so Production Cloud Run only accepts signed images from Artifact Registry.
- **Advanced Anti-Cheating & Adversarial Robustness:**
  - Cross-turn consistency checking (detecting contradictions between earlier architectural claims and later turns).
  - Non-invasive UI telemetry (large paste-burst detection, turn-latency anomalies) synthesized into **Advisory Integrity Flags** on the scorecard.
  - **Vertex AI Model Armor** + CI adversarial red-team test suite (jailbreaks, rubric-extraction prompts, persona hijacking) integrated into Cloud Build gate.
- **ATS & Notification Integration:**
  - Automated candidate invite provisioning and bi-directional status/scorecard summary sync via HMAC-signed webhooks (**Secret Manager**).
  - PDF/JSON scorecard export stored in CMEK-encrypted GCS with configurable PII retention auto-purge (Cloud Scheduler).
- **Production Canary Pipeline:** **Cloud Deploy** 10% -> 100% traffic-split canary rollouts with automated rollback on 5xx/latency spikes.

#### Business Outcomes to Achieve
- **Accelerate Time-to-Screen:** Cut first-round technical screen turnaround from multi-day/week scheduling waits to **on-demand completion within 48 hours**.
- **Reclaim Engineering Bandwidth:** Replace initial manual 45-minute engineering screening calls with asynchronous AI-assisted screens + 5-minute Hiring Manager scorecard review.
- **Prevent Cheating & Brand Risk:** Block synthetic/copy-pasted interview gaming and harden public endpoints against abuse or prompt leaks.

#### Measures of Success (Phase 2 Exit Criteria)
| Measure | Target | Verification Method |
| :--- | :--- | :--- |
| **Time-to-Screen Velocity** | Median `< 48 hours` from invite sent to scorecard delivered | ATS pipeline timestamp analytics |
| **Engineering Hours Saved** | `>= 50%` reduction in live engineering hours spent on initial screening | Recruiting ops tracking (screen hours per onsite candidate) |
| **Adversarial & Anti-Cheat Gate** | `100%` block/safe-handle rate on red-team prompt-injection suite; `>= 85%` detection on synthetic "LLM copy-paste" test personas | Automated Cloud Build `run_evals.py` regression gate |
| **Production Reliability & Security** | `>= 99.9%` uptime; `0` critical security findings; Cloud Armor blocking unauthorized bursts (`429`/`403`) | Cloud Monitoring SLO dashboard + pen-test report |
| **Unit Economics** | `< $2.50` total Vertex AI + GCP compute cost per completed interview | GCP Billing export tagged by `session_id` |

---

### Phase 3: Calibration Loop, Hiring Analytics & Scale Optimization (Weeks 11–14)

**Objective:** Close the feedback loop between AI FDE screening scores and downstream onsite/offer outcomes, maximizing hiring bar precision and recruiter/HM adoption.

#### Key Deliverables
- **Calibration & Human Override Loop:**
  - Hiring Manager override UI capturing structured disagreement reasons (*"Too harsh on ambiguity"*, *"Missed shallow answer"*, *"Rubric weight mismatch"*).
  - Weekly/bi-weekly **Golden Calibration Dataset** updates feeding prompt/rubric tuning in CI.
- **Recruiter & HM Analytics Dashboard:**
  - Funnel metrics: invite-to-start rate, completion rate, pass-through rate to onsite, onsite-to-offer conversion compared against historical manual screens.
  - Cost-per-interview and latency breakdown across Gemini Flash vs. Pro model tiers.
- **Resilience & Multi-Region / Burst Readiness:**
  - Pub/Sub Dead-Letter Queue (DLQ) replay tooling, Cloud Run min-instance tuning for campus/hiring-drive spikes, and automated PII retention audits.

#### Business Outcomes to Achieve
- **Raise Onsite-to-Offer Efficiency:** Ensure engineering panels only spend live hours on high-signal candidates, improving onsite conversion rates.
- **Eliminate Hiring Delay Bottlenecks:** Sustain high throughput during hiring surges without adding interviewer headcount.

#### Measures of Success (Phase 3 Exit Criteria)
| Measure | Target | Verification Method |
| :--- | :--- | :--- |
| **Engineering Capacity Saved** | `>= 60%` reduction in first-round engineering screening hours | Quarterly recruiting capacity report |
| **Pass-Through Alignment** | `>= 80%` alignment between `STRONG_ADVANCE`/`ADVANCE` and human onsite progression | Downstream ATS funnel correlation analysis |
| **Onsite Conversion Lift** | `>= 15%` improvement (or parity at higher volume) in onsite-to-offer pass rate | ATS cohort comparison (AI-screened vs. baseline) |
| **Candidate Completion & CSAT** | `>= 85%` invite-to-completion rate; `>= 4.0 / 5.0` CSAT | Product analytics & candidate survey |
| **Cost Optimization** | `< $1.50` per completed interview via Flash/Pro model tiering | Billing & token telemetry dashboard |

---

### Phase 4: Role Expansion & Interactive FDE Simulation Enhancements (Weeks 15+)

**Objective:** Expand the platform's competitive advantage by introducing richer interactive FDE problem-solving artifacts and generalizing the rubric engine to adjacent technical roles.

#### Key Deliverables
- **Interactive Architecture / Debugging Canvas:** Allow candidates to critique or modify a live system diagram or noisy RAG trace/log snippet tailored to their resume domain inside the chat UI.
- **Multi-Role Rubric Templates:** Parameterized rubrics for adjacent roles (*Solutions Architect*, *Applied AI Engineer*, *Forward Deployed Data Engineer*).
- **Optional Multimodal / Voice Mode:** Real-time conversational voice mode (optional accessibility/preference toggle) while retaining the same Conductor & Evaluator architecture.
- **Fairness & Bias Auditing:** Periodic statistical parity checks across anonymized cohorts to verify rubric consistency.

#### Business Outcomes to Achieve
- **Compound Hiring Advantage:** Extend rapid, high-signal screening across the broader customer-facing AI engineering organization.
- **Deeper Practical Signal:** Test hands-on debugging and system design reasoning in realistic FDE scenarios that cannot be answered by text-only memorization.

#### Measures of Success (Phase 4 Exit Criteria)
| Measure | Target | Verification Method |
| :--- | :--- | :--- |
| **Multi-Role Adoption** | `>= 2` additional technical roles actively screened on the platform | Active rubric usage & ATS volume |
| **Time-to-Hire Reduction** | `>= 30%` overall reduction in end-to-end time-to-offer for AI FDE roles | ATS time-to-hire metrics vs. pre-launch baseline |
| **Fairness & Audit Compliance** | `100%` of scorecards linked to immutable rubric/model versions & periodic bias review passed | Governance audit logs |

---

## 4. Key Risks & Mitigations

| Risk | Impact | Mitigation Strategy |
| :--- | :--- | :--- |
| **False Negatives on Strong Non-Traditional Candidates** | Loss of top talent | Start with Phase 1 shadow pilot; route `BORDERLINE` scores to human review; require verbatim transcript citations on every deduction. |
| **Candidates Using Real-Time AI Copilots** | Inflated pass-through of weak candidates | Anchor 100% of questions to candidate's own resume + sudden client constraint twists + cross-turn memory checks + advisory paste/cadence flags. |
| **Prompt Injection / Rubric Leakage** | Integrity breach or manipulated scores | Strict untrusted-input delimiting, Vertex AI Model Armor, decoupled post-hoc Evaluator Agent, and automated red-team CI gates. |
| **LLM Cost or Latency Spikes** | Poor candidate UX or budget overrun | Tiered Gemini usage (Flash for Turn Critic/Ingestion, Pro for Persona/Scoring), Cloud Armor rate limiting, and per-session token ceilings. |
| **Regulatory / Candidate Trust Concerns** | Legal or brand pushback | Upfront transparency & consent banner, human-in-the-loop final decision policy, strict PII retention TTLs, and auditable rubrics. |
