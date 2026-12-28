{{ config(unique_key='hour_start') }}
select
    date_trunc('hour', event_ts) as hour_start,
    wiki,
    count(*) as events,
    sum(bytes_changed) as bytes_changed,
    round(avg(is_bot::int), 4) as bot_share
from {{ ref('int_edits_enriched') }}
{% if is_incremental() %}
where event_ts >= (select coalesce(max(hour_start), '-infinity') - interval '1 hour' from {{ this }})
{% endif %}
group by 1, 2
