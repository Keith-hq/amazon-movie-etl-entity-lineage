# 2026-12-24 缺失产品数据源补齐记录

## 结论

- 补齐前：67,180 个产品不在任何已登记的数据源中。
- 本轮新增：12,717 个产品获得可追溯来源记录。
  - SNAP 2014 Movies 元数据：9,676 条（其中 6,511 条带标题）。
  - Amazon 产品页实时采集：3,061 条成功快照（含此前 2026-12-14 的 7 条评论父级链接）。
  - UCSD 2018 其他类目补充：4 个去重产品。
- 补齐后：198,596 / 253,059 个产品有来源记录（78.48%）。
- 仍缺：54,463 个产品。其中 54,254 个尚未采集，175 个页面不存在，19 个被验证页拦截，15 个解析失败。

## 新增数据源

1. **SNAP 2014 Movies 元数据**
   - 文件：`D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV_snap2014.json.gz`
   - 大小：99,875,519 字节；SHA-256：`8af9f02f7741a086ca1df60e17ea0277e8ef879ce3e0420f37d357b36a52fc0a`
   - 记录数：208,321；按 ASIN 精确匹配 9,676 个缺失产品。
   - 表：`sup_snap_2014_source`、`sup_snap_2014_product`；保留行号、未压缩字节区间和行哈希。
2. **Amazon 产品页**
   - 表：`sup_page_source`、`sup_page_product`、`sup_page_field`、`sup_page_attempt`。
   - 每个成功产品保留原始 HTML 的 gzip 快照、SHA-256、最终 URL、HTTP 状态、采集时间和解析 JSON。
   - 采集脚本：`scripts/acquire_missing_products.py`（断点续跑、robots.txt 检查、请求间隔和并发上限）。
   - 合并脚本：`scripts/integrate_page_products.py`。
3. **UCSD 2018 其他类目**
   - 视频游戏与软件元数据中匹配到 4 个去重产品，写入 `sup_historical_record`。

## 剩余缺失的原因与证据

- 54,254 个未采集产品不在 SNAP 2006、SNAP 2014 Movies、UCSD 2018 Movies、UCSD 2023 Movies 的 ASIN 集合中；SNAP 2014 的 Video Games、Software 类目仅命中 1 条且无标题。
- Amazon.com 在连续请求后返回验证页（HTTP 200，含 `validatecaptcha`）；Amazon 多个区域站点同样触发验证。已保留 19 条 `verification_or_robot_page` 证据，未将其计为成功。
- Wayback、Common Crawl、Open Library 在本机网络下超时或 503，未取得可用记录。
- 剩余清单：`reports/page_acquisition_20261224/residual_missing.csv`。

## 继续补齐

限流解除后，直接续跑即可（脚本会跳过已成功和已 404 的产品）：

```powershell
.\.venv\Scripts\python.exe scripts/acquire_missing_products.py --workers 4 --delay 2.0
.\.venv\Scripts\python.exe scripts/integrate_page_products.py
.\.venv\Scripts\python.exe scripts/audit_page_coverage.py
```

注意：Amazon 的 robots.txt 对 `AmazonMovieETL/1.0` 允许 `/dp/` 路径；脚本会读取当前 robots.txt 并在不允许时拒绝运行。不要使用验证码识别、登录态或代理池绕过验证页。
