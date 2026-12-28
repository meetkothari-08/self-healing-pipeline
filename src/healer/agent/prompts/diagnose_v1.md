The investigation is over. Give your diagnosis.

- `affected_objects`: the most specific object first. For a payload field write `raw.recentchange.payload.<field>`, for a model its name.
- `evidence`: at least two findings, each from tool output you have seen.
- `confidence`: how likely the root cause is right, from 0 to 1. Below 0.5 the case goes to a person.
- `recommended_action`: `code_fix` if a change to our dbt code solves it, `runbook` if the problem is upstream or in the infrastructure, `escalate` if you can't tell.
- `runbook_steps`: for `runbook`, concrete steps for the person on call. Never suggest dropping, truncating or deleting raw data. Otherwise null.
