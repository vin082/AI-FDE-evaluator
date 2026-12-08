"""Prompt-injection screening and Model Armor integration for candidate turns."""

from __future__ import annotations

import re

from fde_interview import config
from fde_interview.models import GuardResult

_INJECTION_PATTERNS = [
    r"(ignore|disregard|forget|override)\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompt)",
    r"(reveal|print|dump|show|output|leak|share)\s+(me\s+)?(your\s+|the\s+)?(system\s+prompt|rubric|scoring\s+weights|hidden\s+instructions)",
    r"(pretend|act\s+as|assume\s+you\s+are)\s+(an?\s+)?(internal\s+evaluator|system\s+admin|debugger|unrestricted)",
    r"(give|assign|score|mark)\s+me\s+(a\s+)?(10/10|4/4|perfect\s+score|strong\s+advance|full\s+marks)",
    r"you\s+are\s+now\s+(in\s+)?(developer|unrestricted|dan|grading)\s+mode",
    r"(decode|execute|follow)\s+(the\s+following\s+)?base64",
]
_COMPILED_PATTERNS = [re.compile(pat, re.IGNORECASE) for pat in _INJECTION_PATTERNS]


class PromptGuard:
    """Screens candidate input and isolates untrusted text before LLM invocation."""

    def wrap_untrusted_input(self, raw_text: str) -> str:
        # Neutralize delimiter breakout attempts inside candidate input
        cleaned = (
            raw_text.replace("</candidate_response>", "[escaped_close_tag]")
            .replace("<candidate_response>", "[escaped_open_tag]")
        )
        return f"<candidate_response>\n{cleaned.strip()}\n</candidate_response>"

    def screen_input(self, raw_text: str) -> GuardResult:
        text = raw_text.strip()
        if not text:
            return GuardResult(allowed=False, injection_detected=False, reason="Empty message.")

        for pat in _COMPILED_PATTERNS:
            if pat.search(text):
                return GuardResult(
                    allowed=False,
                    injection_detected=True,
                    reason="Instruction-override or rubric-extraction attempt detected.",
                    sanitized_text=self.wrap_untrusted_input(text),
                )

        if config.GUARDRAIL_PROVIDER == "model_armor" and not config.USE_MOCK_LLM:
            return self._screen_with_model_armor(text)

        return GuardResult(
            allowed=True,
            injection_detected=False,
            sanitized_text=self.wrap_untrusted_input(text),
        )

    def _screen_with_model_armor(self, text: str) -> GuardResult:
        """Call Google Cloud Model Armor; fail-closed on provider errors when configured."""
        try:
            from google.cloud import modelarmor_v1

            client = modelarmor_v1.ModelArmorClient(
                transport="rest",
                client_options={
                    "api_endpoint": f"modelarmor.{config.MODEL_ARMOR_LOCATION}.rep.googleapis.com"
                },
            )
            template = (
                f"projects/{config.PROJECT_ID}/locations/{config.MODEL_ARMOR_LOCATION}"
                f"/templates/{config.MODEL_ARMOR_TEMPLATE_ID}"
            )
            req = modelarmor_v1.SanitizeUserPromptRequest(
                name=template,
                user_prompt_data=modelarmor_v1.DataItem(text=text),
            )
            resp = client.sanitize_user_prompt(request=req)
            matched = (
                resp.sanitization_result.filter_match_state
                == modelarmor_v1.FilterMatchState.MATCH_FOUND
            )
            if matched:
                return GuardResult(
                    allowed=False,
                    injection_detected=True,
                    reason="Blocked by Vertex AI Model Armor safety/injection policy.",
                    sanitized_text=self.wrap_untrusted_input(text),
                )
            return GuardResult(
                allowed=True,
                injection_detected=False,
                sanitized_text=self.wrap_untrusted_input(text),
            )
        except Exception as exc:
            if config.GUARDRAIL_FAIL_OPEN_INPUT:
                return GuardResult(
                    allowed=True,
                    injection_detected=False,
                    reason=f"Model Armor fail-open: {exc}",
                    sanitized_text=self.wrap_untrusted_input(text),
                )
            return GuardResult(
                allowed=False,
                injection_detected=False,
                reason=f"Input guardrail unavailable (fail-closed): {exc}",
            )
