-- The hourly mart must never count more events than staging holds for that hour.
-- If it does, a join upstream multiplied rows.
with staged as (
    select date_trunc('hour', event_ts) as hour_start, count(*) as events
    from {{ ref('stg_recentchange') }}
    group by 1
),
mart as (
    select hour_start, sum(events) as events
    from {{ ref('fct_edits_hourly') }}
    group by 1
)
select mart.hour_start, mart.events as mart_events, staged.events as staged_events
from mart
join staged using (hour_start)
where mart.events > staged.events
