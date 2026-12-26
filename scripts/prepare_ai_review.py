"""Prepare an evidence-based AI review for subsequent, explicit human approval.

This never writes human labels or calls the entity matcher to choose a verdict.
The existing candidates remain byte-for-byte unchanged. Additional biography
contrasts are a documented convenience sample, not a random population sample.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evaluation/ai_review"
DATA = Path("D:/datasets/amazon-movie-etl-entity-lineage/raw")
NAME_URL = "https://datasets.imdbws.com/name.basics.tsv.gz"
NAME_SHA = "28b568fe1a88f73ffa59ad48652f2b6ce736fb57da805ff3a219d7d30737f4d8"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def lines(path):
    return [json.loads(s) for s in Path(path).read_text(encoding="utf-8-sig").splitlines() if s.strip()]


def sha(value):
    return hashlib.sha256(value).hexdigest()


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def candidate(pair_id, left, right, stratum, role="evaluation"):
    return dict(pair_id=pair_id, left=left, right=right, sampling_stratum=stratum,
                split="evaluation", evaluation_role=role, label=None,
                annotation_origin="unlabelled", annotator=None, annotated_at=None,
                evidence=None, human_review_confirmed=False,
                review_status="ai_reviewed_pending_human")


def biography_sample(existing, limit=80):
    """First 80 same-name pairs with two large, documented lifetime contrasts."""
    groups, rows = defaultdict(list), []
    used = {tuple(sorted((r['left'].get('external_id', ''), r['right'].get('external_id', '')))) for r in existing}
    with gzip.open(DATA / "name.basics.tsv.gz", "rt", encoding="utf-8") as stream:
        header = next(stream).rstrip("\n").split("\t")
        for number, raw in enumerate(stream, 1):
            values = raw.rstrip("\n").split("\t")
            record = dict(zip(header, values))
            if not record['birthYear'].isdigit() or not record['deathYear'].isdigit():
                continue
            ev = dict(record, raw_tsv=raw.rstrip("\n"), record_number=number,
                      raw_record_sha256=sha(raw.rstrip("\n").encode()),
                      source_url=NAME_URL, source_file_sha256=NAME_SHA)
            for old in groups[record['primaryName'].casefold()]:
                ids = tuple(sorted((old['nconst'], record['nconst'])))
                titles = lambda x: set(x['knownForTitles'].split(',')) - {'\\N'}
                if (ids in used or abs(int(old['birthYear']) - int(ev['birthYear'])) < 15
                        or abs(int(old['deathYear']) - int(ev['deathYear'])) < 10
                        or titles(old) & titles(ev)):
                    continue
                side = lambda x: dict(name=x['primaryName'], external_id=x['nconst'], source_evidence=x)
                rows.append(candidate('person_bio_' + sha('|'.join(ids).encode())[:20],
                                      side(old), side(ev), 'same_name_lifetime_contrast'))
                used.add(ids)
                break
            groups[record['primaryName'].casefold()].append(ev)
            if len(rows) == limit:
                break
    if len(rows) != limit:
        raise ValueError('Not enough biography contrasts; do not silently weaken sampling criteria')
    return rows, dict(records_scanned=number, pairs=len(rows), method=(
        'File-order convenience sample: exact case-insensitive name; both birth and death years known; '
        'birth difference >=15 years and death difference >=10 years; no shared knownForTitles; '
        'deduplicate unordered external IDs; stop after 80. Not a random or performance-selected sample.'))


def evidence_locator(side):
    ev = side.get('source_evidence') or {}
    return dict(name=side.get('name') or side.get('title'),
                identifier=side.get('external_id') or side.get('imdb_id') or side.get('product_id'),
                source_url=ev.get('source_url'), record_number=ev.get('record_number'),
                source_file_sha256=ev.get('source_file_sha256'), raw_record_sha256=ev.get('raw_record_sha256'))


def validate_tsv(evidence):
    if evidence.get('raw_tsv'):
        # Older queues hashed the physical LF; newer snapshots hash the row
        # content. Preserve both established conventions without changing input.
        if evidence.get('raw_record_sha256') not in {
                sha((evidence['raw_tsv'] + suffix).encode()) for suffix in ('', '\n')}:
            raise ValueError('Frozen TSV evidence hash mismatch')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    stamped = datetime.now(timezone.utc).isoformat()
    queues, inputs = {}, {}
    for kind in ('movie', 'person'):
        files = [ROOT / f'reports/real_evidence/{kind}_evaluation_queue.jsonl',
                 ROOT / f'evaluation/hard_cases/{kind}_hard_cases.jsonl']
        queues[kind] = [r for p in files for r in lines(p)]
        inputs.update({str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in files})
    originals = {kind: len(rows) for kind, rows in queues.items()}
    extra, sample = biography_sample(queues['person'])
    queues['person'] += extra
    explicit = read(ROOT / 'reports/real_evidence/explicit_product_work_links.json')
    products = {p['product_id']: p for p in explicit['validated_movies']}
    real = read(ROOT / 'reports/real_evidence/agent_verified_examples.json')
    catalog = read(ROOT / 'reports/catalog_evidence/agent_verified_examples.json')
    for relative in ('reports/real_evidence/explicit_product_work_links.json',
                     'reports/real_evidence/agent_verified_examples.json',
                     'reports/catalog_evidence/agent_verified_examples.json'):
        inputs[relative] = sha((ROOT / relative).read_bytes())
    # Re-read actual frozen product records. AI explanations use source text,
    # not the old stratum or the matcher decision as their ground truth.
    wanted = {r[s]['product_id'] for rows in queues.values() for r in rows for s in ('left', 'right') if r[s].get('product_id')}
    wanted.update(item['product_id'] for item in real['person_alias_merge_pairs'])
    for source in (real, catalog):
        wanted.update(pair[s]['product_id'] for pair in source.get('movie_cross_version_same_work', []) for s in ('left', 'right'))
    raw_products = {}
    with gzip.open(DATA / 'meta_Movies_and_TV.json.gz', 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            product = json.loads(raw)
            if product.get('asin') in wanted:
                raw_products[product['asin']] = (number, product, sha(raw.rstrip(b'\r\n')))
                if len(raw_products) == len(wanted):
                    break
    if wanted - raw_products.keys():
        raise ValueError('Missing original product records: ' + str(sorted(wanted - raw_products.keys())))
    for asin, (_, _, digest) in raw_products.items():
        (OUT / f'{asin}.source.json').write_text(dump(raw_products[asin][1]) + '\n', encoding='utf-8')
    # Same series ID on two box sets is not evidence of one movie.
    series = None
    with gzip.open(DATA / 'title.basics.tsv.gz', 'rt', encoding='utf-8') as stream:
        header = next(stream).rstrip('\n').split('\t')
        for number, raw in enumerate(stream, 1):
            if raw.startswith('tt0094517\t'):
                series = dict(zip(header, raw.rstrip('\n').split('\t')))
                series.update(record_number=number, raw_tsv=raw.rstrip('\n'),
                              source_url='https://datasets.imdbws.com/title.basics.tsv.gz',
                              raw_record_sha256=sha(raw.rstrip('\n').encode()))
                break
    if not series or series['titleType'] != 'tvSeries':
        raise ValueError('Missing series type evidence')
    (OUT / 'series_type_evidence.json').write_text(dump(series) + '\n', encoding='utf-8')

    # Reused demonstration examples are reviewed too, but are explicitly excluded
    # from acceptance metrics. There is no claim that they are a held-out set.
    seen_products = set()
    for source in (real, catalog):
        for pair in source.get('movie_cross_version_same_work', []):
            ids = tuple(sorted((pair['left']['product_id'], pair['right']['product_id'])))
            if ids in seen_products:
                continue
            seen_products.add(ids)
            sides = []
            for s in ('left', 'right'):
                value = pair[s]
                sides.append(dict(title=value['product_title'], product_id=value['product_id'],
                                  imdb_id=value['imdb_id'], source_evidence=value))
            row = candidate('movie_example_' + sha('|'.join(ids).encode())[:20], *sides,
                            'verified_cross_version_example', role='development_example')
            row['example_evidence'] = pair
            queues['movie'].append(row)
    for item in real['person_alias_merge_pairs']:
        left = dict(name=item['source_name'], product_id=item['product_id'],
                    source_evidence=item['ucsd_evidence'])
        person = item['imdb_person_evidence']
        right = dict(name=person['primaryName'], external_id=person['nconst'], source_evidence=person)
        row = candidate('person_alias_' + sha(dump([item['product_id'], item['source_name'], item['external_id']]).encode())[:20],
                        left, right, 'verified_alias_example', role='development_example')
        row['example_evidence'] = item
        queues['person'].append(row)

    def review(row, kind):
        a, b = row['left'], row['right']
        x, y = a.get('source_evidence', {}), b.get('source_evidence', {})
        for ev in (x, y):
            validate_tsv(ev)
        label, confidence, basis, reason = None, 'insufficient', 'insufficient_evidence', ''
        proof = {}
        if kind == 'movie':
            pid = a.get('product_id')
            matched = products.get(pid)
            if row['sampling_stratum'] == 'verified_cross_version_example':
                pair = row['example_evidence']
                for side in (a, b):
                    value = side['source_evidence']
                    original = raw_products[side['product_id']][1]
                    if (original.get('title') or '').strip() != side['title'].strip():
                        raise ValueError('Example title differs from original product record')
                    if value.get('support'):
                        credits = value['support'].get('actors', []) + value['support'].get('directors', [])
                        if not credits:
                            raise ValueError('Catalog example lacks independent person credit')
                        for item in credits:
                            validate_tsv(item['credit'])
                            if item['credit']['tconst'] != side['imdb_id']:
                                raise ValueError('Catalog role belongs to another work')
                label, confidence, basis = True, 'high', 'work_identity_with_separate_editions'
                reason = (f"两个商品 {a['product_id']}、{b['product_id']} 指向电影 {a['imdb_id']}，"
                          '保留的商品标题、同片演职员证据和版本字段支持同一作品；版本信息须分别保留。'
                          f"版本差异：{dump(pair.get('edition_differences', {'source': '商品 Format / Language / Region 字段'}))}。"
                          '这是已用于开发说明的实例，不参加独立评价指标。')
            elif row['sampling_stratum'] == 'collection_multi_work_package':
                label, confidence, basis = False, 'high', 'package_contains_multiple_works'
                reason = (f"商品标题明确列出多部片名：{a['title']}。右侧仅为 {b['title']} ({b['release_year']})；"
                          '整套合集与其中一部作品是包含关系，不能作为作品身份合并。')
            elif pid == 'B004ZKKL5A':
                basis = 'out_of_movie_scope_series_box_sets'
                reason = ('两套商品分别为 Vol. XXI 与 XXVII；共用的 tt0094517 在原始 title.basics 中为 '
                          'tvSeries。不能沿用旧“同片多版本”的建议。本电影评价项暂不判定；需改为剧集/分卷范围审核。')
                proof['work_type_record'] = series
            elif matched and (b.get('imdb_id') == matched['imdb_id'] or b.get('product_id') in products
                              and products[b['product_id']]['imdb_id'] == matched['imdb_id']):
                label, confidence, basis = True, 'high', 'explicit_product_work_link_and_movie_type'
                reason = (f"商品 {pid} 原始记录第 {matched['record_number']} 行的详情链接明确指向 "
                          f"{matched['imdb_id']}，同一 HTML 范围的 ASIN 对应商品；title.basics 确认类型为 movie。"
                          '商品载体、标题缩略或发行版本差异不改变作品身份。')
                proof['verified_product_link'] = matched
            elif a.get('imdb_id') and b.get('imdb_id') and a['imdb_id'] != b['imdb_id']:
                delta = abs(a['release_year'] - b['release_year'])
                if delta >= 2:
                    label, confidence, basis = False, 'medium', 'distinct_source_works_and_release_years'
                    reason = (f"源记录为 {a['imdb_id']}《{a['title']}》({a['release_year']}) 与 "
                              f"{b['imdb_id']}《{b['title']}》({b['release_year']})，年份相差 {delta} 年。"
                              '在当前冻结作品资料下应分别保留；同名或翻拍不等于同一作品。人工需排除来源重复/重映记年。')
                else:
                    basis = 'near_release_years_need_more_credits'
                    reason = (f"两个作品编号不同但年份仅差 {delta} 年；冻结记录缺少足够演职员/制作信息以排除重复或重映记年，暂不定负例。")
        else:
            if row['sampling_stratum'] == 'verified_alias_example':
                item = row['example_evidence']
                credit = item['imdb_principal_evidence']
                if credit['nconst'] != b['external_id'] or credit['tconst'] != item['imdb_id'] or credit['category'] not in ('actor', 'actress'):
                    raise ValueError('Alias evidence identity/credit mismatch')
                validate_tsv(credit)
                source_text = dump(raw_products[item['product_id']][1])
                if item['source_name'] not in source_text or item['imdb_id'] not in source_text:
                    raise ValueError('Alias name/work not present in original product record')
                label, confidence, basis = True, 'medium', 'alias_in_same_work_actor_credit'
                reason = (f"商品 {item['product_id']} 的演员名为 {a['name']}，同片 {item['imdb_id']} 的 "
                          f"title.principals 第 {credit['record_number']} 行将演员关联到 {b['external_id']}（{b['name']}）。"
                          '结合姓名变体与同片角色建议同一人；不是仅凭拼写相近。该开发实例单独审核，不参加独立指标。')
            elif a.get('product_id') and a.get('external_id') == b.get('external_id'):
                product = products.get(a['product_id'], {})
                alignment = next((z for z in product.get('verified_director_alignments', [])
                                  if z['external_id'] == b['external_id'] and z['source_name'] == a['name']), None)
                if alignment:
                    label, confidence, basis = True, 'high', 'source_director_and_work_crew_identity'
                    reason = (f"商品 {a['product_id']} 的导演署名 {a['name']}，通过作品 {alignment['imdb_id']} 的 "
                              f"title.crew 导演关系对应 {b['external_id']}（{b['name']}）。"
                              '已核对同片导演关系；knownForTitles 不含该片并不否定该关系。')
                    proof['director_alignment'] = alignment
            else:
                born = [x.get('birthYear', ''), y.get('birthYear', '')]
                died = [x.get('deathYear', ''), y.get('deathYear', '')]
                known = lambda ev: set(ev.get('knownForTitles', '').split(',')) - {'', '\\N'}
                shared = sorted(known(x) & known(y))
                if all(v.isdigit() for v in born) and abs(int(born[0]) - int(born[1])) >= 10:
                    label, confidence, basis = False, 'medium', 'conflicting_biographies_not_just_distinct_ids'
                    reason = (f"{a['name']} / {b['name']} 的人物编号为 {a.get('external_id')} / {b.get('external_id')}；"
                              f"生年为 {born[0]} / {born[1]}，卒年为 {died[0]} / {died[1]}，"
                              f"职业为 {x.get('primaryProfession')} / {y.get('primaryProfession')}。"
                              '生平差异支持两人，建议不合并；仍需人工核对源资料是否误记。')
                else:
                    basis = 'identity_evidence_insufficient_for_distinct_person_ids'
                    reason = (f"姓名为 {a['name']} / {b['name']}，编号 {a.get('external_id')} / {b.get('external_id')}；"
                              f"生年 {born[0] or '未提供'} / {born[1] or '未提供'}，共有代表作 {shared or '未记录'}。"
                              '姓名相同、不同编号、职业不同或代表作不重合均不足以单独排除同一人/上游重复；暂不猜测标签。')
        if not reason:
            reason = '当前冻结材料不足以形成可靠身份判断；需补充可定位的身份或作品证据。'
        proof['left_locator'], proof['right_locator'] = evidence_locator(a), evidence_locator(b)
        for side in (a, b):
            pid = side.get('product_id')
            if pid in raw_products:
                number, raw, digest = raw_products[pid]
                proof.setdefault('reread_product_records', []).append(dict(product_id=pid, record_number=number,
                    raw_record_sha256=digest, title=raw.get('title'), brand=raw.get('brand'),
                    local_snapshot=f'evaluation/ai_review/{pid}.source.json'))
        return dict(reviewer='Codex (AI)', reviewed_at=stamped,
                    method='ai_evidence_review_with_reproducible_checks', proposed_label=label,
                    confidence=confidence, basis=basis, reason=reason, evidence=proof,
                    human_reviewed=False, blind_review=False,
                    human_next_step='逐对检查原始记录；确认或修改结论；存疑项保留未确认。')

    summary = dict(generated_at=stamped, workflow='AI evidence review -> human evidence approval',
                   ai_tool='Codex', human_labels_written=0, acceptance_metrics=None,
                   scope='AI pre-review only; not independent human labels or population accuracy. No matcher used to choose AI verdicts.',
                   additional_person_sample=sample, input_sha256=inputs, entities={})
    summary['reread_product_records'] = len(raw_products)
    summary['frozen_source_manifests'] = 'reports/real_evidence/source_manifests.json'
    summary['matching_code_sha256'] = sha((ROOT / 'amazon_etl/entities.py').read_bytes())
    summary['held_out_status'] = 'New biography sample not used for rule development; prior queues held-out independence not certified; development examples excluded.'
    for kind, rows in queues.items():
        if len({r['pair_id'] for r in rows}) != len(rows):
            raise ValueError('Duplicate candidate id')
        for row in rows:
            row.update(annotation_origin='unlabelled', label=None, annotator=None, annotated_at=None,
                       evidence=None, human_review_confirmed=False, review_status='ai_reviewed_pending_human')
            if kind == 'movie' and row.get('sampling_stratum') == 'carrier_suffix_title_defect':
                # These two ASIN/work identities already occur in the original
                # 100. Different field payloads do not make independent pairs.
                row['evaluation_role'] = 'development_example'
                row['evaluation_exclusion_reason'] = 'Same ASIN/work identity as an original evaluation pair; title-defect illustration only.'
            row['ai_review'] = review(row, kind)
        path = OUT / f'{kind}_pairs.ai_reviewed.jsonl'
        path.write_text(''.join(dump(r) + '\n' for r in rows), encoding='utf-8')
        eligible = [r for r in rows if r.get('evaluation_role') != 'development_example']
        counts = Counter(str(r['ai_review']['proposed_label']) for r in eligible)
        summary['entities'][kind] = dict(total_pairs=len(rows), original_pairs=originals[kind],
            evaluation_candidates=len(eligible), example_only=len(rows)-len(eligible),
            ai_positive=counts['True'], ai_negative=counts['False'], ai_uncertain=counts['None'],
            human_reviewed=0, file=str(path.relative_to(ROOT)), sha256=sha(path.read_bytes()))
    summary['priority_findings'] = [
        '共用 tt0094517 的 MST3K 分卷是电视剧合集，旧同片多版本建议不成立；保持待确认。',
        '原人物同名负例层大多数缺少排除同一人的证据，改为存疑；新增80对生平对照候选供人工审核。',
        '跨版本36对和人物别名11组为已有开发实例；2对标题缺陷重复身份另列审核，均排除独立评价指标。',
        '少数同名电影年份仅差1年，需补充演职员资料排除重复/重映记年。',
    ]
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary['entities'], ensure_ascii=True, indent=2))


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    main()
