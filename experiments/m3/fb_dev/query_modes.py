"""Q114 fix B, free part: which search text works best on the real router plans? No LLM call.

Reads the newest FB-dev router check (steps with `search` + documents, `standalone_question`)
and runs the engine search (reranker on, top `engine_top_k` per step + split-table parts) with
4 query modes:
- current: 1 step -> standalone_question, 2+ steps -> step search (the engine today);
- question: standalone_question for every step;
- search: the step search text for every step;
- both: standalone_question + " " + step search for every step.

Outputs IDs and numbers only: experiments/m3/fb_dev/query_modes.md / .json.
Run: uv run --group embed python experiments/m3/fb_dev/query_modes.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient

from filing_rag.config import get_settings
from filing_rag.engine.tables import chunk_key, expand_tables
from filing_rag.evaluation.fb_dev import load_fb_dev_questions
from filing_rag.ingest.embed import BgeEmbedder
from filing_rag.search.reranker import build_searcher
from filing_rag.search.searcher import Hit, Searcher

HERE = Path(__file__).parent
CHECKS = Path("experiments/m3/router_check/fb_dev")
MODES = ("current", "question", "search", "both")


def queries(mode: str, row: dict[str, Any]) -> list[tuple[str, list[str] | None]]:
    sq = row["standalone_question"] or row["question"]
    steps = row["steps"]
    if mode == "current":
        if len(steps) <= 1:
            docs = steps[0]["doc_names"] if steps else None
            return [(sq, docs)]
        return [(s["search"], s["doc_names"]) for s in steps]
    if mode == "question":
        return [(sq, s["doc_names"]) for s in steps]
    if mode == "search":
        return [(s["search"], s["doc_names"]) for s in steps]
    return [(f"{sq} {s['search']}", s["doc_names"]) for s in steps]


def main() -> int:
    s = get_settings()
    run = sorted(p for p in CHECKS.iterdir() if p.is_dir())[-1]
    rows = {r["id"]: r for r in json.loads((run / "results.json").read_text("utf-8"))["questions"]}
    qs = {q.id: q for q in load_fb_dev_questions(s)}
    base = Searcher(QdrantClient(url=s.qdrant_url, timeout=s.qdrant_timeout_s),
                    s.qdrant_collection, BgeEmbedder(s.embedding_model,
                                                     s.embedding_query_prefix))  # fmt: skip
    searcher = build_searcher(base, s.reranker_model, s.reranker_candidates,
                              max_length=s.reranker_max_length,
                              batch_size=s.reranker_batch_size)  # fmt: skip
    ids = [i for i, r in rows.items() if r["route"] == "answer" and r["steps"]]
    out: dict[str, dict[str, Any]] = {}
    for qid in ids:
        q = qs[qid]
        out[qid] = {}
        for mode in MODES:
            merged: list[Hit] = []
            seen: set[str] = set()
            for text, docs in queries(mode, rows[qid]):
                hits = searcher.search(text, k=s.engine_top_k, doc_names=docs)
                hits, _ = expand_tables(hits, searcher, s.table_parts_max_extra)
                for h in hits:
                    if chunk_key(h) not in seen:
                        seen.add(chunk_key(h))
                        merged.append(h)
            page = any(h.covers(e.doc_name, e.page) for h in merged for e in q.evidence)
            all_ = all(any(h.covers(e.doc_name, e.page) for h in merged) for e in q.evidence)
            out[qid][mode] = {"page": page, "all": all_, "chunks": len(merged)}
        print(qid, {m: int(v["page"]) for m, v in out[qid].items()}, flush=True)

    n = len(rows)
    lines = [f"# FB-dev search text modes (Q114 fix B), router check `{run.name}`", "",
             f"Reranker on, top {s.engine_top_k} per step + split-table parts. {len(ids)}/{n} "
             "questions routed to answer with steps; the others count as misses.", "",
             "| Mode | Gold page in chunks | All gold pages | Chunks (median) |",
             "|---|---|---|---|"]  # fmt: skip
    for m in MODES:
        ch = sorted(out[i][m]["chunks"] for i in ids)
        page = sum(out[i][m]["page"] for i in ids)
        all_ = sum(out[i][m]["all"] for i in ids)
        lines.append(f"| {m} | {page}/{n} | {all_}/{n} | {ch[len(ch) // 2]} |")
    lines += [
        "",
        "Questions where the modes differ (1 = gold page found):",
        "",
        "| ID | steps | " + " | ".join(MODES) + " |",
        "|---|---|" + "---|" * len(MODES),
    ]
    for i in ids:
        cells = [str(int(out[i][m]["page"])) for m in MODES]
        if len(set(cells)) > 1:
            lines.append(f"| {i} | {len(rows[i]['steps'])} | " + " | ".join(cells) + " |")
    (HERE / "query_modes.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (HERE / "query_modes.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
