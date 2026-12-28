"""Three small DAGs. The logic lives in the healer package; Airflow only schedules it."""

import os
from datetime import datetime, timedelta

import yaml
from airflow.operators.bash import BashOperator

from airflow import DAG

with open("/app/config/settings.yaml") as file:
    settings = yaml.safe_load(file)
profile = settings["profiles"][os.environ.get("SETTINGS_PROFILE", "live")]
schedule = {**settings["schedule"], **profile.get("schedule", {})}

DAGS = {
    "dbt_build": (timedelta(minutes=schedule["dbt_min"]), "healer dbt-build"),
    "quality_checks": (timedelta(minutes=schedule["checks_min"]), "healer checks"),
    "housekeeping": (timedelta(hours=1), "healer housekeeping"),
}

for name, (interval, command) in DAGS.items():
    with DAG(
        dag_id=name,
        schedule=interval,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,  # a slow run delays the next one instead of overlapping it
        is_paused_upon_creation=False,
        default_args={"execution_timeout": timedelta(minutes=10)},
    ) as dag:
        ref = "" if name == "housekeeping" else " --run-ref '{{ run_id }}'"
        BashOperator(
            task_id=name,
            bash_command=f"cd /app && /app/.venv/bin/{command}{ref}",
            append_env=True,
        )
    globals()[name] = dag
