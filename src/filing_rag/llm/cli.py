"""Dev-only model backend: Claude Code in headless mode (`claude -p`) on the user's subscription.

TEMPORARY, DEV ONLY (user decision 2026-11-26, Q115): repeated FB-dev runs (find failures,
fix, run again) would cost API money each time, so dev runs can use the local `claude` CLI on
the user's Claude subscription. A production system never uses a subscription: the API service
(`filing_rag.api`) always uses `AnthropicLLM`, and the final closed-100 runs use the API too.

Differences from the API backend (so dev scores are close to, not equal to, API scores):
- thinking type and `max_tokens` cannot be set (only `--effort`);
- the CLI adds about 900 tokens of its own per call and may make a small helper call;
- cost is recorded as $0 (the subscription is not billed per call); tokens come from the CLI.

Each call runs in an empty folder (no project CLAUDE.md), with no tools, no MCP servers, no
setting files and no saved session. `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` are removed from
the child environment, so the CLI uses the subscription login and never bills an API key.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from filing_rag.config import Settings
from filing_rag.llm.client import LLMResult

Runner = Callable[..., subprocess.CompletedProcess[str]]
_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def resolve_cli(path: str) -> str:
    """The CLI program to start. On Windows the npm shim `claude.cmd` would run through
    cmd.exe, which breaks the arguments (empty strings, JSON quotes), so start the real
    `claude.exe` that the shim points at."""
    found = shutil.which(path) or path
    if found.lower().endswith((".cmd", ".bat")):
        exe = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin"
        if (exe / "claude.exe").exists():
            return str(exe / "claude.exe")
    return found


class CliCallError(RuntimeError):
    """The `claude -p` call failed or gave no usable JSON."""


def parse_cli_output(stdout: str) -> dict[str, Any]:
    """The `type: result` object from the CLI output (other lines are warnings)."""
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            return obj
    raise CliCallError(f"no result object in the CLI output: {stdout[-500:]!r}")


class ClaudeCliLLM:
    """Same interface as `AnthropicLLM` (`complete_json`), through `claude -p`."""

    def __init__(
        self,
        settings: Settings,
        role: Literal["answer", "router", "judge"] = "answer",
        runner: Runner | None = None,
    ) -> None:
        self.role = role
        self.cli = (
            resolve_cli(settings.claude_cli_path) if runner is None else settings.claude_cli_path
        )
        self.timeout_s = settings.claude_cli_timeout_s
        self._run: Runner = runner or subprocess.run
        if role == "router":
            self.model, self.effort = settings.router_model, settings.router_effort
        elif role == "judge":
            self.model, self.effort = settings.judge_anthropic_model, settings.judge_effort
        else:
            self.model, self.effort = settings.answer_model, settings.cli_answer_effort
        self.price_in = self.price_out = 0.0  # subscription: no cost per call

    def command(self, system: str, schema: dict[str, Any]) -> list[str]:
        cmd = [self.cli, "-p", "--model", self.model, "--system-prompt", system,
               "--tools", "", "--strict-mcp-config", "--no-session-persistence",
               "--setting-sources", "", "--output-format", "json",
               "--json-schema", json.dumps(schema)]  # fmt: skip
        if self.effort:
            cmd += ["--effort", self.effort]
        return cmd

    @staticmethod
    def child_env(base: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ if base is None else base)
        for k in _KEY_VARS:
            env.pop(k, None)
        return env

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], max_tokens: int
    ) -> LLMResult:
        del max_tokens  # the CLI has no max_tokens option
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="filing_rag_cli_") as cwd:
            try:
                proc = self._run(self.command(system, schema), input=user, capture_output=True,
                                 text=True, encoding="utf-8", cwd=cwd, env=self.child_env(),
                                 timeout=self.timeout_s, check=False)  # fmt: skip
            except subprocess.TimeoutExpired as exc:
                raise CliCallError(f"claude -p timed out after {self.timeout_s} s") from exc
        latency = time.perf_counter() - start
        out = parse_cli_output(proc.stdout or "")
        if out.get("is_error") or out.get("subtype") != "success":
            raise CliCallError(f"claude -p failed: {out.get('subtype')} {out.get('result')!r}")
        structured = out.get("structured_output")
        text = json.dumps(structured) if structured is not None else str(out.get("result") or "")
        usage = model_usage(out, self.model)
        return LLMResult(
            text=text,
            input_tokens=usage[0],
            output_tokens=usage[1],
            cost_usd=0.0,
            latency_s=latency,
            model=self.model,
            stop_reason="end_turn" if structured is not None else "no_structured_output",
        )


def model_usage(out: dict[str, Any], model: str) -> tuple[int, int]:
    """(input incl. cache, output) tokens of `model` only (the CLI's own helper calls are left
    out)."""
    for name, u in (out.get("modelUsage") or {}).items():
        if name == model or str(u.get("canonicalModel")) == model:
            tin = sum(int(u.get(k) or 0) for k in ("inputTokens", "cacheReadInputTokens",
                                                     "cacheCreationInputTokens"))  # fmt: skip
            return tin, int(u.get("outputTokens") or 0)
    usage = out.get("usage") or {}
    return int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
