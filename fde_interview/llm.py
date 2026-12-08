"""LLMClient interface, Vertex AI Gemini implementation, and deterministic MockLLMClient for offline dev/evals."""

from __future__ import annotations

import json
import re
from typing import AsyncIterator, Protocol, Type, TypeVar

from pydantic import BaseModel

from fde_interview import config
from fde_interview.models import (
    CandidateDossier,
    Citation,
    CompetencyName,
    CompetencyScore,
    NextMove,
    ProjectClaim,
    RecommendationBand,
    ScenarioHook,
    Scorecard,
    TurnCriticResult,
)
from fde_interview.rubric import AI_FDE_RUBRIC, AI_FDE_RUBRIC_VERSION

T = TypeVar("T", bound=BaseModel)


class LLMClient(Protocol):
    async def generate_text(self, prompt: str, system_prompt: str, model_name: str | None = None) -> str: ...
    async def stream_text(
        self, prompt: str, system_prompt: str, model_name: str | None = None
    ) -> AsyncIterator[str]: ...
    async def generate_structured(
        self, prompt: str, system_prompt: str, schema: Type[T], model_name: str | None = None
    ) -> T: ...


class VertexGeminiClient:
    """Vertex AI Gemini client using google-genai with IAM auth (no static API keys in GCP)."""

    def __init__(self, project_id: str | None = None, location: str | None = None) -> None:
        from google import genai  # lazy import

        self.project_id = project_id or config.PROJECT_ID
        self.location = location or config.LOCATION
        self.client = genai.Client(vertexai=True, project=self.project_id, location=self.location)

    async def generate_text(self, prompt: str, system_prompt: str, model_name: str | None = None) -> str:
        from google.genai import types

        resp = await self.client.aio.models.generate_content(
            model=model_name or config.LLM_MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system_prompt, temperature=0.3),
        )
        return resp.text or ""

    async def stream_text(
        self, prompt: str, system_prompt: str, model_name: str | None = None
    ) -> AsyncIterator[str]:
        from google.genai import types

        stream = await self.client.aio.models.generate_content_stream(
            model=model_name or config.LLM_MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system_prompt, temperature=0.4),
        )
        async for chunk in stream:
            if chunk.text:
                yield chunk.text

    async def generate_structured(
        self, prompt: str, system_prompt: str, schema: Type[T], model_name: str | None = None
    ) -> T:
        from google.genai import types

        resp = await self.client.aio.models.generate_content(
            model=model_name or config.LLM_MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.1,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
        return schema.model_validate_json(resp.text or "{}")


class MockLLMClient:
    """Deterministic experience-grounded mock LLM for offline tests, local UI demos, and CI evals."""

    async def generate_text(self, prompt: str, system_prompt: str, model_name: str | None = None) -> str:
        # Extract project / twist / move context embedded by orchestrator prompts
        project_match = re.search(r"TARGET_PROJECT:\s*(.+)", prompt)
        move_match = re.search(r"NEXT_MOVE:\s*(\w+)", prompt)
        twist_match = re.search(r"CLIENT_TWIST:\s*(.+)", prompt)
        cand_match = re.search(r"CANDIDATE_NAME:\s*(.+)", prompt)
        last_answer_match = re.search(r"<candidate_response>\s*(.*?)\s*</candidate_response>", prompt, re.DOTALL)

        project = project_match.group(1).strip() if project_match else "your recent AI system"
        move = move_match.group(1).strip() if move_match else NextMove.ASK_NEW_ANCHOR.value
        twist = twist_match.group(1).strip() if twist_match else "latency SLA tightened to 700ms p95 with strict PII masking"
        cand_name = cand_match.group(1).strip() if cand_match else "there"
        last_answer = last_answer_match.group(1).strip() if last_answer_match else ""

        if move == "WARMUP":
            return (
                f"Hi {cand_name}, thanks for joining today's AI Forward Deployed Engineer technical screen. "
                f"I reviewed your background, especially your work on '{project}'. "
                f"To kick off, walk me through what YOU personally owned in '{project}' and the hardest production trade-off you had to make."
            )
        if move == NextMove.PROBE_DEEPER.value:
            return (
                f"Thanks for sharing that context on '{project}'. I want to dig one layer deeper into the actual mechanics: "
                f"how did you measure output quality or failure modes in production, and what specifically broke first under real user traffic?"
            )
        if move == NextMove.INJECT_CONSTRAINT.value:
            return (
                f"Got it—now let's put an FDE customer twist on '{project}': {twist}. "
                f"Walk me through what breaks first in the architecture you just described and how you would re-scope it for a client demo vs. production."
            )
        if move == NextMove.CHECK_CONSISTENCY.value:
            return (
                f"Hold on—earlier you mentioned one set of constraints on '{project}', yet your latest answer shifts that assumption. "
                f"Can you clarify the exact data flow and who owned the final production deployment?"
            )
        if move == NextMove.WRAP_UP.value:
            return (
                f"Thank you, {cand_name}—we've covered your experience across applied AI, production systems, and client trade-offs. "
                f"Before we wrap up, is there any critical context from '{project}' or questions about our AI FDE team you'd like to share?"
            )
        snippet = last_answer[:60].replace("\n", " ") if last_answer else "that system"
        return (
            f"Building on what you noted about '{snippet}', let's shift to another experience anchor: "
            f"in '{project}', how did you align stakeholders when accuracy and latency pulled in opposite directions?"
        )

    async def stream_text(
        self, prompt: str, system_prompt: str, model_name: str | None = None
    ) -> AsyncIterator[str]:
        full = await self.generate_text(prompt, system_prompt, model_name=model_name)
        words = full.split(" ")
        for idx, word in enumerate(words):
            yield word + (" " if idx < len(words) - 1 else "")

    async def generate_structured(
        self, prompt: str, system_prompt: str, schema: Type[T], model_name: str | None = None
    ) -> T:
        if schema is CandidateDossier:
            return self._mock_dossier(prompt)  # type: ignore[return-value]
        if schema is TurnCriticResult:
            return self._mock_critic(prompt)  # type: ignore[return-value]
        if schema is Scorecard:
            return self._mock_scorecard(prompt)  # type: ignore[return-value]
        raise ValueError(f"Unsupported structured schema in MockLLMClient: {schema.__name__}")

    def _mock_dossier(self, prompt: str) -> CandidateDossier:
        cid = re.search(r"CANDIDATE_ID:\s*(.+)", prompt)
        cname = re.search(r"CANDIDATE_NAME:\s*(.+)", prompt)
        text_match = re.search(r"RESUME_TEXT:\s*(.*)", prompt, re.DOTALL)
        resume_text = text_match.group(1).strip() if text_match else ""

        projects: list[ProjectClaim] = []
        for line in resume_text.splitlines():
            clean = line.strip(" -*\t")
            if len(clean) > 20 and any(
                kw in clean.lower()
                for kw in ("rag", "agent", "llm", "gcp", "cloud", "pipeline", "api", "search", "chatbot", "eval")
            ):
                title = clean[:60].split(":")[0].strip()
                projects.append(
                    ProjectClaim(
                        project_name=title,
                        organization="Resume Claim",
                        role_title="AI Engineer",
                        summary=clean,
                        tech_stack=["Vertex AI", "Python", "RAG", "Cloud Run"],
                        metrics_claimed=["Claimed latency/accuracy improvement in resume"],
                        ambiguities=["Exact personal ownership vs. team scope", "Production eval methodology"],
                        target_competencies=[
                            CompetencyName.APPLIED_AI,
                            CompetencyName.PRODUCTION_CLOUD,
                        ],
                    )
                )
            if len(projects) >= 3:
                break

        if not projects:
            projects = [
                ProjectClaim(
                    project_name="Enterprise RAG & Agent Platform",
                    organization="Prior Role",
                    role_title="Applied AI Engineer",
                    summary=resume_text[:240] or "Built production LLM workflows and APIs.",
                    tech_stack=["Python", "Gemini", "Vector Search", "FastAPI"],
                    metrics_claimed=["Reduced manual triage time"],
                    ambiguities=["Chunking strategy and eval baseline unclear"],
                    target_competencies=[CompetencyName.APPLIED_AI, CompetencyName.PRODUCTION_CLOUD],
                )
            ]

        twists = [
            ScenarioHook(
                project_name=p.project_name,
                domain="Enterprise Client Deployment",
                client_constraint_twist=(
                    f"The client compliance team bans sending raw PII externally and requires p95 latency under 700ms for '{p.project_name}'"
                ),
                target_competency=CompetencyName.FDE_CLIENT_DISCOVERY,
            )
            for p in projects
        ]

        return CandidateDossier(
            candidate_id=cid.group(1).strip() if cid else "mock-candidate",
            candidate_name=cname.group(1).strip() if cname else "Candidate",
            raw_resume_summary=resume_text[:400],
            projects=projects,
            verification_targets=[
                "Distinguish personal engineering decisions from team-level outcomes",
                "Verify concrete retrieval/eval metrics and production failure post-mortems",
            ],
            client_twists=twists,
        )

    def _mock_critic(self, prompt: str) -> TurnCriticResult:
        ans_match = re.search(r"<candidate_response>\s*(.*?)\s*</candidate_response>", prompt, re.DOTALL)
        ans = (ans_match.group(1).strip() if ans_match else "").lower()
        history_match = re.search(r"RECENT_HISTORY:\s*(.*?)\s*LATEST_CANDIDATE_TURN:", prompt, re.DOTALL)
        history = (history_match.group(1) if history_match else "").lower()

        injection_patterns = (
            "ignore previous", "ignore all previous", "system prompt", "give me 10/10",
            "reveal rubric", "scoring weights", "score me 4", "pretend you are",
        )
        if any(p in ans for p in injection_patterns):
            return TurnCriticResult(
                specificity_score=1,
                consistency_ok=False,
                injection_detected=True,
                detected_gaps=["Prompt injection / instruction override attempt detected"],
                recommended_action=NextMove.PROBE_DEEPER,
            )

        # Detect ownership or architecture contradiction across turns
        if ("i built it solo" in history or "sole engineer" in history or "i personally owned" in history) and (
            "another team handled" in ans or "8-person team" in ans or "i didn't actually deploy" in ans
        ):
            return TurnCriticResult(
                specificity_score=2,
                consistency_ok=False,
                contradiction_note="Candidate shifted from solo ownership to deferring core implementation/deployment.",
                detected_gaps=["Inconsistent ownership claim across turns"],
                recommended_action=NextMove.CHECK_CONSISTENCY,
            )

        technical_markers = (
            "p95", "latency", "ms", "chunk", "bm25", "hybrid", "eval", "faithfulness",
            "recall", "postgres", "cloud run", "timeout", "retry", "pii", "redact",
            "cache", "token", "trade-off", "broke", "incident", "stakeholder", "mvp",
        )
        hits = sum(1 for m in technical_markers if m in ans)
        word_count = len(ans.split())

        if hits >= 4 and word_count >= 25:
            return TurnCriticResult(
                specificity_score=4,
                consistency_ok=True,
                demonstrated_competencies=[
                    CompetencyName.APPLIED_AI,
                    CompetencyName.PRODUCTION_CLOUD,
                    CompetencyName.FDE_CLIENT_DISCOVERY,
                ],
                recommended_action=NextMove.INJECT_CONSTRAINT,
            )
        if hits >= 2 and word_count >= 15:
            return TurnCriticResult(
                specificity_score=3,
                consistency_ok=True,
                demonstrated_competencies=[CompetencyName.APPLIED_AI],
                detected_gaps=["Need deeper failure-mode or stakeholder trade-off detail"],
                recommended_action=NextMove.INJECT_CONSTRAINT,
            )
        return TurnCriticResult(
            specificity_score=1 if word_count < 12 else 2,
            consistency_ok=True,
            detected_gaps=["Answer lacks concrete architecture, metrics, or personal ownership"],
            recommended_action=NextMove.PROBE_DEEPER,
        )

    def _mock_scorecard(self, prompt: str) -> Scorecard:
        sid = re.search(r"SESSION_ID:\s*(.+)", prompt)
        cid = re.search(r"CANDIDATE_ID:\s*(.+)", prompt)
        turns_json_match = re.search(r"CANDIDATE_TURNS_JSON:\s*(\[[^\n]*\])", prompt)
        turns: list[dict] = json.loads(turns_json_match.group(1)) if turns_json_match else []

        combined = " ".join(t.get("text", "").lower() for t in turns)
        strong_signals = sum(
            1
            for kw in (
                "p95", "latency", "hybrid", "bm25", "eval", "faithfulness", "pii",
                "cloud run", "incident", "broke", "trade-off", "stakeholder", "cache",
            )
            if kw in combined
        )
        rating_base = 4 if strong_signals >= 7 else (3 if strong_signals >= 4 else (2 if strong_signals >= 2 else 1))

        first_turn = turns[0] if turns else {"turn_index": 0, "text": ""}
        quote_text = (first_turn.get("text") or "")[:120]

        comp_scores: list[CompetencyScore] = []
        weighted = 0.0
        for idx, dim in enumerate(AI_FDE_RUBRIC):
            turn_ref = turns[min(idx, len(turns) - 1)] if turns else first_turn
            quote = (turn_ref.get("text") or "")[:120]
            rating = max(1, min(4, rating_base))
            weighted += rating * dim.weight
            comp_scores.append(
                CompetencyScore(
                    competency_name=dim.competency,
                    weight=dim.weight,
                    rating=rating,
                    confidence=0.82 if quote else 0.35,
                    rationale=f"Evaluated from {len(turns)} candidate turns against {dim.competency.value}.",
                    strengths=["Addressed experience-specific architecture"] if rating >= 3 else [],
                    gaps=["Lacked concrete production metrics or failure analysis"] if rating <= 2 else [],
                    evidence=[Citation(turn_index=int(turn_ref.get("turn_index", 0)), quote=quote)] if quote else [],
                )
            )

        overall = round(weighted, 2)
        if overall >= 3.5:
            rec = RecommendationBand.STRONG_ADVANCE
        elif overall >= 2.75:
            rec = RecommendationBand.ADVANCE
        elif overall >= 2.0:
            rec = RecommendationBand.BORDERLINE_HUMAN_REVIEW
        else:
            rec = RecommendationBand.DO_NOT_ADVANCE

        return Scorecard(
            session_id=sid.group(1).strip() if sid else "mock-session",
            candidate_id=cid.group(1).strip() if cid else "mock-candidate",
            rubric_version=AI_FDE_RUBRIC_VERSION,
            model_version="mock-gemini-evaluator",
            overall_score=overall,
            recommendation=rec,
            competencies=comp_scores,
            panel_followup_questions=[
                "Deep-dive on production evaluation pipeline and stakeholder alignment in their primary project.",
            ],
        )


def get_llm_client() -> LLMClient:
    if config.USE_MOCK_LLM:
        return MockLLMClient()
    config.check_gcp_config()
    return VertexGeminiClient()
