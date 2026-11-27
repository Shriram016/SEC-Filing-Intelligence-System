"""Q118: divide takes any two values; only a zero divisor is refused."""

from __future__ import annotations

import pytest

from filing_rag.engine.calculator import CalcError, Quantity, calculate
from filing_rag.engine.final import fmt_value


def test_usd_divided_by_shares_gives_usd_per_share() -> None:
    # equity USD 5,000 million / 200 thousand shares = 25,000 USD per share
    r = calculate("divide", [Quantity(5000, "USD million"), Quantity(200, "shares thousand")])
    assert r.value == pytest.approx(25_000)
    assert r.unit == "USD per share"
    assert fmt_value(r.value, r.unit) == "$25,000 per share"


def test_scales_are_matched_before_the_divide() -> None:
    r = calculate("divide", [Quantity(1.5, "USD billion"), Quantity(3, "million shares")])
    assert r.value == pytest.approx(500)
    assert r.unit == "USD per share"


def test_same_kind_is_still_a_plain_ratio() -> None:
    r = calculate("divide", [Quantity(830, "USD million"), Quantity(1, "USD billion")])
    assert r.value == pytest.approx(0.83)
    assert r.unit is None


def test_other_mixed_kinds_are_divided_too() -> None:
    r = calculate("divide", [Quantity(120, "stores"), Quantity(2, "USD million")])
    assert r.value == pytest.approx(0.00006)
    assert r.unit == "store per USD"


def test_value_without_unit_as_divisor() -> None:
    r = calculate("divide", [Quantity(50, "USD"), Quantity(4, None)])
    assert r.unit == "USD per unit"
    assert r.value == pytest.approx(12.5)


def test_zero_divisor_is_refused() -> None:
    with pytest.raises(CalcError, match="division by zero"):
        calculate("divide", [Quantity(5, "USD million"), Quantity(0, "shares")])
