# HOTRADAR · 热点雷达

给 AI 编程博主用的热点监控工具：

- **关键词监控**：添加关键词（如 `GPT-6`、`Claude Code`），系统定时全网搜索，**辨别真假**后，只把真实的新动态推送给你
- **领域热点榜**：设定领域（如「AI 编程」），每隔一段时间自动汇总最近 24 小时的热点，合并同一事件、按热度排行
- **实时通知**：页面实时推送（SSE）+ 浏览器系统通知 + 顶部电报带滚动
- 响应式页面，桌面三栏 / 手机底部 Tab
- **Agent Skill**：`skill/hot-radar/` 让 Claude Code 等 AI 直接帮你盯关键词、查热点（见下文）

![桌面](docs/screenshots/desktop.png)

## 快速开始

需要 Python 3.11+。

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env             # 填入 FIRECRAWL_API_KEY（必填）、OPENROUTER_API_KEY（选填）
uvicorn hotradar.main:app --port 8000
```

打开 http://localhost:8000，点「开启通知」允许浏览器通知。

## 真假判断是怎么做的

每条搜到的内容都会得到一个判定：`已证实 / 较可信 / 待证实 / 疑似假冒 / 标题党`，附带可信度、重要度和判断依据。

1. **规则信号**（始终计算）：来源分级（官方 / 权威媒体 / 自媒体 / 未知 / Google 跳转隐藏来源）、冒充品牌的域名（如 `openai-news.xyz`）、多个独立来源交叉印证、标题党和传闻措辞、对比与科普类文章（不算新动态）
2. **AI 判定**（配置 `OPENROUTER_API_KEY` 后启用）：把内容和规则信号一起交给 OpenRouter 模型，模型按结构化 JSON 返回判定，可以推翻规则的结论；调用失败时自动退回规则判定，页面会标注每条结果用的是哪种判定
3. **推送门槛**：内容相关、判定为「已证实 / 较可信」、且可信度 ≥ `NOTIFY_THRESHOLD`，三条同时满足才推送
4. **基线**：新加关键词后的第一次扫描只记录已有内容，不推送；之后出现的**新**内容才会通知你

> 不配 AI 也能用，但规则区分不了「文档页 / 论坛帖」和「真正的新闻」，建议配上 OpenRouter。

## 额度说明

- 每次关键词扫描调用 1 次 Firecrawl 搜索（网页 + 新闻，约 2 额度）；每次领域扫描调用 4 次
- 内置限速（`FIRECRAWL_RPM`，默认每分钟 8 次），遇到 429 会自动等待重试
- 默认频率：关键词每 30 分钟、领域每 2 小时。3 个关键词 + 1 个领域，每天约 3×48×2 + 12×4×2 ≈ 380 额度，可在 `.env` 里调整

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 状态：是否启用 AI、下次扫描时间、未读数等 |
| GET/POST | `/api/keywords` | 列出 / 添加关键词 `{"term": "GPT-6"}` |
| PATCH/DELETE | `/api/keywords/{id}` | 暂停或恢复 `{"enabled": false}` / 删除 |
| POST | `/api/keywords/{id}/scan` | 立即扫描 |
| GET | `/api/alerts?view=notified\|all&keyword_id=` | 告警（已推送 / 全部拦截） |
| POST | `/api/alerts/{id}/read`、`/api/alerts/read-all` | 标记已读 |
| GET/POST | `/api/scopes` | 列出 / 添加领域 `{"name": "AI 编程"}` |
| POST | `/api/scopes/{id}/scan` | 立即扫描领域 |
| GET | `/api/scopes/{id}/hotspots` | 最新热点榜 |
| GET | `/api/events` | SSE 实时事件：`alert` / `scan` / `hotspots` |

## Agent Skill（给其他 AI 用）

`skill/hot-radar/` 是一个标准 Agent Skill：`SKILL.md` 告诉 AI 何时、如何使用，`scripts/radar.py` 是零依赖的命令行客户端（只用 Python 标准库），通过上面的 API 操作本服务。

安装到 Claude Code（全局，所有项目可用）：

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skill/hot-radar" ~/.claude/skills/hot-radar   # 软链接：skill 能自动找到本项目并启动服务
```

如果是复制而不是软链接，请设置 `HOTRADAR_HOME=本项目目录`；服务不在本机时设置 `HOTRADAR_URL`。

之后直接对 AI 说「帮我盯着 GPT-6，有消息告诉我」「AI 编程最近有什么热点」「这条 Cursor 改名的消息是真的吗」即可。也可以手动用：

```bash
python skill/hot-radar/scripts/radar.py status
python skill/hot-radar/scripts/radar.py watch "GPT-6" --scan
python skill/hot-radar/scripts/radar.py alerts --keyword GPT-6
python skill/hot-radar/scripts/radar.py hotspots "AI 编程" --scan
python skill/hot-radar/scripts/radar.py listen --timeout 600 --count 1
```

## 开发

```bash
pip install -e ".[dev]"
pytest
```

结构：`hotradar/sources.py`（Firecrawl 搜索）· `credibility.py`（规则信号）· `ai.py`（OpenRouter）· `monitor.py`（扫描流程）· `main.py`（API + 定时任务）· `web/`（前端，无构建步骤）
