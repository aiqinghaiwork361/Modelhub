"""Safe launch-plan contracts for engine-specific adapters.

This layer only prepares a launch plan. Process creation remains owned by the
desktop/backend process supervisor and must never use shell=True.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Protocol

from .registry import EngineRecord, ModelRecord


@dataclass(frozen=True)
class LaunchPlan:
    executable: str
    arguments: tuple[str, ...]
    working_directory: str | None
    environment: Mapping[str, str] = field(default_factory=dict)

    @property
    def argv(self) -> tuple[str, ...]:
        return (self.executable, *self.arguments)

    def subprocess_options(self) -> dict[str, object]:
        """Safe subprocess options; shell execution is intentionally impossible."""
        return {
            "args": list(self.argv),
            "cwd": self.working_directory,
            "env": dict(self.environment) if self.environment else None,
            "shell": False,
        }


class EngineAdapter(Protocol):
    engine_id: str

    def validate(self, engine: EngineRecord, model: ModelRecord) -> None: ...
    def build_launch_plan(self, engine: EngineRecord, model: ModelRecord) -> LaunchPlan: ...


class ManifestCommandAdapter:
    """Compatibility adapter that preserves the manifest argv byte-for-byte."""

    def __init__(self, engine_id: str):
        self.engine_id = engine_id

    def validate(self, engine: EngineRecord, model: ModelRecord) -> None:
        if engine.id != self.engine_id or model.engine_id != self.engine_id:
            raise ValueError("Engine/model adapter mismatch")
        if not model.command:
            raise ValueError(f"Model {model.id} has no approved launch command")
        if not model.command[0].strip():
            raise ValueError(f"Model {model.id} has an empty executable")

    def build_launch_plan(self, engine: EngineRecord, model: ModelRecord) -> LaunchPlan:
        self.validate(engine, model)
        assert model.command is not None
        return LaunchPlan(
            executable=model.command[0],
            arguments=model.command[1:],
            working_directory=model.working_directory or engine.path or None,
        )
