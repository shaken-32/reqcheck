"""Model-based review: each requirement, the whole set, and a self-check of findings.

Protection against hallucinations:
  * a finding is accepted only if its quote is really found in the document (Document.locate);
    a quote aligned by fuzzy matching is replaced with the verbatim document text;
  * critical and major model findings go through an independent self-check (verify_findings):
    false positives are rejected, overstated severity is lowered. Everything rejected is listed in
    the report appendix.

Degradation instead of failure: if the quota / call budget runs out mid-run, the remaining
requirements are marked "not checked" and the report is still produced (verdict "review incomplete").
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from . import i18n
from .criteria import SEVERITY_ORDER, sev_label
from .document import Document
from .llm import LLMConfigError, LLMError, LLMQuotaError, LLMResponseError
from .models import Finding, Segment, parse_reviews, parse_set_findings, parse_verify
from .prompts import req_system, review_prompt, set_prompt, set_system, verify_prompt, verify_system
from .schemas import REVIEW_SCHEMA, SET_SCHEMA, VERIFY_SCHEMA

log = logging.getLogger("reqcheck.review")

MAX_CONSECUTIVE_FAILURES = 3
CONTEXT_WINDOW_LINES = 30
VERIFY_CHUNK = 30
DISPUTABLE = {"CONTRADICTION", "UNVERIFIABLE"}


class ReviewOutcome:
    def __init__(self):
        self.findings: list[Finding] = []
        self.unchecked: dict[str, str] = {}      # rid -> reason
        self.dropped: list[dict] = []            # findings whose quote could not be verified
        self.errors: list[str] = []
        self.aborted: Optional[str] = None       # why model calls were stopped


# ---------------------------------------------------------------------- context
def context_for(doc: Document, segs: list[Segment], budget: int) -> tuple[str, bool]:
    """The whole document if it fits the budget; otherwise outline + windows around requirements."""
    if len(doc.text) <= budget:
        return doc.text, False
    keep: set[int] = set()
    for s in segs:
        keep.update(range(max(1, s.line_start - CONTEXT_WINDOW_LINES),
                          min(len(doc.lines), s.line_end + CONTEXT_WINDOW_LINES) + 1))
    out = ["Document outline:"] + [t for _, t in doc.outline()] + ["", "Document fragments:"]
    prev = 0
    for i in sorted(keep):
        if i != prev + 1:
            out.append("[...]")
        out.append(doc.lines[i - 1])
        prev = i
    text = "\n".join(out)
    if len(text) > budget:  # windows too large - truncate
        text = text[:budget] + "\n[...]"
    return text, True


def _make_finding(doc: Document, f: dict, scope: str, seg: Optional[Segment],
                  known_rids: set[str], outcome: ReviewOutcome) -> Optional[Finding]:
    near = (seg.line_start, seg.line_end) if seg else None
    m = doc.locate(f["quote"], near=near)
    if m is None:
        outcome.dropped.append({"scope": scope, "req_id": seg.rid if seg else None,
                                "criterion": f["criterion"], "quote": f["quote"],
                                "reason": i18n.t("rv.quote_missing")})
        return None
    quote = f["quote"] if m.method == "exact" else m.exact
    related, related_lines = f.get("related_quote"), None
    if related:
        rm = doc.locate(related)
        if rm is None:
            related = None  # the second location was not confirmed - keep the finding without it
        else:
            related_lines = rm.lines
            related = related if rm.method == "exact" else rm.exact
    req_ids = [r for r in f.get("req_ids", []) if r in known_rids]
    return Finding(scope=scope, criterion=f["criterion"], severity=f["severity"], quote=quote,
                   explanation=f["explanation"], suggestion=f["suggestion"],
                   req_id=seg.rid if seg else None, req_ids=req_ids,
                   related_quote=related, lines=m.lines, related_lines=related_lines, source="llm",
                   quote_match=m.method)


# ---------------------------------------------------------------------- each requirement
def review_requirements(doc: Document, segs: list[Segment], llm, batch_size: int,
                        progress: Optional[Callable[[int, int], None]] = None,
                        context_chars: int = 120_000) -> ReviewOutcome:
    """Reviews each requirement. Requirements go in batches; the document (or its windows) is the context."""
    outcome = ReviewOutcome()
    known = {s.rid for s in segs}
    batches = [segs[i:i + batch_size] for i in range(0, len(segs), batch_size)]
    failures = 0

    def mark_failed(batch: list[Segment], reason: str, count_failure: bool = True) -> None:
        nonlocal failures
        for s in batch:
            outcome.unchecked[s.rid] = reason
        outcome.errors.append(f"{batch[0].rid}-{batch[-1].rid}: {reason}")
        if count_failure:
            failures += 1
            if failures >= MAX_CONSECUTIVE_FAILURES and not outcome.aborted:
                outcome.aborted = i18n.t("rv.consecutive", reason=reason)

    def run_batch(batch: list[Segment], allow_retry_missing: bool = True) -> None:
        nonlocal failures
        if outcome.aborted:
            mark_failed(batch, i18n.t("rv.stopped", reason=outcome.aborted), count_failure=False)
            return
        payload = [{"req_id": s.rid, "doc_id": s.doc_id, "kind": s.kind, "quote": s.quote} for s in batch]
        ctx, excerpt = context_for(doc, batch, context_chars)
        try:
            data = llm.generate_json(req_system(i18n.current()), review_prompt(ctx, payload, excerpt=excerpt),
                                     max_output_tokens=16384, label=f"review {batch[0].rid}-{batch[-1].rid}",
                                     schema=REVIEW_SCHEMA)
        except LLMConfigError:
            raise
        except LLMQuotaError as exc:
            outcome.aborted = str(exc)
            mark_failed(batch, i18n.t("rv.stopped", reason=exc), count_failure=False)
            return
        except LLMResponseError as exc:
            if len(batch) > 1:  # answer truncated or broken - split the batch in half
                mid = len(batch) // 2
                run_batch(batch[:mid])
                run_batch(batch[mid:])
                return
            mark_failed(batch, str(exc))
            return
        except LLMError as exc:
            mark_failed(batch, str(exc))
            return

        failures = 0
        parsed = parse_reviews(data)
        for s in batch:
            for f in parsed.get(s.rid, []):
                made = _make_finding(doc, f, "req", s, known, outcome)
                if made:
                    outcome.findings.append(made)
        missing = [s for s in batch if s.rid not in parsed]
        if missing:
            if allow_retry_missing:
                run_batch(missing, allow_retry_missing=False)
            else:
                mark_failed(missing, i18n.t("rv.missing"))

    for done, batch in enumerate(batches, 1):
        run_batch(batch)
        if progress:
            progress(done, len(batches))
    return outcome


# ---------------------------------------------------------------------- whole set
def review_set(doc: Document, segs: list[Segment], llm, context_chars: int = 120_000) -> ReviewOutcome:
    """Review of the requirement set as a whole. On model failure the outcome holds errors."""
    outcome = ReviewOutcome()
    known = {s.rid for s in segs}
    excerpt = len(doc.text) > context_chars
    if excerpt:
        listing = [{"req_id": s.rid, "doc_id": s.doc_id, "kind": s.kind, "quote": s.quote[:400]} for s in segs]
        ctx = "Document outline:\n" + "\n".join(t for _, t in doc.outline())
    else:
        listing = [{"req_id": s.rid, "doc_id": s.doc_id, "kind": s.kind, "summary": s.summary} for s in segs]
        ctx = doc.text
    try:
        data = llm.generate_json(set_system(i18n.current()), set_prompt(ctx, listing, excerpt=excerpt),
                                 max_output_tokens=24576, label="set", schema=SET_SCHEMA)
    except LLMConfigError:
        raise
    except LLMQuotaError as exc:
        outcome.aborted = str(exc)
        outcome.errors.append(str(exc))
        return outcome
    except LLMError as exc:
        outcome.errors.append(str(exc))
        return outcome
    for f in parse_set_findings(data):
        made = _make_finding(doc, f, "set", None, known, outcome)
        if made:
            outcome.findings.append(made)
    return outcome


# ---------------------------------------------------------------------- self-check
class VerifyOutcome:
    def __init__(self):
        self.checked = 0
        self.confirmed = 0
        self.downgraded = 0
        self.rejected: list[dict] = []
        self.disputed = 0
        self.errors: list[str] = []
        self.skipped = False


def verify_findings(doc: Document, segs: list[Segment], findings: list[Finding], llm,
                    context_chars: int = 120_000) -> tuple[list[Finding], VerifyOutcome]:
    """Independent check of critical and major model findings (a "second opinion").

    The critic's decision is applied conservatively: severity can only be lowered, and rejected
    findings are not silently deleted but moved to the report appendix with the reason.
    If the call fails, all findings are kept as they are.
    """
    vo = VerifyOutcome()
    seg_by_rid = {s.rid: s for s in segs}
    targets = [f for f in findings if f.source == "llm" and f.severity in ("critical", "major")]
    if not targets:
        return findings, vo
    rejected_ids: set[int] = set()
    ctx, excerpt = context_for(doc, [seg_by_rid[f.req_id] for f in targets if f.req_id in seg_by_rid]
                               or segs, context_chars)
    for start in range(0, len(targets), VERIFY_CHUNK):
        chunk = targets[start:start + VERIFY_CHUNK]
        items, by_vid = [], {}
        for n, f in enumerate(chunk, start + 1):
            vid = f"V-{n}"
            by_vid[vid] = f
            seg = seg_by_rid.get(f.req_id) if f.req_id else None
            items.append({"id": vid, "scope": "requirement" if f.scope == "req" else "set",
                          "requirement": seg.quote if seg else None, "criterion": f.criterion,
                          "severity": f.severity, "quote": f.quote, "related_quote": f.related_quote,
                          "explanation": f.explanation})
        try:
            data = llm.generate_json(verify_system(i18n.current()), verify_prompt(ctx, items, excerpt=excerpt),
                                     max_output_tokens=12288, label=f"verify {start // VERIFY_CHUNK + 1}",
                                     schema=VERIFY_SCHEMA)
        except LLMConfigError:
            raise
        except LLMError as exc:  # including quota: the self-check is optional, findings are kept
            vo.errors.append(str(exc))
            if isinstance(exc, LLMQuotaError):
                break
            continue
        decisions = parse_verify(data)
        for vid, f in by_vid.items():
            d = decisions.get(vid)
            if not d:
                continue
            vo.checked += 1
            if d["verdict"] == "reject" and f.criterion in DISPUTABLE and (f.scope == "req" or f.related_lines):
                # Two independent passes disagree on a defect whose quotes are confirmed in the document:
                # keep it for the human reviewer instead of silently dropping it.
                f.verification, f.verification_note = "disputed", i18n.t("rv.disputed", reason=d["reason"])
                f.severity = "major" if f.severity == "critical" else f.severity
                vo.disputed += 1
            elif d["verdict"] == "reject":
                rejected_ids.add(id(f))
                vo.rejected.append({"scope": f.scope, "req_id": f.req_id, "criterion": f.criterion,
                                    "severity": f.severity, "quote": f.quote, "reason": d["reason"],
                                    "lines": list(f.lines) if f.lines else None})
            elif (d["verdict"] == "downgrade" and d["severity"]
                  and SEVERITY_ORDER[d["severity"]] > SEVERITY_ORDER[f.severity]):
                f.verification, f.verification_note = "downgraded", i18n.t(
                    "rv.downgraded", sev=sev_label(f.severity), reason=d["reason"])
                f.severity = d["severity"]
                vo.downgraded += 1
            else:
                f.verification = "confirmed"
                vo.confirmed += 1
    kept = [f for f in findings if id(f) not in rejected_ids]
    return kept, vo
