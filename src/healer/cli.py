"""Command line entry point. Docker services, Airflow and the Makefile all call this.

Commands import what they need themselves, so `healer record` works on a machine without a
Postgres driver and `healer --help` stays fast.
"""

import re
import secrets
from pathlib import Path
from typing import Annotated

import typer

from healer.common.logging import setup_logging
from healer.common.shutdown import stop_on_signals
from healer.settings import get_config, get_env, require_user_agent

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)
RunRef = Annotated[str | None, typer.Option(help="id of the scheduler run, kept with incidents")]


@app.callback()
def main(context: typer.Context) -> None:
    setup_logging(
        {"produce": "producer", "consume": "consumer"}.get(
            context.invoked_subcommand or "", context.invoked_subcommand or "healer"
        )
    )


# ---------- setup ----------


@app.command()
def init_env() -> None:
    """Create .env from .env.example with random passwords. Never overwrites an existing .env."""
    target = Path(".env")
    if target.exists():
        typer.echo(".env already exists; leaving it alone")
        return
    template = Path(".env.example").read_text(encoding="utf-8")
    filled = re.sub(
        r"^(\w+_PASSWORD|USER_HASH_SALT)=.*$",
        lambda m: f"{m.group(1)}={secrets.token_urlsafe(24)}",
        template,
        flags=re.MULTILINE,
    )
    target.write_text(filled, encoding="utf-8", newline="\n")
    typer.echo("created .env; now set WIKI_USER_AGENT to your own name and contact address")


@app.command()
def init_workspace() -> None:
    """Create the git checkout that the running pipeline uses for its dbt code."""
    from healer.transform.workspace import init_workspace as create

    path = get_env().pipeline_workspace
    typer.echo(f"{path}: {'created' if create(path) else 'already exists'}")


@app.command()
def deploy() -> None:
    """Copy dbt/ and config/ into the running pipeline, e.g. after merging a fix."""
    from healer.storage.db import connect, pipeline_lock
    from healer.transform.workspace import deploy as run

    env = get_env()
    with connect(env) as conn, pipeline_lock(conn):  # not while dbt is reading the files
        active = conn.execute("select 1 from chaos.injections where status = 'active'").fetchone()
        if active:
            raise typer.BadParameter("a benchmark trial is running; deploying would undo its fault")
        changed = run(env.pipeline_workspace)
    typer.echo("deployed" if changed else "already up to date")


# ---------- ingestion ----------


def _live_client(stop):
    import httpx

    from healer.ingest.sse import SSEClient

    source = get_config().source
    http = httpx.Client(
        headers={"User-Agent": require_user_agent(get_env())},
        timeout=httpx.Timeout(10, read=source.read_timeout_s),
    )
    return SSEClient(http, source.url, stop, source.backoff_base_s, source.backoff_max_s)


@app.command()
def produce() -> None:
    """Publish events to Kafka. PRODUCER_MODE picks live, record (live + save) or replay."""
    from healer.chaos.active import ActiveFaults
    from healer.common.heartbeat import Heartbeat
    from healer.ingest.kafka import ensure_topics
    from healer.ingest.producer import Counters, KafkaPublisher, make_kafka_producer, run_producer
    from healer.ingest.recording import RecordingWriter
    from healer.ingest.replay import replay_events
    from healer.storage.db import connect

    env, config, stop = get_env(), get_config(), stop_on_signals()
    ensure_topics(env.kafka_bootstrap, config.kafka)
    counters, recorder, client = Counters(), None, None
    if env.producer_mode == "replay":
        events = replay_events(env.replay_path, env.replay_speed, config.replay.max_gap_s, stop)
    else:
        client = _live_client(stop)
        events = client.events()
    if env.producer_mode == "record":
        recorder = RecordingWriter(config.recording.dir, config.recording.flush_interval_s)
    faults = ActiveFaults(lambda: connect(env), config.producer.fault_refresh_s)
    run_producer(
        events,
        counters,
        KafkaPublisher(
            make_kafka_producer(env.kafka_bootstrap),
            config.kafka,
            counters,
            mode="replay" if env.producer_mode == "replay" else "live",
            mutate=faults.mutate,
        ),
        recorder,
        Heartbeat("producer", lambda: connect(env), config.heartbeat.interval_s),
        config.producer.metrics_interval_s,
        reconnects=lambda: client.reconnects if client else 0,
        is_paused=faults.is_paused,
    )


@app.command()
def record(hours: Annotated[float, typer.Option(min=0.001)] = 3) -> None:
    """Save live events to disk only. Needs neither Kafka nor Postgres."""
    from healer.ingest.producer import Counters, run_producer
    from healer.ingest.recording import RecordingWriter

    config, stop = get_config(), stop_on_signals()
    client = _live_client(stop)
    run_producer(
        client.events(),
        Counters(),
        publisher=None,
        recorder=RecordingWriter(config.recording.dir, config.recording.flush_interval_s),
        heartbeat=None,
        metrics_interval_s=config.producer.metrics_interval_s,
        reconnects=lambda: client.reconnects,
        max_seconds=hours * 3600,
    )


@app.command()
def recordings() -> None:
    """List saved recordings with event counts."""
    from healer.ingest.recording import read_recording, recording_files

    total = 0
    for path in recording_files(get_config().recording.dir):
        count = sum(1 for _ in read_recording(path))
        total += count
        typer.echo(f"{path}  {count:>8,} events  {path.stat().st_size / 1e6:6.1f} MB")
    typer.echo(f"total {total:,} events")


@app.command()
def consume() -> None:
    """Load events from Kafka into raw.recentchange."""
    from healer.common.heartbeat import Heartbeat
    from healer.ingest.consumer import make_kafka_consumer, run_consumer
    from healer.ingest.kafka import ensure_topics
    from healer.storage.db import connect

    env, config, stop = get_env(), get_config(), stop_on_signals()
    ensure_topics(env.kafka_bootstrap, config.kafka)
    with connect(env) as conn:
        run_consumer(
            make_kafka_consumer(env.kafka_bootstrap, config.kafka),
            conn,
            config.kafka.topic,
            config.consumer,
            Heartbeat("consumer", lambda: connect(env), config.heartbeat.interval_s),
            stop,
        )


# ---------- scheduled jobs ----------


@app.command()
def dbt_build(run_ref: RunRef = None, full_refresh: bool = False) -> None:
    """Build and test all dbt models, and open incidents for what fails."""
    from healer import jobs

    if not jobs.dbt_build(get_env(), get_config(), run_ref, full_refresh).ok:
        raise typer.Exit(1)


@app.command()
def checks(run_ref: RunRef = None) -> None:
    """Run the data quality checks."""
    from healer import jobs

    jobs.quality_checks(get_env(), get_config(), run_ref)


@app.command()
def housekeeping() -> None:
    """Remove old raw rows, sandboxes and dbt artifacts."""
    from healer import jobs

    jobs.housekeeping(get_env(), get_config())


@app.command()
def scheduler() -> None:
    """Run dbt and the checks on schedule without Airflow, to save memory."""
    from healer import jobs

    jobs.run_scheduler(get_env(), get_config(), stop_on_signals())


# ---------- chaos ----------


@app.command()
def campaign(
    config: Annotated[Path, typer.Option(help="campaign file")],
    yes: Annotated[bool, typer.Option("--yes", help="don't ask before replacing raw")] = False,
) -> None:
    """Inject faults and record how the pipeline and the agent respond."""
    from healer.chaos.campaign import load_campaign
    from healer.chaos.runner import ChaosRunner

    if not yes:
        typer.confirm("This replaces all rows in raw with benchmark data. Continue?", abort=True)
    ChaosRunner(get_env(), get_config(), load_campaign(config)).run()


# ---------- agent ----------


@app.command()
def agent(model: Annotated[str | None, typer.Option(help="default: settings.yaml")] = None) -> None:
    """Wait for incidents and investigate them."""
    from healer.agent.runner import AgentRunner

    AgentRunner(get_env(), get_config(), model).run_forever(stop_on_signals())


# ---------- evaluation ----------


@app.command()
def evaluate(
    campaign_id: str,
    llm_baseline: Annotated[bool, typer.Option(help="also ask the LLM without tools")] = True,
) -> None:
    """Score a campaign and write eval/results/<campaign_id>/."""
    from healer.evaluation.evaluate import evaluate as run

    typer.echo(run(get_env(), get_config(), campaign_id, llm_baseline))
