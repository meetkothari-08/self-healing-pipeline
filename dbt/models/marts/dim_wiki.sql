{{ config(materialized='table') }}
-- The busiest wikis. Wikis that are not listed show up as 'other' in int_edits_enriched.
select wiki, language, project
from {{ ref('dim_wiki_seed') }}
