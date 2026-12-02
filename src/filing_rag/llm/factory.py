"""Pick the model backend for the eval runners (Q115): the API (default) or the dev-only CLI."""

from __future__ import annotations

from typing import Literal

from filing_rag.config import Settings
from filing_rag.llm.cli import ClaudeCliLLM
from filing_rag.llm.client import LLM, AnthropicLLM

Role = Literal["answer", "router", "judge"]


def make_llm(settings: Settings, *, allow_paid: bool, role: Role = "answer") -> LLM:
    """`allow_paid` means "real model calls approved" for both backends: the CLI uses the
    subscription quota, so it is not free in every sense, and it stays behind the same flag."""
    # Q125: the judge role follows `judge_provider`; "openai" ignores `llm_backend`.
    if role == "judge" and settings.judge_provider == "openai":
        from filing_rag.llm.openai_llm import OpenAILLM

        return OpenAILLM(settings, allow_paid=allow_paid)
    if settings.llm_backend == "cli":
        if not allow_paid:
            from filing_rag.llm.client import PaidCallNotAllowedError

            raise PaidCallNotAllowedError("real model calls need --allow-paid (also for cli)")
        return ClaudeCliLLM(settings, role=role)
    return AnthropicLLM(settings, allow_paid=allow_paid, role=role)
