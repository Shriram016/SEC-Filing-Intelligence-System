"""Final rule (engine.md §3.6, Q107): checked claims + calculations → answer / partial / refuse.

Q122 (user, 2026-11-30): the quote check and the sentence number check are deleted. Each claim
is used as the writer gives it; its extract number gives the source page (no page when the number
is out of range). Numbers in the sentence outside placeholders are only logged
(`unchecked_numbers`). Q129: only 5 checks block (see `decide`); the rest are `warnings`.
Before Q129 these blocked: found = false, a failed calculation (calculator guards),
Q128: a unit next to a placeholder is removed (the sentence is kept), and a text claim in a
placeholder shows its quote.
- the model's sentence fills its placeholders with the claim and calculator values;
- Q116: an answer with no claims, no calculations and no number is a `text` answer, marked as
  not checked against a quote;
- the period line comes from the chunk metadata, not from the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from filing_rag.baseline.pipeline import BaselineAnswer, Source
from filing_rag.engine.answer import Calculation, WriterOutput
from filing_rag.engine.calculator import (
    SCALE_CONSTANTS,
    CalcError,
    Quantity,
    calculate,
    fmt_number,
)
from filing_rag.numbers import unit_family, unit_scale
from filing_rag.search.searcher import Hit

PLACEHOLDER_RE = re.compile(r"\{([A-Za-z]+\d+)\}")
_ALLOWED_NUMBERS = [
    re.compile(r"\b(19[89]\d|20[0-4]\d)\b"),  # years
    re.compile(r"\bFY\s?'?\d{2}(\d{2})?\b", re.IGNORECASE),  # "FY2022", "FY 22"
    re.compile(r"\bQ[1-4]\b", re.IGNORECASE),  # quarters
    re.compile(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b",
        re.IGNORECASE,
    ),  # "July 1"
    re.compile(r"\b(10-K|10-Q|8-K)\b", re.IGNORECASE),
]
_SCALE_WORDS = {1e3: "thousand", 1e6: "million", 1e9: "billion", 1e12: "trillion"}


class Failure(StrEnum):
    CALC_ERROR = "calc_error"


class Status(StrEnum):
    ANSWER = "answer"
    PARTIAL = "partial"
    REFUSED = "refused"
    TEXT = "text"  # Q116: an answer in words without a number; nothing to check against a quote


TEXT_NOTE = "(Not checked against a filing quote.)"


@dataclass
class Item:
    """A claim or a calculation after the checks."""

    id: str
    kind: str  # claim | calc
    label: str
    value: float | None
    unit: str | None
    failure: Failure | None
    detail: str | None = None  # calc error or formula
    hit: Hit | None = None
    quote: str | None = None  # the claim's exact quote (for citations, Q108)
    warnings: list[str] = field(default_factory=list)  # Q129: logged only, never block

    @property
    def ok(self) -> bool:
        return self.failure is None


@dataclass
class CheckedAnswer:
    status: Status
    text: str
    main_value: float | None
    main_unit: str | None
    items: list[Item] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    period: str = ""
    model_sentence: str = ""  # the writer's sentence with placeholders (for the logs)
    sentence_used: bool = False  # False: code wrote its own sentence (unsafe or failed)
    unchecked_numbers: list[str] = field(default_factory=list)  # Q120: numbers in the sentence
    # outside placeholders and quotes (logged only, Q122)
    sentence_repaired: bool = False  # Q128: a unit next to a placeholder was removed
    warnings: list[str] = field(default_factory=list)  # Q129: "id: text", logged only

    @property
    def claims_total(self) -> int:
        return sum(1 for i in self.items if i.kind == "claim")

    @property
    def claims_passed(self) -> int:
        return sum(1 for i in self.items if i.kind == "claim" and i.ok)

    @property
    def failures(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for i in self.items:
            if i.failure:
                out[str(i.failure)] = out.get(str(i.failure), 0) + 1
        return out

    def to_baseline(self) -> BaselineAnswer:
        """The old answer fields, so the scorer and the runner work unchanged."""
        return BaselineAnswer(
            found=self.status != Status.REFUSED,
            answer=self.text,
            value=self.main_value,
            unit=self.main_unit,
            sources=self.sources,
        )


def fmt_value(value: float, unit: str | None) -> str:
    """88945, "USD million" -> "$88,945 million"; 42.94, "%" -> "42.9%"."""
    family = unit_family(unit)
    if family == "pct":
        return f"{value:.1f}%"
    if unit is None:
        return f"{value:.2f}"
    sign = "-" if value < 0 else ""
    num = fmt_number(round(abs(value), 2))
    scale = _SCALE_WORDS.get(unit_scale(unit))
    if family == "usd":
        per = unit.lower().partition(" per ")[2]  # Q118: "USD per share" -> "$25.1 per share"
        return f"{sign}${num}" + (f" {scale}" if scale else "") + (f" per {per}" if per else "")
    return f"{sign}{num} {unit}"


ALLOWED_CONSTANTS = frozenset({1.0, 2.0, 3.0, 4.0, 12.0, 100.0})  # Q113: counts and factors


def const_allowed(value: float, question: str) -> bool:
    """Q113 guard: a fixed number from the small list, or one written in the question.
    Q116: also a scale constant (1,000 / 1,000,000 / 1,000,000,000); the calculator accepts it
    only to change the scale of an amount."""
    if float(value) in ALLOWED_CONSTANTS or float(value) in SCALE_CONSTANTS:
        return True
    return any(float(n.replace(",", "")) == float(value)
               for n in re.findall(r"\d[\d,]*\.?\d*", question))  # fmt: skip


def _calc_inputs(
    k: Calculation, items: dict[str, Item], question: str, warnings: list[str]
) -> tuple[list[Quantity] | None, str | None]:
    """The calculator inputs of one calculation, or (None, reason) when it cannot run (Q129:
    a missing or failed reference, or an input with neither ref nor const). A fixed number that
    is not in the question or the small list is a warning only."""
    out: list[Quantity] = []
    for inp in k.inputs:
        if inp.ref is None and inp.const is None:
            return None, "an input has neither ref nor const"
        if inp.ref is not None and inp.const is not None:
            warnings.append("an input has both ref and const; ref used")
        if inp.ref is None and inp.const is not None:
            if not const_allowed(inp.const, question):
                warnings.append(f"fixed number {fmt_number(inp.const)} is not in the question")
            out.append(Quantity(float(inp.const), None, const=True))
            continue
        it = items.get(inp.ref or "")
        if it is None or not it.ok or it.value is None:
            return None, f"input {inp.ref} is missing, failed or has no number"
        out.append(Quantity(it.value, it.unit))
    return out, None


def _items(out: WriterOutput, hits: list[Hit], question: str = "") -> dict[str, Item]:
    items: dict[str, Item] = {}
    for c in out.claims:
        hit = hits[c.extract - 1] if 1 <= c.extract <= len(hits) else None  # the source page
        items[c.id] = Item(c.id, "claim", c.label, c.value, c.unit, None, None, hit, c.quote)
    for k in out.calculations:
        warns: list[str] = []
        quantities, why = _calc_inputs(k, items, question, warns)
        if quantities is None:
            items[k.id] = Item(k.id, "calc", k.label, None, k.unit, Failure.CALC_ERROR, why,
                               warnings=warns)  # fmt: skip
            continue
        try:
            res = calculate(k.op, quantities)
        except CalcError as exc:
            items[k.id] = Item(k.id, "calc", k.label, None, k.unit, Failure.CALC_ERROR, str(exc),
                               warnings=warns)  # fmt: skip
            continue
        items[k.id] = Item(k.id, "calc", k.label, res.value, res.unit, None, res.formula,
                           warnings=warns + list(res.warnings))  # fmt: skip
    return items


# A unit or scale next to a placeholder: `fmt_value` already writes it ("$152,703 million").
# Q128: the code removes it and keeps the sentence (before: the sentence was dropped).
_UNIT_WORDS = (r"(?:%|percent\b|thousand\b|million\b|billion\b|trillion\b|bn\b|mn\b"
               r"|USD\b|dollars?\b|shares\b)")  # fmt: skip
_UNIT_AFTER_PLACEHOLDER = re.compile(r"(\{[A-Za-z]+\d+\})\s*" + _UNIT_WORDS, re.IGNORECASE)
_CURRENCY_BEFORE_PLACEHOLDER = re.compile(r"[$€£]\s*(\{[A-Za-z]+\d+\})")


_NUMBER_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ZERO_RE = re.compile(r"(?<![\d.,])0(?:\.0+)?(?![\d]|[.,]\d)")  # Q116: a standalone 0 / 0%


def _strip_number(text: str, token: str) -> str:
    token = token.rstrip(",")
    return re.sub(r"(?<![\d.,])" + re.escape(token) + r"(?![\d]|[.,]\d)", " ", text)


def unchecked_numbers(
    sentence: str, quotes: list[str] | None = None, names: list[str] | None = None
) -> list[str]:
    """Numbers in the sentence outside placeholders, except years, dates, quarters, form names,
    (Q116) numbers printed in a passed quote (`quotes`), company names (`names`, "3M") and a
    standalone 0."""
    rest = PLACEHOLDER_RE.sub(" ", sentence)
    for name in names or []:
        if re.search(r"\d", name):
            rest = re.sub(re.escape(name), " ", rest, flags=re.IGNORECASE)
    for pat in _ALLOWED_NUMBERS:
        rest = pat.sub(" ", rest)
    tokens = {t.rstrip(",") for q in quotes or [] for t in _NUMBER_TOKEN_RE.findall(q)}
    for token in sorted(tokens, key=len, reverse=True):
        rest = _strip_number(rest, token)
    rest = _ZERO_RE.sub(" ", rest)
    return _NUMBER_TOKEN_RE.findall(rest)


def repair_units(sentence: str) -> str:
    """Q128: remove a unit, scale or currency sign next to a placeholder ("{c1} million USD"
    → "{c1}"), because the code writes the unit itself."""
    prev = None
    while prev != sentence:
        prev = sentence
        sentence = _CURRENCY_BEFORE_PLACEHOLDER.sub(r"\1", sentence)
        sentence = _UNIT_AFTER_PLACEHOLDER.sub(r"\1", sentence)
    return sentence


def _company_names(hits: list[Hit]) -> list[str]:
    names = {str(h.payload.get("company") or "") for h in hits}
    return sorted((n for n in names if n), key=len, reverse=True)


def _fill(sentence: str, items: dict[str, Item]) -> str:
    def one(m: re.Match[str]) -> str:
        it = items[m.group(1)]
        if it.value is None:  # Q128: a text claim in a placeholder → its quote (no crash)
            return f'"{it.quote}"' if it.quote else it.label
        return fmt_value(it.value, it.unit)

    return PLACEHOLDER_RE.sub(one, sentence)


def _line(it: Item) -> str:
    shown = fmt_value(it.value, it.unit) if it.value is not None else "(statement)"
    return f"{it.label}: {shown}"


def _period(used: list[Item]) -> str:
    seen: list[str] = []
    for it in used:
        if it.hit is None:
            continue
        p = it.hit.payload
        end = p.get("period_end")
        when = (
            f"period ended {date.fromisoformat(end):%d %b %Y}"
            if end
            else f"FY{p.get('fiscal_year')}"
        )
        text = f"{p.get('company', it.hit.doc_name)} {p.get('doc_type', '')} ({when})".replace(
            "  ", " "
        )
        if text not in seen:
            seen.append(text)
    return "; ".join(seen)


def _claims_behind(it: Item, items: dict[str, Item], out: WriterOutput) -> list[Item]:
    """The claims a calculation is built on (for sources and the period line)."""
    if it.kind == "claim":
        return [it]
    calc = next(k for k in out.calculations if k.id == it.id)
    found: list[Item] = []
    for i in calc.refs:
        if i in items:
            found += _claims_behind(items[i], items, out)
    return found


def _fillable(sentence: str, items: dict[str, Item]) -> bool:
    """Check 5: every placeholder names an item that has a number or a quote."""
    for i in PLACEHOLDER_RE.findall(sentence):
        it = items.get(i)
        if it is None or not it.ok or (it.value is None and not it.quote):
            return False
    return True


def decide(out: WriterOutput, hits: list[Hit], question: str = "") -> CheckedAnswer:
    """Q129 (user, 2026-12-11): after the writer only these checks block an answer:
    1-2 valid JSON with unique IDs (`parse_output`), 3 found = false -> refuse, 4 a calculation
    that cannot run (failed item), 5 a placeholder that cannot be filled. `partial` only when
    `main` failed or the sentence cannot be filled. Everything else is a logged warning."""
    items = _items(out, hits, question)
    passed = [i for i in items.values() if i.ok]
    names = _company_names(hits)
    sentence = repair_units(out.answer.strip())
    repaired = sentence != out.answer.strip()
    warnings = [f"{i.id}: {w}" for i in items.values() for w in i.warnings]
    warnings += [
        f"{i.id}: failed, not used: {i.detail}"
        for i in items.values()
        if not i.ok and i.id != out.main and i.id not in PLACEHOLDER_RE.findall(sentence)
    ]

    if not out.found:  # check 3
        return CheckedAnswer(Status.REFUSED, "I could not find this in the filings searched.",
                             None, None, list(items.values()), model_sentence=out.answer,
                             warnings=warnings)  # fmt: skip
    # Q116: a text answer without claims ("not relevant for a bank", "none", "0")
    if not items and sentence and not PLACEHOLDER_RE.search(sentence):
        loose = unchecked_numbers(sentence, None, names)
        return CheckedAnswer(Status.TEXT, f"{sentence} {TEXT_NOTE}", None, None, [],
                             model_sentence=out.answer, sentence_used=True,
                             unchecked_numbers=loose, warnings=warnings)  # fmt: skip
    if not passed:  # nothing usable at all (no claim, every calculation failed)
        return CheckedAnswer(Status.REFUSED, "I could not find this in the filings searched.",
                             None, None, list(items.values()), model_sentence=out.answer,
                             warnings=warnings)  # fmt: skip

    used_ids = PLACEHOLDER_RE.findall(sentence)
    main = items.get(out.main) if out.main else None
    main_ok = main is None or main.ok
    fillable = bool(sentence) and _fillable(sentence, items)

    claims_used: list[Item] = []
    for it in ([main] if main is not None and main.ok else []) + [
        items[i] for i in used_ids if i in items
    ]:
        claims_used += [c for c in _claims_behind(it, items, out) if c.ok and c not in claims_used]
    if not claims_used:
        claims_used = [i for i in passed if i.kind == "claim"]

    status = Status.ANSWER if main_ok and fillable else Status.PARTIAL
    sentence_used = fillable
    if fillable:
        text = _fill(sentence, items)
    elif main is not None and main.ok:
        text = _line(main) + "."
    else:
        checked = "; ".join(_line(i) for i in passed)
        missing = ", ".join(i.label for i in items.values() if not i.ok)
        text = f"Checked facts: {checked}." + (f" Could not compute: {missing}." if missing else "")
    calcs = [
        i for i in passed if i.kind == "calc" and (i.id in used_ids or (main and i.id == main.id))
    ]
    if calcs:
        text += (
            " Computed: "
            + "; ".join(
                f"{c.label} = {c.detail} = {fmt_value(c.value, c.unit)}"
                for c in calcs
                if c.value is not None
            )
            + "."
        )
    period = _period(claims_used)
    if period:
        text += f" Source: {period}."
    sources: list[Source] = []
    for c in claims_used:
        if c.hit is not None:
            s = Source(doc_name=c.hit.doc_name, page=c.hit.page)
            if s not in sources:
                sources.append(s)
    main_value = main.value if main is not None and main.ok else None
    main_unit = main.unit if main_value is not None and main is not None else None
    quotes = [i.quote for i in passed if i.kind == "claim" and i.quote]
    loose = unchecked_numbers(sentence, quotes, names)
    return CheckedAnswer(status, text, main_value, main_unit, list(items.values()), sources, period,
                         model_sentence=out.answer, sentence_used=sentence_used,
                         unchecked_numbers=loose, sentence_repaired=repaired and sentence_used,
                         warnings=warnings)  # fmt: skip
