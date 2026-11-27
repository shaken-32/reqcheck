"""Deterministic checks (no model).

They complement the LLM where a simple rule is enough and guard against misses. All quotes here are
taken directly from the document text, so they are always verifiable. Patterns cover Russian and
English documents; explanations are localised (see i18n.py).
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

from .document import Document
from .i18n import t
from .models import Finding, Segment
from .segmenter import _TABLE_SEP_RE, _strip_markup, doc_ids

# (regular expression, i18n key of the explanation)
VAGUE_PATTERNS = [
    (r"\bи\s+т\.\s?д\.", "rule.etc"),
    (r"\bи\s+т\.\s?п\.", "rule.etc"),
    (r"\betc\.?(?=\s|$|[),;])", "rule.etc"),
    (r"\bи\s+(?:другие|прочие|тому\s+подобное)\b", "rule.open_list"),
    (r"\b(?:and\s+so\s+on|and\s+the\s+like|among\s+others)\b", "rule.open_list"),
    (r"\bпри\s+необходимости\b", "rule.if_needed"),
    (r"\bпо\s+мере\s+необходимости\b", "rule.if_needed"),
    (r"\b(?:if\s+(?:necessary|needed|required)|as\s+(?:needed|appropriate|required))\b", "rule.if_needed"),
    (r"\bпри\s+желании\b", "rule.if_needed"),
    (r"\bпо\s+возможности\b", "rule.if_possible"),
    (r"\b(?:where|if|as\s+far\s+as)\s+possible\b", "rule.if_possible"),
    (r"\bкак\s+правило\b", "rule.as_rule"),
    (r"\b(?:as\s+a\s+rule|normally|usually|typically)\b", "rule.as_rule"),
    (r"\b(?:быстр\w*|оперативн\w*|своевременн\w*)\b", "rule.subjective"),
    (r"\b(?:удобн\w*|интуитивн\w*|user-friendly)\b", "rule.subjective"),
    (r"\b(?:эффективн\w*|надёжн\w*|надежн\w*|адекватн\w*|достаточн\w*)\b", "rule.subjective"),
    (r"\b(?:fast|quick(?:ly)?|timely|intuitive|easy\s+to\s+use|efficient(?:ly)?|robust|adequate|sufficient)\b",
     "rule.subjective"),
    (r"\b(?:примерно|приблизительно|порядка)\b", "rule.approx"),
    (r"\b(?:approximately|about|roughly|around)\s+\d", "rule.approx"),
    (r"\b(?:максимально\s+возможн\w*|минимально\s+возможн\w*)\b", "rule.limit"),
    (r"\b(?:as\s+(?:much|many|fast|soon|little)\s+as\s+possible)\b", "rule.limit"),
    (r"\bв\s+разумн\w+\s+срок\w*", "rule.deadline"),
    (r"\b(?:in\s+a\s+)?reasonable\s+time\b", "rule.deadline"),
]

PLACEHOLDER_PATTERNS = [
    (r"не\s+заполнен\w*", "rule.not_filled"),
    (r"\bnot\s+(?:filled|specified|defined)(?:\s+in)?\b", "rule.not_filled"),
    (r"заполня(?:ют|ется|ются)\s+\w+", "rule.later"),
    (r"\bto\s+be\s+(?:defined|determined|filled|added)\b", "rule.later"),
    (r"(?:\bTBD\b|\bTODO\b|\bXXX\b|\?\?\?)", "rule.placeholder"),
    (r"\b(?:Да\s*/\s*Нет|Yes\s*/\s*No)\b", None),  # handled separately (counted)
]


def _segment_for_line(segs: list[Segment], line: int) -> Optional[Segment]:
    for s in segs:
        if s.line_start <= line <= s.line_end:
            return s
    return None


def _sentence(key: str) -> str:
    text = t(key)
    return text[0].upper() + text[1:] + ("" if text.endswith(".") else ".")


def rule_findings(doc: Document, segs: list[Segment]) -> list[Finding]:
    out: list[Finding] = []
    in_fence = False
    template_cells = 0
    first_template_line = None
    placeholder_hits: list[tuple[int, str, str]] = []

    for i, line in enumerate(doc.lines, 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        for pattern, key in VAGUE_PATTERNS:
            for m in re.finditer(pattern, line, flags=re.IGNORECASE):
                seg = _segment_for_line(segs, i)
                out.append(Finding(
                    scope="req" if seg else "set", criterion="AMBIGUITY", severity="minor",
                    quote=m.group(0), explanation=_sentence(key), suggestion=t("rule.vague_suggest"),
                    req_id=seg.rid if seg else None, lines=(i, i), source="rule"))

        for pattern, key in PLACEHOLDER_PATTERNS:
            for m in re.finditer(pattern, line, flags=re.IGNORECASE):
                if key is None:
                    template_cells += 1
                    first_template_line = first_template_line or i
                else:
                    placeholder_hits.append((i, m.group(0), key))

    for i, text, key in placeholder_hits:
        seg = _segment_for_line(segs, i)
        out.append(Finding(
            scope="req" if seg else "set", criterion="INCOMPLETE", severity="major",
            quote=text, explanation=_sentence(key), suggestion=t("rule.fill_suggest"),
            req_id=seg.rid if seg else None, lines=(i, i), source="rule"))

    if template_cells:
        first = doc.lines[first_template_line - 1]
        m = re.search(r"(?i)(Да\s*/\s*Нет|Yes\s*/\s*No)", first)
        out.append(Finding(
            scope="set", criterion="INCOMPLETE", severity="major", quote=m.group(1) if m else "Да / Нет",
            explanation=t("rule.yesno", n=template_cells), suggestion=t("rule.yesno_suggest"),
            lines=(first_template_line, first_template_line), source="rule"))

    out.extend(_id_checks(doc))
    out.extend(_http_method_checks(doc, segs))
    out.extend(_empty_field_checks(doc, segs))
    out.extend(_money_unit_checks(doc, segs))
    out.extend(_status_code_checks(doc))
    out.extend(_time_bound_checks(doc, segs))
    return out


def _id_checks(doc: Document) -> list[Finding]:
    out: list[Finding] = []
    seen: dict[str, int] = {}
    groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for did, line in doc_ids(doc):
        key = did.lower()
        if key in seen:
            out.append(Finding(
                scope="set", criterion="TRACEABILITY", severity="major", quote=did,
                explanation=t("rule.dup_id", id=did, a=seen[key], b=line),
                suggestion=t("rule.dup_id_suggest"), lines=(line, line), source="rule"))
        else:
            seen[key] = line
        prefix, _, num = did.rpartition("-")
        if num.isdigit():
            groups[prefix.lower()].append((int(num), line))

    for prefix, items in groups.items():
        nums = sorted({n for n, _ in items})
        for a, b in zip(nums, nums[1:]):
            if b - a > 1:
                line_a = next(l for n, l in items if n == a)
                label = next(d for d, l in doc_ids(doc) if l == line_a)
                missing = ", ".join(f"{label.rpartition('-')[0]}-{k}" for k in range(a + 1, b))
                out.append(Finding(
                    scope="set", criterion="TRACEABILITY", severity="minor", quote=label,
                    explanation=t("rule.gap_id", missing=missing), suggestion=t("rule.gap_id_suggest"),
                    lines=(line_a, line_a), source="rule"))
    return out


# --------------------------------------------------------------------------- API: method vs action
_METHOD_DECL_RE = re.compile(
    r"(?i)(?:rest\s*type|http[\s-]*(?:method|метод)|метод\s+(?:http|запроса)|\bmethod\b)\W{0,12}\bGET\b")
_MUTATING_PATH_RE = re.compile(
    r"(?i)/[\w/-]*?(save|create|update|delete|remove|set|add|insert|edit|change|write|post)[A-Z_\w]*")
_MUTATING_WORD_RE = re.compile(
    r"(?i)\b(сохранени\w*|сохраня\w*|создани\w*|изменени\w*|удалени\w*|обновлени\w*|запис\w+|"
    r"sav(?:e|es|ing)|creat(?:e|es|ion)|updat(?:e|es|ing)|delet(?:e|es|ion))\b")


def _http_method_checks(doc: Document, segs: list[Segment]) -> list[Finding]:
    """GET is declared for an operation that changes state (judging by the URL or description nearby).

    By RFC 9110 GET is a safe method: it must not change data on the server (caches, proxies and
    browser retries lead to unpredictable changes).
    """
    out: list[Finding] = []
    for i, line in enumerate(doc.lines, 1):
        if not _METHOD_DECL_RE.search(line):
            continue
        lo, hi = max(1, i - 12), min(len(doc.lines), i + 12)
        window = doc.lines[lo - 1:hi]
        evidence = None
        for rx in (_MUTATING_PATH_RE, _MUTATING_WORD_RE):  # a URL is stronger evidence than a word
            for j, w in enumerate(window, lo):
                m = rx.search(w) if (j != i or rx is _MUTATING_PATH_RE) else None
                if m:
                    evidence = (j, m.group(0))
                    break
            if evidence:
                break
        if not evidence:
            continue
        seg = _segment_for_line(segs, i)
        out.append(Finding(
            scope="req" if seg else "set", criterion="INCORRECT", severity="major",
            quote=_strip_markup(line),
            explanation=t("rule.get", line=evidence[0], ev=evidence[1]), suggestion=t("rule.get_suggest"),
            req_id=seg.rid if seg else None, lines=(i, i),
            related_quote=evidence[1].lstrip("/"), related_lines=(evidence[0], evidence[0]), source="rule"))
    return out


# --------------------------------------------------------------------------- unfilled fields
_DASH_VALUE_RE = re.compile(r"([A-Za-zА-Яа-яЁё][\w .-]{1,30}):\s*[—–-]\s*(?=\||$)")
_EMPTY = ("", "—", "–", "-")


def _table_rows(doc: Document):
    """Markdown table rows: (line number, cells, header row or None)."""
    header = None
    for i, line in enumerate(doc.lines, 1):
        st = line.strip()
        if not st.startswith("|"):
            header = None
            continue
        if _TABLE_SEP_RE.match(st):
            continue
        cells = [c.strip() for c in st.strip("|").split("|")]
        if i < len(doc.lines) and _TABLE_SEP_RE.match(doc.lines[i].strip()):
            header = (i, cells)
            continue
        yield i, cells, header


def _empty_field_checks(doc: Document, segs: list[Segment]) -> list[Finding]:
    out: list[Finding] = []
    for i, cells, header in _table_rows(doc):
        values = [c.replace("*", "").strip() for c in cells]
        if header and values and all(v in _EMPTY for v in values):
            hdr_line, hdr_cells = header
            names = [c.replace("*", "") for c in hdr_cells if c]
            out.append(Finding(
                scope="set", criterion="INCOMPLETE", severity="major", quote=" ".join(names),
                explanation=t("rule.empty_table", hdr=" / ".join(names), line=i),
                suggestion=t("rule.empty_table_suggest"), lines=(hdr_line, i), source="rule"))
            continue
        if len(values) == 2 and values[0] and values[1] in _EMPTY[1:]:
            seg = _segment_for_line(segs, i)
            out.append(Finding(
                scope="req" if seg else "set", criterion="INCOMPLETE", severity="minor",
                quote=values[0], explanation=t("rule.dash", key=values[0]), suggestion=t("rule.dash_suggest"),
                req_id=seg.rid if seg else None, lines=(i, i), source="rule"))
            continue
        for c in cells:
            for m in _DASH_VALUE_RE.finditer(c + "|"):
                key = m.group(1).strip()
                seg = _segment_for_line(segs, i)
                out.append(Finding(
                    scope="req" if seg else "set", criterion="INCOMPLETE", severity="minor",
                    quote=m.group(0).strip(), explanation=t("rule.dash", key=key),
                    suggestion=t("rule.dash_suggest"),
                    req_id=seg.rid if seg else None, lines=(i, i), source="rule"))
    return out


# --------------------------------------------------------------------------- money units
# (minor unit pattern, major unit pattern, currency label)
_MONEY_UNITS = [
    (r"тиын\w*|tiyn\w*", r"тенге|₸|\bKZT\b", "KZT"),
    (r"копе\w+|kopek\w*|kopeck\w*", r"рубл\w*|₽|\bRUB\b", "RUB"),
    (r"\bcents?\b|центов|цент\w*", r"доллар\w*|\$|\bUSD\b", "USD"),
]
_DATA_HINT = re.compile(r"(?i)хран\w*|данн\w+|\bstore[sd]?\b|\bdata\b|\bDB\b|field|поле|columns?")


def _money_unit_checks(doc: Document, segs: list[Segment]) -> list[Finding]:
    """One amount stored in minor units (tiyn) and a related amount in major units (tenge) in the same
    data requirement: comparisons such as "expenses >= threshold" need an explicit conversion rule."""
    out: list[Finding] = []
    for i, line in enumerate(doc.lines, 1):
        if not _DATA_HINT.search(line):
            continue
        for minor, major, cur in _MONEY_UNITS:
            m1 = re.search(rf"(?i){minor}", line)
            m2 = re.search(rf"(?i){major}", line)
            if m1 and m2:
                seg = _segment_for_line(segs, i)
                out.append(Finding(
                    scope="req" if seg else "set", criterion="INCORRECT", severity="major",
                    quote=_strip_markup(line)[:250],
                    explanation=t("rule.units", minor=m1.group(0), major=m2.group(0), cur=cur),
                    suggestion=t("rule.units_suggest"), req_id=seg.rid if seg else None,
                    lines=(i, i), source="rule"))
                break
    return out


# --------------------------------------------------------------------------- HTTP status codes
_STATUS_DECL_RE = re.compile(r"^\s*(?:#{2,6}\s*|\*\*)\s*([1-5]\d\d)\b")
_STATUS_MENTION_RE = re.compile(r"(?<![\d.,:/-])([1-5]\d\d)(?![\d%]|[.,:]\d|\s\d{3}\b)")
_STATUS_CONTEXT_RE = re.compile(
    r"(?i)код\w*|статус\w*|status|response|ответ\w*|результат\w*|возвраща\w*|return\w*|успешн\w*|неуспешн\w*")
_ERROR_BODY_RE = re.compile(r'(?i)"(?:result|status)"\s*:\s*"(?:error|fail\w*)"')


def _status_code_checks(doc: Document) -> list[Finding]:
    """API spec consistency: a status code used in the text but not described among the statuses;
    an error body given as an example of a success (2xx) status."""
    declared: dict[str, int] = {}
    for i, line in enumerate(doc.lines, 1):
        m = _STATUS_DECL_RE.match(line)
        if m:
            declared.setdefault(m.group(1), i)
    out: list[Finding] = []
    if len(declared) < 2:  # not an API spec with a status section
        return out

    reported: set[str] = set()
    in_fence = False
    for i, line in enumerate(doc.lines, 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not _STATUS_CONTEXT_RE.search(line):
            continue
        for m in _STATUS_MENTION_RE.finditer(line):
            code = m.group(1)
            if code in declared or code in reported:
                continue
            reported.add(code)
            out.append(Finding(
                scope="set", criterion="INCOMPLETE", severity="major", quote=_strip_markup(line)[:250],
                explanation=t("rule.status_undeclared", code=code, line=i,
                              declared=", ".join(sorted(declared))),
                suggestion=t("rule.status_undeclared_suggest", code=code), lines=(i, i), source="rule"))

    section, section_line, in_fence = None, 0, False
    for i, line in enumerate(doc.lines, 1):
        st = line.strip()
        if st.startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            m = re.match(r"^#{2,6}\s*([1-5]\d\d)\b", st)
            if m:
                section, section_line = m.group(1), i
            elif st.startswith("#"):
                section = None
            elif section and re.search(r"(?i)возвраща\w*|return\w*|responds?\b|отда\w*", st):
                other = [c for c in _STATUS_MENTION_RE.findall(st) if c != section]
                if other:
                    out.append(Finding(
                        scope="set", criterion="CONTRADICTION", severity="major", quote=_strip_markup(st)[:250],
                        explanation=t("rule.status_other", code=section, other=", ".join(other), line=section_line),
                        suggestion=t("rule.status_other_suggest"), lines=(i, i),
                        related_quote=_strip_markup(doc.lines[section_line - 1]).lstrip("#").strip(),
                        related_lines=(section_line, section_line), source="rule"))
            continue
        if section and section.startswith("2") and _ERROR_BODY_RE.search(line):
            out.append(Finding(
                scope="set", criterion="CONTRADICTION", severity="major", quote=line.strip()[:250],
                explanation=t("rule.status_error_body", code=section, line=section_line),
                suggestion=t("rule.status_error_body_suggest"), lines=(i, i),
                related_quote=_strip_markup(doc.lines[section_line - 1]).lstrip("#").strip(),
                related_lines=(section_line, section_line), source="rule"))
    return out


# --------------------------------------------------------------------------- performance bounds
_TIME_BOUND_RE = re.compile(
    r"(?i)(?:в\s+течени[еи]|не\s+(?:более|позднее|дольше)|за|within|in\s+(?:less\s+than|under)|"
    r"no\s+(?:more|later)\s+than)\s+(?:\d+[\s,.]*)?(?:мс|миллисекунд\w*|секунд\w*|сек\.?|минут\w*|"
    r"ms|milliseconds?|seconds?|sec|minutes?|min)\b")
_STATISTIC_RE = re.compile(r"(?i)%|перцентил\w*|процентил\w*|percentile|\bp9\d\b|\bp50\b|доля|share of|"
                           r"среднее|average|median|медиан\w*")


def _time_bound_checks(doc: Document, segs: list[Segment]) -> list[Finding]:
    """A response/processing time bound without a statistic (e.g. p95), load or measurement point cannot be
    verified unambiguously (29148 5.2.5 verifiable)."""
    out: list[Finding] = []
    in_fence = False
    for i, line in enumerate(doc.lines, 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or line.lstrip().startswith("|"):
            continue
        m = _TIME_BOUND_RE.search(line)
        if not m or _STATISTIC_RE.search(line):
            continue
        seg = _segment_for_line(segs, i)
        out.append(Finding(
            scope="req" if seg else "set", criterion="UNVERIFIABLE", severity="major", quote=m.group(0),
            explanation=t("rule.time_bound", q=m.group(0)), suggestion=t("rule.time_bound_suggest"),
            req_id=seg.rid if seg else None, lines=(i, i), source="rule"))
    return out
