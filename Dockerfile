FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" HOME=/tmp

# Dependencies first, so editing source code doesn't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --group dbt --group ui --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --group dbt --group ui --no-editable
COPY config ./config
COPY dbt ./dbt
COPY chaos ./chaos
COPY dashboard ./dashboard
COPY .streamlit ./.streamlit

# The same user as in the Airflow image, because both write to these folders.
RUN mkdir -p /workspace data eval && chown -R 50000:0 /workspace data eval
USER 50000:0
ENTRYPOINT ["healer"]
