# ResearchMind

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask)](https://flask.palletsprojects.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent-7C5CFF)](https://langchain-ai.github.io/langgraph/)
[![Groq](https://img.shields.io/badge/Groq-LLM-F55036)](https://groq.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![License](https://img.shields.io/badge/License-Not%20Declared-lightgrey)](#license)

**From a research question to a structured, evidence-aware report—with the work visible along the way.**

ResearchMind is a full-stack AI research assistant built with Flask, LangGraph, Groq, Tavily, and SQLite. It discovers sources, gathers available page text, drafts a report, checks claims against retrieved material, and asks a critic to review the draft before delivering the result.

Unlike a one-shot prompt, ResearchMind makes the research workflow inspectable: follow pipeline progress, open source cards and previews, review the fact-check and critique, then export or revisit the report.

> ResearchMind helps with research and first drafts; it does not replace source verification or expert judgment.

## Why ResearchMind?

General-purpose AI assistants are great for open-ended conversations. ResearchMind is designed for a more specific job: **turning a topic into a reviewable research artifact**.

| Research task | ResearchMind |
|---|---|
| Find material from more than one query | Searches the topic and recent developments in parallel |
| See what informed the draft | Shows source links, available extracted text, snippets, and read errors |
| Review claims, not just prose | Runs a fact-check against retrieved source material and a separate critic pass |
| Understand what the app is doing | Streams pipeline status and elapsed time for completed stages |
| Reuse and share the result | Saves per-account history and exports Markdown, PDF, or DOCX |
| Pick the shape of the report | Choose overview, literature review, market analysis, or technical brief |

These are workflow choices, not a claim that ResearchMind is universally more accurate or faster than every AI agent. Its goal is to make a focused research process easier to inspect, repeat, and improve.

## How it works

```text
Research topic + report preferences
                 ↓
     Parallel Tavily searches
                 ↓
 Search snippets + page text when available
                 ↓
 Parallel page/PDF reading for missing text
                 ↓
 Tavily extraction fallback for eligible public pages
                 ↓
       Structured report draft
                 ↓
 Fact-check against gathered material → Critic score
                 ↓
 One focused revision when the score is below 7/10
                 ↓
       Final report + citations
```

The dashboard streams progress as the LangGraph workflow runs. Completed stages show their elapsed time, helping identify whether search, source reading, or model review is taking longest.

## Features

- **Multi-query source discovery** — searches the topic and recent developments concurrently.
- **Search-time page text** — asks Tavily for extracted text alongside its search snippets when available.
- **Resilient source reading** — reads HTML and PDFs concurrently; tries Tavily extraction when direct reading fails for eligible public URLs.
- **Honest source status** — distinguishes readable page text from snippet-only results and shows errors such as HTTP 403 rather than hiding them.
- **Structured report formats** — overview, literature review, market analysis, and technical brief.
- **Source preferences** — balanced, academic, official, or established-news focus.
- **Evidence review** — a fact-checker compares the draft with retrieved material; a critic scores and gives feedback.
- **Bounded revision** — at most one critic-triggered revision per report.
- **Interactive report** — readable Markdown formatting, clickable citations, source previews, and dedicated fact-check/critique views.
- **Live progress and timings** — Server-Sent Events update the run status; completed stages show duration.
- **Short-lived in-process cache** — repeated searches and successfully read pages may be reused while the app process is running.
- **Research workspace** — light/dark theme, private per-account history, and Markdown/PDF/DOCX exports.
- **Security-conscious fetching** — direct scraping blocks private and local network addresses; this protection is intentional.
- **Docker-ready** — Gunicorn, persistent SQLite volume, and container health checks.

## Source-reading limitations

Some publishers block automated requests, require JavaScript, or return HTTP 403/429. Tavily may also be unable to extract a page. In those cases, ResearchMind can still show and use the search-result snippet, but it labels the source as snippet-only or displays the extraction error. It does **not** bypass private/local-network protections to force a page to load.

Coverage depends on the search and extraction providers, source availability, and model output. Always open and verify important sources—especially before using a report for academic, medical, legal, financial, or other high-stakes decisions.

## Real-world use cases

- **Students and researchers:** organize background reading and prepare a first literature-review draft.
- **Startup and product teams:** gather public information for an initial market or competitor overview.
- **Consultants and analysts:** create a traceable starting point for an industry brief.
- **Technical writers:** collect source material before preparing documentation or a technical brief.
- **Journalism and policy teams:** structure public-source background research for human review.

ResearchMind is most useful when you want a **starting report with visible source material and review steps**, not an unquestioned final answer.

## Quick start

### 1. Clone and install

```bash
git clone https://github.com/YOUR_USERNAME/researchmind.git
cd researchmind

python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure API keys

```bash
# Windows
copy .env.example .env

# macOS/Linux
cp .env.example .env
```

Add your credentials to `.env`:

```dotenv
GROQ_API_KEY=your_groq_api_key
TAVILY_API_KEY=your_tavily_api_key
SECRET_KEY=a_long_random_secret
COOKIE_SECURE=false

# Optional LangSmith tracing
LANGCHAIN_API_KEY=your_langsmith_api_key
LANGCHAIN_PROJECT=research-mind

RESEARCH_DB_PATH=research_mind.db
LOG_LEVEL=INFO
```

Generate a secret key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 3. Start the app

```bash
python app.py
```

Open [http://localhost:5000](http://localhost:5000), create an account, enter a topic, and choose a report format and source preference.

To run the terminal workflow instead:

```bash
python pipeline.py
```

## Docker

```bash
docker compose up --build
```

The app listens on `http://localhost:5000`; SQLite data is stored in the `research_data` named volume. For an HTTPS production deployment, set `COOKIE_SECURE=true`, `APP_ENV=production`, and provide a strong `SECRET_KEY` through the deployment environment.

## Architecture

```text
Flask UI ── SSE progress ── LangGraph workflow
                               │
          ┌────────────────────┴────────────────────┐
          ▼                                         ▼
 Parallel Tavily search                  Parallel source reading
          └────────────────────┬────────────────────┘
                               ▼
                    Writer → Fact-checker → Critic
                               │
                 Revise once if score is below 7
                               ▼
                     Report + citations + export
```

| File | Responsibility |
|---|---|
| `app.py` | Flask routes, authentication, SSE, history, and downloads |
| `agents.py` | LangGraph workflow, prompts, stage timing, and revision routing |
| `tools.py` | Tavily search/extraction, HTML/PDF reading, caching, and citations |
| `db.py` | Password authentication and per-account SQLite research history |
| `export.py` | Markdown, PDF, and DOCX exports |
| `pipeline.py` | Terminal-based pipeline entry point |
| `templates/` and `static/` | Web UI, themes, and client-side interactions |
| `tests/` | Focused tests for routes, graph behavior, tools, and exports |

## Tech stack

- **Backend:** Python 3.12+, Flask, Gunicorn
- **Workflow:** LangChain, LangGraph
- **Models:** Groq GPT-OSS
- **Search and extraction:** Tavily
- **Page reading:** Requests, BeautifulSoup, lxml, pdfplumber
- **Storage and authentication:** SQLite, bcrypt
- **Frontend:** HTML, CSS, vanilla JavaScript
- **Exports and observability:** fpdf2, python-docx, optional LangSmith

## Testing

```bash
pytest -q
ruff check .
python -m compileall -q .
```

Tests cover authentication and history isolation, exports, graph routing, source-reading fallbacks, private-network URL protection, CSRF validation, and Flask routes.

## Security notes

- Passwords are stored as bcrypt hashes.
- Research history is scoped to the signed-in user.
- Mutating API requests require a session CSRF token.
- Session cookies are HTTP-only and SameSite protected.
- Direct source fetching rejects private and local network addresses, including restricted redirects.
- Security headers include CSP, frame protection, and MIME-type protection.

Please report security vulnerabilities privately rather than opening a public issue.

## Roadmap

- Add source publication dates and richer citation metadata.
- Build evaluation datasets to measure factual grounding and source quality.
- Add cancellable runs and a background job queue for larger deployments.
- Offer PostgreSQL and Redis options for multi-instance hosting.
- Add OAuth and account recovery.

Contributions, bug reports, and thoughtful feature requests are welcome. Focused pull requests with tests and screenshots for UI changes are especially helpful.

## License

No license is currently declared. Add a license (for example, MIT or Apache-2.0) before redistributing or accepting external contributions under defined terms.

---

If ResearchMind looks useful, try it with a research topic, share what worked (or what didn’t), and consider giving the repository a ⭐. Stars help other builders discover the project.
