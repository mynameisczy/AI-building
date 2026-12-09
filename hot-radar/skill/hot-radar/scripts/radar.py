#!/usr/bin/env python3
"""HotRadar command-line client for AI agents.

Talks to a running HotRadar server over its HTTP API. Uses only the Python
standard library, so it runs anywhere Python 3.9+ is available.

    python radar.py status
    python radar.py watch "GPT-6" --scan
    python radar.py alerts --keyword GPT-6
    python radar.py hotspots "AI 编程" --scan
    python radar.py listen --timeout 600

Server address: --url, or the HOTRADAR_URL environment variable
(default http://127.0.0.1:8000). Add --json to any command for raw JSON.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8000"
CREDIBLE = {"confirmed", "likely"}
AUTH_LABEL = {
    "confirmed": "已证实", "likely": "大概率真", "unverified": "待核实",
    "rumor": "传闻", "fake": "假冒/不实",
}
EXIT_SERVER_DOWN = 3


class RadarError(Exception):
    pass


class ServerDown(RadarError):
    pass


# ---------------------------------------------------------------- HTTP

class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def request(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            try:
                detail = json.loads(detail).get("detail", detail)
            except (ValueError, AttributeError):
                pass
            raise RadarError(f"HTTP {e.code}: {detail}") from None
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise ServerDown(f"无法连接 HotRadar 服务 {self.base}（{getattr(e, 'reason', e)}）") from None

    def get(self, path, **query):
        return self.request("GET", path, query=query or None)

    def post(self, path, body=None):
        return self.request("POST", path, body=body if body is not None else {})

    def patch(self, path, body):
        return self.request("PATCH", path, body=body)

    def delete(self, path):
        return self.request("DELETE", path)


# ---------------------------------------------------------------- lookups

def find_keyword(c: Client, ref: str) -> dict:
    items = c.get("/api/keywords")
    for k in items:
        if str(k["id"]) == ref or k["term"].lower() == ref.lower():
            return k
    names = "、".join(k["term"] for k in items) or "（无）"
    raise RadarError(f"没有找到关键词 “{ref}”。当前监控：{names}")


def find_scope(c: Client, ref: str) -> dict:
    items = c.get("/api/scopes")
    for s in items:
        if str(s["id"]) == ref or s["name"].lower() == ref.lower():
            return s
    names = "、".join(s["name"] for s in items) or "（无）"
    raise RadarError(f"没有找到领域 “{ref}”。当前领域：{names}")


def wait_for_scan(c: Client, kind: str, owner_id: int, started_after: int, timeout: float) -> dict:
    """Poll /api/scans until a scan of this owner newer than `started_after` finishes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for s in c.get("/api/scans", limit=50):
            if s["kind"] == kind and s["owner_id"] == owner_id and s["id"] > started_after and s["finished_at"]:
                return s
        time.sleep(2)
    raise RadarError(f"等待扫描超时（{int(timeout)} 秒），扫描仍在后台进行，稍后再查结果")


def last_scan_id(c: Client) -> int:
    scans = c.get("/api/scans", limit=1)
    return scans[0]["id"] if scans else 0


def run_scan(c: Client, kind: str, owner_id: int, timeout: float) -> dict:
    """Start a scan (or join the one already running) and wait for its result."""
    path = f"/api/{'keywords' if kind == 'keyword' else 'scopes'}/{owner_id}/scan"
    before = last_scan_id(c)
    if c.post(path).get("status") == "already_running":
        mine = [s for s in c.get("/api/scans", limit=50) if s["kind"] == kind and s["owner_id"] == owner_id]
        running = [s["id"] for s in mine if not s["finished_at"]]
        if running:
            before = min(running) - 1
        elif mine:  # it finished between the two calls
            return mine[0]
    return wait_for_scan(c, kind, owner_id, before, timeout)


def is_credible(a: dict) -> bool:
    return bool(a["relevant"]) and a["authenticity"] in CREDIBLE


# ---------------------------------------------------------------- output

def out_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def fmt_alert(a: dict) -> str:
    label = AUTH_LABEL.get(a["authenticity"], a["authenticity"])
    flags = []
    if a.get("notified"):
        flags.append("已推送")
    if a.get("baseline"):
        flags.append("基线")
    flag = f" [{' '.join(flags)}]" if flags else ""
    lines = [
        f"#{a['id']} [{a['term']}] {label} · 置信 {a['confidence']:.2f} · 重要度 {a['importance']}/5{flag}",
        f"  {a['title']}",
        f"  {a['url']}",
    ]
    if a.get("summary"):
        lines.append(f"  摘要：{a['summary']}")
    if a.get("reason"):
        lines.append(f"  判定：{a['reason']}（{a.get('judged_by', '')}）")
    lines.append(f"  来源 {a['domain']} · 发布 {a.get('published') or '未知'} · 发现 {a['found_at']}")
    return "\n".join(lines)


def fmt_hotspot(h: dict) -> str:
    label = AUTH_LABEL.get(h.get("authenticity", ""), h.get("authenticity", ""))
    lines = [f"{h['rank']:>2}. {h['title']}  热度 {h['heat']} · {label}"]
    if h.get("summary"):
        lines.append(f"    {h['summary']}")
    for s in (h.get("sources") or [])[:3]:
        lines.append(f"    - {s.get('title', '')} {s.get('url', '')}")
    return "\n".join(lines)


def fmt_scan(s: dict) -> str:
    text = f"扫描 #{s['id']} {s['status']}：新发现 {s['found']} 条，推送 {s['notified']} 条"
    if s.get("error"):
        text += f"\n  注意：{s['error']}"
    return text


# ---------------------------------------------------------------- commands

def cmd_status(c, a):
    s = c.get("/api/status")
    if a.json:
        return out_json(s)
    print(f"服务：{c.base}  正常")
    print(f"AI 辨假：{'开启 · ' + s['model'] if s['ai_enabled'] else '关闭（仅规则判断）'}")
    print(f"全网搜索：{'可用' if s['search_enabled'] else '未配置 FIRECRAWL_API_KEY'}")
    print(f"监控关键词 {s.get('keywords', 0)} 个（每 {s['keyword_interval_min']} 分钟），"
          f"热点领域 {s.get('scopes', 0)} 个（每 {s['hotspot_interval_min']} 分钟）")
    print(f"未读告警 {s.get('unread', 0)} 条，今日推送 {s.get('alerts_today', 0)} 条，今日抓取 {s.get('found_today', 0)} 条")
    print(f"下次关键词扫描 {s.get('next_keyword_scan') or '-'}；下次热点扫描 {s.get('next_hotspot_scan') or '-'}")


def cmd_keywords(c, a):
    items = c.get("/api/keywords")
    if a.json:
        return out_json(items)
    if not items:
        return print("还没有监控关键词。用 `watch 关键词` 添加。")
    for k in items:
        state = "扫描中" if k["scanning"] else ("启用" if k["enabled"] else "暂停")
        print(f"#{k['id']} {k['term']}  [{state}]  命中 {k['hits']}/{k['total']}  "
              f"上次扫描 {k['last_scan_at'] or '从未'}  最近命中 {k['last_hit_at'] or '-'}")


def cmd_watch(c, a):
    before = last_scan_id(c)
    try:
        k, created = find_keyword(c, a.term), False  # case-insensitive, unlike the server
    except RadarError:
        k, created = c.post("/api/keywords", {"term": a.term}), True  # the server starts a baseline scan itself
    if not created and not k["enabled"]:
        k = c.patch(f"/api/keywords/{k['id']}", {"enabled": True})
    result = {"keyword": k, "created": created}
    if a.scan:
        result["scan"] = (wait_for_scan(c, "keyword", k["id"], before, a.timeout) if created
                          else run_scan(c, "keyword", k["id"], a.timeout))
    if a.json:
        return out_json(result)
    print(f"{'已添加' if created else '已在监控'}关键词 #{k['id']} {k['term']}")
    if a.scan:
        print(fmt_scan(result["scan"]))
        if created:
            print("这是首次扫描（基线），不会推送通知；用 `alerts --keyword` 查看可信结果。")


def cmd_unwatch(c, a):
    k = find_keyword(c, a.term)
    if a.pause:
        c.patch(f"/api/keywords/{k['id']}", {"enabled": False})
        msg = f"已暂停关键词 #{k['id']} {k['term']}"
    else:
        c.delete(f"/api/keywords/{k['id']}")
        msg = f"已删除关键词 #{k['id']} {k['term']} 及其告警"
    return out_json({"ok": True, "keyword": k["term"]}) if a.json else print(msg)


def cmd_scan(c, a):
    if a.scope:
        s = find_scope(c, a.target)
        kind, oid, name = "scope", s["id"], s["name"]
    else:
        k = find_keyword(c, a.target)
        kind, oid, name = "keyword", k["id"], k["term"]
    scan = run_scan(c, kind, oid, a.timeout)
    return out_json(scan) if a.json else print(f"[{name}] " + fmt_scan(scan))


def cmd_alerts(c, a):
    kid = find_keyword(c, a.keyword)["id"] if a.keyword else None
    view = "notified" if a.pushed else "all"
    items = c.get("/api/alerts", view=view, keyword_id=kid, limit=300)
    if not (a.pushed or a.everything):
        items = [x for x in items if is_credible(x) and x["confidence"] >= a.min_confidence]
    if a.since:
        items = [x for x in items if x["found_at"] >= a.since]
    if a.unread:
        items = [x for x in items if not x["read"]]
    items = items[: a.limit]
    if a.mark_read:
        for x in items:
            c.post(f"/api/alerts/{x['id']}/read")
    if a.json:
        return out_json(items)
    if not items:
        return print("没有符合条件的告警。")
    print("\n\n".join(fmt_alert(x) for x in items))


def cmd_scopes(c, a):
    items = c.get("/api/scopes")
    if a.json:
        return out_json(items)
    if not items:
        return print("还没有热点领域。用 `add-scope 领域名` 添加。")
    for s in items:
        state = "扫描中" if s["scanning"] else ("启用" if s["enabled"] else "暂停")
        print(f"#{s['id']} {s['name']}  [{state}]  上次扫描 {s['last_scan_at'] or '从未'}")


def cmd_add_scope(c, a):
    try:
        s, created = find_scope(c, a.name), False
    except RadarError:
        s, created = c.post("/api/scopes", {"name": a.name}), True
    return out_json({"scope": s, "created": created}) if a.json else \
        print(f"{'已添加' if created else '已存在'}领域 #{s['id']} {s['name']}")


def cmd_remove_scope(c, a):
    s = find_scope(c, a.name)
    c.delete(f"/api/scopes/{s['id']}")
    return out_json({"ok": True}) if a.json else print(f"已删除领域 #{s['id']} {s['name']}")


def cmd_hotspots(c, a):
    created, before = False, last_scan_id(c)
    if a.scope:
        try:
            s = find_scope(c, a.scope)
        except RadarError:
            if not a.scan:
                raise
            s, created = c.post("/api/scopes", {"name": a.scope}), True  # server scans new scopes itself
    else:
        scopes = c.get("/api/scopes")
        if not scopes:
            raise RadarError("还没有热点领域。用 `hotspots 领域名 --scan` 创建并扫描。")
        s = scopes[0]
    scan = None
    if created:
        scan = wait_for_scan(c, "scope", s["id"], before, a.timeout)
    elif a.scan:
        scan = run_scan(c, "scope", s["id"], a.timeout)
    data = c.get(f"/api/scopes/{s['id']}/hotspots")
    data["hotspots"] = data["hotspots"][: a.limit]
    if a.json:
        return out_json(data)
    print(f"【{s['name']}】热点榜")
    if scan:
        print(fmt_scan(scan))
    elif data.get("last_scan"):
        print(f"数据来自 {data['last_scan']['finished_at'] or '进行中的扫描'}")
    if not data["hotspots"]:
        return print("暂无热点。加 --scan 立即扫描一次。")
    print()
    print("\n\n".join(fmt_hotspot(h) for h in data["hotspots"]))


def cmd_listen(c, a):
    """Stream live events; print each pushed alert as it arrives."""
    deadline = time.monotonic() + a.timeout if a.timeout else None
    req = urllib.request.Request(c.base + "/api/events", headers={"Accept": "text/event-stream"})
    got = 0
    try:
        resp = urllib.request.urlopen(req, timeout=30)
    except (urllib.error.URLError, ConnectionError) as e:
        raise ServerDown(f"无法连接 HotRadar 服务 {c.base}（{getattr(e, 'reason', e)}）") from None
    if not a.json:
        print(f"正在监听实时告警{'，最长 %d 秒' % a.timeout if a.timeout else ''}……", flush=True)
    event, data = "message", []
    with resp:
        for raw in resp:
            if deadline and time.monotonic() > deadline:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line == "":
                if data and event in ("alert", "hotspots", "scan") and (event == "alert" or a.all_events):
                    payload = json.loads("\n".join(data))
                    if a.json:
                        print(json.dumps({"event": event, "data": payload}, ensure_ascii=False), flush=True)
                    elif event == "alert":
                        print("\n" + fmt_alert(payload), flush=True)
                    else:
                        print(f"\n[{event}] {json.dumps(payload, ensure_ascii=False)}", flush=True)
                    if event == "alert":
                        got += 1
                        if a.count and got >= a.count:
                            break
                event, data = "message", []
    if not a.json:
        print(f"\n监听结束，收到 {got} 条告警。")


def project_dir() -> Path | None:
    env = os.environ.get("HOTRADAR_HOME")
    candidates = [Path(env)] if env else []
    candidates.append(Path(__file__).resolve().parents[3])  # hot-radar/skill/hot-radar/scripts/radar.py
    for p in candidates:
        if (p / "hotradar" / "main.py").is_file():
            return p
    return None


def cmd_start(c, a):
    try:
        c.get("/api/status")
        return print(f"HotRadar 已在运行：{c.base}")
    except ServerDown:
        pass
    home = project_dir()
    if not home:
        raise RadarError("找不到 HotRadar 项目目录。设置环境变量 HOTRADAR_HOME 指向包含 hotradar/ 的目录。")
    parsed = urllib.parse.urlparse(c.base)
    py = home / ".venv" / "bin" / "python"
    python = str(py) if py.exists() else sys.executable
    log = home / "data" / "server.log"
    log.parent.mkdir(exist_ok=True)
    cmd = [python, "-m", "uvicorn", "hotradar.main:app",
           "--host", parsed.hostname or "127.0.0.1", "--port", str(parsed.port or 8000)]
    with open(log, "ab") as fh:
        subprocess.Popen(cmd, cwd=home, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(30):
        time.sleep(1)
        try:
            c.get("/api/status")
            return print(f"HotRadar 已启动：{c.base}（日志 {log}）")
        except ServerDown:
            continue
    raise RadarError(f"服务没有在 30 秒内启动，查看日志 {log}")


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="radar", description="HotRadar 热点雷达命令行（供 AI Agent 使用）")
    p.add_argument("--url", default=os.environ.get("HOTRADAR_URL", DEFAULT_URL), help="服务地址")
    p.add_argument("--json", action="store_true", help="输出原始 JSON")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出原始 JSON")
    sub = p.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser
    sub.add_parser = lambda *a, **kw: _add(*a, parents=[common], **kw)  # --json works after the subcommand too

    sub.add_parser("status", help="服务状态与统计").set_defaults(fn=cmd_status)
    sub.add_parser("start", help="后台启动本地 HotRadar 服务").set_defaults(fn=cmd_start)
    sub.add_parser("keywords", help="列出监控关键词").set_defaults(fn=cmd_keywords)

    s = sub.add_parser("watch", help="添加监控关键词")
    s.add_argument("term")
    s.add_argument("--scan", action="store_true", help="添加后立即扫描并等待完成")
    s.add_argument("--timeout", type=float, default=180)
    s.set_defaults(fn=cmd_watch)

    s = sub.add_parser("unwatch", help="删除（或 --pause 暂停）关键词")
    s.add_argument("term", help="关键词或 id")
    s.add_argument("--pause", action="store_true")
    s.set_defaults(fn=cmd_unwatch)

    s = sub.add_parser("scan", help="立即扫描一个关键词（或 --scope 领域）并等待完成")
    s.add_argument("target", help="关键词/领域名或 id")
    s.add_argument("--scope", action="store_true")
    s.add_argument("--timeout", type=float, default=180)
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("alerts", help="查看告警（默认：AI 判定可信且相关的内容）")
    s.add_argument("--keyword", help="只看某个关键词")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--pushed", action="store_true", help="只看已推送通知的告警")
    g.add_argument("--everything", action="store_true", help="包括被判为假冒/传闻/无关的内容")
    s.add_argument("--min-confidence", type=float, default=0.7)
    s.add_argument("--since", help="只看此时间之后发现的（ISO 时间，如 2026-12-09T00:00）")
    s.add_argument("--unread", action="store_true")
    s.add_argument("--mark-read", action="store_true", help="把列出的告警标为已读")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_alerts)

    sub.add_parser("scopes", help="列出热点领域").set_defaults(fn=cmd_scopes)
    s = sub.add_parser("add-scope", help="添加热点领域")
    s.add_argument("name")
    s.set_defaults(fn=cmd_add_scope)
    s = sub.add_parser("remove-scope", help="删除热点领域")
    s.add_argument("name")
    s.set_defaults(fn=cmd_remove_scope)

    s = sub.add_parser("hotspots", help="查看领域热点榜")
    s.add_argument("scope", nargs="?", help="领域名或 id（默认第一个）")
    s.add_argument("--scan", action="store_true", help="先扫描再返回（领域不存在则自动创建）")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--timeout", type=float, default=300)
    s.set_defaults(fn=cmd_hotspots)

    s = sub.add_parser("listen", help="实时监听推送告警")
    s.add_argument("--timeout", type=float, default=300, help="最长监听秒数，0 为不限")
    s.add_argument("--count", type=int, default=0, help="收到 N 条告警后退出")
    s.add_argument("--all-events", action="store_true", help="同时输出扫描与热点更新事件")
    s.set_defaults(fn=cmd_listen)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    client = Client(args.url)
    try:
        args.fn(client, args)
    except ServerDown as e:
        print(f"错误：{e}\n先运行 `python {Path(__file__).name} start` 启动服务。", file=sys.stderr)
        return EXIT_SERVER_DOWN
    except RadarError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
