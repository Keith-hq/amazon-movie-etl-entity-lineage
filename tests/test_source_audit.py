"""The source census is independently exercised without importing ETL parsing."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from amazon_etl.source_audit import audit_source, MAX_MALFORMED_EXAMPLES


def review(product=b"B000000001", user=b"USER1", text=b"A body"):
    return (b"product/productId: " + product + b"\nreview/userId: " + user +
            b"\nreview/profileName: Display\nreview/helpfulness: 0/0\nreview/score: 4.0\n"
            b"review/time: 1000000000\nreview/summary: A summary\nreview/text: " + text)


class SourceAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source.gz"

    def check_source(self, raw):
        self.source.write_bytes(gzip.compress(raw, mtime=0))
        return audit_source(self.source, self.root / "census.json")

    def test_final_record_without_final_newline_or_separator_is_counted(self):
        result = self.check_source(review() + b"\n\n" + review(b"B000000002", b"USER2"))
        self.assertEqual(result["counts"], {"reviews": 2, "products": 2, "users": 2})
        self.assertEqual(result["malformed_blocks"], 0)
        self.assertEqual(result["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertFalse(result["certification_ready"])
        self.assertFalse(result["official_baseline_matches"])
        self.assertEqual(json.loads((self.root / "census.json").read_text())["counts"], result["counts"])

    def test_text_field_prefixes_and_interior_blank_lines_do_not_create_fields(self):
        body = b"first\nreview/userId: FAKE\nreview/score: 0\n\nsecond paragraph\nproduct/productId: NOT_A_RECORD"
        result = self.check_source(review(text=body) + b"\n\n\n")
        self.assertEqual(result["counts"], {"reviews": 1, "products": 1, "users": 1})
        self.assertEqual(result["field_counts"]["review/userId"], 1)
        self.assertEqual(result["malformed_blocks"], 0)

    def test_summary_field_like_continuation_is_content_until_text(self):
        raw = review().replace(b"review/summary: A summary\n", b"review/summary: First\nreview/score: quoted value\n")
        result = self.check_source(raw)
        self.assertEqual(result["field_counts"]["review/score"], 1)
        self.assertEqual(result["malformed_blocks"], 0)

    def test_real_snap_profile_newline_and_oc_user_key_are_valid(self):
        raw = review(user=b"#oc-R1FQ7AEZE601ZD").replace(
            b"review/profileName: Display\n", b'review/profileName: nancy "crzyfnyfrog\nI love my purple pigtails."\n')
        result = self.check_source(raw)
        self.assertEqual(result["malformed_blocks"], 0)
        self.assertEqual(result["counts"], {"reviews": 1, "products": 1, "users": 1})

    def test_leading_trailing_blanks_bom_crlf_and_empty_gzip(self):
        raw = review().replace(b"\n", b"\r\n") + b"\r\n\r\n\r\n"
        result = self.check_source(b"\xef\xbb\xbf" + raw)
        self.assertEqual(result["counts"]["reviews"], 1)
        self.assertEqual(result["malformed_blocks"], 0)
        result = self.check_source(b"\n\n" + review() + b"\n\n")
        self.assertEqual(result["counts"]["reviews"], 1)
        self.assertEqual(result["malformed_blocks"], 0)
        result = self.check_source(b"")
        self.assertEqual(result["counts"], {"reviews": 0, "products": 0, "users": 0})

    def test_duplicate_missing_out_of_order_and_preamble_are_malformed(self):
        duplicate = review().replace(b"review/score: 4.0\n", b"review/score: 4.0\nreview/score: 2.0\n")
        missing = review().replace(b"review/time: 1000000000\n", b"")
        reversed_fields = review().replace(b"review/helpfulness: 0/0\nreview/score: 4.0", b"review/score: 4.0\nreview/helpfulness: 0/0")
        result = self.check_source(b"preamble\n\n" + duplicate + b"\n\n" + missing + b"\n\n" + reversed_fields)
        self.assertEqual(result["counts"]["reviews"], 4)
        self.assertEqual(result["malformed_blocks"], 4)
        self.assertIn("duplicate_field:review/score", result["malformed_examples"][1]["issues"])
        self.assertIn("review/time", result["malformed_examples"][2]["missing"])

    def test_malformed_examples_bounded_but_total_is_exact(self):
        count = MAX_MALFORMED_EXAMPLES + 57
        raw = b"\n\n".join(b"product/productId: B000000001\nreview/userId: USER" for _ in range(count))
        result = self.check_source(raw)
        self.assertEqual(result["counts"]["reviews"], count)
        self.assertEqual(result["malformed_blocks"], count)
        self.assertEqual(len(result["malformed_examples"]), MAX_MALFORMED_EXAMPLES)

    def test_blank_ids_are_not_invented_or_silently_removed(self):
        result = self.check_source(review(product=b"", user=b""))
        self.assertTrue(result["blank_product_ids"])
        self.assertTrue(result["blank_user_ids"])
        self.assertEqual(result["counts"]["products"], 1)
        self.assertFalse(result["certification_ready"])

    def test_truncated_and_bad_crc_never_certified_or_overwrite_report(self):
        self.check_source(review())
        previous = (self.root / "census.json").read_bytes()
        self.source.write_bytes(self.source.read_bytes()[:-5])
        with self.assertRaises((EOFError, gzip.BadGzipFile)):
            audit_source(self.source, self.root / "census.json")
        self.assertEqual(previous, (self.root / "census.json").read_bytes())
        compressed = bytearray(gzip.compress(review(), mtime=0))
        compressed[-8] ^= 1
        self.source.write_bytes(compressed)
        with self.assertRaises(gzip.BadGzipFile):
            audit_source(self.source)


if __name__ == "__main__":
    unittest.main()
