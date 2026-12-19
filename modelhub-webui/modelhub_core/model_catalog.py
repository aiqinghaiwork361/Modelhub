"""Model catalogue and GGUF metadata operations, independent of the legacy HTTP runtime."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
from pathlib import Path
from typing import Any, Callable, Iterable

from .services import model_registration as registration
from .services.settings import normalize_model_dirs


def parse_gguf_header(path: str | Path) -> dict[str, Any]:
    """Read GGUF v2/v3 metadata using the official metadata value-type mapping."""
    info: dict[str, Any] = {"valid": False, "version": None, "quant": None, "layers": None,
                            "moe": False, "experts": None, "single": True, "arch": None}
    try:
        with open(path, "rb") as stream:
            if stream.read(4) != b"GGUF":
                return info

            def read_exact(size: int) -> bytes:
                value = stream.read(size)
                if len(value) != size:
                    raise ValueError("Truncated GGUF metadata")
                return value

            def read_u32() -> int:
                return int.from_bytes(read_exact(4), "little")

            def read_u64() -> int:
                return int.from_bytes(read_exact(8), "little")

            def read_string() -> str:
                size = read_u64()
                if size > 16 * 1024 * 1024:
                    raise ValueError("GGUF metadata string is too large")
                return read_exact(size).decode("utf-8", "replace")

            def read_value(kind: int):
                # GGUFMetadataValueType: UINT8, INT8, UINT16, INT16, UINT32,
                # INT32, FLOAT32, BOOL, STRING, ARRAY, UINT64, INT64, FLOAT64.
                if kind == 0: return int.from_bytes(read_exact(1), "little")
                if kind == 1: return int.from_bytes(read_exact(1), "little", signed=True)
                if kind == 2: return int.from_bytes(read_exact(2), "little")
                if kind == 3: return int.from_bytes(read_exact(2), "little", signed=True)
                if kind == 4: return int.from_bytes(read_exact(4), "little")
                if kind == 5: return int.from_bytes(read_exact(4), "little", signed=True)
                if kind == 6: return struct.unpack("<f", read_exact(4))[0]
                if kind == 7: return bool(int.from_bytes(read_exact(1), "little"))
                if kind == 8: return read_string()
                if kind == 9:
                    item_type = read_u32()
                    count = read_u64()
                    if count > 1_000_000:
                        raise ValueError("GGUF metadata array is too large")
                    for _ in range(count):
                        read_value(item_type)
                    return None
                if kind == 10: return read_u64()
                if kind == 11: return int.from_bytes(read_exact(8), "little", signed=True)
                if kind == 12: return struct.unpack("<d", read_exact(8))[0]
                raise ValueError(f"Unsupported GGUF metadata type: {kind}")

            version = read_u32()
            if version not in (2, 3):
                raise ValueError(f"Unsupported GGUF version: {version}")
            read_u64()  # tensor count
            count = read_u64()
            if count > 100_000:
                raise ValueError("GGUF metadata entry count is too large")
            info["version"] = version
            for _ in range(count):
                key = read_string()
                value = read_value(read_u32())
                if key == "general.architecture":
                    info["arch"] = value
                elif key.endswith(".block_count"):
                    info["layers"] = value
                elif key.endswith(".expert_count") or key == "expert_count":
                    info["experts"] = value
                elif key.endswith(".expert_used_count") or key.endswith(".experts_per_token"):
                    info["moe"] = True
            info["moe"] = info["moe"] or (info.get("experts") or 0) > 1
            info["valid"] = True
    except (OSError, ValueError, struct.error, OverflowError):
        pass
    return info


_GGUF_META_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def gguf_meta(path: str) -> dict[str, Any]:
    """layers/moe/experts for a GGUF, cached by (path, mtime, size).

    Discovery runs on every model-list request and a header parse walks
    the tokenizer arrays, so repeat parses of an unchanged file are
    served from memory.
    """
    try:
        stat = os.stat(path)
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {"layers": None, "moe": False, "experts": None}
    cached = _GGUF_META_CACHE.get(key)
    if cached is None:
        if len(_GGUF_META_CACHE) > 512:
            _GGUF_META_CACHE.clear()
        header = parse_gguf_header(path)
        cached = {name: header.get(name) for name in ("layers", "moe", "experts")}
        _GGUF_META_CACHE[key] = cached
    return dict(cached)


def inspect_gguf(path: str) -> dict[str, Any]:
    if not path or not os.path.exists(path):
        return {"ok": False, "error": "文件不存在"}
    info = parse_gguf_header(path)
    if not info.get("valid"):
        return {"ok": False, "error": "文件不是有效的 GGUF v2/v3 文件"}
    size = round(os.path.getsize(path) / 2**30, 1)
    match = re.search(r"(Q\d+_[A-Z_0-9]+|UD-[A-Z0-9_]+|IQ\d+_[A-Z0-9_]+|F16|F32|BF16)", path, re.I)
    quant = match.group(1) if match else info.get("quant")
    return {"ok": True, "name": os.path.basename(path), "size_gib": size,
            "quant": quant or "未知", "arch": info.get("arch"),
            "layers": info.get("layers"), "moe": info.get("moe", False),
            "experts": info.get("experts"), "single_file": True,
            "vram_gib": round(size * 0.55, 1) if quant and "Q" in str(quant) else round(size, 1),
            "ram_gib": round(size * 1.1, 1)}


# ---------------------------------------------------------------------------
# Recursive multi-directory discovery, import and deletion closure.
# ---------------------------------------------------------------------------

_SCAN_SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", ".cache",
                   "system volume information", "$recycle.bin"}
_SCAN_MAX_DEPTH = 8
_SCAN_MAX_ITEMS = 5000
_SPLIT_GGUF = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


def _path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _tree_size_gib(path: Path) -> float:
    total = 0
    count = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for filename in filenames:
            count += 1
            if count > 10000:
                return round(total / 2**30, 2)
            try:
                total += os.path.getsize(os.path.join(dirpath, filename))
            except OSError:
                pass
    return round(total / 2**30, 2)


def _is_safetensors_package(directory: Path) -> bool:
    try:
        names = {entry.name.lower() for entry in directory.iterdir() if entry.is_file()}
    except OSError:
        return False
    return "config.json" in names and any(name.endswith(".safetensors") for name in names)


def scan_model_dirs(model_dirs: str | Iterable[str]) -> list[dict[str, Any]]:
    """Recursively scan model directories for every supported kind.

    Finds gguf (including mmproj companions), .basalt, .strata and
    safetensors (single files and config.json packages). Split-GGUF shards
    beyond the first, symlinked directories and VCS/venv internals are
    skipped; overlapping roots are de-duplicated by resolved path.
    """
    if isinstance(model_dirs, str):
        roots = normalize_model_dirs([model_dirs])
    else:
        roots = normalize_model_dirs(list(model_dirs or []))
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def emit(path: Path, root: Path, kind: str, is_package: bool = False) -> None:
        key = _path_key(path)
        if key in seen or len(found) >= _SCAN_MAX_ITEMS:
            return
        seen.add(key)
        try:
            size = _tree_size_gib(path) if is_package else round(path.stat().st_size / 2**30, 2)
        except OSError:
            size = 0
        digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:8]
        found.append({
            "id": f"scan-{registration.slugify(path.stem)}-{digest}",
            "name": path.stem, "path": str(path), "kind": kind,
            "engine": registration.ENGINE_BY_KIND.get(kind, ""),
            "size_gib": size, "root": str(root),
            "relative_path": os.path.relpath(path, root),
            "is_package": is_package,
            "is_symlink": path.is_symlink(),
        })

    for root_text in roots:
        root = Path(root_text).expanduser()
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            depth = len(current.relative_to(root).parts) if current != root else 0
            dirnames[:] = sorted(
                name for name in dirnames
                if name.lower() not in _SCAN_SKIP_DIRS
                and not (current / name).is_symlink())
            if depth >= _SCAN_MAX_DEPTH:
                dirnames[:] = []
            # Package directories are one model, not a pile of shards.
            if current != root and _is_safetensors_package(current):
                emit(current, root, "safetensors", is_package=True)
                dirnames[:] = []
                continue
            kept_dirs = []
            for name in dirnames:
                suffix = Path(name).suffix.lower()
                if suffix in (".basalt", ".strata"):
                    emit(current / name, root, registration.KIND_BY_SUFFIX[suffix],
                         is_package=True)
                else:
                    kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for filename in sorted(filenames):
                suffix = Path(filename).suffix.lower()
                if suffix not in registration.KIND_BY_SUFFIX:
                    continue
                split = _SPLIT_GGUF.search(filename)
                if split and int(split.group(1)) > 1:
                    continue  # later shards ride along with shard 1
                info = registration.classify_model_path(filename)
                emit(current / filename, root, info["kind"])
            if len(found) >= _SCAN_MAX_ITEMS:
                return found
    return found


def _referenced_companions(models: list[dict[str, Any]]) -> set[str]:
    referenced: set[str] = set()
    for model in models:
        command = model.get("cmd") or []
        for index, arg in enumerate(command):
            if arg == "--mmproj" and index + 1 < len(command):
                referenced.add(_path_key(command[index + 1]))
    return referenced


def discover(models: list[dict[str, Any]], model_dirs: str | Iterable[str],
             hardware: dict[str, Any],
             placement: Callable[[dict[str, Any], dict[str, Any]], Any],
             settings: dict[str, Any] | None = None,
             engines: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Registered models plus unregistered files from all model directories.

    Generated commands are recomputed from the current engine paths for
    display, so an engine installed/fixed after registration shows up as
    startable without re-import. Hand-written commands are left alone.
    """
    output: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    registered_paths: set[str] = set()
    for model in models:
        identity = str(model.get("id") or "")
        if identity in seen_ids:
            continue
        seen_ids.add(identity)
        file_path = str(model.get("file") or "")
        if file_path:
            registered_paths.add(_path_key(file_path))
        exists = os.path.exists(file_path) if file_path else False
        if exists and os.path.isdir(file_path):
            size = _tree_size_gib(Path(file_path))
        elif exists:
            try:
                size = round(os.path.getsize(file_path) / 2**30, 1)
            except OSError:
                size = 0
        else:
            size = float(model.get("size_gib") or 0)
        info = registration.classify_model_path(file_path)
        kind = str(model.get("kind") or info["kind"])
        command = model.get("cmd")
        startable = bool(command)
        reason = str(model.get("startable_reason") or "")
        if exists and (not command or model.get("cmd_generated")) \
                and kind in registration.STARTABLE_KINDS:
            meta = {key: model.get(key) for key in ("layers", "moe", "experts")
                    if model.get(key) is not None}
            if kind == "gguf" and not meta.get("layers"):
                meta.update(gguf_meta(file_path))
            launch = registration.build_launch(
                file_path, settings, engines,
                context=int(model.get("ctx_tokens") or registration.DEFAULT_CONTEXT),
                kind=kind, model_meta={"size_gib": size, **meta},
                vram_total_mb=(hardware or {}).get("vram_total"))
            command = launch["cmd"]
            startable = launch["startable"]
            reason = launch["reason"]
        elif not command and kind in ("safetensors", "mmproj"):
            reason = registration.build_launch(file_path, settings, engines, kind=kind)["reason"]
        probe = dict(model)
        probe["cmd"] = command if startable else None
        probe["startable_reason"] = reason
        probe.setdefault("size_gib", size)
        place = placement(probe, hardware) if exists else None
        speeds = [float(value) for value in re.findall(r"[\d.]+", str(model.get("speed", "")))
                  if float(value) < 1000]
        output.append({"id": identity, "name": model.get("name", identity),
            "path": file_path, "file": file_path, "kind": kind,
            "engine": model.get("engine") or info["engine"], "exists": exists,
            "size_gib": size, "tag": model.get("tag", ""),
            "uncensored": model.get("uncensored", False),
            "startable": bool(startable and exists), "cmd": command,
            "startable_reason": reason, "registered": True, "deletable": True,
            "note": model.get("note", ""), "speed": model.get("speed", ""),
            "speed_num": max(speeds) if speeds else 0,
            "vram_gib": model.get("vram_gib"), "ram_gib": model.get("ram_gib"),
            "placement": place})
    companions = _referenced_companions(models)
    for item in scan_model_dirs(model_dirs):
        key = _path_key(item["path"])
        if key in registered_paths or key in companions:
            continue
        size = item["size_gib"]
        meta = {}
        if item["kind"] == "gguf":
            meta = gguf_meta(item["path"])
        launch = registration.build_launch(
            item["path"], settings, engines, kind=item["kind"],
            model_meta={"size_gib": size, **meta},
            vram_total_mb=(hardware or {}).get("vram_total"))
        vram = max(2, round(size * 0.5, 1))
        ram = max(4, round(size * 1.2, 1))
        probe = {"id": item["id"], "vram_gib": vram, "ram_gib": ram,
                 "size_gib": size, "first_load": "未知",
                 "cmd": launch["cmd"] if launch["startable"] else None,
                 "startable_reason": launch["reason"]}
        note = "在模型目录发现，未在 models.json 登记"
        if launch["reason"]:
            note = f"{note}。{launch['reason']}"
        output.append({**item, "file": item["path"], "exists": True,
            "tag": "未登记", "uncensored": False,
            "startable": launch["startable"], "cmd": launch["cmd"],
            "cwd": launch["cwd"], "startable_reason": launch["reason"],
            "registered": False, "deletable": not item["is_symlink"],
            "note": note, "speed": "未测速", "speed_num": 0,
            "vram_gib": vram, "ram_gib": ram,
            "placement": placement(probe, hardware)})
    return output


def import_model(path: str, models: list[dict[str, Any]],
                 save: Callable[[str, Any], None],
                 error: Callable[[str, str], dict[str, Any]],
                 settings: dict[str, Any] | None = None,
                 engines: Iterable[dict[str, Any]] | None = None,
                 vram_total_mb: float | None = None) -> dict[str, Any]:
    """Import a local gguf/basalt/strata/safetensors model with a generated
    launch command. Re-importing backfills ``cmd`` on legacy entries."""
    if not path:
        return error("没给文件路径", "在模型页点「导入本地模型」选一个 .gguf/.basalt/.strata 文件或 safetensors 目录。")
    path = str(path).strip().strip('"')
    candidate = Path(path).expanduser()
    if not candidate.exists():
        return error("文件不存在", f"检查路径 {path} 是否还在。")
    if candidate.is_dir():
        if _is_safetensors_package(candidate):
            kind = "safetensors"
        elif candidate.suffix.lower() in (".basalt", ".strata"):
            kind = registration.KIND_BY_SUFFIX[candidate.suffix.lower()]
        else:
            return error("不是模型目录", "目录里要有 config.json + safetensors，或目录名以 .basalt/.strata 结尾。")
    else:
        info = registration.classify_model_path(candidate)
        kind = info["kind"]
        if kind == "mmproj":
            return error("这是 mmproj 伴随文件",
                         "它不能单独启动；把同目录的主 GGUF 导入，启动命令会自动带上 mmproj。")
        if not kind:
            return error("不支持的模型格式",
                         "只支持 .gguf / .basalt / .strata / .safetensors。")
        if kind == "gguf":
            inspected = inspect_gguf(str(candidate))
            if not inspected.get("ok"):
                return inspected
    key = _path_key(candidate)
    for model in models:
        if _path_key(str(model.get("file") or "")) == key:
            changed = registration.refresh_generated_command(
                model, settings, engines, vram_total_mb=vram_total_mb)
            if changed:
                save("models.json", {"models": models})
            return {"ok": True, "id": model["id"], "already": True,
                    "cmd": model.get("cmd")}
    size = _tree_size_gib(candidate) if candidate.is_dir() else \
        round(candidate.stat().st_size / 2**30, 2)
    entry = registration.make_model_entry(
        candidate,
        model_id=registration.unique_model_id("imp", candidate.name, models),
        name=candidate.stem, tag="已导入", note="本地导入",
        settings=settings, engines=engines, size_gib=size,
        model_meta=({key: inspected.get(key) for key in ("layers", "moe", "experts")}
                    if kind == "gguf" else None),
        vram_total_mb=vram_total_mb)
    # make_model_entry classifies by suffix; a safetensors package directory
    # has no suffix, so pin the kind/engine/reason explicitly.
    if kind == "safetensors" and entry["kind"] != "safetensors":
        launch = registration.build_launch(candidate, settings, engines, kind="safetensors")
        entry.update(kind="safetensors", engine="safetensors", cmd=None,
                     cmd_generated=False, ctx="未知", ctx_tokens=0,
                     startable_reason=launch["reason"])
    models.append(entry)
    save("models.json", {"models": models})
    return {"ok": True, "id": entry["id"], "kind": entry["kind"],
            "engine": entry["engine"], "cmd": entry["cmd"],
            "startable_reason": entry["startable_reason"]}


def import_gguf(path: str, models: list[dict[str, Any]], save: Callable[[str, Any], None],
                error: Callable[[str, str], dict[str, Any]],
                settings: dict[str, Any] | None = None,
                engines: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Backward-compatible name; now imports every supported kind."""
    return import_model(path, models, save, error, settings=settings, engines=engines)


def remove_model(model_id: str, models: list[dict[str, Any]], running_id: str | None,
                 stop_running: Callable[[], None], save: Callable[[str, Any], None],
                 error: Callable[[str, str], dict[str, Any]]) -> dict[str, Any]:
    model = next((item for item in models if item.get("id") == model_id), None)
    if not model:
        return error("没找到这个模型", "刷新页面再试。")
    if running_id == model_id:
        stop_running()
    removed_file = None
    file_path = str(model.get("file") or "")
    if file_path and os.path.exists(file_path):
        try:
            if os.path.isdir(file_path):
                shutil.rmtree(file_path)
            else:
                os.remove(file_path)
            removed_file = file_path
        except OSError:
            pass
    models[:] = [item for item in models if item.get("id") != model_id]
    save("models.json", {"models": models})
    return {"ok": True, "removed_file": removed_file}


def delete_unregistered(path: str, model_dirs: str | Iterable[str],
                        error: Callable[[str, str], dict[str, Any]]) -> dict[str, Any]:
    """Delete an unregistered model file/package inside a model directory.

    Safety contract: the resolved target must live strictly inside one of
    the configured model directories, must not be a symlink, and must be a
    recognized model file or package. Anything else is refused untouched.
    """
    if isinstance(model_dirs, str):
        roots = normalize_model_dirs([model_dirs])
    else:
        roots = normalize_model_dirs(list(model_dirs or []))
    if not roots:
        return error("还没配置模型目录", "先在设置页填模型目录，再删除未登记模型。")
    candidate = Path(str(path or "")).expanduser()
    if candidate.is_symlink():
        return error("不能删除符号链接", "在资源管理器里确认链接指向的真实文件后再处理。")
    try:
        target = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return error("文件已不存在", "刷新模型列表再试。")
    inside = False
    for root_text in roots:
        try:
            root = Path(root_text).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if target != root and root in target.parents:
            inside = True
            break
    if not inside:
        return error("文件不在模型目录内", "未登记模型只能删除配置的模型目录里的文件。")
    if target.is_dir():
        suffix = target.suffix.lower()
        if suffix in (".basalt", ".strata") or _is_safetensors_package(target):
            try:
                shutil.rmtree(target)
            except OSError as exc:
                return error(f"删除失败：{exc}", "文件可能被占用，关掉占用它的程序再试。")
            return {"ok": True, "removed_file": str(target)}
        return error("不是模型包目录", "只删除 .basalt/.strata 包或 safetensors 模型目录。")
    info = registration.classify_model_path(target)
    if not info["kind"]:
        return error("不是模型文件", "只删除 gguf/basalt/strata/safetensors/mmproj 文件。")
    try:
        target.unlink()
    except OSError as exc:
        return error(f"删除失败：{exc}", "文件可能被占用，关掉占用它的程序再试。")
    return {"ok": True, "removed_file": str(target)}
