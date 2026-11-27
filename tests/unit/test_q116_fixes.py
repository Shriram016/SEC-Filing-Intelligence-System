"""Q116 small fixes after FB-dev run 1: text answers, sentence check, quote checks, calculator,
scoring. No paid call."""

from typing import Any

import pytest

from filing_rag.baseline.pipeline import BaselineAnswer
from filing_rag.engine.answer import CalcInput, Calculation, Claim, WriterOutput
from filing_rag.engine.calculator import CalcError, Quantity, calculate, rescale_unit
from filing_rag.engine.checks import Failure, check_claim, quote_long_enough, value_in_quote
from filing_rag.engine.final import TEXT_NOTE, Status, const_allowed, decide
from filing_rag.evaluation.dev_set import DevQuestion
from filing_rag.evaluation.scoring import Mark, mark_number
from filing_rag.search.searcher import Hit

BENEFITS = (
    "Expected benefit payments (dollars in millions)\nYear   Pension   Health Care and Life\n"
    "2024                1,097          862\n2025                1,050          840"
)
SPLIT = "Net earnings          $    5,144             2 0.1        $   4 ,814             2 0.0"
CEO = "Most recently, she served as Executive Chair of Ulta Beauty, after having served as CEO "
CEO += "for eight years"
NOTES = "1.500% Notes due 2026 MMM26 New York Stock Exchange 1.750% Notes due 2030 MMM30"
CASH = "Purchases of property, plant and equipment (PP&E)     (1,577)     (1,373)"


def hit(text: str, company: str = "Acme", page: int = 5) -> Hit:
    return Hit(0.9, {
        "chunk_id": f"D-{page}", "doc_name": "ACME_2022_10K", "page": page, "page_end": page,
        "text": text, "company": company, "doc_type": "10-K", "period_end": "2022-12-31",
        "fiscal_year": 2022,
    })  # fmt: skip


def claim(cid: str, quote: str, value: float | None, unit: str | None = "USD million",
          extract: int = 1) -> Claim:  # fmt: skip
    return Claim(id=cid, label=f"fact {cid}", extract=extract, quote=quote, value=value,
                 unit=unit if value is not None else None, period="FY2022")  # fmt: skip


def out(**kw: Any) -> WriterOutput:
    base: dict[str, Any] = {"found": True, "claims": [], "calculations": [], "main": None,
                            "answer": ""}  # fmt: skip
    return WriterOutput(**(base | kw))


# ---------- fix 1: text answers ----------


@pytest.mark.parametrize("sentence", [
    "Gross margin is not a relevant metric for a bank, so no gross margin is given.",
    "Ulta Beauty made no acquisitions in fiscal 2022 or fiscal 2023.",
    "The statement of operations has no restructuring line, so the amount is 0.",
])  # fmt: skip
def test_text_answer_without_numbers(sentence: str) -> None:
    a = decide(out(answer=sentence), [hit("x")])
    assert a.status == Status.TEXT
    assert a.text == f"{sentence} {TEXT_NOTE}"
    assert a.main_value is None and a.sentence_used
    assert a.to_baseline().found


def test_text_answer_with_an_unchecked_number_is_refused() -> None:
    a = decide(out(answer="Margins moved by 24% last year."), [hit("x")])
    assert a.status == Status.REFUSED


def test_found_false_stays_refused() -> None:
    assert decide(out(found=False, answer="Not relevant."), [hit("x")]).status == Status.REFUSED


def test_failed_claims_are_not_a_text_answer() -> None:
    bad = claim("c1", "no such text in the extract", 5)
    a = decide(out(claims=[bad], answer="No acquisitions were made."), [hit("x")])
    assert a.status == Status.REFUSED


# ---------- fix 2: sentence check ----------


def test_numbers_from_a_passed_quote_are_allowed() -> None:
    c = claim("c1", NOTES, None)
    s = "3M has notes on the NYSE: 1.500% Notes due 2026 (MMM26) and 1.750% Notes due 2030."
    a = decide(out(claims=[c], answer=s), [hit(NOTES, company="3M")])
    assert a.status == Status.ANSWER and a.sentence_used and a.text.startswith(s)


def test_a_number_not_in_any_quote_is_still_unsafe() -> None:
    c = claim("c1", NOTES, None)
    a = decide(out(claims=[c], answer="3M has notes due 2026 at 2.25%."), [hit(NOTES, "3M")])
    assert not a.sentence_used


def test_company_name_with_digit_and_zero_percent_are_allowed() -> None:
    c = claim("c1", CASH, -1577)
    a = decide(out(claims=[c], main="c1", answer="3M's capex was {c1}, about 0% change."),
               [hit(CASH, company="3M")])  # fmt: skip
    assert a.sentence_used and a.text.startswith("3M's capex was -$1,577 million, about 0%")


# ---------- fix 3: quote checks ----------


def test_year_labelled_table_row_passes() -> None:
    assert quote_long_enough("2024                1,097          862")
    assert not quote_long_enough("1,097 862 900")
    assert check_claim(claim("c1", "2024                1,097          862", 1097),
                       [hit(BENEFITS)]).ok  # fmt: skip


def test_number_split_by_one_space_in_the_pdf_text() -> None:
    assert value_in_quote(20.1, SPLIT)
    assert value_in_quote(4814, SPLIT)
    assert check_claim(claim("c1", SPLIT, 20.1, unit="%"), [hit(SPLIT)]).ok
    assert not value_in_quote(21.1, SPLIT)


def test_number_words() -> None:
    assert value_in_quote(8, CEO)
    assert not value_in_quote(9, CEO)
    assert check_claim(claim("c1", CEO, 8, unit="years"), [hit(CEO)]).failure is None


def test_value_still_must_be_in_the_quote() -> None:
    c = claim("c1", "2024                1,097          862", 1050)
    assert check_claim(c, [hit(BENEFITS)]).failure == Failure.VALUE_NOT_IN_QUOTE


# ---------- fix 4: calculator ----------


def test_average_op() -> None:
    r = calculate("average", [Quantity(6.2, "%"), Quantity(6.3, "%"), Quantity(6.0, "%")])
    assert r.value == pytest.approx(6.1666, rel=1e-3) and r.unit == "%"
    assert r.formula == "(6.2 + 6.3 + 6) / 3"
    r = calculate("average", [Quantity(1, "USD billion"), Quantity(500, "USD million")])
    assert r.value == pytest.approx(0.75) and r.unit == "USD billion"
    with pytest.raises(CalcError):
        calculate("average", [Quantity(1, "%")])


def test_scale_constant_rescales_an_amount() -> None:
    r = calculate("divide", [Quantity(381603, "USD thousand"), Quantity(1000, None, const=True)])
    assert r.value == pytest.approx(381.603) and r.unit == "USD million"
    r = calculate("multiply", [Quantity(1000, None, const=True), Quantity(2.5, "USD billion")])
    assert r.value == 2500 and r.unit == "USD million"
    r = calculate("divide", [Quantity(5_000_000, "shares"), Quantity(1e6, None, const=True)])
    assert r.value == 5 and r.unit == "million shares"
    with pytest.raises(CalcError):
        calculate("divide", [Quantity(12.5, "%"), Quantity(1000, None, const=True)])
    with pytest.raises(CalcError):
        calculate("divide", [Quantity(0.5, None), Quantity(1000, None, const=True)])


def test_rescale_unit() -> None:
    assert rescale_unit("USD", 1e3) == "USD thousand"
    assert rescale_unit("USD million", 1e-6) == "USD"
    assert rescale_unit("USD million", 1e3) == "USD billion"


def test_scale_constants_pass_the_guard_and_fill_the_answer() -> None:
    assert const_allowed(1000, "no numbers here") and const_allowed(1e6, "")
    assert not const_allowed(1500, "no numbers here")
    q = "Net cash provided by operating activities                 381,603           465,699"
    c = claim("c1", q, 381603, unit="USD thousand")
    k = Calculation(id="k1", op="divide", inputs=[CalcInput(ref="c1"), CalcInput(const=1000)],
                    label="OCF in USD millions", unit="USD million")  # fmt: skip
    a = decide(out(claims=[c], calculations=[k], main="k1", answer="OCF was {k1}."), [hit(q)])
    assert a.status == Status.ANSWER
    assert a.main_unit == "USD million" and a.main_value == pytest.approx(381.603)
    assert a.text.startswith("OCF was $381.6 million.")


# ---------- fix 6: scoring ----------


def dq(value: float, unit: str | None) -> DevQuestion:
    data: dict[str, Any] = {
        "id": "fb_00001", "category": "fb_metrics", "turns": ["q?"], "expected_route": "answer",
        "gold_answer": "x", "evidence": [{"doc_name": "A_10K", "page": 1}],
        "answer_source": "table", "gold_value": value, "gold_unit": unit,
    }  # fmt: skip
    return DevQuestion(**data)


def ans(value: float, unit: str | None, text: str = "") -> BaselineAnswer:
    return BaselineAnswer(found=True, answer=text, value=value, unit=unit, sources=[])


def test_percent_vs_ratio() -> None:
    assert mark_number(dq(0.01, "ratio"), ans(1.4649, "%")) == Mark.CORRECT
    assert mark_number(dq(0.68, "ratio"), ans(68.2, "%")) == Mark.CORRECT
    assert mark_number(dq(16.5, "%"), ans(0.165, None)) == Mark.CORRECT
    assert mark_number(dq(0.68, "ratio"), ans(55.0, "%")) == Mark.WRONG
    assert mark_number(dq(16.5, "%"), ans(0.165, "USD million")) == Mark.WRONG


def test_cash_outflow_sign() -> None:
    gold = dq(1577, "USD million")
    assert (
        mark_number(gold, ans(-1577, "USD million", "Purchases of PP&E: -$1,577")) == Mark.CORRECT
    )
    assert mark_number(gold, ans(-1577, "USD million", "Net income was -$1,577")) == Mark.WRONG
