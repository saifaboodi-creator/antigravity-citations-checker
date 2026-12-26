"""Command-line interface for antigravity-citations-checker."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .checker import MEDIUM_CONFIDENCE_THRESHOLD, CitationChecker
from .clients import CrossrefClient, DoiContentNegotiationClient, PubMedClient
from .models import (
    EXIT_CODE_DESCRIPTIONS,
    EXIT_INVALID,
    EXIT_INVALID_AND_NETWORK,
    EXIT_NETWORK_ERROR,
    EXIT_OK,
    EXIT_USAGE,
    CheckReport,
    CheckResult,
)
from .parser import load_citations, parse_json_citations, parse_text_references, parse_bibtex_citations


def _format_exit_epilog() -> str:
    lines = ["Exit codes:"]
    for code in (EXIT_OK, EXIT_INVALID, EXIT_USAGE, EXIT_NETWORK_ERROR, EXIT_INVALID_AND_NETWORK):
        lines.append(f"  {code}  {EXIT_CODE_DESCRIPTIONS[code]}")
    return "\n".join(lines)


def _status_badge(result: CheckResult) -> str:
    mapping = {
        "valid": "PASS",
        "mismatch": "MISMATCH",
        "not_found": "NOT FOUND",
        "low_confidence": "LOW CONFIDENCE",
        "retracted": "RETRACTED",
        "network_error": "NETWORK ERROR",
    }
    return mapping.get(result.status, result.status.upper())


def format_text_report(report: CheckReport) -> str:
    """Render a human-readable report keeping network failures separate from invalid citations."""
    lines: list[str] = []

    for res in report.results:
        badge = _status_badge(res)
        header = f"[{badge}] {res.citation_id}"
        if res.source:
            header += f" (source: {res.source})"
        lines.append(header)

        if res.matched_doi:
            lines.append(f"  DOI: {res.matched_doi}")
        if res.matched_pmid:
            lines.append(f"  PMID: {res.matched_pmid} (status: {res.pubmed_status or 'unchecked'})")
        if res.confidence is not None:
            tier = res.confidence_label or "unknown"
            lines.append(f"  Confidence: {res.confidence:.2f} ({tier})")
        if res.retracted:
            lines.append("  *** RETRACTED PAPER ***")
            for reason in res.retraction_reasons:
                lines.append(f"    - {reason}")
        for warn in res.warnings:
            lines.append(f"  Warning: {warn}")
        for issue in res.issues:
            lines.append(f"  Issue: {issue}")
        for err in res.network_errors:
            lines.append(f"  Network error: {err}")

    if report.invalid_results:
        lines.append("")
        lines.append(f"Invalid / Flagged Citations ({len(report.invalid_results)}):")
        for res in report.invalid_results:
            reasons = list(res.retraction_reasons) + list(res.issues)
            summary = "; ".join(reasons) if reasons else res.status
            lines.append(f"  - {res.citation_id} [{_status_badge(res)}]: {summary}")

    if report.network_error_results:
        lines.append("")
        lines.append(f"Network Failures ({len(report.network_error_results)}):")
        for res in report.network_error_results:
            for err in res.network_errors:
                lines.append(f"  - {res.citation_id}: {err}")

    lines.append("")
    lines.append(
        f"Summary: {len(report.results)} checked | "
        f"{report.valid_count} valid | "
        f"{len(report.invalid_results)} invalid | "
        f"{len(report.retracted_results)} retracted | "
        f"{len(report.network_error_results)} network failures | "
        f"exit code {report.exit_code}"
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="citations-checker",
        description=(
            "Verify citations against Crossref (DOI & title search), doi.org content "
            "negotiation (for non-Crossref DOIs), retraction metadata, and PubMed PMIDs."
        ),
        epilog=_format_exit_epilog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "input",
        help="Path to a .json, .bib, .md, or .txt reference file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=MEDIUM_CONFIDENCE_THRESHOLD,
        help=f"Minimum confidence score for no-DOI Crossref title matches (default: {MEDIUM_CONFIDENCE_THRESHOLD:.2f}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="HTTP request timeout in seconds (default: 15.0).",
    )
    parser.add_argument(
        "--mailto",
        default=None,
        help="Contact email for Crossref polite pool and PubMed E-utilities.",
    )
    parser.add_argument(
        "--pubmed-api-key",
        default=None,
        help="Optional NCBI E-utilities API key for higher PubMed rate limits.",
    )
    parser.add_argument(
        "--no-pubmed",
        action="store_true",
        help="Skip PubMed PMID validation.",
    )
    parser.add_argument(
        "--strict-missing",
        action="store_true",
        help="Treat fields missing from remote metadata as mismatches.",
    )
    return parser


def _load_stdin() -> list:
    text = sys.stdin.read()
    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        return parse_json_citations(text)
    if stripped.startswith("@"):
        return parse_bibtex_citations(text)
    return parse_text_references(text)


def main(argv: Sequence[str] | None = None, *, checker: CitationChecker | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        citations = _load_stdin() if args.input == "-" else load_citations(args.input)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error reading input '{args.input}': {exc}", file=sys.stderr)
        return EXIT_USAGE

    if not citations:
        print(f"Error: no references found in '{args.input}'; nothing was checked.", file=sys.stderr)
        return EXIT_USAGE

    active_checker = checker or CitationChecker(
        crossref_client=CrossrefClient(timeout=args.timeout, mailto=args.mailto),
        doi_client=DoiContentNegotiationClient(timeout=args.timeout),
        pubmed_client=PubMedClient(
            timeout=args.timeout,
            api_key=args.pubmed_api_key,
            mailto=args.mailto,
        ),
        min_confidence=args.min_confidence,
        check_pubmed=not args.no_pubmed,
        strict_missing=args.strict_missing,
    )

    report = active_checker.check_all(citations)

    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_text_report(report))

    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
