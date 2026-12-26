# antigravity-citations-checker

Zero-dependency Python citation checker with live verification checks against **Crossref**, **doi.org content negotiation**, and **PubMed**.

## Features

1. **Full Crossref field comparison**: Compares `title`, `year`, `authors`, `journal`, `volume`, and `pages` (including abbreviated medical page ranges like `123-7` → `123-127`, journal abbreviations like `J Dent Res` ↔ `Journal of Dental Research`, accent folding, and `et al.` author lists).
2. **Title search for entries without a DOI**: Searches Crossref by title (with optional author/year hints) and reports the best match with a deterministic confidence score (`0.00`–`1.00`) and tier (`high`, `medium`, `low`).
3. **Non-Crossref DOI content negotiation**: When Crossref returns HTTP `404` for a DOI (e.g., DataCite, Zenodo, Figshare, arXiv DOIs), fetches CSL-JSON metadata from `https://doi.org/<doi>` with `Accept: application/vnd.citationstyles.csl+json` and runs the exact same field comparisons.
4. **Retraction detection & PubMed PMID validation**:
   - Flags retracted/withdrawn papers detected via Crossref/CSL-JSON `updated-by`, `relation` (`is-retracted-by`, `is-withdrawn-by`), title prefixes, or PubMed `pubtype` (`Retracted Publication`).
   - Warns when the cited DOI is a retraction notice (`update-to`) rather than the paper itself.
   - Highlights `Expression of Concern` notices as warnings.
   - Validates PMID format and metadata (plus DOI cross-check) through NCBI E-utilities `esummary`.
5. **Separate network failure reporting & exit codes**: Transport errors, timeouts, HTTP `408`/`429`, and HTTP `5xx` responses are tracked in a dedicated `Network Failures` section (and `network_failures` JSON key) separately from invalid citations, with distinct documented exit codes.
6. **Rate limiting**: Requests are spaced out per service and retried up to 4 times on HTTP `429`, `500`, `502`, `503` and `504`, honouring `Retry-After`.

## Usage

```bash
python3 -m citations_checker examples/sample_refs.json
python3 -m citations_checker refs.bib --format json --mailto you@example.org
python3 -m citations_checker chapter.md --min-confidence 0.70 --timeout 20
```

Supported input formats:
- **JSON** (`.json`): array of objects, or object containing `citations`/`references`.
- **BibTeX** (`.bib`): standard `@article`, `@inproceedings`, etc.
- **Markdown / text** (`.md`, `.txt`): Vancouver-style references, one per line, numbered (`1.`, `1)`, `(1)`, `[1]`), bulleted or unnumbered. Reads the `References` section if there is one, and warns on stderr about lines it could not read.

### Options

| Flag | Description | Default |
|---|---|---|
| `--format {text,json}` | Output format | `text` |
| `--min-confidence FLOAT` | Minimum score for no-DOI title matches | `0.60` |
| `--timeout FLOAT` | HTTP timeout in seconds | `15.0` |
| `--mailto EMAIL` | Contact email for Crossref polite pool & PubMed | `None` |
| `--pubmed-api-key KEY` | Optional NCBI E-utilities API key | `None` |
| `--no-pubmed` | Skip PubMed PMID validation | `False` |
| `--strict-missing` | Treat fields absent from remote metadata as mismatches | `False` |

## Exit Codes

| Code | Constant | Meaning |
|---:|---|---|
| `0` | `EXIT_OK` | All citations verified with no errors, retractions, or network failures. |
| `1` | `EXIT_INVALID` | One or more citations failed validation (metadata mismatch, retraction, unknown DOI/PMID, or low-confidence title match). |
| `2` | `EXIT_USAGE` | Invalid CLI arguments, unreadable/malformed input file, or no references found in it. |
| `3` | `EXIT_NETWORK_ERROR` | One or more network or upstream service failures occurred (no invalid citations detected). |
| `4` | `EXIT_INVALID_AND_NETWORK` | Both invalid/flagged citations and network/upstream failures occurred. |

## Running Tests

No external packages are required (uses Python's stdlib `unittest`):

```bash
python3 -m unittest discover -s tests -v
```
