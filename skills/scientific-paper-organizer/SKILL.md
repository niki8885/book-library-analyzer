---
name: scientific-paper-organizer
version: "1.0"
description: >
  Organize a collection of scientific papers and academic articles: scan PDFs to extract DOIs
  and arXiv IDs, enrich full metadata from CrossRef and Semantic Scholar (title, authors,
  journal, year, abstract, citation count, open-access status), rename files by chosen format,
  sort into folders (by year / discipline / journal / first author / topic), export a
  paper-specific catalog (Markdown / CSV / XLSX / SQLite) with fields like DOI, all authors,
  journal, abstract, citations. Saves paper-rules.json and .paper-index.json for fast
  incremental reruns. Works on papers-only folders or alongside /book-library-organizer
  for mixed libraries that contain both books and papers.
  TRIGGER when the user wants to organize scientific papers, academic articles, research PDFs
  — e.g. "organize my papers", "catalog my research PDFs", "sort articles by year",
  "make a citation database", "find DOIs for my PDFs", "sort by journal", "organize my
  arxiv downloads", "index my research library", "rename papers to Author Year Title format".
allowed-tools:
  - WebSearch
  - Bash
  - Write
  - Glob
  - Read
# allowed-tools is advisory
---

# Scientific Paper Organizer

Scan a folder of scientific papers, extract DOIs, enrich full metadata from CrossRef and
Semantic Scholar, rename and sort files, then export a catalog. Works standalone on a
papers-only folder, or as a companion to `/book-library-organizer` for mixed libraries.

Separate rules (`paper-rules.json`) and index (`.paper-index.json`) are saved after each
run so repeated imports are fast and setup-free.

**Language rule:** respond in the user's language. Paper titles and author names keep their
original form.

---

## Step 0 — Mode selection and rules check

### Mixed vs. papers-only

Ask: "Is this folder papers-only, or does it also contain books?"

- **Papers-only** → proceed normally through this skill.
- **Mixed** → run `paper_scanner.py` first (Step 1), then:
  - Report: "Found X papers and Y book-like files."
  - Offer to handle papers here and hand off books: "Run `/book-library-organizer`
    on the same folder for the books."
  - Continue with papers only in this skill.

### Rules check

Look for `paper-rules.json` in the target folder. If found, show a summary:

> "Found saved paper rules from [date]: `{first_author} {year} - {title_short}` ·
> sorted by journal · XLSX+CSV+DB · 47 papers in index"

Then ask:
> 1. **Use saved rules** — skip Steps 2–4, go straight to scan and execute
> 2. **Edit rules** — show current settings, let the user change specific ones
> 3. **Start fresh** — ignore saved rules

Check for `.paper-index.json` as well — used for incremental scanning in Step 1.

---

## Step 1 — Scan the folder

Locate `paper_scanner.py` bundled with this skill:

```
**/scientific-paper-organizer/scripts/paper_scanner.py
```

Use Glob from the home directory. Take the first match. If not found, tell the user the
plugin scripts are missing and fall back to listing all PDFs with the Glob tool.

```
python "<script-path>" "<folder>"
```

The scanner outputs JSON with:
- `classification`: `"paper"` / `"book"` / `"unknown"` for each file
- `doi` and `doi_candidates` extracted from the PDF content
- `arxiv_id` if detected
- `metadata`: title/author from the PDF Info dictionary
- `filename_guess`: parsed author/year/title from the filename
- `size_mb`, `format`

**Incremental mode:** if `.paper-index.json` exists, compare scan paths and sizes against
the index. Files already indexed that haven't changed are loaded from the index and skip
enrichment. Only new or changed files proceed to Step 2.

Report: "Found N PDFs — X papers, Y books/unknown, Z unchanged (from index)."

For files classified as `"book"`, list them separately and offer:
> "These N files look like books, not papers. Include them in the paper catalog, skip
> them, or handle them with `/book-library-organizer`?"

---

## Step 2 — Enrich metadata

### Strategy

Use the bundled `paper_enricher.py` (stdlib urllib, no pip required) which calls CrossRef
and Semantic Scholar. This is faster and more reliable than web search for large batches.

Locate `paper_enricher.py`:

```
**/scientific-paper-organizer/scripts/paper_enricher.py
```

**For papers with DOI:** run the enricher on all DOIs in one batch:

```
echo <dois-json> | python "<enricher-path>" --batch
```

Enricher provides: title, all authors, year, journal/venue, volume, issue, pages, abstract
(up to 500 chars), citation count, open-access URL, publication type.

**For papers without DOI but with arXiv ID:** search using the arXiv ID:
```
python "<enricher-path>" --doi "arXiv:{arxiv_id}"
```
(CrossRef and Semantic Scholar both accept `arXiv:` prefix.)

**For papers without DOI or arXiv ID:** use WebSearch with title + first author to find the
DOI, then enrich from there. For large collections (> 20 unidentified), ask the user whether
to attempt all or skip unknowns.

**For papers that can't be identified:** mark as `unidentified` and show in preview.

**Large collections:** if > 50 papers need network enrichment, report estimated time
(~1 sec/paper) and ask whether to enrich all or start with a subset.

---

## Step 3 — Choose naming format

Show presets illustrated with 2–3 real examples from the scan. Ask to pick one or define
custom.

| # | Format | Example |
|---|--------|---------|
| 1 | `{first_author} {year} - {title_short}` | `Smith 2023 - Attention Is All You Need` ← **recommended** |
| 2 | `{first_author} {year} - {journal_abbr} - {title_short}` | `Smith 2023 - Nature - Protein Structure` |
| 3 | `{year} {first_author} - {title_short}` | `2023 Smith - Attention Is All You Need` |
| 4 | `[{arxiv_id}] {title_short}` | `[2017.12461] Attention Is All You Need` |
| 5 | `[{doi_short}] {title_short}` | `[10.1038.s41586] CRISPR in Mammals` |
| 6 | Custom pattern |

**Available tokens:**

| Token | Value | Example |
|-------|-------|---------|
| `{first_author}` | Last name of first author | `Smith` |
| `{authors}` | All authors, semicolon-separated | `Smith; Jones; Lee` |
| `{authors_et_al}` | First author + "et al." if >2 authors | `Smith et al.` |
| `{year}` | Publication year | `2023` |
| `{title}` | Full paper title | `Attention Is All You Need` |
| `{title_short}` | Title capped at 60 chars | `Attention Is All You Need` |
| `{journal}` | Full journal/conference name | `Nature` |
| `{journal_abbr}` | Abbreviated journal (from CrossRef) | `Nat.` |
| `{doi}` | Full DOI | `10.1038/s41586-020-2649-2` |
| `{doi_short}` | DOI with `.` replacing `/` | `10.1038.s41586-020-2649-2` |
| `{arxiv_id}` | arXiv identifier | `2017.12461` |
| `{type}` | journal-article / conference / preprint | `preprint` |
| `{lang}` | Language code | `en` |

**Missing values:** use `_Unknown_` placeholder. `{arxiv_id}` and `{doi_short}` are omitted
silently if absent. Sanitize OS-illegal characters from titles.

---

## Step 4 — Choose folder organization

Ask: "General research collection or a specific discipline?"

### General research collection

| Option | Structure | Example |
|--------|-----------|---------|
| **Flat** *(default)* | Rename in place | `Papers/Smith 2023 - Attention.pdf` |
| By year | `{Year}/` | `Papers/2023/...` |
| By journal | `{Journal}/` | `Papers/Nature/...` |
| By first author | `{First Author}/` | `Papers/Smith/...` |
| By year → journal | `{Year}/{Journal}/` | `Papers/2023/Nature/...` |
| By keyword/topic | `{Keyword}/` | `Papers/Machine Learning/...` |

**Keyword/topic mode:** Claude assigns each paper to a topic folder based on its keywords
and abstract. Show the proposed topic assignments in the Step 5 preview — user can reassign
before execution.

### Discipline-specific collection

Same as `/book-library-organizer` scientific mode:

| Level | Structure | Example |
|-------|-----------|---------|
| **L1** | `{Discipline}/` | `Physics/...` |
| **L2** | `{Discipline}/{Field}/` | `Physics/Quantum Computing/...` |
| **L3** | `{Discipline}/{Field}/{Topic}/` | `Physics/Quantum Computing/Error Correction/...` |

For L2/L3: Claude determines the hierarchy from each paper's keywords and abstract.
Papers with unclear discipline go into `_Unclassified/`.

---

## Step 5 — Choose catalog fields and output formats

### Fields

Present available fields with recommended defaults checked:

```
Select catalog fields:

[x] new_path        — file path after rename
[ ] old_path        — original path before rename
[x] title           — paper title
[x] authors         — all authors (semicolon-separated)
[x] first_author    — last name of first author
[x] year            — publication year
[x] journal         — journal or conference name
[ ] volume          — journal volume
[ ] issue           — journal issue
[ ] pages           — page range
[x] doi             — Digital Object Identifier
[x] arxiv_id        — arXiv identifier (if available)
[x] abstract        — short abstract (max 500 chars, from Semantic Scholar)
[x] keywords        — author-provided keywords
[x] citations       — citation count (from Semantic Scholar)
[ ] open_access     — is the paper freely available
[ ] oa_url          — open-access PDF URL
[x] type            — journal-article / conference / preprint / review
[ ] publisher       — publisher name
[ ] issn            — journal ISSN
[x] language        — language code
[x] format          — file extension
[ ] size_mb         — file size in MB
```

### Output formats

| # | Format | File | Best for |
|---|--------|------|----------|
| 1 | **Markdown table** | `paper-catalog.md` | Human-readable, git-friendly |
| 2 | **CSV** | `paper-catalog.csv` | Excel, Zotero/Mendeley import |
| 3 | **XLSX** | `paper-catalog.xlsx` | Excel with bold header, auto-filter |
| 4 | **SQLite** | `paper-catalog.db` | SQL queries, citation analysis |
| 5 | **All of the above** ← recommended |

Catalog stem name defaults to `paper-catalog` (not `library-catalog` — kept separate from
book catalogs). Output location defaults to the target folder. Respects `--output <path>`.

**XLSX and SQLite:** run using the bundled `catalog_writer.py`:

```
**/scientific-paper-organizer/scripts/catalog_writer.py
```

```
echo <catalog-json> | python "<catalog_writer-path>" --all "<stem>"
```

---

## Step 6 — Preview and confirm

**Never rename or write files before the user confirms.**

Show the first 20 planned changes:

```
PAPER IMPORT PREVIEW (showing 20 of N)

  OLD PATH                               →  NEW PATH
  ──────────────────────────────────────────────────────────────────────────────
  Papers/attention_is_all_you_need.pdf   →  Papers/2017/Vaswani 2017 - Attention Is All You Need.pdf
  Papers/1234.5678.pdf                   →  Papers/2023/Smith 2023 - Quantum Error Correction.pdf
  Papers/mystery.pdf                     →  Papers/_Unclassified/Smith 2019 - _Unknown_.pdf  ⚠ no title
```

Also show:
- **Unidentified** — papers with no DOI and no readable metadata (list filenames)
- **Books detected** — files classified as books, and how they'll be handled
- **Conflicts** — two papers that would get the same filename
- **Topic assignments** (if keyword/topic organization was chosen)

Ask: **"Proceed with N renames? Or adjust?"**
Stop here if `--dry-run` was passed.

---

## Step 7 — Execute renames

After confirmation:

1. **Write undo log first:** `rename-log.tsv` in the output folder (same format as the
   book organizer — reversible with `/book-library-organizer --undo rename-log.tsv`).

2. **Create destination folders** that don't yet exist.

3. **Rename files** one by one; log errors and continue on failure.

4. **Write catalog** in all chosen formats via `catalog_writer.py`.

5. Report: N renamed, X failures (if any), catalog paths.

---

## Step 8 — Save paper rules and update index

### `paper-rules.json`

```json
{
  "version": "1.0",
  "created": "<ISO date>",
  "updated": "<ISO date>",
  "folders": ["D:\\Papers"],
  "naming_format": "{first_author} {year} - {title_short}",
  "organization": {
    "type": "by_year_journal",
    "library_type": "general",
    "discipline_depth": null
  },
  "catalog": {
    "fields": ["new_path", "title", "authors", "first_author", "year", "journal",
               "doi", "arxiv_id", "abstract", "keywords", "citations", "type", "language", "format"],
    "formats": ["md", "csv", "xlsx", "db"],
    "output_path": "D:\\Papers",
    "stem": "paper-catalog"
  }
}
```

### `.paper-index.json`

Keyed by `new_path` (relative to folder root):

```json
{
  "version": "1.0",
  "last_scan": "<ISO datetime>",
  "total": 47,
  "papers": {
    "2023/Smith 2023 - Attention Is All You Need.pdf": {
      "title": "Attention Is All You Need",
      "authors": ["Vaswani, Ashish", "Shazeer, Noam", "..."],
      "first_author": "Vaswani",
      "year": 2017,
      "journal": "Advances in Neural Information Processing Systems",
      "doi": "10.48550/arXiv.1706.03762",
      "arxiv_id": "1706.03762",
      "citations": 97000,
      "abstract": "The dominant sequence transduction models…",
      "keywords": ["attention mechanism", "transformer", "NLP"],
      "type": "conference",
      "language": "en",
      "format": "pdf",
      "size_mb": 2.1,
      "open_access": true,
      "indexed": "<ISO date>"
    }
  }
}
```

Tell the user: "Paper rules saved. Index updated — N new papers added."

---

## Integration with other skills

- **`/book-library-import`** — the undo log format is identical, so the `--undo` mechanism
  of `/book-library-organizer` works for both paper and book renames.
- **Mixed folder workflow:** run `/scientific-paper-organizer` on the folder first
  (it will identify and skip book-like files), then run `/book-library-organizer` on the
  same folder for the books.
- **Separate catalogs:** `paper-catalog.*` and `library-catalog.*` coexist in the same
  folder without conflict.
