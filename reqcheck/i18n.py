"""Report localisation.

The hackathon brief (section 6) requires the report in Russian, so ``ru`` is the default.
``en`` is available via ``--lang en`` / ``REPORT_LANG=en``. Only user-facing report text is
localised; code, logs and CLI messages are in English.

The active language is stored in a ContextVar, so concurrent web runs in different threads
do not interfere with each other.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

LANGS = ("ru", "en")
DEFAULT_LANG = "ru"
_LANG: ContextVar[str] = ContextVar("reqcheck_lang", default=DEFAULT_LANG)


def norm_lang(value: str | None) -> str:
    v = (value or "").strip().lower()[:2]
    return v if v in LANGS else DEFAULT_LANG


def current() -> str:
    return _LANG.get()


@contextmanager
def use(lang: str):
    token = _LANG.set(norm_lang(lang))
    try:
        yield
    finally:
        _LANG.reset(token)


def t(key: str, /, **kw) -> str:
    table = STRINGS.get(current(), STRINGS[DEFAULT_LANG])
    text = table.get(key) or STRINGS["en"].get(key) or key
    return text.format(**kw) if kw else text


# Language the model must write explanations / suggestions / summaries in.
OUTPUT_LANGUAGE = {"ru": "Russian", "en": "English"}

STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        # severities
        "sev.critical": "критично", "sev.major": "существенно", "sev.minor": "незначительно",
        "sevmark.critical": "К", "sevmark.major": "С", "sevmark.minor": "Н",
        # kinds
        "kind.functional": "функциональное", "kind.nonfunctional": "нефункциональное", "kind.data": "данные",
        "kind.integration": "интеграция", "kind.ui": "UI", "kind.process": "процесс", "kind.api": "API",
        "kind.acceptance": "приёмка", "kind.other": "прочее",
        # locations
        "loc.line": "строка {a}", "loc.lines": "строки {a}-{b}", "loc.page": "стр. {p}", "loc.document": "документ",
        # report
        "r.title": "Отчёт о проверке документа требований",
        "r.intro": "Статическая проверка (ревью) формулировок до разработки. Отчёт сформирован автоматически агентом "
                   "по критериям ISO/IEC/IEEE 29148:2018 (п. 5.2.5, 5.2.6) и IEEE Std 830-1998 (п. 4.3).",
        "r.s1": "1. Паспорт прогона", "r.param": "Параметр", "r.value": "Значение",
        "p.document": "Проверяемый документ", "p.document_v": "{title} (файл `{name}`)",
        "p.date": "Дата и время прогона", "p.model": "Модель", "p.model_params": "Параметры модели",
        "p.model_params_v": "temperature={temp}, seed={seed}, структурированный вывод по JSON-схеме: {schema}",
        "p.version": "Версия агента", "p.format": "Формат и размер документа",
        "p.format_v": "{fmt}, {lines} строк, SHA-256 {sha}…", "p.seg": "Метод нарезки",
        "p.calls": "Обращений к модели", "p.calls_v": "{calls} (ответов из кэша: {hits}, повторов после сбоев: {retries})",
        "p.verify": "Самопроверка замечаний", "p.complete": "Полнота прогона",
        "p.complete_yes": "все проверки выполнены",
        "p.complete_no": "НЕПОЛНЫЙ: часть проверок не выполнена (см. предупреждения)",
        "p.duration": "Длительность прогона", "p.duration_v": "{s} с",
        "p.report_lang": "Язык отчёта", "yes": "да", "no": "нет",
        "p.model_version": " (версия по ответу API: {v})", "p.model_fallback": "; запрошена {m} (см. предупреждения о смене модели)",
        "p.models_used": "; ответы давали модели: {m}",
        "p.verify_off": "выключена",
        "p.verify_v": "проверено {checked}: подтверждено {confirmed}, понижена серьёзность {downgraded}, "
                      "отклонено {rejected}, оспорено (оставлено для человека) {disputed}",
        "r.warning": "Внимание: {w}",
        "r.s2": "2. Как агент нарезал требования",
        "r.s2_intro": "Выделено требований: **{n}**. Идентификатор в отчёте (R-NNN) присвоен агентом по порядку "
                      "следования в документе; если в документе номера не было, в колонке «ID в документе» стоит "
                      "прочерк, а привязкой служит дословная цитата.",
        "r.s2_cols": "| ID в отчёте | ID в документе | Тип | Краткая формулировка | Место | Цитата из документа |",
        "r.unseg": "Содержательные строки документа, не вошедшие в нарезку (служебные поля шаблона, заголовки "
                   "таблиц и примеры кода не считаются). Проверьте, нет ли среди них пропущенных требований:",
        "r.unseg_line": "строка {line}: {text}", "r.more": "… и ещё {n}",
        "r.s3": "3. Проверка каждого требования",
        "r.s3_intro": "Каждое требование проверено по свойствам отдельного требования (ISO/IEC/IEEE 29148:2018, "
                      "п. 5.2.5; IEEE 830-1998, п. 4.3). Сводная матрица, затем подробности по каждому пункту.",
        "r.mx_id": "ID", "r.mx_doc": "ID в док.", "r.mx_total": "Итог", "r.mx_unchecked": "не проверено",
        "r.mx_clean": "нарушений нет",
        "r.mx_legend": "В ячейке: число замечаний и худшая серьёзность (К - критично, С - существенно, "
                       "Н - незначительно).",
        "r.place": "Место: {loc}. Тип: {kind}.",
        "r.unchecked": "**Не проверено**: {reason}. Повторите прогон.",
        "r.no_findings": "Нарушений не найдено.",
        "f.rule": " (правило)", "f.where": "Где: {loc}. Свойство по стандарту: {std}.",
        "f.related": "Связанное место ({loc}):", "f.affected": "Затронутые требования: {ids}",
        "f.problem": "Проблема: {text}", "f.fix": "Как исправить: {text}",
        "f.policy": "Серьёзность: {note}",
        "policy.contradiction": "поднята до «критично» - два места документа несовместимы, оба выполнить нельзя "
                                "(ТЗ, п. 6: противоречивые формулировки - критичный дефект)",
        "policy.unverifiable": "поднята до «критично» - по формулировке нельзя написать тест с однозначным "
                               "результатом (ТЗ, п. 6: непроверяемые формулировки - критичный дефект)",
        "p.policy": "Политика серьёзности", "p.policy_on": "по п. 6 ТЗ: подтверждённые противоречия и "
                    "непроверяемые формулировки - критично (поднято: {n})", "p.policy_off": "как оценила модель",
        "f.verify_down": "Самопроверка: {note}", "f.verify_ok": "Самопроверка: замечание подтверждено.",
        "f.verify_disputed": "Самопроверка: {note}",
        "rv.disputed": "второй проход оспорил замечание, но обе цитаты подтверждены в документе - решение за "
                       "человеком. Довод второго прохода: {reason}",
        "r.s4": "4. Проверка всего набора требований",
        "r.s4_props": "Свойства набора требований (ISO/IEC/IEEE 29148:2018, п. 5.2.6; IEEE 830-1998, п. 4.3):",
        "r.s4_cols": "| Свойство набора | Источник | Результат | Замечания |",
        "r.set_failed": "**Проверка набора моделью не выполнена**: {reason}. Ниже только результаты "
                        "детерминированных проверок.",
        "r.set_clean": "Нарушений на уровне набора не найдено.",
        "sp.complete": "Полнота (complete)", "sp.consistent": "Согласованность (consistent)",
        "sp.feasible": "Реализуемость (feasible)", "sp.comprehensible": "Понятность (comprehensible)",
        "sp.validated": "Возможность валидации (able to be validated)", "sp.traceable": "Трассируемость (traceable)",
        "sp.violated": "нарушения: {sev}", "sp.unchecked": "не проверено моделью", "sp.clean": "нарушений не выявлено",
        "r.s5": "5. Сводка",
        "r.s5_reqs": "- Требований выделено: **{n}**; с нарушениями: **{bad}**; не проверено из-за сбоя: **{unchecked}**.",
        "r.s5_total": "- Нарушений всего: **{total}** (критично - {c}, существенно - {ma}, незначительно - {mi}); "
                      "из них по требованиям - {req}, по набору - {set}.",
        "r.s5_cols": "| Критерий | Нарушений |",
        "r.s5_crit": "Критичные дефекты (непроверяемые, противоречивые, неполные и иные формулировки, из-за которых "
                     "нельзя однозначно реализовать или протестировать требование):",
        "r.s5_nocrit": "- Критичных дефектов не найдено.",
        "r.s6": "6. Итог",
        "r.s6_q": "**Можно ли начинать разработку и тестирование по этому документу: {answer}.**",
        "r.s6_first": "Что исправить в первую очередь:",
        "r.appA": "Приложение А. Критерии проверки",
        "r.appA_cols": "| Критерий | Свойство в стандарте | Что считается нарушением |",
        "r.appB": "Приложение Б. Границы проверки",
        "r.appB_human": "- Замечания формирует языковая модель и детерминированные правила; перед исправлением "
                        "документа каждое замечание стоит подтвердить человеком.",
        "r.appB_dropped": "- Каждая цитата в замечаниях автоматически сверена с текстом документа; замечания с цитатой, "
                          "которой нет в документе, отбрасываются. Отброшено: **{n}**.",
        "r.appB_aligned": "- Цитат, выровненных по тексту документа (модель исказила цитату, место подтверждено по "
                          "началу и концу фрагмента; в отчёте показан дословный текст документа): **{n}**.",
        "r.appB_verify": "- Самопроверка: критичные и существенные замечания модели повторно оценены независимым "
                         "проходом. Отклонено как ложные срабатывания: **{n}**.",
        "r.appB_set": "набор",
        "r.appB_scope": "- Проверяются только формулировки; соответствие реализации и внешние системы не анализируются.",
        # verdict
        "v.no": "нет, не в текущем виде",
        "v.no_text": "В документе найдено критичных дефектов: {n}. Пока они не исправлены, требования нельзя "
                     "однозначно реализовать и протестировать: разработчики и тестировщики истолкуют их по-разному.",
        "v.incomplete": "определить нельзя (проверка неполная)",
        "v.incomplete_text": "Критичных дефектов не найдено, но часть проверок не выполнена из-за сбоя обращения к модели.",
        "v.conditional": "да, с оговорками",
        "v.conditional_text": "Критичных дефектов нет, но есть существенные замечания ({n}): их стоит закрыть до "
                              "начала разработки, чтобы избежать разночтений.",
        "v.yes": "да",
        "v.yes_text": "Критичных и существенных дефектов не найдено; оставшиеся замечания носят стилистический характер.",
        "v.also_incomplete": " Кроме того, проверка выполнена не полностью (часть требований не проверена или не "
                             "проверен набор).",
        # warnings
        "w.dropped": "Нарезка: отброшено записей модели с цитатой, которой нет в документе: {n}.",
        "w.coverage": "Нарезка: добавлено автоматически пунктов с идентификаторами, которые модель пропустила: {n}.",
        "w.unchecked": "Не удалось проверить требований: {n} (см. раздел 3).",
        "w.set_failed": "Проверка набора моделью не выполнена.",
        "w.aborted": "Обращения к модели остановлены: {reason}. Отчёт неполный; повторный прогон возьмёт уже "
                     "полученные ответы из кэша и допроверит остальное.",
        "w.model": "Модель: {note}.",
        "w.switch_quota": "У модели {old} исчерпана дневная квота ({details}); дальше использовалась {new}.",
        "w.switch_unavailable": "Модель {old} недоступна ключу ({details}); дальше использовалась {new}.",
        "w.switch_overloaded": "Модель {old} временно перегружена (503); дальше использовалась {new}.",
        "w.verify": "Самопроверка замечаний выполнена не полностью: {err}",
        "w.seg_fallback": "Нарезка моделью не удалась для строк {ranges} ({reason}); там использована резервная "
                          "нарезка по правилам: она может включать служебные строки шаблона.",
        # segmentation method
        "m.llm": "LLM (модель выделяет требования, затем сверка цитат с текстом и страховка по идентификаторам)",
        "m.mixed": "LLM, для части документа - резервная по правилам",
        "m.rule": "резервная, по правилам (модель недоступна)",
        "m.parts": "; документ нарезан по частям: {n}",
        # reviewer
        "rv.stopped": "проверка остановлена: {reason}",
        "rv.missing": "модель не вернула оценку этого требования",
        "rv.consecutive": "несколько запросов к модели подряд завершились ошибкой ({reason})",
        "rv.quote_missing": "цитата не найдена в документе",
        "rv.downgraded": "самопроверка понизила серьёзность с «{sev}»: {reason}",
        "rv.set_skipped": "не выполнена: {reason}",
        # rules
        "rule.vague_suggest": "Заменить на конкретное значение, условие или полный перечень.",
        "rule.etc": "перечисление без конца («и т. д.») делает состав требования неопределённым",
        "rule.open_list": "открытый список: не ясно, что именно входит в требование",
        "rule.if_needed": "условие «при необходимости» не определено: кто и по какому признаку решает",
        "rule.if_possible": "формулировка «по возможности» делает требование необязательным и непроверяемым",
        "rule.as_rule": "формулировка «как правило» допускает неопределённые исключения",
        "rule.subjective": "оценочное слово без измеримого значения",
        "rule.approx": "приблизительное значение вместо точного",
        "rule.limit": "предел не выражен числом",
        "rule.deadline": "срок не выражен числом",
        "rule.not_filled": "в документе прямо указано, что поле или раздел не заполнены",
        "rule.later": "раздел оставлен «на потом» и не содержит требований",
        "rule.placeholder": "заглушка в тексте",
        "rule.fill_suggest": "Заполнить раздел или явно указать, почему он не требуется.",
        "rule.yesno": "В документе {n} незаполненных ячеек вида «Да / Нет»: чек-лист ревью приведён «как в шаблоне», "
                    "решения не зафиксированы.",
        "rule.yesno_suggest": "Проставить отметки в чек-листе (Да / Нет / Не требуется) и заполнить примечания.",
        "rule.dup_id": "Идентификатор «{id}» используется повторно (строки {a} и {b}): ссылаться на конкретное "
                     "требование нельзя.",
        "rule.dup_id_suggest": "Присвоить уникальные идентификаторы.",
        "rule.gap_id": "В последовательности идентификаторов нет номеров: {missing}.",
        "rule.gap_id_suggest": "Проверить, не потеряно ли требование, либо объяснить пропуск в нумерации.",
        "rule.get": "Для операции, изменяющей данные (строка {line}: «{ev}»), указан метод GET. GET - безопасный метод "
                  "(RFC 9110, п. 9.2.1) и не должен менять состояние: повтор запроса, кэш или предзагрузка приведут "
                  "к непредусмотренному сохранению.",
        "rule.get_suggest": "Указать POST/PUT/PATCH для сохранения и при необходимости отдельный GET для чтения.",
        "rule.empty_table": "Таблица «{hdr}» не заполнена (строка {line} пустая).",
        "rule.empty_table_suggest": "Заполнить таблицу или указать, почему она не требуется.",
        "rule.dash": "Поле «{key}» не заполнено (стоит прочерк).",
        "rule.dash_suggest": "Указать значение или явно написать «не применяется» с причиной.",
        "rule.units": "В одном требовании к данным суммы хранятся в разных единицах ({cur}): «{minor}» и «{major}». "
                      "Сравнение расходов с порогом требует явного правила пересчёта и округления, иначе возможна "
                      "ошибка в 100 раз.",
        "rule.units_suggest": "Хранить все суммы в одной единице (например, в тиынах) или явно задать правило "
                              "пересчёта и округления.",
        "rule.status_undeclared": "Код {code} используется в тексте (строка {line}), но не описан среди статусов "
                                  "ответа (описаны: {declared}).",
        "rule.status_undeclared_suggest": "Добавить код {code} в раздел статусов с условием и телом ответа или "
                                          "убрать упоминание.",
        "rule.time_bound": "Ограничение «{q}» задано без статистики (например, p95 или доля событий), условий "
                           "нагрузки и точек замера: по нему нельзя однозначно решить, пройден тест или нет.",
        "rule.time_bound_suggest": "Указать перцентиль (например, p95 ≤ 60 с), нагрузку и точки начала/конца замера.",
        "rule.status_other": "Раздел статуса {code} (строка {line}) говорит, что возвращается {other}: описание "
                             "статуса противоречит самому коду.",
        "rule.status_other_suggest": "Оставить один код для этого случая и привести раздел статусов в соответствие.",
        "rule.status_error_body": "В разделе успешного статуса {code} (строка {line}) приведён пример ответа с "
                                  "ошибкой: успех и ошибка неразличимы по коду ответа.",
        "rule.status_error_body_suggest": "Возвращать ошибку с кодом 4xx (например, 400/422) или явно описать, "
                                          "почему ошибка отдаётся с кодом 2xx.",
    },
    "en": {
        "sev.critical": "critical", "sev.major": "major", "sev.minor": "minor",
        "sevmark.critical": "C", "sevmark.major": "M", "sevmark.minor": "m",
        "kind.functional": "functional", "kind.nonfunctional": "non-functional", "kind.data": "data",
        "kind.integration": "integration", "kind.ui": "UI", "kind.process": "process", "kind.api": "API",
        "kind.acceptance": "acceptance", "kind.other": "other",
        "loc.line": "line {a}", "loc.lines": "lines {a}-{b}", "loc.page": "p. {p}", "loc.document": "document",
        "r.title": "Requirements Review Report",
        "r.intro": "Static review of requirement statements before development. The report was generated "
                   "automatically by the agent against ISO/IEC/IEEE 29148:2018 (5.2.5, 5.2.6) and "
                   "IEEE Std 830-1998 (4.3).",
        "r.s1": "1. Run passport", "r.param": "Parameter", "r.value": "Value",
        "p.document": "Reviewed document", "p.document_v": "{title} (file `{name}`)",
        "p.date": "Run date and time", "p.model": "Model", "p.model_params": "Model parameters",
        "p.model_params_v": "temperature={temp}, seed={seed}, JSON-schema structured output: {schema}",
        "p.version": "Agent version", "p.format": "Document format and size",
        "p.format_v": "{fmt}, {lines} lines, SHA-256 {sha}…", "p.seg": "Segmentation method",
        "p.calls": "Model calls", "p.calls_v": "{calls} (cache hits: {hits}, retries after failures: {retries})",
        "p.verify": "Finding self-check", "p.complete": "Run completeness",
        "p.complete_yes": "all checks completed",
        "p.complete_no": "INCOMPLETE: some checks were not performed (see warnings)",
        "p.duration": "Run duration", "p.duration_v": "{s} s",
        "p.report_lang": "Report language", "yes": "yes", "no": "no",
        "p.model_version": " (version reported by API: {v})", "p.model_fallback": "; requested {m} (see the model switch warnings)",
        "p.models_used": "; answers came from models: {m}",
        "p.verify_off": "disabled",
        "p.verify_v": "checked {checked}: confirmed {confirmed}, severity lowered {downgraded}, rejected {rejected}, "
                      "disputed (kept for a human) {disputed}",
        "r.warning": "Warning: {w}",
        "r.s2": "2. How the agent segmented the requirements",
        "r.s2_intro": "Requirements extracted: **{n}**. Report IDs (R-NNN) are assigned by the agent in document "
                      "order; where the document has no ID, the \"Document ID\" column shows a dash and the verbatim "
                      "quote serves as the anchor.",
        "r.s2_cols": "| Report ID | Document ID | Type | Short statement | Location | Quote from the document |",
        "r.unseg": "Content lines not included in the segmentation (template service fields, table headers and code "
                   "samples are excluded). Check them for missed requirements:",
        "r.unseg_line": "line {line}: {text}", "r.more": "… and {n} more",
        "r.s3": "3. Review of each requirement",
        "r.s3_intro": "Each requirement is checked against the characteristics of an individual requirement "
                      "(ISO/IEC/IEEE 29148:2018, 5.2.5; IEEE 830-1998, 4.3). Summary matrix first, then details.",
        "r.mx_id": "ID", "r.mx_doc": "Doc ID", "r.mx_total": "Result", "r.mx_unchecked": "not checked",
        "r.mx_clean": "no defects",
        "r.mx_legend": "Cell: number of findings and the worst severity (C - critical, M - major, m - minor).",
        "r.place": "Location: {loc}. Type: {kind}.",
        "r.unchecked": "**Not checked**: {reason}. Re-run the review.",
        "r.no_findings": "No defects found.",
        "f.rule": " (rule)", "f.where": "Where: {loc}. Standard characteristic: {std}.",
        "f.related": "Related location ({loc}):", "f.affected": "Affected requirements: {ids}",
        "f.problem": "Problem: {text}", "f.fix": "How to fix: {text}",
        "f.policy": "Severity: {note}",
        "policy.contradiction": "raised to \"critical\" - two places in the document are incompatible and both "
                                "cannot be met (brief, section 6: contradictory statements are critical defects)",
        "policy.unverifiable": "raised to \"critical\" - no test with an unambiguous result can be written "
                               "(brief, section 6: unverifiable statements are critical defects)",
        "p.policy": "Severity policy", "p.policy_on": "per brief section 6: confirmed contradictions and "
                    "unverifiable statements are critical (raised: {n})", "p.policy_off": "as assessed by the model",
        "f.verify_down": "Self-check: {note}", "f.verify_ok": "Self-check: finding confirmed.",
        "f.verify_disputed": "Self-check: {note}",
        "rv.disputed": "the second pass disputed this finding, but both quotes are confirmed in the document - "
                       "a human must decide. The second pass argued: {reason}",
        "r.s4": "4. Review of the requirement set as a whole",
        "r.s4_props": "Characteristics of the requirement set (ISO/IEC/IEEE 29148:2018, 5.2.6; IEEE 830-1998, 4.3):",
        "r.s4_cols": "| Set characteristic | Source | Result | Findings |",
        "r.set_failed": "**The model-based set review was not performed**: {reason}. Only deterministic checks "
                        "are shown below.",
        "r.set_clean": "No set-level defects found.",
        "sp.complete": "Complete", "sp.consistent": "Consistent", "sp.feasible": "Feasible",
        "sp.comprehensible": "Comprehensible", "sp.validated": "Able to be validated", "sp.traceable": "Traceable",
        "sp.violated": "defects: {sev}", "sp.unchecked": "not checked by the model", "sp.clean": "no defects found",
        "r.s5": "5. Summary",
        "r.s5_reqs": "- Requirements extracted: **{n}**; with defects: **{bad}**; not checked due to failures: "
                     "**{unchecked}**.",
        "r.s5_total": "- Total defects: **{total}** (critical - {c}, major - {ma}, minor - {mi}); "
                      "per requirement - {req}, set level - {set}.",
        "r.s5_cols": "| Criterion | Defects |",
        "r.s5_crit": "Critical defects (unverifiable, contradictory, incomplete or other statements that cannot be "
                     "implemented or tested unambiguously):",
        "r.s5_nocrit": "- No critical defects found.",
        "r.s6": "6. Conclusion",
        "r.s6_q": "**Can development and testing start from this document: {answer}.**",
        "r.s6_first": "Fix first:",
        "r.appA": "Appendix A. Review criteria",
        "r.appA_cols": "| Criterion | Standard characteristic | What counts as a defect |",
        "r.appB": "Appendix B. Review boundaries",
        "r.appB_human": "- Findings are produced by a language model and deterministic rules; each finding should be "
                        "confirmed by a human before the document is changed.",
        "r.appB_dropped": "- Every quote in the findings is automatically matched against the document text; findings "
                          "whose quote is not in the document are discarded. Discarded: **{n}**.",
        "r.appB_aligned": "- Quotes aligned to the document text (the model distorted the quote, the location was "
                          "confirmed by the start and end of the fragment; the report shows the verbatim document "
                          "text): **{n}**.",
        "r.appB_verify": "- Self-check: critical and major model findings were re-assessed by an independent pass. "
                         "Rejected as false positives: **{n}**.",
        "r.appB_set": "set",
        "r.appB_scope": "- Only the wording is reviewed; implementation conformance and external systems are not "
                        "analysed.",
        "v.no": "no, not in its current form",
        "v.no_text": "Critical defects found: {n}. Until they are fixed, the requirements cannot be implemented and "
                     "tested unambiguously: developers and testers will interpret them differently.",
        "v.incomplete": "cannot be determined (review incomplete)",
        "v.incomplete_text": "No critical defects were found, but some checks were not performed because of model "
                             "call failures.",
        "v.conditional": "yes, with reservations",
        "v.conditional_text": "No critical defects, but there are major findings ({n}) that should be closed before "
                              "development starts to avoid misinterpretation.",
        "v.yes": "yes",
        "v.yes_text": "No critical or major defects found; the remaining findings are stylistic.",
        "v.also_incomplete": " In addition, the review is incomplete (some requirements or the set were not checked).",
        "w.dropped": "Segmentation: model entries discarded because their quote is not in the document: {n}.",
        "w.coverage": "Segmentation: items with IDs missed by the model and added automatically: {n}.",
        "w.unchecked": "Requirements that could not be checked: {n} (see section 3).",
        "w.set_failed": "The model-based set review was not performed.",
        "w.aborted": "Model calls were stopped: {reason}. The report is incomplete; a re-run will reuse cached "
                     "answers and check the rest.",
        "w.model": "Model: {note}.",
        "w.switch_quota": "Model {old} exhausted its daily quota ({details}); {new} was used from then on.",
        "w.switch_unavailable": "Model {old} is unavailable to the key ({details}); {new} was used from then on.",
        "w.switch_overloaded": "Model {old} was temporarily overloaded (503); {new} was used from then on.",
        "w.verify": "Finding self-check was not fully completed: {err}",
        "w.seg_fallback": "Model segmentation failed for lines {ranges} ({reason}); rule-based segmentation was used "
                          "there and may include template service lines.",
        "m.llm": "LLM (the model extracts requirements, then quotes are matched to the text and ID coverage is enforced)",
        "m.mixed": "LLM; rule-based fallback for part of the document",
        "m.rule": "rule-based fallback (model unavailable)",
        "m.parts": "; document segmented in parts: {n}",
        "rv.stopped": "review stopped: {reason}",
        "rv.missing": "the model did not return a review for this requirement",
        "rv.consecutive": "several consecutive model calls failed ({reason})",
        "rv.quote_missing": "quote not found in the document",
        "rv.downgraded": "self-check lowered the severity from \"{sev}\": {reason}",
        "rv.set_skipped": "not performed: {reason}",
        "rule.vague_suggest": "Replace with a specific value, condition or a complete list.",
        "rule.etc": "an open-ended enumeration (\"etc.\") makes the scope of the requirement undefined",
        "rule.open_list": "open list: it is unclear what exactly is included in the requirement",
        "rule.if_needed": "the condition \"if necessary\" is undefined: who decides and by which criterion",
        "rule.if_possible": "\"where possible\" makes the requirement optional and unverifiable",
        "rule.as_rule": "\"as a rule\" allows undefined exceptions",
        "rule.subjective": "subjective word without a measurable value",
        "rule.approx": "approximate value instead of an exact one",
        "rule.limit": "the limit is not expressed as a number",
        "rule.deadline": "the deadline is not expressed as a number",
        "rule.not_filled": "the document explicitly states that a field or section is not filled in",
        "rule.later": "the section is left \"for later\" and contains no requirements",
        "rule.placeholder": "placeholder in the text",
        "rule.fill_suggest": "Fill in the section or state explicitly why it is not needed.",
        "rule.yesno": "The document has {n} unfilled \"Yes / No\" cells: the review checklist is copied from the "
                    "template, no decisions are recorded.",
        "rule.yesno_suggest": "Mark the checklist items (Yes / No / Not required) and fill in the notes.",
        "rule.dup_id": "ID \"{id}\" is used more than once (lines {a} and {b}): a specific requirement cannot be "
                     "referenced.",
        "rule.dup_id_suggest": "Assign unique IDs.",
        "rule.gap_id": "The ID sequence is missing numbers: {missing}.",
        "rule.gap_id_suggest": "Check whether a requirement was lost, or explain the gap in numbering.",
        "rule.get": "The GET method is declared for an operation that changes data (line {line}: \"{ev}\"). GET is a "
                  "safe method (RFC 9110, 9.2.1) and must not change state: retries, caching or prefetching will "
                  "cause unintended saves.",
        "rule.get_suggest": "Use POST/PUT/PATCH for saving and, if needed, a separate GET for reading.",
        "rule.empty_table": "Table \"{hdr}\" is not filled in (line {line} is empty).",
        "rule.empty_table_suggest": "Fill in the table or state why it is not needed.",
        "rule.dash": "Field \"{key}\" is not filled in (a dash is given).",
        "rule.dash_suggest": "Provide a value or state explicitly \"not applicable\" with a reason.",
        "rule.units": "One data requirement stores amounts in different units ({cur}): \"{minor}\" and \"{major}\". "
                      "Comparing expenses with the threshold needs an explicit conversion and rounding rule, "
                      "otherwise a 100x error is possible.",
        "rule.units_suggest": "Store all amounts in one unit (e.g. minor units) or define the conversion and "
                              "rounding rule explicitly.",
        "rule.status_undeclared": "Status code {code} is used in the text (line {line}) but is not described among "
                                  "the response statuses (described: {declared}).",
        "rule.status_undeclared_suggest": "Add code {code} to the status section with its condition and response "
                                          "body, or remove the mention.",
        "rule.time_bound": "The bound \"{q}\" has no statistic (e.g. p95 or share of events), load conditions or "
                           "measurement points: a test cannot decide pass/fail unambiguously.",
        "rule.time_bound_suggest": "Specify a percentile (e.g. p95 <= 60 s), the load and the start/end measurement points.",
        "rule.status_other": "The section of status {code} (line {line}) says that {other} is returned: the "
                             "description contradicts the code itself.",
        "rule.status_other_suggest": "Keep one code for this case and align the status section with it.",
        "rule.status_error_body": "The section of success status {code} (line {line}) gives an error response as an "
                                  "example: success and error cannot be told apart by the status code.",
        "rule.status_error_body_suggest": "Return errors with a 4xx code (e.g. 400/422) or explicitly describe why "
                                          "an error is returned with a 2xx code.",
    },
}
