# Results: detection_dry_run_v1

- Trials completed: 10 of 10
- Run: 2026-12-27 23:14 to 2026-12-27 23:39
- Agent model: no agent in this campaign
- Seed: 3

## Headline

| Metric | Result |
|---|---|
| Faults detected | 9/9 (100%, 95% CI 70%-100%) |
| False alarms in control trials | 0/1 (0%, 95% CI 0%-79%) |
| Root cause correct | not measured |
| Root cause and object correct | not measured |
| Action correct | not measured |
| Fix accepted (code-fix faults) | not measured |
| Time to detect | median 105 s, p90 153 s (n=9) |
| Time from detection to diagnosis | not measured |
| Time from detection to verified fix | not measured |
| LLM cost per incident | not measured |

## By fault

| Fault | Detected | Diagnosed | Action | Fixed | Median detection |
|---|---|---|---|---|---|
| code_regression | 4/4 | - | - | - | 96 s |
| duplicate_events | 1/1 | - | - | - | 150 s |
| null_spike | 1/1 | - | - | - | 153 s |
| schema_drift | 1/1 | - | - | - | 23 s |
| type_change | 1/1 | - | - | - | 103 s |
| volume_drop | 1/1 | - | - | - | 105 s |

## Compared with simpler approaches

| Approach | Root cause correct |
|---|---|
| Rule-based runbook | 9/9 (100%, 95% CI 70%-100%) |

## Trials that went wrong

None.
