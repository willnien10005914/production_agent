# Multi-up PCB Failure Analysis

## Objective
Analyze failure patterns across panel positions and fixture channels.

## Procedure
1. Confirm station, time window, panel ID, and test-program version.
2. Retrieve normalized test results using approved tools.
3. Use the deterministic failure counts and distributions (never recompute them).
4. Identify repeated test-item failures across positions of the same panel.
5. Compare fixture-channel behavior ONLY when a valid channel mapping exists.
6. Review fixture history records that were retrieved.
7. Separate observed facts from possible causes.
8. Produce an evidence-linked report.

## Restrictions
- Do not assume board position maps directly to fixture channel.
- Do not declare root cause without engineering confirmation.
- Do not modify test programs or fixture settings.
- Do not stop or release production.
