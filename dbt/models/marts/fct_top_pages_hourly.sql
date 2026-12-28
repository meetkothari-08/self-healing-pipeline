{{ config(materialized='table') }}
-- The 10 most edited pages per wiki and hour, over the last 24 hours.
with counted as (
    select
        date_trunc('hour', event_ts) as hour_start,
        wiki,
        title,
        count(*) as edits,
        row_number() over (
            partition by date_trunc('hour', event_ts), wiki
            order by count(*) desc, title
        ) as position
    from {{ ref('int_edits_enriched') }}
    where type in ('edit', 'new')
        and event_ts >= now() - interval '24 hours'
    group by 1, 2, 3
)
select hour_start, wiki, title, edits, position
from counted
where position <= 10
