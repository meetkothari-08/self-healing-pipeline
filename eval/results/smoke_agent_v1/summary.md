# Results: smoke_agent_v1

- Trials completed: 7 of 7
- Run: 2026-12-28 16:56 to 2026-12-28 17:21
- Agent model: claude-haiku-5-5
- Seed: 7

## Headline

| Metric | Result |
|---|---|
| Faults detected | 6/6 (100%, 95% CI 61%-100%) |
| False alarms in control trials | 0/1 (0%, 95% CI 0%-79%) |
| Root cause correct | 6/6 (100%, 95% CI 61%-100%) |
| Root cause and object correct | 6/6 (100%, 95% CI 61%-100%) |
| Action correct | 6/6 (100%, 95% CI 61%-100%) |
| Fix accepted (code-fix faults) | 4/4 (100%, 95% CI 51%-100%) |
| Time to detect | median 122 s, p90 161 s (n=6) |
| Time from detection to diagnosis | median 39 s, p90 43 s (n=6) |
| Time from detection to verified fix | median 55 s, p90 67 s (n=4) |
| LLM cost per incident | median $0.0058, p90 $0.0095 (n=6) |

## By fault

| Fault | Detected | Diagnosed | Action | Fixed | Median detection |
|---|---|---|---|---|---|
| code_regression | 1/1 | 1/1 | 1/1 | 1/1 | 142 s |
| duplicate_events | 1/1 | 1/1 | 1/1 | 1/1 | 161 s |
| null_spike | 1/1 | 1/1 | 1/1 | - | 115 s |
| schema_drift | 1/1 | 1/1 | 1/1 | 1/1 | 53 s |
| type_change | 1/1 | 1/1 | 1/1 | 1/1 | 89 s |
| volume_drop | 1/1 | 1/1 | 1/1 | - | 129 s |

## What each fault was diagnosed as

| Actual \ diagnosed | code_regression | duplicate_events | null_spike | schema_drift | type_change | volume_drop |
|---|---|---|---|---|---|---|
| code_regression | 1 |  |  |  |  |  |
| duplicate_events |  | 1 |  |  |  |  |
| null_spike |  |  | 1 |  |  |  |
| schema_drift |  |  |  | 1 |  |  |
| type_change |  |  |  |  | 1 |  |
| volume_drop |  |  |  |  |  | 1 |

## Compared with simpler approaches

| Approach | Root cause correct |
|---|---|
| Agent with tools | 6/6 (100%, 95% CI 61%-100%) |
| Rule-based runbook | 6/6 (100%, 95% CI 61%-100%) |
| Same LLM without tools | 3/6 (50%, 95% CI 19%-81%) |

## Trials that went wrong

None.

## Review of a sample of fixes

1 fixes are waiting for review in `fix_review.csv`.
