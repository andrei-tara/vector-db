### SDK comparisons against v0.1.6
ef=34 recall@10 99.971%

ef=96 recall@10 100.000%

| Metric | Median change | Slower pairs | Result |
|---|---:|---:|---|
| python ms | -3.16% | 17/48 | pass |
| node ms | -6.62% | 9/48 | pass |
| flat ms | -14.35% | 9/48 | pass |
| refresh ms | +3.04% | 9/16 | pass |
| warm ef=34 qps | +0.58% | 8/16 | pass |
| warm ef=34 p95_us | -1.61% | 6/16 | pass |
| warm ef=34 p99_us | -2.79% | 6/16 | pass |
| mixed ef=34 writer batches/s | -0.44% | 8/16 | pass |
| mixed ef=34 qps | +0.43% | 8/16 | pass |
| mixed ef=34 p95_us | -0.43% | 7/16 | pass |
| mixed ef=34 p99_us | -2.77% | 8/16 | pass |
| warm ef=96 qps | +2.16% | 6/16 | pass |
| warm ef=96 p95_us | -2.58% | 6/16 | pass |
| warm ef=96 p99_us | -3.36% | 6/16 | pass |
| mixed ef=96 writer batches/s | +0.07% | 8/16 | pass |
| mixed ef=96 qps | -0.92% | 8/16 | pass |
| mixed ef=96 p95_us | -1.21% | 7/16 | pass |
| mixed ef=96 p99_us | -0.91% | 6/16 | pass |
| Java ef=34 qps | +7.05% | 3/16 | pass |
| Java ef=34 p95_us | -3.26% | 7/16 | pass |
| Java ef=34 p99_us | -4.33% | 6/16 | pass |
| Java ef=96 qps | -1.50% | 9/16 | pass |
| Java ef=96 p95_us | -2.64% | 7/16 | pass |
| Java ef=96 p99_us | -8.40% | 4/16 | pass |
| sustained ef=34 qps | +6.24% | 1/4 | pass |
| sustained ef=34 p95_us | -3.29% | 1/4 | pass |
| sustained ef=34 p99_us | -2.19% | 0/4 | pass |
| sustained ef=96 qps | +4.17% | 0/4 | pass |
| sustained ef=96 p95_us | -5.96% | 0/4 | pass |
| sustained ef=96 p99_us | -1.20% | 1/4 | pass |
