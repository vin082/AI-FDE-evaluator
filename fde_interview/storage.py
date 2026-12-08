"""Persistence layer: SQLAlchemy (SQLite locally, Cloud SQL PostgreSQL in GCP) + GCS/local artifact store."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from fde_interview import config
from fde_interview.models import (
    CandidateDossier,
    HumanReview,
    InterviewTurnRecord,
    RecommendationBand,
    Scorecard,
    SessionState,
    SessionStatus,
    TurnCriticResult,
    TurnTelemetry,
)


class Base(DeclarativeBase):
    pass


class CandidateORM(Base):
    __tablename__ = "candidates"
    id = Column(String(64), primary_key=True)
    external_ats_id = Column(String(128), default="")
    full_name = Column(String(256), nullable=False)
    email_hash = Column(String(128), nullable=False)
    resume_uri = Column(String(512), default="")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CandidateDossierORM(Base):
    __tablename__ = "candidate_dossiers"
    id = Column(String(64), primary_key=True)
    candidate_id = Column(String(64), ForeignKey("candidates.id"), nullable=False, index=True)
    dossier_json = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class InterviewSessionORM(Base):
    __tablename__ = "interview_sessions"
    id = Column(String(64), primary_key=True)
    candidate_id = Column(String(64), ForeignKey("candidates.id"), nullable=False, index=True)
    rubric_version = Column(String(32), default="1.0.0")
    status = Column(String(32), default=SessionStatus.INVITED.value)
    consent_accepted = Column(Boolean, default=False)
    token_jti = Column(String(64), default="")
    state_checkpoint_json = Column(Text, default="{}")
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class InterviewTurnORM(Base):
    __tablename__ = "interview_turns"
    id = Column(String(64), primary_key=True)
    session_id = Column(String(64), ForeignKey("interview_sessions.id"), nullable=False, index=True)
    turn_index = Column(Integer, nullable=False)
    speaker = Column(String(32), nullable=False)
    message_text = Column(Text, nullable=False)
    move_type = Column(String(64), nullable=True)
    critic_tags_json = Column(Text, nullable=True)
    telemetry_json = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ScorecardORM(Base):
    __tablename__ = "scorecards"
    id = Column(String(64), primary_key=True)
    session_id = Column(String(64), ForeignKey("interview_sessions.id"), nullable=False, unique=True)
    candidate_id = Column(String(64), ForeignKey("candidates.id"), nullable=False)
    rubric_version = Column(String(32), nullable=False)
    model_version = Column(String(128), nullable=False)
    overall_score = Column(Float, nullable=False)
    recommendation = Column(String(64), nullable=False)
    scorecard_json = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class HumanReviewORM(Base):
    __tablename__ = "human_reviews"
    id = Column(String(64), primary_key=True)
    scorecard_id = Column(String(64), ForeignKey("scorecards.id"), nullable=False)
    session_id = Column(String(64), ForeignKey("interview_sessions.id"), nullable=False)
    reviewer_email = Column(String(256), nullable=False)
    override_recommendation = Column(String(64), nullable=False)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


def hash_email(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


class SessionRepository:
    """Thread-safe repository backing Candidates, Dossiers, Sessions, Turns, and Scorecards."""

    def __init__(self, database_url: str | None = None) -> None:
        url = database_url or config.DATABASE_URL
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, connect_args=connect_args, future=True)
        Base.metadata.create_all(self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, class_=Session)

    def close(self) -> None:
        self.engine.dispose()

    def create_candidate_and_session(
        self,
        full_name: str,
        email: str,
        external_ats_id: str = "",
        resume_uri: str = "",
        rubric_version: str = "1.0.0",
    ) -> tuple[str, str]:
        candidate_id = str(uuid4())
        session_id = str(uuid4())
        initial_state = SessionState(
            session_id=session_id,
            candidate_id=candidate_id,
            rubric_version=rubric_version,
            phase=SessionStatus.INVITED,
        )
        with self.SessionLocal() as db:
            db.add(
                CandidateORM(
                    id=candidate_id,
                    external_ats_id=external_ats_id,
                    full_name=full_name,
                    email_hash=hash_email(email),
                    resume_uri=resume_uri,
                )
            )
            db.add(
                InterviewSessionORM(
                    id=session_id,
                    candidate_id=candidate_id,
                    rubric_version=rubric_version,
                    status=SessionStatus.INVITED.value,
                    state_checkpoint_json=initial_state.model_dump_json(),
                )
            )
            db.commit()
        return candidate_id, session_id

    def set_session_jti(self, session_id: str, jti: str) -> None:
        with self.SessionLocal() as db:
            row = db.get(InterviewSessionORM, session_id)
            if row:
                row.token_jti = jti
                db.commit()

    def save_dossier(self, session_id: str, dossier: CandidateDossier) -> None:
        with self.SessionLocal() as db:
            existing = db.execute(
                select(CandidateDossierORM).where(
                    CandidateDossierORM.candidate_id == dossier.candidate_id
                )
            ).scalar_one_or_none()
            if existing:
                existing.dossier_json = dossier.model_dump_json()
            else:
                db.add(
                    CandidateDossierORM(
                        id=str(uuid4()),
                        candidate_id=dossier.candidate_id,
                        dossier_json=dossier.model_dump_json(),
                    )
                )
            sess = db.get(InterviewSessionORM, session_id)
            if sess and sess.status == SessionStatus.INVITED.value:
                sess.status = SessionStatus.INGESTION_READY.value
                state = SessionState.model_validate_json(sess.state_checkpoint_json)
                state.phase = SessionStatus.INGESTION_READY
                sess.state_checkpoint_json = state.model_dump_json()
            db.commit()

    def get_dossier(self, candidate_id: str) -> CandidateDossier | None:
        with self.SessionLocal() as db:
            row = db.execute(
                select(CandidateDossierORM).where(CandidateDossierORM.candidate_id == candidate_id)
            ).scalar_one_or_none()
            if not row:
                return None
            return CandidateDossier.model_validate_json(row.dossier_json)

    def get_session_bundle(self, session_id: str) -> dict[str, Any] | None:
        with self.SessionLocal() as db:
            sess = db.get(InterviewSessionORM, session_id)
            if not sess:
                return None
            cand = db.get(CandidateORM, sess.candidate_id)
            dossier_row = db.execute(
                select(CandidateDossierORM).where(
                    CandidateDossierORM.candidate_id == sess.candidate_id
                )
            ).scalar_one_or_none()
            turns_rows = db.execute(
                select(InterviewTurnORM)
                .where(InterviewTurnORM.session_id == session_id)
                .order_by(InterviewTurnORM.turn_index.asc())
            ).scalars().all()
            scorecard_row = db.execute(
                select(ScorecardORM).where(ScorecardORM.session_id == session_id)
            ).scalar_one_or_none()
            reviews_rows = db.execute(
                select(HumanReviewORM).where(HumanReviewORM.session_id == session_id)
            ).scalars().all()

            turns = [
                InterviewTurnRecord(
                    id=t.id,
                    session_id=t.session_id,
                    turn_index=t.turn_index,
                    speaker=t.speaker,
                    message_text=t.message_text,
                    move_type=t.move_type,
                    critic_tags=(
                        TurnCriticResult.model_validate_json(t.critic_tags_json)
                        if t.critic_tags_json
                        else None
                    ),
                    telemetry=(
                        TurnTelemetry.model_validate_json(t.telemetry_json)
                        if t.telemetry_json
                        else None
                    ),
                    created_at=t.created_at,
                )
                for t in turns_rows
            ]

            return {
                "session": sess,
                "candidate": cand,
                "state": SessionState.model_validate_json(sess.state_checkpoint_json),
                "dossier": (
                    CandidateDossier.model_validate_json(dossier_row.dossier_json)
                    if dossier_row
                    else None
                ),
                "turns": turns,
                "scorecard": (
                    Scorecard.model_validate_json(scorecard_row.scorecard_json)
                    if scorecard_row
                    else None
                ),
                "reviews": [
                    HumanReview(
                        id=r.id,
                        scorecard_id=r.scorecard_id,
                        session_id=r.session_id,
                        reviewer_email=r.reviewer_email,
                        override_recommendation=RecommendationBand(r.override_recommendation),
                        notes=r.notes,
                        created_at=r.created_at,
                    )
                    for r in reviews_rows
                ],
            }

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.SessionLocal() as db:
            sessions = db.execute(
                select(InterviewSessionORM).order_by(InterviewSessionORM.created_at.desc())
            ).scalars().all()
            items = []
            for s in sessions:
                cand = db.get(CandidateORM, s.candidate_id)
                sc = db.execute(
                    select(ScorecardORM).where(ScorecardORM.session_id == s.id)
                ).scalar_one_or_none()
                items.append(
                    {
                        "session_id": s.id,
                        "candidate_name": cand.full_name if cand else "Unknown",
                        "external_ats_id": cand.external_ats_id if cand else "",
                        "status": s.status,
                        "started_at": s.started_at.isoformat() if s.started_at else None,
                        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
                        "overall_score": sc.overall_score if sc else None,
                        "recommendation": sc.recommendation if sc else None,
                    }
                )
            return items

    def update_session_state(
        self,
        session_id: str,
        state: SessionState,
        consent_accepted: bool | None = None,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> None:
        with self.SessionLocal() as db:
            sess = db.get(InterviewSessionORM, session_id)
            if not sess:
                raise KeyError(f"Session {session_id} not found")
            sess.status = state.phase.value
            sess.state_checkpoint_json = state.model_dump_json()
            if consent_accepted is not None:
                sess.consent_accepted = consent_accepted
            if started_at is not None and sess.started_at is None:
                sess.started_at = started_at
            if ended_at is not None:
                sess.ended_at = ended_at
            db.commit()

    def append_turn(self, turn: InterviewTurnRecord) -> None:
        with self.SessionLocal() as db:
            db.add(
                InterviewTurnORM(
                    id=turn.id,
                    session_id=turn.session_id,
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    message_text=turn.message_text,
                    move_type=turn.move_type,
                    critic_tags_json=turn.critic_tags.model_dump_json() if turn.critic_tags else None,
                    telemetry_json=turn.telemetry.model_dump_json() if turn.telemetry else None,
                    created_at=turn.created_at,
                )
            )
            db.commit()

    def save_scorecard(self, scorecard: Scorecard) -> None:
        with self.SessionLocal() as db:
            existing = db.execute(
                select(ScorecardORM).where(ScorecardORM.session_id == scorecard.session_id)
            ).scalar_one_or_none()
            if existing:
                existing.overall_score = scorecard.overall_score
                existing.recommendation = scorecard.recommendation.value
                existing.scorecard_json = scorecard.model_dump_json()
            else:
                db.add(
                    ScorecardORM(
                        id=scorecard.id,
                        session_id=scorecard.session_id,
                        candidate_id=scorecard.candidate_id,
                        rubric_version=scorecard.rubric_version,
                        model_version=scorecard.model_version,
                        overall_score=scorecard.overall_score,
                        recommendation=scorecard.recommendation.value,
                        scorecard_json=scorecard.model_dump_json(),
                    )
                )
            sess = db.get(InterviewSessionORM, scorecard.session_id)
            if sess:
                sess.status = SessionStatus.SCORED.value
                state = SessionState.model_validate_json(sess.state_checkpoint_json)
                state.phase = SessionStatus.SCORED
                sess.state_checkpoint_json = state.model_dump_json()
            db.commit()

    def save_human_review(self, review: HumanReview) -> None:
        with self.SessionLocal() as db:
            db.add(
                HumanReviewORM(
                    id=review.id,
                    scorecard_id=review.scorecard_id,
                    session_id=review.session_id,
                    reviewer_email=review.reviewer_email,
                    override_recommendation=review.override_recommendation.value,
                    notes=review.notes,
                    created_at=review.created_at,
                )
            )
            db.commit()

    def purge_expired_candidates(
        self, retention_days: int | None = None, now: datetime | None = None
    ) -> int:
        """Delete candidate PII records older than retention_days in FK-safe order."""
        days = retention_days if retention_days is not None else config.PII_RETENTION_DAYS
        ref_now = now or datetime.now(timezone.utc)
        cutoff = ref_now - timedelta(days=days)
        with self.SessionLocal() as db:
            expired_cids = db.execute(
                select(CandidateORM.id).where(CandidateORM.created_at < cutoff)
            ).scalars().all()
            if not expired_cids:
                return 0
            expired_sids = db.execute(
                select(InterviewSessionORM.id).where(
                    InterviewSessionORM.candidate_id.in_(expired_cids)
                )
            ).scalars().all()
            if expired_sids:
                db.execute(delete(HumanReviewORM).where(HumanReviewORM.session_id.in_(expired_sids)))
                db.execute(delete(ScorecardORM).where(ScorecardORM.session_id.in_(expired_sids)))
                db.execute(
                    delete(InterviewTurnORM).where(InterviewTurnORM.session_id.in_(expired_sids))
                )
                db.execute(delete(InterviewSessionORM).where(InterviewSessionORM.id.in_(expired_sids)))
            db.execute(
                delete(CandidateDossierORM).where(CandidateDossierORM.candidate_id.in_(expired_cids))
            )
            db.execute(delete(CandidateORM).where(CandidateORM.id.in_(expired_cids)))
            db.commit()
            return len(expired_cids)


class ArtifactStore:
    """Stores raw resumes & exported scorecards in GCS when configured, or local disk for MVP dev."""

    def __init__(self, bucket_name: str | None = None, local_dir: str | None = None) -> None:
        self.bucket_name = (bucket_name if bucket_name is not None else config.GCS_BUCKET_NAME).strip()
        self.local_dir = Path(local_dir or config.LOCAL_ARTIFACT_DIR)
        self.local_dir.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, object_path: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        if self.bucket_name and not config.USE_MOCK_LLM:
            from google.cloud import storage  # lazy import so local dev works cleanly

            client = storage.Client(project=config.PROJECT_ID or None)
            blob = client.bucket(self.bucket_name).blob(object_path)
            blob.upload_from_string(data, content_type=content_type)
            return f"gs://{self.bucket_name}/{object_path}"

        target = self.local_dir / object_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target.resolve())

    def save_json(self, object_path: str, payload: dict[str, Any]) -> str:
        return self.save_bytes(
            object_path,
            json.dumps(payload, indent=2, default=str).encode("utf-8"),
            content_type="application/json",
        )
