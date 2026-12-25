"""
Tools used by the research pipeline.

Two kinds of functions live here:
  1. Agent-facing tools (decorated with @tool) — callable by an LLM tool-calling agent.
  2. Internal helpers — called directly by graph nodes (agents.py), not exposed to any LLM.
     These can return structured data (dicts/lists) since no LLM has to parse them.
"""

import copy
import io
import ipaddress
import logging
import os
import socket
import threading
import time
from collections import OrderedDict
from collections.abc import Hashable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Annotated, Generic, TypeVar
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain_core.tools import tool
from tavily import TavilyClient
from tavily.errors import (
    BadRequestError,
    ForbiddenError,
    InvalidAPIKeyError,
    KeylessUnsupportedEndpointError,
    MissingAPIKeyError,
    UsageLimitExceededError,
)
from tavily.errors import (
    TimeoutError as TavilyTimeoutError,
)
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

load_dotenv()

logger = logging.getLogger("research_pipeline.tools")

tavily_api_key = os.getenv("TAVILY_API_KEY")

if not tavily_api_key:
    raise RuntimeError(
        "TAVILY_API_KEY is missing. Add it to your .env file."
    )

tavily = TavilyClient(api_key=tavily_api_key)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

RETRYABLE_EXCEPTIONS = (
    requests.Timeout,
    requests.ConnectionError,
    TavilyTimeoutError,
)

T = TypeVar("T")


class _TTLCache(Generic[T]):
    def __init__(self, ttl_seconds: float, max_entries: int = 128):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: OrderedDict[Hashable, tuple[float, T]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> T | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= time.monotonic():
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return copy.deepcopy(value)

    def set(self, key: Hashable, value: T) -> None:
        with self._lock:
            self._entries[key] = (time.monotonic() + self.ttl_seconds, copy.deepcopy(value))
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)


_SEARCH_CACHE: _TTLCache[list[dict]] = _TTLCache(ttl_seconds=900)
_SCRAPE_CACHE: _TTLCache[dict] = _TTLCache(ttl_seconds=1800)


def _is_public_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False

    try:
        addresses = socket.getaddrinfo(parsed.hostname, None)
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return False
    except (socket.gaierror, ValueError):
        return False
    return bool(addresses)


# ──────────────────────────────────────────────────────────────────────────
# Agent-facing tool: web search
# ──────────────────────────────────────────────────────────────────────────
@tool("web_search")
def web_search(
    query: Annotated[
        str,
        "A concise search query describing the research topic.",
    ],
) -> str:
    """
    Search the web for recent and reliable information.

    Returns numbered results containing a title, URL, and content snippet.
    """
    query = query.strip()

    if not query:
        return "No search query was supplied."

    try:
        results = tavily_search_raw(query)
    except (
        BadRequestError,
        ForbiddenError,
        InvalidAPIKeyError,
        KeylessUnsupportedEndpointError,
        MissingAPIKeyError,
        TavilyTimeoutError,
        UsageLimitExceededError,
        requests.RequestException,
    ) as exc:
        logger.warning("web_search failed for query=%r: %s", query, exc)
        return f"Web search failed: {type(exc).__name__}: {exc}"

    if not results:
        return "No search results were found."

    formatted_results = []
    for index, result in enumerate(results, start=1):
        formatted_results.append(
            f"RESULT {index}\n"
            f"Title: {result['title']}\n"
            f"URL: {result['url']}\n"
            f"Snippet: {result['snippet'][:500]}"
        )

    return "\n\n---\n\n".join(formatted_results)


@retry(
    retry=retry_if_exception_type(RETRYABLE_EXCEPTIONS),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=2),
    reraise=True,
)
def tavily_search_raw(query: str, max_results: int = 5) -> list[dict]:
    """Direct (non-agent) Tavily search returning structured results with retries."""
    cache_key = (query.strip().casefold(), max_results)
    cached = _SEARCH_CACHE.get(cache_key)
    if cached is not None:
        logger.info("Search cache hit for query=%r", query)
        return cached

    response = tavily.search(
        query=query.strip(),
        search_depth="advanced",
        max_results=max_results,
        include_answer=False,
        include_raw_content="text",
        timeout=20,
    )

    results = []
    for result in response.get("results", []):
        raw_content = result.get("raw_content")
        results.append({
            "title": result.get("title", "Untitled source"),
            "url": result.get("url", ""),
            "snippet": result.get("content", "No snippet available."),
            "content": raw_content.strip()[:8_000] if isinstance(raw_content, str) else "",
            "content_type": "tavily" if isinstance(raw_content, str) and raw_content.strip() else "",
        })
    _SEARCH_CACHE.set(cache_key, results)
    return results


# ──────────────────────────────────────────────────────────────────────────
# Agent-facing tool: scrape a single URL (kept for backward-compat / agent use)
# ──────────────────────────────────────────────────────────────────────────
@tool("scrape_url")
def scrape_url(
    url: Annotated[
        str,
        "A complete HTTP or HTTPS URL copied from the search results.",
    ],
) -> str:
    """
    Download a public webpage (or PDF) and return its readable text content.
    """
    result = scrape_source(url)
    if result["error"]:
        return result["error"]
    return f"Source URL: {result['url']}\n\n{result['content']}"


# ──────────────────────────────────────────────────────────────────────────
# Internal helper: scrape one source (HTML or PDF), structured output
# ──────────────────────────────────────────────────────────────────────────
@retry(
    retry=retry_if_exception_type(RETRYABLE_EXCEPTIONS),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=2),
    reraise=True,
)
def _fetch(url: str) -> requests.Response:
    response = requests.get(
        url,
        timeout=8,
        allow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )
    response.raise_for_status()
    return response


def scrape_source(url: str, max_chars: int = 15_000) -> dict:
    """
    Fetch a URL (HTML page or PDF) and return structured content.

    Returns: {"url": str, "content": str, "content_type": str, "error": str | None}
    """
    url = url.strip()
    parsed_url = urlparse(url)

    if parsed_url.scheme not in {"http", "https"}:
        return {"url": url, "content": "", "content_type": "",
                "error": "Could not scrape URL: only HTTP and HTTPS URLs are supported."}

    if not parsed_url.netloc:
        return {"url": url, "content": "", "content_type": "",
                "error": "Could not scrape URL: the URL has no valid hostname."}

    if not _is_public_url(url):
        return {"url": url, "content": "", "content_type": "",
                "error": "Could not scrape URL: private, local, or invalid network addresses are not allowed."}

    cache_key = (url, max_chars)
    cached = _SCRAPE_CACHE.get(cache_key)
    if cached is not None:
        logger.info("Scrape cache hit for url=%s", url)
        return cached

    try:
        response = _fetch(url)
        if not _is_public_url(response.url):
            return {"url": response.url, "content": "", "content_type": "",
                    "error": "Could not scrape URL: redirects to private or local network addresses are not allowed."}
        content_type = response.headers.get("content-type", "").lower()

        if "application/pdf" in content_type or url.lower().endswith(".pdf"):
            text = _extract_pdf_text(response.content, max_chars=max_chars)
            if not text:
                return {"url": response.url, "content": "", "content_type": "pdf",
                        "error": "The PDF was downloaded, but no readable text was found."}
            result = {"url": response.url, "content": text, "content_type": "pdf", "error": None}
            _SCRAPE_CACHE.set(cache_key, result)
            return result

        if "text/html" not in content_type:
            return {"url": response.url, "content": "", "content_type": content_type,
                    "error": f"Could not scrape URL: unsupported content type ({content_type or 'unknown'})."}

        text = _extract_html_text(response.text, max_chars=max_chars)
        if not text:
            return {"url": response.url, "content": "", "content_type": "html",
                    "error": "The page was downloaded, but no readable text was found."}
        result = {"url": response.url, "content": text, "content_type": "html", "error": None}
        _SCRAPE_CACHE.set(cache_key, result)
        return result

    except requests.Timeout:
        return {"url": url, "content": "", "content_type": "", "error": "Could not scrape URL: the request timed out."}
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        return {"url": url, "content": "", "content_type": "", "error": f"Could not scrape URL: server returned HTTP {status}."}
    except requests.RequestException as exc:
        return {"url": url, "content": "", "content_type": "", "error": f"Could not scrape URL: network error: {exc}"}
    except (OSError, RuntimeError, UnicodeDecodeError, ValueError) as exc:
        return {"url": url, "content": "", "content_type": "", "error": f"Could not scrape URL: {type(exc).__name__}: {exc}"}


def _extract_html_text(html: str, max_chars: int) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "svg", "form"]):
        tag.decompose()
    text = soup.get_text(separator="\n", strip=True)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)[:max_chars]


def _extract_pdf_text(pdf_bytes: bytes, max_chars: int) -> str:
    import pdfplumber

    chunks = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages[:30]:  # cap pages for very long PDFs
            page_text = page.extract_text() or ""
            if page_text.strip():
                chunks.append(page_text.strip())
            if sum(len(c) for c in chunks) >= max_chars:
                break
    return "\n\n".join(chunks)[:max_chars]


def tavily_extract_sources(urls: list[str], max_chars: int = 8_000) -> dict[str, dict]:
    """Use Tavily's extractor as a bounded fallback for pages our scraper could not read."""
    public_urls = list(dict.fromkeys(url for url in urls if _is_public_url(url)))
    if not public_urls:
        return {}

    try:
        response = tavily.extract(
            urls=public_urls,
            extract_depth="basic",
            format="text",
            timeout=12,
        )
    except (
        BadRequestError,
        ForbiddenError,
        InvalidAPIKeyError,
        KeylessUnsupportedEndpointError,
        MissingAPIKeyError,
        TavilyTimeoutError,
        UsageLimitExceededError,
        requests.RequestException,
    ) as exc:
        message = f"Tavily extraction fallback failed: {type(exc).__name__}: {exc}"
        logger.warning("%s for %d source(s)", message, len(public_urls))
        return {
            url: {"url": url, "content": "", "content_type": "", "error": message}
            for url in public_urls
        }

    outcomes = {
        url: {
            "url": url,
            "content": "",
            "content_type": "",
            "error": "Tavily extraction returned no readable content.",
        }
        for url in public_urls
    }
    for failed in response.get("failed_results", []):
        url = failed.get("url")
        if url in outcomes and failed.get("error"):
            outcomes[url]["error"] = f"Tavily extraction failed: {failed['error']}"

    for extracted in response.get("results", []):
        url = extracted.get("url")
        content = extracted.get("raw_content") or extracted.get("content") or ""
        if url not in outcomes or not isinstance(content, str) or not content.strip():
            continue
        result = {
            "url": url,
            "content": content[:max_chars],
            "content_type": "tavily",
            "error": None,
            "scrape_note": "Direct page reading failed; content was recovered through Tavily.",
        }
        outcomes[url] = result
        _SCRAPE_CACHE.set((url, max_chars), result)
    return outcomes


# ──────────────────────────────────────────────────────────────────────────
# Internal helper: scrape several sources concurrently
# ──────────────────────────────────────────────────────────────────────────
def scrape_sources(urls: list[str], max_workers: int = 3, max_chars: int = 8_000) -> list[dict]:
    """
    Scrape multiple URLs in parallel. Failures are captured per-source, not raised,
    so one bad source never sinks the whole batch.
    """
    results: list[tuple[str, dict]] = []
    if not urls:
        return []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_url = {
            executor.submit(scrape_source, url, max_chars): url for url in urls
        }
        for future in as_completed(future_to_url):
            url = future_to_url[future]
            try:
                results.append((url, future.result()))
            except (OSError, RuntimeError, UnicodeDecodeError, ValueError, requests.RequestException) as exc:
                logger.warning("Unhandled scrape failure for %s: %s", url, exc)
                results.append(
                    (url, {"url": url, "content": "", "content_type": "", "error": str(exc)})
                )

    # Preserve original URL order for deterministic output.
    order = {url: i for i, url in enumerate(urls)}
    results.sort(key=lambda item: order[item[0]])
    return [result for _, result in results]


# ──────────────────────────────────────────────────────────────────────────
# Internal helper: citation formatting (pure logic, no LLM/network call)
# ──────────────────────────────────────────────────────────────────────────
def format_citations(sources: list[dict], style: str = "numbered") -> str:
    """
    Build a clean reference list from source metadata.

    Each source dict is expected to have at least 'url'; 'title' is optional.
    """
    if not sources:
        return "No sources were used."

    lines = []
    for i, src in enumerate(sources, start=1):
        title = src.get("title") or urlparse(src.get("url", "")).netloc or "Untitled source"
        url = src.get("url", "")
        if style == "numbered":
            lines.append(f"[{i}] {title} — {url}")
        else:
            lines.append(f"- {title} ({url})")
    return "\n".join(lines)
