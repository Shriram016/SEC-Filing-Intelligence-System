"""Q119: RAGAS metrics on a run folder. The metric calls are fakes (no ragas, no API)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from filing_rag.engine.final import TEXT_NOTE
from filing_rag.evaluation.ragas_eval import (
    METRICS,
    RAGAS_FILE,
    CostMeter,
    MetricFn,
    Sample,
    answer_body,
    clean,
    load_scored,
    main,
    report,
    run_rows,
    sample_from_row,
    score_sample,
)


def row(rid: str = "fb_00001", **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": rid, "question": "What was revenue?", "category": "fb_metrics",
        "answer": {"answer": "Revenue was $10 million."}, "reply": None,
        "gold_answer": "$10 million", "gold_value": None, "mark": "hand",
        "hits": [{"doc_name": "D", "page": 1, "text": "Revenue 10"},
                 {"doc_name": "D", "page": 2, "text": "Costs 4"}],
    }  # fmt: skip
    base.update(kw)
    return base


class Result:  # like ragas MetricResult: the number is in .value
    def __init__(self, value: Any) -> None:
        self.value = value


def fixed(value: Any) -> MetricFn:
    async def fn(s: Sample) -> Any:
        return Result(value)

    return fn


def failing(s: Sample) -> Any:
    async def fn() -> Any:
        raise ValueError("bad JSON from the judge")

    return fn()


class FakeScorer:
    def __init__(self, metrics: dict[str, MetricFn], cost_per_row: float = 0.01) -> None:
        self.calls = 0
        self.cost_per_row = cost_per_row
        self.metrics = {k: self._count(v) for k, v in metrics.items()}

    def _count(self, fn: MetricFn) -> MetricFn:
        async def wrapped(s: Sample) -> Any:
            self.calls += 1
            return await fn(s)

        return wrapped

    @property
    def cost_usd(self) -> float:
        return self.calls / len(METRICS) * self.cost_per_row


def all_metrics(value: Any = 0.8) -> dict[str, MetricFn]:
    return {m: fixed(value) for m in METRICS}


def test_sample_uses_the_extract_texts_in_rank_order() -> None:
    s = sample_from_row(row())
    assert s is not None
    assert s.contexts == ["Revenue 10", "Costs 4"]
    assert s.response == "Revenue was $10 million."
    assert s.reference == "$10 million"


def test_answer_body_drops_the_system_lines() -> None:
    text = ("Turnover was about 2.49 times. Computed: Turnover = 31,089 / 12,483 = 2.49. "
            "Source: Johnson & Johnson 10-K (period ended 01 Jan 2023).")  # fmt: skip
    assert answer_body(text) == "Turnover was about 2.49 times."
    assert answer_body("Revenue was $5 million. Source: X 10-K.") == "Revenue was $5 million."
    assert answer_body(f"Gross margin is not relevant. {TEXT_NOTE}") == (
        "Gross margin is not relevant."
    )
    assert answer_body("Revenue was $5 million.") == "Revenue was $5 million."
    s = sample_from_row(row(answer={"answer": text}))
    assert s is not None and s.response == "Turnover was about 2.49 times."


def test_no_sample_without_extract_text_or_for_a_stop_route() -> None:
    assert sample_from_row(row(hits=[{"doc_name": "D", "page": 1}])) is None  # run before Q119
    assert sample_from_row(row(hits=[], reply="Please name the company.")) is None


def test_clean_turns_nan_and_text_into_none() -> None:
    assert clean(Result(0.5)) == 0.5
    assert clean(1) == 1.0
    assert clean(Result(float("nan"))) is None
    assert clean(Result("not a number")) is None
    assert clean(None) is None


def test_a_failed_or_nan_metric_is_none_with_an_error() -> None:
    metrics = all_metrics()
    metrics["faithfulness"] = failing
    metrics["context_recall"] = fixed(float("nan"))
    s = sample_from_row(row())
    assert s is not None
    scores, errors = asyncio.run(score_sample(metrics, s))
    assert scores["faithfulness"] is None and "bad JSON" in errors["faithfulness"]
    assert scores["context_recall"] is None and "not a number" in errors["context_recall"]
    assert scores["answer_relevancy"] == 0.8
    assert set(errors) == {"faithfulness", "context_recall"}


def test_run_rows_writes_a_checkpoint_and_skips_done_rows(tmp_path: Path) -> None:
    rows = [row("fb_00001"), row("fb_00002", hits=[], reply="Not covered.")]
    scorer = FakeScorer(all_metrics())
    scored = asyncio.run(run_rows(scorer, rows, tmp_path, max_cost=2.0, emit=lambda _: None))
    assert scored["fb_00001"]["scores"]["faithfulness"] == 0.8
    assert scored["fb_00001"]["n_contexts"] == 2
    assert scored["fb_00002"] == {"id": "fb_00002", "skipped": True}
    assert set(load_scored(tmp_path)) == {"fb_00001", "fb_00002"}
    again = FakeScorer(all_metrics())  # resume: nothing left to do
    asyncio.run(run_rows(again, rows, tmp_path, max_cost=2.0, emit=lambda _: None))
    assert again.calls == 0


def test_run_rows_stops_at_the_cost_limit(tmp_path: Path) -> None:
    rows = [row(f"fb_0000{i}") for i in range(1, 5)]
    scorer = FakeScorer(all_metrics(), cost_per_row=0.6)
    out: list[str] = []
    scored = asyncio.run(run_rows(scorer, rows, tmp_path, max_cost=1.0, emit=out.append))
    assert len(scored) == 2  # 0.6 after row 1, 1.2 after row 2 -> stop
    assert any(line.startswith("STOPPED") for line in out)


def test_report_shows_correct_and_the_four_metrics() -> None:
    rows = [row("fb_00001"), row("fb_00002", gold_value=10.0, mark="correct"),
            row("fb_00003", hits=[], reply="x")]  # fmt: skip
    scored = {
        "fb_00001": {"id": "fb_00001", "scores": {m: 0.5 for m in METRICS}, "errors": {},
                     "cost_usd": 0.01},
        "fb_00002": {"id": "fb_00002", "scores": {**{m: 1.0 for m in METRICS},
                                                  "faithfulness": None},
                     "errors": {"faithfulness": "ValueError: x"}, "cost_usd": 0.01},
        "fb_00003": {"id": "fb_00003", "skipped": True},
    }  # fmt: skip
    judged = {"fb_00001": {"verdict": "incorrect"}, "fb_00003": {"verdict": "refused"}}
    md = report(rows, scored, judged)
    assert "**Correct** | **1/3**" in md
    assert "| faithfulness | 0.50 | 1 |" in md  # the NaN is a failure, not in the mean
    assert "| answer_relevancy | 0.75 | 0 |" in md
    assert "skipped (no extracts) 1" in md
    assert "| fb_00002 | correct | NaN | 1.00 | 1.00 | 1.00 | Faith: ValueError: x |" in md
    assert "$0.0200" in md


def test_cost_meter_counts_tokens() -> None:
    m = CostMeter(0.10, 0.50)

    class Usage:
        input_tokens = 1_000_000
        output_tokens = 200_000

    m.add(Usage())
    m.add(None)
    assert abs(m.cost_usd - 0.20) < 1e-9


def test_main_dry_run_makes_no_call(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / "results.json").write_text(json.dumps({"questions": [row()]}), encoding="utf-8")
    assert main(["--run", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "1 with extracts" in out
    assert not (tmp_path / RAGAS_FILE).exists()


def test_report_groups_by_reasoning_when_given() -> None:
    rows = [row("fb_00001"), row("fb_00002", gold_value=10.0, mark="correct")]
    scored = {r["id"]: {"id": r["id"], "scores": {m: 0.5 for m in METRICS}, "errors": {},
                        "cost_usd": 0.0} for r in rows}  # fmt: skip
    md = report(rows, scored, {"fb_00001": {"verdict": "incorrect"}},
                {"fb_00001": "logical", "fb_00002": "numerical"})  # fmt: skip
    assert "| Reasoning | Correct |" in md
    assert "| logical | 0/1 | 0.50 |" in md and "| numerical | 1/1 | 0.50 |" in md
    assert "| Reasoning |" not in report(rows, scored, {})
