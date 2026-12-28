"""The git checkout that the running pipeline uses for dbt/ and config/.

It is separate from the project repository. The chaos harness commits faulty code here,
the agent reads its history, and resetting it can't damage anyone's work.
"""

import shutil
import subprocess
from pathlib import Path

TRACKED = ("dbt", "config")


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "safe.directory=*", "-c", "core.autocrlf=false", *args],
        cwd=cwd,
        input=stdin.encode() if stdin is not None else None,
        capture_output=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout.decode("utf-8", "replace")


def init_workspace(workspace: Path, source: Path = Path(".")) -> bool:
    """Create the checkout from the project's dbt/ and config/. Returns False if it exists."""
    if (workspace / ".git").exists():
        return False
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / ".gitignore").write_text("target/\nlogs/\n.user.yml\n", newline="\n")
    git(workspace, "init", "-q", "-b", "main")
    git(workspace, "config", "user.name", "pipeline")
    git(workspace, "config", "user.email", "pipeline@localhost")
    deploy(workspace, source)
    return True


def deploy(workspace: Path, source: Path = Path(".")) -> bool:
    """Bring the running pipeline up to date with the project. Returns False if it already is."""
    # The campaign files list the faults of the benchmark, so the agent must not see them.
    ignore = shutil.ignore_patterns("target", "logs", "dbt_packages", ".user.yml", "campaigns")
    for name in TRACKED:
        shutil.rmtree(workspace / name, ignore_errors=True)  # so deleted files disappear too
        shutil.copytree(source / name, workspace / name, ignore=ignore)
    git(workspace, "add", "-A")
    if not git(workspace, "status", "--porcelain"):
        return False
    git(workspace, "commit", "-q", "-m", "Deploy pipeline code")
    return True


def head(workspace: Path) -> str:
    return git(workspace, "rev-parse", "HEAD").strip()
