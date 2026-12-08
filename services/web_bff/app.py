"""Web Frontend & BFF Service (Cloud Run `web-bff`).

Runs either in microservices mode (calling ORCHESTRATOR_URL / INGESTION_URL / EVALUATOR_URL
with Cloud Run OIDC ID tokens) or in single-process local MVP mode when those URLs are unset.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from fde_interview import config
from fde_interview.auth import (
    create_candidate_token,
    extract_candidate_token,
    verify_candidate_token,
    verify_staff_identity,
)
from fde_interview.models import (
    CandidateTurnRequest,
    CreateInterviewRequest,
    HumanReview,
    HumanReviewRequest,
    SessionStatus,
    SessionView,
)
from fde_interview.storage import ArtifactStore, SessionRepository
from services.evaluator.scorer import RubricEvaluator
from services.ingestion.dossier_builder import build_candidate_dossier
from services.ingestion.parser import extract_resume_text
from services.orchestrator.agents import InterviewConductorAgent

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="AI FDE Interview Assistant (Web BFF)", version="0.1.0")
repo = SessionRepository()
artifacts = ArtifactStore()
local_conductor = InterviewConductorAgent(repo=repo)
local_evaluator = RubricEvaluator(repo=repo, artifacts=artifacts)


def _cloud_run_auth_headers(audience_url: str) -> dict[str, str]:
    """Attach a Cloud Run OIDC ID token for internal service-to-service calls."""
    if not audience_url.startswith("https://"):
        return {}
    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2 import id_token

        token = id_token.fetch_id_token(GoogleAuthRequest(), audience_url)
        return {"Authorization": f"Bearer {token}"}
    except Exception:
        return {}


def _strip_internal_turn_fields(turns: list[Any]) -> list[dict[str, Any]]:
    """Ensure hidden Turn Critic tags and move types never leak to the candidate browser."""
    safe = []
    for t in turns:
        safe.append(
            {
                "id": t.id,
                "turn_index": t.turn_index,
                "speaker": t.speaker,
                "message_text": t.message_text,
                "created_at": t.created_at.isoformat(),
            }
        )
    return safe


@app.get("/health")
@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "web-bff"}


@app.get("/", response_class=HTMLResponse)
@app.get("/admin", response_class=HTMLResponse)
async def admin_page(
    request: Request,
    _staff_email: str = Depends(verify_staff_identity),
) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name="admin.html", context={})


@app.get("/interview/{session_id}", response_class=HTMLResponse)
async def candidate_page(request: Request, session_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="candidate.html",
        context={"session_id": session_id},
    )


# ---------------------------------------------------------------------------
# Candidate-Facing API (Scoped JWT required)
# ---------------------------------------------------------------------------


@app.get("/api/v1/candidate/session/{session_id}")
async def get_candidate_session(
    session_id: str,
    token: str = Depends(extract_candidate_token),
) -> dict[str, Any]:
    verify_candidate_token(token, session_id)
    bundle = repo.get_session_bundle(session_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Interview session not found")

    sess = bundle["session"]
    cand = bundle["candidate"]
    state = bundle["state"]
    return {
        "session_id": session_id,
        "candidate_name": cand.full_name if cand else "Candidate",
        "role_applied": "AI Forward Deployed Engineer",
        "status": sess.status,
        "consent_accepted": sess.consent_accepted,
        "elapsed_seconds": state.elapsed_seconds,
        "hard_stop_seconds": config.HARD_STOP_SECONDS,
        "turns": _strip_internal_turn_fields(bundle["turns"]),
    }


@app.post("/api/v1/candidate/session/{session_id}/start")
async def start_candidate_session(
    session_id: str,
    token: str = Depends(extract_candidate_token),
) -> dict[str, Any]:
    verify_candidate_token(token, session_id)
    if config.ORCHESTRATOR_URL:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{config.ORCHESTRATOR_URL}/internal/sessions/{session_id}/start",
                headers=_cloud_run_auth_headers(config.ORCHESTRATOR_URL),
            )
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)
            return resp.json()

    try:
        state, greeting = await local_conductor.start_session(session_id)
        return {"session_id": session_id, "status": state.phase.value, "greeting": greeting}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/candidate/session/{session_id}/turns")
async def submit_candidate_turn(
    session_id: str,
    req: CandidateTurnRequest,
    token: str = Depends(extract_candidate_token),
) -> StreamingResponse:
    verify_candidate_token(token, session_id)

    async def event_stream():
        if config.ORCHESTRATOR_URL:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST",
                    f"{config.ORCHESTRATOR_URL}/internal/sessions/{session_id}/turns/stream",
                    headers=_cloud_run_auth_headers(config.ORCHESTRATOR_URL),
                    json=req.model_dump(mode="json"),
                ) as resp:
                    async for line in resp.aiter_lines():
                        yield line + "\n"
            return

        async for item in local_conductor.stream_turn(
            session_id=session_id,
            raw_message=req.message,
            telemetry=req.telemetry,
        ):
            if item["event"] == "done" and item["data"].get("completed"):
                await local_evaluator.evaluate_session(session_id)
            yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/v1/candidate/session/{session_id}/finish")
async def finish_candidate_session(
    session_id: str,
    token: str = Depends(extract_candidate_token),
) -> dict[str, Any]:
    verify_candidate_token(token, session_id)
    bundle = repo.get_session_bundle(session_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Session not found")

    state = bundle["state"]
    state.phase = SessionStatus.COMPLETED
    repo.update_session_state(session_id, state, ended_at=datetime.now(timezone.utc))

    if config.EVALUATOR_URL:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{config.EVALUATOR_URL}/internal/evaluate/{session_id}",
                headers=_cloud_run_auth_headers(config.EVALUATOR_URL),
            )
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)
            return {"status": "SCORED", "scorecard": resp.json()}

    scorecard = await local_evaluator.evaluate_session(session_id)
    return {"status": "SCORED", "scorecard": scorecard.model_dump(mode="json")}


# ---------------------------------------------------------------------------
# Internal Hiring Manager / Recruiter API (IAP / OIDC Staff Protected)
# ---------------------------------------------------------------------------


@app.get("/api/v1/admin/interviews")
async def list_interviews(staff_email: str = Depends(verify_staff_identity)) -> dict[str, Any]:
    return {"reviewer": staff_email, "interviews": repo.list_sessions()}


@app.post("/api/v1/admin/interviews")
async def create_interview_json(
    req: CreateInterviewRequest,
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    if not req.resume_text.strip():
        raise HTTPException(status_code=400, detail="resume_text is required")
    return await _provision_interview(
        full_name=req.full_name,
        email=req.email,
        external_ats_id=req.external_ats_id,
        resume_bytes=req.resume_text.encode("utf-8"),
        filename="resume.txt",
        created_by=staff_email,
    )


ALLOWED_RESUME_EXTENSIONS = {".pdf", ".docx"}
MAX_RESUME_BYTES = 10 * 1024 * 1024  # 10 MB


@app.post("/api/v1/admin/interviews/upload")
async def create_interview_upload(
    full_name: str = Form(...),
    email: str = Form(...),
    external_ats_id: str = Form(""),
    resume_file: UploadFile = File(...),
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    filename = resume_file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Please upload a .pdf or .docx resume.",
        )
    raw_bytes = await resume_file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded resume file is empty.")
    if len(raw_bytes) > MAX_RESUME_BYTES:
        raise HTTPException(status_code=400, detail="Resume file exceeds 10 MB limit.")

    return await _provision_interview(
        full_name=full_name,
        email=email,
        external_ats_id=external_ats_id,
        resume_bytes=raw_bytes,
        filename=Path(filename).name,
        created_by=staff_email,
    )


async def _provision_interview(
    full_name: str,
    email: str,
    external_ats_id: str,
    resume_bytes: bytes,
    filename: str,
    created_by: str,
) -> dict[str, Any]:
    try:
        resume_text = extract_resume_text(resume_bytes, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not resume_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Could not extract readable text from resume. If it is a scanned PDF, please paste the text instead.",
        )

    candidate_id, session_id = repo.create_candidate_and_session(
        full_name=full_name,
        email=email,
        external_ats_id=external_ats_id,
    )
    resume_uri = artifacts.save_bytes(f"resumes/{candidate_id}/{filename}", resume_bytes)

    if config.INGESTION_URL:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{config.INGESTION_URL}/internal/ingest",
                headers=_cloud_run_auth_headers(config.INGESTION_URL),
                json={
                    "session_id": session_id,
                    "candidate_id": candidate_id,
                    "candidate_name": full_name,
                    "resume_text": resume_text,
                    "filename": filename,
                },
            )
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)
            dossier_data = resp.json()
    else:
        dossier = await build_candidate_dossier(
            candidate_id=candidate_id,
            candidate_name=full_name,
            resume_text=resume_text,
        )
        repo.save_dossier(session_id, dossier)
        dossier_data = dossier.model_dump(mode="json")

    token, jti = create_candidate_token(session_id=session_id, candidate_id=candidate_id)
    repo.set_session_jti(session_id, jti)

    return {
        "session_id": session_id,
        "candidate_id": candidate_id,
        "created_by": created_by,
        "resume_uri": resume_uri,
        "candidate_token": token,
        "interview_url": f"/interview/{session_id}?token={token}",
        "dossier": dossier_data,
    }


@app.get("/api/v1/admin/interviews/{session_id}")
async def get_interview_detail(
    session_id: str,
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    bundle = repo.get_session_bundle(session_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Session not found")

    sess = bundle["session"]
    cand = bundle["candidate"]
    view = SessionView(
        session_id=session_id,
        candidate_name=cand.full_name if cand else "Candidate",
        role_applied="AI Forward Deployed Engineer",
        status=SessionStatus(sess.status),
        consent_accepted=sess.consent_accepted,
        started_at=sess.started_at,
        ended_at=sess.ended_at,
        elapsed_seconds=bundle["state"].elapsed_seconds,
        turns=bundle["turns"],
        state=bundle["state"].model_dump(mode="json"),
    )
    return {
        "viewer": staff_email,
        "session": view.model_dump(mode="json"),
        "dossier": bundle["dossier"].model_dump(mode="json") if bundle["dossier"] else None,
        "scorecard": bundle["scorecard"].model_dump(mode="json") if bundle["scorecard"] else None,
        "reviews": [r.model_dump(mode="json") for r in bundle["reviews"]],
    }


@app.post("/api/v1/admin/interviews/{session_id}/score")
async def trigger_scoring(
    session_id: str,
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    if config.EVALUATOR_URL:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{config.EVALUATOR_URL}/internal/evaluate/{session_id}",
                headers=_cloud_run_auth_headers(config.EVALUATOR_URL),
            )
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)
            return {"triggered_by": staff_email, "scorecard": resp.json()}

    scorecard = await local_evaluator.evaluate_session(session_id)
    return {"triggered_by": staff_email, "scorecard": scorecard.model_dump(mode="json")}


@app.post("/api/v1/admin/interviews/{session_id}/review")
async def submit_human_review(
    session_id: str,
    req: HumanReviewRequest,
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    bundle = repo.get_session_bundle(session_id)
    if not bundle or not bundle["scorecard"]:
        raise HTTPException(status_code=404, detail="Scorecard not found for session")
    review = HumanReview(
        scorecard_id=bundle["scorecard"].id,
        session_id=session_id,
        reviewer_email=staff_email,
        override_recommendation=req.override_recommendation,
        notes=req.notes,
    )
    repo.save_human_review(review)
    return {"review": review.model_dump(mode="json")}


@app.post("/api/v1/admin/maintenance/purge-expired")
async def purge_expired_pii(
    retention_days: int | None = None,
    staff_email: str = Depends(verify_staff_identity),
) -> dict[str, Any]:
    purged_count = repo.purge_expired_candidates(retention_days=retention_days)
    return {
        "triggered_by": staff_email,
        "retention_days": retention_days if retention_days is not None else config.PII_RETENTION_DAYS,
        "purged_candidates": purged_count,
    }
