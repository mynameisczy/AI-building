"""Search sources. For now only Firecrawl's /v2/search (web + news)."""
from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import httpx

from .config import settings


@dataclass
class SearchItem:
    title: str
    url: str
    domain: str
    snippet: str
    published: str | None  # ISO time when the source gave one
    kind: str  # "news" | "web"

    def to_dict(self) -> dict:
        return asdict(self)


_TRACKING = re.compile(r"^(utm_|spm|scm|from|share|ref$|ref_)", re.I)
_REL = re.compile(r"(\d+)\s*(second|minute|min|hour|day|week|month)s?\s+ago", re.I)
_UNITS = {"second": 1, "minute": 60, "min": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000}


def normalize_url(url: str) -> str:
    """Canonical form used for de-duplication: no tracking params, fragment, or trailing slash."""
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)])
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", query, ""))


REDIRECT_DOMAIN = "google 跳转"


def domain_of(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    if host in ("google.com", "news.google.com") and parts.path.startswith(("/goto", "/url", "/rss/articles", "/articles")):
        return REDIRECT_DOMAIN  # Google News hides the original publisher behind an opaque redirect
    return host


def parse_published(text: str | None, now: datetime | None = None) -> str | None:
    """Firecrawl news dates look like '3 hours ago'; turn them into ISO timestamps."""
    if not text:
        return None
    now = now or datetime.now(timezone.utc)
    m = _REL.search(text)
    if m:
        seconds = int(m.group(1)) * _UNITS[m.group(2).lower()]
        return (now - timedelta(seconds=seconds)).isoformat(timespec="seconds")
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def _clean(text: str | None) -> str:
    text = (text or "").replace("\\[", "[").replace("\\]", "]")
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)  # markdown images -> nothing
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # markdown links -> text
    text = re.sub(r"https?://\S+", "", text)  # bare URLs add noise to summaries
    text = re.sub(r"[#*`>]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_search_response(payload: dict) -> list[SearchItem]:
    items: list[SearchItem] = []
    data = payload.get("data") or {}
    for kind in ("news", "web"):
        for raw in data.get(kind) or []:
            url = raw.get("url")
            title = _clean(raw.get("title"))
            if not url or not title or title.startswith(("http://", "https://")):
                continue
            items.append(SearchItem(
                title=title[:300],
                url=url,
                domain=domain_of(url),
                snippet="" if JUNK_SNIPPET.search(raw.get("snippet") or raw.get("description") or "")
                else _clean(raw.get("snippet") or raw.get("description"))[:600],
                published=parse_published(raw.get("date")),
                kind=kind,
            ))
    return items


class SearchError(RuntimeError):
    pass


JUNK_SNIPPET = re.compile(r"no information is available for this page|we would like to show you a description|"
                          r"enable javascript|access denied|just a moment", re.I)


class RateLimiter:
    """Keep under Firecrawl's requests-per-minute cap (free plans allow ~10/min)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(1, per_minute)
        self.stamps: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.stamps and now - self.stamps[0] >= 60:
                    self.stamps.popleft()
                if len(self.stamps) < self.per_minute:
                    self.stamps.append(now)
                    return
                await asyncio.sleep(60 - (now - self.stamps[0]) + 0.2)


limiter = RateLimiter(settings.firecrawl_rpm)


async def firecrawl_search(query: str, limit: int | None = None, recency: str = "qdr:d") -> list[SearchItem]:
    """Search web + news for the last day. Raises SearchError on failure."""
    if not settings.firecrawl_api_key:
        raise SearchError("未配置 FIRECRAWL_API_KEY")
    body = {
        "query": query[:500],
        "limit": limit or settings.search_limit,
        "sources": ["news", "web"],
        "tbs": recency,
        "ignoreInvalidURLs": True,
    }
    resp = None
    for attempt in range(3):
        await limiter.wait()
        try:
            async with httpx.AsyncClient(timeout=70) as client:
                resp = await client.post(
                    f"{settings.firecrawl_base_url}/search",
                    json=body,
                    headers={"Authorization": f"Bearer {settings.firecrawl_api_key}"},
                )
        except httpx.HTTPError as exc:
            raise SearchError(f"Firecrawl 请求失败：{exc.__class__.__name__}") from exc
        if resp.status_code != 429:
            break
        await asyncio.sleep(20 * (attempt + 1))  # per-minute quota: wait for the window to roll over
    if resp.status_code == 429:
        raise SearchError("Firecrawl 请求过于频繁（超出每分钟额度），下个周期会自动重试")
    if resp.status_code == 402:
        raise SearchError("Firecrawl 额度已用完，请到 firecrawl.dev 充值或等待额度重置")
    if resp.status_code in (401, 403):
        raise SearchError("Firecrawl key 无效或无权限")
    if resp.status_code != 200:
        raise SearchError(f"Firecrawl 返回 {resp.status_code}：{resp.text[:160]}")
    payload = resp.json()
    if not payload.get("success", True):
        raise SearchError(f"Firecrawl 搜索失败：{str(payload.get('error', '未知错误'))[:160]}")
    return parse_search_response(payload)
