{# Page titles such as "User talk:203.0.113.7" can contain an anonymous editor's address. #}
{% macro mask_ip(column) -%}
regexp_replace(
  regexp_replace({{ column }}, '\d{1,3}(\.\d{1,3}){3}', '[ip]', 'g'),
  '([0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f:]*', '[ip]', 'g')
{%- endmacro %}

{% macro is_ip(column) -%}
coalesce({{ column }} ~ '^(\d{1,3}(\.\d{1,3}){3}|[0-9A-Fa-f]{1,4}(:[0-9A-Fa-f]{0,4}){2,7})$', false)
{%- endmacro %}
