-- One row per raw row, with fields extracted and typed.
-- Duplicates are kept on purpose: the unique test below is how we notice them.
select
    raw_id,
    ingested_at,
    payload->'meta'->>'id' as event_id,
    event_dt,
    to_timestamp((payload->>'timestamp')::bigint) as event_ts,
    payload->>'wiki' as wiki,
    payload->>'type' as type,
    (payload->>'namespace')::int as namespace,
    payload->>'title' as title,
    coalesce(payload->>'user', payload->>'username') as user_name,
    (payload->>'bot')::boolean as is_bot,
    coalesce((payload->>'minor')::boolean, false) as is_minor,
    (payload->'length'->>'old')::bigint as len_old,
    (payload->'length'->>'new')::bigint as len_new,
    (payload->'revision'->>'old')::bigint as rev_old,
    (payload->'revision'->>'new')::bigint as rev_new,
    payload->>'server_name' as server_name
from {{ source('raw', 'recentchange') }}
where true
{% if is_incremental() %}
    and raw_id > (select coalesce(max(raw_id), 0) from {{ this }})
{% endif %}
{% if var('window_start') %}
    and ingested_at >= '{{ var("window_start") }}'::timestamptz
{% endif %}
{% if var('window_end') %}
    and ingested_at < '{{ var("window_end") }}'::timestamptz
{% endif %}
