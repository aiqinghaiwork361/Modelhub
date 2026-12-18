from __future__ import annotations
from pathlib import Path
import re

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")

def tail(log_dir: str | Path, model_id: str, lines: int = 60) -> str:
    if not model_id or not _SAFE_ID.fullmatch(model_id): return ""
    root = Path(log_dir).resolve()
    path = root / f"run-{model_id}.log"
    try:
        resolved = path.resolve(strict=True)
        if resolved.parent != root or not resolved.is_file(): return ""
        with resolved.open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 65536))
            content = stream.read().decode("utf-8", "replace").splitlines()
        return "\\n".join(content[-max(1, min(int(lines), 500)):])
    except (OSError, ValueError): return ""
