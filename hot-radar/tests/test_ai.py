import json

import httpx
import pytest

from hotradar import ai
from hotradar.config import settings
from hotradar.sources import SearchItem, parse_search_response


def completion(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture
def ai_on(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")


@pytest.fixture
def ai_off(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "")


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_chat_json_sends_schema_and_parses(ai_on):
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return completion('```json\n{"queries": ["a", "b"]}\n```')

    out = await ai.chat_json("sys", "user", "queries", ai.QUERIES_SCHEMA, client=mock_client(handler))
    assert out == {"queries": ["a", "b"]}
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["model"] == settings.openrouter_model
    assert seen["body"]["models"][0] == settings.openrouter_model  # fallback chain starts with the primary


async def test_chat_json_falls_back_to_json_mode(ai_on):
    formats = []

    def handler(request):
        body = json.loads(request.content)
        formats.append(body["response_format"]["type"])
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, json={"error": "structured outputs not supported"})
        return completion('{"queries": ["x"]}')

    out = await ai.chat_json("sys", "user", "queries", ai.QUERIES_SCHEMA, client=mock_client(handler))
    assert out == {"queries": ["x"]} and formats == ["json_schema", "json_object"]


@pytest.mark.parametrize("code, text", [(401, "key"), (402, "额度不足"), (429, "限流"), (500, "500")])
async def test_chat_json_raises_friendly_errors(ai_on, code, text):
    with pytest.raises(ai.AIError, match=text):
        await ai.chat_json("s", "u", "n", {}, client=mock_client(lambda r: httpx.Response(code, text="x")))


async def test_judge_without_key_uses_rules(ai_off):
    items = [SearchItem("Introducing GPT-6", "https://openai.com/gpt-6", "openai.com", "", None, "web")]
    verdicts, by, err = await ai.judge_items("GPT-6", items)
    assert by == "rules" and err is None and verdicts[0]["authenticity"] == "confirmed"


async def test_judge_merges_ai_verdicts(ai_on, monkeypatch):
    items = [
        SearchItem("OpenAI 官宣 GPT-6", "https://fake-ai.top/1", "fake-ai.top", "", None, "news"),
        SearchItem("Introducing GPT-6", "https://openai.com/gpt-6", "openai.com", "", None, "web"),
    ]

    async def fake_chat(system, user, name, schema, client=None):
        assert "GPT-6" in user and "rule_signals" in user
        return {"verdicts": [{"index": 0, "relevant": True, "authenticity": "fake", "confidence": 0.9,
                              "importance": 1, "summary_zh": "冒充官方", "reason": "非官方域名冒充 OpenAI"}]}

    monkeypatch.setattr(ai, "chat_json", fake_chat)
    verdicts, by, err = await ai.judge_items("GPT-6", items)
    assert by == "ai" and err is None
    assert verdicts[0]["authenticity"] == "fake" and verdicts[0]["judged_by"] == "ai"
    assert verdicts[1]["judged_by"] == "rules"  # model skipped index 1 -> rules fill the gap


async def test_judge_falls_back_when_ai_fails(ai_on, monkeypatch):
    async def boom(*a, **k):
        raise ai.AIError("OpenRouter 返回 500")

    monkeypatch.setattr(ai, "chat_json", boom)
    items = [SearchItem("Introducing GPT-6", "https://openai.com/gpt-6", "openai.com", "", None, "web")]
    verdicts, by, err = await ai.judge_items("GPT-6", items)
    assert by == "rules" and "500" in err and len(verdicts) == 1


def test_rule_clusters_on_real_data(search_payload):
    items = parse_search_response(search_payload)
    hot = ai.rule_clusters(items)
    assert 1 <= len(hot) <= 10
    assert hot == sorted(hot, key=lambda h: h["heat"], reverse=True)
    assert all(1 <= h["heat"] <= 100 and h["sources"] for h in hot)


async def test_cluster_with_ai(ai_on, monkeypatch, search_payload):
    items = parse_search_response(search_payload)

    async def fake_chat(*a, **k):
        return {"hotspots": [
            {"title": "阿里成立企业 AI 事业部", "summary": "整合千问、钉钉、Qoder", "heat": 88, "authenticity": "confirmed", "item_indices": [1, 4]},
            {"title": "无来源", "summary": "x", "heat": 99, "authenticity": "rumor", "item_indices": [999]},
        ]}

    monkeypatch.setattr(ai, "chat_json", fake_chat)
    hot, by, _ = await ai.cluster_hotspots("AI 编程", items)
    assert by == "ai" and len(hot) == 1  # the hotspot with no valid sources is dropped
    assert len(hot[0]["sources"]) == 2
