"""
Common Crawl Extractor for Australian Company Websites
Uses Common Crawl March 2025 Index with Python 3.12 compatible libraries
"""

import requests
import gzip
import json
import psycopg2
from urllib.parse import urlparse
import logging
import os
from dotenv import load_dotenv
from io import BytesIO
from warcio.archiveiterator import ArchiveIterator
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import time

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class CommonCrawlExtractor:
    def __init__(self):
        # Common Crawl March 2025 index as specified in assignment
        self.cc_index_url = "https://index.commoncrawl.org/CC-MAIN-2025-03-index"
        self.cc_data_base = "https://data.commoncrawl.org/"
        
        self.db_config = {
            'host': os.getenv('DB_HOST', 'localhost'),
            'port': os.getenv('DB_PORT', '5432'),
            'database': os.getenv('DB_NAME', 'firmable'),
            'user': os.getenv('DB_USER', 'firmable_user'),
            'password': os.getenv('DB_PASSWORD', 'firmable2024')
        }
        
        self.processed_count = 0
        self.target_count = 200000
        self.success_count = 0
    
    def search_cc_index(self, url_pattern, limit=1000):
        """
        Search Common Crawl March 2025 index for URLs matching pattern
        """
        params = {
            'url': url_pattern,
            'output': 'json',
            'limit': limit
        }
        
        try:
            logger.info(f"Searching CC-MAIN-2025-03 index for: {url_pattern}")
            response = requests.get(self.cc_index_url, params=params, timeout=30)
            
            if response.status_code == 200:
                results = []
                for line in response.text.strip().split('\n'):
                    if line:
                        results.append(json.loads(line))
                logger.info(f"Found {len(results)} matches for {url_pattern}")
                return results
            else:
                logger.error(f"Index search failed: {response.status_code}")
                # If March 2025 doesn't exist, try latest available
                if response.status_code == 404:
                    logger.info("March 2025 index not available, trying latest index...")
                    self.cc_index_url = "https://index.commoncrawl.org/CC-MAIN-2024-10-index"
                    return self.search_cc_index(url_pattern, limit)
                return []
                
        except Exception as e:
            logger.error(f"Error searching index: {e}")
            return []
    
    def fetch_warc_record(self, cdx_record):
        """
        Fetch actual web page data from Common Crawl WARC files
        """
        try:
            # Build URL to WARC file
            warc_url = self.cc_data_base + cdx_record['filename']
            
            # Use byte range to get specific record
            offset = int(cdx_record['offset'])
            length = int(cdx_record['length'])
            
            headers = {
                'Range': f'bytes={offset}-{offset+length-1}'
            }
            
            response = requests.get(warc_url, headers=headers, timeout=30)
            
            if response.status_code in [200, 206]:
                # Parse WARC record using warcio
                stream = BytesIO(response.content)
                
                for record in ArchiveIterator(stream):
                    if record.rec_type == 'response':
                        # Get the HTML content
                        content = record.content_stream().read()
                        return self.extract_from_html(content, cdx_record['url'])
                        
        except Exception as e:
            logger.debug(f"Error fetching WARC record: {e}")
            
        return None
    
    def extract_from_html(self, html_content, url):
        """
        Extract company information from HTML content
        """
        try:
            # Parse HTML
            soup = BeautifulSoup(html_content, 'html.parser')
            
            # Extract company name
            company_name = None
            
            # Try various methods to get company name
            # 1. Title tag
            title = soup.find('title')
            if title:
                company_name = title.text.strip()
                # Clean common patterns
                company_name = company_name.split('|')[0].split('-')[0].strip()
            
            # 2. Meta tags
            if not company_name:
                og_name = soup.find('meta', {'property': 'og:site_name'})
                if og_name:
                    company_name = og_name.get('content', '')
            
            # 3. H1 tag
            if not company_name:
                h1 = soup.find('h1')
                if h1:
                    company_name = h1.text.strip()
            
            # Extract industry
            page_text = soup.get_text()[:10000]  # First 10k chars
            industry = self.detect_industry(page_text)
            
            # Extract metadata
            meta_desc = soup.find('meta', {'name': 'description'})
            description = meta_desc.get('content', '') if meta_desc else ''
            
            # Extract contact info
            contact_info = self.extract_contact_info(page_text)
            
            return {
                'website_url': url,
                'company_name': self.clean_company_name(company_name),
                'industry': industry,
                'extracted_data': {
                    'description': description[:500],
                    'source': 'common_crawl_2025_03',
                    'contact_info': contact_info
                }
            }
            
        except Exception as e:
            logger.debug(f"Error extracting from HTML: {e}")
            return None
    
    def clean_company_name(self, name):
        """Clean and normalize company name"""
        if not name:
            return None
            
        # Remove common suffixes
        import re
        name = re.sub(r'\s*[\|\-–]\s*.*$', '', name)
        name = re.sub(r'\s+(Pty\.?\s*Ltd\.?|Limited|PTY LTD|Inc|LLC|Corporation|Corp).*$', '', name, flags=re.I)
        name = name.strip()
        
        # Must have at least 2 characters
        return name if len(name) > 2 else None
    
    def detect_industry(self, text):
        """Detect industry from page content"""
        text_lower = text.lower()
        
        industries = {
            'Mining & Resources': ['mining', 'minerals', 'resources', 'coal', 'iron ore', 'gold', 'copper'],
            'Financial Services': ['bank', 'finance', 'investment', 'insurance', 'wealth', 'superannuation'],
            'Technology': ['software', 'technology', 'IT', 'digital', 'cloud', 'data', 'cyber', 'AI'],
            'Retail & Consumer': ['shop', 'store', 'retail', 'shopping', 'products', 'consumer'],
            'Healthcare': ['health', 'medical', 'hospital', 'clinic', 'care', 'pharmaceutical'],
            'Real Estate': ['property', 'real estate', 'realty', 'homes', 'residential', 'commercial'],
            'Manufacturing': ['manufacturing', 'factory', 'production', 'industrial', 'machinery'],
            'Professional Services': ['consulting', 'advisory', 'accounting', 'legal', 'law firm'],
            'Construction': ['construction', 'building', 'infrastructure', 'engineering'],
            'Education': ['education', 'university', 'college', 'training', 'school', 'academy'],
            'Agriculture': ['farm', 'agriculture', 'agricultural', 'crop', 'livestock', 'rural'],
            'Transport & Logistics': ['transport', 'logistics', 'freight', 'shipping', 'delivery'],
            'Hospitality & Tourism': ['hotel', 'restaurant', 'tourism', 'hospitality', 'accommodation']
        }
        
        scores = {}
        for industry, keywords in industries.items():
            score = sum(text_lower.count(kw) for kw in keywords)
            if score > 0:
                scores[industry] = score
        
        if scores:
            return max(scores, key=scores.get)
        return 'Other'
    
    def extract_contact_info(self, text):
        """Extract contact information"""
        import re
        
        contact = {}
        
        # Email pattern
        email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        emails = re.findall(email_pattern, text)
        if emails:
            # Filter out common generic emails
            valid_emails = [e for e in emails if not any(x in e for x in ['example.com', 'email.com', 'test.'])]
            if valid_emails:
                contact['email'] = valid_emails[0]
        
        # Australian phone pattern
        phone_pattern = r'(?:\+61|0)[2-9]\s?\d{4}\s?\d{4}'
        phones = re.findall(phone_pattern, text)
        if phones:
            contact['phone'] = phones[0].replace(' ', '')
        
        return contact
    
    def save_to_database(self, data):
        """Save extracted data to database"""
        if not data or not data.get('company_name'):
            return False
            
        conn = psycopg2.connect(**self.db_config)
        cur = conn.cursor()
        
        try:
            query = """
                INSERT INTO firmable.raw_common_crawl 
                (website_url, company_name, industry, extracted_data, crawl_timestamp)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (website_url) DO UPDATE
                SET company_name = EXCLUDED.company_name,
                    industry = EXCLUDED.industry,
                    extracted_data = EXCLUDED.extracted_data,
                    crawl_timestamp = NOW()
            """
            
            cur.execute(query, (
                data['website_url'],
                data['company_name'],
                data['industry'],
                json.dumps(data['extracted_data'])
            ))
            
            conn.commit()
            self.processed_count += 1
            self.success_count += 1
            
            if self.processed_count % 100 == 0:
                logger.info(f"Progress: {self.processed_count:,} / {self.target_count:,} websites")
                
            return True
            
        except Exception as e:
            logger.error(f"Database error: {e}")
            conn.rollback()
            return False
        finally:
            cur.close()
            conn.close()
    
    def get_australian_search_patterns(self):
        """Get comprehensive list of Australian search patterns"""
        patterns = []
        
        # Australian domain extensions
        au_domains = [
            "*.com.au/*",
            "*.net.au/*", 
            "*.org.au/*",
            "*.gov.au/*",
            "*.edu.au/*"
        ]
        
        return au_domains
    
    def process_search_pattern(self, pattern):
        """Process a single search pattern"""
        logger.info(f"Processing pattern: {pattern}")
        
        # Search Common Crawl index
        cdx_records = self.search_cc_index(pattern, limit=5000)
        
        if not cdx_records:
            logger.warning(f"No records found for pattern: {pattern}")
            return 0
        
        # Process records with thread pool
        success_count = 0
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = []
            
            for record in cdx_records:
                if self.processed_count >= self.target_count:
                    break
                    
                future = executor.submit(self.process_single_record, record)
                futures.append(future)
                
                # Process in batches
                if len(futures) >= 50:
                    for future in as_completed(futures):
                        if future.result():
                            success_count += 1
                    futures = []
            
            # Process remaining
            for future in as_completed(futures):
                if future.result():
                    success_count += 1
        
        return success_count
    
    def process_single_record(self, cdx_record):
        """Process a single CDX record"""
        try:
            # Fetch and process WARC record
            data = self.fetch_warc_record(cdx_record)
            
            if data:
                return self.save_to_database(data)
                
        except Exception as e:
            logger.debug(f"Error processing record: {e}")
            
        return False
    
    def run(self):
        """Main execution function"""
        logger.info("="*60)
        logger.info("Common Crawl Data Extraction for Australian Companies")
        logger.info(f"Target: {self.target_count:,} websites")
        logger.info("Using index: CC-MAIN-2025-03 (March 2025)")
        logger.info("="*60)
        
        start_time = time.time()
        
        # Get search patterns
        patterns = self.get_australian_search_patterns()
        
        # Process each pattern
        for i, pattern in enumerate(patterns):
            if self.processed_count >= self.target_count:
                logger.info("Target reached!")
                break
                
            logger.info(f"\nPattern {i+1}/{len(patterns)}")
            self.process_search_pattern(pattern)
            
            # Brief pause between patterns
            time.sleep(0.5)
        
        # Final statistics
        elapsed = time.time() - start_time
        logger.info(f"""
{"="*60}
EXTRACTION COMPLETE
{"="*60}
Total websites processed: {self.processed_count:,}
Successful extractions: {self.success_count:,}
Success rate: {self.success_count/self.processed_count*100:.1f}%
Time taken: {elapsed/3600:.2f} hours
Average rate: {self.processed_count/elapsed:.1f} websites/second

Target: {self.target_count:,} websites
Completion: {self.processed_count/self.target_count*100:.1f}%
{"="*60}
""")

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='Extract Australian company data from Common Crawl')
    parser.add_argument('--limit', type=int, default=100, help='Target number of websites')
    args = parser.parse_args()
    
    extractor = CommonCrawlExtractor()
    extractor.target_count = args.limit
    extractor.run()

if __name__ == "__main__":
    main()
