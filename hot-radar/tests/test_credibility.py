from hotradar import credibility as c
from hotradar.sources import REDIRECT_DOMAIN, SearchItem


def item(title, domain, snippet="", url=None):
    return SearchItem(title, url or f"https://{domain}/{abs(hash(title))}", domain, snippet, None, "news")


def test_domain_tiers():
    assert c.domain_tier("openai.com") == "official"
    assert c.domain_tier("blog.openai.com") == "official"
    assert c.domain_tier("www.theverge.com") == "reputable"
    assert c.domain_tier("zhuanlan.zhihu.com") == "ugc"
    assert c.domain_tier("random-blog.net") == "unknown"
    assert c.domain_tier("community.openai.com") == "ugc"
    assert c.domain_tier(REDIRECT_DOMAIN) == "hidden"


def test_brand_impersonation():
    assert c.impersonates_brand("openai-news.xyz") == "openai"
    assert c.impersonates_brand("claude-update.top") == "claude"
    assert c.impersonates_brand("openai.com") is None
    assert c.impersonates_brand("techcrunch.com") is None


def test_official_release_is_confirmed_and_notified():
    v = c.rule_verdict("GPT-6", item("Introducing GPT-6", "openai.com", "Today we release GPT-6"), [])
    assert v["authenticity"] == "confirmed" and v["relevant"]
    assert c.should_notify(v, 0.7)


def test_fake_domain_is_fake_and_not_notified():
    v = c.rule_verdict("GPT-6", item("OpenAI 官宣 GPT-6 免费开放", "openai-news.xyz"), [])
    assert v["authenticity"] == "fake"
    assert not c.should_notify(v, 0.7)


def test_clickbait_on_self_media_is_flagged():
    v = c.rule_verdict("Claude", item("震惊！Claude 5 炸裂发布，程序员要失业了！！", "sohu.com"), [])
    assert v["authenticity"] == "clickbait"
    assert not c.should_notify(v, 0.7)


def test_rumor_wording_lowers_confidence():
    plain = c.rule_verdict("GPT-6", item("GPT-6 release date set", "theverge.com"), [])
    rumor = c.rule_verdict("GPT-6", item("GPT-6 release date leaked, insiders say", "theverge.com"), [])
    assert rumor["confidence"] < plain["confidence"]


def test_evergreen_comparison_is_not_news():
    v = c.rule_verdict("GPT-6", item("GPT-6.1 Sol vs GPT-6 Astra: Benchmarks & Cost", "benchlm.ai"), [])
    assert not c.should_notify(v, 0.7)
    assert "不是新动态" in v["reason"]


def test_hidden_source_alone_is_not_notified():
    v = c.rule_verdict("GPT-6", item("OpenAI releases GPT-6", REDIRECT_DOMAIN), [])
    assert not c.should_notify(v, 0.7)


def test_cross_source_corroboration_raises_confidence():
    main = item("Anthropic bans use of Claude for new cryptography attacks", "unknown-site.com")
    others = [
        item("Anthropic bans Claude use for new cryptography attacks, report", "reuters.com"),
        item("Anthropic bans use of Claude to build cryptography attacks", "techcrunch.com"),
        item("Anthropic bans Claude cryptography attack research", REDIRECT_DOMAIN),  # does not count
        item("Totally unrelated headline about databases", "cnbc.com"),
    ]
    alone = c.rule_verdict("Claude", main, [])
    backed = c.rule_verdict("Claude", main, others)
    assert backed["corroboration"] == 3
    assert backed["confidence"] > alone["confidence"]


def test_relevance():
    assert c.is_relevant("Claude Code", item("Claude Code 2.0 更新", "x.com"))
    assert c.is_relevant("claude code", item("New: Claude now writes code", "x.com", "claude ... code"))
    assert not c.is_relevant("GPT-6", item("GPT-5.5 is here", "openai.com"))


def test_similarity_needs_real_overlap():
    assert c.similarity("Claude by Anthropic", "Anthropic bans use of Claude to research vulnerabilities") == 0
    assert c.similarity("阿里巴巴成立企业AI事业部，陈宇森领衔", "阿里巴巴成立企业AI事业部 整合千问") > 0.4


def test_should_notify_threshold():
    base = {"relevant": True, "authenticity": "likely", "confidence": 0.72}
    assert c.should_notify(base, 0.7)
    assert not c.should_notify({**base, "confidence": 0.69}, 0.7)
    assert not c.should_notify({**base, "relevant": False}, 0.7)
    assert not c.should_notify({**base, "authenticity": "rumor"}, 0.7)
    assert not c.should_notify({**base, "importance": 1}, 0.7)  # e.g. a docs page the AI rated unimportant
