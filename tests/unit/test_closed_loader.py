"""The closed-100 loader (final run): only closed IDs, every read on the register."""

from __future__ import annotations

from typing import Any

import pytest

from filing_rag.evaluation import fb_dev
from filing_rag.evaluation.locked import LockedSetError


def _row(i: int) -> dict[str, Any]:
    return {"financebench_id": f"financebench_id_{i:05d}", "question_type": "metrics-generated",
            "question": "q", "answer": "1.0",
            "evidence": [{"doc_name": "D", "evidence_page_num": 0}]}  # fmt: skip


def _patch(monkeypatch: Any, rows: list[dict[str, Any]], closed: list[str]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_open(settings: Any, **kw: Any) -> list[dict[str, Any]]:
        calls.append(kw)
        return rows

    monkeypatch.setattr(fb_dev, "open_locked", fake_open)
    monkeypatch.setattr(fb_dev, "load_split", lambda s: {"closed_ids": closed})
    return calls


def test_closed_loader_keeps_only_closed_ids_and_uses_open_locked(monkeypatch: Any) -> None:
    rows = [_row(1), _row(2), _row(3)]
    calls = _patch(monkeypatch, rows, ["financebench_id_00002", "financebench_id_00003"])
    out = fb_dev.fb_rows(object(), "closed", "test reason")  # type: ignore[arg-type]
    assert [r["financebench_id"] for r in out] == ["financebench_id_00002", "financebench_id_00003"]
    assert calls == [{"allow": True, "milestone": "M6", "reason": "test reason"}]
    assert [q.id for q in fb_dev.questions_from_rows(out)] == ["fb_00002", "fb_00003"]


def test_closed_loader_refuses_a_missing_row(monkeypatch: Any) -> None:
    _patch(monkeypatch, [_row(1)], ["financebench_id_00001", "financebench_id_00009"])
    with pytest.raises(LockedSetError):
        fb_dev.load_closed_rows(object(), "r")  # type: ignore[arg-type]
