"""Turns the model's proposed edits into a git diff, and refuses edits that would cheat."""

import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from healer.agent.schemas import PatchProposal
from healer.transform.workspace import git

# Only code that transforms data. Tests, thresholds and the contract are what a fix is
# measured against, so a patch may not touch them.
EDITABLE = re.compile(r"dbt/((models|macros)/([\w-]+/)*[\w-]+\.sql|seeds/[\w-]+\.csv)")

# dbt features that could switch off a test or model, or run extra statements.
FORBIDDEN = re.compile(r"enabled\s*=|severity|hook|run_query|env_var|statement\b", re.IGNORECASE)
FIXED_WINDOW = re.compile(r"20\d\d-\d\d-\d\d|raw_id\s*(not\s+)?(<|>|=|in\b|between)\s*\(?\d")


class BadPatch(Exception):
    """The proposal can't be used. The message goes back to the model."""


@contextmanager
def patched_worktree(workspace: Path, proposal: PatchProposal) -> Iterator[tuple[Path, str]]:
    """Yield a temporary checkout with the edits applied, and the resulting diff."""
    parent = Path(tempfile.mkdtemp(prefix="fix-"))
    tree = parent / "w"
    git(workspace, "worktree", "add", "-q", "--detach", str(tree))
    try:
        for edit in proposal.edits:
            _apply(tree, edit.path, edit.old_text, edit.new_text)
        diff = git(tree, "diff")
        if not diff:
            raise BadPatch("the edits change nothing")
        _check_added_lines(diff)
        git(workspace, "apply", "--check", "-", stdin=diff)
        yield tree, diff
    finally:
        git(workspace, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(parent, ignore_errors=True)


def _apply(tree: Path, path: str, old: str, new: str) -> None:
    if not EDITABLE.fullmatch(path):
        raise BadPatch(f"{path} may not be changed. Allowed: SQL models, macros and seed files")
    file = tree / path
    if not file.is_file():
        raise BadPatch(f"{path} does not exist")
    text = file.read_text(encoding="utf-8")
    found = text.count(old) if old else 0
    if found != 1:
        raise BadPatch(f"old_text occurs {found} times in {path}; it must occur exactly once")
    file.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def _check_added_lines(diff: str) -> None:
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            if match := FORBIDDEN.search(line):
                raise BadPatch(f"a fix may not use {match.group()!r}")
            if FIXED_WINDOW.search(line):
                raise BadPatch(
                    "a fix must solve the problem in general, not for fixed dates or rows"
                )
