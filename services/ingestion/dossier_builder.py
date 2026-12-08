"""Builds a structured CandidateDossier from resume text using Vertex AI Gemini."""

from __future__ import annotations

from fde_interview import config
from fde_interview.llm import LLMClient, get_llm_client
from fde_interview.models import CandidateDossier

DOSSIER_SYSTEM_PROMPT = """You are an expert AI Forward Deployed Engineer (AI FDE) technical recruiter.
Extract a structured CandidateDossier from the candidate's resume text.
Focus on concrete projects, claimed architectures, tech stacks, quantified metrics, ambiguities/gaps in ownership,
and craft 2-3 realistic forward-deployed client constraint twists anchored directly in the candidate's project domains.
Never invent projects not present in the resume."""


async def build_candidate_dossier(
    candidate_id: str,
    candidate_name: str,
    resume_text: str,
    llm: LLMClient | None = None,
) -> CandidateDossier:
    """Parse resume text into a structured CandidateDossier."""
    client = llm or get_llm_client()
    prompt = (
        f"CANDIDATE_ID: {candidate_id}\n"
        f"CANDIDATE_NAME: {candidate_name}\n"
        f"ROLE_APPLIED: AI Forward Deployed Engineer\n"
        f"RESUME_TEXT:\n{resume_text[:16000]}"
    )
    dossier = await client.generate_structured(
        prompt=prompt,
        system_prompt=DOSSIER_SYSTEM_PROMPT,
        schema=CandidateDossier,
        model_name=config.LLM_MODEL_NAME,
    )
    dossier.candidate_id = candidate_id
    dossier.candidate_name = candidate_name
    return dossier
