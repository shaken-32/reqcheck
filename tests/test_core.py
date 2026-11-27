import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reqcheck import cli
from reqcheck.config import Settings
from reqcheck.document import Document, DocumentError, load_document
from reqcheck.llm import GeminiClient, LLMError, extract_json
from reqcheck.pipeline import run
from reqcheck.rules import rule_findings
from reqcheck.segmenter import doc_ids, segment
from tests.fake_llm import FakeLLM

ROOT = Path(__file__).resolve().parent.parent
REQ = ROOT / "docs" / "requirements.md"


def settings(**kw):
    base = dict(api_key="x", model="fake-model", temperature=0.0, requests_per_minute=1000, batch_size=6,
                max_doc_chars=300000, use_cache=False, cache_dir=Path(tempfile.gettempdir()) / "rc", max_retries=0)
    base.update(kw)
    return Settings(**base)


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.doc = load_document(REQ)

    def test_find_ignores_markup(self):
        loc = self.doc.find("Ф-3 Когда расходы переходят от суммы ниже порога")
        self.assertIsNotNone(loc)
        self.assertIn("Ф-3", self.doc.lines[loc[0] - 1])

    def test_find_table_cells_joined(self):
        self.assertIsNotNone(self.doc.find("Расходы 48 500 ₸, порог 50 000 ₸ Провести покупку на 1 500 ₸"))

    def test_find_rejects_fake(self):
        self.assertIsNone(self.doc.find("этого текста нет в документе"))
        self.assertIsNone(self.doc.find("ab"))

    def test_near_prefers_range(self):
        # "Учебный контур" occurs on several lines; near selects the right occurrence
        hits = [i for i, l in enumerate(self.doc.lines, 1) if "Учебный контур" in l]
        self.assertGreaterEqual(len(hits), 2)
        self.assertEqual(self.doc.find("Учебный контур", near=(hits[1], hits[1])), (hits[1], hits[1]))
        self.assertEqual(self.doc.find("Учебный контур"), (hits[0], hits[0]))

    def test_ids(self):
        ids = [d for d, _ in doc_ids(self.doc)]
        self.assertEqual(ids, ["Ф-1", "Ф-2", "Ф-3", "Ф-4"])

    def test_unsupported_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.xyz"
            p.write_text("x" * 100)
            with self.assertRaises(DocumentError):
                load_document(p)
            e = Path(d) / "e.md"
            e.write_text("   ")
            with self.assertRaises(DocumentError):
                load_document(e)

    def test_docx(self):
        from docx import Document as Docx
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.docx"
            dd = Docx()
            dd.add_heading("Требования к системе", 1)
            dd.add_paragraph("Система должна отправлять уведомление клиенту в течение одной минуты после события.")
            t = dd.add_table(rows=2, cols=2)
            t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Поле", "Значение"
            t.rows[1].cells[0].text, t.rows[1].cells[1].text = "Порог", "от 1 000 до 1 000 000"
            dd.save(p)
            doc = load_document(p)
            self.assertEqual(doc.title, "Требования к системе")
            self.assertIsNotNone(doc.find("Порог от 1 000 до 1 000 000"))


class RulesTests(unittest.TestCase):
    def test_real_doc(self):
        doc = load_document(REQ)
        fs = rule_findings(doc, [])
        quotes = " | ".join(f.quote for f in fs)
        self.assertIn("Да / Нет", quotes)
        self.assertIn("заполняются тестировщиками", quotes)
        self.assertIn("не заполнен", quotes)
        for f in fs:
            self.assertIsNotNone(doc.find(f.quote), f.quote)

    def test_gaps_and_dups_and_vague(self):
        text = ("# Док\n* **Ф-1.** Система должна быстро работать и т. д.\n* **Ф-3.** Второе требование документа.\n"
                "* **Ф-3.** Дубль идентификатора требования.\n")
        doc = Document("t.md", text)
        fs = rule_findings(doc, [])
        crits = {(f.criterion, f.quote) for f in fs}
        self.assertTrue(any(c == "TRACEABILITY" and q == "Ф-1" for c, q in crits))   # пропущен Ф-2
        self.assertTrue(any(c == "TRACEABILITY" and q == "Ф-3" for c, q in crits))   # дубль
        self.assertTrue(any(c == "AMBIGUITY" and q.lower() == "быстро" for c, q in crits))


class LLMTests(unittest.TestCase):
    def test_extract_json(self):
        self.assertEqual(extract_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(extract_json('Вот ответ: {"a": [1, 2]} конец'), {"a": [1, 2]})
        with self.assertRaises(ValueError):
            extract_json("нет json")
        with self.assertRaises(ValueError):
            extract_json("[1, 2]")

    def test_classify(self):
        class E(Exception):
            def __init__(self, code, msg):
                super().__init__(msg)
                self.code = code
        c = GeminiClient._classify
        self.assertEqual(c(E(400, "API key not valid. Please pass a valid API key."))[0], "config")
        self.assertEqual(c(E(403, "PERMISSION_DENIED"))[0], "config")
        self.assertEqual(c(E(404, "models/foo is not found"))[0], "model")
        self.assertEqual(c(E(429, "RESOURCE_EXHAUSTED ... Please retry in 12.5s"))[0], "retry")
        self.assertAlmostEqual(c(E(429, "RESOURCE_EXHAUSTED Please retry in 12.5s"))[1], 13.5)
        self.assertEqual(c(E(429, "RESOURCE_EXHAUSTED quota PerDay exceeded"))[0], "quota")
        self.assertEqual(c(E(503, "UNAVAILABLE"))[0], "overloaded")
        self.assertEqual(c(TimeoutError("t"))[0], "retry")
        self.assertEqual(c(ValueError("???"))[0], "fatal")

    def test_no_key(self):
        with self.assertRaises(Exception) as cm:
            GeminiClient(settings(api_key=""))
        self.assertIn("API key", str(cm.exception))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.text = load_document(REQ).text

    def test_segmentation_guards(self):
        doc = load_document(REQ)
        segs, meta = segment(doc, FakeLLM(doc.text))
        ids = [s.doc_id for s in segs if s.doc_id]
        self.assertEqual(ids, ["Ф-1", "Ф-2", "Ф-3", "Ф-4"])        # Ф-4 added by coverage guard, Ф-2 fixed
        self.assertEqual(meta["added_by_coverage"], 1)
        self.assertEqual(meta["fixed"], 1)
        self.assertEqual(meta["dropped"], 1)                         # fabricated entry discarded
        self.assertEqual([s.rid for s in segs], [f"R-{i:03d}" for i in range(1, len(segs) + 1)])
        self.assertEqual([s.line_start for s in segs], sorted(s.line_start for s in segs))

    def test_full_run(self):
        out = run(REQ, settings=settings(), llm=FakeLLM(self.text))
        r, md = out.result, out.markdown
        # report structure per the brief, section 6 (default language: ru)
        for h in ["## 1. Паспорт прогона", "## 2. Как агент нарезал требования", "## 3. Проверка каждого требования",
                  "## 4. Проверка всего набора требований", "## 5. Сводка", "## 6. Итог"]:
            self.assertIn(h, md)
        self.assertIn("fake-model", md)
        self.assertEqual(r["verdict"]["code"], "no")
        self.assertEqual(r["unchecked"], {})                         # requirement missed by the model was re-requested
        fids = [f["fid"] for f in r["findings"]]
        self.assertEqual(len(fids), len(set(fids)))
        doc = load_document(REQ)
        for f in r["findings"]:                                      # every quote really exists in the document
            self.assertIsNotNone(doc.find(f["quote"]), f["quote"])
            self.assertIsNotNone(f["lines"])
        self.assertGreaterEqual(r["dropped"]["count"], 2)            # req and set hallucinations discarded
        con = [f for f in r["findings"] if f["criterion"] == "CONTRADICTION" and f["source"] == "llm"]
        self.assertEqual(len(con), 1)
        self.assertEqual(con[0]["scope"], "set")
        self.assertNotIn("R-999", con[0]["req_ids"])
        self.assertIsNotNone(con[0]["related_lines"])
        self.assertTrue(any(f["severity"] == "critical" and f["criterion"] == "UNVERIFIABLE" for f in r["findings"]))
        self.assertTrue(r["verdict"]["priority"])
        json.dumps(r, ensure_ascii=False)                            # result is serialisable (needed for the DB)

    def test_review_failure_is_reported_not_hidden(self):
        out = run(REQ, settings=settings(batch_size=100), llm=FakeLLM(self.text, fail_review=True))
        self.assertTrue(out.result["unchecked"])
        self.assertIn("Не проверено", out.markdown)
        self.assertNotEqual(out.result["verdict"]["code"], "yes")

    def test_cli_without_key_exit_code(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}):
            rc = cli.main(["-i", str(REQ), "-o", str(Path(d) / "r.md")])
            self.assertEqual(rc, 2)

    def test_cli_missing_file(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            self.assertEqual(cli.main(["-i", "/no/such.md", "-o", "/tmp/r.md"]), 2)


if __name__ == "__main__":
    unittest.main()
