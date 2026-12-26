"""Mocked tests for retraction detection (Crossref & PubMed) and PMID validation."""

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


def _crossref(message: dict) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps({"message": message}))


def _pubmed(pmid: str, entry: dict) -> HttpResponse:
    return HttpResponse(
        status=200,
        body=json.dumps({"result": {"uids": [pmid], pmid: entry}}),
    )


class TestRetractionAndPubMed(unittest.TestCase):
    def test_crossref_updated_by_retraction_flagged(self) -> None:
        work = {
            "DOI": "10.1000/retracted1",
            "title": ["Claimed breakthrough in composite resin"],
            "author": [{"family": "Bad", "given": "Actor"}],
            "container-title": ["Journal of Testing"],
            "volume": "12",
            "page": "1-9",
            "issued": {"date-parts": [[2020]]},
            "updated-by": [
                {
                    "type": "retraction",
                    "label": "Retraction",
                    "DOI": "10.1000/retraction-notice",
                }
            ],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return _crossref(work)

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(
                id="ret-cr",
                title="Claimed breakthrough in composite resin",
                authors=["Bad A"],
                journal="Journal of Testing",
                volume="12",
                pages="1-9",
                year=2020,
                doi="10.1000/retracted1",
            )
        )
        self.assertEqual(res.status, "retracted")
        self.assertTrue(res.retracted)
        self.assertTrue(res.is_invalid)
        self.assertTrue(any("10.1000/retraction-notice" in r for r in res.retraction_reasons))

    def test_crossref_relation_is_retracted_by_flagged(self) -> None:
        work = {
            "DOI": "10.1000/retracted2",
            "title": ["Some study"],
            "author": [{"family": "Lee", "given": "Kim"}],
            "container-title": ["Journal of Science"],
            "issued": {"date-parts": [[2019]]},
            "relation": {
                "is-retracted-by": [{"id-type": "doi", "id": "10.1000/notice2"}]
            },
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return _crossref(work)

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(id="ret-rel", title="Some study", authors=["Lee K"], year=2019, doi="10.1000/retracted2")
        )
        self.assertEqual(res.status, "retracted")
        self.assertTrue(res.retracted)
        self.assertTrue(any("is-retracted-by" in r for r in res.retraction_reasons))

    def test_expression_of_concern_adds_warning_without_retraction(self) -> None:
        work = {
            "DOI": "10.1000/concern1",
            "title": ["Study under review"],
            "author": [{"family": "Chen", "given": "Wei"}],
            "container-title": ["Clinical Journal"],
            "issued": {"date-parts": [[2021]]},
            "updated-by": [{"type": "expression_of_concern", "label": "Expression of concern"}],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return _crossref(work)

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(id="concern", title="Study under review", authors=["Chen W"], year=2021, doi="10.1000/concern1")
        )
        self.assertEqual(res.status, "valid")
        self.assertFalse(res.retracted)
        self.assertTrue(res.expression_of_concern)
        self.assertTrue(any("expression of concern" in w.lower() for w in res.warnings))

    def test_valid_pmid_passes_and_cross_checks_doi(self) -> None:
        cr_work = {
            "DOI": "10.1177/00220345231234567",
            "title": ["Advances in dental ceramic bonding"],
            "author": [{"family": "Smith", "given": "John"}],
            "container-title": ["Journal of Dental Research"],
            "volume": "102",
            "page": "123-130",
            "issued": {"date-parts": [[2023]]},
        }
        pm_entry = {
            "uid": "37123456",
            "title": "Advances in dental ceramic bonding.",
            "authors": [{"name": "Smith J"}],
            "fulljournalname": "Journal of Dental Research",
            "source": "J Dent Res",
            "volume": "102",
            "pages": "123-130",
            "pubdate": "2023 May",
            "pubtype": ["Journal Article"],
            "articleids": [{"idtype": "doi", "value": "10.1177/00220345231234567"}],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return _crossref(cr_work)
            if "eutils.ncbi.nlm.nih.gov" in url:
                return _pubmed("37123456", pm_entry)
            raise AssertionError(f"Unexpected URL: {url}")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(
                id="pm-ok",
                title="Advances in dental ceramic bonding",
                authors=["Smith J"],
                journal="J Dent Res",
                volume="102",
                pages="123-130",
                year=2023,
                doi="10.1177/00220345231234567",
                pmid="PMID: 37123456",
            )
        )
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.pubmed_status, "valid")
        self.assertEqual(res.matched_pmid, "37123456")

    def test_pubmed_retracted_publication_flags_retracted_even_if_crossref_misses_it(self) -> None:
        cr_work = {
            "DOI": "10.1000/pm-ret",
            "title": ["Early enamel study"],
            "author": [{"family": "Doe", "given": "Jane"}],
            "container-title": ["Dental Journal"],
            "volume": "5",
            "page": "10-15",
            "issued": {"date-parts": [[2020]]},
        }
        pm_entry = {
            "uid": "12345678",
            "title": "Early enamel study.",
            "authors": [{"name": "Doe J"}],
            "fulljournalname": "Dental Journal",
            "volume": "5",
            "pages": "10-15",
            "pubdate": "2020 Jan",
            "pubtype": ["Journal Article", "Retracted Publication"],
            "articleids": [{"idtype": "doi", "value": "10.1000/pm-ret"}],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return _crossref(cr_work)
            return _pubmed("12345678", pm_entry)

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(
                id="pm-ret",
                title="Early enamel study",
                authors=["Doe J"],
                journal="Dental Journal",
                volume="5",
                pages="10-15",
                year=2020,
                doi="10.1000/pm-ret",
                pmid="12345678",
            )
        )
        self.assertEqual(res.status, "retracted")
        self.assertEqual(res.pubmed_status, "retracted")
        self.assertTrue(res.retracted)
        self.assertTrue(any("Retracted Publication" in r for r in res.retraction_reasons))

    def test_pubmed_doi_mismatch_and_invalid_pmid(self) -> None:
        cr_work = {
            "DOI": "10.1000/real-doi",
            "title": ["Study A"],
            "author": [{"family": "Smith", "given": "John"}],
            "issued": {"date-parts": [[2022]]},
        }
        pm_entry = {
            "uid": "999999",
            "title": "Study A.",
            "authors": [{"name": "Smith J"}],
            "pubdate": "2022",
            "pubtype": ["Journal Article"],
            "articleids": [{"idtype": "doi", "value": "10.1000/different-doi"}],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return _crossref(cr_work)
            return _pubmed("999999", pm_entry)

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res_mismatch = checker.check(
            Citation(id="pm-doi-mismatch", title="Study A", authors=["Smith J"], year=2022, doi="10.1000/real-doi", pmid="999999")
        )
        self.assertEqual(res_mismatch.status, "mismatch")
        self.assertEqual(res_mismatch.pubmed_status, "mismatch")
        self.assertTrue(any("DOI mismatch" in i for i in res_mismatch.issues))

        res_bad_fmt = checker.check(
            Citation(id="pm-badfmt", title="Study A", authors=["Smith J"], year=2022, doi="10.1000/real-doi", pmid="ABC-12")
        )
        self.assertEqual(res_bad_fmt.status, "mismatch")
        self.assertEqual(res_bad_fmt.pubmed_status, "invalid_format")

    def test_pubmed_not_found_flagged(self) -> None:
        cr_work = {
            "DOI": "10.1000/study-b",
            "title": ["Study B"],
            "author": [{"family": "Smith", "given": "John"}],
            "issued": {"date-parts": [[2022]]},
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "api.crossref.org" in url:
                return _crossref(cr_work)
            return HttpResponse(
                status=200,
                body=json.dumps({"result": {"uids": ["404040"], "404040": {"error": "cannot get document summary"}}}),
            )

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        res = checker.check(
            Citation(id="pm-missing", title="Study B", authors=["Smith J"], year=2022, doi="10.1000/study-b", pmid="404040")
        )
        self.assertEqual(res.status, "mismatch")
        self.assertEqual(res.pubmed_status, "not_found")
        self.assertTrue(any("PMID not found" in i for i in res.issues))


if __name__ == "__main__":
    unittest.main()
