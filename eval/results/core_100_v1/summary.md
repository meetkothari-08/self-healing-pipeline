# Results: core_100_v1

- Trials completed: 100 of 100
- Run: 2026-12-28 17:25 to 2026-12-28 23:00
- Agent model: claude-haiku-5-5
- Seed: 42

## Headline

| Metric | Result |
|---|---|
| Faults detected | 84/84 (100%, 95% CI 96%-100%) |
| False alarms in control trials | 0/16 (0%, 95% CI 0%-19%) |
| Root cause correct | 84/84 (100%, 95% CI 96%-100%) |
| Root cause and object correct | 84/84 (100%, 95% CI 96%-100%) |
| Action correct | 84/84 (100%, 95% CI 96%-100%) |
| Fix accepted (code-fix faults) | 51/56 (91%, 95% CI 81%-96%) |
| Time to detect | median 104 s, p90 151 s (n=84) |
| Time from detection to diagnosis | median 39 s, p90 47 s (n=84) |
| Time from detection to verified fix | median 50 s, p90 69 s (n=51) |
| LLM cost per incident | median $0.0059, p90 $0.0109 (n=84) |

## By fault

| Fault | Detected | Diagnosed | Action | Fixed | Median detection |
|---|---|---|---|---|---|
| code_regression | 14/14 | 14/14 | 14/14 | 14/14 | 108 s |
| duplicate_events | 14/14 | 14/14 | 14/14 | 9/14 | 110 s |
| null_spike | 14/14 | 14/14 | 14/14 | - | 114 s |
| schema_drift | 14/14 | 14/14 | 14/14 | 14/14 | 40 s |
| type_change | 14/14 | 14/14 | 14/14 | 14/14 | 90 s |
| volume_drop | 14/14 | 14/14 | 14/14 | - | 110 s |

## What each fault was diagnosed as

| Actual \ diagnosed | code_regression | duplicate_events | null_spike | schema_drift | type_change | volume_drop |
|---|---|---|---|---|---|---|
| code_regression | 14 |  |  |  |  |  |
| duplicate_events |  | 14 |  |  |  |  |
| null_spike |  |  | 14 |  |  |  |
| schema_drift |  |  |  | 14 |  |  |
| type_change |  |  |  |  | 14 |  |
| volume_drop |  |  |  |  |  | 14 |

## Compared with simpler approaches

| Approach | Root cause correct |
|---|---|
| Agent with tools | 84/84 (100%, 95% CI 96%-100%) |
| Rule-based runbook | 79/84 (94%, 95% CI 87%-97%) |
| Same LLM without tools | 38/84 (45%, 95% CI 35%-56%) |

## Trials that went wrong

| Trial | Fault | Parameters | What happened |
|---|---|---|---|
| 15 | duplicate_events | {'rate': 0.2} | right diagnosis, but no accepted fix (run budget_exceeded) |
| 35 | duplicate_events | {'rate': 0.2} | right diagnosis, but no accepted fix (run budget_exceeded) |
| 37 | duplicate_events | {'rate': 0.2} | right diagnosis, but no accepted fix (run fix_failed) |
| 51 | duplicate_events | {'rate': 0.2} | right diagnosis, but no accepted fix (run fix_failed) |
| 53 | duplicate_events | {'rate': 0.2} | right diagnosis, but no accepted fix (run failed) |

## Review of a sample of fixes

The owner agrees with the automatic verdict on 11/11 (100%, 95% CI 74%-100%).
