"""Read delivery facts from recorded reports, never from a live database.

Missing evidence stays missing. This module deliberately has no database writes
and never interprets a successful source census as a completed warehouse release.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNKNOWN = "尚无本轮报告"


def report(relative):
    path = ROOT / relative
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {"report_error": f"{relative}: {type(exc).__name__}"}
    return data


def number(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    return UNKNOWN if value is None else str(value)


def status(value):
    return "通过" if value is True else "未通过" if value is False else UNKNOWN


def evidence():
    names = {
        "quality": "reports/production/quality.json",
        "coverage": "reports/production/coverage.json",
        "audit": "reports/production/source_audit.json",
        "metadata": "reports/production/metadata_import.json",
        "integration": "reports/production/real_integration.json",
        "release": "reports/production/release.json",
        "handoff": "reports/production/data_handoff.json",
        "idempotence": "reports/production/idempotence.json",
        "verification": "reports/production/verification.json",
        "queries": "reports/production/queries.json",
        "raw_roundtrip": "reports/production/raw_roundtrip.json",
        "entity_audit": "reports/production/entity_audit.json",
        "membership": "reports/production/real_evidence_membership.json",
        "pilot": "reports/pilot/benchmark.json",
        "crawl": "reports/pilot/crawl.json",
        "examples": "reports/real_evidence/summary.json",
        "example_details": "reports/real_evidence/agent_verified_examples.json",
        "catalog": "reports/catalog_evidence/summary.json",
        "catalog_examples": "reports/catalog_evidence/agent_verified_examples.json",
        "production_examples": "reports/production/example_verification.json",
        "entity_acceptance": "reports/real_evidence/entity_acceptance.V1.2.0.json",
        "pdi": "pdi/manifest.json",
        "pdi_runtime": "reports/pdi/runtime_validation.json",
        "pdi_installation": "reports/pdi/installation_provenance.json",
        "source_manifests": "reports/real_evidence/source_manifests.json",
        "review": "reports/review/assignment_review.json",
        "validation": "reports/review/current_validation.json",
        "metadata_batches": "reports/production/metadata_integration.json",
    }
    result = {key: report(path) for key, path in names.items()}
    result["report_paths"] = names
    return result


def production_summary(facts):
    quality, audit = facts["quality"], facts["audit"]
    counts = quality.get("counts", {})
    source_counts = audit.get("counts", {})
    source = (
        f"源文件独立盘点记录 {number(source_counts.get('reviews'))} 条评论、"
        f"{number(source_counts.get('products'))} 个 ASIN、"
        f"{number(source_counts.get('users'))} 个用户；"
        f"源文件认证状态为{status(audit.get('certification_ready'))}。"
    )
    if not quality:
        return source + "生产数据库尚无最终质量报告，因此当前不能认定已完成入库或批准数据发布。"
    result = (
        f"生产数据库记录 {number(counts.get('reviews'))} 条有效评论、"
        f"{number(counts.get('quarantine'))} 条隔离记录、"
        f"{number(counts.get('products'))} 个商品和 {number(counts.get('users'))} 个用户。"
        f"原始评论发布门槛{status(quality.get('raw_review_release_ready'))}。"
    )
    release = facts["release"]
    if release.get("sha256") and release.get("database"):
        result += "发布清单已记录数据库副本、文件大小和 SHA256；交接范围以该清单的 scope 为准。"
    else:
        result += "尚无发布清单证据，不能把质量检查结果直接写成已交接的只读发布版本。"
    if facts.get('handoff', {}).get('passed'):
        result += "依据作业允许的大文件交接方式，已另行生成保存位置、实际数据库与源文件SHA256、字节数和恢复命令；该清单绑定当前文件，不是不可变副本。"
    return source + result


def production_rows(facts):
    quality, audit = facts["quality"], facts["audit"]
    counts, source_counts = quality.get("counts", {}), audit.get("counts", {})
    rows = [
        ("源评论数", number(source_counts.get("reviews")), "source_audit.json 独立读取源文件"),
        ("源产品数", number(source_counts.get("products")), "源 ASIN 去重计数"),
        ("源用户数", number(source_counts.get("users")), "源用户 ID 去重计数"),
        ("源异常块", number(audit.get("malformed_blocks")), "包含多行显示名与不透明用户 ID 的合法规则"),
        ("源压缩 CRC", status(audit.get("gzip_crc_verified")), "读取到 gzip EOF 后验证"),
        ("有效评论入库", number(counts.get("reviews")), "生产 quality.json 的 review 行数"),
        ("异常隔离", number(counts.get("quarantine")), "保留源字节、偏移和失败原因"),
        ("精确重复", number(quality.get("duplicate_reviews")), "仅相同商品的八个原始字段完全一致"),
        ("评论映射", number(counts.get("review_mapping")), "每条有效原始评论应有一条映射"),
        ("原始评论发布门槛", status(quality.get("raw_review_release_ready")), "数量、约束、独立源审计联合判定"),
    ]
    checks = quality.get("checks", [])
    if checks:
        rows.append(("数据库检查", f"{sum(x.get('passed') is True for x in checks)} / {len(checks)} 通过", "每项检查的具体结果保存在生产质量报告"))
    return rows


def coverage_rows(facts):
    report = facts.get('coverage', {})
    if not report:
        return [('覆盖率', UNKNOWN, '需执行 build_coverage_report.py')]
    rate = report.get('product_identification_rate')
    rows = [('全部商品作品识别率', f"{report['products_with_confirmed_work']:,} / {report['products']:,}",
             f"{rate:.4%}；已确认当前映射" if rate is not None else '分母为零，比例未定义')]
    for field, values in report['fields'].items():
        rate = values['coverage_rate']
        rows.append((field, f"{values['nonmissing']} / {values['denominator']}" +
                     (f"（{rate:.1%}）" if rate is not None else '（分母为零）'),
                     f"有来源 {values['source_backed']}；推断 {values['inferred']}；缺失 {values['missing']}；无血缘 {values['untraced']}"))
    return rows


def entity_summary(facts):
    isolated = facts["entity_acceptance"]
    counts = isolated.get("counts", {})
    if not isolated:
        return "独立真实来源实体验收尚无本轮报告。"
    return (
        f"隔离实体验收{status(isolated.get('passed'))}："
        f"{number(isolated.get('input_rows'))} 条真实来源输入，"
        f"{number(counts.get('product'))} 个商品、{number(counts.get('movie'))} 部作品、"
        f"{number(counts.get('person'))} 个人物；其中 "
        f"{number(counts.get('persons_with_external_id'))} 个人物有外部 ID，"
        f"{number(counts.get('unresolved_persons'))} 个人物仍按来源隔离待消歧。"
        "该检查在独立实体库中执行，不能作为生产库行数或总体匹配准确率。"
    )


def cross_asin_example(facts):
    pairs = facts["example_details"].get("movie_cross_version_same_work", [])
    if not pairs:
        return "尚无可定位的跨 ASIN 同作品实例。"
    pair = pairs[0]
    left, right = pair.get("left", {}), pair.get("right", {})
    work = left.get("imdb_work_evidence", {})
    return (
        f"真实来源示例：ASIN {left.get('product_id', UNKNOWN)} 与 {right.get('product_id', UNKNOWN)} "
        f"均有显式链接指向 IMDb {left.get('imdb_id', UNKNOWN)}，作品为 "
        f"{work.get('primaryTitle', UNKNOWN)}（{work.get('startYear', UNKNOWN)}）。"
        "商品的格式、语言和 DVD 发售日期仍保留为版本证据，作品只有年份时不制造上映日。"
        "证据来自 UCSD 内嵌原始 HTML 和 IMDb 数据行，各有文件哈希、记录号与字段定位；"
        "该实例经程序核验，只用于解释合并规则，不进入独立人工评价指标。"
    )


def processing_rows(facts):
    """Keep production processing, the live pilot and isolated checks distinct."""
    rows = []
    quality = facts["quality"]
    entity = quality.get("entity", {})
    for name, label in (("movie", "生产作品"), ("person", "生产人物"),
                        ("source_record", "生产来源记录"), ("field_assertion", "生产字段断言")):
        rows.append((label, number(entity.get(name)), "production/quality.json，含历史行；当前有效关系另查视图"))
    for key, label in (("crawl_status", "生产采集状态"), ("classification", "生产内容分类")):
        values = quality.get(key, {})
        rows.append((label, "；".join(f"{k}={number(v)}" for k, v in values.items()) or UNKNOWN,
                     "逐商品互斥计数；离线元数据导入不改记为实时采集成功"))
    metadata = facts["metadata"]
    values = metadata.get("result", metadata)
    rows.append(("生产辅助元数据", "；".join(f"{k}={number(values[k])}" for k in
                 ("read_count", "matched_count", "unmatched_count", "invalid_count") if k in values) or UNKNOWN,
                 "production/metadata_import.json，仅匹配已有 ASIN"))
    integration = facts["integration"]
    values = integration.get("result", integration)
    rows.append(("真实证据生产集成", "；".join(f"{k}={number(values[k])}" for k in
                 ("status", "inserted_count", "updated_count", "quarantined_count", "merged_count") if k in values) or UNKNOWN,
                 "production/real_integration.json，独立实体库统计不可代入"))
    return rows


def verification_rows(facts):
    roundtrip, queries, release = facts["raw_roundtrip"], facts["queries"], facts["release"]
    membership = facts["membership"]
    rows = [
        ("原始字节回读抽查", status(roundtrip.get("passed")),
         f"{number(roundtrip.get('sample_count'))} 条固定随机记录及首尾记录；八字段、稳定 ID、字节与行定位"),
        ("生产结构实体验收", status(facts["entity_audit"].get("passed")), "字段血缘及当前选择；不批准总体实体准确率"),
        ("生产重跑幂等", status(facts["idempotence"].get("passed")), "原始评论、真实来源实体及网页证据均检查零新增变更"),
        ("七条 SQL 查询", status(queries.get("passed")),
         f"实际执行 {number(len(queries['queries']) if 'queries' in queries else None)} 条；返回行摘要与哈希见 queries.json"),
        ("综合生产验证", status(facts["verification"].get("passed")), "源完整性、质量、结构与查询联合验收"),
        ("只读发布数据库", number(release.get("database")),
         f"{number(release.get('bytes'))} 字节；发布版本 {number(release.get('version'))}"),
    ]
    if membership:
        rows.append(("真实实体证据入仓范围", f"{number(membership.get('accepted_products'))} 个已有商品",
                     f"接受 {number(membership.get('accepted_rows'))} 条；排除 {number(len(membership.get('excluded_products', [])))} 个不在评论清单中的商品"))
    examples = facts.get('production_examples', {})
    if examples:
        rows.append(('生产实例关联核对', status(examples.get('passed')),
                     f"{number(examples.get('cross_version_pairs'))} 对跨版本、{number(examples.get('cross_version_distinct_works'))} 部不同作品；{number(examples.get('aliases_in_inventory'))} 组库存内别名；程序核验非人工评价"))
    if release.get("sha256"):
        rows.append(("发布数据库 SHA256", release["sha256"], "下游使用前与发布清单逐字核对"))
    handoff = facts.get('handoff', {})
    if handoff.get('passed'):
        rows.append(('大文件位置与校验交接', '通过', 'data_handoff.json：路径、字节数、源与数据库SHA256及恢复方法；非不可变副本'))
        rows.append(('当前数据库 SHA256', handoff['database']['sha256'], '若数据库后续变化须重新验证和生成清单'))
    validation = facts.get('validation', {})
    tests = validation.get('pytest', {})
    if tests:
        rows.append(('自动回归测试', f"{number(tests.get('tests'))} 项测试、{number(tests.get('subtests'))} 项子测试；{status(tests.get('passed'))}", '软件行为与错误注入验证，不能替代独立人工标签'))
    browser = validation.get('annotation_browser', {})
    if browser:
        rows.append(('人工标注页面验证', status(browser.get('passed')), '导出显式复核、未复核保持空值、拒绝旧自动标签；测试不写入项目真值'))
    return rows


def pdi_counts(facts):
    manifest = facts["pdi"]
    return f"{len(manifest.get('jobs', {}))} 个作业和 {len(manifest.get('transformations', {}))} 个转换"


def human_rows(facts):
    sample = facts["examples"]
    queues = facts.get("review", {}).get("candidate_queues", {})
    pairs = {tuple(sorted((p['left']['product_id'], p['right']['product_id'])))
             for key in ('example_details', 'catalog_examples')
             for p in facts.get(key, {}).get('movie_cross_version_same_work', [])}
    pairs.update(tuple(sorted((p['left']['product_id'], p['right']['product_id'])))
                 for p in facts.get('catalog_examples', {}).get('movie_cross_asin_same_work', []))
    return [
        ("电影候选对", number(queues.get("movie", {}).get("pairs", sample.get("movie_evaluation_queue"))), "候选队列不等于人工真值"),
        ("人物候选对", number(queues.get("person", {}).get("pairs", sample.get("person_evaluation_queue"))), "按证据核对身份并填写真值"),
        ("通过显式人工复核格式的标签", number(sum(q.get("human_labelled", 0) for q in queues.values()) if queues else None), "旧脚本自动标为human的记录须逐对复核；格式不能自动证明独立性"),
        ("跨 ASIN 同作品实例", number(len(pairs)), "含显式链接与片名加同片人物联合验证；按商品对去重"),
        ("有版本差异证据的目录实例", number(facts.get('catalog', {}).get('cross_version_pairs')), "两边均有来源字段，且格式、语言、发售等至少一项不同"),
        ("跨来源作品实例", number(sample.get("cross_source_movie_examples")), "解释规则证据，不进入人工评价指标"),
        ("人物真实姓名变体实例", number(sample.get('person_alias_alignments')), "同片 actor/actress 角色、唯一 nm ID 与保守姓名变体规则联合验证"),
        ("其中评论库存内的姓名变体", number(len(alias_rows(facts))), "按生产入仓 ASIN 范围过滤；库存外实例不增加生产商品数"),
        ("作品不合并实例", number(sample.get("movie_nonmerge_examples")), "真实来源的身份冲突案例"),
        ("人物不合并候选实例", number(sample.get("person_nonmerge_examples")), "不同上游人物记录须人工复核；不同编号不能单独证明现实中是不同人"),
    ]


def catalogue_summary(facts):
    sample, coverage = facts.get('catalog', {}), facts.get('coverage', {})
    rate = coverage.get('product_identification_rate')
    coverage_text = f"（{rate:.4%}，约为原先 23 个商品覆盖率的 {coverage['products_with_confirmed_work']/23:.1f} 倍）" if rate is not None else ''
    return (f"目录联合证据新增通道识别 {number(sample.get('accepted_products'))} 个已有商品，"
            f"对应 {number(sample.get('accepted_works'))} 部作品。全部商品当前确认映射 "
            f"{number(coverage.get('products_with_confirmed_work'))} / {number(coverage.get('products'))}{coverage_text}；"
            "该比例衡量覆盖范围，不是匹配准确率。作业没有指定识别率数值门槛；原先 0.0091% 仅覆盖极少商品，不足以支持广泛作品分析。"
            "新通道要求精确单片标题、IMDb 同片人员全名和具体角色、竞争作品排歧及历史年份约束。brand 单独不解释为演员，"
            "只在 IMDb 独立证实同片演员身份时参与判断。演员只存为 cast，不冒充主演。年份不晚于首次评论只是排除未来作品的约束，不把评论日期写成上映日期。"
            "全部原始大文件和生产库已在 D 盘；没有内存不足造成全量评论失败的证据，迁移代码目录不能改善身份来源的缺失。")


def alias_rows(facts):
    excluded = set(facts.get('membership', {}).get('excluded_products', []))
    return [(p['source_name'], p['canonical_name'], p['external_id'], p['product_id'])
            for p in facts.get('example_details', {}).get('person_alias_merge_pairs', [])
            if p.get('product_id') not in excluded]


def version_example_rows(facts):
    pairs = facts.get('catalog_examples', {}).get('movie_cross_version_same_work', [])
    rows, seen = [], set()
    for pair in pairs:
        left,right = pair['left'],pair['right']
        if left['imdb_id'] in seen:
            continue
        seen.add(left['imdb_id'])
        basis = pair.get('edition_difference_basis', pair['edition_differences'])
        display = lambda value: ', '.join(value) if isinstance(value, list) else str(value)
        differences = '; '.join(f"{k}: {display(a)} → {display(b)}" for k,(a,b) in basis.items())
        rows.append((left['imdb_work_evidence']['primaryTitle']+'\n'+left['imdb_id'],left['product_id']+' / '+right['product_id'],differences,
                     f"UCSD 行 {left['record_number']} / {right['record_number']}"))
        if len(rows) >= 5:
            break
    return rows


def pdi_summary(facts):
    manifest = facts["pdi"]
    verified = manifest.get("pdi_runtime_verified", manifest.get("engine_execution_verified", manifest.get("runtime_verified")))
    # A static artifact pass is intentionally never treated as an engine run.
    if verified is True:
        runtime = facts["pdi_runtime"]
        checks = runtime.get("checks", [])
        return (
            f"PDI {runtime.get('pdi_version', manifest.get('runtime_pdi_version', UNKNOWN))} "
            f"Pan/Kitchen 在隔离合成样本上完成 {len(checks)} 项运行检查，"
            f"{sum(item.get('passed') is True for item in checks)} 项符合预期，"
            "包括成功路径、缺失 Python 错误传播、部分源拒绝和失败后停止。"
            "未通过 PDI 执行全量生产流水线，未运行 Spoon 图形界面验收，也未在此次 PDI 验证中发起网页采集；"
            "真实全量入仓证据由生产 Python CLI 日志和报告单独提供。"
        )
    return "PDI 作业和转换已提供 XML 工件及静态校验；当前清单尚无 Kitchen 或 Pan 实际执行通过的证据。"


def pdi_status(facts):
    manifest = facts["pdi"]
    verified = manifest.get("pdi_runtime_verified", manifest.get("engine_execution_verified", manifest.get("runtime_verified")))
    return "隔离样本 Pan/Kitchen 已验证；非全量 PDI 执行" if verified is True else "仅静态工件已验证；引擎运行待验收"
