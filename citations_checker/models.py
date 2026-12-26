"""Data models and documented exit codes for citation verification."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# Documented CLI exit codes.
# Note: 2 is reserved for CLI usage/input errors (matching argparse).
EXIT_OK = 0
EXIT_INVALID = 1
EXIT_USAGE = 2
EXIT_NETWORK_ERROR = 3
EXIT_INVALID_AND_NETWORK = 4

EXIT_CODE_DESCRIPTIONS = {
    EXIT_OK: "All citations verified with no errors, retractions, or network failures.",
    EXIT_INVALID: "One or more citations failed validation (mismatch, retraction, unknown DOI/PMID, or low-confidence match).",
    EXIT_USAGE: "Invalid CLI arguments, unreadable input file, or no references found in it.",
    EXIT_NETWORK_ERROR: "One or more network or upstream service failures occurred (no invalid citations detected).",
    EXIT_INVALID_AND_NETWORK: "Both invalid/flagged citations and network/upstream failures occurred.",
}


@dataclass
class Citation:
    """A citation entry to verify against live bibliographic databases."""

    id: str
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    journal: str | None = None
    volume: str | None = None
    pages: str | None = None
    year: int | None = None
    doi: str | None = None
    pmid: str | None = None
    raw: str | None = None


@dataclass
class WorkMetadata:
    """Normalized bibliographic metadata returned by Crossref, doi.org, or PubMed."""

    source: str  # "crossref", "doi.org", or "pubmed"
    doi: str | None = None
    pmid: str | None = None
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    journal: str | None = None
    short_journal: str | None = None
    volume: str | None = None
    pages: str | None = None
    article_number: str | None = None
    year: int | None = None
    retracted: bool = False
    retraction_reasons: list[str] = field(default_factory=list)
    expression_of_concern: bool = False
    notice_for: str | None = None  # DOI of the retracted paper, if this record is the notice
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class FieldComparison:
    """Result of comparing a single bibliographic field between citation and metadata."""

    field: str
    status: str  # "match", "mismatch", "missing_local", "missing_remote"
    expected: str | None = None
    actual: str | None = None
    score: float | None = None
    detail: str | None = None


@dataclass
class CheckResult:
    """Verification outcome for a single citation."""

    citation_id: str
    status: str  # "valid", "mismatch", "not_found", "retracted", "low_confidence", "network_error"
    source: str | None = None
    matched_doi: str | None = None
    matched_pmid: str | None = None
    matched_title: str | None = None
    confidence: float | None = None
    confidence_label: str | None = None
    comparisons: list[FieldComparison] = field(default_factory=list)
    retracted: bool = False
    retraction_reasons: list[str] = field(default_factory=list)
    expression_of_concern: bool = False
    pubmed_status: str | None = None  # "valid", "not_found", "invalid_format", "mismatch", "network_error"
    pubmed_comparisons: list[FieldComparison] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    network_errors: list[str] = field(default_factory=list)

    @property
    def is_invalid(self) -> bool:
        """Return True if the citation itself failed validation or is retracted."""
        return (
            self.retracted
            or self.status in {"mismatch", "not_found", "low_confidence"}
            or bool(self.issues)
        )

    @property
    def has_network_error(self) -> bool:
        """Return True if any upstream lookup failed due to a network/service error."""
        return self.status == "network_error" or bool(self.network_errors)

    def to_dict(self) -> dict[str, Any]:
        """Serialize this result to a JSON-compatible dict."""
        data = asdict(self)
        data["is_invalid"] = self.is_invalid
        data["has_network_error"] = self.has_network_error
        return data


@dataclass
class CheckReport:
    """Aggregate report covering all checked citations."""

    results: list[CheckResult] = field(default_factory=list)

    @property
    def valid_count(self) -> int:
        return sum(1 for r in self.results if r.status == "valid" and not r.has_network_error)

    @property
    def invalid_results(self) -> list[CheckResult]:
        return [r for r in self.results if r.is_invalid]

    @property
    def network_error_results(self) -> list[CheckResult]:
        return [r for r in self.results if r.has_network_error]

    @property
    def retracted_results(self) -> list[CheckResult]:
        return [r for r in self.results if r.retracted]

    @property
    def exit_code(self) -> int:
        has_invalid = bool(self.invalid_results)
        has_network = bool(self.network_error_results)
        if has_invalid and has_network:
            return EXIT_INVALID_AND_NETWORK
        if has_network:
            return EXIT_NETWORK_ERROR
        if has_invalid:
            return EXIT_INVALID
        return EXIT_OK

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": {
                "total": len(self.results),
                "valid": self.valid_count,
                "invalid": len(self.invalid_results),
                "retracted": len(self.retracted_results),
                "network_errors": len(self.network_error_results),
                "exit_code": self.exit_code,
            },
            "invalid_citations": [r.to_dict() for r in self.invalid_results],
            "network_failures": [
                {"citation_id": r.citation_id, "errors": list(r.network_errors)}
                for r in self.network_error_results
            ],
            "results": [r.to_dict() for r in self.results],
        }
