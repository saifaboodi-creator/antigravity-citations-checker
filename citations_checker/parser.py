"""Input parsers for JSON, BibTeX, and numbered plain-text/Markdown reference lists."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .models import Citation
from .normalize import normalize_doi, normalize_pmid

_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2}|21\d{2})\b")
_DOI_EXTRACT_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)(10\.\d{4,9}/[^\s\"'<>\]\)]+)", re.I)
_PMID_EXTRACT_RE = re.compile(r"pmid:\s*(\d+)", re.I)
_BIB_ENTRY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,", re.M)
_BIB_FIELD_RE = re.compile(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\w+))", re.S)
# "1. ", "1) ", "(1) " or "[1] "
_REF_LINE_RE = re.compile(r"^(?:\[(\d+)\]|\((\d+)\)|(\d+)[.)])\s+(.+)$")
_REF_HEADING_RE = re.compile(r"^(#{1,6})\s*references\s*:?\s*#*\s*$", re.I | re.M)
_BULLET_RE = re.compile(r"^[-*+\u2022]\s+")

_log = logging.getLogger(__name__)


def _coerce_authors(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if isinstance(item, dict):
                family = item.get("family")
                given = item.get("given")
                if family and given:
                    out.append(f"{family}, {given}")
                elif family:
                    out.append(str(family))
                elif item.get("name"):
                    out.append(str(item["name"]))
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if " and " in text:
            return [part.strip() for part in re.split(r"\s+and\s+", text, flags=re.I) if part.strip()]
        if ";" in text:
            return [part.strip() for part in text.split(";") if part.strip()]
        return [part.strip() for part in text.split(",") if part.strip()]
    return []


def _coerce_year(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    match = _YEAR_RE.search(str(raw))
    return int(match.group(1)) if match else None


def parse_json_citations(text: str) -> list[Citation]:
    """Parse citations from JSON (list or dict with 'citations'/'references' key)."""
    payload = json.loads(text)
    if isinstance(payload, dict):
        for key in ("citations", "references", "entries", "items"):
            if key in payload and isinstance(payload[key], list):
                payload = payload[key]
                break
        else:
            payload = [payload]

    if not isinstance(payload, list):
        raise ValueError("JSON input must be a list of citations or an object containing 'citations'")

    citations: list[Citation] = []
    for idx, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Citation entry #{idx} must be a JSON object")
        cid = str(item.get("id") or idx)
        doi = item.get("doi")
        pmid = item.get("pmid")
        if pmid is not None:
            pmid = str(pmid).strip() or None
        citations.append(
            Citation(
                id=cid,
                title=str(item["title"]).strip() if item.get("title") else None,
                authors=_coerce_authors(item.get("authors") or item.get("author")),
                journal=str(item.get("journal") or item.get("container_title") or "").strip() or None,
                volume=str(item["volume"]).strip() if item.get("volume") is not None and str(item["volume"]).strip() else None,
                pages=str(item["pages"]).strip() if item.get("pages") is not None and str(item["pages"]).strip() else None,
                year=_coerce_year(item.get("year")),
                doi=str(doi).strip() if doi else None,
                pmid=pmid,
                raw=str(item.get("raw") or "") or None,
            )
        )
    return citations


def _split_bibtex_authors(raw: str | None) -> list[str]:
    """Split a BibTeX author field. Only 'and' separates names; 'Smith, John' is one."""
    names = [n.strip() for n in re.split(r"\s+and\s+", raw or "", flags=re.I) if n.strip()]
    return ["et al." if n.lower() == "others" else n for n in names]


def parse_bibtex_citations(text: str) -> list[Citation]:
    """Parse citations from BibTeX entries."""
    citations: list[Citation] = []
    matches = list(_BIB_ENTRY_RE.finditer(text))
    for i, match in enumerate(matches):
        key = match.group(1)
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]

        fields: dict[str, str] = {}
        for fmatch in _BIB_FIELD_RE.finditer(body):
            name = fmatch.group(1).lower()
            value = next(g for g in fmatch.groups()[1:] if g is not None)
            value = re.sub(r"\s+", " ", value).strip()
            # Unwrap simple BibTeX capitalization braces like {DNA}
            value = re.sub(r"\{([^{}]+)\}", r"\1", value)
            fields[name] = value

        raw_pmid = fields.get("pmid")
        citations.append(
            Citation(
                id=key,
                title=fields.get("title"),
                authors=_split_bibtex_authors(fields.get("author")),
                journal=fields.get("journal") or fields.get("booktitle"),
                volume=fields.get("volume"),
                pages=fields.get("pages"),
                year=_coerce_year(fields.get("year")),
                doi=fields.get("doi"),
                pmid=raw_pmid,
            )
        )
    return citations


def _reference_entries(text: str) -> list[tuple[str, str]]:
    """Return (id, body) for each reference line, warning about lines left unread.

    Numbered lines are used when there are any. Otherwise every line holding a
    year, DOI, or PMID is taken as one reference.
    """
    heading = _REF_HEADING_RE.search(text)
    if heading:
        section = text[heading.end():]
        # Stop at the next heading of the same or a higher level.
        following = re.search(rf"^#{{1,{len(heading.group(1))}}}\s+\S", section, re.M)
        if following:
            section = section[: following.start()]
    else:
        section = text
    lines = [s for s in (line.strip() for line in section.splitlines()) if s and not s.startswith("#")]

    entries: list[tuple[str, str]] = []
    unread: list[str] = []
    for line in lines:
        match = _REF_LINE_RE.match(line)
        if match:
            entries.append((match.group(1) or match.group(2) or match.group(3), match.group(4).strip()))
        else:
            unread.append(line)

    numbered = bool(entries)
    if not numbered:
        unread = []
        for line in lines:
            body = _BULLET_RE.sub("", line)
            if _YEAR_RE.search(body) or _DOI_EXTRACT_RE.search(body) or _PMID_EXTRACT_RE.search(body):
                entries.append((str(len(entries) + 1), body))
            else:
                unread.append(line)

    # Without a heading, text around a numbered list is probably prose, not references.
    if unread and entries and (heading or not numbered):
        _log.warning(
            "%d line(s) in the reference list were not read as references; first: %r",
            len(unread),
            unread[0][:80],
        )
    return entries


def parse_text_references(text: str) -> list[Citation]:
    """Parse Vancouver-style references, one per line, numbered or not."""

    citations: list[Citation] = []
    for cid, body in _reference_entries(text):
        doi_match = _DOI_EXTRACT_RE.search(body)
        doi = normalize_doi(doi_match.group(1)) if doi_match else None

        pmid_match = _PMID_EXTRACT_RE.search(body)
        pmid, _ = normalize_pmid(pmid_match.group(1)) if pmid_match else (None, True)

        # Strip trailing DOI/PMID annotations for cleaner field extraction
        cleaned = _DOI_EXTRACT_RE.sub("", body)
        cleaned = _PMID_EXTRACT_RE.sub("", cleaned)
        cleaned = cleaned.strip().rstrip(".")

        # Common Vancouver pattern: "Authors. Title. Journal. Year;Vol(Issue):Pages."
        parts = [p.strip() for p in re.split(r"\.\s+", cleaned) if p.strip()]
        authors = _coerce_authors(parts[0]) if len(parts) >= 1 else []
        title = parts[1] if len(parts) >= 2 else None
        journal = parts[2] if len(parts) >= 3 else None

        year: int | None = None
        volume: str | None = None
        pages: str | None = None
        if len(parts) >= 4:
            tail = " ".join(parts[3:])
            yv = re.search(
                r"(1[5-9]\d{2}|20\d{2}|21\d{2})\s*;\s*([A-Za-z0-9]+)(?:\([^)]*\))?\s*:\s*([A-Za-z0-9\u2010-\u2015\-]+)",
                tail,
            )
            if yv:
                year = int(yv.group(1))
                volume = yv.group(2)
                pages = yv.group(3)
            else:
                year = _coerce_year(tail)
        else:
            year = _coerce_year(cleaned)

        citations.append(
            Citation(
                id=cid,
                title=title,
                authors=authors,
                journal=journal,
                volume=volume,
                pages=pages,
                year=year,
                doi=doi,
                pmid=pmid,
                raw=body,
            )
        )
    return citations


def load_citations(source: str | Path) -> list[Citation]:
    """Load citations from a file path (auto-detecting JSON, BibTeX, or Markdown/text)."""
    path = Path(source)
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()

    if suffix == ".json":
        return parse_json_citations(text)
    if suffix == ".bib":
        return parse_bibtex_citations(text)

    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        return parse_json_citations(text)
    if stripped.startswith("@"):
        return parse_bibtex_citations(text)
    return parse_text_references(text)
