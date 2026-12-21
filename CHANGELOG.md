# Changelog

All notable changes are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-21

### Added

- Manifest-based evaluation runner for TraceResearch with repeated runs,
  gate/first-pass/repair/blocked/error metrics, finding-code counts, and
  deterministic rubric coverage checks.
- Diagnostic suite with one real-WHO-source brief and three fictional policy
  briefs, plus a committed scripted baseline report.
- Optional provider token-usage tracking and harness-measured timing for live
  OpenAI-compatible endpoints.
- Evaluation protocol, benchmarks documentation, and 14 new tests (53 total).

## [1.0.1] - 2026-12-21

### Fixed

- Enforced LF line endings for text files with `.gitattributes` so Windows
  clones satisfy the deterministic-demo test.
- Made the demo comparison normalize CRLF/LF before comparing artifacts, so
  the test is robust across Git checkout settings.

## [1.0.0] - 2026-12-21

### Added

- Evidence-first TraceResearch agent loop: advisory planning, structured
  drafting, CiteGuard audit gate, bounded feedback-driven repair, and clear
  passed/blocked/error outcomes.
- Dependency-free OpenAI-compatible `/chat/completions` adapter that reads
  credentials from an environment variable and never logs them.
- Deterministic scripted backend and a real-WHO-source demo where one wrong
  number in a quotation triggers `QUOTE_NOT_FOUND`, repair, and a passing
  second audit.
- Self-contained output artifacts: report, claim ledger, sources, plan,
  question, CiteGuard audit JSON/Markdown, and `run.json` attempt history.
- Pinned vendored CiteGuard 1.1.0 checker (MIT) for standalone offline use.
- 39 standard-library tests, including local mock HTTP transport tests and a
  byte-for-byte reproducibility check for the committed demo.
- Operator skill, protocol reference, and CI for Python 3.10, 3.12, and 3.13.
