"""Background agent runs for the web UI.

A run takes minutes (Gemini free-tier limits), so it runs in a separate thread, and status and
progress are stored in the database: the page polls the API. At most MAX_CONCURRENT_RUNS runs
(1 by default) execute at the same time; the rest wait in a queue.
"""
import logging
import threading
from dataclasses import replace
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from reqcheck.config import load_settings
from reqcheck.document import DocumentError
from reqcheck.llm import LLMError
from reqcheck.pipeline import run as run_pipeline

from .models import Run

log = logging.getLogger("runs")
_SLOT = threading.Semaphore(settings.REQCHECK_MAX_CONCURRENT_RUNS)


def start_run(run_id) -> None:
    threading.Thread(target=_worker, args=(str(run_id),), name=f"reqcheck-{run_id}", daemon=True).start()


def _update(run_id: str, **fields) -> None:
    # update() does not touch auto_now, so updated_at is set explicitly (it is used to detect stuck runs)
    Run.objects.filter(pk=run_id).update(updated_at=timezone.now(), **fields)


def _fail(run_id: str, message: str) -> None:
    _update(run_id, status=Run.Status.FAILED, message="", error=message, finished_at=timezone.now())


def _worker(run_id: str) -> None:
    try:
        with _SLOT:
            _execute(run_id)
    except Exception as exc:  # noqa: BLE001 - any failure must end up in the run status
        log.exception("Run %s failed with an unexpected error", run_id)
        _fail(run_id, f"Internal error ({type(exc).__name__}). See the server log for details.")
    finally:
        connection.close()  # a DB connection opened in a thread must be closed manually


def _execute(run_id: str) -> None:
    run = Run.objects.get(pk=run_id)
    cfg = load_settings()
    if run.no_cache:
        cfg = replace(cfg, use_cache=False)
    _update(run_id, status=Run.Status.RUNNING, stage="load", message="Starting", progress=0.01,
            model_name=cfg.model)

    last = {"stage": "", "fraction": -1.0}

    def progress(stage: str, message: str, fraction: float) -> None:
        if stage != last["stage"] or fraction - last["fraction"] >= 0.01:
            last.update(stage=stage, fraction=fraction)
            _update(run_id, stage=stage, message=message[:300], progress=round(fraction, 3))

    try:
        out = run_pipeline(run.input_path, settings=cfg, progress=progress, input_name=run.original_name)
    except (LLMError, DocumentError) as exc:
        _fail(run_id, str(exc))
        return

    try:
        Path(run.input_path).with_name("report.md").write_text(out.markdown, encoding="utf-8")
    except OSError:
        log.warning("Could not save report.md to disk (the report is still stored in the database)")

    message = "Done" if out.status == "ok" else "Done, but the review is incomplete (see warnings)"
    _update(run_id, status=Run.Status.DONE, stage="done", message=message, progress=1.0,
            result=out.result, report_md=out.markdown,
            agent_version=out.result["passport"]["agent_version"][:100], finished_at=timezone.now())
