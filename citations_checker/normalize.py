"""Normalization and matching utilities for bibliographic fields."""

from __future__ import annotations

import html
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

_TAG_RE = re.compile(r"<[^>]+>")
_DASH_RE = re.compile(r"[\u2010-\u2015\u2212]+")
_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9\s]+")
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_PMID_PREFIX_RE = re.compile(r"^(?:https?://pubmed\.ncbi\.nlm\.nih\.gov/|pmid:\s*)", re.IGNORECASE)
_VOL_PREFIX_RE = re.compile(r"^(?:vol(?:ume)?\.?|v\.?)\s*", re.IGNORECASE)
_PAGE_PREFIX_RE = re.compile(r"^(?:pp?\.?|pages?)\s*", re.IGNORECASE)
_ET_AL_RE = re.compile(r"\bet\s+al\.?\s*$", re.IGNORECASE)
_JOURNAL_STOP_WORDS = {"of", "the", "and", "in", "for", "on", "a", "an", "de", "la", "le", "der", "die", "das"}
_PARTICLES = {"van", "von", "der", "de", "del", "della", "des", "di", "da", "das", "dos", "du", "la", "le", "al", "el", "st", "ter", "ten", "den", "het", "op"}


def strip_markup(text: str) -> str:
    """Remove HTML/XML/JATS tags and unescape HTML entities."""
    cleaned = _TAG_RE.sub("", text)
    cleaned = html.unescape(cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def strip_accents(text: str) -> str:
    """Fold Unicode accents/diacritics to ASCII equivalents where possible."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_doi(doi: str | None) -> str | None:
    """Normalize a DOI string to lowercase bare form (e.g. 10.1000/xyz)."""
    if not doi:
        return None
    value = doi.strip()
    value = _DOI_PREFIX_RE.sub("", value)
    value = value.strip().rstrip(".,;)>]")
    value = value.lstrip("<[(")
    value = value.lower()
    return value or None


def normalize_pmid(pmid: str | None) -> tuple[str | None, bool]:
    """Normalize a PMID string.

    Returns (normalized_value, is_valid_format).
    """
    if pmid is None:
        return None, True
    value = str(pmid).strip()
    if not value:
        return None, True
    value = _PMID_PREFIX_RE.sub("", value).strip().rstrip("/.,;)")
    if not value:
        return None, False
    return value, value.isdigit()


def normalize_title(title: str | None) -> str:
    """Normalize a paper title for fuzzy and exact comparison."""
    if not title:
        return ""
    value = strip_markup(title)
    value = strip_accents(value)
    value = _DASH_RE.sub(" ", value)
    value = value.lower()
    value = _NON_ALNUM_SPACE_RE.sub(" ", value)
    return _WHITESPACE_RE.sub(" ", value).strip()


def title_similarity(expected: str, actual: str) -> float:
    """Return normalized similarity ratio in [0.0, 1.0] between two titles."""
    norm_a = normalize_title(expected)
    norm_b = normalize_title(actual)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0
    return SequenceMatcher(None, norm_a, norm_b).ratio()


def normalize_volume(volume: str | int | None) -> str:
    """Normalize a journal volume string."""
    if volume is None:
        return ""
    value = strip_markup(str(volume))
    value = _VOL_PREFIX_RE.sub("", value).strip().lower()
    value = value.rstrip(".,;")
    if value.isdigit():
        return str(int(value))
    return value


def normalize_pages(pages: str | None) -> str:
    """Normalize a page range or article number.

    Expands abbreviated ranges like '123-7' -> '123-127' and '1234-45' -> '1234-1245'.
    """
    if not pages:
        return ""
    value = strip_markup(str(pages))
    value = _PAGE_PREFIX_RE.sub("", value)
    value = _DASH_RE.sub("-", value)
    value = value.strip().rstrip(".,;").lower()
    value = re.sub(r"\s*-\s*", "-", value)
    value = _WHITESPACE_RE.sub("", value)

    match = re.fullmatch(r"([a-z]?)(\d+)-([a-z]?)(\d+)", value)
    if match:
        prefix_start, start, prefix_end, end = match.groups()
        if prefix_start == prefix_end or not prefix_end:
            if len(end) < len(start):
                end = start[: len(start) - len(end)] + end
            prefix_end = prefix_start
        start_norm = f"{prefix_start}{int(start)}"
        end_norm = f"{prefix_end}{int(end)}"
        if start_norm == end_norm:
            return start_norm
        return f"{start_norm}-{end_norm}"

    return value


def _clean_family_token(raw: str) -> str:
    value = strip_markup(raw)
    value = strip_accents(value).lower()
    value = _DASH_RE.sub("-", value)
    value = re.sub(r"[^a-z0-9\-\s]+", "", value)
    return _WHITESPACE_RE.sub(" ", value).strip()


def has_et_al(authors: list[str]) -> bool:
    """Return True if the citation author list indicates truncation with 'et al.'."""
    return any(_ET_AL_RE.search(a) for a in authors if a)


def extract_family_name(author: str | dict[str, Any]) -> str:
    """Extract a normalized author family/surname (or organization name)."""
    if isinstance(author, dict):
        family = author.get("family")
        if family:
            return _clean_family_token(str(family))
        name = author.get("name")
        if name:
            return _clean_family_token(str(name))
        literal = author.get("literal")
        if literal:
            return extract_family_name(str(literal))
        return ""

    text = strip_markup(str(author))
    text = _ET_AL_RE.sub("", text).strip().strip(",;.")
    if not text:
        return ""

    # Format: "Family, Given" or "Family, G. A."
    if "," in text:
        family_part = text.split(",", 1)[0].strip()
        return _clean_family_token(family_part)

    tokens = text.split()
    if len(tokens) == 1:
        return _clean_family_token(tokens[0])

    # Vancouver format: "Smith JA" or "Smith J A" or "van der Berg JA"
    last_clean = re.sub(r"\.", "", tokens[-1])
    if last_clean.isalpha() and len(last_clean) <= 4 and (
        last_clean.isupper() or len(last_clean) == 1
    ):
        # Trailing initials detected -> strip all trailing initial tokens.
        end = len(tokens)
        while end > 1:
            cand = re.sub(r"\.", "", tokens[end - 1])
            if cand.isalpha() and len(cand) <= 4 and (cand.isupper() or len(cand) == 1):
                end -= 1
            else:
                break
        return _clean_family_token(" ".join(tokens[:end]))

    # Standard format: "John A. Smith" or "Jan van der Berg"
    # Keep preceding surname particles if present.
    start = len(tokens) - 1
    while start > 1 and _clean_family_token(tokens[start - 1]) in _PARTICLES:
        start -= 1
    return _clean_family_token(" ".join(tokens[start:]))


def normalize_authors(authors: list[str | dict[str, Any]]) -> list[str]:
    """Return list of normalized family names, dropping empty/et al. entries."""
    out: list[str] = []
    for item in authors:
        if isinstance(item, str) and _ET_AL_RE.fullmatch(item.strip()):
            continue
        fam = extract_family_name(item)
        if fam:
            out.append(fam)
    return out


def normalize_journal(name: str | None) -> str:
    """Normalize a journal title for exact and abbreviation comparison."""
    if not name:
        return ""
    value = strip_markup(name)
    value = strip_accents(value).lower()
    value = value.replace("&", " and ")
    value = _DASH_RE.sub(" ", value)
    value = _NON_ALNUM_SPACE_RE.sub(" ", value)
    value = _WHITESPACE_RE.sub(" ", value).strip()
    if value.startswith("the "):
        value = value[4:].strip()
    return value


def _content_tokens(normalized_journal: str) -> list[str]:
    return [t for t in normalized_journal.split() if t and t not in _JOURNAL_STOP_WORDS]


def _abbreviation_match(a: str, b: str) -> bool:
    """Check if one normalized journal name is a standard abbreviation of the other."""
    tokens_a = _content_tokens(a)
    tokens_b = _content_tokens(b)
    if not tokens_a or not tokens_b or len(tokens_a) != len(tokens_b):
        return False
    # Require at least one token to actually be shortened and every pair to share a prefix.
    has_prefix_only = False
    for ta, tb in zip(tokens_a, tokens_b):
        short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        if not long_.startswith(short):
            return False
        if short != long_:
            has_prefix_only = True
    return has_prefix_only


def journal_similarity(expected: str | None, candidates: list[str | None]) -> tuple[bool, float]:
    """Compare a citation's journal against candidate full/short titles.

    Returns (is_match, score).
    """
    norm_exp = normalize_journal(expected)
    if not norm_exp:
        return False, 0.0

    best_score = 0.0
    matched = False
    for cand in candidates:
        norm_cand = normalize_journal(cand)
        if not norm_cand:
            continue
        if norm_exp == norm_cand:
            return True, 1.0
        if _abbreviation_match(norm_exp, norm_cand):
            matched = True
            best_score = max(best_score, 0.92)
            continue
        ratio = SequenceMatcher(None, norm_exp, norm_cand).ratio()
        if ratio > best_score:
            best_score = ratio
        if ratio >= 0.88:
            matched = True

    return matched, round(best_score, 4)
