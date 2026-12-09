from datetime import datetime, timezone

from hotradar.sources import REDIRECT_DOMAIN, domain_of, normalize_url, parse_published, parse_search_response


def test_parse_real_firecrawl_response(search_payload):
    items = parse_search_response(search_payload)
    assert len(items) == 12
    news = [i for i in items if i.kind == "news"]
    assert news[0].title.startswith("新一代AI编程模型GLM5.2")
    assert news[0].domain == "intl.cloud.baidu.com"
    assert news[0].published  # "15 hours ago" became a timestamp
    web = [i for i in items if i.kind == "web"]
    assert all("](" not in i.snippet for i in web)  # markdown links stripped


def test_parse_skips_url_titles_and_missing_fields():
    payload = {"data": {"web": [
        {"url": "https://claude.ai/api/x", "title": "https://claude.ai/api/organizations"},
        {"title": "no url"},
        {"url": "https://ok.com/a", "title": "OK"},
    ]}}
    assert [i.title for i in parse_search_response(payload)] == ["OK"]


def test_parse_published_relative_and_absolute():
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    assert parse_published("3 hours ago", now) == "2026-12-09T09:00:00+00:00"
    assert parse_published("1 day ago", now) == "2026-12-08T12:00:00+00:00"
    assert parse_published("2026-12-01") == "2026-12-01T00:00:00+00:00"
    assert parse_published(None) is None
    assert parse_published("yesterday-ish") is None


def test_normalize_url_drops_tracking_and_variants():
    a = normalize_url("https://m.sohu.com/a/1?scm=10001&spm=x&id=7#top")
    b = normalize_url("http://www.sohu.com/a/1/?id=7&utm_source=feed")
    assert a == b == "https://sohu.com/a/1?id=7"


def test_google_redirects_are_marked_hidden():
    assert domain_of("https://www.google.com/goto?url=CAESabc") == REDIRECT_DOMAIN
    assert domain_of("https://www.google.com/search?q=x") == "google.com"
