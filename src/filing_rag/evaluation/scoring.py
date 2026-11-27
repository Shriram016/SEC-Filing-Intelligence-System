"""Answer scoring by code (Q10, Q11, Q103).

- Number check: the answer's value and unit vs the gold_value / gold_unit. Units are converted
  to a base (USD, %, count); a relative difference up to 1% is allowed (rounding). Q115: the
  answer also matches when it rounds to the gold value at the gold's decimals (FinanceBench
  golds are often rounded hard, for example ROA "0.01" for 0.0123). A decrease
  given as a positive number counts when the answer says it is a decrease. Q116: a percent
  matches a gold ratio (÷ 100) and the other way; a negative amount matches a positive gold
  when the answer says it is an outflow / purchase / payment (cash flow sign).
- Questions without a gold_value (text answers, choices) are marked by hand.
- Search check: were all evidence pages in the chunks the model saw?
- Source check: did the model cite the evidence pages?
- Failure tag for a wrong answer: broken_json / search_miss / answer_error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from filing_rag.baseline.pipeline import BaselineAnswer
from filing_rag.evaluation.dev_set import DevQuestion
from filing_rag.numbers import normalise as normalise
from filing_rag.search.searcher import Hit

REL_TOLERANCE = 0.01
DECREASE_RE = re.compile(
    r"\b(decrease[sd]?|declined?|down|lower|fell|drop(ped)?|reduction)\b", re.I
)
OUTFLOW_RE = re.compile(
    r"\b(outflows?|purchases?|paid|payments?|spent|capital expenditures?|capex|used in)\b", re.I
)


class Mark(StrEnum):
    CORRECT = "correct"
    WRONG = "wrong"
    HAND = "hand"  # marked by the user


class FailureTag(StrEnum):
    BROKEN_JSON = "broken_json"
    SEARCH_MISS = "search_miss"
    ANSWER_ERROR = "answer_error"


def numbers_match(gold: tuple[str, float], got: tuple[str, float]) -> bool:
    gf, gv = gold
    af, av = got
    if (gf == "pct") != (af == "pct"):
        return False  # a percent never matches an amount; usd vs count is allowed
    if gv == 0:
        return abs(av) < 1e-9
    return abs(av - gv) / abs(gv) <= REL_TOLERANCE


def decimals(value: float) -> int:
    """Decimals written in a gold value: 0.01 -> 2, 2.8 -> 1, 1577.0 -> 0."""
    text = repr(float(value))
    if "e" in text or "E" in text:
        return 0
    frac = text.split(".")[1].rstrip("0") if "." in text else ""
    return len(frac)


def rounds_to_gold(gold_value: float, gold_base: tuple[str, float], got: tuple[str, float]) -> bool:
    """The answer, in the gold's unit and rounded to the gold's decimals, equals the gold."""
    if gold_value == 0 or (gold_base[0] == "pct") != (got[0] == "pct"):
        return False
    if decimals(gold_value) == 0:
        return False  # a whole number: the 1% rule only (5.4 must not pass for 5)
    scale = gold_base[1] / gold_value
    return round(got[1] / scale, decimals(gold_value)) == round(gold_value, decimals(gold_value))


def _is_ratio_unit(unit: str | None) -> bool:
    return unit is None or unit.strip().lower() in ("", "ratio", "times", "x")


def _same_number(q: DevQuestion, gold: tuple[str, float], got: tuple[str, float]) -> bool:
    assert q.gold_value is not None
    return numbers_match(gold, got) or rounds_to_gold(q.gold_value, gold, got)


def mark_number(q: DevQuestion, a: BaselineAnswer | None) -> Mark:
    if q.gold_value is None:
        return Mark.HAND
    if a is None or not a.found or a.value is None:
        return Mark.WRONG
    gold = normalise(q.gold_value, q.gold_unit)
    got = normalise(a.value, a.unit)
    if _same_number(q, gold, got):
        return Mark.CORRECT
    # Q116: a percent vs a gold ratio (1.5% vs ROA 0.01), and a ratio vs a gold percent
    pct_vs_ratio = got[0] == "pct" and gold[0] != "pct" and _is_ratio_unit(q.gold_unit)
    if pct_vs_ratio and _same_number(q, gold, (gold[0], got[1] / 100)):
        return Mark.CORRECT
    ratio_vs_pct = gold[0] == "pct" and got[0] != "pct" and _is_ratio_unit(a.unit)
    if ratio_vs_pct and _same_number(q, gold, ("pct", got[1] * 100)):
        return Mark.CORRECT
    flipped = (got[0], -got[1])
    # a decrease given as a positive number, with the words saying "decrease"
    if gold[1] < 0 < got[1] and DECREASE_RE.search(a.answer) and numbers_match(gold, flipped):
        return Mark.CORRECT
    # Q116: a cash outflow printed negative ("(1,577)") vs a positive gold amount
    if got[1] < 0 < gold[1] and OUTFLOW_RE.search(a.answer) and _same_number(q, gold, flipped):
        return Mark.CORRECT
    return Mark.WRONG


def evidence_seen(q: DevQuestion, hits: list[Hit]) -> bool:
    """True when every evidence page is inside a chunk the model saw."""
    return all(any(h.covers(e.doc_name, e.page) for h in hits) for e in q.evidence)


def sources_ok(q: DevQuestion, a: BaselineAnswer | None, hits: list[Hit]) -> bool:
    """True when the model cited every evidence page: the page itself, or the start page of
    a shown chunk that spans the evidence page."""
    if a is None:
        return False

    def cited(doc: str, page: int) -> bool:
        for s in a.sources:
            if s.doc_name != doc:
                continue
            if s.page == page:
                return True
            if any(h.doc_name == doc and h.page == s.page and h.covers(doc, page) for h in hits):
                return True
        return False

    return all(cited(e.doc_name, e.page) for e in q.evidence)


def failure_tag(mark: Mark, error: str | None, seen: bool) -> FailureTag | None:
    """Tag a wrong answer (Q11). Hand-marked answers get a tag after the user marks them."""
    if error is not None:
        return FailureTag.BROKEN_JSON
    if mark != Mark.WRONG:
        return None
    return FailureTag.ANSWER_ERROR if seen else FailureTag.SEARCH_MISS


@dataclass
class Score:
    mark: Mark
    tag: FailureTag | None
    evidence_seen: bool
    sources_ok: bool


def score(q: DevQuestion, a: BaselineAnswer | None, error: str | None, hits: list[Hit]) -> Score:
    seen = evidence_seen(q, hits)
    mark = Mark.WRONG if error is not None and q.gold_value is not None else mark_number(q, a)
    return Score(mark, failure_tag(mark, error, seen), seen, sources_ok(q, a, hits))
