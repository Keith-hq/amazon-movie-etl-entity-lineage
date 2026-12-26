"""Publish current pointers only after production and document QA succeed."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pdi.build_artifacts import write_manifest,production_evidence,runtime_evidence
from amazon_etl.quality import write_json

def main():
    out=ROOT/'reports/closure_20261107'
    summary=json.loads((out/'completion.json').read_text(encoding='utf8'))
    documents=json.loads((out/'documents.json').read_text(encoding='utf8'))
    if documents.get('visual_qa')!='passed':raise ValueError('Document visual QA is incomplete')
    if not production_evidence() or not runtime_evidence():raise ValueError('Runtime evidence differs from current artifacts')
    for item in documents['outputs']:
        if hashlib.sha256(Path(item['path']).read_bytes()).hexdigest()!=item['sha256']:raise ValueError('Document changed after QA')
    write_manifest()
    readme=ROOT/'README.md';text=readme.read_text(encoding='utf8')
    text=text.replace('docs/项目技术文档_V1.3.0.docx 与 docs/Amazon电影评论ETL项目报告_V1.3.0.docx','docs/项目技术文档_V1.4.0.docx 与 docs/Amazon电影评论ETL项目报告_V1.4.0.docx')
    text=text.replace('新增本轮人工确认来源、样本指标、存疑项和PDI验收边界','新增独立留出评价、PDI生产验收、采集延期证据和D盘交接')
    text=text.replace('本轮样本评价不改写历史生产验收结论，也不替代尚未完成的全量 PDI 实机验收。','历史报告保留原样；本轮PDI完整生产语料续跑的最新证据见reports/closure_20261107/。')
    marker='## 2026年11月07日收尾交付'
    if marker in text:text=text.split(marker)[0].rstrip()+'\n'
    text+='\n'+marker+'\n\n当前验收汇总为 `reports/closure_20261107/completion.md`，实际验收库由 `config/acceptance_20261107.json` 指向。完整7,911,684条评论参与PDI J00幂等续跑及质量验收；本轮并非从空库重建。原始库和旧报告保留为历史基线。\n\n新增电影134对、人物120对均已按用户明确授权代录；抽样前固定规则、实体排除清单、原始AI初评及正式人工确认分别保存。有来源身份编号的主指标均为100%；去编号诊断两类正例召回均为0，不能据此宣称纯文本匹配或总体准确率为100%。见 `evaluation/final_holdout/README.md`。\n\n全253,059条产品清单已有状态和原因；252,947条网络请求仍延期，域名暂停证据不能当作逐条访问过。逐条清单和真实请求日志见 `reports/closure_20261107/production/acquisition/`。数据库、评论源、元数据与IMDb文件的实际哈希和恢复入口见同目录上级 `data_handoff.json`。\n'
    readme.write_text(text,encoding='utf8')
    pdi_note='''# 全量PDI验收结果与分工

PDI是Pentaho Data Integration，Kitchen运行作业、Pan运行转换、Spoon提供图形界面。本轮J00实际编排完整生产语料的源统计、导入续跑、产品清单、受限采集、整合、质量检查和独立回读，成功日志由reports/closure_20261107/production_runtime.json固定。

完整规模为7,911,684条评论、253,059个产品、889,176名用户。本轮在现有完整生产库的隔离副本上幂等续跑，并非从空库重建。完整SQLite检查、外键及集合映射、独立原始字段回读、实体审计、7条生产查询和固定离线恢复测试均通过。另有9项样本与失败分支检查。

当前代码位于D:/数据存储与管理，验收配置为config/acceptance_20261107.json。数据库位置、SHA256、字节数、原始源与辅助源、证据目录及恢复命令见reports/closure_20261107/production/data_handoff.json。任何写库后均须重新验证并刷新交接记录。

你对新增254对和旧208对的人工确认均已记录，无需重复审核。98个旧存疑条目仍为空。PDI运行也不需要你重新安装工具或手工执行命令；课程现场展示若需要Spoon界面，可按已有作业定义打开。

全部商品网页并未完成实采：252,947条请求因连续访问限制而延期。全量PDI验收通过不等于所有网页成功，也不等于总体实体准确率已经认证。商品到作品覆盖率和样本匹配指标分别报告。
'''
    (ROOT/'evaluation/PDI验收说明.md').write_text(pdi_note,encoding='utf8')
    summary.update(final_delivery_complete=True,documents=documents,delivery_at=datetime.now(timezone.utc).isoformat())
    write_json(out/'completion.json',summary)
    checklist=json.loads((out/'assignment_checklist.json').read_text(encoding='utf8'))
    checklist['requirements'][-1]['status']='已完成Word更新及视觉核对'
    write_json(out/'assignment_checklist.json',checklist)
    completion=out/'completion.md'
    completion.write_text(completion.read_text(encoding='utf8').replace('已生成 当前Word需排版终检','已完成Word更新及视觉核对'),encoding='utf8')
    with (out/'completion.md').open('a',encoding='utf8') as f:
        f.write('\n两份正式Word已升级V1.4.0并完成目录刷新和逐页渲染核对。旧版本保留；文档清单见documents.json。\n')
    print(json.dumps(dict(final_delivery_complete=True,documents=[i['path'] for i in documents['outputs']]),ensure_ascii=False))

if __name__=='__main__':main()
