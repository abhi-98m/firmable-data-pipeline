"""
Australian Business Register (ABR) Data Extractor - Fixed Version
Handles null values properly
"""

import xml.etree.ElementTree as ET
import psycopg2
from psycopg2.extras import RealDictCursor
import logging
from datetime import datetime
import os
from dotenv import load_dotenv
import glob
from typing import Dict, List, Optional
import re
from tqdm import tqdm

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class ABRExtractor:
    def __init__(self, db_config: Dict[str, str]):
        self.db_config = db_config
        self.batch_size = 1000
        self.processed_count = 0
        self.error_count = 0
        
    def connect_db(self):
        return psycopg2.connect(**self.db_config)
    
    def validate_abn(self, abn: str) -> bool:
        if not abn or not abn.isdigit() or len(abn) != 11:
            return False
        
        weights = [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]
        abn_list = [int(d) for d in abn]
        abn_list[0] -= 1
        
        total = sum(d * w for d, w in zip(abn_list, weights))
        return total % 89 == 0
    
    def safe_strip(self, text):
        """Safely strip text, handling None values"""
        return text.strip() if text else None
    
    def extract_entity_data(self, abr_element) -> Optional[Dict]:
        try:
            entity_data = {
                'abn': None,
                'entity_name': None,
                'entity_type': None,
                'entity_status': None,
                'address': None,
                'postcode': None,
                'state': None,
                'start_date': None
            }
            
            # Extract ABN
            abn_elem = abr_element.find('ABN')
            if abn_elem is not None and abn_elem.text:
                abn = self.safe_strip(abn_elem.text)
                if abn:
                    abn = abn.replace(' ', '')
                    if self.validate_abn(abn):
                        entity_data['abn'] = abn
                        entity_data['entity_status'] = abn_elem.get('status', 'UNK')
                        
                        status_date = abn_elem.get('ABNStatusFromDate')
                        if status_date:
                            try:
                                entity_data['start_date'] = datetime.strptime(
                                    status_date, '%Y%m%d'
                                ).date()
                            except:
                                pass
                    else:
                        return None
            else:
                return None
            
            # Extract entity type
            entity_type_elem = abr_element.find('.//EntityTypeInd')
            if entity_type_elem is not None and entity_type_elem.text:
                entity_data['entity_type'] = self.safe_strip(entity_type_elem.text)
            
            # Extract main entity name
            main_entity = abr_element.find('.//MainEntity')
            if main_entity is not None:
                name_elem = main_entity.find('.//NonIndividualNameText')
                if name_elem is not None and name_elem.text:
                    entity_data['entity_name'] = self.safe_strip(name_elem.text)
                
                # Extract address
                address_elem = main_entity.find('.//BusinessAddress/AddressDetails')
                if address_elem is not None:
                    state_elem = address_elem.find('State')
                    postcode_elem = address_elem.find('Postcode')
                    
                    if state_elem is not None and state_elem.text:
                        entity_data['state'] = self.safe_strip(state_elem.text)
                    if postcode_elem is not None and postcode_elem.text:
                        entity_data['postcode'] = self.safe_strip(postcode_elem.text)
                    
                    if entity_data['state'] or entity_data['postcode']:
                        entity_data['address'] = f"{entity_data['state'] or ''} {entity_data['postcode'] or ''}"
            
            return entity_data
            
        except Exception as e:
            self.error_count += 1
            if self.error_count % 1000 == 0:  # Only log every 1000th error
                logger.warning(f"Errors encountered: {self.error_count}")
            return None
    
    def process_xml_file(self, file_path: str):
        logger.info(f"Processing: {os.path.basename(file_path)}")
        
        batch = []
        file_record_count = 0
        
        try:
            for event, elem in ET.iterparse(file_path, events=('end',)):
                if elem.tag == 'ABR':
                    entity_data = self.extract_entity_data(elem)
                    
                    if entity_data:
                        batch.append(entity_data)
                        file_record_count += 1
                        
                        if len(batch) >= self.batch_size:
                            self.save_batch_to_database(batch)
                            batch = []
                            if file_record_count % 10000 == 0:
                                logger.info(f"  Processed {file_record_count:,} records...")
                    
                    elem.clear()
            
            if batch:
                self.save_batch_to_database(batch)
            
            logger.info(f"✓ Completed: {file_record_count:,} records (Errors: {self.error_count})")
            return file_record_count
            
        except Exception as e:
            logger.error(f"Error processing file: {e}")
            return 0
    
    def save_batch_to_database(self, batch: List[Dict]):
        conn = self.connect_db()
        cur = conn.cursor()
        
        try:
            for entity in batch:
                query = """
                    INSERT INTO firmable.raw_abr 
                    (abn, entity_name, entity_type, entity_status, 
                     address, postcode, state, start_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (abn) DO UPDATE
                    SET entity_name = EXCLUDED.entity_name,
                        entity_type = EXCLUDED.entity_type,
                        entity_status = EXCLUDED.entity_status,
                        address = EXCLUDED.address,
                        postcode = EXCLUDED.postcode,
                        state = EXCLUDED.state,
                        start_date = EXCLUDED.start_date
                """
                
                cur.execute(query, (
                    entity['abn'],
                    entity['entity_name'],
                    entity['entity_type'],
                    entity['entity_status'],
                    entity['address'],
                    entity['postcode'],
                    entity['state'],
                    entity['start_date']
                ))
            
            conn.commit()
            self.processed_count += len(batch)
            
        except Exception as e:
            logger.error(f"Database error: {e}")
            conn.rollback()
        finally:
            cur.close()
            conn.close()
    
    def process_all_files(self, directory_path: str):
        xml_files = sorted(glob.glob(os.path.join(directory_path, "*.xml")))
        
        if not xml_files:
            logger.error(f"No XML files found in {directory_path}")
            return
        
        logger.info(f"Found {len(xml_files)} XML files")
        
        # Check what's already processed
        conn = self.connect_db()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM firmable.raw_abr")
        existing_count = cur.fetchone()[0]
        cur.close()
        conn.close()
        
        logger.info(f"Database already has {existing_count:,} records")
        
        total_records = 0
        
        for i, file_path in enumerate(xml_files, 1):
            logger.info(f"\n=== File {i}/{len(xml_files)} ===")
            records = self.process_xml_file(file_path)
            total_records += records
        
        logger.info(f"\n=== COMPLETE ===")
        logger.info(f"Total records processed: {total_records:,}")
        logger.info(f"Total errors skipped: {self.error_count:,}")
    
    def generate_statistics(self):
        conn = self.connect_db()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        stats_queries = {
            'total': "SELECT COUNT(*) as count FROM firmable.raw_abr",
            'active': "SELECT COUNT(*) as count FROM firmable.raw_abr WHERE entity_status = 'ACT'",
            'by_state': """
                SELECT state, COUNT(*) as count 
                FROM firmable.raw_abr 
                WHERE state IS NOT NULL 
                GROUP BY state 
                ORDER BY count DESC
            """,
            'by_type': """
                SELECT entity_type, COUNT(*) as count 
                FROM firmable.raw_abr 
                WHERE entity_type IS NOT NULL 
                GROUP BY entity_type 
                ORDER BY count DESC
                LIMIT 5
            """
        }
        
        print("\n=== ABR DATABASE STATISTICS ===")
        
        cur.execute(stats_queries['total'])
        total = cur.fetchone()['count']
        print(f"Total entities: {total:,}")
        
        cur.execute(stats_queries['active'])
        active = cur.fetchone()['count']
        print(f"Active entities: {active:,} ({active*100/total:.1f}%)")
        
        print("\nBy State:")
        cur.execute(stats_queries['by_state'])
        for row in cur.fetchall():
            print(f"  {row['state']}: {row['count']:,}")
        
        print("\nTop Entity Types:")
        cur.execute(stats_queries['by_type'])
        for row in cur.fetchall():
            print(f"  {row['entity_type']}: {row['count']:,}")
        
        cur.close()
        conn.close()

def main():
    import argparse
    
    parser = argparse.ArgumentParser()
    parser.add_argument('--input-path', type=str, required=True)
    parser.add_argument('--stats', action='store_true')
    args = parser.parse_args()
    
    db_config = {
        'host': os.getenv('DB_HOST', 'localhost'),
        'port': os.getenv('DB_PORT', '5432'),
        'database': os.getenv('DB_NAME', 'firmable'),
        'user': os.getenv('DB_USER', 'firmable_user'),
        'password': os.getenv('DB_PASSWORD', 'firmable2024')
    }
    
    extractor = ABRExtractor(db_config)
    extractor.process_all_files(args.input_path)
    
    if args.stats:
        extractor.generate_statistics()

if __name__ == "__main__":
    main()
