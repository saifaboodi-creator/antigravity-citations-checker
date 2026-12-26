"""Live HTTP clients for Crossref, doi.org content negotiation, and PubMed."""

from __future__ import annotations

import http.client
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .models import WorkMetadata
from .normalize import normalize_doi, strip_markup

CROSSREF_API_BASE = "https://api.crossref.org/works"
DOI_ORG_BASE = "https://doi.org"
PUBMED_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
CSL_JSON_ACCEPT = "application/vnd.citationstyles.csl+json"
DEFAULT_USER_AGENT = "antigravity-citations-checker/0.1.0"
DEFAULT_TIMEOUT = 15.0

_RETRACTED_TITLE_RE = re.compile(
    r"^\s*(?:\[\s*retracted\s*\]|retracted(?:\s+article|\s+paper)?\s*:|retraction\s*:)",
    re.IGNORECASE,
)
_RETRACTED_INLINE_RE = re.compile(r"\(\s*retracted(?:\s+article)?\s*\)", re.IGNORECASE)
_CONCERN_TITLE_RE = re.compile(
    r"^\s*(?:\[\s*expression\s+of\s+concern\s*\]|expression\s+of\s+concern\s*:)",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2}|21\d{2})\b")


@dataclass
class HttpResponse:
    """Minimal HTTP response wrapper for transport injection and mocking."""

    status: int
    body: str
    headers: dict[str, str] | None = None


HttpGet = Callable[[str, dict[str, str], float], HttpResponse]


class NetworkError(RuntimeError):
    """Raised when an upstream lookup fails due to network/service errors."""

    def __init__(self, url: str, message: str, status_code: int | None = None) -> None:
        self.url = url
        self.message = message
        self.status_code = status_code
        super().__init__(f"{message} ({url})")


class MetadataFormatError(RuntimeError):
    """Raised when a resolver does not return usable CSL-JSON metadata (e.g. HTTP 406)."""

    def __init__(self, url: str, message: str, status_code: int | None = None) -> None:
        self.url = url
        self.message = message
        self.status_code = status_code
        super().__init__(f"{message} ({url})")


def default_http_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
    """Perform a GET request using stdlib urllib, raising NetworkError on transport failures."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            body = raw.decode(charset, errors="replace")
            return HttpResponse(status=resp.status, body=body, headers=dict(resp.headers.items()))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            raw = exc.read()
            body = raw.decode("utf-8", errors="replace") if raw else ""
        except Exception:
            body = ""
        return HttpResponse(
            status=exc.code,
            body=body,
            headers=dict(exc.headers.items()) if exc.headers else {},
        )
    except (urllib.error.URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError) as exc:
        raise NetworkError(url, f"Network request failed: {exc}") from exc


RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 4
MAX_RETRY_WAIT = 60.0


def _service_and_interval(url: str) -> tuple[str, float]:
    """Return a throttling key and the minimum seconds between requests to it."""
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc.lower()
    if host == "api.crossref.org":
        # Crossref reports 5 requests/s for single records; searches are costlier.
        if parsed.path.rstrip("/") == "/works":
            return host + "/search", 1.0
        return host, 0.25
    if host == "eutils.ncbi.nlm.nih.gov":
        return host, 0.35  # NCBI allows 3 requests/s without an API key.
    return host, 0.2


class RateLimitedHttpGet:
    """Wrap an HttpGet: space out requests per service and retry when throttled.

    Transport failures (NetworkError) are not retried, so an offline run fails quickly.
    """

    def __init__(
        self,
        http_get: HttpGet = default_http_get,
        *,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.http_get = http_get
        self.max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
        service, interval = _service_and_interval(url)
        attempt = 0
        while True:
            last = self._last_request.get(service)
            if last is not None:
                wait = last + interval - self._clock()
                if wait > 0:
                    self._sleep(wait)
            try:
                resp = self.http_get(url, headers, timeout)
            finally:
                self._last_request[service] = self._clock()
            if resp.status not in RETRY_STATUSES or attempt >= self.max_retries:
                return resp
            self._sleep(self._retry_wait(resp, attempt))
            attempt += 1

    @staticmethod
    def _retry_wait(resp: HttpResponse, attempt: int) -> float:
        for name, value in (resp.headers or {}).items():
            if name.lower() == "retry-after" and value.strip().isdigit():
                return min(max(float(value), 1.0), MAX_RETRY_WAIT)
        return min(2.0 * 2**attempt, MAX_RETRY_WAIT)


# Shared by all clients by default, so limits hold across them.
polite_http_get = RateLimitedHttpGet()


def _build_user_agent(user_agent: str | None = None, mailto: str | None = None) -> str:
    base = user_agent or DEFAULT_USER_AGENT
    if mailto and "mailto:" not in base.lower():
        return f"{base} (mailto:{mailto})"
    return base


def _first_str(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = strip_markup(value)
        return cleaned or None
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                cleaned = strip_markup(item)
                if cleaned:
                    return cleaned
    return None


def _extract_csl_year(data: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online", "published", "issued", "created"):
        part = data.get(key)
        if not isinstance(part, dict):
            continue
        date_parts = part.get("date-parts")
        if isinstance(date_parts, list) and date_parts:
            first = date_parts[0]
            if isinstance(first, list) and first and isinstance(first[0], int):
                return first[0]
        for str_key in ("literal", "raw", "date-time"):
            raw_val = part.get(str_key)
            if isinstance(raw_val, str):
                match = _YEAR_RE.search(raw_val)
                if match:
                    return int(match.group(1))
    return None


def _format_csl_author(entry: Any) -> str:
    if isinstance(entry, str):
        return strip_markup(entry)
    if not isinstance(entry, dict):
        return ""
    family = entry.get("family")
    given = entry.get("given")
    if family and given:
        return strip_markup(f"{family}, {given}")
    if family:
        return strip_markup(str(family))
    name = entry.get("name")
    if name:
        return strip_markup(str(name))
    literal = entry.get("literal")
    if literal:
        return strip_markup(str(literal))
    return ""


def _is_retraction_type(update_type: str) -> bool:
    return any(word in update_type for word in ("retract", "withdraw", "removal"))


def _detect_csl_retraction(
    data: dict[str, Any], title: str | None
) -> tuple[bool, list[str], bool, str | None]:
    """Return (retracted, reasons, expression_of_concern, notice_for).

    Crossref puts ``updated-by`` on the affected paper and ``update-to`` on the
    notice that announces the change. ``notice_for`` is set for such a notice.
    """
    reasons: list[str] = []
    concern = False
    notice_for: str | None = None
    own_doi = normalize_doi(data.get("DOI") or data.get("doi"))

    updated_by = data.get("updated-by")
    for upd in updated_by if isinstance(updated_by, list) else []:
        if not isinstance(upd, dict):
            continue
        upd_type = str(upd.get("type") or "").strip().lower()
        if _is_retraction_type(upd_type):
            detail = f"updated-by type '{upd.get('label') or upd_type}'"
            if upd.get("DOI"):
                detail += f" (notice DOI: {upd['DOI']})"
            if detail not in reasons:  # publisher and Retraction Watch may both list it
                reasons.append(detail)
        elif "concern" in upd_type:
            concern = True

    update_to = data.get("update-to")
    for upd in update_to if isinstance(update_to, list) else []:
        if not isinstance(upd, dict) or not _is_retraction_type(str(upd.get("type") or "").lower()):
            continue
        target = normalize_doi(upd.get("DOI"))
        if target and target == own_doi:
            # Some publishers reuse the paper's own DOI for the notice.
            reasons.append(f"update-to type '{upd.get('label') or upd.get('type')}' (same DOI)")
        else:
            notice_for = target or "an unnamed paper"

    # Crossref / CSL relation metadata
    relation = data.get("relation")
    if isinstance(relation, dict):
        for rel_key in ("is-retracted-by", "is-withdrawn-by"):
            rel_val = relation.get(rel_key)
            if isinstance(rel_val, list) and rel_val:
                ids = [str(r.get("id")) for r in rel_val if isinstance(r, dict) and r.get("id")]
                suffix = f" ({', '.join(ids)})" if ids else ""
                reasons.append(f"relation '{rel_key}'{suffix}")
        if relation.get("has-expression-of-concern"):
            concern = True

    # Fallback: explicit retraction prefix/tag in title
    if title and not notice_for:
        if _RETRACTED_TITLE_RE.search(title) or _RETRACTED_INLINE_RE.search(title):
            reasons.append("title marked as retracted")
        elif _CONCERN_TITLE_RE.search(title):
            concern = True

    return bool(reasons), reasons, concern, notice_for


def parse_csl_work(data: dict[str, Any], source: str) -> WorkMetadata:
    """Parse a Crossref message or CSL-JSON object into normalized WorkMetadata."""
    title = _first_str(data.get("title"))
    journal = _first_str(data.get("container-title"))
    short_journal = _first_str(data.get("short-container-title")) or _first_str(
        data.get("container-title-short")
    )

    raw_authors = data.get("author")
    authors: list[str] = []
    if isinstance(raw_authors, list):
        for item in raw_authors:
            formatted = _format_csl_author(item)
            if formatted:
                authors.append(formatted)

    volume = data.get("volume")
    volume_str = str(volume).strip() if volume is not None and str(volume).strip() else None

    pages = data.get("page")
    pages_str = str(pages).strip() if pages is not None and str(pages).strip() else None

    article_number = data.get("article-number")
    article_number_str = (
        str(article_number).strip()
        if article_number is not None and str(article_number).strip()
        else None
    )

    retracted, retraction_reasons, concern, notice_for = _detect_csl_retraction(data, title)

    return WorkMetadata(
        source=source,
        doi=normalize_doi(data.get("DOI") or data.get("doi")),
        title=title,
        authors=authors,
        journal=journal,
        short_journal=short_journal,
        volume=volume_str,
        pages=pages_str,
        article_number=article_number_str,
        year=_extract_csl_year(data),
        retracted=retracted,
        retraction_reasons=retraction_reasons,
        expression_of_concern=concern,
        notice_for=notice_for,
        raw=data,
    )


def _check_http_error(url: str, resp: HttpResponse, allow_406_format_error: bool = False) -> None:
    if resp.status == 408 or resp.status == 429 or 500 <= resp.status < 600:
        raise NetworkError(url, f"Upstream returned HTTP {resp.status}", status_code=resp.status)
    if allow_406_format_error and resp.status == 406:
        raise MetadataFormatError(
            url,
            "Resolver does not support CSL-JSON content negotiation (HTTP 406)",
            status_code=resp.status,
        )
    if resp.status >= 400 and resp.status not in (404, 410):
        raise NetworkError(url, f"Unexpected HTTP {resp.status} from upstream", status_code=resp.status)


class CrossrefClient:
    """Client for the Crossref REST API."""

    def __init__(
        self,
        *,
        http_get: HttpGet = polite_http_get,
        timeout: float = DEFAULT_TIMEOUT,
        mailto: str | None = None,
        user_agent: str | None = None,
        base_url: str = CROSSREF_API_BASE,
    ) -> None:
        self.http_get = http_get
        self.timeout = timeout
        self.mailto = mailto
        self.user_agent = _build_user_agent(user_agent, mailto)
        self.base_url = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }

    def get_work(self, doi: str) -> WorkMetadata | None:
        """Fetch metadata for a DOI from Crossref. Returns None on HTTP 404/410."""
        norm = normalize_doi(doi)
        if not norm:
            return None
        url = f"{self.base_url}/{urllib.parse.quote(norm, safe='')}"
        if self.mailto:
            url += f"?mailto={urllib.parse.quote(self.mailto, safe='')}"

        resp = self.http_get(url, self._headers(), self.timeout)
        if resp.status in (404, 410):
            return None
        _check_http_error(url, resp)

        try:
            payload = json.loads(resp.body)
        except json.JSONDecodeError as exc:
            raise NetworkError(url, f"Invalid JSON response from Crossref: {exc}") from exc

        message = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(message, dict):
            raise NetworkError(url, "Unexpected Crossref payload shape (missing 'message')")
        return parse_csl_work(message, source="crossref")

    def search_by_title(
        self,
        title: str,
        *,
        authors: list[str] | None = None,
        year: int | None = None,
        rows: int = 5,
    ) -> list[WorkMetadata]:
        """Search Crossref works by title (plus optional author/year hints)."""
        params: dict[str, str | int] = {
            "query.title": title,
            "rows": rows,
        }
        bib_parts = [title]
        if authors:
            bib_parts.append(authors[0])
        if year:
            bib_parts.append(str(year))
        if len(bib_parts) > 1:
            params["query.bibliographic"] = " ".join(bib_parts)
        if self.mailto:
            params["mailto"] = self.mailto

        url = f"{self.base_url}?{urllib.parse.urlencode(params)}"
        resp = self.http_get(url, self._headers(), self.timeout)
        _check_http_error(url, resp)

        try:
            payload = json.loads(resp.body)
        except json.JSONDecodeError as exc:
            raise NetworkError(url, f"Invalid JSON response from Crossref search: {exc}") from exc

        items = (
            payload.get("message", {}).get("items")
            if isinstance(payload, dict) and isinstance(payload.get("message"), dict)
            else None
        )
        if not isinstance(items, list):
            raise NetworkError(url, "Unexpected Crossref search payload shape (missing 'message.items')")

        return [parse_csl_work(item, source="crossref") for item in items if isinstance(item, dict)]


class DoiContentNegotiationClient:
    """Client for resolving non-Crossref DOIs via doi.org CSL-JSON content negotiation."""

    def __init__(
        self,
        *,
        http_get: HttpGet = polite_http_get,
        timeout: float = DEFAULT_TIMEOUT,
        user_agent: str | None = None,
        base_url: str = DOI_ORG_BASE,
    ) -> None:
        self.http_get = http_get
        self.timeout = timeout
        self.user_agent = _build_user_agent(user_agent)
        self.base_url = base_url.rstrip("/")

    def get_work(self, doi: str) -> WorkMetadata | None:
        """Fetch CSL-JSON metadata from doi.org for a DOI. Returns None on HTTP 404/410."""
        norm = normalize_doi(doi)
        if not norm:
            return None
        url = f"{self.base_url}/{urllib.parse.quote(norm, safe='/')}"
        headers = {
            "Accept": CSL_JSON_ACCEPT,
            "User-Agent": self.user_agent,
        }
        resp = self.http_get(url, headers, self.timeout)
        if resp.status in (404, 410):
            return None
        _check_http_error(url, resp, allow_406_format_error=True)

        try:
            payload = json.loads(resp.body)
        except json.JSONDecodeError as exc:
            raise MetadataFormatError(
                url,
                f"doi.org did not return valid CSL-JSON metadata: {exc}",
                status_code=resp.status,
            ) from exc

        if not isinstance(payload, dict):
            raise MetadataFormatError(url, "doi.org returned unexpected JSON structure")

        # Handle Crossref-style wrapper just in case a proxy returns it.
        if "message" in payload and isinstance(payload["message"], dict) and "title" not in payload:
            payload = payload["message"]

        return parse_csl_work(payload, source="doi.org")


class PubMedClient:
    """Client for validating PMIDs and checking retraction status via NCBI E-utilities."""

    def __init__(
        self,
        *,
        http_get: HttpGet = polite_http_get,
        timeout: float = DEFAULT_TIMEOUT,
        api_key: str | None = None,
        mailto: str | None = None,
        user_agent: str | None = None,
        esummary_url: str = PUBMED_ESUMMARY_URL,
    ) -> None:
        self.http_get = http_get
        self.timeout = timeout
        self.api_key = api_key
        self.mailto = mailto
        self.user_agent = _build_user_agent(user_agent, mailto)
        self.esummary_url = esummary_url

    def get_article(self, pmid: str) -> WorkMetadata | None:
        """Fetch summary metadata for a PMID from PubMed. Returns None if not found."""
        clean = str(pmid).strip()
        params: dict[str, str] = {
            "db": "pubmed",
            "id": clean,
            "retmode": "json",
        }
        if self.api_key:
            params["api_key"] = self.api_key
        if self.mailto:
            params["email"] = self.mailto

        url = f"{self.esummary_url}?{urllib.parse.urlencode(params)}"
        headers = {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        resp = self.http_get(url, headers, self.timeout)
        if resp.status in (404, 410):
            return None
        _check_http_error(url, resp)

        try:
            payload = json.loads(resp.body)
        except json.JSONDecodeError as exc:
            raise NetworkError(url, f"Invalid JSON response from PubMed: {exc}") from exc

        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise NetworkError(url, "Unexpected PubMed payload shape (missing 'result')")

        entry = result.get(clean)
        if not isinstance(entry, dict) or "error" in entry:
            return None

        title = _first_str(entry.get("title"))
        if title:
            title = title.rstrip(".")

        authors: list[str] = []
        raw_authors = entry.get("authors")
        if isinstance(raw_authors, list):
            for author in raw_authors:
                if isinstance(author, dict) and author.get("name"):
                    authors.append(strip_markup(str(author["name"])))

        journal = _first_str(entry.get("fulljournalname")) or _first_str(entry.get("source"))
        short_journal = _first_str(entry.get("source"))
        volume = str(entry.get("volume")).strip() if entry.get("volume") else None
        pages = str(entry.get("pages")).strip() if entry.get("pages") else None

        year: int | None = None
        for key in ("pubdate", "sortpubdate", "epubdate"):
            raw_date = entry.get(key)
            if isinstance(raw_date, str):
                match = _YEAR_RE.search(raw_date)
                if match:
                    year = int(match.group(1))
                    break

        doi: str | None = None
        article_ids = entry.get("articleids")
        if isinstance(article_ids, list):
            for aid in article_ids:
                if isinstance(aid, dict) and str(aid.get("idtype", "")).lower() == "doi":
                    doi = normalize_doi(aid.get("value"))
                    if doi:
                        break

        retracted = False
        retraction_reasons: list[str] = []
        concern = False

        pubtypes = entry.get("pubtype")
        if isinstance(pubtypes, list):
            for pt in pubtypes:
                pt_norm = str(pt).strip().lower()
                if pt_norm == "retracted publication":
                    retracted = True
                    retraction_reasons.append("PubMed pubtype 'Retracted Publication'")
                elif "expression of concern" in pt_norm:
                    concern = True

        # Check title prefix fallback
        if title and (_RETRACTED_TITLE_RE.search(title) or _RETRACTED_INLINE_RE.search(title)):
            retracted = True
            if "title marked as retracted" not in retraction_reasons:
                retraction_reasons.append("title marked as retracted")

        return WorkMetadata(
            source="pubmed",
            doi=doi,
            pmid=clean,
            title=title,
            authors=authors,
            journal=journal,
            short_journal=short_journal,
            volume=volume,
            pages=pages,
            year=year,
            retracted=retracted,
            retraction_reasons=retraction_reasons,
            expression_of_concern=concern,
            raw=entry,
        )
