# Scale comparison

Each timed window covers the same 2,048 held-out queries. Values are medians across 12 rounds. Each engine runs first, second and third four times apiece. QPS is total throughput across readers. Latencies are per request in microseconds.

## Recall at 10

| Rows | Target | Engine | ef | Calibration | Held-out | Strict ID overlap |
|---|---|---|---:|---:|---:|---:|
| 1M | 95% | Both Vector DB builds | 95 | 95.635% | 95.610% | 95.610% |
| 1M | 95% | Faiss | 104 | 95.615% | 95.684% | 95.684% |
| 1M | 99% | Both Vector DB builds | 394 | 99.351% | 99.390% | 99.390% |
| 1M | 99% | Faiss | 428 | 99.351% | 99.307% | 99.307% |
| 10M | 95% | Both Vector DB builds | 206 | 95.635% | 95.732% | 95.708% |
| 10M | 95% | Faiss | 190 | 95.601% | 95.356% | 95.332% |
| 10M | 99% | Both Vector DB builds | 1149 | 99.351% | 99.487% | 99.463% |
| 10M | 99% | Faiss | 1556 | 99.351% | 99.492% | 99.468% |

## Throughput and tail latency

Each engine cell shows QPS / p95 µs / p99 µs. Speedup is relative to one reader on the development build for that scale and target.

| Rows | Target | Readers | v0.1.7 | Development | Faiss | Speedup |
|---|---|---:|---:|---:|---:|---:|
| 1M | 95% | 1 | 7,094 / 183 / 204 | 6,939 / 188 / 211 | 4,184 / 297 / 317 | 1.00× |
| 1M | 95% | 4 | 24,083 / 213 / 233 | 23,972 / 212 / 232 | 16,166 / 302 / 327 | 3.45× |
| 1M | 95% | 8 | 43,060 / 236 / 260 | 41,739 / 244 / 269 | 29,078 / 333 / 369 | 6.01× |
| 1M | 99% | 1 | 1,630 / 812 / 901 | 1,593 / 850 / 931 | 1,228 / 1,039 / 1,117 | 1.00× |
| 1M | 99% | 4 | 5,824 / 900 / 969 | 5,853 / 896 / 974 | 4,583 / 1,099 / 1,162 | 3.67× |
| 1M | 99% | 8 | 10,892 / 956 / 1,039 | 10,706 / 976 / 1,047 | 8,590 / 1,157 / 1,234 | 6.72× |
| 10M | 95% | 1 | 2,085 / 658 / 711 | 2,116 / 650 / 708 | 999 / 1,235 / 1,316 | 1.00× |
| 10M | 95% | 4 | 8,303 / 654 / 721 | 8,005 / 679 / 738 | 4,251 / 1,156 / 1,252 | 3.78× |
| 10M | 95% | 8 | 15,831 / 674 / 739 | 15,688 / 679 / 742 | 8,307 / 1,160 / 1,268 | 7.41× |
| 10M | 99% | 1 | 384 / 3,693 / 4,082 | 387 / 3,671 / 4,008 | 161 / 8,299 / 9,250 | 1.00× |
| 10M | 99% | 4 | 1,453 / 3,861 / 4,190 | 1,457 / 3,844 / 4,215 | 615 / 8,527 / 9,470 | 3.77× |
| 10M | 99% | 8 | 2,731 / 4,081 / 4,428 | 2,697 / 4,093 / 4,459 | 1,167 / 8,870 / 9,484 | 6.98× |

## Paired QPS changes

The point estimate is the median of within-round percentage changes. Brackets show descriptive 95% percentile intervals from 10,000 paired bootstrap draws. Shared host load and serial dependence limit inference from these intervals.

| Rows | Target | Readers | Development vs v0.1.7 | Development vs Faiss |
|---|---|---:|---:|---:|
| 1M | 95% | 1 | -0.84% [-5.98, +1.34] | +66.65% [+56.21, +70.56] |
| 1M | 95% | 4 | -0.21% [-2.90, +0.34] | +48.48% [+44.93, +49.63] |
| 1M | 95% | 8 | -1.91% [-3.91, +0.01] | +44.30% [+43.38, +45.49] |
| 1M | 99% | 1 | -1.21% [-4.65, +2.72] | +30.73% [+28.19, +34.11] |
| 1M | 99% | 4 | +1.73% [-0.75, +3.95] | +28.71% [+23.81, +34.83] |
| 1M | 99% | 8 | -0.70% [-2.62, +0.29] | +25.69% [+22.76, +26.98] |
| 10M | 95% | 1 | +0.04% [-2.95, +3.85] | +106.63% [+102.22, +112.44] |
| 10M | 95% | 4 | +0.52% [-9.97, +1.10] | +87.56% [+78.69, +97.74] |
| 10M | 95% | 8 | +0.32% [-2.57, +1.44] | +84.30% [+78.38, +90.99] |
| 10M | 99% | 1 | +0.79% [-0.18, +2.49] | +141.86% [+135.61, +144.90] |
| 10M | 99% | 4 | -0.59% [-4.64, +1.96] | +131.88% [+128.79, +137.34] |
| 10M | 99% | 8 | -1.70% [-2.30, +0.30] | +129.53% [+124.56, +134.61] |

## Resource checks

- 1M recorded 216 timed windows. Median full CPU pressure was 0.24%, maximum 6.20%. The cgroup memory peak was 0.73 GiB.
- 10M recorded 216 timed windows. Median full CPU pressure was 0.23%, maximum 10.70%. The cgroup memory peak was 6.01 GiB.

## Separate 10M control at 95%

The 1M index build finished on another core near the first single-reader windows. This repeat followed all fixture preparation and fault tests. The main results above retain every original window. Each cell shows median QPS / p95 µs / p99 µs.

| Readers | v0.1.7 | Development | Faiss |
|---:|---:|---:|---:|
| 1 | 2,279 / 602 / 668 | 2,305 / 596 / 650 | 1,175 / 1,083 / 1,191 |
| 4 | 8,458 / 641 / 703 | 8,488 / 640 / 695 | 4,471 / 1,126 / 1,222 |
| 8 | 15,806 / 680 / 747 | 15,928 / 672 / 735 | 8,673 / 1,107 / 1,209 |

The repeat recorded 108 timed windows. Median full CPU pressure was 0.27%, maximum 8.44%. The cgroup memory peak was 5.41 GiB.

All three runs ended with zero swap usage, memory-limit hits and CPU quota throttles. The cgroup peak includes charged memory only. Already cached shared pages can be charged elsewhere.

## Recovery

All 24 fault cases passed. See [the test design and limits](README.md#recovery).
