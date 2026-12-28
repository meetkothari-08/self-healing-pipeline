"""Campaign files: which faults to inject, how often, in what order."""

import random
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict


class TrialGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fault: str
    count: int
    params_choices: list[dict[str, Any]] = [{}]


class Campaign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_id: str
    seed: int
    use_agent: bool = True
    max_total_cost_usd: float
    baseline_min: float = 30
    detection_timeout_s: float = 600
    agent_timeout_s: float = 360
    control_s: float = 300  # how long a control trial is watched for false alarms
    trials: list[TrialGroup]


class PlannedTrial(BaseModel):
    seq: int
    fault: str
    params: dict[str, Any]


def load_campaign(path: Path) -> Campaign:
    return Campaign.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def plan_trials(campaign: Campaign) -> list[PlannedTrial]:
    """The same seed always gives the same trials in the same order."""
    chosen = [
        (group.fault, group.params_choices[i % len(group.params_choices)])
        for group in campaign.trials
        for i in range(group.count)
    ]
    random.Random(campaign.seed).shuffle(chosen)
    return [PlannedTrial(seq=i, fault=f, params=p) for i, (f, p) in enumerate(chosen)]
