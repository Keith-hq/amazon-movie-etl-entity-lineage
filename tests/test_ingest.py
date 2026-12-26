"""Meaningful ingestion acceptance tests; fixtures are explicit synthetic bytes."""
from __future__ import annotations

import gzip
import hashlib
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from amazon_etl import ingest as module


def record(**changes: str) -> bytes:
    values = {
        "product/productId": "B000000001", "review/userId": "AUSER001",
        "review/profileName": "Reader", "review/helpfulness": "0/0",
        "review/score": "4.0", "review/time": "1000000000",
        "review/summary": "A summary: colon | comma, pipe",
        "review/text": "Full original body: including review/score: 0",
    }
    values.update(changes)
    return ("\n".join(f"{key}: {value}" for key, value in values.items()) + "\n").encode("utf-8")


class IngestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "movies.txt.gz"
        self.db = self.root / "warehouse.sqlite"

    def source(self, records: list[bytes], trailing: bytes = b"\n") -> None:
        self.path.write_bytes(gzip.compress(b"\n".join(records) + trailing, mtime=0))

    def rows(self, sql: str, parameters: tuple = ()) -> list[sqlite3.Row]:
        with closing(module.connect(self.db)) as connection:
            return connection.execute(sql, parameters).fetchall()

    def test_eight_fields_counts_utc_and_source_locator(self) -> None:
        self.source([record()])
        result = module.ingest(self.path, self.db, batch_size=1)
        self.assertEqual((result["status"], result["record_count"], result["valid_count"], result["quarantine_count"]),
                         ("complete", 1, 1, 0))
        row = self.rows("SELECT * FROM review")[0]
        file_hash = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.assertEqual(row["source_review_id"], hashlib.sha256(f"{file_hash}:1".encode()).hexdigest())
        self.assertEqual(row["review_time_utc"], "2001-09-09T01:46:40+00:00")
        self.assertEqual((row["helpful_votes"], row["total_votes"]), (0, 0))
        self.assertEqual((row["raw_start_line"], row["raw_end_line"]), (1, 8))
        with gzip.open(self.path, "rb") as stream:
            stream.seek(row["raw_start_offset"])
            self.assertEqual(stream.read(row["raw_end_offset"] - row["raw_start_offset"]), record())
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def test_text_and_summary_prefixes_and_empty_lines_are_content(self) -> None:
        original = record(**{
            "review/summary": "first\nreview/score: summary quoted prefix",
            "review/text": "body\nreview/score: 1\nreview/userId: quoted\n\nblank line survives\nproduct/productId: literal without separator",
        })
        self.source([original, record(**{"product/productId": "B000000002"})], trailing=b"\n\n\n")
        result = module.ingest(self.path, self.db)
        self.assertEqual((result["record_count"], result["valid_count"]), (2, 2))
        row = self.rows("SELECT summary,review_text FROM review WHERE product_id='B000000001'")[0]
        self.assertEqual(row["summary"], "first\nreview/score: summary quoted prefix")
        self.assertEqual(row["review_text"], "body\nreview/score: 1\nreview/userId: quoted\n\nblank line survives\nproduct/productId: literal without separator")

    def test_duplicate_and_missing_fields_are_quarantined_losslessly(self) -> None:
        repeated = record().replace(b"review/score: 4.0\n", b"review/score: 4.0\nreview/score: 2.0\n")
        missing = record().replace(b"review/time: 1000000000\n", b"")
        self.source([repeated, missing, record()])
        result = module.ingest(self.path, self.db, batch_size=2)
        self.assertEqual((result["record_count"], result["valid_count"], result["quarantine_count"]), (3, 1, 2))
        isolated = self.rows("SELECT * FROM quarantine ORDER BY record_number")
        self.assertIn("duplicate_field:review/score", isolated[0]["reasons_json"])
        self.assertEqual(isolated[0]["raw_bytes"], repeated)
        self.assertEqual(isolated[1]["raw_bytes"], missing)

    def test_real_snap_multiline_profile_and_opaque_oc_reviewer_identifier(self) -> None:
        # Source record 141601 has a newline in the display name; source record
        # 371998 supplies an opaque '#oc-R...' user ID. Neither is corrupt data.
        display = 'nancy "crzyfnyfrog\nI love my purple pigtails."'
        self.source([record(**{"review/profileName": display}),
                     record(**{"review/userId": "#oc-R1FQ7AEZE601ZD"})])
        result = module.ingest(self.path, self.db)
        self.assertEqual((result["record_count"], result["valid_count"], result["quarantine_count"]), (2, 2, 0))
        rows = self.rows("SELECT profile_name,reviewer_id FROM review ORDER BY record_number")
        self.assertEqual(rows[0]["profile_name"], display)
        self.assertEqual(rows[1]["reviewer_id"], "#oc-R1FQ7AEZE601ZD")

    def test_known_duplicate_field_inside_profile_is_still_quarantined(self) -> None:
        value = record().replace(b"review/profileName: Reader\n", b"review/profileName: Reader\nreview/userId: DUPLICATE\n")
        self.source([value])
        result = module.ingest(self.path, self.db)
        self.assertEqual((result["valid_count"], result["quarantine_count"]), (0, 1))
        self.assertIn("duplicate_field:review/userId", self.rows("SELECT reasons_json FROM quarantine")[0][0])

    def test_full_stream_latin1_detection_and_utf8_are_lossless(self) -> None:
        # The non-UTF-8 byte appears beyond the first 1 MiB probe chunk.
        body = b"plain " + b"a" * (1024 * 1024) + b" caf\xe9"
        latin_record = record().replace(b"Full original body: including review/score: 0", body)
        self.source([latin_record])
        result = module.ingest(self.path, self.db)
        self.assertEqual(result["encoding"], "latin-1")
        row = self.rows("SELECT review_text FROM review")[0]
        self.assertEqual(row["review_text"].encode("latin-1"), body)
        metadata = self.rows("SELECT encoding_decision FROM source_file")[0]
        self.assertIn("Strict UTF-8 fails", metadata["encoding_decision"])
        other_path = self.root / "utf8.gz"
        other_db = self.root / "utf8.sqlite"
        other_path.write_bytes(gzip.compress(record(**{"review/text": "中文 café 🎬"}), mtime=0))
        self.assertEqual(module.ingest(other_path, other_db)["encoding"], "utf-8")
        with closing(module.connect(other_db)) as connection:
            self.assertEqual(connection.execute("SELECT review_text FROM review").fetchone()[0], "中文 café 🎬")

    def test_bad_votes_nonfatal_invalid_scores_and_ids_are_isolated(self) -> None:
        cases = [record(**{"review/helpfulness": value}) for value in ("3/2", "-1/2", "words", "1/9223372036854775808")]
        cases += [record(**{"review/score": value}) for value in ("nan", "inf", "0", "6", "bad")]
        cases += [record(**{"product/productId": "bad"}), record(**{"review/userId": ""})]
        cases += [record(**{"review/time": "not a timestamp", "review/userId": "unknown"})]
        self.source(cases)
        result = module.ingest(self.path, self.db, batch_size=3)
        self.assertEqual((result["record_count"], result["valid_count"], result["quarantine_count"]), (12, 5, 7))
        invalid_votes = self.rows("SELECT helpfulness_raw,helpful_votes,total_votes FROM review WHERE record_number<=4")
        self.assertEqual(len(invalid_votes), 4)
        self.assertTrue(all(row["helpful_votes"] is None and row["total_votes"] is None for row in invalid_votes))
        self.assertEqual(len(self.rows("SELECT * FROM quality_issue WHERE issue_code='invalid_helpfulness'")), 4)
        self.assertEqual(self.rows("SELECT review_time,review_time_utc FROM review WHERE record_number=12")[0][0], None)
        self.assertEqual(len(self.rows("SELECT * FROM reviewer WHERE reviewer_id='unknown'")), 1)

    def test_exact_deduplication_includes_every_field_and_asin(self) -> None:
        changes = {
            "product/productId": "B000000002", "review/userId": "AUSER002",
            "review/profileName": "Other display name", "review/helpfulness": "1/1",
            "review/score": "5.0", "review/time": "1000000001",
            "review/summary": "Other summary", "review/text": "Other text",
        }
        self.source([record(), record()] + [record(**{key: value}) for key, value in changes.items()])
        result = module.ingest(self.path, self.db, batch_size=1)
        self.assertEqual((result["record_count"], result["duplicate_count"]), (10, 1))
        self.assertEqual(len(self.rows("SELECT * FROM logical_review")), 9)
        self.assertEqual(len(self.rows("SELECT * FROM review_mapping")), 10)

    def test_idempotent_second_run_is_noop_with_unchanged_ids(self) -> None:
        self.source([record(), record(), record(**{"product/productId": "B000000002"})])
        first = module.ingest(self.path, self.db, batch_size=2)
        before = [tuple(row) for row in self.rows("SELECT * FROM review ORDER BY source_review_id")]
        second = module.ingest(self.path, self.db)
        after = [tuple(row) for row in self.rows("SELECT * FROM review ORDER BY source_review_id")]
        self.assertEqual(first["file_id"], second["file_id"])
        self.assertEqual((second["status"], second["inserted_count"]), ("noop", 0))
        self.assertEqual(before, after)

    def test_interrupt_resume_and_last_partial_batch(self) -> None:
        self.source([record(**{"review/time": str(1000000000 + index)}) for index in range(7)])
        partial = module.ingest(self.path, self.db, batch_size=2, stop_after_batches=2)
        self.assertEqual((partial["status"], partial["record_count"]), ("interrupted", 4))
        self.assertEqual(self.rows("SELECT status FROM source_file")[0][0], "interrupted")
        complete = module.ingest(self.path, self.db, batch_size=2)
        self.assertEqual((complete["status"], complete["record_count"], complete["inserted_count"]), ("complete", 7, 3))
        self.assertEqual([row[0] for row in self.rows("SELECT record_number FROM review ORDER BY record_number")], list(range(1, 8)))
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def test_keyboard_interrupt_after_commit_restarts_from_durable_checkpoint(self) -> None:
        self.source([record(**{"review/time": str(1000000000 + index)}) for index in range(5)])
        writer = module._write_batch
        def interrupted(*args, **kwargs):
            writer(*args, **kwargs)
            raise KeyboardInterrupt("simulated signal after commit")
        with patch.object(module, "_write_batch", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                module.ingest(self.path, self.db, batch_size=2)
        self.assertEqual(self.rows("SELECT record_number FROM ingest_checkpoint")[0][0], 2)
        result = module.ingest(self.path, self.db, batch_size=2)
        self.assertEqual((result["record_count"], result["inserted_count"]), (5, 3))

    def test_failed_batch_rolls_back_rows_and_checkpoint_together(self) -> None:
        self.source([record(), record(**{"review/time": "1000000001"}), record(**{"review/time": "1000000002"})])
        connection = module.connect(self.db)
        module.initialize(connection)
        connection.execute("""CREATE TRIGGER deliberate_failure BEFORE INSERT ON review
            WHEN NEW.record_number=2 BEGIN SELECT RAISE(ABORT, 'deliberate test failure'); END""")
        connection.close()
        with self.assertRaises(sqlite3.IntegrityError):
            module.ingest(self.path, self.db, batch_size=2)
        self.assertEqual(len(self.rows("SELECT * FROM review")), 0)
        self.assertEqual(len(self.rows("SELECT * FROM product")), 0)
        self.assertEqual(len(self.rows("SELECT * FROM logical_review")), 0)
        self.assertEqual(self.rows("SELECT record_number FROM ingest_checkpoint")[0][0], 0)
        with closing(module.connect(self.db)) as connection:
            connection.execute("DROP TRIGGER deliberate_failure")
            connection.commit()
        self.assertEqual(module.ingest(self.path, self.db, batch_size=2)["valid_count"], 3)

    def test_truncated_gzip_never_marks_source_complete(self) -> None:
        self.source([record()])
        self.path.write_bytes(self.path.read_bytes()[:-5])
        with self.assertRaises((EOFError, gzip.BadGzipFile)):
            module.ingest(self.path, self.db)
        source = self.rows("SELECT * FROM source_file")[0]
        self.assertEqual(source["status"], "failed")
        self.assertEqual(source["gzip_verified"], 0)
        self.assertIsNone(source["completed_at"])
        self.assertEqual(len(self.rows("SELECT * FROM review")), 0)

    def test_bad_crc_is_rejected_and_empty_gzip_has_zero_records(self) -> None:
        self.source([record()])
        damaged = bytearray(self.path.read_bytes())
        damaged[-8] ^= 1
        self.path.write_bytes(damaged)
        with self.assertRaises(gzip.BadGzipFile):
            module.ingest(self.path, self.db)
        empty = self.root / "empty.gz"
        empty.write_bytes(gzip.compress(b"", mtime=0))
        empty_db = self.root / "empty.sqlite"
        result = module.ingest(empty, empty_db)
        self.assertEqual((result["status"], result["record_count"]), ("complete", 0))

    def test_invalid_parameters_fail_before_creating_database(self) -> None:
        for batch_size, stop in ((0, None), (1, 0), (-1, None)):
            with self.assertRaises(ValueError):
                module.ingest(self.path, self.db, batch_size=batch_size, stop_after_batches=stop)
        self.assertFalse(self.db.exists())

    def test_exclusive_import_lock_and_release_after_exception(self) -> None:
        self.source([record()])
        with module.ingest_lock(self.db):
            with self.assertRaisesRegex(RuntimeError, "Another review importer"):
                module.ingest(self.path, self.db)
        self.assertFalse(self.db.exists())
        self.assertEqual(module.ingest(self.path, self.db)["valid_count"], 1)

    def test_resume_closes_abandoned_run_without_changing_review_counts(self) -> None:
        self.source([record(), record(**{"review/userId": "AUSER002"})])
        first = module.ingest(self.path, self.db, batch_size=1, stop_after_batches=1)
        with closing(module.connect(self.db)) as connection:
            connection.execute("UPDATE etl_run SET status='running',ended_at=NULL WHERE run_id=?", (first["run_id"],))
            connection.commit()
        result = module.ingest(self.path, self.db, batch_size=1)
        self.assertEqual(result["valid_count"], 2)
        prior = self.rows("SELECT status,ended_at,error FROM etl_run WHERE run_id=?", (first["run_id"],))[0]
        self.assertEqual(prior["status"], "interrupted")
        self.assertIsNotNone(prior["ended_at"])
        self.assertIn("exclusive ingestion lock", prior["error"])


if __name__ == "__main__":
    unittest.main()
