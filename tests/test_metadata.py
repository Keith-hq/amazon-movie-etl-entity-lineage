"""UCSD importer tests use explicitly synthetic, inspectable fixtures."""
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from amazon_etl.ingest import connect, initialize
from amazon_etl.metadata import import_ucsd, normalize_metadata


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "test.sqlite"
        self.source = self.root / "meta_Movies_and_TV.json.gz"
        self.output = self.root / "metadata.jsonl"
        with closing(connect(self.db)) as connection:
            initialize(connection)
            with connection:
                connection.executemany("INSERT INTO product(product_id) VALUES (?)", [(f"B{i:09d}",) for i in range(1, 11)])

    def write(self, values):
        rawlines = [json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n" if isinstance(value, dict) else value for value in values]
        self.source.write_bytes(gzip.compress(b"".join(rawlines), mtime=0))
        return rawlines

    def rows(self, query):
        with closing(connect(self.db)) as connection:
            return connection.execute(query).fetchall()

    def test_exact_inventory_match_raw_evidence_and_atomic_idempotent_output(self):
        values = [{"asin": "B000000001", "title": "Caf&eacute; 中文", "category": ["Movies & TV", "Movies"]},
                  {"asin": "B999999999", "title": "No source reviews"}]
        lines = self.write(values)
        result = import_ucsd(self.source, self.db, self.output)
        self.assertEqual((result["read_count"], result["matched_count"], result["unmatched_count"], result["invalid_count"]), (2, 1, 1, 0))
        payload = json.loads(self.output.read_text(encoding="utf-8"))
        file_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.assertEqual(payload["source_id"], "ucsd2018:B000000001:1")
        self.assertEqual(payload["raw_evidence_id"], file_hash + ":1")
        self.assertEqual(payload["snapshot_sha256"], hashlib.sha256(lines[0]).hexdigest())
        self.assertEqual(payload["title"], "Café 中文")
        self.assertEqual(payload["classification"], "uncertain")
        evidence = self.rows("SELECT * FROM metadata_product")[0]
        self.assertEqual(evidence["raw_bytes"], lines[0])
        self.assertEqual(json.loads(evidence["raw_json"]), values[0])
        self.assertEqual(evidence["raw_start_offset"], 0)
        self.assertEqual(evidence["raw_end_offset"], len(lines[0]))
        before = self.output.read_bytes()
        second = import_ucsd(self.source, self.db, self.output)
        self.assertEqual(second["matched_count"], 1)
        self.assertEqual(before, self.output.read_bytes())
        self.assertEqual(len(self.rows("SELECT * FROM metadata_product")), 1)
        self.assertEqual(len(self.rows("SELECT * FROM product")), 10)
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def test_dvd_date_and_title_year_are_never_theatrical_release(self):
        self.write([{"asin": "B000000001", "title": "A Film (1999) [DVD]", "category": ["Movies & TV", "Movies"],
                     "details": {"Director:": ["A Director"], "Actors:": ["Actor One", "Actor Two"],
                                 "DVD Release Date:": "June 10, 2018", "Language:": ["English"], "Format:": "DVD"}}])
        import_ucsd(self.source, self.db, self.output)
        row = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(row["classification"], "movie")
        self.assertEqual(row["edition"]["product_release_date"], "June 10, 2018")
        self.assertEqual(row["directors"], [{"name": "A Director", "billing_order": 0}])
        self.assertEqual(len(row["cast"]), 2)
        self.assertEqual(row["starring"], [])
        for forbidden in ("year", "release_year", "release_date", "date_semantics", "imdb_id"):
            self.assertNotIn(forbidden, row)

    def test_product_classification_is_conservative_and_collections_not_split(self):
        cases = [
            ("Season 2", ["Movies"], {}, "series"),
            ("A Complete Series", ["Movies"], {}, "series"),
            ("3 Movie Collection", ["Movies"], {}, "collection"),
            ("The Trilogy", ["Movies"], {}, "collection"),
            ("Music Live In Concert", ["Movies"], {}, "concert_other"),
            ("Blank DVD", ["Electronics", "Blank Media"], {}, "non_movie"),
            ("Educational DVD", ["Movies & TV", "Movies"], {}, "uncertain"),
            ("Documentary", ["Movies & TV", "Movies"], {"Director": "Jane Doe"}, "movie"),
        ]
        self.write([{"asin": f"B{i:09d}", "title": title, "category": category, "details": details}
                    for i, (title, category, details, expected) in enumerate(cases, 1)])
        result = import_ucsd(self.source, self.db, self.output)
        output = [json.loads(line) for line in self.output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["classification"] for row in output], [case[3] for case in cases])
        self.assertEqual(output[2]["movies"], [])
        self.assertEqual(output[3]["movies"], [])
        self.assertEqual(sum(result["classification_counts"].values()), len(cases))

    def test_malformed_json_and_invalid_utf8_are_quarantined(self):
        self.write([b"bad json\n", b'{"asin":"B000000001","title":"\xff"}\n', b"[]\n", b'{"asin":"bad"}\n',
                    b'{"asin":"B000000001","title":"first","title":"second"}\n',
                    b'{"asin":"B000000001","price":NaN}\n',
                    {"asin": "B000000001", "title": "Valid evidence"}])
        result = import_ucsd(self.source, self.db, self.output)
        self.assertEqual((result["read_count"], result["invalid_count"], result["matched_count"]), (7, 6, 1))
        self.assertEqual(len(self.rows("SELECT * FROM metadata_quarantine")), 6)
        self.assertEqual(len(self.rows("SELECT * FROM metadata_product")), 1)

    def test_truncated_gzip_rolls_back_evidence_and_preserves_previous_output(self):
        self.write([{"asin": "B000000001", "title": "Valid evidence"}])
        self.source.write_bytes(self.source.read_bytes()[:-5])
        self.output.write_text("prior valid delivery\n", encoding="utf-8")
        with self.assertRaises((EOFError, gzip.BadGzipFile)):
            import_ucsd(self.source, self.db, self.output)
        self.assertEqual(len(self.rows("SELECT * FROM metadata_product")), 0)
        self.assertEqual(self.rows("SELECT status,gzip_verified FROM metadata_file")[0][:], ("failed", 0))
        self.assertEqual(self.output.read_text(encoding="utf-8"), "prior valid delivery\n")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_manifest_acquisition_timestamp_is_preserved(self):
        self.write([{"asin": "B000000001", "title": "Valid evidence"}])
        self.source.with_suffix(self.source.suffix + ".manifest.json").write_text(
            json.dumps({"acquired_at": "2026-10-24T10:00:00+08:00"}), encoding="utf-8")
        result = import_ucsd(self.source, self.db, self.output)
        self.assertEqual(result["acquired_at"], "2026-10-24T02:00:00+00:00")
        self.assertIn("manifest:", result["acquired_at_basis"])

    def test_duplicate_asins_preserve_each_candidate_with_stable_occurrence_identity(self):
        self.write([{"asin": "B000000001", "title": "First candidate"},
                    {"asin": "B000000001", "title": "Conflicting candidate"},
                    {"asin": "B000000002", "title": "Other product"}])
        result = import_ucsd(self.source, self.db, self.output)
        rows = [json.loads(line) for line in self.output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual((result["duplicate_asin_count"], result["duplicate_record_count"]), (1, 1))
        self.assertEqual([row["source_id"] for row in rows], ["ucsd2018:B000000001:1", "ucsd2018:B000000001:2", "ucsd2018:B000000002:1"])
        self.assertEqual(len(self.rows("SELECT * FROM metadata_product")), 3)


if __name__ == "__main__":
    unittest.main()
