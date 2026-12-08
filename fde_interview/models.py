"""Core Pydantic domain models aligned with C4 Level 4 architecture."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CompetencyName(str, Enum):
    APPLIED_AI = "Applied AI & LLM Architecture"
    PRODUCTION_CLOUD = "Production Systems & Cloud Engineering"
    FDE_CLIENT_DISCOVERY = "Forward-Deployed Customer Discovery & Ambiguity"
    OWNERSHIP_POSTMORTEM = "Ownership, Trade-Offs & Incident Post-Mortems"


class SessionStatus(str, Enum):
    INVITED = "INVITED"
    INGESTION_READY = "INGESTION_READY"
    ACTIVE_WARMUP = "ACTIVE_WARMUP"
    ACTIVE_DEEP_DIVE = "ACTIVE_DEEP_DIVE"
    WRAPPING_UP = "WRAPPING_UP"
    COMPLETED = "COMPLETED"
    TIMED_OUT = "TIMED_OUT"
    SCORED = "SCORED"


class NextMove(str, Enum):
    ASK_NEW_ANCHOR = "ASK_NEW_ANCHOR"
    PROBE_DEEPER = "PROBE_DEEPER"
    INJECT_CONSTRAINT = "INJECT_CONSTRAINT"
    CHECK_CONSISTENCY = "CHECK_CONSISTENCY"
    WRAP_UP = "WRAP_UP"


class ProjectClaim(BaseModel):
    project_name: str
    organization: str = "Prior Organization"
    role_title: str = "Engineer"
    timeframe: str = ""
    summary: str
    tech_stack: list[str] = Field(default_factory=list)
    metrics_claimed: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    target_competencies: list[CompetencyName] = Field(default_factory=list)


class ScenarioHook(BaseModel):
    project_name: str
    domain: str
    client_constraint_twist: str
    target_competency: CompetencyName = CompetencyName.FDE_CLIENT_DISCOVERY


class CandidateDossier(BaseModel):
    candidate_id: str
    candidate_name: str
    role_applied: str = "AI Forward Deployed Engineer"
    raw_resume_summary: str = ""
    projects: list[ProjectClaim] = Field(default_factory=list)
    verification_targets: list[str] = Field(default_factory=list)
    client_twists: list[ScenarioHook] = Field(default_factory=list)


class TurnTelemetry(BaseModel):
    response_latency_ms: int | None = None
    paste_char_count: int = 0
    paste_events_count: int = 0
    tab_blur_count: int = 0


class GuardResult(BaseModel):
    allowed: bool = True
    injection_detected: bool = False
    reason: str = ""
    sanitized_text: str = ""


class TurnCriticResult(BaseModel):
    specificity_score: int = Field(ge=1, le=5, default=3)
    consistency_ok: bool = True
    injection_detected: bool = False
    demonstrated_competencies: list[CompetencyName] = Field(default_factory=list)
    detected_gaps: list[str] = Field(default_factory=list)
    contradiction_note: str = ""
    recommended_action: NextMove = NextMove.PROBE_DEEPER


class SessionState(BaseModel):
    session_id: str
    candidate_id: str
    rubric_version: str = "1.0.0"
    phase: SessionStatus = SessionStatus.INGESTION_READY
    turn_count: int = 0
    elapsed_seconds: int = 0
    current_project_index: int = 0
    probes_on_current_project: int = 0
    twists_delivered_for_projects: list[str] = Field(default_factory=list)
    competency_coverage: dict[str, int] = Field(
        default_factory=lambda: {c.value: 0 for c in CompetencyName}
    )
    project_depth_scores: dict[str, int] = Field(default_factory=dict)
    open_contradictions: list[str] = Field(default_factory=list)
    last_move: NextMove | None = None


class InterviewTurnRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    session_id: str
    turn_index: int
    speaker: Literal["assistant", "candidate", "system"]
    message_text: str
    move_type: str | None = None
    critic_tags: TurnCriticResult | None = None
    telemetry: TurnTelemetry | None = None
    created_at: datetime = Field(default_factory=utc_now)


class Citation(BaseModel):
    turn_index: int
    quote: str
    verified: bool = True


class CompetencyScore(BaseModel):
    competency_name: CompetencyName
    weight: float
    rating: int = Field(ge=1, le=4)
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    evidence: list[Citation] = Field(default_factory=list)


class RecommendationBand(str, Enum):
    STRONG_ADVANCE = "STRONG_ADVANCE"
    ADVANCE = "ADVANCE"
    BORDERLINE_HUMAN_REVIEW = "BORDERLINE_HUMAN_REVIEW"
    DO_NOT_ADVANCE = "DO_NOT_ADVANCE"


class Scorecard(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    session_id: str
    candidate_id: str
    rubric_version: str
    model_version: str
    overall_score: float = Field(ge=1.0, le=4.0)
    recommendation: RecommendationBand
    competencies: list[CompetencyScore] = Field(default_factory=list)
    integrity_advisories: list[str] = Field(default_factory=list)
    panel_followup_questions: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class HumanReview(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    scorecard_id: str
    session_id: str
    reviewer_email: str
    override_recommendation: RecommendationBand
    notes: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class CreateInterviewRequest(BaseModel):
    full_name: str
    email: str
    external_ats_id: str = ""
    resume_text: str = ""


class CandidateTurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    telemetry: TurnTelemetry = Field(default_factory=TurnTelemetry)


class HumanReviewRequest(BaseModel):
    override_recommendation: RecommendationBand
    notes: str = ""


class SessionView(BaseModel):
    session_id: str
    candidate_name: str
    role_applied: str
    status: SessionStatus
    consent_accepted: bool
    started_at: datetime | None = None
    ended_at: datetime | None = None
    elapsed_seconds: int = 0
    turns: list[InterviewTurnRecord] = Field(default_factory=list)
    state: dict[str, Any] = Field(default_factory=dict)
