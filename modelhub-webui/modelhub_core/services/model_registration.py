"""Model registration helpers for completed local model downloads."""
from __future__ import annotations

import os
from typing import Any


def build_llama_server_command(server: str | None, model_path: str, settings: dict[str, Any],
                               context: int) -> list[str] | None:
    """Build a launch command using the configured API port, never a hard-coded default."""
    if not server:
        return None
    port = int(settings.get("api_port", 8080))
    if not 1 <= port <= 65535:
        raise ValueError("api_port must be between 1 and 65535")
    return [
        server, "-m", os.path.abspath(model_path), "--host", "127.0.0.1",
        "--port", str(port), "-c", str(int(context)),
    ]
