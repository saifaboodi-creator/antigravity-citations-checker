"""Mocked tests for Crossref title search and confidence scoring (entries without DOI)."""

from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs, urlparse

from citations_checker import (
    Citation,
    CitationChecker,
    CrossrefClient,
    DoiContentNegotiationClient,
    HttpResponse,
    PubMedClient,
)


def _search_payload(items: list[dict]) -> str:
    return json.dumps({"status": "ok", "message-type": "work-list", "message": {"items": items}})


class TestTitleSearch(unittest.TestCase):
    def test_picks_best_candidate_with_high_confidence(self) -> None:
        captured_urls: list[str] = []
        candidates = [
            {
                "DOI": "10.1000/wrong",
                "title": ["Unrelated zirconia review"],
                "author": [{"family": "Brown", "given": "Alan"}],
                "container-title": ["Other Journal"],
                "volume": "1",
                "page": "1-10",
                "issued": {"date-parts": [[2018]]},
            },
            {
                "DOI": "10.1016/j.dental.2022.01.005",
                "title": ["Surface conditioning of zirconia restorations"],
                "author": [
                    {"family": "Patel", "given": "Arun"},
                    {"family": "Kim", "given": "Soo"},
                ],
                "container-title": ["Dental Materials"],
                "volume": "39",
                "page": "45-52",
                "published-print": {"date-parts": [[2022]]},
            },
        ]

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            captured_urls.append(url)
            return HttpResponse(status=200, body=_search_payload(candidates))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        citation = Citation(
            id="nodoi-1",
            title="Surface conditioning of zirconia restorations",
            authors=["Patel A", "Kim S"],
            journal="Dental Materials",
            volume="39",
            pages="45-52",
            year=2022,
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.source, "crossref-search")
        self.assertEqual(res.matched_doi, "10.1016/j.dental.2022.01.005")
        self.assertEqual(res.confidence, 1.0)
        self.assertEqual(res.confidence_label, "high")

        # Verify query.title was passed to Crossref search endpoint
        qs = parse_qs(urlparse(captured_urls[0]).query)
        self.assertEqual(qs["query.title"], ["Surface conditioning of zirconia restorations"])

    def test_low_confidence_match_is_flagged(self) -> None:
        candidates = [
            {
                "DOI": "10.1000/poor-match",
                "title": ["Completely different clinical trial on implants"],
                "author": [{"family": "Wrong", "given": "Author"}],
                "container-title": ["Journal of Surgery"],
                "issued": {"date-parts": [[2015]]},
            }
        ]

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=200, body=_search_payload(candidates))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
            min_confidence=0.60,
        )
        citation = Citation(
            id="nodoi-low",
            title="Surface conditioning of zirconia restorations",
            authors=["Patel A"],
            year=2022,
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "low_confidence")
        self.assertTrue(res.is_invalid)
        self.assertIsNotNone(res.confidence)
        self.assertLess(res.confidence or 1.0, 0.60)
        self.assertEqual(res.confidence_label, "low")

    def test_no_candidates_returns_not_found(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=200, body=_search_payload([]))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(Citation(id="nodoi-empty", title="Nonexistent Paper Title XYZ"))
        self.assertEqual(res.status, "not_found")
        self.assertEqual(res.confidence, 0.0)
        self.assertEqual(res.confidence_label, "low")
        self.assertTrue(res.is_invalid)

    def test_title_only_exact_match_reports_high_confidence_below_one(self) -> None:
        candidates = [
            {
                "DOI": "10.1000/exact-title",
                "title": ["Enamel remineralization with bioactive glass"],
                "issued": {"date-parts": [[2021]]},
            }
        ]

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=200, body=_search_payload(candidates))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(id="title-only", title="Enamel remineralization with bioactive glass")
        )
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.confidence, 0.9)
        self.assertEqual(res.confidence_label, "high")

    def test_medium_confidence_detects_field_mismatch(self) -> None:
        candidates = [
            {
                "DOI": "10.1000/med",
                "title": ["Surface conditioning of zirconia restorations"],
                "author": [{"family": "Patel", "given": "Arun"}],
                "container-title": ["Dental Materials"],
                "volume": "40",
                "page": "100-110",
                "issued": {"date-parts": [[2022]]},
            }
        ]

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=200, body=_search_payload(candidates))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        citation = Citation(
            id="nodoi-mismatch",
            title="Surface conditioning of zirconia restorations",
            authors=["Patel A"],
            journal="Dental Materials",
            volume="39",
            pages="45-52",
            year=2022,
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "mismatch")
        self.assertEqual(res.confidence, 1.0)
        mismatched = {c.field for c in res.comparisons if c.status == "mismatch"}
        self.assertEqual(mismatched, {"volume", "pages"})


if __name__ == "__main__":
    unittest.main()
