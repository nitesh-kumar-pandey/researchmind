from agents import (
    MAX_REVISIONS,
    PASS_SCORE,
    RESEARCH_FORMATS,
    _search_with_retry,
    _timed_node,
    increment_revision_node,
    route_after_critic,
    scrape_node,
    write_node,
)


def test_route_revises_a_low_score_when_revision_budget_remains():
    state = {"score": PASS_SCORE - 1, "revision_count": 0}
    assert route_after_critic(state) == "revise"


def test_route_finalizes_at_pass_score():
    state = {"score": PASS_SCORE, "revision_count": 0}
    assert route_after_critic(state) == "finalize"


def test_route_finalizes_when_revision_budget_is_exhausted():
    state = {"score": 4.0, "revision_count": MAX_REVISIONS}
    assert route_after_critic(state) == "finalize"


def test_increment_revision_node_increases_count():
    assert increment_revision_node({"revision_count": 1}) == {"revision_count": 2}


def test_source_focus_is_added_to_search_queries(monkeypatch):
    seen_queries = []

    def fake_search(query, max_results):
        assert max_results == 4
        seen_queries.append(query)
        return []

    monkeypatch.setattr("agents.tavily_search_raw", fake_search)

    _search_with_retry("climate adaptation", "academic")

    assert len(seen_queries) == 2
    assert all("peer-reviewed research" in query for query in seen_queries)


def test_writer_uses_selected_report_format(monkeypatch):
    captured = {}

    class FakeWriterChain:
        def invoke(self, values):
            captured.update(values)
            return "Draft"

    monkeypatch.setattr("agents.writer_chain", FakeWriterChain())

    write_node({
        "topic": "AI in education",
        "report_format": "literature_review",
        "sources": [],
    })

    assert captured["format_guidance"] == RESEARCH_FORMATS["literature_review"][1]


def test_scrape_node_uses_tavily_fallback_after_direct_failure(monkeypatch):
    url = "https://fallback-test.example.com/article"

    def fake_scrape_sources(urls, max_workers):
        assert urls == [url]
        assert max_workers == 3
        return [{
            "url": url,
            "content": "",
            "content_type": "",
            "error": "Could not scrape URL: the request timed out.",
        }]

    def fake_extract_sources(urls):
        assert urls == [url]
        return {
            url: {
                "url": url,
                "content": "Recovered evidence",
                "content_type": "tavily",
                "error": None,
                "scrape_note": "Recovered through Tavily.",
            }
        }

    monkeypatch.setattr(
        "agents.scrape_sources",
        fake_scrape_sources,
    )
    monkeypatch.setattr("agents.tavily_extract_sources", fake_extract_sources)

    result = scrape_node({"sources": [{"url": url, "snippet": "Search result"}]})

    assert result["sources"][0]["content"] == "Recovered evidence"
    assert result["sources"][0]["error"] is None
    assert result["sources"][0]["scrape_note"] == "Recovered through Tavily."


def test_scrape_node_keeps_search_extracted_content_without_direct_scrape(monkeypatch):
    source = {
        "url": "https://search-content.example.com/article",
        "snippet": "Short search snippet",
        "content": "Longer text extracted during search.",
        "content_type": "tavily",
    }

    def unexpected_scrape(urls, max_workers):
        raise AssertionError("Already extracted source content must not be fetched again.")

    monkeypatch.setattr("agents.scrape_sources", unexpected_scrape)

    result = scrape_node({"sources": [source]})

    assert result["sources"][0] == source


def test_timed_node_accumulates_elapsed_seconds(monkeypatch):
    timestamps = iter((1.0, 3.5))
    monkeypatch.setattr("agents.time.perf_counter", lambda: next(timestamps))

    run = _timed_node("write", lambda _: {"draft": "Report"})
    result = run({"stage_timings": {"write": 2.0}})

    assert result["stage_timings"]["write"] == 4.5
