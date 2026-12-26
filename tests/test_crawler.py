"""Fixed HTML fixtures test evidence boundaries; no network access is used."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from amazon_etl.crawler import (
    AttemptAuditMiddleware, FailClosedRobotsGuard, crawler_settings, ensure_crawl_schema,
    export_page_metadata, import_snapshot, parse_product_page,
)

ASIN = "B000000001"
URL = "https://www.amazon.com/dp/" + ASIN


def html_fixture(title="Example DVD", schema=None, details="", asin=ASIN, breadcrumb=""):
    ld = '<script type="application/ld+json">' + json.dumps(schema) + '</script>' if schema else ""
    return f'''<html><head><link rel="canonical" href="https://www.amazon.com/dp/{asin}">{ld}</head>
      <body><input id="ASIN" value="{asin}"><span id="productTitle">{title}</span>
      <div id="wayfinding-breadcrumbs_feature_div">{breadcrumb}</div>
      <table id="productDetails_detailBullets_sections1">{details}</table></body></html>'''


class ParserTests(unittest.TestCase):
    def test_mobile_title_wrapper_does_not_hide_product_title(self):
        page = f'''<html><head><link rel="canonical" href="https://www.amazon.com/dp/{ASIN}"></head>
          <body><input id="ASIN" value="{ASIN}"><h1 id="title">   <span id="productTitle">Mobile DVD</span></h1></body></html>'''
        result = parse_product_page(page, ASIN, "https://www.amazon.com/gp/aw/d/" + ASIN)
        self.assertEqual(result["crawl_status"], "success")
        self.assertEqual(result["title"], "Mobile DVD")

    def test_movie_schema_and_missing_values(self):
        page = html_fixture(schema={"@type": "Movie", "name": "Example", "director": {"name": "Director One", "url": "https://imdb.com/name/nm1234567/"}, "actor": [{"name": "Actor One"}], "datePublished": "1999", "genre": ["Drama"], "sameAs": "https://imdb.com/title/tt1234567/"})
        result = parse_product_page(page, ASIN, URL)
        self.assertEqual(result["crawl_status"], "success")
        self.assertEqual(result["classification"], "movie")
        self.assertEqual(result["release_year"], 1999)
        self.assertIsNone(result["release_date"])
        self.assertEqual(result["directors"][0]["external_id"], "nm1234567")
        self.assertEqual(result["external_ids"]["imdb"], "tt1234567")

    def test_dvd_title_alone_is_uncertain(self):
        result = parse_product_page(html_fixture("Example Blu-ray DVD"), ASIN, URL)
        self.assertEqual(result["classification"], "uncertain")
        self.assertIsNone(result["release_year"])
        self.assertEqual(result["directors"], [])

    def test_table_evidence_can_identify_movie(self):
        result = parse_product_page(html_fixture(details="<tr><th>Director</th><td>Jane Doe</td></tr><tr><th>Actors</th><td>John Doe</td></tr>"), ASIN, URL)
        self.assertEqual(result["classification"], "movie")
        self.assertEqual(result["directors"], [{"name": "Jane Doe"}])

    def test_six_way_classification(self):
        cases = [("Example Complete Series", {"@type": "TVSeries"}, "series"),
                 ("Example Trilogy Box Set", None, "collection"),
                 ("Live Concert DVD", None, "concert_other"),
                 ("Example Paperback", {"@type": "Book"}, "non_movie"),
                 ("Example DVD", {"@type": "Movie"}, "movie"),
                 ("Example DVD", None, "uncertain")]
        for title, schema, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(parse_product_page(html_fixture(title, schema), ASIN, URL)["classification"], expected)

    def test_http_200_captcha_never_success(self):
        result = parse_product_page('<html><title>Robot Check</title><body>Enter the characters you see</body></html>', ASIN, URL)
        self.assertEqual(result["crawl_status"], "blocked")

    def test_redirect_asin_mismatch(self):
        result = parse_product_page(html_fixture(asin="B000000002"), ASIN, "https://www.amazon.com/dp/B000000002")
        self.assertEqual(result["crawl_reason"], "redirected_to_different_asin")
        self.assertNotEqual(result["crawl_status"], "success")

    def test_primary_asin_conflict(self):
        result = parse_product_page(html_fixture(asin="B000000002"), ASIN, URL)
        self.assertEqual(result["crawl_reason"], "primary_asin_mismatch_or_ambiguous")

    def test_redirect_to_other_host_never_success(self):
        result = parse_product_page(html_fixture(), ASIN, "https://example.com/dp/" + ASIN)
        self.assertEqual(result["crawl_reason"], "unapproved_final_host")

    def test_url_alone_cannot_prove_identity(self):
        result = parse_product_page('<html><span id="productTitle">Example DVD</span></html>', ASIN, URL)
        self.assertEqual(result["crawl_reason"], "missing_primary_asin_evidence")

    def test_product_release_is_not_movie_release(self):
        result = parse_product_page(html_fixture(details="<tr><th>Release date</th><td>January 1, 2004</td></tr>"), ASIN, URL)
        self.assertIsNone(result["release_date"])
        self.assertIsNone(result["release_year"])
        self.assertEqual(result["edition"]["product_release_date"], "January 1, 2004")

    def test_invalid_date_does_not_create_year(self):
        result = parse_product_page(html_fixture(schema={"@type": "Movie", "datePublished": "2000-02-30"}), ASIN, URL)
        self.assertIsNone(result["release_date"])
        self.assertIsNone(result["release_year"])

    def test_http_errors_are_explicit(self):
        for code, expected in [(404, "not_found"), (410, "not_found"), (403, "blocked"), (429, "blocked"), (503, "blocked"), (500, "parse_failed")]:
            with self.subTest(code=code):
                self.assertEqual(parse_product_page("", ASIN, URL, code)["crawl_status"], expected)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "etl.sqlite"
        self.con = sqlite3.connect(self.db)
        self.con.row_factory = sqlite3.Row
        ensure_crawl_schema(self.con)
        self.con.execute("INSERT INTO product(product_id) VALUES(?)", (ASIN,))
        self.con.commit()

    def tearDown(self):
        self.con.close()
        self.temp.cleanup()

    def test_offline_import_preserves_history_and_never_live(self):
        path = Path(self.temp.name) / "fixture.html"
        path.write_text(html_fixture(schema={"@type": "Movie", "name": "Example"}), encoding="utf-8")
        for _ in range(2):
            result = import_snapshot(self.db, ASIN, path)
            self.assertEqual(result["source_type"], "offline")
            self.assertEqual(result["network_attempt"], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM crawl_attempt").fetchone()[0], 2)
        self.assertEqual(self.con.execute("SELECT SUM(network_attempt) FROM crawl_attempt").fetchone()[0], 0)
        out = Path(self.temp.name) / "pages.jsonl"
        self.assertEqual(export_page_metadata(self.db, out)["exported_source_records"], 1)
        exported = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(exported["product_id"], ASIN)
        self.assertEqual(exported["source_kind"], "offline_snapshot")
        self.assertEqual(len(exported["snapshot_sha256"]), 64)

    def test_retry_redirect_and_cache_have_separate_audit_rows(self):
        middleware = AttemptAuditMiddleware()
        spider = SimpleNamespace(audit_con=self.con, snapshot_dir=self.temp.name, session_id="test-session")
        request = SimpleNamespace(url=URL, meta={"product_id": ASIN, "original_url": URL})
        middleware.process_request(request, spider)
        first_id = request.meta["audit_attempt_id"]
        middleware.process_response(request, SimpleNamespace(body=b"retry", flags=[], status=500, url=URL), spider)
        request.meta["retry_times"] = 1
        middleware.process_request(request, spider)
        second_id = request.meta["audit_attempt_id"]
        self.assertNotEqual(first_id, second_id)
        middleware.process_response(request, SimpleNamespace(body=b"cached", flags=["cached"], status=200, url=URL), spider)
        rows = self.con.execute("SELECT * FROM crawl_attempt ORDER BY rowid").fetchall()
        self.assertEqual([r["network_attempt"] for r in rows], [1, 0])
        self.assertEqual([r["source_type"] for r in rows], ["live", "cache"])
        self.assertEqual(rows[1]["retry_number"], 1)
        self.assertTrue(Path(rows[0]["snapshot_path"]).exists())

    def test_settings_enforce_safety_boundaries(self):
        settings = crawler_settings(self.temp.name)
        self.assertTrue(settings["ROBOTSTXT_OBEY"])
        self.assertEqual(settings["CONCURRENT_REQUESTS"], 1)
        self.assertGreaterEqual(settings["DOWNLOAD_DELAY"], 5)
        self.assertNotIn(429, settings["RETRY_HTTP_CODES"])
        with self.assertRaises(ValueError):
            crawler_settings(self.temp.name, delay=1)
        with self.assertRaises(ValueError):
            crawler_settings(self.temp.name, retries=9)

    def test_robots_failure_fails_closed_after_scrapy_parser(self):
        from scrapy.exceptions import IgnoreRequest
        middleware = AttemptAuditMiddleware()
        guard = FailClosedRobotsGuard()
        spider = SimpleNamespace(audit_con=self.con, snapshot_dir=self.temp.name, session_id="robots-session")
        request = SimpleNamespace(url="https://www.amazon.com/robots.txt", meta={"dont_obey_robotstxt": True})
        middleware.process_request(request, spider)
        middleware.process_response(request, SimpleNamespace(body=b"Denied", flags=[], status=403, url=request.url), spider)
        product = SimpleNamespace(url=URL, meta={"product_id": ASIN})
        with self.assertRaisesRegex(IgnoreRequest, "robots_unavailable"):
            guard.process_request(product, spider)
        # A missing robots file is distinguishable from access denial.
        del spider.robots_failures
        request.meta = {"dont_obey_robotstxt": True}
        middleware.process_request(request, spider)
        middleware.process_response(request, SimpleNamespace(body=b"Missing", flags=[], status=404, url=request.url), spider)
        self.assertIsNone(guard.process_request(product, spider))


if __name__ == "__main__":
    unittest.main()
