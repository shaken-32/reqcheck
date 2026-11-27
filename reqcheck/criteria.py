"""Requirement quality rubric.

Sources (see the hackathon brief): ISO/IEC/IEEE 29148:2018, 5.2.5 (characteristics of individual
requirements) and 5.2.6 (characteristics of a set of requirements); IEEE Std 830-1998, 4.3.
The "std" field names the characteristic in those standards. Names and descriptions are given in
Russian and English; the report language decides which one is shown (see i18n.py).
"""
from __future__ import annotations

from . import i18n

CRITERIA: dict[str, dict[str, str]] = {
    "AMBIGUITY": {
        "std": "Unambiguous (29148 5.2.5; IEEE 830 4.3.2)",
        "name_ru": "Неоднозначность", "name_en": "Ambiguity",
        "desc_ru": "формулировку можно понять двумя и более способами: расплывчатые слова, неопределённые термины "
                   "и границы, неясный субъект или момент времени.",
        "desc_en": "the statement can be read in two or more ways: vague words, undefined terms or boundaries, "
                   "unclear actor or point in time.",
    },
    "UNVERIFIABLE": {
        "std": "Verifiable (29148 5.2.5; IEEE 830 4.3.6)",
        "name_ru": "Непроверяемость", "name_en": "Unverifiable",
        "desc_ru": "нет измеримого критерия, по которому можно однозначно сказать «выполнено / не выполнено»; по "
                   "формулировке нельзя написать тест.",
        "desc_en": "no measurable criterion to decide pass/fail unambiguously; a test cannot be written from the "
                   "statement.",
    },
    "INCOMPLETE": {
        "std": "Complete (29148 5.2.5, 5.2.6; IEEE 830 4.3.3)",
        "name_ru": "Неполнота", "name_en": "Incomplete",
        "desc_ru": "не хватает данных для реализации или проверки: условий, границ, ролей, форматов, обработки "
                   "исключительных случаев, значений по умолчанию; раздел шаблона не заполнен.",
        "desc_en": "information needed to implement or verify is missing: conditions, boundaries, roles, formats, "
                   "exception handling, defaults; a template section is not filled in.",
    },
    "NON_ATOMIC": {
        "std": "Singular (29148 5.2.5)",
        "name_ru": "Составное требование", "name_en": "Not singular",
        "desc_ru": "в одном пункте объединено несколько независимо проверяемых требований.",
        "desc_en": "several independently verifiable requirements are combined in one item.",
    },
    "IMPL_BIAS": {
        "std": "Appropriate (29148 5.2.5)",
        "name_ru": "Лишнее проектное решение", "name_en": "Design constraint",
        "desc_ru": "требование диктует, КАК реализовать (имена классов, полей, технологии), хотя должно описывать, "
                   "ЧТО нужно; либо требование не относится к уровню данного документа.",
        "desc_en": "the requirement dictates HOW to implement (class/field names, technologies) instead of WHAT is "
                   "needed, or does not belong to the level of this document.",
    },
    "INFEASIBLE": {
        "std": "Feasible (29148 5.2.5, 5.2.6)",
        "name_ru": "Нереализуемость", "name_en": "Infeasible",
        "desc_ru": "требование невозможно или нерационально выполнить в заданных рамках.",
        "desc_en": "the requirement cannot be met, or is unreasonable to meet, within the given constraints.",
    },
    "INCORRECT": {
        "std": "Correct (29148 5.2.5; IEEE 830 4.3.1)",
        "name_ru": "Некорректность", "name_en": "Incorrect",
        "desc_ru": "ошибка по существу: неверная арифметика, несовместимые типы или единицы, нарушение "
                   "общепринятых правил (например, изменение состояния через GET).",
        "desc_en": "substantive error: wrong arithmetic, incompatible types or units, violation of common rules "
                   "(e.g. changing state via GET).",
    },
    "CONTRADICTION": {
        "std": "Consistent (29148 5.2.6; IEEE 830 4.3.4)",
        "name_ru": "Противоречие", "name_en": "Contradiction",
        "desc_ru": "два места документа (или две части одного пункта) несовместимы: нельзя выполнить оба.",
        "desc_en": "two places in the document (or two parts of one item) are incompatible: both cannot be met.",
    },
    "GAP": {
        "std": "Complete set (29148 5.2.6; IEEE 830 4.3.3)",
        "name_ru": "Пропуск", "name_en": "Gap",
        "desc_ru": "в наборе отсутствует требование, сценарий или раздел, который необходим (нефункциональные "
                   "требования, обработка ошибок, безопасность, откат и т. п.).",
        "desc_en": "a necessary requirement, scenario or section is missing from the set (non-functional "
                   "requirements, error handling, security, rollback, etc.).",
    },
    "TERMINOLOGY": {
        "std": "Consistent / Comprehensible (29148 5.2.6)",
        "name_ru": "Несогласованная терминология", "name_en": "Inconsistent terminology",
        "desc_ru": "один и тот же объект называется по-разному либо один термин используется в разных смыслах.",
        "desc_en": "the same thing is named differently, or one term is used with different meanings.",
    },
    "TRACEABILITY": {
        "std": "Traceable (IEEE 830 4.3.8)",
        "name_ru": "Нарушена трассируемость", "name_en": "Not traceable",
        "desc_ru": "нет связи цель → требование → критерий приёмки / интерфейс; требование не покрыто проверкой "
                   "или ссылается на отсутствующее.",
        "desc_en": "no link goal → requirement → acceptance criterion / interface; the requirement is not covered "
                   "by a check or refers to something missing.",
    },
    "OTHER": {
        "std": "-",
        "name_ru": "Прочее", "name_en": "Other",
        "desc_ru": "дефект, не попадающий в другие категории.",
        "desc_en": "a defect that does not fit the other categories.",
    },
}

# Codes allowed at the "each requirement" and "whole set" stages
REQ_CODES = ["AMBIGUITY", "UNVERIFIABLE", "INCOMPLETE", "NON_ATOMIC", "IMPL_BIAS",
             "INFEASIBLE", "INCORRECT", "CONTRADICTION", "OTHER"]
SET_CODES = ["CONTRADICTION", "GAP", "TERMINOLOGY", "TRACEABILITY", "INCOMPLETE",
             "UNVERIFIABLE", "INCORRECT", "INFEASIBLE", "AMBIGUITY", "OTHER"]

SEVERITIES = ("critical", "major", "minor")
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}

# Order in which defects go to "fix first"
CRITICAL_PRIORITY = ["CONTRADICTION", "INCOMPLETE", "GAP", "UNVERIFIABLE", "INCORRECT",
                     "INFEASIBLE", "AMBIGUITY", "TRACEABILITY", "NON_ATOMIC",
                     "IMPL_BIAS", "TERMINOLOGY", "OTHER"]

KINDS = ["functional", "nonfunctional", "data", "integration", "ui", "process", "api", "acceptance", "other"]


def crit_name(code: str) -> str:
    c = CRITERIA.get(code, CRITERIA["OTHER"])
    return c.get(f"name_{i18n.current()}") or c["name_en"]


def crit_desc(code: str) -> str:
    c = CRITERIA.get(code, CRITERIA["OTHER"])
    return c.get(f"desc_{i18n.current()}") or c["desc_en"]


def sev_label(sev: str) -> str:
    return i18n.t(f"sev.{sev}")


def kind_label(kind: str) -> str:
    return i18n.t(f"kind.{kind}") if kind in KINDS else kind


def rubric_text(codes: list[str]) -> str:
    """Rubric for the system prompt (always English: prompts are English)."""
    return "\n".join(f"- {c} ({CRITERIA[c]['name_en']}; {CRITERIA[c]['std']}): {CRITERIA[c]['desc_en']}"
                     for c in codes)
