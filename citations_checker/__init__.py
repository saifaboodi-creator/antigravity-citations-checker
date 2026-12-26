"""Live citation checker supporting Crossref, doi.org content negotiation, and PubMed."""

from .checker import CitationChecker, compare_metadata, score_candidate
from .clients import (
    CrossrefClient,
    DoiContentNegotiationClient,
    HttpResponse,
    MetadataFormatError,
    NetworkError,
    PubMedClient,
)
from .models import (
    EXIT_INVALID,
    EXIT_INVALID_AND_NETWORK,
    EXIT_NETWORK_ERROR,
    EXIT_OK,
    EXIT_USAGE,
    CheckReport,
    CheckResult,
    Citation,
    FieldComparison,
    WorkMetadata,
)
from .parser import load_citations

__all__ = [
    "EXIT_OK",
    "EXIT_INVALID",
    "EXIT_USAGE",
    "EXIT_NETWORK_ERROR",
    "EXIT_INVALID_AND_NETWORK",
    "Citation",
    "WorkMetadata",
    "FieldComparison",
    "CheckResult",
    "CheckReport",
    "HttpResponse",
    "NetworkError",
    "MetadataFormatError",
    "CrossrefClient",
    "DoiContentNegotiationClient",
    "PubMedClient",
    "CitationChecker",
    "compare_metadata",
    "score_candidate",
    "load_citations",
]
