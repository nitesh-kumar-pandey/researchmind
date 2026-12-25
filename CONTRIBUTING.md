# Contributing to ResearchMind

Thanks for your interest in improving ResearchMind. Issues and focused pull
requests are welcome.

## Development setup

1. Fork and clone the repository.
2. Create and activate a Python 3.12 virtual environment.
3. Install dependencies with `pip install -r requirements.txt`.
4. Copy `.env.example` to `.env` and add your own Groq and Tavily API keys only
   if you need to run the live research workflow. Never commit `.env` or real
   credentials.

## Before opening a pull request

Run the same checks as GitHub Actions:

```bash
pytest -q
ruff check .
python -m compileall -q .
```

Tests should mock external services. Do not add real provider credentials to
tests or CI. For user-facing changes, include a screenshot or clear reproduction
steps in the pull request.

## Pull request guidelines

- Keep changes focused and preserve the existing Flask/LangGraph architecture.
- Add or update tests for behavior changes.
- Update README or other user documentation when behavior changes.
- Explain security-sensitive changes and avoid weakening URL/network protections.
- Use a descriptive title and summarize motivation, implementation, and validation.

## Versioning and releases

ResearchMind uses Semantic Versioning with tags in `vMAJOR.MINOR.PATCH` form.
Until a stable `1.0.0` release, `0.y.z` releases may evolve as the project
develops. The initial public development release is recommended as `v0.1.0`;
do not create the tag until the release is reviewed and approved.

For each release:

1. Review the `Unreleased` entries in `CHANGELOG.md` and move shipped changes
   under a version heading with the release date (for example,
   `## [0.1.0] - 2026-12-25`).
2. Add a fresh `## [Unreleased]` section at the top.
3. Run the test, lint, compile, and Docker checks described in the README.
4. Commit and push the release commit to the repository's default branch.
5. In GitHub, open **Releases → Draft a new release**, create/select tag
   `v0.1.0` from the default branch, and use the matching changelog section for
   the release description.
6. Review the generated page and publish it. Do not publish a release or tag
   until maintainers approve it.

### Release notes template

```markdown
## Highlights

- ...

## Changes

- ...

## Fixes and security

- ...

## Upgrade notes

- ...
```
