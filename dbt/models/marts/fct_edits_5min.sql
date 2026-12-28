{{ config(unique_key='bucket_start') }}
-- Events per 5-minute bucket. Recent buckets are rebuilt because events arrive a bit late.
select
    date_bin('5 minutes', event_ts, timestamptz '2020-01-01') as bucket_start,
    wiki,
    type,
    count(*) as events,
    count(*) filter (where not is_bot) as human_events,
    sum(bytes_changed) as bytes_changed
from {{ ref('int_edits_enriched') }}
{% if is_incremental() %}
where event_ts >= (select coalesce(max(bucket_start), '-infinity') - interval '10 minutes' from {{ this }})
{% endif %}
group by 1, 2, 3
