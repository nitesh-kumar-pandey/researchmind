"""
Multi-agent research graph.

Flow:
    search  -> scrape -> write -> fact_check -> critic --(needs revision)--> write
                                                     (good enough / max revisions)--> finalize

This is a real LangGraph StateGraph (not a linear script): the critic can send the
draft back to the writer with concrete feedback, up to MAX_REVISIONS times, before
the report is finalized with a clean citation list.
"""

import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypedDict

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph

from tools import (
    format_citations,
    scrape_sources,
    tavily_extract_sources,
    tavily_search_raw,
    web_search,
)

load_dotenv()

logger = logging.getLogger("research_pipeline.agents")

MAX_REVISIONS = 1
PASS_SCORE = 7.0
SOURCES_TO_SCRAPE = 3
RESEARCH_FORMATS = {
    "overview": (
        "Research overview",
        (
            "Use Introduction, Key Findings, and Conclusion. Explain the topic clearly "
            "for an informed general reader."
        ),
    ),
    "literature_review": (
        "Literature review",
        (
            "Organize findings by research themes, compare the evidence across sources, "
            "note limitations or gaps, and conclude with the state of the evidence."
        ),
    ),
    "market_analysis": (
        "Market analysis",
        (
            "Use Market Overview, Key Trends, Competitive Landscape, Opportunities and "
            "Risks, and Conclusion. Only make market-size claims when sources support them."
        ),
    ),
    "technical_brief": (
        "Technical brief",
        (
            "Use Executive Summary, How It Works, Key Developments, Limitations, and "
            "Outlook. Define technical terms for a technically curious reader."
        ),
    ),
}
SOURCE_FOCUS_HINTS = {
    "balanced": "",
    "academic": "Prioritize peer-reviewed research, academic institutions, and scientific organizations.",
    "official": "Prioritize official government, regulator, standards-body, and primary organization sources.",
    "news": "Prioritize established news organizations and recent reporting.",
}


# ──────────────────────────────────────────────────────────────────────────
# Models
# ──────────────────────────────────────────────────────────────────────────
# Stronger model for tool-calling agents.
agent_llm = ChatGroq(model="openai/gpt-oss-120b", temperature=0, max_retries=2)

# Smaller model for cheaper fact-checking and drafting.
writer_llm = ChatGroq(model="openai/gpt-oss-20b", temperature=0, max_retries=2)


def build_search_agent():
    """Create the web-search ReAct agent (kept for CLI / standalone use)."""
    return create_agent(
        model=agent_llm,
        tools=[web_search],
        system_prompt="""
You are a web research search agent.

Your task is to find recent, reliable, and relevant sources for the user's
research topic.

Rules:
- Use the web_search tool for every research request.
- Use only the tools registered with this agent.
- Never invent tool names.
- Never write function tags or tool-call markup manually.
- Return the search results clearly.
- Preserve every source URL exactly.
- Prefer official sources, research papers, and reputable publications.
""",
    )


# ──────────────────────────────────────────────────────────────────────────
# Chains
# ──────────────────────────────────────────────────────────────────────────
writer_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are an expert research writer.

Use only the supplied research material. Write a clear, structured,
factual, and professional report. Do not invent facts or sources.

If revision feedback is supplied, address every point directly in this draft.
""",
        ),
        (
            "human",
            """
Write a detailed research report about the following topic.

Topic:
{topic}

Research gathered:
{research}

Revision feedback to address (empty if this is the first draft):
{feedback}

Requested report format:
{format_guidance}

Be detailed, factual, and professional. Do not include a Sources section —
that is generated separately.
""",
        ),
    ]
)
writer_chain = writer_prompt | writer_llm | StrOutputParser()


critic_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are a strict but constructive research critic.

Evaluate factual grounding, organization, depth, clarity, source quality,
and whether the report makes unsupported claims.
""",
        ),
        (
            "human",
            """
Review the following research report.

Report:
{report}

Fact-check notes (possible unsupported claims found by an automated check):
{fact_check_notes}

Respond in exactly this format:

Score: X/10

Strengths:
- ...
- ...

Areas to Improve:
- ...
- ...

One-line verdict:
...
""",
        ),
    ]
)
critic_chain = critic_prompt | writer_llm | StrOutputParser()


fact_check_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are a fact-checking assistant. Compare the draft report against the supplied
source material only. Do not use outside knowledge.
""",
        ),
        (
            "human",
            """
Draft report:
{draft}

Source material:
{sources}

List any specific claims in the draft that are NOT supported by the source
material above. If every claim is supported, respond with exactly:
"No unsupported claims found."

Keep it brief (max 5 bullet points).
""",
        ),
    ]
)
fact_check_chain = fact_check_prompt | writer_llm | StrOutputParser()


# ──────────────────────────────────────────────────────────────────────────
# Graph state
# ──────────────────────────────────────────────────────────────────────────
class ResearchState(TypedDict, total=False):
    topic: str
    report_format: str
    source_focus: str
    sources: list[dict]          # [{title, url, snippet, content, content_type, error}]
    draft: str
    feedback: str                # feedback the writer should address on the next pass
    fact_check_notes: str
    critique: str
    score: float | None
    revision_count: int
    stage_timings: dict[str, float]
    citations: str
    final_report: str
    log: list[str]


def _log(state: ResearchState, message: str) -> list[str]:
    entries = list(state.get("log", []))
    entries.append(message)
    logger.info(message)
    return entries


# ──────────────────────────────────────────────────────────────────────────
# Nodes
# ──────────────────────────────────────────────────────────────────────────
def _search_with_retry(topic: str, source_focus: str = "balanced") -> list[dict]:
    focus_hint = SOURCE_FOCUS_HINTS.get(source_focus, "")
    queries = (topic, f"{topic} recent developments")
    if focus_hint:
        queries = tuple(f"{query} {focus_hint}" for query in queries)

    def search(query: str) -> list[dict]:
        return tavily_search_raw(query, max_results=4)

    with ThreadPoolExecutor(max_workers=len(queries)) as executor:
        query_results = list(executor.map(search, queries))

    combined: list[dict] = []
    seen_urls = set()
    for results in query_results:
        for result in results:
            if result["url"] and result["url"] not in seen_urls:
                seen_urls.add(result["url"])
                combined.append(result)
    return combined[:5]


def _timed_node(
    name: str,
    node: Callable[[ResearchState], ResearchState],
) -> Callable[[ResearchState], ResearchState]:
    def run(state: ResearchState) -> ResearchState:
        started = time.perf_counter()
        try:
            update = node(state)
        except Exception:
            elapsed = time.perf_counter() - started
            logger.exception("Stage %s failed after %.2fs", name, elapsed)
            raise

        elapsed = time.perf_counter() - started
        timings = dict(state.get("stage_timings", {}))
        timings[name] = round(timings.get(name, 0.0) + elapsed, 2)
        update["stage_timings"] = timings
        logger.info("Stage %s completed in %.2fs", name, elapsed)
        return update

    return run


def search_node(state: ResearchState) -> ResearchState:
    topic = state["topic"]
    source_focus = state.get("source_focus", "balanced")
    results = _search_with_retry(topic, source_focus)
    return {
        "sources": results,
        "log": _log(state, f"Search: found {len(results)} candidate sources."),
    }


def scrape_node(state: ResearchState) -> ResearchState:
    sources = state.get("sources", [])
    urls = [
        source["url"]
        for source in sources
        if source.get("url") and not source.get("content")
    ][:SOURCES_TO_SCRAPE]
    scraped = scrape_sources(urls, max_workers=SOURCES_TO_SCRAPE) if urls else []
    scraped_by_url = dict(zip(urls, scraped))

    failed_urls = [
        url for url, result in scraped_by_url.items()
        if result.get("error")
    ]
    fallback_results = tavily_extract_sources(failed_urls) if failed_urls else {}

    merged = []
    for source in sources:
        url = source.get("url")
        enriched = dict(source)
        if enriched.get("content"):
            merged.append(enriched)
            continue

        scraped_result = scraped_by_url.get(url)
        if scraped_result:
            enriched["content"] = scraped_result.get("content", "")
            enriched["content_type"] = scraped_result.get("content_type", "")
            enriched["error"] = scraped_result.get("error")
            if scraped_result.get("scrape_note"):
                enriched["scrape_note"] = scraped_result["scrape_note"]
            fallback = fallback_results.get(url)
            if fallback and fallback.get("content"):
                enriched["content"] = fallback["content"]
                enriched["content_type"] = fallback["content_type"]
                enriched["error"] = None
                enriched["scrape_note"] = fallback.get(
                    "scrape_note",
                    "Direct page reading failed; content was recovered through Tavily.",
                )
            elif fallback and fallback.get("error"):
                enriched["error"] = (
                    f"{enriched['error']} {fallback['error']}"
                )
        merged.append(enriched)

    ok = sum(1 for s in merged if s.get("content"))
    return {
        "sources": merged,
        "log": _log(state, f"Scrape: successfully read {ok}/{len(urls)} sources."),
    }


def _build_research_blob(sources: list[dict]) -> str:
    parts = []
    for i, s in enumerate(sources, start=1):
        body = s.get("content") or s.get("snippet") or s.get("error") or "No content available."
        parts.append(f"SOURCE {i}: {s.get('title', 'Untitled')} ({s.get('url', '')})\n{body[:4000]}")
    return "\n\n---\n\n".join(parts)


def write_node(state: ResearchState) -> ResearchState:
    research_blob = _build_research_blob(state.get("sources", []))
    draft = writer_chain.invoke(
        {
            "topic": state["topic"],
            "research": research_blob,
            "feedback": state.get("feedback") or "None — this is the first draft.",
            "format_guidance": RESEARCH_FORMATS.get(
                state.get("report_format", "overview"),
                RESEARCH_FORMATS["overview"],
            )[1],
        }
    )
    revision_count = state.get("revision_count", 0)
    label = "Initial draft" if revision_count == 0 else f"Revision #{revision_count}"
    return {
        "draft": draft,
        "log": _log(state, f"Writer: {label} produced ({len(draft)} chars)."),
    }


def fact_check_node(state: ResearchState) -> ResearchState:
    research_blob = _build_research_blob(state.get("sources", []))
    notes = fact_check_chain.invoke({"draft": state["draft"], "sources": research_blob})
    return {
        "fact_check_notes": notes,
        "log": _log(state, "Fact-check: completed."),
    }


SCORE_PATTERN = re.compile(r"Score:\s*(\d+(?:\.\d+)?)\s*/\s*10", re.IGNORECASE)


def critic_node(state: ResearchState) -> ResearchState:
    critique = critic_chain.invoke(
        {
            "report": state["draft"],
            "fact_check_notes": state.get("fact_check_notes", "None."),
        }
    )
    match = SCORE_PATTERN.search(critique)
    score = float(match.group(1)) if match else None

    return {
        "critique": critique,
        "score": score,
        "feedback": critique,
        "log": _log(state, f"Critic: score={score if score is not None else 'unparsed'}."),
    }


def route_after_critic(state: ResearchState) -> str:
    score = state.get("score")
    revision_count = state.get("revision_count", 0)

    needs_revision = score is not None and score < PASS_SCORE and revision_count < MAX_REVISIONS
    return "revise" if needs_revision else "finalize"


def increment_revision_node(state: ResearchState) -> ResearchState:
    return {"revision_count": state.get("revision_count", 0) + 1}


def finalize_node(state: ResearchState) -> ResearchState:
    citations = format_citations(state.get("sources", []))
    final_report = f"{state['draft']}\n\n# Sources\n\n{citations}"
    return {
        "citations": citations,
        "final_report": final_report,
        "log": _log(state, "Finalize: report assembled with citations."),
    }


def build_research_graph():
    graph = StateGraph(ResearchState)

    graph.add_node("search", _timed_node("search", search_node))
    graph.add_node("scrape", _timed_node("scrape", scrape_node))
    graph.add_node("write", _timed_node("write", write_node))
    graph.add_node("fact_check", _timed_node("fact_check", fact_check_node))
    graph.add_node("critic", _timed_node("critic", critic_node))
    graph.add_node("increment_revision", increment_revision_node)
    graph.add_node("finalize", _timed_node("finalize", finalize_node))

    graph.add_edge(START, "search")
    graph.add_edge("search", "scrape")
    graph.add_edge("scrape", "write")
    graph.add_edge("write", "fact_check")
    graph.add_edge("fact_check", "critic")
    graph.add_conditional_edges(
        "critic",
        route_after_critic,
        {"revise": "increment_revision", "finalize": "finalize"},
    )
    graph.add_edge("increment_revision", "write")
    graph.add_edge("finalize", END)

    return graph.compile()


research_graph = build_research_graph()
