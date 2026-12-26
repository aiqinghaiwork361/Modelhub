"""Model registration and launch-command generation.

Closure rules for stage-2 backend slice 1:

* A downloaded/imported GGUF, Basalt or Strata model always gets a launch
  command (``cmd`` is never ``None``). The command is generated from the
  configured ``engine_paths`` (falling back to ``engines.json``), so fixing
  an engine path later makes previously registered models startable without
  re-importing them: generated commands are refreshed on discovery/start.
* ``startable`` is honest: it is only true when the engine executable (and,
  for Basalt, its config file) actually exists on disk. A generated command
  whose engine is not installed yet is a template, not a promise.
* Safetensors weights and mmproj companions are inventory, not standalone
  launch targets for the local engines ModelHub drives; they register with
  ``cmd=None`` plus an explicit reason instead of a fabricated command.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

from modelhub_core.services import vram_plan as vram_plan_service

DEFAULT_CONTEXT = 32768

KIND_BY_SUFFIX = {
    ".gguf": "gguf",
    ".basalt": "basalt",
    ".strata": "strata",
    ".safetensors": "safetensors",
}
ENGINE_BY_KIND = {
    "gguf": "llama.cpp",
    "basalt": "basalt",
    "strata": "strata",
    "safetensors": "safetensors",
    "mmproj": "llama.cpp",
}
STARTABLE_KINDS = ("gguf", "basalt", "strata")
MODEL_SUFFIXES = tuple(KIND_BY_SUFFIX)

_ENGINE_ALIASES = {
    "llama.cpp": ("llama.cpp", "llama_cpp", "llamacpp", "llama"),
    "basalt": ("basalt",),
    "strata": ("strata",),
}
_ENGINE_LAYOUT = {
    "llama.cpp": {
        "names": ("llama-server.exe", "llama-server"),
        "relative": ("llama-server.exe", "bin/llama-server.exe",
                     "llama-server", "bin/llama-server"),
        "template": "llama-server.exe",
        "bare": "llama-server",
    },
    "basalt": {
        "names": ("basalt.exe", "basalt"),
        "relative": ("bin/basalt.exe", "basalt.exe", "bin/basalt", "basalt"),
        "template": "bin/basalt.exe",
        "bare": "basalt",
    },
    "strata": {
        "names": ("strata.py",),
        "relative": ("terminal/strata.py", "strata.py"),
        "template": "terminal/strata.py",
        "bare": "strata.py",
    },
}


def is_mmproj_name(name: str) -> bool:
    return "mmproj" in os.path.basename(str(name)).lower()


def classify_model_path(path: str | Path) -> dict[str, Any]:
    """Classify a model file/package path by suffix and companion naming."""
    text = str(path or "")
    suffix = Path(text).suffix.lower()
    if suffix == ".gguf" and is_mmproj_name(text):
        kind = "mmproj"
    else:
        kind = KIND_BY_SUFFIX.get(suffix, "")
    return {
        "kind": kind,
        "engine": ENGINE_BY_KIND.get(kind, ""),
        "standalone": kind in STARTABLE_KINDS or kind == "safetensors",
        "companion": kind == "mmproj",
    }


def slugify(value: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    return (slug[:limit].strip("-") or "model")


def unique_model_id(prefix: str, source: str, models: Iterable[dict[str, Any]]) -> str:
    base = f"{prefix}-{slugify(source)}"
    taken = {str(model.get("id") or "") for model in models}
    if base not in taken:
        return base
    digest = hashlib.sha1(str(source).encode("utf-8", "replace")).hexdigest()[:8]
    candidate = f"{base}-{digest}"
    counter = 2
    while candidate in taken:
        candidate = f"{base}-{digest}-{counter}"
        counter += 1
    return candidate


def find_mmproj_companion(model_path: str | Path) -> str | None:
    """Return the mmproj GGUF next to a model when unambiguous."""
    parent = Path(model_path).expanduser().parent
    try:
        candidates = sorted(
            (entry for entry in parent.iterdir()
             if entry.is_file() and entry.suffix.lower() == ".gguf"
             and is_mmproj_name(entry.name)),
            key=lambda entry: entry.name.lower())
    except OSError:
        return None
    if not candidates:
        return None
    if len(candidates) == 1:
        return str(candidates[0])
    prefix = re.split(r"[-_]", Path(model_path).stem.lower())[0]
    shared = [entry for entry in candidates if entry.name.lower().startswith(prefix)]
    return str(shared[0]) if len(shared) == 1 else None


def _engine_roots(engine_id: str, settings: dict[str, Any] | None,
                  engines: Iterable[dict[str, Any]] | None) -> list[str]:
    roots: list[str] = []
    configured = (settings or {}).get("engine_paths")
    if isinstance(configured, dict):
        for alias in _ENGINE_ALIASES.get(engine_id, (engine_id,)):
            value = str(configured.get(alias) or "").strip().strip('"')
            if value and value not in roots:
                roots.append(value)
    for engine in engines or ():
        identity = str(engine.get("id") or "").lower().replace("_", ".")
        if identity == engine_id or identity in _ENGINE_ALIASES.get(engine_id, ()):
            value = str(engine.get("path") or "").strip().strip('"')
            if value and value not in roots:
                roots.append(value)
    return roots


def _bounded_find(root: Path, names: tuple[str, ...], max_depth: int = 3) -> Path | None:
    """Find an executable by name within a few levels of an engine root
    (release zips often nest ``llama-bin-win-.../llama-server.exe``)."""
    skip = {".venv", "__pycache__", "node_modules", ".git"}
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).relative_to(root).parts)
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        if depth >= max_depth:
            dirnames[:] = []
        for name in names:
            if name in filenames:
                return Path(dirpath) / name
    return None


def resolve_engine(engine_id: str, settings: dict[str, Any] | None = None,
                   engines: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Resolve an engine executable from configured paths.

    Returns a template path even when nothing is installed yet: the
    configured root plus the conventional relative location, or the bare
    executable name when no root is configured. ``exists`` says whether
    the resolved executable is really on disk.
    """
    layout = _ENGINE_LAYOUT[engine_id]
    roots = _engine_roots(engine_id, settings, engines)
    for value in roots:
        root = Path(value).expanduser()
        if root.is_file() and root.name.lower() in layout["names"]:
            return {"engine": engine_id, "root": str(root.parent),
                    "executable": str(root), "cwd": str(root.parent),
                    "exists": True, "configured": value}
        if root.is_dir():
            for relative in layout["relative"]:
                candidate = root / relative
                if candidate.is_file():
                    return {"engine": engine_id, "root": str(root),
                            "executable": str(candidate),
                            "cwd": str(root) if engine_id == "strata" else str(candidate.parent),
                            "exists": True, "configured": value}
            found = _bounded_find(root, layout["names"])
            if found is not None:
                return {"engine": engine_id, "root": str(root),
                        "executable": str(found),
                        "cwd": str(root) if engine_id == "strata" else str(found.parent),
                        "exists": True, "configured": value}
    if roots:
        root = Path(roots[0]).expanduser()
        return {"engine": engine_id, "root": str(root),
                "executable": str(root / layout["template"]),
                "cwd": str(root) if root.is_dir() else None,
                "exists": False, "configured": roots[0]}
    bare = layout["bare"]
    return {"engine": engine_id, "root": "", "executable": bare, "cwd": None,
            "exists": bool(shutil.which(bare)) if engine_id != "strata" else False,
            "configured": ""}


def _api_port(settings: dict[str, Any] | None) -> int:
    try:
        port = int((settings or {}).get("api_port", 8080))
    except (TypeError, ValueError):
        raise ValueError("api_port must be between 1 and 65535") from None
    if not 1 <= port <= 65535:
        raise ValueError("api_port must be between 1 and 65535")
    return port


def _basalt_config(model_path: Path, engine: dict[str, Any]) -> tuple[str, bool]:
    """Locate a Basalt config next to the model or in the engine root,
    else return a template path the user can drop a config at."""
    search_dirs = [model_path.parent]
    if engine.get("root"):
        search_dirs.append(Path(engine["root"]))
    stem_tokens = {token for token in re.split(r"[^a-z0-9]+", model_path.stem.lower())
                   if len(token) >= 4}
    for directory in search_dirs:
        try:
            configs = sorted(
                (entry for entry in directory.iterdir()
                 if entry.is_file() and entry.suffix.lower() == ".json"
                 and "config" in entry.name.lower()),
                key=lambda entry: entry.name.lower())
        except OSError:
            continue
        if not configs:
            continue
        matched = [entry for entry in configs
                   if stem_tokens & set(re.split(r"[^a-z0-9]+", entry.stem.lower()))]
        chosen = matched[0] if matched else (configs[0] if len(configs) == 1 else None)
        if chosen is not None:
            return str(chosen), True
    template_dir = Path(engine["root"]) if engine.get("root") else model_path.parent
    return str(template_dir / f"config-{slugify(model_path.stem)}.json"), False


def _basalt_python(engine: dict[str, Any]) -> str | None:
    root = engine.get("root")
    if not root:
        return None
    for relative in (".venv/Scripts/python.exe", ".venv/bin/python", ".venv/bin/python3"):
        candidate = Path(root) / relative
        if candidate.is_file():
            return str(candidate)
    return str(Path(root) / ".venv" / "Scripts" / "python.exe")


def build_launch(model_path: str | Path, settings: dict[str, Any] | None = None,
                 engines: Iterable[dict[str, Any]] | None = None,
                 context: int = DEFAULT_CONTEXT,
                 kind: str | None = None,
                 model_meta: dict[str, Any] | None = None,
                 vram_total_mb: float | None = None) -> dict[str, Any]:
    """Generate a launch command from the configured engine path.

    Always returns a command for gguf/basalt/strata. ``startable`` requires
    the engine executable (and Basalt config) to exist; ``reason`` explains
    what is missing in user terms.
    """
    settings = settings or {}
    path = Path(str(model_path)).expanduser()
    info = classify_model_path(path)
    kind = kind or info["kind"]
    engine_id = ENGINE_BY_KIND.get(kind, "")
    result: dict[str, Any] = {"kind": kind, "engine": engine_id, "cmd": None,
                              "cwd": None, "startable": False, "reason": "",
                              "mmproj": None, "engine_executable": None}
    if kind == "mmproj":
        result["reason"] = "mmproj 是视觉投影伴随文件，不能单独启动；同目录 GGUF 启动时会自动带上它。"
        return result
    if kind == "safetensors":
        result["reason"] = ("safetensors 原仓权重本地引擎不能直接启动：先转换成 GGUF/Basalt/Strata 包，"
                            "或在 Mac Magnitude 上运行。")
        return result
    if kind not in STARTABLE_KINDS:
        result["reason"] = "未知模型格式，无法生成启动命令。"
        return result
    port = _api_port(settings)
    context = int(context) if context else DEFAULT_CONTEXT
    engine = resolve_engine(engine_id, settings, engines)
    result["engine_executable"] = engine["executable"]
    result["cwd"] = engine["cwd"]
    model_arg = str(path if path.is_absolute() else path.absolute())
    missing: list[str] = []
    if not engine["exists"]:
        missing.append(f"{engine_id} 引擎不在配置路径上（{engine['executable']}），"
                       "去设置页核对引擎路径或先安装引擎")
    if kind == "gguf":
        command = [engine["executable"], "-m", model_arg, "--host", "127.0.0.1",
                   "--port", str(port), "-c", str(context)]
        companion = find_mmproj_companion(path)
        if companion:
            command += ["--mmproj", companion]
            result["mmproj"] = companion
    elif kind == "strata":
        root_text = str(engine.get("root") or "")
        launcher = ["py", "-3"] if os.name == "nt" or re.match(r"^[A-Za-z]:[\\/]", root_text) \
            else [sys.executable]
        context_arg = f"{context // 1024}k" if context % 1024 == 0 else str(context)
        command = [*launcher, engine["executable"], "launch",
                   "--model-path", model_arg,
                   "--custom-label", f"webui-{slugify(path.stem, 24)}",
                   "--context", context_arg, "--kv", "int8", "--vision", "off",
                   "--ple", "q4", "--effort", "off", "--port", str(port),
                   "--access", "local", "--no-tui", "--yes"]
    else:  # basalt
        config, config_exists = _basalt_config(path, engine)
        command = [engine["executable"], "serve", "--config", config]
        python = _basalt_python(engine)
        if python:
            command += ["--python", python]
        command += ["--port", str(port), "--reasoning-effort", "none"]
        result["config"] = config
        if not config_exists:
            missing.append(f"Basalt 配置文件不存在（{config}），把该模型的 config 放到这个路径再启动")
    # VRAM budget: llama.cpp commands get -ngl/--n-cpu-moe rewritten from
    # the plan; Basalt/Strata keep their native placement (plan attached
    # as a suggestion only). Unknown total VRAM leaves the command alone
    # and records why in vram_warning. Current usage is deliberately not
    # charged here -- the reserve covers the desktop, and charging live
    # usage would make generated commands flap between discoveries.
    meta = dict(model_meta or {})
    if not meta.get("size_gib"):
        try:
            meta["size_gib"] = round(path.stat().st_size / 2**30, 2) if path.is_file() else 0
        except OSError:
            meta["size_gib"] = 0
    meta.setdefault("engine", engine_id)
    vram = vram_plan_service.plan(meta, total_vram_mb=vram_total_mb,
                                  settings=settings, ctx=context)
    result["vram_plan"] = vram
    if vram["preset"] != "off" and vram["ngl"] is None:
        result["vram_warning"] = "；".join(vram["warnings"])
    elif kind == "gguf" and vram["preset"] != "off":
        command = vram_plan_service.apply_llama_args(command, vram)
    result["cmd"] = command
    result["startable"] = not missing
    result["reason"] = "；".join(missing)
    return result


def build_llama_server_command(server: str | None, model_path: str,
                               settings: dict[str, Any], context: int,
                               model_meta: dict[str, Any] | None = None,
                               vram_total_mb: float | None = None) -> list[str]:
    """Build a llama-server command; never ``None``.

    Without a resolved server this is a template using the bare
    ``llama-server`` name, regenerated from the configured engine path on
    discovery/start once the engine is installed.
    """
    port = _api_port(settings)
    command = [server or "llama-server", "-m", os.path.abspath(model_path),
               "--host", "127.0.0.1", "--port", str(port),
               "-c", str(int(context) if context else DEFAULT_CONTEXT)]
    companion = find_mmproj_companion(model_path)
    if companion:
        command += ["--mmproj", companion]
    meta = dict(model_meta or {})
    if not meta.get("size_gib"):
        try:
            meta["size_gib"] = round(os.path.getsize(model_path) / 2**30, 2)
        except OSError:
            meta["size_gib"] = 0
    vram = vram_plan_service.plan(meta, total_vram_mb=vram_total_mb,
                                  settings=settings, ctx=context)
    if vram["preset"] != "off":
        command = vram_plan_service.apply_llama_args(command, vram)
    return command


def refresh_generated_command(model: dict[str, Any], settings: dict[str, Any] | None = None,
                              engines: Iterable[dict[str, Any]] | None = None,
                              vram_total_mb: float | None = None) -> bool:
    """Regenerate ``cmd`` for entries that have none or a generated one.

    Hand-written commands in models.json are never rewritten. Returns True
    when the entry changed and should be persisted.
    """
    if model.get("cmd") and not model.get("cmd_generated"):
        return False
    file_path = str(model.get("file") or "")
    if not file_path:
        return False
    info = classify_model_path(file_path)
    if info["kind"] not in STARTABLE_KINDS:
        return False
    context = model.get("ctx_tokens") or DEFAULT_CONTEXT
    meta = {key: model.get(key) for key in
            ("size_gib", "layers", "moe", "experts", "expert_fraction")
            if model.get(key) is not None}
    launch = build_launch(file_path, settings, engines, context=int(context),
                          kind=info["kind"], model_meta=meta,
                          vram_total_mb=vram_total_mb)
    changed = False
    for key, value in (("cmd", launch["cmd"]), ("cwd", launch["cwd"]),
                       ("engine", launch["engine"]), ("kind", launch["kind"]),
                       ("cmd_generated", True),
                       ("vram_warning", launch.get("vram_warning", "")),
                       ("startable_reason", launch["reason"])):
        if model.get(key) != value:
            model[key] = value
            changed = True
    if not model.get("ctx_tokens"):
        model["ctx_tokens"] = DEFAULT_CONTEXT
        changed = True
    return changed


def refresh_all(models: Iterable[dict[str, Any]], settings: dict[str, Any] | None = None,
                engines: Iterable[dict[str, Any]] | None = None,
                vram_total_mb: float | None = None) -> bool:
    changed = False
    for model in models:
        changed = refresh_generated_command(model, settings, engines,
                                            vram_total_mb=vram_total_mb) or changed
    return changed


def make_model_entry(model_path: str | Path, *, model_id: str, name: str, tag: str,
                     note: str, settings: dict[str, Any] | None = None,
                     engines: Iterable[dict[str, Any]] | None = None,
                     context: int = DEFAULT_CONTEXT, uncensored: bool = False,
                     size_gib: float | None = None,
                     model_meta: dict[str, Any] | None = None,
                     vram_total_mb: float | None = None) -> dict[str, Any]:
    """Build a models.json entry with a generated launch command."""
    path = Path(str(model_path)).expanduser()
    if size_gib is None:
        try:
            size_gib = round(path.stat().st_size / 2**30, 2) if path.is_file() else 0
        except OSError:
            size_gib = 0
    meta = {"size_gib": size_gib, **(model_meta or {})}
    launch = build_launch(path, settings, engines, context=context,
                          model_meta=meta, vram_total_mb=vram_total_mb)
    startable_kind = launch["kind"] in STARTABLE_KINDS
    return {
        "id": model_id, "name": name, "engine": launch["engine"],
        "kind": launch["kind"], "cmd": launch["cmd"],
        "cmd_generated": bool(launch["cmd"]), "cwd": launch["cwd"],
        "file": str(path), "note": note, "size": f"{size_gib} GiB",
        "size_gib": size_gib, "tag": tag, "uncensored": bool(uncensored),
        "speed": "未测速",
        "ctx": f"{context // 1024}K（保守默认）" if startable_kind else "未知",
        "ctx_tokens": context if startable_kind else 0,
        "first_load": "未知",
        "ram_gib": max(4, round(size_gib * 1.2)),
        "vram_gib": max(4, round(size_gib * 0.5)),
        "startable_reason": launch["reason"],
        "vram_warning": launch.get("vram_warning", ""),
        "layers": meta.get("layers"), "moe": bool(meta.get("moe")),
        "experts": meta.get("experts"),
    }


def register_downloaded(job: dict[str, Any], models: list[dict[str, Any]],
                        settings: dict[str, Any] | None,
                        engines: Iterable[dict[str, Any]] | None,
                        save: Callable[[str, Any], None],
                        vram_total_mb: float | None = None) -> dict[str, Any] | None:
    """Register a completed model download; backfill cmd on old entries.

    Returns the entry, or None for non-model assets, mmproj companions and
    jobs explicitly marked ``register=False`` (ComfyUI weights, engines).
    """
    if job.get("register") is False:
        return None
    dest = str(job.get("dest") or "")
    info = classify_model_path(dest)
    if not info["kind"] or info["companion"]:
        return None
    meta = job.get("meta") or {}
    dest_key = os.path.normcase(os.path.abspath(dest))
    for model in models:
        if os.path.normcase(os.path.abspath(str(model.get("file") or ""))) == dest_key:
            if refresh_generated_command(model, settings, engines,
                                         vram_total_mb=vram_total_mb):
                save("models.json", {"models": models})
            return model
    source = str(meta.get("id") or job.get("url") or dest)
    model_id = unique_model_id("dl", source, models)
    name = meta.get("name") or Path(dest).stem
    entry = make_model_entry(
        dest, model_id=model_id, name=name, tag="新下载",
        note=f"HuggingFace 下载 · {meta.get('repo', '')}".rstrip(" ·"),
        settings=settings, engines=engines,
        uncensored=bool(meta.get("uncensored", False)),
        vram_total_mb=vram_total_mb)
    models.append(entry)
    save("models.json", {"models": models})
    return entry
