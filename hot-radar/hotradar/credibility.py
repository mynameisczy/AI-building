"""Rule-based credibility signals.

Used two ways: as evidence handed to the AI judge, and as the whole verdict
when no OpenRouter key is configured (results are then labelled "rules").
"""
from __future__ import annotations

import re

from .sources import REDIRECT_DOMAIN, SearchItem

# Official sources of AI labs / dev platforms: a statement here is first-hand.
OFFICIAL = {
    "openai.com", "anthropic.com", "claude.com", "claude.ai", "blog.google", "deepmind.google", "ai.google.dev",
    "ai.meta.com", "about.fb.com", "microsoft.com", "blogs.microsoft.com", "github.blog", "huggingface.co",
    "mistral.ai", "x.ai", "deepseek.com", "api-docs.deepseek.com", "qwenlm.github.io", "qwen.ai", "moonshot.cn",
    "kimi.com", "zhipuai.cn", "bigmodel.cn", "z.ai", "minimaxi.com", "baichuan-ai.com", "nvidia.com",
    "developer.nvidia.com", "apple.com", "aws.amazon.com", "cursor.com", "vercel.com", "cloudflare.com",
    "developers.cloudflare.com", "alibabacloud.com", "aliyun.com", "volcengine.com", "tencent.com",
}
# Established tech media and communities: usually reliable second-hand reporting.
REPUTABLE = {
    "reuters.com", "bloomberg.com", "theverge.com", "techcrunch.com", "wired.com", "arstechnica.com",
    "venturebeat.com", "theinformation.com", "ft.com", "wsj.com", "nytimes.com", "cnbc.com", "zdnet.com",
    "engadget.com", "news.ycombinator.com", "thehackernews.com", "infoq.com", "infoq.cn", "36kr.com",
    "jiqizhixin.com", "qbitai.com", "ithome.com", "geekpark.net", "leiphone.com", "cls.cn", "caixin.com",
    "thepaper.cn", "huxiu.com", "github.com", "arxiv.org", "simonwillison.net", "latent.space",
}
# Platforms where anyone can post: weak evidence on their own.
USER_GENERATED = {
    "x.com", "twitter.com", "weibo.com", "zhihu.com", "zhuanlan.zhihu.com", "reddit.com", "medium.com",
    "csdn.net", "blog.csdn.net", "juejin.cn", "sohu.com", "163.com", "baijiahao.baidu.com", "toutiao.com",
    "bilibili.com", "youtube.com", "douyin.com", "kuku.baidu.com", "learnku.com", "jianshu.com",
}
BRANDS = {
    "openai": "openai.com", "anthropic": "anthropic.com", "claude": "claude.com", "gemini": "blog.google",
    "deepmind": "deepmind.google", "deepseek": "deepseek.com", "mistral": "mistral.ai", "huggingface": "huggingface.co",
}
CLICKBAIT = re.compile(
    r"震惊|重磅[！!]|炸裂|史诗级|颠覆|疯了|吓人|刚刚[！!]|突发[！!]|速看|必看|绝了|封神|王炸|"
    r"you won'?t believe|shocking|insane|mind[- ]?blowing|game[- ]?changer|[!！]{2,}",
    re.I,
)
RUMOR = re.compile(r"传闻|爆料|疑似|据传|网传|小道消息|泄露|曝光|rumou?r|leak(ed)?|reportedly|unconfirmed|allegedly", re.I)
# Comparison pages, explainers, price round-ups: evergreen SEO content, not news.
EVERGREEN = re.compile(r"\bvs\.?\b|对比|评测|教程|指南|入门|what you need to know|price in \d{4}|pricing & specs|"
                       r"benchmarks? (&|and) cost|how to|beginner|guide|top \d+|best .* in \d{4}", re.I)
OFFICIAL_SIGNAL = re.compile(r"官方|官宣|正式发布|announc|introducing|release notes|changelog|launch(es|ed)?", re.I)


def base_domain(domain: str) -> str:
    return domain.lower().removeprefix("www.").removeprefix("m.")


def _matches(domain: str, group: set[str]) -> bool:
    domain = base_domain(domain)
    return any(domain == d or domain.endswith("." + d) for d in group)


def domain_tier(domain: str) -> str:
    if domain == REDIRECT_DOMAIN:
        return "hidden"
    if base_domain(domain).startswith(("community.", "forum.", "forums.", "discuss.", "discord.")):
        return "ugc"  # an official forum still carries user posts
    if _matches(domain, OFFICIAL):
        return "official"
    if _matches(domain, REPUTABLE):
        return "reputable"
    if _matches(domain, USER_GENERATED):
        return "ugc"
    return "unknown"


def impersonates_brand(domain: str) -> str | None:
    """A domain that borrows a lab's name without being that lab (e.g. openai-news.xyz)."""
    d = base_domain(domain)
    for brand, real in BRANDS.items():
        if brand in d and not _matches(d, OFFICIAL | REPUTABLE | USER_GENERATED) and not d.endswith(real):
            return brand
    return None


_WORD = re.compile(r"[a-z0-9][a-z0-9.+\-]*", re.I)
_CJK = re.compile(r"[一-鿿]+")
STOP = {"the", "a", "an", "of", "and", "to", "in", "for", "on", "with", "is", "are", "new", "how", "what", "ai"}


def tokens(text: str) -> set[str]:
    """English words + Chinese bigrams; good enough for fuzzy title matching."""
    text = text.lower()
    out = {w.strip(".-") for w in _WORD.findall(text) if w not in STOP and len(w) > 1}
    for run in _CJK.findall(text):
        out.update(run[i:i + 2] for i in range(len(run) - 1)) if len(run) > 1 else out.add(run)
    return {t for t in out if t}


def similarity(a: str, b: str) -> float:
    """Dice coefficient over title tokens; needs at least 3 shared tokens to count at all."""
    ta, tb = tokens(a), tokens(b)
    shared = len(ta & tb)
    if shared < 3:
        return 0.0
    return 2 * shared / (len(ta) + len(tb))


def is_relevant(keyword: str, item: SearchItem) -> bool:
    """Every token of the keyword must appear in the title or snippet."""
    text = f"{item.title} {item.snippet}".lower()
    kw = keyword.lower().strip()
    if kw in text:
        return True
    words = [w for w in re.split(r"[\s,，]+", kw) if w]
    return all(w in text for w in words) if len(words) > 1 else False


def corroboration(item: SearchItem, others: list[SearchItem], threshold: float = 0.35) -> int:
    """How many independent domains (this one included) report a similar headline."""
    domains = {base_domain(item.domain)}
    for other in others:
        if other.domain == REDIRECT_DOMAIN:
            continue
        if other.url != item.url and similarity(item.title, other.title) >= threshold:
            domains.add(base_domain(other.domain))
    return len(domains)


TIER_BASE = {"official": 0.9, "reputable": 0.72, "unknown": 0.5, "ugc": 0.42, "hidden": 0.4}


def rule_verdict(keyword: str, item: SearchItem, others: list[SearchItem]) -> dict:
    """Score one item with rules only. Same shape as the AI verdict."""
    tier = domain_tier(item.domain)
    text = f"{item.title} {item.snippet}"
    relevant = is_relevant(keyword, item)
    corr = corroboration(item, others)
    conf = TIER_BASE[tier] + min(corr - 1, 3) * 0.08
    reasons = [{"official": "官方来源", "reputable": "权威媒体/社区", "unknown": "来源未知", "ugc": "个人/自媒体平台",
                "hidden": "原始出处被 Google 跳转链接隐藏，无法核实"}[tier]]
    if corr > 1:
        reasons.append(f"{corr} 个独立来源交叉印证")
    clickbait = bool(CLICKBAIT.search(text))
    rumor = bool(RUMOR.search(text))
    fake_brand = impersonates_brand(item.domain)
    if clickbait:
        conf -= 0.2
        reasons.append("标题党措辞")
    if rumor:
        conf -= 0.15
        reasons.append("含传闻/爆料措辞")
    evergreen = bool(EVERGREEN.search(item.title))
    if evergreen:
        conf -= 0.15
        reasons.append("对比/科普/价格类文章，不是新动态")
    if OFFICIAL_SIGNAL.search(text) and tier in ("official", "reputable"):
        conf += 0.05
    if fake_brand:
        conf = min(conf, 0.2)
        reasons.append(f"域名疑似冒充 {fake_brand}")
    if not relevant:
        reasons.insert(0, "与关键词不直接相关")
    conf = round(max(0.05, min(conf, 0.99)), 2)

    if fake_brand:
        authenticity = "fake"
    elif clickbait and tier in ("ugc", "unknown"):
        authenticity = "clickbait"
    elif conf >= 0.8:
        authenticity = "confirmed"
    elif conf >= 0.6:
        authenticity = "likely"
    else:
        authenticity = "rumor"

    importance = 3 + (tier == "official") + (corr >= 3) - (tier in ("ugc", "hidden")) - evergreen
    return {
        "relevant": relevant,
        "authenticity": authenticity,
        "confidence": conf,
        "importance": max(1, min(importance, 5)),
        "summary": (item.snippet or item.title)[:140],
        "reason": "；".join(reasons),
        "corroboration": corr,
    }


def should_notify(verdict: dict, threshold: float, min_importance: int = 2) -> bool:
    return (
        bool(verdict.get("relevant"))
        and verdict.get("authenticity") in ("confirmed", "likely")
        and float(verdict.get("confidence", 0)) >= threshold
        and int(verdict.get("importance", 3)) >= min_importance
    )
