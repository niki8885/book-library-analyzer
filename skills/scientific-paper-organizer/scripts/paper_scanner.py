#!/usr/bin/env python3
"""Scan a folder of scientific papers and print a JSON inventory.

Stdlib only. For each PDF (or EPUB), reports:
  - Filename-based author/year/title guess
  - PDF Info dictionary metadata (title, author)
  - DOI and arXiv ID extracted from file content
  - Classification: "paper", "book", or "unknown" (heuristic)
  - File size and extension

Usage: python paper_scanner.py "<folder>"
"""

import json
import os
import re
import struct
import sys

PAPER_EXTS = {".pdf", ".epub"}

# DOI: 10.NNNN/suffix — suffix ends at whitespace or common delimiters
DOI_RE    = re.compile(r'\b(10\.\d{4,9}/[^\s"\'<>()\[\]{},;\x00-\x1f]+)')
ARXIV_RE  = re.compile(r'(?:arXiv:|arxiv\.org/abs/)(\d{4}\.\d{4,5}(?:v\d+)?)', re.I)
ARXIV_OLD = re.compile(r'(?:arXiv:)([a-z.-]+/\d{7}(?:v\d+)?)', re.I)
ISBN_RE   = re.compile(r'\bISBN[-\s:]?(?:13|10)?[-\s]?[\d-]{9,17}', re.I)
YEAR_RE   = re.compile(r'\b(19\d{2}|20\d{2})\b')

# Content snippets that strongly suggest a scientific paper
PAPER_WORDS = {"abstract", "introduction", "references", "doi", "preprint",
               "submitted", "accepted", "peer-reviewed", "journal", "volume",
               "proceedings", "conference", "arxiv", "manuscript"}
BOOK_WORDS  = {"isbn", "chapter", "publisher", "all rights reserved",
               "copyright", "edition", "printed in"}


# ---------------------------------------------------------------------------
# PDF Info dictionary
# ---------------------------------------------------------------------------

def _pdf_meta(path: str) -> dict:
    """Extract /Title and /Author from PDF Info dictionary."""
    try:
        fsize = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(1 << 19)
            if fsize > (1 << 19):
                f.seek(-(1 << 19), os.SEEK_END)
                tail = f.read()
            else:
                tail = b""
        data = head + tail
        out = {}
        for tag, key in ((b"/Title", "title"), (b"/Author", "author")):
            pos = data.rfind(tag)
            if pos == -1:
                continue
            chunk = data[pos + len(tag): pos + len(tag) + 512]
            # Parenthesis form
            m = re.search(rb"\s*\(", chunk)
            if m:
                start = pos + len(tag) + m.end()
                end = data.find(b")", start)
                if 0 < end - start < 512:
                    raw = data[start:end]
                    if raw[:2] == b"\xfe\xff":
                        val = raw[2:].decode("utf-16-be", "replace")
                    else:
                        val = raw.decode("latin-1", "replace")
                        val = re.sub(r"\\(.)", r"\1", val)
                    val = val.strip()
                    if val:
                        out[key] = val
                        continue
            # Hex form
            m = re.search(rb"\s*<([0-9a-fA-F\s]{4,})>", chunk)
            if m:
                hx = re.sub(rb"\s", b"", m.group(1))
                if len(hx) % 2 == 0:
                    raw = bytes(int(hx[i:i + 2], 16) for i in range(0, len(hx), 2))
                    val = (raw[2:].decode("utf-16-be", "replace") if raw[:2] == b"\xfe\xff"
                           else raw.decode("utf-8", "replace")).strip("\x00 ")
                    if val:
                        out[key] = val
        return out
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# DOI / arXiv extraction from raw PDF bytes
# ---------------------------------------------------------------------------

def _extract_ids(path: str, fsize: int) -> dict:
    """Extract DOI, arXiv ID, and classification hints from raw PDF content."""
    try:
        chunk_size = 1 << 17  # 128 KB from start and end
        with open(path, "rb") as f:
            head = f.read(chunk_size)
            if fsize > chunk_size * 2:
                f.seek(-chunk_size, os.SEEK_END)
                tail = f.read()
            else:
                tail = b""
        data = head + tail
        # latin-1 is lossless for byte-level pattern matching
        text = data.decode("latin-1", "replace").lower()

        # DOI — deduplicate, clean trailing punctuation, keep longest
        raw_dois = DOI_RE.findall(text)
        clean_dois = []
        seen = set()
        for doi in raw_dois:
            doi = re.sub(r'[.,;)\]>]+$', '', doi)
            if len(doi) > 8 and doi not in seen:
                seen.add(doi)
                clean_dois.append(doi)

        arxiv_ids = ARXIV_RE.findall(text) or ARXIV_OLD.findall(text)
        has_isbn   = bool(ISBN_RE.search(text))
        paper_hits = sum(1 for w in PAPER_WORDS if w in text)
        book_hits  = sum(1 for w in BOOK_WORDS  if w in text)
        if has_isbn:
            book_hits += 3

        return {
            "doi":             clean_dois[0] if clean_dois else None,
            "doi_candidates":  clean_dois[:5],
            "arxiv_id":        arxiv_ids[0] if arxiv_ids else None,
            "has_isbn":        has_isbn,
            "paper_hits":      paper_hits,
            "book_hits":       book_hits,
        }
    except Exception:
        return {"doi": None, "doi_candidates": [], "arxiv_id": None,
                "has_isbn": False, "paper_hits": 0, "book_hits": 0}


def _classify(doi, arxiv_id, size_mb, paper_hits, book_hits) -> str:
    """Heuristic: return 'paper', 'book', or 'unknown'."""
    score = 0
    if doi:       score += 4
    if arxiv_id:  score += 4
    score += min(paper_hits, 4)
    score -= min(book_hits, 4)
    if size_mb < 1.5:   score += 2
    elif size_mb < 5:   score += 1
    elif size_mb > 20:  score -= 4
    elif size_mb > 10:  score -= 2
    if score >= 4:   return "paper"
    if score <= 0:   return "book"
    return "unknown"


# ---------------------------------------------------------------------------
# Filename parsing for papers
# ---------------------------------------------------------------------------

def _guess_paper_name(stem: str) -> dict:
    """Parse paper filename into author/year/title components."""
    # arXiv numerical ID: NNNN.NNNNN or NNNN.NNNNNvN
    if re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', stem):
        return {"arxiv_filename": stem, "author": None, "year": None, "title": None}

    s = re.sub(r'[_]+', ' ', stem)
    s = re.sub(r'\[[^\]]*\]', ' ', s)   # remove [bracketed junk]
    s = re.sub(r'\s+', ' ', s).strip()

    year_m = YEAR_RE.search(s)
    year = year_m.group(1) if year_m else None

    # Split on " - " separators
    parts = [p.strip() for p in re.split(r'\s+[-–—]\s+', s) if p.strip()]

    if year and len(parts) >= 2:
        # Try to find which part contains the year; that's usually author+year
        for i, p in enumerate(parts):
            if year in p:
                author_raw = re.sub(YEAR_RE, '', p).strip(" .,")
                title_raw  = " - ".join(parts[i + 1:]) if i + 1 < len(parts) else parts[0]
                return {"author": author_raw or None, "year": year, "title": title_raw or None}

    return {
        "author": parts[0] if len(parts) >= 2 else None,
        "year":   year,
        "title":  parts[-1] if parts else s or None,
    }


# ---------------------------------------------------------------------------
# Main scan logic
# ---------------------------------------------------------------------------

def scan(root: str) -> dict:
    papers = []
    skipped: dict[str, int] = {}

    for dirpath, _, filenames in os.walk(root):
        for fn in filenames:
            ext = os.path.splitext(fn.lower())[1]
            if ext not in PAPER_EXTS:
                skipped[ext] = skipped.get(ext, 0) + 1
                continue

            full = os.path.join(dirpath, fn)
            stem = os.path.splitext(fn)[0]
            fsize = os.path.getsize(full)
            size_mb = round(fsize / 1_048_576, 2)

            meta = _pdf_meta(full) if ext == ".pdf" else {}
            ids  = _extract_ids(full, fsize) if ext == ".pdf" else {
                "doi": None, "doi_candidates": [], "arxiv_id": None,
                "has_isbn": False, "paper_hits": 0, "book_hits": 0,
            }

            classification = _classify(
                ids["doi"], ids["arxiv_id"], size_mb,
                ids["paper_hits"], ids["book_hits"],
            )

            papers.append({
                "path":           os.path.relpath(full, root),
                "format":         ext.lstrip("."),
                "size_mb":        size_mb,
                "classification": classification,
                "doi":            ids["doi"],
                "doi_candidates": ids["doi_candidates"],
                "arxiv_id":       ids["arxiv_id"],
                "has_isbn":       ids["has_isbn"],
                "metadata":       {k: v for k, v in meta.items() if v},
                "filename_guess": _guess_paper_name(stem),
            })

    total = len(papers)
    by_type = {t: sum(1 for p in papers if p["classification"] == t)
               for t in ("paper", "book", "unknown")}

    return {
        "root":               os.path.abspath(root),
        "total_files":        total,
        "by_classification":  by_type,
        "papers":             papers,
        "skipped_extensions": skipped,
    }


def main():
    if len(sys.argv) != 2:
        print("Usage: python paper_scanner.py <folder>", file=sys.stderr)
        sys.exit(2)
    root = sys.argv[1]
    if not os.path.isdir(root):
        print(json.dumps({"error": f"Not a directory: {root}"}))
        sys.exit(1)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(scan(root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
