"""Regression tests. Crossref fixtures are trimmed copies of real API records."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from citations_checker.checker import CitationChecker, compare_metadata
from citations_checker.cli import main
from citations_checker.clients import (
    CrossrefClient,
    DoiContentNegotiationClient,
    HttpResponse,
    PubMedClient,
    RateLimitedHttpGet,
    parse_csl_work,
)
from citations_checker.models import EXIT_OK, EXIT_USAGE, Citation, WorkMetadata
from citations_checker.parser import parse_bibtex_citations, parse_text_references

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _check_fixture(name: str):
    """Cite a real record exactly as Crossref describes it, then check it."""
    payload = _load(name)
    work = parse_csl_work(payload["message"], "crossref")

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
        return HttpResponse(status=200, body=json.dumps(payload))

    checker = CitationChecker(
        crossref_client=CrossrefClient(http_get=fake_get),
        doi_client=DoiContentNegotiationClient(http_get=fake_get),
        pubmed_client=PubMedClient(http_get=fake_get),
    )
    return checker.check(
        Citation(
            id=name,
            title=work.title,
            authors=work.authors,
            journal=work.journal,
            volume=work.volume,
            pages=work.pages,
            year=work.year,
            doi=work.doi,
        )
    )


class TestRealCrossrefRecords(unittest.TestCase):
    def test_retracted_paper_with_unmarked_title_is_flagged(self) -> None:
        res = _check_fixture("crossref_retracted_paper")
        self.assertEqual(res.status, "retracted")
        self.assertTrue(any("10.4012/dmj.2012-144-e" in r for r in res.retraction_reasons))

    def test_retracted_paper_with_fullwidth_colon_title_is_flagged(self) -> None:
        self.assertEqual(_check_fixture("crossref_retracted_fullwidth_title").status, "retracted")

    def test_retraction_notice_is_not_itself_retracted(self) -> None:
        res = _check_fixture("crossref_retraction_notice")
        self.assertFalse(res.retracted)
        self.assertEqual(res.status, "valid")
        self.assertTrue(any("notice" in w and "10.4012/dmj.2013-267" in w for w in res.warnings))

    def test_title_search_hitting_a_notice_checks_the_paper(self) -> None:
        notice = _load("crossref_retraction_notice")["message"]
        doi = "10.4012/dmj.2013-267"
        title = notice["title"][0].removeprefix("Retraction: ")
        paper = {
            "DOI": doi,
            "title": [title],
            "updated-by": [{"type": "retraction", "DOI": "10.4012/dmj.2013-267-e"}],
        }

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            message = {"items": [notice]} if "?" in url else paper
            return HttpResponse(status=200, body=json.dumps({"message": message}))

        res = CitationChecker(crossref_client=CrossrefClient(http_get=fake_get)).check(Citation("n", title=title))
        self.assertEqual(res.status, "retracted")
        self.assertEqual(res.matched_doi, doi)

    def test_ordinary_paper_is_valid(self) -> None:
        res = _check_fixture("crossref_valid_paper")
        self.assertEqual(res.status, "valid")
        self.assertEqual(res.warnings, [])

    def test_same_notice_from_two_sources_is_reported_once(self) -> None:
        # Real records often list one notice twice: publisher and Retraction Watch.
        upd = {"type": "retraction", "label": "Retraction", "DOI": "10.1038/nature13598"}
        work = parse_csl_work(
            {"title": ["X"], "updated-by": [{**upd, "source": "publisher"}, {**upd, "source": "retraction-watch"}]},
            "crossref",
        )
        self.assertEqual(len(work.retraction_reasons), 1)

    def test_correction_is_not_a_retraction(self) -> None:
        work = parse_csl_work({"title": ["X"], "updated-by": [{"type": "correction", "DOI": "10.1/c"}]}, "crossref")
        self.assertFalse(work.retracted)


class TestReferenceLists(unittest.TestCase):
    REF_A = "Smith JA, Doe J. Ceramic bonding. J Dent Res. 2023;102(2):123-130."
    REF_B = "Lee K. Zirconia wear. Dent Mater. 2020;36:45-52."

    def _assert_both_read(self, text: str) -> None:
        items = parse_text_references(text)
        self.assertEqual([c.id for c in items], ["1", "2"])
        self.assertEqual([c.title for c in items], ["Ceramic bonding", "Zirconia wear"])
        self.assertEqual([c.volume for c in items], ["102", "36"])

    def test_numbering_styles(self) -> None:
        for style in ("{}. ", "[{}] ", "({}) ", "{}) "):
            with self.subTest(style=style):
                self._assert_both_read(f"{style.format(1)}{self.REF_A}\n{style.format(2)}{self.REF_B}\n")

    def test_unnumbered_and_bulleted_lists(self) -> None:
        self._assert_both_read(f"{self.REF_A}\n\n{self.REF_B}\n")
        self._assert_both_read(f"- {self.REF_A}\n- {self.REF_B}\n")

    def test_reference_heading_any_level_or_case(self) -> None:
        for heading in ("# REFERENCES", "### references", "## References:"):
            with self.subTest(heading=heading):
                self._assert_both_read(
                    f"# Intro\n1. A numbered point from 2020.\n\n{heading}\n1. {self.REF_A}\n2. {self.REF_B}\n"
                )

    def test_unread_lines_are_reported(self) -> None:
        with self.assertLogs("citations_checker.parser", "WARNING") as logs:
            items = parse_text_references(f"## References\n1. {self.REF_A}\n{self.REF_B}\n")
        self.assertEqual(len(items), 1)
        self.assertIn("1 line", logs.output[0])

    def test_no_references_is_an_error_not_a_pass(self) -> None:
        for suffix, text in ((".txt", "nothing to see here\n"), (".json", "[]"), (".bib", "% empty\n")):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"refs{suffix}"
                path.write_text(text, encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    code = main([str(path)])
                self.assertEqual(code, EXIT_USAGE)
                self.assertNotEqual(code, EXIT_OK)
                self.assertIn("no references", err.getvalue().lower())


class TestBibtexAuthors(unittest.TestCase):
    def _authors(self, value: str) -> list[str]:
        return parse_bibtex_citations(f"@article{{a, author = {{{value}}}, title = {{T}}}}")[0].authors

    def test_single_author_is_not_split(self) -> None:
        authors = self._authors("Smith, John")
        self.assertEqual(authors, ["Smith, John"])
        comps = compare_metadata(Citation("a", authors=authors), WorkMetadata("crossref", authors=["Smith, John"]))
        self.assertEqual({c.field: c.status for c in comps}["authors"], "match")

    def test_and_others_means_et_al(self) -> None:
        self.assertEqual(self._authors("Smith, John and others"), ["Smith, John", "et al."])


class TestRateLimiting(unittest.TestCase):
    CROSSREF = "https://api.crossref.org/works/10.1/x"

    def _client(self, responses: list[HttpResponse], **kwargs):
        self.now = 0.0
        self.sleeps: list[float] = []
        self.calls = 0

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            self.calls += 1
            return responses.pop(0) if len(responses) > 1 else responses[0]

        def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            self.now += seconds

        return RateLimitedHttpGet(fake_get, sleep=sleep, clock=lambda: self.now, **kwargs)

    def test_retries_after_429_then_succeeds(self) -> None:
        get = self._client([HttpResponse(429, ""), HttpResponse(503, ""), HttpResponse(200, "ok")])
        self.assertEqual(get(self.CROSSREF, {}, 5).status, 200)
        self.assertEqual(self.calls, 3)
        self.assertEqual(self.sleeps, [2.0, 4.0])

    def test_honours_retry_after_header(self) -> None:
        get = self._client([HttpResponse(429, "", {"retry-after": "7"}), HttpResponse(200, "ok")])
        get(self.CROSSREF, {}, 5)
        self.assertEqual(self.sleeps, [7.0])

    def test_gives_up_and_returns_last_response(self) -> None:
        get = self._client([HttpResponse(429, "")], max_retries=2)
        self.assertEqual(get(self.CROSSREF, {}, 5).status, 429)
        self.assertEqual(self.calls, 3)

    def test_404_is_not_retried(self) -> None:
        get = self._client([HttpResponse(404, "")])
        self.assertEqual(get(self.CROSSREF, {}, 5).status, 404)
        self.assertEqual(self.calls, 1)

    def test_requests_to_one_service_are_spaced_out(self) -> None:
        get = self._client([HttpResponse(200, "ok")])
        get(self.CROSSREF, {}, 5)
        get("https://doi.org/10.1/x", {}, 5)
        self.assertEqual(self.sleeps, [])
        get(self.CROSSREF, {}, 5)
        self.assertEqual(len(self.sleeps), 1)
        self.assertGreater(self.sleeps[0], 0)


if __name__ == "__main__":
    unittest.main()
