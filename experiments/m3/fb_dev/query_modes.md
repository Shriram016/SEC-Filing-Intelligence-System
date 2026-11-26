# FB-dev search text modes (Q114 fix B), router check `20261126-173508`

Reranker on, top 10 per step + split-table parts. 48/50 questions routed to answer with steps; the others count as misses.

| Mode | Gold page in chunks | All gold pages | Chunks (median) |
|---|---|---|---|
| current | 38/50 | 35/50 | 13 |
| question | 35/50 | 33/50 | 13 |
| search | 41/50 | 34/50 | 12 |
| both | 32/50 | 29/50 | 13 |

Questions where the modes differ (1 = gold page found):

| ID | steps | current | question | search | both |
|---|---|---|---|---|---|
| fb_00215 | 1 | 0 | 0 | 1 | 1 |
| fb_00299 | 1 | 1 | 1 | 1 | 0 |
| fb_00394 | 1 | 1 | 1 | 1 | 0 |
| fb_00464 | 1 | 1 | 1 | 1 | 0 |
| fb_00521 | 2 | 1 | 1 | 1 | 0 |
| fb_00684 | 2 | 1 | 0 | 1 | 0 |
| fb_00711 | 1 | 0 | 0 | 1 | 1 |
| fb_00720 | 1 | 0 | 0 | 1 | 0 |
| fb_00799 | 2 | 1 | 0 | 1 | 1 |
| fb_00941 | 1 | 1 | 1 | 0 | 1 |
| fb_01077 | 3 | 0 | 1 | 0 | 0 |
| fb_01930 | 2 | 1 | 0 | 1 | 0 |
| fb_03029 | 1 | 1 | 1 | 1 | 0 |
| fb_03473 | 2 | 1 | 0 | 1 | 1 |
| fb_03882 | 1 | 0 | 0 | 1 | 0 |
| fb_04854 | 1 | 1 | 1 | 1 | 0 |
