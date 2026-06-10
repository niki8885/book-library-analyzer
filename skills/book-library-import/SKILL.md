---
name: book-library-import
version: "1.0"
description: >
  Import new books from an unsorted folder into an existing organized library.
  REQUIRES /book-library-organizer to have been run on the library folder first —
  it creates library-rules.json and .library-index.json that this skill depends on.
  Loads the saved naming format and folder rules, scans the incoming folder, detects
  duplicates against the index, enriches missing metadata, previews all moves, executes
  (moves files into the organized structure), then updates every catalog format
  (Markdown / CSV / XLSX / SQLite) and the index.
  TRIGGER when the user wants to add new books to an existing library — e.g. "add books from
  my Downloads to my library", "sort new arrivals into my collection", "import unsorted books",
  "move books from inbox folder", "I downloaded new books, add them to my library",
  "sort this folder into my catalog".
allowed-tools:
  - WebSearch
  - Bash
  - Write
  - Glob
  - Read
---

# Book Library Import

Move new books from an unsorted folder into an existing organized library, using the saved
rules, then update all catalog files and the index.

This skill is the **daily-driver companion** to `/book-library-organizer`:
- Organizer = build the library from scratch and save the rules
- Import = drop new books into the library using those saved rules, no setup required

**Language rule:** respond in the user's language. Metadata values stay in original language.

---

## Step 0 — Validate inputs

The skill needs two paths:
1. **Catalog folder** — the root of the existing organized library (contains `library-rules.json`)
2. **Unsorted folder** — the folder with new, unprocessed books

If the user gave both in the arguments, use them directly. If only one was given, ask for
the missing one. If neither was given, ask for both.

**Verify the catalog folder:**
- Look for `library-rules.json`. If missing: tell the user to run `/book-library-organizer`
  on this folder first to set up the library, then return.
- Look for `.library-index.json`. If missing but `library-rules.json` exists: warn that
  incremental duplicate detection is unavailable, and offer to continue anyway (all books
  in the unsorted folder will be treated as new).

**Verify the unsorted folder:**
- Confirm it exists and contains at least one book file.
- Confirm it is not the same as the catalog folder.

---

## Step 1 — Load library context

Read and display a summary of the existing library:

```
Library: D:\Books
  Rules:   {author} - {title} ({year}) · sorted by author
  Catalog: library-catalog.md + .csv + .xlsx + .db
  Index:   312 books · last updated 2025-06-08
```

Load from `library-rules.json`:
- `naming_format` — token pattern for file names
- `organization` — folder structure (flat / by_author / by_genre / scientific + depth)
- `catalog.fields` — which metadata fields are in the catalog
- `catalog.formats` — which catalog files exist (md / csv / xlsx / db)
- `catalog.output_path` and `catalog.stem`

Load the full book list from `.library-index.json` (used for duplicate detection in Step 2).

---

## Step 2 — Scan the unsorted folder

Locate `scan_library.py` bundled with this skill:

```
**/book-library-import/scripts/scan_library.py
```

Use Glob from the home directory. Take the first match.

```
python "<script-path>" "<unsorted-folder>"
```

From the scan output, build the book list for the unsorted folder.
Reconcile filename guesses with embedded metadata; apply the same logic as the organizer
(metadata wins, watch for junk metadata, fix swapped author/title on well-known books).

**Duplicate detection:** for each scanned book, check whether an entry with the same
`author + title + format` key already exists in `.library-index.json`. Classify each book:

- **New** — not in the index → will be imported
- **Duplicate (same format)** — already in the library with the same file extension
- **Duplicate (different format)** — already in the library but in a different format
  (e.g., library has `.epub`, incoming is `.fb2`)

Report the counts. Ask the user how to handle duplicates:

> Found 18 new books, 3 duplicates (same format), 2 duplicates (different format).
> What should I do with duplicates?
> 1. **Skip** — leave them in the unsorted folder ← recommended
> 2. **Move to `_duplicates/`** subfolder inside the catalog folder for manual review
> 3. **Add with suffix** — import as `Title (2).epub` alongside the existing copy
> 4. **Overwrite** — replace the existing file (destructive — confirm separately)

---

## Step 3 — Identify and enrich new books

For each **new** book only (duplicates are handled per the user's choice from Step 2):

- If the naming format requires a token that is missing (e.g., `{year}` is unknown),
  use WebSearch to find it. Batch searches: up to 5 books per search query where possible.
- Mark any book where a required token is still `_Unknown_` after enrichment.
- If more than 10 books need enrichment, ask whether to enrich all or just proceed with
  `_Unknown_` placeholders for the rest.

Show the identified list (Author — Title, format) before proceeding, so the user can
catch misidentifications.

---

## Step 4 — Build move plan

Apply the naming format and folder organization from the rules to each new book, producing
the destination path inside the catalog folder.

Show a preview table of the first 20 moves:

```
IMPORT PREVIEW (showing 20 of N new books)

  FROM                                    →  TO
  ────────────────────────────────────────────────────────────────────────────────
  Unsorted/1984_orwell_scan.pdf           →  Library/Orwell, George/George Orwell - 1984 (1949).pdf
  Unsorted/Foundation Isaac Asimov.epub   →  Library/Asimov, Isaac/Isaac Asimov - Foundation (1951).epub
  Unsorted/mystery.fb2                    →  Library/_Unknown_ - _Unknown_ (_Unknown_).fb2  ⚠ no metadata

DUPLICATES (3 same-format → skip):
  Unsorted/dune.epub  (already in library as Frank Herbert - Dune (1965).epub)
  ...
```

Warnings:
- Books with `_Unknown_` tokens that couldn't be resolved
- Filename conflicts (two incoming books would get the same destination name)
- Books that would overwrite existing files (if overwrite mode was chosen)

Ask: **"Import N books? Or adjust first?"**

---

## Step 5 — Execute moves

After confirmation:

1. **Append to undo log** — if `rename-log.tsv` exists in the catalog folder, append new
   entries (with a `# IMPORT <datetime>` section header). If it doesn't exist, create it.
   The log records source and destination so `--undo` in the organizer skill can reverse.

2. **Create destination folders** that don't exist yet.

3. **Move files** from the unsorted folder into the catalog folder structure.
   On error (permission denied, path too long): log and continue, report all failures at end.

4. **Handle duplicates** per the user's choice from Step 2:
   - Skip → leave in unsorted folder (do nothing)
   - Move to `_duplicates/` → move to `<catalog-folder>/_duplicates/`
   - Add with suffix → rename destination to `Title (2).ext` and move
   - Overwrite → move, replacing the existing file

5. Report: N moved successfully, X skipped (duplicates), Y failures.

---

## Step 6 — Update catalogs and index

With the full merged book list (existing index entries + newly imported books):

### Update `.library-index.json`

Add each new book as an index entry (keyed by its new path relative to the catalog folder).
Update `last_scan` to now and increment `total`.

### Rebuild catalog files

Construct the full catalog dataset from the updated index and write all formats that
existed before the import. Use the same fields and stem from `library-rules.json`.

Locate `catalog_writer.py` bundled with this skill:

```
**/book-library-import/scripts/catalog_writer.py
```

Use Glob from the home directory. Take the first match.

```
echo <full-catalog-json> | python "<catalog_writer-path>" --all "<output-stem>"
```

For **Markdown**: rewrite `library-catalog.md` in full (preserves series grouping and
section order from the organizer). Alternatively, if the library is large (> 200 books),
ask the user: "Rebuild the full Markdown catalog (slower) or just append the new entries
at the bottom for now?"

### Update `library-rules.json`

Update only the `updated` timestamp — do not change any settings.

---

## Step 7 — Report and clean up

Tell the user:
- N books imported
- X duplicates handled (and how)
- Y failures (if any), with reasons
- Library total: was N, now N+imported
- Catalog files updated: list paths
- Whether the unsorted folder is now empty

If the unsorted folder is now empty (or contains only skipped duplicates and errors), ask:
**"The unsorted folder is empty. Delete it?"** — only delete after explicit confirmation.
