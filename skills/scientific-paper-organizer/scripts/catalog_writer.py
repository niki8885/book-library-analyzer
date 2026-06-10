#!/usr/bin/env python3
"""Write a book catalog to CSV, XLSX, and/or SQLite.

Stdlib only — no pip installs required.

Usage:
  python catalog_writer.py --csv   <output.csv>   < catalog.json
  python catalog_writer.py --xlsx  <output.xlsx>  < catalog.json
  python catalog_writer.py --db    <output.db>    < catalog.json
  python catalog_writer.py --all   <stem>         < catalog.json
    (writes <stem>.csv, <stem>.xlsx, <stem>.db)

Input JSON (stdin):
  {
    "fields": ["author", "title", "year", ...],
    "books":  [{"author": "George Orwell", "title": "1984", ...}, ...]
  }

Exit codes: 0 = success, 1 = error.
"""

import csv
import io
import json
import os
import sqlite3
import sys
import xml.sax.saxutils as saxutils
import zipfile


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def write_csv(rows, fields, path):
    """Write rows to UTF-8 CSV (BOM included for Excel compatibility)."""
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows({f: (row.get(f) or "") for f in fields} for row in rows)


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

_NUMERIC_FIELDS = {"year": "INTEGER", "series_num": "INTEGER", "size_mb": "REAL"}
_INDEX_FIELDS   = {"author", "title", "genre", "year", "series", "language", "series_num"}


def write_sqlite(rows, fields, path):
    """Write rows to a fresh SQLite database with indexes on common filter fields."""
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    cur = con.cursor()

    col_defs = ", ".join(
        f'"{f}" {_NUMERIC_FIELDS.get(f, "TEXT")}' for f in fields
    )
    cur.execute(f"CREATE TABLE books ({col_defs})")

    for f in fields:
        if f in _INDEX_FIELDS:
            cur.execute(f'CREATE INDEX idx_{f} ON books ("{f}")')

    placeholders = ", ".join("?" for _ in fields)
    for row in rows:
        values = []
        for f in fields:
            v = row.get(f)
            if v in (None, ""):
                values.append(None)
            elif f in ("year", "series_num"):
                try:
                    values.append(int(v))
                except (ValueError, TypeError):
                    values.append(None)
            elif f == "size_mb":
                try:
                    values.append(float(v))
                except (ValueError, TypeError):
                    values.append(None)
            else:
                values.append(str(v))
        cur.execute(f"INSERT INTO books VALUES ({placeholders})", values)

    con.commit()
    con.close()


# ---------------------------------------------------------------------------
# XLSX (stdlib via zipfile — no openpyxl required)
# ---------------------------------------------------------------------------

def _col_letter(n: int) -> str:
    """1-based column index → Excel column letter (1→A, 27→AA)."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _esc(s) -> str:
    return saxutils.escape(str(s) if s is not None else "")


def _is_numeric_field(field: str, val) -> bool:
    if field not in _NUMERIC_FIELDS:
        return False
    try:
        float(val)
        return True
    except (ValueError, TypeError):
        return False


def _build_shared_strings(fields, rows):
    """Return (strings_list, index_dict) for all string cell values."""
    strings: list[str] = []
    index: dict[str, int] = {}

    def add(s: str) -> int:
        if s not in index:
            index[s] = len(strings)
            strings.append(s)
        return index[s]

    for f in fields:
        add(f)
    for row in rows:
        for f in fields:
            val = row.get(f)
            if not _is_numeric_field(f, val):
                add(str(val) if val is not None else "")
    return strings, index


def _sheet_xml(fields, rows, string_index) -> str:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
        "<sheetData>",
    ]

    # Header row — style s="1" (bold)
    cells = "".join(
        f'<c r="{_col_letter(j + 1)}1" t="s" s="1"><v>{string_index[f]}</v></c>'
        for j, f in enumerate(fields)
    )
    parts.append(f"<row r=\"1\">{cells}</row>")

    for ri, row in enumerate(rows, 2):
        cells_list = []
        for j, f in enumerate(fields):
            col = _col_letter(j + 1)
            val = row.get(f)
            if val is None:
                val = ""
            if _is_numeric_field(f, val) and val != "":
                cells_list.append(f'<c r="{col}{ri}"><v>{val}</v></c>')
            else:
                cells_list.append(
                    f'<c r="{col}{ri}" t="s"><v>{string_index[str(val)]}</v></c>'
                )
        parts.append(f'<row r="{ri}">{"".join(cells_list)}</row>')

    parts += ["</sheetData>", "</worksheet>"]
    return "".join(parts)


def _shared_strings_xml(strings) -> str:
    items = "".join(f"<si><t>{_esc(s)}</t></si>" for s in strings)
    n = len(strings)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        f' count="{n}" uniqueCount="{n}">{items}</sst>'
    )


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml"'
    ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml"'
    ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/sharedStrings.xml"'
    ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
    '<Override PartName="/xl/styles.xml"'
    ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    '</Types>'
)

_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1"'
    ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
    ' Target="xl/workbook.xml"/>'
    '</Relationships>'
)

_WORKBOOK = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<sheets><sheet name="Library" sheetId="1" r:id="rId1"/></sheets>'
    '</workbook>'
)

_WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1"'
    ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
    ' Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2"'
    ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"'
    ' Target="sharedStrings.xml"/>'
    '</Relationships>'
)

# Two cell styles: index 0 = normal, index 1 = bold (for header row)
_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><sz val="11"/><name val="Calibri"/><b/></font>'
    '</fonts>'
    '<fills count="2">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '</fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'   # 0: normal
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/>'   # 1: bold header
    '</cellXfs>'
    '</styleSheet>'
)


def write_xlsx(rows, fields, path):
    """Write rows to a proper XLSX file (stdlib only, no openpyxl)."""
    strings, string_index = _build_shared_strings(fields, rows)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml",           _CONTENT_TYPES)
        zf.writestr("_rels/.rels",                   _ROOT_RELS)
        zf.writestr("xl/workbook.xml",               _WORKBOOK)
        zf.writestr("xl/_rels/workbook.xml.rels",    _WORKBOOK_RELS)
        zf.writestr("xl/worksheets/sheet1.xml",      _sheet_xml(fields, rows, string_index))
        zf.writestr("xl/sharedStrings.xml",          _shared_strings_xml(strings))
        zf.writestr("xl/styles.xml",                 _STYLES)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    args = sys.argv[1:]
    if len(args) < 2 or args[0] not in ("--csv", "--xlsx", "--db", "--all"):
        print(
            "Usage: catalog_writer.py --csv|--xlsx|--db|--all <output-path-or-stem>",
            file=sys.stderr,
        )
        sys.exit(1)

    mode, target = args[0], args[1]

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError as e:
        print(f"JSON parse error: {e}", file=sys.stderr)
        sys.exit(1)

    fields = data.get("fields", [])
    rows   = data.get("books",  [])

    if not fields:
        print("No fields defined in input JSON.", file=sys.stderr)
        sys.exit(1)

    results = []
    try:
        if mode == "--csv" or mode == "--all":
            p = target if mode == "--csv" else f"{target}.csv"
            write_csv(rows, fields, p)
            results.append(f"CSV  → {p}")

        if mode == "--xlsx" or mode == "--all":
            p = target if mode == "--xlsx" else f"{target}.xlsx"
            write_xlsx(rows, fields, p)
            results.append(f"XLSX → {p}")

        if mode == "--db" or mode == "--all":
            p = target if mode == "--db" else f"{target}.db"
            write_sqlite(rows, fields, p)
            results.append(f"DB   → {p}")

    except Exception as e:
        print(f"Error writing catalog: {e}", file=sys.stderr)
        sys.exit(1)

    for line in results:
        print(line)


if __name__ == "__main__":
    main()
