"""FastAPI app: REST API, SSE stream, scheduler, static front end."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, HTTPException
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, monitor
from .config import ROOT, settings
from .events import bus

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
scheduler = AsyncIOScheduler(timezone="UTC")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if settings.scheduler_enabled:
        now = datetime.now(timezone.utc)
        scheduler.add_job(monitor.scan_all_keywords, "interval", minutes=settings.keyword_interval_min,
                          id="keywords", max_instances=1, coalesce=True, next_run_time=now + timedelta(seconds=20))
        scheduler.add_job(monitor.scan_all_scopes, "interval", minutes=settings.hotspot_interval_min,
                          id="scopes", max_instances=1, coalesce=True, next_run_time=now + timedelta(seconds=40))
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="HotRadar 热点雷达", lifespan=lifespan)
_background: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


def _next_run(job_id: str) -> str | None:
    job = scheduler.get_job(job_id) if scheduler.running else None
    return job.next_run_time.isoformat() if job and job.next_run_time else None


# ------------------------------------------------------------------ status

@app.get("/api/status")
def status() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    counts = db.one(
        """SELECT (SELECT COUNT(*) FROM alerts WHERE notified=1 AND read=0) AS unread,
                  (SELECT COUNT(*) FROM alerts WHERE notified=1 AND found_at >= ?) AS alerts_today,
                  (SELECT COUNT(*) FROM alerts WHERE found_at >= ?) AS found_today,
                  (SELECT COUNT(*) FROM keywords WHERE enabled=1) AS keywords,
                  (SELECT COUNT(*) FROM scopes WHERE enabled=1) AS scopes""",
        (today, today),
    )
    return {
        "ai_enabled": settings.ai_enabled,
        "model": settings.openrouter_model if settings.ai_enabled else None,
        "search_enabled": bool(settings.firecrawl_api_key),
        "keyword_interval_min": settings.keyword_interval_min,
        "hotspot_interval_min": settings.hotspot_interval_min,
        "notify_threshold": settings.notify_threshold,
        "next_keyword_scan": _next_run("keywords"),
        "next_hotspot_scan": _next_run("scopes"),
        "listeners": bus.count,
        **(counts or {}),
    }


# ------------------------------------------------------------------ keywords

class TermIn(BaseModel):
    term: str = Field(min_length=1, max_length=80)


class ToggleIn(BaseModel):
    enabled: bool


def _keyword_view(row: dict) -> dict:
    stats = db.one(
        """SELECT COUNT(*) AS total, SUM(notified) AS hits,
                  MAX(CASE WHEN notified=1 THEN found_at END) AS last_hit_at
           FROM alerts WHERE keyword_id=?""", (row["id"],))
    return {**row, "enabled": bool(row["enabled"]), "total": stats["total"] or 0, "hits": stats["hits"] or 0,
            "last_hit_at": stats["last_hit_at"], "scanning": monitor.is_running("keyword", row["id"])}


@app.get("/api/keywords")
def list_keywords() -> list[dict]:
    return [_keyword_view(r) for r in db.rows("SELECT * FROM keywords ORDER BY created_at DESC")]


@app.post("/api/keywords", status_code=201)
async def add_keyword(body: TermIn) -> dict:
    term = " ".join(body.term.split())
    if db.one("SELECT id FROM keywords WHERE term=?", (term,)):
        raise HTTPException(409, "这个关键词已经在监控了")
    kid = db.execute("INSERT INTO keywords(term, created_at) VALUES (?,?)", (term, db.now_iso()))
    _spawn(monitor.scan_keyword(kid))  # baseline scan right away
    return _keyword_view(db.one("SELECT * FROM keywords WHERE id=?", (kid,)))


@app.patch("/api/keywords/{kid}")
def toggle_keyword(kid: int, body: ToggleIn) -> dict:
    if not db.execute("UPDATE keywords SET enabled=? WHERE id=?", (int(body.enabled), kid)):
        raise HTTPException(404, "关键词不存在")
    return _keyword_view(db.one("SELECT * FROM keywords WHERE id=?", (kid,)))


@app.delete("/api/keywords/{kid}", status_code=204)
def delete_keyword(kid: int) -> None:
    if not db.execute("DELETE FROM keywords WHERE id=?", (kid,)):
        raise HTTPException(404, "关键词不存在")


@app.post("/api/keywords/{kid}/scan", status_code=202)
async def scan_keyword_now(kid: int) -> dict:
    if not db.one("SELECT id FROM keywords WHERE id=?", (kid,)):
        raise HTTPException(404, "关键词不存在")
    if monitor.is_running("keyword", kid):
        return {"status": "already_running"}
    _spawn(monitor.scan_keyword(kid))
    return {"status": "started"}


# ------------------------------------------------------------------ alerts

@app.get("/api/alerts")
def list_alerts(keyword_id: int | None = None, view: str = "notified", limit: int = 60) -> list[dict]:
    """view: notified (pushed alerts) | all (everything found, including filtered-out items)."""
    where, params = [], []
    if keyword_id:
        where.append("a.keyword_id=?")
        params.append(keyword_id)
    if view == "notified":
        where.append("a.notified=1")
    sql = "SELECT a.*, k.term FROM alerts a JOIN keywords k ON k.id=a.keyword_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY a.found_at DESC, a.importance DESC LIMIT ?"
    params.append(max(1, min(limit, 300)))
    return db.rows(sql, tuple(params))


@app.post("/api/alerts/read-all")
def read_all() -> dict:
    return {"updated": db.execute("UPDATE alerts SET read=1 WHERE read=0")}


@app.post("/api/alerts/{aid}/read")
def read_one(aid: int) -> dict:
    return {"updated": db.execute("UPDATE alerts SET read=1 WHERE id=?", (aid,))}


# ------------------------------------------------------------------ scopes / hotspots

class ScopeIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _scope_view(row: dict) -> dict:
    return {**row, "enabled": bool(row["enabled"]), "scanning": monitor.is_running("scope", row["id"])}


@app.get("/api/scopes")
def list_scopes() -> list[dict]:
    return [_scope_view(r) for r in db.rows("SELECT * FROM scopes ORDER BY created_at")]


@app.post("/api/scopes", status_code=201)
async def add_scope(body: ScopeIn) -> dict:
    name = " ".join(body.name.split())
    if db.one("SELECT id FROM scopes WHERE name=?", (name,)):
        raise HTTPException(409, "这个领域已经添加过了")
    sid = db.execute("INSERT INTO scopes(name, created_at) VALUES (?,?)", (name, db.now_iso()))
    _spawn(monitor.scan_scope(sid))
    return _scope_view(db.one("SELECT * FROM scopes WHERE id=?", (sid,)))


@app.patch("/api/scopes/{sid}")
def toggle_scope(sid: int, body: ToggleIn) -> dict:
    if not db.execute("UPDATE scopes SET enabled=? WHERE id=?", (int(body.enabled), sid)):
        raise HTTPException(404, "领域不存在")
    return _scope_view(db.one("SELECT * FROM scopes WHERE id=?", (sid,)))


@app.delete("/api/scopes/{sid}", status_code=204)
def delete_scope(sid: int) -> None:
    if not db.execute("DELETE FROM scopes WHERE id=?", (sid,)):
        raise HTTPException(404, "领域不存在")


@app.post("/api/scopes/{sid}/scan", status_code=202)
async def scan_scope_now(sid: int) -> dict:
    if not db.one("SELECT id FROM scopes WHERE id=?", (sid,)):
        raise HTTPException(404, "领域不存在")
    if monitor.is_running("scope", sid):
        return {"status": "already_running"}
    _spawn(monitor.scan_scope(sid))
    return {"status": "started"}


@app.get("/api/scopes/{sid}/hotspots")
def scope_hotspots(sid: int) -> dict:
    scope = db.one("SELECT * FROM scopes WHERE id=?", (sid,))
    if not scope:
        raise HTTPException(404, "领域不存在")
    last_scan = db.one("SELECT * FROM scans WHERE kind='scope' AND owner_id=? ORDER BY id DESC LIMIT 1", (sid,))
    return {"scope": _scope_view(scope), "last_scan": last_scan, "hotspots": monitor.latest_hotspots(sid)}


@app.get("/api/scans")
def recent_scans(limit: int = 20) -> list[dict]:
    return db.rows("SELECT * FROM scans ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),))


# ------------------------------------------------------------------ live events

@app.get("/api/events", response_class=EventSourceResponse)
async def events() -> AsyncIterable[ServerSentEvent]:
    queue = bus.subscribe()
    try:
        yield ServerSentEvent(event="hello", data={"ai_enabled": settings.ai_enabled}, retry=5000)
        while True:
            try:
                event, data = await asyncio.wait_for(queue.get(), timeout=20)
                yield ServerSentEvent(event=event, data=data)
            except asyncio.TimeoutError:
                yield ServerSentEvent(comment="ping")
    finally:
        bus.unsubscribe(queue)


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
