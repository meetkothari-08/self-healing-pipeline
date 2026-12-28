-- Adds wiki details and removes personal data. Nothing downstream sees a user name or IP.
select
    s.raw_id,
    s.ingested_at,
    s.event_id,
    s.event_ts,
    s.wiki,
    coalesce(d.language, 'other') as language,
    coalesce(d.project, 'other') as project,
    s.type,
    s.namespace,
    {{ mask_ip('s.title') }} as title,
    guard.hash_user(s.user_name) as user_hash,
    {{ is_ip('s.user_name') }} as is_anonymous,
    s.is_bot,
    s.is_minor,
    s.len_new - coalesce(s.len_old, 0) as bytes_changed
from {{ ref('stg_recentchange') }} as s
left join {{ ref('dim_wiki') }} as d
    on s.wiki = d.wiki
{% if is_incremental() %}
where s.raw_id > (select coalesce(max(raw_id), 0) from {{ this }})
{% endif %}
