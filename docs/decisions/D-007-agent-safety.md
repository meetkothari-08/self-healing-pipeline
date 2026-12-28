# D-007: Agent safety model

**Context.** An LLM decides which queries to run and writes code. It can make mistakes, and it reads text written by strangers (page titles, edit comments) that may try to give it instructions.

**Decision.** Safety never depends on the prompt. Each limit is enforced by something the model can't influence:

| Risk | Limit | Enforced by |
|---|---|---|
| Changing or deleting data | Role `agent_ro` can only read | Postgres |
| Slow or dangerous queries | One SELECT, 200 rows, 5 s, blocked functions | SQL guard, Postgres |
| Reading secrets or code outside the pipeline | Only `dbt/` and `config/` | Path check |
| Reading the benchmark's answers | No access to the `chaos` schema, campaign files or earlier agent runs | Postgres, workspace setup |
| Breaking real tables while testing a fix | Role `agent_sandbox` can only write to `sandbox_*` schemas | Postgres |
| Making a test pass by weakening it | Only models, macros and seeds can be edited | Patch check |
| Throwing away bad rows to make tests pass | Row counts are compared with raw | Sandbox |
| Shipping a bad fix | Pull requests only. There is no merge code | A person |
| Endless or expensive runs | Limits on tool calls, tokens, cost and time | Budget |

The model also doesn't choose the action. A rule maps the root cause to code fix, runbook or escalate.

**Consequences.**
- The SQL guard is the second line of defence. If it has a gap, the database role still can't write.
- Budgets are checked before each LLM call, so a run can pass a limit by at most one call.
- **Remaining risk:** the sandbox runs SQL written by the model. The role limits what it can touch, and the patch check blocks dbt hooks, but in production this belongs in a separate database.
