# Sustained mixed search at ef=96

[Paired results](ef96.md) · [Extended SDK checks](comparison.md) · [Replay](replay.md) · [DEEP benchmarks](../linux-x64-live/README.md)

The previous comparison of v0.1.10 with v0.1.9 flagged a 2.50% median
throughput loss in 48 sustained mixed windows. Its 24 fixed-placement
pairs showed a smaller 0.76% loss. Repeating that comparison in both
worker orders gave changes in opposite directions. This makes the
original effect hard to distinguish from scheduling variation.

Candidate `78138df` uses one distance-bound comparison per probe to
locate the likely insertion point, then resolves ambiguous ordering
with the existing comparison. It beat each release in both run orders.
Across 24 pairs against v0.1.10, median paired QPS rose 2.94% with a
descriptive 95% bootstrap interval of +0.57% to +5.34%. Search p95
fell 3.84% and p99 fell 1.79%. The writer completed 0.18% more batches
per second, with an interval spanning zero. The separate 24 direct
pairs against v0.1.9 gave +5.71% QPS (+2.93% to +9.53%).

Each reader held a 50,000-row snapshot. The writer synced batches of
eight distant rows with a two-millisecond pause between batches. Each
window lasted at least five seconds and completed whole passes over
2,048 queries. The workers verified identical ranked IDs and squared
distances, checked the final row count and refreshed both read sessions
outside timing. All builds reached 100% recall@10 at ef=96 on this
synthetic fixture. The [DEEP comparison](../linux-x64-live/README.md)
uses separately calibrated widths for 95% and 99% recall and measures
refresh while reads and writes overlap.

The four files named `current-*` and `prior-*` contain the reported
pairs. An early exploratory build loaded its baseline library through
the build system's search path. Those runs compared the baseline with
itself and are excluded. The harness now hashes the actual mapped engine
and checks it against the requested package. The replay checks the
recorded hashes against the [current](../linux-x64-live/build.sha256)
and [previous](../../v0.1.10/linux-x64-live/build.sha256) build manifests.

## Independent SDK controls

On another pair of physical cores, the [release performance checks](comparison.md)
passed. The 96 short Python mixed pairs at ef=96 gave +3.78% QPS, −4.53%
p95 and −1.85% p99. Twelve additional sustained pairs per width gave
+4.14% QPS at ef=96 and −1.07% at ef=34. The corresponding writer
rates changed by +0.11% and +0.17%. These pairs are separate from the
two-order study above.

Java and Node ran 240 warm search pairs per width with the same ranked
IDs and distances. At ef=96, p95 fell 3.83% for Java and 3.68% for Node.
Equal-input 512-row batch times fell 1.26% for Python, 0.80% for Node
and 1.81% for flat Node input. The shorter flat comparison uses nested
rows for the baseline, so its larger change includes input format.
The 16 isolated refresh and catch-up pairs gave −0.25% and −1.21%.
