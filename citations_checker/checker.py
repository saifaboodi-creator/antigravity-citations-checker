"""Field comparison, Crossref title-match scoring, and citation check orchestration."""

from __future__ import annotations

from .clients import (
    CrossrefClient,
    DoiContentNegotiationClient,
    MetadataFormatError,
    NetworkError,
    PubMedClient,
)
from .models import CheckReport, CheckResult, Citation, FieldComparison, WorkMetadata
from .normalize import (
    has_et_al,
    journal_similarity,
    normalize_authors,
    normalize_doi,
    normalize_pages,
    normalize_pmid,
    normalize_volume,
    title_similarity,
)

TITLE_MATCH_THRESHOLD = 0.85
HIGH_CONFIDENCE_THRESHOLD = 0.85
MEDIUM_CONFIDENCE_THRESHOLD = 0.60


def confidence_label(score: float) -> str:
    """Map a confidence score in [0.0, 1.0] to a human-readable tier."""
    if score >= HIGH_CONFIDENCE_THRESHOLD:
        return "high"
    if score >= MEDIUM_CONFIDENCE_THRESHOLD:
        return "medium"
    return "low"


def _compare_authors(expected_raw: list[str], actual_raw: list[str], strict_missing: bool) -> FieldComparison:
    if not expected_raw:
        return FieldComparison(field="authors", status="missing_local", actual=", ".join(actual_raw) or None)
    if not actual_raw:
        return FieldComparison(
            field="authors",
            status="mismatch" if strict_missing else "missing_remote",
            expected=", ".join(expected_raw),
            detail="Remote metadata does not include authors",
        )

    exp = normalize_authors(expected_raw)
    act = normalize_authors(actual_raw)
    truncated = has_et_al(expected_raw)

    if not exp:
        return FieldComparison(field="authors", status="missing_local", actual=", ".join(actual_raw))
    if not act:
        return FieldComparison(
            field="authors",
            status="mismatch" if strict_missing else "missing_remote",
            expected=", ".join(expected_raw),
            detail="Remote metadata does not include parseable author surnames",
        )

    if truncated:
        target = act[: len(exp)]
    else:
        target = act

    matches = sum(1 for a, b in zip(exp, target) if a == b)
    denom = max(len(exp), len(target))
    score = round(matches / denom, 4) if denom else 0.0

    first_matches = exp[0] == act[0]
    exact_match = (exp == target) if truncated else (exp == act)

    if exact_match:
        return FieldComparison(
            field="authors",
            status="match",
            expected=", ".join(expected_raw),
            actual=", ".join(actual_raw),
            score=1.0,
            detail="Matched leading authors (et al.)" if truncated else "Exact author surname match",
        )

    details: list[str] = []
    if not first_matches:
        details.append(f"first author differs ('{exp[0]}' vs '{act[0]}')")
    if not truncated and len(exp) != len(act):
        details.append(f"author count differs ({len(exp)} vs {len(act)})")
    mismatched_positions = [
        f"#{i + 1} '{e}' vs '{a}'"
        for i, (e, a) in enumerate(zip(exp, target))
        if e != a
    ]
    if mismatched_positions:
        details.append("mismatched: " + ", ".join(mismatched_positions[:3]))
    elif truncated and len(exp) > len(act):
        details.append(f"citation lists more authors ({len(exp)}) than metadata ({len(act)})")

    return FieldComparison(
        field="authors",
        status="mismatch",
        expected=", ".join(expected_raw),
        actual=", ".join(actual_raw),
        score=score,
        detail="; ".join(details) or "Author list mismatch",
    )


def _compare_journal(
    expected: str | None,
    work: WorkMetadata,
    strict_missing: bool,
) -> FieldComparison:
    actual_display = work.journal or work.short_journal
    if not expected:
        return FieldComparison(field="journal", status="missing_local", actual=actual_display)
    candidates = [c for c in (work.journal, work.short_journal) if c]
    if not candidates:
        return FieldComparison(
            field="journal",
            status="mismatch" if strict_missing else "missing_remote",
            expected=expected,
            detail="Remote metadata does not include journal/container title",
        )

    matched, score = journal_similarity(expected, candidates)
    return FieldComparison(
        field="journal",
        status="match" if matched else "mismatch",
        expected=expected,
        actual=actual_display,
        score=score,
        detail=None if matched else f"Journal mismatch (similarity {score:.2f})",
    )


def _compare_volume(expected: str | None, actual: str | None, strict_missing: bool) -> FieldComparison:
    if not expected:
        return FieldComparison(field="volume", status="missing_local", actual=actual)
    if not actual:
        return FieldComparison(
            field="volume",
            status="mismatch" if strict_missing else "missing_remote",
            expected=expected,
            detail="Remote metadata does not include volume",
        )

    norm_exp = normalize_volume(expected)
    norm_act = normalize_volume(actual)
    matched = norm_exp == norm_act
    return FieldComparison(
        field="volume",
        status="match" if matched else "mismatch",
        expected=expected,
        actual=actual,
        score=1.0 if matched else 0.0,
        detail=None if matched else f"Volume mismatch ('{norm_exp}' vs '{norm_act}')",
    )


def _compare_pages(
    expected: str | None,
    work: WorkMetadata,
    strict_missing: bool,
) -> FieldComparison:
    actual_display = work.pages or work.article_number
    if not expected:
        return FieldComparison(field="pages", status="missing_local", actual=actual_display)
    candidates = [c for c in (work.pages, work.article_number) if c]
    if not candidates:
        return FieldComparison(
            field="pages",
            status="mismatch" if strict_missing else "missing_remote",
            expected=expected,
            detail="Remote metadata does not include pages or article number",
        )

    norm_exp = normalize_pages(expected)
    norm_candidates = [normalize_pages(c) for c in candidates if c]
    matched = norm_exp in norm_candidates
    return FieldComparison(
        field="pages",
        status="match" if matched else "mismatch",
        expected=expected,
        actual=actual_display,
        score=1.0 if matched else 0.0,
        detail=None if matched else f"Pages mismatch ('{norm_exp}' vs '{normalize_pages(actual_display)}')",
    )


def _compare_title(expected: str | None, actual: str | None, strict_missing: bool) -> FieldComparison:
    if not expected:
        return FieldComparison(field="title", status="missing_local", actual=actual)
    if not actual:
        return FieldComparison(
            field="title",
            status="mismatch" if strict_missing else "missing_remote",
            expected=expected,
            detail="Remote metadata does not include title",
        )

    score = round(title_similarity(expected, actual), 4)
    matched = score >= TITLE_MATCH_THRESHOLD
    return FieldComparison(
        field="title",
        status="match" if matched else "mismatch",
        expected=expected,
        actual=actual,
        score=score,
        detail=None if matched else f"Title similarity {score:.2f} below {TITLE_MATCH_THRESHOLD:.2f}",
    )


def _compare_year(expected: int | None, actual: int | None, strict_missing: bool) -> FieldComparison:
    if expected is None:
        return FieldComparison(
            field="year",
            status="missing_local",
            actual=str(actual) if actual is not None else None,
        )
    if actual is None:
        return FieldComparison(
            field="year",
            status="mismatch" if strict_missing else "missing_remote",
            expected=str(expected),
            detail="Remote metadata does not include publication year",
        )

    matched = expected == actual
    detail = None
    if not matched:
        if abs(expected - actual) == 1:
            detail = f"Year off by 1 ({expected} vs {actual}; possible online-first vs print date)"
        else:
            detail = f"Year mismatch ({expected} vs {actual})"
    return FieldComparison(
        field="year",
        status="match" if matched else "mismatch",
        expected=str(expected),
        actual=str(actual),
        score=1.0 if matched else (0.5 if abs(expected - actual) == 1 else 0.0),
        detail=detail,
    )


def compare_metadata(
    citation: Citation,
    work: WorkMetadata,
    *,
    strict_missing: bool = False,
) -> list[FieldComparison]:
    """Compare title, year, authors, journal, volume, and pages against remote metadata."""
    return [
        _compare_title(citation.title, work.title, strict_missing),
        _compare_year(citation.year, work.year, strict_missing),
        _compare_authors(citation.authors, work.authors, strict_missing),
        _compare_journal(citation.journal, work, strict_missing),
        _compare_volume(citation.volume, work.volume, strict_missing),
        _compare_pages(citation.pages, work, strict_missing),
    ]


def score_candidate(citation: Citation, work: WorkMetadata) -> float:
    """Compute a deterministic confidence score in [0.0, 1.0] for a title-search candidate."""
    if not citation.title or not work.title:
        return 0.0

    t_score = title_similarity(citation.title, work.title)
    weighted_sum = t_score * 0.55
    total_weight = 0.55

    if citation.authors:
        exp_authors = normalize_authors(citation.authors)
        act_authors = normalize_authors(work.authors)
        if exp_authors and act_authors:
            exp_set = set(exp_authors)
            act_set = set(act_authors)
            overlap = len(exp_set & act_set) / len(exp_set)
            first_bonus = 0.25 if exp_authors[0] == act_authors[0] else 0.0
            a_score = min(1.0, overlap * 0.75 + first_bonus)
        else:
            a_score = 0.0
        weighted_sum += a_score * 0.20
        total_weight += 0.20

    if citation.year is not None:
        if work.year is None:
            y_score = 0.0
        elif citation.year == work.year:
            y_score = 1.0
        elif abs(citation.year - work.year) == 1:
            y_score = 0.35
        else:
            y_score = 0.0
        weighted_sum += y_score * 0.15
        total_weight += 0.15

    if citation.journal:
        _, j_score = journal_similarity(citation.journal, [work.journal, work.short_journal])
        weighted_sum += j_score * 0.10
        total_weight += 0.10

    raw_score = weighted_sum / total_weight
    # Cap title-only matches slightly below a multi-field verified match (1.0).
    if total_weight == 0.55:
        raw_score = min(raw_score, 0.90)
    return round(raw_score, 4)


class CitationChecker:
    """Runs live verification checks against Crossref, doi.org, and PubMed."""

    def __init__(
        self,
        *,
        crossref_client: CrossrefClient | None = None,
        doi_client: DoiContentNegotiationClient | None = None,
        pubmed_client: PubMedClient | None = None,
        min_confidence: float = MEDIUM_CONFIDENCE_THRESHOLD,
        check_pubmed: bool = True,
        strict_missing: bool = False,
    ) -> None:
        self.crossref_client = crossref_client or CrossrefClient()
        self.doi_client = doi_client or DoiContentNegotiationClient()
        self.pubmed_client = pubmed_client or PubMedClient()
        self.min_confidence = min_confidence
        self.check_pubmed = check_pubmed
        self.strict_missing = strict_missing

    def _apply_work_comparison(self, result: CheckResult, citation: Citation, work: WorkMetadata) -> None:
        comparisons = compare_metadata(citation, work, strict_missing=self.strict_missing)
        result.comparisons = comparisons
        for comp in comparisons:
            if comp.status == "mismatch":
                msg = f"[{work.source}] {comp.field}: {comp.detail or f'{comp.expected!r} != {comp.actual!r}'}"
                result.issues.append(msg)
        if work.retracted:
            result.retracted = True
            for reason in work.retraction_reasons:
                entry = f"{work.source}: {reason}"
                if entry not in result.retraction_reasons:
                    result.retraction_reasons.append(entry)
        if work.expression_of_concern:
            result.expression_of_concern = True
            result.warnings.append(f"{work.source}: paper has an expression of concern")
        if work.notice_for:
            result.warnings.append(
                f"{work.source}: this DOI is a retraction notice for {work.notice_for}, not the paper itself"
            )

    def _check_doi(self, result: CheckResult, citation: Citation, norm_doi: str) -> None:
        work: WorkMetadata | None = None
        try:
            work = self.crossref_client.get_work(norm_doi)
        except NetworkError as exc:
            result.network_errors.append(f"Crossref DOI lookup failed for {norm_doi}: {exc}")
            return

        if work is None:
            # Non-Crossref DOI: fall back to doi.org CSL-JSON content negotiation.
            try:
                work = self.doi_client.get_work(norm_doi)
            except NetworkError as exc:
                result.network_errors.append(f"doi.org lookup failed for {norm_doi}: {exc}")
                return
            except MetadataFormatError as exc:
                result.status = "mismatch"
                result.issues.append(
                    f"DOI {norm_doi} is not in Crossref and doi.org content negotiation failed: {exc.message}"
                )
                return

            if work is None:
                result.status = "not_found"
                result.issues.append(f"DOI not found in Crossref or doi.org: {norm_doi}")
                return

        result.source = work.source
        result.matched_doi = work.doi or norm_doi
        result.matched_title = work.title
        self._apply_work_comparison(result, citation, work)

    def _check_title_search(self, result: CheckResult, citation: Citation) -> None:
        if not citation.title:
            result.status = "not_found"
            result.issues.append("Citation has neither a DOI nor a title to verify")
            return

        try:
            candidates = self.crossref_client.search_by_title(
                citation.title,
                authors=citation.authors,
                year=citation.year,
            )
        except NetworkError as exc:
            result.network_errors.append(f"Crossref title search failed: {exc}")
            return

        if not candidates:
            result.source = "crossref-search"
            result.status = "not_found"
            result.confidence = 0.0
            result.confidence_label = confidence_label(0.0)
            result.issues.append("No matching Crossref record found for title")
            return

        best_work, best_score = max(
            ((cand, score_candidate(citation, cand)) for cand in candidates),
            key=lambda pair: pair[1],
        )
        if best_work.notice_for and not citation.title.lower().lstrip(" [").startswith("retract"):
            # "Retraction: X" outranked X itself; check the paper, not its notice.
            try:
                paper = self.crossref_client.get_work(best_work.notice_for)
            except NetworkError as exc:
                result.network_errors.append(f"Crossref DOI lookup failed for {best_work.notice_for}: {exc}")
                return
            if paper is not None:
                best_work, best_score = paper, score_candidate(citation, paper)
        result.source = "crossref-search"
        result.matched_doi = best_work.doi
        result.matched_title = best_work.title
        result.confidence = best_score
        result.confidence_label = confidence_label(best_score)

        if best_score < self.min_confidence:
            result.status = "low_confidence"
            result.issues.append(
                f"Best Crossref title match had low confidence ({best_score:.2f}, "
                f"threshold {self.min_confidence:.2f}): {best_work.title!r}"
            )
            if best_work.retracted:
                result.retracted = True
                for reason in best_work.retraction_reasons:
                    result.retraction_reasons.append(f"crossref-search: {reason}")
            return

        self._apply_work_comparison(result, citation, best_work)

    def _check_pubmed(self, result: CheckResult, citation: Citation) -> None:
        norm_pmid, valid_format = normalize_pmid(citation.pmid)
        if not norm_pmid:
            if not valid_format:
                result.pubmed_status = "invalid_format"
                result.issues.append(f"Invalid PMID format: {citation.pmid!r}")
            return
        if not valid_format:
            result.pubmed_status = "invalid_format"
            result.issues.append(f"Invalid PMID format (expected digits): {citation.pmid!r}")
            return

        result.matched_pmid = norm_pmid
        try:
            pm_work = self.pubmed_client.get_article(norm_pmid)
        except NetworkError as exc:
            result.pubmed_status = "network_error"
            result.network_errors.append(f"PubMed lookup failed for PMID {norm_pmid}: {exc}")
            return

        if pm_work is None:
            result.pubmed_status = "not_found"
            result.issues.append(f"PMID not found in PubMed: {norm_pmid}")
            return

        pm_issues: list[str] = []
        if pm_work.retracted:
            result.retracted = True
            for reason in pm_work.retraction_reasons:
                entry = f"pubmed: {reason}"
                if entry not in result.retraction_reasons:
                    result.retraction_reasons.append(entry)
        if pm_work.expression_of_concern:
            result.expression_of_concern = True
            result.warnings.append("pubmed: paper has an expression of concern")

        expected_doi = normalize_doi(citation.doi) or result.matched_doi
        if expected_doi and pm_work.doi and expected_doi != pm_work.doi:
            pm_issues.append(f"[pubmed] doi: DOI mismatch ('{expected_doi}' vs '{pm_work.doi}')")
        elif not result.matched_doi and pm_work.doi:
            result.matched_doi = pm_work.doi

        pm_comparisons = compare_metadata(citation, pm_work, strict_missing=self.strict_missing)
        result.pubmed_comparisons = pm_comparisons
        for comp in pm_comparisons:
            if comp.status == "mismatch":
                pm_issues.append(
                    f"[pubmed] {comp.field}: {comp.detail or f'{comp.expected!r} != {comp.actual!r}'}"
                )

        result.issues.extend(pm_issues)
        if pm_work.retracted:
            result.pubmed_status = "retracted"
        elif pm_issues:
            result.pubmed_status = "mismatch"
        else:
            result.pubmed_status = "valid"

    def check(self, citation: Citation) -> CheckResult:
        """Verify a single Citation entry."""
        result = CheckResult(citation_id=citation.id, status="valid")
        norm_doi = normalize_doi(citation.doi)

        if norm_doi:
            self._check_doi(result, citation, norm_doi)
        else:
            self._check_title_search(result, citation)

        if self.check_pubmed and citation.pmid is not None and str(citation.pmid).strip():
            self._check_pubmed(result, citation)

        # Resolve final status while preserving distinct network failure tracking.
        if result.retracted:
            result.status = "retracted"
        elif result.network_errors and not result.issues:
            result.status = "network_error"
        elif result.status in ("not_found", "low_confidence"):
            pass
        elif result.issues:
            result.status = "mismatch"
        else:
            result.status = "valid"

        return result

    def check_all(self, citations: list[Citation]) -> CheckReport:
        """Verify all citations and return an aggregate CheckReport."""
        return CheckReport(results=[self.check(c) for c in citations])
