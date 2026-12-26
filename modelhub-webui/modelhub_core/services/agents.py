from __future__ import annotations
from copy import deepcopy
from typing import Any, Callable
import time, uuid
from modelhub_core.services.agent_tools import execute as execute_tool


def mutate(current: dict[str, Any], op: dict[str, Any], *, now: float | None = None,
           id_factory: Callable[[], str] | None = None) -> dict[str, Any]:
    value = deepcopy(current if isinstance(current, dict) else {"tasks": []})
    tasks = value.setdefault("tasks", [])
    now = time.time() if now is None else now
    make_id = id_factory or (lambda: "t" + uuid.uuid4().hex[:16])
    action = op.get("op")
    if action == "new":
        title = str(op.get("title", "")).strip()
        if not title: raise ValueError("Task title is required")
        tasks.append({"id": make_id(), "title": title[:80], "status": "queued", "plan": [], "files": [], "msgs": [], "added": now})
    elif action == "delete":
        tasks = [task for task in tasks if task.get("id") != op.get("id")]
        value["tasks"] = tasks
    elif action == "status":
        task = next((item for item in tasks if item.get("id") == op.get("id")), None)
        if task is None: raise KeyError("Task not found")
        task["status"] = str(op.get("status", ""))[:20]
        if op.get("plan") is not None: task["plan"] = list(op["plan"])[:50]
        if op.get("files") is not None: task["files"] = list(op["files"])[:200]
    elif action == "msg":
        task = next((item for item in tasks if item.get("id") == op.get("id")), None)
        if task is None: raise KeyError("Task not found")
        task.setdefault("msgs", []).append({"role": str(op.get("role", "user"))[:10], "content": str(op.get("content", ""))[:20000]})
    else: raise ValueError("Unknown agent operation")
    return {"tasks": tasks}


def execute(current: dict[str, Any], task_id: str, task_text: str, *, model_ready: bool,
            work_dir: str, chat: Callable[[list[dict[str, str]]], dict[str, Any]],
            now: float | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    value = deepcopy(current if isinstance(current, dict) else {"tasks": []})
    task = next((item for item in value.setdefault("tasks", []) if item.get("id") == task_id), None)
    if task is None: raise KeyError("Task not found")
    text = str(task_text).strip()
    if not text: raise ValueError("Task content is required")
    now = time.time() if now is None else now
    if not model_ready:
        task["status"] = "waiting"
        return value, {"ok": False, "error": "模型还没就绪", "hint": "先启动一个本地模型，再执行 Agent 任务。"}
    task["status"] = "running"
    prompt = ("你是本地 Agent。用户给你一个任务，工作文件夹是 " + (work_dir or "未设置") +
              "。当前版本只生成计划和建议，不会直接执行 shell 命令或修改文件。请先给出清晰步骤，并标明需要用户确认的操作。")
    result = chat([{"role": "system", "content": prompt}, {"role": "user", "content": text}])
    if result.get("ok"):
        task.setdefault("msgs", []).extend([
            {"role": "user", "content": text},
            {"role": "assistant", "content": str(result.get("reply", "")), "model": result.get("model", "")},
        ])
        # A generated plan is not an executed task. Keep the state honest until
        # an explicitly approved tool/action runner has completed real work.
        task["status"] = "planned"
        return value, {"ok": True, "planned": True, "reply": result.get("reply", ""), "seconds": result.get("seconds")}
    task["status"] = "error"
    return value, result


def run_tool(tool: str, arguments: dict[str, Any], *, work_dir: str,
             approved: bool = False) -> dict[str, Any]:
    """Execute one allow-listed Agent tool inside the configured workspace."""
    if not work_dir:
        raise ValueError("Agent workspace is not configured")
    return execute_tool(tool, arguments, work_dir=work_dir, approved=approved)
