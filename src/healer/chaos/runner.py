"""Runs a campaign: break the pipeline, watch what happens, repair it, repeat."""

import logging
import random
import time
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from healer.chaos.baseline import load_baseline, restore_baseline
from healer.chaos.campaign import Campaign, PlannedTrial, plan_trials
from healer.chaos.ground_truth import GroundTruth, ground_truth
from healer.chaos.patches import apply_patch, commit_harmless_change, reset_workspace
from healer.jobs import dbt_build, quality_checks
from healer.settings import Config, Env
from healer.storage.db import connect, pipeline_lock
from healer.transform.workspace import head

log = logging.getLogger(__name__)


class ChaosRunner:
    def __init__(self, env: Env, config: Config, campaign: Campaign) -> None:
        if env.settings_profile != "eval":
            raise ValueError("campaigns replace the data in raw; set SETTINGS_PROFILE=eval first")
        self._env, self._config, self._campaign = env, config, campaign
        self._conn = connect(env)
        self._conn.autocommit = True
        self._clean_commit = head(env.pipeline_workspace)

    # ---------- campaign ----------

    def run(self) -> None:
        """Run all trials. If interrupted, running the same campaign again continues it."""
        campaign = self._campaign
        self.ensure_campaign()
        done = {
            seq
            for (seq,) in self._conn.execute(
                "select seq from chaos.injections where campaign_id = %s and status = 'reverted'",
                (campaign.campaign_id,),
            )
        }
        plan = plan_trials(campaign)
        status = "finished"
        for trial in plan:
            if trial.seq in done:
                continue
            if self._total_cost() >= campaign.max_total_cost_usd:
                log.warning("stopping: the campaign's cost limit is reached")
                status = "budget_exceeded"
                break
            log.info("trial %d/%d: %s %s", trial.seq + 1, len(plan), trial.fault, trial.params)
            self.run_trial(trial)
        self._conn.execute(
            "update chaos.campaigns set status = %s, finished_at = now(), total_cost_usd = %s "
            "where campaign_id = %s",
            (status, self._total_cost(), campaign.campaign_id),
        )
        self.clean_up()

    def ensure_campaign(self) -> None:
        """Register the campaign, undo any interrupted trial and load the clean baseline."""
        campaign = self._campaign
        self._recover_from_crash()
        self._conn.execute(
            "insert into chaos.campaigns (campaign_id, config, started_at, status) "
            "values (%s, %s, now(), 'running') "
            "on conflict (campaign_id) do update set status = 'running'",
            (campaign.campaign_id, Jsonb(campaign.model_dump())),
        )
        loaded = load_baseline(self._conn, self._env.replay_path, campaign.baseline_min)
        log.info("baseline holds %d clean events", loaded)

    def _recover_from_crash(self) -> None:
        """A trial that was active when the runner died is undone and will be run again."""
        row = self._conn.execute(
            "update chaos.injections set status = 'failed', end_at = now() "
            "where status in ('scheduled', 'active') returning pre_trial_commit"
        ).fetchone()
        if row:
            log.warning("cleaning up after an interrupted trial")
            self._clean_commit = row[0]
            reset_workspace(self._env.pipeline_workspace, row[0])

    def _total_cost(self) -> float:
        (cost,) = self._conn.execute(
            """
            select coalesce(sum(r.cost_usd), 0)::float from ops.agent_runs r
            join chaos.injections i on r.started_at between i.start_at and i.end_at
            where i.campaign_id = %s
            """,
            (self._campaign.campaign_id,),
        ).fetchone()
        return cost

    # ---------- one trial ----------

    def run_trial(self, trial: PlannedTrial) -> UUID:
        rng = random.Random(f"{self._campaign.seed}/{trial.seq}")
        truth = ground_truth(trial.fault, trial.params)
        trial_id = uuid4()
        status = "failed"
        try:
            self._prepare(rng)
            # The answer is on record before the fault exists, so it can't be adjusted later.
            self._record(trial_id, trial, truth)
            start = self._activate(trial_id, trial)
            if trial.fault == "none":
                self._observe_control(start)
            elif self._wait_for_detection(start, truth):
                if self._campaign.use_agent:
                    self._wait_for_agent(start)
            status = "reverted"
        finally:
            self._revert(trial_id, status)
        return trial_id

    def clean_up(self) -> None:
        """Remove the last trial's bad events. dbt would fail on some of them for days."""
        with connect(self._env) as conn, pipeline_lock(conn):
            restore_baseline(conn)

    def _prepare(self, rng: random.Random) -> None:
        """Clean code, clean data, and every check passing."""
        reset_workspace(self._env.pipeline_workspace, self._clean_commit)
        commit_harmless_change(self._env.pipeline_workspace, rng)
        for attempt in range(3):
            self.clean_up()
            build = dbt_build(self._env, self._config, "manual", full_refresh=True)
            opened = quality_checks(self._env, self._config, "manual")
            if build.ok and not opened:
                return
            log.warning("pipeline is not healthy yet (attempt %d): %s", attempt + 1, opened)
            time.sleep(20)
        raise RuntimeError("could not reach a healthy state before the trial")

    def _record(self, trial_id: UUID, trial: PlannedTrial, truth: GroundTruth) -> None:
        self._conn.execute(
            """
            insert into chaos.injections (trial_id, campaign_id, seq, fault, params,
                expected_root_cause, expected_action, expected_objects, expected_checks,
                status, pre_trial_commit)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'scheduled', %s)
            """,
            (
                trial_id,
                self._campaign.campaign_id,
                trial.seq,
                trial.fault,
                Jsonb(trial.params),
                truth.root_cause,
                truth.action,
                truth.objects,
                truth.checks,
                self._clean_commit,
            ),
        )

    def _activate(self, trial_id: UUID, trial: PlannedTrial) -> datetime:
        if trial.fault == "code_regression":
            apply_patch(self._env.pipeline_workspace, trial.params["patch"])
        return self._conn.execute(
            "update chaos.injections set status = 'active', start_at = clock_timestamp() "
            "where trial_id = %s returning start_at",
            (trial_id,),
        ).fetchone()[0]

    def _observe_control(self, start: datetime) -> None:
        self._wait(lambda: self._incidents(start), self._campaign.control_s)
        if self._campaign.use_agent and self._incidents(start):
            self._wait_for_agent(start)  # a false alarm costs an agent run; record that too

    def _wait_for_detection(self, start: datetime, truth: GroundTruth) -> bool:
        found = self._wait(
            lambda: set(self._incidents(start)) & set(truth.checks),
            self._campaign.detection_timeout_s,
        )
        log.info("detected by %s", sorted(found) if found else "nothing (timeout)")
        return bool(found)

    def _wait_for_agent(self, start: datetime) -> None:
        def finished_run():
            return self._conn.execute(
                "select run_id, status from ops.agent_runs "
                "where started_at >= %s and finished_at is not null order by started_at limit 1",
                (start,),
            ).fetchone()

        run = self._wait(finished_run, self._campaign.agent_timeout_s)
        log.info("agent run: %s", run if run else "none finished (timeout)")

    def _revert(self, trial_id: UUID, status: str) -> None:
        self._conn.execute(
            "update chaos.injections set status = %s, end_at = clock_timestamp() "
            "where trial_id = %s",
            (status, trial_id),
        )
        reset_workspace(self._env.pipeline_workspace, self._clean_commit)
        # Wait until the producer has noticed and the consumer has stored the last bad
        # events. The next trial's clean start then removes them.
        config = self._config
        time.sleep(config.producer.fault_refresh_s + config.consumer.batch_seconds + 3)

    def _incidents(self, start: datetime) -> list[str]:
        """Names of checks that opened an incident since the start."""
        rows = self._conn.execute(
            "select check_name from ops.incidents where opened_at >= %s", (start,)
        )
        return [name for (name,) in rows]

    @staticmethod
    def _wait(condition: Callable, timeout_s: float):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if result := condition():
                return result
            time.sleep(2)
        return None
