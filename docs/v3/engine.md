# Spec — Answering engine

**Status:** design approved (grilling 2026-11-18 → 2026-11-19). Router + search built (M2); checked answers built (Q107, 2026-11-22); planner steps in the router call (Q109, 2026-11-23).
**Milestones:** M2 (simple questions), M3 (hard questions).
**Sources:** `docs/V3_GRILLING_LOG.md` Q15, Q16, Q24–Q32, Q35, Q36, Q64, Q65. ADR-0002, ADR-0003, ADR-0005.

## 1. Purpose

Answer a routed question from the filings. Every number is quoted and checked by code. All maths is done by code.

The engine is a **self-contained library**. It has no web or UI code, so it can be tested alone.

## 2. Flow

```
router output (with steps) → for each step: catalog → filtered search → merge chunks
              → answer writer (JSON, with calculations) → claims with source pages (code, no quote check since Q122) → answer / partial answer / refuse
```

## 3. Parts

### 3.1 Planner (plan first) — part of the router call (Q109)
- **No separate planner call.** The router JSON holds the plan: `steps`, each with `company`, `year` (or null for "latest") and `search` text (`router.md` §2.1). The calculation is not a step: the answer writer picks it and code computes it (§3.3).
- **Rule:** one step for each company + year pair the question names. The router does not guess what a filing contains (it reads no document), so "FY2021 vs FY2022" is always 2 steps, even when one 10-K holds both years.
- At most **4 steps**. More → route `unclear` with "Please ask about at most 4 company-year pairs." Steps are never dropped silently.
- **Q117 (2026-11-27): two statements in one company-year.** A step is keyed by (company, year, search text), not by (company, year): the router may give a second step for the same company + year when the answer needs a second statement (for example cost of sales from the income statement + inventory from the balance sheet). Code removes only exact duplicates (same pair and same search text). Limits: more than 4 **distinct company-year pairs** → `unclear` (as before); more than 4 steps in total → code keeps the first step of each pair, then the extra statement steps in order until 4, and logs `steps_dropped` (never silent). So a question never sends more than 4 × `engine_top_k` chunks. Measured need: FB-dev run 1 and run 2, 3 questions failed because the second statement was not found (fb_00711, fb_03856, fb_02119).
- Code runs the steps in order: catalog documents for the step (§3.2 rule), filtered search, top `engine_top_k` (10, Q114; was 5) per step, split-table parts per step. Then code merges the chunks (duplicates removed) and calls the writer once.
- Each step searches with its own `search` text (Q114; until Q114 one step used the `standalone_question`). An empty search text falls back to the `standalone_question`. The reranker scores against the same text. The writer still gets the `standalone_question`.
- **No plan revision.** A step that finds nothing gives a partial answer or a refusal through the final rule; it never guesses. A revision needs a second router call; add it only on measured need.
- The plan is made from the question alone, before any document is read (safety, see `safety.md`).
- Agent loop: only if plan-first fails for most cases. No comparison test up front. Q28, ADR-0002.
- **Test:** dev questions have `gold_steps` (company + year pairs); the router check compares the set of pairs, the document coverage and the gold page per step (`evaluation/router_check.py`).

### 3.2 Search
- Semantic search (embeddings) + metadata filters (company, doc type, period, section) from the router output. Shared store: V3 searches all chunks; nobody gives it the document. Q24.
- **Filter rule (Q104, replaces the boost in Q100):** company, year and doc type are **hard filters**, applied as one filter: `doc_name` is one of the documents chosen by code from the catalog (`router.md` §2.2: year Y, else Y+1; doc type only when the question names it, all types when that type has no document, Q110). No company named → no filter. Section is not filtered.
- **Fallback:** no document matches → the route is `not_covered` before any search (coverage check). If a covered search returns nothing useful, the answer says "could not find" (retrieval failure, not a correct refusal). Q25, Q33.
- **Built (2026-11-21):** `Searcher.search(..., doc_names=...)` (Qdrant `MatchAny` on the indexed `doc_name`); routed pipeline in `src/filing_rag/engine/routed.py`. Free test Hit@5 0.48 → 0.62 (`experiments/m2/RESULTS_router_search.md`).
- **Split tables (Q105):** a table above the token limit is stored as row groups with one `table_id`. When the search returns one part, code adds the other parts of the same table (nearest parts first, at most `table_parts_max_extra` = 3 extra chunks per question), so the answer step reads the whole table. No LLM call.
- **BM25 keyword search and a reranker:** added only when dev evals show the need, each with a before/after eval recorded. Q26, Q27.
- **Reranker (Q111, chosen over BM25 hybrid by the user):** measured need: Q110 router check, 13 of 50 questions have the gold documents but not the gold page in the top 5. Design: per step, the filtered search returns `reranker_candidates` chunks (test 20 / 50 / 100); a local cross-encoder (`BAAI/bge-reranker-v2-m3`, also tested: `bge-reranker-base`; fp16 on the GPU) scores each (question, chunk) pair; the best `top_k` go on (5 at Q111; 10 since Q114). The reranker reads the chunk `context` line (company, type, period, section path) + the chunk text (tables with title, unit and header). Split-table parts are added after the rerank, as before. No change to the router, the writer or the stored chunks. Code: `search/reranker.py` (`RerankingSearcher` wraps `Searcher`, same interface); setting `reranker_model` ("" = off). **Result and decision (2026-11-26):** free search test, gold page in chunks 36 → 43/50 with `bge-reranker-v2-m3` over 100 candidates (about 1.1 s per step on the RTX 3060); `bge-reranker-base` unstable. User decision: reranker **on by default** (v2-m3, 100), no more on/off tests; the off switch stays for a server without a GPU (`experiments/m3/RESULTS_reranker.md`). Production note: a GPU server or a hosted rerank API; CPU-only adds about 1–3 s per step.
- **Top 10 per step (Q114, 2026-11-26):** FB-dev free search test (gold document or company + year filter, question text, reranker on): the gold page is in the top 100 candidates for 48/50 but in the top 5 for only 29/50 → the ranking cut is the main loss. Top 10: gold page in chunks 29 → 40/50 (doc filter), 25 → 37/50 (company + year); all gold pages 21 → 35/50. Setting `engine_top_k = 10` (routed engine, API, router check); the frozen baseline keeps `baseline_top_k = 5`. Cost: about +6,000 writer input tokens per step (about +$0.02 per one-step question). Watch: a 4-step plan sends up to 40 chunks; a total chunk budget is an option if the writer gets slow or confused (`experiments/m3/fb_dev/search_test*.md`).

### 3.3 Calculator tool
- The LLM picks the formula and the cited inputs. Code does the arithmetic.
- Returns result + formula + inputs. Units handled explicitly (millions vs billions, %). Q29, ADR-0003.
- **Built in M2 (Q107), not M3:** without it, every calculate / compare question fails the number check. The calculations are part of the answer JSON (no extra LLM call). Ops: `add` (2+ inputs), `subtract` (a − b), `divide` (a / b, a ratio), `ratio_pct` (a / b × 100), `pct_change` ((b − a) / |a| × 100). Inputs are claim IDs or earlier calculation IDs. Code converts the scale (thousand / million / billion) and refuses inputs of different families (USD vs % vs count) and a division by zero. The planner (several searches) is the router steps (Q109, §3.1).
- **Q113 (2026-11-26, user design): fixed operations + fixed numbers.** Ops: `add` (2+), `subtract` (2), `multiply` (2+), `divide` (2), `ratio_pct` (2), `pct_change` (2: from, to). Each input is `{"ref": id, "const": null}` (a checked claim or an earlier calculation) or `{"ref": null, "const": number}` (a fixed number). The JSON schema fixes the ops and the input shape; code checks the input count per op (a wrong count = a failed calculation, not a failed answer). **Fixed-number guard:** a constant is accepted only when it is written in the question (for example 365 in a DPO formula) or is in the small list 1, 2, 3, 4, 12, 100; any other constant fails the calculation, so a filing number cannot skip the quote check. Units: `multiply` takes at most one input with a unit (the result keeps it); `divide` by a constant keeps the unit of the first input; amount / amount is a plain ratio (no unit). An average = `add`, then `divide` by the count. Measured need: FB-dev study (7–13 of 50 questions need an average, a multiply or a fixed number).
- **Q118 (2026-11-27, user: "divide num1 / num2, as long as it is not 0"): simple divide.** `divide` takes any two values; only a zero divisor fails. Code converts both to full units first (no scale word). Same family = a plain ratio (no unit); different families = "A per B" (USD / shares = "USD per share", shown as "$25 per share"). `add`, `subtract`, `ratio_pct`, `pct_change` still need the same family. Measured need: fb_02119 (book value per share) failed on "inputs of different kinds".
- **Q116 (2026-11-27, FB-dev run 1 failures):** new op `average` (2+ inputs, same rules as `add`, result = sum / count; fb_06741 broke a sum-then-divide chain). **Scale constants** 1,000 / 1,000,000 / 1,000,000,000 are also accepted, but only as the second input of `divide` or an input of `multiply` with one amount: the result is the same quantity in a new scale (381,603 USD thousand / 1,000 = 381.603 USD million; fb_07661). On a value without a unit or a % they fail the calculation.

- **Q129 (2026-12-11, user: "only absolute mandatory checks first"):** the calculator raises only when it cannot compute: unknown op, no inputs, a wrong input count, a division by zero, a change from zero. Mixed unit kinds, several inputs with a unit in `multiply` (computed in full units, no unit), only fixed numbers, and a fixed number not in the question or the small list (the Q113 guard) are **computed with a warning** (`warnings`, logged in the run row). A scale constant on a value without a unit is a plain divide / multiply.

### 3.4 Answer writer
- Structured JSON always. No free text from the LLM. Code validates the JSON, then renders text. Q31.
- **Schema (Q107):** `found`, `claims` (each: `id`, `label`, `extract` = the number of the extract in the prompt, `quote` = exact text copied from that extract, `value` as printed or null, `unit` with its scale, `period`), `calculations` (each: `id`, `op`, `inputs`, `label`, `unit`), `main` = the claim or calculation ID that answers the question (or null), `answer` = a short sentence that uses **placeholders** (`{c1}`, `{k1}`) and never writes a number itself.
- The model cites the extract number; code maps it to the chunk ID (fewer copy errors than long IDs).
- Answers show the period: code adds the company, document type and period end from the chunk metadata of the checked claims, not from the LLM. Q25.
- Broken JSON (invalid, missing field, cut off): retry once, then a clear error. Log every retry; track the structure-valid rate. Q32.

- **Prompt layout (Q127):** the **system prompt is fixed** (the same for every question, so it can be cached) and has 4 parts in this order: 1. goal (financial analyst, answer as the asker expects), 2. what to do (4 steps), 3. rules (reading the question: all reported segments incl. Corporate / Other, reported numbers before own calculations, both lines when two fit, FY = year the fiscal year ends, answer every part; formulas = `FORMULA_PRINCIPLES`; facts and quotes; calculations; the answer, 1–3 sentences), 4. one made-up example (Northwind, not from any eval set). The **user message** has only `<extracts>` (each `<extract id doc page context>`, `context` = the chunk's stored label), `<definitions>` (only when the router chose metrics) and `<question>`, last.

### 3.4b Metric definitions (Q123, semantic-layer pattern)
- The writer prompt always has 3 formula principles: (1) a formula or definition in the question wins; (2) say which definition was used; (3) with no definition given, use the standard analyst definition and name it.
- The router picks metric IDs from `router/metrics.json` (37 CFA-standard metrics, one default definition each; sources `docs/research/metric_catalog.md`). Code adds only the definitions of those metrics (0–3) to the writer prompt. No new LLM call. An unknown or missing metric blocks nothing.
- Reason: about 4–6 FB-dev failures used a non-standard formula. The definitions come from the source, not from the failed questions (Q100); the closed 100 is the overfitting test.

### 3.5 Claim + quote check (code) — DELETED in Q122
- **Q122 (2026-11-30, user): the quote check is deleted** (`engine/checks.py` removed). Each claim is used as the writer gives it; its extract number gives the source page (no page when out of range). Measured reason (Q121 run 6): the check failed 3 claims, all 3 numbers correct; in all dev runs it never caught a proven wrong number, and it cost good answers (run 1: about 10, run 5: 2). The rules below are history.
- Quote must exist in the cited extract. Allowed differences: whitespace (aligned table columns), case, curly quotes, dashes, non-breaking spaces. A quote needs at least 3 words, one with letters (a bare number proves nothing).
- The claim value must appear in the quote as printed ("1,788", "(1,788)" for a negative, decimals, "1.8 billion").
- A calculation passes only when all its inputs passed and the calculator accepts it.
- Failed claims are removed, with the reason logged (`bad_extract`, `quote_not_found`, `quote_too_short`, `value_not_in_quote`, `calc_error`). No retry for a failed check (minimum LLM calls). Q30, ADR-0003.
- **Q116 (2026-11-27):** three cases where a correct claim failed: (1) a table row labelled by a year ("2024 1,097 862", a payment schedule) passes the length rule when the quote starts with a year; (2) the PDF text splits a number with one space ("2 0.1", "4 ,814"): the value also matches the quote with such single spaces removed; (3) a whole number from 1 to 20 also matches its word ("eight years"). The quote must still be in the extract.

### 3.6 Final rule (code)
- Every step found a checked fact → answer.
- Some steps failed → partial answer that says exactly what was not found.
- Nothing passed → refuse with the reason ("could not find").
- **Rules (Q107):** `found` false or no claim passed → refuse. The `main` item passed and every placeholder in the sentence passed → answer, with the sentence filled by code. The sentence is used only when it has no digits outside placeholders (years and dates allowed); otherwise code writes a plain sentence from the checked items. The `main` item failed, or a used item failed → partial: the checked items + "could not check: <label>". No number reaches the user unless it passed the check or came from the calculator.
- **Q116 (2026-11-27, FB-dev run 1: 10 of 25 failures were good answers removed by the checks):**
  - **Text answer** (new status `text`): `found` true, no claims and no calculations, and a sentence with no placeholders that passes the sentence check → the sentence is the answer, with the note "(Not checked against a filing quote.)". For answers such as "gross margin is not relevant for a bank", "no acquisitions", "not reported, so 0". The writer prompt says that `found` is true when the answer is that something is absent or does not apply. Risk: the sentence has no quote check; it can hold no number except the ones below.
  - **Sentence check:** digits outside placeholders are allowed when they are (a) a number printed in a passed claim quote ("1.500% Notes due 2026"), (b) part of a company name of the extracts ("3M"), or (c) a standalone 0 or 0%. Years, dates, quarters and form names stay allowed.
- **Q120 (2026-11-29, user): the unchecked-number rule is OFF (measurement).** One unchecked number replaced the whole sentence with a short code line, and that lost good answers (fb_00685 "Yes, fairly stable", fb_01930 "about 0%"). Now the sentence is used even with numbers outside placeholders (`SENTENCE_NUMBER_CHECK = False` in `final.py`); the numbers are logged per answer (`unchecked_numbers`, run rows). The unit-next-to-placeholder rule stays (format, not a check). Run 4 measured from the saved replies: 6/50 sentences had own numbers, all from the question or the extracts (20% threshold, 53%, $2,658 million, 3%), one an own subtraction (0.4 points); none invented. Decide on a rule after more runs.
- **Q121 (2026-11-29, user): the quote check is OFF (measurement).** A failed quote check (`bad_extract`, `quote_too_short`, `quote_not_found`, `value_not_in_quote`) no longer blocks: it is logged in `Item.unverified` and the claim is used. Reason: in the dev runs it threw away good facts (run 5: 2 of 115 claims, both correct numbers) and never caught a proven invented number. The source page link stays. Decide on deletion after the measurement run. **Run 6 result + Q122:** 3 logged failures, all correct numbers → the quote check and the sentence number check are deleted (`QUOTE_CHECK`, `SENTENCE_NUMBER_CHECK` removed). Numbers in the sentence are still logged (`unchecked_numbers`). Still blocking: `found = false`, calculator guards, unit next to a placeholder.
- **Q128 (2026-12-11):** a unit, scale or currency sign next to a placeholder ("{c1} million", "${c1}") is **removed by code and the sentence is kept** (before: the sentence was dropped; with the Q127 prompt 2 of 3 sentences were dropped). A text claim (value null) in a placeholder shows its quote (before: a crash). The prompt lists 6 answer shapes (not found, one number, calculation, text only, absent, numbers + judgement).
- **Q129 (2026-12-11, user): only 5 checks block an answer after the writer call.** 1. valid, complete JSON (not cut off, not refused, matches the schema); 2. unique claim / calculation IDs; 3. `found = false` → refuse; 4. a calculation that cannot run (missing or failed reference, unknown op, wrong input count, division by zero); 5. a placeholder that cannot be filled. Checks 1–2 retry the writer once. Status: `refused` (check 3, or nothing usable), `partial` (the `main` item failed or the sentence cannot be filled; the sentence is still used when it can be filled), else `answer` / `text`. **Removed as blocking (now warnings):** the Q113 fixed-number guard, unit-kind checks, multiply with two units, all-fixed inputs, "an unused failed calculation lowers the answer to partial", "a failed step drops the whole sentence". New blocking checks are added only on a measured failure.
- The plain-RAG baseline keeps its old answer format (frozen for the comparison).

## 4. Multi-turn chat
- The engine receives the stand-alone question (rewritten from the follow-up) plus the chat history. Q64.
- Where the rewrite happens: build time, minimum-LLM-calls rule. Q65.

## 5. Models

| Job | Model | Ref |
|---|---|---|
| Planner (steps) | Part of the router call: Claude Haiku 5.5. A stronger model only on measured need | Q109 |
| Fact reading, answer writer | Claude Sonnet 5.5 (for now; re-tune by cost-vs-accuracy test) | Q36 |
| Backup when Claude is down | An OpenAI model (build time) | Q53 |

One swappable model layer: a model change is a config change. Q35, ADR-0005.

## 6. Scope notes
- Question types: find a number, calculate, explain why, compare years. Compare companies: kept, **low priority**, dev-tested only. Q16.
- Conflict flagging: **not in v1**. Add it only if real conflicts are found in the data (M8). Q15.

## 7. Tests
- Unit: calculator, JSON validator, final rule, plan step runner (fake LLM).
- Router check (paid, router calls only): route, steps vs `gold_steps`, document coverage, gold page per step.
- Integration: fake LLM with recorded replies + a real local store.
- Dev evals: accuracy per question type, claim-check failure rate, structure-valid rate.

## 8. Open at build time
Prompts; JSON schemas per question type; length limits per type; search settings (top-k, filters); follow-up rewrite location.
