# HotRadar HTTP API

本文是 HotRadar 的 HTTP 接口参考。默认地址是 `http://127.0.0.1:8000`，所有接口的请求体和响应都是 JSON。

## 状态

`GET /api/status` 返回服务状态和统计数据：

| 字段 | 含义 |
|---|---|
| `ai_enabled` | AI 判断是否可用 |
| `model` | 当前使用的模型 |
| `search_enabled` | 搜索是否可用 |
| `keyword_interval_min` | 关键词扫描间隔（分钟） |
| `hotspot_interval_min` | 热点扫描间隔（分钟） |
| `notify_threshold` | 推送阈值 |
| `next_keyword_scan` | 下次关键词扫描时间 |
| `next_hotspot_scan` | 下次热点扫描时间 |
| `unread` | 未读告警数 |
| `alerts_today` | 今日告警数 |
| `found_today` | 今日发现条目数 |
| `keywords` | 关键词数 |
| `scopes` | 领域数 |

## 关键词

| 方法与路径 | 请求体 | 说明 |
|---|---|---|
| `GET /api/keywords` | 无 | 返回关键词列表。每项包含 `id`、`term`、`enabled`、`total`、`hits`、`last_scan_at`、`last_hit_at`、`scanning` |
| `POST /api/keywords` | `{"term": "..."}` | 新建关键词，返回 201，并在后台自动开始基线扫描。关键词已存在时返回 409 |
| `PATCH /api/keywords/{id}` | `{"enabled": bool}` | 启用或暂停关键词 |
| `DELETE /api/keywords/{id}` | 无 | 删除关键词及其告警，返回 204 |
| `POST /api/keywords/{id}/scan` | 无 | 返回 202，响应为 `{"status": "started" \| "already_running"}` |

## 告警

`GET /api/alerts?view=notified|all&keyword_id=&limit=` 返回告警列表，最多 300 条。

`view` 参数控制返回范围：
- `notified`（默认）：只返回已推送的告警。
- `all`：返回全部条目。

每条告警包含以下字段：

| 字段 | 含义 |
|---|---|
| `id` | 告警 id |
| `term` | 所属关键词 |
| `title` | 标题 |
| `url` | 原文链接 |
| `domain` | 来源域名 |
| `snippet` | 摘录片段 |
| `published` | 发布时间 |
| `found_at` | 发现时间 |
| `relevant` | 是否相关，取 0 或 1 |
| `authenticity` | 真实性：`confirmed`、`likely`、`unverified`、`rumor` 或 `fake` |
| `confidence` | 置信度，取 0 到 1 |
| `importance` | 重要度，取 1 到 5 |
| `summary` | 摘要 |
| `reason` | 判断理由 |
| `judged_by` | 判断方式：`ai` 或 `rules` |
| `corroboration` | 交叉印证数 |
| `notified` | 是否已推送 |
| `baseline` | 是否为基线扫描所得 |
| `read` | 是否已读 |

已读相关接口：
- `POST /api/alerts/{id}/read`：把单条告警标为已读。
- `POST /api/alerts/read-all`：把全部告警标为已读。

## 领域与热点

| 方法与路径 | 请求体 | 说明 |
|---|---|---|
| `GET /api/scopes` | 无 | 返回领域列表 |
| `POST /api/scopes` | `{"name": "..."}` | 新建领域，返回 201，并自动开始扫描。领域已存在时返回 409 |
| `PATCH /api/scopes/{id}` | `{"enabled": bool}` | 启用或暂停领域 |
| `DELETE /api/scopes/{id}` | 无 | 删除领域 |
| `POST /api/scopes/{id}/scan` | 无 | 返回 202 |
| `GET /api/scopes/{id}/hotspots` | 无 | 返回 `{scope, last_scan, hotspots[]}` |

`hotspots` 数组里每一项包含：

| 字段 | 含义 |
|---|---|
| `rank` | 排名 |
| `title` | 标题 |
| `summary` | 摘要 |
| `heat` | 热度，取 0 到 100 |
| `authenticity` | 真实性 |
| `sources` | 来源列表，每项为 `{title, url, domain, published}` |
| `judged_by` | 判断方式 |

## 扫描记录

`GET /api/scans?limit=` 返回扫描记录。每条包含以下字段：

| 字段 | 含义 |
|---|---|
| `id` | 扫描 id |
| `kind` | 扫描类型：`keyword` 或 `scope` |
| `owner_id` | 所属关键词或领域的 id |
| `started_at` | 开始时间 |
| `finished_at` | 结束时间，扫描进行中时为 null |
| `status` | 扫描状态 |
| `found` | 新发现条数 |
| `notified` | 推送条数 |
| `error` | 错误信息 |

## 实时事件（SSE）

`GET /api/events` 以 SSE 方式推送以下事件：

| 事件 | 数据 |
|---|---|
| `hello` | 连接建立时发送一次 |
| `scan` | `{kind, owner_id, status, scan_id, found?, notified?, error?}` |
| `alert` | 一条完整的告警，字段同上文“告警” |
| `hotspots` | `{scope_id, scan_id}` |

连接空闲时，服务每 20 秒发送一次 `: ping` 注释行。
