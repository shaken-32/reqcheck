"""Segmentation of the document into individual requirements.

How it works:
  1. The LLM extracts requirements (document ID, type, short statement, quote). A large document is
     split into parts at headings; if the model answer is truncated, the part is split in half
     (recursively) instead of falling back to rules for the whole part.
  2. Every quote is matched against the document text. If the quote drifted but the item ID is real,
     the document text with that ID is used.
  3. Coverage guard: every item like "F-3. ..." missed by the model is added automatically (with its
     continuation lines - important for PDFs, where an item wraps over several lines).
  4. If the model is unavailable for a part of the document, rule-based segmentation is used for that
     part (the method is recorded in the passport).
  5. Report IDs R-001, R-002... are assigned in document order.
"""
from __future__ import annotations

import re
from typing import Optional

from .document import Document, clean_display, skeleton
from .llm import LLMConfigError, LLMError, LLMQuotaError, LLMResponseError
from .models import Segment, parse_segments
from . import i18n
from .prompts import segment_prompt, segment_system
from .schemas import SEGMENT_SCHEMA

# "Ф-1.", "**НФТ-2**", "- FR-1.2:", "REQ-0001)", "• БТ-3" (Latin and Cyrillic prefixes)
ID_LINE_RE = re.compile(
    r"^\s*(?:[*+\-•]\s+)?\**\s*([A-Za-zА-Яа-яЁё]{1,6}-\d{1,4}(?:\.\d{1,3}){0,3})(?![\w-])\s*[.):]?\**")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BULLET_RE = re.compile(r"^\s*(?:[*+-]|\d{1,3}[.)])\s+")
MAX_SPLIT_DEPTH = 4


def _strip_markup(line: str) -> str:
    s = re.sub(r"^\s*(?:[*+-]|\d{1,3}[.)])\s+", "", line)
    s = s.replace("**", "").strip()
    if s.startswith("|"):
        s = " ".join(c.strip() for c in s.strip("|").split("|"))
    return " ".join(s.split())


def doc_ids(doc: Document) -> list[tuple[str, int]]:
    """Item IDs declared at the start of document lines: [(F-1, line_number), ...]."""
    out = []
    for i, line in enumerate(doc.lines, 1):
        m = ID_LINE_RE.match(line)
        if m:
            out.append((m.group(1), i))
    return out


def iter_content_lines(doc: Document, lo: int = 1, hi: Optional[int] = None):
    """Lines with content (no headings, separators, table headers or code blocks)."""
    in_fence = False
    n = len(doc.lines)
    hi = hi or n
    for i, line in enumerate(doc.lines, 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if i < lo or i > hi:
            continue
        if in_fence or not stripped or stripped.startswith("#") or stripped == "---":
            continue
        if _TABLE_SEP_RE.match(stripped):
            continue
        if stripped.startswith("|") and i < n and _TABLE_SEP_RE.match(doc.lines[i].strip()):
            continue  # table header
        yield i, line


def rule_segments(doc: Document, lo: int = 1, hi: Optional[int] = None) -> list[dict]:
    """Fallback segmentation without the model: list items, table rows, paragraphs."""
    out = []
    for i, line in iter_content_lines(doc, lo, hi):
        text = _strip_markup(line)
        if len(text) < 12 or not skeleton(re.sub(r"(?i)да\s*/\s*нет|yes\s*/\s*no", "", text)):
            continue
        m = ID_LINE_RE.match(line)
        out.append({"doc_id": m.group(1) if m else None, "kind": "other",
                    "summary": text[:90], "quote": text, "_line": i})
    return out


def _short(text: str, n: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


# ---------------------------------------------------------------------- splitting into parts
def _chunks(doc: Document, lo: int, hi: int, limit: int) -> list[tuple[int, int]]:
    """Splits lines lo..hi into parts of at most limit characters, at headings where possible."""
    size = sum(len(doc.lines[i - 1]) + 1 for i in range(lo, hi + 1))
    if size <= limit:
        return [(lo, hi)]
    out, start, acc, last_heading = [], lo, 0, None
    for i in range(lo, hi + 1):
        line = doc.lines[i - 1]
        if line.startswith("#") and i > start:
            last_heading = i
        acc += len(line) + 1
        if acc > limit and i > start:
            cut = last_heading if last_heading and last_heading > start else i
            out.append((start, cut - 1))
            start, last_heading = cut, None
            acc = sum(len(doc.lines[j - 1]) + 1 for j in range(start, i + 1))
    out.append((start, hi))
    return [c for c in out if c[0] <= c[1]]


def _halves(doc: Document, lo: int, hi: int) -> list[tuple[int, int]]:
    mid = (lo + hi) // 2
    headings = [i for i in range(lo + 1, hi + 1) if doc.lines[i - 1].startswith("#")]
    if headings:
        mid = min(headings, key=lambda h: abs(h - (lo + hi) // 2)) - 1
    mid = max(lo, min(hi - 1, mid))
    return [(lo, mid), (mid + 1, hi)]


def segment(doc: Document, llm, chunk_chars: int = 40_000) -> tuple[list[Segment], dict]:
    meta = {"method": "llm", "dropped": 0, "fixed": 0, "added_by_coverage": 0, "warning": None,
            "parts": 0, "fallback_parts": []}
    total = len(doc.lines)
    parts = _chunks(doc, 1, total, chunk_chars)
    meta["parts"] = len(parts)

    raw: list[dict] = []
    for idx, (lo, hi) in enumerate(parts, 1):
        label = "segment" if len(parts) == 1 else f"segment {idx}/{len(parts)}"
        raw.extend(_segment_range(doc, llm, lo, hi, label, len(parts) > 1, meta, depth=0))

    llm_parts = meta["parts"] - len(meta["fallback_parts"])
    if meta["fallback_parts"]:
        ranges = ", ".join(f"{a}-{b}" for a, b, _ in meta["fallback_parts"])
        reason = meta["fallback_parts"][0][2]
        meta["method"] = "rule-fallback" if llm_parts <= 0 else "llm+rule-fallback"
        meta["warning"] = i18n.t("w.seg_fallback", ranges=ranges, reason=reason)

    segs = _place(doc, raw, meta)
    segs = _coverage(doc, segs, meta)
    segs.sort(key=lambda s: (s.line_start, s.line_end))
    for n, s in enumerate(segs, 1):
        s.rid = f"R-{n:03d}"
    return segs, meta


def _segment_range(doc: Document, llm, lo: int, hi: int, label: str, partial: bool, meta: dict,
                   depth: int) -> list[dict]:
    text = "\n".join(doc.lines[lo - 1:hi])
    if not skeleton(text):
        return []
    part = f"a fragment (lines {lo}-{hi} of {len(doc.lines)})" if partial or depth else ""
    try:
        data = llm.generate_json(segment_system(i18n.current()), segment_prompt(text, part), max_output_tokens=32768,
                                 label=label, schema=SEGMENT_SCHEMA)
        items = parse_segments(data)
        if not items and len(re.sub(r"\s+", "", text)) > 400:
            raise LLMResponseError("the model returned an empty segmentation")
        for it in items:
            it["_range"] = (lo, hi)
        return items
    except (LLMConfigError, LLMQuotaError):
        raise
    except LLMResponseError as exc:
        if depth < MAX_SPLIT_DEPTH and hi - lo >= 10:
            out = []
            for a, b in _halves(doc, lo, hi):
                meta["parts"] += 1
                out.extend(_segment_range(doc, llm, a, b, f"{label}.{a}", True, meta, depth + 1))
            meta["parts"] -= 1  # the original part was replaced by two halves
            return out
        return _fallback(doc, lo, hi, str(exc), meta)
    except LLMError as exc:
        return _fallback(doc, lo, hi, str(exc), meta)


def _fallback(doc: Document, lo: int, hi: int, reason: str, meta: dict) -> list[dict]:
    meta["fallback_parts"].append((lo, hi, reason))
    items = rule_segments(doc, lo, hi)
    for it in items:
        it["_range"] = (lo, hi)
        it["_rule"] = True
    return items


def _place(doc: Document, raw: list[dict], meta: dict) -> list[Segment]:
    segs: list[Segment] = []
    cursor = 1
    seen: set[tuple[int, int, str]] = set()
    for item in raw:
        origin = "rule" if item.get("_rule") else "llm"
        if item.get("_line"):
            ln = item["_line"]
            loc: Optional[tuple[int, int]] = (ln, ln)
        else:
            m = doc.locate(item["quote"], near=item.get("_range"), start_line=cursor)
            loc = m.lines if m else None
            if m and m.method != "exact":
                item["quote"] = m.exact
                origin = "llm+fix"
                meta["fixed"] += 1
        if loc is None and item["doc_id"]:
            loc = _line_for_id(doc, item["doc_id"])
            if loc is not None:
                item["quote"] = _strip_markup(doc.lines[loc[0] - 1])
                origin = "llm+fix"
                meta["fixed"] += 1
        if loc is None:
            meta["dropped"] += 1
            continue
        key = (loc[0], loc[1], skeleton(item["quote"]))
        if key in seen:
            continue
        seen.add(key)
        cursor = max(1, loc[0])
        segs.append(Segment(rid="", doc_id=item["doc_id"], kind=item["kind"],
                            summary=item["summary"] or _short(item["quote"]),
                            quote=item["quote"], line_start=loc[0], line_end=loc[1], origin=origin))
    return segs


def _continuation_end(doc: Document, line_no: int, limit: int, max_extra: int = 6) -> int:
    """Last line of an item: in PDFs an item often wraps over several lines. The continuation ends
    at the end of a sentence, an empty line, the next item or an already extracted requirement."""
    end = line_no
    if re.search(r"[.!?;]\s*$", doc.lines[line_no - 1]):
        return end
    for j in range(line_no + 1, min(len(doc.lines), line_no + max_extra, limit) + 1):
        s = doc.lines[j - 1].strip()
        if (not s or s.startswith(("#", "|", "```")) or _BULLET_RE.match(doc.lines[j - 1])
                or ID_LINE_RE.match(doc.lines[j - 1])):
            break
        end = j
        if re.search(r"[.!?;]\s*$", s):
            break
    return end


def _coverage(doc: Document, segs: list[Segment], meta: dict) -> list[Segment]:
    """Coverage guard for IDs like "F-3": an item missed by the model is added automatically."""
    covered_ids = {(s.doc_id or "").lower() for s in segs}
    for did, line_no in doc_ids(doc):
        if did.lower() in covered_ids:
            continue
        if any(s.line_start <= line_no <= s.line_end for s in segs):
            continue
        next_start = min((s.line_start for s in segs if s.line_start > line_no), default=len(doc.lines) + 1)
        end = (_continuation_end(doc, line_no, next_start - 1) if doc.fmt in ("pdf", "txt", "docx")
               else line_no)
        text = clean_display("\n".join(doc.lines[line_no - 1:end]))
        segs.append(Segment(rid="", doc_id=did, kind="other", summary=_short(text), quote=text,
                            line_start=line_no, line_end=end, origin="coverage"))
        covered_ids.add(did.lower())
        meta["added_by_coverage"] += 1
    return segs


def _line_for_id(doc: Document, doc_id: str) -> Optional[tuple[int, int]]:
    for did, line_no in doc_ids(doc):
        if did.lower() == doc_id.lower():
            return line_no, line_no
    return None


def uncovered_lines(doc: Document, segs: list[Segment]) -> list[dict]:
    """Content lines not included in any requirement (for transparency)."""
    covered: set[int] = set()
    for s in segs:
        covered.update(range(s.line_start, s.line_end + 1))
    out = []
    for i, line in iter_content_lines(doc):
        if i in covered:
            continue
        text = _strip_markup(line)
        if len(text) >= 15:
            out.append({"line": i, "text": text})
    return out
