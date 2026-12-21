# Contributing

Thanks for improving evidence-first research tooling.

## Development

1. Use Python 3.10 or newer. The runtime and tests need no third-party
   packages; keep the OpenAI-compatible adapter on the standard library.
2. Run the checks before opening a pull request:

   ```sh
   python -m unittest discover -s tests -v
   python scripts/trace_research.py run \
     --question-file examples/who-activity/question.md \
     --sources examples/who-activity/sources.json \
     --backend scripted \
     --script examples/who-activity/script.json \
     --out "$TMPDIR/who-activity-demo"
   python vendor/citeguard.py check examples/who-activity-run
   python scripts/evaluate.py --out "$TMPDIR/trace-eval-check"
   ```

3. Add tests for new loop behavior and failure modes. Never weaken the
   deletion/normalization behavior of the gate or hide audit findings to make
   a test pass.
4. If you change the committed example output, regenerate it with the exact
   command in the README and confirm every artifact is intentional.
5. Never commit real API keys, private source text, or unlicensed fixtures.
   Use synthetic examples or clearly attributed public excerpts.

The vendored CiteGuard file should only change when re-vendoring a released
upstream version; update `vendor/README.md`, its license, and the pinned
version together.

If you change an evaluation case or the baseline, keep the suite version and
metric definitions in sync, rerun the scripted baseline, and do not describe
it as a live-model result. Real-model reports must follow
`docs/evaluation-protocol.md` and include failures.

By contributing, you agree that your contribution is distributed under the
[MIT License](LICENSE). Report vulnerabilities as described in
[SECURITY.md](SECURITY.md).
