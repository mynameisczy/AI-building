import time

import pytest
from fastapi.testclient import TestClient

from hotradar import monitor
from hotradar.events import bus
from hotradar.sources import SearchItem


@pytest.fixture
def results():
    return {"items": [SearchItem("Claude Code adds background agents", "https://claude.com/blog/a", "claude.com", "", None, "web")]}


@pytest.fixture
def client(tmp_db, monkeypatch, results):
    from hotradar.config import settings
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    monkeypatch.setattr(settings, "firecrawl_api_key", "x")

    async def fake_search(query, limit=None, recency="qdr:d"):
        return list(results["items"])

    monkeypatch.setattr(monitor, "firecrawl_search", fake_search)
    from hotradar.main import app
    with TestClient(app) as c:
        yield c


def wait_scans(c, n):
    for _ in range(100):
        scans = c.get("/api/scans").json()
        if len([s for s in scans if s["status"] != "running"]) >= n:
            return scans
        time.sleep(0.02)
    raise AssertionError("scan did not finish")


def test_keyword_lifecycle_baseline_then_alert(client, results):
    r = client.post("/api/keywords", json={"term": "Claude Code"})
    assert r.status_code == 201
    kid = r.json()["id"]
    assert client.post("/api/keywords", json={"term": "Claude Code"}).status_code == 409

    wait_scans(client, 1)
    # First scan is a baseline: stored, visible under "all", but not pushed.
    assert client.get("/api/alerts").json() == []
    all_items = client.get("/api/alerts?view=all").json()
    assert len(all_items) == 1 and all_items[0]["baseline"] == 1

    # New official item on the next scan -> pushed.
    results["items"].append(SearchItem("Introducing Claude Code 3", "https://anthropic.com/news/cc3", "anthropic.com",
                                       "Claude Code 3 is available today", None, "news"))
    queue = bus.subscribe()
    assert client.post(f"/api/keywords/{kid}/scan").json()["status"] == "started"
    wait_scans(client, 2)
    pushed = client.get("/api/alerts").json()
    assert [a["title"] for a in pushed] == ["Introducing Claude Code 3"]
    assert pushed[0]["authenticity"] == "confirmed" and pushed[0]["judged_by"] == "rules"
    events = []
    while not queue.empty():
        events.append(queue.get_nowait()[0])
    bus.unsubscribe(queue)
    assert "alert" in events

    status = client.get("/api/status").json()
    assert status["unread"] == 1 and status["ai_enabled"] is False
    client.post("/api/alerts/read-all")
    assert client.get("/api/status").json()["unread"] == 0

    # Same results again -> nothing new.
    client.post(f"/api/keywords/{kid}/scan")
    scans = wait_scans(client, 3)
    assert scans[0]["found"] == 0

    assert client.patch(f"/api/keywords/{kid}", json={"enabled": False}).json()["enabled"] is False
    assert client.delete(f"/api/keywords/{kid}").status_code == 204
    assert client.get("/api/alerts?view=all").json() == []


def test_scope_hotspots(client, results):
    results["items"] += [
        SearchItem("阿里巴巴成立企业AI事业部，陈宇森领衔", "https://36kr.com/p/1", "36kr.com", "整合千问", None, "news"),
        SearchItem("阿里巴巴成立企业AI事业部 整合千问钉钉", "https://cls.cn/d/2", "cls.cn", "", None, "news"),
    ]
    sid = client.post("/api/scopes", json={"name": "AI 编程"}).json()["id"]
    wait_scans(client, 1)
    data = client.get(f"/api/scopes/{sid}/hotspots").json()
    assert data["last_scan"]["status"] == "ok"
    titles = [h["title"] for h in data["hotspots"]]
    assert any("阿里巴巴" in t for t in titles)
    ali = next(h for h in data["hotspots"] if "阿里巴巴" in h["title"])
    assert len(ali["sources"]) == 2  # the two reports were merged into one hotspot


def test_search_failure_is_reported(client, monkeypatch):
    from hotradar.sources import SearchError

    async def broken(*a, **k):
        raise SearchError("Firecrawl 返回 402：额度不足")

    monkeypatch.setattr(monitor, "firecrawl_search", broken)
    client.post("/api/keywords", json={"term": "GPT-6"})
    scans = wait_scans(client, 1)
    assert scans[0]["status"] == "error" and "402" in scans[0]["error"]


def test_static_page_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "HOTRADAR" in r.text
