# Security policy

## Reporting

Use GitHub's private vulnerability reporting on this repository (**Security →
Report a vulnerability**). Include the affected version and a minimal
synthetic reproduction. Do not send real credentials, private reports, or
private source text.

## Design and trust boundaries

- Source snapshots, model replies, and generated drafts are untrusted data.
  TraceResearch never executes source text or generated code.
- The checker is a local subprocess with arguments fixed by the agent. It
  does not accept shell fragments. The model endpoint is the only network
  destination and is contacted only for `--backend openai`.
- API keys come from an environment variable. They are not written to
  `run.json` or included in prompts. `run.json` stores a sanitized base URL
  and the environment variable name only.
- Output directories must be new or empty, so a run does not overwrite prior
  artifacts.

## What is not guaranteed

- Prompt injection is not solved. Snapshots or model output can contain
  adversarial text; the prompts mark snapshots as data, but a live model may
  still be influenced. Review outputs before acting on them.
- A passing audit proves internal citation consistency and exact quote
  fidelity, not source authenticity, completeness, or truth.
- Models may produce wrong unsupported statements, and CiteGuard's semantic
  support labels are authored judgments rather than proof.
- The scripted demo is not a security test of a live model or an external
  endpoint. Treat downloaded runs and untrusted sources with caution.
