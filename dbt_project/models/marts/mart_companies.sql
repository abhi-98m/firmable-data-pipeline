{{
  config(
    materialized='table',
    indexes=[
      {'columns': ['abn'], 'unique': True},
      {'columns': ['company_name']},
      {'columns': ['industry']},
      {'columns': ['method_category']}
    ]
  )
}}

WITH final_companies AS (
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
        
        -- Data completeness score (0-100)
        (
            CASE WHEN abn IS NOT NULL THEN 20 ELSE 0 END +
            CASE WHEN COALESCE(web_company_name, legal_entity_name) IS NOT NULL THEN 20 ELSE 0 END +
            CASE WHEN website_url IS NOT NULL THEN 20 ELSE 0 END +
            CASE WHEN industry IS NOT NULL THEN 20 ELSE 0 END +
            CASE WHEN state IS NOT NULL THEN 20 ELSE 0 END
        ) as data_completeness_score,
        
        -- Business classification
        CASE 
            WHEN entity_type = 'PUB' THEN 'Public Company'
            WHEN entity_type = 'PRV' THEN 'Private Company'
            WHEN entity_type = 'IND' THEN 'Individual/Sole Trader'
            WHEN entity_type = 'SMF' THEN 'Self Managed Super Fund'
            ELSE 'Other'
        END as business_classification,
        
        CURRENT_TIMESTAMP as created_at

    FROM {{ ref('int_entity_matches') }}
    ORDER BY abn, match_confidence DESC
)

SELECT * FROM final_companies
