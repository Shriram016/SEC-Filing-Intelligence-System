# ADR-0003 — Code does the maths and checks the quotes

**Status:** accepted (2026-11-18); **part 3 (quote check) superseded 2026-11-30 (Q122)**. **Source:** grilling log Q29, Q30, Q31, Q32.

## Context
LLMs make arithmetic errors and sometimes cite sources that do not say what is claimed. In finance, a wrong number that looks cited is worse than no answer.

## Decision
1. A calculator tool in code does all arithmetic. The LLM only picks the formula and the cited inputs.
2. The LLM returns structured JSON: claims, each with an exact quote and a chunk ID.
3. Code checks each quote exists in the chunk and each number appears in the quote or comes from the calculator. Failed claims are removed.
4. Broken JSON: retry once, then a clear error.

## Reasons
Code checks are reliable, cheap and testable. This is the quote-level grounding used in high-trust domains.

## Consequences
More prompt and schema work; some correct but badly quoted claims are removed. The answer cannot stream word by word before the check (SSE streams the checked answer, Q67).

## Rejected
Free prose with [N] markers checked by an AI judge; sources listed only (V2); LLM arithmetic.

## Amendment (2026-11-30, Q122)
Part 3 is withdrawn. On the FB-dev set the quote check never caught a proven wrong number, but it removed correct claims (badly quoted rows, a quote without its number, PDF text that differs from the quote). Measure run (Q121): 3 failures, all correct numbers. The calculator (part 1), the JSON claims with an extract number for the source page (part 2) and the JSON retry (part 4) stay. Risk accepted: a wrong number from the writer reaches the user with a source page; the judge and the Correct metric measure this offline.

## Amendment (2026-12-11, Q129)
Only the checks needed to build an answer block it: valid JSON with unique IDs (retry once), `found = false`, a calculation that cannot run, and a placeholder that cannot be filled. The calculator guards that only judged the inputs (unit kinds, two units in a multiply, the fixed-number list) are now warnings in the run row. Reason (user): many manual checks dropped good answers to a fallback text; add a blocking check only on a measured failure. The calculator (part 1) and the JSON claims (part 2) stay.

