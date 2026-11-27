"""Gemini API wrapper (google-genai package).

What it does:
  * respects the requests-per-minute limit (the free tier is limited) and, optionally, a hard
    per-run budget of calls (MAX_LLM_CALLS) so the daily quota is not burned;
  * retries on 429/5xx/network failures with exponential backoff (honours retryDelay from the API);
  * stops immediately on an invalid key / exhausted daily quota;
  * if the model is unavailable to the key (404, "not found", free-tier quota = 0) switches to the
    next one in MODEL_FALLBACKS; the model actually used and its version go into the run passport;
  * asks for JSON by schema (response_schema); if the API rejects the schema, disables it and goes on;
  * detects a truncated answer (finish_reason=MAX_TOKENS) and does not repeat the same request in
    vain: the caller splits the batch in half;
  * caches successful answers on disk (a re-run does not spend quota).

To replace the provider, implement generate_json with the same signature (as the test FakeLLM does).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import Settings

log = logging.getLogger("reqcheck.llm")

CACHE_FORMAT = 2


class LLMError(Exception):
    """Base error of a model call."""


class LLMConfigError(LLMError):
    """Configuration problem: no key, invalid key, no model available. Retrying is pointless."""


class LLMQuotaError(LLMError):
    """Quota exhausted (e.g. daily). Retrying is pointless."""


class LLMBudgetError(LLMQuotaError):
    """Per-run budget of model calls exhausted (MAX_LLM_CALLS)."""


class LLMResponseError(LLMError):
    """The model answered, but not with valid JSON."""


class LLMTruncatedError(LLMResponseError):
    """The answer was truncated by the token limit: the request must be smaller."""


class _ModelUnavailable(Exception):
    """Internal signal: the current model is unavailable to the key, try the next one."""


def quota_details(msg: str) -> str:
    """Short summary of a 429 body: which quota, which limit, which model."""
    parts = []
    for label, rx in (("quota", r"quotaId\W+([\w-]+)"), ("limit", r"quotaValue\W+(\d+)"),
                      ("retry in", r"retryDelay\W+([\d.]+s)")):
        m = re.search(rx, msg)
        if m:
            parts.append(f"{label} {m.group(1)}")
    if not parts:
        m = re.search(r"limit:\s*(\d+)", msg)
        if m:
            parts.append(f"limit {m.group(1)}")
    return ", ".join(parts) or "see https://ai.dev/rate-limit"


def extract_json(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object in the answer")
        data = json.loads(t[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("a top-level JSON object was expected")
    return data


class GeminiClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        chain = [settings.model] + [m for m in settings.model_fallbacks if m and m != settings.model]
        self.models: list[str] = list(dict.fromkeys(chain))
        self.model = self.models[0]
        self.requested_model = settings.model
        self.model_version: Optional[str] = None
        self.model_notes: list[str] = []
        self.models_used: list[str] = []          # models that actually answered, in order
        self.unavailable: dict[str, str] = {}     # model -> why it was skipped
        self.switches: list[dict] = []            # {"old", "new", "kind": quota|unavailable, "details"}
        self.schema_enabled = settings.use_schema
        self.seed_enabled = settings.seed is not None
        self.calls = 0
        self.cache_hits = 0
        self.retries = 0
        self.truncations = 0
        self._lock = threading.Lock()
        self._last_call = 0.0
        self._min_interval = 60.0 / settings.requests_per_minute

        if not settings.api_key:
            raise LLMConfigError(
                "Gemini API key is not set. Get a key at https://aistudio.google.com/ "
                "and put it into the .env file (GEMINI_API_KEY=...).")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise LLMConfigError(
                "Package google-genai is not installed. Run: pip install -r requirements.txt") from exc
        self._types = types
        try:
            http = types.HttpOptions(timeout=settings.timeout_s * 1000)
            self._client = genai.Client(api_key=settings.api_key, http_options=http)
        except Exception:  # old SDK versions without HttpOptions(timeout)
            self._client = genai.Client(api_key=settings.api_key)

    # ------------------------------------------------------------------ public methods
    @property
    def schema_used(self) -> bool:
        return self.schema_enabled

    def generate_json(self, system: str, prompt: str, *, max_output_tokens: int = 8192,
                      label: str = "", schema: Optional[dict] = None) -> dict[str, Any]:
        key = self._cache_key(system, prompt, max_output_tokens, schema)
        cached = self._cache_get(key)
        if cached is not None:
            self.cache_hits += 1
            log.info("[%s] answer from cache", label)
            return cached

        parse_error: Optional[str] = None
        for parse_attempt in range(3):
            suffix = ""
            if parse_error:
                suffix = ("\n\nATTENTION: the previous answer could not be parsed "
                          f"({parse_error}). Return ONLY one valid JSON object, without explanations and "
                          "without markdown fences. If space is short, shorten explanations, not quotes.")
            text, finish = self._call_with_retries(system, prompt + suffix, max_output_tokens, label, schema)
            try:
                data = extract_json(text)
            except (ValueError, json.JSONDecodeError) as exc:
                if "MAX_TOKENS" in finish.upper():
                    self.truncations += 1
                    raise LLMTruncatedError(
                        f"model answer truncated at the {max_output_tokens}-token limit") from exc
                parse_error = str(exc)
                log.warning("[%s] invalid JSON (attempt %d): %s", label, parse_attempt + 1, exc)
                continue
            self._cache_put(key, data)
            return data
        raise LLMResponseError(f"The model did not return valid JSON ({parse_error}).")

    def list_models(self) -> list[str]:
        """Models available to the key for generateContent (for --list-models)."""
        out = []
        for m in self._client.models.list():
            actions = getattr(m, "supported_actions", None) or []
            name = (getattr(m, "name", "") or "").removeprefix("models/")
            if not actions or "generateContent" in actions:
                out.append(name)
        return sorted(out)

    # ------------------------------------------------------------------ call with retries
    def _call_with_retries(self, system: str, prompt: str, max_tokens: int, label: str,
                           schema: Optional[dict]) -> tuple[str, str]:
        attempts = self.settings.max_retries + 1
        last_exc: Optional[Exception] = None
        attempt = 0
        overloaded = 0
        while attempt < attempts:
            self._check_budget()
            self._throttle()
            try:
                self.calls += 1
                return self._call_once(system, prompt, max_tokens, schema)
            except LLMError:
                raise
            except Exception as exc:  # SDK / network errors
                last_exc = exc
                kind, delay = self._classify(exc)
                if kind == "schema" and self.schema_enabled and schema is not None:
                    self.schema_enabled = False
                    self.model_notes.append("the API rejected response_schema - schema disabled, "
                                            "structure is validated locally")
                    log.warning("[%s] response schema rejected by the API (%s) - continuing without it", label,
                                self._short(exc))
                    continue  # retry without the schema, do not count the attempt
                log.info("[%s] API error on %s: %s", label, self.model, " ".join(str(exc).split()))
                if kind in ("model", "quota"):
                    # Free-tier daily quotas are per model: another model may still have quota left.
                    self._switch_model(exc, kind="quota" if kind == "quota" else "unavailable")
                    continue
                if kind == "overloaded":
                    overloaded += 1
                    if overloaded > self.settings.overload_switch_after and self._has_next_model():
                        # 503 "high demand" is temporary but can last minutes: move on instead of waiting
                        self._switch_model(exc, kind="overloaded")
                        attempt, overloaded = 0, 0
                        continue
                if kind == "config":
                    raise LLMConfigError(self._short(exc)) from exc
                if kind in ("fatal", "schema"):
                    raise LLMError(self._short(exc)) from exc
                attempt += 1
                if attempt >= attempts:
                    break
                self.retries += 1
                wait = delay if delay is not None else min(60.0, 4.0 * (2 ** (attempt - 1)))
                log.warning("[%s] transient error (%s), retrying in %.0f s (%d/%d)",
                            label, self._short(exc), wait, attempt, attempts - 1)
                time.sleep(wait)
        raise LLMError(f"No model answer after {attempts} attempts: "
                       f"{self._short(last_exc) if last_exc else 'unknown error'}")

    def _has_next_model(self) -> bool:
        return self.models.index(self.model) + 1 < len(self.models)

    def _switch_model(self, exc: Exception, kind: str = "unavailable") -> None:
        quota = kind == "quota"
        reason = {"quota": f"daily quota exhausted ({quota_details(str(exc))})",
                  "overloaded": "temporarily overloaded (503 high demand)"}.get(
            kind, f"unavailable to the key ({self._short(exc)[:120]})")
        self.unavailable[self.model] = reason
        idx = self.models.index(self.model)
        if idx + 1 >= len(self.models):
            tried = "; ".join(f"{m}: {why}" for m, why in self.unavailable.items())
            hint = ("Check usage at https://ai.dev/rate-limit, list models with `python main.py --list-models`, "
                    "then set MODEL_NAME / MODEL_FALLBACKS in .env or pass --model NAME.")
            if all(why.startswith("daily quota") for why in self.unavailable.values()):
                raise LLMQuotaError(
                    f"Daily free-tier quota is exhausted for every configured model. Tried - {tried}. "
                    "Quotas reset at midnight Pacific time; answers already received are cached and will "
                    f"not be requested again. {hint}") from exc
            raise LLMConfigError(f"No configured model can be used with this key. Tried - {tried}. {hint}") from exc
        old, self.model = self.model, self.models[idx + 1]
        self.model_version = None
        self.switches.append({"old": old, "new": self.model, "kind": kind,
                              "details": quota_details(str(exc)) if quota else self._short(exc)[:160]})
        log.warning("model %s: %s - switched to %s", old, reason, self.model)

    def _build_config(self, system: str, max_tokens: int, schema: Optional[dict]):
        types = self._types
        kwargs: dict[str, Any] = dict(system_instruction=system, temperature=self.settings.temperature,
                                      response_mime_type="application/json", max_output_tokens=max_tokens)
        if self.seed_enabled:
            kwargs["seed"] = self.settings.seed
        if schema is not None and self.schema_enabled:
            kwargs["response_schema"] = schema
        try:
            return types.GenerateContentConfig(**kwargs)
        except Exception as exc:  # local SDK validation rejected a field (old SDK version)
            log.warning("SDK rejected request parameters (%s) - simplifying the config", self._short(exc))
            if "response_schema" in kwargs:
                kwargs.pop("response_schema")
                self.schema_enabled = False
                self.model_notes.append("the SDK does not support response_schema - schema disabled")
            if "seed" in kwargs:
                kwargs.pop("seed")
                self.seed_enabled = False
            return types.GenerateContentConfig(**kwargs)

    def _call_once(self, system: str, prompt: str, max_tokens: int, schema: Optional[dict]) -> tuple[str, str]:
        resp = self._client.models.generate_content(
            model=self.model, contents=prompt, config=self._build_config(system, max_tokens, schema))
        version = getattr(resp, "model_version", None)
        if version:
            self.model_version = str(version)
        if not self.models_used or self.models_used[-1] != self.model:
            self.models_used.append(self.model)
        finish = ""
        try:
            finish = str(getattr(resp.candidates[0], "finish_reason", "") or "")
        except Exception:
            pass
        try:
            text = resp.text
        except Exception:  # the SDK may raise if the answer has no parts
            text = None
        if not text:
            if "MAX_TOKENS" in finish.upper():
                self.truncations += 1
                raise LLMTruncatedError(f"model answer truncated at the {max_tokens}-token limit (empty text)")
            blocked = ""
            try:
                blocked = str(resp.prompt_feedback.block_reason or "")
            except Exception:
                pass
            raise LLMResponseError(f"Empty model answer ({finish or blocked or 'no reason given'})")
        return text, finish

    # ------------------------------------------------------------------ helpers
    def _check_budget(self) -> None:
        limit = self.settings.max_calls
        if limit and self.calls >= limit:
            raise LLMBudgetError(f"Per-run budget of model calls exhausted (MAX_LLM_CALLS={limit}).")

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._last_call + self._min_interval - now
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    @staticmethod
    def _short(exc: Optional[Exception]) -> str:
        if exc is None:
            return ""
        msg = " ".join(str(exc).split())
        return msg[:300] + ("…" if len(msg) > 300 else "")

    @staticmethod
    def _classify(exc: Exception) -> tuple[str, Optional[float]]:
        """Returns (kind, delay): kind in {config, model, schema, quota, retry, fatal}."""
        code = getattr(exc, "code", None)
        if not isinstance(code, int):
            code = getattr(exc, "status_code", None)
        msg = str(exc)
        low = msg.lower()
        compact = low.replace(" ", "").replace("_", "")

        if ("apikeynotvalid" in compact or "apikeyinvalid" in compact or "api key expired" in low
                or code == 401):
            return "config", None
        if code == 404 or ("model" in low and ("not found" in low or "is not supported" in low
                                               or "notfound" in compact)):
            return "model", None
        if code == 403 or "permissiondenied" in compact:
            # 403 for a specific model (no free-tier access) - try another one
            if "model" in low:
                return "model", None
            return "config", None
        if code == 429 or "resourceexhausted" in compact:
            if re.search(r"limit\W{0,3}0\b", low):  # free tier: model quota = 0
                return "model", None
            if "perday" in compact or "per day" in low or "daily" in low:
                return "quota", None
            m = re.search(r"retry in ([\d.]+)\s*s", low) or re.search(r"retrydelay\W+(\d+)s", low)
            delay = (float(m.group(1)) + 1.0) if m else None
            return "retry", min(delay, 90.0) if delay else None
        if code == 400 and ("schema" in low or "response_schema" in low or "responseschema" in compact):
            return "schema", None
        if code == 503 or "high demand" in low or "overloaded" in low or (
                "unavailable" in low and code in (None, 503)):
            return "overloaded", None
        if code in (500, 502, 504) or "deadline" in low:
            return "retry", None
        name = type(exc).__name__.lower()
        if isinstance(exc, (TimeoutError, ConnectionError)) or any(
                w in name for w in ("timeout", "connect", "network", "protocol", "remoteprotocol")):
            return "retry", None
        return "fatal", None

    def _cache_key(self, system: str, prompt: str, max_tokens: int, schema: Optional[dict]) -> str:
        h = hashlib.sha256()
        schema_part = json.dumps(schema, sort_keys=True) if (schema is not None and self.schema_enabled) else ""
        for part in (str(CACHE_FORMAT), self.model, str(self.settings.temperature), str(self.settings.seed),
                     str(max_tokens), schema_part, system, prompt):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()

    def _cache_path(self, key: str) -> Path:
        return Path(self.settings.cache_dir) / f"{key}.json"

    def _cache_get(self, key: str) -> Optional[dict]:
        if not self.settings.use_cache:
            return None
        try:
            raw = json.loads(self._cache_path(key).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if isinstance(raw, dict) and raw.get("__reqcheck_cache__") == CACHE_FORMAT:
            if raw.get("model_version") and not self.model_version:
                self.model_version = raw["model_version"]
            return raw.get("data") if isinstance(raw.get("data"), dict) else None
        return None

    def _cache_put(self, key: str, data: dict) -> None:
        if not self.settings.use_cache:
            return
        try:
            path = self._cache_path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            payload = {"__reqcheck_cache__": CACHE_FORMAT, "model": self.model,
                       "model_version": self.model_version, "saved_at": time.time(), "data": data}
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            log.warning("failed to write cache: %s", exc)
