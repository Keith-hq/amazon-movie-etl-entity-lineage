import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from amazon_etl.crawler import ensure_crawl_schema, _update_product
from amazon_etl.inventory import close_inventory


class InventoryTests(unittest.TestCase):
    def test_failure_does_not_destroy_independent_classification(self):
        con=sqlite3.connect(':memory:');ensure_crawl_schema(con)
        con.execute("INSERT INTO product VALUES('B000000001','not_collected','not_attempted','movie')")
        _update_product(con,'B000000001',dict(crawl_status='blocked',crawl_reason='http_403',classification='uncertain'))
        self.assertEqual(con.execute('SELECT classification FROM product').fetchone()[0],'movie')

    def test_circuit_deferrals_are_never_http_attempts(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'data.sqlite'
            with closing(sqlite3.connect(db)) as con:
                ensure_crawl_schema(con)
                con.executemany("INSERT INTO product VALUES(?,'not_collected','not_attempted','movie')",[(f'B{i:09}',) for i in range(8)])
                con.commit()
            def probe(args,stdout,**kwargs):
                with closing(sqlite3.connect(db)) as con:
                    for i in range(3):
                        asin=f'B{i:09}'
                        con.execute("UPDATE product SET crawl_status='blocked',crawl_reason='http_403' WHERE product_id=?",(asin,))
                        con.execute("INSERT INTO crawl_attempt(attempt_id,session_id,product_id,source_type,original_url,request_url,url_sha256,started_at,crawl_status,network_attempt,rule_version) VALUES(?, 'probe',?,'live','url','url','hash','now','blocked',1,'test')",(str(i),asin))
                    con.commit()
                stdout.write(json.dumps(dict(session_id='probe',selected_products=3))+'\n');stdout.flush()
                return type('Result',(),dict(returncode=0))()
            with patch('amazon_etl.inventory.subprocess.run',side_effect=probe):
                result=close_inventory(db,folder,Path(folder)/'reports',100)
            self.assertTrue(result['all_inventory_accounted_for'])
            self.assertFalse(result['all_product_pages_requested'])
            self.assertEqual(result['deferred_products'],5)
            with closing(sqlite3.connect(db)) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM crawl_attempt WHERE source_type='policy' AND (network_attempt<>0 OR http_status IS NOT NULL OR snapshot_path IS NOT NULL)").fetchone()[0],0)
                self.assertEqual(con.execute('SELECT count(*) FROM crawl_attempt WHERE network_attempt=1').fetchone()[0],3)
