"""FastAPI worker for Post-Interview Evaluation (Cloud Run `evaluator-service`)."""

from __future__ import annotations

import base64
import json

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from fde_interview.models import Scorecard
from fde_interview.storage import ArtifactStore, SessionRepository
from services.evaluator.scorer import RubricEvaluator

app = FastAPI(title="AI FDE Evaluator Worker", version="0.1.0")
repo = SessionRepository()
artifacts = ArtifactStore()
evaluator = RubricEvaluator(repo=repo, artifacts=artifacts)


class PubSubMessage(BaseModel):
    data: str


class PubSubEnvelope(BaseModel):
    message: PubSubMessage


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "evaluator-service"}


@app.post("/internal/evaluate/{session_id}", response_model=Scorecard)
async def evaluate_direct(session_id: str) -> Scorecard:
    try:
        return await evaluator.evaluate_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/internal/pubsub/evaluate", response_model=Scorecard)
async def evaluate_pubsub(envelope: PubSubEnvelope) -> Scorecard:
    try:
        decoded = base64.b64decode(envelope.message.data).decode("utf-8")
        payload = json.loads(decoded)
        session_id = payload["session_id"]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Pub/Sub payload: {exc}") from exc
    return await evaluate_direct(session_id)
