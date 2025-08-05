{{
  config(
    materialized='view'
  )
}}

WITH match_analysis AS (
    SELECT
        cc_id,
        abr_id,
        match_confidence,
        match_method,
        COALESCE(llm_response, '{}'::jsonb) as llm_response,  -- Handle NULL llm_response
        
        -- Confidence categories
        CASE 
            WHEN match_confidence = 1.0 THEN 'perfect'
            WHEN match_confidence >= 0.9 THEN 'high'
            WHEN match_confidence >= 0.8 THEN 'medium'
            ELSE 'low'
        END as confidence_category,
        
        -- Method categories  
        CASE 
            WHEN match_method = 'exact_name' THEN 'automated_exact'
            WHEN match_method = 'fuzzy_name' THEN 'automated_fuzzy'
            WHEN match_method LIKE '%llm%' THEN 'ai_enhanced'
            ELSE 'other'
        END as method_category

    FROM {{ source('firmable', 'entity_matches_pandas') }}
)

SELECT
    ma.*,
    cc.company_name as web_company_name,
    cc.website_url,
    cc.industry,
    cc.domain_type,
    abr.entity_name as legal_entity_name,
    abr.abn,
    abr.entity_type,
    abr.state,
    abr.abn_quality_flag

FROM match_analysis ma
JOIN {{ ref('stg_common_crawl') }} cc ON ma.cc_id = cc.cc_id
JOIN {{ ref('stg_abr') }} abr ON ma.abr_id = abr.abr_id
