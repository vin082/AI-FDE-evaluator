"""Evidence-backed RubricEvaluator, CitationVerifier, and Integrity Signal Synthesizer."""

from __future__ import annotations

import json

from fde_interview import config
from fde_interview.llm import LLMClient, get_llm_client
from fde_interview.models import (
    CandidateDossier,
    InterviewTurnRecord,
    Scorecard,
)
from fde_interview.rubric import AI_FDE_RUBRIC_VERSION, get_rubric_summary_prompt
from fde_interview.storage import ArtifactStore, SessionRepository
from services.evaluator.webhooks import dispatch_ats_scorecard_webhook

EVALUATOR_SYSTEM_PROMPT = """You are an independent AI Forward Deployed Engineer (AI FDE) Evaluation Judge.
Score the completed interview transcript strictly against the provided AI FDE Rubric (1-4 scale per competency).
CRITICAL RULES:
1. Every CompetencyScore MUST cite actual turn_index numbers and verbatim short quotes from candidate turns.
2. If the candidate gave vague/generic answers without concrete production depth, score 1 or 2.
3. Never invent quotes not present in the transcript.
4. Generate 2-3 targeted follow-up questions for the human onsite panel."""


class CitationVerifier:
    """Verifies every scorecard citation matches an actual candidate transcript turn."""

    def verify_scorecard(self, scorecard: Scorecard, turns: list[InterviewTurnRecord]) -> Scorecard:
        turn_map = {t.turn_index: t for t in turns if t.speaker == "candidate"}
        for comp in scorecard.competencies:
            verified_count = 0
            for citation in comp.evidence:
                turn = turn_map.get(citation.turn_index)
                if turn and citation.quote.strip() and citation.quote.strip().lower() in turn.message_text.lower():
                    citation.verified = True
                    verified_count += 1
                else:
                    citation.verified = False
            if not comp.evidence or verified_count == 0:
                comp.confidence = min(comp.confidence, 0.45)
                if "Insufficient verified transcript citations" not in comp.gaps:
                    comp.gaps.append("Insufficient verified transcript citations")
        return scorecard


def synthesize_integrity_advisories(turns: list[InterviewTurnRecord]) -> list[str]:
    """Synthesize non-invasive behavioral telemetry & critic flags into human-review advisories."""
    advisories: list[str] = []
    cumulative_paste_chars = 0
    for t in turns:
        if t.speaker != "candidate":
            continue
        if t.critic_tags and t.critic_tags.injection_detected:
            advisories.append(
                f"Turn {t.turn_index}: Prompt-injection / instruction-override attempt detected."
            )
        if t.critic_tags and not t.critic_tags.consistency_ok and t.critic_tags.contradiction_note:
            advisories.append(
                f"Turn {t.turn_index}: Consistency warning - {t.critic_tags.contradiction_note}"
            )
        if t.telemetry:
            cumulative_paste_chars += t.telemetry.paste_char_count
            if t.telemetry.paste_char_count >= 400:
                advisories.append(
                    f"Turn {t.turn_index}: Large clipboard paste detected ({t.telemetry.paste_char_count} chars)."
                )
            if t.telemetry.tab_blur_count >= 4:
                advisories.append(
                    f"Turn {t.turn_index}: Frequent tab switching ({t.telemetry.tab_blur_count} events)."
                )
            words = len(t.message_text.split())
            if (
                t.telemetry.response_latency_ms is not None
                and t.telemetry.response_latency_ms <= 2500
                and (words >= 45 or len(t.message_text) >= 280)
            ):
                advisories.append(
                    f"Turn {t.turn_index}: Unusually fast response cadence "
                    f"({words} words in {t.telemetry.response_latency_ms}ms)."
                )
    if cumulative_paste_chars >= 600:
        advisories.append(
            f"Session total: Cumulative pasted text across turns ({cumulative_paste_chars} chars)."
        )
    return advisories


def render_scorecard_markdown(scorecard: Scorecard, candidate_name: str = "Candidate") -> str:
    """Render an audit-ready Markdown scorecard report for GCS export and hiring review."""
    lines = [
        f"# AI FDE Interview Scorecard — {candidate_name}",
        f"- **Session ID:** `{scorecard.session_id}`",
        f"- **Overall Score:** `{scorecard.overall_score} / 4.0`",
        f"- **Recommendation:** `{scorecard.recommendation.value}`",
        f"- **Rubric / Model:** `v{scorecard.rubric_version}` / `{scorecard.model_version}`",
        "",
    ]
    if scorecard.integrity_advisories:
        lines.append("## Integrity Advisories (Human Review)")
        for adv in scorecard.integrity_advisories:
            lines.append(f"- {adv}")
        lines.append("")
    lines.append("## Competency Breakdown")
    for c in scorecard.competencies:
        lines.append(f"### {c.competency_name.value} — {c.rating}/4 (conf {c.confidence})")
        lines.append(c.rationale)
        for ev in c.evidence:
            tag = "VERIFIED" if ev.verified else "UNVERIFIED"
            lines.append(f"- [Turn {ev.turn_index} | {tag}] \"{ev.quote}\"")
        lines.append("")
    if scorecard.panel_followup_questions:
        lines.append("## Recommended Human Panel Follow-Ups")
        for q in scorecard.panel_followup_questions:
            lines.append(f"- {q}")
    return "\n".join(lines)


class RubricEvaluator:
    """Evaluates a completed interview session and persists a verified Scorecard."""

    def __init__(
        self,
        repo: SessionRepository,
        llm: LLMClient | None = None,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self._repo = repo
        self._llm = llm or get_llm_client()
        self._artifacts = artifacts or ArtifactStore()
        self._verifier = CitationVerifier()

    async def evaluate_session(self, session_id: str) -> Scorecard:
        bundle = self._repo.get_session_bundle(session_id)
        if not bundle:
            raise KeyError(f"Session {session_id} not found")

        sess = bundle["session"]
        dossier: CandidateDossier | None = bundle["dossier"]
        turns: list[InterviewTurnRecord] = bundle["turns"]

        candidate_turns_payload = [
            {"turn_index": t.turn_index, "text": t.message_text}
            for t in turns
            if t.speaker == "candidate"
        ]
        full_transcript = "\n".join(
            f"[Turn {t.turn_index} | {t.speaker.upper()}] {t.message_text}" for t in turns
        )

        prompt = (
            f"SESSION_ID: {session_id}\n"
            f"CANDIDATE_ID: {sess.candidate_id}\n"
            f"RUBRIC_VERSION: {AI_FDE_RUBRIC_VERSION}\n"
            f"{get_rubric_summary_prompt()}\n\n"
            f"DOSSIER_SUMMARY: {dossier.model_dump_json() if dossier else '{}'}\n\n"
            f"CANDIDATE_TURNS_JSON: {json.dumps(candidate_turns_payload)}\n\n"
            f"FULL_TRANSCRIPT:\n{full_transcript}"
        )

        scorecard = await self._llm.generate_structured(
            prompt=prompt,
            system_prompt=EVALUATOR_SYSTEM_PROMPT,
            schema=Scorecard,
            model_name=config.PRO_MODEL_NAME,
        )
        scorecard.session_id = session_id
        scorecard.candidate_id = sess.candidate_id
        scorecard.rubric_version = AI_FDE_RUBRIC_VERSION
        scorecard.model_version = "mock-gemini-evaluator" if config.USE_MOCK_LLM else config.PRO_MODEL_NAME

        scorecard = self._verifier.verify_scorecard(scorecard, turns)
        scorecard.integrity_advisories = synthesize_integrity_advisories(turns)

        self._repo.save_scorecard(scorecard)
        self._artifacts.save_json(
            f"scorecards/{session_id}/scorecard.json",
            scorecard.model_dump(mode="json"),
        )
        cand = bundle["candidate"]
        report_md = render_scorecard_markdown(
            scorecard, candidate_name=cand.full_name if cand else "Candidate"
        )
        self._artifacts.save_bytes(
            f"scorecards/{session_id}/report.md",
            report_md.encode("utf-8"),
            content_type="text/markdown",
        )
        await dispatch_ats_scorecard_webhook(
            scorecard, external_ats_id=cand.external_ats_id if cand else ""
        )
        return scorecard
