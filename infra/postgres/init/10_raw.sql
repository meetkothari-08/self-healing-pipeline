create schema raw authorization pipeline_writer;
set role pipeline_writer;

-- Append-only. event_id is NOT unique on purpose: see docs/decisions/D-004.
create table raw.recentchange (
  raw_id          bigserial primary key,
  kafka_topic     text not null,
  kafka_partition int not null,
  kafka_offset    bigint not null,
  event_id        text,
  event_dt        timestamptz,
  wiki            text,
  type            text,
  payload         jsonb not null,
  producer_mode   text not null,
  ingested_at     timestamptz not null default now(),
  batch_id        uuid not null,
  unique (kafka_topic, kafka_partition, kafka_offset)
);
create index on raw.recentchange (ingested_at);
create index on raw.recentchange (event_id);

create table raw.recentchange_rejects (
  id bigserial primary key,
  kafka_partition int,
  kafka_offset bigint,
  error text,
  raw_value text,
  rejected_at timestamptz default now()
);
