from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import evaluate as ev  # noqa: E402
import trace_research as tr  # noqa: E402


@contextlib.contextmanager
def mock_openai(responses: list[object]):
    recorded: list[dict] = []
    pending = list(responses)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded.append({"path": self.path, "body": json.loads(raw)})
            item = pending.pop(0) if pending else (500, {"error": "exhausted"})
            status, payload = item if isinstance(item, tuple) else (200, item)
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", recorded, pending
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def model_response(content: str, *, usage: dict | None = None) -> dict:
    payload = {"choices": [{"message": {"role": "assistant", "content": content}}]}
    if usage is not None:
        payload["usage"] = usage
    return payload


class ManifestAndRubricTests(unittest.TestCase):
    def test_default_manifest_has_four_distinct_cases(self) -> None:
        manifest = ev.load_manifest(ev.DEFAULT_MANIFEST)
        self.assertEqual(len(manifest["cases"]), 4)
        self.assertEqual(
            [case["id"] for case in manifest["cases"]],
            ["who-activity", "northwind-leave", "helios-warranty", "atlas-retention"],
        )
        self.assertEqual(len({case["id"] for case in manifest["cases"]}), 4)

    def test_manifest_rejects_bad_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            question = root / "q.md"
            sources = root / "s.json"
            script = root / "s-script.json"
            question.write_text("Q", encoding="utf-8")
            sources.write_text("{}", encoding="utf-8")
            script.write_text("{}", encoding="utf-8")
            valid = {"id": "ok", "question": str(question), "sources": str(sources), "script": str(script)}
            path = root / "manifest.json"
            bad_payloads = [
                {},
                {"cases": []},
                {"cases": [valid, valid]},
                {"cases": [{**valid, "id": "Bad_ID"}]},
                {"cases": [{**valid, "question": str(root / "missing.md")}]},
                {"cases": [{**valid, "checks": {"term_groups": [["ok", 1]]}}]},
                {"cases": [{**valid, "checks": {"term_groups": [[]]}}]},
                {"cases": [{**valid, "checks": {"min_supported_claims": "two"}}]},
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload), self.assertRaises(ev.EvalError):
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    ev.load_manifest(path)

    def test_rubric_requires_gate_sources_claims_and_terms(self) -> None:
        checks = {
            "min_supported_claims": 1,
            "required_source_ids": ["S1"],
            "term_groups": [["18 percent", "18%"]],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            claims = {
                "claims": [
                    {
                        "id": "C1", "text": "Peak demand fell by 18 percent.", "support": "supported",
                        "citations": [{"source": "S1", "quote": "Peak demand fell by 18 percent."}],
                    }
                ]
            }
            (out / "claims.json").write_text(json.dumps(claims), encoding="utf-8")
            passed = ev.evaluate_rubric(checks, out, "passed")
            self.assertTrue(passed["met"])
            self.assertTrue(passed["details"]["claim_count_ok"])
            self.assertEqual(passed["details"]["term_groups"][0]["matched"], "18 percent")
            self.assertFalse(ev.evaluate_rubric(checks, out, "blocked")["met"])
            missing = ev.evaluate_rubric({**checks, "term_groups": [["unicorn"]]}, out, "passed")
            self.assertFalse(missing["met"])
            self.assertEqual(missing["details"]["missing_term_groups"], [["unicorn"]])
            source_missing = ev.evaluate_rubric({**checks, "required_source_ids": ["S9"]}, out, "passed")
            self.assertFalse(source_missing["met"])
            self.assertEqual(source_missing["details"]["missing_source_ids"], ["S9"])
            self.assertFalse(ev.evaluate_rubric({**checks, "min_supported_claims": 2}, out, "passed")["met"])

    def test_empty_checks_are_not_evaluated(self) -> None:
        result = ev.evaluate_rubric({}, Path("does-not-exist"), "passed")
        self.assertEqual(result, {"evaluated": False, "met": None, "details": {}})


class ScriptedEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.manifest = ev.load_manifest(ev.DEFAULT_MANIFEST)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _one_case_manifest(self, name: str, **overrides: object) -> Path:
        case = dict(self.manifest["cases"][0])
        case.update(overrides)
        path = self.tmp / name
        path.write_text(json.dumps({"name": "unit-suite", "cases": [case]}), encoding="utf-8")
        return path

    def test_scripted_evaluation_matches_committed_baseline(self) -> None:
        out = self.tmp / "eval"
        report, exit_code = ev.run_evaluation(ev.DEFAULT_MANIFEST, out)
        self.assertEqual(exit_code, 0)
        summary = report["summary"]
        self.assertEqual(summary["runs"], 4)
        self.assertEqual(summary["gate_passed"], 4)
        self.assertEqual(summary["gate_pass_rate"], 1.0)
        self.assertEqual(summary["first_pass"], 3)
        self.assertEqual(summary["first_pass_rate"], 0.75)
        self.assertEqual(summary["passed_after_repair"], 1)
        self.assertEqual(summary["blocked"], 0)
        self.assertEqual(summary["runtime_errors"], 0)
        self.assertEqual(summary["avg_model_calls"], 2.25)
        self.assertEqual(summary["avg_revisions"], 0.25)
        self.assertEqual(summary["rubric_met"], 4)
        self.assertEqual(summary["finding_code_counts"], {"QUOTE_NOT_FOUND": 1})
        self.assertEqual(report["backend"], {"name": "scripted", "fixture": True})
        baseline = ROOT / "benchmarks" / "baseline-scripted"
        for name in ("evaluation.json", "evaluation.md"):
            self.assertEqual((out / name).read_bytes(), (baseline / name).read_bytes(), name)
        self.assertEqual(
            sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()),
            sorted(p.relative_to(baseline).as_posix() for p in baseline.rglob("*") if p.is_file()),
        )

    def test_repeats_create_distinct_runs(self) -> None:
        manifest = self._one_case_manifest("one-case.json", checks={
            "min_supported_claims": 7, "required_source_ids": ["S1", "S2"], "term_groups": [["31%"]],
        })
        out = self.tmp / "repeats"
        report, exit_code = ev.run_evaluation(manifest, out, repeats=2)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["summary"]["runs"], 2)
        self.assertEqual(report["summary"]["gate_passed"], 2)
        self.assertEqual(report["summary"]["avg_model_calls"], 3.0)
        self.assertEqual([run["repeat"] for run in report["runs"]], [1, 2])
        self.assertNotEqual(report["runs"][0]["artifacts_dir"], report["runs"][1]["artifacts_dir"])

    def test_scripted_expectation_mismatch_is_nonzero(self) -> None:
        manifest = self._one_case_manifest("expect-blocked.json", expected_scripted_status="blocked")
        report, exit_code = ev.run_evaluation(manifest, self.tmp / "mismatch")
        self.assertEqual(exit_code, 1)
        self.assertFalse(report["runs"][0]["scripted_expectation_ok"])
        self.assertEqual(report["summary"]["gate_passed"], 1)

    def test_rubric_failure_is_reported_without_marking_scripted_harness_failed(self) -> None:
        manifest = self._one_case_manifest("impossible-rubric.json", checks={
            "min_supported_claims": 100, "required_source_ids": ["S9"], "term_groups": [["unicorn"]],
        })
        report, exit_code = ev.run_evaluation(manifest, self.tmp / "rubric-fail")
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["summary"]["gate_passed"], 1)
        self.assertEqual(report["summary"]["rubric_met"], 0)
        self.assertEqual(report["summary"]["rubric_met_rate"], 0.0)
        self.assertEqual(report["runs"][0]["status"], "passed")
        self.assertFalse(report["runs"][0]["rubric"]["met"])

    def test_nonempty_output_directory_and_bad_settings_rejected(self) -> None:
        out = self.tmp / "occupied"
        out.mkdir()
        (out / "old.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises(ev.EvalError):
            ev.run_evaluation(ev.DEFAULT_MANIFEST, out)
        self.assertEqual((out / "old.txt").read_text(encoding="utf-8"), "keep")
        with self.assertRaises(ev.EvalError):
            ev.run_evaluation(ev.DEFAULT_MANIFEST, self.tmp / "bad-repeats", repeats=0)
        with self.assertRaises(ev.EvalError):
            ev.run_evaluation(ev.DEFAULT_MANIFEST, self.tmp / "bad-revisions", max_revisions=-1)
        with self.assertRaises(ev.EvalError):
            ev.run_evaluation(ev.DEFAULT_MANIFEST, self.tmp / "bad-checker", checker=self.tmp / "missing.py")

    def test_cli_writes_reports_and_returns_zero(self) -> None:
        out = self.tmp / "cli"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = ev.main(["--out", str(out)])
        self.assertEqual(code, 0)
        self.assertIn("TraceResearch evaluation 1.0.0 - trace-research-gate-suite-v1", stdout.getvalue())
        self.assertIn("Gate pass: 4/4", stdout.getvalue())
        self.assertTrue((out / "evaluation.md").is_file())
        self.assertTrue((out / "evaluation.json").is_file())

    def test_cli_missing_manifest_returns_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = ev.main(["--manifest", str(self.tmp / "missing.json"), "--out", str(self.tmp / "x")])
        self.assertEqual(code, 2)
        self.assertIn("cannot read evaluation manifest", stderr.getvalue())


class LiveBackendEvaluationTests(unittest.TestCase):
    def test_missing_api_key_or_model_is_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(tr.ConfigError):
                ev.run_evaluation(ev.DEFAULT_MANIFEST, Path(tmp) / "a", backend="openai", model="", api_key_env="TRACE_EVAL_NO_KEY")
            with self.assertRaises(tr.ConfigError):
                ev.run_evaluation(ev.DEFAULT_MANIFEST, Path(tmp) / "b", backend="openai", model="m", base_url="https://api.openai.com/v1", api_key_env="TRACE_EVAL_NO_KEY")

    def test_mock_http_evaluation_tracks_usage_and_timing(self) -> None:
        case_script = json.loads((ROOT / "benchmarks" / "northwind-leave" / "script.json").read_text(encoding="utf-8"))
        responses = [
            model_response(json.dumps(case_script["plan"][0]), usage={"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140}),
            model_response(json.dumps(case_script["draft"][0]), usage={"prompt_tokens": 150, "completion_tokens": 80, "total_tokens": 230}),
        ]
        manifest = {
            "name": "mock-live-suite", "cases": [{
                "id": "northwind-leave", "question": str(ROOT / "benchmarks/northwind-leave/question.md"),
                "sources": str(ROOT / "benchmarks/northwind-leave/sources.json"),
                "script": str(ROOT / "benchmarks/northwind-leave/script.json"),
                "checks": {"min_supported_claims": 5, "required_source_ids": ["S1"], "term_groups": [["20 days"], ["31 March"]]},
            }]
        }
        with tempfile.TemporaryDirectory() as tmp, mock_openai(responses) as (base, recorded, pending):
            manifest_path = Path(tmp) / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            out = Path(tmp) / "openai-run"
            report, exit_code = ev.run_evaluation(
                manifest_path, out, backend="openai", model="mock-model", base_url=base,
                api_key_env="TRACE_EVAL_NO_KEY", timeout=5,
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(len(recorded), 2)
            self.assertEqual(pending, [])
            summary = report["summary"]
            self.assertEqual(summary["gate_passed"], 1)
            self.assertEqual(summary["usage_totals"], {"prompt_tokens": 250, "completion_tokens": 120, "total_tokens": 370})
            self.assertEqual(summary["usage_reported_runs"], 1)
            self.assertGreaterEqual(summary["avg_elapsed_ms"], 0)
            self.assertEqual(report["backend"]["name"], "openai-compatible")
            self.assertEqual(report["backend"]["model"], "mock-model")
            self.assertIn("elapsed_ms", report["runs"][0])
            self.assertEqual(report["runs"][0]["usage"]["total_tokens"], 370)
            text = (out / "evaluation.json").read_text(encoding="utf-8")
            self.assertNotIn("TRACE_EVAL_SECRET", text)
            self.assertIn("Provider-reported tokens", (out / "evaluation.md").read_text(encoding="utf-8"))

    def test_backend_error_is_recorded_as_runtime_error(self) -> None:
        responses = [(400, {"error": "invalid model"}), (400, {"error": "invalid model"})]
        manifest = {
            "name": "error-suite", "cases": [{
                "id": "northwind-leave", "question": str(ROOT / "benchmarks/northwind-leave/question.md"),
                "sources": str(ROOT / "benchmarks/northwind-leave/sources.json"),
                "script": str(ROOT / "benchmarks/northwind-leave/script.json"),
            }]
        }
        with tempfile.TemporaryDirectory() as tmp, mock_openai(responses) as (base, recorded, pending):
            manifest_path = Path(tmp) / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            report, exit_code = ev.run_evaluation(
                manifest_path, Path(tmp) / "error-run", backend="openai", model="bad-model",
                base_url=base, api_key_env="TRACE_EVAL_NO_KEY", timeout=5,
            )
            self.assertEqual(exit_code, 1)
            self.assertEqual(report["summary"]["runtime_errors"], 1)
            self.assertEqual(report["runs"][0]["status"], "error")
            self.assertEqual(len(recorded), 2)
            self.assertEqual(pending, [])


if __name__ == "__main__":
    unittest.main()
