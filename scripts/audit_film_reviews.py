"""Recover more film ASINs and audit SNAP reviews separately from product identity."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.identify_pending_films import (
    HTML_TAG, IMDB_LINK, MOVIE, ODS, PACK, RELEASE, ROOT, dump, key, load,
    possible_ids, product_credit_matches, read_reviews, readonly, review_fingerprint, title_key,
)

INPUT = ROOT / "reports/course_requirements_audit/full_pending_identification"
OUTPUT = INPUT.parent / "film_review_attribution"
RULE_VERSION = "film-review-attribution-1"
RELEASE_SUFFIX = re.compile(
    r"\s*(?:[-–:]\s*(?:uk|us|canadian|rental)\s+(?:version|edition)|"
    r"\b(?:presented in (?:anaglyph )?3[ -]?d|"
    r"blu[ -]?ray (?:and|/) dvd combo(?: pack)?|dvd (?:and|/) blu[ -]?ray combo(?: pack)?|"
    r"(?:criterion|warner archive) collection|(?:uk|us) import))\s*$", re.I,
)
PACKAGE = re.compile(
    r"\b(?:this|the)\s+(?:\w+\s+){0,2}(?:box(?:ed)? set|(?:two|three|four|2|3|4)[ -]movie (?:pack|set)|"
    r"double feature|triple feature|complete series|complete season|film collection)\b",
    re.I,
)
EXTRA = re.compile(
    r"\b(?:i (?:only|just) (?:watched|bought|ordered)(?: it)? (?:for )?(?:the )?"
    r"(?:extras|bonus (?:disc|features)|commentary|making of|trailer|soundtrack)|"
    r"(?:this|the) is (?:only |just )?(?:the )?(?:trailer|making of|soundtrack)|"
    r"i (?:did not|didn.t|never|have not|haven.t) (?:watch|see|view)(?:n)? (?:the|this) (?:film|movie))\b",
    re.I,
)
FILM_CONTEXT = (
    " this movie ", " the movie ", " this film ", " the film ", " the story ",
    " the plot ", " in the film ", " the ending ", " the scene ", " stars ", " directed by ",
    " the characters ", " film adaptation ", " feature film ", " the acting ",
)
COMPARISON = (" compared to ", " unlike ", " reminds me of ", " better than ", " also recommend ")
FORMATS = {"dvd": r"\bdvd\b", "blu_ray": r"\bblu[ -]?ray\b", "vhs": r"\bvhs\b",
           "umd": r"\bumd\b", "laserdisc": r"\blaserdisc\b", "stream": r"\bstream(?:ed|ing)?\b"}
FORMAT_SEARCH = {name: re.compile(pat, re.I) for name, pat in FORMATS.items()}
MENTIONED_RELEASE = re.compile(
    r"\b(?:this|my|i bought the|i watched the|i ordered the|i own the)\s+"
    r"(?:(?:new|old|special|original|region \d|2-disc|two-disc)\s+){0,2}"
    r"(dvd|blu[ -]?ray|vhs|umd|laserdisc|stream(?:ed|ing)?)\b", re.I,
)
STOP_TITLES = {"it", "one", "we", "you", "love", "home", "good", "life", "the movie", "the film"}
BASE_COLUMNS = ("asin", "imdb_id", "title", "work_year", "snap_review_rows", "rule",
                "catalog_source", "catalog_locator", "catalog_title", "snap_direct_records",
                "snap_direct_evidence", "shared_review_pairs", "historical_catalog_comparison", "imdb_line")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def exact_catalog(title, keys, works, before):
    normalized, year = title_key(title)
    if normalized in keys:
        return normalized, possible_ids(keys, works, normalized, year, before)
    normalized, year = title_key(RELEASE_SUFFIX.sub("", title))
    return normalized, possible_ids(keys, works, normalized, year, before)


def event_year(when):
    return datetime.fromtimestamp(when, timezone.utc).year if when is not None else None


def format_names(text):
    return {name for name, pattern in FORMAT_SEARCH.items() if pattern.search(text)}


def extract_version(records, known, keys=None, works=None):
    formats, locators = set(), []
    bundle = False
    for record in records:
        if record[0] == "ucsd_2023_parent_indirect":
            continue
        source, locator, title = record[:3]
        if record[-1] or PACK.search(title):
            bundle = True
        item_formats = format_names(title)
        if not item_formats:
            continue
        if known and keys is not None and known not in exact_catalog(title, keys, works, None)[1]:
            continue
        formats.update(item_formats)
        locators.append(f"{source}#{locator}")
    return tuple(sorted(formats)), tuple(sorted(set(locators))), bundle


def work_signals(mid, works, credits, extra_titles=()):
    _, year, primary, original, *_ = works[mid]
    title_keys = {key(title) for title in (primary, original, *extra_titles)}
    title_keys = tuple(sorted(t for t in title_keys if len(t) >= 4 and t not in STOP_TITLES))
    people = credits.get(mid, {})
    directors = tuple(sorted({r[0] for r in people.get("director", ())}))
    actors = tuple(sorted({r[0] for r in people.get("actor", ())} - set(directors)))
    characters = tuple(sorted({r[0] for r in people.get("character", ())} - set(title_keys)))
    return year, title_keys, directors, actors, characters


def review_text(summary, body):
    text = HTML_TAG.sub(" ", body[:7000]) if "<" in body else body[:7000]
    return " " + key(summary) + " ", " " + key(text) + " ", text


def review_context(text, visible, *, distinguish_later_viewing=False):
    head = visible[:3000]
    lowered = head.lower()
    if (any(marker in lowered for marker in ("set", "pack", "feature", "series", "season", "collection"))
            and PACKAGE.search(head)):
        return "bundle_mentioned", (), False, False, set()
    if any(marker in lowered for marker in ("extras", "bonus", "commentary", "making", "trailer", "soundtrack", "watch", "see", "view")):
        for extras in EXTRA.finditer(head[:2400]):
            follow = visible[extras.end():extras.end() + 35]
            if not distinguish_later_viewing or not re.match(r"\s*(?:until|before|again|then)\b", follow, re.I):
                return "explicit_extras_or_unwatched", (extras.group(0).lower(),), False, False, set()
    ids = {match.lower() for match in IMDB_LINK.findall(visible)} if "imdb" in visible.lower() else set()
    context = any(marker in text for marker in FILM_CONTEXT)
    plot = any(x in text for x in (" the story ", " the plot ", " the scene ", " the ending "))
    return "", (), context, plot, ids


def inspect_review(mid, signals, year, short, text, visible, context=None):
    release, titles, directors, actors, characters = signals
    if release is None or year is None or year < release:
        return False, "before_release_or_missing_date", ()
    blocked, details, film_context, plot, ids = review_context(text, visible) if context is None else context
    if blocked:
        return False, blocked, details
    if ids - {mid}:
        return False, "other_imdb_link_requires_review", tuple(sorted(ids))
    titles_here = tuple(t for t in titles if " " + t + " " in text or " " + t + " " in short)
    # A passing mention or a recommendation of another title is weaker than a focal title.
    focal = tuple(t for t in titles_here if (
        " " + t + " " in short or text.startswith(" " + t + " ")
        or any(label + t + " " in text for label in (" the film ", " the movie ", " watched ", " directed ", " saw "))
        or any(" " + t + ending in text for ending in (" is a ", " was a ", " stars ", " follows "))
    ))
    if not (titles_here or film_context or ids):
        return False, "no_film_specific_text", ()
    d = tuple(n for n in directors if " " + n + " " in text)
    a = tuple(n for n in actors if " " + n + " " in text)
    c = tuple(n for n in characters if " " + n + " " in text)
    observed = tuple(dict.fromkeys((*focal, *d, *a, *c)))[:8]
    comparisons = any(prefix + title + " " in text for prefix in COMPARISON for title in titles_here)
    if comparisons and not focal:
        return False, "title_in_comparison", observed
    if ids and film_context and (focal or d or a or c):
        return True, "explicit_imdb_and_film_context", observed
    if focal and film_context and (d or len(a) >= 2 or (a and c) or len(c) >= 2 or (a and plot)):
        return True, "focal_title_and_credited_person_or_character", observed
    if titles_here and film_context and ((d and (a or c)) or (len(a) >= 2 and c)):
        return True, "title_and_multiple_work_specific_details", observed
    return False, "insufficient_work_specific_text", observed


def product_inputs(args):
    prior = {r["asin"]: r for r in read_csv(args.input / "all_pending_products.csv")}
    with closing(readonly(args.release)) as db:
        base = {
            asin: (mid, reason) for asin, mid, reason in db.execute(
                """SELECT d.product_id,m.imdb_id,d.reason FROM catalog_decision d JOIN dim_movie m USING(movie_id)
                   WHERE d.classification='movie' AND m.title_type='movie' AND m.imdb_id IS NOT NULL"""
            )
        }
    current = {asin: r["imdb_id"] for asin, r in prior.items() if r["decision"] == "identified_movie"}
    movie_map = {**{asin: value[0] for asin, value in base.items()}, **current}
    roots = {asin for asin, (_, reason) in base.items() if reason in {"confirmed_feature_identity", "page_title_director_and_shared_reviews"}}
    roots.update(asin for asin in current if "exact_asin_catalog_title_and_imdb_credits" in prior[asin]["evidence_rules"])
    return prior, current, movie_map, roots


def stage_anchor(args):
    prior, _, movie_map, roots = product_inputs(args)
    catalog, works, keys, _ = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    mids = set(movie_map.values()) & works.keys()
    signals = {mid: work_signals(mid, works, credits) for mid in mids}
    # Edition flags and alternate catalog spellings are retained for prior findings.
    edition = {
        a: extract_version(catalog.get(a, ()), movie_map[a], keys, works)
        for a in movie_map if a in catalog
    }
    del catalog, works, keys, credits
    signatures, direct = {}, {}
    hit_count = 0
    with closing(readonly(args.ods)) as db:
        for i, (asin, rid, user, when, rating, summary, body) in enumerate(read_reviews(db), 1):
            if i % 1_000_000 == 0:
                print("anchor scan", i, len(signatures), hit_count, flush=True)
            mid = movie_map.get(asin)
            if mid not in signals or not user or when is None or len(body.strip()) < 80:
                continue
            token = review_fingerprint(user, when, rating, summary, body)
            old = signatures.get(token, ())
            if old is None:
                continue
            if old and old[0] != mid:
                signatures[token] = None
                direct.pop(token, None)
                continue
            # Compare underlying text once per identical original review.
            if not old:
                short, txt, visible = review_text(summary, body)
                if not edition.get(asin, ((), (), False))[2]:
                    yes, rule, features = inspect_review(mid, signals[mid], event_year(when), short, txt, visible)
                    if yes:
                        direct[token] = (asin, rid, rule, features, "", 0)
                        hit_count += 1
                signatures[token] = (mid, asin, rid, "", 0, asin in roots)
            else:
                _, first_asin, first_rid, other_asin, other_rid, root = old
                if asin == first_asin:
                    continue
                if asin in roots and not root:
                    signatures[token] = (mid, asin, rid, first_asin, first_rid, True)
                elif not other_asin:
                    signatures[token] = (mid, first_asin, first_rid, asin, rid, root)
                if token in direct and not direct[token][4] and not edition.get(asin, ((), (), False))[2]:
                    a0, n0, rule, features, _, _ = direct[token]
                    direct[token] = a0, n0, rule, features, asin, rid
    dump(args.work / "film_review_anchors.pickle", (signatures, direct))
    print("anchor complete", len(signatures), len(direct), flush=True)


def remaining_candidates(args, prior, catalog, works, keys, credits, dates):
    with closing(readonly(args.ods)) as db:
        comparisons = {
            asin: (mid, comparison, disposition)
            for asin, mid, comparison, disposition in db.execute(
                "SELECT product_id,imdb_id,comparison,disposition FROM sup_edition_review"
            )
        }
    with closing(readonly(args.release)) as db:
        old_conflicts = {row[0] for row in db.execute(
            """SELECT product_id FROM catalog_decision
               WHERE classification='uncertain' AND reason IN
               ('ambiguous_video_or_unsupported_work_type','film_identity_conflicts_with_product_type','conflicting_product_type')"""
        )}
    candidates = {}
    for asin, row in prior.items():
        if row["decision"] != "pending" or asin in old_conflicts or row["pending_reason"] == "possible_series_or_bundle":
            continue
        edition_comparison = comparisons.get(asin, ("", "", ""))
        if edition_comparison[2] == "conflict_requires_review":
            continue
        records = [r for r in catalog.get(asin, ()) if r[0] != "ucsd_2023_parent_indirect"]
        if any(r[-1] for r in records):
            continue
        earliest = event_year(dates.get(asin))
        matched = defaultdict(list)
        for record in records:
            _, mids = exact_catalog(record[2], keys, works, None if earliest is None else earliest + 1)
            for mid in mids:
                matched[mid].append(record)
        if not matched or not any(works[m][0] == MOVIE and m in credits for m in matched):
            continue
        candidates[asin] = dict(matched), edition_comparison
    return candidates


def anchor_ref(signature, asin):
    if not signature:
        return "", 0
    _, first, number, second, other, _ = signature
    return (first, number) if first != asin else (second, other)


def stage_reconcile(args):
    prior, _, _, _ = product_inputs(args)
    catalog, works, keys, _ = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    _, dates, _ = load(args.work / "anchors.pickle")
    signatures, positive = load(args.work / "film_review_anchors.pickle")
    candidates = remaining_candidates(args, prior, catalog, works, keys, credits, dates)
    del catalog, keys
    print("catalog-edition candidates", len(candidates), flush=True)
    signals = {mid: work_signals(mid, works, credits) for mid in {mid for c, _ in candidates.values() for mid in c}}
    direct, shared, foreign = {}, {}, defaultdict(Counter)
    record_counts = Counter()
    with closing(readonly(args.ods)) as db:
        for i, (asin, rid, user, when, rating, summary, body) in enumerate(read_reviews(db), 1):
            if i % 1_000_000 == 0:
                print("reconciliation scan", i, len(record_counts), len(direct), flush=True)
            if asin not in candidates:
                continue
            record_counts[asin] += 1
            if not user or when is None or len(body.strip()) < 80:
                continue
            mids, _ = candidates[asin]
            token = review_fingerprint(user, when, rating, summary, body)
            match = signatures.get(token, ())
            if match is None:
                foreign[asin]["conflicting_known_work_signatures"] += 1
            if match:
                mid = match[0]
                if mid not in mids:
                    foreign[asin][mid] += 1
                elif match[-1]:
                    anchor, number = anchor_ref(match, asin)
                    votes = shared.setdefault((asin, mid), {})
                    if anchor and len(votes) < 8:
                        votes.setdefault(user, (rid, anchor, number, token in positive))
            # The year and series/short alternatives are tested in the same way as films.
            short, txt, visible = review_text(summary, body)
            year = event_year(when)
            context = review_context(txt, visible)
            for mid in mids:
                result, rule, observed = inspect_review(mid, signals[mid], year, short, txt, visible, context)
                if result:
                    votes = direct.setdefault((asin, mid), {})
                    if len(votes) < 8:
                        votes.setdefault(user, (rid, rule, observed))
    if any(record_counts[a] != int(prior[a]["snap_review_rows"]) for a in candidates):
        raise ValueError("Incomplete candidate review scan")
    selected = []
    for asin, (mids, (edition_mid, comparison, _)) in candidates.items():
        supported = []
        for mid, records in mids.items():
            positive_rows = list(direct.get((asin, mid), {}).values())
            shared_rows = list(shared.get((asin, mid), {}).values())
            role_matches = [product_credit_matches(r, credits.get(mid, {})) for r in records]
            if len(positive_rows) >= 2:
                rule = "edition_title_and_two_direct_feature_reviews"
            elif len(shared_rows) >= 3 and (positive_rows or any(r[3] for r in shared_rows)):
                rule = "edition_title_three_independent_shared_and_feature_text"
            elif (positive_rows and mid == edition_mid and comparison == "historical_asin_and_full_title_agree"
                  and any(any(c[0] == "director" for c in matches) or sum(c[0] == "actor" for c in matches) >= 2
                          for matches in role_matches)):
                rule = "matching_historical_edition_and_catalog_credits_and_feature_review"
            else:
                continue
            supported.append((mid, rule, positive_rows, shared_rows))
        if len(supported) != 1 or foreign[asin]:
            continue
        mid, rule, own, pairs = supported[0]
        if works[mid][0] != MOVIE or any(len(shared.get((asin, other), {})) >= 2 for other in mids if other != mid):
            continue
        if any(any(c[0] == "director" or c[0] == "actor" for c in product_credit_matches(r, credits.get(other, {})))
               for other, records in mids.items() if other != mid for r in records):
            continue
        source, loc, product_title = mids[mid][0][:3]
        _, release, title, _, line, _ = works[mid]
        row = dict(zip(BASE_COLUMNS, (asin, mid, title, release, prior[asin]["snap_review_rows"], rule,
                       source, loc, product_title, ";".join(str(r[0]) for r in own),
                       json.dumps(own, ensure_ascii=False), json.dumps(pairs, ensure_ascii=False), comparison, line)))
        selected.append(row)
    selected.sort(key=lambda row: (-int(row["snap_review_rows"]), row["asin"]))
    with (args.out / "additional_movie_products.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=BASE_COLUMNS)
        writer.writeheader()
        writer.writerows(selected)
    (args.out / "reconciliation_summary.json").write_text(json.dumps({
        "candidate_asins_with_catalog_match": len(candidates), "candidate_review_rows": sum(record_counts.values()),
        "additional_movie_asins": len(selected), "rules": Counter(r["rule"] for r in selected),
        "remaining_product_pending": sum(r["decision"] == "pending" for r in prior.values()) - len(selected),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("additional movie ASINs", len(selected), flush=True)


def version_inventory(ods, current, catalog, keys, works):
    evidence = {
        asin: extract_version(catalog.get(asin, ()), mid, keys, works)
        for asin, mid in current.items()
    }
    with closing(readonly(ods)) as db:
        for asin, line, content in db.execute(
            """SELECT i.product_id,s.line_number,s.raw_json FROM sup_inventory_candidate i
               JOIN sup_parent_record s USING(source_id) WHERE i.product_id=s.parent_asin"""
        ):
            if asin not in current:
                continue
            raw = json.loads(content)
            title = raw.get("title")
            detail = raw.get("details") or {}
            if not isinstance(title, str) or not isinstance(detail, dict):
                continue
            if current[asin] not in exact_catalog(title, keys, works, None)[1]:
                continue
            flags = format_names(" ".join(str(v) for k, v in detail.items() if key(k) in {"format", "media format"}))
            if flags:
                fmt, sources, bundle = evidence[asin]
                evidence[asin] = (tuple(sorted(set(fmt) | flags)),
                                  tuple(sorted(set(sources) | {f"ucsd_2023_parent_exact#{line}"})), bundle)
    return evidence


def version_check(formats, mentioned):
    if not mentioned:
        return "review_has_no_explicit_format"
    if not formats:
        return "catalog_format_missing"
    if len(mentioned) > 1:
        return "review_names_multiple_formats"
    if not set(formats) & mentioned:
        return "format_conflict"
    return "compatible_format"


def attribute(mid, asin, signature, confirmed_anchor, examined, bundle):
    yes, reason, observed = examined
    reference, number = anchor_ref(signature, asin)
    if bundle or reason == "bundle_mentioned":
        return "pending", "bundle_or_series_context", observed, reference, number
    if reason == "explicit_extras_or_unwatched":
        return "non_feature_context", reason, observed, reference, number
    if signature and signature[0] != mid:
        if confirmed_anchor and not yes and reason != "before_release_or_missing_date":
            return ("different_feature", "same_text_identified_as_other_film", confirmed_anchor[3],
                    confirmed_anchor[0], confirmed_anchor[1])
        return "pending", "shared_with_different_film", observed, reference, number
    if signature is None:
        return "pending", "shared_text_has_conflicting_work_mappings", observed, reference, number
    if yes:
        if reference and confirmed_anchor:
            first, rid, _, _, other, other_rid = confirmed_anchor
            review_anchor, review_record = (first, rid) if first != asin else (other, other_rid)
            if review_anchor:
                return "feature_confirmed", "direct_feature_text_and_verified_shared_review", observed, review_anchor, review_record
        return "feature_confirmed", reason, observed, reference, number
    if signature and confirmed_anchor and reason not in {"before_release_or_missing_date", "other_imdb_link_requires_review"}:
        first, rid, _, evidence, other, other_rid = confirmed_anchor
        review_anchor, review_record = (first, rid) if first != asin else (other, other_rid)
        if review_anchor:
            return "feature_confirmed", "same_text_as_content_verified_film_review", evidence, review_anchor, review_record
    if reference and reason in {"no_film_specific_text", "insufficient_work_specific_text"}:
        reason = "same_work_shared_text_without_feature_proof"
    return "pending", reason, observed, reference, number


def index_additional_editions(ods, added, signals, versions, signatures, positive):
    """Include newly identified products when finding exact copies across editions."""
    total = 0
    with closing(readonly(ods)) as db:
        for entry in added:
            asin, mid = entry["asin"], entry["imdb_id"]
            reviews = db.execute(
                """SELECT record_number,reviewer_id,review_time,score,summary,review_text
                   FROM review WHERE product_id=?""", (asin,)
            )
            for rid, user, when, rating, summary, body in reviews:
                total += 1
                if not user or when is None or len(body.strip()) < 80:
                    continue
                token = review_fingerprint(user, when, rating, summary, body)
                existing = signatures.get(token, ())
                if existing is None:
                    continue
                if existing and existing[0] != mid:
                    signatures[token] = None
                    positive.pop(token, None)
                    continue
                if not existing:
                    signatures[token] = (mid, asin, rid, "", 0, False)
                elif existing[1] != asin and not existing[3]:
                    signatures[token] = (*existing[:3], asin, rid, existing[-1])
                if versions[asin][2]:
                    continue
                proof = positive.get(token)
                if proof and proof[0] != asin and not proof[4]:
                    positive[token] = (*proof[:4], asin, rid)
                if not proof:
                    brief, text, visible = review_text(summary, body)
                    yes, reason, terms = inspect_review(mid, signals[asin], event_year(when), brief, text, visible)
                    if yes:
                        positive[token] = (asin, rid, reason, terms, "", 0)
    if total != sum(int(row["snap_review_rows"]) for row in added):
        raise ValueError("Incomplete shared-review scan for newly identified products")
    return total


def stage_reviews(args):
    prior, current, _, _ = product_inputs(args)
    added = read_csv(args.out / "additional_movie_products.csv")
    current.update((row["asin"], row["imdb_id"]) for row in added)
    catalog, works, keys, _ = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    signatures, positive = load(args.work / "film_review_anchors.pickle")
    versions = version_inventory(args.ods, current, catalog, keys, works)
    signals = {}
    default_signals = {}
    for asin, mid in current.items():
        # Corroborated local title spellings help attribute foreign-language editions.
        aliases = {normalized for record in catalog.get(asin, ())
                   if record[0] != "ucsd_2023_parent_indirect"
                   for normalized, mids in (exact_catalog(record[2], keys, works, None),) if mid in mids}
        if mid not in default_signals:
            default_signals[mid] = work_signals(mid, works, credits)
        y, titles, d, a, c = default_signals[mid]
        signals[asin] = y, tuple(sorted(set(titles) | (aliases - STOP_TITLES - {""}))), d, a, c
    del catalog, works, keys, credits
    new_indexed_rows = index_additional_editions(args.ods, added, signals, versions, signatures, positive)
    print("new-edition review signatures checked", new_indexed_rows, flush=True)
    db_path = args.out / "review_attribution.sqlite"
    scratch = db_path.with_suffix(".building")
    if scratch.exists():
        raise FileExistsError(scratch)
    total, reasons, version_totals, counts = Counter(), Counter(), Counter(), defaultdict(Counter)
    unique_confirmed = set()
    pending_snapshot_reviews = {asin: int(prior[asin]["snap_review_rows"]) for asin in current}
    with closing(readonly(args.ods)) as source, closing(sqlite3.connect(scratch)) as target:
        target.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE edition_evidence(
                asin TEXT PRIMARY KEY, imdb_id TEXT NOT NULL, catalog_formats TEXT,
                catalog_locators TEXT, possible_bundle INTEGER NOT NULL);
            CREATE TABLE review_attribution(
                snap_record_number INTEGER PRIMARY KEY, asin TEXT NOT NULL, imdb_id TEXT NOT NULL,
                decision TEXT NOT NULL, reason TEXT NOT NULL, evidence_terms TEXT,
                anchor_asin TEXT, anchor_snap_record_number INTEGER, anchor_imdb_id TEXT,
                review_formats TEXT, edition_check TEXT NOT NULL);
        """)
        target.executemany("INSERT INTO edition_evidence VALUES(?,?,?,?,?)", (
            (asin, mid, ";".join(versions[asin][0]), ";".join(versions[asin][1]), versions[asin][2])
            for asin, mid in sorted(current.items())
        ))
        buffer = []
        for i, (asin, rid, user, when, rating, summary, body) in enumerate(read_reviews(source), 1):
            if i % 1_000_000 == 0:
                print("review attribution scan", i, dict(total), flush=True)
            mid = current.get(asin)
            if mid is None:
                continue
            fmt, _, bundle = versions[asin]
            short, txt, visible = review_text(summary, body)
            token = review_fingerprint(user, when, rating, summary, body) if user and when is not None and len(body.strip()) >= 80 else None
            signature = signatures.get(token, ())
            context = review_context(txt, visible, distinguish_later_viewing=True)
            yes = inspect_review(mid, signals[asin], event_year(when), short, txt, visible, context)
            decision, reason, terms, anchor, number = attribute(mid, asin, signature, positive.get(token), yes, bundle)
            mentioned = set()
            edition_head = visible[:3000]
            if any(token in edition_head.lower() for token in ("dvd", "ray", "vhs", "umd", "laserdisc", "stream")):
                for match in MENTIONED_RELEASE.finditer(edition_head):
                    mentioned.update(format_names(match[1]))
            edition = version_check(fmt, mentioned)
            if decision == "feature_confirmed" and token:
                unique_confirmed.add(token)
            total[decision] += 1
            reasons[decision, reason] += 1
            version_totals[decision, edition] += 1
            counts[asin][decision] += 1
            buffer.append((rid, asin, mid, decision, reason, ";".join(terms), anchor, number or None,
                           signature[0] if signature and anchor else "", ";".join(sorted(mentioned)), edition))
            if len(buffer) >= 8192:
                target.executemany("INSERT INTO review_attribution VALUES(?,?,?,?,?,?,?,?,?,?,?)", buffer)
                buffer.clear()
        target.executemany("INSERT INTO review_attribution VALUES(?,?,?,?,?,?,?,?,?,?,?)", buffer)
        if any(sum(counts[asin].values()) != expected for asin, expected in pending_snapshot_reviews.items()):
            raise ValueError("Review audit is incomplete for at least one film ASIN")
        target.execute("CREATE INDEX attribution_product ON review_attribution(asin, decision)")
        target.commit()
        if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Review attribution SQLite integrity check failed")
    scratch.replace(db_path)
    with (args.out / "review_attribution_by_asin.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        columns = ("feature_confirmed", "different_feature", "non_feature_context", "pending")
        writer.writerow(("asin", "imdb_id", "snap_review_rows", *columns, "catalog_formats"))
        for asin in sorted(current, key=lambda a: (-pending_snapshot_reviews[a], a)):
            writer.writerow((asin, current[asin], pending_snapshot_reviews[asin],
                             *(counts[asin][label] for label in columns), ";".join(versions[asin][0])))
    summary = {
        "version": RULE_VERSION,
        "previous_identified_movie_asins": len(current) - len(added),
        "additional_movie_asins": len(added),
        "total_movie_asins": len(current),
        "distinct_films": len(set(current.values())),
        "source_review_rows": sum(pending_snapshot_reviews.values()),
        "new_edition_rows_in_shared_review_scan": new_indexed_rows,
        "review_decisions": dict(total),
        "reason_counts": {f"{a}:{b}": n for (a, b), n in reasons.items()},
        "edition_checks": {f"{a}:{b}": n for (a, b), n in version_totals.items()},
        "verified_fingerprint_groups_among_long_reviews": len(unique_confirmed),
        "asins_with_catalog_format_evidence": sum(bool(v[0]) for v in versions.values()),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("anchor", "reconcile", "reviews"))
    parser.add_argument("--work", required=True, type=Path, help="Prior identify_pending_films.py cache")
    parser.add_argument("--input", type=Path, default=INPUT)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--release", type=Path, default=RELEASE)
    parser.add_argument("--ods", type=Path, default=ODS)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    globals()["stage_" + args.phase](args)


if __name__ == "__main__":
    main()
