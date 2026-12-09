import asyncio
from datetime import datetime, timedelta, timezone

from hotradar import monitor, sources
from hotradar.sources import RateLimiter, parse_search_response


async def test_rate_limiter_blocks_past_quota(monkeypatch):
    clock = {"t": 1000.0}
    slept = []
    monkeypatch.setattr(sources.time, "monotonic", lambda: clock["t"])

    async def fake_sleep(sec):
        slept.append(sec)
        clock["t"] += sec

    monkeypatch.setattr(sources.asyncio, "sleep", fake_sleep)
    limiter = RateLimiter(3)
    for _ in range(3):
        await limiter.wait()
    assert slept == []
    await limiter.wait()  # 4th request in the same minute must wait for the window
    assert len(slept) == 1 and 59 < slept[0] <= 61


def test_junk_snippets_dropped():
    payload = {"data": {"web": [{"url": "https://cursor.com/x", "title": "Cursor API",
                                 "description": "No information is available for this page."}]}}
    assert parse_search_response(payload)[0].snippet == ""


def test_recently_scanned():
    now = datetime.now(timezone.utc)
    assert monitor._recently_scanned((now - timedelta(minutes=5)).isoformat(), 30)
    assert not monitor._recently_scanned((now - timedelta(minutes=20)).isoformat(), 30)
    assert not monitor._recently_scanned(None, 30)
