"""Read-only compatibility registry for existing ModelHub engine/model manifests.

The registry deliberately preserves engine-specific launch arguments as opaque data.
It does not execute commands, rewrite manifests, or move model weights.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EngineRecord:
    id: str
    name: str
    kind: str
    path: str
    health: str
    port: int | None
    description: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class ModelRecord:
    id: str
    name: str
    engine_id: str
    file: str
    command: tuple[str, ...] | None
    working_directory: str | None
    context_tokens: int | None
    raw: dict[str, Any]

    @property
    def startable(self) -> bool:
        return bool(self.command)


class ManifestError(ValueError):
    """Raised when a manifest is malformed or contains duplicate identifiers."""


def _read_json(path: Path, key: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f"Cannot read {path.name}: {exc}") from exc
    rows = payload.get(key, []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ManifestError(f"{path.name} must contain a '{key}' array")
    if not all(isinstance(row, dict) for row in rows):
        raise ManifestError(f"{path.name} entries must be objects")
    return rows


class EngineRegistry:
    """Loads engines.json and models.json without altering their vendor-specific fields."""

    def __init__(self, config_dir: str | Path):
        self.config_dir = Path(config_dir).expanduser().resolve()

    def engines(self) -> list[EngineRecord]:
        rows = _read_json(self.config_dir / "engines.json", "engines")
        records: list[EngineRecord] = []
        seen: set[str] = set()
        for row in rows:
            engine_id = str(row.get("id") or "").strip()
            if not engine_id:
                raise ManifestError("Every engine entry requires a non-empty id")
            if engine_id in seen:
                raise ManifestError(f"Duplicate engine id: {engine_id}")
            seen.add(engine_id)
            port = row.get("port")
            records.append(EngineRecord(
                id=engine_id,
                name=str(row.get("name") or engine_id),
                kind=str(row.get("kind") or "local"),
                path=str(row.get("path") or ""),
                health=str(row.get("health") or ""),
                port=int(port) if isinstance(port, int) else None,
                description=str(row.get("desc") or ""),
                raw=dict(row),
            ))
        return records

    def models(self) -> list[ModelRecord]:
        rows = _read_json(self.config_dir / "models.json", "models")
        records: list[ModelRecord] = []
        seen: set[str] = set()
        for row in rows:
            model_id = str(row.get("id") or "").strip()
            if not model_id:
                raise ManifestError("Every model entry requires a non-empty id")
            if model_id in seen:
                raise ManifestError(f"Duplicate model id: {model_id}")
            seen.add(model_id)
            cmd = row.get("cmd")
            if cmd is not None and (not isinstance(cmd, list) or not all(isinstance(x, str) for x in cmd)):
                raise ManifestError(f"Model {model_id} cmd must be a string array or null")
            ctx = row.get("ctx_tokens")
            records.append(ModelRecord(
                id=model_id,
                name=str(row.get("name") or model_id),
                engine_id=str(row.get("engine") or ""),
                file=str(row.get("file") or ""),
                command=tuple(cmd) if cmd else None,
                working_directory=str(row["cwd"]) if row.get("cwd") else None,
                context_tokens=int(ctx) if isinstance(ctx, int) else None,
                raw=dict(row),
            ))
        return records

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        """Return a JSON-safe, read-only view suitable for diagnostics and UI adapters."""
        return {
            "engines": [record.raw for record in self.engines()],
            "models": [record.raw for record in self.models()],
        }
