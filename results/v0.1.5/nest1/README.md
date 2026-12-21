# v0.1.5 development build compared with v0.1.4

We compared the candidate in this tree with v0.1.4 (`575da59`) on nest1 on
December 21, 2026. These are paired measurements on one physical Linux x64
host. Both builds used CPU 27 with private core scheduling (SMT sibling 9),
a 2 GiB cgroup minimum and maximum, and swap disabled. Other cores and
storage were shared. Package staging overlapped part of the sustained run.
The kernel did not expose a CPU throttling count for these scopes.

Both versions searched 50,000 DEEP vectors of 96 dimensions with a reordered
graph. On the same 2,048 queries the initial top ten IDs and distances
matched at each setting. Recall@10 was 95.107% at ef 34 and 99.019% at ef 96.
The Python workers checked the fixed snapshot again after writes, counted
the committed rows on reopen and met both recall targets after refresh.

## Reading the tables

A negative time change or positive throughput change favors the candidate.
The arrows compare separate medians. Changes use the median of within-pair
ratios, with descriptive 95% percentile intervals from 10,000 paired bootstrap
resamples. Short intervals on one host do not establish performance on other
machines, datasets or architectures.

- Each write series used 48 pairs of 512 vectors with one sync per batch and
  produced byte-identical logs across builds. The flat test changes input
  format from Node.js rows to a flat Float32Array. Use the rows test for
  a like-for-like comparison. Refresh used 16 pairs after 100 appends.
- Python used 96 alternating pairs per workload and setting. Mixed runs
  searched a fixed snapshot during eight-row synced writes with a 2 ms pause.
  Sustained runs used 12 pairs of at least five seconds per window, also with
  writes. These trials exclude refresh pauses and do not measure endurance.
- Node.js and Java used 48 alternating warm pairs per setting after verifying
  their results against the Python digest. Compare versions within each SDK.

[Reproduction steps](../../../docs/paired-soak.md#reproduce-the-v015-comparison-on-linux-x64)


## Paired results

| Operation | Median ms | Paired time change (95% interval) |
|---|---:|---:|
| Python rows | 0.491 → 0.353 | -27.67% (-28.35 to -26.34%) |
| Node.js rows | 0.297 → 0.262 | -14.31% (-14.99 to -11.84%) |
| Node.js rows → flat | 0.305 → 0.196 | -34.31% (-37.85 to -27.29%) |
| Reordered refresh | 110.748 → 101.296 | -8.77% (-13.74 to -5.63%) |

| Client and workload | Recall@10 | Median QPS | Paired QPS change (95% interval) |
|---|---:|---:|
| Python warm | 95.11% | 29,554 → 32,270 | +9.32% (+6.28 to +13.21%) |
| Python warm | 99.02% | 13,908 → 14,706 | +7.04% (+1.07 to +10.96%) |
| Python mixed | 95.11% | 27,562 → 30,054 | +8.54% (+5.83 to +11.16%) |
| Python mixed | 99.02% | 12,662 → 14,205 | +11.89% (+3.24 to +17.43%) |
| Python sustained | 95.11% | 27,728 → 30,879 | +11.99% (+10.24 to +13.35%) |
| Python sustained | 99.02% | 12,700 → 13,929 | +11.16% (+7.49 to +12.53%) |
| Node.js warm | 95.11% | 31,567 → 35,383 | +11.80% (+7.69 to +13.92%) |
| Node.js warm | 99.02% | 13,736 → 14,881 | +8.64% (+0.28 to +16.88%) |
| Java warm | 95.11% | 29,099 → 31,402 | +9.59% (+4.55 to +11.86%) |
| Java warm | 99.02% | 13,541 → 14,935 | +9.66% (+3.40 to +17.70%) |

| Client and workload | Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) |
|---|---:|---:|---:|---:|---:|
| Python warm | 95.11% | 47.16 → 42.15 | -10.50% (-12.37 to -7.32%) | 57.61 → 51.99 | -9.82% (-12.11 to -7.67%) |
| Python warm | 99.02% | 102.48 → 94.97 | -8.68% (-12.55 to -3.70%) | 122.50 → 112.62 | -7.02% (-11.81 to -1.58%) |
| Python mixed | 95.11% | 50.38 → 44.96 | -9.94% (-12.18 to -7.04%) | 123.45 → 122.12 | -0.20% (-1.97 to +1.03%) |
| Python mixed | 99.02% | 122.97 → 102.72 | -17.45% (-21.49 to -6.36%) | 189.43 → 176.54 | -7.64% (-11.79 to -0.58%) |
| Python sustained | 95.11% | 51.33 → 44.91 | -13.05% (-13.81 to -10.94%) | 124.11 → 120.50 | -3.88% (-4.99 to -1.58%) |
| Python sustained | 99.02% | 125.20 → 107.15 | -15.54% (-17.36 to -11.95%) | 191.22 → 181.31 | -6.03% (-7.83 to -2.63%) |
| Node.js warm | 95.11% | 47.98 → 42.42 | -11.90% (-14.67 to -9.65%) | 67.57 → 58.40 | -13.54% (-17.19 to -9.88%) |
| Node.js warm | 99.02% | 104.47 → 95.39 | -8.35% (-16.04 to -4.19%) | 140.78 → 126.24 | -9.09% (-14.32 to -3.58%) |
| Java warm | 95.11% | 50.39 → 45.79 | -10.22% (-13.27 to -7.67%) | 69.52 → 61.07 | -10.06% (-14.43 to -4.74%) |
| Java warm | 99.02% | 106.95 → 95.60 | -9.33% (-15.15 to -6.45%) | 140.26 → 128.56 | -9.93% (-13.94 to -3.62%) |

## Measurements

- [Write and refresh pairs](batch.json) and [short Python trials](mixed.jsonl)
- [Sustained Python trials](sustained.jsonl) and [Node.js and Java trials](clients.jsonl)
- [Python and write isolation log](isolated.log) and [client isolation log](clients.log)

Peak cgroup memory reached 1,434 MiB during the first suite and 264 MiB
during the client suite. Neither scope used swap or reported OOM kills.
