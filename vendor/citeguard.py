#!/usr/bin/env python3
"""CiteGuard: offline citation and evidence integrity checks for claim reports.

The checker validates provenance mechanics. It does not decide whether a
passage logically supports a claim; that judgment stays with the author or
reviewing agent and is recorded in each claim's ``support`` field.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

VERSION = "1.1.0"
SCHEMA_VERSION = "1.0"
SUPPORT_LEVELS = ("supported", "partial", "unsupported", "contradicted")
SOURCE_ID_RE = re.compile(r"^S\d+$")
CLAIM_ID_RE = re.compile(r"^C\d+$")
CITATION_RE = re.compile(r"\s*\[(S\d+)\]")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^#{1,6}(?:\s|$)")
RULE_RE = re.compile(r"^(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
LIST_MARKER_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")


class InputError(Exception):
    """The case bundle cannot be read as a CiteGuard input."""


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    path: str
    line: int | None = None
    claim_id: str | None = None
    source_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}

    def sort_key(self) -> tuple[Any, ...]:
        return (
            0 if self.severity == "error" else 1,
            self.path,
            self.line or 0,
            self.code,
            self.claim_id or "",
            self.source_id or "",
            self.message,
        )


def normalize_text(value: str) -> str:
    """Collapse whitespace without changing case, punctuation, or wording."""
    return re.sub(r"\s+", " ", value).strip()


def without_citations(value: str) -> str:
    return normalize_text(CITATION_RE.sub("", value))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _short(value: str, limit: int = 72) -> str:
    value = normalize_text(value)
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"missing required file: {path.name}") from exc
    except (OSError, UnicodeError) as exc:
        raise InputError(f"cannot read {path.name}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(
            f"{path.name} is not valid JSON (line {exc.lineno}, column {exc.colno})"
        ) from exc


def _valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _valid_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _validate_sources(
    raw_sources: Any, findings: list[Finding]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(raw_sources, list):
        raise InputError("sources.json must contain a 'sources' array")

    by_id: dict[str, dict[str, Any]] = {}
    public_sources: list[dict[str, Any]] = []
    for index, item in enumerate(raw_sources):
        label = f"sources[{index}]"
        if not isinstance(item, dict):
            findings.append(Finding("INVALID_SOURCE", "error", "source must be an object", "sources.json", claim_id=None, source_id=None))
            continue

        source_id = item.get("id")
        id_ok = isinstance(source_id, str) and bool(SOURCE_ID_RE.fullmatch(source_id))
        if not id_ok:
            findings.append(Finding("INVALID_SOURCE", "error", f"{label}: id must match S followed by digits", "sources.json"))
            continue
        if source_id in by_id:
            findings.append(Finding("DUPLICATE_SOURCE", "error", f"source id {source_id} is defined more than once", "sources.json", source_id=source_id))
            continue

        record = {
            "id": source_id,
            "title": item.get("title"),
            "url": item.get("url"),
            "retrieved_at": item.get("retrieved_at"),
            "text": item.get("text"),
            "sha256": "",
        }
        problems: list[str] = []
        if not isinstance(record["title"], str) or not record["title"].strip():
            problems.append("title must be a non-empty string")
        if not _valid_url(record["url"]):
            problems.append("url must be an absolute http(s) URL")
        if not _valid_timestamp(record["retrieved_at"]):
            problems.append("retrieved_at must be an ISO 8601 date or timestamp")
        if not isinstance(record["text"], str) or not record["text"].strip():
            problems.append("text must be a non-empty snapshot string")
        for problem in problems:
            findings.append(Finding("INVALID_SOURCE", "error", f"{source_id}: {problem}", "sources.json", source_id=source_id))

        if isinstance(record["text"], str):
            record["sha256"] = sha256_text(record["text"])
        by_id[source_id] = record
        public_sources.append(
            {
                "id": source_id,
                "title": record["title"] if isinstance(record["title"], str) else "",
                "url": record["url"] if isinstance(record["url"], str) else "",
                "retrieved_at": record["retrieved_at"] if isinstance(record["retrieved_at"], str) else "",
                "sha256": record["sha256"],
            }
        )
    return by_id, public_sources


def _validate_claims(
    raw_claims: Any,
    known_sources: dict[str, dict[str, Any]],
    findings: list[Finding],
    allow_flagged: bool,
) -> list[dict[str, Any]]:
    if not isinstance(raw_claims, list):
        raise InputError("claims.json must contain a 'claims' array")

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_texts: set[str] = set()

    for index, item in enumerate(raw_claims):
        label = f"claims[{index}]"
        if not isinstance(item, dict):
            findings.append(Finding("INVALID_CLAIM", "error", f"{label} must be an object", "claims.json"))
            continue

        claim_id = item.get("id")
        if not isinstance(claim_id, str) or not CLAIM_ID_RE.fullmatch(claim_id):
            findings.append(Finding("INVALID_CLAIM", "error", f"{label}: id must match C followed by digits", "claims.json"))
            claim_id = None
        elif claim_id in seen_ids:
            findings.append(Finding("DUPLICATE_CLAIM", "error", f"claim id {claim_id} is defined more than once", "claims.json", claim_id=claim_id))
            claim_id = None
        else:
            seen_ids.add(claim_id)

        raw_text = item.get("text")
        if not isinstance(raw_text, str) or not without_citations(raw_text):
            findings.append(Finding("INVALID_CLAIM", "error", f"{label}: text must be a non-empty string", "claims.json", claim_id=claim_id))
            continue
        text = without_citations(raw_text)
        if text in seen_texts:
            findings.append(Finding("DUPLICATE_CLAIM_TEXT", "error", f"{label}: claim text duplicates an earlier claim", "claims.json", claim_id=claim_id))
            continue
        seen_texts.add(text)

        support = item.get("support")
        support_valid = support in SUPPORT_LEVELS
        if not support_valid:
            allowed = ", ".join(SUPPORT_LEVELS)
            findings.append(Finding("INVALID_SUPPORT", "error", f"support must be one of: {allowed}", "claims.json", claim_id=claim_id))

        raw_citations = item.get("citations")
        if not isinstance(raw_citations, list):
            findings.append(Finding("INVALID_CITATION", "error", "citations must be an array", "claims.json", claim_id=claim_id))
            raw_citations = []

        citation_records: list[dict[str, Any]] = []
        for citation_index, citation in enumerate(raw_citations):
            citation_label = f"citations[{citation_index}]"
            if not isinstance(citation, dict):
                findings.append(Finding("INVALID_CITATION", "error", f"{citation_label} must be an object", "claims.json", claim_id=claim_id))
                continue
            source_id = citation.get("source")
            quote = citation.get("quote")
            locator = citation.get("locator")
            if not isinstance(source_id, str) or not source_id:
                findings.append(Finding("INVALID_CITATION", "error", f"{citation_label}.source must be a source id", "claims.json", claim_id=claim_id))
                continue
            if not isinstance(locator, str) or not locator.strip():
                locator = ""
            if not isinstance(quote, str) or not normalize_text(quote):
                findings.append(Finding("EMPTY_QUOTE", "error", f"{citation_label}.quote must be a non-empty exact excerpt", "claims.json", claim_id=claim_id, source_id=source_id))
                quote = ""
            source_record = known_sources.get(source_id)
            if source_record is None:
                findings.append(Finding("UNKNOWN_SOURCE", "error", f"citation refers to undefined source {source_id}", "claims.json", claim_id=claim_id, source_id=source_id))
            elif quote:
                source_text = source_record.get("text")
                if isinstance(source_text, str) and normalize_text(quote) not in normalize_text(source_text):
                    findings.append(Finding("QUOTE_NOT_FOUND", "error", f"quote is not an exact, contiguous excerpt from {source_id}: \"{_short(quote)}\"", "claims.json", claim_id=claim_id, source_id=source_id))
            citation_records.append(
                {"source": source_id, "quote": normalize_text(quote), "locator": locator.strip()}
            )

        if support_valid:
            if not citation_records and support != "unsupported":
                findings.append(Finding("MISSING_EVIDENCE", "error", f"claim marked '{support}' has no citation entries", "claims.json", claim_id=claim_id))
            if support != "supported":
                findings.append(
                    Finding(
                        "CLAIM_NOT_SUPPORTED",
                        "warning" if allow_flagged else "error",
                        f"claim is marked '{support}' and needs revision or explicit reviewer acceptance",
                        "claims.json",
                        claim_id=claim_id,
                    )
                )

        records.append(
            {
                "id": claim_id or f"invalid-{index}",
                "text": text,
                "support": support if isinstance(support, str) else "",
                "citations": citation_records,
            }
        )
    return records


def _parse_report(
    text: str, known_sources: set[str], findings: list[Finding]
) -> list[dict[str, Any]]:
    cleaned = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    block_lines: list[dict[str, Any]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_number, raw_line in enumerate(cleaned.splitlines(), start=1):
        fence_match = FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence, fence_char, fence_len = True, marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if in_fence:
            continue

        stripped = raw_line.strip()
        if not stripped or HEADING_RE.match(stripped) or RULE_RE.fullmatch(stripped):
            continue
        if stripped.startswith(">"):
            continue

        body = LIST_MARKER_RE.sub("", stripped)
        markers = sorted(set(CITATION_RE.findall(body)))
        plain = without_citations(body)
        block_lines.append(
            {"line": line_number, "text": plain, "citations": markers, "raw": raw_line}
        )
        if not plain:
            findings.append(Finding("EMPTY_CLAIM_LINE", "error", "claim line has no text after citations are removed", "report.md", line=line_number))
        if not markers and plain:
            findings.append(Finding("MISSING_INLINE_CITATION", "error", "claim line has no [S#] citation marker", "report.md", line=line_number))
        for source_id in markers:
            if source_id not in known_sources:
                findings.append(Finding("UNKNOWN_SOURCE", "error", f"report cites undefined source {source_id}", "report.md", line=line_number, source_id=source_id))
    return block_lines


def _match_claims(
    report_lines: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    known_sources: set[str],
    findings: list[Finding],
) -> None:
    report_by_text: dict[str, dict[str, Any]] = {}
    for report_line in report_lines:
        text = report_line["text"]
        if not text:
            continue
        if text in report_by_text:
            findings.append(Finding("DUPLICATE_REPORT_CLAIM", "error", "claim text appears more than once in the report", "report.md", line=report_line["line"]))
        else:
            report_by_text[text] = report_line

    ledger_by_text = {record["text"]: record for record in ledger}
    for report_line in report_lines:
        text = report_line["text"]
        if not text:
            continue
        record = ledger_by_text.get(text)
        if record is None:
            findings.append(Finding("UNLEDGERED_CLAIM", "error", f"report line has no matching claim in claims.json: \"{_short(text)}\"", "report.md", line=report_line["line"]))
            continue
        if report_line["citations"]:
            ledger_sources = sorted({citation["source"] for citation in record["citations"]})
            if report_line["citations"] != ledger_sources:
                findings.append(
                    Finding(
                        "CITATION_MISMATCH",
                        "error",
                        f"report cites {report_line['citations']} but ledger cites {ledger_sources}",
                        "report.md",
                        line=report_line["line"],
                        claim_id=record["id"],
                    )
                )

    for record in ledger:
        if record["text"] not in report_by_text:
            findings.append(Finding("CLAIM_NOT_IN_REPORT", "error", f"ledger claim is absent from report.md: \"{_short(record['text'])}\"", "claims.json", claim_id=record["id"]))

    cited: set[str] = set()
    for report_line in report_lines:
        cited.update(report_line["citations"])
    for record in ledger:
        cited.update(citation["source"] for citation in record["citations"])
    for source_id in sorted(known_sources):
        if source_id not in cited:
            findings.append(Finding("ORPHAN_SOURCE", "warning", f"source {source_id} is defined but never cited", "sources.json", source_id=source_id))


def run_check(case_dir: Path, allow_flagged: bool = False) -> tuple[dict[str, Any], int]:
    """Run all checks and return the serialisable audit plus a process exit code."""
    case_dir = Path(case_dir)
    if not case_dir.is_dir():
        raise InputError(f"case directory does not exist: {case_dir}")
    paths = {name: case_dir / name for name in ("report.md", "sources.json", "claims.json")}
    for required in paths.values():
        if not required.is_file():
            raise InputError(f"missing required file: {required.name}")

    try:
        report_text = paths["report.md"].read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise InputError(f"cannot read report.md: {exc}") from exc
    raw_sources = _load_json(paths["sources.json"])
    raw_claims = _load_json(paths["claims.json"])
    if not isinstance(raw_sources, dict) or "sources" not in raw_sources:
        raise InputError("sources.json must be an object with a 'sources' key")
    if not isinstance(raw_claims, dict) or "claims" not in raw_claims:
        raise InputError("claims.json must be an object with a 'claims' key")

    findings: list[Finding] = []
    known_sources, public_sources = _validate_sources(raw_sources["sources"], findings)
    ledger = _validate_claims(raw_claims["claims"], known_sources, findings, allow_flagged)
    report_lines = _parse_report(report_text, set(known_sources), findings)
    _match_claims(report_lines, ledger, set(known_sources), findings)
    findings.sort(key=lambda item: item.sort_key())

    errors = sum(finding.severity == "error" for finding in findings)
    warnings = sum(finding.severity == "warning" for finding in findings)
    status = "fail" if errors else "pass"
    summary = {
        "errors": errors,
        "warnings": warnings,
        "sources": len(known_sources),
        "claims": len(ledger),
        "supported": sum(record["support"] == "supported" for record in ledger),
        "flagged": sum(record["support"] != "supported" for record in ledger),
        "citations": sum(len(record["citations"]) for record in ledger),
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": "citeguard", "version": VERSION},
        "case": case_dir.name or str(case_dir),
        "status": status,
        "scope": "mechanical provenance checks; semantic support labels are authored judgments",
        "summary": summary,
        "findings": [finding.as_dict() for finding in findings],
        "claims": ledger,
        "sources": public_sources,
        "inputs_sha256": {
            "report.md": sha256_file(paths["report.md"]),
            "sources.json": sha256_file(paths["sources.json"]),
            "claims.json": sha256_file(paths["claims.json"]),
        },
    }
    return result, 1 if errors else 0


def render_text(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        f"CiteGuard {result['tool']['version']} - {result['status'].upper()}",
        f"Case: {result['case']}",
        "Scope: mechanical provenance checks; semantic support labels are authored judgments.",
        "",
    ]
    if not result["findings"]:
        lines.append("No findings.")
    for severity, heading in (("error", "Errors"), ("warning", "Warnings")):
        items = [item for item in result["findings"] if item["severity"] == severity]
        if not items:
            continue
        lines.append(f"{heading} ({len(items)})")
        for item in items:
            location = item["path"] + (f":{item['line']}" if "line" in item else "")
            context = " ".join(
                value for value in (item.get("claim_id"), item.get("source_id")) if value
            )
            suffix = f" [{context}]" if context else ""
            lines.append(f"  {item['severity'].upper():7} {item['code']:24} {location}{suffix}")
            lines.append(f"          {item['message']}")
        lines.append("")
    lines.append(
        "Summary: {claims} claims, {supported} supported, {flagged} flagged, "
        "{citations} citations, {sources} sources.".format(**summary)
    )
    lines.append(
        f"Result: {result['status'].upper()} ({summary['errors']} errors, {summary['warnings']} warnings)"
    )
    return "\n".join(lines)


def render_markdown(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        "# CiteGuard audit",
        "",
        f"**Result:** `{result['status'].upper()}` - {summary['errors']} errors, {summary['warnings']} warnings",
        "",
        f"**Case:** `{result['case']}`  ",
        f"**Scope:** {result['scope']}.",
        "",
        f"**Summary:** {summary['claims']} claims ({summary['supported']} supported, {summary['flagged']} flagged), {summary['citations']} citations, {summary['sources']} sources.",
        "",
    ]
    if not result["findings"]:
        lines.append("No findings.")
        return "\n".join(lines)
    lines.extend(["| Severity | Code | Location | Context | Detail |", "| --- | --- | --- | --- | --- |"])
    for item in result["findings"]:
        location = item["path"] + (f":{item['line']}" if "line" in item else "")
        context = ", ".join(
            value for value in (item.get("claim_id"), item.get("source_id")) if value
        )
        detail = str(item["message"]).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {item['severity']} | `{item['code']}` | `{location}` | {context or '-'} | {detail} |"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="citeguard",
        description="Check citation coverage, quote fidelity, and evidence support labels in a local case bundle.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="check a directory containing report.md, sources.json, and claims.json")
    check.add_argument("case_dir", type=Path)
    check.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    check.add_argument("--output", type=Path, help="write the rendered report to this path")
    check.add_argument(
        "--allow-flagged",
        action="store_true",
        help="report partial, unsupported, or contradicted claims as warnings instead of errors",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.command != "check":
        return 2
    try:
        result, exit_code = run_check(args.case_dir, allow_flagged=args.allow_flagged)
    except InputError as exc:
        print(f"citeguard: input error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        rendered = json.dumps(result, indent=2, ensure_ascii=False)
    elif args.format == "markdown":
        rendered = render_markdown(result)
    else:
        rendered = render_text(result)

    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"citeguard: cannot write {args.output}: {exc}", file=sys.stderr)
            return 2
        print(f"CiteGuard {result['status'].upper()}: wrote {args.output}")
    else:
        print(rendered)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
