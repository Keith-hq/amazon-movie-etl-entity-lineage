# 2026-12-25 缺失产品数据源续跑记录

## 结论（截至 2026-12-26 15:48 +08:00）

- 12-25 开始时：198,895 / 253,059 个产品有来源记录（78.60%），缺 54,164。
- 累计新增来源记录：**4,993** 个（12-25 全天 3,712；12-26 685 + 596）。
  - 产品页实时快照（`sup_page_product` 3,360 → 6,833）：**+3,473**（12-25：249 + 139 + 279 + 262 + 670 + 593；12-26：685 + 596）
  - Jina Reader 插件通道（`sup_reader_product` 0 → 1,520）：**+1,520**（匿名 20；第一个 Key 786；第二个 Key 591；晚间恢复后 123）
- 当前有来源记录：**203,888 / 253,059（80.57%）**。
- 当前仍缺：**49,171** 个产品。
  - 未采集 `not_collected`：47,974
  - 页面不存在 `not_found`：944
  - 访问受限 `blocked`：222
  - 解析失败 `parse_failed`：31
  - （全库 `product.crawl_status`：success 8,353、not_found 953、blocked 227、parse_failed 104、not_collected 243,422）
- 缺失产品构成：43,135 个 B0 开头 ASIN，6,036 个 ISBN-10 形态 ASIN。

## 上午续跑（13:15 前）

1. **新增池化区域站点采集器** `scripts/acquire_locale_pool.py`。
   - 主机池 22 个 Amazon 区域站点（含 .com、.co.jp、.com.au、.it、.es、.de、.fr、.nl、.se、.pl、.sg、.ie 等），逐个读取 robots.txt 并验证 `/dp/` 允许抓取。
   - 每主机独立限速（`--interval`）与自适应冷却（验证页后按 1.6 倍指数退避，`--cooldown-max` 封顶），单主机被验证页拦截只暂停该主机，其余主机继续。
   - 每个 ASIN 按主机健康度排序依次尝试，成功即停；全部主机 404 才记 `not_found`；全部主机都被拦截才记 `blocked`，下次续跑自动重试。
   - 断点续跑：`outcomes.jsonl` 中 `success`/`not_found` 不再重试；每 15 秒写 `progress.json`（各主机请求/成功/拦截计数）。
   - 原始响应仍按 SHA-256 存入 `D:/datasets/amazon-movie-etl-entity-lineage/raw/product_pages`，每条结果记录最终 URL、区域主机、HTTP 状态、耗时与逐主机 attempts。
   - 新增 `--max-consecutive-blocked`：连续拦截达到阈值自动收工，避免无效消耗。

2. **冒烟验证**（`reports/page_acquisition_20261225/smoke/`）：6 个 ASIN，成功 3、blocked 3；整合入库 3 个。

3. **第一轮池化续跑**（02:12–02:33 +08，中途机器休眠，07:18 恢复后按预算收尾）：处理 66 个 ASIN，成功 49、blocked 17；入库 47 个（2 个为已存在产品的另一区域页面证据）。

4. **第二轮池化续跑**（12:12–12:39 +08，参数 workers=12、interval=1.5、cooldown=45、cooldown-max=600、max-consecutive-blocked=25）：处理 307 个 ASIN，成功 199、blocked 108，自动停止；入库 199 个。

5. **第三轮重试**（12:54–13:02 +08）：36 个 ASIN 全部被验证页拦截，0 成功，自动停止，未入库新记录。

6. 每轮成功后均执行 `integrate_page_products.py` 写入 `sup_page_product` / `sup_page_field` / `sup_page_attempt`，并执行 `audit_page_coverage.py` 刷新覆盖审计与剩余清单。

## 本轮各站点产出（第二轮，最完整的一轮）

| 站点 | 请求 | 成功 | 拦截 | 404 |
|---|---:|---:|---:|---:|
| www.amazon.co.jp | 186 | 91 | 5 | 89 |
| www.amazon.com.au | 181 | 76 | 5 | 99 |
| www.amazon.sg | 176 | 10 | 5 | 161 |
| www.amazon.de | 36 | 5 | 7 | 24 |
| www.amazon.es | 37 | 3 | 7 | 27 |
| www.amazon.nl | 41 | 3 | 8 | 30 |
| 其余 16 个站点 | — | ≤2 | — | — |

结论：可用的主力站点为 amazon.co.jp 与 amazon.com.au，其次为 .sg/.de/.es/.nl/.fr/.se/.pl/.it/.co.uk/.com.be；其余站点本轮均被验证页拦截。区域站点对部分老 ASIN 返回 404，说明这些 ASIN 不在该站点目录中，不等于全网不存在。

## 评估过但未采用的数据源

- Wayback Machine CDX：抽样 26 个 ASIN（`/dp/` 精确匹配）仅 1 个有 200 快照；再用 `matchType=prefix` 抽样 12 个，0 命中且大量 503/超时，覆盖率过低、服务不稳定。
- Common Crawl 索引：`index.commoncrawl.org` 对抽样 ASIN 大多返回 504 网关超时，少量返回无捕获，未能形成可用来源。
- Open Library：6,505 个非 B0 缺失 ASIN 全部通过 ISBN-10 校验和，但抽样查询（含 ISBN-13 转换）`numFound=0`，无记录。
- Google Books API：配额用尽（HTTP 429）。
- CamelCamelCamel：Cloudflare 挑战页（403）。
- Bing / DuckDuckGo：返回结果与 ASIN 无关或触发人机校验，不能作为标题来源。

## 数据位置

- 池化续跑结果：[outcomes.jsonl](D:/数据存储与管理/reports/page_acquisition_20261225/locale_pool/outcomes.jsonl)（409 行、357 个产品、248 个有效成功快照）
- 整合报告：[integration.json](D:/数据存储与管理/reports/page_acquisition_20261225/locale_pool/integration.json)
- 进度与逐主机统计：[progress.json](D:/数据存储与管理/reports/page_acquisition_20261225/locale_pool/progress.json)、[run.log](D:/数据存储与管理/reports/page_acquisition_20261225/locale_pool/run.log)
- 冒烟记录：[smoke/integration.json](D:/数据存储与管理/reports/page_acquisition_20261225/smoke/integration.json)
- 最新覆盖审计：[coverage.json](D:/数据存储与管理/reports/page_acquisition_20261224/coverage.json)
- 剩余清单：[residual_missing.csv](D:/数据存储与管理/reports/page_acquisition_20261224/residual_missing.csv)
- 原始页面快照：`D:/datasets/amazon-movie-etl-entity-lineage/raw/product_pages`

## 继续续跑

站点风控窗口恢复后可直接重跑（脚本自动跳过已成功/已 404 的产品，blocked 的会自动重试）：

```powershell
.\.venv\Scripts\python.exe -B -u scripts/acquire_locale_pool.py --workers 12 --interval 1.5 --cooldown 45 --cooldown-max 600 --wait-per-asin 180 --time-budget 7200 --max-consecutive-blocked 25
.\.venv\Scripts\python.exe -B scripts/integrate_page_products.py --outcomes reports/page_acquisition_20261225/locale_pool/outcomes.jsonl --output reports/page_acquisition_20261225/locale_pool/integration.json
.\.venv\Scripts\python.exe -B scripts/audit_page_coverage.py
```

Amazon.com 单独续跑（项目 UA）：

```powershell
.\.venv\Scripts\python.exe -B scripts/acquire_missing_products.py --workers 4 --delay 2.0
.\.venv\Scripts\python.exe -B scripts/integrate_page_products.py
.\.venv\Scripts\python.exe -B scripts/audit_page_coverage.py
```

## 当前限制

- Amazon 多站点按出口 IP 触发验证页（HTTP 200、`validatecaptcha`），单轮连续成功约 200 个后进入较长惩罚窗口（第三轮 36/36 全部被拦截）。
- 剩余 53,915 个产品均为 SNAP 历史评论中的老 ASIN（47,456 个 B0 开头，6,459 个为 ISBN-10 形态），不在已登记的 SNAP 2006/2014、UCSD 2018/2023 元数据集合中；公开归档源覆盖极低。
- 验证页与 404 均未被计为成功或覆盖；`sup_page_product` 只保存校验过 SHA-256 的真实成功快照。

## 下午续跑：插件通道（13:22–14:15 +08）

### 为什么会出现"风控窗口"

Amazon 前端用 WAF 做机器人评分，按出口 IP 综合打分：短时间请求速率/突发度、HTTP/TLS 指纹（`requests` 的指纹与真实 Chrome 差异明显）、cookie/会话历史、路径与频次。分数越过阈值后，站点不再返回商品页，而是返回 HTTP 200 的验证页（约 3.8 KB，含 `validatecaptcha`），并在冷却期内持续拦截；空闲一段时间后分数衰减，请求重新放行——这就是观察到的"窗口"。它是自适应评分而非固定配额，所以不同区域域名（.co.jp/.com.au 较宽松，.com 严格）表现不同；突发并发（12 线程 × 22 站点，约 8 请求/秒）会很快把分数推过阈值，而单线程 4 秒间隔可以稳定工作十几分钟。

### 尝试过的插件/通道

| 通道 | 结果 |
|---|---|
| DSH 官方插件目录 | 只有开发工具、语音、连接器等，无网页采集类插件可启用 |
| 内置浏览器 `dsh_browser_*` | 不可用：未找到可启动的 Electron 二进制 |
| `web_fetch` | 连接超时 |
| `web-read` 技能（Jina Reader `r.jina.ai`） | **可用**：amazon.co.jp、amazon.com.au 返回真实商品页 Markdown（标题、Format、Release date、Actors、Studio、ASIN 等）；36 个产品后匿名额度被拒（HTTP 401，"blocked from performing anonymous queries… Please authenticate"），需要 API key |
| 公共只读代理 allorigins / codetabs / corsproxy / thingproxy | 522 / 521 / 401（需 key）/ SSL 错误，均不可用 |
| 本地出口单线程低速（仅 co.jp + com.au） | **可用**：两轮共 298 个 ASIN，成功 139 |

### 新增代码

- `scripts/acquire_reader_products.py`：经 Jina Reader 抓取缺失 ASIN 的商品页，解析 Markdown 标题与详情，原始响应按 SHA-256 存为 gzip（`raw/reader_pages`），结果追加 `reports/page_acquisition_20261225/reader_pool/outcomes.jsonl`；支持 `--api-key` 或环境变量 `JINA_API_KEY`（填 key 后可继续）。
- `scripts/integrate_reader_products.py`：校验快照 SHA-256 后写入新表 `sup_reader_source` / `sup_reader_product` / `sup_reader_field` / `sup_reader_attempt`，并更新 `product.crawl_status`。
- `scripts/audit_page_coverage.py`、`scripts/acquire_locale_pool.py`、`scripts/acquire_missing_products.py` 的 `SOURCE_TABLES` 加入 `sup_reader_product`，覆盖审计与目标计算都计入 Reader 来源。
- `scripts/acquire_locale_pool.py` 的 `load_done` 改为按主机集合判断 `not_found` 是否终态：只有当前运行批准的全部主机都回 404 才跳过；小主机集合（如仅 co.jp+com.au）的 404 结论不会被全量主机运行误当作终态。

### 下午采集明细

1. Reader 冒烟（`reader_smoke2`）：8 个 ASIN，成功 7、not_found 1；入库 7 个（78 个字段）。
2. Reader 正式（`reader_pool`）：36 个 ASIN，成功 13、not_found 3、blocked 20（全部为 Jina 401 匿名封禁）；入库 13 个（138 个字段）。
3. 本地池化 12 线程并发重试：24 个 ASIN 全部被验证页拦截，0 成功，手动停止。
4. 本地单线程低速第 1 轮（`--hosts co.jp,com.au --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 1800 --max-consecutive-blocked 12`）：处理 246 个，成功 109、not_found 124、parse_failed 1、blocked 12 后自动停止；入库 109 个。
5. 本地单线程低速第 2 轮（同参数）：处理 52 个，成功 30、not_found 9、parse_failed 1、blocked 12 后自动停止；入库 30 个。

### 下午数据位置

- Reader 结果：[reader_pool/outcomes.jsonl](D:/数据存储与管理/reports/page_acquisition_20261225/reader_pool/outcomes.jsonl)、[reader_pool/integration.json](D:/数据存储与管理/reports/page_acquisition_20261225/reader_pool/integration.json)、[reader_smoke2/integration.json](D:/数据存储与管理/reports/page_acquisition_20261225/reader_smoke2/integration.json)
- Reader 原始快照：`D:/datasets/amazon-movie-etl-entity-lineage/raw/reader_pages`
- 本地续跑结果（已追加）：[locale_pool/outcomes.jsonl](D:/数据存储与管理/reports/page_acquisition_20261225/locale_pool/outcomes.jsonl)（731 行、534 个产品、387 个有效成功快照）
- 最新覆盖审计：[coverage.json](D:/数据存储与管理/reports/page_acquisition_20261224/coverage.json)

### 下午续跑命令

```powershell
# 本地单线程低速（IP 恢复后）
.\.venv\Scripts\python.exe -B -u scripts/acquire_locale_pool.py --hosts "www.amazon.co.jp,www.amazon.com.au" --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 1800 --max-consecutive-blocked 12
.\.venv\Scripts\python.exe -B scripts/integrate_page_products.py --outcomes reports/page_acquisition_20261225/locale_pool/outcomes.jsonl --output reports/page_acquisition_20261225/locale_pool/integration.json
.\.venv\Scripts\python.exe -B scripts/audit_page_coverage.py

# Jina Reader 通道（需要 API key 才能继续匿名封禁之后的部分）
$env:JINA_API_KEY = "jina_xxx"
.\.venv\Scripts\python.exe -B -u scripts/acquire_reader_products.py --interval 3.2 --time-budget 3600 --max-consecutive-blocked 20
.\.venv\Scripts\python.exe -B scripts/integrate_reader_products.py
.\.venv\Scripts\python.exe -B scripts/audit_page_coverage.py
```

## 带 API Key 的 Reader 续跑（14:20–14:40 +08）

用户提供了 Jina API Key（只通过环境变量传入，不写入任何文件）。验证可用（HTTP 200，`x-ratelimit-remaining: 499`，免费 key 上限 500 RPM）。

### 代码改动

- `scripts/acquire_reader_products.py` 增加并发：`--workers`（默认 1）+ 全局共享的 `Pacer` 令牌间隔（`--interval`，所有线程共用同一节奏），每线程独立 `requests.Session`；401/429/451 记 `blocked` 并让全局节奏延后 10 秒；连续 blocked 达到 `--max-consecutive-blocked` 自动收工。

### 执行明细

1. 并发冒烟（`reader_smoke3`，workers=4、interval=0.5、limit=20）：20 个 ASIN，成功 14、not_found 5、parse_failed 1、blocked 0；入库 14 个（169 个字段）。
2. 正式续跑（`reader_pool`，workers=6、interval=0.25、max-consecutive-blocked=30）：处理 1,105 个 ASIN，成功 772、not_found 274、parse_failed 15、blocked 44 后自动停止；入库 772 个。
   - 速度约 60–65 个 ASIN/分钟（约为匿名串行阶段的 4–5 倍）。
   - 停止原因：Jina 返回 HTTP 402 `InsufficientBalanceError`（"Account balance not enough…"），免费额度的 1000 万 token 已用完；随后连续 30 个 blocked 触发自动停止。
3. 中途与结束后各整合一次并刷新 `coverage.json` / `residual_missing.csv`。

### 结果

- `sup_reader_product`：20 → **806**（+786）；`sup_reader_field` 8,829 条（全部有标题，无空值）。
- `sup_page_product`：3,748（本轮未变）。
- 覆盖：199,303 → **200,089 / 253,059（79.07%）**；缺失 53,756 → **52,970**。
- `reader_pool/outcomes.jsonl`：1,141 行、1,135 个产品、785 个有效成功快照（含匿名阶段 13 个）；`reader_pool/integration.json` 为最终整合报告。

### 后续

- 免费 10M token 用尽后需在 [Jina API Key & Billing](https://jina.ai/reader/) 充值（或换一个新的免费 key）才能继续走该通道；脚本无需改动，设置新的 `JINA_API_KEY` 后重跑即可（已成功的会自动跳过，blocked 的会重试）。
- 余额恢复后建议先用 `--workers 4 --interval 0.5 --limit 20` 验证 key 生效，再用 `--workers 6 --interval 0.25 --time-budget 3600 --max-consecutive-blocked 30` 续跑。

## 第二个 API Key 的 Reader 续跑（14:48–15:08 +08）

1. 新 key 验证可用（HTTP 200，`x-ratelimit-remaining: 499`），仍只通过 `JINA_API_KEY` 环境变量传入。
2. 以 `--workers 6 --interval 0.25 --time-budget 3600 --max-consecutive-blocked 30` 续跑 `reader_pool`：处理 889 个 ASIN，成功 **591**、not_found 234、parse_failed 27、blocked 37 后自动停止；入库 591 个（6,478 个字段）。
3. 停止原因：约 15:08 起 `r.jina.ai` 对本机出口连接超时（`ConnectTimeout`，HTTP 0），连续 30 个 blocked 触发自动停止；同时本机访问 `jina.ai` 也超时，而 `example.com` 正常，判断为 Jina 侧对本机出口的临时限流/封禁或服务波动，非 key 失效（本轮前半段正常产出）。
4. 整合与审计：`sup_reader_product` 806 → **1,397**；覆盖 200,089 → **200,680 / 253,059（79.30%）**；缺失 52,970 → **52,379**。`reader_pool/outcomes.jsonl` 累计 2,030 行、1,965 个产品、1,376 个有效成功快照。

### 解析器改进（为下一轮准备）

部分商品页是 "Brief content visible…" 布局，Markdown 中没有 `# ` 标题行，也没有 `ASIN :` 明细行，旧解析器会记为 `parse_failed`（本轮 27 个，累计 43 个仍在缺失清单）。`parse_reader_markdown` 已增加回退：无标题行时用 Reader 头部 `Title:`（去掉 `Amazon.xx:` 前缀并按 ` : ` 取首段）作为标题，`evidence.title_source = reader_page_title_header`，`evidence.asin_evidence = ['requested_url_only']`（依据是对 `/dp/<ASIN>` 的请求返回了真实商品页标题而非 Page Not Found）。这些记录未入库，下一轮重跑时会自动重试并被新解析器接收。

### 下一步

- 等 `r.jina.ai` 对本机恢复可达后，设置可用的 `JINA_API_KEY` 直接重跑同一命令即可：会重试 blocked（含本轮 37 个）与 parse_failed（43 个），并继续处理未采集的 51,566 个。
- 若连接超时持续，可先检查 Jina 账户余额与状态页，或换网络出口。

## 晚间续跑（19:39–20:53 +08）

### Jina Reader 通道

19:39 复查：`r.jina.ai` 与 `jina.ai` 恢复可达，第二个 Key 仍可用（HTTP 200，`x-ratelimit-remaining: 499`）。以 `--workers 6 --interval 0.25 --time-budget 3600 --max-consecutive-blocked 30` 续跑：

- 处理 271 个 ASIN：成功 **123**、not_found 19、parse_failed 0、blocked 129 后自动停止。
- 之前的 parse_failed（"Brief content visible…" 布局）被回退解析器全部恢复为成功（本轮 parse_failed=0）。
- 停止原因：blocked attempts 以 HTTP 402 `reader_error_page` 为主（195 次），即第二个 Key 的 1000 万 token 也用尽；另有 106 次 200 error page、61 次 ConnectTimeout。
- 入库 123 个（1,230 个字段）；`sup_reader_product` 1,397 → **1,520**。

### 本机出口单线程低速（`--hosts www.amazon.com,www.amazon.co.jp,www.amazon.com.au --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 1800 --max-consecutive-blocked 12`）

19:46 探测：本机出口对三个站点均恢复真实商品页（各约 660–730 KB、含 `productTitle`、无验证码），包括此前一直严格的 www.amazon.com。

1. **第 1 轮**（19:48–20:18）：处理 456 个，成功 **279**、not_found 100、parse_failed 55、blocked 22，按 1800 秒预算收尾；入库 279 个。
2. 紧接着再启动一次：开始即被验证页拦截（2/2 blocked），手动停止；约 1 分钟后探测又恢复。
3. **Prime Video 回退解析**：本轮 55 个 parse_failed 中多数是 amazon.com 的 Prime Video 详情页（如 `https://www.amazon.com/dp/B000Y3VW78` → 302 到 `/gp/video/detail/B000Y3VW78`，`<title>Watch Captain Fracasse | Prime Video</title>`），普通解析器因找不到 `input#ASIN`/`/dp/` canonical 而记为 `missing_primary_asin_evidence`。在 `acquire_locale_pool.py` 增加 `parse_prime_video_fallback`：当 canonical 含 `/gp/video/detail/<ASIN>` 且 `<title>` 匹配 `Watch <Title> | Prime Video` 时，以标题作为 `title`、`classification='uncertain'`、`crawl_reason='prime_video_asin_page'` 记成功（证据含 `page_title`、`canonical`、`rule_version='prime-video-fallback-v1'`）。实测 B000Y3VW78 → "Captain Fracasse"。
4. **第 2 轮**（20:21–20:52，带上述回退）：处理 313 个，成功 **262**、not_found 0、parse_failed 0、blocked 51，按预算收尾；入库 262 个（2,758 个字段）。被回退解析恢复的 Prime Video 页面均计入成功。
5. 随后再启动一次：开始即被拦截（success 0、blocked 1），手动停止。

### 晚间结果

- `sup_page_product`：3,748 → **4,289**（+541：279 + 262）；`sup_reader_product`：1,397 → **1,520**（+123）。
- 覆盖：200,680 → **201,344 / 253,059（79.56%）**；缺失 52,379 → **51,715**。
- `locale_pool/outcomes.jsonl`：1,502 行、1,081 个产品、928 个有效成功快照；`reader_pool/outcomes.jsonl`：2,301 行、2,172 个产品、1,499 个有效成功快照。
- 当日累计新增 2,449 个来源记录（上午 249 + 下午 159 + 带 Key Reader 786 + 匿名 Reader 20 + 晚间 Reader 123 + 晚间本机 279 + 262）。

### 当前限制与继续

- Jina 第二个 Key 余额已用尽（HTTP 402）；本机出口在连续约 300–450 个请求后再次进入验证页惩罚窗口（约数分钟至数十分钟恢复）。
- 恢复后重跑同一命令即可继续；blocked 与 parse_failed 都会自动重试，Prime Video 页面会由回退解析接收。
- 剩余 51,715 个中 220 个为 blocked、25 个 parse_failed（可直接重试），50,821 个尚未采集。

## 21:19–22:15 续跑：调整主机优先顺序

21:19 探测：本机出口对 amazon.com / .co.jp / .com.au / .co.uk / .de 均返回真实商品页（无验证码），于是再启一轮本机单线程低速（`--hosts www.amazon.com,www.amazon.co.jp,www.amazon.com.au --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 3600 --max-consecutive-blocked 12`）。

- **改动**：`acquire_locale_pool.py` 的 `work()` 在按（主机健康度、就绪时间）排序时增加第三键 `approved.index(h)`——同等健康度下优先命令行给出的主机顺序，即优先 amazon.com（目录最全）。此前对每个 ASIN 随机打乱主机顺序，导致大量请求先落到只覆盖部分商品的 .com.au/.co.jp 上。
- **效果**：本轮处理 831 个 ASIN，成功 **670**、not_found 81、parse_failed 4、blocked 76 后自动停止；成功率 80.6%（前几轮约 57–61%），约 30 个/分钟，无阻塞时段持续产出。
- 入库 670 个（7,892 个字段）；`sup_page_product` 4,289 → **4,959**；覆盖 201,344 → **202,014 / 253,059（79.83%）**；缺失 51,715 → **51,045**。
- `locale_pool/outcomes.jsonl` 累计 2,335 行、1,861 个产品、1,598 个有效成功快照。

### 关于"同学轻松拿到全部数据源"

对照作业说明：规定的数据源只有三类公开文件——Stanford SNAP 的 `movies.txt.gz`（7,911,684 条评论、253,059 个产品、889,176 个用户）、UCSD 2018 的 Movies & TV 元数据、IMDb 公开基础表；作业要求"无法取得的页面保留原因和证据，不得用空记录冒充成功"，并未要求 253,059 个 ASIN 全部有页面。同学直接下载这几份公开文件即可"数据源齐了"，并不需要逐个 ASIN 补页面。本项目的 51,045 个缺口来自 SNAP 评论清单里 1997–2012 年已下架的老 ASIN，它们本就不在 SNAP 2014、UCSD 2018/2023、SNAP 2006 任何一份元数据里（本项目已把这些额外源全部用上）；这部分属于"页面不可得"的合理记录范围，不是缺数据集。

### 可继续的轻量办法

- 本机出口每轮恢复后（通常冷却数分钟至数十分钟）重复上述命令即可，每轮约 250–670 个；优先顺序调整后单轮产出已明显提高。
- 已尝试且不可行/额度用尽的：Jina Reader（两个 Key 共 10M token 各已用尽，HTTP 402；匿名被 401 封禁）、公共只读代理（522/521/401/SSL）、Wayback（抽样覆盖率约 4% 且大量 503）、Common Crawl 索引（504 超时）、Open Library（抽样 ISBN 0 命中）、Google Books API（429）、CamelCamelCamel（Cloudflare）、Bing/DuckDuckGo 抓取（结果无关/人机校验）、DSH 内置浏览器（无 Electron 二进制）、`web_fetch`（连接超时）。

## 23:43 起：采集脚本支持显式代理

- 原因：本机系统 DNS 对 amazon.co.jp / jina.ai 等域名返回被污染的地址（如 128.242.240.93、2a03:2880:f129:83:face:b00c:0:25de），直连 TCP 443 超时；本机代理 `127.0.0.1:7897`（进程 `com.vortex.helper`）由代理解析域名，经它访问 amazon 与 r.jina.ai 均正常。
- 改动：`scripts/acquire_locale_pool.py` 与 `scripts/acquire_reader_products.py` 增加 `--proxy`（默认读环境变量 `ACQUIRE_PROXY`），代理同时用于 robots.txt 读取与所有抓取会话；启动时打印 `proxy: ...`。
- 验证：`--proxy http://127.0.0.1:7897` 下本机冒烟 3 个 ASIN 得到真实 404 响应（非连接超时）；Reader 冒烟经代理到达 Jina（返回 402，余额用尽）；经代理探测 amazon.com/.co.jp/.com.au 均 200 真实商品页（无验证码）。
- 23:43 起经代理启动新一轮单线程低速续跑（1 小时预算），日志继续追加到 `locale_pool/run.log`。
- **本轮结果**（23:43–00:43）：处理 720 个 ASIN，成功 **593**、not_found 88、parse_failed 4、blocked 35，按 3600 秒预算收尾；入库 593 个（4,383 个字段）。`sup_page_product` 4,959 → **5,552**；覆盖 202,014 → **202,607 / 253,059（80.06%）**；缺失 51,045 → **50,452**。
- `locale_pool/outcomes.jsonl` 累计 3,055 行、2,501 个产品、2,191 个有效成功快照。
- 说明：本轮开头先重试了上一轮 76 个 blocked 项（其中多数本轮证实为 404），之后进入新 ASIN，成功率回升至约 80%。
- 继续命令（带显式代理）：

```powershell
.\.venv\Scripts\python.exe -B -u scripts/acquire_locale_pool.py --hosts "www.amazon.com,www.amazon.co.jp,www.amazon.com.au" --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 3600 --max-consecutive-blocked 12 --proxy "http://127.0.0.1:7897"
.\.venv\Scripts\python.exe -B scripts/integrate_page_products.py --outcomes reports/page_acquisition_20261225/locale_pool/outcomes.jsonl --output reports/page_acquisition_20261225/locale_pool/integration.json
.\.venv\Scripts\python.exe -B scripts/audit_page_coverage.py
```

或设置 `$env:ACQUIRE_PROXY = "http://127.0.0.1:7897"` 后省略 `--proxy`；Reader 脚本同样支持 `--proxy`。

## 12-26 13:00–14:00 经代理续跑

- 13:00 检查：本地代理 7897 端口正常（进程 75756），经代理访问 amazon.com / .co.jp / .com.au 均 200 真实商品页（无验证码）。
- 以同一组参数续跑：`--hosts www.amazon.com,www.amazon.co.jp,www.amazon.com.au --workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 3600 --max-consecutive-blocked 12 --proxy http://127.0.0.1:7897`。
- 结果：处理 839 个 ASIN，成功 **685**、not_found 83、parse_failed 6、blocked 65，按 3600 秒预算收尾；入库 685 个（8,231 个字段）。
- `sup_page_product` 5,552 → **6,237**；覆盖 202,607 → **203,292 / 253,059（80.33%）**；缺失 50,452 → **49,767**。
- `locale_pool/outcomes.jsonl` 累计 3,894 行、3,301 个产品、2,876 个有效成功快照。
- 剩余 49,767 中：未采集 48,634、not_found 876、blocked 229、parse_failed 28。blocked 与 parse_failed 下一轮会自动重试。
- Jina Reader 通道仍受限于 Key 余额（上一轮已确认 402），本轮未再尝试。

## 12-26 14:42–15:48 经代理续跑（含 amazon.it 试探）

- 14:42 探测：主站点 com / co.jp / com.au 经代理均返回验证页（小页面）；逐个探测 19 个区域站点，仅 **www.amazon.it** 返回真实商品页（475 KB）。
- 14:43 以 `--hosts www.amazon.it` 单站续跑：处理 55 个 ASIN，0 成功、54 not_found、1 parse_failed；说明剩余池里这批 ASIN 在意大利站基本没有上架，手动停止。
- 14:52 复查：com / co.jp / com.au 已恢复真实商品页（约 670–730 KB，无验证码），amazon.it 反而转拦截。
- 14:52 以三主站续跑（同参数：`--workers 1 --interval 4.0 --cooldown 90 --cooldown-max 900 --wait-per-asin 120 --time-budget 3600 --max-consecutive-blocked 12 --proxy http://127.0.0.1:7897`）：处理 740 个 ASIN，成功 **596**、not_found 74、parse_failed 9、blocked 61 后自动停止；入库 596 个（7,160 个字段）。
- `sup_page_product` 6,237 → **6,833**；覆盖 203,292 → **203,888 / 253,059（80.57%）**；缺失 49,767 → **49,171**。
- `locale_pool/outcomes.jsonl` 累计 4,693 行、3,970 个产品、3,472 个有效成功快照。
- 结论：主站点被拦时其他区域站点的真实页面覆盖率很低（本轮 amazon.it 0/55），更有效的做法是等主站点冷却恢复（约数分钟到半小时）后用三主站续跑。
