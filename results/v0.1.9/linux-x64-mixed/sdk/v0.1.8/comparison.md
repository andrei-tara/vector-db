### SDK comparisons against v0.1.8
ef=34 recall@10 99.971%

ef=96 recall@10 100.000%

| Metric | Median change | Slower pairs | Result |
|---|---:|---:|---|
| python ms | -1.25% | 21/48 | pass |
| node ms | +0.08% | 24/48 | pass |
| flat ms | -16.57% | 10/48 | pass |
| refresh ms | -2.00% | 5/16 | pass |
| warm ef=34 qps | +3.29% | 5/16 | pass |
| warm ef=34 p95_us | -3.73% | 6/16 | pass |
| warm ef=34 p99_us | -2.75% | 5/16 | pass |
| mixed ef=34 writer batches/s | -0.68% | 8/16 | pass |
| mixed ef=34 qps | -2.80% | 8/16 | pass |
| mixed ef=34 p95_us | -1.79% | 7/16 | pass |
| mixed ef=34 p99_us | -1.38% | 7/16 | pass |
| warm ef=96 qps | -1.57% | 9/16 | pass |
| warm ef=96 p95_us | +2.93% | 9/16 | pass |
| warm ef=96 p99_us | +0.46% | 8/16 | pass |
| mixed ef=96 writer batches/s | -0.28% | 9/16 | pass |
| mixed ef=96 qps | -0.58% | 8/16 | pass |
| mixed ef=96 p95_us | -0.17% | 7/16 | pass |
| mixed ef=96 p99_us | +1.40% | 10/16 | pass |
| Java ef=34 qps | +1.12% | 7/16 | pass |
| Java ef=34 p95_us | -3.03% | 7/16 | pass |
| Java ef=34 p99_us | -1.93% | 7/16 | pass |
| Java ef=96 qps | +1.62% | 6/16 | pass |
| Java ef=96 p95_us | -1.55% | 7/16 | pass |
| Java ef=96 p99_us | -1.43% | 7/16 | pass |
| sustained ef=34 qps | +3.45% | 1/4 | pass |
| sustained ef=34 p95_us | -4.62% | 1/4 | pass |
| sustained ef=34 p99_us | +1.10% | 3/4 | pass |
| sustained ef=96 qps | -3.27% | 3/4 | pass |
| sustained ef=96 p95_us | +4.39% | 3/4 | pass |
| sustained ef=96 p99_us | +1.87% | 4/4 | pass |
