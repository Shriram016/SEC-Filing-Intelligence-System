"""OpenAI model backend (Q125): the judge only. Claude stays the router and the writer.

A judge from another model family avoids self-preference (Claude grading Claude's answers).
Same `LLM` protocol as `AnthropicLLM`: JSON text back with tokens, cost and time. The JSON
format is enforced by the Responses API (`text.format` json_schema, strict). Paid calls need
an explicit `allow_paid=True`. Unit tests pass a fake client and never call the API.
"""

from __future__ import annotations

import time
from typing import Any

from filing_rag.config import Settings
from filing_rag.llm.client import LLMResult, PaidCallNotAllowedError, cost_usd


class OpenAILLM:
    def __init__(self, settings: Settings, allow_paid: bool = False, client: Any = None) -> None:
        if not allow_paid:
            raise PaidCallNotAllowedError(
                "paid LLM calls need explicit approval: run with --allow-paid"
            )
        if client is None:
            if settings.openai_api_key is None:
                raise RuntimeError("OPENAI_API_KEY is not set (add it to .env)")
            from openai import OpenAI

            client = OpenAI(api_key=settings.openai_api_key.get_secret_value())
        self._client = client
        self.model = settings.judge_model
        self.price_in = settings.judge_price_in_per_mtok
        self.price_out = settings.judge_price_out_per_mtok
        self.effort = settings.judge_effort

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "instructions": system,
            "input": user,
            "max_output_tokens": max_tokens,  # reasoning tokens count toward this limit
            "text": {
                "format": {"type": "json_schema", "name": "reply", "schema": schema, "strict": True}
            },  # fmt: skip
        }
        if self.effort:
            kwargs["reasoning"] = {"effort": self.effort}
        start = time.perf_counter()
        resp = self._client.responses.create(**kwargs)
        latency = time.perf_counter() - start
        tin, tout = int(resp.usage.input_tokens), int(resp.usage.output_tokens)
        details = getattr(resp, "incomplete_details", None)
        reason = getattr(details, "reason", None) if details else None
        # same stop names as AnthropicLLM, so the callers need no change
        stop = "max_tokens" if reason == "max_output_tokens" else (reason or resp.status)
        return LLMResult(
            text=resp.output_text or "",
            input_tokens=tin,
            output_tokens=tout,
            cost_usd=cost_usd(tin, tout, self.price_in, self.price_out),
            latency_s=latency,
            model=self.model,
            stop_reason=stop,
        )
