# WHO activity demo inputs

This folder contains a reproducible, **scripted** end-to-end run for the
TraceResearch agent. It does not call a live language model.

- `question.md` asks for a brief about WHO's evidence on adult physical
  inactivity and its recommendations for adults aged 18–64.
- `sources.json` holds excerpts from two real WHO pages retrieved on
  2026-12-21:
  - S1: [WHO Physical activity fact sheet](https://www.who.int/news-room/fact-sheets/detail/physical-activity)
  - S2: [WHO Be Healthy: Physical activity](https://www.who.int/initiatives/behealthy/physical-activity)
- `script.json` is the deterministic model substitute. `plan[0]` is a plan;
  `draft[0]` deliberately writes `Thirty-two percent` in a quotation when S1
  says `Thirty-one percent`; `repair[0]` returns the corrected seven-claim
  draft after `QUOTE_NOT_FOUND`.

The committed result is in [`../who-activity-run`](../who-activity-run/run.json).
Run from the repository root:

```sh
python scripts/trace_research.py run \
  --question-file examples/who-activity/question.md \
  --sources examples/who-activity/sources.json \
  --backend scripted \
  --script examples/who-activity/script.json \
  --out runs/who-activity-demo
```

This is an evidence-integrity demonstration, not medical advice, and does
not imply WHO endorsement. The snapshots are excerpts, not full-page
archives. The upstream copy and discussion are in the
[CiteGuard WHO example](https://github.com/Progress-hjp/citeguard/tree/main/examples/who-physical-activity).
