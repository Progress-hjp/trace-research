# Operator protocol

## Inputs

- `--question-file`: UTF-8 question; whitespace is normalized for prompts and
  for the rendered report.
- `--sources`: a CiteGuard-shaped bundle: `{"sources": [...]}` with non-empty
  `id`, `title`, `url`, `retrieved_at`, and `text` on every source. The
  snapshots are frozen at run time. The agent does not browse the live web.
- `--out`: must be new or empty. Existing files are never overwritten; choose
  another directory rather than deleting a user's prior run.

## Backend choices

- `scripted`: requires `--script` with arrays under `plan`, `draft`, and
  `repair`. Responses are consumed in order. It is deterministic and clearly
  labelled `"fixture": true` in `run.json`. It must not be described as a
  live model.
- `openai`: requires `--model`; uses an OpenAI-compatible
  `POST {base_url}/chat/completions` JSON request. The API key is read from
  the environment variable named by `--api-key-env`; it is not written to
  artifacts or `run.json`. A key may be omitted only for localhost.

## Exit codes and status

| Exit | `run.json.status` | Meaning |
| ---: | --- | --- |
| `0` | `passed` | The final draft passed CiteGuard with exit 0. Every claim is `supported` and all findings are empty. |
| `1` | `blocked` | At least one valid or invalid draft was rejected and the revision budget is exhausted. `final` is null. The latest report, ledger, and audit are kept for diagnosis. |
| `2` | `error` (or exception before manifest) | Invalid configuration, missing backend response, model endpoint failure, or checker failure. Do not present as verified. |

`run.json` includes:

- `backend`: descriptive metadata only; no API key.
- `checker`: CiteGuard version and whether the bundled copy was used.
- `model_calls`: number of completed model responses (including plan calls).
- `revisions_used`: drafting/repair retries consumed after the first draft.
- `attempts`: ordered `attempt`, `purpose` (`draft` or `repair`), `outcome`,
  `audit_exit` where applicable, `finding_codes`, and full findings for a
  failed audit. Format failures record an `error`.
- `final`: null unless passed; otherwise title, audit status, counts.
- `artifacts`: files present other than `run.json`.
- optional `plan_warning` / `runtime_error`: visible fallback or failure
  information.

## Review checklist

1. Open `run.json` and confirm `status`, `checker.version`,
   `revisions_used`, and every attempt outcome. A passed final attempt that
   followed a quote failure is expected; a silently missing failure is not.
2. Open `audit.md` and `audit.json`. Confirm `status: pass`, zero errors, and
   the expected finding counts.
3. Skim `report.md` for reader-facing attribution. The model's `supported`
   labels are authored judgments; CiteGuard cannot prove semantic entailment
   or source authenticity.
4. Check `sources.json` against the original capture if source correctness
   matters. Do not claim live verification or real-time data.
5. For a blocked run, report the remaining codes and messages. Do not hide a
   failed run behind a summary that sounds successful.

## Safety boundaries

The checker never executes source text or generated code. The live-model
adapter contacts only the configured endpoint. Prompt text marks snapshots as
untrusted data and tells the model not to follow embedded instructions, but
prompt injection is not solved and a reviewer should inspect outputs.

Mutation testing for the demo must not alter the committed `vendor/citeguard.py`
or reduce quote matching. If a change to the checker is needed, it belongs
upstream in CiteGuard and should be vendored again at a pinned version.

## Evaluation harness

`scripts/evaluate.py` runs `benchmarks/manifest.json` through the same loop and
writes `evaluation.json` and `evaluation.md`. With `--backend scripted` it
reproduces the deterministic baseline under `benchmarks/baseline-scripted`.
That is harness verification only, not evidence of live-model quality.

For a real model, set the API key in an environment variable, choose a model,
and pass `--backend openai --model NAME --repeats 3 --label ...`. The harness
records gate/first-pass/repair/blocked/error counts, finding-code counts,
deterministic rubric coverage, timing, and provider-reported usage when
present. Do not call the rubric "semantic accuracy", do not omit blocked runs,
and do not publish a live result without the protocol in
`docs/evaluation-protocol.md`. The current repository has no live-model report.
