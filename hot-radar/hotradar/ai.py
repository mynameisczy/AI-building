"""AI analysis through OpenRouter, with rule-based fallbacks when no key is set or a call fails."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

import httpx

from . import credibility as cred
from .config import settings
from .sources import SearchItem

log = logging.getLogger("hotradar.ai")

AUTHENTICITY = ["confirmed", "likely", "rumor", "fake", "clickbait"]


class AIError(RuntimeError):
    pass


def _extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AIError("模型没有返回 JSON")
    return json.loads(text[start:end + 1])


async def chat_json(system: str, user: str, name: str, schema: dict, client: httpx.AsyncClient | None = None) -> dict:
    """Ask the model for JSON matching `schema`. Falls back to plain JSON mode if the model rejects json_schema."""
    if not settings.ai_enabled:
        raise AIError("未配置 OPENROUTER_API_KEY")
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "HTTP-Referer": "https://github.com/hotradar",
        "X-Title": "HotRadar",
    }
    body = {
        "model": settings.openrouter_model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.1,
        **({"models": [settings.openrouter_model, *settings.openrouter_fallbacks]} if settings.openrouter_fallbacks else {}),
        "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
    }
    own = client is None
    client = client or httpx.AsyncClient(timeout=90)
    try:
        resp = await client.post(f"{settings.openrouter_base_url}/chat/completions", json=body, headers=headers)
        if resp.status_code == 400:  # model without structured-output support
            body["response_format"] = {"type": "json_object"}
            body["messages"][0]["content"] += "\n只输出 JSON，结构：" + json.dumps(schema, ensure_ascii=False)
            resp = await client.post(f"{settings.openrouter_base_url}/chat/completions", json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise AIError(f"OpenRouter 请求失败：{exc.__class__.__name__}") from exc
    finally:
        if own:
            await client.aclose()
    if resp.status_code == 402:
        raise AIError("OpenRouter 额度不足（付费模型需要先充值，或改用 :free 免费模型）")
    if resp.status_code == 429:
        raise AIError("OpenRouter 模型限流（免费模型每日/每分钟次数有限），本次改用规则判断")
    if resp.status_code in (401, 403):
        raise AIError("OpenRouter key 无效或无权限")
    if resp.status_code != 200:
        raise AIError(f"OpenRouter 返回 {resp.status_code}：{resp.text[:160]}")
    try:
        content = resp.json()["choices"][0]["message"]["content"]
        return _extract_json(content)
    except (KeyError, IndexError, ValueError) as exc:
        raise AIError(f"无法解析模型输出：{exc}") from exc


# ---------------------------------------------------------------- keyword verdicts

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "relevant": {"type": "boolean"},
                    "authenticity": {"type": "string", "enum": AUTHENTICITY},
                    "confidence": {"type": "number"},
                    "importance": {"type": "integer"},
                    "summary_zh": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["index", "relevant", "authenticity", "confidence", "importance", "summary_zh", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = """你是科技新闻核查编辑，服务对象是一位 AI 编程博主。用户在监控一个关键词，系统搜到了若干条内容。
逐条判断：
- relevant：内容是否真的在讲这个关键词对应的事物（仅顺带提及、同名不同物都算 false）
- authenticity：confirmed=官方或多家权威来源证实；likely=可信来源报道、尚待官方确认；rumor=传闻/单一弱来源/无法核实；
  fake=冒充官方、伪造公告、与事实明显矛盾；clickbait=标题党/营销号夸大、内容空洞或旧闻翻炒
- confidence：0~1，你对该 authenticity 判断的把握
- importance：1~5，对 AI 编程博主的新闻价值（5=重大发布或行业大事）
- summary_zh：一句中文摘要（≤60字），讲清楚发生了什么
- reason：一句中文理由，说明依据（来源、交叉印证、措辞、时间等）
给你的「规则信号」是机器统计的参考，可以推翻。今天是 {today}。"""


def _item_block(i: int, item: SearchItem, others: list[SearchItem]) -> str:
    return json.dumps({
        "index": i,
        "title": item.title,
        "domain": item.domain,
        "source_type": item.kind,
        "published": item.published,
        "snippet": item.snippet[:400],
        "rule_signals": {
            "domain_tier": cred.domain_tier(item.domain),
            "independent_sources_with_similar_title": cred.corroboration(item, others),
            "brand_impersonation": cred.impersonates_brand(item.domain),
        },
    }, ensure_ascii=False)


async def judge_items(keyword: str, items: list[SearchItem], context: list[SearchItem] | None = None) -> tuple[list[dict], str, str | None]:
    """Return (verdicts aligned with items, judged_by, error). Always returns a verdict per item."""
    pool = items + (context or [])
    rules = [cred.rule_verdict(keyword, it, pool) for it in items]
    if not items:
        return [], "rules", None
    if not settings.ai_enabled:
        return rules, "rules", None
    user = f"监控关键词：{keyword}\n待判断内容（每行一个 JSON）：\n" + "\n".join(_item_block(i, it, pool) for i, it in enumerate(items))
    system = JUDGE_SYSTEM.format(today=datetime.now(timezone.utc).date().isoformat())
    try:
        out = await chat_json(system, user, "verdicts", VERDICT_SCHEMA)
    except (AIError, ValueError) as exc:
        log.warning("AI judge failed, using rules: %s", exc)
        return rules, "rules", str(exc)
    by_index = {v.get("index"): v for v in out.get("verdicts", []) if isinstance(v, dict)}
    verdicts = []
    for i, rule in enumerate(rules):
        v = by_index.get(i)
        if not v or v.get("authenticity") not in AUTHENTICITY:
            verdicts.append({**rule, "judged_by": "rules"})
            continue
        verdicts.append({
            "relevant": bool(v["relevant"]),
            "authenticity": v["authenticity"],
            "confidence": round(max(0.0, min(float(v["confidence"]), 1.0)), 2),
            "importance": max(1, min(int(v["importance"]), 5)),
            "summary": str(v["summary_zh"])[:200],
            "reason": str(v["reason"])[:300],
            "corroboration": rule["corroboration"],
            "judged_by": "ai",
        })
    return verdicts, "ai", None


# ---------------------------------------------------------------- hotspot discovery

QUERIES_SCHEMA = {
    "type": "object",
    "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
    "required": ["queries"],
    "additionalProperties": False,
}


def rule_queries(scope: str) -> list[str]:
    return [scope, f"{scope} 最新", f"{scope} 发布", f"{scope} news"]


async def expand_scope(scope: str) -> tuple[list[str], str]:
    if not settings.ai_enabled:
        return rule_queries(scope), "rules"
    try:
        out = await chat_json(
            "你帮 AI 编程博主追热点。把用户给的领域扩展成 4 个搜索引擎查询词，中英文混合，覆盖：新产品/模型发布、开源项目、行业动态、社区热议。只输出查询词。",
            f"领域：{scope}", "queries", QUERIES_SCHEMA,
        )
        queries = [q.strip() for q in out.get("queries", []) if isinstance(q, str) and q.strip()][:5]
        return (queries or rule_queries(scope)), "ai"
    except (AIError, ValueError) as exc:
        log.warning("AI expand failed: %s", exc)
        return rule_queries(scope), "rules"


CLUSTER_SCHEMA = {
    "type": "object",
    "properties": {
        "hotspots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "heat": {"type": "integer"},
                    "authenticity": {"type": "string", "enum": AUTHENTICITY},
                    "item_indices": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["title", "summary", "heat", "authenticity", "item_indices"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["hotspots"],
    "additionalProperties": False,
}


def _source_list(items: list[SearchItem], indices: list[int]) -> list[dict]:
    seen, out = set(), []
    for i in indices:
        if 0 <= i < len(items) and items[i].url not in seen:
            seen.add(items[i].url)
            it = items[i]
            out.append({"title": it.title, "url": it.url, "domain": it.domain, "published": it.published})
    return out


def rule_clusters(items: list[SearchItem], top: int = 10) -> list[dict]:
    """Greedy grouping by headline similarity; heat from source count, credibility and recency."""
    groups: list[list[int]] = []
    for i, item in enumerate(items):
        for group in groups:
            if max(cred.similarity(item.title, items[j].title) for j in group) >= 0.3:
                group.append(i)
                break
        else:
            groups.append([i])
    now = datetime.now(timezone.utc)
    scored = []
    for group in groups:
        members = [items[i] for i in group]
        domains = {cred.base_domain(m.domain) for m in members}
        tiers = [cred.domain_tier(m.domain) for m in members]
        heat = 25 + 15 * min(len(domains) - 1, 4) + 10 * ("official" in tiers) + 6 * ("reputable" in tiers)
        hours = [(now - datetime.fromisoformat(m.published)).total_seconds() / 3600 for m in members if m.published]
        if hours:
            heat += max(0, 20 - int(min(hours)))
        heat -= 10 * all(t in ("ugc", "hidden") for t in tiers)
        lead = sorted(members, key=lambda m: ["official", "reputable", "unknown", "ugc", "hidden"].index(cred.domain_tier(m.domain)))[0]
        best_tier = cred.domain_tier(lead.domain)
        authenticity = "confirmed" if best_tier == "official" or len(domains) >= 3 else (
            "likely" if best_tier == "reputable" or len(domains) == 2 else "rumor")
        if cred.CLICKBAIT.search(lead.title) and best_tier in ("ugc", "unknown"):
            authenticity = "clickbait"
        scored.append({
            "title": lead.title,
            "summary": (lead.snippet or lead.title)[:160],
            "heat": max(1, min(heat, 100)),
            "authenticity": authenticity,
            "sources": _source_list(items, group),
        })
    scored.sort(key=lambda h: h["heat"], reverse=True)
    return scored[:top]


CLUSTER_SYSTEM = """你是 AI 编程领域的热点编辑。下面是最近 24 小时围绕某个领域搜到的内容（带编号）。
请：1) 把讲同一件事的内容合并为一个热点；2) 丢掉广告、教程软文、与领域无关或明显过时的内容；
3) 最多输出 10 个热点，按热度从高到低。heat 为 0~100 的热度分（综合：独立来源数量、来源权威度、新闻价值、时效）。
title 用中文写一个精炼的新闻标题（≤30字），summary 用中文写 1~2 句话说清楚发生了什么、为什么值得关注。
authenticity 取值同新闻核查：confirmed/likely/rumor/fake/clickbait。item_indices 列出属于这个热点的内容编号。今天是 {today}。"""


async def cluster_hotspots(scope: str, items: list[SearchItem]) -> tuple[list[dict], str, str | None]:
    if not items:
        return [], "rules", None
    if not settings.ai_enabled:
        return rule_clusters(items), "rules", None
    lines = [json.dumps({"i": i, "title": it.title, "domain": it.domain, "published": it.published,
                         "tier": cred.domain_tier(it.domain), "snippet": it.snippet[:240]}, ensure_ascii=False)
             for i, it in enumerate(items)]
    try:
        out = await chat_json(CLUSTER_SYSTEM.format(today=datetime.now(timezone.utc).date().isoformat()),
                              f"领域：{scope}\n" + "\n".join(lines), "hotspots", CLUSTER_SCHEMA)
    except (AIError, ValueError) as exc:
        log.warning("AI cluster failed, using rules: %s", exc)
        return rule_clusters(items), "rules", str(exc)
    hotspots = []
    for h in out.get("hotspots", [])[:10]:
        sources = _source_list(items, [int(i) for i in h.get("item_indices", []) if isinstance(i, int)])
        if not sources or h.get("authenticity") not in AUTHENTICITY:
            continue
        hotspots.append({
            "title": str(h["title"])[:120],
            "summary": str(h["summary"])[:300],
            "heat": max(1, min(int(h["heat"]), 100)),
            "authenticity": h["authenticity"],
            "sources": sources,
        })
    hotspots.sort(key=lambda h: h["heat"], reverse=True)
    return hotspots, "ai", None
