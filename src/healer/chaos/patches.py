"""Code faults: known-bad patches committed to the pipeline's workspace."""

import random
from pathlib import Path

import yaml
from pydantic import BaseModel

from healer.transform.workspace import git

PATCH_DIR = Path("chaos/patches")


class PatchInfo(BaseModel):
    commit_message: str
    affected_model: str
    expected_failing_checks: list[str]
    reference_fix: str


def load_patch(name: str) -> PatchInfo:
    text = (PATCH_DIR / f"{name}.yaml").read_text(encoding="utf-8")
    return PatchInfo.model_validate(yaml.safe_load(text))


def apply_patch(workspace: Path, name: str) -> str:
    """Commit a bad patch. It must look like ordinary work: if the author were "chaos-bot",
    the agent could find every code regression just by reading names."""
    git(workspace, "apply", "-", stdin=(PATCH_DIR / f"{name}.patch").read_text(encoding="utf-8"))
    return _commit(workspace, load_patch(name).commit_message)


HARMLESS = [
    ("dbt/models/marts/fct_edits_hourly.sql", "Grain: one row per hour and wiki."),
    ("dbt/models/marts/fct_edits_5min.sql", "Grain: one row per bucket, wiki and event type."),
    ("dbt/models/marts/fct_top_pages_hourly.sql", "Used by the dashboard's top pages list."),
    ("dbt/models/intermediate/int_edits_enriched.sql", "Owner: data platform."),
    ("dbt/models/staging/stg_recentchange.sql", "Source: Wikimedia recentchange stream."),
]


def commit_harmless_change(workspace: Path, rng: random.Random) -> str:
    """Add a comment to a random model. Every trial gets one, so that the mere existence of
    a recent commit doesn't reveal that the fault is a code regression."""
    path, comment = rng.choice(HARMLESS)
    file = workspace / path
    text = file.read_text(encoding="utf-8")
    file.write_text(f"{text}-- {comment}\n", encoding="utf-8", newline="\n")
    return _commit(workspace, f"Document {Path(path).stem}")


def reset_workspace(workspace: Path, commit: str) -> None:
    git(workspace, "reset", "-q", "--hard", commit)
    git(workspace, "clean", "-qfd", "dbt", "config")


def _commit(workspace: Path, message: str) -> str:
    git(workspace, "add", "-A")
    git(workspace, "commit", "-q", "-m", message)
    return git(workspace, "rev-parse", "HEAD").strip()
