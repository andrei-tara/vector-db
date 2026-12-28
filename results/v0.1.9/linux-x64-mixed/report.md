# Mixed search and synced append baseline

[Method, scope and replay](README.md) · 12 rounds per cell · 2,048 held-out queries per window.

## Recall at 10

Strict recall counts exact ID overlap. The second pass includes all 2,049 new rows. New hits count top-ten results from those rows across 20,480 returned IDs.

| Rows | Target | Engine | ef | Pinned strict | Reopened strict | Reopened tie-aware | New hits |
|---|---|---|---:|---:|---:|---:|---:|
| 1M | 95% | v0.1.8 | 95 | 95.610% | 95.630% | 95.630% | 43 |
| 1M | 99% | v0.1.8 | 394 | 99.390% | 99.399% | 99.399% | 43 |
| 1M | 95% | Candidate | 95 | 95.610% | 95.630% | 95.630% | 43 |
| 1M | 99% | Candidate | 394 | 99.390% | 99.399% | 99.399% | 43 |
| 1M | 95% | Faiss + log | 104 | 95.684% | 95.659% | 95.659% | 44 |
| 1M | 99% | Faiss + log | 428 | 99.307% | 99.307% | 99.307% | 43 |
| 10M | 95% | v0.1.8 | 206 | 95.708% | 95.708% | 95.732% | 3 |
| 10M | 99% | v0.1.8 | 1149 | 99.463% | 99.468% | 99.492% | 4 |
| 10M | 95% | Candidate | 206 | 95.708% | 95.708% | 95.732% | 3 |
| 10M | 99% | Candidate | 1149 | 99.463% | 99.468% | 99.492% | 4 |
| 10M | 95% | Faiss + log | 190 | 95.332% | 95.327% | 95.352% | 3 |
| 10M | 99% | Faiss + log | 1556 | 99.468% | 99.468% | 99.492% | 4 |

## Mixed throughput and search tails

Median QPS / p95 µs / p99 µs. Throughput includes waiting for the final synced write. Search latency covers the query call. All arms use synced Vector DB logs.

| Rows | Target | Readers | v0.1.8 | Candidate | Faiss + log |
|---|---|---:|---:|---:|---:|
| 1M | 95% | 1 | 6,517 / 194 / 211 | 6,535 / 194 / 210 | 3,835 / 322 / 351 |
| 1M | 99% | 1 | 1,924 / 713 / 806 | 1,916 / 718 / 788 | 1,117 / 1,149 / 1,250 |
| 1M | 95% | 4 | 22,464 / 206 / 235 | 21,848 / 209 / 249 | 14,255 / 338 / 397 |
| 1M | 99% | 4 | 7,312 / 724 / 801 | 7,383 / 717 / 794 | 4,349 / 1,155 / 1,269 |
| 1M | 95% | 8 | 23,137 / 278 / 355 | 23,131 / 270 / 336 | 21,857 / 414 / 607 |
| 1M | 99% | 8 | 13,546 / 768 / 855 | 13,367 / 777 / 920 | 7,884 / 1,210 / 1,696 |
| 10M | 95% | 1 | 2,379 / 549 / 597 | 2,331 / 556 / 603 | 1,030 / 1,224 / 1,375 |
| 10M | 99% | 1 | 457 / 3,117 / 3,598 | 461 / 3,088 / 3,466 | 146 / 9,114 / 10,096 |
| 10M | 95% | 4 | 8,611 / 581 / 668 | 8,778 / 570 / 642 | 4,034 / 1,200 / 1,381 |
| 10M | 99% | 4 | 1,711 / 3,250 / 3,659 | 1,731 / 3,220 / 3,598 | 562 / 9,274 / 10,612 |
| 10M | 95% | 8 | 10,804 / 705 / 2,565 | 14,566 / 640 / 896 | 6,714 / 1,298 / 2,037 |
| 10M | 99% | 8 | 3,250 / 3,372 / 3,698 | 3,210 / 3,396 / 3,832 | 1,085 / 9,372 / 10,428 |

## Median paired changes

Candidate relative to v0.1.8, except the last column. Brackets show descriptive 95% paired bootstrap intervals from 10,000 draws. Both Vector DB builds use identical engine bytes.

| Rows | Target | Readers | QPS | p95 | p99 | QPS vs Faiss + log |
|---|---|---:|---:|---:|---:|---:|
| 1M | 95% | 1 | -0.55% [-3.70, +3.97] | +0.71% [-2.90, +4.82] | +0.19% [-3.43, +5.81] | +70.35% [+67.04, +71.59] |
| 1M | 99% | 1 | -0.72% [-2.10, +1.53] | +1.36% [-2.64, +3.26] | -2.57% [-9.18, +3.51] | +72.16% [+64.02, +76.07] |
| 1M | 95% | 4 | -1.42% [-8.64, +11.74] | +2.99% [-1.48, +4.91] | +4.59% [+0.88, +14.31] | +54.23% [+49.24, +63.59] |
| 1M | 99% | 4 | +3.22% [-0.51, +4.32] | -1.46% [-3.18, +0.81] | -0.72% [-3.93, +2.57] | +72.86% [+68.86, +75.01] |
| 1M | 95% | 8 | +1.08% [-18.04, +14.54] | +0.50% [-13.53, +9.04] | -4.78% [-27.92, +6.08] | +10.97% [-2.19, +32.96] |
| 1M | 99% | 8 | +0.93% [-3.05, +3.63] | +1.18% [-1.33, +2.03] | +0.32% [-3.25, +18.02] | +68.52% [+65.68, +75.44] |
| 10M | 95% | 1 | -1.00% [-3.89, +2.94] | +0.19% [-1.96, +3.66] | +0.59% [-2.92, +4.99] | +131.24% [+123.38, +135.33] |
| 10M | 99% | 1 | +0.65% [-0.84, +2.71] | -1.19% [-2.91, +1.55] | -3.91% [-7.55, -0.76] | +215.27% [+211.08, +220.58] |
| 10M | 95% | 4 | +0.10% [-3.74, +6.10] | +1.00% [-7.35, +3.27] | -9.26% [-24.93, +4.59] | +114.83% [+112.03, +119.74] |
| 10M | 99% | 4 | +1.31% [-0.56, +2.58] | -0.80% [-2.01, +0.17] | -0.70% [-3.88, +1.57] | +206.84% [+202.92, +214.80] |
| 10M | 95% | 8 | +21.08% [+8.69, +62.61] | -5.07% [-15.90, -0.98] | -46.86% [-66.92, -19.43] | +115.02% [+72.21, +151.34] |
| 10M | 99% | 8 | -2.63% [-6.09, +0.28] | +0.50% [-2.18, +3.51] | +2.74% [-8.75, +30.39] | +192.05% [+184.23, +200.06] |

## Additional 10M run at 95% with eight readers

The follow-up uses 72 rounds with the same query set, engine bytes, write mix and final log digest. It leaves all 12 primary rounds in the tables above.

| v0.1.8 | Candidate | Faiss + log |
|---:|---:|---:|
| 14,488 / 603 / 703 | 14,449 / 609 / 742 | 7,863 / 1,211 / 1,409 |

| Paired QPS | Paired p95 | Paired p99 |
|---:|---:|---:|
| +0.27% [-1.08, +2.05] | +0.90% [+0.26, +1.60] | +0.80% [-2.02, +7.61] |

Full CPU pressure over the follow-up windows had a median of 0.95% and a maximum of 12.48%.

## Synced writer

Rows/s reflects the offered mix. Batch time covers the four-row SDK call including sync. Overlap counts acknowledgements within the active search interval. All calls completed.

| Rows | Target | Readers | Engine | Median rows/s | Batch p50 µs | Batch p95 µs | Overlap |
|---|---|---:|---|---:|---:|---:|---:|
| 1M | 95% | 1 | v0.1.8 | 89.1 | 6,677 | 11,157 | 84/84 |
| 1M | 95% | 1 | Candidate | 89.3 | 6,775 | 11,483 | 84/84 |
| 1M | 95% | 1 | Faiss + log | 52.4 | 6,549 | 9,031 | 84/84 |
| 1M | 99% | 1 | v0.1.8 | 26.3 | 6,607 | 15,304 | 84/84 |
| 1M | 99% | 1 | Candidate | 26.2 | 6,610 | 15,315 | 84/84 |
| 1M | 99% | 1 | Faiss + log | 15.3 | 15,207 | 15,486 | 84/84 |
| 1M | 95% | 4 | v0.1.8 | 307.1 | 12,091 | 12,921 | 72/84 |
| 1M | 95% | 4 | Candidate | 298.7 | 10,952 | 12,816 | 76/84 |
| 1M | 95% | 4 | Faiss + log | 194.9 | 8,931 | 12,527 | 84/84 |
| 1M | 99% | 4 | v0.1.8 | 100.0 | 6,647 | 11,921 | 84/84 |
| 1M | 99% | 4 | Candidate | 100.9 | 6,785 | 12,351 | 84/84 |
| 1M | 99% | 4 | Faiss + log | 59.5 | 8,053 | 11,541 | 84/84 |
| 1M | 95% | 8 | v0.1.8 | 316.3 | 12,279 | 12,652 | 45/84 |
| 1M | 95% | 8 | Candidate | 316.2 | 12,332 | 12,984 | 45/84 |
| 1M | 95% | 8 | Faiss + log | 298.8 | 12,211 | 12,906 | 71/84 |
| 1M | 99% | 8 | v0.1.8 | 185.2 | 7,243 | 12,743 | 84/84 |
| 1M | 99% | 8 | Candidate | 182.8 | 8,013 | 12,184 | 84/84 |
| 1M | 99% | 8 | Faiss + log | 107.8 | 7,683 | 12,184 | 84/84 |
| 10M | 95% | 1 | v0.1.8 | 32.5 | 6,577 | 15,182 | 84/84 |
| 10M | 95% | 1 | Candidate | 31.9 | 6,576 | 15,267 | 84/84 |
| 10M | 95% | 1 | Faiss + log | 14.1 | 15,235 | 15,610 | 84/84 |
| 10M | 99% | 1 | v0.1.8 | 6.3 | 15,217 | 15,551 | 84/84 |
| 10M | 99% | 1 | Candidate | 6.3 | 15,226 | 15,489 | 84/84 |
| 10M | 99% | 1 | Faiss + log | 2.0 | 15,227 | 16,177 | 84/84 |
| 10M | 95% | 4 | v0.1.8 | 117.7 | 6,872 | 12,113 | 84/84 |
| 10M | 95% | 4 | Candidate | 120.0 | 6,930 | 12,094 | 84/84 |
| 10M | 95% | 4 | Faiss + log | 55.2 | 6,612 | 11,331 | 84/84 |
| 10M | 99% | 4 | v0.1.8 | 23.4 | 6,609 | 15,200 | 84/84 |
| 10M | 99% | 4 | Candidate | 23.7 | 6,616 | 15,352 | 84/84 |
| 10M | 99% | 4 | Faiss + log | 7.7 | 15,226 | 15,580 | 84/84 |
| 10M | 95% | 8 | v0.1.8 | 147.7 | 7,884 | 12,121 | 84/84 |
| 10M | 95% | 8 | Candidate | 199.2 | 7,647 | 11,791 | 84/84 |
| 10M | 95% | 8 | Faiss + log | 91.8 | 7,585 | 12,167 | 84/84 |
| 10M | 99% | 8 | v0.1.8 | 44.4 | 6,596 | 15,256 | 84/84 |
| 10M | 99% | 8 | Candidate | 43.9 | 6,612 | 15,258 | 84/84 |
| 10M | 99% | 8 | Faiss + log | 14.8 | 15,223 | 16,070 | 84/84 |

## Refresh and visibility

One sample per boundary in milliseconds from refresh start through the first successful lookup. The first column adds 2,047 rows, the next two add one each. Faiss incorporates the logged tail in memory with readers stopped. RSS is per process.

| Rows | Engine | At 2,047 | At 2,048 | At 2,049 | Peak MiB |
|---|---|---:|---:|---:|---:|
| 1M | v0.1.8 | 2,234.36 | 819.92 | 3,640.35 | 1,089 |
| 1M | Candidate | 2,209.66 | 829.95 | 3,609.36 | 1,089 |
| 1M | Faiss + log | 789.98 | 2.85 | 1.77 | 930 |
| 10M | v0.1.8 | 14,720.16 | 13,070.49 | 29,421.57 | 10,505 |
| 10M | Candidate | 15,040.71 | 13,372.17 | 29,387.50 | 10,505 |
| 10M | Faiss + log | 3,628.87 | 9.45 | 8.23 | 8,727 |

The 10M repeat measured 14.51 / 12.89 / 29.14 seconds for the same three candidate refreshes.

## Isolation and log checks

- 1M had 216 timed windows. Median full CPU pressure was 0.94%, maximum 7.93%. Cgroup peak was 2.77 GiB.
- 10M had 216 timed windows. Median full CPU pressure was 1.03%, maximum 35.71%. Cgroup peak was 26.78 GiB.

No memory-limit hits or swap. Available ancestor counters recorded no throttling. The leaf CPU counter was unavailable. The three full logs matched at each scale after reopening.
