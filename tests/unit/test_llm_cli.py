"""Q115: the dev-only `claude -p` backend. A fake runner stands in for the CLI (no real call)."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from filing_rag.config import Settings
from filing_rag.llm.cli import ClaudeCliLLM, CliCallError, model_usage, parse_cli_output
from filing_rag.llm.client import AnthropicLLM, PaidCallNotAllowedError
from filing_rag.llm.factory import make_llm

SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def result(**kw: Any) -> str:
    base: dict[str, Any] = {
        "type": "result", "subtype": "success", "is_error": False, "result": '{"a": 5}',
        "structured_output": {"a": 5},
        "usage": {"input_tokens": 2, "output_tokens": 9},
        "modelUsage": {
            "claude-haiku-4-5-20251001": {"inputTokens": 900, "outputTokens": 11},
            "claude-sonnet-5-5": {"inputTokens": 100, "cacheReadInputTokens": 600,
                                  "outputTokens": 40, "canonicalModel": "claude-sonnet-5-5"},
        },
    }  # fmt: skip
    return json.dumps(base | kw)


class FakeRun:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.calls: list[dict[str, Any]] = []

    def __call__(self, cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append({"cmd": cmd, **kw})
        return subprocess.CompletedProcess(cmd, 0, self.stdout, "")


def test_call_returns_structured_json_and_model_tokens_at_no_cost() -> None:
    run = FakeRun('[claude-code:unrecognized_model] {"model":"x"}\n' + result() + "\n")
    llm = ClaudeCliLLM(settings(), role="answer", runner=run)
    r = llm.complete_json("SYS", "the question", SCHEMA, 100)
    assert json.loads(r.text) == {"a": 5}
    assert (r.input_tokens, r.output_tokens) == (700, 40)  # the CLI helper call is left out
    assert r.cost_usd == 0.0 and r.model == "claude-sonnet-5-5" and r.stop_reason == "end_turn"
    call = run.calls[0]
    assert call["input"] == "the question"
    cmd = call["cmd"]
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5"
    assert cmd[cmd.index("--system-prompt") + 1] == "SYS"
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == SCHEMA
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd and "--no-session-persistence" in cmd
    assert cmd[cmd.index("--effort") + 1] == "low"  # cli_answer_effort


def test_child_env_drops_api_keys() -> None:
    env = ClaudeCliLLM.child_env({"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t",
                                  "PATH": "p"})  # fmt: skip
    assert env == {"PATH": "p"}


def test_run_uses_an_empty_folder_and_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    run = FakeRun(result())
    ClaudeCliLLM(settings(), runner=run).complete_json("S", "U", SCHEMA, 10)
    assert "ANTHROPIC_API_KEY" not in run.calls[0]["env"]
    assert "filing_rag_cli_" in run.calls[0]["cwd"]


@pytest.mark.parametrize(
    ("role", "model", "effort"),
    [("router", "claude-haiku-5-5", "low"), ("judge", "claude-sonnet-5-5", "medium")],
)
def test_roles_pick_model_and_effort(role: Any, model: str, effort: str) -> None:
    llm = ClaudeCliLLM(settings(), role=role, runner=FakeRun(result()))
    assert llm.model == model and llm.effort == effort


def test_error_result_raises() -> None:
    run = FakeRun(result(is_error=True, subtype="error_during_execution", result="limit"))
    with pytest.raises(CliCallError):
        ClaudeCliLLM(settings(), runner=run).complete_json("S", "U", SCHEMA, 10)


def test_no_result_object_raises() -> None:
    with pytest.raises(CliCallError):
        parse_cli_output("not json\n{broken")


def test_timeout_raises_cli_error() -> None:
    def slow(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, 1)

    with pytest.raises(CliCallError, match="timed out"):
        ClaudeCliLLM(settings(), runner=slow).complete_json("S", "U", SCHEMA, 10)


def test_missing_structured_output_keeps_text_and_flags_it() -> None:
    run = FakeRun(result(structured_output=None, result="plain"))
    r = ClaudeCliLLM(settings(), runner=run).complete_json("S", "U", SCHEMA, 10)
    assert r.text == "plain" and r.stop_reason == "no_structured_output"


def test_model_usage_falls_back_to_usage() -> None:
    assert model_usage({"usage": {"input_tokens": 3, "output_tokens": 4}}, "m") == (3, 4)


def test_factory_picks_backend() -> None:
    assert isinstance(make_llm(settings(llm_backend="cli"), allow_paid=True), ClaudeCliLLM)
    with pytest.raises(PaidCallNotAllowedError):
        make_llm(settings(llm_backend="cli"), allow_paid=False)
    api = make_llm(settings(anthropic_api_key="k", judge_provider="anthropic"), allow_paid=True,
                   role="judge")  # fmt: skip
    assert isinstance(api, AnthropicLLM) and api.model == "claude-sonnet-5-5"


def test_resolve_cli_prefers_the_exe_behind_an_npm_cmd_shim(tmp_path: Any) -> None:
    from filing_rag.llm.cli import resolve_cli

    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off")
    exe = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert resolve_cli(str(shim)) == str(exe)
    assert resolve_cli("no-such-program-xyz") == "no-such-program-xyz"
