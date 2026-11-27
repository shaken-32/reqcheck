"""Command-line interface. One command runs the whole review:

    python main.py --input docs/requirements.md --output report.md
    python main.py docs/requirements.pdf reports/report.md --lang en

Exit codes:
    0 - report written, all checks completed;
    3 - report written, but the review is INCOMPLETE (quota / model failure mid-run) - see report warnings;
    2 - configuration error (no key, no model available), input file error or quota exhausted at start -
        no report written;
    1 - model call failure at start - no report written.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

from .config import load_settings
from .document import DocumentError
from .i18n import LANGS
from .llm import GeminiClient, LLMConfigError, LLMError, LLMQuotaError
from .pipeline import run, write_report


def _safe_streams() -> None:
    """A Windows console (cp866/cp1251) must not crash the run on characters such as '₸'."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="AI agent for static review of requirements documents "
                    "(ISO/IEC/IEEE 29148:2018, IEEE 830-1998). BCC-HUB x MNU FinTech Hackathon.",
        epilog="Example: python main.py --input docs/requirements.md --output report.md")
    ap.add_argument("input_pos", nargs="?", metavar="INPUT", help="requirements document (.md .txt .pdf .docx)")
    ap.add_argument("output_pos", nargs="?", metavar="OUTPUT", help="report file to write (.md)")
    ap.add_argument("--input", "-i", help="same as INPUT")
    ap.add_argument("--output", "-o", help="same as OUTPUT")
    ap.add_argument("--lang", choices=LANGS, help="report language (default: ru, as required by the brief; "
                                                  "or REPORT_LANG in .env)")
    ap.add_argument("--model", help="model name (default: MODEL_NAME from .env)")
    ap.add_argument("--no-cache", action="store_true", help="do not use cached model answers")
    ap.add_argument("--no-verify", action="store_true", help="disable the self-check pass (saves 1-2 calls)")
    ap.add_argument("--max-calls", type=int, help="hard budget of model calls per run")
    ap.add_argument("--json", dest="json_path", help="also save the structured result as JSON")
    ap.add_argument("--list-models", action="store_true", help="list models available to the API key and exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="verbose log")
    return ap


def main(argv=None) -> int:
    _safe_streams()
    ap = _parser()
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s: %(message)s")

    settings = load_settings()
    if args.model:
        settings = replace(settings, model=args.model)
    if args.lang:
        settings = replace(settings, report_lang=args.lang)
    if args.no_cache:
        settings = replace(settings, use_cache=False)
    if args.no_verify:
        settings = replace(settings, verify=False)
    if args.max_calls is not None:
        settings = replace(settings, max_calls=max(0, args.max_calls))

    if args.list_models:
        try:
            for name in GeminiClient(settings).list_models():
                print(name)
            return 0
        except LLMError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # network / key
            print(f"Could not list models: {exc}", file=sys.stderr)
            return 2

    input_path = args.input or args.input_pos
    output_path = args.output or args.output_pos
    if not input_path or not output_path:
        ap.error("both the requirements document and the report path are required: "
                 "python main.py --input docs/requirements.md --output report.md")

    def progress(stage: str, message: str, fraction: float) -> None:
        print(f"[{fraction * 100:3.0f}%] {message}", file=sys.stderr, flush=True)

    try:
        out = run(input_path, settings=settings, progress=progress)
    except (LLMConfigError, LLMQuotaError) as exc:
        print(f"\nConfiguration/quota error: {exc}", file=sys.stderr)
        return 2
    except (DocumentError, FileNotFoundError) as exc:
        print(f"\nInput file error: {exc}", file=sys.stderr)
        return 2
    except LLMError as exc:
        print(f"\nModel call error: {exc}", file=sys.stderr)
        return 1

    path = write_report(out, output_path)
    if args.json_path:
        Path(args.json_path).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_path).write_text(json.dumps(out.result, ensure_ascii=False, indent=2), encoding="utf-8")

    r = out.result
    s, p = r["summary"], r["passport"]
    print(f"\nReport written: {path}\n"
          f"Model: {p['model']}; calls: {p['llm_calls']} (cache hits {p['llm_cache_hits']}); "
          f"report language: {p['report_lang']}.\n"
          f"Requirements: {s['requirements']}, defects: {s['findings_total']} "
          f"(critical {s['by_severity']['critical']}, major {s['by_severity']['major']}, "
          f"minor {s['by_severity']['minor']}).\n"
          f"Verdict (ready for development and testing): {r['verdict']['code']}.")
    for w in r.get("warnings", []):
        print(f"Warning: {w}", file=sys.stderr)
    if out.status != "ok":
        print("\nThe review is INCOMPLETE (see warnings). Re-run the same command: answers already received "
              "are reused from the cache.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
