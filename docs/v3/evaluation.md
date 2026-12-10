# Spec — Evaluation

**Status:** design approved (grilling 2026-11-04 → 2026-11-19). Not built.
**Milestones:** M0 (lock the 150, start dev set), M1 (search test + baseline + runner; the label-depth comparison of Q99 is dropped, `section` is final, Q101), M3 (locked run 1), M5 (quality gate), M6 (locked run 2).
**Sources:** `docs/V3_GRILLING_LOG.md` Q4–Q13, Q21, Q37, Q57, Q70, Q71, Q78.

## 1. Purpose

Measure V3 honestly: against a human-written benchmark, against a baseline, with failures tagged by cause.

## 2. Eval sets

| Set | Contents | Use | Ref |
|---|---|---|---|
| **Locked benchmark** | All 150 open-source FinanceBench questions. **Q112 (2026-11-26):** split by code into **50 dev (FB-dev)** + **100 closed** | FB-dev 50: open, used like the dev set (study failures, fix causes, Q100 rule). Closed 100: only at the final runs; never read; the reported score | Q4, Q7, Q112 |
| **Held-out behaviour subset** | A small part of the dev behaviour questions (refuse, unclear, unrelated, advice, hidden instructions), unseen until M6 | Only at M6 | Q8 |
| **Dev set** | Claude drafts questions + answers from the corpus; the user checks and confirms each one. Includes refusing, unclear, unrelated, advice, injection, multi-turn and company-comparison questions | Every day while building | Q5, Q7, Q16, Q43, Q45, Q64 |

Dev set size and categories: decided at build time. Q6.

**No-leakage rule:** no tool, setting or prompt is chosen using the **closed 100** questions or their evidence pages. Q21, changed by Q112: the FB-dev 50 may be read and used for tuning.

**Split rule (Q112):** before the split, code reads **only the label fields** of the 150 (question type, question reasoning, doc type, sector, period, company, number of evidence pages); it never returns or prints the question, answer, justification or evidence text. Code picks 50 with a fixed seed: proportional per question type (largest remainder), and inside each type a systematic pick over the questions sorted by the other labels, so the 50 have the same mix. The split is saved once (`eval/locked_split.json`, with the label counts of both parts) and never redone. Every read of the file is on the open register. FB-dev in the runners: `--dev-set fb` (`evaluation/fb_dev.py` builds dev questions on the fly; category = FinanceBench question type; viewer page = `evidence_page_num` + 1, because FinanceBench pages are **0-based**, checked on all 62 FB-dev evidence pages; metrics answers that are one number get `gold_value`/`gold_unit` for code marking, 17 of 50; the other 33 need the judge). After the split: the 50 FB-dev rows are copied once to `data/fb_dev/fb_dev_50.jsonl` (`write_fb_dev`; dev work reads only this file, `load_fb_dev`), and the file of the 150 is moved **out of the project** (`E:/RAG_locked_vault/`). The final runs set `FILING_RAG_LOCKED_VAULT_DIR`; without it `open_locked` fails with a clear error. The 150 are public on GitHub, so the move guards against accidents, not against intent. Flag: labels balance only the label categories; finer groups (lookup vs calculation) are known only inside the 50.

## 3. Baseline

- **Plain RAG only:** split, search, one LLM answer. No router, no planner, no checks. Same documents and same answering model as V3. Q9.
- **Built (M1, Q102):** top 5 chunks, no company filter, one Claude Sonnet 5.5 call (thinking off: `between_tools`). The answer is **JSON** (`found`, `answer`, `value`, `unit`, `sources`), format enforced by the API and checked by code; one retry on a broken reply. Flag for the README: a classic plain-RAG baseline answers in free text.
- **Cost controls:** without `--allow-paid` the runner only builds the prompts and prints tokens + cost; `--limit N` for a small test; a run stops above `baseline_max_cost_usd` ($2). Each run writes a new folder `experiments/m1/baseline/<time>/` (never overwrites).
- **Search test (free, M1d):** Hit@1/5/10 and MRR@10 of the evidence page, company filter on/off (`filing_rag.evaluation.retrieval`). Results: `experiments/m1d/RESULTS_search.md`.
- Published reference points (FinanceBench paper, shared store): GPT-4-Turbo vector RAG ≈ 50%; long-context ≈ 79%. Cite these in the README. The "why not long context?" question has no measured answer in V3 (known gap; optional small long-context run if time allows).

## 4. Marking

| What | How | Ref |
|---|---|---|
| Numbers | Code: the answer's `value` + `unit` vs the dev question's `gold_value` + `gold_unit` (Q103). Units converted (thousand / million / billion, %, basis points); ±1% relative, or (Q115) equal after rounding to the gold's decimals when the gold has decimals (FinanceBench golds are rounded hard, for example ROA 0.01); a decrease given as a positive number counts when the answer says "decrease". **Q116:** a percent matches a gold ratio (unit "ratio" or none) after ÷ 100, and a ratio matches a gold percent after × 100 (1.5% vs ROA 0.01); a negative amount matches a positive gold when the answer says it is an outflow / purchase / payment / capital expenditure (cash flow sign, fb_03029). Questions without `gold_value` (text answers, choices) are hand-marked | Q10, Q103 |
| Search and source (code) | Page seen: every evidence page is in the chunks given to the model. Source cited: the model's `sources` name every evidence page. Wrong code-marked answer → tag `search_miss` / `answer_error` / `broken_json` | Q11, Q103 |
| Text answers | LLM judge, fixed rubric: correct / partial / incorrect / refused (only correct counts). It reads the question, the gold answer + justification and the final answer, never the chunks. Separate command on a finished run folder (`evaluation/judge.py`, checkpoint `judge.jsonl`, report `judge.md`). Final mark: the code number match when a gold value exists, else the judge; the judge also marks the code-marked rows (judge-vs-code agreement). **Q115 change:** judge = `claude-sonnet-5-5` (was: an OpenAI model). Known risk: self-preference (Claude writer, Claude judge), small here because the judge compares with a gold answer; measured by the judge-trust check. **Q125 change:** judge = OpenAI `gpt-6.1-sol` (`judge_provider = openai`, Responses API, strict JSON schema, reasoning effort medium, $2 / $10 per 1M tokens; run with `--group eval`), so a different model family grades the Claude answers (no self-preference). `judge.jsonl` keeps model, tokens, time and cost per row; `judge.md` sums them. `FILING_RAG_JUDGE_PROVIDER=anthropic` gives the Claude judge back (API or dev CLI). Test 2026-12-02: 3 run-9 answers, verdicts = the Claude judge, $0.0044 (about $0.22 for 150) | Q10, Q37, Q115, Q125 |
| RAGAS metrics (Q119) | Offline only, on FB-dev and the closed 100 (not online, not CI). Library `ragas==0.4.4` (uv group `eval`), collections API. Four metrics per question, 0–1: **faithfulness** (answer statements supported by the extracts), **answer relevancy** (3 questions generated from the answer vs the real question, local bge embeddings), **context precision** (each extract judged useful for the gold answer; average precision by rank), **context recall** (gold answer statements supported by the extracts). Inputs: question, final answer text, the extract texts in rank order (runner saves `hits[].text`), FinanceBench gold answer. Judge `claude-haiku-5-5` on the API. **Q126 change:** judge = OpenAI `gpt-6-luna` (`ragas_provider = openai`, same price as Haiku), so the Claude credit stays for the system runs; `ragas_provider = anthropic` gives Haiku back. Separate command on a finished run folder (`evaluation/ragas_eval.py --run FOLDER --allow-paid`), checkpoint `ragas.jsonl`, report `ragas.md` with **Correct** (§4 above) + the 4 metrics per question and per run. A metric that fails or returns NaN = `null`, counted as a failure, never as 0 or 1. The system lines at the end of an answer (" Computed: ...", " Source: ...", the text-answer note) are removed before scoring (they are labels); calculator results are NOT added as context (user: that would change the standard metric), so calculated numbers count as unsupported. Cost guard: `baseline_max_cost_usd`. Estimate about $0.30 per 50 questions (not measured). Research: `docs/research/ragas_production.md` | Q119 |
| Judge trust | User hand-marks 30–50 answers; report judge-vs-human agreement (or Cohen's kappa). Low agreement → fix the rubric before trusting scores | Q10 |
| Citations | Code: quote exists, numbers match (`engine.md` 3.5) | Q30 |
| Refusals and questions back | Code checks the route | router.md |

**Dev-only model backend (Q115, temporary):** repeated FB-dev runs (find failures, fix, run again) can use the local `claude -p` on the user's Claude subscription (`FILING_RAG_LLM_BACKEND=cli`, `llm/cli.py`) instead of the paid API. Differences: no thinking type or max_tokens control (writer at `--effort low`), about 900 extra tokens per call, cost recorded as $0, slower (about 12 s per question). Dev scores are close to API scores, not equal. The API service and the final closed-100 runs always use the API; before the final runs, one FB-dev run on the API confirms the CLI scores. Runs write a checkpoint (`partial.jsonl`) after each question, stop cleanly on an error (usage limit, outage) and continue with `--resume FOLDER`.

## 5. Failure causes (hybrid tagging)

Each dev question also has an `answer_source` tag: `table` or `text`. Report the score per group. A clearly lower score for table questions means the table format (layout text, Q88) loses information → test Docling.


1. Code auto-tags **retrieval** (evidence page retrieved?) and **parsing** (gold number present in the parsed evidence page?).
2. An LLM reads the trace and suggests **planning / generation / reasoning**.
3. The user confirms or corrects each suggested tag. Q11.
4. **Fix the cause, not the question (Q100):** a fix must target the tagged cause (search, PDF reading, answer step) for a whole group of questions. No fix for one dev question only (for example, a prompt line about one company). A fix is kept only if the dev score improves overall; the locked set shows any over-tuning.

## 6. Repeat runs

Locked results (closed 100 after Q112): **3 runs**, report mean with a range. A comparison is a win only when the gap is larger than the noise. Q12.

## 7. Runs that cost money

| Run | When | Ref |
|---|---|---|
| Quality gate (~20 dev questions; fail if the score drops beyond a set margin vs the last accepted run) | Built; run **manually** for now | Q70 |
| Weekly dev eval (drift check) | Built; run **manually** for now | Q57, Q71 |
| Full dev eval, load test | On demand | — |
| Locked runs (3 × 150 + judge) | M3 and M6 only | Q12 |

**Rule:** every real-AI run is manual and shows its estimated cost first. Rough estimate for both locked runs: about $45–$135 (not measured).

## 8. Reproducibility

Each run records: code version, index version, model names, prompt versions. Prompts live in versioned files. One folder per run.

## 9. README numbers

Chosen at M7 from real results. Starting candidates: FinanceBench accuracy vs plain RAG; correct-refusal rate; citation-check pass rate. Q13, Q78.

## 10. Open at build time

Dev set size and categories; judge model; quality gate margin; dev question format.

## 11. Final results (2026-12-10)

Engine code `b4f140f` (tag `v3-locked`), Claude API (router Haiku 5.5, writer Sonnet 5.5), judge OpenAI `gpt-6.1-sol`, RAGAS OpenAI `gpt-6-luna`. Correct = code number match when a gold value exists, else the judge. One run each; the closed 100 were run once only (vault opened via `open_locked`, milestone M6).

| Metric | FB-dev 50 (open) | Closed 100 (final) |
|---|---|---|
| **Correct** | 38/50 (76%) | **66/100 (66%)** |
| Domain / metrics / novel | 12/17, 16/17, 10/16 | 20/33, 24/33, 22/34 |
| Faithfulness | 0.73 | 0.70 |
| Answer relevancy | 0.77 | 0.75 |
| Context precision | 0.48 | 0.44 |
| Context recall | 0.79 | 0.70 |
| Judge vs code agree | 17/17 | 31/33 |
| Cost (Claude + judge + RAGAS) | $1.67 | $3.10 |
| Time per question | 6.3 s | 5.5 s |

The headline number is the closed 100: 66%. The dev score is higher because the system was tuned on the dev 50. Faithfulness is not valid for calculation answers (Q119 validation). Details (private, with FinanceBench IDs): `experiments/m3/fb_dev/RESULTS_run_api1.md`, `experiments/m6/RESULTS_closed100.md`.
