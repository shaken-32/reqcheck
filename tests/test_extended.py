"""Tests of the hardened agent: quote anchoring, resilience to failures/quota, self-check, large documents,
report localisation and the jury command. Fixtures are Russian because the hackathon document is Russian."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from reqcheck import cli
from reqcheck.config import Settings
from reqcheck.document import Document, _normalize_bullets, load_document
from reqcheck.llm import GeminiClient, LLMBudgetError, LLMTruncatedError
from reqcheck.models import Finding
from reqcheck.pipeline import _dedupe, run
from reqcheck.reviewer import context_for
from reqcheck.rules import rule_findings
from reqcheck.segmenter import doc_ids, segment
from tests.fake_llm import FakeLLM

ROOT = Path(__file__).resolve().parent.parent
REQ = ROOT / "docs" / "requirements.md"


def settings(**kw):
    base = dict(api_key="x", model="fake-model", temperature=0.0, requests_per_minute=10_000, batch_size=6,
                max_doc_chars=300000, use_cache=False, cache_dir=Path(tempfile.gettempdir()) / "rc", max_retries=1)
    base.update(kw)
    return Settings(**base)


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def bare_client(**kw) -> GeminiClient:
    """GeminiClient without the SDK or network: _call_once is replaced in tests."""
    c = GeminiClient.__new__(GeminiClient)
    c.settings = settings(**kw)
    c.models = [c.settings.model] + [m for m in c.settings.model_fallbacks if m != c.settings.model]
    c.model, c.requested_model, c.model_version = c.models[0], c.settings.model, None
    c.model_notes, c.schema_enabled, c.seed_enabled = [], c.settings.use_schema, True
    c.models_used, c.unavailable, c.switches = [], {}, []
    c.calls = c.cache_hits = c.retries = c.truncations = 0
    c._lock, c._last_call, c._min_interval = threading.Lock(), 0.0, 0.0
    return c


# --------------------------------------------------------------------------- quotes
class LocateTests(unittest.TestCase):
    def setUp(self):
        self.doc = load_document(REQ)

    def test_exact_keeps_lines(self):
        m = self.doc.locate("Держатель активной карты KZT задаёт целый порог")
        self.assertEqual(m.method, "exact")
        self.assertIn("Ф-1", self.doc.lines[m.lines[0] - 1])

    def test_ellipsis_in_middle(self):
        m = self.doc.locate("Месяц определяется по дате совершения покупки … Переводы и снятие наличных исключаются")
        self.assertIsNotNone(m)
        self.assertEqual(m.method, "parts")
        self.assertIn("Возврат уменьшает расходы", m.exact)   # the report gets the verbatim document text

    def test_anchor_with_typo_returns_document_text(self):
        q = ("Когда расходы переходят от суммы ниже порога к сумме, равной ПОРОГУ ИЛИ БОЛЬШЕ, "
             "клиент получает push")
        m = self.doc.locate(q)
        self.assertIsNotNone(m)
        self.assertEqual(m.method, "anchor")
        self.assertIn("равной порогу или выше", m.exact)
        self.assertNotIn("БОЛЬШЕ", m.exact)

    def test_fabricated_quote_rejected(self):
        self.assertIsNone(self.doc.locate("Система должна поддерживать биометрическую аутентификацию по лицу"))


# --------------------------------------------------------------------------- formats
class FormatTests(unittest.TestCase):
    def test_pdf_like_bullets_and_ids(self):
        raw = ("Требования\n• Ф-1. Клиент задаёт порог от 1 000 до 1 000 000 тенге\nвключительно, по умолчанию выключено.\n"
               "● НФТ-1.2: Время ответа не более 2 секунд для 95% запросов.\n▪ REQ-0001) Журнал операций хранится 5 лет.\n")
        doc = Document("x.pdf", _normalize_bullets(raw), fmt="pdf", page_starts=[1])
        self.assertEqual([d for d, _ in doc_ids(doc)], ["Ф-1", "НФТ-1.2", "REQ-0001"])

        class Empty(FakeLLM):
            def _segment(self):
                return {"requirements": []}
        segs, meta = segment(doc, Empty(doc.text))
        f1 = next(s for s in segs if s.doc_id == "Ф-1")
        self.assertEqual((f1.line_start, f1.line_end), (2, 3))  # the PDF line wrap is included in the item
        self.assertIn("включительно", f1.quote)

    def test_docx_numbered_list(self):
        from docx import Document as Docx
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.docx"
            dd = Docx()
            dd.add_heading("ТЗ", 1)
            dd.add_paragraph("Система хранит историю изменений порога клиента не менее 12 месяцев.", style="List Number")
            dd.add_paragraph("Клиент видит текущую сумму расходов за месяц на экране уведомлений.")
            dd.save(p)
            doc = load_document(p)
            self.assertTrue(any(line.startswith("- Система хранит") for line in doc.lines))


try:
    import reportlab  # noqa: F401  (only needed to generate the test PDF)
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


@unittest.skipUnless(HAS_REPORTLAB, "reportlab is not installed - PDF test skipped")
class RealPdfTests(unittest.TestCase):
    def test_pdf_end_to_end(self):
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate
        font = next((f for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                                 "C:/Windows/Fonts/arial.ttf", "/Library/Fonts/Arial Unicode.ttf")
                     if Path(f).exists()), None)
        if not font:
            self.skipTest("no font with Cyrillic glyphs")
        pdfmetrics.registerFont(TTFont("U", font))
        st = getSampleStyleSheet()
        st["Normal"].fontName = st["Heading1"].fontName = "U"
        story = [Paragraph("Уведомление о расходах по карте", st["Heading1"])]
        for line in load_document(REQ).lines[36:40]:
            story.append(ListFlowable([ListItem(Paragraph(line[2:].replace("**", ""), st["Normal"]))],
                                      bulletType="bullet"))
        story.append(Paragraph("Сервис передаёт push на отправку в течение минуты после получения события.",
                               st["Normal"]))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "req.pdf"
            SimpleDocTemplate(str(p), pagesize=A4).build(story)
            doc = load_document(p)
            self.assertEqual(doc.fmt, "pdf")
            self.assertEqual(doc.page_of(1), 1)
            self.assertEqual([x for x, _ in doc_ids(doc)], ["Ф-1", "Ф-2", "Ф-3", "Ф-4"])
            out = run(p, settings=settings(), llm=FakeLLM(doc.text))
            self.assertIn("стр. 1", out.markdown)
            f4 = next(s for s in out.result["segments"] if s["doc_id"] == "Ф-4")
            self.assertIn("предыдущей настройки", f4["quote"])          # the PDF line wrap is not lost
            self.assertNotIn("Сервис передаёт", f4["quote"])            # and the next paragraph is not swallowed


# --------------------------------------------------------------------------- rules
class RuleTests(unittest.TestCase):
    def test_generic_rules_on_real_doc(self):
        doc = load_document(REQ)
        fs = rule_findings(doc, [])
        get = [f for f in fs if f.criterion == "INCORRECT" and "GET" in f.quote]
        self.assertEqual(len(get), 1)
        self.assertIn("saveLimit", get[0].explanation)
        self.assertTrue(any("Подразделение" in f.quote for f in fs))           # пустой блок согласующих
        self.assertTrue(any(f.quote == "Swagger" for f in fs))                  # dash in a field
        self.assertTrue(any("тиынах" in f.quote for f in fs))                    # minor vs major money units
        self.assertTrue(any("201" in f.explanation for f in fs))                 # status used but not described
        self.assertTrue(any("ERROR" in f.quote and f.criterion == "CONTRADICTION" for f in fs))  # error in 2xx
        self.assertTrue(any("404" in f.quote and f.related_lines for f in fs))   # 403 section returns 404
        self.assertTrue(any(f.criterion == "UNVERIFIABLE" and f.lines == (46, 46) for f in fs))  # "в течение минуты"
        for f in fs:
            self.assertIsNotNone(doc.find(f.quote), f.quote)

    def test_get_rule_not_triggered_for_read(self):
        doc = Document("a.md", "# API\n| REST type | GET |\n| :--- | :--- |\n| URL | /alerts/getLimit |\n"
                               "| Description | Чтение порога |\n" + "x " * 40)
        self.assertFalse([f for f in rule_findings(doc, []) if f.criterion == "INCORRECT"])

    def test_rule_deduped_against_llm_of_same_family(self):
        llm_f = Finding(scope="set", criterion="CONTRADICTION", severity="critical", quote="REST type GET",
                        explanation="GET vs saving", suggestion="POST", lines=(104, 104))
        rule_get = Finding(scope="set", criterion="INCORRECT", severity="major", quote="REST type GET",
                           explanation="rule", suggestion="", lines=(104, 104), source="rule")
        rule_units = Finding(scope="set", criterion="INCORRECT", severity="major", quote="тиынах",
                             explanation="units", suggestion="", lines=(49, 49), source="rule")
        llm_types = Finding(scope="req", criterion="INCOMPLETE", severity="major", quote="Хранить",
                            explanation="no types", suggestion="", lines=(49, 49), req_id="R-011")
        kept = _dedupe([rule_get, llm_f, rule_units, llm_types])
        self.assertIn(llm_f, kept)
        self.assertNotIn(rule_get, kept)                                   # same defect, other name
        self.assertIn(rule_units, kept)                                    # different defect on the same line

    def test_rule_deduped_against_llm(self):
        llm_f = Finding(scope="set", criterion="INCORRECT", severity="critical", quote="REST type GET",
                        explanation="GET used for saving", suggestion="POST", lines=(104, 104))
        rule_f = Finding(scope="set", criterion="INCORRECT", severity="major", quote="GET",
                         explanation="rule", suggestion="", lines=(104, 104), source="rule")
        self.assertEqual(_dedupe([rule_f, llm_f]), [llm_f])


# --------------------------------------------------------------------------- pipeline
class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.text = load_document(REQ).text

    def test_report_has_matrix_standards_and_verification(self):
        out = run(REQ, settings=settings(), llm=FakeLLM(self.text))
        md, r = out.markdown, out.result
        self.assertEqual(out.status, "ok")
        self.assertIn("| ID | ID в док. |", md)                          # requirement x criterion matrix
        self.assertIn("Свойство набора", md)                               # 29148 5.2.6 table
        self.assertIn("Свойство по стандарту:", md)
        self.assertIn("Самопроверка замечаний", md)
        self.assertEqual(r["passport"]["model_version"], "fake-model-001")
        self.assertTrue(r["passport"]["response_schema"])
        self.assertIsNotNone(r["verification"])

    def test_verification_rejects_downgrades_never_upgrades(self):
        llm = FakeLLM(self.text, verify_reject_contains="следующее достижение")
        r = run(REQ, settings=settings(), llm=llm).result
        crits = {(f["criterion"], f["severity"]) for f in r["findings"] if f["source"] == "llm"}
        # a contradiction with both quotes confirmed is not deleted by the critic: kept as "disputed" (major)
        con = [f for f in r["findings"] if f["criterion"] == "CONTRADICTION" and f["source"] == "llm"]
        self.assertEqual(len(con), 1)
        self.assertEqual((con[0]["verification"], con[0]["severity"]), ("disputed", "major"))
        self.assertFalse(con[0]["policy_note"])                             # the policy does not override a dispute
        self.assertEqual(r["verification"]["disputed"], 1)
        self.assertEqual(r["rejected"], [])
        self.assertIn(("NON_ATOMIC", "minor"), crits)                       # downgraded
        self.assertIn(("UNVERIFIABLE", "critical"), crits)                  # not raised and not lost
        self.assertTrue(any(lb.startswith("verify") for lb in llm.labels))

    def test_unanchored_contradiction_can_still_be_rejected(self):
        from reqcheck.reviewer import verify_findings
        doc = load_document(REQ)
        segs, _ = segment(doc, FakeLLM(doc.text))
        f = Finding(scope="set", criterion="CONTRADICTION", severity="critical", quote="максимум один такой push",
                    explanation="x", suggestion="y", lines=(39, 39))                 # no related location
        llm = FakeLLM(doc.text)
        llm._verify = lambda prompt: {"decisions": [{"id": "V-1", "verdict": "reject", "reason": "нет"}]}
        kept, vo = verify_findings(doc, segs, [f], llm)
        self.assertEqual(kept, [])
        self.assertEqual(len(vo.rejected), 1)

    def test_no_verify_flag(self):
        llm = FakeLLM(self.text)
        r = run(REQ, settings=settings(verify=False), llm=llm).result
        self.assertIsNone(r["verification"])
        self.assertFalse(any(lb.startswith("verify") for lb in llm.labels))

    def test_quota_mid_run_gives_partial_report(self):
        llm = FakeLLM(self.text, quota_after_reviews=1, skip_once=False)
        out = run(REQ, settings=settings(batch_size=3), llm=llm)
        self.assertEqual(out.status, "partial")
        self.assertTrue(out.result["unchecked"])
        self.assertIn("НЕПОЛНЫЙ", out.markdown)
        self.assertEqual(out.result["verdict"]["code"] in ("no", "incomplete"), True)
        self.assertNotEqual(out.result["verdict"]["code"], "yes")
        self.assertNotIn("set", llm.labels)                                  # no model calls after the quota is exhausted

    def test_schemas_passed_to_model(self):
        llm = FakeLLM(self.text)
        run(REQ, settings=settings(), llm=llm)
        self.assertTrue(all(s is not None for s in llm.schemas))

    def test_chunked_segmentation(self):
        doc = load_document(REQ)
        llm = FakeLLM(doc.text)
        segs, meta = segment(doc, llm, chunk_chars=3000)
        self.assertGreater(meta["parts"], 1)
        self.assertTrue(all(lb.startswith("segment ") for lb in llm.labels))
        self.assertEqual([s.doc_id for s in segs if s.doc_id], ["Ф-1", "Ф-2", "Ф-3", "Ф-4"])

    def test_truncated_segmentation_is_split_not_dropped(self):
        doc = load_document(REQ)

        class Trunc(FakeLLM):
            def generate_json(self, system, prompt, **kw):
                if kw.get("label", "").startswith("segment") and prompt.count("\n") > 120:
                    self.calls += 1
                    raise LLMTruncatedError("truncated")
                return super().generate_json(system, prompt, **kw)
        segs, meta = segment(doc, Trunc(doc.text))
        self.assertEqual(meta["method"], "llm")
        self.assertGreaterEqual(meta["parts"], 2)
        self.assertIn("Ф-1", [s.doc_id for s in segs])

    def test_large_doc_context_window(self):
        doc = load_document(REQ)
        segs, _ = segment(doc, FakeLLM(doc.text))
        target = next(s for s in segs if s.doc_id == "Ф-3")
        ctx, excerpt = context_for(doc, [target], budget=6000)
        self.assertTrue(excerpt)
        self.assertIn("Document outline", ctx)
        self.assertIn("Ф-3", ctx)
        self.assertIn("[...]", ctx)
        full, ex2 = context_for(doc, [target], budget=10**6)
        self.assertFalse(ex2)
        self.assertEqual(full, doc.text)


# --------------------------------------------------------------------------- LLM client
class ClientTests(unittest.TestCase):
    def test_model_fallback(self):
        c = bare_client(model="gone-model", model_fallbacks=("good-model",))
        seen = []

        def call_once(system, prompt, max_tokens, schema):
            seen.append(c.model)
            if c.model == "gone-model":
                raise ApiError(404, "models/gone-model is not found for API version v1beta")
            return '{"ok": 1}', "STOP"
        c._call_once = call_once
        self.assertEqual(c.generate_json("s", "p", label="t"), {"ok": 1})
        self.assertEqual(seen, ["gone-model", "good-model"])
        self.assertEqual(c.model, "good-model")
        self.assertEqual(c.switches[0]["kind"], "unavailable")

    def test_all_models_unavailable_is_config_error(self):
        from reqcheck.llm import LLMConfigError
        c = bare_client(model="a", model_fallbacks=("b",))
        c._call_once = lambda *a: (_ for _ in ()).throw(ApiError(429, "RESOURCE_EXHAUSTED quota limit: 0"))
        with self.assertRaises(LLMConfigError):
            c.generate_json("s", "p")

    def test_daily_quota_switches_to_next_model(self):
        c = bare_client(model="busy", model_fallbacks=("spare",))
        body = ("429 RESOURCE_EXHAUSTED {'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', "
                "'quotaValue': '20', 'model': 'busy'}")

        def call_once(system, prompt, max_tokens, schema):
            if c.model == "busy":
                raise ApiError(429, body)
            c.models_used.append(c.model)
            return '{"ok": 1}', "STOP"
        c._call_once = call_once
        self.assertEqual(c.generate_json("s", "p"), {"ok": 1})
        self.assertEqual(c.model, "spare")
        self.assertEqual(c.switches[0]["kind"], "quota")
        self.assertIn("GenerateRequestsPerDayPerProjectPerModel-FreeTier", c.switches[0]["details"])
        self.assertIn("limit 20", c.switches[0]["details"])
        self.assertNotIn("model", c.switches[0]["details"])                # never trust the model name in the body

    def test_daily_quota_on_all_models_is_quota_error(self):
        from reqcheck.llm import LLMQuotaError
        c = bare_client(model="a", model_fallbacks=("b",))
        c._call_once = lambda *a: (_ for _ in ()).throw(
            ApiError(429, "RESOURCE_EXHAUSTED quota GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
        with self.assertRaises(LLMQuotaError) as cm:
            c.generate_json("s", "p")
        self.assertIn("every configured model", str(cm.exception))
        self.assertIn("a:", str(cm.exception))
        self.assertIn("b:", str(cm.exception))

    def test_overload_switches_after_retries(self):
        c = bare_client(model="hot", model_fallbacks=("cool",), max_retries=5)
        seen = []

        def call_once(system, prompt, max_tokens, schema):
            seen.append(c.model)
            if c.model == "hot":
                raise ApiError(503, "UNAVAILABLE. This model is currently experiencing high demand.")
            return '{"ok": 1}', "STOP"
        c._call_once = call_once
        with mock.patch("reqcheck.llm.time.sleep"):
            self.assertEqual(c.generate_json("s", "p"), {"ok": 1})
        self.assertEqual(seen, ["hot", "hot", "hot", "cool"])               # 1 call + 2 retries, then switch
        self.assertEqual(c.switches[0]["kind"], "overloaded")

    def test_overload_on_last_model_keeps_retrying(self):
        c = bare_client(model="only", model_fallbacks=(), max_retries=3)
        n = {"i": 0}

        def call_once(*a):
            n["i"] += 1
            if n["i"] < 4:
                raise ApiError(503, "high demand")
            return '{"ok": 2}', "STOP"
        c._call_once = call_once
        with mock.patch("reqcheck.llm.time.sleep"):
            self.assertEqual(c.generate_json("s", "p"), {"ok": 2})

    def test_schema_rejected_then_disabled(self):
        c = bare_client()
        schemas = []

        def call_once(system, prompt, max_tokens, schema):
            schemas.append(c.schema_enabled)
            if c.schema_enabled:
                raise ApiError(400, "Invalid JSON payload: response_schema unsupported")
            return '{"a": 1}', "STOP"
        c._call_once = call_once
        self.assertEqual(c.generate_json("s", "p", schema={"type": "OBJECT"}), {"a": 1})
        self.assertEqual(schemas, [True, False])

    def test_truncation_not_retried_with_same_prompt(self):
        c = bare_client()
        c._call_once = lambda *a: ('{"reviews": [{"req_id": "R-0', "MAX_TOKENS")
        with self.assertRaises(LLMTruncatedError):
            c.generate_json("s", "p")
        self.assertEqual(c.calls, 1)

    def test_budget(self):
        c = bare_client(max_calls=1)
        c._call_once = lambda *a: ('{"a": 1}', "STOP")
        c.generate_json("s", "p1")
        with self.assertRaises(LLMBudgetError):
            c.generate_json("s", "p2")

    def test_cache_roundtrip_keeps_model_version(self):
        with tempfile.TemporaryDirectory() as d:
            c = bare_client(use_cache=True, cache_dir=Path(d))
            c.model_version = "m-001"
            c._call_once = lambda *a: ('{"a": 2}', "STOP")
            c.generate_json("s", "p")
            c2 = bare_client(use_cache=True, cache_dir=Path(d))
            c2._call_once = lambda *a: self.fail("the answer must come from the cache")
            self.assertEqual(c2.generate_json("s", "p"), {"a": 2})
            self.assertEqual(c2.cache_hits, 1)
            self.assertEqual(c2.model_version, "m-001")


# --------------------------------------------------------------------------- CLI
class CliTests(unittest.TestCase):
    def test_positional_args_and_json(self):
        text = load_document(REQ).text
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("reqcheck.pipeline.GeminiClient", lambda s: FakeLLM(text)), \
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            out, js = Path(d) / "sub" / "report.md", Path(d) / "r.json"
            rc = cli.main([str(REQ), str(out), "--json", str(js)])
            self.assertEqual(rc, 0)
            self.assertIn("## 6. Итог", out.read_text(encoding="utf-8"))
            self.assertIn("segments", json.loads(js.read_text(encoding="utf-8")))

    def test_partial_exit_code(self):
        text = load_document(REQ).text
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("reqcheck.pipeline.GeminiClient",
                           lambda s: FakeLLM(text, quota_after_reviews=0, skip_once=False)), \
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            out = Path(d) / "report.md"
            self.assertEqual(cli.main(["-i", str(REQ), "-o", str(out)]), 3)
            self.assertTrue(out.exists())                                    # the report exists even when the quota runs out

    def test_missing_args(self):
        with self.assertRaises(SystemExit):
            cli.main([str(REQ)])


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- localisation and jury command
class LanguageTests(unittest.TestCase):
    def test_english_report(self):
        import re
        text = load_document(REQ).text
        out = run(REQ, settings=settings(report_lang="en"), llm=FakeLLM(text))
        md = out.markdown
        for h in ["## 1. Run passport", "## 2. How the agent segmented the requirements",
                  "## 3. Review of each requirement", "## 4. Review of the requirement set as a whole",
                  "## 5. Summary", "## 6. Conclusion"]:
            self.assertIn(h, md)
        self.assertEqual(out.result["passport"]["report_lang"], "en")
        # Cyrillic may only appear in verbatim document quotes / document-derived data, never in report labels
        doc_text = load_document(REQ).text
        leaked = [w for line in md.splitlines() for w in re.findall(r"[А-Яа-яЁё]{4,}", line) if w not in doc_text]
        self.assertEqual(leaked, [], "Russian labels leaked into the English report")

    def test_default_language_is_russian(self):
        out = run(REQ, settings=settings(), llm=FakeLLM(load_document(REQ).text))
        self.assertIn("## 1. Паспорт прогона", out.markdown)
        self.assertEqual(out.result["passport"]["report_lang"], "ru")

    def test_i18n_tables_have_same_keys(self):
        from reqcheck.i18n import STRINGS
        self.assertEqual(set(STRINGS["ru"]), set(STRINGS["en"]))

    def test_cli_lang_flag(self):
        text = load_document(REQ).text
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("reqcheck.pipeline.GeminiClient", lambda s: FakeLLM(text)), \
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            out = Path(d) / "report.md"
            self.assertEqual(cli.main(["--input", str(REQ), "--output", str(out), "--lang", "en"]), 0)
            self.assertIn("## 6. Conclusion", out.read_text(encoding="utf-8"))

    def test_jury_command_runs_from_repo_root(self):
        """`python main.py --input docs/requirements.md --output report.md` must be a valid command.
        Without a key it must fail fast and clearly (exit code 2), without touching the network."""
        import subprocess
        import sys
        env = {**os.environ, "GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([sys.executable, "main.py", "--input", "docs/requirements.md",
                                "--output", str(Path(d) / "report.md")],
                               cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("GEMINI_API_KEY", p.stderr)


# --------------------------------------------------------------------------- severity policy and evaluation
class PolicyAndEvalTests(unittest.TestCase):
    def test_confirmed_contradiction_and_unverifiable_become_critical(self):
        from reqcheck.pipeline import apply_severity_policy
        mk = lambda **kw: Finding(**{**dict(scope="set", criterion="CONTRADICTION", severity="major", quote="q",
                                             explanation="e", suggestion="s"), **kw})
        both = mk(related_lines=(40, 40))
        one_side = mk()                                                     # second place not confirmed
        unver = mk(scope="req", criterion="UNVERIFIABLE", req_id="R-001")
        rule = mk(related_lines=(1, 1), source="rule")                      # rules keep their severity
        n = apply_severity_policy([both, one_side, unver, rule])
        self.assertEqual(n, 2)
        self.assertEqual([both.severity, one_side.severity, unver.severity, rule.severity],
                         ["critical", "major", "critical", "major"])
        self.assertTrue(both.policy_note)

    def test_policy_can_be_disabled(self):
        text = load_document(REQ).text
        r = run(REQ, settings=settings(severity_floor=False), llm=FakeLLM(text)).result
        self.assertIsNone(r["passport"]["severity_policy_raised"])

    def test_switch_warning_is_localised(self):
        text = load_document(REQ).text
        llm = FakeLLM(text)
        llm.switches = [{"old": "a", "new": "b", "kind": "quota", "details": "limit 20"}]
        r = run(REQ, settings=settings(), llm=llm).result
        self.assertTrue(any(w.startswith("У модели a исчерпана дневная квота") for w in r["warnings"]))

    def test_eval_script(self):
        import subprocess
        import sys
        text = load_document(REQ).text
        with tempfile.TemporaryDirectory() as d:
            js = Path(d) / "run.json"
            js.write_text(json.dumps(run(REQ, settings=settings(), llm=FakeLLM(text)).result, ensure_ascii=False),
                          encoding="utf-8")
            p = subprocess.run([sys.executable, "scripts/eval_report.py", str(js)], cwd=ROOT,
                               capture_output=True, text=True, timeout=60)
        self.assertIn("recall", p.stdout)
        self.assertIn("[+] E01", p.stdout)                                  # Ф-3 vs Ф-4 found by the stub
        self.assertIn("[+] E09", p.stdout)                                  # found by deterministic rules
