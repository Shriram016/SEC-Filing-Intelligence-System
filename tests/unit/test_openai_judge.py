"""Q125: OpenAI judge backend. A fake client only; no network call."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from filing_rag.config import Settings
from filing_rag.evaluation.judge import SCHEMA, judge_row, judge_totals, report
from filing_rag.llm.client import AnthropicLLM, PaidCallNotAllowedError
from filing_rag.llm.factory import make_llm
from filing_rag.llm.openai_llm import OpenAILLM


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


class FakeResponses:
    def __init__(self, text: str, status: str = "completed", reason: str | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.text, self.status, self.reason = text, status, reason

    def create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        details = SimpleNamespace(reason=self.reason) if self.reason else None
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        return SimpleNamespace(
            output_text=self.text, status=self.status, incomplete_details=details, usage=usage
        )


def fake_client(text: str, **kw: Any) -> Any:
    return SimpleNamespace(responses=FakeResponses(text, **kw))


def test_the_default_judge_is_openai_gpt_6_1_sol() -> None:
    s = settings(openai_api_key="k")
    assert s.judge_provider == "openai" and s.judge_model == "gpt-6.1-sol"
    llm = make_llm(s, allow_paid=True, role="judge")
    assert isinstance(llm, OpenAILLM) and llm.model == "gpt-6.1-sol"


def test_openai_judge_ignores_the_cli_backend_and_other_roles_stay_claude() -> None:
    s = settings(openai_api_key="k", anthropic_api_key="a", llm_backend="cli")
    assert isinstance(make_llm(s, allow_paid=True, role="judge"), OpenAILLM)
    api = settings(openai_api_key="k", anthropic_api_key="a")
    assert isinstance(make_llm(api, allow_paid=True, role="answer"), AnthropicLLM)


def test_paid_call_needs_approval_and_a_key() -> None:
    with pytest.raises(PaidCallNotAllowedError):
        OpenAILLM(settings(openai_api_key="k"), allow_paid=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAILLM(settings(), allow_paid=True)


def test_request_uses_strict_json_schema_and_reports_tokens_and_cost() -> None:
    client = fake_client('{"verdict": "correct", "reason": "r"}')
    llm = OpenAILLM(settings(openai_api_key="k"), allow_paid=True, client=client)
    res = llm.complete_json("SYS", "USER", SCHEMA, 4096)
    call = client.responses.calls[0]
    assert call["model"] == "gpt-6.1-sol" and call["instructions"] == "SYS"
    assert call["input"] == "USER" and call["max_output_tokens"] == 4096
    fmt = call["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["schema"] == SCHEMA
    assert call["reasoning"] == {"effort": "medium"}
    assert res.text == '{"verdict": "correct", "reason": "r"}'
    assert (res.input_tokens, res.output_tokens) == (1000, 200)
    assert res.cost_usd == pytest.approx((1000 * 2 + 200 * 10) / 1e6)
    assert res.stop_reason == "completed"


def test_cut_off_reply_maps_to_max_tokens() -> None:
    client = fake_client("{", status="incomplete", reason="max_output_tokens")
    llm = OpenAILLM(settings(openai_api_key="k"), allow_paid=True, client=client)
    assert llm.complete_json("S", "U", SCHEMA, 10).stop_reason == "max_tokens"


def test_judge_row_saves_tokens_time_and_cost_and_the_report_sums_them() -> None:
    client = fake_client(json.dumps({"verdict": "partial", "reason": "one part missing"}))
    llm = OpenAILLM(settings(openai_api_key="k"), allow_paid=True, client=client)
    row = {"id": "q1", "question": "Q?", "gold_answer": "G", "gold_value": None,
           "answer": {"answer": "A"}, "category": "c"}  # fmt: skip
    j = judge_row(llm, row, 4096)
    assert j["verdict"] == "partial" and j["model"] == "gpt-6.1-sol"
    assert j["input_tokens"] == 1000 and j["output_tokens"] == 200 and "latency_s" in j
    line = judge_totals({"q1": j})
    assert "gpt-6.1-sol" in line and "$0.0040" in line and "1000 in / 200 out" in line
    assert line in report([row], {"q1": j})


def test_ragas_judge_defaults_to_openai_luna_and_counts_openai_tokens() -> None:
    from filing_rag.evaluation.ragas_eval import CostMeter, ragas_client

    s = settings(openai_api_key="k")
    assert s.ragas_provider == "openai" and s.ragas_model == "gpt-6-luna"
    client, api, model = ragas_client(s)
    assert model == "gpt-6-luna" and api is client.chat.completions
    m = CostMeter(0.10, 0.50)
    m.add(SimpleNamespace(prompt_tokens=1000, completion_tokens=100))  # OpenAI names
    m.add(SimpleNamespace(input_tokens=1000, output_tokens=100))  # Anthropic names
    assert (m.input_tokens, m.output_tokens) == (2000, 200)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        ragas_client(settings())
    _, _, haiku = ragas_client(settings(ragas_provider="anthropic", anthropic_api_key="a"))
    assert haiku == "claude-haiku-5-5"
