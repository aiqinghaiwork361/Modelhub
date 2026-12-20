"""Read-only inspection of local model API listeners and their owners."""
from __future__ import annotations
import json
import os
import subprocess
from typing import Any, Callable

class ProcessInspector:
    def __init__(self, *, settings: dict[str, Any], models: list[dict[str, Any]],
                 port_open: Callable[[int], bool], no_window: int = 0):
        self.settings, self.models, self.port_open, self.no_window = settings, models, port_open, no_window

    def api_models(self) -> list[str]:
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.settings.get('api_port',8080)}/v1/models", timeout=1) as response:
                payload = json.load(response)
            return [item.get("id") for item in payload.get("data", []) if item.get("id")]
        except Exception:
            return []

    def port_pid(self, port: int) -> int | None:
        try:
            result = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                                    timeout=8, creationflags=self.no_window)
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
                    try: return int(parts[4])
                    except ValueError: pass
        except Exception: pass
        return None

    def ext_running(self) -> dict[str, Any] | None:
        port = self.settings.get("api_port", 8080)
        if not self.port_open(port): return None
        names = [name.lower() for name in self.api_models() if name]
        target = names[0] if names else None
        if not names: return {"id": None, "model": None, "external": True}
        for model in self.models:
            alias = (model.get("alias") or "").lower()
            if alias and alias in names:
                return {"id": model["id"], "model": target, "external": True}
        for model in self.models:
            stem = os.path.basename(model.get("file", "")).lower().split(".")[0]
            if len(stem) > 6 and (stem in target or target in stem):
                return {"id": model["id"], "model": target, "external": True}
        return {"id": None, "model": target, "external": True}
