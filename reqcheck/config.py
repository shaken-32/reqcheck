"""Agent settings. All values come from environment variables / the .env file.

The module does not depend on Django: it is used by both the CLI and the web server.
See .env.example for the full list of variables with explanations.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from .i18n import norm_lang

ROOT = Path(__file__).resolve().parent.parent

# Load .env from the project root. Variables already set in the environment are NOT overridden.
load_dotenv(ROOT / ".env")

DEFAULT_MODEL = "gemini-3.6-flash"
# If the primary model is unavailable to the key (404 / "not found" / free-tier quota = 0),
# the agent switches to the next one. The model actually used is written to the run passport.
DEFAULT_FALLBACKS = "gemini-3.8-flash,gemini-3.7-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-2.5-flash"


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _opt_int(name: str, default: Optional[int]) -> Optional[int]:
    raw = os.getenv(name, "").strip().lower()
    if raw in {"none", "off", "-"}:
        return None
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "да"}


def _list(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name)
    raw = default if raw is None else raw
    return tuple(x.strip() for x in raw.split(",") if x.strip())


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    temperature: float
    requests_per_minute: int
    batch_size: int
    max_doc_chars: int
    use_cache: bool
    cache_dir: Path
    max_retries: int
    # --- fields below have defaults (backward compatibility with tests and the web part)
    model_fallbacks: tuple[str, ...] = ()
    seed: Optional[int] = 42
    use_schema: bool = True
    verify: bool = True
    max_calls: int = 0                 # 0 - unlimited; otherwise a hard per-run budget of model calls
    context_chars: int = 120_000       # longer documents: outline + windows around requirements per batch
    segment_chunk_chars: int = 40_000  # longer documents: segmentation runs in parts (split at headings)
    timeout_s: int = 180
    report_lang: str = "ru"            # report language: ru (required by the brief) | en
    severity_floor: bool = True        # brief, section 6: contradictory / unverifiable statements are critical
    overload_switch_after: int = 2     # 503 "high demand": retries on one model before moving to the next


def load_settings(**overrides) -> Settings:
    """Reads settings from the environment. overrides - explicit values (e.g. from the CLI)."""
    s = Settings(
        api_key=(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip(),
        model=(os.getenv("MODEL_NAME") or DEFAULT_MODEL).strip(),
        temperature=_float("TEMPERATURE", 0.0),
        requests_per_minute=max(1, _int("REQUESTS_PER_MINUTE", 8)),
        batch_size=max(1, _int("REVIEW_BATCH_SIZE", 6)),
        max_doc_chars=max(1000, _int("MAX_DOC_CHARS", 300_000)),
        use_cache=_bool("LLM_CACHE", True),
        cache_dir=Path(os.getenv("CACHE_DIR") or (ROOT / ".cache" / "llm")),
        max_retries=max(0, _int("LLM_MAX_RETRIES", 5)),
        model_fallbacks=_list("MODEL_FALLBACKS", DEFAULT_FALLBACKS),
        seed=_opt_int("SEED", 42),
        use_schema=_bool("LLM_RESPONSE_SCHEMA", True),
        verify=_bool("VERIFY_FINDINGS", True),
        max_calls=max(0, _int("MAX_LLM_CALLS", 0)),
        context_chars=max(5_000, _int("CONTEXT_CHARS", 120_000)),
        segment_chunk_chars=max(3_000, _int("SEGMENT_CHUNK_CHARS", 40_000)),
        timeout_s=max(10, _int("LLM_TIMEOUT_S", 180)),
        report_lang=norm_lang(os.getenv("REPORT_LANG")),
        severity_floor=_bool("SEVERITY_FLOOR", True),
        overload_switch_after=max(0, _int("OVERLOAD_SWITCH_AFTER", 2)),
    )
    return replace(s, **overrides) if overrides else s
