#!/usr/bin/env python3
"""Enrich paper metadata from CrossRef and Semantic Scholar APIs.

Stdlib only — uses urllib.request. No API key required.
CrossRef: free public API, polite pool (adds email to User-Agent).
Semantic Scholar: free public API, ~100 req/5 min unauthenticated.

Usage:
  # Enrich single DOI
  python paper_enricher.py --doi "10.1038/s41586-020-2649-2"

  # Enrich all DOIs found in scanner output (stdin JSON)
  python paper_enricher.py --batch < scanner_output.json

  # Enrich a list of DOIs from a file (one per line)
  python paper_enricher.py --file dois.txt

Output: JSON array of enriched paper records, one per DOI.
Exit codes: 0 = success, 1 = error, 2 = usage.
"""

import json
import sys
import time
import urllib.error
import urllib.request

CROSSREF_BASE  = "https://api.crossref.org/works/"
S2_BASE        = "https://api.semanticscholar.org/graph/v1/paper/DOI:"
S2_FIELDS      = "title,authors,year,venue,citationCount,abstract,externalIds,openAccessPdf,publicationTypes"
REQUEST_DELAY  = 0.5   # seconds between requests (polite)
TIMEOUT        = 12    # seconds per request

# Set a descriptive User-Agent for the CrossRef polite pool
HEADERS = {
    "User-Agent": "book-library-organizer/1.0 (academic paper catalog tool; mailto:user@example.com)",
    "Accept": "application/json",
}


def _get(url: str) -> dict | None:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        print(f"  HTTP {e.code} for {url}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"  Error fetching {url}: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# CrossRef
# ---------------------------------------------------------------------------

def _from_crossref(doi: str) -> dict:
    data = _get(CROSSREF_BASE + urllib.parse.quote(doi, safe=""))
    if not data or "message" not in data:
        return {}
    m = data["message"]

    # Authors
    authors_raw = m.get("author", [])
    authors = []
    for a in authors_raw:
        name = " ".join(filter(None, [a.get("given", ""), a.get("family", "")])).strip()
        if name:
            authors.append(name)

    # Year: prefer published-print, fall back to published-online or issued
    year = None
    for date_field in ("published-print", "published-online", "issued"):
        parts = m.get(date_field, {}).get("date-parts", [[]])
        if parts and parts[0]:
            year = parts[0][0]
            break

    # Title
    titles = m.get("title", [])
    title = titles[0] if titles else None

    # Journal / container
    containers = m.get("container-title", [])
    journal = containers[0] if containers else m.get("event", {}).get("name")

    return {
        "doi":          doi,
        "title":        title,
        "authors":      authors,
        "first_author": authors[0].split()[-1] if authors else None,  # last name
        "year":         year,
        "journal":      journal,
        "volume":       m.get("volume"),
        "issue":        m.get("issue"),
        "pages":        m.get("page"),
        "publisher":    m.get("publisher"),
        "type":         m.get("type"),          # journal-article, proceedings-article, etc.
        "issn":         (m.get("ISSN") or [None])[0],
        "references":   m.get("references-count"),
        "source":       "crossref",
    }


# ---------------------------------------------------------------------------
# Semantic Scholar
# ---------------------------------------------------------------------------

def _from_s2(doi: str) -> dict:
    import urllib.parse
    data = _get(S2_BASE + urllib.parse.quote(doi, safe="") + "?fields=" + S2_FIELDS)
    if not data or "paperId" not in data:
        return {}

    authors = [a.get("name", "") for a in data.get("authors", [])]
    pub_types = data.get("publicationTypes") or []
    oa_pdf = (data.get("openAccessPdf") or {}).get("url")
    ext_ids = data.get("externalIds") or {}

    return {
        "citations":    data.get("citationCount"),
        "abstract":     (data.get("abstract") or "")[:500] or None,  # cap at 500 chars
        "open_access":  bool(oa_pdf),
        "oa_url":       oa_pdf,
        "pub_type":     pub_types[0].lower() if pub_types else None,
        "arxiv_id":     ext_ids.get("ArXiv"),
        "s2_source":    "semantic_scholar",
    }


# ---------------------------------------------------------------------------
# Combine
# ---------------------------------------------------------------------------

def enrich_doi(doi: str) -> dict:
    """Fetch metadata for a single DOI. Returns merged dict."""
    result = {"doi": doi}

    cr = _from_crossref(doi)
    result.update(cr)
    time.sleep(REQUEST_DELAY)

    s2 = _from_s2(doi)
    # Merge S2 fields that CrossRef doesn't provide
    for k in ("citations", "abstract", "open_access", "oa_url", "pub_type", "arxiv_id"):
        if s2.get(k) is not None and result.get(k) is None:
            result[k] = s2[k]
    time.sleep(REQUEST_DELAY)

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import urllib.parse  # needed inside functions above

    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

    dois = []

    if args[0] == "--doi" and len(args) >= 2:
        dois = [args[1]]

    elif args[0] == "--batch":
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8")
        try:
            data = json.load(sys.stdin)
        except json.JSONDecodeError as e:
            print(f"JSON parse error: {e}", file=sys.stderr)
            sys.exit(1)
        # Accept scanner output (has "papers" list) or plain list of DOI strings
        if isinstance(data, list):
            dois = [d if isinstance(d, str) else d.get("doi") for d in data]
        elif "papers" in data:
            dois = [p.get("doi") for p in data["papers"]]
        dois = [d for d in dois if d]

    elif args[0] == "--file" and len(args) >= 2:
        with open(args[1], encoding="utf-8") as f:
            dois = [line.strip() for line in f if line.strip() and not line.startswith("#")]

    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

    if not dois:
        print("No DOIs to enrich.", file=sys.stderr)
        sys.exit(0)

    print(f"Enriching {len(dois)} DOI(s)…", file=sys.stderr)
    results = []
    for i, doi in enumerate(dois, 1):
        print(f"  [{i}/{len(dois)}] {doi}", file=sys.stderr)
        results.append(enrich_doi(doi))

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    # urllib.parse is imported inside main(); make it available for _from_crossref/_from_s2
    import urllib.parse
    main()
