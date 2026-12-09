---
name: hot-radar
description: Monitor keywords and discover trending topics on the web with HotRadar, a local service that searches the whole web (Firecrawl), uses AI to filter out fake, impersonating, rumor and irrelevant content, and ranks hotspots for a topic area. Use this skill whenever the user wants to watch for news about something ("tell me when GPT-6 is released", "盯一下 Claude 有没有新消息", "监控 xxx 关键词"), asks what is hot or trending in a field ("AI 编程最近有什么热点", "what's trending in AI coding today"), wants to check whether a piece of news is real or a rumor across recent coverage, or wants to manage HotRadar's keywords, alerts and topic areas — even if they don't mention HotRadar by name.
---

# HotRadar 热点雷达

HotRadar 是一个本地运行的热点监控服务，提供两项能力：

- **关键词监控**：按关键词定时全网搜索，由 AI 逐条判定内容是否相关、是否属实（已证实 / 大概率真 / 待核实 / 传闻 / 假冒不实）。可信且重要的内容会以告警的形式推送。
- **领域热点榜**：按领域（例如 “AI 编程”）定时搜集新闻，由 AI 聚类成热点并排序，附带热度与来源。

本 skill 通过 `scripts/radar.py` 操作该服务。这个脚本只用 Python 标准库，可以直接运行，不需要安装依赖。

## 先确认服务在运行

```bash
python scripts/radar.py status
```

- 退出码 3 表示服务没启动。运行 `python scripts/radar.py start` 在后台启动（会在本 skill 的上三级目录，或环境变量 `HOTRADAR_HOME` 指定的目录里找项目）。
- 服务不在本机时，设置环境变量 `HOTRADAR_URL`，或加参数 `--url http://host:port`。
- `status` 会显示 AI 辨假和全网搜索是否可用。全网搜索不可用时，扫描拿不到数据。AI 不可用时，系统退回规则判断，准确度明显下降，汇报结果时要向用户说明这一点。

## 命令

所有命令都可以加 `--json` 输出原始 JSON。需要自己筛选或组合数据时用 JSON 输出，直接展示给用户时用默认的可读文本。

| 目的 | 命令 |
|---|---|
| 服务状态与统计 | `status` |
| 列出监控关键词 | `keywords` |
| 添加关键词，并等待首次扫描完成 | `watch "GPT-6" --scan` |
| 删除关键词（加 `--pause` 则只暂停） | `unwatch "GPT-6"` |
| 立即扫描某个关键词并等待结果 | `scan "GPT-6"` |
| 立即扫描某个领域 | `scan "AI 编程" --scope` |
| 查看可信告警（默认只列相关、已证实或大概率真、置信 ≥ 0.7 的内容） | `alerts [--keyword K] [--since ISO时间] [--unread] [--limit N]` |
| 只看已推送通知的告警 | `alerts --pushed` |
| 查看全部结果，包括假冒、传闻、无关内容 | `alerts --everything --keyword K` |
| 把列出的告警标为已读 | `alerts --unread --mark-read` |
| 列出、添加、删除领域 | `scopes` / `add-scope "AI 编程"` / `remove-scope "AI 编程"` |
| 查看领域热点榜 | `hotspots "AI 编程" [--limit N]` |
| 领域不存在则创建，先扫描再给榜单 | `hotspots "AI 编程" --scan` |
| 实时等待新告警 | `listen --timeout 600 [--count 1]` |

关键词和领域既可以用名称（不区分大小写），也可以用 id。

## 常见任务怎么做

**“帮我盯着 X，有消息告诉我”**

1. 运行 `watch "X" --scan`。首次扫描是基线：会建立已见内容库，但不推送通知，避免把旧闻当新闻。
2. 运行 `alerts --keyword "X"`，把当前已经可信的内容先告诉用户。
3. 告诉用户：服务会每隔一段时间自动扫描（间隔见 `status`），新的可信内容会出现在网页告警流里，并弹出浏览器通知。
4. 用户要你在当前对话里等消息时，运行 `listen --timeout <秒> --count 1`。

**“X 领域最近有什么热点”**

- 运行 `hotspots "X"`。领域不存在，或数据已经很旧（例如超过半天），就运行 `hotspots "X" --scan`。扫描通常需要 30 到 120 秒。
- 汇报时给出排名、标题、一句话摘要和热度。对标为 “传闻” 的条目要明确说明是传闻。附上 1 到 2 个来源链接。

**“这条消息是真的吗”**

- 先对相关关键词运行 `scan`，再运行 `alerts --everything --keyword ...`。查看同一话题下各来源的判定（`authenticity`、`reason`、`corroboration`）后回答。
- 如果只有单一不知名来源，或判定为传闻、假冒，就如实说明，不要替它背书。

**“有什么新告警”**

- 运行 `alerts --pushed --unread`。用户看过之后，可以再加 `--mark-read`。

## 如何解读结果

- `authenticity` 的取值：
  - `confirmed`：官方或多家权威来源证实。
  - `likely`：可信来源报道，但没有官方确认。
  - `unverified`：信息不足。
  - `rumor`：单一来源或爆料。
  - `fake`：冒充官方、标题党或与事实矛盾。
- `importance` 取 1 到 5。告警需要同时满足以下条件才推送：相关、已证实或大概率真、置信 ≥ 0.7（阈值可配置）、重要度 ≥ 2。
- `judged_by` 为 `ai` 表示由大模型判定，为 `rules` 表示 AI 不可用时的规则判断。规则判断可能把官网的文档页、列表页也当成新闻，汇报时要打折扣。
- `corroboration` 表示同一时段内有多少条其他来源报道了相同内容，数值越高越可信。
- `[基线]` 标记表示这条内容来自首次扫描，可能是旧闻。

## 注意事项

- 每次扫描都会消耗 Firecrawl 搜索额度。一个关键词扫描大约用 1 次搜索，一个领域扫描大约用 4 次。服务已经在定时扫描，不要连续重复执行 `scan`。
- 扫描是异步的。`scan`、`watch --scan` 和 `hotspots --scan` 会等待扫描完成，默认最长等待 180 到 300 秒，可以用 `--timeout` 调整。超时只说明还在扫描，扫描本身仍在后台继续，稍后再查结果即可。
- 扫描结果里的 `error` 字段，常见情况是搜索服务限流（429）、额度用尽（402），或 AI 失败后已改用规则判断。把这些情况原样转告用户。
- 直接调用 HTTP 接口的说明见 `references/api.md`。
