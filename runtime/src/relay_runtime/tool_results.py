"""The tool-result convention: what a tool returns and what the model reads of it.

A tool returns a JSON object. A few keys have the same meaning in every tool, so the model can rely on them:

- ``headline``  one sentence with the facts the user most needs (optional)
- ``error``     a failure, in words the user understands (a string); ``fields`` maps a bad input to what is wrong
- ``message``   what a change did (write tools)

Everything else is the tool's own data under the tool's own keys. Relay never renames or rewrites that data, and the
events the app receives carry the result exactly as the tool returned it. Only the text handed to the model is shaped
here: the convention keys come first (so a long result can never cut them off) and an over-long result says that it was cut.
"""

from __future__ import annotations

import json
from typing import Any

LEAD_KEYS = ("headline", "error", "fields", "message")


def convention_issue(result: Any) -> str | None:
    """What breaks the convention in a tool's result, or ``None``. Never includes values (they may be personal data)."""
    if not isinstance(result, dict):
        return "the result is not a JSON object"
    if "headline" in result and not (isinstance(result["headline"], str) and result["headline"].strip()):
        return "headline must be a non-empty string"
    if "error" in result:
        if not isinstance(result["error"], str):
            return "error must be a string"
        if "fields" in result and not isinstance(result["fields"], dict):
            return "fields must be an object"
    if "message" in result and not isinstance(result["message"], str):
        return "message must be a string"
    return None


def shape_for_model(result: Any, *, limit: int) -> str:
    """The text the model reads for one tool result: convention keys first, then the data, cut at ``limit`` characters."""
    if not isinstance(result, dict):
        result = {"result": result}
    ordered = {key: result[key] for key in LEAD_KEYS if key in result}
    ordered.update((key, value) for key, value in result.items() if key not in ordered)
    text = json.dumps(ordered, default=str, ensure_ascii=False)
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n[result cut: {omitted} more characters; ask for less (filters, a smaller limit) to see them]"
