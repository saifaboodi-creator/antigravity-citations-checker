"""Mocked tests for separate network failure reporting, exit codes, urllib errors, and CLI output."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from citations_checker import (
    EXIT_INVALID,
    EXIT_INVALID_AND_NETWORK,
    EXIT_NETWORK_ERROR,
    EXIT_OK,
    EXIT_USAGE,
    Citation,
    CitationChecker,
    CrossrefClient,
    DoiContentNegotiationClient,
    HttpResponse,
    NetworkError,
    PubMedClient,
)
from citations_checker.cli import format_text_report, main
from citations_checker.clients import default_http_get


class TestNetworkFailuresAndCli(unittest.TestCase):
    def test_timeout_reports_network_error_exit_code_not_invalid(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            raise NetworkError(url, "Network request failed: timed out")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        report = checker.check_all([Citation(id="net-1", title="Some paper", doi="10.1000/abc")])
        self.assertEqual(report.exit_code, EXIT_NETWORK_ERROR)
        self.assertEqual(report.invalid_results, [])
        self.assertEqual(len(report.network_error_results), 1)
        self.assertEqual(report.results[0].status, "network_error")
        self.assertFalse(report.results[0].is_invalid)
        self.assertTrue(report.results[0].has_network_error)

        text = format_text_report(report)
        self.assertIn("Network Failures (1):", text)
        self.assertNotIn("Invalid / Flagged Citations", text)
        self.assertIn(f"exit code {EXIT_NETWORK_ERROR}", text)

    def test_http_503_and_429_treated_as_network_errors(self) -> None:
        def fake_503(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=503, body="Service Unavailable")

        def fake_429(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(status=429, body="Too Many Requests")

        r1 = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_503),
            doi_client=DoiContentNegotiationClient(http_get=fake_503),
            pubmed_client=PubMedClient(http_get=fake_503),
        ).check_all([Citation(id="s503", title="A", doi="10.1000/a")])
        self.assertEqual(r1.exit_code, EXIT_NETWORK_ERROR)
        self.assertIn("503", r1.results[0].network_errors[0])

        r2 = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_429),
            doi_client=DoiContentNegotiationClient(http_get=fake_429),
            pubmed_client=PubMedClient(http_get=fake_429),
        ).check_all([Citation(id="s429", title="B")])
        self.assertEqual(r2.exit_code, EXIT_NETWORK_ERROR)
        self.assertIn("429", r2.results[0].network_errors[0])

    def test_combined_invalid_and_network_error_uses_distinct_exit_code(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "10.1000%2Fmissing" in url or "10.1000/missing" in url:
                return HttpResponse(status=404, body="")
            if "10.1000%2Fdown" in url:
                raise NetworkError(url, "Connection reset by peer")
            if "eutils.ncbi.nlm.nih.gov" in url:
                return HttpResponse(status=502, body="Bad Gateway")
            raise AssertionError(f"Unexpected URL: {url}")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        report = checker.check_all(
            [
                Citation(id="bad-1", title="Ghost", doi="10.1000/missing"),
                Citation(id="net-1", title="Unreachable", doi="10.1000/down", pmid="12345"),
            ]
        )
        self.assertEqual(report.exit_code, EXIT_INVALID_AND_NETWORK)
        self.assertEqual([r.citation_id for r in report.invalid_results], ["bad-1"])
        self.assertEqual([r.citation_id for r in report.network_error_results], ["net-1"])
        self.assertEqual(len(report.network_error_results[0].network_errors), 2)

        text = format_text_report(report)
        self.assertIn("Invalid / Flagged Citations (1):", text)
        self.assertIn("Network Failures (1):", text)

    def test_cli_json_output_and_exit_codes(self) -> None:
        payload = [
            {"id": "c1", "title": "Good paper", "authors": ["Smith J"], "year": 2023, "doi": "10.1000/good"},
            {"id": "c2", "title": "Bad paper", "authors": ["Wrong A"], "year": 2023, "doi": "10.1000/bad"},
        ]

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if "good" in url:
                return HttpResponse(
                    status=200,
                    body=json.dumps({
                        "message": {
                            "DOI": "10.1000/good",
                            "title": ["Good paper"],
                            "author": [{"family": "Smith", "given": "John"}],
                            "issued": {"date-parts": [[2023]]},
                        }
                    }),
                )
            return HttpResponse(status=404, body="")

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "refs.json"
            path.write_text(json.dumps(payload), encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main([str(path), "--format", "json"], checker=checker)

        self.assertEqual(code, EXIT_INVALID)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["summary"]["exit_code"], EXIT_INVALID)
        self.assertEqual(out["summary"]["valid"], 1)
        self.assertEqual(out["summary"]["invalid"], 1)
        self.assertEqual(out["summary"]["network_errors"], 0)
        self.assertEqual(out["network_failures"], [])

    def test_cli_returns_exit_ok_and_exit_usage(self) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            return HttpResponse(
                status=200,
                body=json.dumps({
                    "message": {
                        "DOI": "10.1000/ok",
                        "title": ["Valid paper"],
                        "author": [{"family": "Smith", "given": "John"}],
                        "issued": {"date-parts": [[2023]]},
                    }
                }),
            )

        checker = CitationChecker(
            crossref_client=CrossrefClient(http_get=fake_get),
            doi_client=DoiContentNegotiationClient(http_get=fake_get),
            pubmed_client=PubMedClient(http_get=fake_get),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ok.json"
            path.write_text(
                json.dumps([{"id": "1", "title": "Valid paper", "authors": ["Smith J"], "year": 2023, "doi": "10.1000/ok"}]),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main([str(path)], checker=checker), EXIT_OK)

        # Missing input file -> EXIT_USAGE (distinct from EXIT_NETWORK_ERROR)
        err_buf = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err_buf):
            self.assertEqual(main(["/does/not/exist/refs.json"], checker=checker), EXIT_USAGE)
        self.assertIn("Error reading input", err_buf.getvalue())
        self.assertNotEqual(EXIT_USAGE, EXIT_NETWORK_ERROR)

    def test_default_http_get_wraps_urlerror_and_handles_httperror(self) -> None:
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("DNS failure")):
            with self.assertRaises(NetworkError) as ctx:
                default_http_get("https://api.crossref.org/works/10.1000/x", {}, 5.0)
        self.assertIn("DNS failure", str(ctx.exception))

        http_err = urllib.error.HTTPError(
            url="https://api.crossref.org/works/10.1000/missing",
            code=404,
            msg="Not Found",
            hdrs={},  # type: ignore[arg-type]
            fp=io.BytesIO(b"not found"),
        )
        with patch("urllib.request.urlopen", side_effect=http_err):
            resp = default_http_get("https://api.crossref.org/works/10.1000/missing", {}, 5.0)
        self.assertEqual(resp.status, 404)
        self.assertEqual(resp.body, "not found")


if __name__ == "__main__":
    unittest.main()
