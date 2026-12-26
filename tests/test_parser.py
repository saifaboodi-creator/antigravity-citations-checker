"""Tests for JSON, BibTeX, and numbered Vancouver Markdown citation parsers."""

from __future__ import annotations

import json
import unittest

from citations_checker.parser import (
    parse_bibtex_citations,
    parse_json_citations,
    parse_text_references,
)


class TestParser(unittest.TestCase):
    def test_parse_json_object_wrapper(self) -> None:
        text = json.dumps({
            "citations": [
                {
                    "id": "r1",
                    "title": "Bonding study",
                    "authors": [{"family": "Smith", "given": "John"}, "Doe, Jane"],
                    "journal": "J Dent Res",
                    "volume": 102,
                    "pages": "10-15",
                    "year": "2023",
                    "doi": "10.1000/bond",
                    "pmid": 123456,
                }
            ]
        })
        items = parse_json_citations(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].id, "r1")
        self.assertEqual(items[0].authors, ["Smith, John", "Doe, Jane"])
        self.assertEqual(items[0].volume, "102")
        self.assertEqual(items[0].year, 2023)
        self.assertEqual(items[0].pmid, "123456")

    def test_parse_bibtex(self) -> None:
        bib = """
        @article{smith2023,
          author = {Smith, John and Doe, Jane},
          title = {Advances in {CAD/CAM} dentistry},
          journal = {Dental Materials},
          volume = {39},
          pages = {45--52},
          year = {2023},
          doi = {10.1016/j.dental.2023.01.001},
          pmid = {36999999}
        }
        """
        items = parse_bibtex_citations(bib)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].id, "smith2023")
        self.assertEqual(items[0].authors, ["Smith, John", "Doe, Jane"])
        self.assertEqual(items[0].title, "Advances in CAD/CAM dentistry")
        self.assertEqual(items[0].pages, "45--52")
        self.assertEqual(items[0].pmid, "36999999")

    def test_parse_markdown_vancouver_references(self) -> None:
        md = """
# Chapter 1

Some text [1].

## References
1. Smith JA, Doe J. Advances in dental ceramic bonding. J Dent Res. 2023;102(2):123-130. doi: 10.1177/00220345231234567 PMID: 37123456
"""
        items = parse_text_references(md)
        self.assertEqual(len(items), 1)
        c = items[0]
        self.assertEqual(c.id, "1")
        self.assertEqual(c.authors, ["Smith JA", "Doe J"])
        self.assertEqual(c.title, "Advances in dental ceramic bonding")
        self.assertEqual(c.journal, "J Dent Res")
        self.assertEqual(c.year, 2023)
        self.assertEqual(c.volume, "102")
        self.assertEqual(c.pages, "123-130")
        self.assertEqual(c.doi, "10.1177/00220345231234567")
        self.assertEqual(c.pmid, "37123456")


if __name__ == "__main__":
    unittest.main()
