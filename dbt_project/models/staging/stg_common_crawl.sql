{{
  config(
    materialized='view'
  )
}}

SELECT
    id as cc_id,
    website_url,
    company_name,
    industry,
    extracted_data,
    crawl_timestamp,
    created_at,
    
    -- Data quality flags
    CASE 
        WHEN company_name IS NULL THEN 'missing_name'
        WHEN LENGTH(company_name) < 3 THEN 'short_name'
        ELSE 'valid'
    END as name_quality_flag,
    
    -- URL domain analysis
    CASE 
        WHEN website_url LIKE '%.com.au%' THEN 'australian_primary'
        WHEN website_url LIKE '%.au%' THEN 'australian_other'
        ELSE 'international'
    END as domain_type

FROM {{ source('firmable', 'raw_common_crawl') }}
WHERE company_name IS NOT NULL
