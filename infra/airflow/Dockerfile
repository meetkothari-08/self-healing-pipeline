# Airflow with the healer package beside it. healer gets its own environment, because
# Airflow and dbt pin conflicting versions of shared libraries.
FROM apache/airflow:2.11.2-python3.12
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /app /workspace && chown 50000:0 /app /workspace
USER airflow
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

COPY --chown=50000:0 pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --group dbt --no-install-project
COPY --chown=50000:0 src ./src
RUN uv sync --frozen --no-dev --group dbt --no-editable
COPY airflow/dags /opt/airflow/dags
