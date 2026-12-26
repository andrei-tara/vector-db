ef=34 recall@10 95.107%

ef=96 recall@10 99.019%

| Metric | Median change | Slower pairs | Result |
|---|---:|---:|---|
| python ms | -2.09% | 16/48 | pass |
| node ms | -1.25% | 15/48 | pass |
| flat ms | -18.83% | 1/48 | pass |
| refresh ms | -2.07% | 3/16 | pass |
| warm ef=34 qps | +0.03% | 24/48 | pass |
| warm ef=34 p95_us | +0.45% | 28/48 | pass |
| warm ef=34 p99_us | +0.16% | 26/48 | pass |
| mixed ef=34 writer batches/s | -0.71% | 32/48 | pass |
| mixed ef=34 qps | +0.95% | 20/48 | pass |
| mixed ef=34 p95_us | -0.79% | 22/48 | pass |
| mixed ef=34 p99_us | -0.49% | 21/48 | pass |
| warm ef=96 qps | +0.75% | 20/48 | pass |
| warm ef=96 p95_us | -1.38% | 18/48 | pass |
| warm ef=96 p99_us | -1.73% | 18/48 | pass |
| mixed ef=96 writer batches/s | +0.33% | 22/48 | pass |
| mixed ef=96 qps | +2.26% | 18/48 | pass |
| mixed ef=96 p95_us | -1.73% | 19/48 | pass |
| mixed ef=96 p99_us | -0.97% | 20/48 | pass |
| Java ef=34 qps | +1.08% | 7/16 | pass |
| Java ef=34 p95_us | -1.19% | 6/16 | pass |
| Java ef=34 p99_us | -7.03% | 7/16 | pass |
| Java ef=96 qps | -1.12% | 12/16 | pass |
| Java ef=96 p95_us | +2.61% | 12/16 | pass |
| Java ef=96 p99_us | +2.20% | 8/16 | pass |
| sustained ef=34 qps | -0.11% | 2/4 | pass |
| sustained ef=34 p95_us | +0.11% | 2/4 | pass |
| sustained ef=34 p99_us | +1.27% | 3/4 | pass |
| sustained ef=96 qps | +13.89% | 0/4 | pass |
| sustained ef=96 p95_us | -14.73% | 0/4 | pass |
| sustained ef=96 p99_us | -15.41% | 0/4 | pass |
