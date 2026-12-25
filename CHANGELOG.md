# Changelog

All notable changes to ResearchMind are documented in this file.

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- GitHub Actions CI for the supported Python runtime, tests, and Ruff checks.
- MIT licensing and contributor/release instructions.
- Documentation for the current research workflow, source-reading behavior, and limitations.

### Changed

- README now describes existing features and GitHub/release workflows without unsupported performance or accuracy claims.
- CI is configured for both `master` (the repository's current default branch) and `main` to support a future branch transition.

### Security

- CI uses read-only repository permissions and does not receive API credentials.
- Ignore local dotenv variants and database/cache artifacts from version control.

### Planned (not yet implemented)

- Add source publication dates and richer citation metadata.
- Build evaluation datasets for factual grounding and source quality.
- Add cancellable runs and a background job queue for larger deployments.
- Offer PostgreSQL and Redis options for multi-instance hosting.
- Add OAuth and account recovery.
