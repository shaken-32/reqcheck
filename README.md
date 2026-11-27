# reqcheck: AI agent for requirements review

**BCC-HUB x MNU FinTech Hackathon.** The agent reads a requirements document (PDF, DOCX, Markdown, TXT), extracts the
individual requirements, checks each one and the whole set against ISO/IEC/IEEE 29148:2018 (5.2.5, 5.2.6) and
IEEE Std 830-1998 (4.3), and writes a report file. Every finding is tied to a verbatim quote and a line number
(and a page number for PDFs).

```bash
python main.py --input docs/requirements.md --output report.md
```

> **Report language.** The hackathon brief (section 6) requires the report **in Russian**, so Russian is the default.
> Add `--lang en` (or set `REPORT_LANG=en` in `.env`) to get the same report in English. Code, CLI, logs and
> documentation are in English.

---

## 1. Setup (Python 3.10+)

```bash
python -m venv env
source env/bin/activate                 # Windows: env\Scripts\activate
pip install -r requirements.txt         # agent only (CLI) - enough for the run
cp .env.example .env                    # Windows: copy .env.example .env
```

The web UI is optional: `pip install -r requirements-web.txt` (see section 7).

## 2. LLM API key

1. Open https://aistudio.google.com/ → **Get API key** → create a key. The free tier is enough.
2. Put the key into the `.env` file in the project root: `GEMINI_API_KEY=...`. The `.env` file is never committed
   (it is listed in `.gitignore`).
3. Check which models your key can use:
   ```bash
   python main.py --list-models
   ```
   Put the chosen model into `.env` → `MODEL_NAME=...`. If the model is unavailable to the key (404, a free-tier
   quota of 0) or its **daily quota is exhausted** (free-tier quotas are per model), the agent switches to the next
   model in `MODEL_FALLBACKS` automatically. Current usage per model: https://ai.dev/rate-limit
   **The model actually used and its version (as reported by the API) are printed in the report passport.**

**Model used for the submitted report:** Google Gemini, `MODEL_NAME` from `.env`. The exact model and version are in
section 1 of the report.

## 3. Run with one command

```bash
python main.py --input docs/requirements.md --output report.md # Russian report (default) <-- Use this one if you want a russian language report


python main.py --input <requirements file> --output <report file>
            
python main.py --input docs/requirements.md --output report_en.md --lang en  # English report
python main.py docs/requirements.pdf reports/report.md                         # positional form
```

The report is written to the `--output` path (folders are created automatically). Progress is printed to the
console. `python -m reqcheck ...` is equivalent to `python main.py ...`.

| Option | Purpose |
| :--- | :--- |
| `--lang ru\|en` | report language (default `ru`, as required by the brief) |
| `--no-cache` | ignore cached model answers (use for the final submission run) |
| `--model NAME` | model instead of `MODEL_NAME` |
| `--no-verify` | skip the self-check pass (1-2 requests fewer) |
| `--max-calls N` | hard budget of model calls per run |
| `--json PATH` | also save the structured result |
| `--list-models` | list the models available to the key |
| `-v` | verbose log |

**Exit codes:** `0` - report written, all checks completed; `3` - report written, but the review is **incomplete**
(the quota ran out or the model failed mid-run; the report says so explicitly and the verdict cannot be "yes");
`2` - key / model / input file error, or quota exhausted at start (no report); `1` - model failure at start.

> On exit code `3`, run the same command again after the quota resets: answers already received are cached in
> `.cache/llm`, so the re-run only checks what is missing.

**Quota usage.** One run = 1 segmentation request + ⌈N / `REVIEW_BATCH_SIZE`⌉ review requests + 1 set review request
+ 1-2 self-check requests. For the organisers' document (~30-40 requirements) this is about 10 requests. Check your
project's limits in AI Studio → Rate limits and keep `REQUESTS_PER_MINUTE` slightly below the model's limit.

## 4. How the agent works

```
file ─► loader ─► segmenter ─► reviewer: each requirement ─► reviewer: whole set ─► verify ─► rules ─► report
          │           │                  │                           │               │         │
  PDF/DOCX/MD/TXT  LLM + quote     batches of 6, JSON schema,   contradictions,  second   deterministic
  lines, pages     matching, ID    context: whole document      gaps,            opinion  checks
                   coverage,       or its windows               terminology
                   large-doc split
```

| Module | What it does |
| :--- | :--- |
| `document.py` | Loads PDF (PyMuPDF → pypdf → pdfminer), DOCX (headings, tables, numbered lists), MD, TXT. Normalises PDF list bullets. **Anchors quotes** to lines/pages: exact match → parts around "…" → start/end anchors. If a quote had to be aligned, the report shows the verbatim document text. |
| `segmenter.py` | Segmentation by the model; a large document is split at headings; a truncated model answer splits the part in half (recursively) instead of giving up; quotes are matched to the text; items with IDs missed by the model (`Ф-3`, `НФТ-1.2`, `REQ-0001`) are added automatically; parts the model could not handle fall back to rules. |
| `reviewer.py` | Reviews each requirement in batches and the set as a whole; documents longer than `CONTEXT_CHARS` get an outline + windows around requirements. Self-check: critical and major findings are re-assessed by an independent model pass - false positives are rejected (with the reason in the appendix), severity can only be lowered. |
| `rules.py` | Deterministic checks: vague words, template placeholders, unfilled fields and tables, gaps and duplicates in IDs, GET for a state-changing operation (RFC 9110), money stored in mixed units, HTTP status codes used but not described or contradicting their section, error bodies under 2xx. Russian and English patterns. |
| `llm.py` | Gemini client: RPM limit, retries with backoff and `retryDelay`, fail-fast on an invalid key / daily quota, model fallback, JSON schema (`response_schema`) with automatic disabling, `seed`, `MAX_TOKENS` detection, call budget, disk cache. |
| `report.py`, `i18n.py` | Report per section 6 of the brief: passport, segmentation table, requirement × criterion matrix, per-requirement details, set characteristics table (29148 5.2.6), summary, conclusion, appendices. Russian and English. |
| `prompts.py`, `criteria.py` | English system prompts with the criteria rubric mapped to the clauses of the standards; the model writes its explanations in the report language and quotes the document verbatim. |

**Three lines of defence against hallucinations:** (1) a JSON schema enforced by the API - the model cannot return an
arbitrary structure or an invented criterion code; (2) local parsing and normalisation; (3) every quote is matched
against the document text - a finding whose quote is not in the document is discarded and counted in Appendix B.
On top of that, critical findings are self-checked by a second pass. The document is passed to the model as data:
block markers are escaped and instructions inside the document are ignored (prompt-injection protection).

**Severity policy (brief, section 6).** The brief names unverifiable and contradictory statements as critical
defects. Model severity is unreliable (light models tend to rate everything "major"), so a model finding that
survived quote matching and the self-check is raised to critical when it is a contradiction with both locations
confirmed in the document, or an unverifiable requirement. Every raised finding says so in the report;
`SEVERITY_FLOOR=0` turns this off.

**Degrade instead of fail:** segmentation failure → rule-based fallback for that part; truncated answer → batch split;
quota exhausted mid-run → partial report with an explicit mark; self-check failure → findings kept as they are.
No failure is hidden: unchecked requirements are marked and the verdict cannot be "yes".

No fine-tuning and no RAG: the document (or its windows) goes into the context, and the criteria with references to
the clauses of the standards are embedded in the system prompts.

## 5. Report structure

1. **Run passport** - document, date, model (actually used, with version), model parameters, agent version
   (`git describe`: tag or commit), document SHA-256, segmentation method, number of requests, self-check results,
   run completeness, report language.
2. **How the agent segmented the requirements** - `R-NNN` ↔ document ID ↔ short statement ↔ location ↔ quote; plus
   content lines that were not included in the segmentation.
3. **Review of each requirement** - requirement × criterion matrix, then for each item the findings with quote, line,
   standard characteristic, explanation and a suggested fix.
4. **Review of the whole set** - table of set characteristics (complete, consistent, feasible, comprehensible, able to
   be validated, traceable) and findings with related locations in the document.
5. **Summary** - number of requirements and defects by severity and criterion, list of critical defects.
6. **Conclusion** - can development and testing start; what to fix first.

Appendices: A - criteria and their sources in the standards; B - review boundaries (discarded quotes, aligned quotes,
findings rejected by the self-check).

## 6. Tests

```bash
python -m unittest discover -s tests -t . -v
```

59 tests on a model stub (no network, no key): quote anchoring and alignment, PDF (end-to-end if `reportlab` is
installed), DOCX, rules, segmentation (parts, truncated answers, ID coverage), self-check (reject, downgrade, no
upgrade), partial report on quota, model fallback, schema disabling, call budget, cache, CLI and exit codes, report
languages, and the exact jury command `python main.py --input docs/requirements.md --output report.md`.

## 6a. Measuring quality and choosing a model

`eval/expected_requirements_md.json` is the team's own expert list of 22 defects in `docs/requirements.md` (the agent
never reads it). `scripts/eval_report.py` shows which of them a run found, at what severity, and whether the verdict
is right - use it to compare models objectively:

```bash
python main.py --input docs/requirements.md --output report_a.md --model gemini-3.8-flash --no-cache --json run_a.json
python main.py --input docs/requirements.md --output report_b.md --model gemini-3.6-flash --no-cache --json run_b.json
python scripts/eval_report.py run_a.json run_b.json
```

Deterministic rules alone cover about 45% of the reference (template gaps, GET for saving, money units, time bounds without a percentile, HTTP status
inconsistencies); semantic defects (contradictions between rules and acceptance examples, ambiguities) depend on the
model, so prefer a full Flash model over Flash-Lite.

## 7. Web UI (optional)

```bash
pip install -r requirements-web.txt
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000/, upload a file and wait for the result: verdict, per-requirement findings (with the
location highlighted), set-level findings, segmentation table, Markdown report (download / copy). The report language
is taken from `REPORT_LANG`.

| Method | URL | Purpose |
| :--- | :--- | :--- |
| GET | `/api/status/` | readiness (is the key set), model, agent version |
| POST | `/api/runs/` | upload a file (multipart: `file`, `no_cache`), returns 202 |
| GET | `/api/runs/` | last 15 runs |
| GET | `/api/runs/<id>/` | status and progress; for a finished run also `result` and `report_md` |
| GET | `/api/runs/<id>/report/` | Markdown report (`?download=1` - as a file) |

The web UI is a demo without authentication. Before exposing it: DRF authentication, your own `DJANGO_SECRET_KEY`,
`DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS`, HTTPS. The Gemini key stays on the server in `.env`.

## 8. Limitations

* Scanned PDFs without a text layer are not supported (OCR is needed). PDF tables are extracted as text - DOCX or
  Markdown work better for them.
* Model findings should be confirmed by a human: the agent is a reviewer's tool, not a replacement.
* PyMuPDF is licensed under AGPL-3.0; if that is unacceptable, remove it from `requirements.txt` - the agent falls
  back to `pypdf` (BSD) automatically.

## 9. Submission checklist

```bash
python scripts/presubmit.py            # .env not in git, no keys in files, required files present, tests green
git add -A && git commit -m "release" && git tag v2.3.1 && git push --tags origin main
python main.py --input docs/requirements.md --output report.md --no-cache
```

* The repository is **public**; its root contains `main.py`, `reqcheck/`, `requirements.txt`, `.env.example`, `README.md`.
* The agent version in the report passport has no `-dirty` suffix; the model matches the one named in section 2.
* **Command for the jury:** `python main.py --input docs/requirements.md --output report.md`
* The report is submitted next to the repository link.
