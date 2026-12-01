"""Metric catalog (Q123, semantic-layer pattern): standard analyst metrics with one fixed
definition each (`metrics.json`, CFA-standard; sources in `docs/research/metric_catalog.md`).

The router picks metric IDs from this list by meaning (an enum in its JSON, like the company
names), so code needs no keyword matching. Code then gives the writer only the definitions of
the chosen metrics, after the fixed formula principles (always sent).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("metrics.json")
MAX_METRICS = 3  # metrics per question that the writer gets

FORMULA_PRINCIPLES = """Formula rules:
1. If the question gives a formula or a definition, use it.
2. Say in the answer which definition you used.
3. If no definition is given below or in the question, use the standard analyst definition
   and name it."""


@dataclass(frozen=True)
class Metric:
    id: str
    group: str
    name: str
    hint: str  # one line for the router
    definition: str  # the full definition for the writer


class MetricCatalog:
    def __init__(self, metrics: Iterable[Metric]) -> None:
        self.metrics = list(metrics)
        self._by_id = {m.id: m for m in self.metrics}
        if len(self._by_id) != len(self.metrics):
            raise ValueError("duplicate metric id in the catalog")

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH) -> MetricCatalog:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return cls(Metric(**r) for r in rows)

    @property
    def ids(self) -> list[str]:
        return [m.id for m in self.metrics]

    def router_lines(self) -> str:
        """`id: name - hint`, one line per metric (the list in the router prompt)."""
        return "\n".join(f"- {m.id}: {m.name} - {m.hint}" for m in self.metrics)

    def known(self, ids: Sequence[str]) -> list[str]:
        """Known IDs only, without repeats, at most MAX_METRICS (the model may break the enum)."""
        return [i for i in dict.fromkeys(ids) if i in self._by_id][:MAX_METRICS]

    def definitions(self, ids: Sequence[str]) -> list[str]:
        return [f"{self._by_id[i].name}: {self._by_id[i].definition}" for i in self.known(ids)]
