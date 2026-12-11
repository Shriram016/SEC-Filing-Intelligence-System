"""Q123: metric catalog (semantic-layer pattern). The router picks metric IDs; the writer gets
the formula principles always and the definitions of the chosen metrics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from filing_rag.engine.answer import WriterOutput, build_prompt
from filing_rag.engine.checked import CheckedAnswerer
from filing_rag.llm.fake import FakeLLM
from filing_rag.router.metrics import (
    FORMULA_PRINCIPLES,
    MAX_METRICS,
    Metric,
    MetricCatalog,
)
from filing_rag.router.router import build_schema
from filing_rag.search.searcher import Hit
from tests.unit.test_router import reply, router

GROUPS = {"liquidity", "activity", "solvency", "profitability", "cash_flow"}


def hits() -> list[Hit]:
    return [Hit(0.9, {"chunk_id": "D-1", "doc_name": "D", "page": 1, "page_end": 1,
                      "text": "Inventories 12,000", "company": "Acme", "doc_type": "10-K",
                      "period_end": "2022-12-31", "fiscal_year": 2022})]  # fmt: skip


def test_the_packaged_catalog_is_complete_and_valid() -> None:
    c = MetricCatalog.load()
    assert len(c.ids) >= 30 and len(set(c.ids)) == len(c.ids)
    for m in c.metrics:
        assert m.id and m.name and m.hint and m.definition and m.group in GROUPS
        assert m.id == m.id.lower() and " " not in m.id
    assert {"quick_ratio", "inventory_turnover", "capex", "roa"} <= set(c.ids)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    row = {"id": "x", "group": "liquidity", "name": "X", "hint": "h", "definition": "d"}
    p = tmp_path / "m.json"
    p.write_text(json.dumps([row, row]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        MetricCatalog.load(p)


def test_unknown_and_repeated_ids_are_dropped_and_capped() -> None:
    c = MetricCatalog.load()
    assert c.known(["roa", "nope", "roa"]) == ["roa"]
    many = c.ids[: MAX_METRICS + 2]
    assert c.known(many) == many[:MAX_METRICS]
    assert c.definitions(["quick_ratio"]) == [
        "Quick ratio (acid-test ratio): " + c._by_id["quick_ratio"].definition
    ]


def test_router_schema_enum_and_prompt_list_the_catalog() -> None:
    c = MetricCatalog([Metric("roa", "profitability", "ROA", "net income over assets", "d")])
    schema = build_schema(["Apple"], c.ids)
    assert schema["properties"]["metrics"]["items"]["enum"] == ["roa"]
    assert "metrics" in schema["required"]
    r, fake = router(reply(metrics=["roa"]))
    r.decide("What was Apple's ROA in FY2022?")
    assert "Metric list" in fake.calls[0]["user"] and "- quick_ratio:" in fake.calls[0]["user"]


def test_router_decision_keeps_known_metrics_and_their_definitions() -> None:
    r, _ = router(reply(metrics=["inventory_turnover", "made_up"]))
    d = r.decide("How many times did Apple turn its inventory in FY2022?")
    assert d.metrics == ["inventory_turnover"]
    assert len(d.metric_definitions) == 1
    assert "average inventory" in d.metric_definitions[0]


def test_no_metric_gives_no_definitions() -> None:
    r, _ = router(reply(metrics=[]))
    d = r.decide("What was Apple's revenue in FY2022?")
    assert d.metrics == [] and d.metric_definitions == []


def test_writer_prompt_has_principles_always_and_only_chosen_definitions() -> None:
    from filing_rag.engine.answer import SYSTEM

    assert FORMULA_PRINCIPLES in SYSTEM  # Q127: always sent, in the fixed system prompt
    plain = build_prompt("q?", hits())
    assert "<definitions>" not in plain
    defs = MetricCatalog.load().definitions(["inventory_turnover"])
    p = build_prompt("q?", hits(), defs)
    assert "<definitions>\n- Inventory turnover:" in p
    assert "Quick ratio" not in p
    assert p.index("</extracts>") < p.index("<definitions>") < p.index("<question>\nq?")


def test_checked_answerer_sends_the_definitions_to_the_writer() -> None:
    out = WriterOutput(found=False, answer="Not in the extracts.")
    llm = FakeLLM([json.dumps(out.model_dump())])
    CheckedAnswerer(llm).answer("q?", hits(), metric_definitions=["ROA: net income / assets"])
    assert "- ROA: net income / assets" in llm.calls[0]["user"]


def test_writer_ops_match_the_calculator() -> None:
    """The writer schema enum must offer every calculator op (bug: "average" was missing)."""
    from typing import get_args

    from filing_rag.engine import answer, calculator
    from filing_rag.engine.answer import WRITER_SCHEMA

    assert set(answer.OPS) == set(calculator.OPS) == set(get_args(answer.Op))
    calc = WRITER_SCHEMA["properties"]["calculations"]["items"]["properties"]["op"]
    assert "average" in calc["enum"]
