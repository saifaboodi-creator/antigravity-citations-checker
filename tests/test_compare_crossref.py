"""Mocked tests for Crossref field comparison (authors, journal, volume, pages, title, year)."""

from __future__ import annotations

import json
import unittest

from citations_checker import (
    Citation,
    CitationChecker,
    CrossrefClient,
    DoiContentNegotiationClient,
    HttpResponse,
    PubMedClient,
)


def _crossref_payload(message: dict) -> str:
    return json.dumps({"status": "ok", "message-type": "work", "message": message})


def _base_work() -> dict:
    return {
        "DOI": "10.1177/00220345231234567",
        "title": ["Advances in <i>dental</i> ceramic bonding"],
        "author": [
            {"family": "Smith", "given": "John A."},
            {"family": "Müller", "given": "Clara"},
            {"family": "van der Berg", "given": "Jan"},
        ],
        "container-title": ["Journal of Dental Research"],
        "short-container-title": ["J Dent Res"],
        "volume": "102",
        "page": "123-127",
        "published-print": {"date-parts": [[2023, 5]]},
    }


def _make_checker(work: dict) -> CitationChecker:
    def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
        if "api.crossref.org" in url:
            return HttpResponse(status=200, body=_crossref_payload(work))
        raise AssertionError(f"Unexpected HTTP call: {url}")

    return CitationChecker(
        crossref_client=CrossrefClient(http_get=fake_get),
        doi_client=DoiContentNegotiationClient(http_get=fake_get),
        pubmed_client=PubMedClient(http_get=fake_get),
    )


class TestCompareCrossref(unittest.TestCase):
    def test_exact_match_with_normalizations(self) -> None:
        citation = Citation(
            id="ok-1",
            title="Advances in dental ceramic bonding",
            authors=["Smith JA", "Muller C", "Jan van der Berg"],
            journal="J. Dent. Res.",
            volume="Vol. 102",
            pages="pp. 123–7",
            year=2023,
            doi="https://doi.org/10.1177/00220345231234567",
        )
        res = _make_checker(_base_work()).check(citation)
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.source, "crossref")
        self.assertEqual(res.issues, [])
        self.assertFalse(res.is_invalid)
        by_field = {c.field: c for c in res.comparisons}
        for field in ("title", "year", "authors", "journal", "volume", "pages"):
            self.assertEqual(by_field[field].status, "match", f"Expected {field} match")

    def test_et_al_author_prefix_matches(self) -> None:
        citation = Citation(
            id="etal-1",
            title="Advances in dental ceramic bonding",
            authors=["Smith J", "Muller C", "et al."],
            journal="Journal of Dental Research",
            volume="102",
            pages="123-127",
            year=2023,
            doi="10.1177/00220345231234567",
        )
        res = _make_checker(_base_work()).check(citation)
        self.assertEqual(res.status, "valid")
        authors_comp = next(c for c in res.comparisons if c.field == "authors")
        self.assertEqual(authors_comp.status, "match")
        self.assertIn("et al.", authors_comp.detail or "")

    def test_mismatched_authors_journal_volume_and_pages_flagged(self) -> None:
        citation = Citation(
            id="bad-fields",
            title="Advances in dental ceramic bonding",
            authors=["Jones B", "Muller C", "van der Berg J"],
            journal="Lancet Oncology",
            volume="99",
            pages="200-215",
            year=2023,
            doi="10.1177/00220345231234567",
        )
        res = _make_checker(_base_work()).check(citation)
        self.assertEqual(res.status, "mismatch")
        self.assertTrue(res.is_invalid)
        by_field = {c.field: c for c in res.comparisons}
        self.assertEqual(by_field["title"].status, "match")
        self.assertEqual(by_field["year"].status, "match")
        self.assertEqual(by_field["authors"].status, "mismatch")
        self.assertIn("first author differs", by_field["authors"].detail or "")
        self.assertEqual(by_field["journal"].status, "mismatch")
        self.assertEqual(by_field["volume"].status, "mismatch")
        self.assertEqual(by_field["pages"].status, "mismatch")

    def test_article_number_satisfies_pages(self) -> None:
        work = _base_work()
        work.pop("page")
        work["article-number"] = "100456"
        citation = Citation(
            id="artnum",
            title="Advances in dental ceramic bonding",
            authors=["Smith JA", "Muller C", "van der Berg J"],
            journal="Journal of Dental Research",
            volume="102",
            pages="100456",
            year=2023,
            doi="10.1177/00220345231234567",
        )
        res = _make_checker(work).check(citation)
        self.assertEqual(res.status, "valid")
        pages_comp = next(c for c in res.comparisons if c.field == "pages")
        self.assertEqual(pages_comp.status, "match")

    def test_journal_abbreviation_without_short_container_title(self) -> None:
        work = _base_work()
        work.pop("short-container-title")
        citation = Citation(
            id="abbr",
            title="Advances in dental ceramic bonding",
            authors=["Smith JA", "Muller C", "van der Berg J"],
            journal="J Dent Res",
            volume="102",
            pages="123-127",
            year=2023,
            doi="10.1177/00220345231234567",
        )
        res = _make_checker(work).check(citation)
        self.assertEqual(res.status, "valid")
        journal_comp = next(c for c in res.comparisons if c.field == "journal")
        self.assertEqual(journal_comp.status, "match")
        self.assertGreaterEqual(journal_comp.score or 0.0, 0.9)

    def test_strict_missing_flags_absent_remote_volume(self) -> None:
        work = _base_work()
        work.pop("volume")
        citation = Citation(
            id="strict-vol",
            title="Advances in dental ceramic bonding",
            authors=["Smith JA", "Muller C", "van der Berg J"],
            journal="Journal of Dental Research",
            volume="102",
            pages="123-127",
            year=2023,
            doi="10.1177/00220345231234567",
        )
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=200, body=_crossref_payload(work))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
            strict_missing=True,
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "mismatch")
        vol_comp = next(c for c in res.comparisons if c.field == "volume")
        self.assertEqual(vol_comp.status, "mismatch")

    def test_year_off_by_one_note(self) -> None:
        citation = Citation(
            id="year-1",
            title="Advances in dental ceramic bonding",
            authors=["Smith JA", "Muller C", "van der Berg J"],
            journal="Journal of Dental Research",
            volume="102",
            pages="123-127",
            year=2022,
            doi="10.1177/00220345231234567",
        )
        res = _make_checker(_base_work()).check(citation)
        self.assertEqual(res.status, "mismatch")
        year_comp = next(c for c in res.comparisons if c.field == "year")
        self.assertEqual(year_comp.status, "mismatch")
        self.assertIn("off by 1", year_comp.detail or "")


if __name__ == "__main__":
    unittest.main()
