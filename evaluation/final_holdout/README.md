# 新增独立留出评价

用户已明确回复“我已审核，接受本批全部初评并授权代录”。电影134对、人物120对的正式人工确认分别保存在 `movie_pairs.jsonl`、`person_pairs.jsonl`；原始 `*.ai_reviewed.jsonl` 保持未标注。确认原文、时间、代录方式和文件哈希见 `../../reports/closure_20261107/evaluation/approval.json`。

先固定匹配器，再选择和审核样本。`freeze.json` 记录匹配器 SHA256、抽样方案及排除实体；`summary.json` 记录实际来源扫描范围、分层数量和与既有开发及旧评价的实体隔离检查。原有开发实例不补入独立评价。历史未记录的开发行为无法回溯认证，因此独立性声明限定为已记录的开发、测试及旧评价。

本批含60对电影标题变体、60对同名不同年代电影、12对合集与单片、2对有发行方证据的翻拍、60对人物生平对照、53对姓名变体及7对缩写标点变体。所有正负结论都有具体来源定位，源编号本身不替代证据审查。目录正例经过既有片名与演职员证据筛选；这是有选样偏倚的挑战集，不是总体随机样本。

在 `D:/数据存储与管理` 中复算：

```powershell
.\.venv\Scripts\python.exe -m amazon_etl evaluate --input evaluation/final_holdout/movie_pairs.jsonl --entity-type movie
.\.venv\Scripts\python.exe -m amazon_etl evaluate --input evaluation/final_holdout/person_pairs.jsonl --entity-type person
```

有来源编号时本批两类的 Precision、Recall 和 F1 均为100%。去编号诊断中，两类的60个正例都没有自动合并，Recall和F1为0，Precision未定义。该诊断检验对身份依据的依赖，不是新增人工样本，也不意味着完整证据解析流程的召回率为0。主指标不能被宣传为纯标题或姓名文本匹配准确率。

审核页面为 `http://127.0.0.1:8766/final_holdout/index.html`；本地文件可直接打开。页面提供正式记录下载和导入，浏览器中的临时进度不代替已保存的确认文件。旧208对确认及98对存疑记录继续保留，未因本批处理而改变。
