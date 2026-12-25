from types import SimpleNamespace

import tools
from tools import _is_public_url, scrape_source


def test_private_urls_are_rejected():
    assert not _is_public_url("http://127.0.0.1/admin")
    assert not _is_public_url("http://192.168.1.10/private")
    assert not _is_public_url("http://localhost/private")


def test_scrape_source_rejects_private_url_before_request():
    result = scrape_source("http://127.0.0.1/report")
    assert result["content"] == ""
    assert "private" in result["error"].lower()


def test_search_results_are_cached(monkeypatch):
    calls = []

    def fake_search(**kwargs):
        calls.append(kwargs)
        return {"results": [{
            "title": "Title",
            "url": "https://example.com",
            "content": "Search snippet",
            "raw_content": "Extracted source text",
        }]}

    monkeypatch.setattr(tools, "tavily", SimpleNamespace(search=fake_search))

    first = tools.tavily_search_raw("researchmind cache test")
    second = tools.tavily_search_raw("researchmind cache test")

    assert first == second
    assert len(calls) == 1
    assert calls[0]["include_raw_content"] == "text"
    assert first[0]["snippet"] == "Search snippet"
    assert first[0]["content"] == "Extracted source text"


def test_successful_scrapes_are_cached(monkeypatch):
    url = "https://cache-test.example.com/article"
    calls = []
    response = SimpleNamespace(
        url=url,
        headers={"content-type": "text/html"},
        text="<html><body><p>Readable source text</p></body></html>",
    )
    monkeypatch.setattr(tools, "_is_public_url", lambda _: True)
    monkeypatch.setattr(tools, "_fetch", lambda target: calls.append(target) or response)

    first = scrape_source(url, max_chars=321)
    second = scrape_source(url, max_chars=321)

    assert first["content"] == "Readable source text"
    assert second == first
    assert calls == [url]


def test_tavily_extraction_fallback_recovers_public_page(monkeypatch):
    url = "https://fallback-test.example.com/article"
    monkeypatch.setattr(tools, "_is_public_url", lambda _: True)

    def fake_extract(**kwargs):
        assert kwargs["urls"] == [url]
        return {
            "results": [{"url": url, "raw_content": "Recovered article text"}],
            "failed_results": [],
        }

    monkeypatch.setattr(tools, "tavily", SimpleNamespace(extract=fake_extract))

    result = tools.tavily_extract_sources([url])[url]

    assert result["content"] == "Recovered article text"
    assert result["content_type"] == "tavily"
    assert result["error"] is None


def test_scrape_sources_preserves_input_order_after_redirects(monkeypatch):
    urls = [
        "https://first.example.com/article",
        "https://second.example.com/article",
    ]

    def fake_scrape(url, max_chars):
        assert max_chars == 8_000
        return {
            "url": f"{url}/redirected",
            "content": url,
            "content_type": "html",
            "error": None,
        }

    monkeypatch.setattr(tools, "scrape_source", fake_scrape)

    results = tools.scrape_sources(urls, max_workers=2)

    assert [result["content"] for result in results] == urls
