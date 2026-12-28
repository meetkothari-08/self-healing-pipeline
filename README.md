# Self-Healing Data Pipeline

Data pipelines break all the time: a source renames a field, a deploy goes wrong, events stop arriving. Finding out why takes an engineer's time. This project streams live Wikipedia edits through a pipeline guarded by quality checks. When a check fails, an AI agent investigates like an on-call engineer, finds the root cause, and proposes a fix that has been tested in a sandbox. A person decides whether to merge it.

To find out whether this works, a chaos harness breaks the pipeline on purpose and scores every diagnosis against the known answer.

![Architecture](docs/images/architecture.svg)

## Results

**The agent has not been benchmarked yet**, so there are no accuracy, cost or time numbers here. They will come from `eval/results/` once the 100-trial campaign has run.

What has been measured is detection, without the agent, in a 10-trial dry run on 2026-12-27 ([full report](eval/results/detection_dry_run_v1/summary.md)):

| | Result |
|---|---|
| Faults detected | 9 of 9 (95% CI 70% to 100%) |
| False alarms in control trials | 0 of 1 |
| Time to detect | median 105 s, with the short benchmark schedule |
| Root cause found by the rule-based runbook | 9 of 9 |

The rule-based runbook solved all nine. With these six fault types, the agent can match simple rules on diagnosis but hardly beat them. What it could add is a tested fix, and answers for cases no rule covers. Neither has been measured yet. The dry run used an in-memory stand-in for Redpanda, so it doesn't prove that the Docker setup works.

## Quickstart

Needs Python 3.11+, Docker Desktop with about 8 GB of memory, uv and make. On Windows:

```
winget install Docker.DockerDesktop
winget install astral-sh.uv
winget install ezwinports.make
```

```
make setup          # installs dependencies, creates .env with random passwords
```

Set `WIKI_USER_AGENT` in `.env` to your own name and contact address, which Wikimedia asks for. Then:

```
make up             # pipeline, Airflow (localhost:8081) and dashboard (localhost:8501)
make up-light       # the same without Airflow, for laptops with 8 GB
make agent          # the agent. Needs LLM_API_KEY in .env and costs money
make down           # stop, keep the data
```

Airflow prints its admin password on first start (`make logs`). Postgres is on `localhost:5433`, so it can run next to a native install.

### Benchmark

```
make record HOURS=3                                        # real events to replay
make campaign CONFIG=config/campaigns/smoke_agent.yaml     # 7 trials, to check the setup
make eval CAMPAIGN=smoke_agent_v1
make campaign                                              # the full 100 trials
make eval CAMPAIGN=core_100_v1
```

A campaign replaces the rows in `raw`. It stops when it reaches the `max_total_cost_usd` in its file.

### Tests

`make test` runs the unit tests without network or database. `make test-int` starts a throwaway Postgres and tests loading, dbt, checks, database permissions, the dashboard, and a full agent run with a scripted LLM.

## How it works

1. **Pipeline.** The producer validates events and publishes them to Redpanda. The consumer loads them in small batches. Loading is idempotent: after a crash, messages are read again but never stored twice.
2. **Detection.** Checks on volume, freshness, schema, nulls and bot share, plus dbt tests. Failures become incidents, which are deduplicated and close by themselves.
3. **Diagnosis.** The agent uses 12 read-only tools: compare schemas between two time windows, run a guarded query, read a commit, and so on. It has fixed limits on calls, tokens, cost and time.
4. **Fix.** A patch is built on the faulty data and on clean data in a separate schema. Row counts, nulls and bot share must match raw. Then it becomes a pull request. Problems that code can't fix get a runbook.
5. **Evaluation.** Six fault types plus control trials without a fault, compared with a rule-based runbook and with the same LLM without tools.

The agent can't damage the pipeline even if it makes a mistake: its database role can only read, it can't edit tests or thresholds, and there is no merge code ([D-007](docs/decisions/D-007-agent-safety.md)).

## Design decisions

| | |
|---|---|
| [D-001](docs/decisions/D-001-redpanda.md) | Redpanda instead of Apache Kafka |
| [D-002](docs/decisions/D-002-postgres.md) | Postgres as the warehouse |
| [D-003](docs/decisions/D-003-airflow.md) | Airflow with LocalExecutor |
| [D-004](docs/decisions/D-004-append-only-raw.md) | Append-only raw, duplicates kept |
| [D-005](docs/decisions/D-005-record-replay.md) | Record and replay for evaluation |
| [D-006](docs/decisions/D-006-custom-checks.md) | Custom checks plus dbt tests |
| [D-007](docs/decisions/D-007-agent-safety.md) | Agent safety model |
| [D-008](docs/decisions/D-008-local-pr-mode.md) | Local PR mode for campaigns |
| [D-009](docs/decisions/D-009-scoring.md) | Scoring rules |

## Limitations

- The benchmark has six known fault types, one at a time. Real incidents are messier.
- Thresholds come from three hours of traffic. Nights, weekends and big news days may need other values.
- Everything runs on one laptop: one broker, one database, no replication.
- Events that arrive while the producer restarts are missed. Reconnects within a running producer do resume.
- Next steps: faults that overlap, late data, and learning from rejected pull requests.

## Privacy

Anonymous Wikipedia editors appear as IP addresses. Raw events keep them for 7 days. Models, dashboard, agent and reports only see salted hashes and masked text. Recordings are gitignored and must not be shared.
