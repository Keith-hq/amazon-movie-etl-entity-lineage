"""Conservative Amazon product collection with immutable response evidence.

No login, CAPTCHA solving, proxy rotation, or access-control bypass is implemented.
Only product pages with matching primary ASIN evidence count as success. HTML
snapshots supplied by a user have source_type=offline and never become live hits.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

RULE_VERSION = "product-page-v1.0.0"
ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
ASIN_URL_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)", re.I)
STATUSES = ("success", "not_found", "blocked", "timeout", "parse_failed", "not_collected")
CLASSES = ("movie", "non_movie", "collection", "series", "concert_other", "uncertain")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _clean(value):
    return re.sub(r"\s+", " ", value or "").strip() or None


def _values(value):
    return value if isinstance(value, list) else ([value] if value is not None else [])


def _json_nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from _json_nodes(item)
    elif isinstance(value, dict):
        yield value
        for key in ("@graph", "mainEntity", "itemListElement", "item"):
            if key in value:
                yield from _json_nodes(value[key])


def _people(value):
    result = []
    for item in _values(value):
        name = _clean(item.get("name")) if isinstance(item, dict) else _clean(str(item))
        if not name:
            continue
        person = {"name": name}
        if isinstance(item, dict):
            url = item.get("url") or item.get("@id")
            if url:
                person["source_url"] = url
                match = re.search(r"\b(nm\d+)\b", str(url))
                if match:
                    person["external_id"] = match[1]
        if person not in result:
            result.append(person)
    return result


def parse_product_page(html, target_asin, final_url, status=200, allowed_hosts=("amazon.com", "www.amazon.com")):
    """Pure parser, suitable for fixed offline HTML fixtures.

    Product release dates stay in edition.product_release_date. Only schema.org
    Movie.datePublished supplies a work release date/year. DVD/Blu-ray alone is
    insufficient movie evidence, and missing values remain JSON null.
    """
    from parsel import Selector

    target_asin = target_asin.upper()
    result = {"crawl_status": "parse_failed", "crawl_reason": None,
              "classification": "uncertain", "title": None,
              "directors": [], "cast": [], "genres": [],
              "release_year": None, "release_date": None,
              "release_precision": None, "external_ids": {}, "edition": {},
              "evidence": {"rule_version": RULE_VERSION, "target_asin": target_asin}}
    if urlsplit(final_url or "").hostname not in allowed_hosts:
        result["crawl_reason"] = "unapproved_final_host"
        return result
    if status in (404, 410):
        result.update(crawl_status="not_found", crawl_reason="http_not_found")
        return result
    if status in (401, 403, 407, 429, 503):
        result.update(crawl_status="blocked", crawl_reason=f"http_{status}")
        return result
    if not 200 <= status < 300:
        result["crawl_reason"] = f"http_{status}"
        return result
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    selector = Selector(text=html)
    visible = _clean(" ".join(selector.xpath("//body//text()[not(ancestor::script) and not(ancestor::style)]").getall())) or ""
    page_title = _clean(selector.css("title::text").get()) or ""
    blocked_markers = ("validatecaptcha", "robot check", "enter the characters you see", "not a robot", "automated access to amazon", "sorry, we just need to make sure")
    if any(marker in (html.lower() if marker == "validatecaptcha" else (visible + " " + page_title).lower()) for marker in blocked_markers):
        result.update(crawl_status="blocked", crawl_reason="verification_or_robot_page")
        return result
    if any(x in page_title.lower() for x in ("page not found", "sorry! something went wrong", "amazon.com: sorry")):
        result.update(crawl_status="not_found", crawl_reason="soft_not_found")
        return result
    primary = set()
    for raw in selector.css("input#ASIN::attr(value), input[name='ASIN']::attr(value)").getall():
        if ASIN_RE.fullmatch(raw.strip().upper()):
            primary.add(raw.strip().upper())
    for canonical in selector.css("link[rel='canonical']::attr(href)").getall():
        match = ASIN_URL_RE.search(canonical)
        if match:
            primary.add(match[1].upper())
    url_match = ASIN_URL_RE.search(final_url or "")
    returned_asin = url_match[1].upper() if url_match else None
    result["evidence"].update(primary_asins=sorted(primary), final_url_asin=returned_asin)
    if returned_asin and returned_asin != target_asin:
        result["crawl_reason"] = "redirected_to_different_asin"
        return result
    if primary and primary != {target_asin}:
        result["crawl_reason"] = "primary_asin_mismatch_or_ambiguous"
        return result
    if target_asin not in primary:
        result["crawl_reason"] = "missing_primary_asin_evidence"
        return result
    nodes = []
    json_errors = 0
    for raw in selector.css("script[type='application/ld+json']::text").getall():
        try:
            nodes.extend(_json_nodes(json.loads(raw)))
        except (ValueError, TypeError):
            json_errors += 1
    movie_nodes = [n for n in nodes if "Movie" in _values(n.get("@type"))]
    types = sorted({str(t) for n in nodes for t in _values(n.get("@type"))})
    movie = movie_nodes[0] if len(movie_nodes) == 1 else {}
    title_texts = [_clean(value) for value in selector.css("#productTitle::text, #title::text").getall()]
    title = next((value for value in title_texts if value), "") or _clean(movie.get("name"))
    if not title:
        for node in nodes:
            if "Product" in _values(node.get("@type")):
                title = _clean(node.get("name"))
                break
    if not title:
        result["crawl_reason"] = "missing_product_title"
        return result
    result["title"] = title
    details = {}
    for row in selector.css("#productDetails_detailBullets_sections1 tr, #productDetails_techSpec_section_1 tr, #productDetails_db_sections tr"):
        key = _clean(" ".join(row.css("th ::text, th::text").getall()))
        value = _clean(" ".join(row.css("td ::text, td::text").getall()))
        if key and value:
            details[key.lower().strip(": \u200e\u200f")] = value
    for row in selector.css("#detailBullets_feature_div li"):
        key = _clean(" ".join(row.css(".a-text-bold::text").getall()))
        full = _clean(" ".join(row.css("::text").getall()))
        if key and full:
            details[key.lower().strip(": \u200e\u200f")] = full.replace(key, "", 1).lstrip(": \u200e\u200f")
    directors = _people(movie.get("director"))
    cast = _people(movie.get("actor"))
    for key, value in details.items():
        if key in ("director", "directors") and not directors:
            directors = _people([x.strip() for x in re.split(r"[,;]", value) if x.strip()])
        if key in ("actors", "actor") and not cast:
            cast = _people([x.strip() for x in re.split(r"[,;]", value) if x.strip()])
    edition_keys = {"format": "format", "language": "language", "subtitles": "subtitles", "region code": "region_code", "studio": "publisher", "release date": "product_release_date", "number of discs": "disc_count", "run time": "runtime_raw"}
    result["edition"] = {new: details[old] for old, new in edition_keys.items() if old in details}
    result.update(directors=directors, cast=cast)
    if movie:
        published = str(movie.get("datePublished", ""))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
            try:
                datetime.strptime(published, "%Y-%m-%d")
                result.update(release_date=published, release_year=int(published[:4]), release_precision="day")
            except ValueError:
                pass
        elif re.fullmatch(r"\d{4}", published):
            result.update(release_year=int(published), release_precision="year")
        result["genres"] = [str(x) for x in _values(movie.get("genre")) if x]
        for url in _values(movie.get("sameAs")) + _values(movie.get("url")):
            match = re.search(r"\b(tt\d+)\b", str(url))
            if match:
                result["external_ids"]["imdb"] = match[1]
    breadcrumbs = _clean(" ".join(selector.css("#wayfinding-breadcrumbs_feature_div ::text").getall())) or ""
    classification_text = " ".join((title, breadcrumbs, " ".join(details.values()))).lower()
    reasons = []
    if any(t in types for t in ("TVSeries", "TVSeason", "TVEpisode")) or re.search(r"\b(?:season \d+|complete series|television series|tv series)\b", classification_text):
        classification, reasons = "series", ["schema_or_explicit_tv_series"]
    elif re.search(r"\b(?:concert|music video|live performance)\b", classification_text) or "MusicRecording" in types or "MusicAlbum" in types:
        classification, reasons = "concert_other", ["schema_or_explicit_music_performance"]
    elif len(movie_nodes) > 1 or re.search(r"\b(?:\d+[- ]film collection|movie collection|film collection|trilogy|double feature|box set)\b", classification_text):
        classification, reasons = "collection", ["multiple_works_or_explicit_collection"]
    elif movie or (directors and (cast or "movies" in breadcrumbs.lower())):
        classification, reasons = "movie", ["schema_movie" if movie else "director_and_cast_or_movie_category"]
    elif any(t in types for t in ("Book", "VideoGame", "SoftwareApplication")) or re.search(r"\b(?:video games|books|audio cd|paperback|hardcover)\b", breadcrumbs.lower() + " " + classification_text):
        classification, reasons = "non_movie", ["explicit_non_movie_category"]
    else:
        classification, reasons = "uncertain", ["insufficient_work_type_evidence"]
    result["evidence"].update(classification_reasons=reasons, schema_types=types, details=details, breadcrumbs=breadcrumbs, json_ld_errors=json_errors, cast_scope="source_listed_actors_not_inferred_starring")
    result.update(crawl_status="success", crawl_reason="matching_asin_product_page", classification=classification)
    return result


def _connect(db_path):
    con = sqlite3.connect(str(db_path), timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


def ensure_crawl_schema(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS product (
      product_id TEXT PRIMARY KEY, crawl_status TEXT NOT NULL DEFAULT 'not_collected',
      crawl_reason TEXT NOT NULL DEFAULT 'not_attempted', classification TEXT NOT NULL DEFAULT 'uncertain');
    CREATE TABLE IF NOT EXISTS crawl_attempt (
      attempt_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, product_id TEXT,
      source_type TEXT NOT NULL CHECK(source_type IN ('live','offline','cache','policy')),
      original_url TEXT NOT NULL, request_url TEXT NOT NULL, final_url TEXT,
      url_sha256 TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
      http_status INTEGER, crawl_status TEXT NOT NULL, reason TEXT,
      snapshot_path TEXT, content_sha256 TEXT,
      network_attempt INTEGER NOT NULL DEFAULT 0 CHECK(network_attempt IN (0,1)),
      retry_number INTEGER NOT NULL DEFAULT 0, redirect_chain_json TEXT NOT NULL DEFAULT '[]',
      rule_version TEXT NOT NULL,
      FOREIGN KEY(product_id) REFERENCES product(product_id));
    CREATE INDEX IF NOT EXISTS idx_crawl_attempt_product ON crawl_attempt(product_id);
    CREATE TABLE IF NOT EXISTS product_page (
      attempt_id TEXT PRIMARY KEY REFERENCES crawl_attempt(attempt_id),
      product_id TEXT NOT NULL REFERENCES product(product_id), source_type TEXT NOT NULL,
      url TEXT NOT NULL, snapshot_path TEXT NOT NULL, content_sha256 TEXT NOT NULL,
      metadata_json TEXT NOT NULL, classification TEXT NOT NULL, captured_at TEXT NOT NULL);
    """)
    con.commit()


def _snapshot(snapshot_dir, body):
    digest = _sha(body)
    path = Path(snapshot_dir).resolve() / digest[:2] / (digest + ".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(body)
    elif _sha(path.read_bytes()) != digest:
        raise ValueError("Existing content-addressed snapshot failed SHA-256 verification")
    return str(path), digest


def _update_product(con, asin, parsed):
    con.execute("UPDATE product SET crawl_status=?,crawl_reason=?,classification=CASE WHEN ?='success' THEN ? ELSE classification END WHERE product_id=?",
                (parsed["crawl_status"], parsed["crawl_reason"], parsed["crawl_status"], parsed["classification"], asin))


def import_snapshot(db_path, asin, path, url=None):
    """Import a user-supplied snapshot with explicit offline provenance."""
    asin = asin.upper()
    if not ASIN_RE.fullmatch(asin):
        raise ValueError("ASIN must contain exactly 10 uppercase letters/digits")
    snapshot_path = Path(path).resolve()
    body = snapshot_path.read_bytes()
    url = url or f"https://www.amazon.com/dp/{asin}"
    parsed = parse_product_page(body, asin, url)
    attempt_id, timestamp = str(uuid.uuid4()), _now()
    with closing(_connect(db_path)) as con:
        ensure_crawl_schema(con)
        if not con.execute("SELECT 1 FROM product WHERE product_id=?", (asin,)).fetchone():
            raise ValueError("Snapshot ASIN must exist in the complete product inventory")
        con.execute("""INSERT INTO crawl_attempt(attempt_id,session_id,product_id,source_type,original_url,request_url,final_url,url_sha256,started_at,finished_at,http_status,crawl_status,reason,snapshot_path,content_sha256,network_attempt,rule_version)
          VALUES(?,?,?,'offline',?,?,?,?,?,?,200,?,?,?,?,0,?)""",
          (attempt_id, attempt_id, asin, url, url, url, _sha(url.encode()), timestamp, timestamp, parsed["crawl_status"], parsed["crawl_reason"], str(snapshot_path), _sha(body), RULE_VERSION))
        _update_product(con, asin, parsed)
        if parsed["crawl_status"] == "success":
            con.execute("INSERT INTO product_page VALUES(?,?, 'offline',?,?,?,?,?,?)",
                        (attempt_id, asin, url, str(snapshot_path), _sha(body), _dump(parsed), parsed["classification"], timestamp))
        con.commit()
    return {**parsed, "attempt_id": attempt_id, "source_type": "offline", "network_attempt": 0}


def export_page_metadata(db_path, output_path):
    """Export all distinct successful evidence versions for the entity CLI.

    Each snapshot is a distinct source; a later fetch cannot replace an older
    assertion's evidence. Cache observations do not increase source cardinality.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with closing(_connect(db_path)) as con, output_path.open("w", encoding="utf-8", newline="\n") as out:
        ensure_crawl_schema(con)
        rows = con.execute("SELECT * FROM product_page GROUP BY product_id,content_sha256,source_type ORDER BY product_id,captured_at")
        for row in rows:
            item = json.loads(row["metadata_json"])
            item.update(source_id="page:" + row["product_id"],
                        source_kind="offline_snapshot" if row["source_type"] == "offline" else "amazon_page",
                        source_type=row["source_type"], url=row["url"],
                        snapshot_sha256=row["content_sha256"], snapshot_path=row["snapshot_path"],
                        acquired_at=row["captured_at"], product_id=row["product_id"])
            item["imdb_id"] = item.get("external_ids", {}).get("imdb")
            if item["classification"] == "collection":
                item["movies"] = []
            out.write(_dump(item) + "\n")
            count += 1
    return {"exported_source_records": count, "output_path": str(output_path.resolve())}


def crawler_settings(snapshot_dir, delay=5, retries=1):
    if delay < 5:
        raise ValueError("DOWNLOAD_DELAY must be at least 5 seconds")
    if not 0 <= retries <= 2:
        raise ValueError("Retries must be between 0 and 2")
    return {"ROBOTSTXT_OBEY": True, "CONCURRENT_REQUESTS": 1,
            "CONCURRENT_REQUESTS_PER_DOMAIN": 1, "DOWNLOAD_DELAY": float(delay),
            "RANDOMIZE_DOWNLOAD_DELAY": False, "DOWNLOAD_DELAY_JITTER": 0,
            "AUTOTHROTTLE_ENABLED": True, "AUTOTHROTTLE_START_DELAY": float(delay),
            "AUTOTHROTTLE_MAX_DELAY": 60, "AUTOTHROTTLE_TARGET_CONCURRENCY": 1,
            "RETRY_TIMES": retries, "RETRY_HTTP_CODES": [408, 500, 502, 504, 522, 524],
            "DOWNLOAD_TIMEOUT": 30, "COOKIES_ENABLED": False, "TELNETCONSOLE_ENABLED": False,
            "USER_AGENT": "AmazonMovieETL/1.0 (+https://github.com/Keith-hq/amazon-movie-etl-entity-lineage)",
            "HTTPCACHE_ENABLED": True, "HTTPCACHE_DIR": str(Path(snapshot_dir).resolve() / "httpcache"),
            "HTTPCACHE_EXPIRATION_SECS": 86400, "HTTPCACHE_IGNORE_HTTP_CODES": [401, 403, 429, 500, 502, 503, 504],
            "HTTPERROR_ALLOW_ALL": True, "REDIRECT_MAX_TIMES": 3,
            "LOG_LEVEL": "INFO", "WARN_ON_GENERATOR_RETURN_VALUE": False,
            "DOWNLOADER_MIDDLEWARES": {"amazon_etl.crawler.FailClosedRobotsGuard": 110,
                                       "amazon_etl.crawler.AttemptAuditMiddleware": 850}}


class FailClosedRobotsGuard:
    """Scrapy normally allows when robots retrieval fails; this project denies.

    The standard RobotsTxtMiddleware still performs rule parsing and enforcement.
    This additional guard runs after it and requires a successful robots fetch,
    except the standardized 404/410 absence of a robots file.
    """
    def process_request(self, request, spider):
        from scrapy.exceptions import IgnoreRequest
        host = urlsplit(request.url).hostname
        if host not in ("amazon.com", "www.amazon.com"):
            raise IgnoreRequest("Unapproved host")
        if request.meta.get("dont_obey_robotstxt"):
            return None
        if host in getattr(spider, "robots_failures", {}):
            raise IgnoreRequest("robots_unavailable: " + spider.robots_failures[host])


class AttemptAuditMiddleware:
    """Record every response before retry/redirect middleware consumes it.

    Cached responses have network_attempt=0; retries and redirects each create a
    separate row. The original requested ASIN is maintained through redirect meta.
    """
    def process_request(self, request, spider):
        if not hasattr(spider, "audit_con"):
            return None
        attempt_id = str(uuid.uuid4())
        request.meta["audit_attempt_id"] = attempt_id
        asin = request.meta.get("product_id")
        spider.audit_con.execute("""INSERT INTO crawl_attempt(attempt_id,session_id,product_id,source_type,original_url,request_url,url_sha256,started_at,crawl_status,retry_number,rule_version)
          VALUES(?,?,?,'live',?,?,?,?, 'not_collected',?,?)""",
          (attempt_id, spider.session_id, asin, request.meta.get("original_url", request.url), request.url, _sha(request.url.encode()), _now(), request.meta.get("retry_times", 0), RULE_VERSION))
        spider.audit_con.commit()

    def process_response(self, request, response, spider):
        if not hasattr(spider, "audit_con"):
            return response
        attempt_id = request.meta.get("audit_attempt_id")
        if not attempt_id:
            self.process_request(request, spider)
            attempt_id = request.meta["audit_attempt_id"]
        path, digest = _snapshot(spider.snapshot_dir, response.body)
        cached = "cached" in response.flags
        code = response.status
        if urlsplit(request.url).path == "/robots.txt" and code not in (200, 404, 410):
            spider.robots_failures = getattr(spider, "robots_failures", {})
            spider.robots_failures[urlsplit(request.url).hostname] = f"http_{code}"
        status = "not_found" if code in (404, 410) else "blocked" if code in (401, 403, 429, 503) else "not_collected"
        reason = "redirect_response" if 300 <= code < 400 else f"response_http_{code}"
        spider.audit_con.execute("""UPDATE crawl_attempt SET source_type=?,final_url=?,finished_at=?,http_status=?,crawl_status=?,reason=?,snapshot_path=?,content_sha256=?,network_attempt=?,redirect_chain_json=? WHERE attempt_id=?""",
          ("cache" if cached else "live", response.url, _now(), code, status, reason, path, digest, 0 if cached else 1, _dump(request.meta.get("redirect_urls", [])), attempt_id))
        spider.audit_con.commit()
        return response

    def process_exception(self, request, exception, spider):
        if not hasattr(spider, "audit_con"):
            return None
        attempt_id = request.meta.get("audit_attempt_id")
        if attempt_id:
            name = type(exception).__name__
            status = "timeout" if "timeout" in name.lower() else "parse_failed"
            spider.audit_con.execute("UPDATE crawl_attempt SET finished_at=?,crawl_status=?,reason=?,network_attempt=1 WHERE attempt_id=?",
                                     (_now(), status, name, attempt_id))
            spider.audit_con.commit()
        if urlsplit(request.url).path == "/robots.txt":
            spider.robots_failures = getattr(spider, "robots_failures", {})
            spider.robots_failures[urlsplit(request.url).hostname] = type(exception).__name__


def crawl(db_path, snapshot_dir, limit=100, delay=5, retries=1, include_failed=False):
    """Run a bounded Scrapy trial. Run in a separate CLI process per invocation.

    Remaining inventory retains not_collected with a reason. Limit is deliberately
    capped at 100; expanding collection requires a separately reviewed run plan.
    """
    if not 1 <= limit <= 100:
        raise ValueError("This validated trial supports 1..100 ASINs per run")
    import scrapy
    from scrapy.crawler import CrawlerProcess
    from scrapy.exceptions import IgnoreRequest

    settings = crawler_settings(snapshot_dir, delay, retries)
    con = _connect(db_path)
    ensure_crawl_schema(con)
    statuses = "('not_collected','timeout','parse_failed')" if include_failed else "('not_collected')"
    products = [r[0] for r in con.execute(f"SELECT product_id FROM product WHERE crawl_status IN {statuses} ORDER BY product_id LIMIT ?", (limit,))]
    con.execute("UPDATE product SET crawl_reason='outside_bounded_live_trial' WHERE crawl_status='not_collected'")
    con.commit()
    session_id = str(uuid.uuid4())
    started = time.monotonic()

    class ProductSpider(scrapy.Spider):
        name = "amazon_movie_products"
        allowed_domains = ["amazon.com", "www.amazon.com"]

        def __init__(self):
            super().__init__()
            self.audit_con, self.snapshot_dir, self.session_id = con, snapshot_dir, session_id

        def start_requests(self):
            for asin in products:
                if not ASIN_RE.fullmatch(asin):
                    _update_product(con, asin, {"crawl_status": "not_collected", "crawl_reason": "invalid_asin", "classification": "uncertain"})
                    con.commit()
                    continue
                url = f"https://www.amazon.com/dp/{asin}"
                yield scrapy.Request(url, callback=self.parse, errback=self.failed,
                                     meta={"product_id": asin, "original_url": url, "handle_httpstatus_all": True})

        async def start(self):
            for request in self.start_requests():
                yield request

        def parse(self, response):
            asin = response.meta["product_id"]
            parsed = parse_product_page(response.body, asin, response.url, response.status)
            attempt_id = response.meta.get("audit_attempt_id")
            con.execute("UPDATE crawl_attempt SET crawl_status=?,reason=? WHERE attempt_id=?",
                        (parsed["crawl_status"], parsed["crawl_reason"], attempt_id))
            _update_product(con, asin, parsed)
            if parsed["crawl_status"] == "success":
                record = con.execute("SELECT * FROM crawl_attempt WHERE attempt_id=?", (attempt_id,)).fetchone()
                con.execute("INSERT INTO product_page VALUES(?,?,?,?,?,?,?,?,?)",
                            (attempt_id, asin, record["source_type"], response.url, record["snapshot_path"], record["content_sha256"], _dump(parsed), parsed["classification"], record["finished_at"]))
            con.commit()

        def failed(self, failure):
            request = failure.request
            asin = request.meta.get("product_id")
            if not asin:
                return
            error_name = type(failure.value).__name__
            reason = str(failure.value)
            if isinstance(failure.value, IgnoreRequest):
                status, reason = "blocked", "robots_disallowed" if "robots" in reason.lower() else "request_disallowed"
            else:
                status = "timeout" if "timeout" in error_name.lower() else "parse_failed"
                reason = error_name + ": " + reason[:500]
            attempt_id = request.meta.get("audit_attempt_id")
            if not attempt_id:
                attempt_id = str(uuid.uuid4())
                con.execute("""INSERT INTO crawl_attempt(attempt_id,session_id,product_id,source_type,original_url,request_url,url_sha256,started_at,finished_at,crawl_status,reason,network_attempt,rule_version)
                  VALUES(?,?,?,'policy',?,?,?,?,?,?,?,0,?)""",
                  (attempt_id, session_id, asin, request.meta.get("original_url", request.url), request.url, _sha(request.url.encode()), _now(), _now(), status, reason, RULE_VERSION))
            else:
                con.execute("UPDATE crawl_attempt SET finished_at=?,crawl_status=?,reason=? WHERE attempt_id=?", (_now(), status, reason, attempt_id))
            _update_product(con, asin, {"crawl_status": status, "crawl_reason": reason, "classification": "uncertain"})
            con.commit()

    process = CrawlerProcess(settings)
    crawler = process.create_crawler(ProductSpider)
    process.crawl(crawler)
    process.start()
    attempted = con.execute("SELECT COUNT(*) FROM crawl_attempt WHERE session_id=? AND network_attempt=1", (session_id,)).fetchone()[0]
    distribution = dict(con.execute("SELECT crawl_status,COUNT(*) FROM crawl_attempt WHERE session_id=? AND product_id IS NOT NULL GROUP BY crawl_status", (session_id,)))
    con.close()
    if crawler.stats.get_value("spider_exceptions/count", 0):
        raise RuntimeError("Scrapy callback failed; inspect logged errors and durable attempt records")
    return {"session_id": session_id, "selected_products": len(products), "network_requests_including_robots_retries_redirects": attempted,
            "attempt_status_distribution": distribution, "elapsed_seconds": round(time.monotonic() - started, 3),
            "delay_seconds": delay, "concurrency": 1, "robots_obey": True, "retry_cap": retries,
            "scope": "bounded_live_trial", "rule_version": RULE_VERSION}
