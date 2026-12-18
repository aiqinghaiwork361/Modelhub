from __future__ import annotations
from copy import deepcopy
from typing import Any, Callable
import uuid


def mutate(current: dict[str, Any], op: dict[str, Any], *, id_factory: Callable[[], str] | None = None) -> dict[str, Any]:
    value = deepcopy(current if isinstance(current, dict) else {"items": []})
    items = value.setdefault("items", [])
    if op.get("delete") is not None:
        target = op["delete"]
        if isinstance(target, int) and 0 <= target < len(items): items.pop(target)
        else: items = [item for item in items if item.get("id") != str(target)]
        value["items"] = items
    elif ("id" in op or "index" in op) and isinstance(op.get("enabled"), bool):
        index = op.get("index")
        if isinstance(index, int) and 0 <= index < len(items):
            item = items[index]
        else:
            item = next((item for item in items if item.get("id") == str(op.get("id"))), None)
        if item is None: raise KeyError("Workflow not found")
        item["enabled"] = op["enabled"]
    elif op.get("when") and op.get("what"):
        when, what = str(op["when"]).strip(), str(op["what"]).strip()
        if not when or not what: raise ValueError("Workflow time and task are required")
        make_id = id_factory or (lambda: "wf" + uuid.uuid4().hex[:16])
        item = {"id": make_id(), "when": when[:120], "what": what[:500], "enabled": True}\n        if op.get("run_at") is not None: item["run_at"] = str(op["run_at"])[:64]\n        if op.get("interval_seconds") is not None: item["interval_seconds"] = int(op["interval_seconds"])\n        if op.get("action") is not None: item["action"] = deepcopy(op["action"])\n        items.append(item)
    else: raise ValueError("Provide when/what or delete index/id")
    return {"items": items}
