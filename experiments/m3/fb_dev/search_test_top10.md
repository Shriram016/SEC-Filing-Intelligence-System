# FB-dev free search test (Q112 step 3)

Reranker `BAAI/bge-reranker-v2-m3` on, 100 candidates → top 10, + split-table parts. One search with the question text. No LLM call.

| Filter | Gold page in chunks | All gold pages | Gold page in top 100 (ceiling) |
|---|---|---|---|
| doc | 40/50 | 38/50 | 48/50 |
| company_year | 37/50 | 35/50 | 45/50 |

Best rank of a gold page in the full reranked list of 100 (no table parts):

| Filter | top 5 | top 10 | top 20 | top 50 | top 100 |
|---|---|---|---|---|---|
| doc | 29/50 | 40/50 | 43/50 | 47/50 | 48/50 |
| company_year | 25/50 | 37/50 | 39/50 | 44/50 | 45/50 |

company_year filter: documents per question median 1.0, max 5; more than 1 document for 21/50.

## By group (page found / group size)

| Group | doc | company_year | all pages (company_year) |
|---|---|---|---|
| all | 40/50 | 37/50 | 35/50 |
| 1 gold page | 32/39 | 29/39 | 29/39 |
| text only | 7/8 | 7/8 | 7/8 |
| type fb_domain | 11/17 | 11/17 | 10/17 |
| 2+ gold pages | 8/11 | 8/11 | 6/11 |
| table on gold page | 33/42 | 30/42 | 28/42 |
| analyst words | 12/18 | 11/18 | 10/18 |
| quarter / date | 11/12 | 9/12 | 9/12 |
| type fb_novel | 14/16 | 12/16 | 11/16 |
| type fb_metrics | 15/17 | 14/17 | 14/17 |

## Misses (company_year filter: gold page not in the chunks)

| ID | doc filter | in top 100 (doc) | docs in filter | 2+ pages | risk tag |
|---|---|---|---|---|---|
| fb_00206 | miss (not all) | no | 4 | False | absent |
| fb_00215 | miss (not all) | yes | 1 | True | search_2pages |
| fb_00585 | miss (not all) | yes | 1 | False | calc |
| fb_00684 | found | yes | 3 | False | calc |
| fb_00685 | miss (not all) | yes | 4 | False | calc |
| fb_00711 | miss (not all) | yes | 2 | True | calc |
| fb_00720 | miss (not all) | yes | 1 | False | absent |
| fb_00724 | found | yes | 2 | False | quarter |
| fb_00799 | miss (not all) | yes | 3 | False | calc |
| fb_01930 | found | yes | 3 | False | terms |
| fb_02024 | found (not all) | yes | 1 | True | search_2pages |
| fb_02119 | miss (not all) | no | 4 | False | judgement |
| fb_03882 | miss (not all) | yes | 1 | False | terms |
| fb_04481 | found (not all) | yes | 2 | True | search_2pages |
| fb_06741 | miss (not all) | yes | 1 | True | calc |
