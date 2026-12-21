# Evaluation protocol

TraceResearch can be evaluated at two different levels. Keep them separate.

1. **Scripted harness verification.** The default suite has deterministic
   responses for every case. Passing it verifies the loop, renderer, CiteGuard
   integration, repair, rubric checks, and report writer. It says nothing
   about live-model quality.
2. **Live-model evaluation.** A real OpenAI-compatible endpoint receives the
   same plan/draft/repair prompts. Reports in this mode are empirical results
   for that model, endpoint, settings, and suite on the run date. They are not
   a general ranking.

The current repository contains the first kind: the committed baseline under
`benchmarks/baseline-scripted`. It does not yet contain a live-model report.
Do not describe the scripted 4/4 baseline as a model score.

## Diagnostic suite

`benchmarks/manifest.json` has four source-grounded tasks:

- one with real WHO snapshots (`who-activity`);
- three with clearly fictional policy documents (`northwind-leave`,
  `helios-warranty`, `atlas-retention`).

It is a small gate-behavior suite with varied wording and numeric facts. It is
not a representative sample of research domains, and the three fictional
documents do not support claims about real organizations.

## Run a live evaluation

Set the key only in an environment variable. Avoid putting it in shell
history; for example, export it from your secret manager rather than typing it
inline in a shared terminal.

```sh
export OPENAI_API_KEY="your-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"   # optional
python scripts/evaluate.py \
  --backend openai \
  --model "your-model-name" \
  --repeats 3 \
  --temperature 0.2 \
  --max-revisions 2 \
  --label "model-name-2026-12-21" \
  --out reports/model-name-2026-12-21
```

For another provider, pass `--base-url URL` and `--api-key-env NAME`.
Localhost endpoints can omit a key. Each repeat for a case starts with a fresh
backend, deterministic fixture (when scripted), and new run directory. The
output directory must be new or empty.

## Metrics

- **Gate pass rate:** final CiteGuard exit 0 divided by runs. This is
  consistency of the evidence trail under the checker, not proof of truth.
- **First-draft pass count/rate:** runs that passed with zero revisions.
- **Passed after repair:** runs that needed at least one revision and passed.
- **Blocked:** valid from the model's protocol perspective, but the final audit
  still had errors when the revision budget ended. Keep it in the denominator.
- **Runtime/backend errors:** configuration/endpoint/checker failures. Report
  them rather than dropping them; a run-level `error` is not a model rejection.
- **Average model calls / revisions:** includes the planning call and every
  drafting/repair call that produced a response.
- **Finding-code counts:** number of runs whose attempts contained each code.
- **Deterministic rubric coverage:** requires a passed gate, at least the
  manifest's minimum number of supported claims, every required source id,
  and at least one listed term in each term group. This is a simple coverage
  proxy; it can reject valid paraphrases and cannot judge entailment.
- **Elapsed time:** live-mode wall clock measured by the harness; includes
  network and local checking. It is not a controlled latency benchmark.
- **Token usage:** summed only when the endpoint response includes a `usage`
  object with `prompt_tokens`/`completion_tokens`/`total_tokens`. Missing usage
  is recorded as unavailable, not guessed.

## Suggested live evaluation discipline

1. Freeze the model name, base URL, temperature, max revisions, manifest, and
   harness revision before running.
2. Use at least 3 repeats per case at the same settings. Report all planned
   runs, including blocked runs and errors. Do not remove failures as outliers.
3. Keep raw `runs/` artifacts alongside the report. Do not edit the gate or
   rubric after seeing outcomes; if you change the suite, version its name.
4. Report both gate pass rate and rubric coverage. A model can sound good while
   the gate fails, or pass the gate on a thin subset; both signals matter.
5. Inspect final claims manually for semantic support, source authenticity,
   and missing context. Automated numbers do not replace that review.
6. Disclose prompt-injection and source-quality limits. This harness cannot
   establish that a source is true or that an LLM ignored adversarial text.

## Reporting template

When publishing a live result, state the date, model/provider, endpoint base
URL without credentials, harness/release version, suite name/version, repeats,
temperature, revision budget, total runs, gate/first-pass/repair/blocked/error
counts, rubric coverage, reported tokens/cost estimate (if any), and known
limitations. The generated `evaluation.json` and `evaluation.md` contain most
of these fields; add the date, provider, and cost basis manually because the
harness deliberately does not embed wall-clock dates.
