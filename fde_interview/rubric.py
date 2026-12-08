"""Versioned AI FDE Competency Rubric (v1.0.0)."""

from __future__ import annotations

from dataclasses import dataclass
from fde_interview.models import CompetencyName


@dataclass(frozen=True)
class RubricDimension:
    competency: CompetencyName
    weight: float
    description: str
    probing_focus: str
    level_anchors: dict[int, str]


AI_FDE_RUBRIC_VERSION = "1.0.0"

AI_FDE_RUBRIC: list[RubricDimension] = [
    RubricDimension(
        competency=CompetencyName.APPLIED_AI,
        weight=0.30,
        description="LLM system design, RAG/retrieval, context engineering, evals, and guardrails.",
        probing_focus="Chunking/retrieval trade-offs, groundedness/faithfulness evals, hallucination mitigation, model tiering.",
        level_anchors={
            1: "Buzzword-level familiarity; cannot explain retrieval, chunking, or eval choices in their own project.",
            2: "Built basic prototypes using default libraries; limited awareness of failure modes or systematic evals.",
            3: "Demonstrates real production design choices, evaluation metrics, and guardrail trade-offs from own work.",
            4: "Deep mastery: articulates precision/recall, latency/cost curves, offline+online eval loops, and failure recovery.",
        },
    ),
    RubricDimension(
        competency=CompetencyName.PRODUCTION_CLOUD,
        weight=0.25,
        description="Backend APIs, state management, cloud deployment, debugging, security, and latency/cost.",
        probing_focus="Stateless scaling, auth/secrets, observability, bottlenecks, PII isolation, and deployment architecture.",
        level_anchors={
            1: "Unclear on how their system runs in production, handles auth, or scales under load.",
            2: "Understands basic deployment but lacks depth on observability, bottlenecks, or security boundaries.",
            3: "Solid production ownership: explains concrete bottlenecks, IAM/secrets, logging, and latency trade-offs.",
            4: "Principal-level pragmatism: balances rapid FDE iteration with hardened cloud security, SLOs, and FinOps.",
        },
    ),
    RubricDimension(
        competency=CompetencyName.FDE_CLIENT_DISCOVERY,
        weight=0.25,
        description="Scoping messy customer problems, handling shifting constraints, and stakeholder trade-offs.",
        probing_focus="Reaction to sudden client pivots (PII rules, latency SLA cuts, dirty data), ambiguity resolution, communication.",
        level_anchors={
            1: "Rigidly defends initial textbook answer; ignores client constraints or business realities.",
            2: "Acknowledges constraints conceptually but struggles to re-architect concretely under pressure.",
            3: "Adapts architecture pragmatically to new client constraints and clearly explains trade-offs to stakeholders.",
            4: "Exceptional FDE judgment: asks clarifying discovery questions, sequences MVP vs. hardening, and aligns business + tech.",
        },
    ),
    RubricDimension(
        competency=CompetencyName.OWNERSHIP_POSTMORTEM,
        weight=0.20,
        description="Personal ownership vs. team credit, candid incident reflection, and measurable impact.",
        probing_focus="Specific individual decisions, real production failures, lessons learned, and quantified outcomes.",
        level_anchors={
            1: "Vague 'we built' statements; cannot identify personal contributions or concrete failures.",
            2: "Describes tasks performed but gives superficial post-mortems or unverified metrics.",
            3: "Clearly separates personal ownership, candidly discusses what broke, and shares concrete fixes.",
            4: "High accountability: quantifies business/system impact and demonstrates deep architectural learning from incidents.",
        },
    ),
]


def get_rubric_summary_prompt() -> str:
    lines = [f"AI FDE Rubric v{AI_FDE_RUBRIC_VERSION}:"]
    for dim in AI_FDE_RUBRIC:
        lines.append(
            f"- {dim.competency.value} ({int(dim.weight * 100)}%): {dim.description} "
            f"Probe: {dim.probing_focus}"
        )
    return "\n".join(lines)
