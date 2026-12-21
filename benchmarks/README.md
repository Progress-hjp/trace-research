# TraceResearch diagnostic suite

[`manifest.json`](manifest.json) defines the **trace-research-gate-suite-v1**
diagnostic suite used by `scripts/evaluate.py`.

| Case | Source material | Purpose |
| --- | --- | --- |
| `who-activity` | Real WHO fact sheet and Be Healthy page excerpts, retrieved 2026-12-21 | The public-source demo; its scripted first draft deliberately misspells a quoted number, so it must be repaired. |
| `northwind-leave` | Fictional employee handbook | Tests accrual/carryover/notice coverage on a policy brief. |
| `helios-warranty` | Fictional battery warranty | Tests numeric thresholds, exclusions, and coverage periods. |
| `atlas-retention` | Fictional data-retention standard | Tests several retention periods plus a legal-hold exception. |

Three cases are **clearly fictional** synthetic source documents. They diversify
vocabulary and question shape; they are not evidence about real employers or
products. The suite is small and is not a representative benchmark of
open-domain research quality.

Each case has:

- `question`: a Markdown question file;
- `sources`: CiteGuard-shaped frozen `sources.json`;
- `script`: deterministic responses for the offline test backend;
- `expected_scripted_status`: `passed` means the scripted harness should pass;
- `checks`: `min_supported_claims`, `required_source_ids`, and `term_groups`.

`checks` are transparent **coverage proxies**: the final gate must pass, the
supported ledger must cite the required sources, contain at least the minimum
number of supported claims, and include at least one listed term from every
group. They can miss valid paraphrases and cannot prove semantic truth.

## Reproduce the baseline

From the repository root:

```sh
python scripts/evaluate.py --out benchmarks/baseline-scripted
```

This uses the deterministic `scripted` backend and must produce:

```text
Gate pass: 4/4 | first pass: 3 | after repair: 1 | blocked: 0 | runtime errors: 0
Deterministic rubric coverage: 4/4
```

[`baseline-scripted/evaluation.json`](baseline-scripted/evaluation.json) and
[`evaluation.md`](baseline-scripted/evaluation.md) are committed. A test
reproduces them byte-for-byte. They verify the harness and expected scripted
behavior—not live-model quality.

To run a real OpenAI-compatible endpoint, see
[`../docs/evaluation-protocol.md`](../docs/evaluation-protocol.md). The harness
reads credentials only from an environment variable. Live runs use new output
directories; do not overwrite this baseline.
