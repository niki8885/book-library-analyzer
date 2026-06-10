#!/usr/bin/env python3
"""Scan a folder of ebooks/audiobooks and print a JSON inventory.

Stdlib only. For each book candidate, reports:
  - a filename-based author/title guess (order may be swapped — caller decides)
  - embedded metadata when extractable (EPUB OPF, FB2 header, PDF Info dictionary,
    MP3 ID3v2, MP4 tags, FLAC Vorbis comments, OGG/Opus Vorbis comments)
  - format, total size, file count

A directory containing 2+ audio files is treated as ONE audiobook.
Disc subfolders (CD1/Disc 2/Part 3/Диск 1) are merged into their parent.

Usage: python scan_library.py "<folder>"
"""
import json
import os
import re
import struct
import sys
import zipfile

TEXT_EXTS = {".epub", ".fb2", ".mobi", ".azw", ".azw3", ".pdf", ".djvu"}
AUDIO_EXTS = {".mp3", ".m4b", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma"}
DISC_RE = re.compile(r"^(cd|disc|disk|part|часть|диск)\s*[._-]?\s*\d+$", re.I)
JUNK_PAREN_RE = re.compile(
    r"[\(\[][^\)\]]*(?:\d{2,3}\s?kbps|mp3|m4b|audiobook|аудиокнига|читает|озвуч)[^\)\]]*[\)\]]",
    re.I,
)


def clean_name(stem):
    s = stem.replace("_", " ")
    s = JUNK_PAREN_RE.sub(" ", s)
    s = re.sub(r"\[[^\]]*\]", " ", s)          # [..] groups are almost always junk
    s = re.sub(r"^\s*\d{1,3}[\s._-]+", "", s)  # leading track numbers
    s = re.sub(r"\s+", " ", s).strip(" -._")
    return s


def guess_from_name(stem):
    s = clean_name(stem)
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", s) if p.strip()]
    if len(parts) >= 2:
        # Most common convention is "Author - Title", but the caller must
        # sanity-check the order against metadata and world knowledge.
        return {"part1": parts[0], "part2": " - ".join(parts[1:]), "raw": s}
    return {"part1": None, "part2": None, "raw": s}


def _first_match(pattern, text):
    m = re.search(pattern, text, re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else None


def epub_metadata(path):
    try:
        with zipfile.ZipFile(path) as z:
            container = z.read("META-INF/container.xml").decode("utf-8", "replace")
            opf_path = _first_match(r'full-path="([^"]+)"', container)
            if not opf_path:
                return {}
            opf = z.read(opf_path).decode("utf-8", "replace")
            return {
                "title": _first_match(r"<dc:title[^>]*>([^<]+)</dc:title>", opf),
                "author": _first_match(r"<dc:creator[^>]*>([^<]+)</dc:creator>", opf),
            }
    except Exception:
        return {}


def fb2_metadata(path):
    try:
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                inner = next((n for n in z.namelist() if n.lower().endswith(".fb2")), None)
                head = z.read(inner)[:16384] if inner else b""
        else:
            with open(path, "rb") as f:
                head = f.read(16384)
        enc = _first_match(r'encoding="([^"]+)"', head[:200].decode("ascii", "replace")) or "utf-8"
        text = head.decode(enc, "replace")
        ti = re.search(r"<title-info>(.*?)</title-info>", text, re.S)
        scope = ti.group(1) if ti else text
        first = _first_match(r"<first-name>([^<]+)</first-name>", scope) or ""
        last = _first_match(r"<last-name>([^<]+)</last-name>", scope) or ""
        author = (first + " " + last).strip() or None
        return {"title": _first_match(r"<book-title>([^<]+)</book-title>", scope), "author": author}
    except Exception:
        return {}


def pdf_metadata(path):
    """Extract title/author from PDF Info dictionary (parenthesis and hex string forms)."""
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
            # Parenthesis form: /Title (value)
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
            # Hex form: /Title <hexstring>
            m = re.search(rb"\s*<([0-9a-fA-F\s]{4,})>", chunk)
            if m:
                hx = re.sub(rb"\s", b"", m.group(1))
                if len(hx) % 2 == 0:
                    raw = bytes(int(hx[i:i + 2], 16) for i in range(0, len(hx), 2))
                    if raw[:2] == b"\xfe\xff":
                        val = raw[2:].decode("utf-16-be", "replace")
                    else:
                        val = raw.decode("utf-8", "replace")
                    val = val.strip("\x00 ")
                    if val:
                        out[key] = val
        return out
    except Exception:
        return {}


def _id3_text(payload):
    if not payload:
        return None
    enc = payload[0]
    body = payload[1:]
    try:
        if enc == 0:
            return body.decode("latin-1", "replace").strip("\x00 ")
        if enc == 1:
            return body.decode("utf-16", "replace").strip("\x00 ")
        if enc == 2:
            return body.decode("utf-16-be", "replace").strip("\x00 ")
        return body.decode("utf-8", "replace").strip("\x00 ")
    except Exception:
        return None


def mp3_metadata(path):
    try:
        with open(path, "rb") as f:
            header = f.read(10)
            if header[:3] != b"ID3":
                return {}
            version = header[3]
            size = ((header[6] & 0x7F) << 21 | (header[7] & 0x7F) << 14
                    | (header[8] & 0x7F) << 7 | (header[9] & 0x7F))
            data = f.read(min(size, 1 << 20))
        wanted = {b"TIT2": "title", b"TPE1": "author", b"TALB": "album"}
        out, pos = {}, 0
        while pos + 10 <= len(data) and len(out) < 3:
            fid = data[pos:pos + 4]
            if fid == b"\x00\x00\x00\x00":
                break
            raw = data[pos + 4:pos + 8]
            if version >= 4:  # syncsafe frame sizes in v2.4
                fsize = ((raw[0] & 0x7F) << 21 | (raw[1] & 0x7F) << 14
                         | (raw[2] & 0x7F) << 7 | (raw[3] & 0x7F))
            else:
                fsize = struct.unpack(">I", raw)[0]
            if fsize <= 0 or pos + 10 + fsize > len(data):
                break
            if fid in wanted:
                out[wanted[fid]] = _id3_text(data[pos + 10:pos + 10 + fsize])
            pos += 10 + fsize
        return out
    except Exception:
        return {}


def mp4_metadata(path):
    """Naive tag scan for m4a/m4b: find ©nam/©ART/©alb atoms in head/tail chunks."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            data = f.read(1 << 19)
            if size > (1 << 20):
                f.seek(-(1 << 19), os.SEEK_END)
                data += f.read()
        out = {}
        for atom, key in ((b"\xa9nam", "title"), (b"\xa9ART", "author"), (b"\xa9alb", "album")):
            pos = data.find(atom)
            if pos < 4:
                continue
            child_size = struct.unpack(">I", data[pos + 4:pos + 8])[0]
            if data[pos + 8:pos + 12] == b"data" and 16 < child_size < 2048:
                out[key] = data[pos + 20:pos + 4 + child_size].decode("utf-8", "replace").strip()
        return out
    except Exception:
        return {}


def _parse_vorbis_comments(data, offset):
    """Parse Vorbis comment fields from data starting at offset. Returns dict."""
    try:
        out = {}
        pos = offset
        if pos + 4 > len(data):
            return {}
        vendor_len = struct.unpack_from("<I", data, pos)[0]
        pos += 4 + vendor_len
        if pos + 4 > len(data):
            return {}
        count = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        for _ in range(min(count, 64)):
            if pos + 4 > len(data):
                break
            entry_len = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if entry_len > 4096 or pos + entry_len > len(data):
                break
            entry = data[pos:pos + entry_len].decode("utf-8", "replace")
            pos += entry_len
            if "=" in entry:
                k, v = entry.split("=", 1)
                k = k.upper()
                if k == "TITLE":
                    out["title"] = v.strip()
                elif k in ("ARTIST", "ALBUMARTIST"):
                    out.setdefault("author", v.strip())
                elif k == "ALBUM":
                    out["album"] = v.strip()
        return out
    except Exception:
        return {}


def flac_metadata(path):
    """Read Vorbis comment block (type 4) from a FLAC file."""
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"fLaC":
                return {}
            while True:
                hdr = f.read(4)
                if len(hdr) < 4:
                    break
                is_last = hdr[0] & 0x80
                block_type = hdr[0] & 0x7F
                block_size = (hdr[1] << 16) | (hdr[2] << 8) | hdr[3]
                if block_type == 4:  # VORBIS_COMMENT
                    return _parse_vorbis_comments(f.read(block_size), 0)
                f.seek(block_size, os.SEEK_CUR)
                if is_last:
                    break
        return {}
    except Exception:
        return {}


def ogg_metadata(path):
    """Read Vorbis comments from OGG Vorbis or OGG Opus files."""
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 19)
        # OGG Vorbis comment packet: 0x03 + "vorbis" (7 bytes), then vendor len + comments
        # OGG Opus comment packet:   "OpusTags" (8 bytes), then vendor len + comments
        for magic, skip in ((b"\x03vorbis", 7), (b"OpusTags", 8)):
            pos = data.find(magic)
            if pos == -1:
                continue
            return _parse_vorbis_comments(data, pos + skip)
        return {}
    except Exception:
        return {}


def extract_metadata(path):
    low = path.lower()
    if low.endswith(".epub"):
        return epub_metadata(path)
    if low.endswith((".fb2", ".fb2.zip")):
        return fb2_metadata(path)
    if low.endswith(".pdf"):
        return pdf_metadata(path)
    if low.endswith(".mp3"):
        return mp3_metadata(path)
    if low.endswith((".m4a", ".m4b")):
        return mp4_metadata(path)
    if low.endswith(".flac"):
        return flac_metadata(path)
    if low.endswith((".ogg", ".oga", ".opus")):
        return ogg_metadata(path)
    # .mobi/.azw/.azw3/.djvu/.wma/.aac: proprietary formats, filename-only fallback
    return {}


def book_entry(kind, display_name, paths, root, base_path=None):
    total = sum(os.path.getsize(p) for p in paths if os.path.isfile(p))
    meta = {}
    for p in sorted(paths):
        meta = extract_metadata(p)
        if meta.get("title") or meta.get("author"):
            break
    exts = sorted({os.path.splitext(p)[1].lower() for p in paths})
    return {
        "type": kind,
        "name": display_name,
        "path": os.path.relpath(base_path or paths[0], root),
        "formats": exts,
        "files": len(paths),
        "size_mb": round(total / 1048576, 1),
        "filename_guess": guess_from_name(display_name),
        "metadata": {k: v for k, v in meta.items() if v},
    }


def scan(root):
    books, skipped = [], {}
    audio_dirs = {}  # dir -> [audio file paths]
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            low = fn.lower()
            ext = ".fb2.zip" if low.endswith(".fb2.zip") else os.path.splitext(low)[1]
            if ext in TEXT_EXTS or ext == ".fb2.zip":
                stem = fn[: -len(ext)] if low.endswith(ext) else os.path.splitext(fn)[0]
                books.append(book_entry("ebook", stem, [full], root))
            elif ext in AUDIO_EXTS:
                audio_dirs.setdefault(dirpath, []).append(full)
            elif ext not in {".jpg", ".jpeg", ".png", ".gif", ".txt", ".nfo", ".cue", ".m3u", ".db", ".ini"}:
                skipped[ext] = skipped.get(ext, 0) + 1

    # Merge disc subfolders (Book/CD1, Book/CD2 -> Book), then emit audiobooks.
    merged = {}
    for d, files in audio_dirs.items():
        base = os.path.basename(d)
        target = os.path.dirname(d) if DISC_RE.match(base) and os.path.abspath(d) != os.path.abspath(root) else d
        merged.setdefault(target, []).extend(files)
    for d, files in sorted(merged.items()):
        if len(files) == 1 or os.path.abspath(d) == os.path.abspath(root):
            # loose files in the scan root are individual books (e.g. single .m4b files)
            for f in sorted(files):
                books.append(book_entry("audiobook", os.path.splitext(os.path.basename(f))[0], [f], root))
        else:
            books.append(book_entry("audiobook", os.path.basename(d), sorted(files), root, base_path=d))

    return {"root": os.path.abspath(root), "books_found": len(books),
            "books": books, "skipped_extensions": skipped}


def main():
    if len(sys.argv) != 2:
        print("Usage: python scan_library.py <folder>", file=sys.stderr)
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
