"""RAGAS metrics on a finished run folder (evaluation.md §4, Q119). Offline only.

Four metrics per question, each 0-1, from the RAGAS library (`ragas==0.4.4`, collections API):
- faithfulness: the answer's statements that the extracts support / all its statements;
- answer_relevancy: questions generated from the answer vs the real question (embeddings);
- context_precision: each extract judged useful for the gold answer; average precision by rank;
- context_recall: the gold answer's statements that the extracts support / all of them.
The fifth metric, Correct, comes from the code number match or the judge (`judge.py`).

Inputs per row: the question, the final answer text, the extract texts in the order the writer
saw them (`hits[].text`, saved by the runner since Q119) and the FinanceBench gold answer.
A metric that raises or returns NaN is stored as null and counted as a failure (never 0 or 1).
A row without extract text (a stop route, or a run made before Q119) is skipped.

  uv run --group eval --group embed python -m filing_rag.evaluation.ragas_eval --run FOLDER

Writes ragas.jsonl (checkpoint, one line per row) and ragas.md into the folder. Real model
calls need --allow-paid. Q126: the judge model runs on OpenAI (`ragas_provider`, default
`gpt-6-luna`) or on the Anthropic API; the CLI backend is not used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from filing_rag.engine.final import TEXT_NOTE
from filing_rag.evaluation.judge import answer_text, final_mark, load_judged

if TYPE_CHECKING:
    from filing_rag.config import Settings

METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
SHORT = {"faithfulness": "Faith", "answer_relevancy": "Relev", "context_precision": "C.prec",
         "context_recall": "C.rec"}  # fmt: skip
RAGAS_FILE = "ragas.jsonl"
RAGAS_REPORT = "ragas.md"
# Dry-run estimate per question (research note §5.4, not measured): ~13 calls.
EST_IN_TOKENS = 42_000
EST_OUT_TOKENS = 3_000


@dataclass(frozen=True)
class Sample:
    id: str
    question: str
    response: str
    contexts: list[str]
    reference: str


def answer_body(text: str) -> str:
    """The answer without the lines the system adds at the end (`final.py`): the note of a text
    answer, " Computed: ..." and " Source: ...". They are labels, not answer statements, and
    RAGAS faithfulness would count them as unsupported."""
    body = text.replace(TEXT_NOTE, "")
    cuts = [i for i in (body.find(" Computed: "), body.rfind(" Source: ")) if i > 0]
    if cuts:
        body = body[: min(cuts)]
    return body.strip()


def sample_from_row(row: dict[str, Any]) -> Sample | None:
    """None when the row has no extract text or no answer text (nothing to score)."""
    contexts = [str(h["text"]) for h in row.get("hits") or [] if h.get("text")]
    response = answer_body(answer_text(row))
    if not contexts or not response or row.get("reply"):
        return None
    return Sample(id=str(row["id"]), question=str(row["question"]), response=response,
                  contexts=contexts, reference=str(row.get("gold_answer") or ""))  # fmt: skip


def clean(value: Any) -> float | None:
    """A metric value as a float in 0-1, or None for NaN, inf or a value that is not a number."""
    raw = getattr(value, "value", value)  # RAGAS MetricResult keeps the number in .value
    try:
        x = float(raw)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


MetricFn = Callable[[Sample], Awaitable[Any]]


async def score_sample(
    metrics: dict[str, MetricFn], s: Sample
) -> tuple[dict[str, float | None], dict[str, str]]:
    """All metrics of one sample at the same time. Returns (scores, errors per metric)."""
    names = list(metrics)
    results = await asyncio.gather(*(metrics[n](s) for n in names), return_exceptions=True)
    scores: dict[str, float | None] = {}
    errors: dict[str, str] = {}
    for name, res in zip(names, results, strict=True):
        if isinstance(res, BaseException):
            scores[name] = None
            errors[name] = f"{type(res).__name__}: {str(res)[:200]}"
            continue
        scores[name] = clean(res)
        if scores[name] is None:
            errors[name] = f"not a number: {str(getattr(res, 'value', res))[:100]}"
    return scores, errors


class Scorer(Protocol):
    metrics: dict[str, MetricFn]

    @property
    def cost_usd(self) -> float: ...


class CostMeter:
    def __init__(self, price_in: float, price_out: float) -> None:
        self.price_in, self.price_out = price_in, price_out
        self.input_tokens = self.output_tokens = 0

    def add(self, usage: Any) -> None:
        if usage is None:
            return
        # Anthropic: input/output_tokens; OpenAI chat completions: prompt/completion_tokens
        tin = getattr(usage, "input_tokens", None) or getattr(usage, "prompt_tokens", 0)
        tout = getattr(usage, "output_tokens", None) or getattr(usage, "completion_tokens", 0)
        self.input_tokens += int(tin or 0)
        self.output_tokens += int(tout or 0)

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * self.price_in + self.output_tokens * self.price_out) / 1e6


def ragas_client(s: Settings) -> tuple[Any, Any, str]:
    """(async client, the object whose `create` is the model call, model ID) per provider."""
    if s.ragas_provider == "openai":
        if s.openai_api_key is None:
            raise RuntimeError("OPENAI_API_KEY is not set")
        from openai import AsyncOpenAI

        oc = AsyncOpenAI(api_key=s.openai_api_key.get_secret_value())
        return oc, oc.chat.completions, s.ragas_model
    if s.anthropic_api_key is None:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    from anthropic import AsyncAnthropic

    ac = AsyncAnthropic(api_key=s.anthropic_api_key.get_secret_value())
    return ac, ac.messages, s.ragas_anthropic_model


class RagasScorer:
    """The four RAGAS metrics with an LLM judge (Q126: OpenAI by default, or Claude on the
    API) and the local bge embeddings."""

    def __init__(self, s: Settings) -> None:
        from ragas.embeddings import HuggingFaceEmbeddings
        from ragas.llms import llm_factory
        from ragas.metrics.collections import (
            AnswerRelevancy,
            ContextPrecisionWithReference,
            ContextRecall,
            Faithfulness,
        )

        self.meter = CostMeter(s.ragas_price_in_per_mtok, s.ragas_price_out_per_mtok)
        client, api, model = ragas_client(s)
        create = api.create
        meter = self.meter

        async def counted(*args: Any, **kwargs: Any) -> Any:  # count tokens of every call
            resp = await create(*args, **kwargs)
            meter.add(getattr(resp, "usage", None))
            return resp

        api.create = counted
        llm = llm_factory(model, provider=s.ragas_provider, client=client,
                          max_tokens=s.ragas_max_tokens)  # fmt: skip
        emb = HuggingFaceEmbeddings(model=s.embedding_model)
        faith = Faithfulness(llm=llm)
        relev = AnswerRelevancy(llm=llm, embeddings=emb)
        prec = ContextPrecisionWithReference(llm=llm)
        rec = ContextRecall(llm=llm)

        async def f_faith(x: Sample) -> Any:
            return await faith.ascore(user_input=x.question, response=x.response,
                                      retrieved_contexts=x.contexts)  # fmt: skip

        async def f_relev(x: Sample) -> Any:
            return await relev.ascore(user_input=x.question, response=x.response)

        async def f_prec(x: Sample) -> Any:
            return await prec.ascore(user_input=x.question, reference=x.reference,
                                     retrieved_contexts=x.contexts)  # fmt: skip

        async def f_rec(x: Sample) -> Any:
            return await rec.ascore(user_input=x.question, retrieved_contexts=x.contexts,
                                    reference=x.reference)  # fmt: skip

        self.metrics: dict[str, MetricFn] = {
            "faithfulness": f_faith, "answer_relevancy": f_relev,
            "context_precision": f_prec, "context_recall": f_rec,
        }  # fmt: skip

    @property
    def cost_usd(self) -> float:
        return self.meter.cost_usd


def load_scored(folder: Path) -> dict[str, dict[str, Any]]:
    path = folder / RAGAS_FILE
    out: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                j = json.loads(line)
                out[j["id"]] = j
    return out


def _mean(vals: Sequence[float | None]) -> str:
    got = [v for v in vals if v is not None]
    return f"{sum(got) / len(got):.2f}" if got else "-"


def _cell(v: float | None) -> str:
    return "NaN" if v is None else f"{v:.2f}"


def report(rows: list[dict[str, Any]], scored: dict[str, dict[str, Any]],
           judged: dict[str, dict[str, Any]],
           reasoning: dict[str, str] | None = None) -> str:  # fmt: skip
    """Correct + the 4 metrics per run, per category, per reasoning group (when given) and per
    question. IDs and numbers only."""
    marks = {r["id"]: final_mark(r, judged.get(r["id"])) for r in rows}
    done = [r for r in rows if r["id"] in scored and not scored[r["id"]].get("skipped")]
    done_ids = {r["id"] for r in done}
    skipped = [r["id"] for r in rows if scored.get(r["id"], {}).get("skipped")]
    n = len(rows)
    correct = sum(m == "correct" for m in marks.values())
    unjudged = sum(m == "unjudged" for m in marks.values())
    lines = ["# RAGAS metrics", "",
             f"Rows: {n}; scored {len(done)}; skipped (no extracts) {len(skipped)}; "
             f"not yet scored {n - len(done) - len(skipped)}.", "",
             "| Metric | Run value | Failures (NaN or error) |", "|---|---|---|",
             f"| **Correct** | **{correct}/{n}** | unjudged {unjudged} |"]  # fmt: skip
    for m in METRICS:
        vals = [scored[r["id"]]["scores"].get(m) for r in done]
        lines.append(f"| {m} | {_mean(vals)} | {sum(v is None for v in vals)} |")
    by_cat = {r["id"]: str(r.get("category")) for r in rows}
    groupings = [("Category", by_cat)]
    if reasoning:  # Q119: also by FinanceBench question reasoning
        groupings.append(("Reasoning", {r["id"]: reasoning.get(r["id"], "unlabelled")
                                        for r in rows}))  # fmt: skip
    for title, key in groupings:
        lines += ["", f"| {title} | Correct | " + " | ".join(SHORT[m] for m in METRICS) + " |",
                  "|---|---|" + "---|" * len(METRICS)]  # fmt: skip
        groups: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            groups.setdefault(key[r["id"]], []).append(r)
        for c, rs in sorted(groups.items()):
            ok = sum(marks[r["id"]] == "correct" for r in rs)
            ds = [r for r in rs if r["id"] in done_ids]
            means = [_mean([scored[r["id"]]["scores"].get(m) for r in ds]) for m in METRICS]
            lines.append(f"| {c} | {ok}/{len(rs)} | " + " | ".join(means) + " |")
    cost = sum(float(j.get("cost_usd") or 0) for j in scored.values())
    lines += ["", f"RAGAS judge cost: ${cost:.4f}.", "",
              "| ID | Correct | " + " | ".join(SHORT[m] for m in METRICS) + " | Errors |",
              "|---|---|" + "---|" * len(METRICS) + "---|"]  # fmt: skip
    for r in rows:
        j = scored.get(r["id"])
        if j is None or j.get("skipped"):
            cells = ["skipped" if j else "-"] * len(METRICS)
            errs = ""
        else:
            cells = [_cell(j["scores"].get(m)) for m in METRICS]
            errs = "; ".join(f"{SHORT[k]}: {v[:60]}" for k, v in j.get("errors", {}).items())
        lines.append(f"| {r['id']} | {marks[r['id']]} | " + " | ".join(cells) + f" | {errs} |")
    return "\n".join(lines) + "\n"


async def run_rows(scorer: Scorer, rows: list[dict[str, Any]], folder: Path, max_cost: float,
             emit: Callable[[str], None] = print) -> dict[str, dict[str, Any]]:  # fmt: skip
    """Score the rows not yet in ragas.jsonl; one line per row at once. Stops at max_cost.
    Async: one event loop for the whole run (the API client is bound to its loop)."""
    scored = load_scored(folder)
    for r in rows:
        if r["id"] in scored:
            continue
        if scorer.cost_usd >= max_cost:
            emit(f"STOPPED: cost ${scorer.cost_usd:.4f} reached the limit ${max_cost:.2f}.")
            break
        s = sample_from_row(r)
        before = scorer.cost_usd
        if s is None:
            j: dict[str, Any] = {"id": r["id"], "skipped": True}
        else:
            scores, errors = await score_sample(scorer.metrics, s)
            cost = round(scorer.cost_usd - before, 6)
            j = {"id": r["id"], "scores": scores, "errors": errors,
                 "n_contexts": len(s.contexts), "cost_usd": cost}  # fmt: skip
        with (folder / RAGAS_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(j) + "\n")
        scored[r["id"]] = j
        shown = " ".join(f"{SHORT[m]}={_cell(j['scores'][m])}" for m in METRICS) if s else ""
        emit(f"{r['id']} {shown or 'skipped'}")
    return scored


def main(argv: list[str] | None = None) -> int:
    from filing_rag.config import get_settings
    from filing_rag.evaluation.fb_dev import fb_rows, reasoning_by_id

    ap = argparse.ArgumentParser(prog="filing_rag.evaluation.ragas_eval")
    ap.add_argument("--run", type=Path, required=True, help="a finished run folder")
    ap.add_argument("--ids", default="", help="comma-separated question IDs (default: all)")
    ap.add_argument("--allow-paid", action="store_true", help="make real model calls")
    args = ap.parse_args(argv)
    s = get_settings()
    data = json.loads((args.run / "results.json").read_text(encoding="utf-8"))
    rows = data["questions"]
    dev_set = str(data.get("meta", {}).get("dev_set", "fb"))
    groups = reasoning_by_id(s, fb_rows(s, dev_set, f"ragas {args.run.name}"))
    if args.ids:
        want = {i.strip() for i in args.ids.split(",") if i.strip()}
        rows = [r for r in rows if r["id"] in want]
    scored = load_scored(args.run)
    todo = [r for r in rows if r["id"] not in scored]
    to_score = [r for r in todo if sample_from_row(r) is not None]
    est = len(to_score) * (EST_IN_TOKENS * s.ragas_price_in_per_mtok
                           + EST_OUT_TOKENS * s.ragas_price_out_per_mtok) / 1e6  # fmt: skip
    judge = s.ragas_model if s.ragas_provider == "openai" else s.ragas_anthropic_model
    print(f"{len(scored)} rows already scored, {len(todo)} to do ({len(to_score)} with extracts); "
          f"estimate ${est:.2f} ({s.ragas_provider} {judge}, not measured)")  # fmt: skip
    if not args.allow_paid:
        print("DRY RUN - no model call. Add --allow-paid to score.")
        if scored:  # rebuild the report from the saved rows (free)
            md = report(rows, scored, load_judged(args.run), groups)
            (args.run / RAGAS_REPORT).write_text(md, encoding="utf-8")
            print(f"report rebuilt: {args.run / RAGAS_REPORT}")
        return 0
    scored = asyncio.run(run_rows(RagasScorer(s), rows, args.run, s.baseline_max_cost_usd))
    md = report(rows, scored, load_judged(args.run), groups)
    (args.run / RAGAS_REPORT).write_text(md, encoding="utf-8")
    print(f"report: {args.run / RAGAS_REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
