"""FastAPI microservice for Google ADK Interview Orchestrator (Cloud Run `orchestrator-service`)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from fde_interview import config
from fde_interview.models import CandidateTurnRequest, TurnTelemetry
from fde_interview.storage import SessionRepository
from services.orchestrator.agents import InterviewConductorAgent

app = FastAPI(title="AI FDE ADK Orchestrator Service", version="0.1.0")
repo = SessionRepository()
conductor = InterviewConductorAgent(repo=repo)


class StartSessionResponse(BaseModel):
    session_id: str
    status: str
    greeting: str


def publish_interview_completed(session_id: str) -> None:
    """Publish InterviewCompleted event to Cloud Pub/Sub when running in GCP."""
    if config.USE_MOCK_LLM or not config.PROJECT_ID:
        return
    try:
        from google.cloud import pubsub_v1

        publisher = pubsub_v1.PublisherClient()
        topic_path = publisher.topic_path(config.PROJECT_ID, config.PUBSUB_EVAL_TOPIC)
        payload = json.dumps({"session_id": session_id}).encode("utf-8")
        publisher.publish(topic_path, payload).result(timeout=10)
    except Exception:
        # In local/hybrid mode evaluator can also be invoked directly
        pass


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "orchestrator-service"}


@app.post("/internal/sessions/{session_id}/start", response_model=StartSessionResponse)
async def start_session(session_id: str) -> StartSessionResponse:
    try:
        state, greeting = await conductor.start_session(session_id)
        return StartSessionResponse(
            session_id=session_id,
            status=state.phase.value,
            greeting=greeting,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/internal/sessions/{session_id}/turns/stream")
async def stream_turn_sse(session_id: str, req: CandidateTurnRequest) -> StreamingResponse:
    async def event_generator():
        try:
            async for item in conductor.stream_turn(
                session_id=session_id,
                raw_message=req.message,
                telemetry=req.telemetry,
            ):
                if item["event"] == "done" and item["data"].get("completed"):
                    publish_interview_completed(session_id)
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
        except KeyError as exc:
            yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"
        except ValueError as exc:
            yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/internal/sessions/{session_id}/finish")
async def force_finish_session(session_id: str) -> dict[str, Any]:
    bundle = repo.get_session_bundle(session_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Session not found")
    state = bundle["state"]
    from datetime import datetime, timezone
    from fde_interview.models import SessionStatus

    state.phase = SessionStatus.COMPLETED
    repo.update_session_state(session_id, state, ended_at=datetime.now(timezone.utc))
    publish_interview_completed(session_id)
    return {"session_id": session_id, "status": state.phase.value}
