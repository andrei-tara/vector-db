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
| 1M | 95% | 1 | 5,756 / 224 / 253 | 6,394 / 196 / 224 | 3,797 / 326 / 361 | 1.00× |
| 1M | 95% | 4 | 20,612 / 248 / 286 | 24,035 / 207 / 245 | 13,776 / 350 / 410 | 3.76× |
| 1M | 95% | 8 | 29,907 / 315 / 604 | 38,514 / 246 / 359 | 20,644 / 434 / 987 | 6.02× |
| 1M | 99% | 1 | 1,352 / 990 / 1,102 | 1,847 / 738 / 816 | 1,046 / 1,224 / 1,429 | 1.00× |
| 1M | 99% | 4 | 4,945 / 1,054 / 1,345 | 6,962 / 761 / 890 | 4,056 / 1,224 / 1,507 | 3.77× |
| 1M | 99% | 8 | 9,324 / 1,080 / 1,734 | 12,847 / 796 / 1,078 | 7,879 / 1,245 / 1,529 | 6.95× |
| 10M | 95% | 1 | 2,028 / 673 / 755 | 2,445 / 521 / 575 | 982 / 1,263 / 1,408 | 1.00× |
| 10M | 95% | 4 | 8,430 / 646 / 703 | 10,192 / 494 / 542 | 4,486 / 1,104 / 1,195 | 4.17× |
| 10M | 95% | 8 | 16,000 / 674 / 735 | 19,232 / 522 / 576 | 8,552 / 1,148 / 1,255 | 7.87× |
| 10M | 99% | 1 | 360 / 3,958 / 4,389 | 510 / 2,778 / 3,183 | 147 / 9,152 / 10,050 | 1.00× |
| 10M | 99% | 4 | 1,462 / 3,829 / 4,169 | 2,059 / 2,685 / 2,912 | 624 / 8,473 / 9,260 | 4.04× |
| 10M | 99% | 8 | 2,673 / 4,137 / 4,492 | 3,723 / 2,944 / 3,211 | 1,186 / 8,658 / 9,207 | 7.31× |

## Paired QPS changes

The point estimate is the median of within-round percentage changes. Brackets show descriptive 95% percentile intervals from 10,000 paired bootstrap draws. Shared host load and serial dependence limit inference from these intervals.

| Rows | Target | Readers | Development vs v0.1.7 | Development vs Faiss |
|---|---|---:|---:|---:|
| 1M | 95% | 1 | +12.08% [+7.83, +15.44] | +71.02% [+61.51, +77.65] |
| 1M | 95% | 4 | +16.72% [+13.86, +21.59] | +71.88% [+69.66, +76.43] |
| 1M | 95% | 8 | +17.85% [+4.95, +39.28] | +84.67% [+65.42, +120.35] |
| 1M | 99% | 1 | +37.14% [+33.92, +41.84] | +76.89% [+73.87, +80.79] |
| 1M | 99% | 4 | +41.36% [+33.36, +44.55] | +73.57% [+68.80, +76.22] |
| 1M | 99% | 8 | +35.69% [+30.76, +39.99] | +66.06% [+60.56, +70.62] |
| 10M | 95% | 1 | +20.81% [+19.21, +23.23] | +149.00% [+147.27, +157.53] |
| 10M | 95% | 4 | +22.11% [+18.85, +27.59] | +126.62% [+123.28, +135.96] |
| 10M | 95% | 8 | +19.54% [+18.17, +23.16] | +126.44% [+118.36, +131.71] |
| 10M | 99% | 1 | +40.03% [+36.82, +44.84] | +245.31% [+232.45, +258.45] |
| 10M | 99% | 4 | +40.92% [+39.54, +41.76] | +227.82% [+223.12, +232.96] |
| 10M | 99% | 8 | +38.63% [+33.90, +41.86] | +214.49% [+206.55, +220.34] |

## Paired latency changes versus v0.1.7

Negative values mean lower latency. The same pairing and bootstrap apply.

| Rows | Target | Readers | p95 | p99 |
|---|---|---:|---:|---:|
| 1M | 95% | 1 | -13.65% [-16.33, -10.76] | -10.89% [-15.51, +15.96] |
| 1M | 95% | 4 | -16.03% [-17.59, -14.32] | -14.24% [-17.54, -11.85] |
| 1M | 95% | 8 | -18.27% [-26.06, -8.38] | -23.13% [-54.79, +6.56] |
| 1M | 99% | 1 | -26.81% [-28.95, -24.68] | -26.78% [-43.86, -23.77] |
| 1M | 99% | 4 | -27.92% [-30.02, -23.55] | -32.31% [-39.55, -20.19] |
| 1M | 99% | 8 | -25.45% [-29.26, -24.30] | -22.80% [-37.45, -12.51] |
| 10M | 95% | 1 | -22.78% [-24.94, -21.80] | -24.54% [-30.10, -22.09] |
| 10M | 95% | 4 | -23.87% [-27.75, -22.11] | -24.50% [-32.31, -21.33] |
| 10M | 95% | 8 | -23.31% [-25.20, -21.91] | -22.72% [-25.63, -20.27] |
| 10M | 99% | 1 | -28.71% [-31.67, -26.76] | -27.63% [-31.14, -24.93] |
| 10M | 99% | 4 | -29.94% [-30.74, -29.28] | -29.91% [-31.28, -28.87] |
| 10M | 99% | 8 | -28.64% [-30.98, -26.12] | -28.22% [-31.28, -26.19] |

## Resource checks

- 1M recorded 216 timed windows. Median full CPU pressure was 1.63%, maximum 19.30%. The cgroup memory peak was 0.67 GiB.
- 10M recorded 216 timed windows. Median full CPU pressure was 0.30%, maximum 5.98%. The cgroup memory peak was 5.45 GiB.

## Additional 1M run with eight readers

A separate run used 36 balanced rounds per target with the same queries. Each cell shows median QPS / p95 µs / p99 µs.

| Target | v0.1.7 | Development | Faiss |
|---|---:|---:|---:|
| 95% | 41,241 / 246 / 274 | 48,085 / 208 / 233 | 28,675 / 339 / 375 |
| 99% | 10,771 / 969 / 1,043 | 14,798 / 712 / 776 | 8,725 / 1,140 / 1,212 |

Paired changes versus v0.1.7 in this repeat

| Target | QPS | p95 | p99 |
|---|---:|---:|---:|
| 95% | +15.88% [+14.50, +17.79] | -14.76% [-16.05, -13.46] | -15.12% [-16.99, -11.92] |
| 99% | +37.33% [+35.43, +39.58] | -26.56% [-27.61, -25.39] | -25.19% [-27.06, -24.55] |

The repeat recorded 216 timed windows. Median full CPU pressure was 0.34%, maximum 9.74%. The cgroup memory peak was 0.67 GiB.

All three runs ended with zero swap usage and memory-limit hits. See the [run notes](README.md#what-was-measured) for CPU quota accounting. The cgroup peak includes charged memory only. Already cached shared pages can be charged elsewhere.

## Recovery

All 24 fault cases passed. See [the test design and limits](README.md#recovery).
