"""ModelHub-owned engine launch compatibility adapters.

These adapters preserve the existing models.json argv contract. They prepare plans only;
the established legacy supervisor remains responsible for safety checks and process lifetime.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class NativeLaunchPlan:
    engine_id: str
    argv: tuple[str, ...]
    cwd: str | None

    def as_dict(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "argv": list(self.argv), "cwd": self.cwd, "shell": False}

class NativeEngineAdapter:
    engine_id = "generic"
    def __init__(self, engine_id: str | None = None):
        self.engine_id = engine_id or type(self).engine_id
    def validate(self, model: dict[str, Any]) -> None:
        if model.get("engine") != self.engine_id:
            raise ValueError("engine/model adapter mismatch")
        command = model.get("cmd")
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("model has no valid argv launch command")
    def build(self, model: dict[str, Any], *, api_port: int, context: int) -> NativeLaunchPlan:
        self.validate(model)
        command = model["cmd"]
        argv = tuple(str(context) if x == "{ctx}" else str(api_port) if x == "8080" else x for x in command)
        return NativeLaunchPlan(self.engine_id, argv, model.get("cwd"))

class BasaltAdapter(NativeEngineAdapter):
    engine_id = "basalt"
    def validate(self, model: dict[str, Any]) -> None:
        super().validate(model)
        command = model["cmd"]
        if "serve" in command and "--config" not in command:
            raise ValueError("Basalt serve command must retain its engine config")

class StrataAdapter(NativeEngineAdapter):
    engine_id = "strata"
    def validate(self, model: dict[str, Any]) -> None:
        super().validate(model)
        command = model["cmd"]
        if "launch" in command and not {"--model-path", "--context"}.issubset(command):
            raise ValueError("Strata launch must retain model path and context options")

class LlamaCppAdapter(NativeEngineAdapter):
    engine_id = "llama.cpp"

ADAPTERS = {a.engine_id: a for a in (BasaltAdapter(), StrataAdapter(), LlamaCppAdapter())}

def build_native_plan(model: dict[str, Any], *, api_port: int, context: int) -> NativeLaunchPlan:
    adapter = ADAPTERS.get(model.get("engine"), NativeEngineAdapter(str(model.get("engine", ""))))
    return adapter.build(model, api_port=api_port, context=context)
