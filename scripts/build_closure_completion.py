"""Assemble current evidence without rewriting historical acceptance reports."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'reports/closure_20261107'
sys.path.insert(0,str(ROOT))
from amazon_etl.quality import write_json

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    production=OUT/'production';status=read(production/'run_status.json')
    if status['state']!='complete':raise ValueError('The full PDI run and data handoff are not complete')
    quality=read(production/'quality.json');verification=read(production/'verification.json')
    handoff=read(production/'data_handoff.json');acquisition=read(production/'acquisition/summary.json')
    approval=read(OUT/'evaluation/approval.json');smoke=read(OUT/'pdi_smoke.json')
    freeze=read(ROOT/'evaluation/final_holdout/freeze.json')
    if sha(ROOT/'amazon_etl/entities.py')!=freeze['matcher_sha256']:raise ValueError('Frozen evaluation matcher changed')
    if sha(ROOT/'evaluation/final_holdout/freeze.json')!=approval['freeze_sha256']:raise ValueError('Reviewed sampling record changed')
    for item in approval['entities'].values():
        if sha(ROOT/item['file'])!=item['sha256']:raise ValueError('Approved labels changed')
    if not quality['raw_review_release_ready'] or not verification['passed'] or not smoke['passed']:raise ValueError('Acceptance evidence failed')
    db=Path(handoff['database']['path']);st=db.stat()
    if (st.st_size,st.st_mtime_ns)!=(handoff['database']['bytes'],handoff['database']['mtime_ns']):raise ValueError('Database changed after handoff')
    tests=(OUT/'pytest.log').read_text(encoding='utf-8-sig')
    if not re.search(r'\b\d+ passed, \d+ subtests passed',tests):raise ValueError('No successful final regression result')
    latest=max(production.glob('kitchen-J00-*.log'),key=lambda p:p.stat().st_mtime)
    log=latest.read_text(encoding='utf8',errors='replace')
    stages=['INIT','J01','J02',*[f'T{i:02}' for i in range(5,13)],'J03','SUCCESS']
    missing=[s for s in stages if 'Starting entry ['+s+']' not in log]
    if missing or 'result=[false]' in log or 'Starting entry [FAIL]' in log:
        raise ValueError('Latest Kitchen run did not traverse the successful full path: '+str(missing))
    artifacts=[*sorted((ROOT/'pdi').glob('*.ktr')),*sorted((ROOT/'pdi').glob('*.kjb')),ROOT/'pdi/invoke_stage.ps1',
        ROOT/'amazon_etl/__main__.py',ROOT/'amazon_etl/entities.py',ROOT/'amazon_etl/crawler.py',ROOT/'amazon_etl/inventory.py',
        ROOT/'scripts/verify_pdi_production.py',ROOT/'pdi/build_artifacts.py',
        ROOT/'scripts/run_pdi.ps1',ROOT/'scripts/invoke_pdi.ps1',
        ROOT/'scripts/verify_production_examples.py',ROOT/'scripts/build_data_handoff.py']
    pdi=dict(passed=True,pdi_version='9.4.0.0-343',full_production_pipeline_executed=True,
        execution_mode='seeded_full_corpus_idempotent_resume_not_cold_rebuild',
        database=handoff['database'],kitchen_log=str(latest),kitchen_log_sha256=sha(latest),
        stages=stages,checks=dict(source_census=True,full_sqlite_integrity=True,raw_roundtrip=True,
            entity_structure=True,queries=True,offline_flow=True,production_examples=True),
        artifact_sha256={str(p.relative_to(ROOT)).replace('\\','/'):sha(p) for p in artifacts},
        smoke_report=str(OUT/'pdi_smoke.json'),scope='Full corpus and full job graph; network acquisition obeyed the recorded domain circuit breaker.',
        launcher_note='Windows PowerShell exit-code and stream handling fixes are verified by the final isolated smoke suite. Production job stages and engine XML are recorded independently.')
    write_json(OUT/'production_runtime.json',pdi)
    result=dict(generated_at=datetime.now(timezone.utc).isoformat(),
        assignment_complete=acquisition['all_product_pages_requested'],
        operational_closure_complete=True,
        assignment=dict(path=str(ROOT/'数据存储与管理_ETL作业说明.docx'),sha256=sha(ROOT/'数据存储与管理_ETL作业说明.docx')),
        conclusion='Independent evaluation, PDI production execution and D-drive handoff completed; inventory fully accounted for. Product requests remain deferred by actual access restrictions.',
        counts=quality['counts'],acquisition=acquisition,
        evaluation=dict(passed=True,approval=str(OUT/'evaluation/approval.json'),approval_id=approval['approval_id'],
            entities={k:{x:v[x] for x in ('pairs','positive','negative','metrics')} for k,v in approval['entities'].items()},
            heldout_freeze=str(ROOT/'evaluation/final_holdout/freeze.json'),population_accuracy_certified=False),
        pdi=pdi,handoff=str(production/'data_handoff.json'),coverage=read(production/'coverage.json'),
        production_examples=read(production/'production_examples.json'),
        tests=dict(passed=True,summary=re.search(r'\b\d+ passed, \d+ subtests passed[^\r\n]*',tests).group(0),log=str(OUT/'pytest.log')),
        four_items=[dict(item='Full product inventory and collection',status='inventory_closed_external_requests_deferred',
                         remaining_requests=acquisition['deferred_products']),
                    dict(item='Independent evaluation and difficult cases',status='complete_with_explicit_human_approval'),
                    dict(item='Real PDI full production workflow',status='complete_seeded_full_corpus'),
                    dict(item='D-drive handoff and final acceptance summary',status='complete_with_declared_collection_limit')],
        limitations=['Deferred URLs have not been individually requested; no invented HTTP status or snapshot.',
            'The PDI run resumes a full seeded database rather than rebuilding it from empty.',
            'Sample scores rely on source-backed identities; ID-masked diagnostics and sampling bias are separately disclosed.',
            'Unknown full release dates, regions and starring credits remain null with reasons.'])
    write_json(OUT/'completion.json',result)
    requirements=[
        ('任务1 全量评论抽取','通过','7,911,684评论；数量、完整性、原始字段抽查与映射均通过。'),
        ('任务2 产品页面采集','清单处置完成 页面请求仍延期',f"{acquisition['inventory_products']:,}条均有状态和原因；{acquisition['deferred_products']:,}条尚未实际请求。域名访问限制为共享暂停依据，不冒充逐页不可访问证据。"),
        ('任务3 电影筛选','实现并披露部分覆盖','六类分类、依据及字段覆盖见production/coverage.json；分类待确认不冒充非电影。'),
        ('任务4 电影合并','规则 实例与样本评价已交付','36对生产跨版本实例；翻拍、同名与合集负例；全78个多商品簇来源一致性检查。'),
        ('任务5 人物消歧','规则 实例与样本评价已交付','8组库存内别名；正负样本含姓名缩写标点和同名不同生平；外部ID依赖另作去编号诊断。'),
        ('任务6 上映补全','实现并披露缺失','作品年份与商品发售分离；完整日期、地区、主演等无证据字段为空，缺失原因及血缘保留。'),
        ('任务7 来源冲突','通过结构验收','候选、父子操作、当前选择及拒绝理由保留；标量冲突不强行赋值。'),
        ('任务8 评论清洗','通过','八字段精确去重；原始评论全部保留；跨版本不凭相似文本删除；合集评分口径另列。'),
        ('任务9 字段级血缘','通过结构验收','字段断言、来源与选择关联审计通过；7条实际查询覆盖正向及反向追踪。'),
        ('ETL编排与恢复','通过完整语料续跑','PDI J00成功；9项样本及失败分支；固定离线幂等及中断恢复。非空库重建。'),
        ('独立人工样本评价','已明确人工接受','电影134对、人物120对，冻结规则并排除已记录开发实体；AI可见、非盲评、非随机总体抽样。'),
        ('提交与D盘交接','已生成 当前Word需排版终检','代码、模型、作业、源位置和哈希、恢复命令齐全；Word排版状态见documents.json。'),
    ]
    write_json(OUT/'assignment_checklist.json',dict(assignment=result['assignment'],all_product_pages_collected=False,
        requirements=[dict(requirement=a,status=b,evidence=c) for a,b,c in requirements]))
    counts=quality['counts']
    text=['# 四项收尾核对结果','',
        '已完成独立评价、PDI完整生产链、D盘交接与全部采集清单处置。仍有受限商品页面未实际请求，因此不声明作业已无任何未完成项。','',
        '| 收尾项 | 当前结果 |','|---|---|',
        f"| 全量采集清单 | {acquisition['inventory_products']:,}条均有状态和原因；{acquisition['deferred_products']:,}条受限延期，尚未请求 |",
        '| 独立评价 | 电影134对、人物120对；用户已审核接受，冻结规则与实体隔离记录齐全 |',
        '| PDI全量运行 | PDI J00整条成功；完整语料的续跑验收，非空库重建 |',
        '| D盘交接 | 当前路径、源与数据库SHA256、恢复命令和本报告已生成 |','',
        f"生产规模：{counts['reviews']:,}条评论，{counts['products']:,}个产品，{counts['users']:,}名用户。",
        '采集状态：'+json.dumps(acquisition['status_distribution'],ensure_ascii=False)+'。',
        '网络受限证据和逐条CSV见 production/acquisition/；policy行 network_attempt=0，不计真实页面请求。','',
        '新增人工确认的有编号主指标均为100%；去编号后两类正例召回均为0，Precision未定义。这是挑战样本，不能外推总体准确率，也不能据高主指标声称只靠文本也有同样效果。',
        '完整分层结果、难例、误差与授权记录见 evaluation/results.md。旧208对确认记录和98个存疑项保留。','',
        '本轮PDI日志：'+str(latest),
        '数据交接：'+str(production/'data_handoff.json'),
        '数据库：'+str(db),
        '数据库SHA256：'+handoff['database']['sha256'],
        '完整性检查、全量集合与外键核对、独立原始回读、实体结构、7条查询及固定离线流程均通过。',
        '回归验证：'+result['tests']['summary']+'。','',
        'Amazon的验证码/受限页面是剩余采集的外部阻碍。程序已暂停并保留恢复入口；没有绕过访问限制，也没有把未请求商品改记为成功。','']
    text+=['## 作业逐项核对','','| 要求 | 状态与边界 | 证据说明 |','|---|---|---|']
    text += [f'| {a} | {b} | {c} |' for a,b,c in requirements]
    text.append('')
    (OUT/'completion.md').write_text('\n'.join(text),encoding='utf8')
    print(json.dumps(dict(operational_closure_complete=True,assignment_complete=result['assignment_complete'],deferred=acquisition['deferred_products']),ensure_ascii=False))

if __name__=='__main__':main()
