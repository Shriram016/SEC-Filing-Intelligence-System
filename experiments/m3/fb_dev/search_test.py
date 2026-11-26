"""Q112 step 3: free search test on the FB-dev 50. No LLM call.

The router is not called (it costs money), so the test gives the search a perfect plan from
the gold evidence document. One search per question with the question text (the engine does
the same for a one-step plan), reranker on (the locked default, Q111), top 5 + split-table
parts.

Filters (from best case to the real engine case):
- doc: only the gold evidence document (perfect router + perfect document choice);
- company_year: the catalog choice for the gold company + fiscal year, no doc type (rule A, as
  the engine does when the question names no doc type). Twin documents (several 10-Qs, 8-Ks in
  one year) show up here.

Per question and filter:
- page: a gold page is in the final chunks;
- all: every gold page is in the final chunks (matters for 2-page questions);
- pool: a gold page is in the top 100 vector candidates (the reranker's ceiling);
- rank: the best reranked position of a gold page (1-based, None = not in the top 5).

Outputs IDs and numbers only (no FinanceBench text):
experiments/m3/fb_dev/search_test.json, search_test.md.

Run: uv run --group embed python experiments/m3/fb_dev/search_test.py
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from qdrant_client import QdrantClient

from filing_rag.config import get_settings
from filing_rag.engine.tables import chunk_key, expand_tables
from filing_rag.evaluation.fb_dev import load_fb_dev_questions
from filing_rag.ingest.embed import BgeEmbedder
from filing_rag.router.catalog import DocCatalog
from filing_rag.search.reranker import CrossEncoderReranker, RerankingSearcher
from filing_rag.search.searcher import Hit, Searcher

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from study_tags import TAGS  # noqa: E402

TOP_K = int(sys.argv[1]) if len(sys.argv) > 1 else 5
SUFFIX = "" if TOP_K == 5 else f"_top{TOP_K}"
FILTERS = ("doc", "company_year")


def gold_covered(q: Any, hits: list[Hit]) -> tuple[bool, bool, int | None]:
    any_ = any(h.covers(e.doc_name, e.page) for h in hits for e in q.evidence)
    all_ = all(any(h.covers(e.doc_name, e.page) for h in hits) for e in q.evidence)
    ranks = [i + 1 for i, h in enumerate(hits[:TOP_K])
             if any(h.covers(e.doc_name, e.page) for e in q.evidence)]  # fmt: skip
    return any_, all_, (min(ranks) if ranks else None)


def run_one(q: Any, docs: list[str], searcher: RerankingSearcher, max_extra: int) -> dict[str, Any]:
    query = q.turns[-1]
    pool = searcher.searcher.search(query, k=searcher.candidates, doc_names=docs)
    top = searcher.search(query, k=TOP_K, doc_names=docs)
    expanded, _ = expand_tables(top, searcher, max_extra)
    merged, seen = [], set()
    for h in expanded:
        if chunk_key(h) not in seen:
            seen.add(chunk_key(h))
            merged.append(h)
    page, all_, _ = gold_covered(q, merged)
    _, _, rank = gold_covered(q, top)
    full = searcher.search(query, k=searcher.candidates, doc_names=docs)
    ranks = [i + 1 for i, h in enumerate(full)
             if any(h.covers(e.doc_name, e.page) for e in q.evidence)]  # fmt: skip
    return {"page": page, "all": all_, "pool": gold_covered(q, pool)[0], "rank": rank,
            "rerank_rank": min(ranks) if ranks else None,
            "n_docs": len(docs), "chunks": len(merged)}  # fmt: skip


def main() -> int:
    s = get_settings()
    qs = load_fb_dev_questions(s)
    catalog = DocCatalog.from_settings(s)
    by_name = {d.doc_name: d for d in catalog.docs}
    facts = {f["id"]: f for f in json.loads((HERE / "study_facts.json").read_text())}
    base = Searcher(QdrantClient(url=s.qdrant_url, timeout=s.qdrant_timeout_s),
                    s.qdrant_collection, BgeEmbedder(s.embedding_model,
                                                     s.embedding_query_prefix))  # fmt: skip
    rr = CrossEncoderReranker(s.reranker_model, max_length=s.reranker_max_length,
                              batch_size=s.reranker_batch_size)  # fmt: skip
    searcher = RerankingSearcher(base, rr, s.reranker_candidates)

    results: dict[str, dict[str, Any]] = {}
    for q in qs:
        gold_docs = sorted({e.doc_name for e in q.evidence})
        sel_docs: set[str] = set()
        for name in gold_docs:
            d = by_name[name]
            sel = catalog.select([d.company], [d.fiscal_year])
            sel_docs.update(sel.doc_names or [])
        row = {"doc": run_one(q, gold_docs, searcher, s.table_parts_max_extra),
               "company_year": run_one(q, sorted(sel_docs), searcher,
                                       s.table_parts_max_extra)}  # fmt: skip
        results[q.id] = row
        print(q.id, {k: (v["page"], v["rank"]) for k, v in row.items()}, flush=True)

    ids = [q.id for q in qs]
    n = len(ids)

    def count(f: str, key: str, sel: list[str]) -> str:
        return f"{sum(bool(results[i][f][key]) for i in sel)}/{len(sel)}"

    lines = ["# FB-dev free search test (Q112 step 3)", "",
             f"Reranker `{s.reranker_model}` on, {s.reranker_candidates} candidates → top "
             f"{TOP_K}, + split-table parts. One search with the question text. No LLM call.", "",
             "| Filter | Gold page in chunks | All gold pages | Gold page in top 100 (ceiling) |",
             "|---|---|---|---|"]  # fmt: skip
    for f in FILTERS:
        lines.append(f"| {f} | {count(f, 'page', ids)} | {count(f, 'all', ids)} | "
                     f"{count(f, 'pool', ids)} |")  # fmt: skip
    lines += [
        "",
        "Best rank of a gold page in the full reranked list of 100 (no table parts):",
        "",
        "| Filter | top 5 | top 10 | top 20 | top 50 | top 100 |",
        "|---|---|---|---|---|---|",
    ]
    for f in FILTERS:
        rk = [results[i][f]["rerank_rank"] for i in ids]
        cells = [f"{sum(r is not None and r <= k for r in rk)}/{n}" for k in (5, 10, 20, 50, 100)]
        lines.append(f"| {f} | " + " | ".join(cells) + " |")
    nd = [results[i]["company_year"]["n_docs"] for i in ids]
    lines += [
        "",
        f"company_year filter: documents per question median {median(nd)}, "
        f"max {max(nd)}; more than 1 document for {sum(x > 1 for x in nd)}/{n}.",
        "",
    ]

    groups: dict[str, list[str]] = defaultdict(list)
    for i in ids:
        t = TAGS[i]
        f = facts[i]
        groups["all"].append(i)
        groups["2+ gold pages" if f["n_pages"] > 1 else "1 gold page"].append(i)
        has_table = any(p.get("table_chunks", 0) > 0 for p in f["pages"])
        groups["table on gold page" if has_table else "text only"].append(i)
        if t[3]:
            groups["analyst words"].append(i)
        if t[4]:
            groups["quarter / date"].append(i)
        groups[f"type {q_type(i, qs)}"].append(i)
    lines += [
        "## By group (page found / group size)",
        "",
        "| Group | doc | company_year | all pages (company_year) |",
        "|---|---|---|---|",
    ]
    for g, sel in groups.items():
        lines.append(f"| {g} | {count('doc', 'page', sel)} | "
                     f"{count('company_year', 'page', sel)} | "
                     f"{count('company_year', 'all', sel)} |")  # fmt: skip

    lines += ["", "## Misses (company_year filter: gold page not in the chunks)", "",
              "| ID | doc filter | in top 100 (doc) | docs in filter | 2+ pages | risk tag |",
              "|---|---|---|---|---|---|"]  # fmt: skip
    for i in ids:
        r = results[i]
        if not r["company_year"]["all"]:
            lines.append(f"| {i} | {'found' if r['doc']['page'] else 'miss'}"
                         f"{'' if r['doc']['all'] else ' (not all)'} | "
                         f"{'yes' if r['doc']['pool'] else 'no'} | "
                         f"{r['company_year']['n_docs']} | {facts[i]['n_pages'] > 1} | "
                         f"{TAGS[i][6]} |")  # fmt: skip
    (HERE / f"search_test{SUFFIX}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    (HERE / f"search_test{SUFFIX}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    print("\n".join(lines))
    return 0


def q_type(qid: str, qs: list[Any]) -> str:
    return next(str(q.category) for q in qs if q.id == qid)


if __name__ == "__main__":
    sys.exit(main())
