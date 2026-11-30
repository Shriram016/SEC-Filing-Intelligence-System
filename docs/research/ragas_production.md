# RAGAS in production: research notes for the FinanceBench RAG

Date of research: 2026-11-27. Author: research agent (Claude). Status: draft for the user.

**Version note.** PyPI lists `ragas` 0.4.4 as the latest release, uploaded 2026-11-14 ([PyPI JSON](https://pypi.org/pypi/ragas/json)). The "stable" docs pages show no version number. They describe the 0.4 "collections" API (`ragas.metrics.collections`, `llm_factory`, `MetricResult`) ([faithfulness doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/), [v0.3 to v0.4 migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)). The source-code facts below come from the `main` branch on 2026-11-27. The GitHub releases page now shows the repo as `vibrantlabsai/ragas` ([releases](https://github.com/explodinggradients/ragas/releases)).

Legend: **[V]** = verified in the cited primary source. **[NV]** = not verified; my estimate or inference.

---

## Summary

1. **[V]** Production use has three modes: offline runs on a test set, CI gates with thresholds, and online scoring of sampled live traces without a reference ([Langfuse evaluation overview](https://langfuse.com/docs/evaluation/overview), [RAGAS CI how-to](https://docs.ragas.io/en/latest/howtos/applications/add_to_ci/), [Langfuse RAGAS cookbook](https://langfuse.com/guides/cookbook/evaluation_of_rag_with_ragas)).
2. **[V]** Langfuse retired its Ragas-branded managed evaluator templates in August 2026. Running RAGAS through the Langfuse SDK is still supported ([Langfuse changelog](https://langfuse.com/changelog/2025-05-24-langfuse-evaluator-library)). For live traffic, use Langfuse's own LLM-as-a-judge rules (filters + sampling rate) or a batch job that pushes RAGAS scores with `create_score`.
3. **[V]** Most RAGAS metrics make few LLM calls. Exception: LLM context precision makes one call per retrieved chunk, and noise sensitivity makes 2K+3 calls for K chunks (source code, §2).
4. **[V]** Claude works through `llm_factory(model, provider="anthropic", client=...)`. Since 0.4.4, RAGAS sends no `temperature`/`top_p` to Anthropic unless set, and the default output mode is JSON mode ([releases](https://github.com/explodinggradients/ragas/releases), [`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py)).
5. **[V]** Known problems: run-to-run variance (maintainers call it "a known issue"), silent NaN scores when the judge JSON is cut or malformed, and many API breaks between 0.2, 0.3 and 0.4 ([issue #1125](https://github.com/explodinggradients/ragas/issues/1125), [issue #1150](https://github.com/vibrantlabsai/ragas/issues/1150), [migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).
6. **[V]** The RAGAS paper reports human agreement of 0.95 (faithfulness), 0.78 (answer relevance), 0.70 (context relevance) on WikiEval, with gpt-3.5-turbo-16k ([arXiv 2309.15217](https://arxiv.org/html/2309.15217)). It does not test finance tables.
7. **Recommendation [NV]:** Add only three things. (a) A free code metric for rank: average precision and MRR of the gold pages in the retrieved list. (b) RAGAS `ContextPrecision` (with reference) as an LLM view of chunk usefulness. (c) RAGAS `Faithfulness` for the non-number statements that the quote check does not cover. Skip the answer-vs-gold metrics: the existing Sonnet judge already covers them.
8. **Cost [NV]:** About $0.30–0.40 per 50 questions with Haiku 5.5 as the judge, and about $5.80 with Sonnet 5.5, for one pass of the three LLM metrics (assumptions in §5.4). Run RAGAS on the CLI backend only if a custom adapter works (not verified).

---

## 1. How production teams use RAGAS

### 1a. Offline evaluation on a reference test set

- **[V]** The Langfuse docs define offline evaluation as running the application on a fixed dataset before a change ships ([overview](https://langfuse.com/docs/evaluation/overview)).
- **[V]** RAGAS 0.4 replaces `evaluate()` with an `@experiment()` approach. `evaluate()` still works but is deprecated ([migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).
- **[V]** Each metric now scores one sample with keyword arguments, `await metric.ascore(user_input=..., response=..., retrieved_contexts=[...])`, and returns a `MetricResult` with `.value` and `.reason` ([faithfulness doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/), [migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).
- **[V]** The reference field is `reference` (one string). `ground_truths` was removed in 0.3.9 ([migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/), [releases](https://github.com/explodinggradients/ragas/releases)).

### 1b. CI quality gates

- **[V]** The RAGAS CI how-to shows a pytest test that calls `evaluate(..., in_ci=True)` and asserts thresholds (for example answer relevancy >= 0.9). It tags slow tests with a `ragas_ci` marker ([add_to_ci](https://docs.ragas.io/en/latest/howtos/applications/add_to_ci/)).
- **[V]** `in_ci=True` "runs Ragas metrics in a special mode that ... produces more reproducible metrics but will be costlier" ([add_to_ci](https://docs.ragas.io/en/latest/howtos/applications/add_to_ci/)).
- **[NV]** `in_ci` appears in the v0.2.x `evaluate()` reference. A search summary said the v0.3.5 and stable reference pages do not list it. I did not open those pages. Check the installed version before you rely on `in_ci`.
- **[V]** The faithfulness check in that how-to uses a band (0.4 ± 0.1), not a hard minimum ([add_to_ci](https://docs.ragas.io/en/latest/howtos/applications/add_to_ci/)). This shows that the authors expect noise.
- **[V]** Langfuse has a CI path: `run_experiment` with item evaluators and run-level evaluators. The script raises `RegressionError` below a threshold, and the GitHub Action `langfuse/experiment-action` fails the job ([Langfuse CI/CD](https://langfuse.com/docs/evaluation/experiments/experiments-ci-cd)).
- **[V]** Langfuse says that missing cases, task failures and invalid evaluator results "must fail the gate rather than count as passes". It also recommends a comparison per case against an approved baseline ([Langfuse CI/CD](https://langfuse.com/docs/evaluation/experiments/experiments-ci-cd)). This rule applies directly to RAGAS NaN scores.

### 1c. Online evaluation on sampled live traffic (no reference)

- **[V]** The RAGAS paper presents RAGAS as "reference-free evaluation" ([arXiv abstract](https://arxiv.org/abs/2309.15217)). Live traffic has no gold answer, so only metrics without `reference` apply (see table in §2).
- **[V]** The Langfuse cookbook shows two patterns ([cookbook](https://langfuse.com/guides/cookbook/evaluation_of_rag_with_ragas)):
  - Per-trace scoring: score each trace and call `langfuse.create_score(name, value, trace_id)`. The page warns "the scoring is blocking" and that scoring each trace is "time-consuming and costly".
  - Batch scoring: fetch recent traces, take a random sample (`NUM_TRACES_TO_SAMPLE`), run RAGAS, push scores back. "You can run this periodically to keep track of how the scores are changing across timeslices."
- **[V]** The cookbook says batch sampling trades cost for coverage, because it "can miss out on important samples" ([cookbook](https://langfuse.com/guides/cookbook/evaluation_of_rag_with_ragas)).

### 1d. Integration with Langfuse

- **[V]** Langfuse LLM-as-a-judge evaluators run on observations (recommended for live data) or on experiments. Trace-level evaluators are deprecated ([LLM-as-a-judge](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge)).
- **[V]** A rule defines "filters, sampling rate, and one or more evaluators". New matching observations get scores as they arrive. Langfuse shows an estimated cost and advises a lower sampling rate if needed ([online get started](https://langfuse.com/docs/evaluation/get-started/online)). The docs give no default sampling percentage.
- **[V]** Rules can have an initial evaluation delay. Prompt variables such as `{{input}}`, `{{output}}` map to observation fields ([LLM-as-a-judge](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge)).
- **[V]** Batch evaluation scores selected historical observations (backfill). Each judge run creates a trace in the `langfuse-llm-as-a-judge` environment, with token usage. Langfuse estimates "$0.01-0.10 per assessment" ([LLM-as-a-judge](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge)).
- **[V]** LLM connections support OpenAI, Azure OpenAI, Anthropic, Amazon Bedrock and Google Vertex AI, among others ([LLM connection](https://langfuse.com/docs/administration/llm-connection)).
- **[V]** Ragas-branded managed templates were retired with the August 2026 evaluator redesign (note dated 2026-10-23). RAGAS through the SDK remains supported ([changelog](https://langfuse.com/changelog/2025-05-24-langfuse-evaluator-library)).
- **[V]** The Langfuse RAGAS integration page wraps each RAGAS metric as an async experiment evaluator that returns an `Evaluation`. Its sample code still uses the legacy `single_turn_ascore` API and pins no RAGAS version ([Langfuse RAGAS integration](https://langfuse.com/integrations/frameworks/ragas)).
- **[V]** Langfuse code evaluators run Python or TypeScript on live observations or experiments. Limits: 2 seconds, standard library only, no network ([code evaluators](https://langfuse.com/docs/evaluation/evaluation-methods/code-evaluators)).

---

## 2. Current RAGAS metric list (0.4 collections API)

**[V]** The stable docs list these RAG metrics: Context Precision, Context Recall, Context Entities Recall, Noise Sensitivity, Response Relevancy, Faithfulness, multimodal variants. They also list "Nvidia metrics" (Answer Accuracy, Context Relevance, Response Groundedness), Factual Correctness, Semantic Similarity, string metrics and rubric metrics ([available metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)). The source folder also has `answer_correctness` and `quoted_spans` ([collections folder](https://github.com/explodinggradients/ragas/tree/main/src/ragas/metrics/collections)).

Inputs: U = `user_input`, R = `response`, C = `retrieved_contexts`, Ref = `reference`, RC = `reference_contexts`. K = number of retrieved chunks. Call counts are from the `metric.py` file of each metric (links in the "Source" column); "normal" means no retry.

| Metric (class) | Measures | Inputs | Needs Ref | LLM / Emb | LLM calls per sample | Source |
|---|---|---|---|---|---|---|
| `Faithfulness` | Share of response statements that the contexts support | U, R, C | No | LLM | 2 (statements, then one batched NLI over all statements) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/faithfulness/metric.py) |
| `AnswerRelevancy` (docs: Response Relevancy) | Mean cosine of questions generated from R vs U; 0 if all "noncommittal" | U, R | No | LLM + Emb | `strictness` = 3 calls + 2 embedding calls | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/answer_relevancy/metric.py) |
| `ContextPrecision` (with reference) | Rank-weighted average precision of useful chunks | U, Ref, C | Yes | LLM | K (one per chunk, sequential loop) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_precision/metric.py) |
| `ContextUtilization` (precision without reference) | Same, but judged against R | U, R, C | No | LLM | K | same |
| `NonLLMContextPrecisionWithReference` | Average precision; chunk counts if string similarity to an RC >= 0.5 | C, RC | Yes (RC) | None (rapidfuzz) | 0 | [doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_precision/), [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/_context_precision.py) |
| `IDBasedContextPrecision` | Plain set precision of IDs (rank is ignored) | retrieved/reference IDs | Yes (IDs) | None | 0 | same |
| `ContextRecall` | Share of Ref statements that the contexts support | U, C, Ref | Yes | LLM | 1 | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_recall/metric.py) |
| `NonLLMContextRecall`, `IDBasedContextRecall` | Share of RC (or reference IDs) found in C | C, RC / IDs | Yes | None | 0 | [doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/) |
| `ContextEntityRecall` | Share of Ref entities also found in C (exact set match) | Ref, C | Yes | LLM | 2 (entities of Ref, entities of joined C) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_entity_recall/metric.py) |
| `NoiseSensitivity` (relevant / irrelevant) | Share of response statements that are wrong but supported by a (ir)relevant chunk; lower is better | U, R, Ref, C | Yes | LLM | 2K + 3 | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/noise_sensitivity/metric.py) |
| `FactualCorrectness` (f1 / precision / recall) | Claim overlap of R vs Ref; `atomicity`, `coverage` shape the claims | R, Ref | Yes | LLM | precision 1–2; recall / f1 2–4 | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/factual_correctness/metric.py), [doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/factual_correctness/) |
| `AnswerCorrectness` | 0.75 × claim F-score + 0.25 × embedding similarity (default weights) | U, R, Ref | Yes | LLM + Emb | up to 3 + 2 embeddings | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/answer_correctness/metric.py) |
| `AnswerAccuracy` (Nvidia) | Two judges rate 0/2/4 (second swaps R and Ref); mean / 4 | U, R, Ref | Yes | LLM | 2 (up to 10 with retries) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/answer_accuracy/metric.py) |
| `ContextRelevance` (Nvidia) | Two judges rate context relevance 0/1/2 | U, C | No | LLM | 2 (up to 10) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_relevance/metric.py) |
| `ResponseGroundedness` (Nvidia) | Two judges rate how grounded R is in C, 0/1/2 | R, C | No | LLM | 2 (up to 10) | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/response_groundedness/metric.py) |
| `QuotedSpansAlignment` | Share of quoted spans (>= 3 words) in R found verbatim in C | R, C | No | None | 0 | [code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/quoted_spans/metric.py) |

Extra facts:

- **[V]** `FaithfulnesswithHHEM` uses Vectara HHEM-2.1-Open (a small T5 classifier) for the verification step. It runs on CPU by default ([faithfulness doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/)). The statement step still uses the LLM [NV].
- **[V]** Faithfulness and ContextRecall join all chunks into one prompt (`"\n".join(retrieved_contexts)`). Input tokens therefore grow with K ([faithfulness code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/faithfulness/metric.py), [recall code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_recall/metric.py)).
- **[V]** LLM ContextPrecision returns 0.0 (not NaN) when no chunk is useful ([code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_precision/metric.py)).
- **[V]** The Answer Correctness doc page still exists. Its legacy API "will be deprecated in version 0.4 and removed in version 1.0" ([doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_correctness/)).
- **[V]** `AspectCritic`, `SimpleCriteria` and `AnswerSimilarity` were removed in 0.4. Custom metrics use the `@discrete_metric()` pattern ([migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).

---

## 3. Judge model setup

### 3.1 Claude as the judge

- **[V]** `llm_factory(model, provider="openai", client=None, adapter="auto", cache=None, mode=None, **kwargs)`. A `client` is required. For Anthropic it uses `instructor.from_anthropic` ([`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py)).
- **[V]** Docs example: `llm_factory("claude-3-sonnet", provider="anthropic", client=client)`. The migration guide pairs it with `AsyncAnthropic` ([LLM reference](https://docs.ragas.io/en/stable/references/llms/), [migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)). The doc model IDs are old; use the project IDs (`claude-haiku-5-5`, `claude-sonnet-5-5`).
- **[V]** Default model args: `temperature` 0.01, `top_p` 0.1, `max_tokens` 1024. For Anthropic, `temperature`/`top_p` are sent only when the caller sets them. Anthropic uses JSON mode, because a forced tool call is rejected by current Claude models ([`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py)).
- **[V]** 0.4.4 known issue: `anthropic` package 2.x "no longer accepts `temperature` or `top_p`"; setting either raises an SDK error ([releases](https://github.com/explodinggradients/ragas/releases)).
- **[V]** LiteLLM route: `adapter="litellm"` or `provider="litellm"` with `litellm.completion` as the client ([customise models](https://docs.ragas.io/en/stable/howtos/customizations/customize_models/), [`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py)).
- **[V]** `LangchainLLMWrapper` is deprecated and emits a `DeprecationWarning` that points to `llm_factory` ([`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py), [migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).
- **[V]** `cache=DiskCacheBackend()` caches judge calls across runs ([`llms/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/llms/base.py)). Caution: a cache hides variance, so do not use it for repeat runs that measure variance [NV].
- **[NV]** Project risk: `config.py` says Haiku 5.5 thinking "counts toward max_tokens". The RAGAS default `max_tokens=1024` can then cut the JSON and give NaN. Pass a higher `max_tokens` through `llm_factory` kwargs and test on 2 questions first.
- **[NV]** The $0 CLI backend (`ClaudeCliLLM`) has no RAGAS adapter. A small custom class with `agenerate(prompt, response_model)` that returns a Pydantic object could work, but I did not test the RAGAS base-class contract.

### 3.2 Embeddings

- **[V]** Only `AnswerRelevancy` and `AnswerCorrectness` (similarity weight > 0) use embeddings among the metrics in §2.
- **[V]** `embedding_factory` has a provider registry of OpenAI, Google, LiteLLM and HuggingFace. The file has a `HuggingfaceEmbeddings` class that loads `sentence_transformers` locally ([`embeddings/base.py`](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/embeddings/base.py)). The exact registry key is [NV].
- **[NV]** The project can use its local `bge-base-en-v1.5` at $0 for these two metrics.

### 3.3 Cost drivers

- **[V]** Number of chunks K: LLM ContextPrecision makes K calls; NoiseSensitivity makes 2K+3 (§2).
- **[V]** Context length: Faithfulness and ContextRecall send all chunks in one prompt (§2).
- **[V]** Retries: the Nvidia metrics retry up to 5 times per judge on a bad rating (§2).
- **[V]** Judge model price and sampling rate; Langfuse shows the estimated cost per rule ([online get started](https://langfuse.com/docs/evaluation/get-started/online)).
- **[V]** `in_ci` mode and repeats raise cost ([add_to_ci](https://docs.ragas.io/en/latest/howtos/applications/add_to_ci/)).

---

## 4. Known reliability issues

### 4.1 Score variance

- **[V]** Maintainer on run-to-run differences: "this is a known issue". Advice: `in_ci`, ensemble of runs, stronger judge models ([issue #1125](https://github.com/explodinggradients/ragas/issues/1125)).
- **[V]** Variance at temperature 0 was reported in [issue #240](https://github.com/explodinggradients/ragas/issues/240) (closed as not planned). Answer relevancy swings of 10–15% were reported in [issue #1889](https://github.com/explodinggradients/ragas/issues/1889).
- **[V]** Since 0.4.4, older Claude models run at the API default temperature, "so scores may vary more between runs" ([releases](https://github.com/explodinggradients/ragas/releases)).

### 4.2 NaN results

- **[V]** In 0.4 code, Faithfulness returns NaN when no statements come back; ContextRecall returns NaN when no classifications come back ([faithfulness code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/faithfulness/metric.py), [recall code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/context_recall/metric.py)).
- **[V]** The Nvidia metrics catch all exceptions, retry, then return NaN. If one judge fails, the score is the other judge alone, with no flag ([answer accuracy code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/answer_accuracy/metric.py)). Consequence: an auth error can look like a NaN score [NV, inference from the code].
- **[V]** Users report NaN from "Failed to parse output" when the judge output is cut or misses `reason`/`verdict` fields ([#1150](https://github.com/vibrantlabsai/ragas/issues/1150), [#1206](https://github.com/vibrantlabsai/ragas/issues/1206)), and with long references ([#2022](https://github.com/vibrantlabsai/ragas/issues/2022)). These reports are mostly on 0.1/0.2 [NV for 0.4].
- Rule: count NaN as a failure, not as a missing value (Langfuse gate rule, §1b).

### 4.3 Judge bias

- **[V]** LLM judges show "position, verbosity, and self-enhancement biases" ([Zheng et al., arXiv 2306.05685](https://arxiv.org/abs/2306.05685)).
- **[NV]** Self-enhancement is a risk here: a Claude judge scores Claude Sonnet answers. The existing judge already has this risk. The user's OpenAI-judge question (CLAUDE.md item 5) is the same topic.

### 4.4 Disagreement with humans and alignment

- **[V]** Paper agreement with humans: faithfulness 0.95, answer relevance 0.78, context relevance 0.70; context relevance is hardest "especially for longer contexts" ([arXiv HTML](https://arxiv.org/html/2309.15217)).
- **[V]** RAGAS "Align an LLM as a Judge" guide: 160 human pass/fail labels; baseline judge (gpt-4o-mini) agreed on 75.6%; a better prompt reached 86.9%. It suggests 100–200 labelled examples ([align guide](https://docs.ragas.io/en/stable/howtos/applications/align-llm-as-judge/)).
- **[V]** Langfuse calibration: accuracy, or a confusion matrix with TPR/TNR; the example uses 0.90 as a gate and 35 items ([calibration guide](https://langfuse.com/guides/llm-as-a-judge-calibration-skill)).

### 4.5 API breaks

- **[V]** 0.4: `instructor_llm_factory` removed; `single_turn_ascore(sample)` replaced by `ascore(**kwargs)`; results are `MetricResult`; `embed_query`/`embed_documents` renamed `embed_text`/`embed_texts`; `PydanticPrompt` deprecated ([migration](https://docs.ragas.io/en/stable/howtos/migrations/migrate_from_v03_to_v04/)).
- **[V]** 0.4.2 "deprecate legacy metrics"; 0.4.4 default output mode changed to JSON mode ([releases](https://github.com/explodinggradients/ragas/releases)). The legacy API is planned for removal in 1.0 ([faithfulness doc](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/)).
- **[V]** The migration page itself is not consistent about `SimpleCriteria` and `AspectCritic` (search summary of the page).
- **[NV]** Consequence: pin the exact version in `pyproject.toml` (for example `ragas==0.4.4`) and use only the collections API. Do not copy Langfuse samples that use `single_turn_ascore`.

---

## 5. Recommendation for this project

### 5.1 Overlap with existing code metrics

| RAGAS metric | Existing metric | Verdict |
|---|---|---|
| `Faithfulness` | Exact quote check per numeric claim (127/130) | **Partial overlap.** The quote check is stronger for numbers. Faithfulness adds the non-number statements (explain-why answers, the sentence text). Add it. |
| `QuotedSpansAlignment` | Quote check | **Duplicate.** Skip. |
| `ContextRecall` (LLM) | Gold page in retrieved chunks (44/50) | **Mostly duplicate.** It adds value only when the same fact is on a page that is not the gold page. Optional; run once to compare. |
| `IDBasedContextRecall` | Gold page in chunks | **Duplicate.** The code already does this. |
| `IDBasedContextPrecision` | — | Weak: it ignores rank ([code](https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/_context_precision.py)). Skip. |
| Rank of gold page (AP, MRR) | **Missing** | **Add in project code ($0)**, from gold page IDs and the retrieved order. This is the main missing metric. |
| `ContextPrecision` (LLM, with reference) | **Missing** | **Add.** It judges each chunk against the gold answer, so other useful pages also count. Cost grows with K. |
| `FactualCorrectness`, `AnswerCorrectness`, `AnswerAccuracy` | Code number match (17) + Sonnet judge | **Duplicate.** The current judge already compares to gold. Skip. |
| `AnswerRelevancy` | Judge `refused` label | Low value: FinanceBench questions are direct. Skip offline. |
| `NoiseSensitivity` | — | Too costly (2K+3 calls; with K = 10, 23 calls). Skip. |
| `ContextEntityRecall` | Gold page check | Exact entity string match is weak on numbers and table text [NV]. Skip. |

### 5.2 Offline vs online split

- **Offline (FB-dev 50, open):** code rank metrics (AP, MRR, gold page in top 5/10); RAGAS `ContextPrecision` (with reference); RAGAS `Faithfulness`; the existing judge. Optional one-time `ContextRecall`.
- **Closed 100:** run the same metrics once at the final run, for the report only. Do not tune any prompt or threshold on them (Q21, Q112).
- **CI gate:** keep the free code metrics in CI. Do not call a paid judge in CI on each push [NV]. Use a gate on a reviewed baseline per question, and fail on NaN (Langfuse rule, §1b).
- **Online (M5, Langfuse):** no reference exists. Use `Faithfulness` or `ResponseGroundedness`, and `ContextUtilization` or `ContextRelevance`, on a sample. Ragas-branded managed templates are retired (§1d). Two options: (a) a Langfuse LLM-as-a-judge rule with an own faithfulness prompt, sampling rate and Haiku via an Anthropic connection; (b) a nightly batch job that fetches sampled traces, runs RAGAS, and calls `create_score`. Also consider the quote check as a Langfuse code evaluator ($0, 2 s limit, standard library only) [NV fit].
- **[NV]** Sampling rate: start at 5–10% of root observations and lower it from the Langfuse cost estimate.

### 5.3 How to run it

1. Pin `ragas==0.4.4` in a separate uv group (for example `--group eval`). Use only `ragas.metrics.collections`.
2. Build the judge with `llm_factory("claude-haiku-5-5", provider="anthropic", client=AsyncAnthropic(), max_tokens=...)`. Do not pass `temperature` or `top_p` if the `anthropic` package is 2.x.
3. Pass the merged final chunk list in rank order as `retrieved_contexts`. Pass the gold answer as `reference`.
4. Run a 2-question smoke test first (project rule). Check for NaN and the token count.
5. Run all 50 questions once with Haiku.
6. Repeat the run 3 times on the same answers (no cache) to measure variance. Report mean and min–max per metric.
7. Hand-check about 10 disagreements between RAGAS and the existing metrics before you trust a new metric.
8. Use Sonnet as the judge only if Haiku disagrees with the hand check.

### 5.4 Cost estimate per 50 questions [NV]

Assumptions (my estimates, not measured): about 10 chunks per question after the merge, about 400 tokens per chunk (the target is 350, `config.py`), so about 4k–10k context tokens. I use 10k as a safe upper value. Prompt template about 1k tokens. Response about 300 tokens. Thinking tokens are not counted; add up to 100% output for Haiku adaptive thinking.

| Metric | Calls | Input tokens | Output tokens |
|---|---|---|---|
| Faithfulness | 2 | ~1.5k + ~11.5k = 13k | ~0.8k |
| ContextPrecision (K = 10) | 10 | 10 × ~1.6k = 16k | 10 × ~0.15k = 1.5k |
| ContextRecall (optional) | 1 | ~11.5k | ~0.3k |
| **Total per question** | 13 | ~40k | ~2.6k |

Per 50 questions: about 2.0M input and 0.13M output tokens.

- **Haiku 5.5** ($0.10 / $0.50 per 1M): 2.0 × 0.10 + 0.13 × 0.50 = about **$0.27**. With thinking output doubled: about **$0.33**. Three repeats: about **$1.00**.
- **Sonnet 5.5** ($2.0 / $10.0 per 1M, from `config.py` `judge_price_*`): 2.0 × 2.0 + 0.13 × 10 = about **$5.30**. Three repeats: about **$16**. This is above the `baseline_max_cost_usd = 2.0` run limit.
- Without ContextRecall: about 15% less.
- The CLI backend could make it $0, but only with a custom adapter (§3.1, not verified).

### 5.5 Risks

- **Variance:** small differences between runs can be noise. Compare runs only with repeats (§4.1).
- **Silent NaN:** count NaN as a failure and log it per question (§4.2).
- **Self-preference:** a Claude judge on Claude answers (§4.3). An OpenAI judge for a spot check would reduce this risk [NV].
- **Finance tables:** the RAGAS human-agreement numbers come from Wikipedia text, not filings (§4.4). Long table chunks can confuse statement checks [NV].
- **API churn:** RAGAS changes its API often; pin the version (§4.5).
- **Leakage:** never use closed-100 RAGAS scores to choose a setting.
- **Metric overload:** every new metric needs a clear decision it drives. Rank (AP/MRR) drives search work; faithfulness drives writer work.
