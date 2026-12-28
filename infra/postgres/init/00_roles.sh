#!/bin/sh
# Creates login roles and the Airflow metadata database.
# Postgres runs this folder once, when the data volume is empty.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v writer_pw="$PIPELINE_WRITER_PASSWORD" \
  -v ro_pw="$AGENT_RO_PASSWORD" \
  -v sandbox_pw="$AGENT_SANDBOX_PASSWORD" \
  -v airflow_pw="$AIRFLOW_DB_PASSWORD" <<'SQL'
create role pipeline_writer login password :'writer_pw';   -- consumer, dbt, checks, chaos runner
create role agent_ro        login password :'ro_pw';       -- agent investigation: SELECT only
create role agent_sandbox   login password :'sandbox_pw';  -- agent fix testing: sandbox_* only
create role airflow         login password :'airflow_pw';
create database airflow owner airflow;
SQL
