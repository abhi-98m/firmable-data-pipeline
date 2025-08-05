{{
  config(
    materialized='table'
  )
}}

-- Simplified version for testing
SELECT DISTINCT ON (abn)
    abn,
    COALESCE(web_company_name, legal_entity_name) as company_name,
    legal_entity_name,
    entity_type,
    website_url,
    industry,
    state,
    match_confidence,
    method_category,
    confidence_category,
    CURRENT_TIMESTAMP as created_at
FROM {{ ref('int_entity_matches') }}
ORDER BY abn, match_confidence DESC
