from pathlib import Path

import pytest

from healer.chaos.campaign import load_campaign, plan_trials
from healer.chaos.ground_truth import ground_truth
from healer.chaos.mutators import duplicate_events, null_spike, schema_drift, type_change
from healer.chaos.patches import (
    HARMLESS,
    PATCH_DIR,
    apply_patch,
    commit_harmless_change,
    reset_workspace,
)
from healer.transform.workspace import git, head, init_workspace

EVENT = {"user": "Ada", "title": "T", "timestamp": 1767225600}


def test_mutators_change_only_what_they_should():
    original = dict(EVENT)
    assert schema_drift(EVENT, {"field": "user", "new_name": "username"}) == [
        {"username": "Ada", "title": "T", "timestamp": 1767225600}
    ]
    assert type_change(EVENT, {"field": "timestamp"})[0]["timestamp"] == "2026-01-01T00:00:00Z"
    assert null_spike(EVENT, {"field": "title"}) == [{**EVENT, "title": None}]
    assert duplicate_events(EVENT, {}) == [EVENT, EVENT]
    assert original == EVENT


def test_mutators_tolerate_events_without_the_field():
    assert schema_drift({"a": 1}, {"field": "user", "new_name": "x"}) == [{"a": 1}]
    assert type_change({"timestamp": None}, {"field": "timestamp"}) == [{"timestamp": None}]


@pytest.mark.parametrize("path", sorted(Path("config/campaigns").glob("*.yaml")), ids=str)
def test_campaigns_are_valid_and_reproducible(path):
    campaign = load_campaign(path)
    plan = plan_trials(campaign)
    assert plan == plan_trials(campaign)
    for trial in plan:
        truth = ground_truth(trial.fault, trial.params)
        assert (truth.root_cause is None) == (trial.fault == "none")


def test_main_campaign_has_100_trials():
    assert len(plan_trials(load_campaign(Path("config/campaigns/core_100.yaml")))) == 100


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    path = tmp_path_factory.mktemp("workspace")
    init_workspace(path)
    return path


@pytest.mark.parametrize("name", sorted(p.stem for p in PATCH_DIR.glob("*.patch")))
def test_patches_apply_after_a_harmless_commit_and_revert(workspace, name):
    clean = head(workspace)
    for path, _ in HARMLESS:  # make sure each possible harmless commit is covered
        commit_harmless_change(workspace, FixedChoice(path))
        apply_patch(workspace, name)
        history = git(workspace, "log", "--format=%an %s")
        assert "chaos" not in history.lower()  # nothing may give the answer away
        reset_workspace(workspace, clean)
    assert head(workspace) == clean
    assert git(workspace, "status", "--porcelain") == ""


class FixedChoice:
    """Stands in for random.Random and always picks the given file."""

    def __init__(self, path):
        self.path = path

    def choice(self, options):
        return next(option for option in options if option[0] == self.path)
