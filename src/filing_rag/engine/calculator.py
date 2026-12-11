"""Calculator (engine.md §3.3, Q107, ADR-0003): code does all arithmetic.

Inputs are checked claims or earlier results, each a value with a unit, or fixed numbers
(Q113: `const=True`, no unit; the caller checks which constants are allowed). Amounts are
converted to a common scale before add / subtract; a ratio or a change is scale-free. Inputs of
different families (USD vs % vs count) give a warning (Q129); a division by zero is refused.
Q118: `divide` takes any two values (only a zero divisor is refused). Both go to full units first;
the same family gives a plain ratio, different families give "A per B" ("USD per share").

Q113 units: `multiply` keeps the unit of its one input with a unit; `divide` by a fixed
number keeps the unit of the first input; amount / amount is a plain ratio (no unit).

Q129 (user, 2026-12-11): the calculator raises only when it cannot compute: unknown op, no
inputs, a wrong input count, a division by zero, a change from zero. Everything else is computed
and gets a warning in `CalcResult.warnings` (logged in the run row, never blocks): mixed unit
kinds, several inputs with a unit in `multiply` (computed in full units, no unit), only fixed
numbers.
Q116: `average` (2+ inputs, like `add`); an amount divided or multiplied by 1,000 / 1,000,000 /
1,000,000,000 keeps its size and gets a new scale word in its unit.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from filing_rag.numbers import SCALE_RE, unit_family, unit_scale


class CalcError(ValueError):
    pass


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str | None
    const: bool = False  # a fixed number (Q113), not a filing value


@dataclass(frozen=True)
class CalcResult:
    value: float
    unit: str | None
    formula: str  # e.g. "88,945 - 8,796", for the answer and the logs
    warnings: tuple[str, ...] = ()  # Q129: logged only


def fmt_number(x: float) -> str:
    """1234.5 -> "1,234.5"; 88945.0 -> "88,945"; at most 2 decimals."""
    if float(x).is_integer():
        return f"{int(x):,}"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def _family(inputs: Sequence[Quantity], warnings: list[str]) -> str:
    """The unit kind of the first input; Q129: mixed kinds are a warning, not an error."""
    families = {unit_family(q.unit) for q in inputs}
    if len(families) != 1:
        warnings.append(f"inputs of different kinds: {sorted(families)}")
    return unit_family(inputs[0].unit)


def _amounts(inputs: Sequence[Quantity], warnings: list[str]) -> tuple[list[float], str | None]:
    """Values in the scale of the first input (for add / subtract), and that unit."""
    family = _family(inputs, warnings)
    if family == "pct":
        return [q.value for q in inputs], inputs[0].unit
    base = unit_scale(inputs[0].unit)
    return [q.value * unit_scale(q.unit) / base for q in inputs], inputs[0].unit


OPS = ("add", "subtract", "multiply", "divide", "ratio_pct", "pct_change", "average")
MANY_INPUTS = ("add", "multiply", "average")  # 2 or more; every other op takes exactly 2
SCALE_CONSTANTS = frozenset({1e3, 1e6, 1e9})  # Q116: change the scale of an amount
_SCALE_NAMES = {1e3: "thousand", 1e6: "million", 1e9: "billion", 1e12: "trillion"}
_SCALE_WORD_RE = re.compile(SCALE_RE.pattern, re.IGNORECASE)


def _has_unit(q: Quantity) -> bool:
    return not q.const and q.unit is not None


def rescale_unit(unit: str, factor: float) -> str:
    """The unit of the same amount after value / factor: ("USD thousand", 1e3) -> "USD million";
    ("USD million", 1e-3) -> "USD thousand"; ("shares", 1e6) -> "million shares"."""
    new = unit_scale(unit) * factor
    base = _SCALE_WORD_RE.sub("", unit).strip()
    base = re.sub(r"\s+", " ", base)
    match = next((s for s in [1.0, *_SCALE_NAMES] if abs(new / s - 1) < 1e-9), None)
    if match is None:
        raise CalcError(f"no scale word for {new:g}")
    if match == 1.0:
        return base
    word = _SCALE_NAMES[match]
    return f"{base} {word}" if unit_family(unit) == "usd" else f"{word} {base}"


def _base_unit(unit: str | None) -> str:
    """A unit without its scale word, singular: "USD million" -> "USD"; "shares thousand" ->
    "share"; no unit -> "unit"."""
    base = re.sub(r"\s+", " ", _SCALE_WORD_RE.sub("", unit or "")).strip()
    if not base:
        return "unit"
    if unit_family(unit) == "count" and base.lower().endswith("s"):
        base = base[:-1]
    return base


def _rescale(inputs: Sequence[Quantity], op: str) -> CalcResult | None:
    """Q116: an amount divided (or multiplied) by 1,000 / 1,000,000 / 1,000,000,000 is the same
    quantity in a new scale. None when this is not such a calculation."""
    if op not in ("divide", "multiply") or len(inputs) != 2:
        return None
    a, b = inputs
    if op == "multiply" and a.const and not b.const:
        a, b = b, a
    if a.const or not b.const or b.value not in SCALE_CONSTANTS:
        return None
    if a.unit is None or unit_family(a.unit) == "pct":
        return None  # Q129: no scale to change; plain multiply / divide
    shown = fmt_number(a.value) if a.value >= 0 else f"({fmt_number(a.value)})"
    try:
        if op == "divide":
            return CalcResult(a.value / b.value, rescale_unit(a.unit, b.value),
                              f"{shown} / {fmt_number(b.value)}")  # fmt: skip
        return CalcResult(a.value * b.value, rescale_unit(a.unit, 1 / b.value),
                          f"{shown} x {fmt_number(b.value)}")  # fmt: skip
    except CalcError:
        return None  # no scale word for the new size; plain multiply / divide


def calculate(op: str, inputs: Sequence[Quantity]) -> CalcResult:
    """Q129: raise only when the result cannot be computed; other issues are warnings."""
    warnings: list[str] = []
    res = _calculate(op, inputs, warnings)
    if not warnings:
        return res
    return CalcResult(res.value, res.unit, res.formula, tuple(res.warnings) + tuple(warnings))


def _calculate(op: str, inputs: Sequence[Quantity], warnings: list[str]) -> CalcResult:
    if op not in OPS:
        raise CalcError(f"unknown op: {op}")
    if not inputs:
        raise CalcError("no inputs")
    if all(q.const for q in inputs):
        warnings.append("every input is a fixed number")
    # a negative input in parentheses: "88,945 + (-8,796)", not "88,945 + -8,796"
    shown = [fmt_number(q.value) if q.value >= 0 else f"({fmt_number(q.value)})" for q in inputs]
    if op in MANY_INPUTS and len(inputs) < 2:
        raise CalcError(f"{op} needs 2 or more inputs")
    scaled = _rescale(inputs, op)
    if scaled is not None:
        return scaled
    if op in ("add", "average"):
        vals, unit = _amounts(inputs, warnings)
        if op == "average":
            return CalcResult(sum(vals) / len(vals), unit, f"({' + '.join(shown)}) / {len(vals)}")
        return CalcResult(sum(vals), unit, " + ".join(shown))
    if op == "multiply":
        with_unit = [q for q in inputs if _has_unit(q)]
        product = 1.0
        if len(with_unit) > 1:  # Q129: compute in full units, no unit, warn
            warnings.append("multiply: several inputs with a unit; result has no unit")
            for q in inputs:
                product *= q.value * (1.0 if q.const else unit_scale(q.unit))
            return CalcResult(product, None, " x ".join(shown))
        for q in inputs:
            product *= q.value
        unit = with_unit[0].unit if with_unit else None
        return CalcResult(product, unit, " x ".join(shown))
    if len(inputs) != 2:
        raise CalcError(f"{op} needs exactly 2 inputs")
    a, b = inputs
    if op == "divide" and (a.const or b.const):
        if b.value == 0:
            raise CalcError("division by zero")
        unit = a.unit if b.const else None  # amount / 3 keeps the amount's unit
        return CalcResult(a.value / b.value, unit, f"{shown[0]} / {shown[1]}")
    if op == "subtract":
        vals, unit = _amounts(inputs, warnings)
        return CalcResult(vals[0] - vals[1], unit, f"{shown[0]} - {shown[1]}")
    if op == "divide":  # Q118: any two values, in full units
        bv = b.value * unit_scale(b.unit)
        if bv == 0:
            raise CalcError("division by zero")
        same = unit_family(a.unit) == unit_family(b.unit)
        unit = None if same else f"{_base_unit(a.unit)} per {_base_unit(b.unit)}"
        return CalcResult(a.value * unit_scale(a.unit) / bv, unit, f"{shown[0]} / {shown[1]}")
    family = _family(inputs, warnings)
    av, bv = (a.value, b.value) if family == "pct" else (
        a.value * unit_scale(a.unit), b.value * unit_scale(b.unit))  # fmt: skip
    if op == "pct_change":
        if av == 0:
            raise CalcError("change from zero")
        return CalcResult((bv - av) / abs(av) * 100, "%", f"({shown[1]} - {shown[0]}) / {shown[0]}")
    if bv == 0:
        raise CalcError("division by zero")
    if op == "ratio_pct":
        return CalcResult(av / bv * 100, "%", f"{shown[0]} / {shown[1]} x 100")
    raise CalcError(f"unknown op: {op}")
