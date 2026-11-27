"""End-to-end agent run: requirements file -> report.

    run("docs/requirements.md") -> RunOutput(markdown, result, status)

No Django dependency: the same code is called by the CLI and the web server.
"""
from __future__ import annotations

import os
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import __version__, i18n
from .config import ROOT, Settings, load_settings
from .criteria import (CRITERIA, CRITICAL_PRIORITY, KINDS, SEVERITIES, SEVERITY_ORDER, crit_name,
                       kind_label, sev_label)
from .document import Document, load_document, skeleton
from .i18n import t
from .llm import GeminiClient
from .models import Finding, Segment
from .report import lines_label, render_markdown
from .reviewer import ReviewOutcome, VerifyOutcome, review_requirements, review_set, verify_findings
from .rules import rule_findings
from .segmenter import segment, uncovered_lines

ProgressFn = Callable[[str, str, float], None]  # (stage, message, fraction 0..1)


@dataclass
class RunOutput:
    markdown: str
    result: dict
    status: str = "ok"   # ok | partial (some checks were not performed - the report says so)


def agent_version() -> str:
    """Git tag or commit (required in the run passport). AGENT_VERSION in the environment wins."""
    forced = os.getenv("AGENT_VERSION", "").strip()
    if forced:
        return f"{forced} (v{__version__})"
    try:
        out = subprocess.run(["git", "describe", "--tags", "--always", "--dirty"], cwd=str(ROOT),
                             capture_output=True, text=True, timeout=5)
        v = out.stdout.strip()
        if out.returncode == 0 and v:
            return f"{v} (v{__version__})"
    except (OSError, subprocess.SubprocessError):
        pass
    return f"v{__version__} (git unavailable)"


def _overlap(a: str, b: str) -> bool:
    sa, sb = skeleton(a), skeleton(b)
    return bool(sa) and bool(sb) and (sa in sb or sb in sa)


def _lines_overlap(a, b) -> bool:
    return bool(a and b) and a[0] <= b[1] and b[0] <= a[1]


# Criteria that describe the same kind of defect from different angles (rule vs model naming).
_FAMILY = {"CONTRADICTION": "conflict", "INCORRECT": "conflict", "TERMINOLOGY": "conflict",
           "INCOMPLETE": "missing", "GAP": "missing",
           "AMBIGUITY": "vague", "UNVERIFIABLE": "vague"}


def _same_family(a: str, b: str) -> bool:
    return a == b or (_FAMILY.get(a) is not None and _FAMILY.get(a) == _FAMILY.get(b))


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """Removes duplicates: same criterion + same quote; a rule finding that matches a model finding of the
    same criterion family on the same lines is dropped (the model usually explains in more detail)."""
    out: list[Finding] = []
    for f in sorted(findings, key=lambda x: x.source == "rule"):  # model findings first
        dup = False
        for g in out:
            same_place = (g.criterion == f.criterion and g.scope == f.scope and g.req_id == f.req_id
                          and _overlap(g.quote, f.quote))
            rule_vs_llm = (f.source == "rule" and g.source == "llm" and _same_family(g.criterion, f.criterion)
                           and _lines_overlap(g.lines, f.lines))
            if same_place or rule_vs_llm:
                dup = True
                break
        if not dup:
            out.append(f)
    return out


def _where(f: Finding, seg_by_rid: dict[str, Segment]) -> str:
    rids = [f.req_id] if f.req_id else list(f.req_ids)
    labels = []
    for rid in rids:
        s = seg_by_rid.get(rid)
        labels.append(f"{rid} ({s.doc_id})" if s and s.doc_id else rid)
    if labels:
        return ", ".join(labels)
    return lines_label(f.lines) if f.lines else t("loc.document")


def _verdict(findings: list[dict], unchecked: dict, set_failed: Optional[str]) -> dict:
    crit = [f for f in findings if f["severity"] == "critical"]
    major = [f for f in findings if f["severity"] == "major"]
    incomplete = bool(unchecked) or bool(set_failed)
    if crit:
        code, answer, text = "no", t("v.no"), t("v.no_text", n=len(crit))
    elif incomplete:
        code, answer, text = "incomplete", t("v.incomplete"), t("v.incomplete_text")
    elif major:
        code, answer, text = "conditional", t("v.conditional"), t("v.conditional_text", n=len(major))
    else:
        code, answer, text = "yes", t("v.yes"), t("v.yes_text")
    if crit and incomplete:
        text += t("v.also_incomplete")

    def prio(f):
        return (CRITICAL_PRIORITY.index(f["criterion"]) if f["criterion"] in CRITICAL_PRIORITY else 99,
                f["lines"][0] if f.get("lines") else 0)
    pool = sorted(crit, key=prio) + sorted(major, key=prio)
    priority = []
    for f in pool[:7]:
        fix = f.get("suggestion") or f.get("explanation") or ""
        priority.append(f"[{f['fid']}, {sev_label(f['severity'])}] {f['where']}: {fix}")
    return {"code": code, "answer": answer, "text": text, "priority": priority}


SET_PROPERTIES = [
    ("sp.complete", "29148 5.2.6; IEEE 830 4.3.3", ["GAP", "INCOMPLETE"]),
    ("sp.consistent", "29148 5.2.6; IEEE 830 4.3.4", ["CONTRADICTION", "TERMINOLOGY"]),
    ("sp.feasible", "29148 5.2.6", ["INFEASIBLE"]),
    ("sp.comprehensible", "29148 5.2.6", ["AMBIGUITY", "TERMINOLOGY"]),
    ("sp.validated", "29148 5.2.6; IEEE 830 4.3.6", ["UNVERIFIABLE", "INCORRECT"]),
    ("sp.traceable", "IEEE 830 4.3.8", ["TRACEABILITY"]),
]


def _set_properties(fdicts: list[dict], set_failed: Optional[str]) -> list[dict]:
    out = []
    for key, std, codes in SET_PROPERTIES:
        ids = [f["fid"] for f in fdicts if f["scope"] == "set" and f["criterion"] in codes]
        worst = None
        for f in fdicts:
            if f["fid"] in ids and (worst is None or SEVERITY_ORDER[f["severity"]] < SEVERITY_ORDER[worst]):
                worst = f["severity"]
        status = (t("sp.violated", sev=sev_label(worst)) if worst
                  else t("sp.unchecked") if set_failed else t("sp.clean"))
        out.append({"property": t(key), "std": std, "codes": codes, "status": status, "findings": ids})
    return out


def build_result(doc: Document, segs: list[Segment], seg_meta: dict, findings: list[Finding],
                 req_unchecked: dict, set_failed: Optional[str], dropped: list[dict], settings: Settings,
                 llm, started: float, warnings: list[str], verify: Optional[VerifyOutcome] = None,
                 aborted: Optional[str] = None) -> dict:
    seg_by_rid = {s.rid: s for s in segs}
    seg_index = {s.rid: i for i, s in enumerate(segs)}

    findings = _dedupe(findings)
    findings.sort(key=lambda f: (
        0 if f.scope == "req" else 1,
        seg_index.get(f.req_id, 10 ** 6) if f.scope == "req" else 0,
        SEVERITY_ORDER[f.severity],
        f.lines[0] if f.lines else 0))
    for n, f in enumerate(findings, 1):
        f.fid = f"D-{n:03d}"

    fdicts = []
    for f in findings:
        d = f.to_dict()
        d["where"] = _where(f, seg_by_rid)
        d["page"] = doc.page_of(f.lines[0]) if f.lines else None
        fdicts.append(d)
    sdicts = []
    for s in segs:
        d = s.to_dict()
        d["page"] = doc.page_of(s.line_start)
        sdicts.append(d)

    by_sev = Counter(f["severity"] for f in fdicts)
    by_crit = Counter(f["criterion"] for f in fdicts)
    ordered_crit = {c: by_crit[c] for c in CRITERIA if by_crit.get(c)}
    with_defects = {f["req_id"] for f in fdicts if f["scope"] == "req" and f["req_id"]}

    if seg_meta.get("warning"):
        warnings = [seg_meta["warning"]] + warnings
    if seg_meta.get("dropped"):
        warnings.append(t("w.dropped", n=seg_meta["dropped"]))
    if seg_meta.get("added_by_coverage"):
        warnings.append(t("w.coverage", n=seg_meta["added_by_coverage"]))
    if req_unchecked:
        warnings.append(t("w.unchecked", n=len(req_unchecked)))
    if set_failed:
        warnings.append(t("w.set_failed"))
    if aborted:
        warnings.append(t("w.aborted", reason=aborted))
    for sw in getattr(llm, "switches", []) or []:
        warnings.append(t("w.switch_" + sw["kind"], old=sw["old"], new=sw["new"], details=sw["details"]))
    for note in getattr(llm, "model_notes", []) or []:
        warnings.append(t("w.model", note=note))
    if verify and verify.errors:
        warnings.append(t("w.verify", err="; ".join(verify.errors)[:300]))

    verdict = _verdict(fdicts, req_unchecked, set_failed)
    now = datetime.now().astimezone()
    method = {"llm": t("m.llm"), "llm+rule-fallback": t("m.mixed"),
              "rule-fallback": t("m.rule")}.get(seg_meta["method"], seg_meta["method"])
    if seg_meta.get("parts", 1) > 1:
        method += t("m.parts", n=seg_meta["parts"])
    fuzzy = sum(1 for f in fdicts if f.get("quote_match") not in (None, "exact"))
    vstats = None
    if verify is not None:
        vstats = {"enabled": True, "checked": verify.checked, "confirmed": verify.confirmed,
                  "downgraded": verify.downgraded, "rejected": len(verify.rejected),
                  "disputed": verify.disputed,
                  "errors": verify.errors}

    return {
        "passport": {
            "document_title": doc.title, "document_name": doc.name, "document_format": doc.fmt,
            "document_lines": len(doc.lines), "document_sha256": doc.sha256,
            "date": now.strftime("%Y-%m-%d %H:%M:%S %z"),
            "model": getattr(llm, "model", None) or settings.model,
            "model_requested": getattr(llm, "requested_model", None) or settings.model,
            "model_version": getattr(llm, "model_version", None),
            "models_used": list(getattr(llm, "models_used", []) or []),
            "temperature": settings.temperature, "seed": settings.seed,
            "response_schema": bool(getattr(llm, "schema_used", False)),
            "agent_version": agent_version(), "segmentation_method": method,
            "llm_calls": getattr(llm, "calls", 0), "llm_cache_hits": getattr(llm, "cache_hits", 0),
            "llm_retries": getattr(llm, "retries", 0),
            "duration_s": round(time.monotonic() - started, 1),
            "complete": not (req_unchecked or set_failed or aborted),
            "report_lang": i18n.current(),
        },
        "verification": vstats,
        "rejected": verify.rejected if verify else [],
        "quotes_aligned": fuzzy,
        "set_properties": _set_properties(fdicts, set_failed),
        "segments": sdicts,
        "findings": fdicts,
        "unchecked": req_unchecked,
        "set_review_failed": set_failed,
        "unsegmented": uncovered_lines(doc, segs),
        "dropped": {"count": len(dropped), "items": dropped[:30]},
        "summary": {
            "requirements": len(segs),
            "requirements_with_defects": len(with_defects),
            "unchecked": len(req_unchecked),
            "findings_total": len(fdicts),
            "findings_req": sum(1 for f in fdicts if f["scope"] == "req"),
            "findings_set": sum(1 for f in fdicts if f["scope"] == "set"),
            "by_severity": {k: by_sev.get(k, 0) for k in SEVERITIES},
            "by_criterion": ordered_crit,
        },
        "verdict": verdict,
        "warnings": warnings,
        "legend": {
            "criteria": {k: crit_name(k) for k in CRITERIA},
            "severity": {k: sev_label(k) for k in SEVERITIES},
            "kinds": {k: kind_label(k) for k in KINDS},
        },
    }


def run(input_path: str | Path, *, settings: Optional[Settings] = None, llm=None,
        progress: Optional[ProgressFn] = None, input_name: Optional[str] = None) -> RunOutput:
    settings = settings or load_settings()
    with i18n.use(settings.report_lang):
        return _run(input_path, settings, llm, progress, input_name)


def _run(input_path, settings: Settings, llm, progress: Optional[ProgressFn],
         input_name: Optional[str]) -> RunOutput:
    started = time.monotonic()

    def tick(stage: str, message: str, fraction: float) -> None:
        if progress:
            progress(stage, message, max(0.0, min(1.0, fraction)))

    tick("load", "Reading the document", 0.02)
    doc = load_document(input_path, display_name=input_name, max_chars=settings.max_doc_chars)
    if llm is None:
        llm = GeminiClient(settings)  # also checks that the key is set

    tick("segment", "Segmenting the document into requirements", 0.05)
    segs, seg_meta = segment(doc, llm, chunk_chars=settings.segment_chunk_chars)
    if not segs:
        raise RuntimeError("No requirements could be extracted from the document.")

    tick("review", f"Reviewing requirements (0 of {len(segs)})", 0.2)

    def on_batch(done_batches: int, total_batches: int) -> None:
        tick("review", f"Reviewing requirements: batch {done_batches} of {total_batches}",
             0.2 + 0.55 * done_batches / max(1, total_batches))

    req_out = review_requirements(doc, segs, llm, settings.batch_size, progress=on_batch,
                                  context_chars=settings.context_chars)
    aborted = req_out.aborted

    tick("set", "Reviewing the requirement set as a whole", 0.78)
    if aborted:
        set_out = ReviewOutcome()
        set_out.errors.append(t("rv.set_skipped", reason=aborted))
    else:
        set_out = review_set(doc, segs, llm, context_chars=settings.context_chars)
        aborted = set_out.aborted
    set_failed = "; ".join(set_out.errors) if set_out.errors else None

    llm_findings = req_out.findings + set_out.findings
    verify: Optional[VerifyOutcome] = None
    if settings.verify and not aborted:
        tick("verify", "Self-checking critical and major findings", 0.88)
        llm_findings, verify = verify_findings(doc, segs, llm_findings, llm,
                                               context_chars=settings.context_chars)

    raised = apply_severity_policy(llm_findings) if settings.severity_floor else None

    tick("rules", "Deterministic checks", 0.94)
    rules = rule_findings(doc, segs)

    tick("report", "Building the report", 0.97)
    result = build_result(doc, segs, seg_meta, llm_findings + rules,
                          req_out.unchecked, set_failed, req_out.dropped + set_out.dropped,
                          settings, llm, started, [], verify=verify, aborted=aborted)
    result["passport"]["severity_policy_raised"] = raised
    markdown = render_markdown(result)
    tick("done", "Done", 1.0)
    return RunOutput(markdown=markdown, result=result,
                     status="ok" if result["passport"]["complete"] else "partial")


POLICY_CRITERIA = {"CONTRADICTION": "policy.contradiction", "UNVERIFIABLE": "policy.unverifiable"}


def apply_severity_policy(findings: list[Finding]) -> int:
    """Brief, section 6, lists "unverifiable, contradictory, incomplete statements" as critical defects.

    Model severity is unreliable (light models tend to rate everything "major"), so model findings
    that survived quote matching and the self-check are raised to critical when they are:
      * CONTRADICTION with both locations confirmed in the document (or inside one requirement);
      * UNVERIFIABLE for a specific requirement.
    INCOMPLETE is too broad to raise automatically and keeps the model's severity.
    Returns the number of raised findings; each one carries a policy_note shown in the report.
    """
    raised = 0
    for f in findings:
        if (f.source != "llm" or f.severity == "critical" or f.criterion not in POLICY_CRITERIA
                or f.verification == "disputed"):
            continue
        if f.criterion == "CONTRADICTION" and not (f.scope == "req" or f.related_lines):
            continue  # second location not confirmed - keep the model's severity
        if f.criterion == "UNVERIFIABLE" and f.scope != "req":
            continue
        f.severity = "critical"
        f.policy_note = t(POLICY_CRITERIA[f.criterion])
        raised += 1
    return raised


def write_report(output: RunOutput, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(output.markdown, encoding="utf-8")
    return p
