"""FastAPI microservice for Experience Ingestion (Cloud Run `ingestion-service`)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from fde_interview.models import CandidateDossier
from fde_interview.storage import ArtifactStore, SessionRepository
from services.ingestion.dossier_builder import build_candidate_dossier

app = FastAPI(title="AI FDE Ingestion Service", version="0.1.0")
repo = SessionRepository()
artifacts = ArtifactStore()


class IngestRequest(BaseModel):
    session_id: str
    candidate_id: str
    candidate_name: str
    resume_text: str
    filename: str = "resume.txt"


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "ingestion-service"}


@app.post("/internal/ingest", response_model=CandidateDossier)
async def ingest_candidate(req: IngestRequest) -> CandidateDossier:
    if not req.resume_text.strip():
        raise HTTPException(status_code=400, detail="resume_text must not be empty")
    artifacts.save_bytes(
        f"resumes/{req.candidate_id}/{req.filename}",
        req.resume_text.encode("utf-8"),
        content_type="text/plain",
    )
    dossier = await build_candidate_dossier(
        candidate_id=req.candidate_id,
        candidate_name=req.candidate_name,
        resume_text=req.resume_text,
    )
    repo.save_dossier(req.session_id, dossier)
    return dossier
