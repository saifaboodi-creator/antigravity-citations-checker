"""Mocked tests for non-Crossref DOI resolution via doi.org content negotiation."""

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
from citations_checker.clients import CSL_JSON_ACCEPT


class TestDoiContentNegotiation(unittest.TestCase):
    def test_falls_back_to_doi_org_csl_json_and_matches(self) -> None:
        seen_requests: list[tuple[str, str]] = []
        csl_payload = {
            "DOI": "10.5281/zenodo.9999999",
            "title": "Open dataset for enamel microstructure imaging",
            "author": [{"family": "Garcia", "given": "Maria"}],
            "container-title": "Zenodo",
            "volume": "2",
            "page": "1-12",
            "issued": {"date-parts": [[2024, 3, 1]]},
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            seen_requests.append((url, headers.get("Accept", "")))
            if "api.crossref.org" in url:
                return HttpResponse(status=404, body="Resource not found.")
            if url.startswith("https://doi.org/10.5281/zenodo.9999999"):
                self.assertEqual(headers.get("Accept"), CSL_JSON_ACCEPT)
                return HttpResponse(status=200, body=json.dumps(csl_payload))
            raise AssertionError(f"Unexpected URL: {url}")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        citation = Citation(
            id="datacite-ok",
            title="Open dataset for enamel microstructure imaging",
            authors=["Garcia M"],
            journal="Zenodo",
            volume="2",
            pages="1-12",
            year=2024,
            doi="10.5281/zenodo.9999999",
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.source, "doi.org")
        self.assertEqual(res.matched_doi, "10.5281/zenodo.9999999")
        self.assertEqual(len(seen_requests), 2)
        self.assertIn("api.crossref.org", seen_requests[0][0])
        self.assertIn("doi.org", seen_requests[1][0])
        self.assertEqual(seen_requests[1][1], CSL_JSON_ACCEPT)

    def test_doi_org_compares_all_fields_same_as_crossref(self) -> None:
        csl_payload = {
            "DOI": "10.5281/zenodo.12345",
            "title": "Open dataset for enamel microstructure imaging",
            "author": [{"family": "Lopez", "given": "Carlos"}],
            "container-title": "Zenodo",
            "volume": "3",
            "page": "10-20",
            "issued": {"date-parts": [[2024]]},
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return HttpResponse(status=404, body="")
            return HttpResponse(status=200, body=json.dumps(csl_payload))

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        citation = Citation(
            id="datacite-bad",
            title="Open dataset for enamel microstructure imaging",
            authors=["Garcia M"],
            journal="Figshare",
            volume="1",
            pages="1-5",
            year=2024,
            doi="10.5281/zenodo.12345",
        )
        res = checker.check(citation)
        self.assertEqual(res.status, "mismatch")
        self.assertEqual(res.source, "doi.org")
        mismatched = {c.field for c in res.comparisons if c.status == "mismatch"}
        self.assertEqual(mismatched, {"authors", "journal", "volume", "pages"})

    def test_doi_not_found_anywhere(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=404, body="Not found")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(Citation(id="missing-doi", title="Ghost paper", doi="10.9999/nope"))
        self.assertEqual(res.status, "not_found")
        self.assertTrue(res.is_invalid)
        self.assertFalse(res.has_network_error)

    def test_doi_org_http_406_reports_metadata_error_not_network_error(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return HttpResponse(status=404, body="")
            return HttpResponse(status=406, body="Not Acceptable")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(Citation(id="no-csl", title="Legacy DOI", doi="10.1234/legacy"))
        self.assertEqual(res.status, "mismatch")
        self.assertTrue(res.is_invalid)
        self.assertFalse(res.has_network_error)
        self.assertIn("406", res.issues[0])

    def test_doi_org_non_json_html_reports_format_error(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return HttpResponse(status=404, body="")
            return HttpResponse(status=200, body="<html>Landing page</html>")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(Citation(id="html-doi", title="HTML DOI", doi="10.1234/html"))
        self.assertEqual(res.status, "mismatch")
        self.assertFalse(res.has_network_error)
        self.assertIn("valid CSL-JSON", res.issues[0])


if __name__ == "__main__":
    unittest.main()
