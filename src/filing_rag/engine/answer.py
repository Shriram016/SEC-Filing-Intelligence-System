"""Answer writer (engine.md §3.4, Q107): one Sonnet call → claims with exact quotes.

The model never writes a number in the answer sentence. It returns claims (each with an exact
quote from one numbered extract), optional calculations (op + input IDs; code computes them),
the ID of the item that answers the question (`main`), and a sentence with placeholders
(`{c1}`, `{k1}`). Code checks the claims (`checks.py`), computes (`calculator.py`) and writes
the final text (`final.py`).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from filing_rag.llm.client import LLMResult
from filing_rag.router.metrics import FORMULA_PRINCIPLES
from filing_rag.search.searcher import Hit

Op = Literal["add", "subtract", "multiply", "divide", "ratio_pct", "pct_change", "average"]
# Must equal calculator.OPS (test_writer_ops_match_the_calculator): the schema enum is built
# from this list, so an op missing here can never be chosen by the writer.
OPS: tuple[str, ...] = (
    "add", "subtract", "multiply", "divide", "ratio_pct", "pct_change", "average",
)  # fmt: skip


class CalcInput(BaseModel):
    """Q113: a reference to a claim / earlier calculation, or a fixed number. Code checks that
    exactly one is set (a wrong input fails that calculation, not the whole answer)."""

    ref: str | None = None
    const: float | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_id(cls, v: Any) -> Any:
        if isinstance(v, str):
            return {"ref": v, "const": None}
        if isinstance(v, dict) and isinstance(v.get("ref"), str) and not v["ref"].strip():
            return v | {"ref": None}  # "" means empty, the same as null
        return v


class Claim(BaseModel):
    id: str
    label: str
    extract: int
    quote: str
    value: float | None = None
    unit: str | None = None
    period: str | None = None


class Calculation(BaseModel):
    id: str
    op: Op
    inputs: list[CalcInput]

    @property
    def refs(self) -> list[str]:
        return [i.ref for i in self.inputs if i.ref is not None]

    label: str
    unit: str | None = None


class WriterOutput(BaseModel):
    found: bool
    claims: list[Claim] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    main: str | None = None
    answer: str = ""


_NULLABLE_STR: dict[str, Any] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_NULLABLE_NUM: dict[str, Any] = {"anyOf": [{"type": "number"}, {"type": "null"}]}

WRITER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "extract": {"type": "integer"},
                    "quote": {"type": "string"},
                    "value": _NULLABLE_NUM,
                    "unit": _NULLABLE_STR,
                    "period": _NULLABLE_STR,
                },
                "required": ["id", "label", "extract", "quote", "value", "unit", "period"],
                "additionalProperties": False,
            },
        },
        "calculations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "op": {"type": "string", "enum": list(OPS)},
                    "inputs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"ref": _NULLABLE_STR, "const": _NULLABLE_NUM},
                            "required": ["ref", "const"],
                            "additionalProperties": False,
                        },
                    },
                    "label": {"type": "string"},
                    "unit": _NULLABLE_STR,
                },
                "required": ["id", "op", "inputs", "label", "unit"],
                "additionalProperties": False,
            },
        },
        "main": _NULLABLE_STR,
        "answer": {"type": "string"},
    },
    "required": ["found", "claims", "calculations", "main", "answer"],
    "additionalProperties": False,
}

_GOAL_STEPS_READING = """# 1. Goal

You are a financial analyst. You answer questions about company filings (10-K, 10-Q,
8-K, earnings releases). Answer the way the analyst who asked would expect: correct,
complete and short. Every fact must come from the extracts you are given.

# 2. What you should do

1. Read the question. Find the company, the period, the metric and every part it asks.
2. Find each fact in the extracts. Check that the period and the unit match the question.
3. If the answer needs math, list the calculation steps. Code does the arithmetic.
4. Write a short answer that covers every part of the question.

# 3. Rules

## Reading the question
- "Segment" or "category": use the segment table and include every reported segment,
  also Corporate / Other, unless the question excludes it.
- Prefer a number the company reports (for example "tangible book value per share")
  over a number you calculate yourself.
- If two lines fit the question (for example operational vs reported, adjusted vs GAAP),
  give both and say which is which.
- Fiscal years: FY2023 means the fiscal year that ends in calendar 2023. If the company
  names that year differently (for example "fiscal 2022" ending January 2023), use the
  question's naming in your answer.
- If the question asks about several years or items, answer each one."""

_FACTS_CALC_ANSWER = """## Facts and quotes
- Use only the extracts. Do not add facts from memory.
- Each claim quotes one extract exactly (at least 3 words). For a table, copy one row:
  the row name and its numbers. Do not join text from different places.
- value = the number as printed in the quote: no commas or symbols, do not change the
  scale, negative if printed in parentheses.

## Calculations
- Ops: add, subtract (first minus second), multiply, divide (first / second),
  ratio_pct (first / second x 100), pct_change (from first to second, in %),
  average.
- Each input is {"ref": "c1", "const": null} for a claim or an earlier calculation, or
  {"ref": null, "const": 3} for a fixed number. Set exactly one of the two; the other is
  null (never ""). Use a fixed number only if it is written in the question (for example
  365) or is a count or factor: 1, 2, 3, 4, 12, 100.
- Do not convert thousand / million / billion yourself. Code does it.

## The answer
- found = false only if the extracts do not contain what the question needs.
- If the answer is that something is absent or does not apply (for example "no
  acquisitions were made"), found = true and explain it in words.
- answer: one to three short sentences. Never write a number: use the placeholders
  {c1}, {k1}, ... Write no unit, scale or currency sign next to a placeholder.
  Years in words ("fiscal 2023") are allowed.
- main = the id of the claim or calculation that answers the question; null if the
  answer has no single number.

## Answer shapes
1. Not in the extracts: found false, no claims, answer says it is not in the filings.
2. One number: one claim, no calculations, main = that claim.
3. Calculation: the input numbers as claims, the steps as calculations, main = the
   last step.
4. Text only (why, how, list): claims with value null that quote the reason; main null;
   say the reason in your own words, with no placeholders.
5. Absent or does not apply: found true, claims empty (or one quote), main null, say it
   in words.
6. Numbers and a judgement (compare, improve, yes / no): the numbers as claims and
   calculations, main = the number that decides the answer, and state the judgement."""

_EXAMPLE = """# 4. Example

Extracts:
@EX_EXTRACT1@
(in millions)                 2023      2022
Net sales                   $ 8,400   $ 7,900
Cost of sales                 5,040     4,820
</extract>
<extract id="2" doc="NORTHWIND_2023_10K" page="12" context="Northwind 10-K FY2023 · MD&A">
Gross margin improved due to lower freight costs and a richer product mix.
</extract>

Question: What was Northwind's FY2023 gross margin, and why did it change?

Reply:
{
  "found": true,
  "claims": [
    {"id": "c1", "label": "Northwind net sales, FY2023", "extract": 1,
     "quote": "Net sales $ 8,400 $ 7,900", "value": 8400, "unit": "USD million",
     "period": "FY2023"},
    {"id": "c2", "label": "Northwind cost of sales, FY2023", "extract": 1,
     "quote": "Cost of sales 5,040 4,820", "value": 5040, "unit": "USD million",
     "period": "FY2023"},
    {"id": "c3", "label": "Northwind gross margin drivers, FY2023", "extract": 2,
     "quote": "lower freight costs and a richer product mix", "value": null,
     "unit": null, "period": "FY2023"}
  ],
  "calculations": [
    {"id": "k1", "op": "subtract", "inputs": [{"ref": "c1", "const": null},
     {"ref": "c2", "const": null}], "label": "gross profit, FY2023", "unit": "USD million"},
    {"id": "k2", "op": "ratio_pct", "inputs": [{"ref": "k1", "const": null},
     {"ref": "c1", "const": null}], "label": "gross margin, FY2023", "unit": "%"}
  ],
  "main": "k2",
@EX_ANSWER@
}"""

_EX_EXTRACT1 = (
    '<extract id="1" doc="NORTHWIND_2023_10K" page="41" '
    'context="Northwind 10-K FY2023 · Income statement">'
)
_EX_ANSWER = (
    '  "answer": "Northwind\'s FY2023 gross margin was {k2} (gross profit {k1} '
    "/ net sales {c1}, standard definition). It improved due to lower freight costs "
    'and a richer product mix."'
)
_EXAMPLE = _EXAMPLE.replace("@EX_EXTRACT1@", _EX_EXTRACT1).replace("@EX_ANSWER@", _EX_ANSWER)

# Q127: fixed system prompt (goal -> steps -> rules -> example); the same for every question,
# so it can be cached. The user message holds only the extracts, definitions and question.
SYSTEM = "\n\n".join([_GOAL_STEPS_READING, FORMULA_PRINCIPLES, _FACTS_CALC_ANSWER, _EXAMPLE])


def _attr(value: object) -> str:
    return str(value).replace('"', "'")


def build_prompt(question: str, hits: list[Hit], metric_definitions: Sequence[str] = ()) -> str:
    """Q127: extracts (with doc, page, context) → definitions (if any) → question, last."""
    parts = ["<extracts>"]
    for i, h in enumerate(hits, start=1):
        pages = str(h.page) if h.page == h.page_end else f"{h.page}-{h.page_end}"
        context = h.payload.get("context")
        ctx = f' context="{_attr(context)}"' if context else ""
        text = str(h.payload.get("text", "")).strip()
        parts.append(f'<extract id="{i}" doc="{_attr(h.doc_name)}" page="{pages}"{ctx}>\n'
                     f"{text}\n</extract>")  # fmt: skip
    parts.append("</extracts>")
    if metric_definitions:
        lines = "\n".join(f"- {d}" for d in metric_definitions)
        parts.append(f"<definitions>\n{lines}\n</definitions>")
    parts.append(f"<question>\n{question}\n</question>")
    return "\n\n".join(parts)


def parse_output(result: LLMResult) -> WriterOutput:
    """Raise ValueError when the reply is not a complete, valid writer output."""
    if result.stop_reason == "max_tokens":
        raise ValueError("reply cut off at max_tokens")
    if result.stop_reason == "refusal":
        raise ValueError("model refused")
    try:
        out = WriterOutput.model_validate(json.loads(result.text))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid JSON answer: {exc}") from exc
    ids = [c.id for c in out.claims] + [k.id for k in out.calculations]
    if len(ids) != len(set(ids)):
        raise ValueError("invalid JSON answer: duplicate claim or calculation IDs")
    return out
