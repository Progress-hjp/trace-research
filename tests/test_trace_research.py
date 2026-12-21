from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import trace_research as tr  # noqa: E402


SOURCES = {
    "sources": [
        {
            "id": "S1",
            "title": "Independent evaluation",
            "url": "https://example.invalid/evaluation",
            "retrieved_at": "2026-01-15",
            "text": "The pilot reduced peak demand by 18 percent during the first year.",
        }
    ]
}

QUESTION = "What did the pilot reduce, and in which period?"

PLAN = {
    "objective": "Summarize the pilot's peak-demand result from the supplied snapshot.",
    "subquestions": ["What reduction was observed?"],
    "source_ids": ["S1"],
}

GOOD_CLAIM = {
    "text": "The pilot reduced peak demand by 18 percent.",
    "support": "supported",
    "citations": [{"source": "S1", "quote": "The pilot reduced peak demand by 18 percent", "locator": "paragraph 1"}],
}

GOOD_DRAFT = {
    "title": "Pilot result brief",
    "sections": [{"heading": "Peak demand", "claims": [copy.deepcopy(GOOD_CLAIM)]}],
}


def bad_draft() -> dict:
    draft = copy.deepcopy(GOOD_DRAFT)
    draft["sections"][0]["claims"][0]["text"] = "The pilot reduced peak demand by 20 percent."
    draft["sections"][0]["claims"][0]["citations"][0]["quote"] = "The pilot reduced peak demand by 20 percent"
    return draft


def partial_draft() -> dict:
    draft = copy.deepcopy(GOOD_DRAFT)
    draft["sections"][0]["claims"][0]["support"] = "partial"
    return draft


def response(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


@contextlib.contextmanager
def mock_openai(responses: list[object]):
    recorded: list[dict] = []
    pending = list(responses)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded.append(
                {"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)}
            )
            if not pending:
                status, payload = 500, {"error": "response queue exhausted"}
            else:
                item = pending.pop(0)
                if isinstance(item, tuple):
                    status, payload = item
                else:
                    status, payload = 200, item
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


class ParsingAndNormalizationTests(unittest.TestCase):
    def test_parse_plain_fenced_and_prefaced_json(self) -> None:
        self.assertEqual(tr.parse_json_object('{"a": 1}'), {"a": 1})
        self.assertEqual(tr.parse_json_object('```json\n{"a": 2}\n```'), {"a": 2})
        self.assertEqual(tr.parse_json_object('Here is the object:\n{"a": 3}\nThanks.'), {"a": 3})

    def test_parse_rejects_non_objects_and_garbage(self) -> None:
        for raw in ("[1, 2]", '"text"', "no braces here", '{"broken":'):
            with self.subTest(raw=raw), self.assertRaises(tr.DraftError):
                tr.parse_json_object(raw)

    def test_normalize_claim_strips_markers_and_collapses_whitespace(self) -> None:
        claim = copy.deepcopy(GOOD_CLAIM)
        claim["text"] = "  The   pilot reduced peak demand by 18 percent [S1]. "
        claim["citations"][0]["quote"] = "The pilot   reduced\npeak demand by 18 percent"
        result = tr.normalize_claim(claim, {"S1"})
        self.assertEqual(result["text"], "The pilot reduced peak demand by 18 percent.")
        self.assertEqual(result["citations"][0]["quote"], "The pilot reduced peak demand by 18 percent")

    def test_normalize_claim_rejects_newline_in_text(self) -> None:
        claim = copy.deepcopy(GOOD_CLAIM)
        claim["text"] = "First assertion.\nSecond assertion."
        with self.assertRaises(tr.DraftError):
            tr.normalize_claim(claim, {"S1"})

    def test_normalize_claim_rejects_missing_fields(self) -> None:
        for field in ("text", "support", "citations"):
            with self.subTest(field=field):
                claim = copy.deepcopy(GOOD_CLAIM)
                del claim[field]
                with self.assertRaises(tr.DraftError):
                    tr.normalize_claim(claim, {"S1"})

    def test_normalize_claim_rejects_nonstring_quote(self) -> None:
        claim = copy.deepcopy(GOOD_CLAIM)
        claim["citations"][0]["quote"] = 18
        with self.assertRaises(tr.DraftError):
            tr.normalize_claim(claim, {"S1"})

    def test_normalize_draft_and_assign_ids(self) -> None:
        draft = copy.deepcopy(GOOD_DRAFT)
        draft["title"] = "# Pilot result brief"
        draft["sections"][0]["heading"] = "## Peak demand"
        normalized = tr.assign_claim_ids(tr.normalize_draft(draft))
        self.assertEqual(normalized["title"], "Pilot result brief")
        self.assertEqual(normalized["sections"][0]["heading"], "Peak demand")
        self.assertEqual(normalized["sections"][0]["claims"][0]["id"], "C1")

    def test_normalize_draft_rejects_empty_shape(self) -> None:
        cases = [
            {},
            {"title": "x", "sections": []},
            {"title": "x", "sections": [{"heading": "h", "claims": []}]},
            {"title": "", "sections": [{"heading": "h", "claims": [GOOD_CLAIM]}]},
        ]
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(tr.DraftError):
                tr.normalize_draft(raw)

    def test_load_sources_rejects_bad_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            for payload in (
                {},
                {"sources": []},
                {"sources": [{"id": "S1"}]},
                {"sources": [{"id": "S1", "title": "t", "url": "u", "retrieved_at": "d", "text": ""}]},
            ):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(payload=payload), self.assertRaises(tr.ConfigError):
                    tr.load_sources(path)

    def test_load_sources_accepts_valid_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(SOURCES), encoding="utf-8")
            self.assertEqual(tr.load_sources(path), SOURCES)


class ScriptedBackendTests(unittest.TestCase):
    def test_describe_and_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "script.json"
            script.write_text(json.dumps({"plan": [PLAN], "draft": [GOOD_DRAFT, "raw text"], "repair": []}), encoding="utf-8")
            backend = tr.ScriptedBackend(script)
            self.assertEqual(backend.describe(), {"name": "scripted", "fixture": True, "script": "script.json"})
            self.assertEqual(json.loads(backend.complete([], "plan")), PLAN)
            self.assertEqual(json.loads(backend.complete([], "draft")), GOOD_DRAFT)
            self.assertEqual(backend.complete([], "draft"), "raw text")
            with self.assertRaises(tr.BackendError):
                backend.complete([], "draft")

    def test_bad_script_shapes_are_config_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "script.json"
            for content in ("not json", "[]", json.dumps({"draft": "not an array"})):
                path.write_text(content, encoding="utf-8")
                with self.subTest(content=content), self.assertRaises(tr.ConfigError):
                    tr.ScriptedBackend(path)


class AgentLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.counter = 0

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_script(
        self,
        script: dict,
        *,
        max_revisions: int = 2,
        name: str | None = None,
        checker: Path = tr.DEFAULT_CHECKER,
    ) -> tuple[int, dict, Path]:
        self.counter += 1
        script_path = self.tmp / f"script-{self.counter}.json"
        script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        out = self.tmp / (name or f"run-{self.counter}")
        self.counter += 1
        # Keep artifact directory names deterministic when a name is supplied.
        result, manifest = tr.run_research(
            QUESTION,
            copy.deepcopy(SOURCES),
            tr.ScriptedBackend(script_path),
            out,
            checker=checker,
            max_revisions=max_revisions,
        )
        return result, manifest, out

    def test_successful_first_pass(self) -> None:
        code, manifest, out = self.run_script({"plan": [PLAN], "draft": [GOOD_DRAFT]})
        self.assertEqual(code, 0)
        self.assertEqual(manifest["status"], "passed")
        self.assertEqual(manifest["model_calls"], 2)
        self.assertEqual(manifest["revisions_used"], 0)
        self.assertEqual([a["outcome"] for a in manifest["attempts"]], ["passed"])
        self.assertEqual(manifest["final"], {
            "title": "Pilot result brief", "audit_status": "pass",
            "claims": 1, "supported": 1, "citations": 1, "sources": 1,
        })
        self.assertEqual(manifest["checker"]["version"], "1.1.0")
        expected_files = {"audit.json", "audit.md", "claims.json", "plan.json", "question.md", "report.md", "run.json", "sources.json"}
        self.assertEqual({p.name for p in out.iterdir()}, expected_files)
        self.assertEqual(manifest["artifacts"], sorted(expected_files - {"run.json"}))
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("- The pilot reduced peak demand by 18 percent. [S1]", report)
        audit = json.loads((out / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["status"], "pass")
        self.assertEqual(json.loads((out / "run.json").read_text(encoding="utf-8")), manifest)

    def test_quote_failure_triggers_repair_and_second_pass(self) -> None:
        code, manifest, out = self.run_script({
            "plan": [PLAN], "draft": [bad_draft()], "repair": [GOOD_DRAFT],
        })
        self.assertEqual(code, 0)
        self.assertEqual(manifest["status"], "passed")
        self.assertEqual(manifest["model_calls"], 3)
        self.assertEqual(manifest["revisions_used"], 1)
        self.assertEqual([a["outcome"] for a in manifest["attempts"]], ["audit_failed", "passed"])
        self.assertEqual(manifest["attempts"][0]["finding_codes"], ["QUOTE_NOT_FOUND"])
        self.assertEqual(manifest["attempts"][0]["findings"][0]["claim_id"], "C1")
        self.assertIn("18 percent", (out / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((out / "audit.json").read_text(encoding="utf-8"))["status"], "pass")

    def test_partial_support_label_triggers_repair(self) -> None:
        code, manifest, _ = self.run_script({
            "plan": [PLAN], "draft": [partial_draft()], "repair": [GOOD_DRAFT],
        })
        self.assertEqual(code, 0)
        self.assertEqual(manifest["attempts"][0]["finding_codes"], ["CLAIM_NOT_SUPPORTED"])
        self.assertEqual(manifest["revisions_used"], 1)

    def test_unknown_source_triggers_repair(self) -> None:
        draft = copy.deepcopy(GOOD_DRAFT)
        draft["sections"][0]["claims"][0]["citations"][0]["source"] = "S9"
        code, manifest, _ = self.run_script({
            "plan": [PLAN], "draft": [draft], "repair": [GOOD_DRAFT],
        })
        self.assertEqual(code, 0)
        self.assertIn("UNKNOWN_SOURCE", manifest["attempts"][0]["finding_codes"])
        self.assertIn("ORPHAN_SOURCE", manifest["attempts"][0]["finding_codes"])

    def test_blocked_without_revision_budget(self) -> None:
        code, manifest, out = self.run_script({"plan": [PLAN], "draft": [bad_draft()]}, max_revisions=0)
        self.assertEqual(code, 1)
        self.assertEqual(manifest["status"], "blocked")
        self.assertEqual(manifest["model_calls"], 2)
        self.assertEqual(manifest["revisions_used"], 0)
        self.assertEqual([a["outcome"] for a in manifest["attempts"]], ["audit_failed"])
        self.assertEqual(json.loads((out / "audit.json").read_text(encoding="utf-8"))["status"], "fail")
        self.assertIsNone(manifest["final"])

    def test_blocked_after_revision_budget_exhausted(self) -> None:
        code, manifest, _ = self.run_script({
            "plan": [PLAN], "draft": [bad_draft()], "repair": [bad_draft()],
        }, max_revisions=1)
        self.assertEqual(code, 1)
        self.assertEqual(manifest["status"], "blocked")
        self.assertEqual(manifest["model_calls"], 3)
        self.assertEqual(manifest["revisions_used"], 1)
        self.assertEqual([a["purpose"] for a in manifest["attempts"]], ["draft", "repair"])

    def test_two_repairs_can_reach_success(self) -> None:
        code, manifest, _ = self.run_script({
            "plan": [PLAN], "draft": ["not json"], "repair": ["still not json", GOOD_DRAFT],
        }, max_revisions=2)
        self.assertEqual(code, 0)
        self.assertEqual(manifest["revisions_used"], 2)
        self.assertEqual([a["outcome"] for a in manifest["attempts"]], ["invalid_format", "invalid_format", "passed"])

    def test_invalid_json_is_repaired(self) -> None:
        code, manifest, _ = self.run_script({"plan": [PLAN], "draft": ["not json"], "repair": [GOOD_DRAFT]})
        self.assertEqual(code, 0)
        self.assertEqual(manifest["attempts"][0]["outcome"], "invalid_format")
        self.assertIn("valid JSON", manifest["attempts"][0]["error"])

    def test_invalid_draft_shape_is_repaired(self) -> None:
        bad = {"title": "Only title"}
        code, manifest, _ = self.run_script({"plan": [PLAN], "draft": [bad], "repair": [GOOD_DRAFT]})
        self.assertEqual(code, 0)
        self.assertEqual(manifest["attempts"][0]["outcome"], "invalid_format")
        self.assertIn("sections", manifest["attempts"][0]["error"])

    def test_invalid_format_exhaustion_is_blocked(self) -> None:
        code, manifest, _ = self.run_script({"plan": [PLAN], "draft": ["not json"]}, max_revisions=0)
        self.assertEqual(code, 1)
        self.assertEqual(manifest["status"], "blocked")
        self.assertEqual([a["outcome"] for a in manifest["attempts"]], ["invalid_format"])

    def test_invalid_plan_falls_back_with_visible_warning(self) -> None:
        code, manifest, out = self.run_script({"plan": ["not json"], "draft": [GOOD_DRAFT]})
        self.assertEqual(code, 0)
        self.assertIn("plan_warning", manifest)
        self.assertEqual(manifest["model_calls"], 2)
        plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        self.assertTrue(plan["planner_warning"])
        self.assertEqual(plan["source_ids"], ["S1"])

    def test_missing_plan_response_falls_back(self) -> None:
        code, manifest, _ = self.run_script({"draft": [GOOD_DRAFT]})
        self.assertEqual(code, 0)
        self.assertIn("plan_warning", manifest)
        self.assertEqual(manifest["model_calls"], 1)

    def test_missing_draft_response_is_runtime_error(self) -> None:
        code, manifest, out = self.run_script({"plan": [PLAN]})
        self.assertEqual(code, 2)
        self.assertEqual(manifest["status"], "error")
        self.assertEqual(manifest["attempts"][0]["outcome"], "backend_error")
        self.assertIn("runtime_error", manifest)
        self.assertTrue((out / "run.json").is_file())

    def test_invalid_configurations(self) -> None:
        with self.assertRaises(tr.ConfigError):
            tr.run_research("", SOURCES, tr.ScriptedBackend(ROOT / "examples/who-activity/script.json"), self.tmp / "x")
        with self.assertRaises(tr.ConfigError):
            tr.run_research(QUESTION, SOURCES, tr.ScriptedBackend(ROOT / "examples/who-activity/script.json"), self.tmp / "y", max_revisions=-1)
        with self.assertRaises(tr.ConfigError):
            tr.run_research(QUESTION, SOURCES, tr.ScriptedBackend(ROOT / "examples/who-activity/script.json"), self.tmp / "z", checker=self.tmp / "missing.py")

    def test_nonempty_output_directory_is_rejected(self) -> None:
        out = self.tmp / "occupied"
        out.mkdir()
        (out / "old.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises(tr.ConfigError):
            self.run_script({"plan": [PLAN], "draft": [GOOD_DRAFT]}, name="occupied")
        self.assertEqual((out / "old.txt").read_text(encoding="utf-8"), "keep")

    def test_committed_demo_run_is_deterministic_and_matches(self) -> None:
        example = ROOT / "examples" / "who-activity"
        question = (example / "question.md").read_text(encoding="utf-8").strip()
        sources = tr.load_sources(example / "sources.json")
        backend = tr.ScriptedBackend(example / "script.json")
        out = self.tmp / "who-activity-run"
        code, manifest = tr.run_research(question, sources, backend, out)
        self.assertEqual(code, 0)
        self.assertEqual(manifest["model_calls"], 3)
        self.assertEqual(manifest["attempts"][0]["finding_codes"], ["QUOTE_NOT_FOUND"])
        committed = ROOT / "examples" / "who-activity-run"
        expected_files = sorted(p.name for p in committed.iterdir() if p.is_file())
        self.assertEqual(expected_files, sorted(p.name for p in out.iterdir() if p.is_file()))
        for name in expected_files:
            with self.subTest(file=name):
                actual = (out / name).read_bytes().replace(b"\r\n", b"\n")
                expected = (committed / name).read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(actual, expected, name)


class OpenAIBackendTests(unittest.TestCase):
    def test_local_server_request_and_response(self) -> None:
        payload = response("hello from the local model")
        with mock_openai([payload]) as (base, recorded, _):
            backend = tr.OpenAICompatibleBackend(model="demo-model", base_url=base, api_key_env="TRACE_TEST_NO_SUCH_KEY", temperature=0.35, timeout=5)
            messages = [{"role": "user", "content": "hello"}]
            result = backend.complete(messages, "draft")
            self.assertEqual(result, "hello from the local model")
            self.assertEqual(len(recorded), 1)
            request = recorded[0]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["body"]["model"], "demo-model")
            self.assertEqual(request["body"]["messages"], messages)
            self.assertEqual(request["body"]["temperature"], 0.35)
            self.assertNotIn("Authorization", request["headers"])
            self.assertEqual(json.loads(json.dumps(backend.describe()))["name"], "openai-compatible")
            self.assertNotIn("TRACE_TEST_SECRET", json.dumps(backend.describe()))

    def test_api_key_is_read_from_environment_and_not_exposed(self) -> None:
        with mock_openai([response("ok")]) as (base, recorded, _):
            old = os.environ.get("TRACE_TEST_KEY")
            os.environ["TRACE_TEST_KEY"] = "TRACE_TEST_SECRET_VALUE"
            try:
                backend = tr.OpenAICompatibleBackend(model="m", base_url=base, api_key_env="TRACE_TEST_KEY", timeout=5)
                self.assertEqual(backend.complete([], "draft"), "ok")
            finally:
                if old is None:
                    os.environ.pop("TRACE_TEST_KEY", None)
                else:
                    os.environ["TRACE_TEST_KEY"] = old
            self.assertEqual(recorded[0]["headers"]["Authorization"], "Bearer TRACE_TEST_SECRET_VALUE")
            self.assertNotIn("TRACE_TEST_SECRET_VALUE", json.dumps(backend.describe()))

    def test_remote_endpoint_requires_api_key(self) -> None:
        name = "TRACE_TEST_MISSING_KEY"
        old = os.environ.pop(name, None)
        try:
            with self.assertRaises(tr.ConfigError):
                tr.OpenAICompatibleBackend(model="m", base_url="https://api.openai.com/v1", api_key_env=name)
        finally:
            if old is not None:
                os.environ[name] = old

    def test_bad_url_and_missing_model_are_config_errors(self) -> None:
        for kwargs in ({"model": ""}, {"model": "m", "base_url": "ftp://localhost/v1"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(tr.ConfigError):
                tr.OpenAICompatibleBackend(api_key_env="TRACE_TEST_NO_SUCH_KEY", **kwargs)

    def test_http_error_and_malformed_response_are_backend_errors(self) -> None:
        with mock_openai([(400, {"error": "bad request"})]) as (base, _, _):
            backend = tr.OpenAICompatibleBackend(model="m", base_url=base, api_key_env="TRACE_TEST_NO_SUCH_KEY", timeout=5)
            with self.assertRaises(tr.BackendError):
                backend.complete([], "draft")
        with mock_openai([{"unexpected": True}]) as (base, _, _):
            backend = tr.OpenAICompatibleBackend(model="m", base_url=base, api_key_env="TRACE_TEST_NO_SUCH_KEY", timeout=5)
            with self.assertRaises(tr.BackendError):
                backend.complete([], "draft")

    def test_content_parts_list_is_supported(self) -> None:
        payload = {"choices": [{"message": {"content": [{"type": "text", "text": "hello "}, {"text": "world"}]}}]}
        with mock_openai([payload]) as (base, _, _):
            backend = tr.OpenAICompatibleBackend(model="m", base_url=base, api_key_env="TRACE_TEST_NO_SUCH_KEY", timeout=5)
            self.assertEqual(backend.complete([], "draft"), "hello world")

    def test_full_agent_loop_over_mock_openai_http(self) -> None:
        responses = [
            response(json.dumps(PLAN)),
            response(json.dumps(bad_draft())),
            response(json.dumps(GOOD_DRAFT)),
        ]
        with mock_openai(responses) as (base, recorded, pending), tempfile.TemporaryDirectory() as tmp:
            backend = tr.OpenAICompatibleBackend(model="mock-model", base_url=base, api_key_env="TRACE_TEST_NO_SUCH_KEY", timeout=5)
            out = Path(tmp) / "http-run"
            code, manifest = tr.run_research(QUESTION, SOURCES, backend, out)
            self.assertEqual(code, 0)
            self.assertEqual(manifest["status"], "passed")
            self.assertEqual(manifest["backend"]["name"], "openai-compatible")
            self.assertEqual(manifest["backend"]["model"], "mock-model")
            self.assertEqual(len(recorded), 3)
            self.assertEqual(pending, [])
            self.assertEqual(manifest["revisions_used"], 1)
            self.assertEqual(manifest["attempts"][0]["finding_codes"], ["QUOTE_NOT_FOUND"])


class CliTests(unittest.TestCase):
    def test_cli_demo_success_and_helpful_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = tr.main([
                    "run",
                    "--question-file", str(ROOT / "examples/who-activity/question.md"),
                    "--sources", str(ROOT / "examples/who-activity/sources.json"),
                    "--script", str(ROOT / "examples/who-activity/script.json"),
                    "--out", str(out),
                ])
            self.assertEqual(code, 0)
            text = stdout.getvalue()
            self.assertIn("TraceResearch 1.1.0 - PASSED", text)
            self.assertIn("attempt 1 [draft]: audit_failed: QUOTE_NOT_FOUND", text)
            self.assertIn("attempt 2 [repair]: passed", text)
            self.assertIn("Final audit: pass - 7 claims, 7 supported, 7 citations, 2 sources", text)

    def test_cli_missing_question_file_returns_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = tr.main(["run", "--question-file", "missing.md", "--sources", "missing.json", "--out", "x", "--script", "x.json"])
        self.assertEqual(code, 2)
        self.assertIn("cannot read question file", stderr.getvalue())

    def test_cli_scripted_requires_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            question = Path(tmp) / "q.md"
            question.write_text(QUESTION, encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = tr.main(["run", "--question-file", str(question), "--sources", str(ROOT / "examples/who-activity/sources.json"), "--out", str(Path(tmp) / "out")])
            self.assertEqual(code, 2)
            self.assertIn("--script is required", stderr.getvalue())

    def test_cli_openai_requires_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            question = Path(tmp) / "q.md"
            question.write_text(QUESTION, encoding="utf-8")
            stderr = io.StringIO()
            name = "TRACE_TEST_NO_SUCH_KEY"
            with contextlib.redirect_stderr(stderr):
                code = tr.main(["run", "--backend", "openai", "--model", "m", "--base-url", "https://api.openai.com/v1", "--api-key-env", name, "--question-file", str(question), "--sources", str(ROOT / "examples/who-activity/sources.json"), "--out", str(Path(tmp) / "out")])
            self.assertEqual(code, 2)
            self.assertIn(name, stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
