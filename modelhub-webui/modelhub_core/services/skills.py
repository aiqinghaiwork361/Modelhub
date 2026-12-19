from __future__ import annotations
from copy import deepcopy
from typing import Any, Callable
import time, uuid


def mutate(current: dict[str, Any], op: dict[str, Any], *, now: float | None = None,
           id_factory: Callable[[], str] | None = None) -> dict[str, Any]:
    value = deepcopy(current if isinstance(current, dict) else {"skills": []})
    skills = value.setdefault("skills", [])
    make_id = id_factory or (lambda: "sk" + uuid.uuid4().hex[:16])
    action = op.get("op")
    if action == "add":
        name = str(op.get("name", "")).strip()
        content = str(op.get("content", "")).strip()
        if not name or not content: raise ValueError("Skill name and content are required")
        skills.append({"id": make_id(), "name": name[:60], "content": content[:20000], "added": time.time() if now is None else now})
    elif action == "delete":
        skills = [skill for skill in skills if skill.get("id") != op.get("id")]
        value["skills"] = skills
    else: raise ValueError("Unknown skill operation")
    return {"skills": skills}
