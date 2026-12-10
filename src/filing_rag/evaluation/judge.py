"""LLM judge for FB-dev runs (Q112 step 4, Q115). No gold value → the judge marks the answer.

The judge compares the system's final answer with the FinanceBench gold answer (and the
gold justification). It never sees the chunks, so it marks the answer, not the search.
Verdicts:
- correct: the key facts and numbers of the gold are in the answer (rounding and units may
  differ; extra correct detail is fine);
- partial: some key facts are right, but a required part is missing or wrong (counts as not
  correct; kept for the failure study);
- incorrect: the key fact or number is wrong, or the answer contradicts the gold;
- refused: the answer says it could not find or answer it.

Final mark per question: the code number match when the question has a gold value, otherwise
the judge. The judge also marks the code-marked questions, so the two can be compared (a free
first check of the judge).

The judge is a separate command on a finished run folder, so it can run again alone:
  uv run python -m filing_rag.evaluation.judge --run experiments/m3/fb_dev/runs/<folder>
It writes judge.jsonl (checkpoint, one line per judged row) and judge.md into the folder.
Real model calls need --allow-paid. Q125: the judge is OpenAI (`judge_provider`, run with
`--group eval`); FILING_RAG_JUDGE_PROVIDER=anthropic gives the Claude judge (API, or the
dev-only CLI with FILING_RAG_LLM_BACKEND=cli).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from filing_rag.llm.client import LLM

VERDICTS = ("correct", "partial", "incorrect", "refused")
JUDGE_FILE = "judge.jsonl"
JUDGE_REPORT = "judge.md"

SYSTEM = (
    "You grade answers of a question-answering system about company financial filings against "
    "a reference answer written by a financial analyst. You return JSON only."
)

RULES = """Compare the system answer with the reference answer and give a verdict:
- "correct": the system answer gives the key facts and numbers of the reference answer. Small
  rounding differences, a different unit or scale for the same amount (for example $1.5 billion
  vs $1,500 million), and extra correct detail are fine. For a yes/no question the yes/no must
  match and the main reason must agree. If the reference says a metric is not relevant, not
  reported or zero, the system answer must say the same.
- "partial": some key facts are right, but a required part is missing or wrong (for example one
  of two requested numbers).
- "incorrect": the key fact or number is wrong, or the answer contradicts the reference.
- "refused": the system answer says it could not find or could not answer the question.
Judge only the content against the reference. Do not use your own knowledge of the company.
reason: one short sentence that names the deciding fact."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Verdict:
    verdict: str
    reason: str


def build_user(question: str, gold: str, justification: str | None, answer: str) -> str:
    parts = [RULES, f"Question: {question}", f"Reference answer: {gold}"]
    if justification:
        parts.append(f"Reference justification: {justification}")
    parts.append(f"System answer: {answer or '(no answer)'}")
    return "\n\n".join(parts)


def parse_verdict(text: str) -> Verdict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"judge reply is not JSON: {text[:200]!r}") from exc
    verdict = str(data.get("verdict", ""))
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    return Verdict(verdict, str(data.get("reason", "")))


def answer_text(row: dict[str, Any]) -> str:
    ans = row.get("answer") or {}
    if row.get("reply"):  # a stop route (unclear, not covered, ...) has a reply, no answer
        return str(row["reply"])
    return str(ans.get("answer") or "")


def justification(row: dict[str, Any]) -> str | None:
    """FB-dev rows keep the gold justification in the question notes (fb_dev.to_dev_question)."""
    notes = str(row.get("notes") or "")
    marker = "justification: "
    return notes.split(marker, 1)[1] if marker in notes else None


def judge_row(llm: LLM, row: dict[str, Any], max_tokens: int,
              notes: str | None = None) -> dict[str, Any]:  # fmt: skip
    user = build_user(str(row["question"]), str(row.get("gold_answer") or ""),
                      notes, answer_text(row))  # fmt: skip
    res = llm.complete_json(SYSTEM, user, SCHEMA, max_tokens)
    if res.stop_reason == "max_tokens":
        raise ValueError("judge reply cut off at max_tokens")
    v = parse_verdict(res.text)
    return {"id": row["id"], "verdict": v.verdict, "reason": v.reason, "model": res.model,
            "cost_usd": round(res.cost_usd, 6), "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens, "latency_s": round(res.latency_s, 2)}  # fmt: skip


def judge_totals(judged: dict[str, dict[str, Any]]) -> str:
    """One line: judge models, cost, tokens and time over the judged rows (Q125)."""
    rows = list(judged.values())
    models = ", ".join(sorted({str(j.get("model")) for j in rows})) or "-"
    cost = sum(float(j.get("cost_usd") or 0) for j in rows)
    tin = sum(int(j.get("input_tokens") or 0) for j in rows)
    tout = sum(int(j.get("output_tokens") or 0) for j in rows)
    secs = sum(float(j.get("latency_s") or 0) for j in rows)
    return (f"Judge: {models}; {len(rows)} rows, cost ${cost:.4f}, tokens {tin} in / {tout} "
            f"out, time {secs:.0f} s.")  # fmt: skip


def final_mark(row: dict[str, Any], judged: dict[str, Any] | None) -> str:
    """correct / not_correct / unjudged. Code mark when the row has a gold value."""
    if row.get("gold_value") is not None:
        return "correct" if row.get("mark") == "correct" else "not_correct"
    if judged is None:
        return "unjudged"
    return "correct" if judged["verdict"] == "correct" else "not_correct"


def load_judged(folder: Path) -> dict[str, dict[str, Any]]:
    path = folder / JUDGE_FILE
    out: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                j = json.loads(line)
                out[j["id"]] = j
    return out


def report(rows: list[dict[str, Any]], judged: dict[str, dict[str, Any]],
           reasoning: dict[str, str] | None = None) -> str:  # fmt: skip
    """Scores by category, judge vs code on code-marked rows, verdict counts. IDs and labels
    only (the folder is gitignored, but the report keeps no FinanceBench text anyway)."""
    n = len(rows)
    marks = {r["id"]: final_mark(r, judged.get(r["id"])) for r in rows}
    correct = sum(m == "correct" for m in marks.values())
    lines = ["# FB-dev judged score", "",
             f"**Correct: {correct}/{n}** (code number match when a gold value exists, else the "
             "judge). Unjudged: " + str(sum(m == "unjudged" for m in marks.values())), "",
             "| Category | Correct |", "|---|---|"]  # fmt: skip
    cats: dict[str, list[str]] = {}
    for r in rows:
        cats.setdefault(str(r.get("category")), []).append(r["id"])
    for c, ids in sorted(cats.items()):
        lines.append(f"| {c} | {sum(marks[i] == 'correct' for i in ids)}/{len(ids)} |")
    if reasoning:  # Q119: also by FinanceBench question reasoning
        lines += ["", "| Reasoning | Correct |", "|---|---|"]
        groups: dict[str, list[str]] = {}
        for r in rows:
            groups.setdefault(reasoning.get(r["id"], "unlabelled"), []).append(r["id"])
        for g, ids in sorted(groups.items()):
            lines.append(f"| {g} | {sum(marks[i] == 'correct' for i in ids)}/{len(ids)} |")
    coded = [r for r in rows if r.get("gold_value") is not None and r["id"] in judged]
    agree = sum((judged[r["id"]]["verdict"] == "correct") == (r.get("mark") == "correct")
                for r in coded)  # fmt: skip
    counts = Counter(j["verdict"] for j in judged.values())
    lines += ["", judge_totals(judged),
              "", f"Judge vs code number match (code-marked rows): agree {agree}/{len(coded)}.",
              "", "Verdicts (all judged rows): " + ", ".join(f"{k} {v}" for k, v in counts.items()),
              "", "| ID | Final | Code mark | Judge | Judge reason |",
              "|---|---|---|---|---|"]  # fmt: skip
    for r in rows:
        j = judged.get(r["id"])
        lines.append(f"| {r['id']} | {marks[r['id']]} | {r.get('mark')} | "
                     f"{j['verdict'] if j else '-'} | {(j or {}).get('reason', '')} |")  # fmt: skip
    return "\n".join(lines) + "\n"


def judge_label(s: Any) -> str:
    if s.judge_provider == "openai":
        return f"openai {s.judge_model}"
    return f"anthropic {s.judge_anthropic_model} on {s.llm_backend}"


def main(argv: list[str] | None = None) -> int:
    from filing_rag.config import get_settings
    from filing_rag.evaluation.fb_dev import fb_rows, questions_from_rows, reasoning_by_id
    from filing_rag.llm.factory import make_llm

    ap = argparse.ArgumentParser(prog="filing_rag.evaluation.judge")
    ap.add_argument("--run", type=Path, required=True, help="a finished run folder")
    ap.add_argument("--allow-paid", action="store_true", help="make real model calls")
    args = ap.parse_args(argv)
    s = get_settings()
    data = json.loads((args.run / "results.json").read_text(encoding="utf-8"))
    rows = data["questions"]
    dev_set = str(data.get("meta", {}).get("dev_set", "fb"))
    src = fb_rows(s, dev_set, f"judge {args.run.name}")
    notes = {q.id: justification({"notes": q.notes}) for q in questions_from_rows(src)}
    groups = reasoning_by_id(s, src)
    judged = load_judged(args.run)
    todo = [r for r in rows if r["id"] not in judged]
    print(f"{len(judged)} rows already judged, {len(todo)} to judge; judge {judge_label(s)}")
    if not args.allow_paid:
        print("DRY RUN - no model call. Add --allow-paid to judge "
              f"(judge {judge_label(s)}).")  # fmt: skip
        if judged:  # rebuild the report from the saved verdicts (free)
            (args.run / JUDGE_REPORT).write_text(report(rows, judged, groups),
                                                 encoding="utf-8")  # fmt: skip
            print(f"report rebuilt: {args.run / JUDGE_REPORT}")
        return 0
    llm = make_llm(s, allow_paid=True, role="judge")
    for r in todo:
        try:
            j = judge_row(llm, r, s.judge_max_tokens, notes.get(r["id"]))
        except Exception as exc:  # noqa: BLE001 - stop cleanly; run again to continue
            print(f"STOPPED at {r['id']}: {type(exc).__name__}: {exc}. Run again to continue.")
            break
        with (args.run / JUDGE_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(j) + "\n")
        judged[j["id"]] = j
        print(r["id"], j["verdict"], flush=True)
    md = report(rows, judged, groups)
    (args.run / JUDGE_REPORT).write_text(md, encoding="utf-8")
    print(f"report: {args.run / JUDGE_REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
