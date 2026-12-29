"""Use remaining catalogue and review evidence to resolve additional historical ASINs."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import datetime, timezone
from difflib import SequenceMatcher
import gzip
import hashlib
import html
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit_film_reviews import (
    INPUT, ODS, RELEASE, ROOT, MOVIE, exact_catalog, format_names, inspect_review, product_inputs, read_csv,
    review_context, review_text, work_signals,
)
from scripts.identify_pending_films import (
    CATALOG_NONFILM, catalog_record, dump, key, load, product_credit_matches,
    read_reviews, readonly, review_fingerprint, title_key,
)

PREVIOUS = INPUT.parent / "film_review_attribution"
OUTPUT = INPUT.parent / "movie_catalog_final_sweep"
ASIN_JSON = re.compile(br'"asin"\s*:\s*"([A-Z0-9]{10})"')
PARENT_JSON = re.compile(br'"parent_asin"\s*:\s*"([A-Z0-9]{10})"')
CATALOG_BLOCK = re.compile(
    r"\b(?:soundtrack|audio ?book|video game|software|fitness workout|music cd|complete "
    r"(?:series|season|film collection)|box(?:ed)? set|double feature|triple feature|trilogy|"
    r"\d+[- ](?:film|movie)[- ](?:pack|collection)|(?:season|episode)\s+\d+)\b",
    re.I,
)
EDITION_LABEL = re.compile(
    r"\b(?:criterion|warner archive|m gm classics|fox cinema archives) (?:collection|edition)\b|"
    r"\b(?:dvd|blu[ -]?ray|vhs|laserdisc|pal|ntsc|region\s*[a-c0-9]|umd|vcd|widescreen|"
    r"fullscreen|director.s cut|remastered|edition|collector.s cut|discs?|dubbed|subtitled|"
    r"uk version|import|digital copy|[23][ -]?d(?: version)?)\b", re.I,
)
EDITION_END = re.compile(r"\s*[\[(]([^\[\]()]{1,160})[\])]|\s+(?:dvd|vhs|blu[ -]?ray|laserdisc|umd)$", re.I)
FIRST_OR_LAST_ARTICLE = re.compile(r"^(?:the|a|an) | (?:the|a|an)$")
TOO_GENERIC = {"dvd", "movie", "film", "video", "collection", "series", "no title", "untitled"}
PURCHASED_CARRIER = re.compile(
    r"\b(?:this|my|i bought the|i rented the|i ordered the|i purchased the|i own the)\s+"
    r"(?:(?:new|old|original|region \d|2-disc|two-disc)\s+){0,2}"
    r"(?:dvd|blu[ -]?ray|vhs|umd|laserdisc)\b", re.I,
)
AUX_TYPES = {"video", "videoGame", "tvEpisode", "tvShort", "short", "tvSpecial"}


def pending_inventory(args):
    prior, current, all_movies, _ = product_inputs(args)
    existing = {r["asin"]: r["imdb_id"] for r in read_csv(args.previous / "additional_movie_products.csv")}
    current.update(existing)
    all_movies.update(existing)
    return {a: r for a, r in prior.items() if r["decision"] == "pending" and a not in existing}, current, all_movies


def raw_lines(path, field, scope):
    offset = 0
    with gzip.open(path, "rb") as f:
        for line, raw in enumerate(f, 1):
            start = offset
            offset += len(raw)
            match = field.search(raw)
            if match and match[1] in scope:
                row = json.loads(raw)
                yield line, start, row


def stage_amazon(args):
    pending, _, _ = pending_inventory(args)
    scope = {a.encode() for a in pending}
    links = {}
    earliest = {}
    review_path = args.ods.parent / "raw/reviews_Movies_and_TV_2023.jsonl.gz"
    meta_path = args.ods.parent / "raw/meta_Movies_and_TV_2023.jsonl.gz"
    for line, offset, review in raw_lines(review_path, ASIN_JSON, scope):
        asin, parent = review.get("asin"), review.get("parent_asin")
        if asin not in pending or not isinstance(parent, str) or not re.fullmatch(r"[A-Z0-9]{10}", parent):
            continue
        edges = links.setdefault(asin, {})
        proof = edges.setdefault(parent, [0, []])
        proof[0] += 1
        stamp = review.get("timestamp")
        if not isinstance(stamp, int):
            continue
        candidate = (stamp, line, offset, review.get("title") or "", (review.get("text") or "")[:4500], review.get("rating"))
        k = (asin, parent)
        if k not in earliest or candidate[:2] < earliest[k][:2]:
            earliest[k] = candidate
        # Keep source order and the oldest dated record independently.
        if len(proof[1]) < 12:
            proof[1].append(candidate)
    for (asin, parent), row in earliest.items():
        if row not in links[asin][parent][1]:
            links[asin][parent][1].append(row)
    parent_scope = {p.encode() for v in links.values() for p in v}
    meta = defaultdict(list)
    for line, offset, data in raw_lines(meta_path, PARENT_JSON, parent_scope):
        if data.get("parent_asin") and data.get("title"):
            meta[data["parent_asin"]].append((line, offset, data))
    source_info = {}
    for path in (review_path, meta_path):
        source_info[path.name] = json.loads(Path(str(path) + ".manifest.json").read_text(encoding="utf-8-sig"))
    dump(args.work / "remaining_amazon_parents.pickle", (links, dict(meta), source_info))
    print(json.dumps({"residual_asins":len(pending),"asin_with_review_parent":len(links),
                      "parents":len(parent_scope),"parents_with_title":len(meta),
                      "asins_with_parent_title":sum(any(p in meta for p in v) for v in links.values())}), flush=True)


def fold(title):
    normalized = unicodedata.normalize("NFKD", html.unescape(title).replace("&", " and "))
    normalized = key("".join(char for char in normalized if not unicodedata.combining(char)))
    return FIRST_OR_LAST_ARTICLE.sub("", normalized).strip()


def edition_variants(title):
    variants = {title}
    # Remove only suffixes with explicit format/edition wording. Preserve subtitles and years.
    while True:
        marks = [mark for mark in EDITION_END.finditer(title) if not title[mark.end():].strip()]
        last = marks[-1] if marks else None
        if last and EDITION_LABEL.search(last[0]) and not CATALOG_BLOCK.search(last[0]):
            title = title[:last.start()].strip()
            variants.add(title)
            continue
        tail = re.search(r"\s+[-–—:]\s+(?:dvd|vhs|blu[ -]?ray|region\s*[a-c0-9]|uk version|"
                         r"widescreen edition|fullscreen edition|criterion collection)\s*$", title, re.I)
        if tail:
            variants.add(title[:tail.start()].strip())
        break
    return {fold(core) for value in variants for core, _ in (title_key(value),) if len(core) >= 3} - TOO_GENERIC


def historical_title_variants(title):
    # These stock labels appeared in the remaining historical packaging titles.
    value = re.sub(
        r"\s*\((?:english|spanish|french|german|japanese|italian|mandarin|cantonese|korean|portuguese)"
        r"\s+(?:(?:language|audio)\s+)?(?:edition|version|subtitled|dubbed)\)\s*$",
        "", title, flags=re.I,
    )
    value = re.sub(r"\s*\((?:18|19|20)\d\d\)\s*(?=\((?:dvd|blu[ -]?ray|vhs)\)\s*$)",
                   " ", value, flags=re.I)
    return edition_variants(title) | edition_variants(value)


def reconcile_spelling_variants(catalogue, candidates, own, blockers, works):
    inventory = 0
    for asin, mids in candidates.items():
        if asin in blockers or not own.get(asin):
            continue
        exact_records = [r for r in catalogue.get(asin, ()) if r[0] != "ucsd_2023_parent_indirect"
                         and not (CATALOG_BLOCK.search(r[2]) or CATALOG_NONFILM.search(r[2]))]
        for mid, claims in mids.items():
            if any(not origin for origin, _, _ in claims):
                continue
            verified = own[asin].get(mid, {})
            if not verified:
                continue
            names = {fold(works[mid][2]), fold(works[mid][3])} - {""}
            for record in exact_records:
                if record[4] and record[4] != works[mid][1]:
                    continue
                probes = historical_title_variants(record[2])
                if probes & names:
                    claims.append(("", record, "normalized"))
                    inventory += 1
                elif sum(row[3] for row in verified.values()) >= 2 and any(
                    min(len(name), len(probe)) >= 12
                    and SequenceMatcher(None, name, probe).ratio() >= 0.92
                    for name in names for probe in probes
                ):
                    claims.append(("", record, "near"))
                    inventory += 1
    return inventory


def known_conflicts(release):
    with closing(readonly(release)) as db:
        return {a: reason for a, reason in db.execute(
            """SELECT product_id,reason FROM catalog_decision WHERE classification='uncertain'
               AND reason IN ('ambiguous_video_or_unsupported_work_type',
                              'film_identity_conflicts_with_product_type','conflicting_product_type')"""
        )}


def candidate_inventory(args, pending, all_movies, cache, credits):
    catalog, works, keys, _ = cache
    links, meta, _ = load(args.work / "remaining_amazon_parents.pickle")
    parent_records = defaultdict(list)
    for asin, rows in meta.items():
        for line, _, raw in rows:
            catalog_record(parent_records, asin, "ucsd_2023_full_parent", line, raw.get("title"), raw, raw.get("brand"))
    search = set()
    for asin in pending:
        for source in (*catalog.get(asin, ()), *(r for parent in links.get(asin, ()) for r in parent_records.get(parent, ()))):
            search.update(edition_variants(source[2]))
    # Only materialize folded title keys that are actually used by the residual inventory.
    folded = defaultdict(set)
    for title, ids in keys.items():
        val = fold(title)
        if val in search:
            folded[val].update(ids)
    candidates, blockers, catalog_scope = {}, known_conflicts(args.release), {}
    for asin, row in pending.items():
        records = [r for r in catalog.get(asin, ()) if r[0] != "ucsd_2023_parent_indirect"]
        for parent in links.get(asin, ()):
            records.extend(parent_records.get(parent, ()) if parent == asin else ())
        options = defaultdict(list)
        plausible_parents = {p for p in links.get(asin, ()) if parent_records.get(p) or p in all_movies}
        indirect = []
        if len(plausible_parents) == 1:
            parent, = plausible_parents
            if parent != asin:
                indirect = [(parent, r) for r in parent_records.get(parent, ())]
                if parent in all_movies and all_movies[parent] in works:
                    options[all_movies[parent]]
        catalog_scope[asin] = (
            any(bool(r[2]) for r in records),
            bool(plausible_parents),
        )
        if asin not in blockers:
            if any(CATALOG_BLOCK.search(r[2]) or CATALOG_NONFILM.search(r[2]) for r in records):
                blockers[asin] = "catalog_explicit_multi_work_or_non_film"
            elif len(plausible_parents) > 1 and not records:
                blockers[asin] = "multiple_catalogued_parent_asins"
        for parent, record in [("", r) for r in records] + indirect:
            title = record[2]
            if CATALOG_BLOCK.search(title) or CATALOG_NONFILM.search(title):
                continue
            _, exact = exact_catalog(title, keys, works, None)
            suitable = set(exact)
            for variant in edition_variants(title):
                suitable.update(folded.get(variant, ()))
            yr = record[4]
            for mid in suitable:
                if yr is None or works[mid][1] == yr:
                    options[mid].append((parent, record, mid in exact))
        for mid in row["candidate_movie_imdb_ids"].split(";"):
            if mid in credits and mid in works:
                options[mid]
        if options:
            candidates[asin] = dict(options)
    return candidates, blockers, catalog_scope


def review_key(score, text):
    normalized = key(text)
    if len(normalized) < 120:
        return None
    return hashlib.blake2b(f"{score}:{normalized}".encode(), digest_size=16).digest()


def corroborating_names(mid, signals, year, short, txt, visible, context):
    valid, rule, details = inspect_review(mid, signals, year, short, txt, visible, context)
    if not valid:
        return None
    _, titles, directors, actors, characters = signals
    names = set(details)
    production = names.intersection(directors)
    performers = names.intersection(actors)
    roles = names.intersection(characters)
    specific = bool(
        (production and performers)
        or (len(performers) >= 2 and roles)
        or (rule == "explicit_imdb_and_film_context" and (production or performers or roles))
    )
    return rule, details, specific


def stage_evidence(args):
    pending, _, all_movies = pending_inventory(args)
    cache = load(args.work / "title_index.pickle")
    works = cache[1]
    credits = load(args.work / "credits.pickle")
    dates = load(args.work / "anchors.pickle")[1]
    candidates, blockers, cat_scope = candidate_inventory(args, pending, all_movies, cache, credits)
    del cache
    targets = set(candidates) - blockers.keys()
    print("residual", len(pending), "candidate-bearing", len(candidates), "without blockers", len(targets), flush=True)
    links, meta, _ = load(args.work / "remaining_amazon_parents.pickle")
    amazon = defaultdict(dict)
    for asin in targets & links.keys():
        for parent, (_, rows) in links[asin].items():
            if asin == parent or parent not in meta:
                continue
            for stamp, line, offset, title, body, score in rows:
                if isinstance(score, (int, float)):
                    digest = review_key(float(score), body)
                    if digest:
                        amazon[asin][digest] = (parent, stamp // 86400000, line, offset)
    inherited = {r["asin"]: r["imdb_id"] for r in read_csv(args.previous / "additional_movie_products.csv")}
    signals = {mid: work_signals(mid, works, credits) for mid in {m for a in targets for m in candidates[a]}}
    # For later rounds keep only raw review keys and source row IDs, not review prose.
    tokens, own, cross = defaultdict(list), defaultdict(dict), defaultdict(list)
    bundle = set()
    scoped = Counter()
    with closing(readonly(args.ods)) as db:
        for i, (asin, rid, user, when, rating, summary, body) in enumerate(read_reviews(db), 1):
            if i % 1_000_000 == 0:
                print("residual review scan", i, len(own), len(tokens), flush=True)
            if asin not in pending and asin not in inherited:
                continue
            scoped[asin] += 1
            if when is None or not user:
                continue
            # Novel catalogue evidence may be combined with exact shared long reviews.
            if (asin in targets or asin in inherited) and len(body.strip()) >= 80:
                digest = review_fingerprint(user, when, rating, summary, body)
                tokens[asin].append((digest, rid, hash(user)))
            if asin not in targets:
                continue
            if asin in amazon and len(body) >= 120:
                other = amazon[asin].get(review_key(float(rating), body))
                if other and abs(when // 86400 - other[1]) <= 1:
                    cross[asin].append((rid, *other))
            if len(body.strip()) < 35:
                continue
            short, txt, raw = review_text(summary, body)
            context = review_context(txt, raw, distinguish_later_viewing=True)
            if context[0] == "bundle_mentioned":
                bundle.add(asin)
            if not (context[2] or context[4]):
                continue
            year = datetime.fromtimestamp(when, timezone.utc).year
            for mid, records in candidates[asin].items():
                signal = signals[mid]
                if signal[0] is None or signal[0] > year:
                    continue
                hit = corroborating_names(mid, signal, year, short, txt, raw, context)
                if hit:
                    witnessed = own[asin].setdefault(mid, {})
                    reviewer = hash(user)
                    if reviewer not in witnessed and len(witnessed) < 8:
                        witnessed[reviewer] = (rid, *hit)
                    elif reviewer in witnessed and hit[2] and not witnessed[reviewer][3]:
                        witnessed[reviewer] = (rid, *hit)
    if any(scoped[asin] != int(row["snap_review_rows"]) for asin, row in pending.items()):
        raise ValueError("Incomplete scan of residual SNAP reviews")
    dump(args.work / "residual_catalog_evidence.pickle", (
        candidates, blockers, cat_scope, dict(tokens), dict(own), dict(cross), bundle,
        sum(scoped[a] for a in pending), len(targets),
    ))
    print("evidence complete", len(pending), sum(scoped[a] for a in pending), len(own), len(cross), flush=True)


def add_edition_witnesses(anchors, proven, asin, mid, source_tokens, direct_rows):
    """Index only reviews whose content independently supports the promoted work."""
    for token, record, _ in source_tokens:
        if record not in direct_rows:
            continue
        current = anchors.get(token, ())
        if current is None:
            continue
        if current and current[0] != mid:
            anchors[token] = None
            proven.discard(token)
        elif not current:
            anchors[token] = (mid, asin, record, "", 0, True)
        elif not current[5]:
            anchors[token] = (mid, asin, record, current[1], current[2], True)
        if anchors[token]:
            proven.add(token)


def collect_shared(asin, tokens, anchors, proven):
    hits = defaultdict(dict)
    contested = 0
    for token, rec, user in tokens:
        anchor = anchors.get(token, ())
        if anchor is None:
            contested += 1
        elif anchor:
            mid, a, r, b, s, _ = anchor
            if a == asin:
                a, r = b, s
            if a:
                previous = hits[mid].get(user)
                vote = (rec, a, r, token in proven)
                if previous is None or vote[3] and not previous[3]:
                    hits[mid][user] = vote
    return {m: sorted(v.values()) for m, v in hits.items()}, contested


def edition_proof(credits, mid, records):
    proof = []
    for parent, record, exact in records:
        source, locator, title = record[:3]
        matches = product_credit_matches(record, credits.get(mid, {}))
        _, explicit_year = title_key(title)
        names = [item[1] for item in matches]
        director = any(item[0] == "director" for item in matches)
        cast = len({item[2] for item in matches if item[0] == "actor"})
        proof.append({
            "source": source, "locator": locator, "title": title,
            "parent_asin": parent, "primary_title_match": exact is True, "spelling": str(exact), "explicit_year": explicit_year,
            "same_work_director": director, "same_work_cast": cast, "names": names,
        })
    return proof


def named_carrier_evidence(args, blockers, catalogue, own, works):
    found = defaultdict(dict)
    with closing(readonly(args.ods)) as db:
        for asin, witnesses in own.items():
            if asin in blockers or catalogue[asin][0]:
                continue
            for mid, by_user in witnesses.items():
                if works[mid][0] != MOVIE or len(by_user) < 3 or sum(row[3] for row in by_user.values()) < 2:
                    continue
                dated = {row[0] for row in by_user.values() if row[3]}
                placeholders = ",".join("?" for _ in dated)
                title = key(works[mid][2])
                for rid, body in db.execute(
                    f"SELECT record_number,review_text FROM review WHERE product_id=? AND record_number IN ({placeholders})",
                    (asin, *sorted(dated)),
                ):
                    if PURCHASED_CARRIER.search(body[:2400]) and " " + title + " " in " " + key(body[:6000]) + " ":
                        found[asin].setdefault(mid, []).append(rid)
    return found


def decide(asin, options, blocker, first, own, shared, contested, cross, carrier_mentions,
           has_bundle, works, credits, known):
    if blocker:
        return None, blocker
    if not options:
        return None, "no_work_candidate_from_available_sources"
    decisions = []
    matching_catalogue = {mid for mid, records in options.items() if any(not r[0] for r in records)}
    for mid, records in options.items():
        kind, year = works[mid][:2]
        own_rows = sorted(own.get(mid, {}).values())
        anchor_rows = shared.get(mid, ())
        direct_catalog = [r for r in records if not r[0]]
        parent_catalog = [r for r in records if r[0]]
        if year is None or (first and year > first + 1):
            continue
        proof = edition_proof(credits, mid, records)
        precise = any(not p["parent_asin"] and (
            p["explicit_year"] == year and p["primary_title_match"]
            or p["same_work_director"] and p["same_work_cast"] >= 2
        ) for p in proof)
        detailed = any(row[3] for row in own_rows)
        independent = len(own_rows)
        positive_shared = sum(pair[3] for pair in anchor_rows)
        documentary = any(not p["parent_asin"] and p["primary_title_match"]
                          and p["same_work_director"] and p["same_work_cast"] >= 2 for p in proof)
        strong_edition = bool(direct_catalog and (documentary or (
            independent >= 3 and sum(row[3] for row in own_rows) >= 2
            and any(not p["parent_asin"] and (p["primary_title_match"] or p["explicit_year"] == year)
                    for p in proof)
        )))
        if (contested >= 2 or has_bundle) and not strong_edition:
            continue
        amazon_pairs = [
            pair for pair in cross
            if pair[1] in {r[0] for r in parent_catalog}
        ]
        verified_parent = any(known.get(r[0]) == mid for r in parent_catalog)
        approximate_only = bool(direct_catalog) and all(r[2] == "near" for r in direct_catalog)
        if approximate_only:
            if sum(row[3] for row in own_rows) >= 2 and positive_shared >= 2:
                rule = "spelling_variant_with_two_specific_reviews_and_verified_shared_pool"
            else:
                continue
        elif direct_catalog and independent >= 2 and (detailed or positive_shared):
            rule = "single_work_edition_and_independent_feature_reviews"
        elif direct_catalog and independent and detailed and (
            precise or matching_catalogue == {mid} or positive_shared
        ):
            rule = "specific_feature_review_corroborates_single_work_edition"
        elif direct_catalog and len(anchor_rows) >= 2 and positive_shared and (
            precise or matching_catalogue == {mid} or independent
        ):
            rule = "single_work_edition_and_independent_verified_shared_reviews"
        elif parent_catalog and amazon_pairs and independent >= 2 and detailed and (
            verified_parent or any(p["same_work_director"] and p["same_work_cast"] >= 2 for p in proof)
        ):
            rule = "historical_review_links_later_parent_with_same_film_proof"
        elif direct_catalog and precise and independent and any(
            not p["parent_asin"] and p["same_work_director"] and p["same_work_cast"] >= 2 for p in proof
        ):
            rule = "catalogue_director_two_cast_and_feature_review"
        elif documentary and first is not None and year <= first and any(
            not p["parent_asin"] and format_names(p["title"]) for p in proof
        ):
            rule = "exact_catalogue_physical_edition_and_independent_imdb_credits"
        elif (not matching_catalogue and independent >= 3 and len(carrier_mentions.get(mid, ())) >= 2
              and positive_shared >= 2 and not has_bundle and not contested):
            rule = "independent_purchase_version_reviews_with_verified_same_film_pool"
        else:
            continue
        decisions.append((mid, kind, rule, proof, own_rows, list(anchor_rows), amazon_pairs, strong_edition))
    if len(decisions) > 1:
        preferred = [d for d in decisions if d[1] == MOVIE and d[-1]
                     and all(other[0] == d[0] or (other[1] in AUX_TYPES
                             and not any(p["same_work_director"] for p in other[3]))
                             for other in decisions)]
        if len(preferred) != 1:
            return None, "multiple_independently_supported_works"
        decisions = preferred
    if not decisions:
        if contested >= 2:
            return None, "conflicting_verified_review_pools"
        if has_bundle:
            return None, "review_indicates_multi_work_product"
        return None, "insufficient_independent_edition_or_subject_evidence"
    mid, kind, rule, proof, own_rows, anchors, amazon, strong_edition = decisions[0]
    if kind != MOVIE:
        return None, "supported_imdb_work_is_not_a_feature"
    if any(other != mid and any(pair[3] for pair in pairs) and not (
        strong_edition and other in works and works[other][0] in AUX_TYPES
    ) for other, pairs in shared.items()):
        return None, "verified_shared_review_points_to_other_work"
    if any(other != mid and sum(row[3] for row in results.values()) >= 2 and not (
        strong_edition and works[other][0] in AUX_TYPES
    ) for other, results in own.items()):
        return None, "competing_film_specific_comment_evidence"
    return {
        "asin": asin, "imdb_id": mid, "rule": rule, "catalogue": proof,
        "snap_reviews": own_rows, "shared_reviews": anchors[:8], "amazon_historical_review_matches": amazon[:8],
        "explicit_carrier_review_records": sorted(carrier_mentions.get(mid, ())),
        "conflicting_shared_records": contested, "reviews_mention_multi_work_package": has_bundle,
    }, ""


def market_title_strength(mid, records, works, exact_formats=()):
    names = {fold(works[mid][2]), fold(works[mid][3])} - {""}
    results = []
    for record in records:
        source, loc, title = record[:3]
        if record[4] is not None and record[4] != works[mid][1]:
            continue
        physical = format_names(title) | set(exact_formats)
        forms = historical_title_variants(title)
        exact_core, _ = title_key(title)
        if forms & names or (physical and fold(exact_core) in names):
            level = "canonical"
        elif any(
            len(name) >= 6 and any(form.startswith(name + " ") and re.match(
                r"(?:limited|special|collectors?|extended) edition\b|(?:blu ray|dvd|bd|cinram|complete)\b",
                form[len(name) + 1:],
            ) for form in forms) for name in names
        ):
            level = "canonical_with_packaging_label"
        elif physical and any(
            len(form.split()) >= 3 and len(form) >= 14 and all(word in name.split() for word in form.split())
            and form.split()[0] == name.split()[0]
            for form in forms for name in names
        ):
            level = "distinctive_subtitle_fragment"
        else:
            continue
        results.append({
            "source": source, "locator": loc, "title": title, "spelling": level, "formats": sorted(physical),
            "parent_asin": "", "explicit_year": record[4],
        })
    return results


def detailed_edition_reviews(db, asin, mids, signals, physical_matches):
    direct, carriers, disc_rows = defaultdict(dict), defaultdict(set), defaultdict(dict)
    for rid, reviewer, when, brief, body in db.execute(
        "SELECT record_number,reviewer_id,review_time,summary,review_text FROM review WHERE product_id=?",
        (asin,),
    ):
        if not reviewer or when is None or len(body) < 60:
            continue
        short, text, raw = review_text(brief, body)
        context = review_context(text, raw, distinguish_later_viewing=True)
        if not context[2] or context[0]:
            continue
        stamp = datetime.fromtimestamp(when, timezone.utc).year
        for mid in mids:
            if len(direct[mid]) >= 12 and len(carriers[mid]) >= 3:
                continue
            year, names, directors, cast, characters = signals[mid]
            if year is None or stamp < year:
                continue
            mentioned = tuple(name for name in names if (
                " " + name + " " in text if len(name) >= 4 else (
                    short.strip() == name or any(cue + name + " " in text for cue in (
                        " pixar s ", " the film ", " the movie ", " disney s ",
                    )) or re.search(r"[\"“]" + re.escape(name) + r"[\"”]", raw, re.I) is not None
                )
            ))
            ds, cs, ps = [tuple(name for name in values if " " + name + " " in text)
                          for values in (directors, cast, characters)]
            if (PURCHASED_CARRIER.search(raw[:3000]) and mentioned
                    and len(disc_rows[mid]) < 8):
                disc_rows[mid].setdefault(reviewer, rid)
            short_title_content = (mid in physical_matches and any(len(name) <= 3 for name in names)
                                   and bool(ds and cs and ps or len(ps) >= 2 and (ds or cs)))
            if not mentioned and not short_title_content:
                continue
            if not ((ds and (cs or ps)) or (len(cs) >= 2 and ps) or (cs and len(ps) >= 2)):
                continue
            direct[mid].setdefault(reviewer, (rid, "release_title_and_multiple_film_specific_details",
                                            (*mentioned, *ds, *cs, *ps)[:8], True))
            if PURCHASED_CARRIER.search(raw[:3000]):
                carriers[mid].add(reviewer)
    return direct, carriers, disc_rows


def stage_editions(args):
    pending, _, _ = pending_inventory(args)
    left = read_csv(args.out / "remaining_pending.csv")
    catalog, works, _, _ = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    candidates, blockers, cat_scope, tokens, own, _, bundle, *_ = load(args.work / "residual_catalog_evidence.pickle")
    _, amazon_meta, _ = load(args.work / "remaining_amazon_parents.pickle")
    formats, format_lines = {}, {}
    for asin, rows in amazon_meta.items():
        text = []
        for _, _, entry in rows:
            details = entry.get("details") or {}
            if isinstance(details, dict):
                text.extend(str(value) for field, value in details.items()
                            if key(field) in {"media format", "format"})
        if text:
            raw_format = " ".join(text)
            formats[asin] = format_names(raw_format)
            if re.search(r"\b(?:ntsc|pal|secam)\b", raw_format, re.I):
                formats[asin].add("catalogued_video_standard")
            format_lines[asin] = [record[0] for record in rows]
    del amazon_meta
    anchors, reviewed = load(args.work / "film_review_anchors.pickle")
    proven = set(reviewed)
    del reviewed
    with (args.out / "evidence.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            add_edition_witnesses(anchors, proven, row["asin"], row["imdb_id"], tokens.get(row["asin"], ()),
                                  {review[0] for review in row["snap_reviews"]})
    supplemental, inspected = {}, 0
    signals = {}
    with closing(readonly(args.ods)) as db:
        for row in left:
            asin = row["asin"]
            if asin in blockers or int(row["snap_review_rows"]) < 3:
                continue
            variants = [r for r in catalog.get(asin, ()) if r[0] != "ucsd_2023_parent_indirect"]
            if any(CATALOG_BLOCK.search(r[2]) or CATALOG_NONFILM.search(r[2]) for r in variants):
                continue
            votes, disputed = collect_shared(asin, tokens.get(asin, ()), anchors, proven)
            mids = {m for m in (set(candidates.get(asin, ())) | set(votes)) if m in credits and works[m][0] == MOVIE}
            market = {m: matches for m in mids if (matches := market_title_strength(m, variants, works, formats.get(asin, ())))}
            shortlisted = {
                mid for mid in mids if (
                    mid in market and (
                        any(r["formats"] for r in market[mid])
                        and (len(own.get(asin, {}).get(mid, ())) >= 2 or len(votes.get(mid, ())) >= 3)
                        or sum(pair[3] for pair in votes.get(mid, ())) >= 4
                    )
                    or not cat_scope[asin][0] and asin not in bundle and not disputed
                    and sum(pair[3] for pair in votes.get(mid, ())) >= 6
                )
            }
            if not shortlisted:
                continue
            inspected += 1
            for mid in shortlisted:
                if mid not in signals:
                    year, _, ds, cs, ps = work_signals(mid, works, credits)
                    need = tuple(sorted({key(title) for title in works[mid][2:4]} - {""}))
                    signals[mid] = year, need, ds, cs, ps
            physical_matches = {mid for mid,r in market.items() if any(p["formats"] for p in r)}
            checks, carriers, disc_rows = detailed_edition_reviews(db, asin, shortlisted, signals, physical_matches)
            outcomes = []
            for mid in sorted(shortlisted):
                same = votes.get(mid, ())
                direct = sorted(checks[mid].values())
                confirmed_shared = sum(pair[3] for pair in same)
                if mid in market and not any(other != mid and len(checks[other]) >= 2 for other in market):
                    retail = market[mid]
                    physical = any(r["formats"] for r in retail)
                    robust_title = any(r["spelling"] != "distinctive_subtitle_fragment" for r in retail)
                    if physical and len(direct) >= 3 and (robust_title or confirmed_shared >= 3):
                        rule = "explicit_single_film_retail_edition_despite_mixed_review_pool"
                    elif len(direct) >= 3 and len(carriers[mid]) >= 2 and confirmed_shared >= 4 and robust_title:
                        rule = "single_film_catalogue_with_confirmed_disc_mentions_and_shared_pool"
                    else:
                        continue
                elif (not market and not cat_scope[asin][0] and len(direct) >= 4 and len(carriers[mid]) >= 3
                      and confirmed_shared >= 6 and not any(other != mid and any(p[3] for p in v) for other, v in votes.items())):
                    rule = "multiple_independent_disc_reviews_with_content_verified_shared_pool"
                    retail = []
                elif (not market and not cat_scope[asin][0] and asin not in bundle and not disputed
                      and len(direct) >= 2 and len(disc_rows[mid]) >= 3 and confirmed_shared >= 8
                      and len(same) >= 0.8 * int(pending[asin]["snap_review_rows"])
                      and not any(other != mid and any(p[3] for p in v) for other, v in votes.items())):
                    rule = "explicit_disc_reviews_and_dominant_exact_feature_pool"
                    retail = []
                else:
                    continue
                outcomes.append({
                    "asin": asin, "imdb_id": mid, "rule": rule, "catalogue": retail, "snap_reviews": direct[:12],
                    "shared_reviews": same[:8], "amazon_historical_review_matches": [],
                    "conflicting_shared_records": disputed, "reviews_mention_multi_work_package": asin in bundle,
                    "disc_purchase_reviewer_count": len(carriers[mid]),
                    "disc_reference_record_numbers": sorted(disc_rows[mid].values()),
                    "later_catalogue_format_metadata_lines": format_lines.get(asin, []),
                })
            if len(outcomes) == 1:
                supplemental[asin] = outcomes[0]
    extra_cache = args.work / "residual_edition_recheck.pickle"
    cumulative, passes = load(extra_cache) if extra_cache.is_file() else ({}, [])
    cumulative.update(supplemental)
    passes.append({"inspected": inspected, "new_movie_asins": len(supplemental),
                   "check": "explicit_disc_and_structured_format_v3"})
    dump(extra_cache, (cumulative, passes))
    (args.work / "residual_edition_progress.json").write_text(json.dumps(passes), encoding="utf-8")
    print("edition follow-up inspected", inspected, "directly confirmed", len(supplemental), flush=True)


def stage_resolve(args):
    pending, current, known = pending_inventory(args)
    catalog, works, _, _ = load(args.work / "title_index.pickle")
    credits = load(args.work / "credits.pickle")
    _, dates, _ = load(args.work / "anchors.pickle")
    anchors, reviewed = load(args.work / "film_review_anchors.pickle")
    proven = set(reviewed)
    del reviewed
    candidates, blockers, cat_scope, tokens, own, cross, bundle, review_count, target_count = load(
        args.work / "residual_catalog_evidence.pickle"
    )
    expanded_title_rows = reconcile_spelling_variants(catalog, candidates, own, blockers, works)
    del catalog
    extra_cache = args.work / "residual_edition_recheck.pickle"
    supplemental, edition_passes = load(extra_cache) if extra_cache.is_file() else ({}, [])
    links, meta, sources = load(args.work / "remaining_amazon_parents.pickle")
    inherited = read_csv(args.previous / "additional_movie_products.csv")
    carrier_mentions = named_carrier_evidence(args, blockers, cat_scope, own, works)
    for row in inherited:
        a, mid = row["asin"], row["imdb_id"]
        direct = {record[0] for record in json.loads(row["snap_direct_evidence"])}
        add_edition_witnesses(anchors, proven, a, mid, tokens.get(a, ()), direct)
    unresolved = set(pending)
    added, rounds = [], []
    while True:
        reasons = {}
        new = []
        for asin in sorted(unresolved):
            if asin in supplemental:
                proof = dict(supplemental[asin], round=len(rounds) + 1)
                new.append(proof)
                continue
            votes, contested = collect_shared(asin, tokens.get(asin, ()), anchors, proven)
            year = datetime.fromtimestamp(dates[asin], timezone.utc).year if asin in dates else None
            proof, reason = decide(
                asin, candidates.get(asin, {}), blockers.get(asin), year, own.get(asin, {}), votes,
                contested, cross.get(asin, ()), carrier_mentions.get(asin, {}),
                asin in bundle, works, credits, known,
            )
            if proof:
                proof["round"] = len(rounds) + 1
                new.append(proof)
            else:
                reasons[asin] = reason
        rounds.append({"round": len(rounds) + 1, "input_asins": len(unresolved), "new_movie_asins": len(new)})
        print(json.dumps(rounds[-1]), flush=True)
        if not new:
            break
        for proof in new:
            asin, mid = proof["asin"], proof["imdb_id"]
            unresolved.remove(asin)
            known[asin] = mid
            current[asin] = mid
            direct = {review[0] for review in proof["snap_reviews"]}
            add_edition_witnesses(anchors, proven, asin, mid, tokens.get(asin, ()), direct)
        added.extend(new)
    with (args.out / "additional_movie_products.csv").open("w", newline="", encoding="utf-8-sig") as f, (
        args.out / "evidence.jsonl"
    ).open("w", encoding="utf-8") as evidence:
        writer = csv.writer(f)
        writer.writerow(("asin", "imdb_id", "title", "year", "imdb_row", "snap_review_rows", "round", "rule",
                         "primary_catalogue_title", "first_snap_review_evidence"))
        for proof in sorted(added, key=lambda row: (-int(pending[row["asin"]]["snap_review_rows"]), row["asin"])):
            asin, mid = proof["asin"], proof["imdb_id"]
            _, year, title, _, line, _ = works[mid]
            writer.writerow((asin, mid, title, year, line, pending[asin]["snap_review_rows"], proof["round"], proof["rule"],
                             proof["catalogue"][0]["title"] if proof["catalogue"] else "",
                             proof["snap_reviews"][0][0] if proof["snap_reviews"] else ""))
            evidence.write(json.dumps(proof, ensure_ascii=False, separators=(",", ":")) + "\n")
    with (args.out / "remaining_pending.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(("asin", "snap_review_rows", "reason", "has_exact_catalogue", "has_parent_catalogue",
                         "candidate_movie_imdb_ids"))
        for asin in sorted(unresolved, key=lambda a: (-int(pending[a]["snap_review_rows"]), a)):
            direct, parent = cat_scope[asin]
            suggestions = sorted(m for m in candidates.get(asin, {}) if works[m][0] == MOVIE)
            writer.writerow((asin, pending[asin]["snap_review_rows"], reasons[asin], direct, parent, ";".join(suggestions)))
    beginnings = {r["asin"]: r for r in read_csv(args.input / "all_pending_products.csv")}
    this_sweep = {r["asin"] for r in added}
    preceding_sweep = {r["asin"] for r in inherited}
    with (args.out / "confirmed_movie_inventory.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(("asin", "imdb_id", "title", "year", "imdb_row", "snap_review_rows", "identification_batch"))
        for asin, mid in sorted(current.items()):
            _, year, title, _, line, _ = works[mid]
            batch = "final_sweep" if asin in this_sweep else "edition_review_audit" if asin in preceding_sweep else "full_initial_identification"
            writer.writerow((asin, mid, title, year, line, beginnings[asin]["snap_review_rows"], batch))
    report = {
        "input_pending": len(pending), "source_snap_review_rows": review_count,
        "amazon_asins_with_parent_link": len(links),
        "amazon_asins_with_parent_title": sum(any(p in meta for p in v) for v in links.values()),
        "candidate_bearing_asins": len(candidates), "asins_screened_by_review_matcher": target_count,
        "additional_catalogue_title_candidate_links": expanded_title_rows,
        "later_edition_recheck_passes": edition_passes,
        "later_edition_recheck_confirmed": len(supplemental),
        "rounds": rounds, "added": len(added), "remaining_pending": len(unresolved),
        "new_movie_associated_snap_rows": sum(int(pending[p["asin"]]["snap_review_rows"]) for p in added),
        "distinct_movie_asins_after_this_sweep": len(current), "distinct_films_after_this_sweep": len(set(current.values())),
        "rule_counts": dict(Counter(p["rule"] for p in added)), "remaining_reasons": dict(Counter(reasons.values())),
        "source_manifests": sources,
    }
    (args.out / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "source_manifests"}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("amazon", "evidence", "resolve", "editions"))
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--out", default=OUTPUT, type=Path)
    parser.add_argument("--input", default=INPUT, type=Path)
    parser.add_argument("--previous", default=PREVIOUS, type=Path)
    parser.add_argument("--ods", default=ODS, type=Path)
    parser.add_argument("--release", default=RELEASE, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    globals()["stage_" + args.phase](args)


if __name__ == "__main__":
    main()
