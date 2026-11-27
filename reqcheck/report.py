"""Report assembly following the structure in the hackathon brief (section 6).

render_markdown() is a pure function: it takes the result dict (see pipeline.build_result) and
returns the report text, so the report always matches exactly what the web UI shows. All visible
text goes through i18n.t(), so the same report can be rendered in Russian (default) or English.
"""
from __future__ import annotations

from . import i18n
from .criteria import CRITERIA, REQ_CODES, SEVERITY_ORDER, crit_desc, crit_name, kind_label, sev_label
from .i18n import t


def _cell(text) -> str:
    return " ".join(str(text if text is not None else "").split()).replace("|", "\\|") or "-"


def _quote(text: str) -> str:
    return "> " + " ".join(str(text).split())


def lines_label(lines, page=None) -> str:
    if not lines:
        return "-"
    a, b = lines
    base = t("loc.line", a=a) if a == b else t("loc.lines", a=a, b=b)
    return f"{base}, {t('loc.page', p=page)}" if page else base


def _finding_block(f: dict, seg_by_rid: dict) -> list[str]:
    out = []
    src = t("f.rule") if f.get("source") == "rule" else ""
    out.append(f"**{f['fid']} · {crit_name(f['criterion'])} · {sev_label(f['severity'])}**{src}")
    out.append("")
    std = CRITERIA.get(f["criterion"], CRITERIA["OTHER"])["std"]
    out.append(t("f.where", loc=lines_label(f.get("lines"), f.get("page")), std=std))
    out.append("")
    out.append(_quote(f["quote"]))
    if f.get("related_quote"):
        out.append("")
        out.append(t("f.related", loc=lines_label(f.get("related_lines"))))
        out.append("")
        out.append(_quote(f["related_quote"]))
    if f.get("req_ids") and f["scope"] == "set":
        labels = []
        for rid in f["req_ids"]:
            s = seg_by_rid.get(rid)
            labels.append(f"{rid} ({s['doc_id']})" if s and s.get("doc_id") else rid)
        out.append("")
        out.append(t("f.affected", ids=", ".join(labels)))
    out.append("")
    if f.get("explanation"):
        out.append(t("f.problem", text=f["explanation"]))
        out.append("")
    if f.get("suggestion"):
        out.append(t("f.fix", text=f["suggestion"]))
        out.append("")
    if f.get("policy_note"):
        out.append(t("f.policy", note=f["policy_note"]))
        out.append("")
    if f.get("verification") == "downgraded" and f.get("verification_note"):
        out.append(t("f.verify_down", note=f["verification_note"]))
        out.append("")
    elif f.get("verification") == "disputed" and f.get("verification_note"):
        out.append(t("f.verify_disputed", note=f["verification_note"]))
        out.append("")
    elif f.get("verification") == "confirmed":
        out.append(t("f.verify_ok"))
        out.append("")
    return out


def _matrix(segs: list[dict], findings: list[dict], unchecked: dict) -> list[str]:
    """Requirement x criterion matrix: number of findings and the worst severity per cell."""
    codes = [c for c in REQ_CODES if c != "OTHER"]
    cell: dict[tuple[str, str], list[str]] = {}
    for f in findings:
        if f["scope"] == "req" and f.get("req_id"):
            code = f["criterion"] if f["criterion"] in codes else "OTHER"
            cell.setdefault((f["req_id"], code), []).append(f["severity"])
    used = [c for c in codes if any(k[1] == c for k in cell)]
    if any(k[1] == "OTHER" for k in cell):
        used.append("OTHER")
    if not used:
        return []
    head = f"| {t('r.mx_id')} | {t('r.mx_doc')} | " + " | ".join(crit_name(c) for c in used) + \
           f" | {t('r.mx_total')} |"
    L = [head, "| :--- | :--- | " + " | ".join(":---:" for _ in used) + " | :--- |"]
    for s in segs:
        row, worst = [], None
        for c in used:
            sev = cell.get((s["rid"], c), [])
            if sev:
                w = min(sev, key=lambda x: SEVERITY_ORDER[x])
                worst = w if worst is None or SEVERITY_ORDER[w] < SEVERITY_ORDER[worst] else worst
                row.append(f"{len(sev)}{t('sevmark.' + w)}")
            else:
                row.append("")
        total = (t("r.mx_unchecked") if s["rid"] in unchecked
                 else sev_label(worst) if worst else t("r.mx_clean"))
        L.append(f"| {s['rid']} | {_cell(s.get('doc_id'))} | " + " | ".join(row) + f" | {total} |")
    L.append("")
    L.append(t("r.mx_legend"))
    L.append("")
    return L


def _model_label(p: dict) -> str:
    label = p["model"]
    if p.get("model_version") and p["model_version"] != p["model"]:
        label += t("p.model_version", v=p["model_version"])
    if p.get("model_requested") and p["model_requested"] != p["model"]:
        label += t("p.model_fallback", m=p["model_requested"])
    used = p.get("models_used") or []
    if len(used) > 1:
        label += t("p.models_used", m=", ".join(used))
    return label


def _verify_label(v) -> str:
    if not v:
        return t("p.verify_off")
    return t("p.verify_v", checked=v["checked"], confirmed=v["confirmed"], downgraded=v["downgraded"],
             rejected=v["rejected"], disputed=v.get("disputed", 0))


def render_markdown(result: dict) -> str:
    lang = result["passport"].get("report_lang") or i18n.current()
    with i18n.use(lang):
        return _render(result)


def _render(result: dict) -> str:
    p = result["passport"]
    segs = result["segments"]
    findings = result["findings"]
    summary = result["summary"]
    verdict = result["verdict"]
    seg_by_rid = {s["rid"]: s for s in segs}
    L: list[str] = []

    L += [f"# {t('r.title')}", "", t("r.intro"), ""]

    # --- 1. Passport
    L += [f"## {t('r.s1')}", "", f"| {t('r.param')} | {t('r.value')} |", "| :--- | :--- |"]
    rows = [
        (t("p.document"), t("p.document_v", title=p["document_title"], name=p["document_name"])),
        (t("p.date"), p["date"]),
        (t("p.model"), _model_label(p)),
        (t("p.model_params"), t("p.model_params_v", temp=p["temperature"], seed=p.get("seed"),
                                schema=t("yes") if p.get("response_schema") else t("no"))),
        (t("p.version"), p["agent_version"]),
        (t("p.format"), t("p.format_v", fmt=p["document_format"], lines=p["document_lines"],
                          sha=p["document_sha256"][:16])),
        (t("p.seg"), p["segmentation_method"]),
        (t("p.calls"), t("p.calls_v", calls=p["llm_calls"], hits=p["llm_cache_hits"],
                         retries=p.get("llm_retries", 0))),
        (t("p.verify"), _verify_label(result.get("verification"))),
        (t("p.policy"), t("p.policy_off") if p.get("severity_policy_raised") is None
                        else t("p.policy_on", n=p["severity_policy_raised"])),
        (t("p.complete"), t("p.complete_yes") if p.get("complete", True) else t("p.complete_no")),
        (t("p.report_lang"), lang_name(p.get("report_lang"))),
        (t("p.duration"), t("p.duration_v", s=p["duration_s"])),
    ]
    for k, v in rows:
        L.append(f"| {k} | {_cell(v)} |")
    L.append("")
    for w in result.get("warnings", []):
        L.append(f"- {t('r.warning', w=w)}")
    if result.get("warnings"):
        L.append("")

    # --- 2. Segmentation
    L += [f"## {t('r.s2')}", "", t("r.s2_intro", n=len(segs)), "", t("r.s2_cols"),
          "| :--- | :--- | :--- | :--- | :--- | :--- |"]
    for s in segs:
        L.append(f"| {s['rid']} | {_cell(s['doc_id'])} | {kind_label(s['kind'])} | {_cell(s['summary'])} | "
                 f"{lines_label((s['line_start'], s['line_end']), s.get('page'))} | {_cell(s['quote'])} |")
    L.append("")
    if result["unsegmented"]:
        L += [t("r.unseg"), ""]
        for u in result["unsegmented"][:40]:
            L.append("- " + t("r.unseg_line", line=u["line"], text=u["text"]))
        if len(result["unsegmented"]) > 40:
            L.append("- " + t("r.more", n=len(result["unsegmented"]) - 40))
        L.append("")

    # --- 3. Each requirement
    L += [f"## {t('r.s3')}", "", t("r.s3_intro"), ""]
    L.extend(_matrix(segs, findings, result["unchecked"]))
    req_findings: dict[str, list[dict]] = {}
    for f in findings:
        if f["scope"] == "req" and f.get("req_id"):
            req_findings.setdefault(f["req_id"], []).append(f)
    unchecked = result["unchecked"]
    for s in segs:
        title = f"{s['rid']}" + (f" · {s['doc_id']}" if s.get("doc_id") else "")
        L += [f"### {title} - {s['summary']}", "",
              t("r.place", loc=lines_label((s["line_start"], s["line_end"]), s.get("page")),
                kind=kind_label(s["kind"])), "", _quote(s["quote"]), ""]
        if s["rid"] in unchecked:
            L += [t("r.unchecked", reason=unchecked[s["rid"]]), ""]
            continue
        items = req_findings.get(s["rid"], [])
        if not items:
            L += [t("r.no_findings"), ""]
            continue
        for f in items:
            L.extend(_finding_block(f, seg_by_rid))

    # --- 4. Whole set
    L += [f"## {t('r.s4')}", ""]
    set_findings = [f for f in findings if f["scope"] == "set"]
    if result.get("set_properties"):
        L += [t("r.s4_props"), "", t("r.s4_cols"), "| :--- | :--- | :--- | :--- |"]
        for sp in result["set_properties"]:
            L.append(f"| {sp['property']} | {sp['std']} | {sp['status']} | {_cell(', '.join(sp['findings']))} |")
        L.append("")
    if result["set_review_failed"]:
        L += [t("r.set_failed", reason=result["set_review_failed"]), ""]
    if not set_findings:
        L += [t("r.set_clean"), ""]
    for f in set_findings:
        L.extend(_finding_block(f, seg_by_rid))

    # --- 5. Summary
    bs = summary["by_severity"]
    L += [f"## {t('r.s5')}", "",
          t("r.s5_reqs", n=summary["requirements"], bad=summary["requirements_with_defects"],
            unchecked=summary["unchecked"]),
          t("r.s5_total", total=summary["findings_total"], c=bs.get("critical", 0), ma=bs.get("major", 0),
            mi=bs.get("minor", 0), req=summary["findings_req"], set=summary["findings_set"]), ""]
    if summary["by_criterion"]:
        L += [t("r.s5_cols"), "| :--- | ---: |"]
        for code, n in summary["by_criterion"].items():
            L.append(f"| {crit_name(code)} | {n} |")
        L.append("")
    L += [t("r.s5_crit"), ""]
    crit = [f for f in findings if f["severity"] == "critical"]
    if not crit:
        L.append(t("r.s5_nocrit"))
    for f in crit:
        L.append(f"- **{f['fid']}** · {crit_name(f['criterion'])} · {f.get('where', '')} - «{_cell(f['quote'])}»")
    L.append("")

    # --- 6. Conclusion
    L += [f"## {t('r.s6')}", "", t("r.s6_q", answer=verdict["answer"]), "", verdict["text"], ""]
    if verdict["priority"]:
        L += [t("r.s6_first"), ""]
        for n, item in enumerate(verdict["priority"], 1):
            L.append(f"{n}. {item}")
        L.append("")

    # --- Appendices
    L += [f"## {t('r.appA')}", "", t("r.appA_cols"), "| :--- | :--- | :--- |"]
    for code, d in CRITERIA.items():
        L.append(f"| {crit_name(code)} | {d['std']} | {crit_desc(code)} |")
    L.append("")
    L += [f"## {t('r.appB')}", "", t("r.appB_human"), t("r.appB_dropped", n=result["dropped"]["count"])]
    for d in result["dropped"]["items"][:10]:
        L.append(f"  - {d['criterion']}: «{_cell(d['quote'])}»")
    if result.get("quotes_aligned"):
        L.append(t("r.appB_aligned", n=result["quotes_aligned"]))
    rej = result.get("rejected") or []
    if result.get("verification"):
        L.append(t("r.appB_verify", n=len(rej)))
        for r in rej[:15]:
            where = r.get("req_id") or t("r.appB_set")
            L.append(f"  - {where} · {crit_name(r['criterion'])}: «{_cell(r['quote'])}» - {_cell(r.get('reason'))}")
    L += [t("r.appB_scope"), ""]
    return "\n".join(L)


def lang_name(code) -> str:
    return {"ru": "русский / Russian", "en": "English"}.get(code or "", code or "-")
