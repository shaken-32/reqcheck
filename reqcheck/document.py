"""Loading the requirements document and anchoring quotes to locations in it.

Key idea: every finding must point to a specific place in the document. So every quote from the
model is matched against the text (Document.locate) to get its lines (and page for PDF). Matching
uses the text "skeleton" (letters and digits only, lower case), so Markdown markup, PDF line
breaks, whitespace, table pipes and quotation marks do not interfere.

Quote matching order (strict to lenient):
  1. exact  - the whole quote skeleton is found in the document;
  2. parts  - the model put "..." in the middle: all parts are found in order and close together;
  3. anchor - the start and end of a long quote are found at a plausible distance
              (the model fixed a typo or changed a word in the middle).
In cases 2 and 3 the quote in the report is REPLACED with the verbatim document text, so the
report never contains text that is not in the document.
"""
from __future__ import annotations

import hashlib
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SUPPORTED_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf", ".docx"}

# list markers that PDF/DOCX produce instead of a Markdown asterisk
# (\uf0b7, \uf0a7 - Symbol/Wingdings bullets from Word PDFs; \x7f - bullet without a glyph)
_BULLET_CHARS = "•●▪◦‣∙·■□➢►▸–—\uf0b7\uf0a7\uf0d8\uf076\x7f"
_UNICODE_BULLET_RE = re.compile(rf"^(\s*)[{re.escape(_BULLET_CHARS)}]\s*")
_JUNK_TITLES = {"(anonymous)", "untitled", "без названия", "document", "документ"}


class DocumentError(Exception):
    """The document cannot be read (format, empty text, too large)."""


def skeleton(text: str) -> str:
    return "".join(ch for ch in (text or "").lower().replace("ё", "е") if ch.isalnum())


def clean_display(text: str) -> str:
    """Document text for display in the report: no Markdown markup, single line."""
    s = re.sub(r"(?m)^\s*(?:[*+-]|\d{1,3}[.)])\s+", "", text)
    s = s.replace("**", "").replace("`", "")
    s = s.replace("|", " ")
    return " ".join(s.split())


@dataclass
class Match:
    lines: tuple[int, int]
    exact: str        # verbatim document fragment (for display)
    method: str       # exact | parts | anchor


class Document:
    def __init__(self, name: str, text: str, fmt: str = "md", source_path: str = "",
                 page_starts: Optional[list[int]] = None, meta_title: str = ""):
        self.name = name
        self.fmt = fmt
        self.source_path = source_path
        self.text = text
        self.lines = text.split("\n")
        self.sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self.page_starts = page_starts or []  # PDF: number of the first line of each page
        mt = re.sub(r"^Microsoft (?:Word|PowerPoint) - ", "", (meta_title or "").strip())
        self.meta_title = "" if mt.lower() in _JUNK_TITLES or re.fullmatch(r"[\w-]+\.(docx?|pdf)", mt) else mt

        chars: list[str] = []
        line_of: list[int] = []
        pos_of: list[int] = []
        offset = 0
        for i, line in enumerate(self.lines, 1):
            low = line.lower().replace("ё", "е")
            for j, ch in enumerate(low):
                if ch.isalnum():
                    chars.append(ch)
                    line_of.append(i)
                    pos_of.append(offset + j)
            offset += len(line) + 1
        self._skel = "".join(chars)
        self._skel_line = line_of
        self._skel_pos = pos_of

    # ------------------------------------------------------------------ properties
    @property
    def title(self) -> str:
        for line in self.lines:
            m = re.match(r"^#\s+(.+?)\s*$", line)
            if m:
                return m.group(1).strip()
        if self.meta_title:
            return self.meta_title
        if self.fmt in ("pdf", "txt", "docx"):
            for line in self.lines[:15]:
                t = clean_display(line)
                if 5 <= len(t) <= 150 and not t.isdigit():
                    return t
        return Path(self.name).stem

    def page_of(self, line: int) -> Optional[int]:
        if not self.page_starts:
            return None
        return max(1, bisect_right(self.page_starts, line))

    def outline(self) -> list[tuple[int, str]]:
        """Document headings: [(line, text)] - context for large documents."""
        out = []
        for i, line in enumerate(self.lines, 1):
            if re.match(r"^#{1,6}\s+\S", line):
                out.append((i, line.strip()))
        return out

    # ------------------------------------------------------------------ quote search
    def _range(self, lo_line: int, hi_line: int) -> tuple[int, int]:
        return bisect_left(self._skel_line, lo_line), bisect_right(self._skel_line, hi_line)

    def _find_skel(self, q: str, lo_line: int, hi_line: int) -> int:
        lo, hi = self._range(lo_line, hi_line)
        return self._skel.find(q, lo, hi)

    def _exact_text(self, a: int, b: int) -> str:
        """Document text between skeleton positions a..b, extended to word boundaries."""
        start, end = self._skel_pos[a], self._skel_pos[b] + 1
        while start > 0 and self.text[start - 1].isalnum():
            start -= 1
        while end < len(self.text) and self.text[end].isalnum():
            end += 1
        return clean_display(self.text[start:end])

    def _match(self, a: int, b: int, method: str) -> Match:
        return Match((self._skel_line[a], self._skel_line[b]), self._exact_text(a, b), method)

    def _search_order(self, near: Optional[tuple[int, int]], start_line: int) -> list[tuple[int, int]]:
        total = len(self.lines)
        order = []
        if near:
            order.append((max(1, near[0]), min(total, near[1])))
        order.append((max(1, start_line), total))
        if start_line > 1:
            order.append((1, total))
        return order

    def locate(self, quote: str, near: Optional[tuple[int, int]] = None,
               start_line: int = 1) -> Optional[Match]:
        """Finds a quote in the document. near - line range to search first (e.g. the lines of a
        requirement); start_line - where to continue if it is not found in near."""
        q = skeleton(quote)
        if len(q) < 3:
            return None
        order = self._search_order(near, start_line)

        # 1. exact skeleton match
        for lo, hi in order:
            idx = self._find_skel(q, lo, hi)
            if idx != -1:
                return self._match(idx, idx + len(q) - 1, "exact")

        # 2. quote with an ellipsis inside: parts in order, close to each other
        parts = [skeleton(p) for p in re.split(r"\.{3}|…", quote or "")]
        parts = [p for p in parts if len(p) >= 8]
        if len(parts) >= 2:
            for lo, hi in order:
                m = self._match_parts(parts, lo, hi)
                if m:
                    return m

        # 3. anchors: start and end of a long quote (cascade of sizes: the distortion may be near an edge)
        if len(q) >= 40:
            sizes = sorted({min(40, len(q) // 2), 25, 16}, reverse=True)
            for k in sizes:
                for head, tail in ((q[:k], q[-k:]), (q[:k], q[-2 * k:-k]), (q[k:2 * k], q[-k:])):
                    if len(head) < 16 or len(tail) < 16:
                        continue
                    for lo, hi in order:
                        m = self._match_anchors(head, tail, len(q), lo, hi)
                        if m:
                            return m
        return None

    def _match_parts(self, parts: list[str], lo_line: int, hi_line: int) -> Optional[Match]:
        lo, hi = self._range(lo_line, hi_line)
        first = self._skel.find(parts[0], lo, hi)
        while first != -1:
            pos, ok = first + len(parts[0]), True
            for p in parts[1:]:
                nxt = self._skel.find(p, pos, min(hi, pos + 1500))
                if nxt == -1:
                    ok = False
                    break
                pos = nxt + len(p)
            if ok:
                return self._match(first, pos - 1, "parts")
            first = self._skel.find(parts[0], first + 1, hi)
        return None

    def _match_anchors(self, head: str, tail: str, qlen: int, lo_line: int, hi_line: int) -> Optional[Match]:
        lo, hi = self._range(lo_line, hi_line)
        start = self._skel.find(head, lo, hi)
        while start != -1:
            window_end = min(hi, start + int(qlen * 1.3) + 20)
            t = self._skel.find(tail, start + len(head) // 2, window_end)
            if t != -1:
                end = t + len(tail) - 1
                if (end - start + 1) >= qlen * 0.75:
                    return self._match(start, end, "anchor")
            start = self._skel.find(head, start + 1, hi)
        return None

    def find(self, quote: str, near: Optional[tuple[int, int]] = None,
             start_line: int = 1) -> Optional[tuple[int, int]]:
        """Compatible interface: (start_line, end_line) or None."""
        m = self.locate(quote, near=near, start_line=start_line)
        return m.lines if m else None

    def snippet(self, line_start: int, line_end: Optional[int] = None) -> str:
        line_end = line_end or line_start
        return "\n".join(self.lines[line_start - 1:line_end])


# ---------------------------------------------------------------------- loaders
def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _normalize_bullets(text: str) -> str:
    """"• F-1. ..." from PDF/DOCX -> "- F-1. ...", so segmentation and rules see list items.
    A bullet on its own line (common in PDFs) is attached to the next non-empty line."""
    out: list[str] = []
    pending = False
    for line in text.split("\n"):
        st = line.strip()
        if st and len(st) == 1 and st in _BULLET_CHARS:
            pending = True
            continue
        if pending and st:
            out.append("- " + st)
            pending = False
            continue
        out.append(_UNICODE_BULLET_RE.sub(r"\1- ", line))
    return "\n".join(out)


def _load_pdf(path: Path) -> tuple[str, list[int], str]:
    """PyMuPDF -> pypdf -> pdfminer.six: use the first available parser that works."""
    errors = []
    try:
        import fitz  # PyMuPDF
        lines: list[str] = []
        page_starts: list[int] = []
        with fitz.open(str(path)) as pdf:
            title = (pdf.metadata or {}).get("title") or ""
            for page in pdf:
                page_starts.append(len(lines) + 1)
                lines.extend(page.get_text("text", sort=True).replace("\r", "").split("\n"))
        return "\n".join(lines), page_starts, title
    except ImportError:
        errors.append("pymupdf is not installed")
    except Exception as exc:
        errors.append(f"pymupdf: {exc}")
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        lines, page_starts = [], []
        for page in reader.pages:
            page_starts.append(len(lines) + 1)
            lines.extend((page.extract_text() or "").replace("\r", "").split("\n"))
        title = ""
        try:
            title = str((reader.metadata or {}).get("/Title") or "")
        except Exception:
            pass
        return "\n".join(lines), page_starts, title
    except ImportError:
        errors.append("pypdf is not installed")
    except Exception as exc:
        errors.append(f"pypdf: {exc}")
    try:
        from pdfminer.high_level import extract_text
        pages = extract_text(str(path)).split("\f")
        lines, page_starts = [], []
        for chunk in pages:
            if not chunk.strip() and pages and chunk is pages[-1]:
                continue
            page_starts.append(len(lines) + 1)
            lines.extend(chunk.replace("\r", "").split("\n"))
        return "\n".join(lines), page_starts, ""
    except ImportError:
        errors.append("pdfminer.six is not installed")
    except Exception as exc:
        errors.append(f"pdfminer: {exc}")
    raise DocumentError("Cannot read the PDF (" + "; ".join(errors) + "). "
                        "Install dependencies: pip install -r requirements.txt")


def _load_docx(path: Path) -> str:
    try:
        from docx import Document as Docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise DocumentError("Install python-docx to read DOCX files.") from exc
    try:
        doc = Docx(str(path))
    except Exception as exc:
        raise DocumentError(f"Cannot read the DOCX: {exc}") from exc
    out: list[str] = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                out.append("")
                continue
            style = (para.style.name or "") if para.style is not None else ""
            m = re.match(r"(?i)heading\s*(\d)", style) or re.match(r"(?i)заголовок\s*(\d)", style)
            if m:
                out.append("#" * int(m.group(1)) + " " + text)
                continue
            ppr = child.pPr
            numbered = ppr is not None and ppr.numPr is not None
            if numbered or re.match(r"(?i)list", style):
                out.append("- " + text)  # Word auto-numbering is not part of the paragraph text
            else:
                out.append(text)
        elif tag == "tbl":
            table = Table(child, doc)
            for r_idx, row in enumerate(table.rows):
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                out.append("| " + " | ".join(cells) + " |")
                if r_idx == 0:
                    out.append("| " + " | ".join("---" for _ in cells) + " |")
            out.append("")
    return "\n".join(out)


def load_document(path: str | Path, display_name: Optional[str] = None,
                  max_chars: int = 300_000) -> Document:
    p = Path(path)
    if not p.is_file():
        raise DocumentError(f"File not found: {p}")
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise DocumentError(
            f"Format '{ext or 'no extension'}' is not supported. "
            f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")

    page_starts: list[int] = []
    meta_title = ""
    if ext == ".pdf":
        text, page_starts, meta_title = _load_pdf(p)
        text, fmt = _normalize_bullets(text), "pdf"
    elif ext == ".docx":
        text, fmt = _normalize_bullets(_load_docx(p)), "docx"
    else:
        text, fmt = _read_text_file(p), "md" if ext in {".md", ".markdown"} else "txt"
        if fmt == "txt":
            text = _normalize_bullets(text)

    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = text.replace("­", "").replace(" ", " ").replace(" ", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    if len(re.sub(r"\s+", "", text)) < 50:
        raise DocumentError(
            "The document has almost no text. A scanned PDF needs OCR, which is not supported.")
    if len(text) > max_chars:
        raise DocumentError(
            f"The document is too large ({len(text)} characters, limit {max_chars}). "
            "Increase MAX_DOC_CHARS in .env or split the document.")
    return Document(display_name or p.name, text, fmt=fmt, source_path=str(p),
                    page_starts=page_starts, meta_title=meta_title)
