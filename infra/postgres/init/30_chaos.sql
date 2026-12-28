create schema chaos authorization pipeline_writer;
set role pipeline_writer;

create table chaos.campaigns (
  campaign_id text primary key, config jsonb, started_at timestamptz, finished_at timestamptz,
  status text, total_cost_usd numeric(10,4)
);

create table chaos.injections (
  trial_id uuid primary key, campaign_id text references chaos.campaigns(campaign_id),
  seq int, fault text, params jsonb,
  expected_root_cause text, expected_action text, expected_objects text[], expected_checks text[],
  status text,                                  -- scheduled | active | reverted | failed
  start_at timestamptz, end_at timestamptz,
  pre_trial_commit text, created_at timestamptz default now()
);

create table chaos.trial_scores (
  trial_id uuid primary key references chaos.injections(trial_id),
  run_id uuid, detected bool, false_alarm bool, diagnosis_correct bool, diagnosis_precise bool,
  action_correct bool, fix_success bool, ttd_s int, ttdx_s int, ttf_s int, cost_usd numeric(10,4),
  notes text
);

-- Clean events that every benchmark trial starts from, see src/healer/chaos/baseline.py.
create table chaos.baseline (
  position int primary key,
  seconds_before_end double precision not null,
  payload jsonb not null
);
