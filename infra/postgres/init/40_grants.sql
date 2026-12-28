\getenv user_hash_salt USER_HASH_SALT
-- Runs last, as the superuser. The agent's safety limits are enforced here by
-- Postgres itself, so they hold even if the agent's own code has a bug.

-- Nobody gets database access by default.
revoke all on database pipeline from public;
grant connect, create, temporary on database pipeline to pipeline_writer;
grant connect on database pipeline to agent_ro, agent_sandbox;

-- dbt (running as pipeline_writer) builds its models here.
create schema analytics authorization pipeline_writer;

-- agent_ro: read raw, ops and analytics. Nothing is granted on chaos, because
-- chaos.injections holds the answers the agent is benchmarked against.
grant usage on schema raw, ops, analytics to agent_ro;
grant select on all tables in schema raw, ops to agent_ro;
-- The agent's own past conclusions stay hidden, so each benchmark trial is independent.
revoke all on ops.agent_runs, ops.agent_traces from agent_ro;

-- dbt drops and recreates tables, which loses plain grants. Default privileges
-- are applied to every schema and table pipeline_writer creates from now on.
alter default privileges for role pipeline_writer grant usage on schemas to agent_ro;
alter default privileges for role pipeline_writer grant select on tables to agent_ro;
alter role agent_ro set statement_timeout = '5s';
alter role agent_ro set default_transaction_read_only = on;

-- agent_sandbox: read raw, write only inside sandbox_* schemas.
grant usage on schema raw to agent_sandbox;
grant select on all tables in schema raw to agent_sandbox;

-- Postgres can't grant "create schemas with this prefix": CREATE on the database
-- would allow any name. This function runs as the superuser and checks the name.
create schema guard;
create function guard.create_sandbox_schema(schema_name text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if schema_name is null or schema_name !~ '^sandbox_[a-z0-9_]{1,50}$' then
    raise exception 'schema name must match sandbox_[a-z0-9_]+, got %', schema_name;
  end if;
  execute format('create schema %I authorization agent_sandbox', schema_name);
end $$;
revoke all on function guard.create_sandbox_schema(text) from public;
grant usage on schema guard to agent_sandbox;
grant execute on function guard.create_sandbox_schema(text) to agent_sandbox;

-- User names are replaced by a salted hash downstream of staging. The salt stays in this
-- table, which only the superuser and the function below can read. Without it, IP addresses
-- could be recovered by hashing all of them and comparing.
create table guard.salt (value text not null);
insert into guard.salt values (:'user_hash_salt');
create function guard.hash_user(user_name text) returns text
language sql stable strict security definer set search_path = pg_catalog, pg_temp as $$
  select encode(sha256(convert_to((select value from guard.salt) || user_name, 'UTF8')), 'hex')
$$;
revoke all on function guard.hash_user(text) from public;
grant usage on schema guard to pipeline_writer;
grant execute on function guard.hash_user(text) to pipeline_writer, agent_sandbox;
