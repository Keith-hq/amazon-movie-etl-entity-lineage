"""Audit unresolved SNAP ASINs using exact catalogue, IMDb and dated reviews."""
import argparse
import ast
import csv
import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_film_reviews import inspect_review, read_csv, review_context, review_text, work_signals
from scripts.finish_movie_catalog import OUTPUT, PARENT_JSON, fold, historical_title_variants, raw_lines
from scripts.identify_pending_films import (
    ODS, REVIEW_COLUMNS, SERIES, detail_names, dump, key, load, read_reviews, readonly, say, source_year, structured,
    title_key, tsv, tsv_targets,
)


BASELINE = {"movie": 86407, "non_movie": 28747, "pending": 137905}
VALID_WORK_TYPES = SERIES | {"movie", "tvMovie", "tvSpecial", "short", "tvShort", "video", "videoGame"}
WORK_CATEGORIES = dict.fromkeys(SERIES, "series") | {
    "movie": "movie", "tvMovie": "tv_movie", "tvSpecial": "tv_special",
    "short": "short", "tvShort": "short", "videoGame": "game",
}
STRONG_CATALOGUE = {"snap_2006", "snap_2014", "ucsd_all", "amazon_page", "amazon_reader",
                    "ucsd_2018", "amazon_2023_exact", "amazon_2023_cds", "amazon_2023_digital_music",
                    "amazon_2023_video_games", "amazon_2023_software", "amazon_2023_other"}
ADDITIONAL_CATALOGUES = {
    "CDs_and_Vinyl": "amazon_2023_cds", "Digital_Music": "amazon_2023_digital_music",
    "Video_Games": "amazon_2023_video_games", "Software": "amazon_2023_software", "Unknown": "amazon_2023_other",
}
EPISODE_SEPARATOR = re.compile(r"(?::\s+|\s+[-–—/]\s+|,\s+)")
EPISODE_NUMBER = re.compile(r"^\s*(?:episode|ep\.?)\s*#?\s*\d+\s*[-–—:.)]?\s*", re.I)
GENERIC_EPISODES = {"the movie", "the series", "the complete series", "complete series", "pilot",
                    "episode one", "episode two", "finale", "the pilot", "pilot episode", "final episode"}
ASIN_FIELD = re.compile(rb"""['"]asin['"]\s*:\s*['"]([A-Z0-9]{10})['"]""")
NUMBER = r"(?:[1-9]\d?|one|two|three|four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth)"
SEASON = (rf"(?:complete\s+(?:(?:all|first|second|third)\s+)?(?:tv\s+)?(?:series\b|seasons?\b|"
          rf"mini[- ]series)|(?:season|seasons)\s+{NUMBER}\b|"
          rf"\b(?:all|complete)\s+(?:{NUMBER}\s+)?episodes\b)")
COLLECTION = (r"(?:double[ -]feature|triple[ -]feature|quadruple[ -]feature|"
              r"(?:[2-9]|two|three|four|five|six|seven|eight|nine|ten)[ -](?:full[ -]length[ -])?"
              r"(?:movies?|films?)[ -](?:pack|collection|set|on one|in one)|"
              r"(?:film|movie)\s+trilogy|(?:the|complete|original)\s+trilogy)")
MUSIC = (r"(?:original (?:motion picture|film|movie) soundtrack|soundtrack (?:on )?(?:audio )?cd|"
         r"(?:live in|the complete|a live) concert\b|live concert (?:dvd|vhs|video)|"
         r"karaoke (?:cd|dvd|video)|(?:audio cd|music cd)\b)")
FITNESS = (r"(?:pilates|aerobics|yoga|fitness|cardio|strength|dance|abs|body|weight|"
           r"walking|boxing|dance|workout)\b[^.!?]{0,35}\b(?:workout|aerobics|training|exercise)\b")
EDUCATION = (r"(?:(?:instructional|training|tutorial) (?:dvd|vhs|video)|"
             r"learn (?:to play|how to|to speak|to dance|to draw|to use)|"
             r"(?:lesson|instructional)\s+(?:series|disc)\b)")
GAME = r"(?:video game|game cartridge|nintendo (?:ds|64|wii)|playstation\s*[1234]|xbox\s*(?:360|one)|sega genesis)"
MOVIE_CLAIM = (r"\b(?:full[ -]length (?:feature film|motion picture)|"
               r"(?:the|a|this) (?:original |classic |animated |first |acclaimed )?feature[ -]length "
               r"(?:film|movie|motion picture)|(?:the|this) (?:acclaimed |original |animated )?"
               r"theatrical (?:feature|motion picture)|(?:film|movie) released in (?:u\.?s\.? )?theaters)\b")
WORK_TYPE_TITLE = re.compile(r"\b(?:television|tv)[ -]movie\b|\bmade[ -]for[ -](?:tv|television)\b", re.I)
TITLE_RULES = {
    "series": re.compile(r"\b" + SEASON + r"|\b(?:complete|original) (?:television|tv) series\b"
                         r"|(?:[-–—:(]\s*)(?:the\s+)?(?:first|second|third|fourth|fifth|sixth|seventh|"
                         r"eighth|ninth|tenth|\d+(?:st|nd|rd|th)) season\b", re.I),
    "collection": re.compile(r"\b" + COLLECTION + r"\b", re.I),
    "music": re.compile(r"\b" + MUSIC + r"\b", re.I),
    "fitness": re.compile(r"\b" + FITNESS, re.I),
    "instruction": re.compile(r"\b" + EDUCATION, re.I),
    "game": re.compile(r"(?:[\[(]|\s+-\s+)" + GAME + r"\s*(?:[\])]|$)", re.I),
    "software": re.compile(r"\b(?:computer software|cd[ -]?rom software|windows (?:xp|95|98|2000) software)\b", re.I),
    "audio_book": re.compile(r"\b(?:unabridged audio(?:book| book)|audio(?:book| book) (?:cd|cassette))\b", re.I),
}
CAT_RULES = {
    "series": {"tv shows", "television series", "tv series", "tv seasons"},
    "music": {"music videos and concerts", "music videos concerts", "music video and concerts",
              "music video concerts", "soundtracks", "audio cds"},
    "fitness": {"exercise fitness", "exercise and fitness", "exercise fitness videos", "exercise videos"},
    "game": {"video games", "pc games", "computer games"},
    "software": {"software"},
    "audio_book": {"audiobooks", "audio books"},
}
PRODUCT_SUBJECT = r"\b(?:this|these|the|my|i (?:bought|ordered|received|got|rented|purchased) (?:the|this))\s+"
REVIEW_RULES = {
    "series": re.compile(PRODUCT_SUBJECT + SEASON + r"\b", re.I),
    "collection": re.compile(PRODUCT_SUBJECT + COLLECTION + r"\b|\b(?:this|the) (?:set|pack|box) "
                             r"(?:contains|includes|has|comes with) (?:all |the )?(?:[2-9]|two|three|four|five|six)"
                             r"\s+(?:complete |full length )?(?:movies|films)\b", re.I),
    "music": re.compile(r"\b(?:this|the|my) (?:live |music )?concert (?:dvd|vhs|video)|"
                        r"\b(?:this|the|my) (?:audio |karaoke |soundtrack )cd\b", re.I),
    "fitness": re.compile(r"\b(?:this|the|my) (?:(?:\w+[ -]){0,3})(?:workout|exercise|pilates|yoga|aerobics) "
                          r"(?:dvd|video|tape|vhs)\b", re.I),
    "instruction": re.compile(r"\b(?:this|my) (?:instructional|training|tutorial) (?:dvd|vhs|video)\b", re.I),
    "game": re.compile(r"\b(?:this|my) (?:video game|game cartridge|pc game)\b", re.I),
    "audio_book": re.compile(r"\b(?:this|the|my) audio(?:book| book)\b", re.I),
}
REVIEW_PREFILTER = {
    "series": ("season", "complete", "episodes"), "collection": ("feature", "trilogy", "collection", "movies", "films"),
    "music": ("concert", "soundtrack", " cd"), "fitness": ("dvd", "video", "tape", "vhs"),
    "instruction": ("instruction", "tutorial", "training"), "game": ("game",), "audio_book": ("audio",),
}
SERIES_SUFFIX = re.compile(r"\s*(?:[-–—,:]|[\[(])?\s*\b(?:complete\s+|the complete\s+)?"
                           r"(?:series|seasons?|mini[ -]?series)\s*(?:[#:.-]?\s*" + NUMBER + r")?.*$", re.I)
TYPE_DESCRIPTION = re.compile(MOVIE_CLAIM, re.I)
BRANCH_CONTEXT = {
    "music": re.compile(r"\b(?:live (?:in |on )?concert|concert (?:footage|performance|recording|dvd)|"
                        r"(?:recorded|filmed|performed) live|(?:original|motion picture) soundtrack)\b", re.I),
    "fitness": re.compile(r"\b(?:workout|pilates|aerobics|exercise routines?|fitness program|"
                          r"yoga(?: for| to | workout| journal))\b", re.I),
    "game": re.compile(r"\b(?:dvd game|arcade game|computer game|video game|game cartridge|gameplay)\b", re.I),
    "software": re.compile(r"\b(?:computer software|cd[ -]?rom|pc/mac|windows (?:xp|95|98|2000)|"
                           r"installation disc)\b", re.I),
}
MUSIC_PROGRAMME = re.compile(
    r"\b(?:live (?:in recital|on stage|performance|performances|concert|at wembley)|"
    r"in concert|concert (?:recording|performance|dvd|vhs)|filmed live|recorded live|"
    r"compilation of (?:\w+ ){0,3}music videos|"
    r"(?:features|contains|includes) \d+ (?:full length )?(?:[^.!?]{0,52} )?music videos|"
    r"(?:song|track) dvd[ -]single|symphoni(?:es|e)\s+(?:nos?\.?\s*)?\d+)\b", re.I
)
MUSIC_GENRE = re.compile(r"\bmusic videos?\s*(?:&|and)\s*concerts\b", re.I)
REVIEW_MOVIE = re.compile(r"\b(?:this (?:movie|film|motion picture)|the (?:movie|film) (?:stars|follows)|"
                          r"(?:bought|ordered|rented|watched) this (?:dvd|vhs|movie|film))\b", re.I)
PHYSICAL = re.compile(r"\b(?:dvd|vhs|blu[ -]?ray|laserdisc|umd|vcd)\b", re.I)
REVIEW_NEGATION = re.compile(r"\b(?:wish|would be|should (?:be|have)|hope|wanted|not|isn.t|wasn.t|"
                             r"expected|once|rather than|instead of|waiting for|if|unlike)\b", re.I)
PURCHASE_CONTEXT = re.compile(r"\b(?:this|these|i (?:bought|ordered|received|got|rented|purchased|"
                              r"recommend))\b", re.I)
PACK_CONTENTS = re.compile(r"\b(?:this|the) (?:set|pack|box) (?:contains|includes|has|comes with)\b", re.I)
INSTRUMENT_LESSON = re.compile(r"\bteach yourself (?:to play |the )?(?:guitar|piano|banjo|mandolin|"
                               r"violin|cello|drums?|ukulele|bass|keyboard)\b", re.I)
VIDEO_SERIAL_PACK = re.compile(r"\bvideo series\b.*\bvolumes\s+\d+\s*,\s*\d+.*\bdvds\b"
                               r".*\b(?:free|bonus)\s+(?:music|audio)\s+cd\b", re.I)
CAT_IMDB_ID = re.compile(r"(?:imdb\.com/title/|\bIMDb\s*(?:ID)?\s*[:=]\s*)(tt\d{5,12})", re.I)


def flatten(values):
    if isinstance(values, str):
        yield values
    elif isinstance(values, (tuple, list)):
        for value in values:
            yield from flatten(value)


def make_record(source, locator, title, raw):
    if not isinstance(title, str) or not title.strip():
        title = ""
    actors, directors, categories = structured(raw)
    detail_source = raw.get("details") or raw.get("evidence", {}).get("details") or {}
    if isinstance(detail_source, dict):
        for label, value in detail_source.items():
            if key(label) in {"starring", "actors", "cast"}:
                actors.update(detail_names(value, split=True, reverse=True))
            if key(label) == "director":
                directors.update(detail_names(value, split=True, reverse=True))
    paths = tuple(dict.fromkeys(flatten([categories, raw.get("product_group"), raw.get("main_category")])))
    description = " ".join(flatten([raw.get("description"), raw.get("features")]))[:2600]
    # Keep the exact source strings needed to reproduce a match.
    details = {kind: evidence for kind, pattern in TITLE_RULES.items()
               if (evidence := pattern.search(title))}
    title_marks = {kind: match[0] for kind, match in details.items()}
    for kind, valid_keys in CAT_RULES.items():
        if path := next((p for p in paths if key(p) in valid_keys), None):
            # Prime Video uses thematic tags, including misleading "Music Videos and Concerts".
            if not (source.startswith("amazon_2023_") and raw.get("main_category") == "Prime Video"):
                context = BRANCH_CONTEXT.get(kind)
                if kind in {"game", "software"} and not (kind in title_marks or context.search(title + " " + description)):
                    continue
                witness = context.search(title + " " + description) if context else None
                title_marks.setdefault(kind, f"{path} | {witness[0]}" if witness else path)
    if source in ("gaming_2014", "gaming_2018", "software_2014", "software_2018"):
        expected = "game" if source.startswith("gaming") else "software"
        if title_marks.get(expected):
            title_marks[expected] = f"{title_marks[expected]} (exact ASIN category export)"
    if WORK_TYPE_TITLE.search(title):
        title_marks.setdefault("tv_movie", WORK_TYPE_TITLE.search(title)[0])
    feature = TYPE_DESCRIPTION.search(description)
    special_video = raw.get("video_type") or raw.get("product_type")
    kind_value = key(special_video) if isinstance(special_video, str) else ""
    if kind_value in {"movie", "feature film", "motion picture"} and not feature:
        feature = kind_value
    return (source, str(locator), title[:1000], title_marks, tuple(sorted(actors)), tuple(sorted(directors)),
            feature if isinstance(feature, str) else feature[0] if feature else "",
            tuple(sorted({m.lower() for m in CAT_IMDB_ID.findall(description)})), paths[:14],
            bool(PHYSICAL.search(title) or (raw.get("main_category") == "Movies & TV" and detail_source)))


def added_catalogue(directory, pending):
    records = defaultdict(list)
    scope = {asin.encode() for asin in pending}
    used_sources = {}
    for genre, source in ADDITIONAL_CATALOGUES.items():
        path = directory / f"meta_{genre}.jsonl.gz"
        if not path.is_file():
            continue
        matches = 0
        for line, offset, raw in raw_lines(path, PARENT_JSON, scope):
            asin, title = raw.get("parent_asin"), raw.get("title")
            if asin not in pending or not isinstance(title, str) or not title.strip():
                continue
            row = make_record(source, f"{line}@{offset}", title, raw)
            labels = row[3]
            category = key(raw.get("main_category"))
            fields = {key(k): v for k, v in (raw.get("details") or {}).items()}
            if genre in {"CDs_and_Vinyl", "Digital_Music"} and not row[9]:
                # Store placement alone is unreliable. An exact ASIN in the
                # music archive needs evidence of an audio release or track list.
                signal = next((field for field in ("audio cd", "vinyl", "number of records",
                                                    "number of tracks", "track listing") if field in fields), "")
                if not signal and category in {"digital music", "cds vinyl"}:
                    for leaf in row[8]:
                        if key(leaf) in {"albums", "songs", "digital music", "audio cd", "vinyl"}:
                            signal = leaf
                            break
                if not signal and category == "cds vinyl" and fields.get("label") and (
                    fields.get("original release date") or fields.get("run time")
                ):
                    signal = "label and recorded release information"
                if signal:
                    labels.setdefault("music", f"{category} | {signal}")
            if not (labels or row[4] or row[5] or row[6] or source == "amazon_2023_other"):
                continue
            if source == "amazon_2023_other" and not (labels or row[4] or row[5] or row[6] or row[9]):
                continue
            records[asin].append(row)
            matches += 1
        used_sources[source] = {"file": path.name, "bytes": path.stat().st_size, "exact_asin_rows_retained": matches,
                                "url": f"https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/meta_categories/{path.name}"}
    say(stage="additional_exact_asin_catalogues", matched_asins=len(records), sources=used_sources)
    return records, used_sources


def music_programmes(args, pending):
    scope = {asin.encode() for asin in pending}
    output = defaultdict(list)
    for path, source in (
        (args.raw / "meta_Movies_and_TV_2023.jsonl.gz", "amazon_2023_exact"),
        (args.extra_directory / "meta_CDs_and_Vinyl.jsonl.gz", "amazon_2023_cds"),
    ):
        if not path.is_file():
            continue
        for line, offset, raw in raw_lines(path, PARENT_JSON, scope):
            asin, title = raw.get("parent_asin"), raw.get("title")
            if asin not in pending or not isinstance(title, str) or not title.strip():
                continue
            fields = {key(k): v for k, v in (raw.get("details") or {}).items()}
            structured_genre = " ".join(flatten([fields.get("genre")]))
            programme = MUSIC_PROGRAMME.search(title)
            if not programme:
                text = " ".join(flatten([raw.get("description"), raw.get("features")]))[:500]
                programme = MUSIC_PROGRAMME.search(text)
                if programme and re.search(r"\b(?:bonus|extras?|bonus materials?|deleted scenes?)\b",
                                           text[:programme.start()], re.I):
                    programme = None
            genre_mark = MUSIC_GENRE.search(structured_genre)
            if not programme and not genre_mark:
                continue
            if not genre_mark and source != "amazon_2023_cds":
                if not any(key(p) in CAT_RULES["music"] for p in flatten(raw.get("categories"))):
                    continue
            if genre_mark and not programme and not (
                fields.get("contributor") and re.search(r"\b(?:orchestra|conductor|composer|recital|symphony)\b",
                                                       str(fields["contributor"]), re.I)
            ):
                continue
            locator = line if source == "amazon_2023_exact" else f"{line}@{offset}"
            row = make_record(source, locator, title, raw)
            if row[6] or row[3].keys() - {"music"}:
                continue
            mark = genre_mark[0] if genre_mark else "music catalogue"
            signal = programme[0] if programme else str(fields["contributor"])[:180]
            row[3]["music"] = f"{mark} | {signal}"
            output[asin].append(row)
    say(stage="concert_and_music_video_retail_evidence", products=len(output))
    return dict(output)


def episode_inventory(args, records, first):
    episodes_path = args.extra_directory / "title.episode.tsv.gz"
    if not episodes_path.is_file():
        return {}, {}, {}
    pairs = defaultdict(set)
    by_asin = defaultdict(list)
    for asin, sources in records.items():
        if not first.get(asin):
            continue
        for i, row in enumerate(sources):
            if not row[9] or row[0] not in STRONG_CATALOGUE or row[3].keys() - {"series"}:
                continue
            for separator in EPISODE_SEPARATOR.finditer(row[2]):
                series = fold(row[2][:separator.start()])
                name = EPISODE_NUMBER.sub("", row[2][separator.end():])
                for episode in historical_title_variants(name):
                    if len(series) >= 4 and len(episode) >= 6 and episode not in GENERIC_EPISODES:
                        pairs[episode].add(series)
                        by_asin[asin].append((series, episode, i))
    if not pairs:
        return {}, {}, {}
    parents = set().union(*pairs.values())
    series_ids, children = defaultdict(set), {}
    series_types = {"tvSeries", "tvMiniSeries"}
    for line, (mid, kind, primary, original, _, year, _, minutes, genres) in tsv(
        args.raw / "title.basics.tsv.gz",
        "tconst titleType primaryTitle originalTitle isAdult startYear endYear runtimeMinutes genres",
    ):
        if kind not in series_types | {"tvEpisode"} or not year.isdigit() or int(year) > 2012:
            continue
        names = {fold(primary), fold(original)}
        if kind in series_types:
            for name in names & parents:
                series_ids[name].add(mid)
        elif names & pairs.keys():
            children[mid.encode()] = ((kind, int(year), primary, original, line, genres),
                                      names & pairs.keys(), int(minutes) if minutes.isdigit() else None)
    relations = defaultdict(dict)
    for line, (episode, series, season_no, episode_no) in tsv_targets(
        episodes_path, "tconst parentTconst seasonNumber episodeNumber", children
    ):
        child, names, minutes = children[episode]
        for name in names:
            relations[name][episode.decode()] = (child, series.decode(), season_no.decode(),
                                                 episode_no.decode(), line, minutes)
    output, works, runtime = {}, {}, {}
    for asin, queries in by_asin.items():
        found = defaultdict(list)
        for series_name, episode_name, i in queries:
            for mid, (work, parent, season_no, episode_no, line, minutes) in relations.get(episode_name, {}).items():
                if parent in series_ids[series_name] and work[1] <= first[asin]:
                    found[mid].append(catalogue_proof(records[asin][i], imdb_series_id=parent,
                                                     imdb_episode_relation_line=line, season=season_no,
                                                     episode=episode_no))
                    works[mid], runtime[mid] = work, minutes
        if len(found) == 1:
            mid, sources = next(iter(found.items()))
            output[asin] = {"category": "series", "imdb_id": mid,
                            "rule": "exact_physical_asin_series_and_episode_match_imdb_parent_edge",
                            "catalogue": sources, "snap_product_type_witnesses": []}
    say(stage="imdb_series_episode_linkage", products_with_title_splits=len(by_asin),
        products_with_unique_historical_episode=len(output))
    return output, works, runtime


def catalogue(args, pending):
    records = defaultdict(list)

    def add(source, asin, locator, title, raw):
        row = make_record(source, locator, title or raw.get("title"), raw)
        if row[2] or row[3]:
            records[asin].append(row)

    with closing(readonly(args.ods)) as db:
        for table, source, columns, categories_are_json in [
            ("sup_kaggle_product", "kaggle", "product_id,title,category,NULL", False),
            ("sup_snap_2006_product", "snap_2006", "source_record_id,title,product_group,NULL", False),
            ("sup_snap_2014_product", "snap_2014", "line_number,title,categories_json,description", True),
            ("sup_ucsd_all_product", "ucsd_all", "product_id,title,categories_json,description", True),
        ]:
            for asin, locator, title, category, description in db.execute(f"SELECT product_id,{columns} FROM {table}"):
                if asin in pending:
                    categories = json.loads(category) if categories_are_json and category else category
                    add(source, asin, locator, title, {"categories": categories, "description": description})
        for source, query in [
            ("ucsd_2018", "SELECT product_id,line_number,NULL,raw_json FROM sup_historical_record"),
            ("ucsd_2018", "SELECT product_id,line_number,title,raw_json FROM metadata_product"),
            ("amazon_page", "SELECT product_id,final_url,title,parsed_json FROM sup_page_product"),
            ("amazon_reader", "SELECT product_id,target_url,title,parsed_json FROM sup_reader_product"),
        ]:
            for asin, locator, title, raw in db.execute(query):
                if asin in pending and raw:
                    add(source, asin, locator, title, json.loads(raw))
    scope = {asin.encode() for asin in pending}
    for line, _, data in raw_lines(args.raw / "meta_Movies_and_TV_2023.jsonl.gz", PARENT_JSON, scope):
        asin = data["parent_asin"]
        if asin in pending:
            add("amazon_2023_exact", asin, line, None, data)
    for source, name in [
        ("gaming_2014", "meta_Video_Games.json.gz"), ("software_2014", "meta_Software.json.gz"),
        ("gaming_2018", "ucsd2018_meta_Video_Games.json.gz"), ("software_2018", "ucsd2018_meta_Software.json.gz"),
    ]:
        with gzip.open(args.raw / name, "rb") as stream:
            for line, value in enumerate(stream, 1):
                if (match := ASIN_FIELD.search(value)) and match[1] in scope:
                    try:
                        data = json.loads(value) if source.endswith("2018") else ast.literal_eval(value.decode())
                    except (ValueError, SyntaxError, UnicodeError):
                        continue
                    asin = data.get("asin")
                    if asin in pending:
                        add(source, asin, line, None, data)
    say(stage="exact_asin_catalogue", products=len(records), source_rows=Counter(r[0] for rs in records.values() for r in rs))
    dump(args.work / "catalogue.pickle", dict(records))


def forms(row):
    title = row[2]
    normal = historical_title_variants(title)
    if "series" in row[3]:
        series_name = SERIES_SUFFIX.sub("", title).rstrip(" -–—,:(")
        if len(series_name) >= 5 and series_name != title:
            normal |= historical_title_variants(series_name)
    return normal


def work_index(args, pending, records):
    aliases_by_asin = {}
    catalogue_keys, selected = set(), set()
    for asin, rows in records.items():
        aliases_by_asin[asin] = [(forms(row), title_key(row[2])[1]) for row in rows]
        for aliases, _ in aliases_by_asin[asin]:
            catalogue_keys.update(aliases)
        selected.update(mid for row in rows for mid in row[7])
    for row in pending.values():
        selected.update(row["candidate_movie_imdb_ids"].split(";"))
    selected.discard("")
    aliases = defaultdict(dict)
    alias_file = args.aliases
    if alias_file.exists():
        for line, (mid, _, title, region, language, types, _, _) in tsv(
            alias_file, "titleId ordering title region language types attributes isOriginalTitle"
        ):
            if region in {"US", "GB", "CA", "AU", "XWW", "XEU", "XWG", "XN", "\\N"} or language == "en":
                normal = fold(title)
                if normal in catalogue_keys:
                    aliases[normal].setdefault(mid, (line, title, region, types))
                    selected.add(mid)
        say(stage="imdb_retail_aliases", matched_title_keys=len(aliases), candidate_works=len(selected))
    works, runtime, indexed = {}, {}, defaultdict(set)
    for line, (mid, kind, primary, original, _, year, _, minutes, genres) in tsv(
        args.raw / "title.basics.tsv.gz",
        "tconst titleType primaryTitle originalTitle isAdult startYear endYear runtimeMinutes genres",
    ):
        if kind not in VALID_WORK_TYPES or not year.isdigit() or int(year) > 2012:
            continue
        matches = {fold(primary), fold(original)} & catalogue_keys
        if matches or mid in selected:
            works[mid] = (kind, int(year), primary, original, line, genres)
            runtime[mid] = int(minutes) if minutes.isdigit() else None
            for normal in matches:
                indexed[normal].add(mid)
    for normal, entries in aliases.items():
        indexed[normal].update(entries.keys() & works.keys())
    candidates = {}
    for asin, prior in pending.items():
        item = defaultdict(list)
        for i, (normals, year) in enumerate(aliases_by_asin.get(asin, ())):
            for normal in sorted(normals):
                for mid in sorted(indexed.get(normal, ())):
                    if not year or works[mid][1] == year:
                        item[mid].append((i, aliases.get(normal, {}).get(mid), normal))
        for i, row in enumerate(records.get(asin, ())):
            for mid in row[7]:
                if mid in works:
                    item[mid].append((i, None, "explicit_imdb_identifier"))
        for mid in prior["candidate_movie_imdb_ids"].split(";"):
            if mid in works:
                item[mid]
        if item:
            candidates[asin] = dict(item)
    targets = {mid.encode() for options in candidates.values() for mid in options}
    say(stage="imdb_work_candidates", products=len(candidates), works=len(targets))
    dump(args.work / "works.pickle", (works, runtime, candidates))


def credits_index(args, candidates, existing=None):
    wanted = {mid.encode() for options in candidates.values() for mid in options}
    existing = existing or {}
    wanted.difference_update(mid.encode() for mid in existing)
    if not wanted:
        dump(args.work / "credits.pickle", existing)
        return
    people = set()
    credits = defaultdict(dict)
    characters = defaultdict(dict)
    for line, (mid, _, person, role, _, names) in tsv_targets(
        args.raw / "title.principals.tsv.gz", "tconst ordering nconst category job characters", wanted
    ):
        if role in {b"actor", b"actress"}:
            credits[mid][person, "actor"] = line
            people.add(person)
            if names.startswith(b"[") and len(names) <= 240:
                try:
                    for name in json.loads(names):
                        norm = key(name)
                        if len(norm) >= 7 and 2 <= len(norm.split()) <= 4:
                            characters[mid][norm] = (norm, person.decode(), None, line)
                except (ValueError, UnicodeError, TypeError):
                    pass
    for line, (mid, directors, _) in tsv_targets(
        args.raw / "title.crew.tsv.gz", "tconst directors writers", wanted
    ):
        if directors != b"\\N":
            for person in directors.split(b","):
                credits[mid][person, "director"] = line
                people.add(person)
    people = {person: (key(raw[1].decode()), line) for line, raw in tsv_targets(
        args.raw / "name.basics.tsv.gz",
        "nconst primaryName birthYear deathYear primaryProfession knownForTitles", people
    ) for person in [raw[0]]}
    output = dict(existing)
    for mid in wanted:
        roles = defaultdict(list)
        for (person, role), line in credits.get(mid, {}).items():
            if person in people:
                name, name_line = people[person]
                if len(name.split()) >= 2:
                    roles[role].append((name, person.decode(), name_line, line))
        roles["character"] = list(characters.get(mid, {}).values())
        output[mid.decode()] = dict(roles)
    say(stage="imdb_credits", works=len(output), names=len(people))
    dump(args.work / "credits.pickle", output)


def add_witness(bucket, reviewer, record, body_key):
    if len(bucket) < 12 and reviewer not in bucket and all(
        proof[2] != body_key for proof in bucket.values()
    ):
        bucket[reviewer] = (*record, body_key)


def historical_rows(db, pending, *, exact_subset):
    if not exact_subset:
        yield from read_reviews(db)
        return
    for asin in pending:
        yield from db.execute(f"SELECT {REVIEW_COLUMNS} FROM review WHERE product_id=?", (asin,))


def review_scan(args, pending, records, works, candidates, credits, *, exact_subset=False):
    subjects, work_reviews, focal_reviews = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    first, counts = {}, Counter()
    signals = {mid: work_signals(mid, works, credits) for mid in credits}
    by_product = {}
    for asin, options in candidates.items():
        if len(options) > 80:
            options = {mid: rows for mid, rows in options.items()
                       if any(alias is None and normal == "explicit_imdb_identifier" or records[asin][i][4]
                              or records[asin][i][5] or title_key(records[asin][i][2])[1]
                              for i, alias, normal in rows)}
        if options:
            by_product[asin] = {}
            for mid, matches in options.items():
                if mid not in signals:
                    continue
                retail_aliases = tuple(sorted({alias[1] for _, alias, _ in matches if alias
                                                and len(key(alias[1])) >= 8}))[:5]
                by_product[asin][mid] = work_signals(mid, works, credits, retail_aliases) if retail_aliases else signals[mid]
    with closing(readonly(args.ods)) as db:
        rows = historical_rows(db, pending, exact_subset=exact_subset)
        for scanned, (asin, row_id, reviewer, when, _, summary, body) in enumerate(rows, 1):
            if scanned % 1_000_000 == 0:
                say(stage="scanning_historical_reviews", source_rows_scanned=scanned,
                    target_rows_scanned=sum(counts.values()))
            if asin not in pending:
                continue
            counts[asin] += 1
            year = source_year(when)
            if year is not None and (asin not in first or year < first[asin]):
                first[asin] = year
            if not reviewer or not body or len(body) < 42 or year is None:
                continue
            head = (summary or "") + " " + body[:1600]
            head = re.sub(r"<[^<>]{1,200}>", " ", head) if "<" in head else head
            lowered = head.lower()
            for kind, pattern in REVIEW_RULES.items():
                if not any(clue in lowered for clue in REVIEW_PREFILTER[kind]):
                    continue
                match = next((m for m in pattern.finditer(head) if not REVIEW_NEGATION.search(
                    re.split(r"[.?!]", head[max(0, m.start() - 30):m.start()])[-1]
                )), None)
                if match:
                    # Independent accounts and nonduplicate text are both required.
                    snippet = head[max(0, match.start() - 12):match.end() + 26]
                    add_witness(subjects[asin].setdefault(kind, {}), reviewer,
                                (row_id, snippet), key(body[:340]))
            options = by_product.get(asin)
            if not options:
                continue
            short, text, visible = review_text(summary, body)
            context = review_context(text, visible, distinguish_later_viewing=True)
            if context[0] == "explicit_extras_or_unwatched":
                if not any(works[mid][0] in SERIES for mid in options):
                    continue
            movie_subject = REVIEW_MOVIE.search(head)
            for mid, signal in options.items():
                if year < signal[0]:
                    continue
                _, titles, directors, actors, characters = signal
                matches = [title for title in titles if (" " + title + " " in short or text.startswith(" " + title + " ")
                           or any(prefix + title + " " in text for prefix in
                                  (" the film ", " the movie ", " watched ", " series ", " show ")))]
                kind = works[mid][0]
                if kind == "movie":
                    if not context[2] or context[0]:
                        continue
                    accepted, reason, clues = inspect_review(mid, signal, year, short, text, visible, context)
                    if accepted:
                        add_witness(work_reviews[asin].setdefault(mid, {}), reviewer,
                                    (row_id, (reason, clues)), key(body[:340]))
                    if matches and movie_subject and not (context[4] - {mid}):
                        add_witness(focal_reviews[asin].setdefault(mid, {}), reviewer,
                                    (row_id, (matches[0], movie_subject[0])), key(body[:340]))
                elif matches and kind in WORK_CATEGORIES and not (context[4] - {mid}):
                    typed_product = (kind in SERIES and ("season" in lowered or "episode" in lowered)) or (
                        kind == "tvMovie" and WORK_TYPE_TITLE.search(head)) or (
                        kind in {"short", "tvShort"} and "short film" in lowered) or (
                        kind == "tvSpecial" and ("tv special" in lowered or "television special" in lowered)) or (
                        kind == "videoGame" and ("video game" in lowered or "gameplay" in lowered))
                    if typed_product:
                        d = [name for name in directors if f" {name} " in text]
                        a = [name for name in actors if f" {name} " in text]
                        c = [name for name in characters if f" {name} " in text]
                        if mid in context[4] or d or len(a) + len(c) >= 2:
                            add_witness(work_reviews[asin].setdefault(mid, {}), reviewer,
                                        (row_id, ("focal_title_tv_or_short_context", (*matches[:1], *d, *a, *c)[:7])),
                                        key(body[:340]))
    expected = {asin: int(row["snap_review_rows"]) for asin, row in pending.items()}
    if counts != expected:
        counterexamples = [(asin, counts[asin], n) for asin, n in expected.items() if counts[asin] != n]
        raise ValueError(f"SNAP row counts differ from the input inventory: {counterexamples[:5]}")
    say(stage="historical_review_evidence", products=len(counts), review_rows=sum(counts.values()),
        with_specific_product_markers=len(subjects), with_work_witnesses=len(work_reviews))
    dump(args.work / "reviews.pickle", (first, dict(subjects), dict(work_reviews), dict(focal_reviews)))


def witness_rows(witnesses):
    return [{"snap_record_number": ref, "clues": clues} for ref, clues, _ in witnesses.values()]


def purchaser_witnesses(kind, found):
    if kind not in {"series", "collection", "fitness", "music"}:
        return found
    return {reviewer: entry for reviewer, entry in found.items()
            if (PURCHASE_CONTEXT.search(entry[1]) or (kind == "collection" and PACK_CONTENTS.search(entry[1])))
            and not REVIEW_NEGATION.search(entry[1].split("this", 1)[0][-22:])}


def catalogue_proof(row, **fields):
    source, locator, title, labels, actors, directors, feature, ids, categories, physical = row
    return {"source": source, "locator": locator, "title": title, "product_type_markers": labels,
            "category_path": categories, **fields}


def matched_credits(row, mid, credits):
    found = []
    names = {"actor": set(row[4]), "director": set(row[5])}
    for role, allowed in names.items():
        for name, person, people_line, role_line in credits.get(mid, {}).get(role, ()):
            if name in allowed:
                found.append((role, name, person, people_line, role_line))
    return found


def catalogue_label_support(rows):
    supported = defaultdict(list)
    for row in rows:
        if lesson := INSTRUMENT_LESSON.search(row[2]):
            row[3].setdefault("instruction", lesson[0])
        for label, mark in row[3].items():
            if label == "software" and re.fullmatch(r"software \| cd[ -]?rom \(exact ASIN category export\)",
                                                   mark, re.I):
                continue
            original_mark = mark.removesuffix(" (exact ASIN category export)")
            in_title = original_mark.casefold() in row[2].casefold() or " | " in mark
            if row[0] in STRONG_CATALOGUE or "exact ASIN category export" in mark:
                # A literal product-title marker or a specific merchandise category can
                # substantiate the type. Genre tags and stand-alone review category labels cannot.
                supported[label].append((row, in_title))
            elif in_title:
                supported[label].append((row, False))
    return dict(supported)


def assess_works(options, rows, year, works, credits, own, focal, marks):
    same_title = defaultdict(set)
    for mid, matches in options.items():
        if works[mid][1] <= (year or 0):
            for index, _, normalized in matches:
                same_title[index, normalized].add(mid)
    supported = []
    for mid, matches in sorted(options.items()):
        kind, release, _, _, _, genres = works[mid]
        if not year or release > year or kind not in WORK_CATEGORIES:
            continue
        if kind == "videoGame" and "game" not in marks:
            continue
        desc = WORK_CATEGORIES[kind]
        if desc == "movie" and marks.keys() - {"movie"}:
            continue
        if desc != "movie" and marks and desc not in marks:
            continue
        direct = own.get(mid, {})
        focus = focal.get(mid, {})
        evidence, rules = [], set()
        for i, alias, normal in matches:
            row = rows[i]
            role_matches = matched_credits(row, mid, credits)
            common_roles = {role[2] for role in role_matches}
            director = any(role[0] == "director" for role in role_matches)
            competitors = same_title[i, normal] - {mid}
            unique_credits = bool(common_roles) and all(
                common_roles - {role[2] for role in matched_credits(row, other, credits)} for other in competitors
            )
            strong_source = row[0] in STRONG_CATALOGUE
            typed = desc in row[3]
            explicit_id = normal == "explicit_imdb_identifier" and not competitors
            rule = ""
            if strong_source and unique_credits and (director or len(common_roles) >= 2):
                if desc != "movie" or (row[9] or focus or direct):
                    rule = "exact_asin_title_and_disambiguating_imdb_credits"
            if desc == "movie" and strong_source and row[9] and not competitors:
                explicit_year = title_key(row[2])[1]
                if explicit_year == release and (direct or len(focus) >= 2):
                    rule = "physical_edition_title_year_and_historical_film_witness"
                if explicit_id and (direct or focus):
                    rule = "exact_asin_imdb_identifier_and_historical_film_witness"
            if (desc == "movie" and len(direct) >= 2 and row[9] and not competitors
                    and (strong_source or (alias is None and len(focus) >= 2))):
                rule = "single_work_catalogue_title_and_two_work_specific_snap_reviews"
            if desc != "movie" and typed and strong_source and not competitors and (
                desc in {"series", "tv_movie", "game"} or direct
            ):
                rule = "exact_catalogue_product_type_and_matching_imdb_title"
            if desc != "movie" and len(direct) >= 2 and (strong_source or typed):
                rule = "exact_asin_title_and_two_typed_work_specific_snap_reviews"
            if rule:
                rules.add(rule)
                record = catalogue_proof(row, title_key=normal, matched_imdb_credits=role_matches)
                if alias:
                    record["imdb_alias"] = dict(zip(("line", "title", "region", "types"), alias))
                evidence.append(record)
        if rules:
            supported.append((mid, desc, sorted(rules), evidence, witness_rows(direct), witness_rows(focus)))
    return supported


def resolve(rows, candidates, works, credits, first, subjects, own, focal):
    video_pack = next((row for row in rows if row[0] in STRONG_CATALOGUE and VIDEO_SERIAL_PACK.search(row[2])), None)
    if video_pack:
        return {"category": "collection", "imdb_id": "", "rule": "exact_asin_multivolume_video_set_with_bonus_cd",
                "catalogue": [catalogue_proof(video_pack, retail_package="multiple DVD volumes plus a bonus CD")],
                "snap_product_type_witnesses": []}, ""
    marked = catalogue_label_support(rows)
    established = {}
    for label, sightings in marked.items():
        has_exact_title = any(in_title for _, in_title in sightings)
        unique_structured = any(row[0] in STRONG_CATALOGUE for row, _ in sightings)
        if label == "instruction":
            # A word such as "training" can describe a fictional work. Require
            # an explicitly instructional product title or a supporting review.
            precise = any(in_title and (INSTRUMENT_LESSON.search(row[2]) or re.search(
                r"\b(?:instructional|tutorial)\b|\blearn (?:how to|to)\b", row[3].get(label, ""), re.I
            )) for row, in_title in sightings)
            if not precise and not subjects.get(label):
                continue
        if has_exact_title or (unique_structured and label not in {"tv_movie", "collection", "instruction"}):
            established[label] = sightings
        elif len(subjects.get(label, ())) >= 2:
            established[label] = sightings
    # Multiple concordant independent purchaser descriptions are useful for
    # uncatalogued editions. Do not infer a subtype from a single review.
    qualified = {kind: purchaser_witnesses(kind, found) for kind, found in subjects.items()}
    review_types = {kind for kind, found in qualified.items() if len(found) >= (2 if kind in established else 3)}
    # A box of seasons remains a series, and a set of exercise videos
    # remains fitness when the exact catalogue names that activity.
    labels = set(established)
    identified_game = "game" in labels and any(
        row[0].startswith(("gaming_", "amazon_2023_video_games"))
        and any(console in row[2].casefold() for console in ("nintendo", "playstation", "xbox", "game cartridge"))
        for row, _ in established["game"]
    )
    if identified_game and len(subjects.get("game", ())) >= 2 and labels <= {"game", "fitness", "instruction"}:
        labels = {"game"}
        review_types.discard("fitness")
        review_types.discard("instruction")
    if "series" in labels and "collection" in labels:
        labels.remove("collection")
    if "fitness" in labels and "instruction" in labels:
        labels.remove("instruction")
    if len(labels) > 1:
        return None, "exact_catalogue_product_type_conflict"
    if not labels and len(review_types) > 1:
        return None, "conflicting_product_specific_review_types"
    label = next(iter(labels), None)
    review_label = next(iter(review_types), None) if len(review_types) == 1 else None
    if label and review_label and label != review_label and {label, review_label} != {"series", "collection"}:
        return None, "retail_catalogue_and_review_product_type_conflict"
    if label and label != "collection" and any(
        works[mid][0] == "movie" and len(witnesses) >= 2 and candidates.get(mid)
        for mid, witnesses in own.items()
    ):
        return None, "repeated_work_specific_film_reviews_conflict_with_retail_type"
    evidence = assess_works(candidates, rows, first, works, credits, own, focal,
                            {kind: established[kind] for kind in labels})
    exact_works = {mid for mid, _, *_ in evidence}
    typed_works = {typ for _, typ, *_ in evidence}
    if len(typed_works) > 1:
        return None, "independently_supported_work_types_conflict"
    if label and typed_works - {label}:
        return None, "exact_catalogue_and_imdb_product_type_conflict"
    if review_label and "movie" in typed_works:
        return None, "work_specific_review_conflicts_with_product_package"
    if label and not evidence:
        if not any(in_title for _, in_title in established[label]) and label in {"music", "fitness", "series"}:
            # Branch tags sometimes describe ancillary content. Require an exact
            # product label, typed IMDb work or corroborating SNAP witness.
            if not subjects.get(label):
                return None, "category_only_with_no_product_specific_witness"
    if label or evidence:
        category = label or next(iter(typed_works))
        chosen = next(iter(exact_works)) if len(exact_works) == 1 else ""
        if chosen:
            proof = next(row for row in evidence if row[0] == chosen)
            _, _, rules, catalogue, direct, focus = proof
        else:
            rules, catalogue, direct, focus = [], [], [], []
        if category in established:
            rules.append("exact_asin_explicit_retail_product_type")
            catalogue.extend(catalogue_proof(row) for row, _ in established[category])
        if not rules and evidence:
            rules = ["consistent_product_type_multiple_possible_works"]
            catalogue = [item for _, _, _, sources, _, _ in evidence for item in sources]
        return {"category": category, "imdb_id": chosen, "rule": ";".join(sorted(set(rules))),
                "catalogue": catalogue, "snap_work_witnesses": direct, "snap_focal_witnesses": focus,
                "snap_product_type_witnesses": witness_rows(subjects.get(category, {})),
                "supported_imdb_ids": sorted(exact_works)}, ""
    if review_label:
        # IMDb names without a validated identity are only a veto when a
        # particular work is strongly named by historical reviews.
        movie_named = any(len(witnesses) >= 2 for mid, witnesses in own.items() if works[mid][0] == "movie")
        if movie_named and review_label != "collection":
            return None, "named_film_reviews_conflict_with_review_only_type"
        return {"category": review_label, "imdb_id": "", "rule": "three_independent_product_specific_snap_reviews",
                "catalogue": [catalogue_proof(row) for row, _ in marked.get(review_label, ())],
                "snap_product_type_witnesses": witness_rows(qualified[review_label])}, ""
    feature_records = []
    review_record = {}
    for i, row in enumerate(rows):
        if not (row[0] in STRONG_CATALOGUE and row[6] and row[9] and not row[3]):
            continue
        names = {mid for mid, links in candidates.items() if works[mid][1] <= (first or 0)
                 and any(idx == i for idx, _, _ in links)}
        if any(works[mid][0] != "movie" for mid in names):
            continue
        for mid in sorted(names):
            if focal.get(mid):
                feature_records.append(catalogue_proof(row, explicit_feature_statement=row[6]))
                review_record.update(focal[mid])
    if feature_records and len(review_record) >= 2 and not review_types:
        return {"category": "movie", "imdb_id": "", "rule": "exact_physical_feature_listing_and_two_focal_snap_reviews",
                "catalogue": feature_records, "snap_focal_witnesses": witness_rows(review_record)}, ""
    return None, "no_new_independent_product_type_support"


def formatted_product_evidence(args, records, candidates, works):
    target = {asin for asin, options in candidates.items() if any(
        works[mid][0] in {"short", "tvShort"} for mid in options
    )}
    target.update(asin for asin, rows in records.items() if any(
        re.search(r"^wwe\s*:\s*wrestlemania\b", row[2], re.I) for row in rows
    ))
    output = {}
    for line, _, raw in raw_lines(args.raw / "meta_Movies_and_TV_2023.jsonl.gz", PARENT_JSON,
                                  {asin.encode() for asin in target}):
        fields = {key(k): v for k, v in (raw.get("details") or {}).items()}
        runtime_text = str(fields.get("runtime") or fields.get("run time") or "")
        minutes = sum(int(n) * (60 if unit.lower().startswith("hour") else 1)
                      for n, unit in re.findall(r"(\d+)\s*(hours?|minutes?)", runtime_text, re.I))
        if minutes >= 60 and raw.get("parent_asin") in target:
            output[raw["parent_asin"]] = (line, minutes, str(fields.get("genre") or ""), runtime_text,
                                         " ".join(flatten(raw.get("description")))[:1600], raw.get("title") or "")
    return output


def reconcile_carrier(decision, carrier, options, works, runtime, credits, records, first):
    line, minutes, genre, printed_runtime, description, title = carrier
    row = next((row for row in records if row[0] == "amazon_2023_exact" and row[1] == str(line)), None)
    if row is None:
        return decision, ""
    if (fold(title).startswith("wwe wrestlemania") and key(genre) == "sports"
            and re.search(r"\b(?:wrestling|grudge) matches\b", description, re.I)):
        return {"category": "sport_event", "imdb_id": "", "rule": "exact_asin_sports_broadcast_disc",
                "catalogue": [catalogue_proof(row, retail_genre=genre, retail_runtime=printed_runtime)],
                "snap_product_type_witnesses": []}, ""
    if not decision or decision["category"] != "short":
        return decision, ""
    matches = {}
    title_mark = fold(title)
    for mid in options:
        kind, year, primary = works[mid][:3]
        if (kind != "movie" or year > (first or 0) or runtime[mid] is None or abs(runtime[mid] - minutes) > 10
                or not (fold(primary) == title_mark or fold(primary).startswith(title_mark + " "))):
            continue
        roles = matched_credits(row, mid, credits)
        same_title_and_director_with_exact_runtime = (
            fold(primary) == title_mark and runtime[mid] == minutes and any(role[0] == "director" for role in roles)
            and any(works[other][0] in {"short", "tvShort"} and runtime[other] is not None
                    and minutes - runtime[other] >= 25 for other in options)
        )
        if sum(role[0] == "actor" for role in roles) >= 2 or same_title_and_director_with_exact_runtime:
            matches[mid] = roles
    proof = catalogue_proof(row, retail_runtime=printed_runtime)
    if len(matches) == 1:
        mid, roles = next(iter(matches.items()))
        proof["matched_imdb_credits"] = roles
        return {"category": "movie", "imdb_id": mid, "rule": "exact_asin_feature_runtime_and_imdb_credits",
                "catalogue": [proof], "snap_product_type_witnesses": []}, ""
    programme_list = re.search(r"\b(?:collection of shorts|cartoon collection|includes (?:all )?(?:three|four|five|six|"
                               r"[3-9]) (?:classic )?(?:shorts|cartoons)|\d+ (?:classic )?(?:shorts|cartoons)|"
                               r"several (?:color|black-and-white|comedy|classic) shorts)\b", description, re.I)
    programme_headings = re.findall(r"(?:^|(?<=[.!?]))\s*((?:[A-Z][A-Z'-]+\s+){1,5}[A-Z][A-Z'-]+)"
                                    r"(?=\s+[A-Z][a-z])", description)
    separate_short_programmes = len(set(programme_headings)) >= 2 and "comedy short" in description.lower()
    if programme_list or separate_short_programmes:
        proof["retail_compilation_marker"] = programme_list[0] if programme_list else programme_headings
        return {"category": "collection", "imdb_id": "", "rule": "exact_asin_extended_runtime_and_multiple_shorts",
                "catalogue": [proof], "snap_product_type_witnesses": []}, ""
    return None, "retail_runtime_conflicts_with_short_work"


def publish(args, pending, records, works, runtime, candidates, credits, review_data,
            extra_sources=None, episode_data=None, formats=None):
    first, subjects, own, focal = review_data
    episode_data = episode_data or {}
    args.output.mkdir(parents=True, exist_ok=True)
    found, remaining = {}, {}
    for asin, row in pending.items():
        decided, reason = resolve(records.get(asin, ()), candidates.get(asin, {}), works,
                                  credits, first.get(asin), subjects.get(asin, {}), own.get(asin, {}),
                                  focal.get(asin, {}))
        episode = episode_data.get(asin)
        if (not decided and episode and reason == "no_new_independent_product_type_support"
                and first.get(asin, 0) >= works[episode["imdb_id"]][1]):
            # Film work-specific comments can have been shared across series/film
            # editions. Leave a candidate with that conflict for edition review.
            if not any(works[mid][0] == "movie" for mid in own.get(asin, ())):
                decided = episode
        if formats and asin in formats:
            decided, format_reason = reconcile_carrier(decided, formats[asin], candidates.get(asin, {}),
                                                       works, runtime, credits, records.get(asin, ()), first.get(asin))
            reason = format_reason or reason
        if decided:
            found[asin] = decided
        else:
            remaining[asin] = reason
    if found.keys() & remaining.keys() or found.keys() | remaining.keys() != pending.keys():
        raise ValueError("Every input ASIN must occur in exactly one output group.")
    counts = Counter(d["category"] for d in found.values())
    with (args.output / "evidence.jsonl").open("w", encoding="utf-8") as out:
        for asin, proof in found.items():
            mid = proof["imdb_id"]
            imdb = None
            if mid:
                kind, year, title, original, line, genres = works[mid]
                if WORK_CATEGORIES[kind] != proof["category"]:
                    raise ValueError(f"Mismatched IMDb title type: {asin}, {mid}")
                imdb = {"id": mid, "type": kind, "title": title, "original_title": original,
                        "year": year, "basics_line": line, "genres": genres, "runtime_minutes": runtime[mid]}
            row = {"asin": asin, "snap_review_rows": int(pending[asin]["snap_review_rows"]),
                   "first_snap_review_year": first.get(asin), "previous_reason": pending[asin]["reason"],
                   "imdb_work": imdb, **proof}
            out.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
    cols = ("asin", "category", "imdb_id", "imdb_title_type", "title", "year", "snap_review_rows",
            "rule", "prior_reason", "evidence_line")
    files = {"movie": "new_movie_products.csv", "other": "confirmed_non_movie_products.csv"}
    for group, name in files.items():
        with (args.output / name).open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.writer(out)
            writer.writerow(cols)
            for line, (asin, proof) in enumerate(found.items(), 1):
                category, mid = proof["category"], proof["imdb_id"]
                if (group == "movie") != (category == "movie"):
                    continue
                kind, year, title = works[mid][:3] if mid else ("", "", next(
                    (record["title"] for record in proof["catalogue"] if record["title"]), ""
                ))
                writer.writerow((asin, category, mid, kind, title, year, pending[asin]["snap_review_rows"],
                                 proof["rule"], pending[asin]["reason"], line))
    with (args.output / "remaining_pending.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, (*next(iter(pending.values())), "recheck_reason"))
        writer.writeheader()
        for asin, reason in remaining.items():
            writer.writerow({**pending[asin], "recheck_reason": reason})
    summary = {
        "rule_version": "residual-product-types-1",
        "baseline": BASELINE,
        "input_pending": len(pending),
        "input_snap_review_rows": sum(int(row["snap_review_rows"]) for row in pending.values()),
        "new_movie_products": counts["movie"],
        "new_movie_products_with_exact_imdb_work": sum(
            proof["category"] == "movie" and bool(proof["imdb_id"]) for proof in found.values()
        ),
        "new_non_movie_products": len(found) - counts["movie"],
        "new_product_counts_by_type": dict(counts.most_common()),
        "snap_rows_by_product_type_before_comment_attribution": dict(Counter({
            kind: sum(int(pending[a]["snap_review_rows"]) for a, p in found.items() if p["category"] == kind)
            for kind in counts
        })),
        "new_decisions_addressed_previous_reasons": Counter(pending[asin]["reason"] for asin in found),
        "remaining_by_recheck_reason": Counter(remaining.values()),
        "after": {"movie": BASELINE["movie"] + counts["movie"],
                  "non_movie": BASELINE["non_movie"] + len(found) - counts["movie"], "pending": len(remaining)},
        "additional_catalogue_sources": extra_sources or {},
        "scope": "Single IMDb movie products. TV movies and shorts are separate out-of-scope types. "
                 "Product decisions do not attribute individual review rows to a feature.",
    }
    if sum(summary["after"].values()) != sum(BASELINE.values()):
        raise ValueError("Updated full inventory does not agree with the SNAP baseline.")
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    say(stage="publish", **summary)


def supplement(args, pending, records, works, runtime, candidates, credits, reviews):
    external_cache = args.work / "additional_catalogue.pickle"
    if external_cache.is_file():
        extra, sources = load(external_cache)
    else:
        extra, sources = added_catalogue(args.extra_directory, pending)
        dump(external_cache, (extra, sources))
    for asin, additions in extra.items():
        records.setdefault(asin, []).extend(additions)
    if extra:
        subset = {asin: pending[asin] for asin in extra}
        subset_records = {asin: records[asin] for asin in subset}
        original_work = args.work
        args.work = original_work / "supplement"
        args.work.mkdir(exist_ok=True)
        if not (args.work / "works.pickle").is_file():
            work_index(args, subset, subset_records)
        new_works, new_runtime, new_candidates = load(args.work / "works.pickle")
        subset_works = {mid for options in new_candidates.values() for mid in options}
        reusable = {mid: credits[mid] for mid in subset_works if mid in credits}
        if not (args.work / "credits.pickle").is_file():
            credits_index(args, new_candidates, reusable)
        new_credits = load(args.work / "credits.pickle")
        if not (args.work / "reviews.pickle").is_file():
            review_scan(args, subset, subset_records, new_works, new_candidates, new_credits, exact_subset=True)
        new_reviews = load(args.work / "reviews.pickle")
        args.work = original_work
        works.update(new_works)
        runtime.update(new_runtime)
        credits.update(new_credits)
        for asin in subset:
            candidates.pop(asin, None)
        candidates.update(new_candidates)
        for previous, latest in zip(reviews, new_reviews):
            for asin in subset:
                previous.pop(asin, None)
            previous.update(latest)
    episode_cache = args.work / "episodes.pickle"
    if episode_cache.is_file():
        episode_data, episodes, episode_runtime = load(episode_cache)
    else:
        episode_data, episodes, episode_runtime = episode_inventory(args, records, reviews[0])
    works.update(episodes)
    runtime.update(episode_runtime)
    if episode_data:
        episode_path = args.extra_directory / "title.episode.tsv.gz"
        sources["imdb_episode_relations"] = {"file": episode_path.name, "bytes": episode_path.stat().st_size,
                                             "url": f"https://datasets.imdbws.com/{episode_path.name}"}
    alias_subset = {
        asin: pending[asin] for asin, options in candidates.items() if asin not in extra and any(
            alias and len(key(alias[1])) >= 8 and fold(alias[1]) not in {fold(works[mid][2]), fold(works[mid][3])}
            and records[asin][i][0] in STRONG_CATALOGUE and records[asin][i][9]
            for mid, entries in options.items() if works[mid][0] == "movie"
            for i, alias, _ in entries
        )
    }
    if alias_subset:
        args.work = args.work / "localized_reviews"
        args.work.mkdir(exist_ok=True)
        alias_options = {asin: candidates[asin] for asin in alias_subset}
        mids = {mid for options in alias_options.values() for mid in options}
        subset_credits = {mid: credits[mid] for mid in mids if mid in credits}
        if not (args.work / "reviews.pickle").is_file():
            review_scan(args, alias_subset, records, works, alias_options, subset_credits, exact_subset=True)
        for previous, latest in zip(reviews, load(args.work / "reviews.pickle")):
            for asin in alias_subset:
                previous.pop(asin, None)
            previous.update(latest)
        args.work = args.work.parent
    music_cache = args.work / "music_programmes.pickle"
    if music_cache.is_file():
        music = load(music_cache)
    else:
        music = music_programmes(args, pending)
        dump(music_cache, music)
    for asin, rows in music.items():
        existing = records.setdefault(asin, [])
        locators = {(r[0], r[1]): r for r in existing}
        historical_titles = set().union(*(forms(r) for r in existing if not r[0].startswith("amazon_2023_")))
        for row in rows:
            if not (historical_titles & forms(row) or reviews[1].get(asin, {}).get("music")):
                continue
            match = locators.get((row[0], row[1]))
            if match:
                match[3].update(row[3])
            else:
                existing.append(row)
    formats = formatted_product_evidence(args, records, candidates, works)
    publish(args, pending, records, works, runtime, candidates, credits, reviews, sources, episode_data, formats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("catalogue", "index", "credits", "reviews", "publish", "supplement", "all"))
    parser.add_argument("--ods", type=Path, default=ODS)
    parser.add_argument("--input", type=Path, default=OUTPUT / "remaining_pending.csv")
    parser.add_argument("--output", type=Path, default=OUTPUT.parent / "residual_product_classification")
    parser.add_argument("--work", type=Path, default=ODS.parent / "maintenance/residual_product_types")
    parser.add_argument("--aliases", type=Path)
    parser.add_argument("--extra-directory", type=Path)
    args = parser.parse_args()
    args.raw = args.ods.parent / "raw"
    args.aliases = args.aliases or args.work / "title.akas.tsv.gz"
    args.extra_directory = args.extra_directory or args.work
    args.work.mkdir(parents=True, exist_ok=True)
    pending = {row["asin"]: row for row in read_csv(args.input)}
    if len(pending) != BASELINE["pending"]:
        raise ValueError("This check expects the 137,905-ASIN residual SNAP inventory.")
    if args.stage in {"catalogue", "all"}:
        catalogue(args, pending)
    if args.stage in {"index", "all"}:
        work_index(args, pending, load(args.work / "catalogue.pickle"))
    if args.stage in {"credits", "all"}:
        _, _, candidates = load(args.work / "works.pickle")
        credits_index(args, candidates)
    if args.stage in {"reviews", "publish", "supplement", "all"}:
        records = load(args.work / "catalogue.pickle")
        works, runtime, candidates = load(args.work / "works.pickle")
        credits = load(args.work / "credits.pickle")
        if args.stage in {"reviews", "all"}:
            review_scan(args, pending, records, works, candidates, credits)
        if args.stage in {"publish", "supplement", "all"}:
            reviews = load(args.work / "reviews.pickle")
            if args.stage == "supplement":
                supplement(args, pending, records, works, runtime, candidates, credits, reviews)
            else:
                publish(args, pending, records, works, runtime, candidates, credits, reviews)


if __name__ == "__main__":
    main()
