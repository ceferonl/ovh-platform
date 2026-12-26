{#- Synthetic orders. `rows` sets the size, `table` the name, and `columns` replaces the select list. -#}
{{ config(alias=var('table', 'gold_orders')) }}
select
{%- if var('columns', none) %}
    {{ var('columns') }}
{%- else %}
    id::bigint as order_id,
    'customer-' || (id % 100000) as customer,
    (id % 100000 / 100)::decimal(18, 2) as amount,
    date '2026-01-01' + (id % 365)::integer as order_date,
    timestamp '2026-01-01' + to_seconds(id) as created_at
{%- endif %}
from range({{ var('rows') }}) as source (id)
