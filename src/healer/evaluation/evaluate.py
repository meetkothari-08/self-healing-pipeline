import shutil
from pathlib import Path

from psycopg.rows import dict_row

from healer.agent.graph import load_prompt
from healer.chaos.campaign import Campaign, plan_trials
from healer.evaluation.baselines import llm_without_tools, rule_based_answer
from healer.evaluation.report import write_report
from healer.evaluation.scoring import load_trials, score_campaign
from healer.llm.client import start_conversation
from healer.settings import Config, Env
from healer.storage.db import connect


def evaluate(env: Env, config: Config, campaign_id: str, with_llm_baseline: bool) -> Path:
    """Score a campaign, run the baselines and write the report."""
    with connect(env) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(
                "select * from chaos.campaigns where campaign_id = %s", (campaign_id,)
            ).fetchone()
        if row is None:
            raise ValueError(f"no campaign {campaign_id}")
        campaign = Campaign.model_validate(row["config"])
        trials = load_trials(conn, campaign_id)
        scores = score_campaign(conn, row["config"], trials)
        baselines = {
            "Rule-based runbook": {
                str(t["trial_id"]): rule_based_answer(conn, t) for t in trials if t["incidents"]
            }
        }
        models = sorted({t["run"]["model"] for t in trials if t["run"]})
        if with_llm_baseline:
            agent, model = config.agent, models[0] if models else config.agent.model
            answers = llm_without_tools(
                conn,
                trials,
                lambda: start_conversation(
                    agent.provider, env.llm_api_key.get_secret_value(), model, agent.effort,
                    load_prompt("investigate"),
                ),
                model,
                agent,
                Path(f"eval/runs/{campaign_id}/llm_without_tools.jsonl"),
            )  # fmt: skip
            baselines["Same LLM without tools"] = {k: a["root_cause"] for k, a in answers.items()}
    for trial in trials:  # keep each run's report, patch and PR text next to its trial
        if trial["run"]:
            source = Path(trial["run"]["report_path"]).parent
            target = Path(f"eval/runs/{campaign_id}/{trial['trial_id']}")
            if source.exists():
                shutil.copytree(source, target, dirs_exist_ok=True)
    meta = {
        "planned": len(plan_trials(campaign)),
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "models": models,
        "seed": campaign.seed,
    }
    return write_report(campaign_id, meta, scores, baselines)
