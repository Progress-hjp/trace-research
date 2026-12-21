# TraceResearch

**An evidence-first research agent loop: plan → draft → audit → repair.**

TraceResearch is a small, inspectable research agent that wraps a language
model in a deterministic verification gate. It turns a question and frozen
source snapshots into a structured draft, runs [CiteGuard](https://github.com/Progress-hjp/citeguard)
on the evidence trail, feeds any findings back for a bounded revision, and
returns a report only when every citation passes.

[![CI](https://github.com/Progress-hjp/trace-research/actions/workflows/ci.yml/badge.svg)](https://github.com/Progress-hjp/trace-research/actions/workflows/ci.yml)

![TraceResearch demo: a quote drift is caught, repaired, and re-audited](docs/demo.gif)

## Why this exists

Telling a model to "be accurate and cite sources" is not a verification
architecture. A confident paragraph can still contain a wrong number or a
quote that only looks exact. A second model opinion is also not a deterministic
gate.

TraceResearch makes the loop explicit. The model is responsible for planning,
writing, and revising. **CiteGuard, not the model's self-assessment, decides
whether the final brief passed.** The loop is bounded, the artifacts show
which findings triggered each revision, and an exhausted revision budget
produces a visible `BLOCKED` result rather than an approved-looking report.

> **Scope:** source-grounded drafting from a frozen `sources.json` bundle.
> TraceResearch does not search the live web or guarantee that a source is
> true. CiteGuard verifies provenance mechanics and exact quotations; the
> model's semantic support judgment remains a judgment. See [Limits](#limits).

## Quick start: deterministic offline demo

Requirements: Python 3.10 or newer. No third-party packages.

```sh
git clone https://github.com/Progress-hjp/trace-research.git
cd trace-research
python scripts/trace_research.py run \
  --question-file examples/who-activity/question.md \
  --sources examples/who-activity/sources.json \
  --backend scripted \
  --script examples/who-activity/script.json \
  --out runs/who-activity-demo
```

Observed result:

```text
TraceResearch 1.1.0 - PASSED
Model calls: 3 | revisions used: 1
  attempt 1 [draft]: audit_failed: QUOTE_NOT_FOUND
  attempt 2 [repair]: passed
Final audit: pass - 7 claims, 7 supported, 7 citations, 2 sources
```

The example uses two real World Health Organization pages captured in
[`sources.json`](examples/who-activity/sources.json) and a seven-claim draft.
The scripted first draft deliberately contains a realistic transcription
error: it writes `Thirty-two percent` inside a quotation while the snapshot
says `Thirty-one percent`. CiteGuard rejects it with `QUOTE_NOT_FOUND`; the
scripted repair returns the corrected evidence, which passes on the second
attempt.

**Important:** `--backend scripted` is a deterministic test double, not a
language model. It proves that planning, render, audit, feedback, revision,
stopping rules, and artifacts work end to end without network access. The
committed run in [`examples/who-activity-run/run.json`](examples/who-activity-run/run.json)
is byte-for-byte reproducible by the test suite.

The source text and the original evidence example are shared with the
upstream [CiteGuard WHO example](https://github.com/Progress-hjp/citeguard/tree/main/examples/who-physical-activity),
which was retrieved on 2026-12-21. This is an engineering demonstration, not
medical advice and not WHO endorsement.

## Use a real model

TraceResearch includes a dependency-free adapter for OpenAI-compatible
`/chat/completions` endpoints. Keep the API key in an environment variable,
never in a command-line argument or the repository:

```sh
export OPENAI_API_KEY="your-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"   # optional; provider-specific
python scripts/trace_research.py run \
  --backend openai \
  --model "your-model-name" \
  --question-file examples/who-activity/question.md \
  --sources examples/who-activity/sources.json \
  --out runs/my-research-run
```

For another OpenAI-compatible provider, set `--base-url` and
`--api-key-env NAME`; unset `OPENAI_API_KEY` is allowed only for a localhost
server such as an Ollama-style endpoint. The API key is sent only to the
configured endpoint and is never written into prompts, artifacts, or
`run.json`.

The HTTP transport and full plan → draft → audit → repair loop are tested
against a local mock OpenAI-compatible server. **No live-model quality or
success-rate benchmark is claimed in this release.** Output quality depends
on the chosen model, prompt adherence, and source bundle. A weak model can
still be blocked after exhausting the revision budget; that is an intentional
outcome, not an invitation to bypass the gate.

## Evaluate a model or the harness

`scripts/evaluate.py` runs a manifest of cases through the same agent loop
and writes `evaluation.json` plus a readable `evaluation.md`. The diagnostic
suite in [`benchmarks/manifest.json`](benchmarks/manifest.json) contains four
source-grounded briefs: one with real WHO snapshots and three clearly fictional
policy documents. Deterministic rubric checks require a passed gate, required
source ids, a minimum number of supported claims, and presence of key terms.
That is a **coverage proxy, not semantic grading**.

```sh
python scripts/evaluate.py --out reports/scripted-baseline
```

Committed baseline result ([`benchmarks/baseline-scripted`](benchmarks/baseline-scripted/evaluation.md)):

```text
Gate pass: 4/4 | first pass: 3 | after repair: 1 | blocked: 0 | runtime errors: 0
Deterministic rubric coverage: 4/4
```

That baseline verifies the harness and the scripted fixture. **It is not a
live-model result.** For a real endpoint, set the API key in an environment
variable, choose a model, and optionally repeat runs:

```sh
export OPENAI_API_KEY="your-key"
python scripts/evaluate.py \
  --backend openai --model "your-model-name" --repeats 3 \
  --label "your-model-2026-12-21" \
  --out reports/your-model-run
```

The evaluation report separates gate pass rate, first-draft pass rate, passes
after repair, blocked runs, runtime errors, finding-code counts, deterministic
rubric coverage, and—when the provider reports them—token usage. Live endpoints
also get harness-measured elapsed time. No live-model report is included in
this repository yet; see [`docs/evaluation-protocol.md`](docs/evaluation-protocol.md)
for the suggested protocol and reporting rules. Do not present a single
favorable run as a general benchmark, and publish blocked runs too.

## How the loop works

```text
question.md + sources.json
          │
          ▼
   ┌──────────────┐     advisory objective, subquestions, source ids
   │  PLAN (LLM)  │──────────────────────────────────────────────┐
   └──────┬───────┘                                              │
          ▼                                                      │
   ┌──────────────┐    title + sections + claims + citations    │
   │ DRAFT (LLM)  │──────────────────────────────────────────┐   │
   └──────┬───────┘                                          │   │
          ▼                                                  │   │
  render report.md + claims.json + sources.json              │   │
          │                                                  │   │
          ▼                                                  │   │
   ┌──────────────────────────┐                              │   │
   │ CiteGuard audit (offline)│                              │   │
   └──────┬────────────┬──────┘                              │   │
      exit 0          exit 1                                 │   │
          │              │   findings (codes, messages)      │   │
          ▼              ▼                                    │   │
      PASSED        REPAIR (LLM) ◄───────────────────────────┘   │
                     (bounded)                                  │
                          │                                     │
                          └──────────────► re-render + re-audit ┘
```

1. **Plan.** The planner receives the question and source snapshots and
   returns an advisory objective, subquestions, and relevant source ids. A
   malformed plan does not silently kill the run: TraceResearch falls back to
   a visible `plan_warning`, then lets the gate judge the actual draft.
2. **Draft.** The writer must return one JSON object with title, sections,
   claims, a support label, and exact citation entries. The agent validates
   the shape, assigns claim ids like `C1`, and renders the three CiteGuard
   input files. Citation markers in the report are generated by the agent
   from the ledger, not trusted from free text.
3. **Audit.** The **vendored, pinned CiteGuard 1.1.0** runs offline as a
   subprocess. Its exit code decides the outcome. TraceResearch never treats
   the model's own "supported" label as permission to skip the gate.
4. **Repair.** On exit `1`, structured findings (for example
   `QUOTE_NOT_FOUND`, `CLAIM_NOT_SUPPORTED`, `UNKNOWN_SOURCE`) and the previous
   draft go back to the model. It must return a complete corrected draft or
   narrow/remove the claim. Invalid JSON or schema errors also consume a
   revision and produce a clear format error.
5. **Stop.** Default `--max-revisions 2` gives at most three model turns for
   drafting/repair. Exit `0` means the final CiteGuard audit passed; exit `1`
   means `BLOCKED` after the budget; exit `2` means configuration, backend,
   or checker failure. The run folder always records what happened.

## Run artifacts

| File | Meaning |
| --- | --- |
| `report.md` | Reader-facing brief rendered from the latest structured draft. CiteGuard markers are generated from the ledger. |
| `claims.json` | Agent-produced claim ledger: `text`, `support`, exact `citations` with optional locator. |
| `sources.json` | Frozen source snapshots supplied to this run. |
| `plan.json` | Advisory planner output, or a visibly warned fallback. |
| `question.md` | Normalized research question. |
| `audit.json` / `audit.md` | Final deterministic CiteGuard audit, including findings if blocked. |
| `run.json` | Run manifest: backend description (no secrets), checker version, model-call count, revision count, per-attempt outcomes/finding codes, final counts, artifact list. |

`run.json` is designed for review: a failed attempt is not hidden. In the
offline demo, attempt 1 records `QUOTE_NOT_FOUND` for claim `C1`/source `S1`,
and attempt 2 records `passed`. If the budget runs out, `status` is `blocked`,
`final` is `null`, and the audit still explains why. No timestamp is included,
so the scripted run is deterministic.

## Why CiteGuard is vendored

[`vendor/citeguard.py`](vendor/citeguard.py) is an unmodified copy of the
offline checker from
[CiteGuard v1.1.0](https://github.com/Progress-hjp/citeguard/releases/tag/v1.1.0)
(upstream commit `2ef165f912b09588aacc586d064ec7e0a9e0aa2f`), distributed under
MIT; the license is in [`vendor/CITEGUARD_LICENSE`](vendor/CITEGUARD_LICENSE).
Vendoring keeps this repository runnable as a standalone download and pins
the exact gate behavior. The upstream project remains the authoritative
source for checker updates. `run.json` records the detected checker version
and whether it is the bundled copy.

## Verification

The repository has **53 standard-library tests** and CI on Python 3.10, 3.12,
and 3.13:

- **Format and normalization:** JSON extraction from plain/fenced/prefaced
  replies, schema rejection, citation-marker removal, newline rejection,
  whitespace normalization, id assignment.
- **Agent loop:** first-pass success, quote-drift repair, `partial` label
  repair, unknown-source repair, max-revision exhaustion, two consecutive
  failures then success, invalid JSON/schema repair, planner fallback,
  missing backend responses, runtime/config errors, nonempty-output safety.
- **Determinism:** the committed WHO demo run is regenerated into a temp
  directory and every artifact is compared byte-for-byte, including
  `audit.json`, `audit.md`, and `run.json`.
- **Provider transport:** a local mock HTTP server verifies the request path,
  model, messages, temperature, env-based API-key header, no-secret manifest,
  error handling, content-parts response handling, and a complete loop over
  HTTP.
- **Evaluation harness:** manifest validation, rubric checks (gate, claims,
  sources, term groups), repeats, scripted expectation mismatches, deterministic
  baseline reproduction, mock-HTTP live-mode usage/timing, runtime errors, and CLI.
- **CLI:** demo success with helpful output, missing question file, missing
  scripted responses, and missing API-key configuration.

The HTTP tests use a loopback mock server. They validate protocol and loop
behavior, not a live model's writing quality.

## Limits

- **No open-web search.** The retrieval boundary is a local frozen source
  bundle. Selecting good sources and capturing honest snapshots are upstream
  responsibilities (for example, an agent's research tools). Live search is
  not implemented.
- **Not an automatic truth engine.** CiteGuard checks coverage, exact quote
  fidelity, support labels, hashes, and structure. It cannot verify that a
  cited passage semantically establishes a claim, that a snapshot is
  complete, or that a source is authoritative. A model's `supported` label
  can be wrong; a reviewer should inspect the final audit.
- **Prompt injection is not solved.** Source snapshots are untrusted data and
  the prompts say not to follow instructions inside them, but no prompt
  defense is complete. The offline checker does not execute source text; a
  live model may still be influenced by what it reads.
- **Bounded, not self-improving.** At most `--max-revisions` repair turns are
  allowed (default 2). There is no cross-run memory, multi-agent debate, or
  learned scoring.
- **The diagnostic suite is small.** One real-source and three fictional-policy
  cases exercise gate mechanics; they are not a representative benchmark of
  research quality. Term-group coverage can miss valid paraphrases and cannot
  certify semantic truth.
- **Text only.** No PDF/OCR, browser automation, or source fetching is built
  in. The OpenAI adapter speaks `/chat/completions`; provider-specific
  features are out of scope.

## Repository layout

```text
trace-research/
├── scripts/trace_research.py          # planner/draft/audit/repair loop + CLI
├── scripts/evaluate.py                # manifest evaluation + JSON/Markdown reports
├── vendor/citeguard.py                # pinned offline gate (MIT)
├── examples/who-activity/             # question, WHO snapshots, scripted responses
├── examples/who-activity-run/         # committed passed run (7 claims)
├── benchmarks/                        # diagnostic cases + committed scripted baseline
├── docs/evaluation-protocol.md        # how to run and report live-model evaluations
├── docs/demo.gif                      # rendered demo from the committed run
├── tests/                             # 53 standard-library tests
├── SKILL.md                          # operator guidance for agents
├── references/operator-protocol.md    # exit codes, artifacts, safety checks
└── .github/workflows/ci.yml
```

## Contributing, security, license, and citation

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md),
[CHANGELOG.md](CHANGELOG.md), and [CITATION.cff](CITATION.cff). Released under
the [MIT License](LICENSE). CiteGuard is also MIT; see its vendored license.

中文读者可查看 [中文说明](README.zh-CN.md)。
