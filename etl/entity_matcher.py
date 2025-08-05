"""
Entity Matcher using Pandas (Alternative to Spark)
Handles large-scale matching without Spark complexity
"""

import pandas as pd
import psycopg2
from sqlalchemy import create_engine
import numpy as np
import logging
from datetime import datetime
import os
from dotenv import load_dotenv
import re
from fuzzywuzzy import fuzz
from tqdm import tqdm

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class PandasEntityMatcher:
    def __init__(self):
        # Database connection
        self.db_url = f"postgresql://firmable_user:firmable2024@localhost:5432/firmable"
        self.engine = create_engine(self.db_url)
        
    def normalize_company_name(self, name):
        """Normalize company name for matching"""
        if pd.isna(name):
            return ""
        
        name = str(name).lower().strip()
        
        # Remove common suffixes
        suffixes = [
            r'\s+pty\.?\s*ltd\.?', r'\s+limited', r'\s+ltd\.?', 
            r'\s+pty\.?', r'\s+inc\.?', r'\s+corporation',
            r'\s+corp\.?', r'\s+group', r'\s+australia'
        ]
        
        for suffix in suffixes:
            name = re.sub(suffix, '', name)
        
        # Remove special characters
        name = re.sub(r'[^\w\s]', ' ', name)
        name = ' '.join(name.split())
        
        return name
    
    def run_matching_pipeline(self):
        """Run the complete matching pipeline"""
        logger.info("Starting Pandas-based entity matching pipeline...")
        
        # Load data
        logger.info("Loading data from PostgreSQL...")
        
        # Load Common Crawl data
        cc_query = """
            SELECT id as cc_id, company_name, website_url, industry
            FROM firmable.raw_common_crawl
            WHERE company_name IS NOT NULL
        """
        cc_df = pd.read_sql(cc_query, self.engine)
        logger.info(f"Loaded {len(cc_df):,} Common Crawl records")
        
        # Load ABR data
        abr_query = """
            SELECT id as abr_id, abn, entity_name, entity_type, state
            FROM firmable.raw_abr
            WHERE entity_status = 'ACT'
            AND entity_name IS NOT NULL
            LIMIT 500000
        """
        abr_df = pd.read_sql(abr_query, self.engine)
        logger.info(f"Loaded {len(abr_df):,} active ABR records")
        
        # Normalize names
        logger.info("Normalizing company names...")
        cc_df['name_normalized'] = cc_df['company_name'].apply(self.normalize_company_name)
        abr_df['name_normalized'] = abr_df['entity_name'].apply(self.normalize_company_name)
        
        # Remove empty normalized names
        cc_df = cc_df[cc_df['name_normalized'] != '']
        abr_df = abr_df[abr_df['name_normalized'] != '']
        
        # Stage 1: Exact matching
        logger.info("Stage 1: Exact name matching...")
        exact_matches = pd.merge(
            cc_df[['cc_id', 'name_normalized']],
            abr_df[['abr_id', 'name_normalized']],
            on='name_normalized',
            how='inner'
        )
        exact_matches['match_confidence'] = 1.0
        exact_matches['match_method'] = 'exact_name'
        
        logger.info(f"Found {len(exact_matches):,} exact matches")
        
        # Get unmatched records
        matched_cc_ids = set(exact_matches['cc_id'])
        unmatched_cc = cc_df[~cc_df['cc_id'].isin(matched_cc_ids)]
        
        # Stage 2: Fuzzy matching for unmatched records
        logger.info("Stage 2: Fuzzy matching...")
        fuzzy_matches = []
        
        # Process in batches for efficiency
        batch_size = 100
        for i in tqdm(range(0, len(unmatched_cc), batch_size)):
            batch = unmatched_cc.iloc[i:i+batch_size]
            
            for _, cc_row in batch.iterrows():
                # Find potential matches
                cc_name = cc_row['name_normalized']
                
                if len(cc_name) < 3:
                    continue
                
                # Get first word for initial filtering
                first_word = cc_name.split()[0] if cc_name else ''
                
                if len(first_word) >= 3:
                    # Filter ABR records that might match
                    potential_matches = abr_df[
                        abr_df['name_normalized'].str.contains(first_word, na=False)
                    ].head(20)
                    
                    if len(potential_matches) > 0:
                        # Calculate fuzzy scores
                        potential_matches['fuzzy_score'] = potential_matches['name_normalized'].apply(
                            lambda x: fuzz.ratio(cc_name, x) / 100.0
                        )
                        
                        # Get best match if score is high enough
                        best_match = potential_matches.nlargest(1, 'fuzzy_score')
                        
                        if len(best_match) > 0 and best_match.iloc[0]['fuzzy_score'] > 0.85:
                            fuzzy_matches.append({
                                'cc_id': cc_row['cc_id'],
                                'abr_id': best_match.iloc[0]['abr_id'],
                                'match_confidence': best_match.iloc[0]['fuzzy_score'],
                                'match_method': 'fuzzy_name'
                            })
        
        fuzzy_matches_df = pd.DataFrame(fuzzy_matches)
        logger.info(f"Found {len(fuzzy_matches_df):,} fuzzy matches")
        
        # Combine all matches
        all_matches = pd.concat([exact_matches, fuzzy_matches_df], ignore_index=True)
        
        # Save matches to database
        logger.info("Saving matches to database...")
        all_matches.to_sql(
            'entity_matches_pandas', 
            self.engine, 
            schema='firmable',
            if_exists='replace',
            index=False
        )
        
        # Create unified companies view
        logger.info("Creating unified companies view...")
        self.create_unified_companies(all_matches, cc_df, abr_df)
        
        # Print statistics
        self.print_statistics(all_matches)
    
    def create_unified_companies(self, matches_df, cc_df, abr_df):
        """Create unified companies table"""
        # Merge match data with original data
        unified = matches_df.merge(
            cc_df[['cc_id', 'company_name', 'website_url', 'industry']],
            on='cc_id'
        ).merge(
            abr_df[['abr_id', 'abn', 'entity_name', 'entity_type', 'state']],
            on='abr_id'
        )
        
        # Create final companies table
        companies = pd.DataFrame({
            'abn': unified['abn'],
            'company_name': unified['company_name'].fillna(unified['entity_name']),
            'entity_type': unified['entity_type'],
            'website_url': unified['website_url'],
            'industry': unified['industry'],
            'state': unified['state'],
            'match_confidence': unified['match_confidence'],
            'match_method': unified['match_method']
        })
        
        # Remove duplicates, keeping highest confidence match
        companies = companies.sort_values('match_confidence', ascending=False).drop_duplicates('abn')
        
        # Save to database
        companies.to_sql(
            'companies_unified',
            self.engine,
            schema='firmable',
            if_exists='replace',
            index=False
        )
        
        logger.info(f"Created unified view with {len(companies):,} companies")
    
    def print_statistics(self, matches_df):
        """Print matching statistics"""
        print("\n" + "="*60)
        print("ENTITY MATCHING STATISTICS")
        print("="*60)
        
        # Overall stats
        print(f"\nTotal matches: {len(matches_df):,}")
        
        # By match method
        method_counts = matches_df['match_method'].value_counts()
        print("\nMatches by method:")
        for method, count in method_counts.items():
            print(f"  {method}: {count:,}")
        
        # Confidence distribution
        print("\nConfidence distribution:")
        print(f"  Perfect (1.0): {len(matches_df[matches_df['match_confidence'] == 1.0]):,}")
        print(f"  High (>0.9): {len(matches_df[matches_df['match_confidence'] > 0.9]):,}")
        print(f"  Medium (0.8-0.9): {len(matches_df[(matches_df['match_confidence'] >= 0.8) & (matches_df['match_confidence'] < 0.9)]):,}")
        
        # Sample matches
        print("\nSample matches:")
        sample_query = """
            SELECT 
                cc.company_name as web_name,
                abr.entity_name as abr_name,
                abr.abn,
                emp.match_confidence,
                emp.match_method
            FROM firmable.entity_matches_pandas emp
            JOIN firmable.raw_common_crawl cc ON emp.cc_id = cc.id
            JOIN firmable.raw_abr abr ON emp.abr_id = abr.id
            ORDER BY emp.match_confidence DESC
            LIMIT 10
        """
        
        sample_df = pd.read_sql(sample_query, self.engine)
        for _, row in sample_df.iterrows():
            print(f"\n  {row['web_name']}")
            print(f"  ↔ {row['abr_name']}")
            print(f"  ABN: {row['abn']}, Confidence: {row['match_confidence']:.2f}, Method: {row['match_method']}")

def main():
    # Install required package
    os.system("pip install fuzzywuzzy python-Levenshtein")
    
    matcher = PandasEntityMatcher()
    matcher.run_matching_pipeline()

if __name__ == "__main__":
    main()
