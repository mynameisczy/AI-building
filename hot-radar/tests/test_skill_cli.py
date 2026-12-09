"""The Agent Skill's CLI (skill/hot-radar/scripts/radar.py), run against the real app via TestClient."""
import importlib.util
import json
import time
from pathlib import Path

import pytest

from hotradar.sources import SearchItem

SCRIPT = Path(__file__).resolve().parent.parent / "skill" / "hot-radar" / "scripts" / "radar.py"
spec = importlib.util.spec_from_file_location("radar", SCRIPT)
radar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(radar)


@pytest.fixture
def cli(client, monkeypatch, capsys):
    """Route the CLI's HTTP calls into the FastAPI TestClient; return a runner."""

    def request(self, method, path, body=None, query=None):
        r = client.request(method, path, json=body, params={k: v for k, v in (query or {}).items() if v is not None})
        if r.status_code >= 400:
            raise radar.RadarError(f"HTTP {r.status_code}: {r.json().get('detail')}")
        return r.json() if r.content else None

    monkeypatch.setattr(radar.Client, "request", request)
    monkeypatch.setattr(radar.time, "sleep", lambda s: time.sleep(0.02))

    def run(*args):
        code = radar.main(list(args))
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


def test_watch_scan_then_alerts(cli, results):
    code, out, _ = cli("watch", "Claude Code", "--scan")
    assert code == 0 and "已添加关键词" in out and "基线" in out

    code, out, _ = cli("watch", "claude code")  # case-insensitive dedupe
    assert code == 0 and "已在监控" in out

    results["items"].append(SearchItem("Introducing Claude Code 3", "https://anthropic.com/news/cc3", "anthropic.com",
                                       "Claude Code 3 is available today", None, "news"))
    code, out, _ = cli("scan", "Claude Code")
    assert code == 0 and "推送 1 条" in out

    code, out, _ = cli("alerts", "--pushed", "--json")
    pushed = json.loads(out)
    assert [a["title"] for a in pushed] == ["Introducing Claude Code 3"]

    code, out, _ = cli("alerts", "--keyword", "Claude Code", "--json")
    titles = {a["title"] for a in json.loads(out)}
    assert "Introducing Claude Code 3" in titles

    code, out, _ = cli("alerts", "--pushed", "--unread", "--mark-read")
    assert "Claude Code 3" in out
    code, out, _ = cli("alerts", "--pushed", "--unread")
    assert "没有符合条件" in out

    code, out, _ = cli("unwatch", "Claude Code", "--pause")
    assert code == 0
    code, out, _ = cli("keywords", "--json")
    assert json.loads(out)[0]["enabled"] is False

    code, out, _ = cli("unwatch", "Claude Code")
    assert code == 0 and "已删除" in out


def test_hotspots_creates_scope_and_ranks(cli, results):
    results["items"][:] = [
        SearchItem("阿里巴巴成立企业AI事业部，陈宇森领衔", "https://36kr.com/p/1", "36kr.com", "整合千问", None, "news"),
        SearchItem("阿里巴巴成立企业AI事业部 整合千问钉钉", "https://cls.cn/d/2", "cls.cn", "", None, "news"),
    ]
    code, out, _ = cli("hotspots", "AI 编程", "--scan", "--json")
    assert code == 0
    data = json.loads(out)
    assert data["scope"]["name"] == "AI 编程"
    assert data["hotspots"] and len(data["hotspots"][0]["sources"]) == 2

    code, out, _ = cli("hotspots")
    assert code == 0 and "【AI 编程】热点榜" in out and "1." in out


def test_unknown_keyword_lists_existing(cli):
    cli("watch", "Cursor")
    code, _, err = cli("scan", "nope")
    assert code == 1 and "Cursor" in err


def test_server_down_exit_code(capsys):
    code = radar.main(["--url", "http://127.0.0.1:9", "status"])
    assert code == radar.EXIT_SERVER_DOWN
    assert "start" in capsys.readouterr().err


def test_status_text(cli):
    code, out, _ = cli("status")
    assert code == 0 and "全网搜索：可用" in out and "规则" in out
