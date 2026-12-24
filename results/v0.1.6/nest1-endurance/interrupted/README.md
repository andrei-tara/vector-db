# Interrupted v0.1.4 and v0.1.6 run

The nest1 user services stopped at 20:02 UTC on December 24. The host subsequently rebooted. The [baseline](baseline.log) and [candidate](candidate.log) reached 208,576 rows at the last full checkpoint on CPUs 33 and 34. Neither worker reported a missed recall target.

Separate SDK processes on the host reopened [the baseline with 209,488 rows](baseline-inspect.json) and [the candidate with 209,520 rows](candidate-inspect.json). Both stores included every checkpointed row and had zero partial bytes. The inspector checked the IDs, tags, appended vector values, frame alignment and checksums. Only the last checkpoint supplies a count of confirmed rows before the interruption.

A container restart initially failed before the worker ran because the native library was outside the mounted Python directory. Repeating the inspections with the complete read-only build directories returned the same counts. A new 12-hour comparison started in a separate directory. No time from this attempt counts toward it.
