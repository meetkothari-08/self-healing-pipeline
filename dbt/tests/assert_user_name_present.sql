-- Wikimedia hides a user name now and then (2 in 302,871 recorded events), so a strict
-- not_null test would raise false alarms. Fail when more than 1% are missing.
{{ config(alias='assert_user_name_present') }}
select count(*) as edits, count(user_name) as with_user
from {{ ref('stg_recentchange') }}
where type in ('edit', 'new')
having count(user_name) < 0.99 * count(*)
