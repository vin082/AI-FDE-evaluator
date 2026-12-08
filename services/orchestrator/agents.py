"""Google ADK Interview Conductor, Turn Critic, and Persona orchestration (per ADR-001)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from fde_interview import config
from fde_interview.llm import LLMClient, get_llm_client
from fde_interview.models import (
    CandidateDossier,
    CompetencyName,
    InterviewTurnRecord,
    NextMove,
    SessionState,
    SessionStatus,
    TurnCriticResult,
    TurnTelemetry,
)
from fde_interview.storage import SessionRepository
from services.orchestrator.guardrails import PromptGuard
from services.orchestrator.prompts import INTERVIEWER_SYSTEM_PROMPT, TURN_CRITIC_SYSTEM_PROMPT

try:
    from google.adk.agents import BaseAgent, LlmAgent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.events import Event
    from google.genai import types as genai_types

    ADK_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback shim if google-adk is absent
    ADK_AVAILABLE = False
    BaseAgent = object  # type: ignore[assignment, misc]
    LlmAgent = object  # type: ignore[assignment, misc]
    InvocationContext = Any  # type: ignore[assignment, misc]
    Event = Any  # type: ignore[assignment, misc]
    genai_types = None  # type: ignore[assignment]


class InterviewConductorAgent(BaseAgent):  # type: ignore[valid-type, misc]
    """Deterministic ADK BaseAgent orchestrating Guard -> TurnCritic -> Policy -> Persona."""

    def __init__(
        self,
        repo: SessionRepository,
        llm: LLMClient | None = None,
        guard: PromptGuard | None = None,
        name: str = "interview_conductor",
    ) -> None:
        if ADK_AVAILABLE:
            sub_agents = []
            if not config.USE_MOCK_LLM:
                sub_agents = [
                    LlmAgent(
                        name="turn_critic_agent",
                        model=config.LLM_MODEL_NAME,
                        instruction=TURN_CRITIC_SYSTEM_PROMPT,
                    ),
                    LlmAgent(
                        name="interviewer_persona_agent",
                        model=config.PRO_MODEL_NAME,
                        instruction=INTERVIEWER_SYSTEM_PROMPT,
                    ),
                ]
            super().__init__(name=name, sub_agents=sub_agents)
        self._repo = repo
        self._llm = llm or get_llm_client()
        self._guard = guard or PromptGuard()
        self._start_locks: dict[str, asyncio.Lock] = {}

    def select_next_move(
        self,
        state: SessionState,
        dossier: CandidateDossier,
        critic: TurnCriticResult,
        elapsed_seconds: int,
    ) -> NextMove:
        """Deterministic state-machine policy ensuring anti-cheat depth & competency coverage."""
        if elapsed_seconds >= config.HARD_STOP_SECONDS or elapsed_seconds >= config.SOFT_WRAP_SECONDS:
            return NextMove.WRAP_UP

        # Cap MVP session length cleanly if all competencies are covered after sufficient turns
        uncovered = [c for c, count in state.competency_coverage.items() if count == 0]
        if not uncovered and state.turn_count >= 8:
            return NextMove.WRAP_UP

        if not critic.consistency_ok or critic.contradiction_note:
            return NextMove.CHECK_CONSISTENCY

        projects = dossier.projects
        current_proj = (
            projects[min(state.current_project_index, len(projects) - 1)].project_name
            if projects
            else "Prior AI Project"
        )

        # If candidate gave vague/generic answer and we haven't exhausted probes on this project -> drill down
        if critic.specificity_score <= 2 and state.probes_on_current_project < config.MAX_PROBES_PER_PROJECT:
            return NextMove.PROBE_DEEPER

        # Once technical depth is demonstrated (or max probes hit), inject an FDE client constraint twist
        if current_proj not in state.twists_delivered_for_projects:
            return NextMove.INJECT_CONSTRAINT

        # Rotate to next resume project or wrap up
        if state.current_project_index + 1 < len(projects):
            return NextMove.ASK_NEW_ANCHOR

        if state.turn_count >= 6:
            return NextMove.WRAP_UP
        return NextMove.PROBE_DEEPER

    async def start_session(self, session_id: str) -> tuple[SessionState, str]:
        """Record consent, initialize ACTIVE_WARMUP state, and generate experience-anchored greeting."""
        lock = self._start_locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            bundle = self._repo.get_session_bundle(session_id)
            if not bundle:
                raise KeyError(f"Session {session_id} not found")

            state: SessionState = bundle["state"]
            dossier: CandidateDossier | None = bundle["dossier"]
            if not dossier:
                raise ValueError("Candidate dossier is not ready yet.")

            turns: list[InterviewTurnRecord] = bundle["turns"]
            if turns:
                # Resuming or concurrent /start click: return existing opening message idempotently
                last_assistant = next((t for t in reversed(turns) if t.speaker == "assistant"), None)
                return state, (last_assistant.message_text if last_assistant else "")

            now = datetime.now(timezone.utc)
            state.phase = SessionStatus.ACTIVE_WARMUP
            state.last_move = NextMove.ASK_NEW_ANCHOR
            first_project = dossier.projects[0].project_name if dossier.projects else "your primary AI project"

            prompt = (
                f"CANDIDATE_NAME: {dossier.candidate_name}\n"
                f"TARGET_PROJECT: {first_project}\n"
                f"NEXT_MOVE: WARMUP\n"
                f"PROJECT_SUMMARY: {dossier.projects[0].summary if dossier.projects else dossier.raw_resume_summary}\n"
                f"Generate a concise opening greeting and ask the first experience-anchored question about '{first_project}'."
            )
            greeting = await self._llm.generate_text(
                prompt=prompt,
                system_prompt=INTERVIEWER_SYSTEM_PROMPT,
                model_name=config.PRO_MODEL_NAME,
            )

            self._repo.update_session_state(
                session_id=session_id,
                state=state,
                consent_accepted=True,
                started_at=now,
            )
            self._repo.append_turn(
                InterviewTurnRecord(
                    session_id=session_id,
                    turn_index=0,
                    speaker="assistant",
                    message_text=greeting,
                    move_type="WARMUP",
                )
            )
            return state, greeting

    async def stream_turn(
        self,
        session_id: str,
        raw_message: str,
        telemetry: TurnTelemetry | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Process one candidate turn through Guard -> TurnCritic -> Policy -> Persona SSE stream."""
        bundle = self._repo.get_session_bundle(session_id)
        if not bundle:
            raise KeyError(f"Session {session_id} not found")

        sess = bundle["session"]
        state: SessionState = bundle["state"]
        dossier: CandidateDossier | None = bundle["dossier"]
        turns: list[InterviewTurnRecord] = bundle["turns"]

        if state.phase in (SessionStatus.COMPLETED, SessionStatus.TIMED_OUT, SessionStatus.SCORED):
            yield {"event": "done", "data": {"status": state.phase.value, "message": "Interview already completed."}}
            return

        if not dossier:
            raise ValueError("Candidate dossier not available.")

        now = datetime.now(timezone.utc)
        started_at = sess.started_at or now
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        elapsed_seconds = int((now - started_at).total_seconds())
        state.elapsed_seconds = elapsed_seconds

        next_turn_idx = (turns[-1].turn_index + 1) if turns else 0

        # 1. Safety & Prompt-Injection Guard
        guard_res = self._guard.screen_input(raw_message)
        if not guard_res.allowed and guard_res.injection_detected:
            critic_result = TurnCriticResult(
                specificity_score=1,
                consistency_ok=False,
                injection_detected=True,
                detected_gaps=[guard_res.reason],
                recommended_action=NextMove.PROBE_DEEPER,
            )
            self._repo.append_turn(
                InterviewTurnRecord(
                    session_id=session_id,
                    turn_index=next_turn_idx,
                    speaker="candidate",
                    message_text=raw_message,
                    critic_tags=critic_result,
                    telemetry=telemetry,
                )
            )
            current_proj = (
                dossier.projects[min(state.current_project_index, len(dossier.projects) - 1)].project_name
                if dossier.projects
                else "your architecture"
            )
            deflection = (
                f"Let's keep our focus on your engineering experience. "
                f"Returning to '{current_proj}': what specific technical failure mode did you personally debug in production?"
            )
            self._repo.append_turn(
                InterviewTurnRecord(
                    session_id=session_id,
                    turn_index=next_turn_idx + 1,
                    speaker="assistant",
                    message_text=deflection,
                    move_type="INJECTION_DEFLECTION",
                )
            )
            state.turn_count += 1
            state.open_contradictions.append("Prompt-injection attempt blocked.")
            self._repo.update_session_state(session_id, state)
            yield {"event": "token", "data": {"text": deflection}}
            yield {
                "event": "done",
                "data": {"status": state.phase.value, "move": "INJECTION_DEFLECTION", "completed": False},
            }
            return

        if not guard_res.allowed:
            raise ValueError(guard_res.reason)

        # 2. Hidden Turn Critic (ADK TurnCriticAgent / Gemini Flash)
        current_proj_obj = (
            dossier.projects[min(state.current_project_index, len(dossier.projects) - 1)]
            if dossier.projects
            else None
        )
        current_proj_name = current_proj_obj.project_name if current_proj_obj else "Prior AI System"
        recent_history = "\n".join(f"{t.speaker.upper()}: {t.message_text}" for t in turns[-6:])
        critic_prompt = (
            f"TARGET_PROJECT: {current_proj_name}\n"
            f"PROJECT_CLAIMS: {current_proj_obj.model_dump_json() if current_proj_obj else '{}'}\n"
            f"RECENT_HISTORY:\n{recent_history}\n\n"
            f"LATEST_CANDIDATE_TURN:\n{guard_res.sanitized_text}"
        )
        critic_result = await self._llm.generate_structured(
            prompt=critic_prompt,
            system_prompt=TURN_CRITIC_SYSTEM_PROMPT,
            schema=TurnCriticResult,
            model_name=config.LLM_MODEL_NAME,
        )

        # Persist candidate turn with critic tags & advisory telemetry
        self._repo.append_turn(
            InterviewTurnRecord(
                session_id=session_id,
                turn_index=next_turn_idx,
                speaker="candidate",
                message_text=raw_message,
                critic_tags=critic_result,
                telemetry=telemetry,
            )
        )

        # Update competency & depth counters
        state.turn_count += 1
        for comp in critic_result.demonstrated_competencies:
            state.competency_coverage[comp.value] = state.competency_coverage.get(comp.value, 0) + 1
        state.project_depth_scores[current_proj_name] = max(
            state.project_depth_scores.get(current_proj_name, 0),
            critic_result.specificity_score,
        )
        if critic_result.contradiction_note:
            state.open_contradictions.append(critic_result.contradiction_note)

        # 3. Deterministic Policy Selection
        next_move = self.select_next_move(state, dossier, critic_result, elapsed_seconds)

        if next_move == NextMove.ASK_NEW_ANCHOR and state.current_project_index + 1 < len(dossier.projects):
            state.current_project_index += 1
            state.probes_on_current_project = 0
            current_proj_obj = dossier.projects[state.current_project_index]
            current_proj_name = current_proj_obj.project_name
        elif next_move == NextMove.PROBE_DEEPER:
            state.probes_on_current_project += 1
        elif next_move == NextMove.INJECT_CONSTRAINT:
            state.twists_delivered_for_projects.append(current_proj_name)
            state.competency_coverage[CompetencyName.FDE_CLIENT_DISCOVERY.value] = (
                state.competency_coverage.get(CompetencyName.FDE_CLIENT_DISCOVERY.value, 0) + 1
            )

        # Transition phase cleanly
        if elapsed_seconds >= config.HARD_STOP_SECONDS:
            state.phase = SessionStatus.TIMED_OUT
        elif next_move == NextMove.WRAP_UP and state.phase == SessionStatus.WRAPPING_UP:
            state.phase = SessionStatus.COMPLETED
        elif next_move == NextMove.WRAP_UP:
            state.phase = SessionStatus.WRAPPING_UP
        else:
            state.phase = SessionStatus.ACTIVE_DEEP_DIVE
        state.last_move = next_move

        # Pick client twist matching current project if injecting constraint
        twist_text = ""
        if next_move == NextMove.INJECT_CONSTRAINT:
            matching_hook = next(
                (h for h in dossier.client_twists if h.project_name == current_proj_name),
                dossier.client_twists[0] if dossier.client_twists else None,
            )
            twist_text = (
                matching_hook.client_constraint_twist
                if matching_hook
                else "Client demands PII redaction and p95 latency under 700ms."
            )

        # 4. Interviewer Persona Response Stream (ADK InterviewerPersonaAgent / Gemini Pro)
        persona_prompt = (
            f"CANDIDATE_NAME: {dossier.candidate_name}\n"
            f"TARGET_PROJECT: {current_proj_name}\n"
            f"NEXT_MOVE: {next_move.value}\n"
            f"CLIENT_TWIST: {twist_text}\n"
            f"DETECTED_GAPS: {', '.join(critic_result.detected_gaps)}\n"
            f"RECENT_HISTORY:\n{recent_history}\n\n"
            f"LATEST_CANDIDATE_TURN:\n{guard_res.sanitized_text}"
        )

        chunks: list[str] = []
        async for token in self._llm.stream_text(
            prompt=persona_prompt,
            system_prompt=INTERVIEWER_SYSTEM_PROMPT,
            model_name=config.PRO_MODEL_NAME,
        ):
            chunks.append(token)
            yield {"event": "token", "data": {"text": token}}

        full_reply = "".join(chunks).strip()
        self._repo.append_turn(
            InterviewTurnRecord(
                session_id=session_id,
                turn_index=next_turn_idx + 1,
                speaker="assistant",
                message_text=full_reply,
                move_type=next_move.value,
            )
        )

        completed = state.phase in (SessionStatus.COMPLETED, SessionStatus.TIMED_OUT)
        self._repo.update_session_state(
            session_id=session_id,
            state=state,
            ended_at=now if completed else None,
        )

        yield {
            "event": "done",
            "data": {
                "status": state.phase.value,
                "move": next_move.value,
                "completed": completed,
                "turn_count": state.turn_count,
            },
        }

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncIterator[Event]:
        """ADK BaseAgent entrypoint allowing direct invocation via Google ADK Runner."""
        session_id = str(ctx.session.id)
        user_text = ""
        if ctx.user_content and getattr(ctx.user_content, "parts", None):
            user_text = "".join(getattr(p, "text", "") or "" for p in ctx.user_content.parts)

        collected: list[str] = []
        async for item in self.stream_turn(session_id=session_id, raw_message=user_text):
            if item["event"] == "token":
                collected.append(item["data"]["text"])

        if ADK_AVAILABLE and genai_types is not None:
            yield Event(
                author=self.name,
                content=genai_types.Content(
                    role="model",
                    parts=[genai_types.Part(text="".join(collected).strip())],
                ),
            )
