"""Durable, single-process workflow scheduler for explicitly timed jobs."""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
import threading
from typing import Any, Callable


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None: raise ValueError("run_at must include a timezone")
    return parsed.astimezone(timezone.utc)


class WorkflowScheduler:
    def __init__(self, load: Callable[[], dict[str, Any]], save: Callable[[dict[str, Any]], None],
                 execute: Callable[[dict[str, Any]], dict[str, Any]], *, poll_seconds: float = 1.0):
        self._load, self._save, self._execute = load, save, execute
        self._poll = max(0.2, float(poll_seconds))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive(): return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="modelhub-workflows", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set(); self._wake.set()
        thread = self._thread
        if thread and thread.is_alive(): thread.join(timeout=max(0.1, timeout))

    def notify(self) -> None: self._wake.set()

    def run_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        state = self._load() or {"items": []}
        changed = False; outcomes = []
        for item in state.get("items", []):
            if not item.get("enabled") or not item.get("run_at"): continue
            try: due = _parse(item["run_at"])
            except (TypeError, ValueError):
                item["last_status"] = "invalid_schedule"; changed = True; continue
            if due > now: continue
            # Persist a running claim before invoking user work, preventing duplicate
            # execution by subsequent polling cycles after a slow callback.
            item["enabled"] = False if not item.get("interval_seconds") else True
            item["last_status"] = "running"; item["last_started_at"] = now.isoformat()
            changed = True; self._save(state)
            try:
                result = self._execute(dict(item))
                item["last_status"] = "success" if result.get("ok") else "error"
                item["last_result"] = result
            except Exception as exc:
                item["last_status"] = "error"; item["last_result"] = {"ok": False, "error": str(exc)}
            item["last_finished_at"] = datetime.now(timezone.utc).isoformat()
            interval = item.get("interval_seconds")
            if interval:
                try:
                    seconds = int(interval)
                    if seconds < 60: raise ValueError("interval_seconds must be at least 60")
                    item["run_at"] = (now + timedelta(seconds=seconds)).isoformat()
                    item["enabled"] = True
                except (TypeError, ValueError):
                    item["enabled"] = False; item["last_status"] = "invalid_interval"
            outcomes.append({"id": item.get("id"), "status": item["last_status"]})
            self._save(state)
        if changed and not outcomes: self._save(state)
        return outcomes

    def _loop(self) -> None:
        while not self._stop.is_set():
            try: self.run_due()
            except Exception: pass
            self._wake.wait(self._poll); self._wake.clear()
