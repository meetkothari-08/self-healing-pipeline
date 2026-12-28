"""Loads secrets and host names from .env, and tunable behaviour from config/settings.yaml."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    wiki_user_agent: str = ""
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433
    postgres_db: str = "pipeline"
    pipeline_writer_password: SecretStr = SecretStr("")
    agent_ro_password: SecretStr = SecretStr("")
    agent_sandbox_password: SecretStr = SecretStr("")
    kafka_bootstrap: str = "127.0.0.1:19092"
    producer_mode: Literal["live", "record", "replay"] = "live"
    replay_speed: float = 1
    replay_path: Path = Path("data/recordings")
    settings_profile: Literal["live", "eval"] = "live"
    # The running pipeline uses its own git checkout of dbt/ and config/, so that code
    # faults can be committed and reverted without touching the project repository.
    pipeline_workspace: Path = Path("data/workspace")
    pr_mode: Literal["local", "github"] = "local"
    github_repo: str = ""
    github_token: SecretStr = SecretStr("")
    llm_api_key: SecretStr = SecretStr("")


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in settings.yaml should be an error


class SourceConfig(Section):
    url: str
    read_timeout_s: float
    backoff_base_s: float
    backoff_max_s: float


class KafkaConfig(Section):
    topic: str
    dlq_topic: str
    partitions: int
    retention_hours: int
    consumer_group: str
    session_timeout_s: int


class ProducerConfig(Section):
    metrics_interval_s: float
    fault_refresh_s: float


class RecordingConfig(Section):
    dir: Path
    flush_interval_s: float


class ReplayConfig(Section):
    max_gap_s: float


class ConsumerConfig(Section):
    batch_seconds: float
    batch_max_rows: int


class HeartbeatConfig(Section):
    interval_s: float


class ScheduleConfig(Section):
    dbt_min: int
    checks_min: int


class IncidentsConfig(Section):
    auto_resolve_after_passes: int
    correlation_window_min: float


class Price(Section):
    input: float
    output: float


class AgentConfig(Section):
    provider: str
    model: str
    compare_model: str
    effort: str
    poll_s: float
    settle_s: float
    max_tool_calls: int
    max_tokens: int
    max_cost_usd: float
    max_wall_s: float
    max_patch_attempts: int
    escalate_below_confidence: float
    prices_per_mtok: dict[str, Price]
    cache_read_multiplier: float
    cache_write_multiplier: float


class SandboxConfig(Section):
    window_before_min: float
    clean_from_min: float
    clean_to_min: float
    min_rows: int
    min_row_retention: float


class RetentionConfig(Section):
    raw_days: int
    sandbox_hours: int


class Config(Section):
    source: SourceConfig
    kafka: KafkaConfig
    producer: ProducerConfig
    recording: RecordingConfig
    replay: ReplayConfig
    consumer: ConsumerConfig
    heartbeat: HeartbeatConfig
    schedule: ScheduleConfig
    checks: dict[str, dict[str, Any]]  # thresholds per check, see quality/checks.py
    incidents: IncidentsConfig
    agent: AgentConfig
    sandbox: SandboxConfig
    retention: RetentionConfig


@lru_cache
def get_env() -> Env:
    return Env()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(profile: str, path: Path = Path("config/settings.yaml")) -> Config:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    profiles = data.pop("profiles")
    return Config.model_validate(deep_merge(data, profiles[profile]))


@lru_cache
def get_config() -> Config:
    return load_config(get_env().settings_profile)


def require_user_agent(env: Env) -> str:
    """Wikimedia asks clients to identify themselves, so refuse to run with the placeholder."""
    agent = env.wiki_user_agent.strip()
    if not agent or "you@example.com" in agent:
        raise ValueError("Set WIKI_USER_AGENT in .env to your own name and contact address")
    return agent
