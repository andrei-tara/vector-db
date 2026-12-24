ef=34 recall@10 95.107%

ef=96 recall@10 99.019%

| Metric | Median change | Slower pairs | Result |
|---|---:|---:|---|
| python ms | -1.90% | 17/48 | pass |
| node ms | +0.82% | 27/48 | pass |
| flat ms | -19.59% | 2/48 | pass |
| refresh ms | -0.54% | 6/16 | pass |
| warm ef=34 qps | +0.20% | 47/96 | pass |
| warm ef=34 p95_us | +0.40% | 51/96 | pass |
| warm ef=34 p99_us | +1.60% | 53/96 | pass |
| mixed ef=34 writer batches/s | +0.07% | 46/96 | pass |
| mixed ef=34 qps | -2.60% | 64/96 | FAIL |
| mixed ef=34 p95_us | +3.23% | 64/96 | pass |
| mixed ef=34 p99_us | +2.23% | 58/96 | pass |
| warm ef=96 qps | -0.75% | 54/96 | pass |
| warm ef=96 p95_us | +1.38% | 54/96 | pass |
| warm ef=96 p99_us | +2.35% | 53/96 | pass |
| mixed ef=96 writer batches/s | +0.16% | 44/96 | pass |
| mixed ef=96 qps | -0.11% | 50/96 | pass |
| mixed ef=96 p95_us | -0.65% | 44/96 | pass |
| mixed ef=96 p99_us | +0.20% | 49/96 | pass |
| Java ef=34 qps | +0.54% | 114/240 | pass |
| Java ef=34 p95_us | +0.15% | 122/240 | pass |
| Java ef=34 p99_us | -0.85% | 113/240 | pass |
| Java ef=96 qps | +0.69% | 116/240 | pass |
| Java ef=96 p95_us | -0.07% | 119/240 | pass |
| Java ef=96 p99_us | +0.16% | 122/240 | pass |
| sustained ef=34 qps | -1.17% | 6/12 | pass |
| sustained ef=34 p95_us | +1.81% | 7/12 | pass |
| sustained ef=34 p99_us | +0.55% | 6/12 | pass |
| sustained ef=96 qps | -0.59% | 7/12 | pass |
| sustained ef=96 p95_us | -0.14% | 6/12 | pass |
| sustained ef=96 p99_us | +0.84% | 6/12 | pass |
