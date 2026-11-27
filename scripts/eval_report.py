"""Measure how many known defects a run found (recall against a reference list).

    python main.py --input docs/requirements.md --output report.md --json run.json
    python scripts/eval_report.py run.json                       # default reference for docs/requirements.md
    python scripts/eval_report.py run_a.json run_b.json          # compare runs (e.g. two models)

The reference (eval/expected_requirements_md.json) is the team's own expert list; the agent never
reads it. Use it to choose a model and to catch regressions, not as ground truth from the organisers.
Exit code 0 if recall >= --min-recall and every critical expected defect was found as critical.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REF = ROOT / "eval" / "expected_requirements_md.json"


def _lines(f: dict) -> set[int]:
    out: set[int] = set()
    for key in ("lines", "related_lines"):
        rng = f.get(key)
        if rng:
            out.update(range(rng[0], rng[1] + 1))
    return out


def evaluate(result: dict, ref: dict) -> dict:
    findings = result["findings"]
    rows, matched_findings = [], set()
    for d in ref["defects"]:
        exp_lines, crits = set(d["lines"]), set(d["criteria"])
        hits = [f for f in findings if f["criterion"] in crits and _lines(f) & exp_lines]
        for f in hits:
            matched_findings.add(f["fid"])
        best = min((f["severity"] for f in hits), key=["critical", "major", "minor"].index, default=None)
        rows.append({"id": d["id"], "title": d["title"], "found": bool(hits), "severity": best,
                     "critical_expected": d.get("critical", False),
                     "by": sorted({f["source"] for f in hits}), "fids": [f["fid"] for f in hits]})
    found = sum(r["found"] for r in rows)
    crit_rows = [r for r in rows if r["critical_expected"]]
    crit_ok = sum(1 for r in crit_rows if r["severity"] == "critical")
    p = result["passport"]
    return {
        "model": p.get("model"), "models_used": p.get("models_used"), "complete": p.get("complete"),
        "recall": found / max(1, len(rows)), "found": found, "total": len(rows),
        "critical_ok": crit_ok, "critical_total": len(crit_rows),
        "verdict": result["verdict"]["code"], "verdict_expected": ref.get("expected_verdict"),
        "unmatched_findings": len(findings) - len(matched_findings), "rows": rows,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Recall of a reqcheck run against a reference defect list.")
    ap.add_argument("runs", nargs="+", help="JSON result(s) written with --json")
    ap.add_argument("--ref", default=str(DEFAULT_REF), help="reference defect list")
    ap.add_argument("--min-recall", type=float, default=0.6)
    args = ap.parse_args(argv)
    ref = json.loads(Path(args.ref).read_text(encoding="utf-8"))
    ok_all = True
    for path in args.runs:
        result = json.loads(Path(path).read_text(encoding="utf-8"))
        sha = result["passport"].get("document_sha256", "")
        if ref.get("document_sha256_prefix") and not sha.startswith(ref["document_sha256_prefix"]):
            print(f"[!] {path}: the run was made on a different document than the reference")
        e = evaluate(result, ref)
        print(f"\n=== {path}: model {e['model']}"
              + (f" (models used: {', '.join(e['models_used'])})" if e["models_used"] and len(e["models_used"]) > 1 else "")
              + ("" if e["complete"] else "  [INCOMPLETE RUN]"))
        print(f"recall {e['found']}/{e['total']} = {e['recall']:.0%}; critical defects rated critical: "
              f"{e['critical_ok']}/{e['critical_total']}; verdict {e['verdict']} (expected {e['verdict_expected']}); "
              f"findings outside the reference: {e['unmatched_findings']}")
        for r in e["rows"]:
            mark = "+" if r["found"] else "-"
            sev = r["severity"] or "-"
            flag = "  <- expected critical" if r["critical_expected"] and sev != "critical" else ""
            print(f"  [{mark}] {r['id']} {sev:<8} {'/'.join(r['by']) or '':<8} {r['title']}{flag}")
        ok = (e["recall"] >= args.min_recall and e["critical_ok"] == e["critical_total"]
              and e["verdict"] == e["verdict_expected"])
        ok_all = ok_all and ok
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
