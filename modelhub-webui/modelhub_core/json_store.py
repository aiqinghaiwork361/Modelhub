"""Atomic JSON persistence with per-file in-process locking."""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve()).casefold()
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


class JsonStore:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory).expanduser().resolve()

    def _path(self, name: str) -> Path:
        candidate = (self.directory / name).resolve()
        if candidate.parent != self.directory and self.directory not in candidate.parents:
            raise ValueError("Store path must stay inside its configured directory")
        return candidate

    def read(self, name: str, default: Any = None) -> Any:
        path = self._path(name)
        with _lock_for(path):
            try:
                with path.open("r", encoding="utf-8") as stream:
                    return json.load(stream)
            except FileNotFoundError:
                return default

    def write(self, name: str, value: Any) -> None:
        path = self._path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock_for(path):
            temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                with temp.open("w", encoding="utf-8", newline="\n") as stream:
                    json.dump(value, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
