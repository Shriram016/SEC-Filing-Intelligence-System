# FB-dev free search test (Q112 step 3)

Reranker `BAAI/bge-reranker-v2-m3` on, 100 candidates → top 5, + split-table parts. One search with the question text. No LLM call.

| Filter | Gold page in chunks | All gold pages | Gold page in top 100 (ceiling) |
|---|---|---|---|
| doc | 29/50 | 25/50 | 48/50 |
| company_year | 25/50 | 21/50 | 45/50 |

Best rank of a gold page in the full reranked list of 100 (no table parts):

| Filter | top 5 | top 10 | top 20 | top 50 | top 100 |
|---|---|---|---|---|---|
| doc | 29/50 | 40/50 | 43/50 | 47/50 | 48/50 |
| company_year | 25/50 | 37/50 | 39/50 | 44/50 | 45/50 |

company_year filter: documents per question median 1.0, max 5; more than 1 document for 21/50.

## By group (page found / group size)

| Group | doc | company_year | all pages (company_year) |
|---|---|---|---|
| all | 29/50 | 25/50 | 21/50 |
| 1 gold page | 23/39 | 19/39 | 19/39 |
| text only | 6/8 | 6/8 | 5/8 |
| type fb_domain | 10/17 | 7/17 | 6/17 |
| 2+ gold pages | 6/11 | 6/11 | 2/11 |
| table on gold page | 23/42 | 19/42 | 16/42 |
| analyst words | 6/18 | 5/18 | 3/18 |
| quarter / date | 9/12 | 8/12 | 8/12 |
| type fb_novel | 11/16 | 10/16 | 9/16 |
| type fb_metrics | 8/17 | 8/17 | 6/17 |

## Misses (company_year filter: gold page not in the chunks)

| ID | doc filter | in top 100 (doc) | docs in filter | 2+ pages | risk tag |
|---|---|---|---|---|---|
| fb_00206 | miss (not all) | no | 4 | False | absent |
| fb_00215 | miss (not all) | yes | 1 | True | search_2pages |
| fb_00394 | miss (not all) | yes | 4 | False | quarter |
| fb_00552 | miss (not all) | yes | 1 | False | calc |
| fb_00585 | miss (not all) | yes | 1 | False | calc |
| fb_00684 | found | yes | 3 | False | calc |
| fb_00685 | miss (not all) | yes | 4 | False | calc |
| fb_00711 | miss (not all) | yes | 2 | True | calc |
| fb_00720 | miss (not all) | yes | 1 | False | absent |
| fb_00724 | miss (not all) | yes | 2 | False | quarter |
| fb_00799 | miss (not all) | yes | 3 | False | calc |
| fb_00839 | miss (not all) | yes | 4 | False | judgement |
| fb_01077 | found | yes | 4 | False | ok |
| fb_01107 | found (not all) | yes | 1 | True | search_2pages |
| fb_01275 | found | yes | 4 | False | ok |
| fb_01930 | found | yes | 3 | False | terms |
| fb_02024 | found (not all) | yes | 1 | True | search_2pages |
| fb_02119 | miss (not all) | no | 4 | False | judgement |
| fb_02608 | miss (not all) | yes | 1 | False | calc |
| fb_03029 | miss (not all) | yes | 1 | False | terms |
| fb_03473 | miss (not all) | yes | 1 | True | calc |
| fb_03882 | miss (not all) | yes | 1 | False | terms |
| fb_04302 | miss (not all) | yes | 1 | False | calc |
| fb_04481 | miss (not all) | yes | 2 | True | search_2pages |
| fb_04854 | miss (not all) | yes | 1 | False | ok |
| fb_06247 | found (not all) | yes | 1 | True | calc |
| fb_06741 | miss (not all) | yes | 1 | True | calc |
| fb_09724 | miss (not all) | yes | 1 | False | ok |
| fb_10136 | found (not all) | yes | 1 | True | calc |
