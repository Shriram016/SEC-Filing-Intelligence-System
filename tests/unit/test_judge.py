"""Q115: the FB-dev judge (fake LLM, no real call)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from filing_rag.evaluation.judge import (
    JUDGE_FILE,
    SCHEMA,
    answer_text,
    build_user,
    final_mark,
    judge_row,
    justification,
    load_judged,
    main,
    parse_verdict,
    report,
)
from filing_rag.llm.fake import FakeLLM


def row(qid: str = "fb_00001", **kw: Any) -> dict[str, Any]:
    base = {"id": qid, "category": "fb_domain", "question": "Is X a bank?", "gold_answer": "Yes",
            "gold_value": None, "mark": "hand", "answer": {"answer": "Yes, it is a bank."},
            "reply": None}  # fmt: skip
    return base | kw


def test_prompt_has_question_gold_justification_and_answer() -> None:
    u = build_user("Q?", "gold", "because", "sys answer")
    assert "Question: Q?" in u and "Reference answer: gold" in u
    assert "Reference justification: because" in u and "System answer: sys answer" in u
    assert "Reference justification" not in build_user("Q?", "gold", None, "")
    assert "(no answer)" in build_user("Q?", "gold", None, "")


def test_parse_verdict_checks_the_label() -> None:
    assert parse_verdict('{"verdict": "partial", "reason": "r"}').verdict == "partial"
    with pytest.raises(ValueError):
        parse_verdict('{"verdict": "maybe", "reason": "r"}')
    with pytest.raises(ValueError):
        parse_verdict("not json")
    assert SCHEMA["properties"]["verdict"]["enum"] == ["correct", "partial", "incorrect", "refused"]


def test_answer_text_prefers_a_stop_route_reply() -> None:
    assert answer_text(row()) == "Yes, it is a bank."
    assert answer_text(row(answer=None, reply="I do not have data")) == "I do not have data"
    assert answer_text(row(answer=None)) == ""


def test_justification_comes_from_the_notes() -> None:
    assert justification({"notes": "reasoning: r; justification: J text"}) == "J text"
    assert justification({"notes": "nothing"}) is None


def test_judge_row_sends_the_answer_and_keeps_the_verdict() -> None:
    llm = FakeLLM(['{"verdict": "correct", "reason": "same yes"}'])
    j = judge_row(llm, row(), 256, "why")
    assert j["verdict"] == "correct" and j["id"] == "fb_00001"
    assert "System answer: Yes, it is a bank." in llm.calls[0]["user"]


def test_final_mark_uses_code_for_numbers_and_the_judge_otherwise() -> None:
    num = row(gold_value=2.8, mark="correct")
    assert final_mark(num, {"verdict": "incorrect"}) == "correct"
    assert final_mark(row(gold_value=2.8, mark="wrong"), None) == "not_correct"
    assert final_mark(row(), {"verdict": "partial"}) == "not_correct"
    assert final_mark(row(), {"verdict": "correct"}) == "correct"
    assert final_mark(row(), None) == "unjudged"


def test_report_counts_scores_and_judge_code_agreement() -> None:
    rows = [row("fb_1"), row("fb_2", gold_value=1.0, mark="correct", category="fb_metrics")]
    judged = {"fb_1": {"verdict": "correct", "reason": "ok"},
              "fb_2": {"verdict": "incorrect", "reason": "number"}}  # fmt: skip
    text = report(rows, judged)
    assert "**Correct: 2/2**" in text
    assert "agree 0/1" in text and "| fb_metrics | 1/1 |" in text
    by_reasoning = report(rows, judged, {"fb_1": "logical", "fb_2": "numerical"})
    assert "| logical | 1/1 |" in by_reasoning and "| numerical | 1/1 |" in by_reasoning


def test_main_dry_run_makes_no_call_and_resume_skips_judged(tmp_path: Path,
                                                            monkeypatch: Any) -> None:  # fmt: skip
    rows = [row("fb_1"), row("fb_2")]
    (tmp_path / "results.json").write_text(json.dumps({"meta": {}, "questions": rows}))
    (tmp_path / JUDGE_FILE).write_text(json.dumps({"id": "fb_1", "verdict": "correct",
                                                   "reason": "x"}) + "\n")  # fmt: skip
    monkeypatch.setattr("filing_rag.evaluation.fb_dev.fb_rows", lambda s, d, r="": [])
    monkeypatch.setattr("filing_rag.evaluation.fb_dev.reasoning_by_id",
                        lambda s, rows=None: {"fb_1": "logical"})  # fmt: skip
    assert main(["--run", str(tmp_path)]) == 0
    assert "| logical | 1/1 |" in (tmp_path / "judge.md").read_text()  # report rebuilt free
    assert set(load_judged(tmp_path)) == {"fb_1"}
