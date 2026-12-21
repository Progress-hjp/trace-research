#!/usr/bin/env python3
"""Evaluate TraceResearch on a manifest of source-grounded cases.

The runner records gate outcomes, repair behavior, rubric coverage, elapsed
time for live endpoints, and provider-reported token usage when available.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import trace_research as tr  # noqa: E402

EVAL_VERSION = "1.0.0"
DEFAULT_MANIFEST = ROOT / "benchmarks" / "manifest.json"


class EvalError(RuntimeError):
    pass


def _resolve(path_text: str | Path) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvalError(f"cannot read evaluation manifest: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        raise EvalError("manifest must be an object with a non-empty 'cases' array")
    seen: set[str] = set()
    for index, case in enumerate(data["cases"]):
        if not isinstance(case, dict):
            raise EvalError(f"cases[{index}] must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", case_id):
            raise EvalError(f"cases[{index}].id must use lowercase letters, digits, and hyphens")
        if case_id in seen:
            raise EvalError(f"duplicate case id: {case_id}")
        seen.add(case_id)
        for field in ("question", "sources"):
            if not isinstance(case.get(field), str) or not case[field]:
                raise EvalError(f"{case_id}.{field} must be a path string")
            if not _resolve(case[field]).is_file():
                raise EvalError(f"{case_id}.{field} file is missing: {case[field]}")
        if not isinstance(case.get("script"), str) or not _resolve(case["script"]).is_file():
            raise EvalError(f"{case_id}.script must point to an existing JSON file")
        if "checks" in case and not isinstance(case["checks"], dict):
            raise EvalError(f"{case_id}.checks must be an object when present")
        checks = case.get("checks") or {}
        for key in ("required_source_ids",):
            value = checks.get(key, [])
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise EvalError(f"{case_id}.checks.{key} must be an array of strings")
        groups = checks.get("term_groups", [])
        if not isinstance(groups, list) or not all(
            isinstance(group, list) and group and all(isinstance(term, str) and term for term in group)
            for group in groups
        ):
            raise EvalError(f"{case_id}.checks.term_groups must be non-empty arrays of non-empty strings")
        if "min_supported_claims" in checks and (
            not isinstance(checks["min_supported_claims"], int) or isinstance(checks["min_supported_claims"], bool)
        ):
            raise EvalError(f"{case_id}.checks.min_supported_claims must be an integer")
    return data


def evaluate_rubric(checks: dict[str, Any], out_dir: Path, gate_status: str) -> dict[str, Any]:
    """Apply deterministic content-coverage checks to the final ledger.

    These keyword/source/count checks are a transparent proxy for coverage.
    They are not semantic grading. A report should show both gate and rubric.
    """
    if not checks:
        return {"evaluated": False, "met": None, "details": {}}
    claims_path = out_dir / "claims.json"
    try:
        payload = json.loads(claims_path.read_text(encoding="utf-8"))
        claims = payload.get("claims", []) if isinstance(payload, dict) else []
    except (OSError, UnicodeError, json.JSONDecodeError):
        claims = []
    supported = [claim for claim in claims if isinstance(claim, dict) and claim.get("support") == "supported"]
    text = " ".join(str(claim.get("text", "")) for claim in supported).lower()
    minimum = int(checks.get("min_supported_claims", 0))
    count_ok = len(supported) >= minimum
    cited_sources: set[str] = set()
    for claim in supported:
        for citation in claim.get("citations", []):
            if isinstance(citation, dict) and isinstance(citation.get("source"), str):
                cited_sources.add(citation["source"])
    required_sources = list(checks.get("required_source_ids", []))
    missing_sources = [source for source in required_sources if source not in cited_sources]
    terms = []
    for group in checks.get("term_groups", []):
        found = next((term for term in group if term.lower() in text), None)
        terms.append({"any_of": group, "matched": found})
    missing_terms = [entry["any_of"] for entry in terms if entry["matched"] is None]
    met = bool(gate_status == "passed" and count_ok and not missing_sources and not missing_terms)
    return {
        "evaluated": True,
        "met": met,
        "details": {
            "gate_passed": gate_status == "passed",
            "supported_claims": len(supported),
            "minimum_supported_claims": minimum,
            "claim_count_ok": count_ok,
            "required_source_ids": required_sources,
            "missing_source_ids": missing_sources,
            "term_groups": terms,
            "missing_term_groups": missing_terms,
        },
    }


def _pct(part: int, total: int) -> float:
    return round(part / total, 4) if total else 0.0


def _backend_description(args: argparse.Namespace) -> dict[str, Any]:
    if args.backend == "scripted":
        return {"name": "scripted", "fixture": True}
    # Construct once to validate configuration; this object makes no request.
    backend = tr.OpenAICompatibleBackend(
        model=args.model or "", base_url=args.base_url, api_key_env=args.api_key_env,
        temperature=args.temperature, timeout=args.timeout,
    )
    return backend.describe()


def run_evaluation(
    manifest_path: Path,
    out_dir: Path,
    *,
    backend: str = "scripted",
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    temperature: float = 0.2,
    timeout: int = 90,
    repeats: int = 1,
    max_revisions: int = 2,
    label: str | None = None,
    checker: Path = tr.DEFAULT_CHECKER,
) -> tuple[dict[str, Any], int]:
    """Run all cases/repeats and return (report, exit_code)."""
    if backend not in {"scripted", "openai"}:
        raise EvalError("backend must be scripted or openai")
    if not 1 <= repeats <= 20:
        raise EvalError("repeats must be between 1 and 20")
    if not 0 <= max_revisions <= 10:
        raise EvalError("max revisions must be between 0 and 10")
    manifest_path = Path(manifest_path)
    manifest = load_manifest(manifest_path)
    checker = Path(checker)
    if not checker.is_file():
        raise EvalError(f"checker not found: {checker}")
    if backend == "openai":
        # Validates model/base URL/key availability before creating artifacts.
        tr.OpenAICompatibleBackend(
            model=model or "", base_url=base_url, api_key_env=api_key_env,
            temperature=temperature, timeout=timeout,
        )
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise EvalError(f"output directory must be new or empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = out_dir / "runs"
    runs_dir.mkdir()
    records: list[dict[str, Any]] = []
    for case in manifest["cases"]:
        case_id = case["id"]
        question = _resolve(case["question"]).read_text(encoding="utf-8").strip()
        sources = tr.load_sources(_resolve(case["sources"]))
        for repeat in range(1, repeats + 1):
            run_dir = runs_dir / f"{case_id}-r{repeat}"
            if backend == "openai":
                backend_obj: Any = tr.OpenAICompatibleBackend(
                    model=model or "", base_url=base_url, api_key_env=api_key_env,
                    temperature=temperature, timeout=timeout,
                )
            else:
                backend_obj = tr.ScriptedBackend(_resolve(case["script"]))
            started = time.perf_counter()
            _exit_code, run_manifest = tr.run_research(
                question, sources, backend_obj, run_dir, checker=checker, max_revisions=max_revisions
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            status = run_manifest.get("status", "error")
            attempts = run_manifest.get("attempts", [])
            finding_codes = sorted({
                str(code) for attempt in attempts for code in attempt.get("finding_codes", [])
            })
            rubric = evaluate_rubric(case.get("checks") or {}, run_dir, status)
            record: dict[str, Any] = {
                "case": case_id,
                "kind": case.get("kind", "unspecified"),
                "repeat": repeat,
                "status": status,
                "revisions_used": run_manifest.get("revisions_used", 0),
                "model_calls": run_manifest.get("model_calls", 0),
                "attempt_outcomes": [attempt.get("outcome") for attempt in attempts],
                "finding_codes": finding_codes,
                "final": run_manifest.get("final"),
                "rubric": rubric,
                "artifacts_dir": run_dir.relative_to(out_dir).as_posix(),
            }
            if backend == "openai":
                record["elapsed_ms"] = elapsed_ms
                if getattr(backend_obj, "usage_reported", False):
                    record["usage"] = dict(backend_obj.usage_total)
            if backend == "scripted":
                expected = case.get("expected_scripted_status", "passed")
                record["expected_scripted_status"] = expected
                record["scripted_expectation_ok"] = status == expected
            records.append(record)

    total = len(records)
    passed = sum(record["status"] == "passed" for record in records)
    first_pass = sum(
        record["status"] == "passed" and record["revisions_used"] == 0 for record in records
    )
    repaired = sum(
        record["status"] == "passed" and record["revisions_used"] > 0 for record in records
    )
    blocked = sum(record["status"] == "blocked" for record in records)
    errors = sum(record["status"] == "error" for record in records)
    evaluated = [record for record in records if record["rubric"]["met"] is not None]
    rubric_met = sum(record["rubric"]["met"] is True for record in evaluated)
    code_counts: dict[str, int] = {}
    for record in records:
        for code in record["finding_codes"]:
            code_counts[code] = code_counts.get(code, 0) + 1
    summary: dict[str, Any] = {
        "runs": total,
        "gate_passed": passed,
        "gate_pass_rate": _pct(passed, total),
        "first_pass": first_pass,
        "first_pass_rate": _pct(first_pass, total),
        "passed_after_repair": repaired,
        "blocked": blocked,
        "runtime_errors": errors,
        "avg_model_calls": round(sum(r["model_calls"] for r in records) / total, 3),
        "avg_revisions": round(sum(r["revisions_used"] for r in records) / total, 3),
        "finding_code_counts": dict(sorted(code_counts.items())),
        "rubric_evaluated": len(evaluated),
        "rubric_met": rubric_met if evaluated else None,
        "rubric_met_rate": _pct(rubric_met, len(evaluated)) if evaluated else None,
    }
    if backend == "openai":
        durations = [record["elapsed_ms"] for record in records]
        summary["total_elapsed_ms"] = sum(durations)
        summary["avg_elapsed_ms"] = round(sum(durations) / total, 1)
        usage_records = [record["usage"] for record in records if "usage" in record]
        if usage_records:
            summary["usage_totals"] = {
                key: sum(item.get(key, 0) for item in usage_records)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            }
            summary["usage_reported_runs"] = len(usage_records)
        else:
            summary["usage_totals"] = None
            summary["usage_reported_runs"] = 0
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "tool": {"name": "trace-research-evaluation", "version": EVAL_VERSION},
        "suite": manifest.get("name", manifest_path.stem),
        "suite_description": manifest.get("description", ""),
        "label": label,
        "backend": _backend_description(argparse.Namespace(
            backend=backend, model=model, base_url=base_url, api_key_env=api_key_env,
            temperature=temperature, timeout=timeout,
        )),
        "settings": {
            "repeats": repeats,
            "max_revisions": max_revisions,
            "checker_version": tr._checker_version(checker),
        },
        "summary": summary,
        "runs": records,
        "notes": [
            "Gate pass means the final CiteGuard audit had zero errors; it is not proof of truth.",
            "Rubric coverage uses deterministic term/source/count checks and requires a passed gate; it is not semantic grading.",
            "The scripted backend is a deterministic fixture, not a language model.",
        ],
    }
    (out_dir / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (out_dir / "evaluation.md").write_text(render_markdown(report), encoding="utf-8", newline="\n")
    if backend == "scripted":
        failed_expectations = [record for record in records if not record.get("scripted_expectation_ok", False)]
        exit_code = 1 if failed_expectations or errors else 0
    else:
        exit_code = 1 if errors else 0
    return report, exit_code


def _backend_line(backend: dict[str, Any]) -> str:
    if backend.get("name") == "scripted":
        return "scripted deterministic fixture (not a live language model)"
    return f"OpenAI-compatible · model `{backend.get('model', '?')}`"


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# TraceResearch evaluation",
        "",
        f"**Suite:** `{report['suite']}`  ",
        f"**Backend:** {_backend_line(report['backend'])}  ",
        f"**Runs:** {summary['runs']}  ",
        f"**Max revisions:** {report['settings']['max_revisions']}  ",
        f"**Checker:** CiteGuard {report['settings']['checker_version']}",
    ]
    if report.get("label"):
        lines.append(f"**Label:** {report['label']}  ")
    lines += ["", report.get("suite_description", "").strip(), ""]
    if report["backend"].get("name") == "scripted":
        lines += ["> This is a deterministic harness verification using scripted fixtures, not a live-model result.", ""]
    lines += [
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Gate pass | {summary['gate_passed']}/{summary['runs']} ({summary['gate_pass_rate'] * 100:.1f}%) |",
        f"| Passed on first draft | {summary['first_pass']}/{summary['runs']} ({summary['first_pass_rate'] * 100:.1f}%) |",
        f"| Passed after repair | {summary['passed_after_repair']} |",
        f"| Blocked after revision budget | {summary['blocked']} |",
        f"| Runtime/backend errors | {summary['runtime_errors']} |",
        f"| Average model calls | {summary['avg_model_calls']} |",
        f"| Average revisions | {summary['avg_revisions']} |",
    ]
    if summary.get("rubric_met") is not None:
        lines.append(
            f"| Deterministic rubric coverage | {summary['rubric_met']}/{summary['rubric_evaluated']} "
            f"({summary['rubric_met_rate'] * 100:.1f}%) |"
        )
    if "total_elapsed_ms" in summary:
        lines.append(f"| Total elapsed time (harness measured) | {summary['total_elapsed_ms']} ms |")
    if summary.get("usage_totals"):
        usage = summary["usage_totals"]
        lines.append(
            f"| Provider-reported tokens (prompt / completion / total) | "
            f"{usage['prompt_tokens']} / {usage['completion_tokens']} / {usage['total_tokens']} |"
        )
    lines += ["", "## Runs", "", "| Case | Repeat | Status | Model calls | Revisions | Rubric | First failure codes |", "| --- | ---: | --- | ---: | ---: | --- | --- |"]
    for record in report["runs"]:
        rubric = record["rubric"]
        rubric_text = "—" if not rubric["evaluated"] else ("met" if rubric["met"] else "not met")
        codes = ", ".join(record["finding_codes"]) or "none"
        lines.append(
            f"| `{record['case']}` | {record['repeat']} | {record['status']} | "
            f"{record['model_calls']} | {record['revisions_used']} | {rubric_text} | {codes} |"
        )
    lines += [
        "",
        "## Reading the results",
        "",
        "- **Gate pass** means the final CiteGuard audit found zero errors; it does not prove that sources are authentic or claims are true.",
        "- **Deterministic rubric coverage** requires a passed gate plus source ids, a minimum supported-claim count, and keyword groups from the manifest. It is a coverage proxy, not semantic grading.",
        "- The scripted backend is a deterministic fixture used to verify the harness. It is not evidence of live-model quality.",
        "",
        "```json",
        json.dumps({"tool": report["tool"], "suite": report["suite"], "summary": summary}, ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evaluate-research",
        description="Evaluate TraceResearch on a manifest of source-grounded cases.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {EVAL_VERSION}")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out", type=Path, required=True, help="new or empty directory for evaluation artifacts")
    parser.add_argument("--backend", choices=("scripted", "openai"), default="scripted")
    parser.add_argument("--model", help="model name for --backend openai")
    parser.add_argument("--base-url", help="OpenAI-compatible base URL")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--max-revisions", type=int, default=2)
    parser.add_argument("--label", help="optional human-readable run label")
    parser.add_argument("--checker", type=Path, default=tr.DEFAULT_CHECKER)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        report, exit_code = run_evaluation(
            args.manifest, args.out, backend=args.backend, model=args.model,
            base_url=args.base_url, api_key_env=args.api_key_env,
            temperature=args.temperature, timeout=args.timeout, repeats=args.repeats,
            max_revisions=args.max_revisions, label=args.label, checker=args.checker,
        )
    except (EvalError, tr.ConfigError, OSError) as exc:
        print(f"evaluate-research: {exc}", file=sys.stderr)
        return 2
    summary = report["summary"]
    print(f"TraceResearch evaluation {EVAL_VERSION} - {report['suite']}")
    print(f"Backend: {_backend_line(report['backend'])}")
    print(
        f"Gate pass: {summary['gate_passed']}/{summary['runs']} | "
        f"first pass: {summary['first_pass']} | after repair: {summary['passed_after_repair']} | "
        f"blocked: {summary['blocked']} | runtime errors: {summary['runtime_errors']}"
    )
    if summary.get("rubric_met") is not None:
        print(f"Deterministic rubric coverage: {summary['rubric_met']}/{summary['rubric_evaluated']}")
    print(f"Wrote {args.out / 'evaluation.json'} and {args.out / 'evaluation.md'}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
