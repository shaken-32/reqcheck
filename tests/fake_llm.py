"""Model stub for tests: exercises the agent logic without network access or an API key.

The test document is Russian, so quotes and fixtures below are Russian text (test data)."""
import json
import re

from reqcheck.llm import LLMError, LLMQuotaError
from reqcheck.prompts import REQ_BEGIN, REQ_END


def _clean(line):
    return re.sub(r"^\s*[*+-]\s+", "", line).replace("**", "").strip()


class FakeLLM:
    model = "fake-model"
    requested_model = "fake-model"
    model_version = "fake-model-001"
    schema_used = True

    def __init__(self, doc_text, fail_review=False, skip_once=True, quota_after_reviews=None,
                 verify_reject_contains=None):
        self.doc_lines = doc_text.split("\n")
        self.calls = 0
        self.cache_hits = 0
        self.retries = 0
        self.model_notes = []
        self.fail_review = fail_review
        self.skip_once = skip_once
        self._skipped = False
        self.quota_after_reviews = quota_after_reviews
        self.reviews_done = 0
        self.verify_reject_contains = verify_reject_contains
        self.labels = []
        self.schemas = []

    def generate_json(self, system, prompt, *, max_output_tokens=8192, label="", schema=None):
        self.calls += 1
        self.labels.append(label)
        self.schemas.append(schema)
        if label.startswith("segment"):
            return self._segment()
        if label.startswith("review"):
            if self.fail_review:
                raise LLMError("service unavailable")
            if self.quota_after_reviews is not None and self.reviews_done >= self.quota_after_reviews:
                raise LLMQuotaError("Daily quota exhausted (test)")
            self.reviews_done += 1
            return self._review(prompt)
        if label == "set":
            return self._set()
        if label.startswith("verify"):
            return self._verify(prompt)
        raise AssertionError(label)

    def _verify(self, prompt):
        items = json.loads(prompt.split(REQ_BEGIN)[-1].split(REQ_END)[0])
        out = []
        for it in items:
            if self.verify_reject_contains and self.verify_reject_contains in (it.get("related_quote") or ""):
                out.append({"id": it["id"], "verdict": "reject", "reason": "clarified elsewhere (test)"})
            elif it["criterion"] == "NON_ATOMIC":
                out.append({"id": it["id"], "verdict": "downgrade", "severity": "minor", "reason": "minor issue (test)"})
            elif it["criterion"] == "UNVERIFIABLE":
                # an attempt to RAISE the severity must be ignored
                out.append({"id": it["id"], "verdict": "downgrade", "severity": "critical", "reason": "x"})
            else:
                out.append({"id": it["id"], "verdict": "confirm", "reason": "correct"})
        return {"decisions": out}

    def _segment(self):
        reqs = []
        for line in self.doc_lines:
            m = re.match(r"^\*\s+\*\*(Ф-(\d))\.\*\*", line)
            if m:
                if m.group(1) == "Ф-4":
                    continue  # the model "missed" Ф-4 -> the ID coverage guard must add it
                quote = _clean(line)
                if m.group(1) == "Ф-2":
                    quote = "Месяц определяется по ДАТЕ (distorted quote not present in the document)"
                reqs.append({"doc_id": m.group(1), "kind": "functional", "summary": "functional", "quote": quote})
            elif line.startswith("Сервис передаёт push"):
                reqs.append({"doc_id": None, "kind": "nonfunctional", "summary": "response time NFR",
                             "quote": line.strip()})
            elif line.startswith("| Расходы"):
                reqs.append({"doc_id": None, "kind": "acceptance", "summary": "acceptance",
                             "quote": " ".join(c.strip() for c in line.strip("|").split("|"))})
        reqs.append({"doc_id": None, "kind": "other", "summary": "fabricated", "quote": "This text is not in the document at all"})
        return {"requirements": reqs}

    def _review(self, prompt):
        payload = prompt.split(REQ_BEGIN)[-1].split(REQ_END)[0]
        batch = json.loads(payload)
        if self.skip_once and not self._skipped and len(batch) > 1:
            self._skipped = True
            batch = batch[:-1]  # the model "forgot" the last requirement
        reviews = []
        for i, item in enumerate(batch):
            findings = []
            q = item["quote"]
            if "максимум один" in q:
                findings.append({"criterion": "NON_ATOMIC", "severity": "major",
                                 "quote": "максимум один такой push за календарный месяц",
                                 "explanation": "Two requirements in one item.", "suggestion": "Split it."})
            if "в течение минуты" in q:
                findings.append({"criterion": "unverifiable", "severity": "КРИТИЧНО",
                                 "quote": "в течение минуты", "explanation": "No percentile or measurement point.",
                                 "suggestion": "Specify p95 and the measurement point."})
            if i == 0:
                findings.append({"criterion": "AMBIGUITY", "severity": "minor", "quote": "hallucinated quote xyz",
                                 "explanation": "x", "suggestion": "y"})
            reviews.append({"req_id": item["req_id"], "findings": findings})
        return {"reviews": reviews}

    def _set(self):
        return {"findings": [
            {"criterion": "CONTRADICTION", "severity": "critical",
             "quote": "максимум один такой push за календарный месяц",
             "related_quote": "следующее достижение вызывает push независимо от истории предыдущей настройки",
             "req_ids": ["R-001", "R-999"], "explanation": "Ф-3 contradicts Ф-4.", "suggestion": "Clarify."},
            {"criterion": "GAP", "severity": "major", "quote": "fabricated set quote",
             "explanation": "x", "suggestion": "y"},
        ]}
