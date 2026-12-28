from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

Action = Literal["code_fix", "runbook", "escalate"]


class RootCause(StrEnum):
    schema_drift = "schema_drift"
    type_change = "type_change"
    null_spike = "null_spike"
    duplicate_events = "duplicate_events"
    volume_drop = "volume_drop"
    code_regression = "code_regression"
    unknown = "unknown"


class Evidence(BaseModel):
    tool: str
    args_summary: str
    finding: str = Field(description="One factual sentence taken from the tool's output")


class Diagnosis(BaseModel):
    root_cause: RootCause
    affected_objects: list[str] = Field(
        description="Most important first, e.g. raw.recentchange.payload.user, stg_recentchange"
    )
    summary: str = Field(description="2-3 sentences in plain English")
    evidence: list[Evidence] = Field(min_length=2)
    blast_radius: list[str] = Field(description="Downstream models that are affected")
    started_at_estimate: datetime | None
    confidence: float = Field(ge=0, le=1)
    recommended_action: Action
    runbook_steps: list[str] | None


class Edit(BaseModel):
    path: str = Field(description="File to change, e.g. dbt/models/staging/stg_recentchange.sql")
    old_text: str = Field(description="Exact text to replace. It must occur once in the file")
    new_text: str


class PatchProposal(BaseModel):
    edits: list[Edit] = Field(min_length=1)
    explanation: str = Field(description="What the change does and why it is safe")
    rollback: str


class SandboxResult(BaseModel):
    passed: bool
    reason: str
    details: dict[str, Any] = Field(default_factory=dict)
