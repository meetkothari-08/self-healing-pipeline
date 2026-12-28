# D-003: Airflow with LocalExecutor

**Context.** dbt and the quality checks must run on a schedule, with retries and a history.

**Options.** (a) Airflow. (b) Dagster, already used in the SEC project. (c) cron or a small loop.

**Decision.** Airflow, because it is what most data teams run. LocalExecutor with Postgres as the metadata database needs no Celery or Redis. Three small DAGs call the same CLI commands a person would, so no logic lives in Airflow.

**Consequences.**
- healer has its own Python environment inside the Airflow image, because Airflow and dbt pin conflicting library versions.
- `airflow standalone` runs everything in one container. That is fine for a laptop, not for production.
- Airflow uses about 2 GB of memory (measured). `healer scheduler` runs the same jobs without it, for small laptops and for campaigns. Never run both.
- dbt and the checks take a shared database lock, so a check never reads half-built tables.
