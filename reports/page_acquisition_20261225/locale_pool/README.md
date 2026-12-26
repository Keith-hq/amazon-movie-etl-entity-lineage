# locale_pool 采集记录（2026-12-25）

- `outcomes.jsonl`：池化区域站点采集器的逐产品结果（每行一个 JSON；含逐主机 attempts）。
- `integration.json`：最后一次整合入库的报告（248 个有效成功快照，其中 2 个为已存在产品的另一区域页面证据）。
- `progress.json`：最后一次运行的逐主机请求/成功/拦截统计。
- `run.log`：三轮运行的完整日志。

采集器：`scripts/acquire_locale_pool.py`；汇总说明见 `reports/missing_fill_20261225/summary.md`。
