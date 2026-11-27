"""Agent data structures and parsing of model answers.

LLM answers cannot be trusted, so parsing is lenient: one bad element does not break the whole
answer, unknown criterion codes become OTHER, and so on. Russian severity words are accepted too.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .criteria import CRITERIA, KINDS


@dataclass
class Segment:
    rid: str                      # report ID: R-001
    doc_id: Optional[str]         # ID in the document: F-1 (or None)
    kind: str
    summary: str
    quote: str
    line_start: int
    line_end: int
    origin: str = "llm"           # llm | llm+fix | rule | coverage

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Finding:
    scope: str                    # req | set
    criterion: str
    severity: str
    quote: str
    explanation: str
    suggestion: str
    req_id: Optional[str] = None
    req_ids: list[str] = field(default_factory=list)
    related_quote: Optional[str] = None
    lines: Optional[tuple[int, int]] = None
    related_lines: Optional[tuple[int, int]] = None
    source: str = "llm"           # llm | rule
    fid: str = ""
    quote_match: str = "exact"    # exact | parts | anchor (quote aligned to document text)
    verification: str = ""        # "" | confirmed | downgraded (self-check outcome)
    verification_note: str = ""
    policy_note: str = ""         # why the severity was raised by the brief's severity policy

    def to_dict(self) -> dict:
        d = asdict(self)
        d["lines"] = list(self.lines) if self.lines else None
        d["related_lines"] = list(self.related_lines) if self.related_lines else None
        return d


# ----------------------------------------------------------------------- parsing
def clean_str(value: Any, limit: int = 1500) -> str:
    if value is None:
        return ""
    s = " ".join(str(value).split())
    return s[:limit]


def clean_quote(value: Any, limit: int = 500) -> str:
    s = clean_str(value, limit)
    s = s.strip(" \t\"'«»“”„")
    for dots in ("...", "…"):
        if s.startswith(dots):
            s = s[len(dots):].strip()
        if s.endswith(dots):
            s = s[:-len(dots)].strip()
    return s


def norm_criterion(value: Any) -> str:
    c = str(value or "").strip().upper().replace(" ", "_").replace("-", "_")
    return c if c in CRITERIA else "OTHER"


def norm_severity(value: Any) -> str:
    s = str(value or "").strip().lower()
    if s.startswith(("crit", "крит", "блок", "high", "высок")):
        return "critical"
    if s.startswith(("min", "low", "незнач", "низк")):
        return "minor"
    return "major"


def norm_kind(value: Any) -> str:
    k = str(value or "").strip().lower()
    return k if k in KINDS else "other"


def as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def parse_segments(data: dict) -> list[dict]:
    out = []
    for item in as_list(data.get("requirements")):
        if not isinstance(item, dict):
            continue
        quote = clean_quote(item.get("quote"), 600)
        if not quote:
            continue
        doc_id = clean_str(item.get("doc_id"), 40) or None
        if doc_id and doc_id.lower() in {"null", "none", "-", "—", "нет"}:
            doc_id = None
        out.append({
            "doc_id": doc_id,
            "kind": norm_kind(item.get("kind")),
            "summary": clean_str(item.get("summary"), 200),
            "quote": quote,
        })
    return out


def parse_finding(item: Any) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    quote = clean_quote(item.get("quote"))
    if not quote:
        return None
    return {
        "criterion": norm_criterion(item.get("criterion")),
        "severity": norm_severity(item.get("severity")),
        "quote": quote,
        "related_quote": clean_quote(item.get("related_quote")) or None,
        "explanation": clean_str(item.get("explanation"), 1200),
        "suggestion": clean_str(item.get("suggestion"), 800),
        "req_ids": [clean_str(x, 20) for x in as_list(item.get("req_ids"))][:12],
    }


def parse_reviews(data: dict) -> dict[str, list[dict]]:
    """{req_id: [finding, ...]} - only for the req_ids the model returned."""
    out: dict[str, list[dict]] = {}
    for item in as_list(data.get("reviews")):
        if not isinstance(item, dict):
            continue
        rid = clean_str(item.get("req_id"), 20)
        if not rid:
            continue
        findings = [f for f in (parse_finding(x) for x in as_list(item.get("findings"))) if f]
        out.setdefault(rid, []).extend(findings)
    return out


def parse_set_findings(data: dict) -> list[dict]:
    return [f for f in (parse_finding(x) for x in as_list(data.get("findings"))) if f]


VERDICTS = {"confirm", "downgrade", "reject"}


def parse_verify(data: dict) -> dict[str, dict]:
    """{id: {"verdict", "severity", "reason"}} from the self-check answer."""
    out: dict[str, dict] = {}
    for item in as_list(data.get("decisions")):
        if not isinstance(item, dict):
            continue
        vid = clean_str(item.get("id"), 20)
        verdict = str(item.get("verdict") or "").strip().lower()
        if not vid or verdict not in VERDICTS:
            continue
        sev = item.get("severity")
        out[vid] = {"verdict": verdict, "severity": norm_severity(sev) if sev else None,
                    "reason": clean_str(item.get("reason"), 600)}
    return out
