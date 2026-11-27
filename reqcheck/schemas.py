"""JSON schemas of model answers (OpenAPI subset, the response_schema format of the Gemini API).

The schema forces the model to return exactly the expected structure and only valid criterion /
severity codes. This is the first line of control; the second is local parsing and normalisation
in models.py; the third is matching every quote against the document text (Document.locate).
If the API rejects the schema (old SDK, unsupported model), the client disables it and continues
with response_mime_type=application/json (see llm.GeminiClient).
"""
from __future__ import annotations

from .criteria import KINDS, REQ_CODES, SET_CODES, SEVERITIES

_STR = {"type": "STRING"}


def _finding(codes: list[str], with_related: bool) -> dict:
    props = {
        "criterion": {"type": "STRING", "enum": list(codes)},
        "severity": {"type": "STRING", "enum": list(SEVERITIES)},
        "quote": _STR,
        "explanation": _STR,
        "suggestion": _STR,
    }
    required = ["criterion", "severity", "quote", "explanation", "suggestion"]
    if with_related:
        props["related_quote"] = {"type": "STRING", "nullable": True}
        props["req_ids"] = {"type": "ARRAY", "items": _STR}
    return {"type": "OBJECT", "properties": props, "required": required}


SEGMENT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "requirements": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "doc_id": {"type": "STRING", "nullable": True},
                    "kind": {"type": "STRING", "enum": list(KINDS)},
                    "summary": _STR,
                    "quote": _STR,
                },
                "required": ["kind", "summary", "quote"],
            },
        }
    },
    "required": ["requirements"],
}

REVIEW_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "reviews": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "req_id": _STR,
                    "findings": {"type": "ARRAY", "items": _finding(REQ_CODES, with_related=False)},
                },
                "required": ["req_id", "findings"],
            },
        }
    },
    "required": ["reviews"],
}

SET_SCHEMA = {
    "type": "OBJECT",
    "properties": {"findings": {"type": "ARRAY", "items": _finding(SET_CODES, with_related=True)}},
    "required": ["findings"],
}

VERIFY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "decisions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": _STR,
                    "verdict": {"type": "STRING", "enum": ["confirm", "downgrade", "reject"]},
                    "severity": {"type": "STRING", "enum": list(SEVERITIES), "nullable": True},
                    "reason": _STR,
                },
                "required": ["id", "verdict", "reason"],
            },
        }
    },
    "required": ["decisions"],
}
