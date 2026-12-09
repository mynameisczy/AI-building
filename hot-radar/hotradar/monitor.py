"""The two scan jobs: keyword monitoring (F1) and scope hotspot discovery (F2)."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from . import ai, db
from .config import settings
from .credibility import should_notify
from .events import bus
from .sources import SearchError, SearchItem, firecrawl_search, normalize_url

log = logging.getLogger("hotradar.monitor")

_locks: dict[tuple[str, int], asyncio.Lock] = {}


def _lock(kind: str, owner_id: int) -> asyncio.Lock:
    return _locks.setdefault((kind, owner_id), asyncio.Lock())


def is_running(kind: str, owner_id: int) -> bool:
    lock = _locks.get((kind, owner_id))
    return bool(lock and lock.locked())


def _start_scan(kind: str, owner_id: int) -> int:
    scan_id = db.execute("INSERT INTO scans(kind, owner_id, started_at, status) VALUES (?,?,?, 'running')",
                         (kind, owner_id, db.now_iso()))
    bus.publish("scan", {"kind": kind, "owner_id": owner_id, "status": "running", "scan_id": scan_id})
    return scan_id


def _finish_scan(scan_id: int, kind: str, owner_id: int, status: str, found: int = 0, notified: int = 0, error: str | None = None) -> dict:
    db.execute("UPDATE scans SET finished_at=?, status=?, found=?, notified=?, error=? WHERE id=?",
               (db.now_iso(), status, found, notified, error, scan_id))
    table = "keywords" if kind == "keyword" else "scopes"
    db.execute(f"UPDATE {table} SET last_scan_at=? WHERE id=?", (db.now_iso(), owner_id))
    result = {"kind": kind, "owner_id": owner_id, "status": status, "scan_id": scan_id,
              "found": found, "notified": notified, "error": error}
    bus.publish("scan", result)
    return result


async def scan_keyword(keyword_id: int) -> dict:
    """Search a keyword, judge new results, store them, push the ones that pass the bar."""
    kw = db.one("SELECT * FROM keywords WHERE id=?", (keyword_id,))
    if not kw:
        raise KeyError(keyword_id)
    async with _lock("keyword", keyword_id):
        scan_id = _start_scan("keyword", keyword_id)
        try:
            results = await firecrawl_search(kw["term"])
        except SearchError as exc:
            return _finish_scan(scan_id, "keyword", keyword_id, "error", error=str(exc))

        known = {r["fingerprint"] for r in db.rows("SELECT fingerprint FROM alerts WHERE keyword_id=?", (keyword_id,))}
        baseline = kw["last_scan_at"] is None  # first scan: record what already exists, don't page the user
        fresh: list[SearchItem] = []
        seen: set[str] = set()
        for item in results:
            fp = normalize_url(item.url)
            if fp in known or fp in seen:
                continue
            seen.add(fp)
            fresh.append(item)

        # Recent items already stored for this keyword help cross-check new ones.
        recent = [SearchItem(r["title"], r["url"], r["domain"], r["snippet"] or "", r["published"], "stored")
                  for r in db.rows("SELECT * FROM alerts WHERE keyword_id=? ORDER BY found_at DESC LIMIT 40", (keyword_id,))]
        verdicts, judged_by, ai_error = await ai.judge_items(kw["term"], fresh, context=recent + results)

        notified = 0
        for item, verdict in zip(fresh, verdicts):
            notify = should_notify(verdict, settings.notify_threshold, settings.notify_min_importance) and not baseline
            alert_id = db.execute(
                """INSERT OR IGNORE INTO alerts(keyword_id, fingerprint, title, url, domain, snippet, published, found_at,
                   relevant, authenticity, confidence, importance, summary, reason, judged_by, corroboration, notified, baseline)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (keyword_id, normalize_url(item.url), item.title, item.url, item.domain, item.snippet, item.published,
                 db.now_iso(), int(verdict["relevant"]), verdict["authenticity"], verdict["confidence"],
                 verdict["importance"], verdict["summary"], verdict["reason"], verdict.get("judged_by", judged_by),
                 verdict["corroboration"], int(notify), int(baseline)),
            )
            if notify:
                notified += 1
                alert = db.one("SELECT a.*, k.term FROM alerts a JOIN keywords k ON k.id=a.keyword_id WHERE a.id=?", (alert_id,))
                bus.publish("alert", alert)
        return _finish_scan(scan_id, "keyword", keyword_id, "ok", found=len(fresh), notified=notified,
                            error=f"AI 判断失败，已改用规则：{ai_error}" if ai_error else None)


async def scan_scope(scope_id: int) -> dict:
    """Collect the last day's news around a scope and rank it into a hotspot board."""
    scope = db.one("SELECT * FROM scopes WHERE id=?", (scope_id,))
    if not scope:
        raise KeyError(scope_id)
    async with _lock("scope", scope_id):
        scan_id = _start_scan("scope", scope_id)
        queries, _ = await ai.expand_scope(scope["name"])
        outcomes = []
        for q in queries:  # one at a time: the rate limiter paces them
            try:
                outcomes.append(await firecrawl_search(q, limit=8))
            except SearchError as exc:
                outcomes.append(exc)
        items: list[SearchItem] = []
        seen: set[str] = set()
        errors = []
        for outcome in outcomes:
            if isinstance(outcome, Exception):
                if str(outcome) not in errors:
                    errors.append(str(outcome))
                continue
            for item in outcome:
                fp = normalize_url(item.url)
                if fp not in seen:
                    seen.add(fp)
                    items.append(item)
        if not items:
            return _finish_scan(scan_id, "scope", scope_id, "error", error="；".join(errors) or "没有搜到内容")

        hotspots, judged_by, ai_error = await ai.cluster_hotspots(scope["name"], items)
        created = db.now_iso()
        for rank, h in enumerate(hotspots, 1):
            db.execute(
                """INSERT INTO hotspots(scope_id, scan_id, rank, title, summary, heat, authenticity, sources, judged_by, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (scope_id, scan_id, rank, h["title"], h["summary"], h["heat"], h["authenticity"],
                 json.dumps(h["sources"], ensure_ascii=False), judged_by, created),
            )
        note = "；".join(filter(None, [f"AI 聚类失败，已改用规则：{ai_error}" if ai_error else "",
                                       f"部分查询失败：{errors[0]}" if errors else ""])) or None
        result = _finish_scan(scan_id, "scope", scope_id, "ok", found=len(hotspots), error=note)
        bus.publish("hotspots", {"scope_id": scope_id, "scan_id": scan_id})
        return result


def latest_hotspots(scope_id: int) -> list[dict]:
    last = db.one("SELECT MAX(scan_id) AS s FROM hotspots WHERE scope_id=?", (scope_id,))
    if not last or last["s"] is None:
        return []
    return [db.hotspot_from_row(r) for r in
            db.rows("SELECT * FROM hotspots WHERE scope_id=? AND scan_id=? ORDER BY rank", (scope_id, last["s"]))]


def _recently_scanned(last: str | None, interval_min: int) -> bool:
    """Skip a scheduled run when a manual/initial scan happened within the last half interval."""
    if not last:
        return False
    return datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(minutes=interval_min / 2)


async def scan_all_keywords() -> None:
    for kw in db.rows("SELECT id, last_scan_at FROM keywords WHERE enabled=1"):
        if _recently_scanned(kw["last_scan_at"], settings.keyword_interval_min):
            continue
        if not is_running("keyword", kw["id"]):
            try:
                await scan_keyword(kw["id"])
            except Exception:  # keep the schedule alive whatever one keyword does
                log.exception("keyword scan %s failed", kw["id"])


async def scan_all_scopes() -> None:
    for scope in db.rows("SELECT id, last_scan_at FROM scopes WHERE enabled=1"):
        if _recently_scanned(scope["last_scan_at"], settings.hotspot_interval_min):
            continue
        if not is_running("scope", scope["id"]):
            try:
                await scan_scope(scope["id"])
            except Exception:
                log.exception("scope scan %s failed", scope["id"])
