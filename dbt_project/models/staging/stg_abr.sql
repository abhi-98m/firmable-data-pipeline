{{
  config(
    materialized='view'
  )
}}

SELECT
    id as abr_id,
    abn,
    entity_name,
    entity_type,
    entity_status,
    address,
    postcode,
    state,
    start_date,
    created_at,
    
    -- Data quality flags
    CASE 
        WHEN entity_name IS NULL THEN 'missing_name'
        WHEN LENGTH(entity_name) < 3 THEN 'short_name'
        ELSE 'valid'
    END as name_quality_flag,
    
    -- ABN validation
    CASE 
        WHEN LENGTH(abn) = 11 AND abn ~ '^\d+$' THEN 'valid'
        ELSE 'invalid'
    END as abn_quality_flag

FROM {{ source('firmable', 'raw_abr') }}
WHERE entity_status = 'ACT'
