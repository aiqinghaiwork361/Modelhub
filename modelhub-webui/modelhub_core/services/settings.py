from __future__ import annotations
from typing import Any, Callable


def update(current: dict[str, Any], body: dict[str, Any], validator: Callable[[dict[str, Any]], tuple[dict[str, Any], Any]],
           allowed: tuple[str, ...]) -> tuple[dict[str, Any] | None, Any]:
    clean, error = validator(body)
    if error: return None, error
    for key in allowed:
        if key in body: clean[key] = body[key]
    result = dict(current)
    result.update(clean)
    return result, None
