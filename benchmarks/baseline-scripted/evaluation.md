# TraceResearch evaluation

**Suite:** `trace-research-gate-suite-v1`  
**Backend:** scripted deterministic fixture (not a live language model)  
**Runs:** 4  
**Max revisions:** 2  
**Checker:** CiteGuard 1.1.0

Diagnostic suite: four source-grounded briefs. One uses real WHO snapshots; three use clearly fictional policy documents to vary domain and vocabulary. Passing the gate measures citation integrity, not truth. Deterministic rubric checks are a coverage proxy, not semantic grading.

> This is a deterministic harness verification using scripted fixtures, not a live-model result.

## Summary

| Metric | Value |
| --- | ---: |
| Gate pass | 4/4 (100.0%) |
| Passed on first draft | 3/4 (75.0%) |
| Passed after repair | 1 |
| Blocked after revision budget | 0 |
| Runtime/backend errors | 0 |
| Average model calls | 2.25 |
| Average revisions | 0.25 |
| Deterministic rubric coverage | 4/4 (100.0%) |

## Runs

| Case | Repeat | Status | Model calls | Revisions | Rubric | First failure codes |
| --- | ---: | --- | ---: | ---: | --- | --- |
| `who-activity` | 1 | passed | 3 | 1 | met | QUOTE_NOT_FOUND |
| `northwind-leave` | 1 | passed | 2 | 0 | met | none |
| `helios-warranty` | 1 | passed | 2 | 0 | met | none |
| `atlas-retention` | 1 | passed | 2 | 0 | met | none |

## Reading the results

- **Gate pass** means the final CiteGuard audit found zero errors; it does not prove that sources are authentic or claims are true.
- **Deterministic rubric coverage** requires a passed gate plus source ids, a minimum supported-claim count, and keyword groups from the manifest. It is a coverage proxy, not semantic grading.
- The scripted backend is a deterministic fixture used to verify the harness. It is not evidence of live-model quality.

```json
{
  "tool": {
    "name": "trace-research-evaluation",
    "version": "1.0.0"
  },
  "suite": "trace-research-gate-suite-v1",
  "summary": {
    "runs": 4,
    "gate_passed": 4,
    "gate_pass_rate": 1.0,
    "first_pass": 3,
    "first_pass_rate": 0.75,
    "passed_after_repair": 1,
    "blocked": 0,
    "runtime_errors": 0,
    "avg_model_calls": 2.25,
    "avg_revisions": 0.25,
    "finding_code_counts": {
      "QUOTE_NOT_FOUND": 1
    },
    "rubric_evaluated": 4,
    "rubric_met": 4,
    "rubric_met_rate": 1.0
  }
}
```
