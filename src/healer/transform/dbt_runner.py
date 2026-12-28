"""Runs dbt as a subprocess and keeps its artifacts."""

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from healer.settings import Env

ARTIFACTS = Path("data/dbt_artifacts")


@dataclass(frozen=True)
class DbtRun:
    run_id: str
    ok: bool
    results: list[dict[str, Any]]  # run_results.json, one entry per model or test
    output: str
    artifacts: Path


def run_dbt(
    env: Env,
    project_dir: Path,
    artifacts_root: Path = ARTIFACTS,
    target: str = "dev",
    sandbox_schema: str | None = None,
    variables: dict[str, str] | None = None,
    full_refresh: bool = False,
    timeout_s: float = 600,
) -> DbtRun:
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")[:-3] + f"-{target}"
    artifacts = (artifacts_root / run_id).absolute()
    artifacts.mkdir(parents=True)
    project_dir = project_dir.absolute()
    target_path = project_dir / "target"
    # A leftover file from the previous run must never be mistaken for this run's result.
    (target_path / "run_results.json").unlink(missing_ok=True)

    command = [sys.executable, "-m", "dbt.cli.main", "--no-use-colors", "build"]
    command += ["--target", target, "--project-dir", str(project_dir)]
    command += ["--profiles-dir", str(project_dir), "--log-path", str(artifacts)]
    if variables:
        command += ["--vars", json.dumps(variables)]
    if full_refresh:
        command.append("--full-refresh")

    process = subprocess.run(
        command,
        env=_dbt_env(env, target, sandbox_schema),
        cwd=project_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout_s,
    )
    output = process.stdout.decode("utf-8", "replace")
    for name in ("run_results.json", "manifest.json"):
        if (target_path / name).exists():
            shutil.copy(target_path / name, artifacts / name)
    (artifacts / "output.log").write_text(output, encoding="utf-8")

    results_file = artifacts / "run_results.json"
    results = []
    if results_file.exists():
        results = json.loads(results_file.read_text(encoding="utf-8"))["results"]
    return DbtRun(run_id, process.returncode == 0, results, output, artifacts)


def _dbt_env(env: Env, target: str, sandbox_schema: str | None) -> dict[str, str]:
    """Pass only the password this target needs. dbt hides DBT_ENV_SECRET_* in its logs."""
    result = {k: v for k, v in os.environ.items() if not k.endswith(("_PASSWORD", "_API_KEY"))}
    result |= {
        "POSTGRES_HOST": env.postgres_host,
        "POSTGRES_PORT": str(env.postgres_port),
        "POSTGRES_DB": env.postgres_db,
        "PYTHONUTF8": "1",
    }
    if target == "sandbox":
        result["DBT_ENV_SECRET_SANDBOX_PASSWORD"] = env.agent_sandbox_password.get_secret_value()
        result["DBT_SANDBOX_SCHEMA"] = sandbox_schema or "sandbox_unset"
    else:
        result["DBT_ENV_SECRET_WRITER_PASSWORD"] = env.pipeline_writer_password.get_secret_value()
    return result


def latest_artifact(name: str, artifacts_root: Path = ARTIFACTS) -> Path | None:
    """The newest copy of an artifact from the real pipeline (sandbox runs don't count)."""
    found = sorted(artifacts_root.glob(f"*-dev/{name}"))
    return found[-1] if found else None
