create schema ops authorization pipeline_writer;
set role pipeline_writer;

create table ops.check_results (
  id bigserial primary key, check_name text, object_ref text, status text,
  observed jsonb, expected jsonb, window_start timestamptz, window_end timestamptz,
  details jsonb, run_ref text, created_at timestamptz default now()
);

create table ops.incidents (
  id bigserial primary key,
  fingerprint text not null,
  check_name text not null,
  object_ref text not null,
  severity text not null,                       -- high | medium | low
  status text not null default 'open',          -- open | resolved_auto | resolved_manual
  agent_status text not null default 'pending', -- pending | running | done | failed | budget_exceeded | skipped
  opened_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  resolved_at timestamptz,
  related_incident_ids bigint[] default '{}',
  run_ref text,
  first_check_result_id bigint references ops.check_results(id)
);
create unique index on ops.incidents (fingerprint) where status = 'open';

create table ops.incident_events (
  id bigserial primary key,
  incident_id bigint references ops.incidents(id),
  check_result_id bigint references ops.check_results(id),
  created_at timestamptz default now()
);

create table ops.agent_runs (
  run_id uuid primary key, incident_ids bigint[], started_at timestamptz, finished_at timestamptz,
  status text, diagnosis jsonb, action text, patch text, sandbox_result jsonb,
  pr_ref text, prompt_version text, model text,
  tokens_in int, tokens_out int, cost_usd numeric(10,4), tool_calls int,
  diagnosed_at timestamptz, fix_ready_at timestamptz, report_path text
);

create table ops.agent_traces (
  id bigserial primary key, run_id uuid references ops.agent_runs(run_id), step int,
  kind text,                                    -- llm | tool
  name text, input_summary text, output_summary text,
  tokens_in int, tokens_out int, cost_usd numeric(10,4), latency_ms int,
  created_at timestamptz default now()
);

create table ops.component_heartbeats (
  component text primary key, last_beat_at timestamptz, details jsonb
);
